"""What the code notes when something went wrong (spec 9.1, ``learning.record.note_went_wrong``): a
refusal, with who refused and, said in words, their words cut short; a silence (an expiry), apart
from a refusal; a no to a warning, kept with the warning; a failure, the silent ones too; a build
abandoned. Each fact is written in the transaction of what it is about, and never makes it
fail."""

import json
import uuid
from dataclasses import replace
from datetime import timedelta
from typing import Any

import anyio
import pytest
from access_support import LIVE, invite, judge_with, mark
from access_support import people_of as _people
from access_support import requests_of as _requests
from access_support import turn_of as _turn
from chat_support import status_of
from domo_core.access.actor import Actor
from domo_core.access.decide import Verdict
from domo_core.accounts.models import Person
from domo_core.actions.catalog import DEFAULT_POLICY
from domo_core.actions.described import DescribedAction
from domo_core.confirmations import service as service_module
from domo_core.confirmations.models import Confirmation
from domo_core.confirmations.service import decide_confirmation, expire_by_domo, requester_context
from domo_core.conversation import access_step
from domo_core.conversation.execution import failed_record, handle_tool_call
from domo_core.learning.models import WentWrong
from domo_core.llm.types import JsonObject, ToolCall, ToolDefinition
from domo_core.memory.models import Memory
from domo_core.tools.context import ToolContext, ToolOutcome
from domo_core.tools.registry import TOOLS
from domo_core.web.deps import get_tool_registry
from fakes import FakeChatModel
from sqlalchemy import select
from support_batch1 import judged_for
from test_chain_run import CONTINUE, TOOL, chain

NO_WORDS = "non"
DOUBT = Verdict("ask", reason="I am not sure of it")
RENAME = ("profile_rename", {"name": "Alex B"})
# What the judge says of a rename: it waits for the adult's own yes.
ASK = "ask: a first time"


@pytest.fixture
async def adult_chat(adult_chat: Any) -> Any:
    """The adult of the chat tests, whose renaming and notes go to the judge (a lock in words of
    the owner's): renaming oneself is natural access, which no judge reads."""
    await judged_for(
        adult_chat.server.session_factory, adult_chat.person, "profile.rename", "note.leave"
    )
    return adult_chat


async def told_memories(session_factory: Any, person_id: uuid.UUID) -> list[Memory]:
    """The memories of what the assistant told this person (committed)."""
    async with session_factory() as reader:
        found = await reader.scalars(
            select(Memory).where(Memory.said_by_id == person_id, Memory.origin == "told_by_domo")
        )
        return list(found.all())


async def facts(session_factory: Any) -> list[WentWrong]:
    """Every fact of what went wrong, oldest first (committed)."""
    async with session_factory() as reader:
        found = await reader.scalars(select(WentWrong).order_by(WentWrong.at, WentWrong.id))
        return list(found.all())


async def request_of(session_factory: Any, cid: uuid.UUID | str | None) -> Confirmation:
    assert cid is not None
    async with session_factory() as reader:
        found = await reader.get(Confirmation, uuid.UUID(str(cid)))
        assert found is not None
        return found


async def _refuse(session_factory: Any, cid: uuid.UUID, decider: Person, **given: Any) -> Any:
    """A no of ``decider`` to the request ``cid`` (nothing runs: no context is needed)."""
    return await decide_confirmation(
        session_factory=session_factory,
        confirmation_id=cid,
        decider=decider,
        approve=False,
        reply_message_id=None,
        ctx_factory=lambda *_: None,  # type: ignore[arg-type,return-value]
        registry={},
        policy=DEFAULT_POLICY,
        **given,
    )


# --- a refusal ---------------------------------------------------------------------------------


async def test_a_no_in_words_keeps_who_said_it_and_their_words_cut_short(adult_chat, chat_server):
    reply = await adult_chat.say_with_tool(*RENAME, judge=ASK)
    cid = uuid.UUID(str(reply.pending_confirmation_id))
    said = "no, " + "I would rather keep my name as it is " * 20
    outcome, _ = await _refuse(
        chat_server.session_factory,
        cid,
        adult_chat.person,
        via="classifier",
        words=said,
        now=adult_chat.clock(),
    )
    assert outcome == "refused"
    request = await request_of(chat_server.session_factory, cid)
    assert request.refusal_words is not None and len(request.refusal_words) <= 300
    assert said.startswith(request.refusal_words)
    [fact] = await facts(chat_server.session_factory)
    assert (fact.kind, fact.action_type, fact.confirmation_id) == ("refused", "profile.rename", cid)
    assert (fact.by_person_id, fact.by_domo, fact.of_domo) == (adult_chat.person.id, False, False)
    assert (fact.about_person_id, fact.reason) == (adult_chat.person.id, request.refusal_words)
    assert fact.subject_key == request.subject_key
    # The words are data of the refusal, never what the request says it does.
    assert (request.ask_why, request.idea_reason) == ("a first time", None)


async def test_a_no_said_in_the_conversation_keeps_its_words(adult_chat, chat_server):
    reply = await adult_chat.say_with_tool(*RENAME, judge=ASK)
    cid = reply.pending_confirmation_id
    await adult_chat.say(NO_WORDS)
    request = await request_of(chat_server.session_factory, cid)
    assert (request.status, request.refusal_words) == ("refused", NO_WORDS)
    [fact] = await facts(chat_server.session_factory)
    assert (fact.kind, fact.by_person_id, fact.reason) == (
        "refused",
        adult_chat.person.id,
        NO_WORDS,
    )


async def test_a_no_by_button_keeps_no_words(adult_chat, chat_server):
    reply = await adult_chat.say_with_tool(*RENAME, judge=ASK)
    cid = reply.pending_confirmation_id
    assert status_of(await adult_chat.post(f"/confirmations/{cid}/refuse")) == "refused"
    request = await request_of(chat_server.session_factory, cid)
    assert request.refusal_words is None
    [fact] = await facts(chat_server.session_factory)
    assert (fact.kind, fact.by_person_id, fact.reason) == ("refused", adult_chat.person.id, None)


async def test_a_secret_said_with_a_no_is_never_kept(adult_chat, chat_server):
    reply = await adult_chat.say_with_tool(*RENAME, judge=ASK)
    cid = uuid.UUID(str(reply.pending_confirmation_id))
    await _refuse(
        chat_server.session_factory,
        cid,
        adult_chat.person,
        via="phrase",
        words="no, my password is sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123456789",
        now=adult_chat.clock(),
    )
    request = await request_of(chat_server.session_factory, cid)
    [fact] = await facts(chat_server.session_factory)
    assert (request.refusal_words, fact.reason) == (None, None)


async def test_the_owner_s_no_to_his_own_request_is_of_his(session_factory, monkeypatch):
    people = await _people(session_factory, ("Alex", "owner"), ("Sam", "guest"))
    alex = people["Alex"]
    judge_with(monkeypatch, DOUBT)
    ctx, reply_id, _ = await _turn(session_factory, alex, on_his_own=True, reply_message_id=None)
    await handle_tool_call(invite(his=True), ctx=ctx, reply_id=reply_id)
    [request] = await _requests(session_factory)
    assert request.by_domo
    outcome, _ = await _refuse(session_factory, request.id, alex, via="button", now=LIVE)
    assert outcome == "refused"
    [fact] = await facts(session_factory)
    # The owner refused; what was refused was the assistant's own request.
    assert (fact.kind, fact.by_person_id, fact.by_domo, fact.of_domo) == (
        "refused",
        alex.id,
        False,
        True,
    )
    assert (fact.about_person_id, fact.action_type) == (alex.id, "household.invite")


async def test_a_yes_the_rules_refuse_is_the_code_s_refusal(
    session_factory, monkeypatch, lock_access
):
    people = await _people(session_factory, ("Alex", "owner"), ("Sam", "guest"))
    alex = people["Alex"]
    judge_with(monkeypatch, DOUBT)
    ctx, reply_id, _ = await _turn(session_factory, alex, on_his_own=True, reply_message_id=None)
    await handle_tool_call(invite(his=True), ctx=ctx, reply_id=reply_id)
    [request] = await _requests(session_factory)
    # Meanwhile the owner locks the assistant's inviting.
    await lock_access("household.invite", subject="assistant")
    outcome, _ = await decide_confirmation(
        session_factory=session_factory,
        confirmation_id=request.id,
        decider=alex,
        approve=True,
        via="button",
        reply_message_id=None,
        ctx_factory=requester_context(ctx),
        registry=ctx.registry,
        policy=DEFAULT_POLICY,
        now=LIVE,
    )
    assert outcome == "refused"
    [fact] = await facts(session_factory)
    # Alex said yes: nobody refused it but the rules.
    assert (fact.kind, fact.by_person_id, fact.by_domo) == ("refused", None, False)
    assert (fact.reason, fact.of_domo, fact.about_person_id) == ("not_allowed", True, alex.id)


# --- a silence ---------------------------------------------------------------------------------


async def test_an_expiry_is_not_a_refusal(adult_chat, chat_server):
    reply = await adult_chat.say_with_tool(*RENAME, judge=ASK)
    cid = reply.pending_confirmation_id
    adult_chat.clock.advance(timedelta(hours=168, seconds=1))
    assert status_of(await adult_chat.post(f"/confirmations/{cid}/approve")) == "expired"
    [fact] = await facts(chat_server.session_factory)
    assert (fact.kind, fact.by_person_id, fact.by_domo, fact.of_domo) == (
        "expired",
        None,
        False,
        False,
    )
    assert (fact.about_person_id, fact.reason) == (adult_chat.person.id, None)


async def test_a_request_he_drops_is_a_silence_of_his(adult_chat, chat_server):
    reply = await adult_chat.say_with_tool(*RENAME, judge=ASK)
    request = await request_of(chat_server.session_factory, reply.pending_confirmation_id)
    async with chat_server.session_factory() as session:
        await expire_by_domo(
            session,
            confirmation_id=request.id,
            requester_id=adult_chat.person.id,
            conversation_id=request.conversation_id,
            now=adult_chat.clock(),
        )
        await session.commit()
    [fact] = await facts(chat_server.session_factory)
    assert (fact.kind, fact.by_person_id, fact.by_domo) == ("expired", None, True)


# --- a failure ---------------------------------------------------------------------------------


class _Keep:
    """A test-only silent tool (``memory.keep``) that fails as it is told: raising, or with a
    result that says why."""

    action_type = "memory.keep"

    def __init__(self, result: JsonObject | None = None) -> None:
        self.result = result
        self.definition = ToolDefinition(
            name="keep_it",
            description="Keep it.",
            parameters={"type": "object", "properties": {}, "additionalProperties": False},
        )

    async def describe(self, arguments: JsonObject, actor: Actor, ctx: Any) -> DescribedAction:
        return DescribedAction(
            connector="core",
            action_type=self.action_type,
            target="memory:new",
            effect="self_profile",
            destination="household",
            facts={},
        )

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        if self.result is None:
            raise RuntimeError("the library said: connection reset by peer at 10.0.0.1")
        return ToolOutcome("failed", self.result, {"key": "action.card.failed", "params": {}})


def _keep_it() -> ToolCall:
    return ToolCall("k", "keep_it", json.dumps({}))


@pytest.mark.parametrize(
    ("result", "reason"),
    [
        (None, None),
        ({"reason": "not_found"}, "not_found"),
        # A text, not a code: never kept (it may be a library's).
        ({"reason": "the library said: boom at 10.0.0.1"}, None),
    ],
)
async def test_a_silent_action_that_fails_leaves_a_fact(
    session_factory, result: JsonObject | None, reason: str | None
):
    people = await _people(session_factory, ("Alex", "owner"))
    alex = people["Alex"]
    ctx, reply_id, _ = await _turn(session_factory, alex)
    ctx = replace(ctx, registry={**ctx.registry, "keep_it": _Keep(result)})
    record = await handle_tool_call(_keep_it(), ctx=ctx, reply_id=reply_id)
    assert record.status == "failed"
    [fact] = await facts(session_factory)
    assert (fact.kind, fact.action_type, fact.action_id) == (
        "failed",
        "memory.keep",
        record.action_id,
    )
    assert (fact.by_person_id, fact.by_domo, fact.of_domo) == (None, False, False)
    assert (fact.about_person_id, fact.reason) == (alex.id, reason)


async def test_a_decision_that_takes_too_long_says_nothing_was_done_and_leaves_a_fact(
    session_factory, monkeypatch
):
    people = await _people(session_factory, ("Alex", "owner"))
    alex = people["Alex"]
    ctx, reply_id, _ = await _turn(session_factory, alex)
    ctx = replace(ctx, registry={**ctx.registry, "keep_it": _Keep({})})

    async def stalls(*_: Any, **__: Any) -> Any:
        await anyio.sleep(30)

    # Deciding access stalls: only its own deadline ends the wait.
    monkeypatch.setattr(access_step, "_FACTS_SECONDS", 0.5)
    monkeypatch.setattr(access_step, "JUDGE_SECONDS", 0.5)
    monkeypatch.setattr(access_step, "decide_now", stalls)
    record = await handle_tool_call(_keep_it(), ctx=ctx, reply_id=reply_id)
    assert (record.status, record.model_result["reason"]) == ("failed", "took_too_long")
    detail = str(record.model_result["detail"])
    assert "nothing was done" in detail and "try again" in detail
    [fact] = await facts(session_factory)
    assert (fact.kind, fact.reason, fact.action_id) == ("failed", "took_too_long", record.action_id)


async def test_a_confirmed_request_that_fails_leaves_one_fact(adult_chat, chat_server, monkeypatch):
    async def fails(tool: Any, tool_name: str, action_type: str, *_: Any, **__: Any) -> Any:
        return failed_record(tool_name, action_type)

    monkeypatch.setattr(service_module, "execute_allowed", fails)
    reply = await adult_chat.say_with_tool(*RENAME, judge=ASK)
    cid = reply.pending_confirmation_id
    await adult_chat.say("oui")
    assert (await request_of(chat_server.session_factory, cid)).status == "failed"
    [fact] = await facts(chat_server.session_factory)
    assert (fact.kind, fact.confirmation_id, fact.by_person_id) == (
        "failed",
        uuid.UUID(str(cid)),
        None,
    )


# --- fix round 1 -------------------------------------------------------------------------------


async def test_a_request_whose_change_the_judge_refuses_is_his_refusal(
    adult_chat, chat_server, confirmation_status
):
    # R48: the person answered with a change; the judge refused the change, and the whole
    # request with it: nothing was declined by the person, nothing is remembered as told.
    reply = await adult_chat.say_with_tool(*RENAME, judge=ASK)
    rid = str(reply.pending_confirmation_id)
    change = ToolCall(
        "c1",
        "confirmation_amend",
        json.dumps({"request_id": rid, "arguments": {"name": "Alex C"}, "ask_again": False}),
    )
    adult_chat.use_model(
        FakeChatModel(tool_script=["change", change, "Done."], judge="do_not: not that name")
    )
    await adult_chat.say("ok, but call me Alex C instead")
    assert await confirmation_status(rid) == "refused"
    assert await told_memories(chat_server.session_factory, adult_chat.person.id) == []
    kinds = [fact.kind for fact in await facts(chat_server.session_factory)]
    assert kinds == ["judge_refused"]


async def test_what_holds_an_idea_back_that_takes_too_long_says_nothing_was_done(
    session_factory, monkeypatch
):
    people = await _people(session_factory, ("Alex", "owner"), ("Sam", "guest"))
    judge_with(monkeypatch, DOUBT)
    ctx, reply_id, _ = await _turn(session_factory, people["Sam"])

    async def stalls(*_: Any, **__: Any) -> Any:
        # What holds Sam back is never read: only its read's deadline ends the wait.
        await anyio.Event().wait()

    # Only the read of what holds Sam back from the idea is about the deadline: the reads before
    # it (the description, the names) keep their own, so that a machine that stalls cannot cut
    # one of them first and end the call for another reason. The deadline is made short just
    # before that read; from there to it, nothing else waits.
    real_held_for = access_step.held_for

    async def then_a_short_deadline(*args: Any, **kwargs: Any) -> Any:
        monkeypatch.setattr(access_step, "_FACTS_SECONDS", 1.0)
        return await real_held_for(*args, **kwargs)

    await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    monkeypatch.setattr(access_step, "held_for", then_a_short_deadline)
    monkeypatch.setattr(access_step, "binding", stalls)
    with anyio.fail_after(60):
        record = await handle_tool_call(invite(his=True), ctx=ctx, reply_id=reply_id)
    assert (record.status, record.model_result["reason"]) == ("failed", "took_too_long")
    assert "try again" in str(record.model_result["detail"])
    [fact] = await facts(session_factory)
    assert (fact.kind, fact.reason, fact.action_id) == ("failed", "took_too_long", record.action_id)


class _FailingInvite:
    """``household_invite`` as it is, but whose run fails, saying why with a code."""

    def __init__(self) -> None:
        self.real = TOOLS["household_invite"]
        self.definition = self.real.definition
        self.action_type = self.real.action_type

    async def describe(self, arguments: JsonObject, actor: Actor, ctx: Any) -> DescribedAction:
        return await self.real.describe(arguments, actor, ctx)

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        return ToolOutcome(
            "failed", {"reason": "not_found"}, {"key": "action.card.failed", "params": {}}
        )


async def test_a_continued_chain_that_fails_leaves_one_fact_dated_when_it_failed(
    adult_chat, owner_chat, chat_server, give_access, lock_access, end_access, confirmation_status
):
    # The chain is the house's: it waits for the owner's yes.
    right = await give_access("household.invite", person=adult_chat.person)
    reply = await adult_chat.say_with_tool(
        TOOL,
        chain(
            ("household_invite", {"display_name": "Tom", "role": "guest"}),
            ("note_leave", {"recipient": "Owner", "text": "x"}),
        ),
        judge=ASK,
    )
    cid = reply.pending_confirmation_id
    await end_access(right)
    no = await lock_access("household.invite", person=adult_chat.person)
    await owner_chat.post(f"/confirmations/{cid}/approve")
    assert await confirmation_status(cid) == "failed"
    # A day later, the lock lifted and the grant given again (inviting is in no role: the owner's
    # to give, ruling 14), the continued chain runs and its step fails.
    await end_access(no)
    await give_access("household.invite", person=adult_chat.person)
    registry = {**TOOLS, "household_invite": _FailingInvite()}
    adult_chat.app.dependency_overrides[get_tool_registry] = lambda: registry
    adult_chat.clock.advance(timedelta(days=1))
    again = await adult_chat.say_with_tool(CONTINUE, {"request_id": str(cid)}, judge="do")
    assert again.actions == [{"tool": CONTINUE, "status": "failed", "reason": "not_found"}]
    assert await confirmation_status(cid) == "failed"
    failed = [f for f in await facts(chat_server.session_factory) if f.kind == "failed"]
    # One fact for each run that failed, none for the record of the call that continued it.
    assert [(f.confirmation_id, f.action_id) for f in failed] == [
        (uuid.UUID(str(cid)), None),
        (uuid.UUID(str(cid)), None),
    ]
    assert (failed[-1].at, failed[-1].reason) == (adult_chat.clock(), "not_found")


# --- fix round 2 -------------------------------------------------------------------------------


async def test_a_request_whose_change_a_lock_refuses_is_the_code_s_refusal(
    adult_chat, chat_server, lock_access, confirmation_status
):
    # R48 at level 0: the change is refused by a lock, and the request with it.
    reply = await adult_chat.say_with_tool(*RENAME, judge=ASK)
    rid = str(reply.pending_confirmation_id)
    await lock_access("profile.rename", person=adult_chat.person)
    change = ToolCall(
        "c1",
        "confirmation_amend",
        json.dumps({"request_id": rid, "arguments": {"name": "Alex C"}, "ask_again": False}),
    )
    adult_chat.use_model(FakeChatModel(tool_script=["change", change, "Done."], judge="do"))
    await adult_chat.say("ok, but call me Alex C instead")
    assert await confirmation_status(rid) == "refused"
    assert await told_memories(chat_server.session_factory, adult_chat.person.id) == []
    assert [(f.kind, f.by_person_id) for f in await facts(chat_server.session_factory)] == [
        ("refused", None)
    ]
