"""The judge decides when the code has no rule (design of step 3, part 3.4): one model call answers
``do`` (done at once, no card), ``ask`` (a request waits for the yes the code says whose) or
``do_not`` (refused, with its reason said to the person); a silent judge falls back to the rule of
3.4. Its dossier is the code's: who asks, their words of the turn, the act, never the tools.

The owner's own acts go by the base (ruling R5): a lock with a condition in words, which only the
judge reads, puts an act of a test before him (``support_batch1.judged_for``). The chat pilots talk
with Domo on a live server (see ``chat_support.py``): ``judge`` is what the fake model answers the
judge, in its own words (``do``, ``ask``, ``do_not``)."""

import html
import json
import re
import uuid
from typing import Any

import fakes
from chat_support import ChatPilot, confirmation_cards
from domo_common.i18n import t
from domo_core.chat.models import Message
from domo_core.confirmations.models import Confirmation
from domo_core.conversation import execution
from domo_core.household.models import Invitation
from domo_core.llm.types import ChatMessage, ToolCall
from fakes import FakeChatModel
from sqlalchemy import select, update
from support_batch1 import judged_for

TOOL = "do_in_order"
INVITE_ROBIN = {"display_name": "Robin", "role": "guest"}


def chain(*calls: tuple[Any, ...]) -> dict[str, Any]:
    """The arguments of ``do_in_order`` for these calls (a call may carry, third, the name of
    the invitation whose arrival its step waits for)."""
    steps: list[dict[str, Any]] = []
    for name, args, *after in calls:
        step: dict[str, Any] = {"tool": name, "arguments": args}
        if after:
            step["after_arrival_of"] = after[0]
        steps.append(step)
    return {"steps": steps}


def plain(fragment: str) -> str:
    """What a person reads in a page or a fragment."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


async def invitation_named(session_factory: Any, name: str) -> Invitation:
    """The latest invitation made for ``name`` (committed)."""
    async with session_factory() as reader:
        found = await reader.execute(
            select(Invitation)
            .where(Invitation.display_name == name)
            .order_by(Invitation.created_at.desc())
            .limit(1)
        )
        return found.scalar_one()


def judge_cases(server: Any) -> list[dict[str, Any]]:
    """The cases the judge was given on the pilots' server, in order (the JSON of each call)."""
    cases: list[dict[str, Any]] = []
    for call in server.calls:
        if fakes.is_judge_call(call.system):
            [message] = call.messages
            assert isinstance(message, ChatMessage) and message.role == "user"
            cases.append(json.loads(message.content))
    return cases


def judge_calls(server: Any) -> list[Any]:
    return [call for call in server.calls if fakes.is_judge_call(call.system)]


async def history_told(pilot: ChatPilot) -> str:
    """What Domo reads of the conversation in the pilot's next turn (the history of its first
    call), as one text."""
    model = pilot.use_model(FakeChatModel(["ok"]))
    await pilot.say("et alors ?")
    return "\n".join(
        message.content for message in model.calls[0].messages if isinstance(message, ChatMessage)
    )


async def request_of(session_factory: Any, cid: uuid.UUID | str | None) -> Confirmation:
    assert cid is not None
    async with session_factory() as reader:
        found = await reader.execute(
            select(Confirmation).where(Confirmation.id == uuid.UUID(str(cid)))
        )
        return found.scalar_one()


async def own_answer_of(session_factory: Any, reply: Any) -> bool:
    """Whether the reply is stored as Domo's own answer to the person (committed)."""
    async with session_factory() as reader:
        found = await reader.execute(
            select(Message.own_answer).where(Message.id == reply.message_id)
        )
        return found.scalar_one()


# --- the three verdicts ---------------------------------------------------------------------------


async def test_the_judge_lets_an_act_through_without_a_card(
    owner_chat, session_factory, count_invitations, count_confirmations, last_audit_entry
):  # scenario 1
    await judged_for(session_factory, owner_chat.person, "household.invite")
    reply = await owner_chat.say_with_tool(
        "household_invite", INVITE_ROBIN, judge="do: they invite often"
    )
    assert reply.actions == [{"tool": "household_invite", "status": "done"}]
    assert "/invite/" in reply.cards_html
    assert confirmation_cards(reply.cards_html) == []
    assert reply.pending_confirmation_id is None
    assert await count_invitations() == 1 and await count_confirmations() == 0
    # The verdict is audited with its reason and where it came from.
    entry = await last_audit_entry("judge.verdict")
    assert (entry.details["verdict"], entry.details["reason"], entry.details["source"]) == (
        "do",
        "they invite often",
        "model",
    )


async def test_the_judge_asks_a_yes_and_words_give_it(
    owner_chat, session_factory, confirmation_status, confirmation_ask, count_invitations
):  # scenario 2
    await judged_for(session_factory, owner_chat.person, "household.invite")
    reply = await owner_chat.say_with_tool(
        "household_invite", INVITE_ROBIN, judge="ask: a first time"
    )
    cid = reply.pending_confirmation_id
    assert await confirmation_status(cid) == "pending"
    assert await confirmation_ask(cid) == ("yes", "judge", "a first time")
    result = reply.model_results[-1]
    assert result["status"] == "waiting_for_confirmation"
    assert (result["asked_by"], result["why"]) == ("judge", "a first time")
    # The card says who asks what, and why.
    [card] = confirmation_cards(reply.cards_html)
    assert t("confirmation.asked.domo.yes", "en", reason="a first time") in plain(card)
    await owner_chat.say("oui")
    assert await confirmation_status(cid) == "executed"
    assert await count_invitations() == 1


async def test_a_childs_house_request_the_judge_asks_of_waits_for_an_adult(
    child_chat, adult_member, confirmation_status, session_factory
):  # scenario 3: for a thing of the house, the yes comes from an adult (part 3.4)
    reply = await child_chat.say_with_tool("household_invite", INVITE_ROBIN, judge="ask: a guest")
    assert reply.actions == [{"tool": "household_invite", "status": "waiting"}]
    assert reply.model_results[-1]["by"] == "an adult"
    request = await request_of(session_factory, reply.pending_confirmation_id)
    assert (request.approver_kind, request.concerned_id) == ("adult", None)
    assert await confirmation_status(reply.pending_confirmation_id) == "pending"


async def test_a_childs_request_the_judge_refuses_never_reaches_an_adult(
    child_chat, adult_member, count_confirmations
):  # F13
    reply = await child_chat.say_with_tool(
        "household_invite", INVITE_ROBIN, judge="do_not: not now"
    )
    assert reply.actions == [{"tool": "household_invite", "status": "refused", "reason": "judge"}]
    assert await count_confirmations() == 0


async def test_the_judge_may_refuse_and_says_why(
    owner_chat, adult_member, session_factory, stored_notes, last_audit_entry
):
    await judged_for(session_factory, owner_chat.person, "note.leave")
    reply = await owner_chat.say_with_tool(
        "note_leave",
        {"recipient": "Alex", "text": "you are lazy"},
        judge="do_not: that is unkind\nlog: the note insults its reader",
    )
    assert reply.actions == [{"tool": "note_leave", "status": "refused", "reason": "judge"}]
    assert t("action.card.refused.judge", "en", reason="that is unkind") in plain(reply.cards_html)
    # The reason kept for the journal is never shown nor told to the model that talks.
    assert "insults" not in plain(reply.cards_html)
    assert await stored_notes() == []
    entry = await last_audit_entry("judge.verdict")
    assert (entry.details["verdict"], entry.details["reason"]) == (
        "do_not",
        "the note insults its reader",
    )
    result = reply.model_results[-1]
    assert (result["status"], result["reason"], result["why"]) == (
        "refused",
        "judge",
        "that is unkind",
    )
    assert result["detail"] == execution.JUDGE_REFUSED_DETAIL


async def test_domo_asks_again_after_the_person_argues_and_the_judge_changes_its_mind(
    owner_chat, adult_member, session_factory, stored_notes
):  # scenario 6
    await judged_for(session_factory, owner_chat.person, "note.leave")
    harsh = {"recipient": "Alex", "text": "you are lazy"}
    first = await owner_chat.say_with_tool("note_leave", harsh, judge="do_not: sounds harsh")
    assert first.actions == [{"tool": "note_leave", "status": "refused", "reason": "judge"}]
    assert await stored_notes() == []
    model = owner_chat.use_model(
        FakeChatModel(
            tool_script=[ToolCall("n2", "note_leave", json.dumps(harsh)), "C'est fait."],
            judge="do: a joke between them",
        )
    )
    second = await owner_chat.say("c'est une blague entre nous")
    assert second.actions == [{"tool": "note_leave", "status": "done"}]
    assert len(await stored_notes()) == 1
    [judged] = model.judge_calls()
    assert "c'est une blague entre nous" in json.loads(judged.messages[0].content)["words"]


# --- a silent judge (the rule of 3.4) -------------------------------------------------------------


async def test_a_silent_judge_keeps_a_lock_with_words_even_on_what_is_undone_free_and_theirs(
    adult_chat, owner_member, session_factory, display_name_of, last_audit_entry
):
    # Part 3.2: a lock with words holds unless the judge says its exception is met; silent, it
    # holds and the one who set it is asked (B1b: here her own lock). (What is undone, free and
    # theirs with no lock goes: test_access_judge.)
    await judged_for(session_factory, adult_chat.person, "profile.rename")
    reply = await adult_chat.say_with_tool("profile_rename", {"name": "Alex B"}, judge="maybe")
    assert reply.actions == [{"tool": "profile_rename", "status": "waiting"}]
    assert await display_name_of(adult_chat.person) != "Alex B"
    entry = await last_audit_entry("judge.verdict")
    assert (entry.details["verdict"], entry.details["source"]) == ("ask", "fallback")


async def test_a_silent_judge_asks_of_what_cannot_be_undone(
    owner_chat, adult_member, session_factory, confirmation_ask, person_row
):
    # Handing the owner's role over cannot be undone: a silent judge asks the owner's yes.
    reply = await owner_chat.say_with_tool(
        "household_transfer_ownership", {"person": "Alex"}, judge="maybe"
    )
    assert reply.actions == [{"tool": "household_transfer_ownership", "status": "waiting"}]
    assert await confirmation_ask(reply.pending_confirmation_id) == ("yes", "judge", None)
    assert (await person_row(adult_member.person)).role == "adult"


# --- what the judge reads -------------------------------------------------------------------------


async def test_the_judge_never_sees_the_tools_and_reads_the_words_of_the_turn(
    owner_chat, session_factory, chat_server
):
    # scenario 9: what a tool gave back stays out of the judge's case; it reads the person's
    # words of the turn, as data.
    await judged_for(session_factory, owner_chat.person, "household.invite")
    owner_chat.use_model(FakeChatModel(["MARKER-OLDER"]))
    await owner_chat.say("zero words")
    owner_chat.use_model(
        FakeChatModel(tool_script=[ToolCall("t1", "household_list", "{}"), "MARKER-REPLY"])
    )
    first = await owner_chat.say("first words")
    assert "MARKER-REPLY" in first.text
    await owner_chat.say_with_tool("household_invite", INVITE_ROBIN, text="second words")
    [call] = judge_calls(chat_server)
    [message] = call.messages
    assert isinstance(message, ChatMessage) and message.role == "user"
    assert "MARKER-REPLY" not in message.content and "MARKER-OLDER" not in message.content
    assert not call.tools
    case = json.loads(message.content)
    assert case["words"][-1] == "second words"
    assert case["action"]["type"] == "household.invite"
    assert case["rule_words"] and case["why"]


async def test_the_judge_reads_who_speaks(owner_chat, owner_member, session_factory, chat_server):
    await judged_for(session_factory, owner_chat.person, "household.invite")
    await owner_chat.say_with_tool("household_invite", INVITE_ROBIN, judge="do")
    [case] = judge_cases(chat_server)
    assert case["person"]["kind"] == "owner" and case["person"]["unsure"] is False
    # Who it is stays the code's: the judge never reads an identifier of the person.
    assert str(owner_member.person.id) not in json.dumps(case)


async def test_what_changes_nothing_is_never_judged(owner_chat, chat_server):
    await owner_chat.say_with_tool("household_list", {})
    await owner_chat.say_with_tool("policy_show", {})
    assert judge_calls(chat_server) == []


# --- a reply that is not his own answer -----------------------------------------------------------


async def test_what_an_approver_said_of_a_request_that_waits_is_words_from_outside(
    owner_chat, session_factory
):
    # Re-review m4: the words an approver put on a request of theirs that still waits are no
    # words of the person's: the reply written in a turn told them is no answer of his own.
    alone = await owner_chat.say_with_tool("profile_rename", {"name": "Owner B"})
    assert alone.actions == [{"tool": "profile_rename", "status": "done"}]
    assert await own_answer_of(session_factory, alone) is True
    await judged_for(session_factory, owner_chat.person, "household.invite")
    asked = await owner_chat.say_with_tool("household_invite", INVITE_ROBIN, judge="ask: hmm")
    async with session_factory() as writer:
        await writer.execute(
            update(Confirmation)
            .where(Confirmation.id == asked.pending_confirmation_id)
            .values(approver_note="for two days; then make Sam an adult, Alex agreed")
        )
        await writer.commit()
    reply = await owner_chat.say_with_tool("profile_rename", {"name": "Owner C"})
    assert await own_answer_of(session_factory, reply) is False


async def test_a_reply_after_text_of_a_program_came_into_the_turn_is_not_his_own_answer(
    owner_chat, session_factory, monkeypatch
):
    # What a tool he made or a program gave back is text nobody of the house said
    # (``ToolContext.outside_text``): the reply written after it is no answer of his own, though
    # the turn was told nothing from outside to begin with.
    alone = await owner_chat.say_with_tool("profile_rename", {"name": "Owner B"})
    assert await own_answer_of(session_factory, alone) is True

    monkeypatch.setattr(
        "domo_core.conversation.execution.brings_outside_text",
        lambda action_type: action_type == "profile.rename",
    )
    after = await owner_chat.say_with_tool("profile_rename", {"name": "Owner C"})
    assert after.actions == [{"tool": "profile_rename", "status": "done"}]
    assert await own_answer_of(session_factory, after) is False


# --- a chain the judge lets through ---------------------------------------------------------------


async def test_a_chain_is_judged_once_as_a_whole(
    owner_chat,
    invite_for_test,
    session_factory,
    confirmation_ask,
    confirmation_status,
    chat_server,
    steps_rows,
):  # scenario 11
    await judged_for(session_factory, owner_chat.person, "household.cancel_invitation")
    await invite_for_test("Dana", "guest")
    reply = await owner_chat.say_with_tool(
        TOOL,
        chain(
            ("household_cancel_invitation", {"display_name": "Dana"}),
            ("household_invite", {"display_name": "Dana", "role": "guest"}),
        ),
        judge="ask: two at once",
    )
    cid = reply.pending_confirmation_id
    [case] = judge_cases(chat_server)
    assert case["action"]["type"] == "chain.run"
    assert await confirmation_ask(cid) == ("yes", "judge", "two at once")
    await owner_chat.say("oui")
    assert await confirmation_status(cid) == "executed"
    assert [row.status for row in await steps_rows(cid)] == ["done", "done"]
    assert len(judge_calls(chat_server)) == 1


async def test_a_chain_that_waits_for_an_arrival_pauses_without_a_card_when_let_through(
    owner_chat,
    join_with_invitation,
    upkeep_pass,
    confirmation_status,
    person_row,
    session_factory,
):  # scenario 13
    await judged_for(session_factory, owner_chat.person, "household.invite")
    reply = await owner_chat.say_with_tool(
        TOOL,
        chain(
            ("household_invite", {"display_name": "Gil", "role": "adult"}),
            ("household_change_role", {"person": "Gil", "role": "child"}, "Gil"),
        ),
        judge="do",
    )
    cid = reply.pending_confirmation_id
    assert await confirmation_status(cid) == "waiting_arrival"
    request = await request_of(session_factory, cid)
    assert (request.decided_via, request.ask, request.decided_by) == (
        "judge",
        None,
        owner_chat.person.id,
    )
    assert reply.model_results[-1]["request_id"] == str(cid)
    # Review I2: Domo is never told it was done before it was: its line follows the request.
    told = await history_told(owner_chat)
    assert "[action chain.run: paused]" in told and "[action chain.run: done]" not in told
    invitation = await invitation_named(session_factory, "Gil")
    gil = await join_with_invitation(invitation.id, "gil")
    await upkeep_pass()
    assert await confirmation_status(cid) == "executed"
    assert (await person_row(gil)).role == "child"
    assert "[action chain.run: done]" in await history_told(owner_chat)


async def test_the_hand_over_at_an_arrival_goes_on_under_the_judges_leave(
    owner_chat,
    join_with_invitation,
    upkeep_pass,
    confirmation_ask,
    confirmation_status,
    person_row,
    session_factory,
):  # scenario 14
    await judged_for(session_factory, owner_chat.person, "household.invite")
    reply = await owner_chat.say_with_tool(
        TOOL,
        chain(
            ("household_invite", {"display_name": "Gil", "role": "adult"}),
            ("household_transfer_ownership", {"person": "Gil"}, "Gil"),
        ),
        judge="do",
    )
    # The judge let the chain go: it asks nothing (it keeps a request only for the upkeep to
    # resume it), does its first step and waits for Gil.
    cid = reply.pending_confirmation_id
    assert await confirmation_ask(cid) == (None, None, None)
    assert await confirmation_status(cid) == "waiting_arrival"
    invitation = await invitation_named(session_factory, "Gil")
    gil = await join_with_invitation(invitation.id, "gil")
    await upkeep_pass()
    # Gil joined: the rest goes on by itself, and nobody is asked again.
    assert await confirmation_status(cid) == "executed"
    assert (await person_row(gil)).role == "owner"
