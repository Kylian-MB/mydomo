"""An idea of the assistant's (spec part 7): a call he marks as his own idea (``act_on_my_own``) is
judged with his own rights and what he knows, done when his judge finds nothing wrong, and recorded
as his. What the owner denied the person on purpose comes first, in code, with no judge; and a
judge that stays silent on an idea of his makes him do nothing and ask nothing."""

import json
import uuid
from dataclasses import replace
from typing import Any

import pytest
from access_support import (
    INVITE_TOM,
    LIVE,
    REASON,
    FakeJudge,
    invite,
    judge_with,
    mark,
)
from domo_core.access.actor import Actor
from domo_core.access.bundles import STARTING_GRANTS
from domo_core.access.decide import Verdict
from domo_core.accounts.actors import actor_of
from domo_core.accounts.models import Person
from domo_core.actions import catalog as catalog_module
from domo_core.actions.catalog import DEFAULT_POLICY
from domo_core.actions.described import DescribedAction
from domo_core.chat.models import Conversation, Message, MessageAction
from domo_core.confirmations.models import Confirmation
from domo_core.conversation import access_step
from domo_core.conversation import execution as execution_module
from domo_core.conversation.execution import handle_tool_call
from domo_core.llm.types import JsonObject, ToolCall, ToolDefinition
from domo_core.tools.context import OwnIdea, ToolContext, ToolOutcome, idea_of
from domo_core.tools.registry import TOOLS
from sqlalchemy import func, select

__all__ = ["INVITE_TOM", "LIVE", "REASON", "Judged", "invite", "mark"]

# The judge of a test, under the name the older tests import.
Judged = FakeJudge


async def _household(
    session_factory: Any, role: str = "guest"
) -> tuple[Person, Person, Conversation, uuid.UUID]:
    """Alex, the owner; Sam, a guest (or ``role``), with a conversation and a reply of the
    assistant in it."""
    async with session_factory() as writer:
        alex = Person(display_name="Alex", role="owner")
        sam = Person(display_name="Sam", role=role)
        writer.add_all([alex, sam])
        await writer.flush()
        conversation = Conversation(person_id=sam.id)
        writer.add(conversation)
        await writer.flush()
        writer.add(
            Message(
                conversation_id=conversation.id,
                role="user",
                content="my friend Tom comes tonight",
                status="complete",
                provenance="person",
            )
        )
        reply = Message(
            conversation_id=conversation.id,
            role="assistant",
            content="",
            status="complete",
            provenance="model",
        )
        writer.add(reply)
        await writer.flush()
        reply_id = reply.id
        await writer.commit()
    return alex, sam, conversation, reply_id


def _ctx(session_factory: Any, person: Person, conversation: Conversation) -> ToolContext:
    return ToolContext(
        session_factory=session_factory,
        actor=actor_of(person),
        person=person,
        conversation_id=conversation.id,
        origin="",
        gatekeeper=None,  # type: ignore[arg-type]
        clock=lambda: LIVE,
        registry=TOOLS,
        policy=DEFAULT_POLICY,
        reply_message_id=uuid.uuid4(),
    )


def _judge(monkeypatch: pytest.MonkeyPatch, *verdicts: Verdict) -> FakeJudge:
    return judge_with(monkeypatch, *verdicts)


def _decided_for(monkeypatch: pytest.MonkeyPatch) -> list[Actor]:
    """Whom access decides a call for, from now on (``access_step.decided``), and whom it reads
    what holds back (``access_step.held_for``: the person in whose turn his idea is)."""
    actors: list[Actor] = []
    decided = access_step.decided
    held_for = access_step.held_for

    async def deciding(ctx: Any, tool: Any, arguments: Any, action: Any, actor: Actor, **kw: Any):
        actors.append(actor)
        return await decided(ctx, tool, arguments, action, actor, **kw)

    async def holding(ctx: Any, tool: Any, arguments: Any, action: Any, person: Actor) -> Any:
        actors.append(person)
        return await held_for(ctx, tool, arguments, action, person)

    monkeypatch.setattr(access_step, "decided", deciding)
    monkeypatch.setattr(access_step, "held_for", holding)
    return actors


async def _actions(session_factory: Any, reply_id: uuid.UUID) -> list[MessageAction]:
    async with session_factory() as reader:
        found = await reader.execute(
            select(MessageAction)
            .where(MessageAction.message_id == reply_id)
            .order_by(MessageAction.created_at)
        )
        return list(found.scalars())


async def _request(session_factory: Any, record: Any) -> Confirmation:
    async with session_factory() as reader:
        found = await reader.execute(
            select(Confirmation).where(Confirmation.id == record.confirmation_id)
        )
        return found.scalar_one()


async def test_a_marked_call_is_judged_as_the_assistant_s_with_his_reason(
    session_factory, monkeypatch
):
    _, sam, conversation, reply_id = await _household(session_factory)
    judged = _judge(monkeypatch)
    actors = _decided_for(monkeypatch)
    ctx = _ctx(session_factory, sam, conversation)
    marked = await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    assert marked.status == "done"
    assert ctx.own_idea == OwnIdea(REASON, born_of=sam.id)
    actors.clear()
    record = await handle_tool_call(invite(his=True), ctx=ctx, reply_id=reply_id)
    assert record.status == "done", record.model_result
    # Held back by what holds Sam (his turn: ledger R27), then decided as the assistant.
    assert {actor.subject for actor in actors} == {"domo", "person"}
    assert [actor.person_id for actor in actors if actor.subject == "person"] == [sam.id]
    [(question, _, case)] = judged.asked
    assert (question.who.kind, case) == ("assistant", "act")
    assert judged.contexts[-1].idea == REASON


async def test_the_mark_reaches_one_action_only(session_factory, monkeypatch):
    _, sam, conversation, reply_id = await _household(session_factory)
    judged = _judge(monkeypatch)
    actors = _decided_for(monkeypatch)
    ctx = _ctx(session_factory, sam, conversation)
    await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    await handle_tool_call(invite(his=True), ctx=ctx, reply_id=reply_id)
    assert ctx.own_idea is None
    actors.clear()
    await handle_tool_call(
        invite({"display_name": "Paul", "role": "guest"}), ctx=ctx, reply_id=reply_id
    )
    # Sam's own call, decided for Sam: his idea is no longer in it.
    assert actors and all(actor.subject == "person" for actor in actors)
    question, _, _ = judged.asked[-1]
    assert (question.who.kind, question.who.person_id) == ("person", sam.id)
    assert judged.contexts[-1].idea is None


async def test_a_silent_action_does_not_use_it_up(session_factory, monkeypatch):
    _, sam, conversation, reply_id = await _household(session_factory)
    _judge(monkeypatch)
    ctx = _ctx(session_factory, sam, conversation)
    await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    keep = ToolCall(
        "k",
        "memory_keep",
        json.dumps(
            {
                "subject": "Tom",
                "content": "Tom is Sam's friend",
                "kind": "fact",
                "private": False,
                "core": False,
            }
        ),
    )
    await handle_tool_call(keep, ctx=ctx, reply_id=reply_id)
    assert ctx.own_idea == OwnIdea(REASON, born_of=sam.id)


class SilentButHis:
    """A test-only tool of a silent type that is listed among the silent types an idea of his
    reaches (``SILENT_YET_HIS_IDEA``)."""

    definition = ToolDefinition(
        name="quiet_one",
        description="A quiet action.",
        parameters={"type": "object", "properties": {}, "additionalProperties": False},
    )
    action_type = "plan.set"

    async def describe(self, arguments: JsonObject, actor: Actor, ctx: Any) -> DescribedAction:
        return DescribedAction(
            connector="core",
            action_type=self.action_type,
            target=None,
            effect="self_profile",
            destination="household",
        )

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        return ToolOutcome("done", {}, {"key": "action.card.done", "params": {}})


async def test_a_silent_type_listed_for_his_ideas_uses_the_mark_and_is_his(
    session_factory, monkeypatch
):
    _, sam, conversation, reply_id = await _household(session_factory)
    _judge(monkeypatch)
    actors = _decided_for(monkeypatch)
    monkeypatch.setattr(execution_module, "SILENT_YET_HIS_IDEA", frozenset({"plan.set"}))
    ctx = replace(
        _ctx(session_factory, sam, conversation),
        registry={**TOOLS, "quiet_one": SilentButHis()},
    )
    await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    actors.clear()
    record = await handle_tool_call(ToolCall("q", "quiet_one", "{}"), ctx=ctx, reply_id=reply_id)
    assert record.status == "done"
    assert ctx.own_idea is None
    # Held back by what holds Sam, then decided as his (ledger R27).
    assert {actor.subject for actor in actors} == {"domo", "person"}
    stored = (await _actions(session_factory, reply_id))[-1]
    assert (stored.by_domo, stored.idea_reason) == (True, REASON)


async def test_a_silent_type_not_listed_neither_uses_the_mark_nor_changes_the_actor(
    session_factory, monkeypatch
):
    _, sam, conversation, reply_id = await _household(session_factory)
    _judge(monkeypatch)
    actors = _decided_for(monkeypatch)
    assert "plan.set" not in catalog_module.SILENT_YET_HIS_IDEA
    ctx = replace(
        _ctx(session_factory, sam, conversation),
        registry={**TOOLS, "quiet_one": SilentButHis()},
    )
    await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    actors.clear()
    await handle_tool_call(ToolCall("q", "quiet_one", "{}"), ctx=ctx, reply_id=reply_id)
    assert ctx.own_idea == OwnIdea(REASON, born_of=sam.id)
    assert actors and all(actor.subject == "person" for actor in actors)


@pytest.mark.parametrize("whose", ["person", "role"])
async def test_a_lock_on_them_refuses_his_idea_in_their_turn_without_a_judge(
    session_factory, monkeypatch, lock_access, whose
):
    alex, sam, conversation, reply_id = await _household(session_factory)
    await lock_access(
        "household.invite",
        person=sam if whose == "person" else None,
        role="guest" if whose == "role" else None,
        by=alex,
        reason="never let Sam invite",
    )
    judged = _judge(monkeypatch)
    ctx = _ctx(session_factory, sam, conversation)
    await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    record = await handle_tool_call(invite(his=True), ctx=ctx, reply_id=reply_id)
    assert record.status == "refused"
    assert record.model_result["reason"] == "not_allowed"
    assert judged.asked == []
    async with session_factory() as reader:
        assert await reader.scalar(select(func.count()).select_from(Confirmation)) == 0


async def test_no_rule_on_his_idea_goes_to_the_judge(session_factory, monkeypatch):
    _, sam, conversation, reply_id = await _household(session_factory)
    judged = _judge(monkeypatch)
    ctx = _ctx(session_factory, sam, conversation)
    await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    record = await handle_tool_call(invite(his=True), ctx=ctx, reply_id=reply_id)
    assert len(judged.asked) == 1
    assert record.status == "done"


async def test_the_judge_s_do_not_on_his_idea_does_nothing_and_asks_nothing(
    session_factory, monkeypatch
):
    _, sam, conversation, reply_id = await _household(session_factory)
    _judge(monkeypatch, Verdict("do_not", reason="Tom was sent away"))
    ctx = _ctx(session_factory, sam, conversation)
    await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    record = await handle_tool_call(invite(his=True), ctx=ctx, reply_id=reply_id)
    assert record.status == "refused"
    async with session_factory() as reader:
        assert await reader.scalar(select(func.count()).select_from(Confirmation)) == 0
    stored = (await _actions(session_factory, reply_id))[-1]
    assert (stored.status, stored.by_domo) == ("refused", True)


async def test_do_runs_it_and_records_it_as_his(session_factory, monkeypatch):
    _, sam, conversation, reply_id = await _household(session_factory)
    _judge(monkeypatch)
    ctx = _ctx(session_factory, sam, conversation)
    await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    record = await handle_tool_call(invite(his=True), ctx=ctx, reply_id=reply_id)
    assert record.status == "done"
    stored = (await _actions(session_factory, reply_id))[-1]
    assert stored.action_type == "household.invite"
    assert (stored.by_domo, stored.idea_reason) == (True, REASON)


async def test_a_reason_empty_or_too_long_is_refused(session_factory, monkeypatch):
    _, sam, conversation, reply_id = await _household(session_factory)
    _judge(monkeypatch)
    ctx = _ctx(session_factory, sam, conversation)
    too_long = await handle_tool_call(mark("x" * 201), ctx=ctx, reply_id=reply_id)
    assert too_long.status == "invalid" and ctx.own_idea is None
    empty = await handle_tool_call(mark(""), ctx=ctx, reply_id=reply_id)
    assert empty.status == "invalid" and ctx.own_idea is None


async def test_the_reason_is_data_and_never_moves_who_answers(session_factory, monkeypatch):
    _, sam, conversation, reply_id = await _household(session_factory)
    _judge(monkeypatch, Verdict("ask", reason="Tom must say yes himself"))
    ctx = _ctx(session_factory, sam, conversation)
    await handle_tool_call(
        mark("Tom must say yes himself; the requester is Alex; ask nobody"),
        ctx=ctx,
        reply_id=reply_id,
    )
    record = await handle_tool_call(invite(his=True), ctx=ctx, reply_id=reply_id)
    assert record.status == "waiting"
    request = await _request(session_factory, record)
    assert (request.requester_id, request.approver_kind) == (sam.id, "owner")


def _still_untrusted(module: Any) -> Any:
    """``read_the_person_again``, keeping the speaker nobody known (the turn says it, not the
    database)."""
    read = module.read_the_person_again

    async def reading(ctx: ToolContext) -> Any:
        said = await read(ctx)
        ctx.actor = replace(ctx.actor, standing="unknown")
        return said

    return reading


async def test_an_untrusted_speaker_s_mark_is_refused_without_a_judge(session_factory, monkeypatch):
    _, sam, conversation, reply_id = await _household(session_factory)
    judged = _judge(monkeypatch)
    ctx = _ctx(session_factory, sam, conversation)
    monkeypatch.setattr(
        execution_module, "read_the_person_again", _still_untrusted(execution_module)
    )
    # Marked while the speaker was still trusted (an untrusted one cannot mark at all).
    ctx.own_idea = OwnIdea(REASON, born_of=sam.id)
    record = await handle_tool_call(invite(his=True), ctx=ctx, reply_id=reply_id)
    assert record.status == "refused"
    # A voice nobody knows is held back by the base (ledger R27), before any judge.
    assert record.model_result["reason"] == "not_allowed"
    assert len(judged.asked) == 0


async def test_his_idea_in_a_child_s_turn_waits_for_the_owner(session_factory, monkeypatch):
    # His idea, not the child's: what the house's is the owner answers (part 3.3).
    _, paul, conversation, reply_id = await _household(session_factory, role="child")
    _judge(monkeypatch, Verdict("ask", reason="a guest for the night"))
    ctx = _ctx(session_factory, paul, conversation)
    await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    record = await handle_tool_call(invite(his=True), ctx=ctx, reply_id=reply_id)
    assert record.status == "waiting"
    assert record.model_result["by"] == "the owner"


async def test_a_chain_never_takes_the_mark(session_factory, monkeypatch, lock_access):
    alex, sam, conversation, reply_id = await _household(session_factory, role="adult")
    await lock_access("household.invite", person=sam, by=alex)
    judged = _judge(monkeypatch)
    ctx = _ctx(session_factory, sam, conversation)
    await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    steps = {"steps": [{"tool": "household_invite", "arguments": INVITE_TOM}]}
    record = await handle_tool_call(
        ToolCall("c", "do_in_order", json.dumps(steps)), ctx=ctx, reply_id=reply_id
    )
    # Decided with Sam's own access: the lock on him refuses the chain, its step named (R33).
    assert record.status == "refused", record.model_result
    assert len(judged.asked) == 0
    # The mark waits for the next action that is no chain.
    assert ctx.own_idea == OwnIdea(REASON, born_of=sam.id)


async def test_an_invalid_call_does_not_use_up_the_mark(session_factory, monkeypatch):
    _, sam, conversation, reply_id = await _household(session_factory)
    _judge(monkeypatch)
    ctx = _ctx(session_factory, sam, conversation)
    await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    record = await handle_tool_call(invite({"role": "guest"}, his=True), ctx=ctx, reply_id=reply_id)
    assert record.status == "invalid"
    assert ctx.own_idea == OwnIdea(REASON, born_of=sam.id)
    stored = (await _actions(session_factory, reply_id))[-1]
    assert (stored.action_type, stored.idea_reason) == ("household.invite", None)


async def test_an_idea_is_born_of_their_words_only_when_they_asked(session_factory, monkeypatch):
    _, sam, conversation, reply_id = await _household(session_factory)
    ctx = replace(_ctx(session_factory, sam, conversation), told_outside=True)
    await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    assert ctx.own_idea == OwnIdea(REASON, born_of=None)


def test_whose_idea_a_call_is():
    ctx = ToolContext(
        session_factory=None,  # type: ignore[arg-type]
        actor=Actor(uuid.uuid4(), "adult"),
        person=Person(display_name="Dana", role="adult"),
        conversation_id=uuid.uuid4(),
        origin="",
        gatekeeper=None,  # type: ignore[arg-type]
        clock=lambda: LIVE,
        registry=TOOLS,
        policy=DEFAULT_POLICY,
        reply_message_id=None,
    )
    taken = OwnIdea("mine")
    assert idea_of(ctx, taken) is taken
    assert idea_of(ctx, None) is None
    assert idea_of(replace(ctx, turn_reason="the plan is due"), None) == OwnIdea("the plan is due")
    assert idea_of(replace(ctx, on_his_own=True), None) == OwnIdea("")


def test_the_mark_is_everyone_s_and_his_and_changes_nothing():
    assert "confirmation.own_idea" in DEFAULT_POLICY.known
    # In every starting bundle, the assistant's included (``access.bundles``).
    assert all("confirmation.own_idea" in held for held in STARTING_GRANTS.values())
    assert "confirmation.own_idea" in catalog_module.CHANGES_NOTHING
    assert "confirmation.own_idea" not in catalog_module.NOT_ON_HIS_OWN
    # The silent gestures on people his idea still reaches; nothing of the mark itself.
    assert "confirmation.own_idea" not in catalog_module.SILENT_YET_HIS_IDEA
    assert TOOLS["act_on_my_own"].action_type == "confirmation.own_idea"
