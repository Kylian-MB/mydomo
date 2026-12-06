"""What a tool's program says to the world with ``domo.world(request)`` (0.18.0, spec 3.5), read
and done: ``read`` turns the request into what it asks, ``do`` answers it through ``world.service``
with the tool's own id, so that no request can name a thing of another tool: the rows written and
read are those of ``tool_id`` alone.

A request is an object whose ``do`` is one of:

* ``look`` with ``words``, ``place``, ``kind``, ``state``, ``can``, ``room`` (all optional text)
  and ``most`` (a whole number up to ``MOST_ITEMS``): this tool's things that answer, as
  ``service.look`` finds them, each with its ``id`` (its identifier in the tool's source);
  ``room`` is a place by its id or its whole name only (an act on a room), else the places to
  pick from (``fit`` set when they are those the words fit, not every place); a place that
  shares its name with another is told with its ``id`` (and a thing it ``holds``);
* ``sync_begin`` and ``sync_end`` (answers ``{"gone": n}``): a sync of this tool's things;
* ``put`` with ``places`` (``id``, ``name``, ``parent``), ``things`` (``id``, ``name``, ``kind``,
  ``place``, ``state``, ``can``, ``source_name``, ``at``: when its state took effect by the
  source's clock), ``states`` (``id``, ``state``, ``at``) and
  ``presence`` (``person``, ``place``, ``thing``, ``sure``, ``source``: kept as the house's,
  ``house_system``, below ``CONFIDENT``), each a list of
  ``MOST_ITEMS`` at most (the tool sends a big house in pieces), and ``left``: the identifiers of
  this tool's things that no longer sense anyone (a motion sensor turned off, 0.18.0): the
  presence of someone they put in their place ends (answered as ``left``, the presences ended).

What is not right is refused with a reason: ``not_valid`` (a form, an unknown ``do``, a
malformed item, a person who does not exist) or ``too_big`` (a list of more than ``MOST_ITEMS``);
nothing is written then. What the tool says is data: nothing here judges it."""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final, cast

from domo_common.sandbox_api import JsonObject
from pydantic import JsonValue
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.accounts.models import Person
from domo_core.world import service
from domo_core.world.models import Presence, Thing
from domo_core.world.service import CONFIDENT, PRESENCE_SOURCES, PresenceSeen, Seen, SeenPlace

# The most items of one list of a ``put``: past it the tool sends in pieces.
MOST_ITEMS: Final = 300
MOST_TEXT: Final = 300
MOST_CAN: Final = 50
# What a program says of someone's presence is the house's, never a person's word nor a
# microphone's (a tool may be fed outside content), and never confident (``service.CONFIDENT``):
# it neither ends a sure voice's presence elsewhere nor resists one.
HOUSE_SOURCE: Final = "house_system"
SURE_AT_MOST: Final = round(CONFIDENT - 0.05, 2)
_LOOK_KEYS: Final = ("words", "place", "kind", "state", "can", "room")


class WorldNotRight(ValueError):
    """What a program asked of the world is not right: ``reason`` is the code of the refusal and
    ``detail`` says what, never a value of it."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


def _wrong(detail: str) -> WorldNotRight:
    return WorldNotRight("not_valid", detail)


@dataclass(frozen=True)
class Look:
    filters: Mapping[str, str | None]
    most: int | None


@dataclass(frozen=True)
class SyncBegin:
    pass


@dataclass(frozen=True)
class SyncEnd:
    pass


@dataclass(frozen=True)
class Put:
    places: list[SeenPlace] = field(default_factory=lambda: list[SeenPlace]())
    things: list[Seen] = field(default_factory=lambda: list[Seen]())
    states: list[tuple[str, dict[str, Any], datetime | None]] = field(
        default_factory=lambda: list[tuple[str, dict[str, Any], datetime | None]]()
    )
    presence: list[PresenceSeen] = field(default_factory=lambda: list[PresenceSeen]())
    left: list[str] = field(default_factory=lambda: list[str]())


type WorldRequest = Look | SyncBegin | SyncEnd | Put


def _only(item: Mapping[str, Any], what: str, needs: set[str], may: set[str]) -> None:
    if not needs <= set(item) or not set(item) <= may:
        raise _wrong(
            f"a {what} needs {', '.join(sorted(needs))} and takes only {', '.join(sorted(may))}"
        )


def _text(value: Any, what: str, *, empty: bool = False) -> str:
    if not isinstance(value, str) or len(value) > MOST_TEXT or (not value and not empty):
        raise _wrong(f"{what} is text of 1 to {MOST_TEXT} characters")
    return value


def _maybe(value: Any, what: str) -> str | None:
    return None if value is None else _text(value, what)


def _items(value: Any, what: str) -> list[Mapping[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise _wrong(f"{what} is a list")
    items = cast(list[object], value)
    if len(items) > MOST_ITEMS:
        raise WorldNotRight(
            "too_big", f"{what} is {MOST_ITEMS} items at most: send a big list in pieces"
        )
    for one in items:
        if not isinstance(one, dict):
            raise _wrong(f"each of {what} is an object")
    # Each one is an object of the JSON line, its keys texts.
    return cast(list[Mapping[str, Any]], items)


def _place(item: Mapping[str, Any]) -> SeenPlace:
    _only(item, "place", {"id", "name"}, {"id", "name", "parent"})
    return SeenPlace(
        source_id=_text(item["id"], "a place's id"),
        name=_text(item["name"], "a place's name"),
        parent_source_id=_maybe(item.get("parent"), "a place's parent"),
    )


def _thing(item: Mapping[str, Any]) -> Seen:
    _only(
        item, "thing", {"id", "kind"},
        {"id", "name", "kind", "place", "state", "can", "source_name", "at"},
    )  # fmt: skip
    given: object = item.get("can", [])
    can = cast(list[object], given) if isinstance(given, list) else None
    if (
        can is None
        or len(can) > MOST_CAN
        or not all(isinstance(one, str) and 0 < len(one) <= 100 for one in can)
    ):
        raise _wrong(f"can is a list of {MOST_CAN} names at most")
    state: object = item.get("state")
    if state is not None and not isinstance(state, dict):
        raise _wrong("a thing's state is an object")
    return Seen(
        source_id=_text(item["id"], "a thing's id"),
        name=_maybe(item.get("name"), "a thing's name"),
        kind=_text(item["kind"], "a thing's kind"),
        place_source_id=_maybe(item.get("place"), "a thing's place"),
        state=cast(dict[str, Any] | None, state),
        can=[str(one) for one in can],
        source_name=_maybe(item.get("source_name"), "a thing's source_name"),
        state_at=_moment(item.get("at")),
    )


def _moment(value: Any) -> datetime | None:
    if value is None:
        return None
    try:
        at = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        at = None
    if at is None or at.tzinfo is None:
        raise _wrong("at is an ISO date and time with its offset")
    return at.astimezone(UTC)


def _state(item: Mapping[str, Any]) -> tuple[str, dict[str, Any], datetime | None]:
    _only(item, "state", {"id", "state"}, {"id", "state", "at"})
    state: object = item["state"]
    if not isinstance(state, dict):
        raise _wrong("a state is an object")
    return _text(item["id"], "a state's id"), cast(dict[str, Any], state), _moment(item.get("at"))


def _presence(item: Mapping[str, Any]) -> PresenceSeen:
    _only(item, "presence", {"source"}, {"person", "place", "thing", "sure", "source"})
    person = item.get("person")
    if person is not None:
        try:
            person = str(uuid.UUID(_text(person, "a presence's person")))
        except ValueError:
            raise _wrong("a presence's person is the id of a person") from None
    sure = item.get("sure", 1)
    if isinstance(sure, bool) or not isinstance(sure, int | float):
        raise _wrong("sure is a number from 0 to 1")
    source = item["source"]
    if source not in PRESENCE_SOURCES:
        raise _wrong(f"a presence's source is one of {', '.join(PRESENCE_SOURCES)}")
    return PresenceSeen(
        person=person,
        place_source_id=_maybe(item.get("place"), "a presence's place"),
        thing_source_id=_maybe(item.get("thing"), "a presence's thing"),
        sure=min(float(sure), SURE_AT_MOST),
        source=HOUSE_SOURCE,
    )


def _left(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise _wrong("left is a list")
    left = cast(list[object], value)
    if len(left) > MOST_ITEMS:
        raise WorldNotRight(
            "too_big", f"left is {MOST_ITEMS} items at most: send a big list in pieces"
        )
    return [_text(one, "each of left") for one in left]


def read(request: JsonObject) -> WorldRequest:
    """What ``request`` asks. Raises ``WorldNotRight`` when it is not right."""
    do = request.get("do")
    match do:
        case "look":
            _only(request, "look", {"do"}, {"do", "most", *_LOOK_KEYS})
            most = request.get("most")
            if most is not None and (
                isinstance(most, bool) or not isinstance(most, int) or not 1 <= most <= MOST_ITEMS
            ):
                raise _wrong(f"most is a whole number from 1 to {MOST_ITEMS}")
            filters = {key: _maybe(request.get(key), key) for key in _LOOK_KEYS}
            return Look(filters, most)
        case "sync_begin" | "sync_end":
            _only(request, str(do), {"do"}, {"do"})
            return SyncBegin() if do == "sync_begin" else SyncEnd()
        case "put":
            _only(request, "put", {"do"}, {"do", "places", "things", "states", "presence", "left"})
            return Put(
                places=[_place(one) for one in _items(request.get("places"), "places")],
                things=[_thing(one) for one in _items(request.get("things"), "things")],
                states=[_state(one) for one in _items(request.get("states"), "states")],
                presence=[_presence(one) for one in _items(request.get("presence"), "presence")],
                left=_left(request.get("left")),
            )
        case _:
            raise _wrong("do is one of look, sync_begin, put, sync_end")


async def do(
    session: AsyncSession, tool_id: uuid.UUID, asked: WorldRequest, now: datetime
) -> JsonObject:
    """The answer to ``asked`` for the tool ``tool_id``: written or read in ``session``, which
    the caller commits (a refusal leaves nothing to commit: ``WorldNotRight`` is raised before
    any write)."""
    match asked:
        case Look():
            kwargs: dict[str, Any] = {} if asked.most is None else {"most": asked.most}
            looked = await service.look(
                session, **asked.filters, tool_id=tool_id, now=now, **kwargs
            )
            return {
                "things": [
                    {
                        "id": one.ref.partition(":")[2],
                        "name": one.name,
                        "place": one.place,
                        "kind": one.kind,
                        "state": one.state,
                        "age_s": one.age_s,
                        "owner": one.owner,
                    }
                    for one in looked.things
                ],
                "places": cast(list[JsonValue], list(looked.places)),
                "widened": looked.widened,
                "more": looked.more,
                **({"fit": True} if looked.fit else {}),
            }
        case SyncBegin():
            await service.sync_begin(session, tool_id, now)
            return {"begun": True}
        case SyncEnd():
            return {"gone": await service.sync_end(session, tool_id, now)}
        case Put():
            await _persons_exist(session, asked.presence)
            applied = await service.apply(
                session,
                tool_id,
                places=asked.places,
                things=asked.things,
                states=[(one, state, at or now) for one, state, at in asked.states],
                presence=asked.presence,
                now=now,
            )
            answer: JsonObject = {
                "places": applied.places,
                "things": applied.things,
                "states": applied.states,
                "presence": applied.presence,
            }
            if asked.left:
                answer["left"] = await _nobody_left(session, tool_id, asked.left, now)
            return answer


async def _persons_exist(session: AsyncSession, seen: list[PresenceSeen]) -> None:
    """A presence names a person of the house: one who does not exist is not right."""
    wanted = {uuid.UUID(one.person) for one in seen if one.person is not None}
    if not wanted:
        return
    found = set((await session.scalars(select(Person.id).where(Person.id.in_(wanted)))).all())
    if wanted - found:
        raise _wrong("a presence names a person who does not exist")


async def _nobody_left(
    session: AsyncSession, tool_id: uuid.UUID, source_ids: list[str], now: datetime
) -> int:
    """The open presences of someone (no person) that the things ``source_ids`` of the tool
    ``tool_id`` put in their place end at ``now``: they sense nobody any more. How many ended."""
    things = await session.scalars(
        select(Thing.id).where(Thing.tool_id == tool_id, Thing.source_id.in_(set(source_ids)))
    )
    details = [str(one) for one in things.all()]
    if not details:
        return 0
    ended = await session.execute(
        update(Presence)
        .where(
            Presence.person_id.is_(None),
            Presence.until.is_(None),
            Presence.detail.in_(details),
        )
        .values(until=now)
        .returning(Presence.id)
    )
    return len(ended.all())
