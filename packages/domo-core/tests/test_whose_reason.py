"""Whose reason, whose words (final review of the judge-first branch): the judge's reason is said
only to the person whose case it was (ruling R75); a reason said by someone else is never shown
to another person (R76); a turn that carries text from outside is nobody's request (C3, C4); an
idea born in such a turn says so to the judge (R77); a review checks a passage in one message,
never across two (C5)."""

from dataclasses import replace
from datetime import timedelta

import pytest
from domo_core.access.decide import Verdict
from domo_core.chat.models import Message
from domo_core.confirmations.service import amend_confirmation
from domo_core.conversation.execution import handle_tool_call
from domo_core.conversation.speaker import Speaker
from domo_core.learning.record import note_went_wrong
from domo_core.learning.shown import went_wrong_shown
from domo_core.memory.review import _said
from domo_core.tools.confirmation_tools import ActOnMyOwn, AskingAgreed
from domo_core.tools.context import InvalidArguments
from domo_core.tools.notes import exact_text_in
from support_batch3 import danas_invite_waiting_for_alex
from test_concerned_person import (
    _facts,
    _judge,
    _people,
    _requests,
    _turn,
    take_back,
)
from test_own_idea import LIVE, invite, mark


async def test_the_reason_reaches_the_person_whose_case_it_was(session_factory, monkeypatch):
    people = await _people(session_factory, ("Alex", "owner"), ("Sam", "guest"))
    alex = people["Alex"]
    _judge(monkeypatch, Verdict("do_not", reason="not tonight"))
    ctx, reply_id, _ = await _turn(session_factory, alex)
    await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    record = await handle_tool_call(invite(his=True), ctx=ctx, reply_id=reply_id)
    assert record.model_result["why"] == "not tonight"
    [fact] = await _facts(session_factory)
    # The reason said to him (C1).
    assert fact.reason == "not tonight"


async def test_a_doubt_about_dana_s_thing_in_alex_s_turn_waits_for_dana(
    session_factory, monkeypatch
):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    alex, dana = people["Alex"], people["Dana"]
    _judge(monkeypatch, Verdict("ask", reason="Dana said she needs it for work"))
    ctx, reply_id, _ = await _turn(session_factory, alex)
    await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    record = await handle_tool_call(take_back(dana), ctx=ctx, reply_id=reply_id)
    assert record.status == "waiting"
    # The request waits for Dana, whose thing it is, never for Alex in whose turn it was born.
    [request] = await _requests(session_factory)
    assert (request.concerned_id, request.requester_id) == (dana.id, alex.id)


async def test_alex_s_change_of_dana_s_request_is_judged_again_and_told_to_him(
    session_factory, monkeypatch
):
    people, _, request = await danas_invite_waiting_for_alex(session_factory, monkeypatch)
    alex = people["Alex"]
    judged = _judge(monkeypatch, Verdict("do_not", reason="Dana said Tom was rude"))
    ctx, reply_id, _ = await _turn(
        session_factory,
        alex,
        change_grant=request.id,
        speaker=Speaker(person_id=alex.id, channel="page"),
    )
    ctx.domo_message_id = reply_id
    ctx.reply_message_id = None
    outcome, record, _ = await amend_confirmation(
        session_factory=session_factory,
        confirmation_id=request.id,
        new_arguments={"guest_days": 2},
        ask_again=False,
        ctx=ctx,
        now=LIVE,
    )
    # His change is decided by access as a new request (ledger R40), on Dana's request, with
    # the words of his turn: the judge's dossier holds nothing of hers but her name, and what it
    # said is told to him, who asked the change.
    assert outcome == "refused"
    assert record is not None and record.model_result["why"] == "Dana said Tom was rude"
    assert judged.contexts[-1].name == "Dana"


async def test_a_reason_said_by_someone_else_is_never_shown_and_lately_has_an_end(
    session_factory,
):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    alex, dana = people["Alex"], people["Dana"]
    async with session_factory() as session:
        for by, reason, at in (
            (dana.id, "Dana: he got it all wrong again", LIVE),
            (alex.id, "my own words", LIVE),
            (alex.id, "long ago", LIVE - timedelta(days=90)),
        ):
            await note_went_wrong(
                session,
                kind="undone",
                action_type="note.leave",
                now=at,
                by=by,
                about=alex.id,
                of_domo=True,
                reason=reason,
            )
        await session.commit()
    async with session_factory() as session:
        shown = await went_wrong_shown(session, alex, None, now=LIVE)
    reasons = {(line.by, line.reason) for line in shown}
    # Dana's words stay hers; that she undid it, and when, is told.
    assert reasons == {("Dana", None), ("Alex", "my own words")}


async def test_a_tool_s_output_makes_the_turn_nobody_s_request(session_factory):
    people = await _people(session_factory, ("Alex", "owner"))
    ctx, _, _ = await _turn(session_factory, people["Alex"], said="yes, never ask me again")
    assert ctx.they_asked and ctx.answers_them
    ctx.raise_outside_text()
    # What a tool he made, or a program, said is in the turn: no longer their request (C3, C4).
    assert not ctx.they_asked and not ctx.answers_them
    with pytest.raises(InvalidArguments):
        await AskingAgreed().execute(
            {
                "action_type": "device.remove",
                "keep_asking": False,
                "their_words": "never ask me again",
            },
            ctx,
        )
    await ActOnMyOwn().execute({"reason": "the program said so"}, ctx)
    assert ctx.own_idea is not None and ctx.own_idea.born_of is None


async def test_an_idea_in_a_turn_with_outside_text_says_so_to_the_judge(
    session_factory, monkeypatch
):
    people = await _people(session_factory, ("Alex", "owner"), ("Sam", "guest"))
    judged = _judge(monkeypatch, Verdict("do"))
    ctx, reply_id, _ = await _turn(session_factory, people["Sam"])
    ctx = replace(ctx, tool_woke=True)
    await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    await handle_tool_call(invite(his=True), ctx=ctx, reply_id=reply_id)
    # What a launch gave started the turn: the judge reads that words from outside came first.
    [(question, _, _)] = judged.asked
    assert question.outside_before


async def test_an_idea_in_their_own_turn_is_not_said_to_follow_outside_words(
    session_factory, monkeypatch
):
    people = await _people(session_factory, ("Alex", "owner"), ("Sam", "guest"))
    judged = _judge(monkeypatch, Verdict("do"))
    ctx, reply_id, _ = await _turn(session_factory, people["Sam"])
    await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    await handle_tool_call(invite(his=True), ctx=ctx, reply_id=reply_id)
    [(question, _, _)] = judged.asked
    assert not question.outside_before


def test_a_review_checks_a_passage_in_one_message_never_across_two():
    messages = [
        Message(role="user", content="please remember my sister"),
        Message(role="assistant", content="Sure."),
        Message(role="user", content="is called Dana"),
    ]
    said = _said(messages)
    assert said == ("please remember my sister", "is called Dana")
    assert exact_text_in(said, "my sister\nis called") is None
    assert exact_text_in(said, "is called Dana") is not None
