"""Helpers of the third batch of the rewritten tests of access (step 3), copied from test modules
that another batch rewrites at the same time: a module here imports none of them, so each runs
whatever state the others are in."""

import uuid
from typing import Any

import pytest
from access_support import invite, judge_with, people_of, requests_of, turn_of
from domo_core.access.decide import Verdict
from domo_core.accounts.models import Person
from domo_core.chat.models import Conversation, Message
from domo_core.confirmations.models import Confirmation
from domo_core.conversation.execution import handle_tool_call
from domo_core.llm.models import Provider
from domo_core.tools.context import ToolContext
from sqlalchemy import select


async def all_keys(chat) -> list[Provider]:
    """Every key of the household (committed), oldest first (as ``test_key_tools.all_keys``)."""
    async with chat.server.session_factory() as reader:
        found = await reader.execute(select(Provider).order_by(Provider.created_at, Provider.id))
        return list(found.scalars().all())


async def danas_invite_waiting_for_alex(
    session_factory: Any, monkeypatch: pytest.MonkeyPatch
) -> tuple[dict[str, Person], ToolContext, Confirmation]:
    """A turn the assistant began for Dana: her invitation (no mark), which the judge doubts,
    waits for Alex, the house's owner (as ``test_concerned_person`` had it before step 3)."""
    # Dana holds no grant to invite: the judge weighs it (a grant would let it go at once).
    people = await people_of(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    judge_with(monkeypatch, Verdict("ask", reason="I am not sure of it"))
    ctx, reply_id, _ = await turn_of(
        session_factory, people["Dana"], turn_reason="her plan is due", reply_message_id=None
    )
    await handle_tool_call(invite(), ctx=ctx, reply_id=reply_id)
    [request] = await requests_of(session_factory)
    return people, ctx, request


# Something worth keeping in memory (as ``test_memory_tools.BOILER``).
BOILER = {
    "content": "The boiler is noisy in the morning.",
    "subject": "the boiler",
    "kind": "fact",
    "private": False,
    "core": False,
}


async def reply_in(session_factory: Any, conversation: Conversation) -> uuid.UUID:
    """An empty reply of the assistant in a conversation, for a turn that answers in it.

    The shared helpers of test_concerned_person no longer carry it, so this batch keeps its own.
    """
    async with session_factory() as writer:
        reply = Message(
            conversation_id=conversation.id,
            role="assistant",
            content="",
            status="complete",
            provenance="model",
        )
        writer.add(reply)
        await writer.commit()
        return reply.id
