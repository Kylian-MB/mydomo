"""A request Domo made on his own that waits for someone's yes is his (spec 12.5).

In a turn he acts in on his own, he drops it or changes it himself: a change of his is decided
again from scratch, as his own act (design of step 3, part 3.3: the base, the locks and grants on
him, then his judge), and follows the verdict: it runs when nothing more is asked, else it waits
for the yes the code says (his own yes is nobody's). A person never drops one of his: they answer
it yes, no, or "yes, but" (the owner's decision of 2026-11-24): the change is made again in his
name, and their yes covers it when his judge lets it go and it needs no more than their words
give. Nor does he, on his own, drop or change a person's request under cover of "his own", a note
asked in their turn in his name (``also_domo``) included, unless a grant of the owner's opens
their requests to him (ruling R30); and a person's request changed in a turn of his stays theirs
(ledger line n3).

Here his notes wait for the owner's yes by the owner's "ask me first" on the assistant (part 3.2).
"""

import json
import uuid
from dataclasses import replace
from typing import Any

import pytest
from access_support import LIVE, FakeJudge, invite, judge_with, mark
from access_support import conversation_of as _conversation_of
from access_support import people_of as _people
from access_support import reply_in as _reply_in
from access_support import requests_of as _requests
from access_support import turn_of as _turn
from chat_support import ChatPilot, ChatServer
from domo_core.access.actor import Actor, domo_actor
from domo_core.access.bundles import STARTING_GRANTS
from domo_core.access.decide import Verdict
from domo_core.access.gate import bare_gate
from domo_core.accounts.actors import actor_of
from domo_core.accounts.models import Person
from domo_core.actions.catalog import (
    CLOSED_TO_DOMO,
    DEFAULT_POLICY,
    NOT_ON_HIS_OWN,
    ON_THEIR_REQUESTS,
    on_his_own_tables,
)
from domo_core.actions.described import DescribedAction
from domo_core.chat.agent import ActionRecord
from domo_core.confirmations import service as service_module
from domo_core.confirmations.models import Confirmation
from domo_core.confirmations.service import amend_confirmation, may_decide
from domo_core.confirmations.store import conversation_made_in, pending_for, requester_of
from domo_core.conversation.execution import handle_tool_call
from domo_core.household.models import Invitation
from domo_core.household.settings import load_policy_settings
from domo_core.llm.types import JsonObject, ToolCall, ToolDefinition
from domo_core.tools.context import InvalidArguments, ToolContext, ToolOutcome
from domo_core.tools.registry import TOOLS
from fakes import FakeChatModel, FakeSandbox
from sqlalchemy import func, select, update
from support_batch1 import ASK, judged_for
from support_batch2 import without_starting_grant
from support_batch4 import decide, waiting_requests
from test_madetools_in_turn import (
    add_tool,
    audit_of,
    decisions_on,
    wakes_once,
    woken_for_the_house,
)
from test_notes_of_domo import FROM_ME

# The judge doubts the thing: it asks whom the code says.
DOUBT = Verdict("ask", reason="I am not sure of it")


async def requests_of(session_factory) -> list[Confirmation]:
    async with session_factory() as reader:
        found = await reader.scalars(
            select(Confirmation).order_by(Confirmation.created_at, Confirmation.id)
        )
        return list(found.all())


async def his_turn(chat_server: ChatServer, owner_chat: ChatPilot, session_factory, *calls):
    """A launch for the house wakes Domo on his own, in the owner's conversation; he makes
    ``calls`` (``ToolCall``), then says he is done."""
    tool_id = await add_tool(session_factory, f"bell_{uuid.uuid4().hex[:8]}")
    chat_server.sandbox = FakeSandbox(program=wakes_once())
    owner_chat.use_model(FakeChatModel(tool_script=[*calls, "Done."], judge="do"))
    await woken_for_the_house(chat_server, tool_id)


def note_to(name: str, text: str = "Hi") -> ToolCall:
    return ToolCall("n1", "note_leave", json.dumps({"recipient": name, "text": text}))


def expire(request_id) -> ToolCall:
    return ToolCall("e1", "confirmation_expire", json.dumps({"request_id": str(request_id)}))


def amend(request_id, **changes) -> ToolCall:
    arguments = {"request_id": str(request_id), "arguments": changes, "ask_again": False}
    return ToolCall("a1", "confirmation_amend", json.dumps(arguments))


async def his_waiting_note(
    chat_server: ChatServer,
    owner_chat: ChatPilot,
    adult_chat: ChatPilot,
    session_factory,
    lock_access,
) -> Confirmation:
    """On his own, Domo leaves Dana a note; the owner wants to say yes to his notes first (his
    "ask me first" on the assistant's notes)."""
    await lock_access("note.leave", subject="assistant", ask_me_first=True)
    await his_turn(
        chat_server, owner_chat, session_factory, note_to(adult_chat.person.display_name)
    )
    [asked] = await waiting_requests(session_factory)
    assert (asked.by_domo, asked.approver_kind) == (True, "owner")
    return asked


# --- his own, on his own -----------------------------------------------------------------------


def test_dropping_and_changing_his_requests_are_his_on_his_own():
    his = bare_gate(domo_actor(), on_his_own_tables(DEFAULT_POLICY))
    for action_type in ("confirmation.expire", "confirmation.amend"):
        assert action_type not in NOT_ON_HIS_OWN, action_type
        assert action_type not in CLOSED_TO_DOMO, action_type
        assert his.open(action_type), action_type
        # The person's requests, only by a grant (ruling R30): none by the base; he holds one at
        # the start (``access.bundles``), which the owner may take back.
        assert action_type in ON_THEIR_REQUESTS
        assert not his.granted(action_type), action_type
        assert action_type in STARTING_GRANTS["assistant"], action_type
    # Showing a request again or asking more of it is his own on his own too (the owner,
    # 2026-11-24): a lock of the owner takes it back.
    for action_type in ("confirmation.remind", "confirmation.require_explicit"):
        assert action_type not in NOT_ON_HIS_OWN, action_type
        assert his.open(action_type), action_type


async def test_on_his_own_he_drops_a_request_of_his(
    chat_server: ChatServer,
    owner_chat: ChatPilot,
    adult_chat: ChatPilot,
    session_factory,
    lock_access,
):
    asked = await his_waiting_note(
        chat_server, owner_chat, adult_chat, session_factory, lock_access
    )
    await his_turn(chat_server, owner_chat, session_factory, expire(asked.id))
    [dropped] = await requests_of(session_factory)
    assert (dropped.status, dropped.expired_by) == ("expired", "domo")
    [entry] = await audit_of(session_factory, "confirmation.expired")
    assert entry.actor == "domo"
    [decided] = await decisions_on(session_factory, "confirmation.expire")
    assert (decided.by_domo, decided.status) == (True, "done")


async def test_his_changed_request_waits_for_whom_the_lock_asks(
    chat_server: ChatServer,
    owner_chat: ChatPilot,
    adult_chat: ChatPilot,
    session_factory,
    lock_access,
    tool_context,
):
    asked = await his_waiting_note(
        chat_server, owner_chat, adult_chat, session_factory, lock_access
    )
    # His judge would let the change go (``his_turn``), but the owner's "ask me first" asks his
    # yes.
    await his_turn(chat_server, owner_chat, session_factory, amend(asked.id, text="Bye"))
    made = {c.id: c for c in await requests_of(session_factory)}
    before = made.pop(asked.id)
    [after] = made.values()
    assert (before.status, before.replaced_by) == ("replaced", after.id)
    # Still his, still in the owner's conversation, waiting for the owner's yes: his own change is
    # no agreement, and nothing ran.
    assert (after.status, after.by_domo, after.approver_kind) == ("pending", True, "owner")
    assert after.conversation_id == before.conversation_id
    assert after.arguments["text"] == "Bye"
    # Decided as his, every time.
    decided = await decisions_on(session_factory, "note.leave")
    assert {entry.by_domo for entry in decided} == {True}
    # The owner's yes runs it as his.
    outcome = await decide(
        chat_server, session_factory, tool_context, after, owner_chat.person, approve=True
    )
    assert outcome == "executed"


def ask_before(ask: str, reason: str) -> ToolCall:
    """Domo's own call that asks more of his next request (``ask_before_acting``)."""
    return ToolCall("b", "ask_before_acting", json.dumps({"ask": ask, "reason": reason}))


async def his_note_he_asks_a_yes_of(
    chat_server: ChatServer,
    owner_chat: ChatPilot,
    adult_chat: ChatPilot,
    session_factory,
    text: str = "Hi",
) -> Confirmation:
    """On his own, Domo leaves Dana a note he wants a yes for first (``ask_before_acting``: a note
    of his is his own, level 0 lets it go): it waits for the owner, the person of the turn it was
    made in (a note is about them), in the owner's conversation."""
    tool_id = await add_tool(session_factory, f"bell_{uuid.uuid4().hex[:8]}")
    chat_server.sandbox = FakeSandbox(program=wakes_once())
    call = note_to(adult_chat.person.display_name, text)
    asks = ask_before("yes", "not sure she wants it")
    owner_chat.use_model(FakeChatModel(tool_script=[asks, call, "Done."], judge="do"))
    await woken_for_the_house(chat_server, tool_id)
    [asked] = await waiting_requests(session_factory)
    assert (asked.by_domo, asked.approver_kind, asked.asked_by) == (True, "self", "domo")
    assert asked.concerned_id == owner_chat.person.id
    return asked


async def test_his_changed_request_runs_when_the_judge_says_do(
    chat_server: ChatServer,
    owner_chat: ChatPilot,
    adult_chat: ChatPilot,
    session_factory,
    stored_notes,
):
    asked = await his_note_he_asks_a_yes_of(chat_server, owner_chat, adult_chat, session_factory)
    # On his own, he changes it; his judge lets the change go, and nothing holds it back.
    await his_turn(chat_server, owner_chat, session_factory, amend(asked.id, text="Bye"))
    # It ran now, as his: no new request waits.
    [done] = await requests_of(session_factory)
    assert done.id == asked.id
    assert (done.status, done.by_domo, done.decided_via) == ("executed", True, "change")
    assert done.amended_arguments is not None and done.amended_arguments["text"] == "Bye"
    assert await waiting_requests(session_factory) == []
    [note] = await stored_notes()
    assert (note.by_domo, note.author_id, note.recipient_id) == (True, None, adult_chat.person.id)
    # Decided in his name, as a change.
    *_, decided = await audit_of(session_factory, "confirmation.decided")
    assert decided.actor == "domo"
    assert (decided.details["outcome"], decided.details["via"], decided.details["changed"]) == (
        "executed",
        "change",
        True,
    )


async def test_a_change_of_his_is_decided_again_with_the_locks_on_him(
    chat_server: ChatServer,
    owner_chat: ChatPilot,
    adult_chat: ChatPilot,
    child_member,
    session_factory,
    lock_access,
):
    # His notes wait for the owner's yes; then the owner keeps him from leaving any note.
    asked = await his_waiting_note(
        chat_server, owner_chat, adult_chat, session_factory, lock_access
    )
    await lock_access("note.leave", subject="assistant")
    child = child_member.person.display_name
    await his_turn(chat_server, owner_chat, session_factory, amend(asked.id, recipient=child))
    # Refused by the lock on him, though the owner, whose conversation it is, may write to a
    # child: the request stays as it was, waiting.
    [still] = await requests_of(session_factory)
    assert (still.status, still.arguments["recipient"]) == ("pending", asked.arguments["recipient"])
    *_, refused = await decisions_on(session_factory, "confirmation.amend")
    assert (refused.by_domo, refused.summary["reason"]) == (True, "not_allowed")


# --- a person's request is never his ----------------------------------------------------------


async def test_on_his_own_he_never_drops_nor_changes_a_person_s_request(
    chat_server: ChatServer,
    owner_chat: ChatPilot,
    adult_chat: ChatPilot,
    session_factory,
):
    dana = adult_chat.person.display_name
    # He holds a grant on the person's requests at the start (``access.bundles``): the owner takes
    # it back.
    await without_starting_grant(
        session_factory, "assistant", "confirmation.expire", "confirmation.amend"
    )
    # The owner's own notes wait for the owner's own yes (the judge reads a condition in words on
    # them), one of them in his name.
    await judged_for(session_factory, owner_chat.person, "note.leave")
    plain = await owner_chat.say_with_tool(
        "note_leave", {"recipient": dana, "text": "Hi"}, judge=ASK
    )
    in_his_name = await owner_chat.say_with_tool(
        "note_leave", {"recipient": dana, "text": "Hi", **FROM_ME}, judge=ASK
    )
    assert [plain.actions[0]["status"], in_his_name.actions[0]["status"]] == ["waiting"] * 2
    first, second = await waiting_requests(session_factory)
    assert (first.by_domo, second.by_domo) == (False, False)
    # One of them is a note in his name (the two were made in the same instant of the clock).
    assert {DescribedAction.from_json(c.action).also_domo for c in (first, second)} == {
        True,
        False,
    }
    await his_turn(
        chat_server,
        owner_chat,
        session_factory,
        expire(first.id),
        expire(second.id),
        amend(first.id, text="Bye"),
        amend(second.id, text="Bye"),
    )
    after = await requests_of(session_factory)
    assert {(c.id, c.status, c.arguments["text"]) for c in after} == {
        (first.id, "pending", "Hi"),
        (second.id, "pending", "Hi"),
    }
    assert await audit_of(session_factory, "confirmation.expired") == []


async def test_a_person_never_drops_a_request_of_his_nor_changes_it_unanswered(
    chat_server: ChatServer,
    owner_chat: ChatPilot,
    adult_chat: ChatPilot,
    session_factory,
    lock_access,
):
    # They answer it: yes, no, or "yes, but" (below); nothing else of theirs reaches it.
    asked = await his_waiting_note(
        chat_server, owner_chat, adult_chat, session_factory, lock_access
    )
    await owner_chat.say_with_tool("confirmation_expire", {"request_id": str(asked.id)})
    await owner_chat.say_with_tool(
        "confirmation_amend",
        {"request_id": str(asked.id), "arguments": {"text": "Bye"}, "ask_again": False},
    )
    [still] = await requests_of(session_factory)
    assert (still.status, still.arguments["text"]) == ("pending", "Hi")


# --- "yes, but": a person who answers a request of his changes it ---------------------------------


async def owner_says_yes_but(
    chat_server: ChatServer,
    owner_chat: ChatPilot,
    adult_chat: ChatPilot,
    session_factory,
    *,
    runs: bool,
) -> Confirmation:
    """His note to Dana ("Dinner at 20:00"), which he wants a yes for, waits for the owner's yes
    (the person of the turn it was made in); the owner, shown it, answers "yes, but at 22:30",
    which Domo applies (asking a yes of the change again unless ``runs``)."""
    asked = await his_note_he_asks_a_yes_of(
        chat_server, owner_chat, adult_chat, session_factory, "Dinner at 20:00"
    )
    shown = await owner_chat.say_with_tool("confirmation_remind", {"request_id": str(asked.id)})
    assert shown.pending_confirmation_id == asked.id
    script: list[Any] = ["change", amend(asked.id, text="Dinner at 22:30"), "Done."]
    if not runs:
        # He wants a yes for the change too.
        script.insert(1, ask_before("yes", "a late dinner"))
    owner_chat.use_model(FakeChatModel(tool_script=script, judge="do"))
    await owner_chat.say("oui, mais à 22:30")
    return asked


async def test_the_owner_s_yes_but_at_22_30_is_done_as_his(
    chat_server: ChatServer,
    owner_chat: ChatPilot,
    adult_chat: ChatPilot,
    session_factory,
    stored_notes,
):
    asked = await owner_says_yes_but(
        chat_server, owner_chat, adult_chat, session_factory, runs=True
    )
    # Their yes covers the change his judge lets go: the stored call ran with the new time.
    [done] = await requests_of(session_factory)
    assert done.id == asked.id
    assert (done.status, done.by_domo, done.decided_via, done.decided_by) == (
        "executed",
        True,
        "change",
        owner_chat.person.id,
    )
    assert done.amended_arguments is not None
    assert done.amended_arguments["text"] == "Dinner at 22:30"
    # Still his act: his note, decided as his.
    [note] = await stored_notes()
    assert (note.by_domo, note.author_id, note.text) == (True, None, "Dinner at 22:30")
    decided = await decisions_on(session_factory, "note.leave")
    assert {entry.by_domo for entry in decided} == {True}


async def test_a_change_he_wants_a_yes_for_is_asked_again_of_them(
    chat_server: ChatServer,
    owner_chat: ChatPilot,
    adult_chat: ChatPilot,
    session_factory,
    stored_notes,
):
    asked = await owner_says_yes_but(
        chat_server, owner_chat, adult_chat, session_factory, runs=False
    )
    # Nothing ran: a new request of his, with the change, waits for the owner again.
    assert await stored_notes() == []
    made = {c.id: c for c in await requests_of(session_factory)}
    before = made.pop(asked.id)
    [again] = made.values()
    assert (before.status, before.replaced_by) == ("replaced", again.id)
    assert (again.status, again.by_domo, again.concerned_id) == (
        "pending",
        True,
        owner_chat.person.id,
    )
    assert (again.arguments["text"], again.asked_by) == ("Dinner at 22:30", "domo")
    # Shown to the owner by this reply: their next words answer it.
    owner_chat.use_model(FakeChatModel(["Fine."]))
    await owner_chat.say("oui")
    [note] = await stored_notes()
    assert (note.by_domo, note.text) == (True, "Dinner at 22:30")


async def test_a_person_s_request_changed_in_a_turn_of_his_stays_theirs(
    owner_chat: ChatPilot,
    adult_chat: ChatPilot,
    session_factory,
    tool_context,
    monkeypatch,
):
    # Ledger line n3: whatever the turn, the change of someone's request is theirs (opened to him
    # by the grant he holds at the start: ruling R30).
    await judged_for(session_factory, owner_chat.person, "note.leave")
    dana = adult_chat.person.display_name
    reply = await owner_chat.say_with_tool(
        "note_leave", {"recipient": dana, "text": "Hi"}, judge=ASK
    )
    assert reply.actions[0]["status"] == "waiting"
    [asked] = await waiting_requests(session_factory)
    judged = judge_with(monkeypatch, DOUBT)
    alone = replace(
        tool_context,
        conversation_id=asked.conversation_id,
        on_his_own=True,
        policy=on_his_own_tables(tool_context.policy),
        change_grant=asked.id,
    )
    outcome, _, new = await amend_confirmation(
        session_factory=session_factory,
        confirmation_id=asked.id,
        new_arguments={"text": "Bye"},
        ask_again=True,
        ctx=alone,
        now=alone.clock(),
    )
    assert outcome == "asked_again"
    assert new is not None and not new.by_domo
    assert requester_of(new) == owner_chat.person.id
    # Whatever the judge read of it, it read it as the owner's.
    assert all(question.who.kind == "person" for question, _, _ in judged.asked)


async def test_a_note_in_his_name_changed_by_the_person_stays_theirs_and_his(
    owner_chat: ChatPilot,
    adult_chat: ChatPilot,
    session_factory,
    tool_context,
    monkeypatch,
):
    # Task 6's note in his name, waiting: the person's request, changed by them as theirs.
    await judged_for(session_factory, adult_chat.person, "note.leave")
    reply = await adult_chat.say_with_tool(
        "note_leave",
        {"recipient": owner_chat.person.display_name, "text": "Hi", **FROM_ME},
        judge=ASK,
    )
    assert reply.actions[0]["status"] == "waiting"
    [asked] = await waiting_requests(session_factory)
    assert requester_of(asked) == adult_chat.person.id
    dana = adult_chat.person
    judge_with(monkeypatch, DOUBT)
    theirs = replace(
        tool_context,
        actor=actor_of(dana),
        person=dana,
        conversation_id=asked.conversation_id,
        change_grant=asked.id,
    )
    outcome, _, new = await amend_confirmation(
        session_factory=session_factory,
        confirmation_id=asked.id,
        new_arguments={"text": "Bye"},
        ask_again=True,
        ctx=theirs,
        now=theirs.clock(),
    )
    assert outcome == "asked_again"
    assert new is not None and not new.by_domo
    assert (new.requester_id, DescribedAction.from_json(new.action).also_domo) == (dana.id, True)


@pytest.mark.parametrize("opened", [True, False], ids=["his_grant", "withdrawn"])
async def test_on_his_own_a_person_s_request_is_his_to_drop_only_by_a_grant(
    chat_server: ChatServer,
    owner_chat: ChatPilot,
    adult_chat: ChatPilot,
    session_factory,
    opened,
):
    # Ruling R30: a grant opens the person's requests to him on his own; he holds one at the start
    # (``access.bundles``), which the owner may take back.
    if not opened:
        await without_starting_grant(session_factory, "assistant", "confirmation.expire")
    await judged_for(session_factory, owner_chat.person, "note.leave")
    dana = adult_chat.person.display_name
    reply = await owner_chat.say_with_tool(
        "note_leave", {"recipient": dana, "text": "Hi"}, judge=ASK
    )
    assert reply.actions[0]["status"] == "waiting"
    [asked] = await waiting_requests(session_factory)
    await his_turn(chat_server, owner_chat, session_factory, expire(asked.id))
    [after] = await requests_of(session_factory)
    assert after.status == ("expired" if opened else "pending")


@pytest.mark.parametrize("opened", [True, False], ids=["his_grant", "withdrawn"])
async def test_on_his_own_a_person_s_request_is_his_to_change_only_by_a_grant(
    owner_chat: ChatPilot,
    adult_chat: ChatPilot,
    session_factory,
    tool_context,
    lock_access,
    monkeypatch,
    opened,
):
    # Ruling R30: Dana's note waits for the owner's yes; a turn of his in her conversation. He
    # holds a grant on her requests at the start, which the owner may take back.
    await lock_access("note.leave", person=adult_chat.person, ask_me_first=True)
    if not opened:
        await without_starting_grant(session_factory, "assistant", "confirmation.amend")
    reply = await adult_chat.say_with_tool(
        "note_leave",
        {"recipient": owner_chat.person.display_name, "text": "Hi", **FROM_ME},
        judge=ASK,
    )
    assert reply.actions[0]["status"] == "waiting"
    [asked] = await waiting_requests(session_factory)
    dana = adult_chat.person
    judge_with(monkeypatch, DOUBT)
    alone = replace(
        tool_context,
        actor=actor_of(dana),
        person=dana,
        conversation_id=asked.conversation_id,
        on_his_own=True,
        policy=on_his_own_tables(tool_context.policy),
    )
    change = amend_confirmation(
        session_factory=session_factory,
        confirmation_id=asked.id,
        new_arguments={"text": "Bye"},
        ask_again=False,
        ctx=alone,
        now=alone.clock(),
    )
    if not opened:
        with pytest.raises(InvalidArguments):
            await change
        [still] = await requests_of(session_factory)
        assert (still.status, still.arguments["text"]) == ("pending", "Hi")
        return
    outcome, _, new = await change
    assert outcome == "asked_again"
    # Still Dana's (her note in his name), never his alone.
    assert new is not None and (new.by_domo, new.requester_id) == (False, dana.id)


# --- the invariants hold on the two new paths -----------------------------------------------------


class TakeBackAt:
    """A test-only tool: take back, at a time (``at``, which changes nothing of whose thing it is),
    a device of the person its argument names (``device.remove`` with the fact ``person``)."""

    definition = ToolDefinition(
        name="take_back",
        description="Take back a device.",
        parameters={
            "type": "object",
            "properties": {"person": {"type": "string"}, "at": {"type": "string"}},
            "additionalProperties": False,
        },
    )
    action_type = "device.remove"

    async def describe(self, arguments: JsonObject, actor: Actor, ctx: Any) -> DescribedAction:
        return DescribedAction(
            connector="core",
            action_type=self.action_type,
            target="device:phone",
            effect="self_profile",
            destination="household",
            # As the real tool writes a fact of kind ``person``: ``person:<id>``.
            facts={"person": f"person:{arguments['person']}", "is_self": False},
        )

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        return ToolOutcome("done", {}, {"key": "action.card.done", "params": {}})


TAKE_BACK = {**TOOLS, "take_back": TakeBackAt()}


def take_back_at(person: Person, at: str = "20:00") -> ToolCall:
    return ToolCall("t", "take_back", json.dumps({"person": str(person.id), "at": at}))


async def his_take_back_waiting_for_dana(
    session_factory: Any, monkeypatch: pytest.MonkeyPatch, *, explicit: bool = False
) -> tuple[dict[str, Person], ToolContext, Confirmation]:
    """On his own, in Alex's conversation, he takes back Dana's device; his judge doubts it: it
    waits for Dana, in her conversation. ``explicit``: he asks a firm yes of it himself."""
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    judge_with(monkeypatch, DOUBT)
    ctx, reply_id, _ = await _turn(
        session_factory, people["Alex"], on_his_own=True, reply_message_id=None, registry=TAKE_BACK
    )
    if explicit:
        await handle_tool_call(
            ask_before("explicit_yes", "it is her phone"), ctx=ctx, reply_id=reply_id
        )
    await handle_tool_call(take_back_at(people["Dana"]), ctx=ctx, reply_id=reply_id)
    [request] = await _requests(session_factory)
    assert (request.by_domo, request.concerned_id) == (True, people["Dana"].id)
    return people, ctx, request


async def dana_says_yes_but(
    session_factory: Any, dana: Person, request: Confirmation, **changes: Any
) -> tuple[Any, Any, Any, ToolContext]:
    """Dana answers his request, in her conversation, with "yes, but" ``changes``."""
    ctx, reply_id, _ = await _turn(
        session_factory, dana, change_grant=request.id, registry=TAKE_BACK
    )
    ctx.domo_message_id = reply_id
    ctx.reply_message_id = None
    outcome, record, new = await amend_confirmation(
        session_factory=session_factory,
        confirmation_id=request.id,
        new_arguments=changes,
        ask_again=False,
        ctx=ctx,
        now=LIVE,
    )
    return outcome, record, new, ctx


def runs_seen(monkeypatch: pytest.MonkeyPatch) -> list[ToolContext]:
    """The contexts the requests' calls run in, from now on."""
    seen: list[ToolContext] = []
    run = service_module._run_and_settle

    async def running(*args: Any, **kwargs: Any) -> Any:
        seen.append(kwargs["ctx"])
        return await run(*args, **kwargs)

    monkeypatch.setattr(service_module, "_run_and_settle", running)
    return seen


async def test_the_concerned_person_s_yes_but_runs_his_request_in_the_turn_it_was_made_in(
    session_factory, monkeypatch
):
    people, alexs, request = await his_take_back_waiting_for_dana(session_factory, monkeypatch)
    alex, dana = people["Alex"], people["Dana"]
    judged: FakeJudge = judge_with(monkeypatch, Verdict("do"))
    seen = runs_seen(monkeypatch)
    outcome, record, done, _ = await dana_says_yes_but(session_factory, dana, request, at="22:30")
    assert outcome == "executed", record
    # Run where it was made, as Alex's turn of his own: never a turn of Alex's in Dana's.
    [ran] = seen
    assert (ran.conversation_id, ran.person.id, ran.on_his_own) == (
        alexs.conversation_id,
        alex.id,
        True,
    )
    assert done is not None and done.id == request.id
    [done] = await _requests(session_factory)
    assert (done.status, done.decided_by, done.decided_via) == ("executed", dana.id, "change")
    # Judged as his idea.
    question, _, _ = judged.asked[-1]
    assert question.who.kind == "assistant"


async def test_the_concerned_person_s_yes_but_he_doubts_goes_to_the_owner(
    session_factory, monkeypatch
):
    # Ledger R40: a change is decided by access as a new request, and the owner answers in the
    # place of a person access names.
    people, alexs, request = await his_take_back_waiting_for_dana(session_factory, monkeypatch)
    alex, dana = people["Alex"], people["Dana"]
    seen = runs_seen(monkeypatch)
    outcome, _, new, ctx = await dana_says_yes_but(session_factory, dana, request, at="22:30")
    assert outcome == "approver_changed"
    assert seen == []
    assert new is not None and new.id != request.id
    # His again; who answers is the code's: the owner, never Dana's yes alone now.
    assert (new.by_domo, new.requester_id) == (True, alex.id)
    assert (new.approver_kind, new.concerned_id) == ("owner", None)
    assert new.arguments["at"] == "22:30"
    assert may_decide(new, alex, LIVE) and not may_decide(new, dana, LIVE)
    async with session_factory() as reader:
        settings = await load_policy_settings(reader)
        listed = await pending_for(reader, dana.id, ctx.conversation_id, settings, LIVE)
        # Still made in Alex's turn: run and woken there.
        assert await conversation_made_in(reader, new) == alexs.conversation_id
    assert listed == []


async def test_a_yes_but_never_gives_the_explicit_yes_his_request_asked(
    session_factory, monkeypatch
):
    people, _, request = await his_take_back_waiting_for_dana(
        session_factory, monkeypatch, explicit=True
    )
    assert request.ask == "explicit_yes"
    judge_with(monkeypatch, Verdict("do"))
    seen = runs_seen(monkeypatch)
    outcome, _, new, _ = await dana_says_yes_but(
        session_factory, people["Dana"], request, at="22:30"
    )
    # Words never give an explicit yes: it waits for hers, explicitly, again.
    assert seen == []
    assert outcome == "asked_again"
    assert new is not None and new.ask == "explicit_yes"


async def test_a_yes_but_of_a_request_whose_turn_cannot_be_known_runs_nothing(
    session_factory, monkeypatch
):
    people, _, request = await his_take_back_waiting_for_dana(session_factory, monkeypatch)
    # Said to be made under a reply of Dana's own conversation: not the one who asked's (a request
    # made under no reply at all, as in a review, was made in theirs: ``test_concerned_person``).
    danas_reply = await _reply_in(
        session_factory, await _conversation_of(session_factory, people["Dana"])
    )
    async with session_factory() as writer:
        await writer.execute(
            update(Confirmation).where(Confirmation.id == request.id).values(message_id=danas_reply)
        )
        await writer.commit()
    judge_with(monkeypatch, Verdict("do"))
    seen = runs_seen(monkeypatch)
    with pytest.raises(InvalidArguments):
        await dana_says_yes_but(session_factory, people["Dana"], request, at="22:30")
    assert seen == []
    [still] = await _requests(session_factory)
    assert still.status == "pending"


async def his_idea_in_sam_s_turn(
    session_factory: Any, monkeypatch: pytest.MonkeyPatch
) -> tuple[dict[str, Person], ToolContext, Confirmation]:
    """Sam's turn: the assistant marks inviting Tom; his judge doubts it; it waits for the owner,
    Alex (an invitation is the house's)."""
    people = await _people(session_factory, ("Alex", "owner"), ("Sam", "guest"))
    judge_with(monkeypatch, DOUBT)
    ctx, reply_id, _ = await _turn(session_factory, people["Sam"])
    await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    await handle_tool_call(invite(his=True), ctx=ctx, reply_id=reply_id)
    [request] = await _requests(session_factory)
    assert (request.by_domo, request.approver_kind, request.concerned_id) == (True, "owner", None)
    return people, ctx, request


async def his_change_on_his_own(
    session_factory: Any, where: Person, request: Confirmation, **changes: Any
) -> ActionRecord:
    """A turn of his own in ``where``'s conversation, in which he changes ``request``."""
    his, his_reply, _ = await _turn(
        session_factory,
        where,
        on_his_own=True,
        reply_message_id=None,
        policy=on_his_own_tables(DEFAULT_POLICY),
    )
    his.domo_message_id = his_reply
    change = {"request_id": str(request.id), "arguments": changes, "ask_again": False}
    return await handle_tool_call(
        ToolCall("a", "confirmation_amend", json.dumps(change)), ctx=his, reply_id=his_reply
    )


async def test_his_change_of_an_idea_that_runs_runs_in_the_turn_it_was_born_in(
    session_factory, monkeypatch
):
    people, sams, request = await his_idea_in_sam_s_turn(session_factory, monkeypatch)
    judge_with(monkeypatch, Verdict("do"))
    seen = runs_seen(monkeypatch)
    # A turn of his own in Sam's conversation, where it waits (the owner answers it there).
    record = await his_change_on_his_own(session_factory, people["Sam"], request, guest_days=2)
    assert record.status == "done", record.model_result
    # Run in Sam's turn, as Sam's, never as a turn of his own.
    [ran] = seen
    assert (ran.conversation_id, ran.person.id, ran.on_his_own) == (
        sams.conversation_id,
        people["Sam"].id,
        False,
    )
    async with session_factory() as reader:
        [made] = await reader.scalars(select(Invitation))
        done = await reader.get(Confirmation, request.id)
    # The assistant's invitation (S-K): never Sam's, its link waiting for the owner.
    assert (made.created_by, made.by_domo, made.link_for_id) == (None, True, people["Alex"].id)
    assert done is not None and done.status == "executed"


async def test_his_change_of_an_idea_never_runs_past_a_lock_on_the_speaker(
    session_factory, monkeypatch, lock_access
):
    people, _, request = await his_idea_in_sam_s_turn(session_factory, monkeypatch)
    # Meanwhile the owner locks inviting for Sam, on purpose.
    await lock_access(
        "household.invite", person=people["Sam"], by=people["Alex"], reason="never let Sam invite"
    )
    judge_with(monkeypatch, Verdict("do"))
    seen = runs_seen(monkeypatch)
    record = await his_change_on_his_own(session_factory, people["Sam"], request, guest_days=2)
    assert (record.model_result["outcome"], record.model_result["reason"]) == (
        "refused",
        "not_allowed",
    )
    assert seen == []
    [still] = await _requests(session_factory)
    assert (still.status, still.arguments["guest_days"]) == ("pending", 1)
    async with session_factory() as reader:
        assert await reader.scalar(select(func.count()).select_from(Invitation)) == 0
