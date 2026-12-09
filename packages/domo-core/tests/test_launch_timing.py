"""The times of the steps of one launch of a tool, on the core's side (``domo_common.timing``):
one DEBUG line per call of a tool the turn handles, per launch, per request out, per audit line
and per call of a model, on the logger ``domo_core.timing``. A line holds ids, names of steps and
milliseconds: never a word of the conversation, an argument, an address or an account."""

import json
import logging
import re
from typing import Any, get_args

import pytest
from chat_support import ChatPilot, ChatServer
from domo_common.sandbox_api import JsonObject
from domo_common.timing import Steps
from domo_core.accounts.models import Person
from domo_core.madetools.asks import ProgramAsk
from domo_core.madetools.launch import Launched
from domo_core.madetools.means import ASK_KINDS, ask_kind
from fakes import FakeSandbox
from test_madetools_handover import add_tool as add_program_tool
from test_madetools_in_turn import EACH, LUNCH, add_tool, answers, done
from test_madetools_out import OPERATIONS, FakeOut, account, going_out, launched, opened, sending

TIMING = "domo_core.timing"
# A time is told with one decimal: an amount with three can never be one of them.
OWN_LUNCH = {**LUNCH, "amount": 42.125}


@pytest.fixture
async def dana(add_member) -> Person:
    await add_member("Alex", "owner")
    return await add_member("Dana", "adult")


LINE = re.compile(
    r"timed: what=(?P<what>[a-z]+(?:[._][a-z]+)*) "
    r"id=(?P<id>-|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})"
    r"(?P<steps>(?: [a-z]+(?:_[a-z]+)*_ms=\d+\.\d)+)"
)


def timed(caplog: pytest.LogCaptureFixture) -> dict[str, list[tuple[str, list[str]]]]:
    """The timing lines logged, by what they time: per line its id and the names of its steps.
    Every line is checked to be the form above and nothing more, at DEBUG."""
    found: dict[str, list[tuple[str, list[str]]]] = {}
    for record in caplog.records:
        if record.name != TIMING:
            continue
        assert record.levelno == logging.DEBUG
        line = LINE.fullmatch(record.getMessage())
        assert line is not None, record.getMessage()
        steps = [part.split("_ms=")[0] for part in line["steps"].split()]
        found.setdefault(line["what"], []).append((line["id"], steps))
    return found


def text_of(caplog: pytest.LogCaptureFixture) -> str:
    return "\n".join(r.getMessage() for r in caplog.records if r.name == TIMING)


async def test_a_call_of_a_tool_in_a_turn_tells_the_times_of_its_steps(
    adult_chat: ChatPilot,
    chat_server: ChatServer,
    session_factory,
    caplog: pytest.LogCaptureFixture,
):
    chat_server.sandbox = FakeSandbox(answers(done(EACH)))
    tool_id = await add_tool(session_factory, "split")
    with caplog.at_level(logging.DEBUG, logger=TIMING):
        reply = await adult_chat.say_with_tool("t_split", OWN_LUNCH)
    assert reply.actions == [{"tool": "t_split", "status": "done"}]
    lines = timed(caplog)
    # Access's side of the call, under the reply's id: no yes-judge, no weighing any more.
    [(reply_id, steps)] = lines["call"]
    assert reply_id != "-"
    assert steps == ["person", "names", "described", "decided", "ran", "recorded", "total"]
    # The launch, under the tool's id: judged and counted, run in the sandbox, kept.
    [(launch_id, steps)] = lines["launch"]
    assert launch_id == str(tool_id)
    assert steps == ["judged", "sandbox", "kept", "woken"]
    # Each audit line of the turn, and each call of a model.
    assert lines["audit"] and all(steps == ["lock", "written"] for _, steps in lines["audit"])
    assert lines["model.call"]
    assert all(steps == ["reserved", "stream", "settled"] for _, steps in lines["model.call"])
    # Nothing of what was said, asked or answered, nor a name.
    told = text_of(caplog)
    name = adult_chat.person.display_name
    for words in ("harbour", "42.125", EACH, "split", name, json.dumps(OWN_LUNCH)):
        assert words not in told


async def test_a_request_out_tells_the_times_of_its_steps_and_nothing_of_where_it_went(
    session_factory, live_clock, dana, caplog: pytest.LogCaptureFixture
):
    """A program that begins an operation and goes out with an account to a named address: the
    launch tells what its program's requests took by kind, the request out its own steps (the
    address read open, the name looked up, the barrier, the account, the send, the second audit
    line). No host, no path, no account, no operation."""
    host = "lamp"
    tool = await add_program_tool(session_factory, "lights", OPERATIONS)
    await opened(session_factory, "lights", host=host)
    await account(session_factory, "lamp_token", None, dana)
    get: JsonObject = {
        "do": "out",
        "method": "GET",
        "url": f"http://{host}:8080/api/states?room=cellar",
        "account": "lamp_token",
    }
    gatekeeper = FakeOut()
    deps = going_out(session_factory, live_clock, {"lights": sending(get)}, gatekeeper)
    with caplog.at_level(logging.DEBUG, logger=TIMING):
        came: Any = await launched(deps, tool, dana)
    assert isinstance(came, Launched) and came.status == "done"
    assert [request.resolve_only for request in gatekeeper.asked] == [True, False]
    lines = timed(caplog)
    [(launch_id, steps)] = lines["launch"]
    assert launch_id == str(tool.id)
    assert steps == ["judged", "sandbox", "ask_begin", "ask_out", "kept", "woken"]
    [(out_id, steps)] = lines["out"]
    assert out_id == str(tool.id)
    assert steps == ["open", "lookup", "judged", "account", "sent", "audited"]
    told = text_of(caplog)
    for words in (host, "8080", "states", "cellar", "lamp_token", "lights", "read_state", "Dana"):
        assert words not in told


async def test_the_timing_lines_are_silent_in_a_service_as_it_is_set_up(
    session_factory, live_clock, dana, caplog: pytest.LogCaptureFixture
):
    """At the level a service logs (INFO), a launch writes no timing line."""
    tool = await add_program_tool(session_factory, "lights", OPERATIONS)
    deps = going_out(session_factory, live_clock, {"lights": sending()}, FakeOut())
    with caplog.at_level(logging.INFO):
        await launched(deps, tool, dana)
    assert text_of(caplog) == ""


def test_every_kind_of_request_of_a_program_has_a_name_a_timing_line_takes():
    """What a launch's line tells of its program's requests is named from a table of the
    code, one name per kind of request: adding a kind without its name fails here, never in a
    launch after its program ran."""
    kinds = get_args(ProgramAsk.__value__)
    assert set(ASK_KINDS) == set(kinds)
    steps = Steps(logging.getLogger("domo_test.timing"), "launch")
    for name in ASK_KINDS.values():
        steps.add(f"ask_{name}", 0.0)
    assert sorted(ASK_KINDS.values()) == sorted(
        ["begin", "read", "write", "act", "tool", "later", "wake", "out", "world", "listen", "when"]
    )
    # A kind the table does not know is told as ``other``, never an error.
    assert ask_kind(object()) == "other"  # pyright: ignore[reportArgumentType]
