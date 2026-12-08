"""Who may agree, who is asked (final review of the judge-first branch): the owner's "ask me
first" on an act of the assistant waits for a yes someone can give, in the owner's own turn too
(B1); the person concerned is read again at the yes (B2); a chain of his own sent back for a plain
yes waits for the owner (B5); one rule says when an adult agrees for a child (A5)."""

import json
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any

import domo_core
from access_support import yes_to
from domo_core.access.actor import Actor, domo_actor
from domo_core.actions.catalog import DEFAULT_POLICY, an_adult_agrees_for
from domo_core.actions.described import DescribedAction
from domo_core.confirmations.chain import RestAsked
from domo_core.confirmations.decisions import Allow
from domo_core.confirmations.service import decide_confirmation, may_decide, requester_context
from domo_core.confirmations.steps import PlannedStep
from domo_core.conversation.execution import handle_tool_call
from domo_core.llm.types import JsonObject, ToolCall, ToolDefinition
from domo_core.tools.chain import _the_rest_waits
from domo_core.tools.context import ToolContext, ToolOutcome
from test_concerned_person import DOUBT, _judge, _paul_changes, _people, _requests, _turn
from test_own_idea import LIVE

SOURCE = Path(domo_core.__file__).parent
BY_HAND = {"code": "def run(entry):\n    return 1\n", "arguments": {}, "operations": {}}


async def _ask_me_first_on_his_runs(lock_access: Any, by: Any) -> None:
    """The owner's "ask me first" on the assistant's runs of a program: a lock on the assistant
    that his yes opens (design of step 3, part 3.2)."""
    await lock_access(
        "program.run",
        subject="assistant",
        by=by,
        reason="Ask me before the assistant runs a program.",
        ask_me_first=True,
    )


def run_by_hand() -> ToolCall:
    return ToolCall("p", "program_run", json.dumps(BY_HAND))


async def test_the_owner_s_rule_on_his_act_in_the_owner_s_own_turn_is_the_owner_s_to_answer(
    session_factory, lock_access
):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    alex = people["Alex"]
    await _ask_me_first_on_his_runs(lock_access, alex)
    ctx, reply_id, _ = await _turn(session_factory, alex)
    record = await handle_tool_call(run_by_hand(), ctx=ctx, reply_id=reply_id)
    assert record.status == "waiting", record.model_result
    [request] = await _requests(session_factory)
    # His request, the owner's to answer: never one nobody may say yes to.
    assert (request.by_domo, request.approver_kind) == (True, "owner")
    assert may_decide(request, alex, LIVE)


async def test_the_owner_s_rule_on_his_act_in_dana_s_turn_takes_the_owner_s_yes_alone(
    session_factory, lock_access
):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    alex, dana = people["Alex"], people["Dana"]
    await _ask_me_first_on_his_runs(lock_access, alex)
    ctx, reply_id, _ = await _turn(session_factory, dana)
    await handle_tool_call(run_by_hand(), ctx=ctx, reply_id=reply_id)
    [request] = await _requests(session_factory)
    assert (request.by_domo, request.approver_kind) == (True, "owner")
    assert may_decide(request, alex, LIVE) and not may_decide(request, dana, LIVE)


class TakeBackMoving:
    """A test-only tool: take back a device, whose owner is read when it is described
    (``belongs_to``, which a test changes: the device was entrusted to someone else)."""

    belongs_to: dict[str, uuid.UUID] = {}
    definition = ToolDefinition(
        name="take_back_moving",
        description="Take back a device.",
        parameters={"type": "object", "properties": {}, "additionalProperties": False},
    )
    action_type = "device.remove"

    async def describe(self, arguments: JsonObject, actor: Actor, ctx: Any) -> DescribedAction:
        return DescribedAction(
            connector="core",
            action_type=self.action_type,
            target="device:tablet",
            effect="self_profile",
            destination="household",
            facts={"person": f"person:{self.belongs_to['now']}", "is_self": False},
        )

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        return ToolOutcome("done", {}, {"key": "action.card.done", "params": {}})


async def test_the_person_concerned_is_read_again_at_the_yes(session_factory, monkeypatch):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), ("Tom", "adult"))
    alex, dana, tom = people["Alex"], people["Dana"], people["Tom"]
    tool = TakeBackMoving()
    tool.belongs_to = {"now": dana.id}
    _judge(monkeypatch, DOUBT)
    ctx, reply_id, _ = await _turn(session_factory, alex, on_his_own=True, reply_message_id=None)
    ctx = replace(ctx, registry={**ctx.registry, "take_back_moving": tool})
    record = await handle_tool_call(
        ToolCall("t", "take_back_moving", "{}"), ctx=ctx, reply_id=reply_id
    )
    assert record.status == "waiting"
    [request] = await _requests(session_factory)
    assert request.concerned_id == dana.id
    # Meanwhile the tablet is entrusted to Tom: Dana's yes no longer answers for it.
    tool.belongs_to["now"] = tom.id
    outcome, _ = await decide_confirmation(
        session_factory=session_factory,
        confirmation_id=request.id,
        decider=dana,
        approve=True,
        via="button",
        reply_message_id=None,
        ctx_factory=requester_context(ctx),
        registry=ctx.registry,
        policy=DEFAULT_POLICY,
        now=LIVE,
    )
    assert outcome == "refused"


LAST_KEY = DescribedAction(
    "core",
    "key.remove",
    "provider:p-x",
    "secrets",
    "household",
    {"last_key": True, "general_key_without_heir": True},
)


async def test_his_chain_sent_back_for_a_plain_yes_waits_for_the_owner(session_factory):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    alex, dana = people["Alex"], people["Dana"]
    ctx, reply_id, _ = await _turn(session_factory, alex, on_his_own=True, reply_message_id=None)
    ctx.domo_message_id = reply_id
    steps = [PlannedStep("key_remove", "key.remove", {"key": "p-x"}, LAST_KEY)]
    # A step of his chain on his own became the last key: sent back for a plain yes.
    asked = RestAsked(0, domo_actor(), LAST_KEY, Allow(), (), plain_yes=True)
    request_id = await _the_rest_waits(ctx, "do_in_order", steps, asked)
    [request] = await _requests(session_factory)
    assert request.id == request_id
    assert (request.by_domo, request.approver_kind) == (True, "owner")
    assert may_decide(request, alex, LIVE) and not may_decide(request, dana, LIVE)


def test_one_rule_says_when_an_adult_agrees_for_a_child():
    assert an_adult_agrees_for(True, "household.invite")
    assert not an_adult_agrees_for(True, "device.remove")
    assert not an_adult_agrees_for(False, "household.invite")
    # Neither level 0 nor who answers for a thing branch on a role's name for it.
    for module in ("access/level0.py", "access/decide.py", "actions/subjects.py"):
        assert 'role == "child"' not in (SOURCE / module).read_text(encoding="utf-8"), module


async def test_an_adult_s_ask_me_first_on_a_child_s_rename_runs_at_the_adult_s_yes(
    session_factory, lock_access
):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), ("Paul", "child"))
    dana, paul = people["Dana"], people["Paul"]
    await lock_access("profile.rename", person=paul, by=dana, ask_me_first=True)
    ctx, reply_id, _ = await _turn(session_factory, paul)
    rename = ToolCall("r", "profile_rename", json.dumps({"name": "Paulo"}))
    record = await handle_tool_call(rename, ctx=ctx, reply_id=reply_id)
    assert record.status == "waiting", record.model_result
    [request] = await _requests(session_factory)
    assert (request.concerned_id, request.asked_by) == (dana.id, "rule")
    # The one who set "ask me first" answers for it, though the name is Paul's: her yes is never
    # read as the yes of someone the thing no longer concerns.
    outcome, ran = await yes_to(ctx, request.id, dana)
    assert outcome == "executed", ran


async def test_an_adult_s_change_of_what_her_ask_me_first_holds_is_her_yes(
    session_factory, lock_access
):
    # A change by the one who set "ask me first" gives the plain yes it asks: it runs, and is
    # never sent on to the owner (R40 is for what more is asked of it).
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), ("Paul", "child"))
    dana, paul = people["Dana"], people["Paul"]
    await lock_access("profile.rename", person=paul, by=dana, ask_me_first=True)
    ctx, reply_id, _ = await _turn(session_factory, paul)
    rename = ToolCall("r", "profile_rename", json.dumps({"name": "Paulo"}))
    record = await handle_tool_call(rename, ctx=ctx, reply_id=reply_id)
    assert record.status == "waiting", record.model_result
    [request] = await _requests(session_factory)
    assert request.concerned_id == dana.id
    outcome, ran, _ = await _paul_changes(session_factory, dana, request, name="Paolo")
    assert outcome == "executed", ran
