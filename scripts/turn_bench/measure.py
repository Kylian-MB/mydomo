"""What a pass of the measuring script did, read from rows, and the summary of a series.

Pure: nothing here starts a container, reads a database or calls a model. ``run`` reads the rows
of a pass (the person's message, the calls of the models, the actions, the launches, what the
fake house says changed, and, on the branch, the core's log) and hands them over as ``Rows``.

A pass gives (``measured``): how long the turn took, the seconds to its first action and to its
last, how many calls of the conversation's model, the tokens (in, read from the cache, written to
it, out), the dollars, the launches, the calls thrown away, whether a request held the whole
listing again, and what the pass really did: ``acted`` (at least one action was done) and
``right`` (each thing ``--expects`` names changed and is as it says, and nothing else
changed; for ``switch.*``, every switch is as it says at the end and nothing but switches
changed: a pass starts with a few of them the other way, ``run.START_ON``). On the branch the
log adds the thinking tokens and the time to the first word.

A summary (``summary``, ``report``) is given per series, and apart for the passes made after a
pause: the median and the worst time of the passes that did the right thing (a pass that did
nothing, or the wrong thing, is counted apart: its time is not a time of the act), how many took
more than 15 seconds, how many were right, and how many passes made how many calls of the model.
The passes that acted and were not right are told apart too: their median and worst time, and
how many things each of them changed.
"""

import json
import re
import statistics
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Final, cast

# A row as the database gives it (``json_agg``), and a pass as it is written (one JSON line).
Row = Mapping[str, object]
Pass = dict[str, object]

# The task of the calls that write the reply.
CONVERSATION: Final = "conversation"
# Above this many input tokens, a call made after the first one held a whole listing.
LISTING_TOKENS: Final = 60_000
# The time a request on many devices must not pass (ruling R1).
TOO_LONG_SECONDS: Final = 15.0
# What ``--expects`` names for every switch of the house.
EVERY_SWITCH: Final = "switch.*"
STATES: Final = ("on", "off")


@dataclass(frozen=True)
class Rows:
    """What was read of one pass. Times are seconds since the epoch.

    ``asked_at`` is when the person's message was stored and ``ended_at`` when the turn was
    settled (``None``: it never was). ``calls`` are the calls of the models made for the person
    since the message (``task``, ``started``, ``settled``, the four token counts, ``cost_usd``);
    ``actions`` the actions of the reply (``tool``, ``status``, ``at``); ``launches`` the
    launches of the tool (``at``, ``seconds``, ``status``). ``changed`` are the things of the
    house whose state changed during the pass and ``switches`` the state of each switch after
    it. ``log`` is the core's log of the pass (empty where it says nothing of a turn)."""

    asked_at: float
    ended_at: float | None
    calls: Sequence[Row]
    actions: Sequence[Row]
    launches: Sequence[Row]
    changed: Sequence[str]
    switches: Mapping[str, str]
    log: str = ""


def expected_of(text: str) -> dict[str, str]:
    """What ``--expects`` says the house must be after a pass: ``<id>=<state>``, several
    separated by commas; ``switch.*=off`` for every switch. ``ValueError`` when it cannot be
    read."""
    expected: dict[str, str] = {}
    for part in text.split(","):
        name, _, state = part.strip().partition("=")
        if not name or state not in STATES:
            raise ValueError(f"--expects takes <id>=on|off, separated by commas: {part.strip()!r}")
        expected[name] = state
    return expected


def _number(row: Row, key: str) -> float:
    value = row.get(key)
    return float(value) if isinstance(value, int | float | str | Decimal) else 0.0


def _whole(row: Row, key: str) -> int:
    return int(_number(row, key))


def _is_right(rows: Rows, expected: Mapping[str, str]) -> bool:
    """Whether the house is as expected because of the pass, and nothing else changed: each
    thing named changed (a pass starts with it the other way, ``run.off_at_start``) and is in
    the state asked, and no other thing changed. With ``switch.*``, every switch that is not
    named is in that state at the end, and what else changed is switches alone (those the pass
    found the other way): strict, a single switch left makes the pass wrong."""
    named = {name: state for name, state in expected.items() if name != EVERY_SWITCH}
    every = expected.get(EVERY_SWITCH)
    if not named and every is None:
        return False
    if any(rows.switches.get(name) != state for name, state in named.items()):
        return False
    changed = set(rows.changed)
    if not set(named) <= changed:
        return False
    others = changed - set(named)
    if every is None:
        return not others
    rest = {name: state for name, state in rows.switches.items() if name not in named}
    return (
        bool(changed)
        and bool(rows.switches)
        and all(state == every for state in rest.values())
        and others <= set(rest)
    )


def _discarded(conversation: Sequence[Row], actions: Sequence[Row]) -> int:
    """How many calls of the conversation were thrown away: asked again with no action made
    between the call and the next one (the last call writes the reply)."""
    count = 0
    for call, following in zip(conversation, conversation[1:], strict=False):
        began, next_began = _number(call, "started"), _number(following, "started")
        if not any(began <= _number(action, "at") <= next_began for action in actions):
            count += 1
    return count


_MODEL_CALL: Final = re.compile(
    r"model call: task=(?P<task>\S+) model=(?P<model>\S+) effort=(?P<effort>\S+) "
    r"seconds=(?P<seconds>\d+\.\d+) first=(?P<first>\d+\.\d+|none) in=(?P<input>\d+) "
    r"cache_read=(?P<cache_read>\d+) cache_write=(?P<cache_write>\d+) out=(?P<out>\d+) "
    r"thinking=(?P<thinking>\d+) cut=(?P<cut>True|False)\s*$"
)
_TURN_ENDED: Final = re.compile(
    r"turn ended: reply=(?P<reply>[0-9a-f-]{36}) status=(?P<status>\S+) "
    r"seconds=(?P<seconds>\d+\.\d+) prepared=(?P<prepared>\d+\.\d+) "
    r"model_calls=(?P<model_calls>\d+) actions=(?P<actions>\d+) "
    r"kept_aside=(?P<kept_aside>\d+) tools_declared=(?P<tools_declared>\d+)\s*$"
)


def read_log(text: str) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """The ``model call`` lines and the ``turn ended`` lines of a log of the core, in order
    (``domo_core.llm.metered``, ``domo_core.conversation.turn``). A log that has none (the
    product before this piece) gives two empty lists."""
    calls: list[dict[str, object]] = []
    turns: list[dict[str, object]] = []
    for line in text.splitlines():
        call = _MODEL_CALL.search(line)
        if call is not None:
            calls.append(
                {
                    "task": call["task"],
                    "model": call["model"],
                    "effort": call["effort"],
                    "seconds": float(call["seconds"]),
                    "first": None if call["first"] == "none" else float(call["first"]),
                    "input": int(call["input"]),
                    "cache_read": int(call["cache_read"]),
                    "cache_write": int(call["cache_write"]),
                    "out": int(call["out"]),
                    "thinking": int(call["thinking"]),
                    "cut": call["cut"] == "True",
                }
            )
            continue
        turn = _TURN_ENDED.search(line)
        if turn is not None:
            turns.append(
                {
                    "reply": turn["reply"],
                    "status": turn["status"],
                    "seconds": float(turn["seconds"]),
                    "prepared": float(turn["prepared"]),
                    "model_calls": int(turn["model_calls"]),
                    "actions": int(turn["actions"]),
                    "kept_aside": int(turn["kept_aside"]),
                    "tools_declared": int(turn["tools_declared"]),
                }
            )
    return calls, turns


def _from_the_log(log: str) -> dict[str, object]:
    """What the log adds to a pass: the thinking tokens of the conversation's calls, the time to
    the first word (the turn's preparation, then the first item of its first call), how many
    results were set aside and how many tools the last call declared. Empty values where the log
    says nothing."""
    calls, turns = read_log(log)
    conversation = [call for call in calls if call["task"] == CONVERSATION]
    found: dict[str, object] = {
        "thinking_tokens": None,
        "first_word_seconds": None,
        "kept_aside": None,
        "tools_declared": None,
    }
    if conversation:
        found["thinking_tokens"] = sum(int(str(call["thinking"])) for call in conversation)
    if turns:
        turn = turns[-1]
        found["kept_aside"] = turn["kept_aside"]
        found["tools_declared"] = turn["tools_declared"]
        first = conversation[0]["first"] if conversation else None
        if isinstance(first, float):
            found["first_word_seconds"] = round(float(str(turn["prepared"])) + first, 3)
    return found


def measured(
    rows: Rows,
    expected: Mapping[str, str],
    *,
    label: str,
    phrase: str,
    index: int,
    after_a_pause: bool = False,
    warm: bool = False,
    level: str = "",
) -> Pass:
    """One pass, as it is written and summed up (see the module docstring)."""
    conversation = sorted(
        (call for call in rows.calls if call.get("task") == CONVERSATION),
        key=lambda call: _number(call, "started"),
    )
    done = [action for action in rows.actions if action.get("status") == "done"]
    at = sorted(_number(action, "at") for action in rows.actions)
    usd = sum((Decimal(str(call.get("cost_usd") or "0")) for call in rows.calls), Decimal(0))
    found: Pass = {
        "label": label,
        "phrase": phrase,
        "level": level,
        "index": index,
        "after_a_pause": after_a_pause,
        "warm": warm,
        "turn_seconds": None if rows.ended_at is None else round(rows.ended_at - rows.asked_at, 3),
        "first_action_seconds": round(at[0] - rows.asked_at, 3) if at else None,
        "last_action_seconds": round(at[-1] - rows.asked_at, 3) if at else None,
        "model_calls": len(conversation),
        "other_calls": len(rows.calls) - len(conversation),
        "tokens_in": sum(_whole(call, "input_tokens") for call in conversation),
        "cache_read": sum(_whole(call, "cache_read_tokens") for call in conversation),
        "cache_write": sum(_whole(call, "cache_write_tokens") for call in conversation),
        "tokens_out": sum(_whole(call, "output_tokens") for call in conversation),
        "usd": f"{usd:.6f}",
        "launches": len(rows.launches),
        "discarded": _discarded(conversation, rows.actions),
        "held_the_listing": any(
            _whole(call, "input_tokens") > LISTING_TOKENS for call in conversation[1:]
        ),
        "acted": bool(done),
        "right": bool(done) and _is_right(rows, expected),
        "changed": list(rows.changed),
    }
    found.update(_from_the_log(rows.log))
    return found


def _series_of(passes: Iterable[Pass]) -> dict[tuple[str, str, str, bool, bool], list[Pass]]:
    series: dict[tuple[str, str, str, bool, bool], list[Pass]] = {}
    for one in passes:
        key = (
            str(one["label"]),
            str(one["phrase"]),
            str(one.get("level", "")),
            bool(one.get("warm", False)),
            bool(one["after_a_pause"]),
        )
        series.setdefault(key, []).append(one)
    return series


def summary(passes: Iterable[Pass]) -> list[dict[str, object]]:
    """One summary per series (a label, a phrase, a level, warm or not), the passes made after a
    pause apart, in the order the series first appear."""
    told: list[dict[str, object]] = []
    for (label, phrase, level, warm, paused), ones in _series_of(passes).items():
        right = [one for one in ones if one["right"]]
        times = [
            float(str(one["turn_seconds"])) for one in right if one["turn_seconds"] is not None
        ]
        wrong = [one for one in ones if one["acted"] and not one["right"]]
        wrong_times = [
            float(str(one["turn_seconds"])) for one in wrong if one["turn_seconds"] is not None
        ]
        by_calls = Counter(str(one["model_calls"]) for one in ones)
        told.append(
            {
                "label": label,
                "phrase": phrase,
                "level": level,
                "warm": warm,
                "after_a_pause": paused,
                "passes": len(ones),
                "right": len(right),
                "did_nothing": sum(1 for one in ones if not one["acted"]),
                "wrong": len(wrong),
                "median_seconds": statistics.median(times) if times else None,
                "worst_seconds": max(times) if times else None,
                "over_15_s": sum(1 for seconds in times if seconds > TOO_LONG_SECONDS),
                # The passes that acted and were not right, apart: their times, and how many
                # things each changed.
                "wrong_median_seconds": statistics.median(wrong_times) if wrong_times else None,
                "wrong_worst_seconds": max(wrong_times) if wrong_times else None,
                "wrong_changed": sorted(len(cast(list[object], one["changed"])) for one in wrong),
                "by_model_calls": dict(sorted(by_calls.items())),
                "discarded": sum(int(str(one["discarded"])) for one in ones),
                "held_the_listing": sum(1 for one in ones if one["held_the_listing"]),
                "usd": f"{sum((Decimal(str(one['usd'])) for one in ones), Decimal(0)):.6f}",
            }
        )
    return told


def report(passes: Iterable[Pass]) -> str:
    """The summaries in words, one paragraph per series."""
    lines: list[str] = []
    for series in summary(passes):
        when = "after a pause" if series["after_a_pause"] else "back to back"
        kind = f"{series['label']}, {series['level'] or 'level not said'}"
        if series["warm"]:
            kind += ", warm"
        lines.append(f"{kind}, {when}: « {series['phrase']} »")
        lines.append(
            f"  {series['right']} of {series['passes']} right "
            f"({series['did_nothing']} did nothing, {series['wrong']} did the wrong thing)"
        )
        if series["median_seconds"] is None:
            lines.append("  no pass did the right thing: no time of the act")
        else:
            lines.append(
                f"  median {series['median_seconds']} s, worst {series['worst_seconds']} s, "
                f"{series['over_15_s']} above 15 s (of the right ones)"
            )
        if series["wrong_median_seconds"] is not None:
            counts = ", ".join(str(count) for count in cast(list[int], series["wrong_changed"]))
            lines.append(
                f"  acted but not right: median {series['wrong_median_seconds']} s, worst "
                f"{series['wrong_worst_seconds']} s; things changed: {counts}"
            )
        by_calls = cast(dict[str, int], series["by_model_calls"])
        calls = ", ".join(f"{count} with {made} calls" for made, count in by_calls.items())
        lines.append(f"  passes by calls of the model: {calls}")
        lines.append(
            f"  {series['discarded']} calls thrown away, {series['held_the_listing']} passes "
            f"held the whole listing again, {series['usd']} $"
        )
    return "\n".join(lines)


def write_pass(path: Path, one: Pass) -> None:
    """Add ``one`` to the file of a run, one JSON line per pass."""
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(one, ensure_ascii=False) + "\n")


def read_passes(path: Path) -> list[Pass]:
    """The passes of a file written by ``write_pass``."""
    passes: list[Pass] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            loaded = json.loads(line)
            if isinstance(loaded, dict):
                passes.append({str(key): value for key, value in loaded.items()})  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
    return passes
