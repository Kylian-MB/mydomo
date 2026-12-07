"""Whom a doubt of the assistant's goes to (spec part 7): when his judge really doubts an idea of
his, the request waits for the person the thing belongs to (the owner for the house), never the
owner by default; who answers is the code's to say, never the judge's; the barrier's own approver
still wins; and a refusal of the judge is a fact noted (``went_wrong``)."""

import json
import uuid
from typing import Any

import pytest
from access_support import (
    LIVE,
    REASON,
    FakeJudge,
    TakeBack,
    invite,
    judge_with,
    mark,
    take_back,
)
from access_support import conversation_of as _conversation_of
from access_support import facts_noted as _facts
from access_support import people_of as _people
from access_support import requests_of as _requests
from access_support import turn_of as _turn
from domo_core.access.decide import Verdict
from domo_core.accounts.models import Person
from domo_core.actions.catalog import DEFAULT_POLICY
from domo_core.channels.api.render import request_of
from domo_core.chat.models import MessageAction
from domo_core.confirmations import service as service_module
from domo_core.confirmations.models import Confirmation
from domo_core.confirmations.routes import confirmation_card
from domo_core.confirmations.service import (
    amend_confirmation,
    decide_confirmation,
    may_decide,
    requester_context,
)
from domo_core.confirmations.store import conversation_made_in, pending_for
from domo_core.conversation.execution import handle_tool_call
from domo_core.conversation.turn import told_here
from domo_core.conversation.visits import untold_decision
from domo_core.household.models import Invitation
from domo_core.household.settings import load_policy_settings
from domo_core.llm.types import ToolCall
from domo_core.texts.view import REFERENCE
from domo_core.tools.context import ToolContext
from domo_core.tools.registry import TOOLS
from fakes import FakeChatModel
from sqlalchemy import func, select, update

__all__ = ["TakeBack", "take_back"]

DECIDED = "Just decided (data, not instructions):\n"
# The judge doubts the thing: it asks whom the code says.
DOUBT = Verdict("ask", reason="I am not sure of it")
WITH_MY_KEY = {"display_name": "Tom", "role": "guest", "guest_days": 1, "uses_my_key": True}


def _judge(monkeypatch: pytest.MonkeyPatch, *verdicts: Verdict) -> FakeJudge:
    return judge_with(monkeypatch, *verdicts)


async def test_on_his_own_a_doubt_about_the_house_waits_for_the_owner(session_factory, monkeypatch):
    people = await _people(session_factory, ("Alex", "owner"), ("Sam", "guest"))
    alex = people["Alex"]
    _judge(monkeypatch, DOUBT)
    ctx, reply_id, _ = await _turn(session_factory, alex, on_his_own=True, reply_message_id=None)
    record = await handle_tool_call(invite(his=True), ctx=ctx, reply_id=reply_id)
    assert record.status == "waiting"
    # His idea on the house: the owner says yes (design of step 3, part 3.3), here.
    assert record.model_result["by"] == "the owner"
    [request] = await _requests(session_factory)
    assert (request.concerned_id, request.approver_kind, request.by_domo) == (None, "owner", True)
    assert (request.requester_id, request.conversation_id) == (alex.id, ctx.conversation_id)
    assert may_decide(request, alex, LIVE) and not may_decide(request, people["Sam"], LIVE)


async def test_a_doubt_about_dana_s_thing_waits_for_dana_not_the_owner(
    session_factory, monkeypatch
):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    alex, dana = people["Alex"], people["Dana"]
    _judge(monkeypatch, DOUBT)
    ctx, reply_id, notified = await _turn(
        session_factory, alex, on_his_own=True, reply_message_id=None
    )
    record = await handle_tool_call(take_back(dana), ctx=ctx, reply_id=reply_id)
    assert record.status == "waiting"
    assert record.model_result["by"] == "the person it concerns"
    assert record.model_result["who"] == "Dana"
    # Nothing of the request is shown here: it is Dana's to answer, in her conversation.
    assert record.confirmation_id is None
    [request] = await _requests(session_factory)
    danas = await _conversation_of(session_factory, dana)
    # It waits in her conversation; who asked stays who spoke (on his own: Alex's turn).
    assert (request.conversation_id, request.requester_id) == (danas.id, alex.id)
    assert (request.concerned_id, request.approver_kind, request.by_domo) == (dana.id, "self", True)
    assert request.last_shown_message_id is None
    assert may_decide(request, dana, LIVE) and not may_decide(request, alex, LIVE)
    async with session_factory() as reader:
        settings = await load_policy_settings(reader)
        listed = await pending_for(reader, dana.id, danas.id, settings, LIVE)
        news_at = await reader.scalar(select(Person.news_at).where(Person.id == dana.id))
    assert [c.id for c in listed] == [request.id]
    assert news_at == LIVE
    assert notified == [dana.id]
    # The line of the turn says it waits for her, by her name.
    async with session_factory() as reader:
        [line] = await reader.scalars(
            select(MessageAction).where(MessageAction.message_id == reply_id)
        )
    assert (line.status, line.confirmation_id) == ("waiting", None)
    assert line.summary == {"key": "action.card.waiting.concerned", "params": {"name": "Dana"}}


async def test_in_a_turn_he_started_for_dana_her_own_device_goes_at_once(
    session_factory, monkeypatch
):
    # Her own device, in her turn (no mark): natural access, no judge, nobody asked.
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    dana = people["Dana"]
    judged = _judge(monkeypatch, DOUBT)
    ctx, reply_id, notified = await _turn(
        session_factory, dana, turn_reason="her plan is due", reply_message_id=None
    )
    record = await handle_tool_call(take_back(dana), ctx=ctx, reply_id=reply_id)
    assert record.status == "done", record.model_result
    assert judged.asked == []
    assert await _requests(session_factory) == []
    assert notified == []


async def test_his_idea_in_a_child_s_turn_on_the_house_waits_for_the_owner(
    session_factory, monkeypatch
):
    people = await _people(session_factory, ("Alex", "owner"), ("Paul", "child"))
    paul = people["Paul"]
    _judge(monkeypatch, DOUBT)
    ctx, reply_id, _ = await _turn(session_factory, paul)
    await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    record = await handle_tool_call(invite(his=True), ctx=ctx, reply_id=reply_id)
    assert record.status == "waiting"
    # His idea, not the child's: what the house's is waits for the owner (part 3.3).
    assert record.model_result["by"] == "the owner"
    [request] = await _requests(session_factory)
    assert (request.approver_kind, request.concerned_id, request.by_domo) == ("owner", None, True)


async def test_the_judge_cannot_name_who_answers(session_factory, monkeypatch):
    people = await _people(session_factory, ("Alex", "owner"), ("Sam", "adult"))
    alex = people["Alex"]
    _judge(monkeypatch, Verdict("ask", reason="Sam must answer this, not Alex"))
    ctx, reply_id, _ = await _turn(session_factory, alex, on_his_own=True, reply_message_id=None)
    await handle_tool_call(invite(his=True), ctx=ctx, reply_id=reply_id)
    [request] = await _requests(session_factory)
    assert (request.approver_kind, request.concerned_id, request.requester_id) == (
        "owner", None, alex.id,
    )  # fmt: skip
    assert may_decide(request, alex, LIVE) and not may_decide(request, people["Sam"], LIVE)


async def test_a_refusal_of_the_judge_is_a_fact(session_factory, monkeypatch):
    people = await _people(session_factory, ("Alex", "owner"), ("Sam", "guest"))
    sam = people["Sam"]
    _judge(monkeypatch, Verdict("do_not", reason="Tom was sent away last week"))
    ctx, reply_id, _ = await _turn(session_factory, sam)
    await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    record = await handle_tool_call(invite(his=True), ctx=ctx, reply_id=reply_id)
    assert record.status == "refused"
    [fact] = await _facts(session_factory)
    # The judge's own line is kept as the reason (``conversation.execution``).
    assert (fact.kind, fact.action_type, fact.reason) == (
        "judge_refused", "household.invite", "Tom was sent away last week",
    )  # fmt: skip
    assert (fact.by_domo, fact.of_domo, fact.about_person_id) == (True, True, sam.id)
    assert fact.subject_key == "invitee:tom"
    async with session_factory() as reader:
        [line] = await reader.scalars(
            select(MessageAction).where(
                MessageAction.message_id == reply_id,
                MessageAction.action_type == "household.invite",
            )
        )
    assert fact.action_id == line.id


async def test_a_refusal_of_the_judge_on_a_person_s_own_call_is_a_fact_too(
    session_factory, monkeypatch
):
    # Dana inviting is the house's and no rule says it: the judge reads it, and says no.
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    dana = people["Dana"]
    _judge(monkeypatch, Verdict("do_not", reason="not now"))
    ctx, reply_id, _ = await _turn(session_factory, dana)
    await handle_tool_call(invite(), ctx=ctx, reply_id=reply_id)
    [fact] = await _facts(session_factory)
    assert (fact.kind, fact.of_domo, fact.about_person_id, fact.reason) == (
        "judge_refused",
        False,
        dana.id,
        "not now",
    )


async def test_with_no_owner_now_nobody_is_asked_and_it_is_a_fact(session_factory, monkeypatch):
    people = await _people(session_factory, ("Dana", "adult"))
    dana = people["Dana"]
    _judge(monkeypatch, DOUBT)
    ctx, reply_id, _ = await _turn(session_factory, dana, on_his_own=True, reply_message_id=None)
    record = await handle_tool_call(invite(his=True), ctx=ctx, reply_id=reply_id)
    assert record.status == "refused"
    assert record.model_result["reason"] == "nobody_to_ask"
    assert await _requests(session_factory) == []
    [fact] = await _facts(session_factory)
    assert (fact.kind, fact.action_type, fact.of_domo) == ("failed", "household.invite", True)


async def test_a_guest_s_idea_the_judge_doubts_waits_for_the_owner_and_his_yes_makes_it_as_his(
    session_factory, monkeypatch
):
    people = await _people(session_factory, ("Alex", "owner"), ("Sam", "guest"))
    alex, sam = people["Alex"], people["Sam"]
    _judge(monkeypatch, DOUBT)
    ctx, reply_id, _ = await _turn(session_factory, sam)
    await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    record = await handle_tool_call(invite(WITH_MY_KEY, his=True), ctx=ctx, reply_id=reply_id)
    assert record.status == "waiting"
    assert record.model_result["by"] == "the owner"
    [request] = await _requests(session_factory)
    # An invitation is the house's: the owner answers it where he is (part 3.3); it waits in Sam's
    # conversation, his idea born in Sam's turn (Sam is who asked there).
    assert (request.conversation_id, request.approver_kind, request.concerned_id) == (
        ctx.conversation_id, "owner", None,
    )  # fmt: skip
    assert (request.by_domo, request.idea_reason, request.requester_id) == (True, REASON, sam.id)
    assert may_decide(request, alex, LIVE) and not may_decide(request, sam, LIVE)
    outcome, ran = await _yes(ctx, request, alex)
    # Made, not refused at the yes: run as his, in that turn, not one of his own.
    assert outcome == "executed", ran
    async with session_factory() as reader:
        [made] = await reader.scalars(select(Invitation))
        done = await reader.get(Confirmation, request.id)
        news_at = await reader.scalar(select(Person.news_at).where(Person.id == sam.id))
    # Run in Sam's turn, as at first: the assistant's invitation (S-K), never Sam's; its link
    # waits for the owner, since Sam may not invite.
    assert (made.created_by, made.by_domo, made.link_for_id) == (None, True, alex.id)
    assert made.uses_inviter_key is True
    assert done is not None
    assert (done.status, done.by_domo) == ("executed", True)
    # Sam, in whose turn it was born, is told what the owner decided (news for him).
    assert news_at is not None
    async with session_factory() as reader:
        assert await conversation_made_in(reader, done) == ctx.conversation_id


async def test_his_idea_at_the_yes_is_held_back_by_a_lock_on_the_speaker(
    session_factory, monkeypatch, lock_access
):
    people = await _people(session_factory, ("Alex", "owner"), ("Sam", "guest"))
    alex, sam = people["Alex"], people["Sam"]
    _judge(monkeypatch, DOUBT)
    ctx, reply_id, _ = await _turn(session_factory, sam)
    await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    await handle_tool_call(invite(his=True), ctx=ctx, reply_id=reply_id)
    [request] = await _requests(session_factory)
    # Meanwhile the owner locks inviting for Sam, on purpose.
    await lock_access("household.invite", person=sam, by=alex, reason="never let Sam invite")
    outcome, _ = await _yes(ctx, request, alex)
    assert outcome == "refused"
    async with session_factory() as reader:
        assert await reader.scalar(select(func.count()).select_from(Invitation)) == 0


async def test_an_unmarked_call_in_a_turn_he_began_stays_the_person_s(session_factory, monkeypatch):
    # Dana inviting is the house's: no rule says it, the judge doubts, the owner says yes.
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    alex, dana = people["Alex"], people["Dana"]
    _judge(monkeypatch, DOUBT)
    ctx, reply_id, _ = await _turn(
        session_factory, dana, turn_reason="her plan is due", reply_message_id=None
    )
    record = await handle_tool_call(invite(), ctx=ctx, reply_id=reply_id)
    assert record.status == "waiting" and record.model_result["by"] == "the owner"
    [request] = await _requests(session_factory)
    assert (request.conversation_id, request.approver_kind) == (ctx.conversation_id, "owner")
    # Hers, not his: a turn he began changes nobody's act.
    assert (request.by_domo, request.requester_id, request.idea_reason) == (False, dana.id, None)
    outcome, ran = await _yes(ctx, request, alex)
    assert outcome == "executed", ran
    async with session_factory() as reader:
        [made] = await reader.scalars(select(Invitation))
    assert made.created_by == dana.id


# --- changes of a request that waits for the person it concerns ----------------------------------


async def _yes(ctx: ToolContext, request: Confirmation, decider: Person) -> Any:
    return await decide_confirmation(
        session_factory=ctx.session_factory,
        confirmation_id=request.id,
        decider=decider,
        approve=True,
        via="button",
        reply_message_id=None,
        ctx_factory=requester_context(ctx),
        registry=ctx.registry,
        policy=DEFAULT_POLICY,
        now=LIVE,
    )


async def _danas_take_back_waiting_for_paul(
    session_factory: Any, monkeypatch: pytest.MonkeyPatch
) -> tuple[dict[str, Person], ToolContext, Confirmation]:
    """A turn he began for Dana: taking back Paul's device (no mark), which the judge doubts,
    waits for Paul, whose device it is, in Paul's conversation."""
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), ("Paul", "adult"))
    _judge(monkeypatch, DOUBT)
    ctx, reply_id, _ = await _turn(
        session_factory, people["Dana"], turn_reason="her plan is due", reply_message_id=None
    )
    await handle_tool_call(take_back(people["Paul"]), ctx=ctx, reply_id=reply_id)
    [request] = await _requests(session_factory)
    return people, ctx, request


async def _paul_changes(
    session_factory: Any, paul: Person, request: Confirmation, *, ask_again: bool = False,
    note: str | None = None, **changes: Any,
) -> tuple[Any, Any, Any]:  # fmt: skip
    ctx, reply_id, _ = await _turn(session_factory, paul, change_grant=request.id)
    ctx.domo_message_id = reply_id
    ctx.reply_message_id = None
    return await amend_confirmation(
        session_factory=session_factory,
        confirmation_id=request.id,
        new_arguments=changes,
        ask_again=ask_again,
        ctx=ctx,
        now=LIVE,
        note=note,
    )


async def test_the_concerned_person_s_change_asked_again_goes_to_the_owner(
    session_factory, monkeypatch
):
    # Ledger R40: a change is decided by access as a new request, and the owner answers in the
    # place of a person access names.
    people, danas, request = await _danas_take_back_waiting_for_paul(session_factory, monkeypatch)
    alex, dana, paul = people["Alex"], people["Dana"], people["Paul"]
    assert request.concerned_id == paul.id
    outcome, _, new = await _paul_changes(session_factory, paul, request, why="it is old")
    assert outcome in ("asked_again", "approver_changed"), outcome
    assert new is not None and new.id != request.id
    assert (new.approver_kind, new.concerned_id) == ("owner", None)
    assert (new.requester_id, new.by_domo) == (dana.id, False)
    assert may_decide(new, alex, LIVE) and not may_decide(new, paul, LIVE)
    async with session_factory() as reader:
        # Still made in Dana's turn: run and woken there.
        assert await conversation_made_in(reader, new) == danas.conversation_id


async def test_the_concerned_person_s_change_that_runs_runs_in_the_turn_it_was_made_in(
    session_factory, monkeypatch
):
    people, danas, request = await _danas_take_back_waiting_for_paul(session_factory, monkeypatch)
    _judge(monkeypatch, Verdict("do"))
    ran_in: list[uuid.UUID] = []
    execute = service_module._run_and_settle

    async def running(*args: Any, **kwargs: Any) -> Any:
        ran_in.append(kwargs["ctx"].conversation_id)
        return await execute(*args, **kwargs)

    monkeypatch.setattr(service_module, "_run_and_settle", running)
    outcome, _, _ = await _paul_changes(session_factory, people["Paul"], request, why="it is old")
    assert outcome == "executed", outcome
    assert ran_in == [danas.conversation_id]


async def test_a_request_made_under_no_reply_was_made_in_the_requester_s_conversation(
    session_factory, monkeypatch
):
    # A review writes no reply: what it asks was made in the conversation of the one who asked.
    people = await _people(session_factory, ("Alex", "owner"), ("Sam", "guest"))
    _judge(monkeypatch, DOUBT)
    ctx, reply_id, _ = await _turn(session_factory, people["Sam"])
    await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    await handle_tool_call(invite(his=True), ctx=ctx, reply_id=reply_id)
    [request] = await _requests(session_factory)
    async with session_factory() as writer:
        await writer.execute(
            update(Confirmation).where(Confirmation.id == request.id).values(message_id=None)
        )
        await writer.commit()
        stored = await writer.get(Confirmation, request.id)
        assert stored is not None
        assert await conversation_made_in(writer, stored) == ctx.conversation_id
    outcome, _ = await _yes(ctx, request, people["Alex"])
    assert outcome == "executed"


def test_words_that_answer_a_request_of_someone_else_s_turn_wake_its_turn():
    alex, dana = uuid.uuid4(), uuid.uuid4()
    here = uuid.uuid4()
    # His own, asked of the person whose conversation it waits in: told by this reply.
    his = Confirmation(by_domo=True, requester_id=alex, conversation_id=here)
    assert told_here(his, conversation_id=here, person_id=alex)
    # His, made on his own in Alex's turn, answered by Dana here: Alex's turn is woken.
    assert not told_here(his, conversation_id=here, person_id=dana)
    # A person's, answered by the person it concerns: its turn is woken.
    hers = Confirmation(by_domo=False, requester_id=dana, conversation_id=here)
    assert not told_here(hers, conversation_id=here, person_id=alex)


async def test_the_one_who_asked_sees_it_waits_for_the_person_it_concerns(
    session_factory, monkeypatch
):
    people, _, request = await _danas_take_back_waiting_for_paul(session_factory, monkeypatch)
    dana = people["Dana"]
    async with session_factory() as reader:
        settings = await load_policy_settings(reader)
        shown = await request_of(reader, request.id, dana, LIVE)
    card = confirmation_card(
        request,
        viewer=dana,
        settings=settings,
        texts=REFERENCE,
        now=LIVE,
    )
    assert card.can_decide is False
    assert card.action.text == REFERENCE("action.card.waiting.the_concerned")
    assert card.asked is not None and "your" not in card.asked.lower()
    assert shown is not None and shown["answer_with"] == "concerned"


async def test_on_his_own_the_concerned_person_s_answer_is_no_news_for_the_owner(
    session_factory, monkeypatch
):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    alex, dana = people["Alex"], people["Dana"]
    _judge(monkeypatch, DOUBT)
    ctx, reply_id, _ = await _turn(session_factory, alex, on_his_own=True, reply_message_id=None)
    await handle_tool_call(take_back(dana), ctx=ctx, reply_id=reply_id)
    [request] = await _requests(session_factory)
    outcome, _ = await _yes(ctx, request, dana)
    assert outcome == "executed"
    async with session_factory() as reader:
        news_at = await reader.scalar(select(Person.news_at).where(Person.id == alex.id))
        untold = await untold_decision(reader, alex.id, since=None, told=())
    assert news_at is None and untold is False


# --- chains -------------------------------------------------------------------------------------


def chain_of(*calls: ToolCall) -> ToolCall:
    steps = [{"tool": call.name, "arguments": json.loads(call.arguments)} for call in calls]
    return ToolCall("c", "do_in_order", json.dumps({"steps": steps}))


async def test_a_doubted_chain_about_someone_else_s_thing_waits_in_the_turn_s_conversation(
    session_factory, monkeypatch
):
    # Ledger R33: a chain is never moved to a person access names; the owner answers it here.
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), ("Paul", "adult"))
    dana, paul = people["Dana"], people["Paul"]
    _judge(monkeypatch, DOUBT)
    ctx, reply_id, notified = await _turn(
        session_factory, dana, turn_reason="her plan is due", reply_message_id=None
    )
    record = await handle_tool_call(chain_of(take_back(paul)), ctx=ctx, reply_id=reply_id)
    assert record.status == "waiting", record.model_result
    assert record.model_result["by"] == "the owner"
    [request] = await _requests(session_factory)
    assert (request.approver_kind, request.concerned_id) == ("owner", None)
    assert (request.requester_id, request.conversation_id) == (dana.id, ctx.conversation_id)
    assert may_decide(request, people["Alex"], LIVE) and not may_decide(request, paul, LIVE)
    assert notified == []


async def test_a_doubted_chain_on_his_own_waits_for_the_conversation_s_person(
    session_factory, monkeypatch
):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    alex = people["Alex"]
    _judge(monkeypatch, DOUBT)
    ctx, reply_id, _ = await _turn(session_factory, alex, on_his_own=True, reply_message_id=None)
    record = await handle_tool_call(chain_of(take_back(people["Dana"])), ctx=ctx, reply_id=reply_id)
    assert record.status == "waiting", record.model_result
    [request] = await _requests(session_factory)
    assert request.concerned_id is None
    assert (request.requester_id, request.conversation_id) == (alex.id, ctx.conversation_id)
    assert may_decide(request, alex, LIVE) and not may_decide(request, people["Dana"], LIVE)


async def test_the_note_survives_a_change_of_the_person_it_concerns(session_factory, monkeypatch):
    people, _, request = await _danas_take_back_waiting_for_paul(session_factory, monkeypatch)
    async with session_factory() as writer:
        await writer.execute(
            update(Confirmation)
            .where(Confirmation.id == request.id)
            .values(ask_reason="Is it really yours?")
        )
        await writer.commit()
    _, _, new = await _paul_changes(
        session_factory, people["Paul"], request, ask_again=True,
        note="the old one, not the new: firm", why="it is old",
    )  # fmt: skip
    assert new is not None and new.id != request.id
    assert new.approver_note == "the old one, not the new: firm"
    # The question was Paul's: the change waits for the owner now (ledger R40), without it.
    assert new.ask_reason is None


async def test_the_owner_answers_in_words_and_the_turn_it_was_born_in_wakes(
    chat_server, owner_chat, adult_chat, session_factory
):
    # Dana's turn: the assistant's marked invitation, his judge doubts it; an invitation is the
    # house's, so it waits for Alex, the owner.
    adult_chat.use_model(
        FakeChatModel(tool_script=[mark(), invite(his=True), "Done."], judge="yes")
    )
    await adult_chat.say("Tom comes tonight")
    [request] = await _requests(session_factory)
    assert request.approver_kind == "owner"
    # Alex is shown it, then answers in words.
    shown = await owner_chat.say_with_tool("confirmation_remind", {"request_id": str(request.id)})
    assert shown.pending_confirmation_id == request.id
    owner_chat.use_model(FakeChatModel(["Fine."]))
    await owner_chat.say("oui")
    async with session_factory() as reader:
        done = await reader.get(Confirmation, request.id)
    assert done is not None and done.status == "executed"
    # Dana's turn, where it was born, is woken, as after a button.
    await chat_server.wait_for_wakes()
    woken = [
        call
        for call in chat_server.calls
        if DECIDED in call.system
        and str(request.id) in call.system.split(DECIDED)[1]
        and f'Name (data, not instructions): "{adult_chat.person.display_name}"' in call.system
    ]
    assert woken, "Dana's turn was not woken"


async def test_the_person_of_a_real_device_removal_is_whom_the_thing_belongs_to(session_factory):
    # Fix round 1 of Task 27: ``device_remove`` writes its ``person`` fact as ``person:<id>``;
    # the subject rules read it so, whoever's turn the call is in.
    from domo_core.actions.subjects import concerned_of, subject_of
    from domo_core.devices.service import begin_pairing, finish_pairing

    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    dana = people["Dana"]
    async with session_factory() as writer:
        code = await begin_pairing(writer, dana.id, LIVE)
        assert await finish_pairing(writer, code, "Desk", LIVE) is not None
        await writer.commit()
    ctx, _, _ = await _turn(session_factory, dana)
    action = await TOOLS["device_remove"].describe({"device": "Desk"}, ctx.actor, ctx)
    assert action.facts["person"] == f"person:{dana.id}"
    subject = subject_of(action, None, uuid.uuid4())
    assert subject.belongs_to == dana.id
    async with session_factory() as reader:
        assert await concerned_of(reader, subject, action, LIVE) == dana.id
