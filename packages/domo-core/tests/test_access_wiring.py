"""Every call that is not a chain is decided by access (design of step 3, part 3.1): the code
first, the judge once when the code has no rule, and the call's record says what came of it: run,
waiting for whom the code says, or refused with the reason."""

import json
from typing import Any

from access_support import mark, take_back
from access_support import people_of as _people
from access_support import requests_of as _requests
from access_support import turn_of as _turn
from access_support import yes_to as _yes
from domo_core.access.decide import Verdict
from domo_core.access.grants import On, set_lock
from domo_core.accounts.actors import actor_of
from domo_core.conversation import access_step
from domo_core.conversation.execution import handle_tool_call
from domo_core.llm.types import ToolCall
from domo_core.people.models import PersonAct
from sqlalchemy import select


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
    judged.answers(Verdict("ask", reason="it is Paul's"))
    ctx, reply_id, _ = await _turn(session_factory, people["Dana"])
    record = await handle_tool_call(take_back(people["Paul"]), ctx=ctx, reply_id=reply_id)
    assert record.status == "waiting", record.model_result
    [request] = await _requests(session_factory)
    assert (request.concerned_id, request.requester_id) == (people["Paul"].id, people["Dana"].id)


async def test_the_judge_s_ask_on_the_owner_s_thing_waits_for_the_owner(session_factory, judged):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    judged.answers(Verdict("ask", reason="it is Alex's"))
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
    judged.answers(Verdict("do_not", reason="not hers"))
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
    judged.answers(Verdict("ask", reason="it is Paul's"))
    ctx, reply_id, _ = await _turn(session_factory, people["Dana"])
    await handle_tool_call(take_back(people["Paul"]), ctx=ctx, reply_id=reply_id)
    [request] = await _requests(session_factory)
    outcome, _ = await _yes(ctx, request.id, people["Paul"])
    assert outcome == "executed"
    assert len(judged.asked) == 1


async def test_a_lock_set_while_it_waited_holds_it_back_at_the_yes(session_factory, judged):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), ("Paul", "adult"))
    alex, dana = people["Alex"], people["Dana"]
    judged.answers(Verdict("ask", reason="it is Paul's"))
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
    # Refused by the code before access was asked: audited all the same (B9).
    from domo_core.audit.models import AuditEntry

    async with session_factory() as reader:
        found = await reader.scalars(
            select(AuditEntry).where(AuditEntry.action == "access.decision")
        )
        [entry] = [one for one in found if one.details["tool"] == "take_back"]
    assert (entry.details["tool"], entry.details["decision"], entry.details["reason"]) == (
        "take_back", "stop", "lock",
    )  # fmt: skip


async def test_his_idea_on_someone_s_thing_asks_them_not_the_owner(session_factory, judged):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), ("Paul", "adult"))
    judged.answers(Verdict("ask", reason="it is Paul's"))
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    await handle_tool_call(mark("Paul lost it"), ctx=ctx, reply_id=reply_id)
    record = await handle_tool_call(take_back(people["Paul"]), ctx=ctx, reply_id=reply_id)
    assert record.status == "waiting", record.model_result
    [request] = await _requests(session_factory)
    assert (request.concerned_id, request.by_domo) == (people["Paul"].id, True)


def _danger(said: str = "Dana is locked in and smells smoke") -> ToolCall:
    return ToolCall("e", "emergency", json.dumps({"danger": said}))


async def _yielded(session_factory: Any) -> list[PersonAct]:
    async with session_factory() as reader:
        return list(await reader.scalars(select(PersonAct).where(PersonAct.act == "lock_yielded")))


async def test_a_lock_yields_in_a_real_emergency_and_the_owner_is_told(session_factory, judged):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    alex, dana = people["Alex"], people["Dana"]
    async with session_factory() as writer:
        await set_lock(
            writer, actor_of(alex), On("person", dana.id), "type", "device.remove", "not now"
        )
        await writer.commit()
    judged.answers(Verdict("do", reason="someone is in danger"))
    ctx, reply_id, _ = await _turn(session_factory, dana)
    said = await handle_tool_call(_danger(), ctx=ctx, reply_id=reply_id)
    assert said.status == "done"
    record = await handle_tool_call(take_back(alex), ctx=ctx, reply_id=reply_id)
    assert record.status == "done", record.model_result
    [(_, _, case)] = judged.asked
    assert case == "emergency"
    [act] = await _yielded(session_factory)
    assert (act.owed_to_owner, act.person_id, act.reason) == (
        True, dana.id, "Dana is locked in and smells smoke",
    )  # fmt: skip


async def test_a_lock_holds_when_the_judge_sees_no_real_danger(session_factory, judged):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    alex, dana = people["Alex"], people["Dana"]
    async with session_factory() as writer:
        await set_lock(
            writer, actor_of(alex), On("person", dana.id), "type", "device.remove", "not now"
        )
        await writer.commit()
    judged.answers(Verdict("do_not", reason="no danger here"))
    ctx, reply_id, _ = await _turn(session_factory, dana)
    await handle_tool_call(_danger("I want it now"), ctx=ctx, reply_id=reply_id)
    record = await handle_tool_call(take_back(alex), ctx=ctx, reply_id=reply_id)
    assert (record.status, record.model_result["reason"]) == ("refused", "not_allowed")
    assert await _yielded(session_factory) == []
    # The danger was for that action only: the next one is not an emergency.
    record = await handle_tool_call(take_back(alex), ctx=ctx, reply_id=reply_id)
    assert record.status == "refused" and len(judged.asked) == 1


class _HangingPicker:
    """A picker of the judge's model that never answers."""

    async def model_for(self, task: str) -> Any:
        import anyio

        await anyio.sleep_forever()


async def test_a_picker_that_hangs_leaves_the_judge_s_fallback_to_decide_in_time(
    session_factory, monkeypatch
):
    """Review B1e: the judge's model is never found, and the facts left less than his own
    bounds: his fallback still decides, before the decision's time is up, never nothing."""
    from domo_core.access import judge as judge_module

    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), ("Paul", "adult"))
    # The time left once the facts are read is shorter than the judge's own bounds.
    monkeypatch.setattr(access_step, "_DECIDING_SECONDS", 2.0)
    monkeypatch.setattr(access_step, "_FALLBACK_SECONDS", 1.0, raising=False)
    assert judge_module.JUDGE_SECONDS > 1.0
    ctx, reply_id, _ = await _turn(session_factory, people["Dana"], judge_models=_HangingPicker())
    record = await handle_tool_call(take_back(people["Paul"]), ctx=ctx, reply_id=reply_id)
    assert record.model_result.get("reason") != "took_too_long", record.model_result
    assert record.status in ("done", "waiting", "refused"), record.model_result
