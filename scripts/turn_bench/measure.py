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

Since piece B a pass also keeps the calls of the other tasks by task (``other_tasks``: how many
and their seconds, the check of an answer, ``done_check``, among them), the seconds from the end
of the last call of the conversation's model to the turn settled (``after_last_word_seconds``:
what the check adds to a reply with no action), how many memories the turn kept
(``memory_keeps``), whether it listed the house before it acted (``listed_first``) and what the
log tells of the check (``gap``). A series with nothing expected (``--no-action``) is right when
nothing changed. A replay of the owner's example (``replay``) is a line of its own, summed apart
(``replay.replay_summary``).
Since 0.18.0 a series of the tool ``home`` begins with the owner connecting Home Assistant in his
own conversation (``connected``: a line of its own, ``kind`` ``connect``, measured once per series
and summed apart: its seconds, how long the sync took once the token was given, whether the
world was filled and the house heard, the calls of the models and what they cost).

What a pass counts is the calls made for its person from their message until the turn is read:
calls with no person (a wake for the house, the upkeep), calls after the turn was read (a review
of the memory, texts written in the background), each stack's first setup (the key's check, its
first texts) and the owner's teaching are not counted in it (``NOT_COUNTED``, said with the
report). Every run also writes, whatever ended it, one line of what its stack spent (``spent``,
``kind`` ``spend``): every call of the models its database recorded, by task.

What was read is kept too, not only summed: ``each_call`` (per call of the conversation's model:
when it began since the message, how long, its tokens, and from the log its first item, its
level, its thinking and whether it could call a tool), ``each_launch`` (the tool, the name of
the operation its program began, when it began, how long: names and times, never an argument of
a call), ``each_action`` (the tool of each action and when it was recorded),
``prepared_seconds``, ``reply`` (the first 300 characters of the words of the turn, ``None``
when not read: the bench's own house, no real person) and ``operations`` (the operation each
launch began, as a replay turn keeps them). Where the product writes no such log line (before
this piece), what only the log tells is ``None``. ``timings`` are the lines the three services
write of their own steps (``domo_common.timing``, shown because the measure asks for them): per
line the service, the work and the milliseconds of each step.

A summary (``summary``, ``report``) is given per series, and apart for the passes made after a
pause: the median and the worst time of the passes that did the right thing (a pass that did
nothing, or the wrong thing, is counted apart: its time is not a time of the act), how many took
more than 15 seconds, how many were right, and how many passes made how many calls of the model.
The passes that acted and were not right are told apart too: their median and worst time, and
how many things each of them changed. And the median timeline (``timeline``): of the right passes
of the most usual shape (so many calls, so many launches), the median preparation and, per call
and per launch, its median start and time. And our own steps (``ours``): per service and work, how
many times it was done in a pass and what each step took in the pass, both as medians.
"""

import json
import re
import statistics
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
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
    launches of the tools (``tool``, ``at`` when it ended, ``seconds``, ``status``). ``changed``
    are the things of the house whose state changed during the pass and ``switches`` the state
    of each switch after it. ``log`` is the core's log of the pass (empty where it says nothing
    of a turn). ``begins`` are the operations the programs began (``tool``, ``operation``,
    ``at``: the audit's own lines, names only) and ``reply`` the words of the turn (``None``:
    not read). ``other_logs`` are the logs of the pass of the other services that time their
    steps, by service. ``verdicts`` are the judge's verdicts kept in the pass (``case``,
    ``verdict``, ``reason``, ``fallback``, ``action_type``, ``at``), and an action's ``seen``
    what its call was on (``conversation.seen``: short values only)."""

    asked_at: float
    ended_at: float | None
    calls: Sequence[Row]
    actions: Sequence[Row]
    launches: Sequence[Row]
    changed: Sequence[str]
    switches: Mapping[str, str]
    log: str = ""
    begins: Sequence[Row] = ()
    reply: str | None = None
    other_logs: Mapping[str, str] = field(default_factory=dict[str, str])
    verdicts: Sequence[Row] = ()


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
    found the other way): strict, a single switch left makes the pass wrong. With nothing
    expected (a phrase that acts on nothing), right when nothing changed."""
    if not expected:
        return not rows.changed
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
    r"thinking=(?P<thinking>\d+) cut=(?P<cut>True|False)(?: choice=(?P<choice>\S+))?\s*$"
)
_TURN_ENDED: Final = re.compile(
    r"turn ended: reply=(?P<reply>[0-9a-f-]{36}) status=(?P<status>\S+) "
    r"seconds=(?P<seconds>\d+\.\d+) prepared=(?P<prepared>\d+\.\d+) "
    r"model_calls=(?P<model_calls>\d+) actions=(?P<actions>\d+) "
    r"kept_aside=(?P<kept_aside>\d+) tools_declared=(?P<tools_declared>\d+)"
    # What the check of the answer came to, since piece B (not read here).
    r"(?: gap=\S+)?\s*$"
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
                    "tool_choice": call["choice"],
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


_GAP: Final = re.compile(r"turn ended: reply=\S+ .* gap=(?P<gap>\S+)\s*$")


def gaps_of(text: str) -> list[str]:
    """What the check of the answer came to, for each ``turn ended`` line of the log that tells
    it (since piece B: ``none``, ``shown``, ``stayed``), in order."""
    return [found["gap"] for line in text.splitlines() if (found := _GAP.search(line))]


# The operations of a tool that list the house, and the one that acts (both shapes of the tool
# seeded for 0.17.0, and the starter tool ``home`` of 0.18.0, whose listing is ``look``).
_LISTING: Final = ("list", "list_all", "list_kind", "look")
_ACTING: Final = "act"
MEMORY_KEEP: Final = "memory_keep"


def listed_first(each_launch: Sequence[Mapping[str, object]]) -> bool:
    """Whether a launch listed the house before the first launch that acted (or at all, when
    none acted)."""
    for launch in each_launch:
        operation = launch.get("operation")
        if operation == _ACTING:
            return False
        if operation in _LISTING:
            return True
    return False


def other_tasks(calls: Sequence[Row]) -> dict[str, dict[str, object]]:
    """The calls of the tasks other than the conversation's, by task in the order they first
    came: how many, and their seconds (reserved to settled), summed."""
    found: dict[str, dict[str, object]] = {}
    for call in sorted(calls, key=lambda one: _number(one, "started")):
        task = str(call.get("task"))
        if task == CONVERSATION:
            continue
        seconds = _number(call, "settled") - _number(call, "started") if call.get("settled") else 0
        one = found.setdefault(task, {"calls": 0, "seconds": 0.0})
        one["calls"] = int(str(one["calls"])) + 1
        one["seconds"] = round(float(str(one["seconds"])) + seconds, 3)
    return found


def _after_last_word(rows: Rows, conversation: Sequence[Row]) -> float | None:
    """From the end of the last call of the conversation's model to the turn settled."""
    settled = [_number(call, "settled") for call in conversation if call.get("settled")]
    if rows.ended_at is None or not settled:
        return None
    return round(rows.ended_at - max(settled), 3)


_TIMED: Final = re.compile(
    r"timed: what=(?P<what>[a-z]+(?:[._][a-z]+)*) id=\S+"
    r"(?P<steps>(?: [a-z]+(?:_[a-z]+)*_ms=\d+\.\d)+)\s*$"
)


def read_timings(text: str, service: str) -> list[dict[str, object]]:
    """The timing lines of the log ``text`` of ``service`` (``domo_common.timing``), in order:
    the work and the milliseconds of each step. The id of a line is not kept."""
    found: list[dict[str, object]] = []
    for line in text.splitlines():
        timed = _TIMED.search(line)
        if timed is None:
            continue
        steps: dict[str, float] = {}
        for part in timed["steps"].split():
            name, _, value = part.partition("_ms=")
            steps[name] = float(value)
        found.append({"service": service, "what": timed["what"], "ms": steps})
    return found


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
        "prepared_seconds": None,
    }
    if conversation:
        found["thinking_tokens"] = sum(int(str(call["thinking"])) for call in conversation)
    if turns:
        turn = turns[-1]
        found["kept_aside"] = turn["kept_aside"]
        found["tools_declared"] = turn["tools_declared"]
        found["prepared_seconds"] = turn["prepared"]
        first = conversation[0]["first"] if conversation else None
        if isinstance(first, float):
            found["first_word_seconds"] = round(float(str(turn["prepared"])) + first, 3)
    return found


# How a tool of his is named where it is offered to the model, which is how the audit's line of
# an operation names it; the trace of a launch names it as he named it
# (``domo_core.madetools.offered.OFFERED_PREFIX``: the script imports nothing of the product).
OFFERED_PREFIX: Final = "t_"
# What only the log tells of a call.
_LOGGED: Final = ("first", "effort", "thinking", "tool_choice")
# How far the clock of an audit line may be from the clock of a launch's trace.
_CLOCKS_APART_SECONDS: Final = 0.25


def _each_call(conversation: Sequence[Row], log: str, asked_at: float) -> list[dict[str, object]]:
    """Each call of the conversation's model, in order: from its row, when it began since the
    message, how long it took (reserved to settled) and its tokens; from the log, its first
    item, the time of its stream, its level, its thinking and whether it could call a tool.
    The log is matched by order, and only when it tells as many calls as the rows: otherwise
    what it alone tells is ``None``."""
    logged = [call for call in read_log(log)[0] if call["task"] == CONVERSATION]
    told: Sequence[Mapping[str, object] | None] = (
        logged if len(logged) == len(conversation) else [None] * len(conversation)
    )
    found: list[dict[str, object]] = []
    for row, line in zip(conversation, told, strict=True):
        began = _number(row, "started")
        one: dict[str, object] = {
            "start": round(began - asked_at, 3),
            "seconds": round(_number(row, "settled") - began, 3) if row.get("settled") else None,
            "tokens_in": _whole(row, "input_tokens"),
            "cache_read": _whole(row, "cache_read_tokens"),
            "cache_write": _whole(row, "cache_write_tokens"),
            "out": _whole(row, "output_tokens"),
            "stream_seconds": None if line is None else line["seconds"],
        }
        one.update({key: None if line is None else line[key] for key in _LOGGED})
        found.append(one)
    return found


def _each_launch(
    launches: Sequence[Row], begins: Sequence[Row], asked_at: float
) -> list[dict[str, object]]:
    """Each launch, in the order they began: its tool, when it began since the message (its end
    less its time), how long it ran, how it ended, and the name of the operation its program
    began: the first begin of that tool (named as it is, or as it is offered), not yet given to
    a launch, made while it ran."""
    left = sorted(begins, key=lambda begin: _number(begin, "at"))
    found: list[dict[str, object]] = []
    for launch in sorted(launches, key=lambda one: _number(one, "at") - _number(one, "seconds")):
        ended = _number(launch, "at")
        began = ended - _number(launch, "seconds")
        tool = launch.get("tool")
        begun = next(
            (
                begin
                for begin in left
                if (tool is None or begin.get("tool") in (tool, f"{OFFERED_PREFIX}{tool}"))
                and began - _CLOCKS_APART_SECONDS
                <= _number(begin, "at")
                <= ended + _CLOCKS_APART_SECONDS
            ),
            None,
        )
        if begun is not None:
            left = [begin for begin in left if begin is not begun]
        found.append(
            {
                "tool": tool,
                "operation": None if begun is None else begun.get("operation"),
                "start": round(began - asked_at, 3),
                "seconds": launch.get("seconds"),
                "status": launch.get("status"),
            }
        )
    return found


def usd_of(calls: Sequence[Row]) -> str:
    """What the calls ``calls`` cost, of every task, in dollars with six decimals (the
    ``usd`` of a pass)."""
    total = sum((Decimal(str(call.get("cost_usd") or "0")) for call in calls), Decimal(0))
    return f"{total:.6f}"


# The line of what a run's stack spent (``spent``): one per run, whatever ended it.
SPEND: Final = "spend"
# What the figures of a pass, a connection or a replay turn do not count, said with the report.
NOT_COUNTED: Final = (
    "Not counted in a pass, a connection or a replay turn: calls with no person (a wake for "
    "the house, the upkeep), calls after the turn was read (a review of the memory, texts "
    "written in the background), each stack's first setup (the key's check, its first texts) "
    "and the owner's teaching. The line spent by the stack counts every call its database "
    "recorded when the run ended; still not counted: what a kept stack spends afterwards, and "
    "what a provider bills that the product does not record."
)


def spent(
    calls: Sequence[Row] | None,
    *,
    label: str,
    level: str,
    tool: str,
    house: str,
    ended: str,
) -> Pass:
    """The line of what a run's stack spent (``kind`` ``spend``): every call of the models its
    database holds (``task``, ``cost_usd``, ``person``: whether it was made for someone), of
    every task, by task, and how many were made for no person; ``ended`` says what ended the
    run (``done``, ``stopped``, ``failed: <the kind of error>``). ``calls`` ``None``: they could
    not be read (``read`` false, nothing summed)."""
    line: Pass = {
        "kind": SPEND,
        "label": label,
        "level": level,
        "tool": tool,
        "house": house,
        "ended": ended,
        "read": calls is not None,
        "model_calls": None,
        "usd": None,
        "by_task": {},
        "with_no_person": None,
    }
    if calls is None:
        return line
    by_task: dict[str, list[Row]] = {}
    for call in calls:
        by_task.setdefault(str(call.get("task")), []).append(call)
    line |= {
        "model_calls": len(calls),
        "usd": usd_of(calls),
        "by_task": {
            task: {"calls": len(ones), "usd": usd_of(ones)} for task, ones in by_task.items()
        },
        "with_no_person": sum(1 for call in calls if not call.get("person")),
    }
    return line


def spends_report(lines: Sequence[Pass]) -> list[str]:
    """What each run's stack spent, in words, then what a pass does not count."""
    told: list[str] = []
    for one in lines:
        head = f"{one.get('label')}, {one.get('level')}, spent by the stack ({one.get('ended')})"
        if not one.get("read"):
            told.append(f"{head}: could not be read")
            continue
        by_task = cast(Mapping[str, Mapping[str, object]], one.get("by_task") or {})
        tasks = ", ".join(
            f"{task} {each['calls']} for {each['usd']} $" for task, each in by_task.items()
        )
        told.append(
            f"{head}: {one.get('model_calls')} calls, {one.get('usd')} $ "
            f"({one.get('with_no_person')} for no person; {tasks})"
        )
    return [*told, NOT_COUNTED]


def usd_sum(values: Iterable[object]) -> str:
    """The sum of ``usd`` values as ``usd_of`` writes them (``None`` counts nothing)."""
    total = sum((Decimal(str(value or "0")) for value in values), Decimal(0))
    return f"{total:.6f}"


# How much of a reply a replay keeps per turn: enough to see why he did not act.
REPLY_CHARS: Final = 300


def reply_shown(reply: str | None, chars: int = REPLY_CHARS) -> str | None:
    """The first ``chars`` characters of a reply (``None``: not read)."""
    return None if reply is None else reply[:chars]


def operations_of(rows: Rows) -> list[object]:
    """The operation each launch of the turn began, in order (``None`` where none was read):
    names only, never an argument of a call."""
    launches = _each_launch(rows.launches, rows.begins, rows.asked_at)
    return [launch["operation"] for launch in launches]


def measured(
    rows: Rows,
    expected: Mapping[str, str],
    *,
    label: str,
    phrase: str,
    index: int,
    after_a_pause: bool = False,
    warm: bool = False,
    warm_phrase: str | None = None,
    level: str = "",
) -> Pass:
    """One pass, as it is written and summed up (see the module docstring). ``warm_phrase``:
    what was said at the measured turn of a warm pass, when it is not the phrase again."""
    conversation = sorted(
        (call for call in rows.calls if call.get("task") == CONVERSATION),
        key=lambda call: _number(call, "started"),
    )
    done = [action for action in rows.actions if action.get("status") == "done"]
    at = sorted(_number(action, "at") for action in rows.actions)
    found: Pass = {
        "label": label,
        "phrase": phrase,
        "level": level,
        "index": index,
        "after_a_pause": after_a_pause,
        "warm": warm,
        # What was said at the measured turn of a warm pass; ``None`` for a pass of one turn.
        "warm_phrase": (phrase if warm_phrase is None else warm_phrase) if warm else None,
        "turn_seconds": None if rows.ended_at is None else round(rows.ended_at - rows.asked_at, 3),
        "first_action_seconds": round(at[0] - rows.asked_at, 3) if at else None,
        "last_action_seconds": round(at[-1] - rows.asked_at, 3) if at else None,
        "model_calls": len(conversation),
        "other_calls": len(rows.calls) - len(conversation),
        "tokens_in": sum(_whole(call, "input_tokens") for call in conversation),
        "cache_read": sum(_whole(call, "cache_read_tokens") for call in conversation),
        "cache_write": sum(_whole(call, "cache_write_tokens") for call in conversation),
        "tokens_out": sum(_whole(call, "output_tokens") for call in conversation),
        "usd": usd_of(rows.calls),
        "launches": len(rows.launches),
        "discarded": _discarded(conversation, rows.actions),
        "held_the_listing": any(
            _whole(call, "input_tokens") > LISTING_TOKENS for call in conversation[1:]
        ),
        "acted": bool(done),
        # A phrase that acts on nothing (``--no-action``) is right when nothing changed.
        "right": (bool(done) or not expected) and _is_right(rows, expected),
        "changed": list(rows.changed),
        "each_call": _each_call(conversation, rows.log, rows.asked_at),
        "each_launch": _each_launch(rows.launches, rows.begins, rows.asked_at),
        "each_action": [
            {
                "tool": action.get("tool"),
                "status": action.get("status"),
                "at": round(_number(action, "at") - rows.asked_at, 3),
                # What the call was on (third check V4): the bench's own house, nobody real.
                "seen": action.get("seen"),
            }
            for action in sorted(rows.actions, key=lambda action: _number(action, "at"))
        ],
        # His answer, its first ``REPLY_CHARS`` characters, and what his launches began: why a
        # pass did not act is read there, as in a replay turn (``run.turn_read``).
        "reply": reply_shown(rows.reply),
        "operations": operations_of(rows),
        # Each verdict of the judge in the pass, with its why (third check V4).
        "verdicts": [
            {
                "case": verdict.get("case_kind"),
                "verdict": verdict.get("verdict"),
                "reason": verdict.get("reason"),
                "fallback": verdict.get("fallback"),
                "action_type": verdict.get("action_type"),
                "at": round(_number(verdict, "at") - rows.asked_at, 3),
            }
            for verdict in rows.verdicts
        ],
        "timings": [
            *read_timings(rows.log, "core"),
            *(
                line
                for service, text in rows.other_logs.items()
                for line in read_timings(text, service)
            ),
        ],
    }
    found.update(_from_the_log(rows.log))
    gaps = gaps_of(rows.log)
    found["gap"] = gaps[-1] if gaps else None
    found["other_tasks"] = other_tasks(rows.calls)
    found["after_last_word_seconds"] = _after_last_word(rows, conversation)
    found["memory_keeps"] = sum(1 for action in done if action.get("tool") == MEMORY_KEEP)
    found["listed_first"] = listed_first(cast(list[Mapping[str, object]], found["each_launch"]))
    return found


@dataclass(frozen=True)
class Connection:
    """What was read of the owner connecting Home Assistant in his conversation (``--tool
    home``). Times are seconds since the epoch: ``asked_at`` when he said where it is,
    ``given_at`` when the token was typed into the vault's form (``None``: no form was shown),
    ``synced_at`` when the world first held things (``None``: never), ``settled_at`` when the
    turns it brought (his, and the wake of the first sync) were over. ``listening``: the listen
    of ``home`` was open then; ``things`` what the world held; ``calls`` the calls of the models
    made since he spoke (every task, the wake's among them); ``replies`` the words written to
    him meanwhile (the bench's own house, no real person)."""

    asked_at: float
    given_at: float | None
    synced_at: float | None
    settled_at: float
    listening: bool
    things: int
    calls: Sequence[Row]
    replies: Sequence[str] = ()


CONNECT: Final = "connect"


def connected(connection: Connection, *, label: str, level: str, house: str, rooms: str) -> Pass:
    """The line of a connection by the conversation: never a pass, summed apart."""
    conversation = [call for call in connection.calls if call.get("task") == CONVERSATION]
    synced = connection.synced_at is not None and connection.things > 0
    return {
        "kind": CONNECT,
        "label": label,
        "level": level,
        "house": house,
        "rooms": rooms,
        "seconds": round(connection.settled_at - connection.asked_at, 3),
        "synced_seconds": (
            round(connection.synced_at - connection.given_at, 3)
            if connection.synced_at is not None and connection.given_at is not None
            else None
        ),
        "synced": synced,
        "listening": connection.listening,
        "things": connection.things,
        "model_calls": len(conversation),
        "other_calls": len(connection.calls) - len(conversation),
        "usd": usd_of(connection.calls),
        "replies": [reply_shown(reply) for reply in connection.replies],
    }


def connections_report(lines: Sequence[Pass]) -> list[str]:
    """The connections by the conversation of a file, in words, per label and level."""
    told: list[str] = []
    by: dict[tuple[str, str], list[Pass]] = {}
    for one in lines:
        by.setdefault((str(one.get("label")), str(one.get("level"))), []).append(one)
    for (label, level), ones in by.items():
        synced = [one for one in ones if one.get("synced")]
        median = _median(one.get("seconds") for one in synced) if synced else None
        sync = _median(
            one.get("synced_seconds") for one in synced if one.get("synced_seconds") is not None
        )
        told.append(
            f"{label}, {level}, connected by the conversation: {len(synced)} of {len(ones)} "
            f"synced, median {_absent(median)}, sync after the token {_absent(sync)} (median), "
            f"{sum(1 for one in ones if one.get('listening'))} heard, "
            f"{usd_sum(one.get('usd') for one in ones)} $"
        )
    return told


def ours(right: Sequence[Pass]) -> list[dict[str, object]]:
    """Our own steps over the passes of ``right`` that kept timing lines: per service and work
    (in the order they first appear), the median number of times it was done in a pass and,
    per step, the median of what it took in a pass (the sum over its lines)."""
    per_pass: list[dict[tuple[str, str], tuple[int, dict[str, float]]]] = []
    for one in right:
        lines = _dicts(one.get("timings"))
        if not lines:
            continue
        summed: dict[tuple[str, str], tuple[int, dict[str, float]]] = {}
        for line in lines:
            key = (str(line.get("service")), str(line.get("what")))
            times, steps = summed.get(key, (0, {}))
            for name, value in cast(dict[str, object], line.get("ms") or {}).items():
                if isinstance(value, int | float):
                    steps[name] = steps.get(name, 0.0) + float(value)
            summed[key] = (times + 1, steps)
        per_pass.append(summed)
    told: list[dict[str, object]] = []
    for key in dict.fromkeys(key for summed in per_pass for key in summed):
        with_it = [summed[key] for summed in per_pass if key in summed]
        names = dict.fromkeys(name for _, steps in with_it for name in steps)
        told.append(
            {
                "service": key[0],
                "what": key[1],
                "times": statistics.median(times for times, _ in with_it),
                "ms": {
                    name: round(
                        statistics.median(steps[name] for _, steps in with_it if name in steps), 1
                    )
                    for name in names
                },
            }
        )
    return told


def _median(values: Iterable[object]) -> float | None:
    """The median of ``values``, rounded; ``None`` when one of them is not a number."""
    numbers = list(values)
    if not numbers or not all(
        isinstance(value, int | float) and not isinstance(value, bool) for value in numbers
    ):
        return None
    return round(statistics.median(cast(list[float], numbers)), 3)


def _dicts(value: object) -> list[dict[str, object]] | None:
    if not isinstance(value, list):
        return None
    return [cast(dict[str, object], one) for one in cast(list[object], value)]


def _agreed(values: Sequence[object]) -> object:
    """What every one of ``values`` is, when they all are the same; ``None`` otherwise."""
    return values[0] if len({str(value) for value in values}) == 1 else None


def timeline(right: Sequence[Pass]) -> dict[str, object] | None:
    """The median timeline of the passes of ``right`` that have the most usual shape (so many
    calls of the model, so many launches): the median preparation, per call its median start,
    time, first item and output tokens (with the level and the choice of tools the passes
    agree on), per launch its median start and time and the operation most passes began there.
    ``None`` when no pass kept its calls (a file written before they were)."""
    shaped: list[tuple[list[dict[str, object]], list[dict[str, object]], Pass]] = []
    for one in right:
        calls, launches = _dicts(one.get("each_call")), _dicts(one.get("each_launch"))
        if calls is not None and launches is not None:
            shaped.append((calls, launches, one))
    if not shaped:
        return None
    shapes = Counter((len(calls), len(launches)) for calls, launches, _ in shaped)
    usual = max(shapes, key=lambda shape: (shapes[shape], -shape[0], -shape[1]))
    ones = [found for found in shaped if (len(found[0]), len(found[1])) == usual]
    told_calls: list[dict[str, object]] = []
    for place in range(usual[0]):
        calls_there = [calls[place] for calls, _, _ in ones]
        told_calls.append(
            {
                "start": _median(call.get("start") for call in calls_there),
                "seconds": _median(call.get("seconds") for call in calls_there),
                "first": _median(call.get("first") for call in calls_there),
                "out": _median(call.get("out") for call in calls_there),
                "effort": _agreed([call.get("effort") for call in calls_there]),
                "tool_choice": _agreed([call.get("tool_choice") for call in calls_there]),
            }
        )
    told_launches: list[dict[str, object]] = []
    for place in range(usual[1]):
        launches_there = [launches[place] for _, launches, _ in ones]
        operations = Counter(str(launch.get("operation")) for launch in launches_there)
        most = operations.most_common(1)[0][0]
        told_launches.append(
            {
                "operation": None if most == "None" else most,
                "start": _median(launch.get("start") for launch in launches_there),
                "seconds": _median(launch.get("seconds") for launch in launches_there),
            }
        )
    return {
        "passes": len(ones),
        "prepared": _median(one.get("prepared_seconds") for _, _, one in ones),
        "calls": told_calls,
        "launches": told_launches,
    }


def _absent(value: object, unit: str = " s") -> str:
    return "absent" if value is None else f"{value}{unit}"


def _began(one: Mapping[str, object]) -> float:
    start = one["start"]
    return float(start) if isinstance(start, int | float) else 0.0


def _timeline_lines(told: Mapping[str, object]) -> list[str]:
    """The timeline in words: the preparation, then each call and each launch in the order
    they began. What the product did not tell is said ``absent``."""
    calls = cast(list[dict[str, object]], told["calls"])
    launches = cast(list[dict[str, object]], told["launches"])
    lines = [
        f"  timeline, median of {told['passes']} right passes with {len(calls)} calls and "
        f"{len(launches)} launches: prepared {_absent(told['prepared'])}"
    ]
    events: list[tuple[float, str]] = []
    for number, call in enumerate(calls, start=1):
        text = (
            f"    call {number}: at {_absent(call['start'])}, {_absent(call['seconds'])} "
            f"(first {_absent(call['first'])}), out {_absent(call['out'], '')}"
        )
        if call["effort"] is not None:
            text += f", effort {call['effort']}"
        if call["tool_choice"] is not None:
            text += f", tools {call['tool_choice']}"
        events.append((_began(call), text))
    for number, launch in enumerate(launches, start=1):
        text = (
            f"    launch {number} ({launch['operation'] or 'operation absent'}): "
            f"at {_absent(launch['start'])}, {_absent(launch['seconds'])}"
        )
        events.append((_began(launch), text))
    return lines + [text for _, text in sorted(events, key=lambda event: event[0])]


_Series = tuple[str, str, str, bool, str | None, bool]


def _series_of(passes: Iterable[Pass]) -> dict[_Series, list[Pass]]:
    series: dict[_Series, list[Pass]] = {}
    for one in passes:
        warm = bool(one.get("warm", False))
        # A warm pass written before its second words were kept said the phrase again.
        second = one.get("warm_phrase") or one["phrase"]
        key = (
            str(one["label"]),
            str(one["phrase"]),
            str(one.get("level", "")),
            warm,
            str(second) if warm else None,
            bool(one["after_a_pause"]),
        )
        series.setdefault(key, []).append(one)
    return series


def summary(passes: Iterable[Pass]) -> list[dict[str, object]]:
    """One summary per series (a label, a phrase, a level, warm or not and with which second
    words), the passes made after a pause apart, in the order the series first appear."""
    told: list[dict[str, object]] = []
    # A replay and a connection are lines of their own, summed apart.
    passes = [one for one in passes if one.get("kind") not in ("replay", CONNECT, SPEND)]
    for (label, phrase, level, warm, warm_phrase, paused), ones in _series_of(passes).items():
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
                "warm_phrase": warm_phrase,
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
                "usd": usd_sum(one["usd"] for one in ones),
                "timeline": timeline(right),
                "ours": ours(right),
                # Since piece B: the calls of the other tasks summed by task, how much later a
                # reply ends after its last word, and the passes that acted with no listing.
                "other_tasks": summed_tasks(ones),
                "after_last_word_median": _median(
                    one.get("after_last_word_seconds")
                    for one in ones
                    if one.get("after_last_word_seconds") is not None
                ),
                "listed_first": sum(1 for one in ones if one.get("listed_first")),
                "acted_without_listing": sum(
                    1 for one in ones if one["acted"] and not one.get("listed_first")
                ),
                "gap_shown": sum(1 for one in ones if one.get("gap") in ("shown", "stayed")),
            }
        )
    return told


def summed_tasks(ones: Iterable[Pass]) -> dict[str, dict[str, object]]:
    """The calls of the other tasks of the passes ``ones``, summed by task: how many, their
    seconds, and the median seconds of one call."""
    calls: Counter[str] = Counter()
    seconds: dict[str, float] = {}
    for one in ones:
        tasks = one.get("other_tasks")
        if not isinstance(tasks, dict):
            continue
        for task, value in cast(dict[str, dict[str, object]], tasks).items():
            calls[task] += int(str(value.get("calls") or 0))
            seconds[task] = seconds.get(task, 0.0) + float(str(value.get("seconds") or 0))
    return {
        task: {
            "calls": count,
            "seconds": round(seconds[task], 3),
            "per_call": round(seconds[task] / count, 3) if count else None,
        }
        for task, count in calls.items()
    }


def report(passes: Iterable[Pass]) -> str:
    """The summaries in words, one paragraph per series."""
    passes = list(passes)
    lines = connections_report([one for one in passes if one.get("kind") == CONNECT])
    for series in summary(passes):
        when = "after a pause" if series["after_a_pause"] else "back to back"
        kind = f"{series['label']}, {series['level'] or 'level not said'}"
        if series["warm"]:
            kind += ", warm"
            if series["warm_phrase"] != series["phrase"]:
                kind += f" (measured: « {series['warm_phrase']} »)"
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
        told = series["timeline"]
        if told is not None:
            lines.extend(_timeline_lines(cast(dict[str, object], told)))
        own = cast(list[dict[str, object]], series["ours"])
        if own:
            lines.append("  our own steps, median per pass (ms):")
        for work in own:
            steps = ", ".join(
                f"{name} {value}" for name, value in cast(dict[str, float], work["ms"]).items()
            )
            times = work["times"]
            shown = int(times) if isinstance(times, float) and times.is_integer() else times
            lines.append(f"    {work['service']} {work['what']} x{shown}: {steps}")
        lines.append(
            f"  {series['acted_without_listing']} passes acted with no listing, "
            f"{series['listed_first']} listed first; after the last word "
            f"{_absent(series['after_last_word_median'])} (median); "
            f"{series['gap_shown']} answers shown back"
        )
        for task, told_task in cast(dict[str, dict[str, object]], series["other_tasks"]).items():
            lines.append(
                f"  other calls {task}: {told_task['calls']}, {told_task['seconds']} s "
                f"({_absent(told_task['per_call'])} each)"
            )
    replays = [one for one in passes if one.get("kind") == "replay"]
    if replays:
        # Imported here: the replay's module reads nothing of this one at its import either.
        from scripts.turn_bench.replay import replay_summary

        lines.append("replays of the owner's example:")
        for name, value in replay_summary(replays).items():
            lines.append(f"  {name}: {value}")
    lines.extend(spends_report([one for one in passes if one.get("kind") == SPEND]))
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
