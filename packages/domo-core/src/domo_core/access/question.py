"""The facts of one request, gathered for level 0 (design of step 3, parts 3.2, 3.3 and 3.7).

``gather`` reads, in a few queries, what ``access.level0.decide`` needs and nothing else: who asks
(a person, a voice nobody knows, the assistant; sure of who it is or not; a child), where they are
(``Where``: the microphone that heard the sentence, or a fresh presence a thing perceived), the
things the act touches with their marks, the grants and locks that apply to who asks, the
presences a rule's condition reads, whether the person was already told it cannot be undone, and
the owner's directives on people. The declaration of the type (its effect and whose it is) is
read from the catalog and ``actions.subjects``: no second list.

Where a person is, by the source of their presence (part 3.7, ledger R7 and R8):

* a voice: the place of the microphone that heard this sentence (``heard_at``); a placed
  microphone and a sure voice make a sure presence, the one what harms or opens asks for;
* otherwise, an open presence of the house system (``house_system``) is fresh when its thing is
  not gone and not ``unavailable`` and the newest of its ``since`` and the thing's ``state_at``
  is under ``FRESH`` old: enough for the gestures commanded by hand, never sure;
* what someone said (``told``) never gives natural access: it is context for the judge.

Reads only.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Literal
from uuid import UUID

from sqlalchemy import Text, cast, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.actor import DOMO_SUBJECT_ID, Actor
from domo_core.access.level0 import (
    NOWHERE,
    READS,
    Effect,
    Question,
    Rule,
    ThingFacts,
    Where,
    Who,
    Whose,
)
from domo_core.access.marks import by_hand, danger
from domo_core.access.models import AccessGrant, AccessLock, PersonRole
from domo_core.actions.catalog import (
    CLOSED_TO_DOMO,
    NOT_ON_HIS_OWN,
    OWNER_ONLY_ACTIONS,
    PolicyTables,
    needs_the_judge,
    risks_of,
)
from domo_core.actions.described import DescribedAction
from domo_core.actions.subjects import HOUSE, subject_of
from domo_core.memory.models import Memory
from domo_core.people.directives import refusal_for
from domo_core.world.models import Place, Presence, Thing

# How old a presence a thing perceived may be and still give natural access (ledger R7).
FRESH: Final = timedelta(minutes=15)

Channel = Literal["voice", "written", "none"]


@dataclass(frozen=True)
class Asking:
    """How a request came: who (``actor``), by which channel, and, for a voice, the place of the
    microphone that heard the sentence (``heard_at``: ``None`` when nobody placed it).
    ``outside_before``: words from outside the household were read before it in the turn.
    ``in_their_turn``: the person asked it themselves, in their own turn (not a step the
    assistant takes for them later). ``things``: the things of the world it touches.
    ``amount_cents``: what it spends, when it spends."""

    actor: Actor
    channel: Channel = "written"
    heard_at: UUID | None = None
    outside_before: bool = False
    in_their_turn: bool = True
    things: tuple[UUID, ...] = ()
    amount_cents: int | None = None


def who_of(actor: Actor, roles: Iterable[UUID] = ()) -> Who:
    """``Who`` for an actor: the assistant, a voice nobody knows ("someone"), or a person, unsure
    when the code doubts who it is (an unsure voice, a voice too short, a sentence heard at
    another person's page)."""
    if actor.subject == "domo":
        return Who("assistant")
    if actor.standing == "unknown":
        return Who("someone")
    unsure = not actor.trusted or actor.page_person_id is not None
    return Who(
        "person",
        actor.person_id,
        owner=actor.role == "owner",
        adult=actor.role in ("owner", "adult"),
        child=actor.child,
        unsure=unsure,
        roles=frozenset(roles),
    )


def effect_of(action: DescribedAction, policy: PolicyTables) -> Effect:
    """The effect of ``action`` as level 0 reads it: its four risks (the catalog's, or its open
    kind's), with what the tool says of it (it reads, it leaves the household)."""
    risks = risks_of(action.action_type, policy)
    outward = risks.outward or action.destination == "external"
    if action.effect == "read" and not (risks.physical or risks.costs or outward):
        return READS
    return Effect(undoable=not risks.irreversible, costs=risks.costs, outward=outward)


def whose_of(action: DescribedAction, actor: Actor) -> tuple[Whose, UUID | None]:
    """Whose the thing the action is about is (``actions.subjects``): the one who asks, the
    house, someone else (with their id), or the assistant's own."""
    turn = DOMO_SUBJECT_ID if actor.subject == "domo" else actor.person_id
    belongs_to = subject_of(action, None, turn).belongs_to
    if belongs_to == HOUSE:
        return "house", None
    if belongs_to == turn:
        return ("assistant" if actor.subject == "domo" else "person"), belongs_to
    return "other", belongs_to


def _fresh(presence: Presence, thing: Thing | None, now: datetime) -> bool:
    if presence.source == "told":
        return False
    if presence.source == "microphone":
        return now - presence.since < FRESH
    if thing is None or thing.gone_at is not None:
        return False
    if (thing.state or {}).get("state") == "unavailable":
        return False
    newest = max(presence.since, thing.state_at or presence.since)
    return now - newest < FRESH


async def _presences(
    session: AsyncSession, person_ids: Sequence[UUID] | None, now: datetime
) -> list[tuple[UUID, UUID, str]]:
    """The fresh open presences (person, place, source), of ``person_ids`` or of everyone."""
    query = (
        select(Presence, Thing)
        .outerjoin(Thing, cast(Thing.id, Text) == Presence.detail)
        .where(Presence.until.is_(None), Presence.person_id.is_not(None))
        .order_by(Presence.sure.desc(), Presence.since.desc())
    )
    if person_ids is not None:
        query = query.where(Presence.person_id.in_(person_ids))
    rows = (await session.execute(query)).all()
    found: list[tuple[UUID, UUID, str]] = []
    for presence, thing in rows:
        if presence.person_id is not None and _fresh(presence, thing, now):
            found.append((presence.person_id, presence.place_id, presence.source))
    return found


async def where_of(session: AsyncSession, asking: Asking, who: Who, now: datetime) -> Where:
    """Where the request comes from (see the module docstring)."""
    if asking.channel == "voice" and asking.heard_at is not None:
        sure = who.kind == "person" and not who.unsure
        return Where(asking.heard_at, at_home=True, sure=sure)
    if who.person_id is None:
        return NOWHERE
    for _, place, source in await _presences(session, [who.person_id], now):
        # A microphone's presence counts only in the voice turn that heard it (ledger R8).
        if source == "house_system":
            return Where(place, at_home=True, sure=False)
    return NOWHERE


async def things_of(session: AsyncSession, ids: Sequence[UUID]) -> tuple[ThingFacts, ...]:
    """The things ``ids``, with their marks and whose they and their rooms are, in one query.
    A thing gone or unknown is left out: the act on it is the tool's to refuse."""
    if not ids:
        return ()
    rows = (
        await session.execute(
            select(Thing, Place.owner_person_id)
            .outerjoin(Place, Place.id == Thing.place_id)
            .where(Thing.id.in_(ids), Thing.gone_at.is_(None))
        )
    ).all()
    return tuple(
        ThingFacts(
            id=thing.id,
            kind=thing.kind,
            place_id=thing.place_id,
            by_hand=by_hand(thing.kind, thing.by_hand),
            danger=danger(thing.kind, thing.harms_or_opens),
            owner=thing.owner_person_id,
            place_owner=place_owner,
        )
        for thing, place_owner in rows
    )


async def roles_of(session: AsyncSession, person_id: UUID) -> frozenset[UUID]:
    """The roles ``person_id`` holds."""
    found = await session.scalars(
        select(PersonRole.role_id).where(PersonRole.person_id == person_id)
    )
    return frozenset(found)


def _as_rule(row: AccessGrant | AccessLock) -> Rule:
    hours = (
        None if row.hours_from is None or row.hours_to is None else (row.hours_from, row.hours_to)
    )
    present_where: Literal["room", "house"] | None = (
        row.present_where if row.present_where in ("room", "house") else None  # type: ignore[assignment]
    )
    common = {
        "id": row.id,
        "scope_kind": row.scope_kind,
        "scope": row.scope,
        "until": row.until,
        "hours": hours,
        "weekdays": frozenset(row.weekdays) or None,
        "present_person": row.present_person_id,
        "present_where": present_where,
        "words": row.words,
    }
    if isinstance(row, AccessGrant):
        return Rule(
            kind="grant",
            amount_cents_at_most=row.amount_cents_at_most,
            times=row.times,
            used=row.used,
            on_site=row.on_site,
            **common,  # type: ignore[arg-type]
        )
    return Rule(kind="lock", ask_first_of=row.ask_first_of, **common)  # type: ignore[arg-type]


async def rules_of(session: AsyncSession, who: Who) -> tuple[Rule, ...]:
    """The grants and locks in force on who asks: on them, their roles and everyone (a person);
    on "someone" and everyone (a voice nobody knows); on the assistant."""
    rules: list[Rule] = []
    for table in (AccessLock, AccessGrant):
        if who.kind == "assistant":
            on = table.subject_kind == "assistant"
        elif who.kind == "someone":
            on = table.subject_kind.in_(("someone", "everyone"))
        else:
            on = or_(
                table.person_id == who.person_id,
                table.role_id.in_(who.roles),
                table.subject_kind == "everyone",
            )
        rows = await session.scalars(select(table).where(on, table.ended_at.is_(None)))
        rules.extend(_as_rule(row) for row in rows)
    return tuple(rules)


async def told_irreversible(session: AsyncSession, who: Who, action_type: str) -> bool:
    """Whether the person was already told that an act of this type cannot be undone
    (``memory.told``, decision 0004)."""
    if who.person_id is None:
        return False
    found = await session.scalar(
        select(Memory.id)
        .where(
            Memory.said_by_id == who.person_id,
            Memory.origin == "told_by_domo",
            Memory.action_type == action_type,
        )
        .limit(1)
    )
    return found is not None


async def gather(
    session: AsyncSession,
    asking: Asking,
    action: DescribedAction,
    policy: PolicyTables,
    now: datetime,
    local_now: datetime | None = None,
) -> Question:
    """The facts of ``action`` asked as ``asking`` says, at ``now`` (``local_now``: the
    household's local time, for a rule's hours and days; ``now`` when not given)."""
    actor = asking.actor
    roles: frozenset[UUID] = frozenset()
    if actor.subject == "person":
        roles = await roles_of(session, actor.person_id)
    who = who_of(actor, roles)
    effect = effect_of(action, policy)
    whose, belongs_to = whose_of(action, actor)
    things = await things_of(session, asking.things)
    risks = risks_of(action.action_type, policy)
    house_gesture = risks.physical or bool(things)
    rules = await rules_of(session, who)
    present: tuple[tuple[UUID, UUID | None], ...] = ()
    if any(rule.present_person is not None for rule in rules):
        named = [rule.present_person for rule in rules if rule.present_person is not None]
        present = tuple(
            (person, place) for person, place, _ in await _presences(session, named, now)
        )
    directive = None if who.kind != "person" else await refusal_for(session, actor, action, now)
    return Question(
        who=who,
        action_type=action.action_type,
        effect=effect,
        whose=whose,
        belongs_to=belongs_to,
        quiet=not needs_the_judge(action.action_type) and not house_gesture,
        owner_only=action.action_type in OWNER_ONLY_ACTIONS,
        closed_to_assistant=action.action_type in CLOSED_TO_DOMO,
        person_proper=action.action_type in NOT_ON_HIS_OWN,
        in_their_turn=asking.in_their_turn,
        house_gesture=house_gesture,
        things=things,
        where=await where_of(session, asking, who, now),
        rules=rules,
        present=present,
        outside_before=asking.outside_before,
        directive_refused=directive is not None,
        told_irreversible=effect.irreversible
        and await told_irreversible(session, who, action.action_type),
        amount_cents=asking.amount_cents,
        now=local_now or now,
    )
