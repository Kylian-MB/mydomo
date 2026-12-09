"""Whose a chain's request is (spec 4.3, JDG-9, design of step 3, part 3.8).

A chain is decided once, when it is planned: level 0 reads every step, and the judge the whole of
it when a step has no rule. What waits for a yes then is a request of the chain; at its run, only
the base and the locks hold a step back (``access.again.held_back``): no step waits for another
approver then. The request a chain leaves is the assistant's exactly when the action that shows it
is: in a turn he acts in on his own."""

import json
import uuid
from typing import Any

from access_support import judge_with
from domo_core.access import grants as access_grants
from domo_core.access.decide import Verdict
from domo_core.access.grants import Bounds, On
from domo_core.accounts.actors import actor_of
from domo_core.actions.catalog import DEFAULT_POLICY
from domo_core.chat.models import Message
from domo_core.confirmations.models import Confirmation
from domo_core.conversation.execution import handle_tool_call
from domo_core.llm.types import ToolCall
from domo_core.tools.context import ToolContext, judged_actor_of
from domo_core.tools.registry import TOOLS
from sqlalchemy import select
from support_batch1 import IN_WORDS, judged_for
from test_chain_plan import chain

TOOL = "do_in_order"


def note(text: str, recipient: str = "Owner") -> tuple[Any, ...]:
    return ("note_leave", {"recipient": recipient, "text": text})


async def request_row(session_factory: Any, cid: uuid.UUID) -> Confirmation:
    async with session_factory() as reader:
        return (
            await reader.execute(select(Confirmation).where(Confirmation.id == cid))
        ).scalar_one()


async def test_a_chain_in_a_turn_of_his_own_leaves_a_request_of_his(
    owner_chat, adult_member, session_factory, monkeypatch
):  # the request is his exactly when the action that shows it is (judged as the assistant)
    owner = owner_chat.person
    # The chain goes to the judge (a condition in words on its note, for the owner and for the
    # assistant), which asks a yes.
    judge_with(monkeypatch, Verdict("ask", reason="a yes first"))
    await judged_for(session_factory, owner, "note.leave")
    async with session_factory() as writer:
        await access_grants.set_lock(
            writer,
            actor_of(owner),
            On("assistant"),
            "type",
            "note.leave",
            "a lock of the test",
            Bounds(words=IN_WORDS),
        )
        await writer.commit()
    said = await owner_chat.say("Bonjour")
    async with session_factory() as reader:
        conversation_id = await reader.scalar(
            select(Message.conversation_id).where(Message.id == said.message_id)
        )
    assert conversation_id is not None
    tool = TOOLS[TOOL]
    for on_his_own in (True, False):
        ctx = ToolContext(
            session_factory=session_factory,
            actor=actor_of(owner),
            person=owner,
            conversation_id=conversation_id,
            origin=owner_chat.server.base_url,
            gatekeeper=None,  # type: ignore[arg-type]
            clock=owner_chat.clock,
            registry=TOOLS,
            policy=DEFAULT_POLICY,
            reply_message_id=None,
            domo_message_id=said.message_id,
            on_his_own=on_his_own,
        )
        call = ToolCall("c", TOOL, json.dumps(chain(note("a", "Alex"))))
        record = await handle_tool_call(call, ctx=ctx, reply_id=said.message_id)
        assert record.confirmation_id is not None, record
        c = await request_row(session_factory, record.confirmation_id)
        assert c.by_domo is on_his_own
        assert c.by_domo == (judged_actor_of(tool, ctx).subject == "domo")
