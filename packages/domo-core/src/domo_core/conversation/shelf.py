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
"""

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final
from uuid import UUID

from domo_core.llm.costs import estimate_tokens
from domo_core.llm.types import Effort
from domo_core.tools.context import OutsideKind, OutsideSource

# A value as JSON holds it: an object, a list, a text, a number, a boolean or nothing.
JsonValue = Any

# How many results a conversation keeps aside at most, and how many bytes the process in all.
MOST_KEPT: Final = 8
MOST_BYTES: Final = 64 * 2**20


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
    value: JsonValue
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
        """The result ``id``; ``None`` when there is none, or once it is too old."""
        entry = self._entries.get(id)
        if entry is None or self._shelves.too_old(entry.kept.kept_at, now):
            return None
        return entry.kept

    def listing(self, now: datetime) -> tuple[Kept, ...]:
        """The results still kept, the oldest first."""
        return tuple(
            entry.kept
            for entry in self._entries.values()
            if not self._shelves.too_old(entry.kept.kept_at, now)
        )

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
        self, *, minutes: float, most: int = MOST_KEPT, most_bytes: int = MOST_BYTES
    ) -> None:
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
            if shelf.get(id, now) is keeping:
                continue
            shelf.drop(id)
            total -= size
