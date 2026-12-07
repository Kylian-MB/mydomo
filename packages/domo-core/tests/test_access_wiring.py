"""Every call that is not a chain is decided by access (design of step 3, part 3.1): the code
first, the judge once when the code has no rule, and the call's record says what came of it: run,
waiting for whom the code says, or refused with the reason."""

from typing import Any

import pytest
from domo_core.access.decide import Verdict
from domo_core.access.grants import On, set_lock
from domo_core.access.level0 import NoRule, Question
from domo_core.accounts.actors import actor_of
from domo_core.actions.described import DescribedAction
from domo_core.conversation import access_step
from domo_core.conversation.execution import handle_tool_call
from test_concerned_person import _people, _requests, _turn, take_back
from test_made_tools_tools import _yes
from test_own_idea import mark


class FakeJudge:
    """The judge of the test: what it was asked, and what it answers."""

    def __init__(self, *verdicts: Verdict) -> None:
        self.asked: list[tuple[Question, NoRule, str]] = []
        self._verdicts = verdicts or (Verdict("do"),)

    async def judge(
        self, question: Question, why: NoRule, action: DescribedAction, case: str
    ) -> Verdict:
        self.asked.append((question, why, case))
        return self._verdicts[min(len(self.asked), len(self._verdicts)) - 1]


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


def _answers(judge: FakeJudge, *verdicts: Verdict) -> None:
    judge._verdicts = verdicts  # pyright: ignore[reportPrivateUsage]


async def test_the_owner_takes_back_his_own_device_at_once_and_no_judge_is_asked(
    session_factory, judged
):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    record = await handle_tool_call(take_back(people["Alex"]), ctx=ctx, reply_id=reply_id)
    assert record.status == "done", record.model_result
    assert judged.asked == []


async def test_the_owner_on_someone_else_s_thing_goes_to_the_judge(session_factory, judged):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    record = await handle_tool_call(take_back(people["Dana"]), ctx=ctx, reply_id=reply_id)
    assert record.status == "done", record.model_result
    [(question, _, case)] = judged.asked
    assert (question.whose, case) == ("other", "act")


async def test_the_judge_s_ask_on_someone_else_s_thing_waits_for_them(session_factory, judged):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), ("Paul", "adult"))
    _answers(judged, Verdict("ask", reason="it is Paul's"))
    ctx, reply_id, _ = await _turn(session_factory, people["Dana"])
    record = await handle_tool_call(take_back(people["Paul"]), ctx=ctx, reply_id=reply_id)
    assert record.status == "waiting", record.model_result
    [request] = await _requests(session_factory)
    assert (request.concerned_id, request.requester_id) == (people["Paul"].id, people["Dana"].id)


async def test_the_judge_s_ask_on_the_owner_s_thing_waits_for_the_owner(session_factory, judged):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    _answers(judged, Verdict("ask", reason="it is Alex's"))
    ctx, reply_id, _ = await _turn(session_factory, people["Dana"])
    record = await handle_tool_call(take_back(people["Alex"]), ctx=ctx, reply_id=reply_id)
    assert record.status == "waiting", record.model_result
    assert (record.model_result["asked_by"], record.model_result["why"]) == (
        "judge",
        "it is Alex's",
    )
    [request] = await _requests(session_factory)
    assert request.approver_kind == "owner"


async def test_the_judge_s_do_not_refuses_with_its_reason(session_factory, judged):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    _answers(judged, Verdict("do_not", reason="not hers"))
    ctx, reply_id, _ = await _turn(session_factory, people["Dana"])
    record = await handle_tool_call(take_back(people["Alex"]), ctx=ctx, reply_id=reply_id)
    assert record.status == "refused"
    assert (record.model_result["reason"], record.model_result["why"]) == ("judge", "not hers")
    assert await _requests(session_factory) == []


async def test_a_lock_refuses_before_any_judge(session_factory, judged):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    alex, dana = people["Alex"], people["Dana"]
    async with session_factory() as writer:
        await set_lock(
            writer, actor_of(alex), On("person", dana.id), "type", "device.remove", "not now"
        )
        await writer.commit()
    ctx, reply_id, _ = await _turn(session_factory, dana)
    record = await handle_tool_call(take_back(alex), ctx=ctx, reply_id=reply_id)
    assert (record.status, record.model_result["reason"]) == ("refused", "not_allowed")
    assert judged.asked == []


async def test_access_that_cannot_be_read_runs_nothing(session_factory, judged, monkeypatch):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))

    async def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("down")

    monkeypatch.setattr(access_step, "decide_now", broken)
    ctx, reply_id, _ = await _turn(session_factory, people["Dana"])
    record = await handle_tool_call(take_back(people["Alex"]), ctx=ctx, reply_id=reply_id)
    assert record.status != "done"
    assert record.model_result["reason"] == "not_read"


async def test_the_yes_of_whose_thing_it_is_runs_it(session_factory, judged):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), ("Paul", "adult"))
    _answers(judged, Verdict("ask", reason="it is Paul's"))
    ctx, reply_id, _ = await _turn(session_factory, people["Dana"])
    await handle_tool_call(take_back(people["Paul"]), ctx=ctx, reply_id=reply_id)
    [request] = await _requests(session_factory)
    outcome, _ = await _yes(ctx, request.id, people["Paul"])
    assert outcome == "executed"
    assert len(judged.asked) == 1


async def test_a_lock_set_while_it_waited_holds_it_back_at_the_yes(session_factory, judged):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), ("Paul", "adult"))
    alex, dana = people["Alex"], people["Dana"]
    _answers(judged, Verdict("ask", reason="it is Paul's"))
    ctx, reply_id, _ = await _turn(session_factory, dana)
    await handle_tool_call(take_back(people["Paul"]), ctx=ctx, reply_id=reply_id)
    [request] = await _requests(session_factory)
    async with session_factory() as writer:
        await set_lock(
            writer, actor_of(alex), On("person", dana.id), "type", "device.remove", "not now"
        )
        await writer.commit()
    outcome, _ = await _yes(ctx, request.id, people["Paul"])
    assert outcome == "refused"


async def test_his_idea_in_someone_s_turn_is_held_back_by_their_lock(session_factory, judged):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), ("Paul", "adult"))
    alex, dana = people["Alex"], people["Dana"]
    async with session_factory() as writer:
        await set_lock(
            writer, actor_of(alex), On("person", dana.id), "type", "device.remove", "not now"
        )
        await writer.commit()
    ctx, reply_id, _ = await _turn(session_factory, dana)
    await handle_tool_call(mark("Paul lost it"), ctx=ctx, reply_id=reply_id)
    record = await handle_tool_call(take_back(people["Paul"]), ctx=ctx, reply_id=reply_id)
    assert (record.status, record.model_result["reason"]) == ("refused", "not_allowed")
    assert judged.asked == []


async def test_his_idea_on_someone_s_thing_asks_them_not_the_owner(session_factory, judged):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), ("Paul", "adult"))
    _answers(judged, Verdict("ask", reason="it is Paul's"))
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    await handle_tool_call(mark("Paul lost it"), ctx=ctx, reply_id=reply_id)
    record = await handle_tool_call(take_back(people["Paul"]), ctx=ctx, reply_id=reply_id)
    assert record.status == "waiting", record.model_result
    [request] = await _requests(session_factory)
    assert (request.concerned_id, request.by_domo) == (people["Paul"].id, True)
