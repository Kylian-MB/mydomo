"""The locks read again at the yes (A2 of the review wave): an "ask me first" never hides another
"ask me first" or a lock with words. Each setter of an "ask me first" says yes in turn, never one
for another; once they did, a lock with words on the act or on one of its things is read by the
judge, whose ``ask``, or silence, asks the one who set it (I1, B1b), and a lock on a thing set
while the request waits is read at the yes."""

import uuid
from typing import Any

from access_support import FakeJudge, requests_of
from domo_core.access.decide import Verdict
from domo_core.access.grants import Bounds, On, set_lock
from domo_core.accounts.actors import actor_of
from domo_core.accounts.models import Person
from domo_core.confirmations.models import Confirmation
from domo_core.confirmations.service import decide_confirmation, requester_context
from domo_core.conversation.execution import handle_tool_call
from domo_core.tools.context import ToolContext
from support_attacks import POLICY, House, a_house, act

# What the owner said of the oven for Sam: what the code cannot check, the judge reads.
ADULT_IN_THE_KITCHEN = "not unless an adult is in the kitchen"


async def _lock(
    house: House, by: str, on: str, thing: str, *, ask_me_first: bool = False, words: str = ""
) -> uuid.UUID:
    """``by`` sets a lock on ``on`` for ``thing``: "ask me first", or with ``words``."""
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


async def _yes(ctx: ToolContext, request_id: uuid.UUID, decider: Person) -> str:
    outcome, _ = await decide_confirmation(
        session_factory=ctx.session_factory,
        confirmation_id=request_id,
        decider=decider,
        approve=True,
        via="button",
        reply_message_id=None,
        ctx_factory=requester_context(ctx),
        registry=ctx.registry,
        policy=POLICY,
        now=ctx.clock(),
    )
    return outcome


async def _request(house: House) -> Confirmation:
    [request] = await requests_of(house.session_factory)
    return request


async def _sams_oven(house: House) -> tuple[ToolContext, Confirmation]:
    """Sam asks for the oven: it waits."""
    ctx, reply_id = await house.turn("Sam")
    record = await handle_tool_call(act("oven.kitchen"), ctx=ctx, reply_id=reply_id)
    assert record.status == "waiting", record.model_result
    assert house.ran == []
    return ctx, await _request(house)


async def test_two_ask_me_first_on_one_act_ask_each_setter_in_turn(
    session_factory: Any, judged: FakeJudge
):
    house = await a_house(session_factory)
    await _lock(house, "Dana", "Sam", "oven", ask_me_first=True)
    await _lock(house, "Alex", "Sam", "oven", ask_me_first=True)
    ctx, request = await _sams_oven(house)
    setters = {
        house.people["Alex"].id: house.people["Alex"],
        house.people["Dana"].id: house.people["Dana"],
    }
    first = request.concerned_id
    assert first is not None and first in setters
    [second] = [p for i, p in setters.items() if i != first]
    assert await _yes(ctx, request.id, setters[first]) == "approver_changed"
    # The first yes stands and is kept; the other setter is asked, and nothing ran yet.
    waiting = await _request(house)
    assert (waiting.status, waiting.concerned_id, waiting.yes_of) == ("pending", second.id, [first])
    assert house.ran == []
    assert await _yes(ctx, request.id, second) == "executed"
    assert len(house.ran) == 1
    assert judged.asked == []


async def test_a_lock_with_words_is_read_once_the_ask_me_first_said_yes(
    session_factory: Any, judged: FakeJudge
):
    house = await a_house(session_factory)
    await _lock(house, "Dana", "Sam", "oven", ask_me_first=True)
    await _lock(house, "Alex", "Sam", "oven", words=ADULT_IN_THE_KITCHEN)
    ctx, request = await _sams_oven(house)
    assert request.concerned_id == house.people["Dana"].id
    judged.answers(Verdict("do_not", reason="nobody is in the kitchen"))
    # Dana's yes does not answer the owner's words: the judge reads them, and they hold.
    assert await _yes(ctx, request.id, house.people["Dana"]) == "refused"
    [(question, why, case)] = judged.asked
    assert (why.words, case) == ((ADULT_IN_THE_KITCHEN,), "act")
    assert house.ran == []


async def test_a_lock_with_words_the_judge_asks_of_asks_the_one_who_set_it(
    session_factory: Any, judged: FakeJudge
):
    house = await a_house(session_factory)
    await _lock(house, "Dana", "Sam", "oven", ask_me_first=True)
    await _lock(house, "Alex", "Sam", "oven", words=ADULT_IN_THE_KITCHEN)
    ctx, request = await _sams_oven(house)
    judged.answers(Verdict("ask", reason="is an adult there?"))
    assert await _yes(ctx, request.id, house.people["Dana"]) == "approver_changed"
    waiting = await _request(house)
    assert (waiting.concerned_id, waiting.approver_kind) == (house.people["Alex"].id, "owner")
    assert house.ran == []
    # The one who set it says yes: his yes is his exception to his own words.
    judged.answers(Verdict("ask"))
    assert await _yes(ctx, request.id, house.people["Alex"]) == "executed"
    assert len(house.ran) == 1


async def test_a_lock_on_a_thing_set_while_the_request_waits_is_read_at_the_yes(
    session_factory: Any, judged: FakeJudge
):
    house = await a_house(session_factory)
    await _lock(house, "Dana", "Sam", "oven", ask_me_first=True)
    ctx, request = await _sams_oven(house)
    # The owner locks the oven for Sam meanwhile.
    await _lock(house, "Alex", "Sam", "oven")
    assert await _yes(ctx, request.id, house.people["Dana"]) == "refused"
    assert house.ran == []
