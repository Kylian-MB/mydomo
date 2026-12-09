"""Continuing a chain that stopped from the step that failed (spec 4.4, 4.7, 8.5; design of step 3,
part 3.8; ledger R33).

``chain_continue`` takes the rest of a chain up again: the step that failed, then the steps after
it, as they are or as Domo gives them (changed). The rest is planned again, each step through
level 0 (a step kept as it was asked for with the facts the chain remembers, any other with those
of now); a step level 0 refuses refuses it, with its number.

* The rest as it was, with nothing Domo asks more (``ask_before_acting``), runs under the yes
  already given, without a judge: that yes was given to those steps, even to the step that failed
  and may have acted (Domo, who reads that it may have, asks a new yes when he judges it needs one).
* A rest changed is decided as a new chain: the judge's ``do_not`` leaves it as it is, with its
  reason; let through with nothing asked, it runs under the same yes.
* Otherwise it waits for a new yes, on one card that replaces the chain, saying that the step
  that failed may already have been done when it may have acted.

The chat pilots talk with Domo on a live server (see ``chat_support.py``).
"""

import json
import uuid
from datetime import timedelta
from typing import Any

import anyio
import domo_core.confirmations.chain as chain_run
import domo_core.conversation.execution as execution
import pytest
from chat_support import ChatPilot, status_of
from domo_core.access.actor import Actor
from domo_core.access.grants import Bounds
from domo_core.access.models import AccessLock
from domo_core.actions.described import DescribedAction
from domo_core.confirmations.chain import (
    CHECK_FAILED,
    KNOWN_NOT_DONE,
    MAYBE_DONE,
    chain_report,
    failed_step_may_have_acted,
)
from domo_core.confirmations.models import Confirmation, ConfirmationStep
from domo_core.confirmations.store import confirmations_by_id
from domo_core.conversation.execution import JUDGE_REFUSED_DETAIL
from domo_core.household.models import Invitation
from domo_core.llm.types import JsonObject, ToolCall, ToolDefinition
from domo_core.tools.context import ToolContext, ToolOutcome
from domo_core.tools.registry import TOOLS
from domo_core.web.deps import get_tool_registry
from fakes import FakeChatModel
from sqlalchemy import select
from support_batch1 import ASK, IN_WORDS, judged_for
from support_batch2 import ask_before, changed_by, judge_cases, plain
from test_chain_run import CONTINUE, TOOL, chain, remove, steps_of_rows, stopped_chain


def call(tool: str, **arguments: Any) -> dict[str, Any]:
    """A step left of a chain, as Domo gives it to ``chain_continue``."""
    return {"tool": tool, "arguments": arguments}


def not_found(reply: Any) -> bool:
    """Whether ``chain_continue`` found no chain it may continue under that id."""
    return reply.actions == [{"tool": CONTINUE, "status": "invalid", "reason": "not_found"}]


class SlowStep:
    """A step of the type ``profile.rename`` that takes ``delay`` seconds (2 at first): Domo
    gives up on it before it ends when ``conversation.execution._TOOL_SECONDS`` is shorter, and
    whether it was done is then not known. ``started`` counts how many times it started."""

    definition = ToolDefinition(
        name="slow_step",
        description="A slow step.",
        parameters={"type": "object", "properties": {}, "additionalProperties": False},
    )
    action_type = "profile.rename"

    def __init__(self) -> None:
        self.started = 0
        self.delay = 2.0

    async def describe(self, arguments: JsonObject, actor: Actor, ctx: Any) -> DescribedAction:
        return DescribedAction(
            connector="core",
            action_type=self.action_type,
            target=f"person:{actor.person_id}",
            effect="self_profile",
            destination="household",
        )

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        self.started += 1
        await anyio.sleep(self.delay)
        return ToolOutcome("done", {}, {"key": "action.card.done", "params": {}})


async def a_step_that_timed_out(
    owner_chat: ChatPilot, lock_access: Any, monkeypatch: pytest.MonkeyPatch, *, last: bool = False
) -> tuple[uuid.UUID, SlowStep, AccessLock]:
    """The owner's chain [a slow step, a note for Alex] (or the other way round, the slow step
    ``last``), waiting for the owner's yes (a lock in words on the owner's renames sends them to
    the judge, who asks one); at the yes, Domo gives up on the slow step: the chain stops there,
    and whether the step was done is not known. The request, the slow step and that lock."""
    slow = SlowStep()
    registry = {**TOOLS, "slow_step": slow}
    owner_chat.app.dependency_overrides[get_tool_registry] = lambda: registry
    lock = await lock_access(
        "profile.rename", person=owner_chat.person, bounds=Bounds(words=IN_WORDS)
    )
    steps = [("slow_step", {}), ("note_leave", {"recipient": "Alex", "text": "x"})]
    reply = await owner_chat.say_with_tool(
        TOOL, chain(*(reversed(steps) if last else steps)), judge=ASK
    )
    cid = reply.pending_confirmation_id
    assert cid is not None
    with monkeypatch.context() as patched:
        patched.setattr(execution, "_TOOL_SECONDS", 0.2)
        assert (await owner_chat.confirm_last(reply)).status == "failed"
    return cid, slow, lock


def unknown_at(monkeypatch: pytest.MonkeyPatch, read: int) -> None:
    """The runner of a chain cannot read the one who asked at its ``read``-th reading (from 1):
    the step it was about to run stops the chain before it runs."""
    real = chain_run.read_the_person_again
    readings = 0

    async def reading(ctx: ToolContext) -> Any:
        nonlocal readings
        readings += 1
        return "unknown" if readings == read else await real(ctx)

    monkeypatch.setattr(chain_run, "read_the_person_again", reading)


async def alexs_invitation_held_back_by_a_lock(
    adult_chat: ChatPilot, owner_chat: ChatPilot, lock_access: Any, session_factory: Any
) -> tuple[uuid.UUID, AccessLock]:
    """Alex's chain [invite Jo, a note for the owner], which the judge asks a yes for; the owner
    keeps Alex from inviting before saying yes: the lock wins at the run, the invitation fails
    (known not to have acted) and the note is stopped. The request and that lock."""
    await judged_for(session_factory, adult_chat.person, "household.invite")
    reply = await adult_chat.say_with_tool(
        TOOL,
        chain(
            ("household_invite", {"display_name": "Jo", "role": "guest"}),
            ("note_leave", {"recipient": "Owner", "text": "x"}),
        ),
        judge=ASK,
    )
    cid = reply.pending_confirmation_id
    assert cid is not None
    lock = await lock_access("household.invite", person=adult_chat.person)
    assert status_of(await owner_chat.post(f"/confirmations/{cid}/approve")) == "failed"
    return cid, lock


# --- without a change, under the same yes ---------------------------------------------------------


async def test_chain_continue_reruns_a_step_a_lock_held_back_under_the_same_yes(
    adult_chat,
    owner_chat,
    lock_access,
    end_access,
    session_factory,
    stored_notes,
    count_invitations,
    confirmation_status,
    steps_rows,
):
    cid, lock = await alexs_invitation_held_back_by_a_lock(
        adult_chat, owner_chat, lock_access, session_factory
    )
    rows = await steps_rows(cid)
    assert steps_of_rows(rows) == [(0, "failed"), (1, "stopped")]
    assert rows[0].result is not None and rows[0].result["reason"] == "not_allowed"
    # The owner lifts the lock: the step that was held back runs first, under the yes given,
    # without the judge.
    await end_access(lock)
    judged = len(judge_cases(adult_chat.server))
    again = await adult_chat.say_with_tool(CONTINUE, {"request_id": str(cid)}, judge="do")
    assert again.actions == [{"tool": CONTINUE, "status": "done"}]
    assert judge_cases(adult_chat.server)[judged:] == []
    assert await confirmation_status(cid) == "executed"
    assert steps_of_rows(await steps_rows(cid)) == [(0, "done"), (1, "done")]
    assert await count_invitations() == 1
    assert [note.text for note in await stored_notes()] == ["x"]
    result = again.model_results[-1]
    assert [(step["step"], step["status"]) for step in result["steps"]] == [
        (1, "done"),
        (2, "done"),
    ]


async def test_a_lock_still_set_refuses_the_rest_at_the_continue(
    adult_chat, owner_chat, lock_access, session_factory, confirmation_status, count_invitations
):  # ledger R33: a lock set meanwhile wins
    cid, _ = await alexs_invitation_held_back_by_a_lock(
        adult_chat, owner_chat, lock_access, session_factory
    )
    refused = await adult_chat.say_with_tool(CONTINUE, {"request_id": str(cid)}, judge="do")
    assert refused.actions == [{"tool": CONTINUE, "status": "invalid", "reason": "invalid"}]
    assert refused.model_results[-1]["detail"].startswith("step 1: refused (")
    assert await confirmation_status(cid) == "failed"
    assert await count_invitations() == 0


async def test_a_continued_chain_whose_record_of_a_step_runs_out_of_time_is_not_known(
    adult_chat,
    owner_chat,
    lock_access,
    end_access,
    session_factory,
    confirmation_status,
    count_invitations,
    stored_notes,
    monkeypatch,
):
    # Taken up again under the same yes, the chain runs its steps, but writing that the last one
    # ran runs out of time (a machine that stalls longer than that): it may have run, and the
    # model is told so, never a bare failure.
    cid, lock = await alexs_invitation_held_back_by_a_lock(
        adult_chat, owner_chat, lock_access, session_factory
    )
    await end_access(lock)
    real_mark_step = chain_run.mark_step

    async def stalls_when_done(session, request_id, position, **kwargs):
        if kwargs.get("status") == "done" and position == 1:
            await anyio.sleep(30)
        return await real_mark_step(session, request_id, position, **kwargs)

    monkeypatch.setattr(chain_run, "_STORE_SECONDS", 0.5)
    monkeypatch.setattr(chain_run, "mark_step", stalls_when_done)
    again = await adult_chat.say_with_tool(CONTINUE, {"request_id": str(cid)}, judge="do")
    assert again.actions == [{"tool": CONTINUE, "status": "failed", "reason": "timeout"}]
    result = again.model_results[-1]
    assert (result["status"], result["reason"], result["outcome"]) == (
        "failed",
        "timeout",
        "unknown",
    )
    assert "may have happened" in result["detail"]
    assert await confirmation_status(cid) == "failed"
    assert await count_invitations() == 1
    assert [note.text for note in await stored_notes()] == ["x"]

    # Whether the note's step ran is not known: the chain is never taken up again, so the note
    # is never left twice.
    monkeypatch.setattr(chain_run, "mark_step", real_mark_step)
    once_more = await adult_chat.say_with_tool(CONTINUE, {"request_id": str(cid)}, judge="do")
    assert once_more.actions[-1]["status"] != "done", once_more.model_results
    assert [note.text for note in await stored_notes()] == ["x"]
    assert await count_invitations() == 1


@pytest.mark.parametrize("failing", [1, 2], ids=["first step", "last step"])
async def test_a_step_that_failed_before_running_is_rerun_under_the_same_yes(
    failing,
    owner_chat,
    adult_member,
    child_member,
    monkeypatch,
    session_factory,
    stored_notes,
    confirmation_status,
    steps_rows,
    person_row,
):
    await judged_for(session_factory, owner_chat.person, "household.change_role")
    reply = await owner_chat.say_with_tool(
        TOOL,
        chain(
            ("household_change_role", {"person": "Sam", "role": "adult"}),
            ("note_leave", {"recipient": "Alex", "text": "x"}),
        ),
        judge=ASK,
    )
    cid = reply.pending_confirmation_id
    unknown_at(monkeypatch, failing)
    assert (await owner_chat.confirm_last(reply)).status == "failed"
    rows = await steps_rows(cid)
    stopped_at = rows[failing - 1]
    assert stopped_at.status == "failed"
    assert stopped_at.result is not None and stopped_at.result["reason"] == CHECK_FAILED
    assert not failed_step_may_have_acted(stopped_at)
    if failing == 2:
        # The last step failed: no step is left after it, and it is taken up again all the same.
        assert steps_of_rows(rows) == [(0, "done"), (1, "failed")]
    again = await owner_chat.say_with_tool(CONTINUE, {"request_id": str(cid)}, judge="do")
    assert again.actions == [{"tool": CONTINUE, "status": "done"}]
    assert await confirmation_status(cid) == "executed"
    assert steps_of_rows(await steps_rows(cid)) == [(0, "done"), (1, "done")]
    assert (await person_row(child_member.person)).role == "adult"
    assert [note.text for note in await stored_notes()] == ["x"]


# --- a step that may have acted -------------------------------------------------------------------


def asks_a_yes_then_continues(request_id: uuid.UUID) -> FakeChatModel:
    """Domo, who reads that the step that failed may have acted, asks a yes before taking the
    chain ``request_id`` up again (``ask_before_acting``), then continues it."""
    return FakeChatModel(
        tool_script=[
            ask_before("yes", "it may have been done"),
            ToolCall("c1", CONTINUE, json.dumps({"request_id": str(request_id)})),
            "D'accord ?",
        ],
        judge="do",
    )


async def test_a_step_that_may_have_acted_runs_again_under_the_same_yes_when_domo_asks_nothing(
    owner_chat,
    adult_member,
    lock_access,
    monkeypatch,
    steps_rows,
    confirmation_status,
    stored_notes,
):  # ledger R33: the yes was given to these steps
    cid, slow, _ = await a_step_that_timed_out(owner_chat, lock_access, monkeypatch)
    rows = await steps_rows(cid)
    assert steps_of_rows(rows) == [(0, "failed"), (1, "stopped")]
    assert rows[0].result is not None and rows[0].result["reason"] == "timeout"
    assert failed_step_may_have_acted(rows[0])

    slow.delay = 0
    judged = len(judge_cases(owner_chat.server))
    continued = await owner_chat.say_with_tool(CONTINUE, {"request_id": str(cid)}, judge="do")
    # No judge, no new request: the rest runs under the yes given.
    assert judge_cases(owner_chat.server)[judged:] == []
    assert continued.pending_confirmation_id == cid
    assert await confirmation_status(cid) == "executed"
    assert steps_of_rows(await steps_rows(cid)) == [(0, "done"), (1, "done")]
    assert slow.started == 2 and [note.text for note in await stored_notes()] == ["x"]


async def test_domo_who_asks_a_yes_for_a_step_that_may_have_acted_gets_a_card_saying_maybe_done(
    owner_chat,
    adult_member,
    lock_access,
    monkeypatch,
    steps_rows,
    confirmation_status,
    confirmation_ask,
    stored_notes,
):
    cid, slow, _ = await a_step_that_timed_out(owner_chat, lock_access, monkeypatch)
    owner_chat.use_model(asks_a_yes_then_continues(cid))
    continued = await owner_chat.say("reprends-la")
    result = continued.model_results[-1]
    assert (result["status"], result["chain"], result["maybe_done"], result["steps"]) == (
        "done",
        "waiting_for_confirmation",
        True,
        2,
    )
    assert result["by"] == "you"
    new = uuid.UUID(result["request_id"])
    assert continued.pending_confirmation_id == new
    assert await confirmation_status(cid) == "replaced"
    assert await confirmation_status(new) == "pending"
    assert await confirmation_ask(new) == ("yes", "domo", "it may have been done")
    # Nothing ran again: the new card says the step may already have been done.
    assert slow.started == 1 and await stored_notes() == []
    assert "data-maybe-done" in continued.cards_html
    assert "May already have been done" in continued.cards_html
    new_rows = await steps_rows(new)
    assert steps_of_rows(new_rows) == [(0, "planned"), (1, "planned")]
    assert new_rows[0].result == {MAYBE_DONE: True} and new_rows[1].result is None

    # Only the person's new yes runs it again.
    slow.delay = 0
    assert (await owner_chat.confirm_last(continued)).status == "executed"
    assert slow.started == 2
    assert [note.text for note in await stored_notes()] == ["x"]


async def test_what_domo_reads_says_whether_the_failed_step_may_have_acted(
    owner_chat, adult_member, child_member, lock_access, monkeypatch, session_factory
):
    timed_out, _, _ = await a_step_that_timed_out(owner_chat, lock_access, monkeypatch)
    refused, _ = await stopped_chain(owner_chat, adult_member.person)
    async with session_factory() as reader:
        found = await confirmations_by_id(reader, [timed_out, refused])
        after_a_timeout = await chain_report(reader, found[timed_out])
        after_a_refusal = await chain_report(reader, found[refused])
    assert after_a_timeout is not None and after_a_refusal is not None
    assert (after_a_timeout.failed_reason, after_a_timeout.failed_may_have_acted) == (
        "timeout",
        True,
    )
    assert (after_a_refusal.failed_reason, after_a_refusal.failed_may_have_acted) == (
        "no_longer_possible",
        False,
    )
    assert after_a_timeout.can_continue and after_a_refusal.can_continue


async def test_a_last_step_that_may_have_acted_is_taken_up_again_with_the_new_yes_domo_asks(
    owner_chat, adult_member, lock_access, monkeypatch, steps_rows, stored_notes, session_factory
):
    cid, slow, _ = await a_step_that_timed_out(owner_chat, lock_access, monkeypatch, last=True)
    rows = await steps_rows(cid)
    # The last step timed out: no step is left after it.
    assert steps_of_rows(rows) == [(0, "done"), (1, "failed")]
    async with session_factory() as reader:
        report = await chain_report(reader, (await confirmations_by_id(reader, [cid]))[cid])
    assert report is not None and report.can_continue and report.failed_may_have_acted

    owner_chat.use_model(asks_a_yes_then_continues(cid))
    continued = await owner_chat.say("reprends-la")
    result = continued.model_results[-1]
    assert (result["chain"], result["maybe_done"], result["steps"]) == (
        "waiting_for_confirmation",
        True,
        1,
    )
    new_rows = await steps_rows(uuid.UUID(result["request_id"]))
    assert steps_of_rows(new_rows) == [(0, "done"), (1, "planned")]
    assert new_rows[1].result == {MAYBE_DONE: True}
    assert slow.started == 1
    slow.delay = 0
    assert (await owner_chat.confirm_last(continued)).status == "executed"
    assert slow.started == 2 and len(await stored_notes()) == 1


async def test_a_rest_given_again_as_it_was_runs_under_the_same_yes(
    owner_chat, adult_member, lock_access, monkeypatch, confirmation_status, stored_notes
):
    cid, slow, _ = await a_step_that_timed_out(owner_chat, lock_access, monkeypatch)
    slow.delay = 0
    # Domo gives the steps left, unchanged: it is the rest as it was, the judge is not asked.
    continued = await owner_chat.say_with_tool(
        CONTINUE,
        {
            "request_id": str(cid),
            "steps": [call("slow_step"), call("note_leave", recipient="Alex", text="x")],
        },
        judge=ASK,
    )
    assert continued.pending_confirmation_id == cid
    assert await confirmation_status(cid) == "executed"
    assert slow.started == 2 and [note.text for note in await stored_notes()] == ["x"]


def a_failed_row(result: JsonObject | None) -> ConfirmationStep:
    return ConfirmationStep(
        confirmation_id=uuid.uuid4(),
        position=0,
        tool_name="note_leave",
        action_type="note.leave",
        arguments={},
        status="failed",
        result=result,
    )


def test_a_failed_step_may_have_acted_unless_it_is_known_not_to():
    for reason in KNOWN_NOT_DONE:
        assert not failed_step_may_have_acted(a_failed_row({"key": "k", "reason": reason}))
    # A tool that failed or took too long, or a step whose reason is not known.
    for result in ({"reason": "failed"}, {"reason": "timeout"}, {"key": "k"}, None):
        assert failed_step_may_have_acted(a_failed_row(result))
    assert failed_step_may_have_acted(a_failed_row({"reason": ["not_allowed"]}))
    done = a_failed_row({"reason": "timeout"})
    done.status = "done"
    assert not failed_step_may_have_acted(done)
    assert {"check_failed", "no_longer_possible", "not_allowed", "invalid"} <= KNOWN_NOT_DONE
    assert "failed" not in KNOWN_NOT_DONE and "timeout" not in KNOWN_NOT_DONE


# --- with a change --------------------------------------------------------------------------------

A_CHILD_INVITES = "ask: a child invites"


async def sams_invitation_stopped_at_alexs_yes(
    child_chat: ChatPilot, adult_chat: ChatPilot, monkeypatch: pytest.MonkeyPatch, tom: JsonObject
) -> uuid.UUID:
    """Sam's chain [invite Tom, a note for the owner], which the judge asks an adult's yes for;
    Alex says yes with the button, and the chain stops before its first step runs."""
    reply = await child_chat.say_with_tool(
        TOOL,
        chain(("household_invite", tom), ("note_leave", {"recipient": "Owner", "text": "x"})),
        judge=A_CHILD_INVITES,
    )
    cid = reply.pending_confirmation_id
    assert cid is not None
    with monkeypatch.context() as patched:
        unknown_at(patched, 1)
        answer = await adult_chat.post(f"/confirmations/{cid}/approve")
    assert status_of(answer) == "failed"
    return cid


async def test_a_childs_chain_taken_up_again_is_changed_by_the_child_not_by_the_adult(
    child_chat, adult_chat, owner_member, monkeypatch, confirmation_status
):  # final review M3
    tom = {"display_name": "Tom", "role": "guest", "guest_days": 7}
    cid = await sams_invitation_stopped_at_alexs_yes(child_chat, adult_chat, monkeypatch, tom)
    # Sam's Domo takes it up again, changed: a new request, which waits for an adult again.
    continued = await child_chat.say_with_tool(
        CONTINUE,
        {
            "request_id": str(cid),
            "steps": [
                call("household_invite", **{**tom, "guest_days": 3}),
                call("note_leave", recipient="Owner", text="x"),
            ],
        },
        judge=A_CHILD_INVITES,
    )
    new = uuid.UUID(continued.model_results[-1]["request_id"])
    assert await confirmation_status(new) == "pending"
    # Sam changed it, not Alex, whose yes was to the chain before.
    sams_page = plain((await child_chat.get("/chat")).text)
    assert changed_by("confirmation.changed") in sams_page
    assert changed_by("confirmation.changed.by_adult") not in sams_page
    approvals = plain((await adult_chat.get("/approvals")).text)
    assert changed_by("confirmation.changed.by_requester") in approvals
    assert changed_by("confirmation.changed.by_adult") not in approvals


async def test_a_childs_changed_rest_the_judge_asks_a_yes_for_never_runs_on_the_adults_yes(
    child_chat, adult_chat, owner_member, monkeypatch, confirmation_status
):
    """Alex's yes to Sam's chain was given to its steps, not to others: the rest Sam's Domo
    changes, which the judge asks an adult's yes for, is a new request for an adult."""
    tom = {"display_name": "Tom", "role": "guest", "guest_days": 7}
    cid = await sams_invitation_stopped_at_alexs_yes(child_chat, adult_chat, monkeypatch, tom)
    continued = await child_chat.say_with_tool(
        CONTINUE,
        {
            "request_id": str(cid),
            "steps": [
                call("household_invite", **{**tom, "guest_days": 3}),
                call("note_leave", recipient="Owner", text="x"),
            ],
        },
        judge="ask: three days now",
    )
    result = continued.model_results[-1]
    assert "request_id" in result, result
    new = uuid.UUID(result["request_id"])
    assert await confirmation_status(new) == "pending"
    async with child_chat.server.session_factory() as reader:
        made = list(
            await reader.scalars(select(Invitation).where(Invitation.display_name == "Tom"))
        )
    assert made == []


async def test_chain_continue_with_changed_steps_asks_the_person_again(
    owner_chat,
    adult_member,
    invite_for_test,
    confirmation_status,
    count_invitations,
    stored_notes,
    steps_rows,
    session_factory,
):  # spec 8.5
    await judged_for(session_factory, owner_chat.person, "household.invite")
    reply = await owner_chat.say_with_tool(
        TOOL,
        chain(
            ("household_invite", {"display_name": "Paul", "role": "adult"}),
            ("note_leave", {"recipient": "Alex", "text": "x"}),
        ),
        judge=ASK,
    )
    cid = reply.pending_confirmation_id
    await invite_for_test("Paul", "adult")  # the name is taken meanwhile
    assert (await owner_chat.confirm_last(reply)).status == "failed"
    rows = await steps_rows(cid)
    assert rows[0].result is not None and rows[0].result["reason"] == "no_longer_possible"

    continued = await owner_chat.say_with_tool(
        CONTINUE,
        {
            "request_id": str(cid),
            "steps": [
                call("household_invite", display_name="Paul B", role="adult"),
                call("note_leave", recipient="Alex", text="x"),
            ],
        },
        judge=ASK,
    )
    result = continued.model_results[-1]
    assert (result["chain"], result["maybe_done"], result["steps"]) == (
        "waiting_for_confirmation",
        False,
        2,
    )
    new = uuid.UUID(result["request_id"])
    assert continued.pending_confirmation_id == new
    assert await confirmation_status(cid) == "replaced"
    # The changed step is read with the facts of now, the step kept with the request's.
    assert [(row.status, row.with_basis) for row in await steps_rows(new)] == [
        ("planned", False),
        ("planned", True),
    ]
    assert await count_invitations() == 1 and await stored_notes() == []
    async with session_factory() as reader:
        replaced_by = (
            await reader.execute(select(Confirmation.replaced_by).where(Confirmation.id == cid))
        ).scalar_one()
    assert replaced_by == new

    assert (await owner_chat.confirm_last(continued)).status == "executed"
    async with session_factory() as reader:
        found = await reader.execute(
            select(Invitation.display_name).where(Invitation.cancelled_at.is_(None))
        )
        names = sorted(found.scalars())
    assert names == ["Paul", "Paul B"]
    assert [note.text for note in await stored_notes()] == ["x"]


async def changed_to_another_note(
    owner_chat: ChatPilot, sam: Any, judge: str = ASK
) -> tuple[uuid.UUID, Any]:
    """The owner's chain [Sam an adult, a note for Sam], which the judge asks a yes for (the
    owner's changes of roles and notes go to the judge); Sam is removed before the yes, so it
    stops at once; Domo continues it changed to a note for Alex, and the judge says ``judge``.
    The request, and the reply of the continue."""
    session_factory = owner_chat.server.session_factory
    await judged_for(session_factory, owner_chat.person, "household.change_role", "note.leave")
    reply = await owner_chat.say_with_tool(
        TOOL,
        chain(
            ("household_change_role", {"person": "Sam", "role": "adult"}),
            ("note_leave", {"recipient": "Sam", "text": "x"}),
        ),
        judge=ASK,
    )
    cid = reply.pending_confirmation_id
    assert cid is not None
    await remove(session_factory, sam, owner_chat.clock)
    assert (await owner_chat.confirm_last(reply)).status == "failed"
    continued = await owner_chat.say_with_tool(
        CONTINUE,
        {"request_id": str(cid), "steps": [call("note_leave", recipient="Alex", text="x")]},
        judge=judge,
    )
    return cid, continued


async def test_a_changed_rest_the_judge_lets_through_runs_under_the_same_yes(
    owner_chat, child_member, adult_member, stored_notes, confirmation_status
):
    cid, continued = await changed_to_another_note(owner_chat, child_member.person, judge="do")
    assert continued.pending_confirmation_id == cid
    assert await confirmation_status(cid) == "executed"
    assert [note.text for note in await stored_notes()] == ["x"]


async def test_a_changed_rest_the_judge_asks_a_yes_for_is_a_new_request(
    owner_chat, child_member, adult_member, stored_notes, confirmation_status, confirmation_ask
):
    cid, continued = await changed_to_another_note(
        owner_chat, child_member.person, judge="ask: a new note"
    )
    result = continued.model_results[-1]
    assert (result["chain"], result["by"]) == ("waiting_for_confirmation", "you")
    assert (result["asked_by"], result["why"]) == ("judge", "a new note")
    assert await stored_notes() == []
    assert await confirmation_status(cid) == "replaced"
    new = result["request_id"]
    assert await confirmation_status(new) == "pending"
    assert await confirmation_ask(new) == ("yes", "judge", "a new note")


async def test_a_changed_rest_after_a_step_that_may_have_acted_says_maybe_done_on_its_new_card(
    owner_chat, adult_member, lock_access, monkeypatch, steps_rows, confirmation_ask, stored_notes
):
    cid, slow, _ = await a_step_that_timed_out(owner_chat, lock_access, monkeypatch)
    # The slow step kept as it was, the note changed: the judge reads the rest and asks a yes.
    continued = await owner_chat.say_with_tool(
        CONTINUE,
        {
            "request_id": str(cid),
            "steps": [call("slow_step"), call("note_leave", recipient="Alex", text="y")],
        },
        judge="ask: check first",
    )
    result = continued.model_results[-1]
    assert (result["chain"], result["maybe_done"]) == ("waiting_for_confirmation", True)
    assert (result["asked_by"], result["why"]) == ("judge", "check first")
    new = uuid.UUID(result["request_id"])
    assert await confirmation_ask(new) == ("yes", "judge", "check first")
    new_rows = await steps_rows(new)
    assert new_rows[0].result == {MAYBE_DONE: True}
    assert "May already have been done" in continued.cards_html
    assert slow.started == 1 and await stored_notes() == []


async def test_a_changed_rest_the_judge_refuses_leaves_the_chain_as_it_is(
    owner_chat, adult_member, lock_access, monkeypatch, confirmation_status, last_audit_entry
):  # spec 4.6
    cid, slow, _ = await a_step_that_timed_out(owner_chat, lock_access, monkeypatch)
    refused = await owner_chat.say_with_tool(
        CONTINUE,
        {
            "request_id": str(cid),
            "steps": [call("slow_step"), call("note_leave", recipient="Alex", text="y")],
        },
        judge="do_not: it may have been done",
    )
    assert refused.model_results[-1] == {
        "status": "done",
        "chain": "not_continued",
        "reason": "judge",
        "why": "it may have been done",
        "detail": JUDGE_REFUSED_DETAIL,
    }
    assert await confirmation_status(cid) == "failed"
    assert slow.started == 1
    entry = await last_audit_entry("judge.verdict")
    assert entry.details["verdict"] == "do_not"


async def stopped_at_its_note(
    pilot: ChatPilot, monkeypatch: pytest.MonkeyPatch, names: tuple[str, str]
) -> uuid.UUID:
    """The pilot's chain [invite the first name, a note for Alex, invite the second], which the
    judge asks a yes for (the pilot's invitations go to the judge), said yes to with the button;
    the note stops it before it runs (the person cannot be read then): the first invitation is
    done, the note failed (known not to have acted), the second stopped."""
    first, second = names
    await judged_for(pilot.server.session_factory, pilot.person, "household.invite")
    reply = await pilot.say_with_tool(
        TOOL,
        chain(
            ("household_invite", {"display_name": first, "role": "guest"}),
            ("note_leave", {"recipient": "Alex", "text": "x"}),
            ("household_invite", {"display_name": second, "role": "guest"}),
        ),
        judge=ASK,
    )
    cid = reply.pending_confirmation_id
    assert cid is not None
    with monkeypatch.context() as patched:
        unknown_at(patched, 2)
        assert (await pilot.confirm_last(reply)).status == "failed"
    return cid


async def test_a_lock_set_after_the_yes_refuses_the_rest_at_the_continue(
    owner_chat,
    adult_member,
    lock_access,
    monkeypatch,
    steps_rows,
    confirmation_status,
    count_invitations,
):  # ledger R33: a lock set meanwhile wins
    first = await stopped_at_its_note(owner_chat, monkeypatch, ("Jo", "Lou"))
    assert steps_of_rows(await steps_rows(first)) == [(0, "done"), (1, "failed"), (2, "stopped")]
    assert await count_invitations() == 1
    await lock_access("household.invite", person=owner_chat.person)
    refused = await owner_chat.say_with_tool(CONTINUE, {"request_id": str(first)}, judge="do")
    assert refused.actions == [{"tool": CONTINUE, "status": "invalid", "reason": "invalid"}]
    assert refused.model_results[-1]["detail"].startswith("step 3: refused (")
    assert await confirmation_status(first) == "failed"
    assert await count_invitations() == 1


async def test_domo_may_ask_more_to_take_a_chain_up_again(
    owner_chat, adult_member, monkeypatch, confirmation_ask, count_invitations
):  # F15: what Domo asks more reaches what chain_continue carries
    first = await stopped_at_its_note(owner_chat, monkeypatch, ("Jo", "Lou"))
    owner_chat.use_model(
        FakeChatModel(
            tool_script=[
                ask_before("yes", "a while ago"),
                ToolCall("c1", CONTINUE, json.dumps({"request_id": str(first)})),
                "D'accord ?",
            ],
            judge="do",
        )
    )
    reply = await owner_chat.say("reprends-la")
    result = reply.model_results[-1]
    assert result["chain"] == "waiting_for_confirmation"
    assert await confirmation_ask(result["request_id"]) == ("yes", "domo", "a while ago")
    assert await count_invitations() == 1


async def test_the_rest_of_a_childs_chain_runs_under_the_adults_yes_or_as_the_childs_own(
    child_chat,
    adult_chat,
    owner_member,
    monkeypatch,
    session_factory,
    confirmation_status,
    count_invitations,
    stored_notes,
):  # spec 5.5.1

    async def stopped(text: str, name: str) -> uuid.UUID:
        """Sam's chain [a note for the owner, invite ``name``], to which Alex said yes; the note
        stops it before it runs."""
        reply = await child_chat.say_with_tool(
            TOOL,
            chain(
                ("note_leave", {"recipient": "Owner", "text": text}),
                ("household_invite", {"display_name": name, "role": "guest"}),
            ),
            judge=A_CHILD_INVITES,
        )
        cid = reply.pending_confirmation_id
        assert cid is not None
        with monkeypatch.context() as patched:
            unknown_at(patched, 1)
            assert status_of(await adult_chat.post(f"/confirmations/{cid}/approve")) == "failed"
        return cid

    # Alex said yes: the rest as it was runs under that yes.
    first = await stopped("a", "Tom")
    again = await child_chat.say_with_tool(CONTINUE, {"request_id": str(first)}, judge="do")
    assert again.pending_confirmation_id == first
    assert await confirmation_status(first) == "executed"
    assert await count_invitations() == 1
    # Alex left: what is left, a note, is Sam's own and runs under the same yes.
    second = await stopped("b", "Lou")
    await remove(session_factory, adult_chat.person, child_chat.clock)
    free = await child_chat.say_with_tool(
        CONTINUE,
        {"request_id": str(second), "steps": [call("note_leave", recipient="Owner", text="b")]},
        judge="do",
    )
    assert free.pending_confirmation_id == second
    assert await confirmation_status(second) == "executed"
    assert sorted(note.text for note in await stored_notes()) == ["a", "b"]
    assert await count_invitations() == 1


async def test_a_changed_rest_is_read_with_the_facts_of_now_and_a_kept_step_with_the_requests(
    owner_chat,
    adult_member,
    invite_for_test,
    steps_rows,
    person_row,
    current_settings,
    confirmation_status,
    session_factory,
):
    await judged_for(session_factory, owner_chat.person, "household.transfer_ownership")
    reply = await owner_chat.say_with_tool(
        TOOL,
        chain(
            ("household_transfer_ownership", {"person": "Alex"}),
            ("household_invite", {"display_name": "Jo", "role": "adult"}),
            ("policy_update", {"key": "confirmation_max_lifetime_hours", "value": 48}),
        ),
        judge=ASK,
    )
    cid = reply.pending_confirmation_id
    await invite_for_test("Jo", "adult")  # the name is taken meanwhile
    assert (await owner_chat.confirm_last(reply)).status == "failed"
    assert steps_of_rows(await steps_rows(cid)) == [(0, "done"), (1, "failed"), (2, "stopped")]
    assert (await person_row(owner_chat.person)).role == "adult"
    rule = call("policy_update", key="confirmation_max_lifetime_hours", value=48)

    # Kept as it was asked for, the change of the rules keeps the facts of the request (the
    # owner's); an added note is read with those of now (an adult's own note): let through, the
    # changed rest runs under the same yes.
    continued = await owner_chat.say_with_tool(
        CONTINUE,
        {"request_id": str(cid), "steps": [call("note_leave", recipient="Alex", text="x"), rule]},
        judge="do",
    )
    assert continued.pending_confirmation_id == cid
    assert await confirmation_status(cid) == "executed"
    assert [(row.status, row.with_basis) for row in await steps_rows(cid)] == [
        ("done", True),
        ("done", False),
        ("done", True),
    ]
    assert (await current_settings()).max_lifetime == timedelta(hours=48)


async def test_a_replaced_chain_cannot_be_continued_twice(
    owner_chat, child_member, adult_member, stored_notes
):
    cid, _ = await changed_to_another_note(owner_chat, child_member.person)
    for arguments in (
        {"request_id": str(cid)},
        {"request_id": str(cid), "steps": [call("note_leave", recipient="Alex", text="x")]},
    ):
        assert not_found(await owner_chat.say_with_tool(CONTINUE, arguments))
    assert await stored_notes() == []


@pytest.mark.parametrize(
    "arguments",
    [
        {"steps": []},
        {"request_id": "x", "other": 1},
        {"request_id": str(uuid.uuid4()), "steps": "all"},
        {"request_id": str(uuid.uuid4()), "steps": [{"tool": "note_leave"}]},
        {"request_id": str(uuid.uuid4()), "steps": [call(TOOL, steps=[])]},
    ],
)
async def test_chain_continue_reads_its_arguments(arguments, owner_chat):
    reply = await owner_chat.say_with_tool(CONTINUE, arguments)
    assert reply.actions == [{"tool": CONTINUE, "status": "invalid", "reason": "invalid"}]
