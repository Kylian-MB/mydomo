"""The world's service: what a source tells is put in, what Domo or a person corrected is kept,
and a thing is found by its words (spec 3.5).

The code bounds what a tool does: ``apply`` only ever writes rows of the tool it is given, and no
field named in a row's ``pinned`` is written by a source. Everything else is Domo's to judge:
nothing here refuses a correction."""

import json
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Literal, cast

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.marks import DANGERS, WHY_MOST, Danger, kind_loosens_the_start
from domo_core.access.marks import by_hand as kind_by_hand
from domo_core.access.marks import danger as kind_danger
from domo_core.accounts.models import Person
from domo_core.madetools.models import MadeTool
from domo_core.world.match import folded, matches, words_of
from domo_core.world.models import (
    STATE_MAX_BYTES,
    MicrophonePlace,
    Place,
    Presence,
    Thing,
    WorldKind,
)

# What a thing with no place is called in what the model reads (there is no row for it).
UNKNOWN_PLACE = "unknown place"
# How an unknown person present somewhere is told (a presentation string: nobody has a row).
SOMEONE = "someone"
PRESENCE_SOURCES = ("house_system", "microphone", "told")
# The things told of a place a person is in: the rest is searched.
AROUND_MOST = 15
LOOK_MOST = 40
# How far ahead of the core's now a source's moment may be (its clock a little ahead): further
# is kept at that much, so that a moment far ahead never freezes a state that only moves forward.
AHEAD_AT_MOST: Final = timedelta(minutes=5)


class NoSuchThing(LookupError):
    """No thing has this reference."""


class NoSuchPlace(LookupError):
    """No place has this name or identifier."""


@dataclass(frozen=True)
class Seen:
    """A thing a source lists: its identifier, the name it may give, its kind, the identifier of
    its place (``SeenPlace.source_id``), its state, what can be done to it
    and the source's label; ``state_at``, when the source says it, the moment its state took
    effect by the source's own clock (what its changes heard later are compared with), else the
    core's now."""

    source_id: str
    name: str | None
    kind: str
    place_source_id: str | None
    state: dict[str, Any] | None
    can: list[str]
    source_name: str | None
    state_at: datetime | None = None


@dataclass(frozen=True)
class SeenPlace:
    """A place a source lists (a room, a floor) and the one that holds it."""

    source_id: str
    name: str
    parent_source_id: str | None


@dataclass(frozen=True)
class PresenceSeen:
    """Someone a source saw: a person (their id, as text) or nobody known (``None``), in a place
    or near a thing of the tool, how sure the source is (0 to 1) and after what
    (``PRESENCE_SOURCES``: ``house_system``, ``microphone``, ``told``)."""

    person: str | None
    place_source_id: str | None
    thing_source_id: str | None
    sure: float
    source: str


@dataclass(frozen=True)
class Applied:
    """What ``apply`` changed, counted: rows written (a thing seen again with nothing new
    counts as written: it was seen)."""

    places: int = 0
    things: int = 0
    states: int = 0
    presence: int = 0


# Whose a name of the world is: the source's, as a system of the house wrote it (outside words), or
# the household's, as a person or Domo gave it (a correction, ``pinned``).
type NamedBy = Literal["source", "household"]


def place_named_by(row: Place) -> NamedBy:
    """Whose ``row``'s name is: the household's when nobody's tool made the place, or somebody
    renamed it; the source's otherwise."""
    return "household" if row.tool_id is None or "name" in row.pinned else "source"


def thing_named_by(row: Thing) -> NamedBy:
    """Whose the name ``row`` is shown by is: the household's when somebody named it (a sync never
    writes it again), the source's otherwise."""
    return "household" if "name" in row.pinned else "source"


@dataclass(frozen=True)
class ThingSeen:
    """A thing as the model reads it. ``ref`` is ``<tool>:<source_id>``, what is given back to
    ``set_thing``. ``named_by`` says whose its name is: the ``source``'s (what a system of the
    house wrote: outside words, data) or the ``household``'s (a person, or Domo, corrected it);
    ``place_named_by`` the same of its place's name (``household`` too for the code's own word for
    a thing of no place)."""

    ref: str
    name: str | None
    place: str
    kind: str
    state: str | None
    age_s: int | None
    owner: str | None
    named_by: NamedBy = "source"
    place_named_by: NamedBy = "source"


# A place as it is told: its name, or, when another live place has the very same name, its name,
# its id and the name of a thing in it (``holds``, when it has one), so that the one meant can be
# named by its id.
type PlaceTold = str | dict[str, str]


@dataclass(frozen=True)
class Looked:
    """What a search found. ``widened`` is set when nothing matched and the things given are
    the ones that have no place (then the rest of the kind asked for); ``more`` how many matches
    were left out of ``things``. ``fit`` is set when a room was asked and the places told are
    those its words fit (several, or none wholly), not every place (no place fits them).
    ``places_named_by_source``: the names among ``places`` that a source wrote (``NamedBy``)."""

    things: list[ThingSeen]
    places: list[PlaceTold]
    widened: bool
    more: int
    fit: bool = False
    places_named_by_source: tuple[str, ...] = ()


@dataclass(frozen=True)
class Around:
    """What surrounds a person: the place they are in, its things and who else is there."""

    place: str
    things: list[ThingSeen]
    people: list[str]


def _utc_now() -> datetime:
    return datetime.now(UTC)


# --- what a source tells ------------------------------------------------------------------


async def sync_begin(session: AsyncSession, tool_id: uuid.UUID, now: datetime) -> None:
    """Opens a sync of ``tool_id``: its things and places are all to be seen again before
    ``sync_end`` (what is not is gone)."""
    await _one_writer(session, tool_id)
    for table in (Thing, Place):
        await session.execute(update(table).where(table.tool_id == tool_id).values(seen_at=None))


async def sync_end(session: AsyncSession, tool_id: uuid.UUID, now: datetime) -> int:
    """Closes a sync: the things and places of ``tool_id`` not seen since ``sync_begin`` get
    ``gone_at`` (they stay, a source may list them again). Returns how many."""
    await _one_writer(session, tool_id)
    gone = 0
    for table in (Thing, Place):
        result = await session.execute(
            update(table)
            .where(table.tool_id == tool_id, table.seen_at.is_(None), table.gone_at.is_(None))
            .values(gone_at=now, changed_at=now)
            .returning(table.id)
        )
        gone += len(result.all())
    return gone


async def tool_gone(session: AsyncSession, tool_id: uuid.UUID, now: datetime) -> None:
    """A tool removed: its things and places leave the world (``gone_at``), as if its source no
    longer listed them; a tool made again under its name has its own."""
    for table in (Thing, Place):
        await session.execute(
            update(table)
            .where(table.tool_id == tool_id, table.gone_at.is_(None))
            .values(gone_at=now, changed_at=now)
        )


async def _one_writer(session: AsyncSession, tool_id: uuid.UUID) -> None:
    """Waits for any other transaction writing this tool's world to end (and holds the place
    until this one ends): two writers of one tool would insert the same ``(tool_id,
    source_id)`` and the second would lose all its work."""
    await session.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended(f"world:{tool_id}", 0)))
    )


def _small(state: dict[str, Any] | None) -> dict[str, Any] | None:
    """``state`` when it is short enough to keep (a state is a short fact), else only its word.
    It is measured as the database measures it: the characters of the JSON text."""
    if state is None:
        return None
    if len(json.dumps(state, ensure_ascii=False)) <= STATE_MAX_BYTES - 64:
        return state
    return {"state": str(state.get("state", ""))[:200]}


async def apply(
    session: AsyncSession,
    tool_id: uuid.UUID,
    *,
    places: Sequence[SeenPlace] = (),
    things: Sequence[Seen] = (),
    states: Sequence[tuple[str, dict[str, Any], datetime]] = (),
    presence: Sequence[PresenceSeen] = (),
    now: datetime,
) -> Applied:
    """Puts what a tool saw in the world. It only writes rows of ``tool_id``, by ``(tool_id,
    source_id)``; a field named in a row's ``pinned`` is never written; a state only moves
    forward in time, from a moment ``AHEAD_AT_MOST`` past ``now`` at most."""
    latest = now + AHEAD_AT_MOST
    things = [
        replace(one, state_at=latest) if one.state_at and one.state_at > latest else one
        for one in things
    ]
    states = [(one, state, min(at, latest)) for one, state, at in states]
    await _one_writer(session, tool_id)
    place_rows = await _upsert_places(session, tool_id, places, now)
    thing_rows = await _upsert_things(session, tool_id, things, place_rows, now)
    moved = await _write_states(session, tool_id, states, thing_rows, now)
    saw = await _write_presence(session, tool_id, presence, place_rows, thing_rows, now)
    return Applied(places=len(places), things=len(things), states=moved, presence=saw)


async def _rows_of_tool(
    session: AsyncSession, table: type[Place] | type[Thing], tool_id: uuid.UUID, ids: Iterable[str]
) -> dict[str, Any]:
    wanted = set(ids)
    if not wanted:
        return {}
    rows = await session.execute(
        select(table).where(table.tool_id == tool_id, table.source_id.in_(wanted))
    )
    # Each row's ``source_id`` is one of ``wanted``: never null here, whatever a place allows.
    return {cast(str, row.source_id): row for row in rows.scalars()}


async def _upsert_places(
    session: AsyncSession, tool_id: uuid.UUID, seen: Sequence[SeenPlace], now: datetime
) -> dict[str, Place]:
    wanted = {place.source_id for place in seen}
    wanted |= {place.parent_source_id for place in seen if place.parent_source_id}
    rows: dict[str, Place] = await _rows_of_tool(session, Place, tool_id, wanted)
    for place in seen:
        row = rows.get(place.source_id)
        if row is None:
            row = Place(
                tool_id=tool_id, source_id=place.source_id, name=place.name, names=[], pinned=[]
            )
            session.add(row)
            rows[place.source_id] = row
        if "name" not in row.pinned:
            row.name = place.name
        row.seen_at = now
        if row.gone_at is not None:
            row.gone_at = None
        row.changed_at = now
    await session.flush()
    for place in seen:
        row = rows[place.source_id]
        parent = rows.get(place.parent_source_id) if place.parent_source_id else None
        if "parent" not in row.pinned:
            row.parent_id = parent.id if parent is not None and parent is not row else None
    await session.flush()
    return rows


async def kind_marks(session: AsyncSession, kinds: Iterable[str]) -> dict[str, str]:
    """The marks the household gave whole kinds (``world_kinds.harms_or_opens``), by kind."""
    wanted = set(kinds)
    if not wanted:
        return {}
    rows = await session.execute(
        select(WorldKind.kind, WorldKind.harms_or_opens).where(
            WorldKind.kind.in_(wanted), WorldKind.harms_or_opens.is_not(None)
        )
    )
    return {kind: cast(str, mark) for kind, mark in rows}


def _loosens(row: Thing, kind: str, marks: dict[str, str]) -> bool:
    """Whether a source calling the known thing ``row`` a ``kind`` would loosen what decides its
    access (design of step 3, part 3.7: a person or the assistant corrects its marks, never a
    tool): a smaller danger, or commanded by hand where it was not, by the kinds' marks (the
    household's ``marks`` over the code's) where no one set the thing's own; the keys given on a
    kind would follow it too."""
    before = kind_danger(row.kind, row.harms_or_opens, marks.get(row.kind))
    after = kind_danger(kind, row.harms_or_opens, marks.get(kind))
    hand = kind_by_hand(kind, row.by_hand) and not kind_by_hand(row.kind, row.by_hand)
    return (
        DANGERS.index(after) < DANGERS.index(before)
        or hand
        or (before != "no" and kind != row.kind)
    )


async def _upsert_things(
    session: AsyncSession,
    tool_id: uuid.UUID,
    seen: Sequence[Seen],
    place_rows: dict[str, Place],
    now: datetime,
) -> dict[str, Thing]:
    rows: dict[str, Thing] = await _rows_of_tool(
        session, Thing, tool_id, (thing.source_id for thing in seen)
    )
    wanted_places = {t.place_source_id for t in seen if t.place_source_id} - place_rows.keys()
    marks = await kind_marks(session, {t.kind for t in seen} | {row.kind for row in rows.values()})
    place_rows = {**place_rows, **await _rows_of_tool(session, Place, tool_id, wanted_places)}
    for thing in seen:
        row = rows.get(thing.source_id)
        if row is None:
            row = Thing(
                tool_id=tool_id, source_id=thing.source_id, kind=thing.kind, names=[], pinned=[]
            )
            session.add(row)
            rows[thing.source_id] = row
        pinned = row.pinned
        if "name" not in pinned and thing.name is not None:
            row.name = thing.name
        if "place" not in pinned:
            place = place_rows.get(thing.place_source_id) if thing.place_source_id else None
            row.place_id = place.id if place is not None else None
        row.source_name = thing.source_name
        # A known thing keeps its kind when the source's new one would loosen its access.
        if not _loosens(row, thing.kind, marks):
            row.kind = thing.kind
        row.can = list(thing.can)
        # A state only moves forward, on the source's clock when it gives its moment.
        at = now if thing.state_at is None else thing.state_at
        if thing.state is not None and (row.state_at is None or row.state_at <= at):
            row.state = _small(thing.state)
            row.state_at = at
        row.seen_at = now
        row.gone_at = None
        row.changed_at = now
    await session.flush()
    return rows


async def _write_states(
    session: AsyncSession,
    tool_id: uuid.UUID,
    states: Sequence[tuple[str, dict[str, Any], datetime]],
    known: dict[str, Thing],
    now: datetime,
) -> int:
    rows = {**known, **await _rows_of_tool(session, Thing, tool_id, [s[0] for s in states])}
    moved = 0
    for source_id, state, at in states:
        row = rows.get(source_id)
        if row is None:
            continue
        # A state told is a thing seen, even when the state is an old one.
        row.seen_at, row.gone_at = now, None
        if row.state_at is not None and at < row.state_at:
            continue
        row.state = _small(state)
        row.state_at = at
        row.changed_at = now
        moved += 1
    await session.flush()
    return moved


async def _write_presence(
    session: AsyncSession,
    tool_id: uuid.UUID,
    seen: Sequence[PresenceSeen],
    place_rows: dict[str, Place],
    thing_rows: dict[str, Thing],
    now: datetime,
) -> int:
    saw = 0
    for one in seen:
        if one.source not in PRESENCE_SOURCES:
            continue
        thing = None
        if one.thing_source_id is not None:
            thing = thing_rows.get(one.thing_source_id) or (
                await _rows_of_tool(session, Thing, tool_id, [one.thing_source_id])
            ).get(one.thing_source_id)
        place_id = None
        if one.place_source_id is not None:
            place = place_rows.get(one.place_source_id) or (
                await _rows_of_tool(session, Place, tool_id, [one.place_source_id])
            ).get(one.place_source_id)
            place_id = place.id if place is not None else None
        if place_id is None and thing is not None:
            place_id = thing.place_id
        if place_id is None:
            continue
        person_id = None
        if one.person is not None:
            # A source may get a person wrong: that line is skipped, the others are applied.
            try:
                person_id = uuid.UUID(one.person)
            except ValueError:
                continue
            if await session.get(Person, person_id) is None:
                continue
        detail = str(thing.id) if thing is not None else None
        await _be_in(session, person_id, place_id, one.source, one.sure, detail, now)
        saw += 1
    return saw


# --- presence -----------------------------------------------------------------------------


# How sure a presence is to move a person from a surer one elsewhere (a sure voice, the house).
CONFIDENT: Final = 0.8


async def _be_in(
    session: AsyncSession,
    person_id: uuid.UUID | None,
    place_id: uuid.UUID,
    source: str,
    sure: float,
    detail: str | None,
    now: datetime,
) -> Presence:
    """Somebody is in a place: their open presences elsewhere end when this one is confident
    (``CONFIDENT`` or more) or at least as sure as each; an unsure one (an unsure voice) never
    ends a surer one. The one here is kept (and told again)."""
    sure = min(1.0, max(0.0, sure))
    open_ones = (
        select(Presence)
        .where(Presence.until.is_(None))
        .where(Presence.person_id == person_id if person_id else Presence.person_id.is_(None))
    )
    rows = (await session.execute(open_ones)).scalars().all()
    here: Presence | None = None
    for row in rows:
        if row.place_id == place_id and (person_id is not None or row.detail == detail):
            here = row
        elif person_id is not None and (
            # ``sure`` is kept as a REAL: compared rounded, 0.8 stays 0.8.
            round(sure, 3) >= CONFIDENT or round(row.sure, 3) <= round(sure, 3)
        ):
            row.until = now
    if here is None:
        here = Presence(
            person_id=person_id, place_id=place_id, source=source, detail=detail, sure=sure,
            since=now,
        )  # fmt: skip
        session.add(here)
    else:
        here.source, here.sure = source, sure
        here.detail = detail or here.detail
    await session.flush()
    return here


async def here(
    session: AsyncSession,
    person_id: uuid.UUID | None,
    place: str,
    source: str,
    sure: float,
    now: datetime,
) -> Presence:
    """``person_id`` (``None``: someone) is in ``place``, named as people say it (made when
    it is new): their open presence elsewhere ends."""
    row = await _place_named(session, place, make=True, now=now)
    assert row is not None
    return await _be_in(session, person_id, row.id, source, sure, None, now)


async def around(session: AsyncSession, person_id: uuid.UUID, now: datetime) -> Around | None:
    """The place the person is most surely in (their open presence of highest ``sure``, the latest
    first), its things (``AROUND_MOST`` at most) and who else is there. ``None``: nowhere known."""
    mine = (
        await session.execute(
            select(Presence)
            .where(Presence.person_id == person_id, Presence.until.is_(None))
            .order_by(Presence.sure.desc(), Presence.since.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if mine is None:
        return None
    place = await session.get(Place, mine.place_id)
    if place is None:
        return None
    found = await _things(session, [Thing.place_id == place.id])
    others = (
        await session.execute(
            select(Person.display_name, Presence.person_id)
            .select_from(Presence)
            .outerjoin(Person, Person.id == Presence.person_id)
            .where(Presence.place_id == place.id, Presence.until.is_(None))
            .where(Presence.person_id.is_distinct_from(person_id))
            .order_by(Presence.since)
        )
    ).all()
    people: list[str] = []
    for name, other in others:
        told = name if other is not None else SOMEONE
        if told not in people:
            people.append(told)
    return Around(place=place.name, things=found[:AROUND_MOST], people=people)


# --- what a search finds --------------------------------------------------------------------


async def _room_rows(
    session: AsyncSession,
    room: str,
    of_tool: Sequence[Any],
    places: Iterable[Place],
    now: datetime | None,
) -> list[tuple[Thing, ThingSeen]] | None:
    """The things a look by ``room`` needs: those of the places the words name wholly or fit
    (the places holding things searched, read first, by their ids alone); ``None`` when no place
    is named so nor fits (the look then reads what it widens to)."""
    holding = set(
        (
            await session.execute(
                select(Thing.place_id)
                .where(Thing.gone_at.is_(None), Thing.place_id.is_not(None), *of_tool)
                .distinct()
            )
        ).scalars()
    )
    live = [row for row in places if row.id in holding and row.gone_at is None]
    said = _whole(room)
    named = [row for row in live if str(row.id) == room.strip()] or [
        row for row in live if said in {_whole(name) for name in [row.name, *row.names]}
    ]
    wanted = named or [row for row in live if matches(room, [row.name, *row.names])]
    if not wanted:
        return None
    return await _rows_shown(
        session, [*of_tool, Thing.place_id.in_([row.id for row in wanted])], now
    )


async def _things(session: AsyncSession, where: Sequence[Any]) -> list[ThingSeen]:
    return [shown for _row, shown in await _rows_shown(session, where)]


async def _rows_shown(
    session: AsyncSession, where: Sequence[Any], now: datetime | None = None
) -> list[tuple[Thing, ThingSeen]]:
    rows = (
        await session.execute(
            select(Thing, MadeTool.name, Place, Person.display_name)
            .join(MadeTool, MadeTool.id == Thing.tool_id)
            .outerjoin(Place, Place.id == Thing.place_id)
            .outerjoin(Person, Person.id == Thing.owner_person_id)
            .where(Thing.gone_at.is_(None), *where)
            .order_by(Place.name.nulls_last(), Thing.name.nulls_last(), Thing.source_id)
        )
    ).all()
    now = now or _utc_now()
    shown: list[tuple[Thing, ThingSeen]] = []
    for thing, tool_name, joined, owner in rows:
        # An outer join: a thing of no place has none, whatever the row's type says.
        place = cast(Place | None, joined)
        age = (
            None if thing.state_at is None else max(0, int((now - thing.state_at).total_seconds()))
        )
        word = thing.state.get("state") if thing.state else None
        shown.append(
            (
                thing,
                ThingSeen(
                    ref=f"{tool_name}:{thing.source_id}",
                    name=thing.name or thing.source_name,
                    place=place.name if place is not None else UNKNOWN_PLACE,
                    kind=thing.kind,
                    state=None if word is None else str(word),
                    age_s=age,
                    owner=owner,
                    # A name cleared in the house falls back to the source's label: its words.
                    named_by=thing_named_by(thing) if thing.name else "source",
                    place_named_by="household" if place is None else place_named_by(place),
                ),
            )
        )
    return shown


async def look(
    session: AsyncSession,
    *,
    words: str | None = None,
    place: str | None = None,
    kind: str | None = None,
    state: str | None = None,
    can: str | None = None,
    most: int = LOOK_MOST,
    now: datetime | None = None,
    tool_id: uuid.UUID | None = None,
    room: str | None = None,
) -> Looked:
    """The things that answer ``words`` (looked for in their names, given names, place, kind,
    identifier and the source's label, without telling accents or capitals apart) and the other
    filters. Nothing found is never an empty answer: the things with no place come (filtered by
    ``can`` and ``kind``), then the rest of the kind asked for, ``widened`` set. With ``tool_id``
    only the things (and places) of that tool are searched and told.

    ``room`` (what an act on a room reads) is a place by its id, or by its whole name or a name
    given to it, accents, capitals and small words aside, never a place whose name only contains
    the words: when no place of the things searched is named so, or several are, nothing is found
    and the places whose names hold the words (or are named so) are told, ``widened`` and ``fit``
    set, for Domo to pick; when none holds them, as a place nobody holds. ``place`` may be a
    place's id too. Places told are told apart when they share their name (``PlaceTold``)."""
    of_tool = [] if tool_id is None else [Thing.tool_id == tool_id]
    kinds = {row.kind: row.names for row in (await session.execute(select(WorldKind))).scalars()}
    place_rows = {row.id: row for row in (await session.execute(select(Place))).scalars()}
    # An act on a room reads that room's things alone (``_room_rows``): a big house is never read
    # whole for it; every other look reads the things searched.
    in_rooms = (
        None if room is None else await _room_rows(session, room, of_tool, place_rows.values(), now)
    )
    shown = in_rooms if in_rooms is not None else await _rows_shown(session, of_tool, now)

    def told(rows: Iterable[Place]) -> list[PlaceTold]:
        return _places_told(rows, place_rows.values(), shown)[:most]

    def labelled(looked: Looked) -> Looked:
        """``looked`` with the names of its places that a source wrote."""
        source = {row.name for row in place_rows.values() if place_named_by(row) == "source"}
        names = [one if isinstance(one, str) else one["name"] for one in looked.places]
        by_source = tuple(dict.fromkeys(name for name in names if name in source))
        return replace(looked, places_named_by_source=by_source)

    in_room: set[uuid.UUID] | None = None
    if room is not None:
        holding = {thing.place_id for thing, _seen in shown if thing.place_id is not None}
        live = sorted(
            (row for key, row in place_rows.items() if key in holding and row.gone_at is None),
            key=lambda row: row.name,
        )
        said = _whole(room)
        exact = [row for row in live if str(row.id) == room.strip()] or [
            row for row in live if said in {_whole(name) for name in [row.name, *row.names]}
        ]
        alike = exact if len(exact) > 1 else []
        if not exact:
            alike = [row for row in live if matches(room, [row.name, *row.names])]
        if alike:
            return labelled(Looked(things=[], places=told(alike), widened=True, more=0, fit=True))
        in_room = {row.id for row in exact}

    def fields(thing: Thing, seen: ThingSeen) -> list[str]:
        where = place_rows.get(thing.place_id) if thing.place_id else None
        return [
            thing.name or "", *thing.names, thing.source_name or "", thing.source_id, thing.kind,
            *kinds.get(thing.kind, []),
            *([where.name, *where.names] if where is not None else []),
        ]  # fmt: skip

    def passes(thing: Thing, seen: ThingSeen) -> bool:
        if can is not None and can not in thing.can:
            return False
        if kind is not None and not matches(kind, [thing.kind, *kinds.get(thing.kind, [])]):
            return False
        if state is not None and folded(state) != folded(seen.state or ""):
            return False
        if in_room is not None and thing.place_id not in in_room:
            return False
        if place is not None:
            where = place_rows.get(thing.place_id) if thing.place_id else None
            names = [where.name, *where.names] if where is not None else [UNKNOWN_PLACE]
            by_id = where is not None and str(where.id) == place.strip()
            if not by_id and not matches(place, names):
                return False
        return words is None or matches(words, fields(thing, seen))

    passed = [(thing, seen) for thing, seen in shown if passes(thing, seen)]
    found = [seen for _thing, seen in passed]
    widened = False
    asked = any(value is not None for value in (words, place, kind, state, can, room))
    if not found and asked:
        widened = True
        if room is not None:
            # What a miss widens to is the whole of the things searched, not the room's.
            shown = await _rows_shown(session, of_tool, now)

        def kept(thing: Thing) -> bool:
            if can is not None and can not in thing.can:
                return False
            return kind is None or matches(kind, [thing.kind, *kinds.get(thing.kind, [])])

        lost = [seen for thing, seen in shown if thing.place_id is None and kept(thing)]
        same_kind = [
            seen for thing, seen in shown
            if thing.place_id is not None and kind is not None and kept(thing)
        ]  # fmt: skip
        found = lost + same_kind
        if not found:
            # Nothing lost to offer: what can be done, then everything the house has.
            found = [seen for thing, seen in shown if can is None or can in thing.can]
            found = found or [seen for _thing, seen in shown]
    rows = [
        place_rows[thing.place_id]
        for thing, seen in passed
        if thing.place_id is not None
        and thing.place_id in place_rows
        and seen.place != UNKNOWN_PLACE
    ]
    if widened:
        rows = [
            row
            for row in place_rows.values()
            if row.gone_at is None and (tool_id is None or row.tool_id == tool_id)
        ]
    return labelled(
        Looked(
            things=found[:most],
            places=told(rows),
            widened=widened,
            more=max(0, len(found) - most),
        )
    )


def _places_told(
    rows: Iterable[Place], every: Iterable[Place], shown: Sequence[tuple[Thing, ThingSeen]]
) -> list[PlaceTold]:
    """``rows`` as they are told, each once, in order: by name, or, when another live place of
    ``every`` has the very same name (folded), with its id and a thing ``shown`` in it."""
    named: dict[str, int] = {}
    for row in every:
        if row.gone_at is None:
            named[folded(row.name)] = named.get(folded(row.name), 0) + 1
    result: list[PlaceTold] = []
    done: set[uuid.UUID] = set()
    for row in rows:
        if row.id in done:
            continue
        done.add(row.id)
        if named.get(folded(row.name), 0) < 2:
            result.append(row.name)
            continue
        one = {"name": row.name, "id": str(row.id)}
        holds = next(
            (seen.name for thing, seen in shown if thing.place_id == row.id and seen.name), None
        )
        if holds:
            one["holds"] = holds
        result.append(one)
    return result


def _whole(name: str) -> str:
    """A place's name as a whole, compared: its words that count, folded (``match.words_of``),
    or the name folded when it has none."""
    return " ".join(words_of(name)) or folded(name)


# --- what Domo or a person corrects ---------------------------------------------------------


def _names_kept(
    names: Sequence[str], added: Sequence[str] | None, dropped: Sequence[str] | None
) -> list[str]:
    """``names`` with ``added`` put after them (one already there, accents and capitals aside, is
    not put twice) and ``dropped`` taken out: giving names never drops one a person gave, and a
    wrong one is dropped on its own."""
    kept = list(names)
    for given in added or ():
        given = given.strip()
        if given and folded(given) not in {folded(one) for one in kept}:
            kept.append(given)
    gone = {folded(one) for one in dropped or () if one.strip()}
    return [one for one in kept if folded(one) not in gone]


def _lock(row: Place | Thing, field: str) -> None:
    if field not in row.pinned:
        row.pinned = [*row.pinned, field]


async def _place_named(
    session: AsyncSession, name: str, *, make: bool, now: datetime
) -> Place | None:
    """The live place called ``name`` (or a given name of it, or with this identifier); made, as
    a place of no tool, when ``make``."""
    try:
        by_id = await session.get(Place, uuid.UUID(name))
    except ValueError:
        by_id = None
    if by_id is not None:
        return by_id
    wanted = folded(name)
    rows = (
        await session.execute(
            select(Place).where(Place.gone_at.is_(None)).order_by(Place.created_at)
        )
    ).scalars()
    candidates = list(rows)
    for row in candidates:
        if folded(row.name) == wanted:
            return row
    for row in candidates:
        if wanted in {folded(given) for given in row.names}:
            return row
    if not make:
        return None
    row = Place(name=name.strip(), tool_id=None, names=[], pinned=[], changed_at=now)
    session.add(row)
    await session.flush()
    return row


async def set_thing(
    session: AsyncSession,
    ref: str,
    *,
    name: str | None = None,
    names: list[str] | None = None,
    drop_names: list[str] | None = None,
    place: str | None = None,
    owner: uuid.UUID | Literal["house"] | None = None,
    by_hand: bool | Literal["kind"] | None = None,
    danger: Danger | Literal["kind"] | None = None,
    why: str | None = None,
    by: str,
    now: datetime,
) -> ThingSeen:
    """Corrects a thing, given by its ``ref``: what is set is pinned, so a later sync keeps it.
    ``place`` is a place by name (made, as a place of no tool, when it does not exist); ``owner``
    a person's id, or ``"house"``; ``by_hand`` and ``danger`` its two marks (``access.marks``;
    ``"kind"``: back to its kind's). ``by`` is who corrects (the caller's record: the world keeps
    the correction, not the author). A tool never calls this: only a person or the assistant
    corrects the world (``tools.world_tools``)."""
    tool_name, _, source_id = ref.partition(":")
    thing = (
        await session.execute(
            select(Thing)
            .join(MadeTool, MadeTool.id == Thing.tool_id)
            .where(
                MadeTool.name == tool_name,
                MadeTool.state != "removed",
                Thing.source_id == source_id,
            )
        )
    ).scalar_one_or_none()
    if thing is None:
        raise NoSuchThing(ref)
    if name is not None:
        thing.name = name.strip() or None
        _lock(thing, "name")
    if names is not None or drop_names is not None:
        thing.names = _names_kept(thing.names, names, drop_names)
        _lock(thing, "names")
    if place is not None:
        row = await _place_named(session, place, make=True, now=now)
        assert row is not None
        thing.place_id = row.id
        _lock(thing, "place")
    if owner is not None:
        thing.owner_person_id = None if owner == "house" else owner
        _lock(thing, "owner")
    if by_hand is not None:
        thing.by_hand = None if by_hand == "kind" else by_hand
    if danger is not None:
        # The words of why go with the mark they explain, never alone (review W3): a mark taken
        # away or changed takes them too, the same mark again with none keeps them.
        thing.danger_why = _why_kept(thing.harms_or_opens, thing.danger_why, danger, why)
        thing.harms_or_opens = None if danger == "kind" else danger
    thing.changed_at = now
    await session.flush()
    [shown] = [
        seen
        for row, seen in await _rows_shown(session, [Thing.id == thing.id])
        if row.id == thing.id
    ]
    return shown


async def set_place(
    session: AsyncSession,
    name_or_id: str,
    *,
    name: str | None = None,
    names: list[str] | None = None,
    drop_names: list[str] | None = None,
    parent: str | None = None,
    owner: uuid.UUID | Literal["house"] | None = None,
    by: str,
    now: datetime,
) -> Place:
    """Corrects a place, given by its name or identifier: what is set is pinned. ``owner``: whose
    room it is, a person's id, or ``"house"`` (a common room)."""
    row = await _place_named(session, name_or_id, make=False, now=now)
    if row is None:
        raise NoSuchPlace(name_or_id)
    if name is not None:
        row.name = name.strip()
        _lock(row, "name")
    if names is not None or drop_names is not None:
        row.names = _names_kept(row.names, names, drop_names)
        _lock(row, "names")
    if parent is not None:
        above = await _place_named(session, parent, make=True, now=now)
        assert above is not None
        row.parent_id = above.id if above.id != row.id else None
        _lock(row, "parent")
    if owner is not None:
        row.owner_person_id = None if owner == "house" else owner
    row.changed_at = now
    await session.flush()
    return row


class StartNotLoosened(Exception):
    """A whole kind of the code's starting list made less dangerous: it is loosened thing by thing
    only (design of step 3, part 3.7)."""


def _why(text: str | None) -> str | None:
    return None if text is None or not text.strip() else text.strip()[:WHY_MOST]


def _why_kept(
    mark: str | None, kept: str | None, danger: Danger | Literal["kind"], why: str | None
) -> str | None:
    """The words of why after ``danger`` is set over ``mark``: none on no mark; the words given;
    else those kept when the mark is the same."""
    if danger in ("kind", "no"):
        return None
    if why is not None:
        return _why(why)
    return kept if mark == danger else None


async def set_kind(
    session: AsyncSession,
    kind: str,
    names: list[str] | None,
    now: datetime,
    drop_names: list[str] | None = None,
    *,
    danger: Danger | Literal["kind"] | None = None,
    why: str | None = None,
) -> WorldKind:
    """What the household says of a kind of thing: the names people give it (what a search for
    them finds), ``names`` added to those it has, ``drop_names`` taken out; its mark (``danger``,
    over the code's: ``"kind"`` takes it away) and a few words of why. ``StartNotLoosened`` when
    the mark would lower a kind of the code's starting list."""
    if danger is not None and danger != "kind" and kind_loosens_the_start(kind, danger):
        raise StartNotLoosened(kind)
    row = await session.get(WorldKind, kind)
    given = _names_kept([] if row is None else row.names, names, drop_names)
    if row is None:
        row = WorldKind(kind=kind, names=given, changed_at=now)
        session.add(row)
    else:
        row.names, row.changed_at = given, now
    if danger is not None:
        row.danger_why = _why_kept(row.harms_or_opens, row.danger_why, danger, why)
        row.harms_or_opens = None if danger == "kind" else danger
    await session.flush()
    return row


async def set_microphone(
    session: AsyncSession, microphone: str, place: str, now: datetime
) -> Place:
    """The microphone ``microphone`` (a page's id for it) is in ``place``, named as people say it
    (made, as a place of no tool, when it is new)."""
    row = await _place_named(session, place, make=True, now=now)
    assert row is not None
    kept = await session.get(MicrophonePlace, microphone)
    if kept is None:
        session.add(MicrophonePlace(microphone=microphone, place_id=row.id, set_at=now))
    else:
        kept.place_id, kept.set_at = row.id, now
    await session.flush()
    return row


async def microphone_place(session: AsyncSession, microphone: str) -> str | None:
    """The name of the place of ``microphone``; ``None`` when nobody placed it."""
    return await session.scalar(
        select(Place.name)
        .join(MicrophonePlace, MicrophonePlace.place_id == Place.id)
        .where(MicrophonePlace.microphone == microphone)
    )


# How sure a presence a microphone heard is, by how sure the house is of the voice
# (``conversation.speaker.standing``): an unknown voice says nobody is there.
HEARD_SURE: Final = {"sure": 0.9, "unsure": 0.5}


async def heard_at(
    session: AsyncSession,
    microphone: str,
    person_id: uuid.UUID | None,
    standing: str,
    now: datetime,
) -> str | None:
    """The name of the place of ``microphone`` (``None``: nobody placed it); and, when a known
    person was heard there (``standing`` sure or unsure), that person is in it (presence
    ``microphone``, as sure as ``HEARD_SURE`` says)."""
    row = await session.scalar(
        select(Place)
        .join(MicrophonePlace, MicrophonePlace.place_id == Place.id)
        .where(MicrophonePlace.microphone == microphone)
    )
    if row is None:
        return None
    sure = HEARD_SURE.get(standing)
    if person_id is not None and sure is not None:
        await _be_in(session, person_id, row.id, "microphone", sure, None, now)
    return row.name


async def forget_presence_of(session: AsyncSession, person_id: uuid.UUID) -> None:
    """Drops a person's presence rows (the cascade of their removal does the same)."""
    await session.execute(delete(Presence).where(Presence.person_id == person_id))


__all__ = [
    "AROUND_MOST", "Applied", "Around", "Looked", "NoSuchPlace", "NoSuchThing", "PresenceSeen",
    "Seen", "SeenPlace", "ThingSeen", "UNKNOWN_PLACE", "apply", "around", "heard_at", "here",
    "look",
    "microphone_place", "set_kind", "set_microphone", "set_place", "set_thing", "sync_begin",
    "sync_end",
]  # fmt: skip
