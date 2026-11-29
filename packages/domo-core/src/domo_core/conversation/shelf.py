"""The shelf of a conversation: what was set aside there lately, and what it did lately.

A result too big to read whole is kept aside for a while instead of sitting in every round of the
conversation (``Shelf``): the model is given its shape and an id, and looks in it by need. Beside
it, and apart from it, a conversation remembers for the same while two things it did (``Recent``):
the families of tools it opened, and a raise of his thinking that could not hold at once and is
for his next request (``llm.picker.ModelPicker.think_more``).

One process: all of it is in its memory (``Shelves``, ``app.state.shelves``), like the messages
kept while a turn runs (``conversation.kept``). It is never written and never logged: a result may
hold anything a program gave back. After a restart, or once its time is over
(``CoreSettings.shelf_minutes``, counted from when the result was kept: looking does not make it
younger), a result is gone and is read again. The oldest result leaves when a conversation holds
more than ``most``, or the process more than ``most_bytes`` in all.

Who may be given a shelf is decided where a turn is prepared (``conversation.prepare``): someone
heard at a page signed in as another person has none, so nothing of the page's person is listed or
opened where someone else hears. Each result keeps whose turn kept it and under which type of
action, so that it is given back only to that person while that type is still theirs, and what
its launch told of its text (``kind``, ``source``), so that a look marks the turn as the launch
did.

What is set aside (``set_aside``, called by the turn once a call's action is stored whole): only
what a program gave back, a tool he made or a program he ran by hand
(``tools.context.brings_outside_text``), above the bound of what a model reads at once
(``CoreSettings.result_tokens``). The results of the code's own tools are bounded by the code
and stay as they are. The model is given the result's shape (``shape_of``), its id and how it
starts, and looks in it with ``shelf_look`` (``tools.shelf_tools``). It is a way round a bound,
never a refusal: anything kept can be read whole, piece by piece.

With the shape, and only under the result's source mark (``from``), the model is told the small
sets of values of the result's list (``values_of``): the fields that hold few distinct values,
each value with how many items have it, and how the texts of a field begin when those starts
are few. It is what lets one look ask for "the things of this kind in this state" instead of a
first look to learn what the fields hold. Bounded and cut like the rest.
"""

import itertools
import json
import re
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any, Final, cast
from uuid import UUID

from domo_core.chat.agent import ActionRecord
from domo_core.llm.costs import CHARS_PER_TOKEN, estimate_tokens
from domo_core.llm.types import Effort
from domo_core.tools.context import OutsideKind, OutsideSource, brings_outside_text

# A value as JSON holds it: an object, a list, a text, a number, a boolean or nothing.
JsonValue = Any

# How many results a conversation keeps aside at most, and how many bytes the process in all.
MOST_KEPT: Final = 8
MOST_BYTES: Final = 64 * 2**20

# The shape of a result: how deep it tells objects and lists, how many items of a list it reads
# for their keys, how many keys of an object it names, and how long it may be as JSON (deeper
# parts are left out until it fits).
SHAPE_DEPTH: Final = 3
_SHAPE_ITEMS: Final = 50
_SHAPE_KEYS: Final = 40
_SHAPE_KEY_CHARS: Final = 60
_SHAPE_CHARS: Final = 1200
_DEEPER: Final = "…"
# How much of a result's start is told with its shape, in characters of its JSON text.
START_CHARS: Final = 400
# What the model is told with a result set aside. The minutes are the setting's.
_HOW: Final = (
    "too big to read whole: look in it with shelf_look (where, contains, fields, offset, "
    "limit); where takes several fields in one look, each with its value or "
    '{{"starts": "how its text begins"}}; kept about {minutes} minutes'
)
# How deep a list is looked for in a result when nothing names one.
LIST_DEPTH: Final = 2
# The small sets of values of a list: how many of its items are read for them, how many fields
# are told, how many distinct values (or starts) a field may hold to be told, how long a value
# told may be, and how long the whole may be as JSON (the last fields are left out until it
# fits).
_VALUES_ITEMS: Final = 5000
_VALUES_FIELDS: Final = 8
_VALUES_KINDS: Final = 24
_VALUE_CHARS: Final = 40
_VALUES_CHARS: Final = 500
# The first whole number too long to tell: one digit more than a value's characters.
_LONGEST_NUMBER: Final = 10**_VALUE_CHARS
# How a text begins: its letters and digits up to the first sign that is neither, that sign
# included (``switch.`` of ``switch.kitchen``).
_START_OF_A_TEXT: Final = re.compile(r"[A-Za-z0-9]+[^A-Za-z0-9]")


def key_told(name: object) -> str:
    """A key of a result as it is told: its first characters (a key is the program's own
    text, and is never told at length)."""
    text = str(name)
    return text if len(text) <= _SHAPE_KEY_CHARS else f"{text[:_SHAPE_KEY_CHARS]}{_DEEPER}"


def shape_of(value: JsonValue, depth: int = SHAPE_DEPTH) -> JsonValue:
    """The shape of ``value``, never its content: an object is its keys with the shape of each
    value (the first ``_SHAPE_KEYS`` of them, then how many more), a list is its length, the
    shape of its first item and, when its items are objects, the keys of its first
    ``_SHAPE_ITEMS`` items; a text is its length, a number, a boolean or nothing its JSON type.
    An object or a list deeper than ``depth`` is left as ``"…"``."""
    if isinstance(value, str):
        return f"text({len(value)})"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "number"
    if value is None:
        return "null"
    if depth <= 0:
        return _DEEPER
    if isinstance(value, dict):
        items = list(cast(dict[object, JsonValue], value).items())
        shape: dict[str, JsonValue] = {
            key_told(name): shape_of(inner, depth - 1) for name, inner in items[:_SHAPE_KEYS]
        }
        if len(items) > _SHAPE_KEYS:
            shape[_DEEPER] = f"{len(items) - _SHAPE_KEYS} more keys"
        return shape
    if isinstance(value, list | tuple):
        listed = cast(list[JsonValue], value)
        told: dict[str, JsonValue] = {"list": len(listed)}
        if listed:
            told["of"] = shape_of(listed[0], depth - 1)
        keys: dict[str, None] = {}
        for item in listed[:_SHAPE_ITEMS]:
            if isinstance(item, dict):
                keys.update(dict.fromkeys(key_told(name) for name in cast(dict[object, Any], item)))
        if keys:
            told["keys"] = list(keys)[:_SHAPE_KEYS]
        return told
    return _DEEPER


def largest_list(value: JsonValue, depth: int = LIST_DEPTH) -> tuple[str, list[JsonValue]] | None:
    """The largest list of ``value`` at most ``depth`` objects down, with the keys that name it
    as they are told (the first one met among the largest): each key cut as the keys of a shape
    are (``key_told``), since a key is the program's own text."""
    best: tuple[str, list[JsonValue]] | None = None
    if not isinstance(value, dict):
        return None
    for name, inner in cast(dict[str, JsonValue], value).items():
        found: tuple[str, list[JsonValue]] | None = None
        if isinstance(inner, list):
            found = (key_told(name), cast(list[JsonValue], inner))
        elif depth > 1:
            below = largest_list(inner, depth - 1)
            if below is not None:
                found = (f"{key_told(name)}.{below[0]}", below[1])
        if found is not None and (best is None or len(found[1]) > len(best[1])):
            best = found
    return best


# A field's values counted: each with its JSON type beside it, so that ``True`` is never ``1``.
_Counted = Counter[tuple[str, JsonValue]]
# What is told of a field: each value (or start) with how many items have it, the most usual
# first.
Told = dict[str, list[list[JsonValue]]]


def _most_usual(counted: "Counter[Any]") -> list[tuple[Any, int]]:
    """The values of ``counted`` with their counts, the most usual first, then as first met."""
    return sorted(counted.items(), key=lambda pair: -pair[1])


def _told_as_it_is(value: JsonValue) -> bool:
    """Whether ``value`` is plain and short enough to be told whole: nothing, a boolean, a
    number (a whole one of ``_VALUE_CHARS`` digits at most) or a text of ``_VALUE_CHARS``
    characters at most."""
    if value is None or isinstance(value, bool | float):
        return True
    if isinstance(value, int):
        return abs(value) < _LONGEST_NUMBER
    return isinstance(value, str) and len(value) <= _VALUE_CHARS


def values_of(items: list[JsonValue]) -> tuple[Told, Told]:
    """The small sets of values of the objects of ``items`` (its first ``_VALUES_ITEMS``), and
    how the texts of their other fields begin.

    The first: per field whose values are all short and plain (a text of ``_VALUE_CHARS``
    characters at most, a number, a boolean, nothing) and number ``_VALUES_KINDS`` distinct at
    most, each value with how many items have it. The second: per field of texts that is no
    such set, the starts of its texts (``_START_OF_A_TEXT``) with how many items begin so, when
    every text has one and they number ``_VALUES_KINDS`` at most. A key longer than a shape
    tells is left out; ``_VALUES_FIELDS`` fields at most each, and the whole ``_VALUES_CHARS``
    characters at most as JSON: the last fields go first. This is content of the result: the
    caller tells it only under the result's source mark.

    The work is bounded as what is told is: of an item its first ``_SHAPE_KEYS`` keys are read,
    of a text its first ``_VALUE_CHARS`` characters and one more, and a whole number of more
    than ``_VALUE_CHARS`` digits is no value to tell, as a longer text is none (its field is
    left out, never the others with it)."""
    values: dict[str, _Counted] = {}
    starts: dict[str, Counter[str]] = {}
    not_a_set: set[str] = set()
    no_start: set[str] = set()
    for item in items[:_VALUES_ITEMS]:
        if not isinstance(item, dict):
            continue
        fields = cast(dict[object, JsonValue], item).items()
        for name, inner in itertools.islice(fields, _SHAPE_KEYS):
            if not isinstance(name, str) or len(name) > _SHAPE_KEY_CHARS:
                continue
            if name not in values and len(values) >= _SHAPE_KEYS:
                continue
            counted = values.setdefault(name, Counter())
            begun = starts.setdefault(name, Counter())
            if not _told_as_it_is(inner):
                not_a_set.add(name)
            elif name not in not_a_set:
                counted[(type(inner).__name__, inner)] += 1
                if len(counted) > _VALUES_KINDS:
                    not_a_set.add(name)
                    counted.clear()
            if name in no_start:
                continue
            # Its first characters are enough to know how it begins, or that its start is too
            # long to tell.
            start = (
                _START_OF_A_TEXT.match(inner[: _VALUE_CHARS + 1])
                if isinstance(inner, str)
                else None
            )
            if start is None or len(start.group()) > _VALUE_CHARS:
                no_start.add(name)
                begun.clear()
            else:
                begun[start.group()] += 1
                if len(begun) > _VALUES_KINDS:
                    no_start.add(name)
                    begun.clear()
    told_values: Told = {
        name: [[value, count] for (_, value), count in _most_usual(counted)]
        for name, counted in values.items()
        if name not in not_a_set and counted
    }
    told_starts: Told = {
        name: [[start, count] for start, count in _most_usual(begun)]
        for name, begun in starts.items()
        if name in not_a_set and name not in no_start and begun
    }
    told_values = dict(list(told_values.items())[:_VALUES_FIELDS])
    told_starts = dict(list(told_starts.items())[:_VALUES_FIELDS])
    while told_values or told_starts:
        whole = json.dumps({"values": told_values, "starts": told_starts}, ensure_ascii=False)
        if len(whole) <= _VALUES_CHARS:
            break
        (told_starts or told_values).popitem()
    return told_values, told_starts


def _shape_that_fits(value: JsonValue) -> JsonValue:
    """The deepest shape of ``value`` that stays short as JSON."""
    for depth in range(SHAPE_DEPTH, 0, -1):
        shape = shape_of(value, depth)
        if len(json.dumps(shape, ensure_ascii=False)) <= _SHAPE_CHARS:
            return shape
    return _DEEPER


def set_aside(
    record: ActionRecord,
    shelf: "Shelf | None",
    *,
    most_tokens: int,
    now: datetime,
    person_id: UUID,
    kind: OutsideKind,
    source: OutsideSource | None = None,
) -> ActionRecord:
    """``record`` as the model is given it: unchanged when there is no shelf, when its type
    brings no program's text (``brings_outside_text``: only what a tool he made or a program run
    by hand gave back is set aside), or when what it gave weighs ``most_tokens`` at most by the
    project's estimate. Otherwise the whole result is kept on ``shelf`` (with the record's tool
    and type, the person of the turn, and what the launch told of its text: ``kind``,
    ``source``) and the model reads its status, what speaks in it (``from``, as it was), and
    under ``kept_aside`` its id, its weight, its shape, how it starts and how to look in it;
    and, only when the result carries its source mark (``from``), the small sets of values of
    its largest list (``values_of``: ``values``, ``starts``)."""
    if shelf is None or not brings_outside_text(record.action_type or ""):
        return record
    whole = record.model_result
    text = json.dumps(whole, ensure_ascii=False)
    tokens = estimate_tokens(len(text))
    if tokens <= most_tokens:
        return record
    # The value is kept as it is, not copied: from here the record holds another object, the
    # action was stored before, and whoever looks in it builds new lists and never writes in it
    # (``tools.shelf_tools``). A copy would hold a whole house twice for nothing.
    kept = shelf.keep(
        whole,
        tool=record.tool_name,
        action_type=record.action_type or "",
        person_id=person_id,
        kind=kind,
        source=source,
        now=now,
    )
    told: dict[str, JsonValue] = {
        "status": whole.get("status", record.status),
        "kept_aside": {
            "id": kept.id,
            "tokens": tokens,
            "shape": _shape_that_fits(whole),
            "start": text[:START_CHARS],
            "how": _HOW.format(minutes=shelf.minutes),
        },
    }
    if "from" in whole:
        told["from"] = whole["from"]
        # What its fields hold is the program's text: told under that mark, never without it.
        found = largest_list(whole)
        values, starts = ({}, {}) if found is None else values_of(found[1])
        if values:
            told["kept_aside"]["values"] = values
        if starts:
            told["kept_aside"]["starts"] = starts
    return replace(record, model_result=told)


@dataclass(frozen=True)
class Kept:
    """A result kept aside: its id on its shelf (``r1``, ``r2``, ...), the tool that gave it and
    the type of action it was launched under, whose turn kept it, the whole value, how many
    tokens it is taken to weigh (``llm.costs.estimate_tokens``), when it was kept, and what its
    launch told of its text (``kind``, ``source``)."""

    id: str
    tool: str
    action_type: str
    person_id: UUID
    # Never in a representation: a result may hold anything a program gave back.
    value: JsonValue = field(repr=False)
    tokens: int
    kept_at: datetime
    kind: OutsideKind
    source: OutsideSource | None


@dataclass
class _Entry:
    kept: Kept
    size: int


class Shelf:
    """The results kept aside in one conversation, and nothing else."""

    def __init__(self, shelves: "Shelves") -> None:
        self._shelves = shelves
        self._entries: dict[str, _Entry] = {}
        # Ids are never used again, whatever left the shelf.
        self._next = 1

    @property
    def minutes(self) -> str:
        """About how many minutes a result stays, in words of a figure (``10``, ``2.5``)."""
        return f"{self._shelves.minutes:g}"

    @property
    def result_chars(self) -> int:
        """The most characters a look in a result gives back at once (the bound of what a model
        reads at once, by the project's estimate)."""
        return self._shelves.result_tokens * CHARS_PER_TOKEN

    def keep(
        self,
        value: JsonValue,
        *,
        tool: str,
        action_type: str,
        person_id: UUID,
        kind: OutsideKind,
        source: OutsideSource | None,
        now: datetime,
    ) -> Kept:
        """Keep ``value`` aside, as the result ``tool`` gave in a turn of ``person_id`` under
        ``action_type``. The oldest results leave when there is no room left."""
        text = json.dumps(value, ensure_ascii=False)
        kept = Kept(
            id=f"r{self._next}",
            tool=tool,
            action_type=action_type,
            person_id=person_id,
            value=value,
            tokens=estimate_tokens(len(text)),
            kept_at=now,
            kind=kind,
            source=source,
        )
        self._next += 1
        self._entries[kept.id] = _Entry(kept, len(text.encode()))
        while len(self._entries) > self._shelves.most:
            del self._entries[next(iter(self._entries))]
        self._shelves.make_room(now, keeping=kept)
        return kept

    def get(self, id: str, now: datetime) -> Kept | None:
        """The result ``id``; ``None`` when there is none, or once it is too old (what is too
        old leaves the shelf then)."""
        self.forget_old(now)
        entry = self._entries.get(id)
        return None if entry is None else entry.kept

    def listing(self, now: datetime) -> tuple[Kept, ...]:
        """The results still kept, the oldest first (what is too old leaves the shelf)."""
        self.forget_old(now)
        return tuple(entry.kept for entry in self._entries.values())

    def sizes(self) -> list[tuple[datetime, str, int]]:
        """When each result held was kept, its id and its size in bytes (``Shelves``)."""
        return [(entry.kept.kept_at, id, entry.size) for id, entry in self._entries.items()]

    def drop(self, id: str) -> None:
        """The result ``id`` leaves the shelf (``Shelves``: no room left)."""
        self._entries.pop(id, None)

    def forget_old(self, now: datetime) -> None:
        """What is too old leaves the shelf (``Shelves``)."""
        for id in [
            id
            for id, entry in self._entries.items()
            if self._shelves.too_old(entry.kept.kept_at, now)
        ]:
            del self._entries[id]


class Recent:
    """What a conversation did lately, apart from its shelf: the families of tools it opened,
    and a raise of his thinking that is for his next request."""

    def __init__(self, shelves: "Shelves") -> None:
        self._shelves = shelves
        self._families: dict[str, datetime] = {}
        self._thinking: tuple[Effort, datetime] | None = None

    def open_family(self, name: str, now: datetime) -> None:
        """The family ``name`` was opened at ``now``."""
        self._families[name] = now

    def opened(self, now: datetime) -> tuple[str, ...]:
        """The families still open (each stays so for a while after its last opening), by
        name."""
        return tuple(
            sorted(
                name for name, at in self._families.items() if not self._shelves.too_old(at, now)
            )
        )

    def carry_thinking(self, effort: Effort, now: datetime) -> None:
        """A raise of his thinking to ``effort`` is for his next request."""
        self._thinking = (effort, now)

    def take_thinking(self, now: datetime) -> Effort | None:
        """The raise carried, once: ``None`` when there is none, or when it is too old (it is
        forgotten either way)."""
        carried, self._thinking = self._thinking, None
        if carried is None or self._shelves.too_old(carried[1], now):
            return None
        return carried[0]


class Shelves:
    """The shelf and the recent doings of every conversation, in the memory of the process:
    never written, never logged, gone at a restart."""

    def __init__(
        self,
        *,
        minutes: float,
        most: int = MOST_KEPT,
        most_bytes: int = MOST_BYTES,
        result_tokens: int = 4000,
    ) -> None:
        self.minutes = minutes
        # The most a model reads at once of a result (``CoreSettings.result_tokens``): above it
        # a program's result is set aside, and a look in it gives no more.
        self.result_tokens = result_tokens
        self._lasts = timedelta(minutes=minutes)
        self.most = most
        self._most_bytes = most_bytes
        self._shelves: dict[UUID, Shelf] = {}
        self._recent: dict[UUID, Recent] = {}

    def of(self, conversation_id: UUID) -> Shelf:
        """The shelf of ``conversation_id`` (always the same one)."""
        shelf = self._shelves.get(conversation_id)
        if shelf is None:
            shelf = self._shelves[conversation_id] = Shelf(self)
        return shelf

    def recent(self, conversation_id: UUID) -> Recent:
        """What ``conversation_id`` did lately (always the same one)."""
        recent = self._recent.get(conversation_id)
        if recent is None:
            recent = self._recent[conversation_id] = Recent(self)
        return recent

    def too_old(self, since: datetime, now: datetime) -> bool:
        """Whether what dates from ``since`` is no longer kept at ``now``."""
        return now - since > self._lasts

    def make_room(self, now: datetime, *, keeping: Kept) -> None:
        """Forget what is too old everywhere, then the oldest results of the process while it
        holds more than its bytes (never ``keeping``, the result just kept)."""
        for shelf in self._shelves.values():
            shelf.forget_old(now)
        held = sorted(
            (
                (at, id, size, shelf)
                for shelf in self._shelves.values()
                for at, id, size in shelf.sizes()
            ),
            key=lambda item: item[0],
        )
        total = sum(size for _, _, size, _ in held)
        for _, id, size, shelf in held:
            if total <= self._most_bytes:
                break
            if id == keeping.id and shelf.get(id, now) is keeping:
                continue
            shelf.drop(id)
            total -= size
