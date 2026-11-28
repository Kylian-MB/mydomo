"""The pure parts of the measuring script (``scripts/turn_bench``): what a pass is taken to have
done, read from rows; the summary of a series; the lines of the core's log; and that the key of
the model is never an argument nor printed. No Docker, no model."""

from typing import Any

import pytest

from scripts.turn_bench import measure, run
from scripts.turn_bench.measure import Rows, expected_of, measured, read_log, report, summary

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


def test_a_pass_that_only_looked_did_not_do_the_right_thing():
    """He listed the house (an action that was done) and switched nothing: the thing expected
    did not change, whatever its state says."""
    looked = rows(changed=[], switches=SWITCHES | {"switch.living_room": "off"})
    found = measured(looked, LIVING_ROOM_OFF, label="after", phrase="p", index=0)
    assert (found["acted"], found["right"]) == (True, False)


def test_what_must_be_switched_on_starts_off():
    assert run.starting_off(expected_of("switch.living_room=on, switch.hall=off")) == [
        "switch.living_room"
    ]
    assert run.starting_off(expected_of("switch.*=off")) == []
    assert run.reset_path(["switch.living_room", "switch.office"]) == (
        "/house/reset?off=switch.living_room&off=switch.office"
    )
    assert run.reset_path([]) == "/house/reset"
    with pytest.raises(SystemExit):
        run.arguments(
            ["--checkout", ".", "--label", "after", "--phrase", "p", "--expects", "switch.*=on",
             "--passes", "1", "--level", "small", "--out", "o.jsonl"]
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
        ]
    )  # fmt: skip
    planned = run.planned(args)
    assert [p.after_a_pause for p in planned] == [False, False, True, True, True]
    assert [p.index for p in planned] == [0, 1, 2, 3, 4]
    assert run.shelf_minutes(args) == "0.02"
    warm = run.arguments(
        ["--checkout", ".", "--label", "after", "--phrase", "p", "--expects", "switch.office=on",
         "--passes", "2", "--level", "small", "--warm", "--out", "o.jsonl"]
    )  # fmt: skip
    assert run.shelf_minutes(warm) == "10"
    assert [p.after_a_pause for p in run.planned(warm)] == [False, False]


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
    with pytest.raises(SystemExit):
        run.key_of({})

    wanted = [
        "--checkout", str(tmp_path), "--label", "after", "--phrase", "switch it all off",
        "--expects", "switch.*=off", "--passes", "2", "--level", "medium", "--out",
        str(tmp_path / "out.jsonl"), "--dry-run",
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


def test_the_bench_modules_say_what_they_are():
    assert measure.__doc__ and run.__doc__
