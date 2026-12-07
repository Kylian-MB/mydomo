"""A chain is decided by access (design of step 3, part 3.8): each step through level 0, the judge
once for the whole chain when one step at least has no rule, a refusal of a step refusing the
chain with its number, and a chain the judge asks a yes for stored as one request."""

import json
from typing import Any

import pytest
from domo_core.access.decide import Verdict
from domo_core.access.grants import On, set_lock
from domo_core.accounts.actors import actor_of
from domo_core.accounts.models import Person
from domo_core.conversation import access_step
from domo_core.conversation.execution import handle_tool_call
from domo_core.llm.types import ToolCall
from test_access_wiring import FakeJudge, _answers
from test_concerned_person import _people, _requests, _turn


@pytest.fixture
def judged(monkeypatch: pytest.MonkeyPatch) -> FakeJudge:
    fake = FakeJudge()

    class _Judge:
        def __init__(self, *_: Any) -> None:
            pass

        async def __call__(self, *args: Any) -> Verdict:
            return await fake.judge(*args)

    monkeypatch.setattr(access_step, "AccessJudge", _Judge)
    return fake


def _chain(*people: Person) -> ToolCall:
    """A chain that takes back the device of each of ``people``, in order."""
    steps = [{"tool": "take_back", "arguments": {"person": str(p.id)}} for p in people]
    return ToolCall("c", "do_in_order", json.dumps({"steps": steps}))


async def test_a_chain_of_natural_steps_runs_at_once_and_no_judge_is_asked(
    session_factory, judged: FakeJudge
):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    record = await handle_tool_call(_chain(people["Alex"]), ctx=ctx, reply_id=reply_id)
    assert record.status == "done", record.model_result
    assert judged.asked == []


async def test_the_judge_reads_the_whole_chain_once(session_factory, judged: FakeJudge):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), ("Paul", "adult"))
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    record = await handle_tool_call(
        _chain(people["Dana"], people["Paul"]), ctx=ctx, reply_id=reply_id
    )
    assert record.status == "done", record.model_result
    [(_, _, case)] = judged.asked
    assert case == "act"


async def test_a_chain_the_judge_asks_a_yes_for_is_one_request(session_factory, judged: FakeJudge):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), ("Paul", "adult"))
    _answers(judged, Verdict("ask", reason="they are not hers"))
    ctx, reply_id, _ = await _turn(session_factory, people["Dana"])
    record = await handle_tool_call(
        _chain(people["Paul"], people["Alex"]), ctx=ctx, reply_id=reply_id
    )
    assert record.status == "waiting", record.model_result
    assert len(judged.asked) == 1
    [request] = await _requests(session_factory)
    # A chain waits where it was asked: a person access names is answered by the owner (R33).
    assert (request.requester_id, request.approver_kind) == (people["Dana"].id, "owner")
    assert request.chain_basis is not None


async def test_a_lock_on_a_step_refuses_the_chain_with_its_number(
    session_factory, judged: FakeJudge
):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    alex, dana = people["Alex"], people["Dana"]
    async with session_factory() as writer:
        await set_lock(
            writer, actor_of(alex), On("person", dana.id), "type", "device.remove", "not now"
        )
        await writer.commit()
    ctx, reply_id, _ = await _turn(session_factory, dana)
    record = await handle_tool_call(_chain(dana, alex), ctx=ctx, reply_id=reply_id)
    assert (record.status, record.model_result["reason"]) == ("refused", "not_allowed")
    assert record.model_result["step"] == 1
    assert judged.asked == []
    assert await _requests(session_factory) == []
