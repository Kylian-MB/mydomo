"""The roles the assistant makes: a name, a built-in base, and what they add or take away.

A made role starts from the rights of a built-in base (an adult of the house, a child, someone
passing by) and gives (``allow``) or denies (``deny``) action types beside it. It never holds what
is above its ceiling (``catalog.ROLE_CEILING``: the owner's own, spending limits, the gestures on
people, what is closed to the assistant himself): refused here when it is written
(``AboveTheCeiling``), and the base keeps it from a role whatever it says (``access.level0``). It
never takes the name of a built-in role, nor the owner's (``RoleNameTaken``). Deleted, it is kept,
marked, and whoever carried it goes back to its base; it is not deleted while a promise that waits
names it (``RoleInUse``).

Each change leaves its reason in ``person_acts`` and its line in the audit log
(``people.acts.note_act``: ``role_created``, ``role_changed``, ``role_deleted``); an act a person
asked for has no reason of its own (the role keeps ``ASKED`` in its ``reason`` column, which cannot
be empty). A role nobody carries any more is deleted by ``people.records.leave_role``, or, never
given, by ``unused`` after a few days. The functions here flush and do not commit: the caller does.

The one lock order for the rows of ``roles``, ``persons`` and ``invitations`` (``LOCK_ORDER``), so
that no two acts wait on each other: within a transaction, a made role first, then records (several
in the order of their ids), then invitations. Each is locked ``FOR NO KEY UPDATE`` (never ``FOR
UPDATE``): a foreign key's check on it (``FOR KEY SHARE``, taken when a record is given the role or
an act names the record) never waits for it. A made role is waited for only by a transaction that
holds no record yet (``delete``, ``household.service.accept_return``); one that holds a record
takes a role with ``lock_if_free``, never waiting. A lock taken after a wait reads its rows again.
A promise of access is locked after them (``tools.promise_tools``). A role's lines are written
only under its lock (``change``, ``delete``).

A role is a bundle of access (design of step 3, part 3.5): each type it allows is a grant on the
role, each it denies a lock (``bundle``). A line the owner said for it is a grant or a lock he
wrote (``set_by`` ``person:<owner>``, his words its ``reason``): his rule
(``people.owners_rules``), which only his own request changes.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Final, Literal
from uuid import UUID

from sqlalchemy import ColumnElement, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from domo_core.access.actor import DOMO_LABEL, ROLES
from domo_core.access.models import AccessGrant, AccessLock
from domo_core.accounts.models import Person
from domo_core.actions.catalog import ROLE_CEILING, ROLE_MAY_DENY
from domo_core.actions.open_catalog import load_policy
from domo_core.household.models import Invitation
from domo_core.people.acts import note_act
from domo_core.people.models import Access, AccessPromise, Act, MadeRole
from domo_core.people.news import news_for
from domo_core.people.owners_rules import owner_now, whose

# What the role keeps as its reason when a person asked for it (the column is never empty).
ASKED = "asked by a person"
# The reason of the deletion of a role nobody carries any more.
UNUSED = "unused"
# The tables whose rows are locked in this order within a transaction (module docstring).
LOCK_ORDER: Final = ("roles", "persons", "invitations")


class AboveTheCeiling(Exception):
    """A made role was to give what no made role holds: ``types``, sorted."""

    def __init__(self, types: Sequence[str]) -> None:
        self.types: tuple[str, ...] = tuple(sorted(types))
        super().__init__(f"above the ceiling of a made role: {', '.join(self.types)}")


class RoleInUse(Exception):
    """A made role a promise of access that waits names cannot be deleted."""


class RoleNameTaken(Exception):
    """The name is a built-in role's, the owner's, or another made role's."""


class OwnersRule(Exception):
    """A line an owner said for the role is in the way: only the owner's own request changes it,
    or deletes a role that holds one. ``types``: the action types of those lines, sorted;
    ``former``: those a former owner said (the house changed hands since), which the assistant
    may lift by his judgement, one by one (``people.owners_rules``)."""

    def __init__(self, types: Sequence[str], former: Sequence[str] = ()) -> None:
        self.types: tuple[str, ...] = tuple(sorted(types))
        self.former: tuple[str, ...] = tuple(sorted(former))
        super().__init__(f"the owner's rule on the role: {', '.join(self.types)}")


# How an author label names a person (``access.actor.actor_label``): a line a person wrote for a
# role is an owner's (only he writes them, ``change`` with ``by_owner``).
_PERSON: Final = "person:"


def _writer(set_by: str) -> UUID | None:
    return UUID(set_by.removeprefix(_PERSON)) if set_by.startswith(_PERSON) else None


async def _in_the_way(
    session: AsyncSession, lines: Mapping[str, AccessGrant | AccessLock]
) -> OwnersRule:
    """The refusal of a gesture that would touch ``lines`` (the owners' lines in its way)."""
    owner = await owner_now(session)
    former = [
        kind for kind, line in lines.items() if whose(_writer(line.set_by), owner) == "former_owner"
    ]
    return OwnersRule(sorted(lines), former)


@dataclass(frozen=True)
class OwnerLine:
    """What the owner says of one action type for a role beside allow or deny: his rule in his
    words, kept as the reason of its grant or lock."""

    summary: str | None = None


def _role_lines(
    role_id: UUID | InstrumentedAttribute[UUID], model: type[AccessGrant] | type[AccessLock]
) -> ColumnElement[bool]:
    """A line of the role on a type, in force: a grant (allow) or a lock (deny)."""
    return (
        (model.subject_kind == "role")
        & (model.role_id == role_id)
        & (model.scope_kind == "type")
        & model.ended_at.is_(None)
    )


async def owners_lines(session: AsyncSession, role_id: UUID) -> dict[str, AccessGrant | AccessLock]:
    """The lines the owner said for the role, by action type."""
    lines: dict[str, AccessGrant | AccessLock] = {}
    for model in (AccessGrant, AccessLock):
        found = await session.scalars(
            select(model).where(_role_lines(role_id, model), model.set_by.startswith(_PERSON))
        )
        for line in found:
            lines[line.scope] = line
    return lines


def name_key(name: str) -> str:
    """``name`` as it is compared: its words, single-spaced, case-folded."""
    return " ".join(name.split()).casefold()


async def check_types(
    session: AsyncSession, allow: Sequence[str], deny: Sequence[str], forget: Sequence[str] = ()
) -> None:
    """``ValueError`` for a type the catalog does not know, or one both given and denied;
    ``AboveTheCeiling`` for a type given or denied above the ceiling (a role never says anything
    of it: what it said would be ignored when read)."""
    known = (await load_policy(session)).known
    unknown = sorted({*allow, *deny, *forget} - known)
    if unknown:
        raise ValueError(f"not action types of the catalog: {', '.join(unknown)}")
    both = sorted(set(allow) & set(deny))
    if both:
        raise ValueError(f"both given and denied: {', '.join(both)}")
    above = ({*allow} | ({*deny} - ROLE_MAY_DENY)) & ROLE_CEILING
    if above:
        raise AboveTheCeiling(sorted(above))


async def _free_name(session: AsyncSession, name: str, *, besides: UUID | None = None) -> str:
    """The key of ``name`` when no built-in role, the owner, nor another made role in use has it;
    ``RoleNameTaken`` otherwise."""
    key = name_key(name)
    if not key:
        raise ValueError("a role has a name")
    if key in ROLES:
        raise RoleNameTaken(name)
    other = await session.scalar(
        select(MadeRole.id).where(MadeRole.name_key == key, MadeRole.deleted_at.is_(None))
    )
    if other is not None and other != besides:
        raise RoleNameTaken(name)
    return key


def _needs_a_reason(by: str, reason: str | None) -> None:
    if by == DOMO_LABEL and not reason:
        raise ValueError("an act of the assistant has its reason")


async def _trace(
    session: AsyncSession,
    act: Act,
    role: MadeRole,
    *,
    by: str,
    reason: str | None,
    turn_of: UUID | None,
    now: datetime,
) -> None:
    await note_act(
        session, act=act, by=by, reason=reason, turn_of=turn_of, role_id=role.id, now=now
    )


def carries(role_id: UUID | InstrumentedAttribute[UUID]) -> ColumnElement[bool]:
    """A record that carries the role: one that is still a record (not merged away, not
    forgotten)."""
    return (
        (Person.made_role_id == role_id)
        & Person.merged_into_id.is_(None)
        & Person.forgotten_at.is_(None)
    )


def _waiting(role_id: UUID | InstrumentedAttribute[UUID]) -> ColumnElement[bool]:
    """A promise of access that names the role and is neither kept nor dropped."""
    return (
        (AccessPromise.made_role_id == role_id)
        & AccessPromise.kept_at.is_(None)
        & AccessPromise.dropped_at.is_(None)
    )


def _names_it(role_id: UUID | InstrumentedAttribute[UUID], now: datetime) -> ColumnElement[bool]:
    """A return link open at ``now`` that names the role, as a condition on ``invitations``."""
    return (
        (Invitation.made_role_id == role_id)
        & Invitation.accepted_at.is_(None)
        & Invitation.cancelled_at.is_(None)
        & (Invitation.expires_at > now)
    )


def _on_a_return_link(
    role_id: UUID | InstrumentedAttribute[UUID], now: datetime
) -> ColumnElement[bool]:
    """A return link open at ``now`` names the role: the one who comes back gets it once they use
    it (``household.service.accept_return``)."""
    return select(Invitation.id).where(_names_it(role_id, now)).exists()


def comes_back_with(role_id: UUID, now: datetime) -> ColumnElement[bool]:
    """A record that would come back with the role: its return link, open at ``now``, names it,
    and it does not carry it (one that does is among those who carry it, ``carries``). One that
    is still a record."""
    return (
        Person.id.in_(select(Invitation.person_id).where(_names_it(role_id, now)))
        # Not ``~carries``: a record that carries no made role has none to compare (NULL).
        & Person.made_role_id.is_distinct_from(role_id)
        & Person.merged_into_id.is_(None)
        & Person.forgotten_at.is_(None)
    )


async def is_wanted(
    session: AsyncSession, role: MadeRole, *, now: datetime, besides: UUID | None = None
) -> bool:
    """Whether a record other than ``besides`` carries the role, a promise that waits or a
    return link open at ``now`` names it, or the owner said a line for it (his rule stays, for
    whoever gets the role later)."""
    if await session.scalar(select(_owners_line(role.id)).limit(1)):
        return True
    carrier = select(Person.id).where(carries(role.id)).limit(1)
    if besides is not None:
        carrier = carrier.where(Person.id != besides)
    if await session.scalar(carrier) is not None:
        return True
    if await session.scalar(select(_on_a_return_link(role.id, now))):
        return True
    promise = select(AccessPromise.id).where(_waiting(role.id)).limit(1)
    return await session.scalar(promise) is not None


def _owners_line(role_id: UUID | InstrumentedAttribute[UUID]) -> ColumnElement[bool]:
    """A line the owner said for the role exists."""
    return or_(
        *(
            select(model.id)
            .where(_role_lines(role_id, model), model.set_by.startswith(_PERSON))
            .exists()
            for model in (AccessGrant, AccessLock)
        )
    )


async def _set_accesses(
    session: AsyncSession,
    role_id: UUID,
    given: Mapping[str, Access],
    *,
    by_owner: bool = False,
    lines: Mapping[str, OwnerLine] | None = None,
) -> None:
    """Write ``given`` on the role, each replacing what the role said of that type; the owner's
    (``by_owner``, written as his) with his words of each (``lines``) as their reasons."""
    if not given:
        return
    # The owner who says them: the owner of then, whose lines stay his after a hand-over.
    owner = await owner_now(session) if by_owner else None
    said = lines or {}
    reasons = {kind: line.summary for kind, line in said.items() if line.summary}
    await bundle(
        session,
        role_id,
        given,
        set_by=DOMO_LABEL if owner is None else f"{_PERSON}{owner}",
        reasons=reasons,
    )


# The reason a line of a made role keeps in access (its words are the role's own).
_A_LINE: Final = "a line of this role"


async def end_lines(session: AsyncSession, role_id: UUID, action_types: Sequence[str]) -> None:
    """The grants and locks of the role on ``action_types`` ended (``access``: never deleted)."""
    if not action_types:
        return
    for model in (AccessGrant, AccessLock):
        await session.execute(
            update(model)
            .where(
                model.role_id == role_id,
                model.scope_kind == "type",
                model.scope.in_(list(action_types)),
                model.ended_at.is_(None),
            )
            .values(ended_at=func.clock_timestamp())
        )


async def bundle(
    session: AsyncSession,
    role_id: UUID,
    given: Mapping[str, Access],
    *,
    set_by: str,
    reasons: Mapping[str, str] | None = None,
) -> None:
    """The role as a bundle of access (design of step 3, part 3.5): each type it allows a grant on
    the role, each it denies a lock, replacing what it said of that type, with its reason
    (``reasons``; a plain line otherwise). Flushed."""
    await end_lines(session, role_id, list(given))
    for action_type, access in given.items():
        model = AccessGrant if access == "allow" else AccessLock
        session.add(
            model(
                subject_kind="role",
                role_id=role_id,
                scope_kind="type",
                scope=action_type,
                reason=(reasons or {}).get(action_type, _A_LINE),
                set_by=set_by,
            )  # fmt: skip
        )
    await session.flush()


def _given(allow: Sequence[str], deny: Sequence[str]) -> dict[str, Access]:
    return {**dict.fromkeys(allow, "allow"), **dict.fromkeys(deny, "deny")}


async def create(
    session: AsyncSession,
    *,
    name: str,
    base: Literal["adult", "child", "guest"],
    allow: Sequence[str],
    deny: Sequence[str],
    by: str,
    reason: str | None,
    turn_of: UUID | None = None,
    now: datetime,
) -> MadeRole:
    """A new role named ``name``, from ``base``, giving ``allow`` and denying ``deny`` beside
    it; ``by`` who made it (``domo`` or ``person:<id>``) and why (``reason``: the assistant's own
    act has one, a person's has none). ``RoleNameTaken``, ``ValueError`` (a type the catalog does
    not know), ``AboveTheCeiling``. Flushed."""
    _needs_a_reason(by, reason)
    key = await _free_name(session, name)
    await check_types(session, allow, deny)
    role = MadeRole(
        name=" ".join(name.split()),
        name_key=key,
        base=base,
        created_by=by,
        reason=reason or ASKED,
        created_at=now,
    )
    session.add(role)
    await session.flush()
    await _set_accesses(session, role.id, _given(allow, deny))
    await _trace(session, "role_created", role, by=by, reason=reason, turn_of=turn_of, now=now)
    return role


async def change(
    session: AsyncSession,
    role: MadeRole,
    *,
    name: str | None,
    allow: Sequence[str],
    deny: Sequence[str],
    forget: Sequence[str],
    by: str,
    reason: str | None,
    turn_of: UUID | None = None,
    now: datetime,
    by_owner: bool = False,
    lines: Mapping[str, OwnerLine] | None = None,
) -> MadeRole:
    """``role`` renamed (``name``, ``None``: as it is), giving ``allow`` and denying ``deny``
    from now on, and saying nothing any more of ``forget`` (the base decides them again). The
    same refusals as ``create``. The owner's own change (``by_owner``) writes his lines (his rule
    for the role, with what he said more of each: ``lines``); anyone else's never touches one of
    them (``OwnersRule``). The role is locked first (``LOCK_ORDER``: its caller holds no record)
    and read again, so its lines are read, then written, as no other act leaves them meanwhile.
    Flushed."""
    _needs_a_reason(by, reason)
    locked = await session.scalar(
        select(MadeRole)
        .where(MadeRole.id == role.id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    if locked is None or locked.deleted_at is not None:
        raise ValueError("a deleted role is not changed")
    role = locked
    if not by_owner:
        touched = {*allow, *deny, *forget}
        said = await owners_lines(session, role.id)
        his = {kind: line for kind, line in said.items() if kind in touched}
        if his:
            raise await _in_the_way(session, his)
    key = None if name is None else await _free_name(session, name, besides=role.id)
    await check_types(session, allow, deny, forget)
    if name is not None and key is not None:
        role.name_key = key
        role.name = " ".join(name.split())
    if forget:
        await end_lines(session, role.id, list(forget))
    await _set_accesses(session, role.id, _given(allow, deny), by_owner=by_owner, lines=lines)
    await _trace(session, "role_changed", role, by=by, reason=reason, turn_of=turn_of, now=now)
    return role


@dataclass(frozen=True)
class Deleted:
    """Whom a deletion of a made role reaches (``delete``): the records that carried it, back
    to its base now (``carried``), and those who will come back with the plain base role, their
    return link naming it (``coming``). Each is told."""

    carried: list[UUID]
    coming: list[UUID]


async def lock_if_free(session: AsyncSession, role_id: UUID) -> bool:
    """Lock the made role ``role_id`` as ``delete`` does, when no other act holds it, and read it
    again (the session's object for it is as the database holds it now); ``False`` at once when
    another act holds it (never waited for: for a caller that already holds a record, see
    ``LOCK_ORDER``), or when it was deleted meanwhile."""
    held = await session.scalar(
        select(MadeRole)
        .where(MadeRole.id == role_id)
        .with_for_update(key_share=True, skip_locked=True)
        .execution_options(populate_existing=True)
    )
    return held is not None and held.deleted_at is None


async def delete(
    session: AsyncSession,
    role: MadeRole,
    *,
    by: str,
    reason: str | None,
    turn_of: UUID | None = None,
    now: datetime,
    by_owner: bool = False,
) -> Deleted:
    """``role`` deleted (kept, marked) at once: each record that carries it goes back to the
    role's base (its built-in role, which it already holds) and is told (its news are kept); the
    owner's answer of 2026-11-27. Whoever would come back with it (``comes_back_with``) will come
    back with the base, and is told the same way. ``RoleInUse`` while a promise of access that
    waits names it. Returns whom it reaches (``Deleted``). A role that
    holds a line the owner said is deleted only on his own request (``by_owner``; ``OwnersRule``
    otherwise). A role another act deleted meanwhile is left as it is, and so is one deleted as
    unused (``UNUSED``) that is wanted again (``is_wanted``): nobody is reached then. Flushed."""
    _needs_a_reason(by, reason)
    # The role first, then the records it reaches (``LOCK_ORDER``): a return link being used at
    # the same moment (``household.service.accept_return`` locks it too) is settled first, or
    # after. Everything below is read after the lock, so after any wait for it.
    locked = await session.scalar(
        select(MadeRole)
        .where(MadeRole.id == role.id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    if locked is None or locked.deleted_at is not None:
        return Deleted(carried=[], coming=[])
    role = locked
    if reason == UNUSED and await is_wanted(session, role, now=now):
        # Given, or named by a promise or a link, since it was found unused: it stays.
        return Deleted(carried=[], coming=[])
    if not by_owner:
        his = await owners_lines(session, role.id)
        if his:
            raise await _in_the_way(session, his)
    if await session.scalar(select(AccessPromise.id).where(_waiting(role.id)).limit(1)):
        raise RoleInUse(role.name)
    # Locked in the order of their ids, and their condition checked again once a lock waited:
    # a record that left the role meanwhile (another role given) is neither touched nor told.
    reached = list(
        await session.scalars(
            select(Person)
            .where(carries(role.id) | comes_back_with(role.id, now))
            .order_by(Person.id)
            .with_for_update(key_share=True, of=Person)
            .execution_options(populate_existing=True)
        )
    )
    reached.sort(key=lambda person: (person.created_at, person.id))
    holders = [person for person in reached if person.made_role_id == role.id]
    coming = [person.id for person in reached if person.made_role_id != role.id]
    for holder in holders:
        holder.made_role_id = None
    role.deleted_at = now
    # Its bundle ends with it: nobody holds it now, and nobody will.
    for model in (AccessGrant, AccessLock):
        await session.execute(
            update(model)
            .where(model.role_id == role.id, model.ended_at.is_(None))
            .values(ended_at=now)
        )
    await session.flush()
    await _trace(session, "role_deleted", role, by=by, reason=reason, turn_of=turn_of, now=now)
    carried = [holder.id for holder in holders]
    for person_id in carried + coming:
        await news_for(session, person_id, now=now)
    return Deleted(carried=carried, coming=coming)


async def unused(session: AsyncSession, *, before: datetime, now: datetime) -> list[MadeRole]:
    """The roles in use that nobody carries (merged and forgotten records do not count), that no
    waiting promise nor return link open at ``now`` names, and that were made before ``before``:
    oldest first."""
    carried = select(Person.id).where(carries(MadeRole.id))
    promised = select(AccessPromise.id).where(_waiting(MadeRole.id))
    found = await session.scalars(
        select(MadeRole)
        .where(
            MadeRole.deleted_at.is_(None),
            MadeRole.starting.is_(False),
            MadeRole.created_at < before,
            ~carried.exists(),
            ~promised.exists(),
            ~_on_a_return_link(MadeRole.id, now),
            ~_owners_line(MadeRole.id),
        )
        .order_by(MadeRole.created_at, MadeRole.id)
    )
    return list(found)


async def named(session: AsyncSession, name: str) -> MadeRole | None:
    """The made role in use whose name is ``name`` (compared as ``name_key`` does)."""
    return await session.scalar(
        select(MadeRole).where(MadeRole.name_key == name_key(name), MadeRole.deleted_at.is_(None))
    )


async def by_id(session: AsyncSession, role_id: UUID) -> MadeRole | None:
    """The made role ``role_id``, deleted or not."""
    return await session.get(MadeRole, role_id)


async def kept_at_return(session: AsyncSession, person: Person, base: str) -> MadeRole | None:
    """The made role ``person`` carries and comes back with through a return link of the built-in
    role ``base``: the assistant's removal keeps it for a return, so it applies again while it
    exists and its base is the link's role; ``None`` otherwise (it is then left at the return)."""
    if person.made_role_id is None:
        return None
    role = await by_id(session, person.made_role_id)
    if role is None or role.deleted_at is not None or role.base != base:
        return None
    return role


async def all_roles(session: AsyncSession) -> list[MadeRole]:
    """The made roles in use, oldest first."""
    result = await session.scalars(
        select(MadeRole)
        .where(MadeRole.deleted_at.is_(None), MadeRole.starting.is_(False))
        .order_by(MadeRole.created_at, MadeRole.id)
    )
    return list(result)


async def accesses_of(session: AsyncSession, role_id: UUID) -> Mapping[str, Access]:
    """What the made role ``role_id`` gives (a grant) or denies (a lock), by action type."""
    said: dict[str, Access] = {}
    pairs: tuple[tuple[type[AccessGrant] | type[AccessLock], Access], ...] = (
        (AccessGrant, "allow"),
        (AccessLock, "deny"),
    )
    for model, access in pairs:
        found = await session.scalars(select(model.scope).where(_role_lines(role_id, model)))
        for action_type in found:
            said[action_type] = access
    return MappingProxyType(said)
