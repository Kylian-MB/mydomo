"""What Domo told a person before an action (spec 6.8): when the judge asks a yes for what cannot
be undone (design of step 3, part 3.4: "ça ne se défait pas" is said in its question) and they
answer, yes or no, the code keeps it as a memory of their own, ``told_by_domo``; and the judge
reads that they know (``access.question.told_irreversible``), for them alone."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from chat_support import status_of
from domo_common.i18n import t
from domo_core.access.actor import Actor
from domo_core.access.decide import Verdict
from domo_core.access.judge import AccessJudge
from domo_core.access.level0 import Who
from domo_core.access.question import told_irreversible
from domo_core.actions.described import DescribedAction
from domo_core.confirmations.chain import just_decided
from domo_core.confirmations.models import Confirmation
from domo_core.confirmations.routes import _asked as asked_on_the_card  # pyright: ignore[reportPrivateUsage]
from domo_core.confirmations.store import CANNOT_BE_UNDONE_REASON
from domo_core.conversation import access_step
from domo_core.conversation.execution import handle_tool_call
from domo_core.llm.types import JsonObject, ToolCall, ToolDefinition
from domo_core.memory.models import Memory
from domo_core.memory.told import agreed_asking, told
from domo_core.texts.view import REFERENCE
from domo_core.tools.context import ToolContext, ToolOutcome
from fakes import FakeChatModel
from sqlalchemy import select
from test_concerned_person import (  # pyright: ignore[reportPrivateUsage]
    _judge,
    _people,
    _requests,
    _turn,
    _yes,
    take_back,
)
from test_own_idea import LIVE
from test_spending import add_key

DO = Verdict("do")

WARNING = "ask: you cannot take it back"
WARNED = "you cannot take it back"


async def told_memories(session_factory, person_id: uuid.UUID) -> list[Memory]:
    """The memories of what Domo told this person (committed)."""
    async with session_factory() as reader:
        found = await reader.scalars(
            select(Memory).where(Memory.said_by_id == person_id, Memory.origin == "told_by_domo")
        )
        return list(found.all())


async def warned_of(session_factory, cid: uuid.UUID | str | None) -> bool:
    assert cid is not None
    async with session_factory() as reader:
        found = await reader.execute(
            select(Confirmation.warned).where(Confirmation.id == uuid.UUID(str(cid)))
        )
        return found.scalar_one()


async def _a_key_to_remove(owner_chat, warning: str = WARNING) -> Any:
    """The owner asks to remove a key of his, which cannot be given back: the judge asks his
    yes (an act of his he was never told cannot be undone goes to the judge, ledger R5)."""
    other = await add_key(owner_chat.server.session_factory, owner_chat.person.id)
    return await owner_chat.say_with_tool("key_remove", {"key": other.id}, judge=warning)


# --- what the code keeps when the person answers a warning ---------------------------------------


@pytest.mark.parametrize("answer", ["oui", "non merci", "button_refuse"])
async def test_answering_a_warned_request_is_remembered(
    owner_chat, chat_server, gk_mock, confirmation_ask, confirmation_status, answer
):
    reply = await _a_key_to_remove(owner_chat)
    cid = reply.pending_confirmation_id
    # To the code a warning is a yes asked, with the judge's reason.
    assert await confirmation_ask(cid) == ("yes", "judge", WARNED)
    assert await warned_of(chat_server.session_factory, cid)
    assert await told_memories(chat_server.session_factory, owner_chat.person.id) == []

    if answer == "button_refuse":
        assert status_of(await owner_chat.post(f"/confirmations/{cid}/refuse")) == "refused"
    else:
        await owner_chat.say(answer)
    assert await confirmation_status(cid) == ("executed" if answer == "oui" else "refused")

    [memory] = await told_memories(chat_server.session_factory, owner_chat.person.id)
    assert (memory.content, memory.action_type, memory.subject) == (
        WARNED,
        "key.remove",
        "key.remove",
    )
    assert (memory.kind, memory.kept_private, memory.core) == ("fact", True, False)
    assert memory.told_answer == ("yes" if answer == "oui" else "no")


async def test_an_expired_warned_request_is_not_remembered(owner_chat, chat_server, gk_mock, clock):
    reply = await _a_key_to_remove(owner_chat)
    clock.advance(timedelta(hours=168, seconds=1))
    response = await owner_chat.post(f"/confirmations/{reply.pending_confirmation_id}/approve")
    assert status_of(response) == "expired"
    assert await told_memories(chat_server.session_factory, owner_chat.person.id) == []


async def test_a_warned_request_answered_by_a_change_in_words_is_remembered(
    owner_chat, chat_server, gk_mock, confirmation_status
):
    # Task 7's missing test: the one who asked answers with a change; they were told.
    reply = await _a_key_to_remove(owner_chat)
    rid = str(reply.pending_confirmation_id)
    another = await add_key(chat_server.session_factory, owner_chat.person.id)
    change = ToolCall(
        "c1",
        "confirmation_amend",
        json.dumps({"request_id": rid, "arguments": {"key": another.id}, "ask_again": False}),
    )
    owner_chat.use_model(FakeChatModel(tool_script=["change", change, "Done."], judge="do"))
    await owner_chat.say("ok, but the other key instead")
    assert await confirmation_status(rid) in ("executed", "replaced")
    [memory] = await told_memories(chat_server.session_factory, owner_chat.person.id)
    # A change is their yes, with a change: never a no to the warning.
    assert (memory.content, memory.action_type, memory.told_answer) == (WARNED, "key.remove", "yes")


async def test_a_warning_given_for_a_chain_is_remembered_under_its_step_s_type(
    owner_chat, chat_server, gk_mock
):
    # Final review M9 closed: kept under the type of the chain's step, never the chain's own.
    other = await add_key(chat_server.session_factory, owner_chat.person.id)
    chain = {"steps": [{"tool": "key_remove", "arguments": {"key": other.id}}]}
    reply = await owner_chat.say_with_tool("do_in_order", chain, judge=WARNING)
    cid = reply.pending_confirmation_id
    assert await warned_of(chat_server.session_factory, cid)
    await owner_chat.say("oui")
    [memory] = await told_memories(chat_server.session_factory, owner_chat.person.id)
    assert (memory.content, memory.action_type, memory.told_answer) == (WARNED, "key.remove", "yes")


async def test_a_second_warning_refreshes_the_memory(session, add_person):
    alex = await add_person("Alex", "adult")
    first = datetime(2030, 1, 1, tzinfo=UTC)
    await told(
        session,
        person_id=alex.id,
        action_type="household.remove",
        reason="no way back",
        answer="yes",
        now=first,
    )
    later = first + timedelta(days=30)
    await told(
        session,
        person_id=alex.id,
        action_type="household.remove",
        reason="gone for good",
        answer="yes",
        now=later,
    )
    # Another type of action is another memory.
    await told(
        session,
        person_id=alex.id,
        action_type="profile.rename",
        reason="x",
        answer="yes",
        now=later,
    )
    found = (
        await session.scalars(select(Memory).where(Memory.action_type == "household.remove"))
    ).all()
    [memory] = found
    assert (memory.content, memory.changed_at, memory.created_at) == ("gone for good", later, first)


async def test_a_reason_the_memories_refuse_is_not_kept_and_raises_nothing(session, add_person):
    alex = await add_person("Alex", "adult")
    await told(
        session,
        person_id=alex.id,
        action_type="household.remove",
        reason="sk-ant-0123456789abcdefghijkl",
        answer="yes",
        now=datetime(2030, 1, 1, tzinfo=UTC),
    )
    assert (await session.scalars(select(Memory))).all() == []


async def test_what_he_told_keeps_the_answer(session, add_person):
    alex = await add_person("Alex", "adult")
    now = datetime(2030, 1, 1, tzinfo=UTC)
    await told(session, person_id=alex.id, action_type="x.y", reason="r", answer="no", now=now)
    [memory] = (await session.scalars(select(Memory))).all()
    assert (memory.told_answer, memory.told_keep_asking) == ("no", None)


async def test_a_changed_answer_forgets_what_was_agreed(session, add_person):
    alex = await add_person("Alex", "adult")
    now = datetime(2030, 1, 1, tzinfo=UTC)
    await told(session, person_id=alex.id, action_type="x.y", reason="r", answer="yes", now=now)
    assert await agreed_asking(
        session, person_id=alex.id, action_type="x.y", keep_asking=False, now=now
    )
    await told(session, person_id=alex.id, action_type="x.y", reason="r2", answer="yes", now=now)
    [memory] = (await session.scalars(select(Memory))).all()
    assert (memory.told_answer, memory.told_keep_asking) == ("yes", False)
    await told(session, person_id=alex.id, action_type="x.y", reason="r3", answer="no", now=now)
    await session.refresh(memory)
    assert (memory.told_answer, memory.told_keep_asking) == ("no", None)


async def test_agreed_asking_is_kept_per_person_and_type(session, add_person):
    alex = await add_person("Alex", "adult")
    dana = await add_person("Dana", "adult")
    now = datetime(2030, 1, 1, tzinfo=UTC)
    for person in (alex, dana):
        await told(
            session, person_id=person.id, action_type="x.y", reason="r", answer="yes", now=now
        )
    await told(session, person_id=alex.id, action_type="z.w", reason="r", answer="yes", now=now)
    assert await agreed_asking(
        session, person_id=alex.id, action_type="x.y", keep_asking=True, now=now
    )
    assert not await agreed_asking(
        session, person_id=dana.id, action_type="nothing.here", keep_asking=True, now=now
    )
    rows = (await session.scalars(select(Memory))).all()
    kept = {(m.said_by_id, m.action_type): m.told_keep_asking for m in rows}
    assert kept == {(alex.id, "x.y"): True, (alex.id, "z.w"): None, (dana.id, "x.y"): None}


# --- what the judge reads: that they know ----------------------------------------------------


async def test_the_judge_reads_that_they_were_told_for_them_alone(session, add_person):
    alex = await add_person("Alex", "adult")
    sam = await add_person("Sam", "child")
    now = datetime(2030, 1, 1, tzinfo=UTC)
    await told(
        session, person_id=alex.id, action_type="key.remove", reason="r", answer="no", now=now
    )
    assert await told_irreversible(session, Who("person", alex.id), "key.remove")
    # Another type of action, another person, or nobody known: they were not told.
    assert not await told_irreversible(session, Who("person", alex.id), "memory.forget")
    assert not await told_irreversible(session, Who("person", sam.id), "key.remove")
    assert not await told_irreversible(session, Who("someone"), "key.remove")


# --- whose it is, and what he is told after (Task 26) --------------------------------------------

SETTLE = (
    "When it could not be undone: see with them whether you should keep asking next time, and "
    "keep it with their words (asking_agreed, its type as could_not_be_undone says)."
)


async def test_after_a_warned_request_is_answered_he_is_told_to_settle_the_next_times(
    owner_chat, gk_mock
):
    await _a_key_to_remove(owner_chat)
    model = owner_chat.use_model(FakeChatModel(["ok"]))
    await owner_chat.say("oui")
    assert any(SETTLE in call.system for call in model.calls)


class CloseAccount:
    """A test-only tool: close an account of the person its argument names (theirs, the fact
    ``of``), which cannot be undone (``account.remove``)."""

    definition = ToolDefinition(
        name="close_account",
        description="Close an account.",
        parameters={
            "type": "object",
            "properties": {"person": {"type": "string"}},
            "additionalProperties": False,
        },
    )
    action_type = "account.remove"

    async def describe(self, arguments: JsonObject, actor: Actor, ctx: Any) -> DescribedAction:
        return DescribedAction(
            connector="core",
            action_type=self.action_type,
            target="account:shop",
            effect="self_profile",
            destination="household",
            facts={"of": f"person:{arguments['person']}"},
        )

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        return ToolOutcome("done", {}, {"key": "action.card.done", "params": {}})


def close_account(person: Any) -> ToolCall:
    return ToolCall("a", "close_account", json.dumps({"person": str(person.id)}))


async def _turn_with_the_account(session_factory, person, **changes) -> tuple[Any, Any]:
    ctx, reply_id, _ = await _turn(session_factory, person, **changes)
    ctx.registry = {**ctx.registry, "close_account": CloseAccount()}
    return ctx, reply_id


async def _danas_answered_warning(session_factory, monkeypatch):
    """His idea about Dana's account, born in Alex's turn on his own: the judge asks, it cannot
    be undone, the request waits for Dana, who says yes. The people, Alex's turn, the judge and
    the request."""
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    alex, dana = people["Alex"], people["Dana"]
    judged = _judge(monkeypatch, Verdict("ask", reason="you cannot take it back"), DO)
    ctx, reply_id = await _turn_with_the_account(
        session_factory, alex, on_his_own=True, reply_message_id=None
    )
    await handle_tool_call(close_account(dana), ctx=ctx, reply_id=reply_id)
    [request] = await _requests(session_factory)
    # Waiting for Dana: the fact that it was warned is kept, never the judge's words (R69); she is
    # shown the code's own line that it cannot be undone, on her card (R72).
    assert (request.requester_id, request.concerned_id) == (alex.id, dana.id)
    assert (request.warned, request.ask_why) == (True, CANNOT_BE_UNDONE_REASON)
    card = asked_on_the_card(request, dana, REFERENCE)
    assert card is not None and t("confirmation.asked.domo.cannot_be_undone", "en") in card
    assert "you cannot take it back" not in card
    outcome, _ = await _yes(ctx, request, dana)
    assert outcome == "executed"
    return alex, dana, ctx, judged, request, reply_id


async def test_for_his_own_idea_it_is_kept_for_the_person_concerned(session_factory, monkeypatch):
    alex, dana, *_ = await _danas_answered_warning(session_factory, monkeypatch)
    # Kept for Dana alone: never for the one whose turn it was, the owner included.
    assert await told_memories(session_factory, alex.id) == []
    [memory] = await told_memories(session_factory, dana.id)
    assert (memory.content, memory.action_type, memory.told_answer) == (
        CANNOT_BE_UNDONE_REASON,
        "account.remove",
        "yes",
    )
    assert memory.kept_private


async def test_her_own_later_request_is_judged_knowing_she_was_told(session_factory, monkeypatch):
    _, dana, *_ = await _danas_answered_warning(session_factory, monkeypatch)
    judged = _judge(monkeypatch, DO)
    ctx, reply_id = await _turn_with_the_account(session_factory, dana)
    record = await handle_tool_call(close_account(dana), ctx=ctx, reply_id=reply_id)
    assert record.status == "done"
    [(question, _, _)] = judged.asked
    assert question.told_irreversible


async def test_an_unwarned_request_moved_to_them_says_nothing_of_it(session_factory, monkeypatch):
    # A thing of Dana's that can be undone (her device): the judge's doubt warns of nothing.
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    dana = people["Dana"]
    _judge(monkeypatch, Verdict("ask", reason="I am not sure of it"))
    ctx, reply_id, _ = await _turn(
        session_factory, people["Alex"], on_his_own=True, reply_message_id=None
    )
    await handle_tool_call(take_back(dana), ctx=ctx, reply_id=reply_id)
    [request] = await _requests(session_factory)
    assert (request.concerned_id, request.warned) == (dana.id, False)
    card = asked_on_the_card(request, dana, REFERENCE)
    assert card is not None
    assert t("confirmation.asked.domo.cannot_be_undone", "en") not in card


async def test_the_settle_line_is_only_for_what_they_settled_now(session_factory, monkeypatch):
    _, dana, _, _, request, _ = await _danas_answered_warning(session_factory, monkeypatch)
    async with session_factory() as reader:
        decided = await reader.get(Confirmation, request.id)
        assert decided is not None and decided.decided_by == dana.id

        async def settle(outcome: str, decider=dana, woken: bool = False) -> str | None:
            told_of = await just_decided(
                reader,
                decided,
                outcome=outcome,
                record=None,
                decider=decider,
                via="words",
                woken=woken,
            )
            return told_of.could_not_be_undone

        assert await settle("executed") == "account.remove"
        assert await settle("refused") == "account.remove"
        # Nothing was settled by their answer: no line.
        for outcome in (
            "needs_explicit",
            "needs_proof",
            "asked_again",
            "approver_changed",
            "paused",
            "expired",
            "already_decided",
        ):
            assert await settle(outcome) is None, outcome
        assert await settle("executed", woken=True) is None
        # Not decided by them now: no line either.
        decided.decided_by = None
        assert await settle("executed") is None


async def test_keep_asking_false_never_spares_a_silent_judge_s_yes(session_factory, monkeypatch):
    _, dana, *_ = await _danas_answered_warning(session_factory, monkeypatch)
    async with session_factory() as writer:
        await agreed_asking(
            writer, person_id=dana.id, action_type="account.remove", keep_asking=False, now=LIVE
        )
        await writer.commit()
    # The real judge, with no model to ask: silent. Her turn, with words from outside in it: what
    # cannot be undone is asked of her, whatever she agreed (design of step 3, part 3.4).
    monkeypatch.setattr(access_step, "AccessJudge", AccessJudge)
    ctx, reply_id = await _turn_with_the_account(session_factory, dana, told_outside=True)
    record = await handle_tool_call(close_account(dana), ctx=ctx, reply_id=reply_id)
    assert record.status == "waiting"
