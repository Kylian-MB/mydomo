"""The owner's "ask me first" on the assistant is read when the action runs (ruling R41).

On a type nobody is shown or judged for (a plan, a memory kept), a lock "ask me first" the owner set
on the assistant makes a call of his, in a turn he acts in on his own, wait for the owner's yes: a
request that is his (``by_domo``) and the owner's alone to answer. Without such a lock the call
runs at once. The turn is built as the core builds one on his own (``on_his_own``, his tables)."""

import pytest
from access_support import LIVE, people_of, requests_of, turn_of, yes_to
from domo_core.actions.catalog import DEFAULT_POLICY, on_his_own_tables
from domo_core.confirmations.service import decide_confirmation, may_decide, requester_context
from domo_core.conversation.execution import handle_tool_call
from domo_core.llm.types import ToolCall
from domo_core.memory.models import Memory
from domo_core.plans.models import Plan
from sqlalchemy import func, select

PLAN = '{"why": "Ask about the bins.", "on_return": true}'
BOILER = (
    '{"content": "The boiler is noisy in the morning.", "subject": "the boiler",'
    ' "kind": "fact", "private": false, "core": false}'
)
# (action type, tool, its arguments, the model its call writes)
CASES = [
    pytest.param("plan.set", "plan_set", PLAN, Plan, id="plan"),
    pytest.param("memory.keep", "memory_keep", BOILER, Memory, id="memory"),
]


async def written(session_factory, model) -> int:
    async with session_factory() as reader:
        return (await reader.scalar(select(func.count()).select_from(model))) or 0


async def household(session_factory):
    """Alex, the owner, and Dana, an adult, each with a conversation."""
    people = await people_of(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    return people["Alex"], people["Dana"]


async def his_call(session_factory, owner, tool: str, arguments: str):
    """The assistant, woken on his own in the owner's conversation, calls ``tool``."""
    ctx, reply_id, _ = await turn_of(
        session_factory, owner, on_his_own=True, policy=on_his_own_tables(DEFAULT_POLICY)
    )
    record = await handle_tool_call(ToolCall("c1", tool, arguments), ctx=ctx, reply_id=reply_id)
    return ctx, record


@pytest.mark.parametrize(("action_type", "tool", "arguments", "model"), CASES)
async def test_on_his_own_he_waits_for_the_owner_s_yes_before_he_acts(
    action_type, tool, arguments, model, session_factory, lock_access
):
    alex, dana = await household(session_factory)
    await lock_access(action_type, subject="assistant", ask_me_first=True)
    ctx, _ = await his_call(session_factory, alex, tool, arguments)
    # Nothing happened yet: a request that is his waits for the owner, who alone may answer it.
    assert await written(session_factory, model) == 0
    [asked] = await requests_of(session_factory)
    assert (asked.status, asked.by_domo, asked.tool_name) == ("pending", True, tool)
    assert asked.ask == "yes"
    assert may_decide(asked, alex, LIVE)
    assert not may_decide(asked, dana, LIVE)
    # On the owner's yes it is done, as his.
    outcome, _ = await yes_to(ctx, asked.id, alex)
    assert outcome == "executed"
    assert await written(session_factory, model) == 1


@pytest.mark.parametrize(("action_type", "tool", "arguments", "model"), CASES)
async def test_on_the_owner_s_no_nothing_is_done_and_nothing_else_happens(
    action_type, tool, arguments, model, session_factory, lock_access
):
    alex, _ = await household(session_factory)
    await lock_access(action_type, subject="assistant", ask_me_first=True)
    ctx, _ = await his_call(session_factory, alex, tool, arguments)
    [asked] = await requests_of(session_factory)
    await decide_confirmation(
        session_factory=session_factory,
        confirmation_id=asked.id,
        decider=alex,
        approve=False,
        via="button",
        reply_message_id=None,
        ctx_factory=requester_context(ctx),
        registry=ctx.registry,
        policy=DEFAULT_POLICY,
        now=LIVE,
    )
    assert await written(session_factory, model) == 0
    assert [c.status for c in await requests_of(session_factory)] == ["refused"]


@pytest.mark.parametrize(("action_type", "tool", "arguments", "model"), CASES)
async def test_without_his_lock_the_call_runs_at_once(
    action_type, tool, arguments, model, session_factory
):
    alex, _ = await household(session_factory)
    _, record = await his_call(session_factory, alex, tool, arguments)
    assert record.status == "done"
    assert await written(session_factory, model) == 1
    assert await requests_of(session_factory) == []
