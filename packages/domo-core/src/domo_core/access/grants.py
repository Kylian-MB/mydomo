"""Giving and taking access: grants, locks and the roles a person holds (design of step 3, 3.5).

Who may write what is here, in code (decision 0005: "qui a le droit"):

* **a grant** is given by the one the thing belongs to, on their thing; by the owner alone on
  what is the house's. The assistant gives access by roles only (a role for one person is
  possible: decision 0031), and never on the base. What a role never carries (``NEVER_IN_A_ROLE``)
  is the owner's own types, the models' keys and spending caps, and giving a grant on the house;
* **a lock** is set by the owner on anyone; by an adult of the house on a child; by anyone on
  what is theirs ("nobody in my room"); by the assistant when he judges it needed. Each lifts
  their own; the owner lifts any; the assistant never one he did not set;
* "ask me first" is a lock whose setter's yes opens it (``ask_first_of``: the setter);
* **a grant on an operation** of a tool of the assistant's (what was a standing agreement: that
  operation's cost passes without a yes, design of step 3, part 3.8) is the spender's: a person
  gives it on themselves, for their own spending; the house's (on the assistant, whose launches
  spend for the house) is given by the owner, or written by the assistant once the caller let
  the house's be set (``tools.agreements``).

A grant or a lock is ended (``ended_at``), never deleted. Nothing here commits; the
caller owns the transaction. Words from outside never write here: these functions run only in the
turn of a person who has the right, or on an idea of the assistant's the judge let through (the
callers, ``tools.access_tools``).
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.actor import Actor, actor_label
from domo_core.access.models import STARTING_ROLES, AccessGrant, AccessLock, PersonRole
from domo_core.accounts.models import Person
from domo_core.actions.catalog import CLOSED_TO_DOMO, OWNER_ONLY_ACTIONS
from domo_core.audit.log import append_audit
from domo_core.people.models import MadeRole
from domo_core.world.models import Place, Thing

SubjectKind = Literal["person", "role", "everyone", "someone", "assistant"]
ScopeKind = Literal["type", "thing", "place", "kind", "operation", "all"]

# What a role never carries (part 3.5, ``ROLE_CEILING`` shortened): the owner's own types, and
# what the assistant never does of himself (the models' keys, the caps, the succession, giving a
# direct grant). A grant on the whole house (``all``) is the owner's alone too.
NEVER_IN_A_ROLE: Final = OWNER_ONLY_ACTIONS | CLOSED_TO_DOMO


class NotAllowed(Exception):
    """The one who asks may not write this (the reason in short words, for the assistant)."""


@dataclass(frozen=True)
class On:
    """Whom a grant or a lock is on."""

    kind: SubjectKind
    person_id: UUID | None = None
    role_id: UUID | None = None


@dataclass(frozen=True)
class Bounds:
    """When and how much a grant or a lock holds (``access.level0.Rule``)."""

    until: datetime | None = None
    hours: tuple[int, int] | None = None
    weekdays: Collection[int] = ()
    present_person_id: UUID | None = None
    present_where: Literal["room", "house"] | None = None
    words: str | None = None
    amount_cents_at_most: int | None = None
    times: int | None = None
    per: Literal["day", "week", "month"] | None = None
    on_site: bool = False
    # A lock's alone: it holds for a stay longer than that, or with no end (review W8).
    stay_days_at_most: int | None = None


NO_BOUNDS: Final = Bounds()


async def _owner(session: AsyncSession) -> UUID | None:
    return await session.scalar(select(Person.id).where(Person.role == "owner").limit(1))


async def _whose_scope(session: AsyncSession, scope_kind: ScopeKind, scope: str) -> UUID | None:
    """Whose the thing or the room a scope names is (``None``: the house's)."""
    try:
        ident = UUID(scope)
    except ValueError:
        return None
    if scope_kind == "thing":
        row = await session.get(Thing, ident)
        if row is None:
            return None
        if row.owner_person_id is not None:
            return row.owner_person_id
        place = None if row.place_id is None else await session.get(Place, row.place_id)
        return None if place is None else place.owner_person_id
    if scope_kind == "place":
        place = await session.get(Place, ident)
        return None if place is None else place.owner_person_id
    return None


async def _may_give(
    session: AsyncSession, by: Actor, on: On, scope_kind: ScopeKind, scope: str
) -> None:
    if scope_kind == "type" and scope in NEVER_IN_A_ROLE:
        raise NotAllowed("it is the owner's alone, or the base")
    if on.kind == "someone":
        raise NotAllowed("a voice nobody knows holds no key")
    owner = await _owner(session)
    if scope_kind == "operation":
        # One's own spending is one's own to let pass; the house's is the owner's, or the
        # assistant's once the caller let it be set.
        if on.kind == "person" and by.subject == "person" and on.person_id == by.person_id:
            return
        if on.kind == "assistant" and (by.subject == "domo" or by.person_id == owner):
            return
        raise NotAllowed("a spending is let pass by the one who spends, or for the house")
    if by.subject == "domo":
        if on.kind != "role":
            raise NotAllowed("the assistant gives access by roles only")
        if scope_kind == "all":
            raise NotAllowed("a role never carries the whole house")
        return
    whose = await _whose_scope(session, scope_kind, scope)
    if by.person_id == owner:
        return
    if whose is not None and whose == by.person_id and on.kind == "person":
        return
    raise NotAllowed("only the one it belongs to, or the owner for the house, gives it")


async def give(
    session: AsyncSession,
    by: Actor,
    on: On,
    scope_kind: ScopeKind,
    scope: str,
    reason: str,
    bounds: Bounds = NO_BOUNDS,
) -> AccessGrant:
    """A grant on ``on``, given by ``by`` (``NotAllowed`` when they may not). Flushed."""
    await _may_give(session, by, on, scope_kind, scope)
    row = AccessGrant(
        subject_kind=on.kind,
        person_id=on.person_id,
        role_id=on.role_id,
        scope_kind=scope_kind,
        scope=scope,
        reason=reason,
        set_by=actor_label(by),
        amount_cents_at_most=bounds.amount_cents_at_most,
        times=bounds.times,
        per=bounds.per,
        on_site=bounds.on_site,
        **_bounds(bounds),
    )
    session.add(row)
    await session.flush()
    return row


def _bounds(bounds: Bounds) -> dict[str, object]:
    return {
        "until": bounds.until,
        "hours_from": None if bounds.hours is None else bounds.hours[0],
        "hours_to": None if bounds.hours is None else bounds.hours[1],
        "weekdays": sorted(set(bounds.weekdays)),
        "present_person_id": bounds.present_person_id,
        "present_where": bounds.present_where,
        "words": bounds.words,
    }


async def _may_lock(
    session: AsyncSession, by: Actor, on: On, scope_kind: ScopeKind, scope: str
) -> None:
    owner = await _owner(session)
    on_the_owner = on.kind == "person" and on.person_id is not None and on.person_id == owner
    if on_the_owner and (by.subject != "person" or by.person_id != owner):
        raise NotAllowed("nobody locks the owner")
    if by.subject == "domo":
        # Locks on everyone or a role never bind the owner (``access.question.rules_of``).
        return
    if by.person_id == owner:
        return
    if on.kind == "person" and on.person_id is not None:
        target = await session.get(Person, on.person_id)
        if target is not None and target.is_child and by.role in ("owner", "adult"):
            return
    whose = await _whose_scope(session, scope_kind, scope)
    if whose is not None and whose == by.person_id:
        return
    raise NotAllowed("a lock is the owner's, an adult's on a child, or anyone's on what is theirs")


async def set_lock(
    session: AsyncSession,
    by: Actor,
    on: On,
    scope_kind: ScopeKind,
    scope: str,
    reason: str,
    bounds: Bounds = NO_BOUNDS,
    *,
    ask_me_first: bool = False,
) -> AccessLock:
    """A lock on ``on``, set by ``by``; "ask me first" when ``ask_me_first`` (the setter's yes
    opens it). ``NotAllowed`` when they may not. Flushed."""
    await _may_lock(session, by, on, scope_kind, scope)
    if ask_me_first and by.subject != "person":
        raise NotAllowed("only a person is asked first")
    row = AccessLock(
        subject_kind=on.kind,
        person_id=on.person_id,
        role_id=on.role_id,
        scope_kind=scope_kind,
        scope=scope,
        reason=reason,
        set_by=actor_label(by),
        ask_first_of=by.person_id if ask_me_first else None,
        times=bounds.times,
        per=bounds.per,
        amount_cents_at_most=bounds.amount_cents_at_most,
        stay_days_at_most=bounds.stay_days_at_most,
        **_bounds(bounds),
    )
    session.add(row)
    await session.flush()
    return row


async def _may_end(session: AsyncSession, by: Actor, row: AccessGrant | AccessLock) -> None:
    if row.set_by == actor_label(by):
        return
    if by.subject == "person" and by.person_id == await _owner(session):
        return
    raise NotAllowed("each lifts their own; the owner lifts any")


async def end(
    session: AsyncSession, by: Actor, row: AccessGrant | AccessLock, now: datetime
) -> None:
    """End a grant (withdraw) or a lock (lift). ``NotAllowed`` when ``by`` may not. Flushed."""
    if row.ended_at is not None:
        return
    await _may_end(session, by, row)
    row.ended_at = now
    await session.flush()


async def hold_role(session: AsyncSession, person_id: UUID, role_id: UUID, by: Actor) -> None:
    """``person_id`` holds ``role_id`` (nothing when they already do). Flushed."""
    if await session.get(PersonRole, (person_id, role_id)) is None:
        session.add(PersonRole(person_id=person_id, role_id=role_id, given_by=actor_label(by)))
        await session.flush()


async def drop_role(session: AsyncSession, person_id: UUID, role_id: UUID) -> None:
    """``person_id`` no longer holds ``role_id``. Flushed."""
    row = await session.get(PersonRole, (person_id, role_id))
    if row is not None:
        await session.delete(row)
        await session.flush()


async def start_person(session: AsyncSession, person: Person, by: Actor) -> None:
    """A new record holds the starting role of its kind (none for the owner: the base)."""
    role = STARTING_ROLES.get(person.role)
    if role is not None:
        await hold_role(session, person.id, role, by)


async def is_starting(session: AsyncSession, role_id: UUID) -> bool:
    row = await session.get(MadeRole, role_id)
    return row is not None and row.starting


async def keep_for_trigger(
    session: AsyncSession,
    by: Actor,
    trigger_id: UUID,
    person_id: UUID | None,
    action_type: str,
    *,
    things: Sequence[UUID] = (),
    whole: bool = True,
    operation: str | None = None,
) -> list[AccessGrant]:
    """The key a trigger keeps, written when it is set (design of step 3, part 3.8): its launch
    for the person it launches for (``person_id``; ``None``: the house, the assistant's), on the
    things its arguments name (``things``: a grant on each, review C2), else on its launch
    (``action_type``, ``made.<name>``) when ``whole`` says a key on the whole tool may stand for
    it, else none (an act on things none of which was read when it was set covers none: review
    N9). The setting was decided as any call (``madetools.trigger_key``); these grants count for
    that trigger's launches alone (``access.question.rules_of``) and go with it. ``operation``:
    a gesture whose things are not known, keyed on that very operation (``<tool id>:<operation>``,
    review-3 X3). Flushed."""
    scopes = [("thing", str(one)) for one in dict.fromkeys(things)]
    if operation is not None:
        scopes = [("operation", operation)]
    elif not scopes and whole:
        scopes = [("type", action_type)]
    rows = [
        AccessGrant(
            subject_kind="assistant" if person_id is None else "person",
            person_id=person_id,
            scope_kind=kind,
            scope=scope,
            reason="kept by its trigger",
            set_by=actor_label(by),
            trigger_id=trigger_id,
            **_bounds(NO_BOUNDS),
        )
        for kind, scope in scopes
    ]
    session.add_all(rows)
    await session.flush()
    return rows


async def use_grant(session: AsyncSession, grant_id: UUID) -> None:
    """Count one use of the grant ``grant_id``, when it is given a number of times in all (no
    period: those count what was declared under them, ``access.question.times_used``)."""
    await session.execute(
        update(AccessGrant)
        .where(
            AccessGrant.id == grant_id,
            AccessGrant.times.is_not(None),
            AccessGrant.per.is_(None),
        )
        .values(used=AccessGrant.used + 1)
    )


async def trigger_grant_ids(session: AsyncSession, trigger_id: UUID) -> frozenset[UUID]:
    """The grants in force the trigger keeps (``keep_for_trigger``). Reads only."""
    found = await session.scalars(
        select(AccessGrant.id).where(
            AccessGrant.trigger_id == trigger_id, AccessGrant.ended_at.is_(None)
        )
    )
    return frozenset(found)


async def end_own_grants(
    session: AsyncSession, person_id: UUID, now: datetime, *, actor: str | None = None
) -> int:
    """End the grants given to ``person_id`` themselves that are in force, at ``now`` (they left
    the household, were withdrawn, came back or took the owner's place); returns how many. Their
    roles' grants are the roles' and stay, and so does every lock: a lock left behind only ever
    holds back. When some ended, the audit entry ``rights.paused`` says whose and how many, by
    ``actor`` (the person themselves unless said; none at all when ``actor`` is ``""``). A grant
    ended is history: whoever may give it gives it again. Flushed, not committed."""
    ended = await session.execute(
        update(AccessGrant)
        .where(
            AccessGrant.subject_kind == "person",
            AccessGrant.person_id == person_id,
            AccessGrant.ended_at.is_(None),
        )
        .values(ended_at=now)
        .returning(AccessGrant.id)
        .execution_options(synchronize_session=False)
    )
    count = len(ended.all())
    await session.flush()
    if count and actor != "":
        await append_audit(
            session,
            actor=f"person:{person_id}" if actor is None else actor,
            action="rights.paused",
            details={"person_id": str(person_id), "count": count},
        )
    return count


async def own_grant_reasons(session: AsyncSession, person_id: UUID) -> list[str]:
    """Why each grant in force given to ``person_id`` themselves (not to a role of theirs) was
    given, oldest first: what the owner is told the person has. Reads only."""
    found = await session.execute(
        select(AccessGrant.reason)
        .where(
            AccessGrant.subject_kind == "person",
            AccessGrant.person_id == person_id,
            AccessGrant.ended_at.is_(None),
        )
        .order_by(AccessGrant.created_at, AccessGrant.id)
    )
    return list(found.scalars())
