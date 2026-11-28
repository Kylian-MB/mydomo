"""The shelf of a conversation (``conversation.shelf``): results kept aside for about ten minutes,
in memory, and what the conversation did lately (families opened, a raise carried)."""

import json
import uuid
from datetime import UTC, datetime, timedelta

from domo_core.conversation.shelf import Kept, Shelf, Shelves
from domo_core.tools.context import OutsideSource

NOW = datetime(2026, 11, 28, 20, 0, tzinfo=UTC)
ALEX = uuid.uuid4()
HOUSE = OutsideSource("tool", name="t_house", reaches=("the house system",))


def minutes(count: float) -> timedelta:
    return timedelta(minutes=count)


def keep(shelf: Shelf, value: object, now: datetime = NOW, **said: object) -> Kept:
    about = {
        "tool": "t_house",
        "action_type": "made.t_house",
        "person_id": ALEX,
        "kind": "tool",
        "source": HOUSE,
    } | said
    return shelf.keep(value, now=now, **about)  # type: ignore[arg-type]


def test_a_result_is_found_by_its_id_for_ten_minutes_then_gone():
    shelf = Shelves(minutes=10).of(uuid.uuid4())
    listing = [{"id": f"light.{n}", "state": "on"} for n in range(3)]

    kept = keep(shelf, listing)

    assert kept == Kept(
        id="r1",
        tool="t_house",
        action_type="made.t_house",
        person_id=ALEX,
        value=listing,
        tokens=kept.tokens,
        kept_at=NOW,
        kind="tool",
        source=HOUSE,
    )
    # The project's one estimate: three characters a token, rounded up.
    assert kept.tokens == -(-len(json.dumps(listing)) // 3) == 34
    assert shelf.get("r1", NOW) is kept
    assert shelf.get("r1", NOW + minutes(10)) is kept
    assert shelf.listing(NOW + minutes(10)) == (kept,)
    assert shelf.get("r1", NOW + minutes(10) + timedelta(seconds=1)) is None
    assert shelf.listing(NOW + minutes(11)) == ()
    # An id nobody was given is gone too, never an error.
    assert shelf.get("r2", NOW) is None
    assert shelf.get("", NOW) is None


def test_looking_does_not_make_it_younger():
    shelf = Shelves(minutes=10).of(uuid.uuid4())
    keep(shelf, ["a"])

    for after in (3, 6, 9):
        assert shelf.get("r1", NOW + minutes(after)) is not None
        assert len(shelf.listing(NOW + minutes(after))) == 1
    assert shelf.get("r1", NOW + minutes(11)) is None


def test_one_conversation_never_sees_another_s():
    shelves = Shelves(minutes=10)
    first, second = uuid.uuid4(), uuid.uuid4()

    mine = keep(shelves.of(first), ["mine"])

    assert shelves.of(first) is shelves.of(first)
    assert shelves.of(first).get("r1", NOW) is mine
    assert shelves.of(second).get("r1", NOW) is None
    assert shelves.of(second).listing(NOW) == ()
    # Each conversation counts its own ids.
    theirs = keep(shelves.of(second), ["theirs"])
    assert theirs.id == "r1" and shelves.of(first).get("r1", NOW) is mine
    # What a conversation did lately is its own too.
    shelves.recent(first).open_family("notes", NOW)
    assert shelves.recent(first) is shelves.recent(first)
    assert shelves.recent(second).opened(NOW) == ()


def test_the_oldest_leaves_past_eight():
    shelf = Shelves(minutes=10).of(uuid.uuid4())

    for n in range(1, 10):
        keep(shelf, [n], NOW + timedelta(seconds=n))

    later = NOW + minutes(1)
    assert [kept.id for kept in shelf.listing(later)] == [f"r{n}" for n in range(2, 10)]
    assert shelf.get("r1", later) is None
    # An id is never used again.
    assert keep(shelf, ["again"], later).id == "r10"
    assert shelf.get("r2", later) is None


def test_the_oldest_of_the_process_leaves_when_it_holds_too_much():
    shelves = Shelves(minutes=10, most_bytes=250)
    first, second = shelves.of(uuid.uuid4()), shelves.of(uuid.uuid4())

    keep(first, "a" * 98)  # 100 bytes as JSON
    keep(second, "b" * 98, NOW + timedelta(seconds=1))
    assert first.get("r1", NOW) is not None
    keep(second, "c" * 98, NOW + timedelta(seconds=2))

    later = NOW + timedelta(seconds=3)
    assert first.get("r1", later) is None
    assert [kept.id for kept in second.listing(later)] == ["r1", "r2"]
    # A result bigger than everything is still kept: it is the one just asked for.
    big = keep(first, "d" * 400, later)
    assert first.get(big.id, later) is big
    assert second.listing(later) == ()


def test_what_is_too_old_makes_room_by_itself():
    shelves = Shelves(minutes=10, most_bytes=250)
    first, second = shelves.of(uuid.uuid4()), shelves.of(uuid.uuid4())
    keep(first, "a" * 98)
    keep(first, "b" * 98)

    keep(second, "c" * 98, NOW + minutes(11))

    assert first.sizes() == []
    assert len(second.sizes()) == 1


def test_a_family_stays_open_ten_minutes_after_its_last_opening():
    recent = Shelves(minutes=10).recent(uuid.uuid4())
    assert recent.opened(NOW) == ()

    recent.open_family("notes", NOW)
    recent.open_family("household", NOW + minutes(4))

    assert recent.opened(NOW + minutes(9)) == ("household", "notes")
    # Opened again, it stays open ten minutes from then.
    recent.open_family("notes", NOW + minutes(9))
    assert recent.opened(NOW + minutes(15)) == ("notes",)
    assert recent.opened(NOW + minutes(19)) == ("notes",)
    assert recent.opened(NOW + minutes(20)) == ()


def test_thinking_carried_is_taken_once():
    recent = Shelves(minutes=10).recent(uuid.uuid4())
    assert recent.take_thinking(NOW) is None

    recent.carry_thinking("medium", NOW)
    assert recent.take_thinking(NOW + minutes(2)) == "medium"
    assert recent.take_thinking(NOW + minutes(2)) is None

    # Too old, it is forgotten, and not found again later either.
    recent.carry_thinking("high", NOW)
    assert recent.take_thinking(NOW + minutes(11)) is None
    recent.carry_thinking("low", NOW + minutes(12))
    recent.carry_thinking("medium", NOW + minutes(13))
    assert recent.take_thinking(NOW + minutes(14)) == "medium"
