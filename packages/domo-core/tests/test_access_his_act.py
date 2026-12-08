"""The assistant's own act in a person's turn (A3 of the review wave): what binds the person of the
turn binds it too, alone or marked as his idea (``act_on_my_own``). Their own "ask me first" asks
them before he acts; someone else's on them asks that person; a lock with words on them goes to
the judge with its words; a lock without a condition refuses it."""

import uuid
from typing import Any

from access_support import FakeJudge, mark, requests_of
from domo_core.access.decide import Verdict
from domo_core.access.grants import Bounds, On, set_lock
from domo_core.accounts.actors import actor_of
from domo_core.conversation.execution import handle_tool_call
from support_attacks import House, a_house, act

WORDS = "not after ten in the evening"


async def _lock(
    house: House, by: str, on: str, thing: str, *, ask_me_first: bool = False, words: str = ""
) -> uuid.UUID:
    async with house.session_factory() as writer:
        row = await set_lock(
            writer,
            actor_of(house.people[by]),
            On("person", house.people[on].id),
            "thing",
            str(house.things[thing]),
            f"{by}'s lock",
            Bounds(words=words or None),
            ask_me_first=ask_me_first,
        )
        await writer.commit()
        return row.id


async def _his_idea_on_the_lamp(
    house: House, name: str, lamp: str = "light.living", heard_at: str | None = "mic-living"
) -> Any:
    ctx, reply_id = await house.turn(name, heard_at=heard_at)
    await handle_tool_call(mark("the room is dark"), ctx=ctx, reply_id=reply_id)
    return await handle_tool_call(act(lamp), ctx=ctx, reply_id=reply_id)


async def test_their_own_ask_me_first_asks_them_before_his_idea(
    session_factory: Any, judged: FakeJudge
):
    house = await a_house(session_factory)
    # Sam's "ask me first" on his own lamp: asked of nobody when he asks, of him before an idea.
    await _lock(house, "Sam", "Sam", "sam_lamp", ask_me_first=True)
    record = await _his_idea_on_the_lamp(house, "Sam", "light.sam", None)
    assert record.status == "waiting", record.model_result
    [request] = await requests_of(session_factory)
    assert request.concerned_id == house.people["Sam"].id
    assert house.ran == [] and judged.asked == []


async def test_someone_elses_ask_me_first_on_them_asks_that_person_before_his_idea(
    session_factory: Any, judged: FakeJudge
):
    house = await a_house(session_factory)
    await _lock(house, "Alex", "Dana", "lamp", ask_me_first=True)
    record = await _his_idea_on_the_lamp(house, "Dana")
    assert record.status == "waiting", record.model_result
    [request] = await requests_of(session_factory)
    # The owner's "ask me first": his yes, where he is.
    assert (request.approver_kind, request.asked_by) == ("owner", "rule")
    assert house.ran == []


async def test_a_lock_with_words_on_them_sends_his_idea_to_the_judge(
    session_factory: Any, judged: FakeJudge
):
    house = await a_house(session_factory)
    await _lock(house, "Alex", "Dana", "lamp", words=WORDS)
    judged.answers(Verdict("do_not", reason="it is late"))
    record = await _his_idea_on_the_lamp(house, "Dana")
    assert record.status == "refused", record.model_result
    [(_, why, _)] = judged.asked
    assert why.words == (WORDS,)
    assert house.ran == []


async def test_a_lock_on_them_refuses_his_idea(session_factory: Any, judged: FakeJudge):
    house = await a_house(session_factory)
    await _lock(house, "Alex", "Dana", "lamp")
    record = await _his_idea_on_the_lamp(house, "Dana")
    assert record.status == "refused", record.model_result
    assert house.ran == [] and judged.asked == []
