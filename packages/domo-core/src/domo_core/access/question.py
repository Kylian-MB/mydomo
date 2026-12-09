"""The facts of one request, gathered for level 0 (design of step 3, parts 3.2, 3.3 and 3.7).

``gather`` reads, in a few queries, what ``access.level0.decide`` needs and nothing else: who asks
(a person, a voice nobody knows, the assistant; sure of who it is or not; a child), where they are
(``Where``: the microphone that heard the sentence, or a fresh presence a thing perceived), the
things the act touches with their marks, the grants and locks that apply to who asks, the
presences a rule's condition reads, whether the person was already told it cannot be undone, and
the owner's directives on people. The declaration of the type (its effect and whose it is) is
read from the catalog and ``actions.subjects``: no second list.

Where a person is, by the source of their presence (part 3.7):

* a voice: the place of the microphone that heard this sentence (``heard_at``); a placed
  microphone and a sure voice make a sure presence, the one what harms or opens asks for;
* otherwise, an open presence of the house system (``house_system``) is fresh when its thing is
  not gone and not ``unavailable`` and its last reading is under ``FRESH`` old: enough for the
  gestures commanded by hand, never sure. The last reading is not the last change (a phone "at
  home" for two hours is still there): a thing is read for as long as its tool's listen is open,
  else at the last event that listen had, or its tool's last sync (``Thing.seen_at``), whichever is
  newest (design, part 3.7);
* what someone said (``told``) never gives natural access: it is context for the judge.

Reads only.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Final, Literal
from uuid import UUID

from sqlalchemy import Text, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.actor import DOMO_SUBJECT_ID, Actor, domo_actor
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
from domo_core.access.models import (
    STARTING_ROLES,
    AccessGrant,
    AccessLock,
    AccessLockUse,
    PersonRole,
)
from domo_core.accounts.models import Person
from domo_core.actions.catalog import (
    CLOSED_TO_DOMO,
    NOT_ON_HIS_OWN,
    OWNER_ONLY_ACTIONS,
    PROGRAM_TYPES,
    PolicyTables,
    is_made,
    needs_the_judge,
    risks_of,
)
from domo_core.actions.described import DescribedAction
from domo_core.actions.subjects import HOUSE, NO_SUBJECT, SUBJECT_RULES, subject_of
from domo_core.madetools.held import is_held
from domo_core.madetools.models import DeclaredSpending, Listen
from domo_core.memory.models import Memory
from domo_core.people.directives import refusal_for
from domo_core.people.models import MadeRole
from domo_core.world.models import Place, Presence, Thing, WorldKind

# How old a presence a thing perceived may be and still give natural access.
FRESH: Final = timedelta(minutes=15)
# How many presences the judge's dossier reads at most, newest first (``sightings``).
_SIGHTINGS_READ: Final = 200

Channel = Literal["voice", "written", "none"]


@dataclass(frozen=True)
class Asking:
    """How a request came: who (``actor``), by which channel, and, for a voice, the place of the
    microphone that heard the sentence (``heard_at``: ``None`` when nobody placed it).
    ``outside_before``: words from outside the household were read before it in the turn.
    ``in_their_turn``: the person asked it themselves, in their own turn (not a step the
    assistant takes for them later). ``things``: the things of the world it touches.
    ``amount_cents``: what it spends, when it spends.

    A step of a chain is decided with the facts of the moment it was asked (``access.chain``):
    ``where``, where the person was then (in place of where they are now), and ``grant_ids``, the
    grants given to them themselves that were in force then: one of theirs given since is left
    out (``None``: every grant in force counts).

    ``things_unread``: a gesture in the house whose things are not known (``madetools.touched``).
    ``operation``: the operation of a tool of the assistant's a program begins (``<tool id>:
    <operation>``), for the grants on it (``level0.covering_grant``); ``not_counting``: a
    declaration of spending a relaunch replaces, never counted as one more use of a grant."""

    actor: Actor
    channel: Channel = "written"
    heard_at: UUID | None = None
    outside_before: bool = False
    in_their_turn: bool = True
    things: tuple[UUID, ...] = ()
    amount_cents: int | None = None
    unknown_things: bool = False
    where: Where | None = None
    grant_ids: frozenset[UUID] | None = None
    operation: str | None = None
    not_counting: UUID | None = None
    things_unread: bool = False
    # The uses of a lock the launch this gesture runs in counted already (``caps.count_done``):
    # one act is counted once, never stopped by its own count (wave-5 H1).
    uses_aside: tuple[UUID, ...] = ()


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


# The fact a tool sets on a call that writes a fact opening rights (``tools.world_tools``).
OPENS_RIGHTS: Final = "opens_rights"
# The fact a tool sets on a call that writes words not the person's own after words from outside
# (a mark's why: ``tools.world_tools``, wave-4 G4).
WORDS_FROM_OUTSIDE: Final = "words_from_outside"
# The owner's directives on people, set or lifted: they open or close what people may do, so after
# words from outside they are never his at once (A4 of the review wave): the judge reads them.
_DIRECTIVES: Final = frozenset({"people.directive_set", "people.directive_lift"})
# What lets someone into the house or changes what they may do in it (an invitation, a role): a
# grant may pass it, but it is sensitive to an unsure voice (B6) and never free to a silent judge.
OPENS_THE_HOUSE: Final = frozenset(
    {"household.invite", "household.invite_again", "household.bring_back", "household.change_role"}
)


def effect_of(action: DescribedAction, policy: PolicyTables) -> Effect:
    """The effect of ``action`` as level 0 reads it: its four risks (the catalog's, or its open
    kind's), with what the tool says of it (it reads, it leaves the household)."""
    risks = risks_of(action.action_type, policy)
    outward = risks.outward or action.destination == "external"
    if action.effect == "read" and not (risks.physical or risks.costs or outward):
        return READS
    return Effect(
        undoable=not risks.irreversible,
        costs=risks.costs,
        outward=outward,
        opens_rights=action.facts.get(OPENS_RIGHTS) is True or action.action_type in _DIRECTIVES,
        words_from_outside=action.facts.get(WORDS_FROM_OUTSIDE) is True,
    )


# The types with no subject that are the person's own (``actions.subjects.NO_SUBJECT``): their name,
# their language, their texts, leaving. Every other type with no subject is the house's.
# Changing someone else's texts names them (its fact ``person``): theirs, never the asker's; the
# version of a language is what visitors read: the house's. Both have no subject and their reason
# says "a person's own texts", which is the person changed, not the one who asks.
_SOMEONE_NAMED: Final = frozenset({"texts.for_someone"})
_THE_HOUSES: Final = frozenset({"texts.language_version"})
_THEIR_OWN: Final = (
    frozenset(
        kind
        for kind, why in NO_SUBJECT.items()
        if why.startswith(("a person's own", "the person acts on themselves"))
    )
    - _SOMEONE_NAMED
    - _THE_HOUSES
)


def _named(action: DescribedAction) -> UUID | None:
    """The person the fact ``person`` of ``action`` names (``person:<id>``), or ``None``."""
    said = action.facts.get("person")
    if not isinstance(said, str) or not said.startswith("person:"):
        return None
    try:
        return UUID(said.removeprefix("person:"))
    except ValueError:
        return None


def whose_of(action: DescribedAction, actor: Actor) -> tuple[Whose, UUID | None]:
    """Whose the thing the action is about is (``actions.subjects``): the one who asks, the
    house, someone else (with their id), or the assistant's own. A type the subjects do not
    declare is the house's (part 3.3: never the person's by default)."""
    turn = DOMO_SUBJECT_ID if actor.subject == "domo" else actor.person_id
    kind = action.action_type
    if kind not in SUBJECT_RULES and not is_made(kind):
        named = _named(action) if kind in _SOMEONE_NAMED else None
        if named is not None and named != turn:
            return "other", named
        if kind in _THEIR_OWN:
            return ("assistant" if actor.subject == "domo" else "person"), turn
        return "house", None
    belongs_to = subject_of(action, None, turn).belongs_to
    if belongs_to == HOUSE:
        return "house", None
    if belongs_to == turn:
        return ("assistant" if actor.subject == "domo" else "person"), belongs_to
    return "other", belongs_to


# Below this, a presence a thing perceived gives nothing (part 3.7: "en dessous, pas de règle").
PERCEIVED_AT_LEAST: Final = 0.5


def _fresh(
    presence: Presence,
    thing: Thing | None,
    now: datetime,
    listened: dict[UUID, datetime | None],
) -> bool:
    """A presence of the house system that is fresh enough (design part 3.7). A
    microphone's counts only for the sentence it heard (``Asking.heard_at``), and what someone
    said never. ``listened``: for each tool with a listen, ``None`` while one is open, else
    when its listens last heard something."""
    if presence.source != "house_system" or round(presence.sure, 3) < PERCEIVED_AT_LEAST:
        return False
    if thing is None or thing.gone_at is not None:
        return False
    if (thing.state or {}).get("state") == "unavailable":
        return False
    if thing.tool_id in listened and listened[thing.tool_id] is None:
        # Its tool listens: the thing is read now.
        return True
    read = [presence.since, thing.state_at, thing.seen_at, listened.get(thing.tool_id)]
    newest = max(at for at in read if at is not None)
    return now - newest < FRESH


async def _listened(session: AsyncSession, tool_ids: set[UUID]) -> dict[UUID, datetime | None]:
    """For each of ``tool_ids`` with a listen: ``None`` while one is held (open and connected
    now, ``madetools.held``: review W4), else the last time one of its listens heard something
    (or opened)."""
    if not tool_ids:
        return {}
    found: dict[UUID, datetime | None] = {}
    rows = await session.execute(
        select(
            Listen.id, Listen.tool_id, Listen.state, Listen.opened_at, Listen.last_event_at
        ).where(Listen.tool_id.in_(tool_ids))
    )
    for listen_id, tool_id, state, opened_at, last_event_at in rows:
        if state == "open" and is_held(listen_id):
            found[tool_id] = None
        elif tool_id not in found or found[tool_id] is not None:
            last = last_event_at or opened_at
            before = found.get(tool_id)
            found[tool_id] = last if before is None else max(before, last)
    return found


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
    rows: list[tuple[Presence, Thing | None]] = [
        (presence, thing) for presence, thing in (await session.execute(query)).all()
    ]
    listened = await _listened(session, {thing.tool_id for _, thing in rows if thing is not None})
    found: list[tuple[UUID, UUID, str]] = []
    for presence, thing in rows:
        if presence.person_id is not None and _fresh(presence, thing, now, listened):
            found.append((presence.person_id, presence.place_id, presence.source))
    return found


@dataclass(frozen=True)
class Sighting:
    """Where someone was last seen, for the judge's dossier (design 3.6, 3.7): an open presence
    (``until`` ``None``), fresh or only a hint, or the last one closed when they went out."""

    person_id: UUID
    place_id: UUID
    since: datetime
    until: datetime | None
    fresh: bool


async def sightings(session: AsyncSession, now: datetime) -> list[Sighting]:
    """Everyone's open presences (fresh or a hint), and for the others their last presence, closed
    when they went out (the newest first)."""
    rows: list[tuple[Presence, Thing | None]] = [
        (presence, thing)
        for presence, thing in (
            await session.execute(
                select(Presence, Thing)
                .outerjoin(Thing, cast(Thing.id, Text) == Presence.detail)
                .where(Presence.person_id.is_not(None))
                .order_by(Presence.until.desc().nulls_first(), Presence.since.desc())
                .limit(_SIGHTINGS_READ)
            )
        ).all()
    ]
    listened = await _listened(session, {thing.tool_id for _, thing in rows if thing is not None})
    # Per person, the best said first: an open fresh presence, an open one, the last one closed.
    found: dict[UUID, tuple[int, Sighting]] = {}
    for presence, thing in rows:
        person = presence.person_id
        if person is None:
            continue
        fresh = presence.until is None and _fresh(presence, thing, now, listened)
        rank = 0 if fresh else 1 if presence.until is None else 2
        if person not in found or rank < found[person][0]:
            seen = Sighting(person, presence.place_id, presence.since, presence.until, fresh)
            found[person] = (rank, seen)
    return [seen for _, seen in found.values()]


async def where_of(session: AsyncSession, asking: Asking, who: Who, now: datetime) -> Where:
    """Where the request comes from (see the module docstring)."""
    if asking.channel == "voice" and asking.heard_at is not None:
        sure = who.kind == "person" and not who.unsure
        return Where(asking.heard_at, at_home=True, sure=sure)
    if who.person_id is None:
        return NOWHERE
    for _, place, _source in await _presences(session, [who.person_id], now):
        return Where(place, at_home=True, sure=False)
    return NOWHERE


async def things_of(session: AsyncSession, ids: Sequence[UUID]) -> tuple[ThingFacts, ...]:
    """The things ``ids``, with their marks and whose they and their rooms are, in one query.
    A thing gone or unknown is left out: the act on it is the tool's to refuse."""
    if not ids:
        return ()
    rows = (
        await session.execute(
            select(Thing, Place.owner_person_id, WorldKind.harms_or_opens)
            .outerjoin(Place, Place.id == Thing.place_id)
            .outerjoin(WorldKind, WorldKind.kind == Thing.kind)
            .where(Thing.id.in_(ids), Thing.gone_at.is_(None))
        )
    ).all()
    return tuple(
        ThingFacts(
            id=thing.id,
            kind=thing.kind,
            place_id=thing.place_id,
            by_hand=by_hand(thing.kind, thing.by_hand),
            # Its own mark, else the household's on its kind, else the code's (design 3.7).
            danger=danger(thing.kind, thing.harms_or_opens, kind_mark),
            owner=thing.owner_person_id,
            place_owner=place_owner,
        )
        for thing, place_owner, kind_mark in rows
    )


async def roles_of(session: AsyncSession, person_id: UUID) -> frozenset[UUID]:
    """The roles ``person_id`` holds: the starting role of their record's kind (an adult, a
    child, a guest; the owner none: he has the base), whatever made or changed the record, and
    the roles given them (``person_roles``, starting ones there aside: the record says those), and
    the made role their record carries (``persons.made_role_id``, until it moves to
    ``person_roles``)."""
    person = await session.get(Person, person_id)
    if person is None:
        return frozenset()
    given = await session.scalars(
        select(PersonRole.role_id)
        .join(MadeRole, MadeRole.id == PersonRole.role_id)
        .where(PersonRole.person_id == person_id, MadeRole.starting.is_(False))
    )
    kind = "child" if person.is_child and person.role != "owner" else person.role
    start = STARTING_ROLES.get(kind)
    held: set[UUID] = set(given)
    if person.made_role_id is not None:
        held.add(person.made_role_id)
    if start is not None:
        held.add(start)
    return frozenset(held)


def period_start(per: str, local_now: datetime) -> datetime:
    """When the calendar ``per`` (day, ISO week from Monday, month) that holds ``local_now`` began,
    in the zone of ``local_now`` (the household's; UTC for a time without one)."""
    zone = local_now.tzinfo or UTC
    day = local_now.astimezone(zone).date()
    if per == "week":
        day -= timedelta(days=day.isoweekday() - 1)
    elif per == "month":
        day = day.replace(day=1)
    return datetime.combine(day, time(), tzinfo=zone)


async def times_used(
    session: AsyncSession, row: AccessGrant, local_now: datetime, not_counting: UUID | None
) -> int:
    """How many of ``row``'s times are used: in its calendar period of now, the spendings declared
    under it (``not_counting`` aside); a grant counted in all keeps its own count. The code counts,
    never a model."""
    if row.per is None:
        return row.used
    found = await session.scalar(
        select(func.count())
        .select_from(DeclaredSpending)
        .where(
            DeclaredSpending.grant_id == row.id,
            DeclaredSpending.at >= period_start(row.per, local_now),
            *([] if not_counting is None else [DeclaredSpending.id != not_counting]),
        )
    )
    return found or 0


async def lock_uses(
    session: AsyncSession,
    row: AccessLock,
    person_id: UUID | None,
    local_now: datetime,
    aside: tuple[UUID, ...] = (),
) -> int:
    """How many acts the lock ``row`` covered and let go for ``person_id`` (``access_lock_uses``),
    in all or in its calendar period of now; ``None``: the assistant's or a voice nobody knows,
    counted with no person (review-3 X10). The code counts."""
    found = await session.scalar(
        select(func.count())
        .select_from(AccessLockUse)
        .where(
            AccessLockUse.lock_id == row.id,
            (
                AccessLockUse.person_id.is_(None)
                if person_id is None
                else AccessLockUse.person_id == person_id
            ),
            *([] if row.per is None else [AccessLockUse.at >= period_start(row.per, local_now)]),
            *([] if not aside else [AccessLockUse.id.not_in(aside)]),
        )
    )
    return found or 0


def _as_rule(row: AccessGrant | AccessLock, used: int = 0) -> Rule:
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
            used=used,
            on_site=row.on_site,
            kept_by_trigger=row.trigger_id is not None,
            **common,  # type: ignore[arg-type]
        )
    return Rule(
        kind="lock",
        ask_first_of=row.ask_first_of,
        set_by=_person_of(row.set_by),
        times=row.times,
        used=used,
        amount_cents_at_most=row.amount_cents_at_most,
        stay_days_at_most=row.stay_days_at_most,
        set_at=row.created_at,
        **common,  # type: ignore[arg-type]
    )


def _person_of(label: str | None) -> UUID | None:
    """The person a rule's author label names (``person:<id>``); ``None`` for the assistant or
    anything else."""
    if label is None or not label.startswith("person:"):
        return None
    try:
        return UUID(label.removeprefix("person:"))
    except ValueError:
        return None


def _counts(row: AccessGrant | AccessLock, grant_ids: frozenset[UUID] | None) -> bool:
    """Whether a grant or a lock in force counts: a lock always; a grant a trigger keeps only
    when named (its trigger's launch); a grant given to them themselves when no list is given or
    it is named; any other grant always. A grant on a gesture of programs counts always: it says
    that programs may make it, never on what (``level0._covers``, review N1)."""
    if not isinstance(row, AccessGrant):
        return True
    if row.trigger_id is not None:
        return grant_ids is not None and row.id in grant_ids
    if row.scope_kind == "type" and row.scope in PROGRAM_TYPES:
        return True
    return (
        grant_ids is None or row.subject_kind not in ("person", "assistant") or row.id in grant_ids
    )


async def rules_of(
    session: AsyncSession,
    who: Who,
    grant_ids: frozenset[UUID] | None = None,
    *,
    local_now: datetime | None = None,
    not_counting: UUID | None = None,
    uses_aside: tuple[UUID, ...] = (),
) -> tuple[Rule, ...]:
    """The grants and locks in force on who asks: on them, their roles and everyone (a person);
    on "someone" and everyone (a voice nobody knows; a person the house is not sure of is bound by
    the locks on "someone" too); on the assistant, and everyone's locks
    ("nobody touches the heating" binds his ideas too). Nobody locks the owner: only the locks he
    set himself bind him. ``grant_ids``: the grants given to them themselves that count (a
    chain's, at its ask; a trigger's, at its launch); one of theirs not among them is left out. A
    grant a trigger keeps counts only when named. A grant's times in a period are counted at
    ``local_now`` (the household's time; UTC now when not given), ``not_counting`` aside."""
    rules: list[Rule] = []
    for table in (AccessLock, AccessGrant):
        if who.kind == "assistant":
            on = table.subject_kind == "assistant"
            if table is AccessLock:
                on = or_(on, table.subject_kind == "everyone")
        elif who.kind == "someone":
            on = table.subject_kind.in_(("someone", "everyone"))
        else:
            on = or_(
                table.person_id == who.person_id,
                table.role_id.in_(who.roles),
                table.subject_kind == "everyone",
            )
            if who.unsure and table is AccessLock:
                # A voice the house is not sure of may be someone it does not know: a lock on
                # "someone" binds it too (design 3.8, "une voix pas sûre"; review I6).
                on = or_(on, table.subject_kind == "someone")
        query = select(table).where(on, table.ended_at.is_(None))
        if who.owner and table is AccessLock:
            query = query.where(table.set_by == f"person:{who.person_id}")
        rows = (await session.scalars(query)).all()
        for row in rows:
            if not _counts(row, grant_ids):
                continue
            used = 0
            at = local_now or datetime.now(UTC)
            if isinstance(row, AccessGrant):
                used = await times_used(session, row, at, not_counting)
            elif row.times is not None:
                used = await lock_uses(session, row, who.person_id, at, uses_aside)
            rules.append(_as_rule(row, used))
    return tuple(rules)


def _days(value: object) -> int | None:
    """A stay's days as a fact gives them; ``None`` for no end (or a fact not of its kind)."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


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
    household's local time, aware, for a rule's hours, days and end; not given, it is read here
    from the household's time zone, UTC when the household has none: B8)."""
    if local_now is None:
        # Here, not at the top: the household's settings read the access tables.
        from domo_core.household.settings import load_policy_settings

        zone = (await load_policy_settings(session)).time_zone
        local_now = now.astimezone(zone) if zone is not None else now
    actor = asking.actor
    roles: frozenset[UUID] = frozenset()
    if actor.subject == "person":
        roles = await roles_of(session, actor.person_id)
    who = who_of(actor, roles)
    effect = effect_of(action, policy)
    whose, belongs_to = whose_of(action, actor)
    things = await things_of(session, asking.things)
    unknown = asking.unknown_things or len({thing.id for thing in things}) < len(set(asking.things))
    risks = risks_of(action.action_type, policy)
    house_gesture = risks.physical or bool(things) or asking.things_unread
    rules = await rules_of(
        session,
        who,
        asking.grant_ids,
        local_now=local_now,
        not_counting=asking.not_counting,
        uses_aside=asking.uses_aside,
    )
    present: tuple[tuple[UUID, UUID | None], ...] = ()
    if any(rule.present_person is not None for rule in rules):
        named = [rule.present_person for rule in rules if rule.present_person is not None]
        present = tuple(
            (person, place) for person, place, _ in await _presences(session, named, now)
        )
    # The owner's directives hold for a person and for the assistant alike (``people.directives``:
    # the assistant never gives back what the owner withdrew); a voice nobody knows is refused
    # by the base already.
    directive = None if who.kind == "someone" else await refusal_for(session, actor, action, now)
    if directive is None and action.also_domo and who.kind == "person":
        # A person's act that is the assistant's own too: a directive that refuses him holds
        # it, whoever asked, the owner included (B17).
        directive = await refusal_for(session, domo_actor(), action, now)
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
        where=asking.where
        if asking.where is not None
        else await where_of(session, asking, who, now),
        rules=rules,
        present=present,
        outside_before=asking.outside_before,
        directive_refused=directive is not None,
        told_irreversible=effect.irreversible
        and await told_irreversible(session, who, action.action_type),
        amount_cents=asking.amount_cents,
        gives_a_stay="days" in action.facts,
        stay_days=_days(action.facts.get("days")),
        # The household's local time.
        now=local_now,
        unknown_things=unknown,
        things_unread=asking.things_unread,
        in_his_name=action.also_domo and who.kind == "person",
        operation=asking.operation,
    )
