"""Caps that hold whatever else lets something through (restored by behaviour from
``test_people_stays.py``, ``test_madetools_in_turn.py`` and ``test_madetools_bounds.py`` on
``main``).

* The owner's own rule in words on inviting ("sixty days at most") binds him too: an invitation
  with no end goes to the judge with those words, and the judge's no leaves no invitation.
* Launches of one answer under a standing agreement counted per day are counted one by one: the
  third of three, past the agreement's two, does not spend without a yes.
* With every setting of the launches huge, a lock on beginning what costs still refuses it, and
  an agreement's amount still stops an order that costs more."""

import json
from typing import Any

import pytest
from access_support import FakeJudge
from access_support import people_of as _people
from access_support import turn_of as _turn
from chat_support import ChatPilot, ChatServer
from domo_core.access import grants
from domo_core.access.decide import Verdict
from domo_core.access.grants import Bounds, On
from domo_core.accounts.actors import actor_of
from domo_core.accounts.models import Person
from domo_core.actions.catalog import PROGRAM_BEGIN
from domo_core.conversation.execution import handle_tool_call
from domo_core.household.models import Invitation
from domo_core.llm.types import ToolCall
from domo_core.madetools.settings import SETTINGS, set_house
from fakes import FakeRefused
from sqlalchemy import select
from test_madetools_handover import add_tool, by_program
from test_madetools_in_turn import SeveralCalls
from test_madetools_yes import ORDER, Shop, an_agreement, deps_at, launched, spending, stops

SIXTY_DAYS = "sixty days at most for anyone I invite"
# Every setting of the launches at a figure no use reaches.
ALL_HUGE: dict[str, int | None] = dict.fromkeys(SETTINGS, 10**9)


def _call(name: str, **arguments: Any) -> ToolCall:
    return ToolCall("a", name, json.dumps(arguments))


async def test_the_owner_s_sixty_days_stop_an_invitation_with_no_end(
    session_factory, judged: FakeJudge
):
    people = await _people(session_factory, ("Alex", "owner"))
    alex = people["Alex"]
    async with session_factory() as writer:
        await grants.set_lock(
            writer, actor_of(alex), On("person", alex.id), "type", "household.invite",
            "short stays", Bounds(words=SIXTY_DAYS),
        )  # fmt: skip
        await writer.commit()
    judged.answers(Verdict("do_not", reason="a stay with no end is longer than sixty days"))
    ctx, reply_id, _ = await _turn(session_factory, alex)
    record = await handle_tool_call(
        _call("household_invite", display_name="Sam", role="guest", no_end=True),
        ctx=ctx, reply_id=reply_id,
    )  # fmt: skip
    assert record.status == "refused", record.model_result
    # Nobody locks the owner but himself: his own words reached the judge.
    [(_, why, _)] = judged.asked
    assert SIXTY_DAYS in why.words
    async with session_factory() as reader:
        assert list(await reader.scalars(select(Invitation))) == []


# --- launches under an agreement counted per day ------------------------------------------------


@pytest.fixture
async def dana(add_member) -> Person:
    await add_member("Alex", "owner")
    return await add_member("Dana", "adult")


async def test_launches_of_one_answer_under_an_agreement_by_count_are_counted_one_by_one(
    adult_chat: ChatPilot, chat_server: ChatServer, session_factory
):
    shop = Shop()
    chat_server.sandbox = by_program(order=shop)
    tool = await add_tool(session_factory, "order", ORDER)
    async with session_factory() as writer:
        writer.add(an_agreement(tool.id, adult_chat.person.id, times=2, per="day"))
        await writer.commit()
    adult_chat.use_model(
        SeveralCalls(*(ToolCall(f"c{n}", "t_order", json.dumps({"n": n})) for n in range(3)))
    )
    reply = await adult_chat.say("order three times")
    statuses = [result.get("launch") for result in reply.model_results]
    assert statuses.count("done") == 2, reply.model_results
    assert shop.ordered == 2
    declared = await spending(session_factory)
    assert len(declared) == 2 and all(spent.grant_id is not None for spent in declared)


# --- the caps hold, whatever the settings -------------------------------------------------------


async def test_with_every_setting_huge_a_spending_limit_still_stops_a_begin(
    session_factory, live_clock, dana, lock_access
):
    async with session_factory() as writer:
        await set_house(writer, ALL_HUGE)
        await writer.commit()
    tool = await add_tool(session_factory, "order", ORDER)
    shop = Shop()

    async def program(request: Any, ask: Any) -> Any:
        try:
            return await shop(request, ask)
        except FakeRefused as refused:
            return refused.reason

    deps = deps_at(session_factory, live_clock, by_program(order=program), [])
    # An agreement up to one euro: the order of 32.50 is not under it, it waits for a yes.
    async with session_factory() as writer:
        writer.add(an_agreement(tool.id, dana.id, amount=100, times=10, per="day"))
        await writer.commit()
    assert (await launched(deps, tool.id, dana)).status == "stopped"
    assert len(await stops(session_factory)) == 1
    # A lock on beginning what costs: refused, whatever the settings.
    await lock_access(PROGRAM_BEGIN, person=dana)
    assert (await launched(deps, tool.id, dana)).result == "not_allowed"
    assert shop.ordered == 0
    assert await spending(session_factory) == []
