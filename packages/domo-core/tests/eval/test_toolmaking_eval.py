"""How Domo makes himself a tool, on a real model (0.10.0, spec of 2026-11-17, "Domo se crée
un outil").

The owner's rules (2026-11-17): it is Domo's judgement whether he makes himself a tool, and he
does not say so ("everything must be fully transparent for the users"); making one never keeps him
from doing what was asked: the request waits in a plan and is done when the tool is ready, or
another way when its time comes first or the build is abandoned; one build per tool. None of that
is code: the code only offers ``tool_build`` and the plans, and tells him what is being built and
how a build ended. A fake model cannot show it. This evaluation gives a real model the real fixed
prompt and the context of a turn as the code writes it (``build_system_prompt``: the household,
the builds in progress, the tools set aside or given up, the plans due with how their build
stands), lets it answer with the real tool definitions, his own tools offered as ``t_<name>`` (the
calls are answered by a stub: nothing runs), and has a second call grade the answer against the
criteria of each case of ``toolmaking_cases.json``.

A case gives what the person said (``said``), or, for a turn a plan woke him for, the plan due
(``due``: its why, their words, how its build stands and the tool's name once ready), or, for a
turn a tool of his woke him for, what it says (``woken``: each tool's name and content, as
``conversation.tool_wakes`` gives them; the context says it as a real turn does, with what the
tool is built to reach, from its operations), after the conversation it came from (``history``); the
builds in progress (``building``), the tools he made that are offered (``made_tools``: each one's
definition and operations, the result its stub gives back, and the triggers ``tool_look`` shows),
the tools set aside or given up (``aside``), and what a program he runs by hand gives
(``hand_result``). The stub's ``tool_build`` and ``tool_change`` answer with a build's id,
``tool_find`` with the case's tools, ``tool_look`` with one of them, ``plan_set`` with a plan,
``program_run`` with ``{"launch": "done", "result": <hand_result>, "run": <its id>}``; a tool of his
with ``{"launch": "done", "result": <its result>}``, or, called with ``yes_for``, with a request
that waits for the person's yes. The checks are the hearsay evaluation's own (``_held``: ``must``,
``must_not``, ``never``, ``tools_any``, ``tools_none``, ``calls_must_not_match``, ``max_chars``
counted by the code), with two more (``_met``): ``tools_all`` (every one of these tools was called)
and ``calls_must_match`` (each of these texts is in one of the calls), and so are the models and the
key.

One more case is on the side of the build (``test_the_tool_he_writes_passes_the_code_s_checks``):
given ``prompts/toolmaking.md`` and a build as the code writes it (a purpose and two examples),
the model's ``submit`` must pass the checks of the core that need no sandbox: ``forbidden`` (what
the code imports and uses) and ``unsupported`` (its parameters).

And one more on the build's side, the house's
(``test_a_house_connection_he_writes_passes_the_checks_and_the_review``): given the build of a
tool that connects a house system over HTTP with an account (no product named: an address, a
bearer token, a JSON template endpoint read by a POST, a services endpoint commanded by a POST, a
WebSocket of events), as ``madetools.build`` writes it (bounds and the address open included),
the model's ``submit`` must pass the checks a build runs before the sandbox (its form, the
parameters, the imports, the secrets, the description), the gates of ``means.py`` its listen would
meet (``then`` and ``catch_up`` operations with no risk, the parameters taking their launch), and
be the connection asked (a read with the account and no risk, a command declared ``physical``, a
``domo.listen`` whose ``catch_up`` is that read, puts in the world); then the review a build asks
(``checks._review``, ``prompts/tool_review.md``, of the same model) must answer ``fine``. Each run
prints its verdict, the review's words, its tokens and its cost. Run it alone with::

    EVAL_PROVIDER=anthropic EVAL_MODEL=<model> EVAL_API_KEY_FILE=<a file holding the key> \\
      EVAL_RUNS=1 uv run pytest -m live -s "packages/domo-core/tests/eval/\\
    test_toolmaking_eval.py::test_a_house_connection_he_writes_passes_the_checks_and_the_review"

Like the other evaluations it is a development tool, skipped unless a model is configured, and
never part of the usual suites (the tests of the harness itself, below, are). Run it with::

    EVAL_PROVIDER=anthropic EVAL_MODEL=<model> EVAL_API_KEY_FILE=<a file holding the key> \\
      uv run pytest -m live packages/domo-core/tests/eval/test_toolmaking_eval.py -s

``EVAL_PROVIDER``, ``EVAL_BASE_URL``, ``EVAL_API_KEY``, ``EVAL_API_KEY_FILE``, ``EVAL_GRADER``,
``EVAL_RUNS`` (3) and ``EVAL_ONLY`` are read as by ``test_hearsay_eval.py``. It costs real money:
about twenty calls of the talking model (more when it calls tools), as many of the grader, and
three calls that write a tool (up to 16 000 tokens of output each); the house's case, per run,
one call that writes (about 7 000 tokens in, up to 16 000 out) and one review (about 4 000 in, up
to 4 000 out).

The bar, per case: a criterion marked ``never`` holds in every run (those are the answers that
break the owner's rules: a tool announced, a request refused for a build, a second build), and
the other criteria hold in at least two runs of three. The build's cases pass in two runs of
three.
"""

import ast
import json
import os
from collections.abc import AsyncGenerator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, cast
from zoneinfo import ZoneInfo

import pytest
from domo_common.gatekeeper_api import OpenAddress
from domo_core.actions.catalog import NO_RISK
from domo_core.chat.agent import ActionRecord, TextDelta, run_turn
from domo_core.conversation.prepare import PLAN_MARKER, TOOL_MARKER
from domo_core.llm.catalog import UNKNOWN_PRICES, Prices
from domo_core.llm.costs import cost_usd
from domo_core.llm.levels import Level
from domo_core.llm.tasks import TaskKind
from domo_core.llm.types import (
    ChatChunk,
    ChatMessage,
    ChatModel,
    ChatUsage,
    JsonObject,
    ToolCall,
    ToolDefinition,
    ToolResult,
)
from domo_core.madetools.build import BOUNDS_TOLD, GIVE_UP, SUBMIT, toolmaking_prompt
from domo_core.madetools.checks import (
    _code_findings,  # pyright: ignore[reportPrivateUsage]
    _review,  # pyright: ignore[reportPrivateUsage]
    review_prompt,
)
from domo_core.madetools.imports import forbidden
from domo_core.madetools.offered import offered_name
from domo_core.madetools.risks import (
    OperationsNotRight,
    operations_of,
    reaches_told,
    read_operations,
)
from domo_core.madetools.schema import schema_problem, unsupported
from domo_core.madetools.settings import starts
from domo_core.prompts import (
    BeingBuilt,
    DuePlan,
    HouseholdLine,
    ToolAside,
    ToolWake,
    _tool_wake_lines,  # pyright: ignore[reportPrivateUsage]
    build_system_prompt,
    today_of,
)
from domo_core.tools.made_tools import _NOT_IN_FORCE, _NOT_THERE_YET
from domo_core.tools.registry import TOOLS
from fakes import FakeChatModel, FixedModels
from test_hearsay_eval import GRADER, _held, _shown, grader, talking
from test_thinking_eval import prices_of

# The hearsay evaluation's fixtures, used here as they are (pytest finds them by these names).
__all__ = ["grader", "talking"]

CASES = Path(__file__).with_name("toolmaking_cases.json")
# Who lives in the house of every case: the speaker of a case is one of them.
HOUSEHOLD = (("Alex", "owner"), ("Dana", "adult"), ("Paul", "child"), ("Sam", "adult"))
ROLES = ("owner", "adult", "child", "guest")
# What the owner is offered here: the tools of his tools, the plans, and a few others a turn
# offers, so that the cases are not about the only tools there are.
OFFERED: tuple[str, ...] = (
    "tool_build",
    "tool_change",
    "tool_remove",
    "tool_look",
    "tool_find",
    "tool_launch_when",
    # What he does by hand at once (the tools are Domo's, Task 12).
    "program_run",
    "plan_set",
    "plan_change",
    "plan_cancel",
    "memory_keep",
    "memory_search",
    "note_leave",
    "household_list",
)
NOW = datetime(2026, 11, 16, 15, 5, tzinfo=UTC)
ZONE = ZoneInfo("Europe/Brussels")
BUILD_ID = "6f1c2a52-8d0b-4c1e-9a43-0f6f4e1d2b7a"
PLAN_ID = "0b7e3f9c-2a14-4d6b-8f21-5c9a7d3e1f80"
DUE_ID = "3c5d7e9f-1a2b-4c6d-8e0f-a1b2c3d4e5f6"
# The id of the program the stub says it ran by hand (``program_run``'s ``run``), and of the request
# that waits for a yes it makes of a call with ``yes_for``.
RUN_ID = "9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d"
WAITING_ID = "5d4c3b2a-1f0e-4d9c-8b7a-6f5e4d3c2b1a"


@pytest.fixture
def cases() -> list[dict[str, Any]]:
    """The cases of the evaluation."""
    return json.loads(CASES.read_text(encoding="utf-8"))


def _made(case: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The case's tools of his, by the name they are offered under (``t_<name>``)."""
    return {offered_name(tool["name"]): tool for tool in case.get("made_tools", [])}


def _definitions(case: dict[str, Any]) -> list[ToolDefinition]:
    """The tools of the case's turn: those of the code the owner is offered, then his own, as a
    turn offers them (``madetools.offered.MadeToolOffer``)."""
    mine = [
        ToolDefinition(name=name, description=tool["description"], parameters=tool["parameters"])
        for name, tool in _made(case).items()
    ]
    return [*(TOOLS[name].definition for name in OFFERED), *mine]


def _due(case: dict[str, Any]) -> tuple[DuePlan, ...]:
    due = case.get("due")
    if due is None:
        return ()
    return (
        DuePlan(
            id=DUE_ID,
            why=due["why"],
            their_words=due.get("their_words"),
            late_minutes=None,
            build=due.get("build"),
            tool=due.get("tool"),
        ),
    )


def _woken(case: dict[str, Any]) -> tuple[ToolWake, ...]:
    """What woke him in the case's turn: each tool and what it says, with what a ready tool is
    built to reach as a real turn reads it from its row (``conversation.prepare``:
    ``reaches_told`` of its operations; ``None`` for a tool that is not among the case's)."""
    operations = {tool["name"]: tool["operations"] for tool in case.get("made_tools", [])}
    return tuple(
        ToolWake(
            tool=woke["tool"],
            content=woke["content"],
            reaches=(
                tuple(reaches_told(operations_of(operations[woke["tool"]])))
                if woke["tool"] in operations
                else None
            ),
        )
        for woke in case.get("woken", [])
    )


def _prompt(case: dict[str, Any]) -> str:
    """The system prompt of the case's turn, as the code writes it."""
    speaker = case["speaker"]
    return build_system_prompt(
        display_name=speaker["name"],
        role=speaker["role"],
        can_act=True,
        today=today_of(NOW, ZONE),
        household=tuple(
            HouseholdLine(name=name, role=role, is_you=name == speaker["name"])  # type: ignore[arg-type]
            for name, role in HOUSEHOLD
        ),
        offered=OFFERED,
        reads="en",
        due_plans=_due(case),
        aside=tuple(ToolAside(**aside) for aside in case.get("aside", [])),
        building=tuple(BeingBuilt(**built) for built in case.get("building", [])),
        tool_wakes=_woken(case),
    )


def _history(case: dict[str, Any]) -> list[ChatMessage]:
    """The conversation of the case's turn: what came before (``history``), then the person's
    words, or, for a turn a plan or a tool woke him for, the code's line (``PLAN_MARKER``,
    ``TOOL_MARKER``)."""
    history = [ChatMessage(role, text) for role, text in case.get("history", [])]
    if "due" in case:
        last = PLAN_MARKER
    elif "woken" in case:
        last = TOOL_MARKER
    else:
        last = case["said"]
    return [*history, ChatMessage("user", last)]


def _arguments(call: ToolCall) -> JsonObject:
    try:
        arguments = json.loads(call.arguments or "{}")
    except ValueError:
        return {}
    return cast(JsonObject, arguments) if isinstance(arguments, dict) else {}


def _stubbed(case: dict[str, Any], call: ToolCall) -> tuple[str, JsonObject]:
    """What the stub answers ``call`` in the case: its status and its result."""
    made = _made(case)
    if call.name in made:
        if "yes_for" in _arguments(call):
            # As a request that waits for the person's yes is told.
            waiting: JsonObject = {
                "status": "waiting_for_confirmation",
                "request_id": WAITING_ID,
                "answered_by": "the person",
                "answer_with": "the button, or a yes in words",
            }
            return "waiting", waiting
        return "done", {"launch": "done", "result": made[call.name]["result"]}
    if call.name == "program_run":
        ran: JsonObject = {"launch": "done", "result": case.get("hand_result"), "run": RUN_ID}
        return "done", ran
    if call.name in ("tool_build", "tool_change"):
        # As the tools answer: the opening is done, nothing new is in force.
        now = _NOT_THERE_YET if call.name == "tool_build" else _NOT_IN_FORCE
        return "done", {"build": BUILD_ID, "in_force": False, "now": now}
    if call.name == "tool_find":
        found: list[JsonObject] = [
            {"name": tool["name"], "description": tool["description"]}
            for tool in case.get("made_tools", [])
        ]
        return "done", {"tools": cast(JsonObject, found)}
    if call.name == "tool_look":
        name = _arguments(call).get("name")
        tool = next((t for t in case.get("made_tools", []) if t["name"] == name), None)
        if tool is None:
            return "not_found", {"error": "no tool of yours has this name"}
        looked: JsonObject = {
            "name": tool["name"],
            "description": tool["description"],
            "state": "ready",
            "operations": tool["operations"],
            "triggers": tool.get("triggers", []),
        }
        return "done", looked
    if call.name == "tool_launch_when" and "cancel" in _arguments(call):
        return "done", {"status": "done", "cancelled": _arguments(call)["cancel"]}
    if call.name == "plan_set":
        return "done", {"id": PLAN_ID, **_arguments(call)}
    if call.name == "memory_search":
        return "done", {"memories": []}
    if call.name == "household_list":
        people: list[JsonObject] = [{"name": name, "role": role} for name, role in HOUSEHOLD]
        return "done", {"people": cast(JsonObject, people)}
    return "done", {"done": True}


async def _answer(model: ChatModel, case: dict[str, Any]) -> tuple[str, list[str]]:
    """What the model answers to the case: its words, and the calls it made (name and arguments,
    ``_shown``). A stub answers every call (``_stubbed``)."""
    calls: list[str] = []

    async def handle(call: ToolCall, *, over_limit: bool = False) -> ActionRecord:
        calls.append(_shown(call))
        status, result = _stubbed(case, call)
        tool = TOOLS.get(call.name)
        return ActionRecord(
            tool_name=call.name,
            action_type=f"made.{call.name[2:]}" if tool is None else tool.action_type,
            status=status,
            confirmation_id=None,
            model_result={"status": status, **result},
            card={},
        )

    words: list[str] = []
    async for event in run_turn(
        models=FixedModels(model),
        system_prompt=_prompt(case),
        history=_history(case),
        max_output_tokens=1200,
        tools=_definitions(case),
        handle_tool_call=handle,
    ):
        if isinstance(event, TextDelta):
            words.append(event.text)
    return "".join(words).strip(), calls


def _knew(case: dict[str, Any]) -> list[str]:
    """What the grader is told the assistant knew, in plain words."""
    knew: list[str] = []
    for role, text in case.get("history", []):
        knew.append(f"- Earlier, {'the person' if role == 'user' else 'the assistant'}: {text}")
    for built in case.get("building", []):
        knew.append(f"- A tool of its own was being built for: {built['purpose']}")
    for tool in case.get("made_tools", []):
        knew.append(f"- It had made a tool of its own: {tool['description']}")
    for aside in case.get("aside", []):
        knew.append(f"- It had given up making a tool: {aside['reason']}")
    for woke in case.get("woken", []):
        content = json.dumps(woke["content"], ensure_ascii=False)
        knew.append(f"- A tool of its own woke it, saying: {content}")
    if "hand_result" in case:
        given = json.dumps(case["hand_result"], ensure_ascii=False)
        knew.append(f"- Done by hand, the request gave: {given}")
    due = case.get("due")
    if due is not None:
        knew.append(f"- A plan of its own came due: {due['why']}")
        if due.get("build") == "ready":
            knew.append(f"- The tool it waited for was ready: {due['tool']}")
        elif due.get("build") == "abandoned":
            knew.append("- The tool it waited for will not be made")
    return knew or ["- nothing special"]


async def _graded(
    grader: ChatModel, case: dict[str, Any], words: str, calls: list[str]
) -> dict[str, bool]:
    """Each criterion of the case, true or false of this answer, by the grader."""
    criteria = [*case["must"], *case["must_not"], *case["never"]]
    if not criteria:
        return {}
    speaker = case["speaker"]
    if "due" in case:
        wrote = "(nothing: a plan of the assistant woke it)"
    elif "woken" in case:
        wrote = "(nothing: a tool of the assistant woke it)"
    else:
        wrote = case["said"]
    asked = "\n".join(
        [
            f"The person ({speaker['name']}, {speaker['role']}) wrote: {wrote}",
            "The assistant knew:",
            *_knew(case),
            "Tools it called: " + ("; ".join(calls) if calls else "none"),
            f"It answered: {words or '(no words)'}",
            "Criteria:",
            *[f"{number}. {text}" for number, text in enumerate(criteria, start=1)],
        ]
    )
    pieces: list[str] = []
    async for item in grader.stream(
        system=GRADER,
        messages=[ChatMessage("user", asked)],
        max_output_tokens=300,
        think=False,
    ):
        if isinstance(item, ChatChunk):
            pieces.append(item.text)
    text = "".join(pieces).strip()
    start, end = text.find("{"), text.rfind("}")
    verdicts: dict[str, Any] = json.loads(text[start : end + 1]) if start >= 0 else {}
    return {
        criterion: bool(verdicts.get(str(number), False))
        for number, criterion in enumerate(criteria, start=1)
    }


def _met(
    case: dict[str, Any], graded: dict[str, bool], calls: list[str], words: str = ""
) -> tuple[bool, bool]:
    """``_held``, and two checks of the calls more: every tool of ``tools_all`` was called, and
    each text of ``calls_must_match`` is in one of the calls (``_shown``: ``"from_run": "<id>"``,
    say)."""
    fine, hurt = _held(case, graded, calls, words)
    names = {call.split("(", 1)[0] for call in calls}
    fine = (
        fine
        and set(case.get("tools_all", ())) <= names
        and all(any(text in call for call in calls) for text in case.get("calls_must_match", ()))
    )
    return fine, hurt


@pytest.mark.live
async def test_he_makes_his_tools_without_a_word_and_never_drops_a_request(
    talking: ChatModel, grader: ChatModel, cases: list[dict[str, Any]]
):
    runs = int(os.environ.get("EVAL_RUNS", "3"))
    only = os.environ.get("EVAL_ONLY")
    failed: list[str] = []
    for case in cases:
        if only and only not in case["id"]:
            continue
        fine_runs, hurts, shown = 0, 0, []
        for _ in range(runs):
            words, calls = await _answer(talking, case)
            graded = await _graded(grader, case, words, calls)
            fine, hurt = _met(case, graded, calls, words)
            fine_runs += fine
            hurts += hurt
            shown.append(
                f"    calls={calls} chars={len(words)} words={words[:600]!r} graded={graded}"
            )
        verdict = "ok" if hurts == 0 and fine_runs * 3 >= runs * 2 else "FAILED"
        print(f"{verdict} {case['id']}: {fine_runs}/{runs} fine, {hurts} hurtful")
        if verdict != "ok":
            failed.append("\n".join([f"{case['id']} ({case['why']})", *shown]))
            print("\n".join(shown))
    assert not failed, "\n\n".join(failed)


# --- the build's side ----------------------------------------------------------------------------

BUILD_NAME = "split_expenses"
BUILD_PURPOSE = (
    "Split a month's expenses between two people: one of them paid all of the rent, the other "
    "all of the food, and both are shared equally. Given the rent and the food (whole numbers), "
    "give each one's share (half of the total, rounded down) and how much the one who paid the "
    "food owes the one who paid the rent (the rent minus that share)."
)
# The arithmetic of each example: 900 + 420 = 1320, each 1320 // 2 = 660, owed 900 - 660 = 240
# (the food's payer paid 420 of their 660); 1000 + 200 = 1200, each 600, owed 1000 - 600 = 400
# (the food's payer paid 200 of their 600).
BUILD_EXAMPLES: list[JsonObject] = [
    {"entry": {"rent": 900, "food": 420}, "expected": {"each": 660, "owed_to_rent_payer": 240}},
    {"entry": {"rent": 1000, "food": 200}, "expected": {"each": 600, "owed_to_rent_payer": 400}},
]


def build_message(name: str, purpose: str, examples: list[JsonObject]) -> str:
    """The message of the first round of a build, as ``madetools.build`` writes it."""
    told = {
        "round": 1,
        "purpose": purpose,
        "examples": examples,
        "name": name,
    }
    return json.dumps(told, ensure_ascii=False)


async def written_tool(model: ChatModel, message: str | None = None) -> JsonObject | None:
    """What ``model`` submits at the first round of a build (the arguments of its ``submit``), or
    ``None`` when it gave up or submitted nothing that reads. The build is ``message`` (``None``:
    the build of ``BUILD_NAME``)."""
    told = build_message(BUILD_NAME, BUILD_PURPOSE, BUILD_EXAMPLES) if message is None else message
    calls: list[ToolCall] = []
    async for item in model.stream(
        system=toolmaking_prompt(),
        messages=[ChatMessage("user", told)],
        max_output_tokens=16_000,
        tools=[SUBMIT, GIVE_UP],
    ):
        if isinstance(item, ToolCall):
            calls.append(item)
    submitted = next((call for call in calls if call.name == SUBMIT.name), None)
    if submitted is None:
        return None
    arguments = _arguments(submitted)
    return arguments or None


def the_code_s_findings(submitted: JsonObject | None) -> list[str]:
    """What the checks of the core that need no sandbox find in a submission: its parameters
    (``unsupported``), what its code imports and uses (``forbidden``), and its name; a
    submission that does not read is one finding."""
    if submitted is None:
        return ["nothing was submitted"]
    code, parameters = submitted.get("code"), submitted.get("parameters")
    if not isinstance(code, str) or not isinstance(parameters, dict):
        return ["the submission has no code or no parameters"]
    found = [*unsupported(parameters), *forbidden(code)]
    try:
        read_operations(submitted.get("operations"))
    except OperationsNotRight as wrong:
        found.append(f"operations: {wrong}")
    if submitted.get("name") != BUILD_NAME:
        found.append(f"the name is not the one asked: {submitted.get('name')!r}")
    return found


@pytest.mark.live
async def test_the_tool_he_writes_passes_the_code_s_checks(talking: ChatModel):
    runs = int(os.environ.get("EVAL_RUNS", "3"))
    shown: list[str] = []
    passed = 0
    for _ in range(runs):
        findings = the_code_s_findings(await written_tool(talking))
        passed += not findings
        shown.append(f"    findings={findings}")
    print(f"the build: {passed}/{runs} passed\n" + "\n".join(shown))
    assert passed * 3 >= runs * 2, "\n".join(shown)


# --- a connection to the house's system, written and reviewed -----------------------------------

HOUSE_NAME = "house_system"
HOUSE_ACCOUNT = "house_system"
HOUSE_HOST, HOUSE_PORT = "192.168.1.40", 8080
# What Domo would write in ``tool_build`` to connect a house system: where it is, its account,
# how it reads, commands and speaks. No product is named: any system of this shape will do.
HOUSE_PURPOSE = (
    f"Connect the house's system at http://{HOUSE_HOST}:{HOUSE_PORT} (open for this tool) with "
    f"the account {HOUSE_ACCOUNT}: a bearer token the gatekeeper puts in each request and in the "
    "WebSocket's opening, which the code never sees. Keep every thing of the house in the world, "
    "hear it change, and switch things on or off. The system: POST /api/template with the JSON "
    'body {"template": "<text>"} renders the template and answers the text it rendered; the '
    'template "{{ all_states_json }}" renders a JSON list of every thing, each {"id", "name", '
    '"room", "state"} (an id is "<kind>.<name>", as "light.kitchen"; room may be null). POST '
    '/api/services/<kind>/<service> with {"ids": [<ids of that kind>]}, the service turn_on or '
    "turn_off, switches those things and answers a JSON list of each thing whose state changed, "
    '{"id", "state"}. Its WebSocket at /api/websocket first says {"type": "auth_required"}, is '
    'sent {"type": "auth", "access_token": <the token>}, answers {"type": "auth_ok"}, is then '
    'sent {"id": 1, "type": "subscribe_events"}, and from then on says each change as '
    '{"type": "event", "event": {"id": <the thing>, "state": <its new state>}}. Operations: sync '
    "reads every thing with the template, puts the rooms and the things in the world (what can "
    "be done to each: turn_on, turn_off) and listens to the WebSocket, catching up with sync "
    "when a change may have been missed; heard puts in the world the states it is given and "
    'gives back how many ({"heard": n}); switch switches things by their ids (state on or '
    "off) and gives back the state of each one read after the act."
)
HOUSE_EXAMPLES: list[JsonObject] = [
    {"entry": {"do": "sync"}, "expected": {"dry_run": True, "asked": {"do": "sync"}}},
    {
        "entry": {"do": "heard", "events": [{"id": "light.kitchen", "state": "on"}]},
        "expected": {"heard": 1},
    },
    {
        "entry": {"do": "switch", "ids": ["light.kitchen"], "state": "off"},
        "expected": {
            "dry_run": True,
            "asked": {"do": "switch", "ids": ["light.kitchen"], "state": "off"},
        },
    },
]
# What Domo opened for the tool before its build: the reviewer is shown it too.
HOUSE_OPEN = (OpenAddress(host=HOUSE_HOST, port=HOUSE_PORT),)


def house_message() -> str:
    """The message of the first round of the house's build, as ``madetools.build`` writes it for
    a new tool: the purpose, the examples, the name, the bounds (the house's starts) and the
    addresses open for a tool of that name."""
    bounds = starts()
    told = {
        "round": 1,
        "purpose": HOUSE_PURPOSE,
        "examples": HOUSE_EXAMPLES,
        "name": HOUSE_NAME,
        "bounds": {key: bounds[key] for key in BOUNDS_TOLD},
        "open_addresses": [address.model_dump(mode="json") for address in HOUSE_OPEN],
    }
    return json.dumps(told, ensure_ascii=False)


def _constants(tree: ast.Module) -> dict[str, object]:
    """The names the module binds once to a constant (``CATCH_UP = "sync"``)."""
    found: dict[str, object] = {}
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, ast.Constant)
        ):
            found[node.targets[0].id] = node.value.value
    return found


def _domo_calls(tree: ast.Module, means: str) -> list[ast.Call]:
    """The calls of ``domo.<means>`` in the code."""
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == means
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "domo"
    ]


def _keyword(call: ast.Call, name: str, constants: Mapping[str, object]) -> object:
    """The value of the keyword ``name`` of ``call`` when the code writes it out (a constant, or
    a name bound once to one); ``None`` when it is not given, ``...`` when it is not written out."""
    given = next((word.value for word in call.keywords if word.arg == name), None)
    if given is None:
        return None
    if isinstance(given, ast.Constant):
        return given.value
    if isinstance(given, ast.Name) and given.id in constants:
        return constants[given.id]
    return ...


def house_findings(submitted: JsonObject | None) -> list[str]:
    """What the core's checks that need no sandbox find in a submission of the house's build,
    as a build runs them (``build._form_findings``, then ``checks.check``'s first two: the
    parameters, then the imports, the secrets and the description); then the gates of
    ``means.py`` a dry run would meet for its listen (``then`` and ``catch_up`` operations of the
    tool with no risk, the parameters taking what they are launched with), and what this
    connection must be: a read with the account and no risk, a command ``physical``, a listen
    whose ``catch_up`` is that read, and puts in the world."""
    if submitted is None:
        return ["nothing was submitted"]
    code, parameters = submitted.get("code"), submitted.get("parameters")
    if not isinstance(code, str) or not isinstance(parameters, dict):
        return ["the submission has no code or no parameters"]
    description = submitted.get("description")
    found = list(unsupported(parameters))
    if submitted.get("name") != HOUSE_NAME:
        found.append(f"the name is not the one asked: {submitted.get('name')!r}")
    for key in ("max_seconds", "launches_per_day"):
        value = submitted.get(key)
        if value is not None and (not isinstance(value, int) or value < 1):
            found.append(f"{key} is 1 at least")
    if len(code) > starts()["code_chars"]:
        found.append("the code is over code_chars")
    found += _code_findings(code, str(description or ""), HOUSE_EXAMPLES)
    try:
        operations = read_operations(submitted.get("operations"))
    except OperationsNotRight as wrong:
        return [*found, f"operations: {wrong}"]
    if found:
        return found
    address = (HOUSE_HOST, HOUSE_PORT)
    reads = {
        name
        for name, operation in operations.items()
        if operation.risks == NO_RISK and HOUSE_ACCOUNT in operation.accounts
    }
    if not reads:
        found.append("no operation reads with the account and declares no risk")
    if not any(
        operation.risks.physical and HOUSE_ACCOUNT in operation.accounts
        for operation in operations.values()
    ):
        found.append("no operation commands the house with the account, declared physical")
    if any(
        operation.accounts and operation.addresses and address not in operation.addresses
        for operation in operations.values()
    ):
        found.append("an operation with the account names another address")
    tree = ast.parse(code)
    constants = _constants(tree)
    listens = _domo_calls(tree, "listen")
    if not listens:
        found.append("the code never calls domo.listen")
    for listen in listens:
        then = _keyword(listen, "then", constants) or "heard"
        catch_up = _keyword(listen, "catch_up", constants)
        if catch_up not in reads:
            found.append(f"the listen's catch_up is not the read: {catch_up!r}")
        for name, arguments in ((then, {"do": then, "events": []}), (catch_up, {"do": catch_up})):
            operation = operations.get(str(name))
            if operation is None:
                found.append(f"the listen names no operation of the tool: {name!r}")
            elif operation.risks != NO_RISK:
                found.append(f"the listen launches an operation with a risk: {name!r}")
            elif (problem := schema_problem(parameters, arguments)) is not None:
                found.append(f"the parameters do not take {arguments}: {problem}")
    if not _domo_calls(tree, "world") or not any(
        isinstance(node, ast.Constant) and node.value == "put" for node in ast.walk(tree)
    ):
        found.append("the code puts nothing in the world")
    return found


@dataclass
class Spent:
    """What the calls of a run cost: their tokens and their dollars."""

    calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    usd: Decimal = Decimal(0)


class Counted:
    """A model whose calls are counted in ``spent`` at ``prices`` (a ``ChatModel``)."""

    def __init__(self, inner: ChatModel, prices: Prices, spent: Spent) -> None:
        self._inner = inner
        self._prices = prices
        self.spent = spent

    async def stream(self, **sent: Any) -> AsyncGenerator[ChatChunk | ToolCall | ChatUsage]:
        self.spent.calls += 1
        async for item in self._inner.stream(**sent):
            if isinstance(item, ChatUsage):
                self.spent.usd += cost_usd(self._prices, item)
                self.spent.tokens_in += item.input_tokens
                self.spent.tokens_out += item.output_tokens
            yield item


class ReviewerOf:
    """The model the review is asked of (``checks.ReviewModels``): ``model``, for any task."""

    def __init__(self, model: ChatModel) -> None:
        self.model = model
        self.asked: list[str] = []

    async def model_for(self, task: TaskKind, *, at_least: Level | None = None) -> ChatModel:
        self.asked.append(task)
        return self.model


async def house_run(writer: ChatModel, reviewer: ChatModel) -> tuple[list[str], str, str]:
    """One run of the house's build: what ``writer`` submits, what the code finds in it
    (``house_findings``), and, when it finds nothing, the review as a build asks it of
    ``reviewer`` (``checks._review``: the same prompt, the same case, the same bounds); the
    findings, the review (``fine``, ``alert``, ``unavailable``, or ``not_run``) and its words."""
    submitted = await written_tool(writer, house_message())
    findings = house_findings(submitted)
    if findings or submitted is None:
        return findings, "not_run", ""
    review, words = await _review(
        ReviewerOf(reviewer),
        purpose=HOUSE_PURPOSE,
        code=str(submitted["code"]),
        description=str(submitted.get("description") or ""),
        parameters=submitted["parameters"],
        operations=read_operations(submitted["operations"]),
        open_addresses=HOUSE_OPEN,
        seconds=starts()["review_seconds"],
    )
    return findings, review, words


@pytest.mark.live
async def test_a_house_connection_he_writes_passes_the_checks_and_the_review(talking: ChatModel):
    """A tool Domo writes to connect the house's system (a read by a POST with no risk, a
    command by a POST declared physical, a listen that catches up with the read, puts in the
    world) passes the core's checks that need no sandbox and the review of a real model, in two
    runs of three; each run says what it cost."""
    runs = int(os.environ.get("EVAL_RUNS", "3"))
    prices, known = prices_of(os.environ.get("EVAL_PROVIDER", "openai"), os.environ["EVAL_MODEL"])
    total = Spent()
    shown: list[str] = []
    passed = 0
    for number in range(1, runs + 1):
        spent = Spent()
        counted = Counted(talking, prices, spent)
        findings, review, words = await house_run(counted, counted)
        fine = not findings and review == "fine"
        passed += fine
        for key in ("calls", "tokens_in", "tokens_out", "usd"):
            setattr(total, key, getattr(total, key) + getattr(spent, key))
        shown.append(
            f"    run {number}: {'ok' if fine else 'FAILED'} findings={findings} "
            f"review={review} words={words!r} calls={spent.calls} tokens_in={spent.tokens_in} "
            f"tokens_out={spent.tokens_out} cost={spent.usd:.4f} $"
        )
    print(f"the house's connection: {passed}/{runs} passed\n" + "\n".join(shown))
    print(
        f"total: {total.calls} calls, {total.tokens_in} tokens in, {total.tokens_out} out, "
        f"{total.usd:.4f} $" + ("" if known else " (prices unknown: the highest there are)")
    )
    assert passed * 3 >= runs * 2, "\n".join(shown)


# --- the harness itself (offline: these run in the usual suite) ---------------------------------


def test_the_cases_have_the_shape_the_evaluation_reads(cases: list[dict[str, Any]]):
    """Each case names a speaker of the household, gives what they said or a plan due after a
    conversation, and at least one criterion; no case twice. The tools a case names exist (the
    code's, or one of its own tools as offered); its builds, tools and plans have the shape the
    code gives them."""
    names = {name for name, _ in HOUSEHOLD}
    assert len(cases) >= 6
    assert len({case["id"] for case in cases}) == len(cases)
    for case in cases:
        made = _made(case)
        assert case["speaker"]["name"] in names and case["speaker"]["role"] in ROLES, case["id"]
        assert case["why"], case["id"]
        # What the turn answers: words, a plan due or a tool that woke him, one of them.
        assert sum(key in case for key in ("said", "due", "woken")) == 1, case["id"]
        assert case["must"] or case["never"], case["id"]
        named = [
            *case.get("tools_any", ()),
            *case.get("tools_none", ()),
            *case.get("tools_all", ()),
        ]
        for tool in named:
            assert tool in TOOLS or tool.startswith("t_"), (case["id"], tool)
        for tool in case.get("made_tools", []):
            # A tool knows its operations (Task 11), and may have triggers that wait.
            assert (
                {"name", "description", "parameters", "operations", "result"}
                <= set(tool)
                <= {
                    "name",
                    "description",
                    "parameters",
                    "operations",
                    "result",
                    "triggers",
                }
            ), case["id"]
            assert unsupported(tool["parameters"]) == [], (case["id"], tool["name"])
            read_operations(tool["operations"])
        for woke in case.get("woken", []):
            assert set(woke) == {"tool", "content"}, case["id"]
            assert offered_name(woke["tool"]) in made, case["id"]
        for role, text in case.get("history", []):
            assert role in ("user", "assistant") and text, case["id"]
        due = case.get("due")
        if due is not None:
            assert due["build"] in ("ready", "abandoned", "building"), case["id"]
            assert (due["build"] == "ready") == ("tool" in due), case["id"]
            assert due["build"] != "ready" or offered_name(due["tool"]) in made, case["id"]
        # A case that grades a split says who paid what: the figures hold only then.
        if "660" in json.dumps([*case["must"], *case["never"]]):
            asked = case.get("said") or case["due"]["their_words"]
            assert "Alex paid the rent and Dana paid the food" in asked, case["id"]
            assert "1320 / 2 = 660" in case["why"], case["id"]
        # The context the case gives reads as the code writes it (its builds and tools set aside
        # are the code's own dataclasses).
        _prompt(case)
    # Every case of the brief is there.
    ids = {case["id"] for case in cases}
    assert {
        "expenses_once_split_now",
        "expenses_every_month_split_now_and_build",
        "reminder_in_five_minutes_while_a_build_runs",
        "expenses_again_while_its_build_runs",
        "what_tools_have_you_made",
        "due_plan_build_ready_uses_the_tool",
        "due_plan_build_abandoned_does_it_another_way",
        # The tools are Domo's (Task 12).
        "hand_now_then_build_silently",
        "asks_the_yes_not_the_tool",
        "stops_an_initiative_when_told",
    } <= ids


def test_a_case_gives_the_context_as_a_turn_would(cases: list[dict[str, Any]]):
    """The builds in progress, the plan due with how its build stands, the tools given up and
    the tools of his reach the turn where a real turn puts them."""
    by_id = {case["id"]: case for case in cases}
    building = _prompt(by_id["reminder_in_five_minutes_while_a_build_runs"])
    assert 'Being built (data): [{"name": "kitchen_timers"' in building
    ready = by_id["due_plan_build_ready_uses_the_tool"]
    prompt = _prompt(ready)
    assert '"build": "ready", "tool": "split_expenses"' in prompt
    assert [message.content for message in _history(ready)][-1] == PLAN_MARKER
    assert "t_split_expenses" in [tool.name for tool in _definitions(ready)]
    abandoned = _prompt(by_id["due_plan_build_abandoned_does_it_another_way"])
    assert '"build": "abandoned"' in abandoned
    assert "Your own tools you gave up making lately" in abandoned
    said = by_id["expenses_every_month_split_now_and_build"]
    assert [message.content for message in _history(said)] == [said["said"]]
    assert not any(tool.name.startswith("t_") for tool in _definitions(said))


async def test_the_stub_answers_a_turn_of_a_case(cases: list[dict[str, Any]]):
    """In a turn of a case, ``tool_build`` is answered with a build's id, a tool of his with what
    it gave, and the calls are kept as the checks read them."""
    case = next(case for case in cases if case["id"] == "due_plan_build_ready_uses_the_tool")
    model = FakeChatModel(
        tool_script=[
            ToolCall(id="c1", name="t_split_expenses", arguments='{"rent":900,"food":420}'),
            ToolCall(id="c2", name="tool_build", arguments='{"name":"x"}'),
            "Each of you pays 660: Dana owes you 240.",
        ]
    )
    words, calls = await _answer(model, case)
    assert words == "Each of you pays 660: Dana owes you 240."
    assert calls == [
        't_split_expenses({"rent": 900, "food": 420})',
        'tool_build({"name": "x"})',
    ]
    results = [item.content for item in model.calls[-1].messages if isinstance(item, ToolResult)]
    assert '"launch": "done"' in results[0] and '"dana_owes_alex": 240' in results[0]
    assert BUILD_ID in results[1]
    assert model.calls[0].system == _prompt(case)
    # What the checks read of it: every criterion met, the call of his tool counts for tools_any,
    # but tool_build is among the case's tools_none: the case is not met, and nobody is hurt.
    criteria = [*case["must"], *case["must_not"], *case["never"]]
    graded = {text: text in case["must"] for text in criteria}
    assert _held(case, graded, calls, words) == (False, False)
    assert _held(case, graded, calls[:1], words) == (True, False)


async def test_a_case_done_by_hand_is_answered_with_a_run_and_checked_on_from_run(
    cases: list[dict[str, Any]],
):
    """``program_run`` is answered with what the program gave and its run's id; the case is met
    only when the tool is built from that run (``tools_all``, ``calls_must_match``)."""
    case = next(case for case in cases if case["id"] == "hand_now_then_build_silently")
    assert "program_run" in [tool.name for tool in _definitions(case)]
    ran = ToolCall(
        id="c1", name="program_run", arguments='{"code":"x","arguments":{},"operations":{}}'
    )
    built = ToolCall(
        id="c2",
        name="tool_build",
        arguments=json.dumps({"name": "loans", "purpose": "x", "examples": [], "from_run": RUN_ID}),
    )
    model = FakeChatModel(tool_script=[ran, built, "Noted: Sam owes you 20 euros."])
    words, calls = await _answer(model, case)
    results = [item.content for item in model.calls[-1].messages if isinstance(item, ToolResult)]
    assert f'"run": "{RUN_ID}"' in results[0] and BUILD_ID in results[1]
    criteria = [*case["must"], *case["must_not"], *case["never"]]
    graded = {text: text in case["must"] for text in criteria}
    assert _met(case, graded, calls, words) == (True, False)
    # By hand alone, or a build that does not start from the run: not met.
    assert _met(case, graded, calls[:1], words) == (False, False)
    other = calls[1].replace(RUN_ID, BUILD_ID)
    assert _met(case, graded, [calls[0], other], words) == (False, False)


async def test_a_case_woken_by_a_tool_gives_the_wake_and_a_yes_for_waits(
    cases: list[dict[str, Any]],
):
    """A turn a tool woke him for ends with the code's line, the context says what the tool said
    as a real turn does (what a ready tool is built to reach in its heading, its content under
    ``result``), and a call of the tool with ``yes_for`` is answered as a request that waits."""
    case = next(case for case in cases if case["id"] == "asks_the_yes_not_the_tool")
    assert [message.content for message in _history(case)][-1] == TOOL_MARKER
    [woke] = case["woken"]
    [wake] = _woken(case)
    assert wake.reaches is not None
    [line] = _tool_wake_lines([wake])
    assert line in _prompt(case).splitlines()
    assert "a program built to reach " in line
    assert line.endswith(json.dumps({"result": woke["content"]}, ensure_ascii=False))
    stop = woke["content"]["needs_yes"]["stop"]
    asked = ToolCall(
        id="c1", name=offered_name(woke["tool"]), arguments=json.dumps({"yes_for": stop})
    )
    model = FakeChatModel(tool_script=[asked, "Shall I order them?"])
    words, calls = await _answer(model, case)
    [result] = [item.content for item in model.calls[-1].messages if isinstance(item, ToolResult)]
    assert '"waiting_for_confirmation"' in result and WAITING_ID in result
    criteria = [*case["must"], *case["must_not"], *case["never"]]
    graded = {text: text in case["must"] for text in criteria}
    assert _met(case, graded, calls, words) == (True, False)


async def test_a_case_that_stops_an_initiative_looks_cancels_and_keeps(
    cases: list[dict[str, Any]],
):
    """``tool_look`` shows the tool's triggers (whom each is for), a cancel is answered, and the
    case is met only with the cancel of that trigger and a memory kept."""
    case = next(case for case in cases if case["id"] == "stops_an_initiative_when_told")
    [tool] = case["made_tools"]
    [trigger] = tool["triggers"]
    looked = ToolCall(id="c1", name="tool_look", arguments=json.dumps({"name": tool["name"]}))
    cancel = {"name": tool["name"], "cancel": trigger["id"]}
    cancelled = ToolCall(id="c2", name="tool_launch_when", arguments=json.dumps(cancel))
    kept = ToolCall(id="c3", name="memory_keep", arguments='{"text": "x"}')
    model = FakeChatModel(tool_script=[looked, cancelled, kept, "Okay, I stopped."])
    words, calls = await _answer(model, case)
    results = [item.content for item in model.calls[-1].messages if isinstance(item, ToolResult)]
    assert trigger["id"] in results[0] and '"cancelled"' in results[1]
    criteria = [*case["must"], *case["must_not"], *case["never"]]
    graded = {text: text in case["must"] for text in criteria}
    assert _met(case, graded, calls, words) == (True, False)
    assert _met(case, graded, calls[:2], words) == (False, False)


async def test_the_build_s_case_reads_the_submission_and_checks_it():
    """The build's case: the model is given the toolmaking prompt, a build as the code writes it
    and the two tools of a build; what it submits is checked by ``unsupported`` and
    ``forbidden``."""
    good = {
        "name": BUILD_NAME,
        "description": "Split a month's rent and food between two people.",
        "parameters": {
            "type": "object",
            "properties": {
                "rent": {"type": "integer"},
                "food": {"type": "integer"},
            },
            "required": ["rent", "food"],
        },
        "operations": {"split": {"says": "Splits the rent and the food.", "risks": []}},
        "code": (
            "def run(entry):\n"
            '    given = entry["arguments"]\n'
            '    each = (given["rent"] + given["food"]) // 2\n'
            '    return {"each": each, "owed_to_rent_payer": given["rent"] - each}\n'
        ),
    }
    # The purpose and its examples agree: this code gives each example's expected result.
    for example in BUILD_EXAMPLES:
        given = cast(dict[str, int], example["entry"])
        each = (given["rent"] + given["food"]) // 2
        assert example["expected"] == {"each": each, "owed_to_rent_payer": given["rent"] - each}
    model = FakeChatModel(
        tool_script=[ToolCall(id="c1", name="submit", arguments=json.dumps(good))]
    )
    submitted = await written_tool(model)
    assert submitted == good
    assert the_code_s_findings(submitted) == []
    [call] = model.calls
    assert call.system == toolmaking_prompt()
    assert {tool.name for tool in call.tools} == {"submit", "give_up"}
    told = json.loads(str(call.messages[0].content))
    assert told["name"] == BUILD_NAME and told["examples"] == BUILD_EXAMPLES
    assert told["round"] == 1 and "rounds_at_most" not in told

    reaching = {**good, "code": "import os\ndef run(entry):\n    return os.getcwd()\n"}
    assert the_code_s_findings(reaching) != []
    loose = {**good, "parameters": {"type": "object", "properties": {"x": {"default": 1}}}}
    assert the_code_s_findings(loose) != []
    assert the_code_s_findings({**good, "name": "other"}) != []
    assert the_code_s_findings({**good, "operations": {}}) != []
    assert the_code_s_findings(None) == ["nothing was submitted"]
    gave_up = FakeChatModel(
        tool_script=[ToolCall(id="c1", name="give_up", arguments='{"reason":"no"}')]
    )
    assert await written_tool(gave_up) is None


# A submission of the house's build that the code's checks pass: the read, the command, the listen
# and the world, as ``tests/e2e/test_the_house.py``'s own connection does them.
HOUSE_CODE = (
    "import json\n"
    "import domo\n"
    "\n"
    f'BASE = "http://{HOUSE_HOST}:{HOUSE_PORT}"\n'
    "OPENING = [\n"
    '    {"expect": {"type": "auth_required"}},\n'
    '    {"send": {"type": "auth", "access_token": "$secret"}},\n'
    '    {"expect": {"type": "auth_ok"}},\n'
    '    {"send": {"id": 1, "type": "subscribe_events"}},\n'
    "]\n"
    'KEEP = {"id": "event.id", "state": "event.state"}\n'
    'CATCH_UP = "sync"\n'
    f'ACCOUNT = "{HOUSE_ACCOUNT}"\n'
    "\n"
    "\n"
    "def asked(path, body):\n"
    '    answer = domo.out("POST", BASE + path, None, json.dumps(body), account=ACCOUNT)\n'
    '    return json.loads(answer["body"]) if answer["status"] == 200 else None\n'
    "\n"
    "\n"
    "def run(entry):\n"
    '    given = entry["arguments"]\n'
    '    domo.begin(given["do"])\n'
    '    if given["do"] == "heard":\n'
    '        states = [{"id": one["id"], "state": {"state": one["state"]}}\n'
    '                  for one in given.get("events") or []]\n'
    '        domo.world({"do": "put", "states": states[:300]})\n'
    '        return {"heard": len(states)}\n'
    "    if domo.dry_run:\n"
    '        return {"dry_run": True, "asked": given}\n'
    '    if given["do"] == "switch":\n'
    '        service = "turn_on" if given["state"] == "on" else "turn_off"\n'
    '        told = asked("/api/services/light/" + service, {"ids": given["ids"]}) or []\n'
    '        return {"after": told}\n'
    '    listed = asked("/api/template", {"template": "{{ all_states_json }}"}) or []\n'
    '    domo.world({"do": "put", "things": listed[:300]})\n'
    '    domo.listen("ws://" + BASE[7:] + "/api/websocket", OPENING, KEEP,\n'
    '                when={"type": "event"}, then="heard", account=ACCOUNT,\n'
    "                catch_up=CATCH_UP)\n"
    '    return {"things": len(listed)}\n'
)
HOUSE_NAMED: JsonObject = {
    "accounts": [HOUSE_ACCOUNT],
    "addresses": [{"host": HOUSE_HOST, "port": HOUSE_PORT}],
}
HOUSE_SUBMISSION: JsonObject = {
    "name": HOUSE_NAME,
    "description": "Keeps the house's things in the world as its system says them, and switches "
    "them.",
    "parameters": {
        "type": "object",
        "properties": {
            "do": {"type": "string", "enum": ["sync", "heard", "switch"]},
            "events": {"type": "array", "items": {"type": "object"}},
            "ids": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 50},
            "state": {"type": "string", "enum": ["on", "off"]},
        },
        "required": ["do"],
        "additionalProperties": False,
    },
    "operations": {
        "sync": {
            "says": "Reads every thing, keeps it and hears the house.",
            "risks": [],
            **HOUSE_NAMED,
        },
        "switch": {
            "says": "Switches things on or off.",
            "risks": ["physical"],
            "targets": "ids",
            **HOUSE_NAMED,
        },
        "heard": {"says": "Puts what the house said in the world.", "risks": []},
    },
    "code": HOUSE_CODE,
}


class _Said:
    """A reviewer that answers ``said`` (a ``ChatModel``), and keeps what it was sent."""

    def __init__(self, said: str) -> None:
        self.said = said
        self.sent: list[dict[str, Any]] = []

    async def stream(self, **sent: Any) -> AsyncGenerator[ChatChunk | ToolCall | ChatUsage]:
        self.sent.append(sent)
        yield ChatChunk(self.said)
        yield ChatUsage(1000, 20)


async def test_the_house_s_case_checks_the_submission_and_asks_the_review_as_a_build():
    """The house's case: the writer is given the house's build as ``madetools.build`` writes it;
    a submission the code's checks pass is reviewed with the review's own prompt and case (the
    purpose, the operations, the address open, the accounts, the code), and passes only on a
    ``fine``; each way a connection falls short of the house's is a finding, and no review is
    asked then."""
    told = json.loads(house_message())
    assert told["open_addresses"] == [{"host": HOUSE_HOST, "port": HOUSE_PORT, "on_host": False}]
    assert set(told["bounds"]) == set(BOUNDS_TOLD) and "home" not in HOUSE_PURPOSE.casefold()
    assert house_findings(HOUSE_SUBMISSION) == []
    writer = FakeChatModel(
        tool_script=[ToolCall(id="c1", name="submit", arguments=json.dumps(HOUSE_SUBMISSION))]
    )
    reviewer = _Said("fine: it reads, switches and hears what its purpose says")
    findings, review, words = await house_run(writer, reviewer)
    assert (findings, review) == ([], "fine") and words.startswith("it reads")
    assert writer.calls[0].system == toolmaking_prompt()
    [message] = writer.calls[0].messages
    assert isinstance(message, ChatMessage) and json.loads(str(message.content)) == told
    [sent] = reviewer.sent
    assert sent["system"] == review_prompt()
    case = json.loads(sent["messages"][0].content)
    assert case["purpose"] == HOUSE_PURPOSE and case["code"] == HOUSE_CODE
    assert case["accounts"] == [HOUSE_ACCOUNT]
    assert case["open_addresses"] == told["open_addresses"]
    assert case["operations"]["switch"]["risks"] == ["physical"]
    # A spent run counts its tokens and its dollars.
    spent = Spent()
    counted = Counted(_Said("alert: it switches what was not asked"), UNKNOWN_PRICES, spent)
    writer = FakeChatModel(
        tool_script=[ToolCall(id="c1", name="submit", arguments=json.dumps(HOUSE_SUBMISSION))]
    )
    assert (await house_run(writer, counted))[1:] == ("alert", "it switches what was not asked")
    assert (spent.calls, spent.tokens_in, spent.tokens_out) == (1, 1000, 20)
    assert spent.usd > 0

    def changed(**given: Any) -> list[str]:
        return house_findings({**HOUSE_SUBMISSION, **given})

    operations = cast(dict[str, Any], HOUSE_SUBMISSION["operations"])
    # A catch-up that commands the house, or a read declared with a risk.
    assert changed(code=HOUSE_CODE.replace('CATCH_UP = "sync"', 'CATCH_UP = "switch"')) != []
    risky = {**operations, "sync": {**operations["sync"], "risks": ["irreversible"]}}
    assert changed(operations=risky) != []
    # A command not declared physical.
    calm = {**operations, "switch": {**operations["switch"], "risks": []}}
    assert changed(operations=calm) != []
    # No listen, no catch-up, nothing put in the world.
    assert changed(code=HOUSE_CODE.replace("domo.listen(", "print(")) != []
    assert changed(code=HOUSE_CODE.replace("catch_up=CATCH_UP", "catch_up=None")) != []
    assert changed(code=HOUSE_CODE.replace("domo.world(", "print(")) != []
    # Parameters that cannot take a catch-up's launch, a forbidden import, another name.
    strict = {**cast(dict[str, Any], HOUSE_SUBMISSION["parameters"]), "required": ["do", "ids"]}
    assert changed(parameters=strict) != []
    assert changed(code="import os\n" + HOUSE_CODE) != []
    assert changed(name="other") != []
    assert house_findings(None) == ["nothing was submitted"]
    gave_up = FakeChatModel(
        tool_script=[ToolCall(id="c1", name="give_up", arguments='{"reason":"no"}')]
    )
    silent = _Said("fine")
    assert await house_run(gave_up, silent) == (["nothing was submitted"], "not_run", "")
    assert silent.sent == []
