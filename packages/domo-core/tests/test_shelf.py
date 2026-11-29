"""The shelf of a conversation (``conversation.shelf``): results kept aside for about ten minutes,
in memory, and what the conversation did lately (families opened, a raise carried); what is set
aside (a big result of a tool he made or of a program run by hand) and the shape the model is
given of it."""

import json
import uuid
from datetime import UTC, datetime, timedelta

from domo_core.chat.agent import ActionRecord
from domo_core.conversation.shelf import (
    Kept,
    Shelf,
    Shelves,
    set_aside,
    shape_of,
    values_of,
)
from domo_core.madetools.offered import READ_AS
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


def test_a_result_past_its_time_is_dropped_when_it_is_looked_for():
    """Gone means gone: a result too old leaves the memory at the next look or listing, not
    only when something else is kept."""
    shelves = Shelves(minutes=10)
    shelf, other = shelves.of(uuid.uuid4()), shelves.of(uuid.uuid4())
    keep(shelf, ["a"])
    keep(shelf, ["b"], NOW + minutes(5))
    keep(other, ["c"])

    assert shelf.get("r1", NOW + minutes(11)) is None
    assert [id for _, id, _ in shelf.sizes()] == ["r2"]
    assert other.listing(NOW + minutes(11)) == ()
    assert other.sizes() == []
    # What is still young stays.
    assert shelf.get("r2", NOW + minutes(11)) is not None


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


# --- what is set aside, and its shape --------------------------------------------------------

FROM = {"program": "house", "built_to_reach": ["the house system"], "read_as": READ_AS}


def house(count: int) -> list[dict[str, str]]:
    """A house's listing: ``count`` things, each with an id of thirteen characters and a state."""
    return [{"id": f"sensor.r{n:05d}", "state": "on"} for n in range(count)]


def record_of(result: object, *, tool: str = "t_house", action_type: str = "made.house"):
    return ActionRecord(
        tool_name=tool,
        action_type=action_type,
        status="done",
        confirmation_id=None,
        model_result={"status": "done", "launch": "done", "result": result, "from": FROM},
        card={},
    )


def aside(record: ActionRecord, shelf: Shelf | None, **said: object) -> ActionRecord:
    about = {"most_tokens": 4000, "now": NOW, "person_id": ALEX, "kind": "tool"} | said
    return set_aside(record, shelf, **about)  # type: ignore[arg-type]


def test_the_shape_of_a_list_of_objects():
    assert shape_of(house(1800)) == {
        "list": 1800,
        "of": {"id": "text(13)", "state": "text(2)"},
        "keys": ["id", "state"],
    }
    # The keys are those of the first fifty items, in the order met; what is not an object has
    # none.
    mixed = [{"id": "a"}, {"id": "b", "room": None}, *({"late": 1} for _ in range(60))]
    assert shape_of(mixed)["keys"] == ["id", "room", "late"]
    assert shape_of([1, 2, 3]) == {"list": 3, "of": "number"}
    assert shape_of([]) == {"list": 0}


def test_the_shape_tells_types_and_stops_at_its_depth():
    value = {"count": 3, "ok": True, "none": None, "name": "kitchen", "deep": {"a": {"b": {}}}}
    assert shape_of(value) == {
        "count": "number",
        "ok": "boolean",
        "none": "null",
        "name": "text(7)",
        "deep": {"a": {"b": "…"}},
    }
    # Never a word of the content, and an object of many keys names the first ones only.
    wide = shape_of({f"k{n}": "PLUM-7713" for n in range(100)})
    assert "PLUM-7713" not in json.dumps(wide) and wide["…"] == "60 more keys"


def test_a_small_result_is_left_as_it_is():
    shelf = Shelves(minutes=10).of(uuid.uuid4())
    record = record_of(house(100))

    assert aside(record, shelf) is record
    assert shelf.listing(NOW) == ()
    # Just at the bound it stays; one token above it leaves.
    weight = -(-len(json.dumps(record.model_result, ensure_ascii=False)) // 3)
    assert aside(record, shelf, most_tokens=weight) is record
    assert aside(record, shelf, most_tokens=weight - 1) is not record


def test_a_big_result_becomes_its_shape_and_an_id():
    shelf = Shelves(minutes=10).of(uuid.uuid4())
    record = record_of(house(3500))
    whole = json.dumps(record.model_result, ensure_ascii=False)
    assert len(whole) > 128_000

    given = aside(record, shelf)

    assert len(json.dumps(given.model_result, ensure_ascii=False)) < 2000
    assert given.model_result["status"] == "done"
    assert given.model_result["from"] == FROM
    kept_aside = given.model_result["kept_aside"]
    assert kept_aside == {
        "id": "r1",
        "tokens": -(-len(whole) // 3),
        "shape": {
            "status": "text(4)",
            "launch": "text(4)",
            "result": {
                "list": 3500,
                "of": {"id": "text(13)", "state": "text(2)"},
                "keys": ["id", "state"],
            },
            "from": {
                "program": "text(5)",
                "built_to_reach": {"list": 1, "of": "text(16)"},
                "read_as": f"text({len(READ_AS)})",
            },
        },
        "start": whole[:400],
        "how": (
            "too big to read whole: look in it with shelf_look (where, contains, fields, "
            "offset, limit); where takes several fields in one look, each with its value or "
            '{"starts": "how its text begins"}; kept about 10 minutes'
        ),
        # The small sets of values of its list, counted: what one look can ask for.
        "values": {"state": [["on", 3500]]},
        "starts": {"id": [["sensor.", 3500]]},
    }
    # Everything else of the record is as it was, and the shelf holds the whole.
    assert (given.tool_name, given.action_type, given.status, given.card) == (
        "t_house",
        "made.house",
        "done",
        {},
    )
    kept = shelf.get("r1", NOW)
    assert kept is not None and kept.value == record.model_result
    assert record.model_result["result"] == house(3500)


def test_a_result_of_any_shape_is_told_in_few_words():
    """A text, or an object of long names: what the model reads stays small either way."""
    shelf = Shelves(minutes=10).of(uuid.uuid4())
    for result in (
        "x" * 200_000,
        {("k" * 300) + str(n): {"inner" * 40: house(3)} for n in range(400)},
    ):
        given = aside(record_of(result), shelf)
        assert "kept_aside" in given.model_result
        assert len(json.dumps(given.model_result, ensure_ascii=False)) < 2500


def test_without_a_shelf_nothing_is_set_aside():
    record = record_of(house(3500))
    assert aside(record, None) is record


def test_no_result_of_a_tool_of_the_code_is_set_aside():
    shelf = Shelves(minutes=10).of(uuid.uuid4())
    record = record_of(house(3500), tool="household_list", action_type="household.list")

    assert aside(record, shelf) is record
    assert shelf.listing(NOW) == ()
    # A call that is no tool's has no type: left alone too.
    nobody = ActionRecord("nothing", None, "invalid", None, record.model_result, {})
    assert aside(nobody, shelf) is nobody


def test_what_is_kept_keeps_its_kind_its_source_its_type_and_its_person():
    shelf = Shelves(minutes=10).of(uuid.uuid4())
    by_hand = OutsideSource("program", run="0b1f", reaches=("the house system",))
    record = record_of(house(3500), tool="program_run", action_type="program.run")

    aside(record, shelf, kind="program", source=by_hand)
    aside(record_of(house(3500)), shelf, source=HOUSE)

    first, second = shelf.listing(NOW)
    assert (first.tool, first.action_type, first.person_id, first.kind, first.source) == (
        "program_run",
        "program.run",
        ALEX,
        "program",
        by_hand,
    )
    assert (second.id, second.tool, second.action_type, second.kind, second.source) == (
        "r2",
        "t_house",
        "made.house",
        "tool",
        HOUSE,
    )


# --- the small sets of values of a kept list -----------------------------------------------------


def whole_house() -> list[dict[str, object]]:
    """1 800 things of three kinds: 64 switches (6 of them on), 1 700 sensors (170 on) and 36
    lights (off), each with an id, a state, a number of its own and where it is."""
    things: list[dict[str, object]] = []
    for n in range(64):
        things.append({"id": f"switch.r{n:04d}", "state": "on" if n < 6 else "off"})
    for n in range(1700):
        things.append({"id": f"sensor.r{n:04d}", "state": "on" if n % 10 == 0 else "off"})
    for n in range(36):
        things.append({"id": f"light.r{n:04d}", "state": "off"})
    for n, thing in enumerate(things):
        thing["serial"] = f"SN-{n:06d}"
        thing["place"] = {"floor": n % 3}
    return things


def test_a_big_result_tells_the_small_sets_of_values_of_its_list():
    """With the shape, under the same source mark: for the fields of the list's items that
    hold few distinct values, those values and how many items have each; for a text field of
    many values, how its texts begin (up to the first sign that is no letter nor digit) when
    those starts are few. Enough to ask in one look for "the things of this kind in this
    state". A field of many values with no such start (a serial number, an object) is not
    told."""
    shelf = Shelves(minutes=10).of(uuid.uuid4())
    given = aside(record_of(whole_house()), shelf)
    kept_aside = given.model_result["kept_aside"]
    assert given.model_result["from"] == FROM
    # The most usual first.
    assert kept_aside["values"] == {"state": [["off", 1624], ["on", 176]]}
    assert kept_aside["starts"] == {
        "id": [["sensor.", 1700], ["switch.", 64], ["light.", 36]],
        "serial": [["SN-", 1800]],
    }
    assert "where takes several fields in one look" in kept_aside["how"]
    # Still short.
    assert len(json.dumps(given.model_result, ensure_ascii=False)) < 2500


def test_the_values_told_are_bounded_and_cut():
    # A field is a small set up to 24 distinct values; one more and it is not told.
    few = [{"kind": f"k{n % 24}", "many": f"m{n % 25}"} for n in range(600)]
    values, starts = values_of(few)
    assert len(values["kind"]) == 24 and "many" not in values
    # Neither is its start: "m0", "m1"... have no sign to stop at.
    assert starts == {}
    # A value of more than 40 characters is never told, nor a start that long; an object, a
    # list are no values.
    long = [{"note": "n" * 41, "path": "p" * 41 + "/x", "tags": ["a"], "at": {"x": 1}}] * 30
    assert values_of(long) == ({}, {})
    # A key is told as the shape tells it: one longer than 60 characters is left out.
    assert values_of([{"k" * 61: "on", "state": "on"}] * 3) == ({"state": [["on", 3]]}, {})
    # Booleans, numbers and nothing stay what they are, a boolean never a number's equal.
    typed = [{"ok": True, "n": 1}, {"ok": False, "n": True}, {"ok": None, "n": 1}]
    values, _ = values_of(typed)
    assert values["ok"] == [[True, 1], [False, 1], [None, 1]]
    assert values["n"] == [[1, 2], [True, 1]]
    # Eight fields at most, and the whole stays under 500 characters: the last fields go.
    wide = [{f"field_{n:02d}": f"value-{n:02d}-{m % 3}" for n in range(20)} for m in range(90)]
    values, starts = values_of(wide)
    assert 0 < len(values) <= 8 and list(values) == [f"field_{n:02d}" for n in range(len(values))]
    assert len(json.dumps({"values": values, "starts": starts}, ensure_ascii=False)) <= 500
    # Only the first 5 000 items are read.
    late = [{"state": "on"}] * 5000 + [{"state": "off"}]
    assert values_of(late) == ({"state": [["on", 5000]]}, {})
    # What is no list of objects has none.
    assert values_of([1, 2, "three"]) == ({}, {})
    assert values_of([]) == ({}, {})


def test_no_value_is_told_without_the_source_mark():
    """What a field holds is the program's own text: told only where the result carries its
    mark (``from``), as its keys in a look are."""
    shelf = Shelves(minutes=10).of(uuid.uuid4())
    record = record_of(whole_house())
    del record.model_result["from"]
    told = aside(record, shelf).model_result
    assert "from" not in told
    assert "values" not in told["kept_aside"] and "starts" not in told["kept_aside"]
    # A result that is no list has none either.
    text = aside(record_of("word " * 5000), shelf).model_result["kept_aside"]
    assert "values" not in text and "starts" not in text


def test_the_values_are_read_within_bounds_of_work_too():
    """Only what can be told is read: the first forty keys of an item, and of a text its first
    forty-one characters (enough to know it is too long, and how it begins)."""

    class Counted(dict):  # type: ignore[type-arg]
        walked = 0

        def items(self):  # type: ignore[override]
            for pair in super().items():
                type(self).walked += 1
                yield pair

    wide = Counted({f"k{n:03d}": "on" for n in range(400)})
    values, _ = values_of([wide] * 5)
    assert Counted.walked == 5 * 40
    assert list(values) == [f"k{n:03d}" for n in range(8)]
    # A field that comes after the fortieth key of its item is not read, wherever it is.
    assert (
        values_of([{**{f"k{n:03d}": n for n in range(40)}, "state": "on"}] * 3)[0].get("state")
        is None
    )

    # A long text that begins with a short start still tells its start.
    long = [{"id": "switch." + "x" * 10_000 + str(n)} for n in range(30)]
    assert values_of(long) == ({}, {"id": [["switch.", 30]]})
    # One whose start is longer than forty characters tells none, however long it goes on.
    assert values_of([{"id": "y" * 10_000 + "." + str(n)} for n in range(30)]) == ({}, {})


def test_a_number_too_long_to_tell_does_not_take_the_other_fields_with_it():
    """A whole number of thousands of digits is no value to tell (as a text of more than forty
    characters is none): its field is left out, the others are told."""
    things = [{"n": 10**4000, "state": "on"}, {"n": 7, "state": "off"}, {"n": 7, "state": "on"}]
    assert values_of(things) == ({"state": [["on", 2], ["off", 1]]}, {})
    # A number of forty digits at most is told as any value.
    assert values_of([{"n": 10**39}] * 2) == ({"n": [[10**39, 2]]}, {})
    assert values_of([{"n": -(10**40)}] * 2) == ({}, {})
    assert values_of([{"x": 1.5}] * 2) == ({"x": [[1.5, 2]]}, {})
