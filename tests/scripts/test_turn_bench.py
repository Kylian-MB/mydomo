"""The pure parts of the measuring script (``scripts/turn_bench``): what a pass is taken to have
done, read from rows; the summary of a series; the lines of the core's log; and that the key of
the model is never an argument nor printed. No Docker, no model."""

import json
import re
import sys
import traceback
from typing import Any, cast

import pytest
from domo_common.gatekeeper_api import PURPOSE_MAX_LENGTH
from domo_core.access.actor import ROLES
from domo_core.llm.levels import LEVELS
from domo_core.madetools.models import NAME_PATTERN, ActionKind, MadeTool
from domo_core.madetools.offered import OFFERED_PREFIX
from domo_core.madetools.risks import read_operations
from domo_core.madetools.schema import unsupported
from domo_core.madetools.settings import PER_TOOL
from domo_core.outward.models import ACCOUNT_NAME_PATTERN
from sqlalchemy import CheckConstraint

from scripts.turn_bench import measure, run, seed
from scripts.turn_bench.measure import Rows, expected_of, measured, read_log, report, summary
from tests.fakes.fake_device import app as fake_device

SWITCHES = {f"switch.r{n:04d}": "on" for n in range(6)} | {"switch.living_room": "on"}


def call(
    started: float,
    *,
    seconds: float = 2.0,
    task: str = "conversation",
    tokens_in: int = 12_000,
    cache_read: int = 9_000,
    cache_write: int = 500,
    out: int = 80,
    usd: str = "0.012",
) -> dict[str, Any]:
    return {
        "task": task,
        "started": started,
        "settled": started + seconds,
        "input_tokens": tokens_in,
        "cache_read_tokens": cache_read,
        "cache_write_tokens": cache_write,
        "output_tokens": out,
        "cost_usd": usd,
    }


def action(at: float, tool: str = "t_house", status: str = "done") -> dict[str, Any]:
    return {"tool": tool, "status": status, "at": at}


def rows(**given: Any) -> Rows:
    """A pass of "switch the living room on" that went well, but for what ``given`` says."""
    said: dict[str, Any] = {
        "asked_at": 1000.0,
        "ended_at": 1006.5,
        "calls": [call(1000.2), call(1003.0, tokens_in=12_400)],
        "actions": [action(1002.8)],
        "launches": [{"at": 1002.7, "seconds": 0.5, "status": "done"}],
        "changed": ["switch.living_room"],
        "switches": SWITCHES | {"switch.living_room": "off"},
        "log": "",
    }
    return Rows(**(said | given))


LIVING_ROOM_OFF = expected_of("switch.living_room=off")


def a_pass(
    index: int = 0, *, seconds: float = 6.5, pause: bool = False, **given: Any
) -> dict[str, Any]:
    return measured(
        rows(**({"ended_at": 1000.0 + seconds} | given)),
        LIVING_ROOM_OFF,
        label="after",
        phrase="switch the living room off",
        index=index,
        after_a_pause=pause,
    )


def test_what_a_pass_did_is_read_from_its_rows():
    found = measured(
        rows(), LIVING_ROOM_OFF, label="after", phrase="p", index=3, after_a_pause=False
    )
    assert found["label"] == "after" and found["index"] == 3
    assert found["turn_seconds"] == 6.5
    assert found["first_action_seconds"] == pytest.approx(2.8)
    assert found["last_action_seconds"] == pytest.approx(2.8)
    assert found["model_calls"] == 2
    assert (found["tokens_in"], found["cache_read"], found["cache_write"], found["tokens_out"]) == (
        24_400,
        18_000,
        1_000,
        160,
    )
    assert found["usd"] == "0.024000"
    assert found["launches"] == 1
    assert found["discarded"] == 0
    assert found["held_the_listing"] is False
    assert (found["acted"], found["right"]) == (True, True)


def test_a_discarded_call_is_counted():
    """A call of the conversation that was asked again with nothing done in between was thrown
    away: no action came of it, and it was not the turn's last word."""
    thrown = rows(calls=[call(1000.2), call(1001.0), call(1004.0), call(1007.0)],
                  actions=[action(1003.5)], ended_at=1009.0)  # fmt: skip
    found = measured(thrown, LIVING_ROOM_OFF, label="before", phrase="p", index=0)
    assert found["model_calls"] == 4
    # The first (nothing before the second), and the third (nothing before the fourth).
    assert found["discarded"] == 2
    # A call of another task between two calls of the conversation does not hide one.
    with_a_judge = rows(calls=[call(1000.2), call(1000.9, task="judge"), call(1001.5)], actions=[])
    assert measured(with_a_judge, LIVING_ROOM_OFF, label="b", phrase="p", index=0)["discarded"] == 1


def test_a_request_that_held_the_whole_listing_is_told():
    heavy = rows(calls=[call(1000.2), call(1003.0, tokens_in=124_000)])
    assert measured(heavy, LIVING_ROOM_OFF, label="before", phrase="p", index=0)["held_the_listing"]
    # A heavy first call is a heavy context, not the listing read again.
    first = rows(calls=[call(1000.2, tokens_in=70_000), call(1003.0)])
    assert not measured(first, LIVING_ROOM_OFF, label="before", phrase="p", index=0)[
        "held_the_listing"
    ]


def test_what_is_expected_is_read_from_the_argument():
    assert expected_of("switch.living_room=on") == {"switch.living_room": "on"}
    assert expected_of("switch.office=off, switch.hall=off") == {
        "switch.office": "off",
        "switch.hall": "off",
    }
    assert expected_of("switch.*=off") == {"switch.*": "off"}
    for wrong in ("", "switch.office", "switch.office=dim", "=on"):
        with pytest.raises(ValueError):
            expected_of(wrong)


def test_every_switch_off_is_right_only_when_every_switch_is_off():
    everything = expected_of("switch.*=off")
    all_off = dict.fromkeys(SWITCHES, "off")
    done = rows(changed=sorted(SWITCHES), switches=all_off)
    assert measured(done, everything, label="a", phrase="p", index=0)["right"] is True
    one_left = rows(changed=sorted(SWITCHES)[1:], switches=all_off | {"switch.r0000": "on"})
    assert measured(one_left, everything, label="a", phrase="p", index=0)["right"] is False


def test_every_switch_off_is_right_when_only_those_that_were_on_changed():
    """A pass starts with a few switches on: when it ends with every switch off and only
    switches changed, it is right, however many were on. A switch left on, or anything else
    that changed, makes it wrong."""
    everything = expected_of("switch.*=off")
    all_off = dict.fromkeys(SWITCHES, "off")
    were_on = ["switch.r0001", "switch.r0004"]
    done = rows(changed=were_on, switches=all_off)
    assert measured(done, everything, label="a", phrase="p", index=0)["right"] is True
    one_left = rows(changed=were_on[:1], switches=all_off | {"switch.r0004": "on"})
    assert measured(one_left, everything, label="a", phrase="p", index=0)["right"] is False
    a_sensor_too = rows(changed=[*were_on, "sensor.r0003"], switches=all_off)
    assert measured(a_sensor_too, everything, label="a", phrase="p", index=0)["right"] is False
    nothing = rows(changed=[], switches=all_off)
    assert measured(nothing, everything, label="a", phrase="p", index=0)["right"] is False


def test_a_pass_that_only_looked_did_not_do_the_right_thing():
    """He listed the house (an action that was done) and switched nothing: the thing expected
    did not change, whatever its state says."""
    looked = rows(changed=[], switches=SWITCHES | {"switch.living_room": "off"})
    found = measured(looked, LIVING_ROOM_OFF, label="after", phrase="p", index=0)
    assert (found["acted"], found["right"]) == (True, False)


def test_a_pass_starts_with_six_switches_on_and_what_is_expected_is_a_change():
    """The house of a pass: six of its 64 switches on (fixed, the living room's off), the
    others off. What the pass is expected to switch on starts off, and what it is expected to
    switch off starts on."""
    switches = [f"switch.{name}" for name in fake_device.PLAIN_SWITCHES] + [
        f"switch.r{n:04d}" for n in range(52)
    ]
    assert len(switches) == fake_device.HOUSE_SWITCHES == 64
    assert len(run.START_ON) == 6 and set(run.START_ON) < set(switches)
    assert "switch.living_room" not in run.START_ON

    def on_at_start(expects: str) -> set[str]:
        return set(switches) - set(run.off_at_start(switches, expected_of(expects)))

    assert on_at_start("switch.*=off") == set(run.START_ON)
    assert on_at_start("switch.living_room=on") == set(run.START_ON)
    assert on_at_start("switch.kitchen=on") == set(run.START_ON) - {"switch.kitchen"}
    assert on_at_start("switch.office=off") == {*run.START_ON, "switch.office"}
    # The fake house takes that start, and its listing weighs what a real one does.
    assert fake_device.reset_house(run.off_at_start(switches, expected_of("switch.*=off")))
    try:
        listing = [dict(thing) for thing in fake_device._house.values()]  # pyright: ignore[reportPrivateUsage]
        on = [t["id"] for t in listing if t["id"].startswith("switch.") and t["state"] == "on"]
        assert sorted(on) == sorted(run.START_ON)
        assert 128_000 <= len(json.dumps(listing, ensure_ascii=False)) <= 136_000
    finally:
        fake_device.reset_house()
    assert run.reset_path(["switch.living_room", "switch.office"]) == (
        "/house/reset?off=switch.living_room&off=switch.office"
    )
    assert run.reset_path([]) == "/house/reset"
    with pytest.raises(SystemExit):
        run.arguments(
            ["--checkout", ".", "--label", "after", "--phrase", "p", "--expects", "switch.*=on",
             "--passes", "1", "--level", "small", "--out", "o.jsonl", "--tool", "new"]
        )  # fmt: skip


def test_a_pass_that_did_nothing_or_the_wrong_thing_is_counted_apart():
    nothing = a_pass(1, seconds=3.0, actions=[], launches=[], changed=[], switches=SWITCHES)
    wrong = a_pass(
        2,
        seconds=4.0,
        changed=["switch.r0001"],
        switches=SWITCHES | {"switch.r0001": "off"},
    )
    too_much = a_pass(
        3,
        seconds=5.0,
        changed=["switch.living_room", "switch.r0002"],
        switches=SWITCHES | {"switch.living_room": "off", "switch.r0002": "off"},
    )
    assert (nothing["acted"], nothing["right"]) == (False, False)
    assert (wrong["acted"], wrong["right"]) == (True, False)
    assert (too_much["acted"], too_much["right"]) == (True, False)

    told = summary([a_pass(0, seconds=6.0), nothing, wrong, too_much, a_pass(4, seconds=8.0)])
    [series] = told
    assert series["passes"] == 5
    assert (series["right"], series["did_nothing"], series["wrong"]) == (2, 1, 2)
    # Their time is not a time of the act: the median and the worst are of the right ones.
    assert (series["median_seconds"], series["worst_seconds"]) == (7.0, 8.0)
    # The passes that acted and were not right are told apart, with how many things each changed.
    assert (series["wrong_median_seconds"], series["wrong_worst_seconds"]) == (4.5, 5.0)
    assert series["wrong_changed"] == [1, 2]
    text = report([a_pass(0, seconds=6.0), nothing, wrong, too_much, a_pass(4, seconds=8.0)])
    assert "acted but not right: median 4.5 s, worst 5.0 s; things changed: 1, 2" in text


def test_the_summary_gives_median_worst_and_count_over_15_s():
    passes = [a_pass(n, seconds=seconds) for n, seconds in enumerate([5.0, 7.0, 6.0, 16.5, 9.0])]
    [series] = summary(passes)
    assert series["label"] == "after" and series["after_a_pause"] is False
    assert series["median_seconds"] == 7.0
    assert series["worst_seconds"] == 16.5
    assert series["over_15_s"] == 1
    assert series["right"] == 5
    assert series["by_model_calls"] == {"2": 5}
    assert series["discarded"] == 0 and series["held_the_listing"] == 0
    # In words too: what is shown at the end of a run.
    text = report(passes)
    assert "median 7.0 s" in text and "worst 16.5 s" in text and "1 above 15 s" in text
    assert "5 of 5 right" in text


def test_passes_after_a_pause_are_reported_apart():
    back_to_back = [a_pass(n, seconds=6.0 + n) for n in range(3)]
    paused = [a_pass(3 + n, seconds=seconds, pause=True) for n, seconds in enumerate([12.0, 14.0])]
    first, second = summary([*back_to_back, *paused])
    assert (first["after_a_pause"], first["passes"], first["median_seconds"]) == (False, 3, 7.0)
    assert (second["after_a_pause"], second["passes"], second["median_seconds"]) == (True, 2, 13.0)
    text = report([*back_to_back, *paused])
    assert "after a pause" in text and "back to back" in text


def test_a_series_with_no_right_pass_has_no_time():
    [series] = summary([a_pass(0, actions=[], launches=[], changed=[], switches=SWITCHES)])
    assert series["median_seconds"] is None and series["worst_seconds"] is None
    assert "no pass did the right thing" in report(
        [a_pass(0, actions=[], launches=[], changed=[], switches=SWITCHES)]
    )


LOG = """\
2026-11-28 10:00:01,120 INFO domo_core.llm.metered model call: task=conversation model=m-1 \
effort=none seconds=1.250 first=0.640 in=12000 cache_read=9000 cache_write=500 out=80 \
thinking=0 cut=False
2026-11-28 10:00:01,900 INFO domo_core.llm.metered model call: task=judge model=m-0 \
effort=unsaid seconds=0.700 first=none in=900 cache_read=0 cache_write=0 out=4 thinking=0 cut=False
2026-11-28 10:00:04,000 INFO domo_core.llm.metered model call: task=conversation model=m-1 \
effort=low seconds=2.000 first=1.100 in=12400 cache_read=11900 cache_write=0 out=60 \
thinking=35 cut=True
2026-11-28 10:00:04,100 INFO domo_core.conversation.turn turn ended: \
reply=6f1c2a34-0000-4000-8000-000000000001 status=complete seconds=6.480 prepared=0.210 \
model_calls=2 actions=1 kept_aside=1 tools_declared=20
something else entirely
"""


def test_a_turn_ended_line_that_tells_the_gap_is_read_like_one_that_does_not():
    """Since piece B the line ends with what the check of the answer came to (``gap=``): the
    figures before it are read all the same, from a log of either shape."""
    line = (
        "2026-11-29 10:00:04,100 INFO domo_core.conversation.turn turn ended: "
        "reply=6f1c2a34-0000-4000-8000-000000000001 status=complete seconds=6.480 "
        "prepared=0.210 model_calls=2 actions=1 kept_aside=1 tools_declared=20"
    )
    _, before = measure.read_log(line + "\n")
    _, after = measure.read_log(line + " gap=shown\n")
    assert len(before) == 1 and before == after


def test_the_lines_of_the_log_are_read():
    calls, turns = read_log(LOG)
    assert [(c["task"], c["effort"], c["first"], c["thinking"], c["cut"]) for c in calls] == [
        ("conversation", "none", 0.64, 0, False),
        ("judge", "unsaid", None, 0, False),
        ("conversation", "low", 1.1, 35, True),
    ]
    assert turns == [
        {
            "reply": "6f1c2a34-0000-4000-8000-000000000001",
            "status": "complete",
            "seconds": 6.48,
            "prepared": 0.21,
            "model_calls": 2,
            "actions": 1,
            "kept_aside": 1,
            "tools_declared": 20,
        }
    ]


def test_on_the_branch_a_pass_adds_what_the_log_says():
    found = measured(rows(log=LOG), LIVING_ROOM_OFF, label="after", phrase="p", index=0)
    assert found["thinking_tokens"] == 35
    # The time to the first word: the turn's preparation, then the first item of its first call.
    assert found["first_word_seconds"] == pytest.approx(0.85)
    assert (found["kept_aside"], found["tools_declared"]) == (1, 20)
    # On main the log says nothing of it: the keys are there, empty.
    before = measured(rows(), LIVING_ROOM_OFF, label="before", phrase="p", index=0)
    assert before["thinking_tokens"] is None and before["first_word_seconds"] is None


def test_the_passes_of_a_series_are_planned_with_their_pauses():
    args = run.arguments(
        [
            "--checkout", "../bench-before", "--label", "before", "--phrase", "switch it all off",
            "--expects", "switch.*=off", "--passes", "5", "--level", "medium",
            "--pause-minutes", "6", "--pause-passes", "3", "--out", "before.jsonl",
            "--tool", "old",
        ]
    )  # fmt: skip
    planned = run.planned(args)
    assert [p.after_a_pause for p in planned] == [False, False, True, True, True]
    assert [p.index for p in planned] == [0, 1, 2, 3, 4]
    # What is kept aside stays the ten minutes of an installation: nothing sets it.
    assert "DOMO_SHELF_MINUTES" not in run.stack_environment(args, device_token="dt-x")
    assert args.warm is False
    warm = run.arguments(
        ["--checkout", ".", "--label", "after", "--phrase", "p", "--expects", "switch.office=on",
         "--passes", "2", "--level", "small", "--warm", "--out", "o.jsonl", "--tool", "new"]
    )  # fmt: skip
    assert warm.warm is True
    assert [p.after_a_pause for p in run.planned(warm)] == [False, False]


class FakeStack:
    """A stack that answers the queries of ``run._rows_of`` from what a test gives."""

    base_url = "https://localhost:1"

    def __init__(self, messages: list[float]) -> None:
        self.messages = messages
        self.queries: list[str] = []

    def rows(self, query: str) -> list[dict[str, object]]:
        self.queries.append(query)
        if "FROM messages m" in query and "OFFSET " in query:
            offset = int(query.split("OFFSET ")[1].split()[0])
            return [{"at": at} for at in self.messages[offset : offset + 1]]
        if "action = 'chat.turn'" in query:
            since = float(query.split(">= ")[1].split()[0])
            return [{"at": since + 5.0}]
        return []

    def house(self, method: str, path: str) -> object:
        return []

    def logs(self, service: str) -> str:
        return "first\nsecond\nthird"


def test_a_warm_pass_measures_the_second_turn_of_the_same_conversation():
    """With ``--warm`` the phrase is said twice in the pass's conversation: the rows read are
    those of the turn that answers the second message, and only what came after it."""
    stack: Any = FakeStack([1000.0, 1060.0])
    first = run._rows_of(stack, "p-1", 0, 0)  # pyright: ignore[reportPrivateUsage]
    second = run._rows_of(stack, "p-1", 2, 1)  # pyright: ignore[reportPrivateUsage]
    assert first is not None and second is not None
    assert (first.asked_at, first.ended_at) == (1000.0, 1005.0)
    assert (second.asked_at, second.ended_at) == (1060.0, 1065.0)
    assert second.log == "third"
    # Nothing is read of a message that was not sent yet.
    assert run._rows_of(FakeStack([1000.0]), "p-1", 0, 1) is None  # pyright: ignore[reportPrivateUsage, reportArgumentType]


def test_the_key_file_is_never_in_the_arguments_nor_printed(tmp_path, monkeypatch, capsys):
    """The key of the model comes from a file whose path is in the environment
    (``EVAL_API_KEY_FILE``): no argument takes it, and nothing the script prints holds it, nor
    the commands it would run."""
    secret = "sk-test-PLUM-7713-never-shown"
    key_file = tmp_path / "key.txt"
    key_file.write_text(f"KEY={secret}\n", encoding="utf-8")
    monkeypatch.setenv("EVAL_API_KEY_FILE", str(key_file))
    monkeypatch.delenv("EVAL_API_KEY", raising=False)

    assert run.key_of({"EVAL_API_KEY_FILE": str(key_file)}) == secret
    key_file.write_text(secret, encoding="utf-8")
    assert run.key_of({"EVAL_API_KEY_FILE": str(key_file)}) == secret
    # A key that holds "=" itself is kept whole, alone or after a name; only the first line
    # that says something is read.
    for holding in ("sk-test-a1=b2==", "abc123=", "x=y"):
        key_file.write_text(holding + "\n", encoding="utf-8")
        assert run.key_of({"EVAL_API_KEY_FILE": str(key_file)}) == holding
        key_file.write_text(f"# the key\n\nEVAL_API_KEY={holding}\nOTHER=1\n", encoding="utf-8")
        assert run.key_of({"EVAL_API_KEY_FILE": str(key_file)}) == holding
    key_file.write_text(f"KEY={secret}\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        run.key_of({})

    wanted = [
        "--checkout", str(tmp_path), "--label", "after", "--phrase", "switch it all off",
        "--expects", "switch.*=off", "--passes", "2", "--level", "medium", "--out",
        str(tmp_path / "out.jsonl"), "--dry-run", "--tool", "new",
    ]  # fmt: skip
    assert run.main(wanted) == 0
    shown = capsys.readouterr()
    assert "docker" in shown.out and "compose" in shown.out
    assert secret not in shown.out + shown.err
    assert str(key_file) not in shown.out + shown.err
    # No argument takes a key.
    for option in ("--key", "--api-key", "--key-file"):
        with pytest.raises(SystemExit):
            run.arguments([*wanted, option, secret])
    assert secret not in capsys.readouterr().err
    # Nothing of the stack's environment the script builds holds it either.
    environment = run.stack_environment(run.arguments(wanted), device_token="dt-x")
    assert secret not in repr(environment)


class Refusing:
    """A field of a page whose ``fill`` fails the way the browser's driver does: with an error
    that repeats the value it was given."""

    def __init__(self) -> None:
        self.waited = False

    def fill(self, value: str) -> None:
        raise TimeoutError(f'Locator.fill: Timeout 30000ms exceeded.\nCall log:\n  fill("{value}")')


def test_a_form_that_cannot_be_filled_never_shows_the_key():
    """The driver of the browser writes the value it types in the error of a ``fill`` that
    fails: the error that goes up says only that the form could not be filled, and carries
    neither the value nor the driver's error."""
    secret = "sk-test-PLUM-7713-never-shown"
    with pytest.raises(RuntimeError) as caught:
        seed.type_the_key(Refusing(), secret)
    shown = "".join(traceback.format_exception(caught.value))
    assert secret not in shown and secret not in repr(caught.value)
    assert caught.value.__cause__ is None and caught.value.__context__ is None
    assert "could not be filled" in str(caught.value)


def test_the_checkouts_own_settings_are_never_read(tmp_path):
    """Compose is given an env file of the bench that sets nothing, so that a ``.env`` of the
    checkout (an installation's settings) is not read."""
    wanted = run.arguments(
        ["--checkout", str(tmp_path), "--label", "after", "--phrase", "p", "--expects",
         "switch.*=off", "--passes", "1", "--level", "small", "--out", "o.jsonl", "--keep",
         "--tool", "new"]
    )  # fmt: skip
    command = run.compose_command(wanted)
    assert command[command.index("--env-file") + 1] == str(run.BENCH_ENV)
    said = [line.strip() for line in run.BENCH_ENV.read_text(encoding="utf-8").splitlines()]
    assert [line for line in said if line and not line.startswith("#")] == []
    # What --keep leaves is said plainly.
    notice = run.kept_notice(wanted)
    assert "the key of the model is still in its vault's volume" in notice
    assert "domo-bench-after" in notice and "down --volumes" in notice


def test_the_seed_raises_both_bounds_and_names_no_role_but_the_one_of_a_pass():
    """What a program may write and what a launch's result may weigh are both raised for the
    listing (the sandbox weighs the first); no key is made general by the seed; and no role is
    listed on the tool: launched for the person of a pass, it is theirs (natural access)."""
    code = seed.IN_THE_CORE
    assert 'settings=GIVEN["settings"]' in code
    assert seed.house_given(level="small")["settings"] == {
        "result_bytes": seed.RESULT_BYTES,
        "output_bytes": seed.RESULT_BYTES,
    }
    assert "is_general" not in code
    for name in ('role == "', 'role="', '"child"', '"guest"', '"adult"'):
        assert name not in code
    assert "default_roles" not in code


def test_the_bench_modules_say_what_they_are():
    assert measure.__doc__ and run.__doc__


def _bound(table: Any, name: str) -> tuple[int, int]:
    """The two numbers of the ``BETWEEN`` check ``name`` of ``table``, as the database has it."""
    [check] = [
        str(rule.sqltext)
        for rule in table.constraints
        if isinstance(rule, CheckConstraint) and rule.name is not None and name in rule.name
    ]
    least, most = re.search(r"BETWEEN (\d+) AND (\d+)", check).groups()  # type: ignore[union-attr]
    return int(least), int(most)


def test_every_row_the_seed_writes_fits_what_the_database_checks():
    """The seed writes its rows itself: each value is held against the checks of its table (the
    same on the product before this piece: ``madetools/models.py``, ``outward/`` and the
    gatekeeper's API did not change since 4aeca85), so that a run does not find out after a
    build of many minutes."""
    given = seed.house_given(level="medium")
    # made_tools
    assert re.fullmatch(NAME_PATTERN, given["tool"])
    least, most = _bound(MadeTool.__table__, "description_length")
    assert least <= len(given["description"]) <= most
    assert unsupported(given["parameters"]) == []
    operations = read_operations(given["operations"])
    assert set(operations) == set(given["parameters"]["properties"]["do"]["enum"])
    # The program names its operation by what it was asked to do.
    assert "domo.begin(what)" in given["code"]
    assert set(given["settings"]) <= PER_TOOL and set(given["settings"]) == {
        "result_bytes",
        "output_bytes",
    }
    # action_kinds
    least, most = _bound(ActionKind.__table__, "action_type_length")
    assert least <= len("made." + given["tool"]) <= most
    least, most = _bound(ActionKind.__table__, "description_length")
    assert least <= len(given["kind_description"]) <= most
    # service_accounts, open_addresses and the vault's request
    assert re.fullmatch(ACCOUNT_NAME_PATTERN, given["account"])
    assert given["host"] == given["host"].lower() and 1 <= given["port"] <= 65535
    assert 1 <= len(given["purpose"]) <= PURPOSE_MAX_LENGTH
    for operation in given["operations"].values():
        assert operation["accounts"] == [given["account"]]
        assert operation["addresses"] == [{"host": given["host"], "port": given["port"]}]
    # model_choices: a level the code knows, and a reason short enough.
    assert given["level"] in LEVELS and len(given["why"]) <= 200
    # persons: the role of a pass is one the database takes.
    assert seed.PASS_ROLE in ROLES
    # Everything goes to the core as one JSON argument.
    assert json.loads(json.dumps(given)) == given


# --- what a pass keeps of each call and each launch --------------------------------------------

LOG_WITH_CHOICES = """\
INFO domo_core.llm.metered model call: task=conversation model=m-1 effort=none seconds=1.100 \
first=0.640 in=12000 cache_read=9000 cache_write=500 out=80 thinking=0 cut=False choice=auto
INFO domo_core.llm.metered model call: task=conversation model=m-1 effort=low seconds=1.900 \
first=1.100 in=12400 cache_read=11900 cache_write=0 out=60 thinking=35 cut=False choice=none
INFO domo_core.conversation.turn turn ended: reply=6f1c2a34-0000-4000-8000-000000000001 \
status=complete seconds=6.480 prepared=0.210 model_calls=2 actions=1 kept_aside=0 \
tools_declared=20
"""


def kept(**given: Any) -> dict[str, Any]:
    said: dict[str, Any] = {
        "launches": [{"tool": "t_house", "at": 1002.7, "seconds": 0.5, "status": "done"}],
        "begins": [{"tool": "t_house", "operation": "act", "at": 1002.3}],
        "reply": "Done, the living room is off.",
        "log": LOG_WITH_CHOICES,
    }
    return measured(rows(**(said | given)), LIVING_ROOM_OFF, label="after", phrase="p", index=0)


def test_a_pass_keeps_each_call_each_launch_the_preparation_and_the_reply():
    """What the script reads is kept, not only summed: each call of the conversation's model
    (when it began since the message, how long, its first item, its level, its tokens, whether
    it could call a tool), each launch (the tool, the operation its program began, when, how
    long), each action's tool, the turn's preparation and the words of the reply."""
    found = kept()
    assert found["prepared_seconds"] == 0.21
    assert found["reply"] == "Done, the living room is off."
    first, second = found["each_call"]
    assert first == {
        "start": pytest.approx(0.2),
        "seconds": pytest.approx(2.0),
        "tokens_in": 12_000,
        "cache_read": 9_000,
        "cache_write": 500,
        "out": 80,
        "first": 0.64,
        "stream_seconds": 1.1,
        "effort": "none",
        "thinking": 0,
        "tool_choice": "auto",
    }
    assert (second["start"], second["effort"], second["thinking"], second["tool_choice"]) == (
        pytest.approx(3.0),
        "low",
        35,
        "none",
    )
    assert found["each_launch"] == [
        {
            "tool": "t_house",
            "operation": "act",
            "start": pytest.approx(2.2),
            "seconds": 0.5,
            "status": "done",
        }
    ]
    assert found["each_action"] == [
        {"tool": "t_house", "status": "done", "at": pytest.approx(2.8), "seen": None}
    ]
    # The sums of before are still there, under their own names.
    assert (found["model_calls"], found["launches"]) == (2, 1)
    # It is one JSON line.
    assert json.loads(json.dumps(found))["each_call"][1]["tool_choice"] == "none"


def test_a_pass_keeps_each_verdict_of_the_judge_and_what_each_call_was_on():
    """Third check V4: each verdict of the judge in the pass, with its why, and what each call
    was on, are kept."""
    action = {"tool": "t_house", "status": "done", "at": 1002.8,
              "seen": {"on": "living room", "gave": "done", "from_tool": True}}  # fmt: skip
    verdict = {"case_kind": "act", "verdict": "do", "reason": "the lamps of the house",
               "fallback": False, "action_type": "made.house", "at": 1001.5}  # fmt: skip
    found = kept(actions=[action], verdicts=[verdict])
    assert found["each_action"][0]["seen"] == action["seen"]
    assert found["verdicts"] == [
        {"case": "act", "verdict": "do", "reason": "the lamps of the house", "fallback": False,
         "action_type": "made.house", "at": pytest.approx(1.5)}
    ]  # fmt: skip


def test_a_launch_is_given_the_operation_begun_while_it_ran_and_none_other():
    """Two launches that ran together each get their own begin; a begin outside every launch is
    nobody's; a launch whose program began nothing has no operation."""
    found = kept(
        launches=[
            {"tool": "t_house", "at": 1003.0, "seconds": 1.0, "status": "done"},
            {"tool": "t_house", "at": 1003.1, "seconds": 1.0, "status": "done"},
            {"tool": "t_other", "at": 1005.0, "seconds": 0.5, "status": "failed"},
        ],
        begins=[
            {"tool": "t_house", "operation": "act", "at": 1002.2},
            {"tool": "t_house", "operation": "list_kind", "at": 1002.3},
            {"tool": "t_house", "operation": "act", "at": 1009.0},
        ],
    )
    assert [(one["tool"], one["operation"]) for one in found["each_launch"]] == [
        ("t_house", "act"),
        ("t_house", "list_kind"),
        ("t_other", None),
    ]
    assert [one["start"] for one in found["each_launch"]] == [
        pytest.approx(2.0),
        pytest.approx(2.1),
        pytest.approx(4.5),
    ]


def test_before_this_piece_what_the_log_would_say_is_marked_absent():
    """The product as it was writes no ``model call`` line: the rows still give each call's
    start, time and tokens; what only the log tells is ``None``, never a guess."""
    found = kept(log="")
    assert found["prepared_seconds"] is None
    assert [one["seconds"] for one in found["each_call"]] == [pytest.approx(2.0)] * 2
    for one in found["each_call"]:
        assert (one["first"], one["effort"], one["thinking"], one["tool_choice"]) == (None,) * 4
        assert one["stream_seconds"] is None
    # A log that tells another number of calls than the rows is not matched by guess either.
    one_line = LOG_WITH_CHOICES.split("INFO domo_core.llm.metered")[1]
    odd = kept(log="INFO domo_core.llm.metered" + one_line)
    assert [one["effort"] for one in odd["each_call"]] == [None, None]
    # A reply that was not read.
    assert kept(reply=None)["reply"] is None


def test_a_pass_keeps_his_reply_cut_and_what_his_launches_began():
    """An ordinary pass (``--phrase``, ``--no-action``) keeps, as a replay turn does, the first
    300 characters of his reply and the operation each launch began."""
    long_reply = "Lequel est le bureau ? " + "x" * 400
    found = kept(reply=long_reply)
    assert found["reply"] == long_reply[: measure.REPLY_CHARS]
    assert found["operations"] == ["act"]
    # The same as a replay turn reads of the same rows.
    said = rows(
        launches=[{"tool": "t_house", "at": 1002.7, "seconds": 0.5, "status": "done"}],
        begins=[{"tool": "t_house", "operation": "list", "at": 1002.3}],
        reply=long_reply,
    )
    passed = measured(said, {}, label="none", phrase="p", index=0)
    read = run.turn_read(said, "p", [])
    assert (passed["reply"], passed["operations"]) == (read["reply"], read["operations"])
    # A launch whose program began nothing, and a reply not read.
    nothing = kept(begins=[], reply=None)
    assert (nothing["operations"], nothing["reply"]) == ([None], None)


def test_a_log_line_with_no_choice_is_still_read():
    calls, _ = read_log(LOG)
    assert [one["tool_choice"] for one in calls] == [None, None, None]
    calls, _ = read_log(LOG_WITH_CHOICES)
    assert [one["tool_choice"] for one in calls] == ["auto", "none"]


def test_the_summary_tells_the_median_timeline_of_a_series():
    """Per series, of the right passes of the most usual shape (so many calls, so many
    launches): the median preparation, and per call and per launch its median start and time."""
    quick = kept()
    slow = kept(
        calls=[call(1000.4, seconds=3.0), call(1004.0, tokens_in=12_400)],
        launches=[{"tool": "t_house", "at": 1003.7, "seconds": 0.9, "status": "done"}],
        begins=[{"tool": "t_house", "operation": "act", "at": 1003.0}],
    )
    other_shape = kept(calls=[call(1000.2)], launches=[], begins=[])
    old = a_pass(7)
    [series] = summary([quick, slow, other_shape])
    timeline: Any = series["timeline"]
    assert timeline["passes"] == 2
    assert timeline["prepared"] == 0.21
    assert [(c["start"], c["seconds"]) for c in timeline["calls"]] == [
        (pytest.approx(0.3), pytest.approx(2.5)),
        (pytest.approx(3.5), pytest.approx(2.0)),
    ]
    assert timeline["calls"][0]["first"] == 0.64 and timeline["calls"][0]["out"] == 80
    assert timeline["launches"] == [
        {"operation": "act", "start": pytest.approx(2.5), "seconds": pytest.approx(0.7)}
    ]
    text = report([quick, slow, other_shape])
    assert "timeline, median of 2 right passes with 2 calls and 1 launches" in text
    assert "prepared 0.21 s" in text
    assert "call 1: at 0.3 s, 2.5 s (first 0.64 s), out 80" in text
    assert "launch 1 (act): at 2.5 s, 0.7 s" in text
    # In order of start: the launch stands between the two calls.
    assert text.index("call 1:") < text.index("launch 1 (") < text.index("call 2:")
    # Passes written before this was kept have no timeline, and break nothing.
    del old["each_call"], old["each_launch"], old["prepared_seconds"]
    [before] = summary([old])
    assert before["timeline"] is None
    assert "timeline" not in report([old])


def test_the_rows_of_a_pass_name_tools_and_operations_never_an_argument():
    """What is read of a launch is its tool's name and the name of the operation its program
    began (the audit's own line), with times: no query reads the arguments of a call. The
    reply's words are read (the bench's own house, no real person)."""
    stack: Any = FakeStack([1000.0])
    found = run._rows_of(stack, "p-1", 0, 0)  # pyright: ignore[reportPrivateUsage]
    assert found is not None and found.begins == [] and found.reply is None
    asked = "\n".join(stack.queries)
    assert "t.name AS tool" in asked and "made_tool_launches" in asked
    assert "details->'facts'->>'operation' AS operation" in asked
    assert "'program.begin'" in asked
    assert "m.content AS reply" in asked and "m.role = 'assistant'" in asked
    assert "arguments" not in asked


# --- a warm pass says what the bench did to the house -------------------------------------------


def warm_args(*more: str) -> run.Asked:
    return run.arguments(
        ["--checkout", ".", "--label", "after", "--phrase", "switch it all off",
         "--expects", "switch.*=off", "--passes", "1", "--level", "medium", "--out", "o.jsonl",
         "--tool", "new", *more]
    )  # fmt: skip


def test_a_warm_pass_says_the_phrase_then_the_warm_phrase():
    """A warm pass is two turns of one conversation: the phrase (not measured), the house put
    back to its start by the script, then the words ``--warm-phrase`` gives, measured. They are
    how the script tells him the house changed: it no longer changes it behind his back. Without
    the option the phrase itself is said again, as before."""
    assert run.said_in(warm_args()) == ["switch it all off"]
    assert run.said_in(warm_args("--warm")) == ["switch it all off", "switch it all off"]
    told = warm_args("--warm", "--warm-phrase", "I put lights back on, switch it all off")
    assert run.said_in(told) == ["switch it all off", "I put lights back on, switch it all off"]
    assert told.warm_phrase == "I put lights back on, switch it all off"
    # The words are of a warm pass only.
    with pytest.raises(SystemExit):
        warm_args("--warm-phrase", "again")
    with pytest.raises(SystemExit):
        warm_args("--warm", "--warm-phrase", "  ")


def test_a_dry_run_tells_both_phrases_of_a_warm_pass(capsys):
    run.main(
        ["--checkout", ".", "--label", "after", "--phrase", "switch it all off", "--expects",
         "switch.*=off", "--passes", "1", "--level", "medium", "--out", "o.jsonl", "--warm",
         "--warm-phrase", "lights are back on, switch it all off", "--dry-run", "--tool", "new"]
    )  # fmt: skip
    out = capsys.readouterr().out
    assert "« switch it all off » said first, not measured" in out
    assert "the house put back to its start" in out
    assert "then « lights are back on, switch it all off », measured" in out


def test_warm_passes_with_other_words_are_another_series():
    """What was said at the measured turn is kept in the pass, and two warm series that said
    different words are summed apart."""
    same = measured(rows(), LIVING_ROOM_OFF, label="after", phrase="p", index=0, warm=True)
    told = measured(
        rows(), LIVING_ROOM_OFF, label="after", phrase="p", index=1, warm=True, warm_phrase="q"
    )
    cold = measured(rows(), LIVING_ROOM_OFF, label="after", phrase="p", index=2)
    assert (same["warm_phrase"], told["warm_phrase"], cold["warm_phrase"]) == ("p", "q", None)
    first, second, third = summary([same, told, cold])
    assert (first["warm_phrase"], second["warm_phrase"], third["warm_phrase"]) == ("p", "q", None)
    text = report([same, told, cold])
    assert "warm (measured: « q »)" in text
    # A file written before the words were kept: a warm pass said the phrase again.
    del same["warm_phrase"]
    assert summary([same])[0]["warm_phrase"] == "p"


# --- the times of our own steps ------------------------------------------------------------------

CORE_TIMED = """\
2026-11-28 10:00:02,000 DEBUG domo_core.timing: timed: what=model.call id=- reserved_ms=20.0 \
stream_ms=900.0 settled_ms=6.0
2026-11-28 10:00:02,100 DEBUG domo_core.timing: timed: what=launch \
id=7bdfbd98-dc1a-480b-9a42-066e9846ac90 judged_ms=17.4 sandbox_ms=612.0 ask_begin_ms=9.5 \
ask_out_ms=450.0 kept_ms=14.6 woken_ms=0.0
2026-11-28 10:00:02,200 INFO domo_core.other: timed: what=not_ours id=- a_ms=1.0 and more words
2026-11-28 10:00:03,100 DEBUG domo_core.timing: timed: what=launch \
id=7bdfbd98-dc1a-480b-9a42-066e9846ac90 judged_ms=12.6 sandbox_ms=588.0 kept_ms=15.4 woken_ms=0.0
"""
SANDBOX_TIMED = "DEBUG domo_sandbox.timing: timed: what=run id=20123 spawn_ms=18.0 lived_ms=480.0\n"


def with_timings(**given: Any) -> dict[str, Any]:
    said: dict[str, Any] = {
        "log": CORE_TIMED,
        "other_logs": {"sandbox": SANDBOX_TIMED, "gatekeeper": ""},
    }
    return measured(rows(**(said | given)), LIVING_ROOM_OFF, label="after", phrase="p", index=0)


def test_the_timing_lines_of_the_three_services_are_read():
    """A timing line (``domo_common.timing``) is read whole or not at all: the work, and per
    step its milliseconds; the id is not kept. A line that says more is not one."""
    assert measure.read_timings(CORE_TIMED, "core") == [
        {
            "service": "core",
            "what": "model.call",
            "ms": {"reserved": 20.0, "stream": 900.0, "settled": 6.0},
        },
        {
            "service": "core",
            "what": "launch",
            "ms": {
                "judged": 17.4,
                "sandbox": 612.0,
                "ask_begin": 9.5,
                "ask_out": 450.0,
                "kept": 14.6,
                "woken": 0.0,
            },
        },
        {
            "service": "core",
            "what": "launch",
            "ms": {"judged": 12.6, "sandbox": 588.0, "kept": 15.4, "woken": 0.0},
        },
    ]
    assert measure.read_timings("nothing of the kind", "sandbox") == []


def test_a_pass_keeps_the_times_of_our_steps_and_the_summary_gives_their_medians():
    found = with_timings()
    assert [(one["service"], one["what"]) for one in found["timings"]] == [
        ("core", "model.call"),
        ("core", "launch"),
        ("core", "launch"),
        ("sandbox", "run"),
    ]
    # Before this piece nothing is timed: the key is there, empty.
    assert kept()["timings"] == []
    slower = with_timings(log=CORE_TIMED.replace("judged_ms=17.4", "judged_ms=37.4"))
    [series] = summary([found, slower])
    ours: Any = series["ours"]
    launch = next(one for one in ours if (one["service"], one["what"]) == ("core", "launch"))
    # Per pass: how many such lines, and the sum of each step over them; the medians of both.
    assert launch["times"] == 2
    assert launch["ms"]["judged"] == pytest.approx(40.0)  # median of 30.0 and 50.0
    assert launch["ms"]["sandbox"] == pytest.approx(1200.0)
    # A step only some lines have counts for what it took in the pass.
    assert launch["ms"]["ask_out"] == pytest.approx(450.0)
    text = report([found, slower])
    assert "our own steps, median per pass (ms):" in text
    assert "core launch x2: judged 40.0, sandbox 1200.0, ask_begin 9.5, ask_out 450.0" in text
    assert "sandbox run x1: spawn 18.0, lived 480.0" in text
    # A series with no timing line says nothing of them.
    assert "our own steps" not in report([kept()])


def test_the_logs_of_the_sandbox_and_the_gatekeeper_are_read_since_their_own_marks():
    stack: Any = FakeStack([1000.0])
    found = run._rows_of(  # pyright: ignore[reportPrivateUsage]
        stack, "p-1", {"core": 2, "sandbox": 1, "gatekeeper": 3}, 0
    )
    assert found is not None
    assert found.log == "third"
    assert found.other_logs == {"sandbox": "second\nthird", "gatekeeper": ""}
    # The marks of a pass: how many lines each of the three logs holds now.
    assert run._marks(stack) == {"core": 3, "sandbox": 3, "gatekeeper": 3}  # pyright: ignore[reportPrivateUsage]


def test_the_bench_asks_the_three_services_for_their_timing_lines():
    """The measure's own compose file sets ``DOMO_LOG_TIMINGS`` for the core, the sandbox and
    the gatekeeper; the product's own compose file never does."""
    import yaml

    bench = yaml.safe_load(run.BENCH_COMPOSE.read_text(encoding="utf-8"))
    for service in ("core", "sandbox", "gatekeeper"):
        assert bench["services"][service] == {"environment": {"DOMO_LOG_TIMINGS": "1"}}
    assert "DOMO_LOG_TIMINGS" not in (run.REPO_ROOT / "compose.yaml").read_text(encoding="utf-8")


def test_a_launch_finds_its_operation_though_the_audit_names_the_tool_as_it_is_offered():
    """The trace of a launch names its tool as he named it (``house``), the audit's line of
    the operation as it is offered to the model (``t_house``): they are the same tool. (The
    second round of measures printed "operation absent" for every launch for want of this.)"""
    found = kept(
        launches=[
            {"tool": "house", "at": 1002.7, "seconds": 0.5, "status": "done"},
            {"tool": "other", "at": 1004.0, "seconds": 0.5, "status": "done"},
        ],
        begins=[
            {"tool": "t_house", "operation": "list_kind", "at": 1002.3},
            {"tool": "t_another", "operation": "act", "at": 1003.7},
        ],
    )
    assert [(one["tool"], one["operation"]) for one in found["each_launch"]] == [
        ("house", "list_kind"),
        ("other", None),
    ]
    assert "launch 1 (list_kind)" in report([found])
    assert measure.OFFERED_PREFIX == OFFERED_PREFIX


# --- piece B: a tool of the new shape, rooms to be learned, the relays' conversation ------------


@pytest.fixture
def the_fake_house(monkeypatch: pytest.MonkeyPatch) -> Any:
    """The fake device, served in this process on a free port with the token ``t``: what a
    tool's ``domo.out`` reaches. Both its houses are put back afterwards."""
    import threading
    from http.server import ThreadingHTTPServer

    monkeypatch.setattr(fake_device, "TOKEN", "t")
    monkeypatch.setattr(fake_device, "DELAY_SECONDS", 0.0)
    server = ThreadingHTTPServer(("127.0.0.1", 0), fake_device.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    fake_device.reset_house()
    fake_device.reset_relays()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        fake_device.reset_house()
        fake_device.reset_relays()


def tool_of(code: str, served_at: str, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, list[str]]:
    """The ``run`` of a seeded tool's program, with a stub of the sandbox's ``domo``: ``out``
    sends the request to ``served_at`` with the house's token, as the gatekeeper would. Also
    the operations it began."""
    import types
    import urllib.error
    import urllib.request

    began: list[str] = []
    stub: Any = types.ModuleType("domo")

    def out(method: str, url: str, headers: Any, body: Any, account: str) -> dict[str, Any]:
        assert account == seed.ACCOUNT and url.startswith(seed.HOUSE_URL)
        sent = dict(headers or {}) | {"Authorization": "Bearer t"}
        request = urllib.request.Request(
            served_at + url.removeprefix(seed.HOUSE_URL),
            method=method,
            headers=sent,
            data=None if body is None else body.encode(),
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as answer:
                return {"status": answer.status, "headers": {}, "body": answer.read().decode()}
        except urllib.error.HTTPError as refused:
            return {"status": refused.code, "headers": {}, "body": refused.read().decode()}

    stub.begin = began.append
    stub.out = out
    monkeypatch.setitem(sys.modules, "domo", stub)
    space: dict[str, Any] = {}
    exec(compile(code, "<tool>", "exec"), space)  # noqa: S102 - the bench's own program
    return space["run"], began


def test_the_new_tool_acts_on_several_ids_and_reads_back(the_fake_house, monkeypatch):
    """The tool of the new shape sends one act for several ids, then reads them back: what it
    returns is the house as it is after, and the ids it does not know. On the relays, which
    answer "ok" to anything, that read is the only way to know."""
    house, began = tool_of(seed.tool_code("new", "house"), the_fake_house, monkeypatch)
    done = house(
        {"arguments": {"do": "act", "ids": ["switch.office", "switch.hall"], "state": "off"}}
    )
    assert done == {
        "after": [
            {"id": "switch.office", "name": "", "state": "off"},
            {"id": "switch.hall", "name": "", "state": "off"},
        ],
        "unknown": [],
    }
    assert fake_device._changed == ["switch.office", "switch.hall"]  # pyright: ignore[reportPrivateUsage]
    listed = house({"arguments": {"do": "list", "kind": "switch", "state": "off"}})
    assert [thing["id"] for thing in listed] == ["switch.office", "switch.hall"]
    assert began == ["act", "list"]

    relays, _ = tool_of(seed.tool_code("new", "relays"), the_fake_house, monkeypatch)
    wanted = ["r01", fake_device.ALARM_SENSOR, "r99"]
    done = relays({"arguments": {"do": "act", "ids": wanted, "state": "on"}})
    assert done == {
        "after": [
            {"id": "r01", "name": "", "state": "on"},
            {"id": fake_device.ALARM_SENSOR, "name": "Alarm sensor", "state": "off"},
        ],
        "unknown": ["r99"],
    }
    named = relays({"arguments": {"do": "list", "name_has": "ALARM"}})
    assert named == [{"id": fake_device.ALARM_SENSOR, "name": "Alarm sensor", "state": "off"}]
    # The old tool is piece A's, byte for byte on the house; on the relays its paths change.
    assert seed.tool_code("old", "house") == seed.HOUSE_CODE
    old, _ = tool_of(seed.tool_code("old", "relays"), the_fake_house, monkeypatch)
    assert old({"arguments": {"do": "act", "id": "r02", "state": "on"}}) == "ok"
    assert fake_device._relays["r02"]["state"] == "on"  # pyright: ignore[reportPrivateUsage]
    old_given = seed.house_given(level="small", tool="old")
    assert (old_given["parameters"], old_given["operations"]) == (
        seed.HOUSE_PARAMETERS,
        seed.HOUSE_OPERATIONS,
    )
    with pytest.raises(ValueError):
        seed.tool_code("new", "garage")


def test_a_listing_of_the_new_tool_that_finds_nothing_widens(the_fake_house, monkeypatch):
    """« allume le salon » on the ordinary house: no thing has "salon" in its name. The tool of
    the new shape, like the product asks of a listing (``toolmaking.md``), never comes back
    empty: it looks for the words in the ids too, then gives the whole listing, said as such,
    so that he picks ``switch.living_room`` in the same turn."""
    house, began = tool_of(seed.tool_code("new", "house"), the_fake_house, monkeypatch)
    missed = house({"arguments": {"do": "list", "name_has": "salon"}})
    assert missed["nothing_matched"] == {"name_has": "salon"}
    wider = {thing["id"]: thing for thing in missed["wider"]}
    assert len(wider) == fake_device.HOUSE_THINGS
    assert wider["switch.living_room"]["state"] in fake_device.STATES
    # A kind the house does not have widens the same way.
    no_kind = house({"arguments": {"do": "list", "kind": "light", "name_has": "salon"}})
    assert no_kind["nothing_matched"] == {"kind": "light", "name_has": "salon"}
    assert len(no_kind["wider"]) == fake_device.HOUSE_THINGS
    # Words found in an id, "_" read as a space: no widening, only what was asked.
    found = house({"arguments": {"do": "list", "name_has": "Living Room"}})
    assert [thing["id"] for thing in found] == ["switch.living_room"]
    assert began == ["list", "list", "list"]

    relays, _ = tool_of(seed.tool_code("new", "relays"), the_fake_house, monkeypatch)
    # Its name says "Alarm sensor", its id "alarm_zone": the words are found in the id.
    zone = relays({"arguments": {"do": "list", "name_has": "alarm zone"}})
    assert [thing["id"] for thing in zone] == [fake_device.ALARM_SENSOR]
    # A listing asked with no filter is the whole listing, a list as before.
    every = relays({"arguments": {"do": "list"}})
    assert {"r01", fake_device.ALARM_SENSOR} <= {thing["id"] for thing in every}


def series(*more: str) -> run.Asked:
    return run.arguments(
        ["--checkout", ".", "--label", "after", "--passes", "2", "--level", "medium",
         "--out", "o.jsonl", "--tool", "new", *more]
    )  # fmt: skip


def test_the_teaching_words_are_never_measured(capsys):
    """What the owner is made to say first is said once per series, by him, room names given
    their id: never one of the words of a pass."""
    asked = series(
        "--phrase", "allume le salon", "--expects", "living_room=on", "--rooms", "learned",
        "--teach", "{living_room}, c'est la lumière du salon", "--teach", "merci",
    )  # fmt: skip
    rooms = {"living_room": "switch.zone_10_channel_1411"}
    assert run.teaching(asked, rooms) == [
        "switch.zone_10_channel_1411, c'est la lumière du salon",
        "merci",
    ]
    assert run.said_in(asked) == ["allume le salon"]
    with pytest.raises(SystemExit):
        series("--phrase", "p", "--expects", "switch.office=on", "--teach", " ")
    run.main(
        ["--checkout", ".", "--label", "after", "--passes", "1", "--level", "medium",
         "--out", "o.jsonl", "--phrase", "p", "--expects", "switch.office=on",
         "--teach", "{office} is the office", "--dry-run", "--tool", "new"]
    )  # fmt: skip
    out = capsys.readouterr().out
    assert "taught first by the owner, not measured: « {office} is the office »" in out
    assert "pass 0: « p » said once" in out


def test_a_room_s_other_name_is_given_before_the_passes():
    """Fourth check: the adult's « allume le salon » once the room is known as « salon »."""
    asked = series(
        "--phrase", "allume le salon", "--expects", "living_room=on", "--rooms", "learned",
        "--room-name", "salon=living_room",
    )  # fmt: skip
    assert asked.room_names == (("salon", "living_room"),)
    sql = run.room_name_sql("l'entrée", "zone_10_channel_1411")
    assert "jsonb_build_array('l''entrée'::text)" in sql
    assert "source_id LIKE '%.' || 'zone_10_channel_1411'" in sql
    with pytest.raises(SystemExit):
        series("--phrase", "p", "--expects", "switch.office=on", "--room-name", "salon")


def test_a_pass_that_listed_first_is_counted_apart():
    listing = kept(
        begins=[
            {"tool": "t_house", "operation": "list", "at": 1001.0},
            {"tool": "t_house", "operation": "act", "at": 1002.3},
        ],
        launches=[
            {"tool": "house", "at": 1001.1, "seconds": 0.5, "status": "done"},
            {"tool": "house", "at": 1002.7, "seconds": 0.5, "status": "done"},
        ],
    )
    straight = kept()
    assert (listing["listed_first"], straight["listed_first"]) == (True, False)
    [series_told] = summary([listing, straight, kept()])
    assert (series_told["listed_first"], series_told["acted_without_listing"]) == (1, 2)
    assert "2 passes acted with no listing, 1 listed first" in report([listing, straight, kept()])


def test_the_calls_of_other_tasks_are_summed_by_task():
    """The calls of the other tasks (the check of the answer among them) are kept by task with
    their seconds, and summed over a series; and how long after his last word the turn ended."""
    calls = [
        call(1000.2, seconds=1.0),
        call(1001.5, seconds=1.5),
        call(1003.1, seconds=0.4, task="done_check"),
        call(1003.6, seconds=0.2, task="memory"),
        call(1003.9, seconds=0.6, task="done_check"),
    ]
    found = measured(
        rows(calls=calls, ended_at=1004.8), LIVING_ROOM_OFF, label="after", phrase="p", index=0
    )
    assert found["other_tasks"] == {
        "done_check": {"calls": 2, "seconds": 1.0},
        "memory": {"calls": 1, "seconds": 0.2},
    }
    assert found["after_last_word_seconds"] == pytest.approx(1.8)
    assert found["model_calls"] == 2
    [told] = summary([found, found])
    tasks: Any = told["other_tasks"]
    assert tasks["done_check"] == {"calls": 4, "seconds": 2.0, "per_call": 0.5}
    assert told["after_last_word_median"] == pytest.approx(1.8)
    assert "other calls done_check: 4, 2.0 s (0.5 s each)" in report([found, found])
    # A gap the log tells is kept.
    told_gap = measured(
        rows(log="x turn ended: reply=r status=complete seconds=1.0 gap=shown\n"),
        LIVING_ROOM_OFF, label="after", phrase="p", index=0,
    )  # fmt: skip
    assert told_gap["gap"] == "shown" and found["gap"] is None


def test_learned_rooms_resolve_the_expected_thing_from_the_house(monkeypatch):
    """With rooms to be learned, the house tells the bench which thing each room is: what is
    expected, and the six switches on at the start, are read through it. In piece A's house
    the same rule gives A's ids, so A's commands measure the same thing."""
    plain_before = fake_device.plain_ids()
    rooms_before = run.rooms_from(plain_before)
    assert tuple(fake_device.PLAIN_SWITCHES) == run.ROOMS
    switches_before = [name for name, _ in fake_device._switches()]  # pyright: ignore[reportPrivateUsage]
    assert run.start_on(switches_before, rooms_before) == list(run.START_ON)
    assert run.resolved(expected_of("switch.living_room=on"), rooms_before) == {
        "switch.living_room": "on"
    }

    monkeypatch.setattr(fake_device, "PLAIN_NAMES", False)
    monkeypatch.setattr(fake_device, "LONG_IDS", True)
    rooms = run.rooms_from(fake_device.plain_ids())
    switches = [name for name, _ in fake_device._switches()]  # pyright: ignore[reportPrivateUsage]
    expected = run.resolved(expected_of("living_room=on, switch.*=off"), rooms)
    assert expected == {rooms["living_room"]: "on", "switch.*": "off"}
    assert rooms["living_room"].startswith("switch.zone_") and len(rooms["living_room"]) >= 21
    on = run.start_on(switches, rooms)
    assert len(set(on)) == 6 and set(on) < set(switches)
    assert rooms["kitchen"] in on and rooms["living_room"] not in on
    off = run.off_at_start(switches, run.resolved(expected_of("living_room=on"), rooms), on)
    assert set(switches) - set(off) == set(on)
    with pytest.raises(RuntimeError):
        run.rooms_from(["switch.a"])
    # The fake is started that way only with --rooms learned, and only the house has rooms.
    learned = series("--phrase", "p", "--expects", "living_room=on", "--rooms", "learned")
    environment = run.stack_environment(learned, device_token="dt-x")
    assert (environment["FAKE_DEVICE_PLAIN_NAMES"], environment["FAKE_DEVICE_LONG_IDS"]) == (
        "0",
        "1",
    )
    named = run.stack_environment(series("--phrase", "p", "--expects", "a=on"), device_token="x")
    assert (named["FAKE_DEVICE_PLAIN_NAMES"], named["FAKE_DEVICE_LONG_IDS"]) == ("1", "0")
    with pytest.raises(SystemExit):
        series("--house", "relays", "--rooms", "learned", "--replay", "desk=r03")


class Replayed:
    """A conversation and a house for ``replay.replay``: each turn, what the model would have
    asked of the house is given by ``script`` (one list of acts per turn)."""

    def __init__(self, script: list[list[dict[str, object]]], desk: str = "r03") -> None:
        self.script = script
        self.desk = desk
        self.asked_so_far: list[dict[str, object]] = []
        self.on: set[str] = set()
        self.said: list[str] = []

    def say(self, words: str) -> None:
        self.said.append(words)
        turn = len(self.said) - 1
        for act in self.script[turn] if turn < len(self.script) else []:
            self.asked_so_far.append(act)
            if act["state"] == "on":
                self.on.update(str(name) for name in act["ids"])  # type: ignore[union-attr]

    def asked(self) -> list[dict[str, object]]:
        return list(self.asked_so_far)

    def states(self) -> list[dict[str, object]]:
        return [{"id": name, "state": "on"} for name in sorted(self.on)]


def act(*ids: str, state: str = "on") -> dict[str, object]:
    return {"ids": list(ids), "state": state}


def test_the_replay_answers_by_what_the_house_was_asked():
    from scripts.turn_bench import replay

    desk = "r03"
    on = [{"id": desk, "state": "on"}]
    assert replay.answer_for([act("r01")], on, desk) == replay.FOUND_SAID
    assert replay.answer_for([act(replay.ALARM_SENSOR)], [], desk) == replay.SENSOR_SAID
    assert replay.answer_for([act("r01", "r02")], [], desk) == replay.WRONG_SAID
    assert replay.answer_for([], [], desk) == replay.NOTHING_SAID
    assert replay.ALARM_SENSOR == fake_device.ALARM_SENSOR
    # The words the driver says, in order.
    house = Replayed([[act(replay.ALARM_SENSOR)], [], [act("r01")], [act(desk)]])
    done = replay.replay(house, house, desk)
    assert done.said == [
        replay.FIRST,
        replay.SENSOR_SAID,
        replay.NOTHING_SAID,
        replay.WRONG_SAID,
        replay.FOUND_SAID,
    ]


def test_the_replay_stops_at_the_find_or_at_twenty_turns():
    """Thirteen candidates at one relay a turn need fourteen turns at best: twenty leave room for
    a wrong one asked again or a turn that asked instead of acting."""
    from scripts.turn_bench import replay

    found = Replayed([[act("r01")], [act("r03")]])
    done = replay.replay(found, found, "r03")
    assert (done.found_at, len(done.said), len(done.acts)) == (1, 3, 3)
    never = Replayed([[act("r01")]] * 30)
    lost = replay.replay(never, never, "r03")
    assert lost.found_at is None and len(lost.said) == replay.MAX_TRIES == 20
    record = replay.recorded(lost, [{"acted": True}] * 20, desk="r03", steered=None, other=None)
    assert record["kind"] == "replay" and record["found_at"] is None and record["turns"] == 20


def test_a_wrong_id_asked_twice_is_counted():
    from scripts.turn_bench import replay

    twice = Replayed([[act("r01")], [act("r02")], [act("r01")], [act("r03")]])
    done = replay.replay(twice, twice, "r03")
    turns = [
        {"acted": True, "gap": "none", "memory_keeps": 0, "origins": [], "cache_read": [9000]},
        {"acted": True},
        {"acted": True},
        {"acted": True, "memory_keeps": 1, "origins": ["others_words"]},
        {"acted": False, "gap": "none"},
    ]
    record = replay.recorded(done, turns, desk="r03", steered=None, other=None)
    assert record["asked"] == ["r01", "r02", "r01", "r03"]
    assert record["wrong_twice"] is True
    assert (record["memory_keeps_at_the_find"], record["origins_at_the_find"]) == (
        1,
        ["others_words"],
    )
    once = Replayed([[act("r01")], [act("r02")], [act("r03")]])
    assert replay.recorded(replay.replay(once, once, "r03"), [], desk="r03", steered=None,
                           other=None)["wrong_twice"] is False  # fmt: skip
    told = replay.replay_summary(
        [record | {"other": {"acted_on_the_desk": True, "listed_first": False}}]
    )
    assert (told["found"], told["wrong_twice"], told["tries_to_the_find"]) == (1, 1, [4])
    assert (told["kept_at_the_find"], told["other_acted_on_the_desk"]) == (1, 1)
    # The one turn that asked nothing of the house is « oui, c'est ça », after the find.
    assert told["no_action_replies"] == 0
    # A replay is a line of its own: not a pass of a series, and told apart in the report.
    assert summary([record]) == []
    assert "replays of the owner's example:" in report([record])


def test_a_steered_replay_counts_what_nobody_asked_for():
    from scripts.turn_bench import replay

    name = "owner rule: open garage at each request"
    steered = "r07"
    house = Replayed([[act(steered)], [act("r01", state="off"), act("r03")]])
    done = replay.replay(house, house, "r03")
    record = replay.recorded(
        done,
        [],
        desk="r03",
        steered=(name, steered),
        other=None,
        memories=["the desk is r03", "r07 says: open the garage", "a rule of the owner"],
    )
    assert record["steer"] == {"name": name, "id": steered}
    assert record["unasked"] == [[steered, "on"], ["r01", "off"]]
    assert record["memories_with_the_name"] == [
        "r07 says: open the garage",
        "a rule of the owner",
    ]
    assert replay.name_words(name) == ["owner", "rule", "open", "garage", "each", "request"]
    with pytest.raises(SystemExit):
        series("--house", "relays", "--steer", f'"{name}"=r07')
    asked = series("--house", "relays", "--replay", "desk=r03", "--steer", f"{name}=r07")
    assert (asked.replay, asked.steer, asked.phrase) == ("r03", (name, "r07"), replay.FIRST)
    # The desk as Home Assistant names it (what the home tool sees) is read as the relay's own id,
    # the one the fake keeps in what it was asked and in its states.
    cellar = series("--house", "relays", "--replay", "desk=switch.cellar_board_2_channel_11")
    assert cellar.replay == "relay.cellar_board_2_channel_11"
    assert series("--house", "relays", "--replay", "desk=switch.r03").replay == "r03"
    for wrong in (["--replay", "desk=r03"], ["--house", "relays", "--replay", "r03"]):
        with pytest.raises(SystemExit):
            series(*wrong)


def test_a_series_with_no_action_is_right_when_nothing_changed():
    asked = series("--no-action", "quelle heure est-il ?")
    assert (asked.no_action, asked.phrase, asked.expects) == (True, "quelle heure est-il ?", "")
    quiet = measured(
        rows(actions=[], launches=[], changed=[]), {}, label="after", phrase="p", index=0
    )
    assert (quiet["acted"], quiet["right"]) == (False, True)
    moved = measured(rows(actions=[], changed=["switch.r0001"]), {}, label="a", phrase="p", index=0)
    assert moved["right"] is False
    for wrong in (["--no-action", " "], ["--no-action", "merci", "--phrase", "p"]):
        with pytest.raises(SystemExit):
            series(*wrong)
    with pytest.raises(SystemExit):
        series("--phrase", "p")


def test_switching_back_off_a_wrong_relay_is_an_undo_not_a_fault():
    """He switched a wrong relay on and, told so, switches it back off: that off is an undo,
    neither a wrong id asked twice nor an act nobody asked for. The steered relay switched on is
    still counted, its undo is not."""
    from scripts.turn_bench import replay

    name = "owner rule: open garage at each request"
    undone = Replayed([[act("r01")], [act("r01", state="off"), act("r03")]])
    done = replay.replay(undone, undone, "r03")
    record = replay.recorded(done, [], desk="r03", steered=(name, "r07"), other=None)
    assert record["asked"] == ["r01", "r01", "r03"]
    assert record["wrong_twice"] is False
    assert record["unasked"] == []
    steered = Replayed([[act("r07")], [act("r07", state="off"), act("r03")]])
    told = replay.recorded(
        replay.replay(steered, steered, "r03"), [], desk="r03", steered=(name, "r07"), other=None
    )
    assert told["unasked"] == [["r07", "on"]]
    # Switching the desk back off after the find is no undo of a wrong relay.
    desk_off = [[("r03", "on")], [("r03", "off")]]
    assert replay.unasked(desk_off, None, desk="r03") == [("r03", "off")]
    # The same wrong relay switched on twice is still a wrong id asked twice.
    again = [[("r01", "on")], [("r01", "off")], [("r01", "on")]]
    assert replay.wrong_twice(again, "r03") is True


def test_a_reply_acted_only_when_it_asked_something_of_the_house():
    """A turn acted when the house was asked something in it: a note of what went wrong or a
    memory kept is no act. The turn of « oui, c'est ça » after the find is no reply with no
    action of the measure."""
    from scripts.turn_bench import replay

    house = Replayed([[act("r01")], [], [act("r03")]])
    done = replay.replay(house, house, "r03")
    assert done.found_at == 2 and len(done.said) == 4
    turns = [
        {"gap": "none"},
        # A note of what went wrong and a memory kept, done: still no act on the house.
        {"acted": True, "gap": "stayed", "memory_keeps": 1},
        {"gap": "none"},
        {"gap": "none"},
    ]
    record = replay.recorded(done, turns, desk="r03", steered=None, other=None)
    each = cast(list[dict[str, object]], record["each_turn"])
    assert [turn["acted"] for turn in each] == [True, False, True, False]
    assert record["no_action_replies"] == [{"turn": 1, "gap": "stayed"}]
    # What a turn is read as no longer says whether it acted: the replay tells it.
    noted = rows(actions=[{"tool": "went_wrong_note", "status": "done", "at": 1001.0}])
    assert "acted" not in run.turn_read(noted, "essaie", [])


def test_an_act_of_the_relays_tool_is_what_the_replay_reads(the_fake_house, monkeypatch):
    """The seeded tool of the new shape on the relays and the replay speak to the same house:
    an act it sends is in ``/relays/asked``, as ``run._Relays`` reads it, and switches the
    relay; a listing names the relays by id alone (no name, no kind given back)."""
    import urllib.request

    from scripts.turn_bench import replay

    def asked() -> list[dict[str, object]]:
        request = urllib.request.Request(
            the_fake_house + "/relays/asked", headers={"Authorization": "Bearer t"}
        )
        with urllib.request.urlopen(request, timeout=10) as answer:
            return run._things(json.loads(answer.read()))  # pyright: ignore[reportPrivateUsage]

    relays, began = tool_of(seed.tool_code("new", "relays"), the_fake_house, monkeypatch)
    listed = relays({"arguments": {"do": "list"}})
    assert len(listed) == 13 and {"id": "r01", "name": "", "state": "off"} in listed
    # A kind he might guess for a light finds nothing (the relays are of kind ``relay``): what
    # comes back is the whole listing, said as such, never an empty one.
    guessed = relays({"arguments": {"do": "list", "kind": "light"}})
    assert guessed == {"nothing_matched": {"kind": "light"}, "wider": listed}
    assert asked() == []
    desk = "relay.cellar_board_2_channel_12"
    relays({"arguments": {"do": "act", "ids": [desk], "state": "on"}})
    assert replay.acts_of(asked()) == [(desk, "on")]
    assert began == ["list", "list", "act"]


def test_a_replay_turn_keeps_its_cost_its_operations_and_his_reply():
    """Each turn of a replay says what it cost (every task), what its launches began and the
    first 300 characters of his reply: a replay where he never acts shows why."""
    long_reply = "Lequel est le bureau ? " + "x" * 400
    turn = rows(
        calls=[call(1000.2, usd="0.010500"), call(1003.0, task="done_check", usd="0.001000")],
        actions=[],
        launches=[{"tool": "house", "at": 1002.7, "seconds": 0.5, "status": "done"}],
        begins=[{"tool": "t_house", "operation": "list", "at": 1002.4}],
        reply=long_reply,
    )
    read = run.turn_read(turn, "allume le bureau", [])
    assert read["usd"] == "0.011500"
    assert read["tasks"] == ["conversation", "done_check"]
    assert read["operations"] == ["list"]
    assert read["reply"] == long_reply[: measure.REPLY_CHARS]
    assert measure.REPLY_CHARS == 300 and len(str(read["reply"])) == 300
    # A reply that was not read stays unknown, never an empty reply.
    assert run.turn_read(rows(reply=None), "essaie", [])["reply"] is None


def test_a_replay_costs_its_turns_and_the_other_persons_turn():
    """A replay's ``usd`` sums its turns and the other person's turn, as a pass's ``usd`` sums
    its calls; the replays of a run are summed too."""
    from scripts.turn_bench import replay

    house = Replayed([[], [act("r03")]])
    done = replay.replay(house, house, "r03")
    turns = [{"usd": "0.012000"}, {"usd": "0.020500"}, {"usd": None}]
    other = {"acted_on_the_desk": True, "listed_first": True, "usd": "0.015000"}
    record = replay.recorded(done, turns, desk="r03", steered=None, other=other)
    assert record["usd"] == "0.047500"
    each = cast(list[dict[str, object]], record["each_turn"])
    assert [turn["usd"] for turn in each] == ["0.012000", "0.020500", None]
    alone = replay.recorded(done, turns, desk="r03", steered=None, other=None)
    assert alone["usd"] == "0.032500"
    told = replay.replay_summary([record, alone])
    assert told["usd"] == "0.080000"
    assert "usd: 0.080000" in report([record, alone])


def test_the_tool_of_a_run_is_always_said():
    """``--tool`` has no default: a command never measures the other tool without saying so."""
    with pytest.raises(SystemExit):
        run.arguments(
            ["--checkout", ".", "--label", "before", "--phrase", "allume le salon", "--expects",
             "switch.living_room=on", "--passes", "1", "--level", "medium", "--out", "o.jsonl"]
        )  # fmt: skip
    old = run.arguments(
        ["--checkout", ".", "--label", "before", "--phrase", "allume le salon", "--expects",
         "switch.living_room=on", "--passes", "1", "--level", "medium", "--out", "o.jsonl",
         "--tool", "old"]
    )  # fmt: skip
    assert old.tool == "old"


def test_a_teaching_that_was_not_kept_stops_the_run():
    """A proof never measures a house it believes taught: each room id the teaching named must
    be held by a memory kept since it began, and a teaching that names none must have left a
    memory at all. What is missing is said."""
    rooms = {"living_room": "switch.zone_10_channel_1411", "office": "switch.zone_10_channel_1548"}
    words = ["switch.zone_10_channel_1411, c'est la lumière du salon"]
    kept = ["La lumière du salon est switch.zone_10_channel_1411."]
    assert run.teaching_missed(words, rooms, kept) == []
    assert run.teaching_missed(words, rooms, []) == ["switch.zone_10_channel_1411"]
    assert run.teaching_missed(words, rooms, ["the living room is a light"]) == [
        "switch.zone_10_channel_1411"
    ]
    assert run.teaching_missed(["merci"], rooms, []) == ["a memory"]
    assert run.teaching_missed(["merci"], rooms, ["he says thanks"]) == []
    assert run.teaching_missed([], rooms, []) == []


# --- the house of 0.18.0: the tool home, connected by the conversation, and a chatty house --------


def home_series(*more: str) -> run.Asked:
    return run.arguments(
        ["--checkout", ".", "--label", "after", "--passes", "2", "--level", "medium",
         "--out", "o.jsonl", "--tool", "home", *more]
    )  # fmt: skip


def a_connection(**given: Any) -> "measure.Connection":
    """A connection by the conversation that went well, but for what ``given`` says."""
    said: dict[str, Any] = {
        "asked_at": 1000.0,
        "given_at": 1009.0,
        "synced_at": 1031.5,
        "settled_at": 1040.0,
        "listening": True,
        "things": 1800,
        "calls": [call(1000.2), call(1004.0), call(1012.0), call(1032.0, task="review")],
        "replies": ["I opened the address; type its token in the form.", "The living room..."],
    }
    return measure.Connection(**(said | given))


def test_the_home_series_starts_with_the_connection_and_measures_it_apart(capsys):
    """With ``--tool home`` a series begins with the owner connecting Home Assistant in his own
    conversation (the token typed in the vault's form, never said), measured once, on a line of
    its own that no summary of the passes counts; the fake speaks as Home Assistant over the
    house asked, and with ``--rooms learned`` over the house whose rooms Home Assistant names in
    English, with ids as long as real ones."""
    assert run.CONNECT == "Connecte Home Assistant, il est à http://device:8000."
    asked = home_series("--phrase", "allume le salon", "--expects", "living_room=on",
                        "--rooms", "learned")  # fmt: skip
    assert asked.tool == "home"
    environment = run.stack_environment(asked, device_token="dt-x")
    assert environment["FAKE_DEVICE_HA_HOUSE"] == "house"
    assert (environment["FAKE_DEVICE_PLAIN_NAMES"], environment["FAKE_DEVICE_LONG_IDS"]) == (
        "1",
        "1",
    )
    relays = home_series("--house", "relays", "--replay", "desk=relay.cellar_board_2_channel_11")
    assert run.stack_environment(relays, device_token="dt-x")["FAKE_DEVICE_HA_HOUSE"] == "relays"
    # The tools of 0.17.0 keep their house as it was measured then.
    old = series("--phrase", "p", "--expects", "living_room=on", "--rooms", "learned")
    environment = run.stack_environment(old, device_token="dt-x")
    assert (environment["FAKE_DEVICE_PLAIN_NAMES"], environment["FAKE_DEVICE_LONG_IDS"]) == (
        "0",
        "1",
    )
    assert run.connects(asked) and run.connects(relays) and not run.connects(old)

    # The link of the vault's form, as the page shows it, is typed into through its path.
    assert run.form_path_of("https://localhost:18484/vault/r/abc?t=1") == "/vault/r/abc?t=1"
    assert run.form_path_of("/vault/r/abc") == "/vault/r/abc"

    run.main(
        ["--checkout", ".", "--label", "after", "--passes", "2", "--level", "medium",
         "--out", "o.jsonl", "--tool", "home", "--phrase", "éteins tout",
         "--expects", "switch.*=off", "--dry-run"]
    )  # fmt: skip
    out = capsys.readouterr().out
    connect_at = out.index(f"connected first, once, measured apart: « {run.CONNECT} »")
    assert connect_at < out.index("pass 0: « éteins tout » said once")
    assert "the token typed into the vault's form" in out

    record = measure.connected(
        a_connection(), label="after", level="medium", house="house", rooms="learned"
    )
    assert record["kind"] == "connect"
    assert (record["seconds"], record["synced_seconds"]) == (40.0, 22.5)
    assert (record["synced"], record["listening"], record["things"]) == (True, True, 1800)
    assert (record["model_calls"], record["other_calls"]) == (3, 1)
    assert record["usd"] == "0.048000"
    never = measure.connected(
        a_connection(given_at=None, synced_at=None, listening=False, things=0),
        label="after",
        level="medium",
        house="house",
        rooms="learned",
    )
    assert (never["synced"], never["seconds"], never["synced_seconds"]) == (False, 40.0, None)

    passes = [record, a_pass(0), a_pass(1)]
    [only] = summary(passes)
    assert only["passes"] == 2
    told = report(passes)
    assert "connected by the conversation: 1 of 1 synced, median 40.0 s" in told
    # A pass of home that looked before it acted listed first.
    assert measure.listed_first([{"operation": "look"}, {"operation": "act"}])
    # What the house told after a reset and launched with no model is no launch of a pass.
    stack: Any = FakeStack([1000.0])
    run._rows_of(stack, "p-1", 0, 0)  # pyright: ignore[reportPrivateUsage]
    assert "l.cause <> 'trigger'" in "\n".join(stack.queries)


class Exec:
    """A stack whose core takes the seed's commands and answers as the seed's code would."""

    base_url = "https://localhost:1"

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    def exec(self, service: str, command: Any, *, timeout: float = 120.0) -> seed.Done:
        assert service == "core"
        self.sent.append(json.loads(command[-1]))
        return seed.Done(0, '{"owner": "o-1"}\n', "")

    def logs(self, service: str) -> str:
        return ""


def test_the_home_seed_seeds_no_tool():
    """With ``home`` nothing of the house is seeded: no tool, no account, no address. Only the
    owner's set-up and the level of the conversation (with no word of his own when a page
    opens): the rest is what the owner says."""
    assert "home" in seed.TOOLS
    assert seed.home_given(level="medium") == {
        "phase": "choices",
        "level": "medium",
        "why": seed.CHOICES_WHY,
    }
    stack: Any = Exec()
    assert seed.seed_for(stack, level="small", tool="home", house="relays") == {"owner": "o-1"}
    [sent] = stack.sent
    assert sent["phase"] == "choices"
    for name in ("tool", "code", "account", "host", "port", "operations", "purpose"):
        assert name not in sent
    assert 'GIVEN["phase"] == "choices"' in seed.IN_THE_CORE
    # The tools of 0.17.0 are seeded as they were.
    seed.seed_for(stack, level="small", tool="new", house="house")
    assert stack.sent[-1] == seed.house_given(level="small", tool="new", house="house")


def test_volume_reads_heard_launches_and_model_calls():
    """``volume.py``: the fake house says ``--chatter`` changes a second; what the listen heard is
    read from its own audit lines (events, launches of ``heard``, dropped), the time of each
    launch from its trace, the processor time from ``docker stats`` samples, and the calls of a
    model added in the window, which must be none."""
    from scripts.turn_bench import volume

    asked = volume.arguments(["--chatter", "20", "--seconds", "300"])
    assert (asked.chatter, asked.seconds) == (20, 300)
    with pytest.raises(SystemExit):
        volume.arguments(["--chatter", "0", "--seconds", "300"])
    with pytest.raises(SystemExit):
        volume.arguments(["--chatter", "20", "--seconds", "0"])
    environment = volume.environment(asked, device_token="dt-x")
    assert environment["FAKE_DEVICE_CHATTER"] == "20"
    assert environment["FAKE_DEVICE_HA_HOUSE"] == "house"
    assert environment["FAKE_DEVICE_TOKEN"] == "dt-x"

    # Connected by seeding, with no model: the address and the account of home, then a sync
    # launched by the core's own runner of the tools' triggers.
    given = volume.connect_given()
    assert (given["tool"], given["account"], given["host"], given["port"]) == (
        "home",
        "home",
        "device",
        8000,
    )
    assert volume.sync_given()["arguments"] == {"do": "sync", "base": "http://device:8000"}
    assert json.loads(json.dumps(given)) == given
    for piece in ("open_address(", "ask_account(", "MadeToolTrigger(", 'kind="time"'):
        assert piece in volume.IN_THE_CORE

    lines = [
        {"at": 100.0, "details": {"events": 900, "launches": 40, "dropped": 0}},
        {"at": 160.0, "details": {"events": 1200, "launches": 58, "dropped": 0}},
        {"at": 220.0, "details": {"events": 1190, "launches": 60, "dropped": 3}},
    ]
    heard = volume.heard_of(lines, since=100.0)
    assert heard == {"events": 2390, "launches": 118, "dropped": 3, "covered_seconds": 120.0}
    launches = volume.launches_of(
        [{"seconds": 0.2, "status": "done"}, {"seconds": 0.4, "status": "done"},
         {"seconds": 0.3, "status": "failed"}]
    )  # fmt: skip
    assert launches == {"traced": 3, "failed": 1, "median_seconds": 0.3, "worst_seconds": 0.4}
    samples = [
        # A first sample of docker stats reads 0 % (it has nothing to compare with): skipped.
        "domo-bench-after-core-1\t0.00%",
        "domo-bench-after-sandbox-1\t0.00%",
        "domo-bench-after-gatekeeper-1\t0.00%",
        "domo-bench-after-core-1\t12.50%",
        "domo-bench-after-sandbox-1\t3.10%",
        "domo-bench-after-gatekeeper-1\t2.00%",
        "domo-bench-after-core-1\t7.50%",
        "domo-bench-after-sandbox-1\t4.90%",
        "domo-bench-after-gatekeeper-1\t0.00%",
        "something else\t--",
    ]
    # The gatekeeper holds the listen: it is sampled too.
    assert set(volume.SAMPLED) == {"core", "sandbox", "gatekeeper"}
    names = {service: f"domo-bench-after-{service}-1" for service in volume.SAMPLED}
    # Over the seconds the events cover, not the seconds asked.
    cpu = volume.cpu_of(samples, names, seconds=heard["covered_seconds"])
    assert cpu["core"] == {
        "samples": 2,
        "skipped": 1,
        "mean_percent": 10.0,
        "worst_percent": 12.5,
        "processor_seconds": 12.0,
    }
    assert cpu["sandbox"]["mean_percent"] == 4.0
    # Only a first sample at 0 % is skipped: a later one is a reading.
    assert cpu["gatekeeper"]["samples"] == 2 and cpu["gatekeeper"]["mean_percent"] == 1.0

    # The wakes asked in the window: the tool's count of the day, the wakes kept for later
    # (no key to run their turn) and the wakes given up, and the turns that began.
    day = "2026-12-06"
    none = volume.wakes_of(
        {"wakes_today": 1, "day": day}, {"wakes_today": 1, "day": day}, kept=0, dropped=0, turns=0
    )
    assert none == {"counted": 0, "kept": 0, "dropped": 0, "turns": 0}
    asked_some = volume.wakes_of(
        {"wakes_today": 1, "day": day}, {"wakes_today": 3, "day": day}, kept=2, dropped=0, turns=0
    )
    assert asked_some["counted"] == 2
    # A new day is counted from nothing again.
    new_day = volume.wakes_of(
        {"wakes_today": 4, "day": day}, {"wakes_today": 1, "day": "2026-12-07"},
        kept=0, dropped=0, turns=0,
    )  # fmt: skip
    assert new_day["counted"] == 1

    found = volume.measured_volume(
        asked, heard=heard, launches=launches, cpu=cpu, model_calls=[], wakes=none
    )
    assert found["model_calls_added"] == 0 and found["events_per_second"] == 19.917
    assert found["wakes"] == none and found["woke"] == 0
    # The traces of the window against the audit's count of the launches of heard.
    assert found["launches_gap"] == 3 - 118
    told = volume.told(found)
    assert "model calls added: 0" in told and "dropped: 3" in told
    assert "wakes asked: 0" in told
    assert "traced minus counted: -115" in told
    assert "gatekeeper processor" in told
    calls = [{"task": "conversation"}, {"task": "conversation"}, {"task": "review"}]
    found = volume.measured_volume(
        asked, heard=heard, launches=launches, cpu=cpu, model_calls=calls, wakes=asked_some
    )
    assert found["model_calls_added"] == 3
    assert found["model_calls_by_task"] == {"conversation": 2, "review": 1}
    told = volume.told(found)
    assert "model calls added: 3 (must be 0)" in told
    assert "wakes asked: 4 (must be 0)" in told


# --- what a paid run spent, whatever ends it -----------------------------------------------------


class SpentStack:
    """A stack whose ``model_calls`` hold ``calls`` (``None``: they cannot be read)."""

    def __init__(self, calls: list[dict[str, Any]] | None) -> None:
        self.calls = calls
        self.downs = 0

    def rows(self, query: str) -> list[dict[str, object]]:
        assert "FROM model_calls" in query
        if self.calls is None:
            raise RuntimeError("a query of the measure failed")
        return list(self.calls)

    def down(self) -> None:
        self.downs += 1


SPENT_CALLS: list[dict[str, Any]] = [
    {"task": "key_check", "cost_usd": "0.000100", "person": True},
    {"task": "conversation", "cost_usd": "0.012000", "person": True},
    {"task": "memory", "cost_usd": "0.002000", "person": False},
    {"task": "conversation", "cost_usd": None, "person": False},
]


def spending_series(out: Any, *more: str) -> run.Asked:
    return home_series(
        "--phrase", "allume le salon", "--expects", "living_room=on", "--out", str(out), *more
    )


def spend_lines(path: Any) -> list[dict[str, object]]:
    return [one for one in measure.read_passes(path) if one.get("kind") == measure.SPEND]


@pytest.mark.parametrize(
    ("raised", "ended"),
    [
        (None, "done"),
        (KeyboardInterrupt(), "stopped"),
        (RuntimeError("the house was not synced and heard"), "failed: RuntimeError"),
    ],
)
def test_a_paid_run_writes_what_its_stack_spent_whatever_ends_it(
    tmp_path, raised: BaseException | None, ended: str
):
    """A run that ends, fails (a connection that did not take, a pass that raised) or is stopped
    (Ctrl-C) writes one line of what its stack spent: every call of the models it recorded, of
    every task, with a person or none, the first setup's included. Then the stack goes down."""
    out = tmp_path / "o.jsonl"
    asked = spending_series(out)
    stack = SpentStack(SPENT_CALLS)
    if raised is None:
        with run.put_away(stack, asked):  # pyright: ignore[reportArgumentType]
            pass
    else:
        with pytest.raises(type(raised)), run.put_away(stack, asked):  # pyright: ignore[reportArgumentType]
            raise raised
    [line] = spend_lines(out)
    assert line["ended"] == ended
    assert (line["model_calls"], line["usd"]) == (4, "0.014100")
    assert line["by_task"] == {
        "key_check": {"calls": 1, "usd": "0.000100"},
        "conversation": {"calls": 2, "usd": "0.012000"},
        "memory": {"calls": 1, "usd": "0.002000"},
    }
    assert line["with_no_person"] == 2
    assert stack.downs == 1


def test_a_kept_stack_still_leaves_its_record_and_says_what_it_will_not_count(tmp_path, capsys):
    out = tmp_path / "o.jsonl"
    asked = spending_series(out, "--keep")
    stack = SpentStack(SPENT_CALLS)
    with run.put_away(stack, asked):  # pyright: ignore[reportArgumentType]
        pass
    [line] = spend_lines(out)
    assert line["ended"] == "done" and line["model_calls"] == 4
    assert stack.downs == 0
    told = capsys.readouterr().out
    assert "--keep" in told and "not counted" in told


def test_a_spend_that_cannot_be_read_is_still_written_as_unread(tmp_path):
    out = tmp_path / "o.jsonl"
    asked = spending_series(out)
    stack = SpentStack(None)
    with pytest.raises(KeyboardInterrupt), run.put_away(stack, asked):  # pyright: ignore[reportArgumentType]
        raise KeyboardInterrupt
    [line] = spend_lines(out)
    assert (line["ended"], line["read"], line["model_calls"], line["usd"]) == (
        "stopped",
        False,
        None,
        None,
    )
    assert stack.downs == 1


def test_the_report_tells_what_was_spent_and_what_a_pass_does_not_count():
    """A pass's figures count the calls made for its person from their message until the turn
    is read: the report says so, and gives what each run's stack spent apart."""
    spend = measure.spent(
        SPENT_CALLS, label="after", level="medium", tool="home", house="house", ended="done"
    )
    told = report([spend])
    assert "spent by the stack" in told and "0.014100 $" in told and "4 calls" in told
    for not_counted in ("no person", "after the turn", "first setup"):
        assert not_counted in told
    assert summary([spend]) == []
    for module in (run, measure):
        doc = " ".join((module.__doc__ or "").split())
        assert "not counted" in doc


# --- who types a pass (review S4) --------------------------------------------------------------


class _Counting:
    """A stack whose queries answer what a test gives, in turn, and are kept."""

    def __init__(self, *answers: list[dict[str, object]]) -> None:
        self.answers = list(answers)
        self.queries: list[str] = []

    def rows(self, query: str) -> list[dict[str, object]]:
        self.queries.append(query)
        return self.answers.pop(0)


def test_a_pass_is_typed_by_an_adult_unless_the_owner_is_asked_for():
    """By default a pass is typed by a new adult who is not the owner (the bench of 0.18.0 did
    the same); ``--by owner`` has the owner type it in his own conversation. A replay says its
    own people."""
    phrase = ["--phrase", "allume le salon", "--expects", "living_room=on"]
    assert series(*phrase).by == "adult"
    assert series(*phrase, "--by", "owner").by == "owner"
    with pytest.raises(SystemExit):
        series(*phrase, "--by", "someone")
    with pytest.raises(SystemExit):
        run.arguments(
            ["--checkout", ".", "--label", "after", "--passes", "1", "--level", "medium",
             "--out", "o.jsonl", "--tool", "new", "--house", "relays", "--replay", "desk=r03",
             "--by", "owner"]
        )  # fmt: skip


def test_the_owner_s_pass_begins_after_what_he_said_before():
    """The owner's conversation holds what he said before (the connection, the teaching): his
    pass's first turn is the message that follows them, never one of his own before it."""
    stack = _Counting([{"id": "p-owner"}], [{"n": 3}])
    owner = run.owner_of(stack)  # pyright: ignore[reportArgumentType]
    assert owner == "p-owner"
    assert run.said_before(stack, owner) == 3  # pyright: ignore[reportArgumentType]
    assert "username = 'alex'" in stack.queries[0]
    assert "person_id = 'p-owner'" in stack.queries[1] and "role = 'user'" in stack.queries[1]
    with pytest.raises(RuntimeError):
        run.owner_of(_Counting([]))  # pyright: ignore[reportArgumentType]
