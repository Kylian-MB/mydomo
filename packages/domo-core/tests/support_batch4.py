"""What the fourth batch of rewritten test modules shares for step 3 (natural access), beside
``access_support`` and the other batches' helpers.

``decide`` and ``waiting_requests`` are what ``test_notes_of_domo`` gave before its rewrite: a yes
(or a no) said by the button outside a turn, and the requests that wait.
"""

from typing import Any

from chat_support import ChatServer
from domo_core.accounts.models import Person
from domo_core.channels.turns import app_turn_deps
from domo_core.confirmations.models import Confirmation
from domo_core.confirmations.service import decide_confirmation
from domo_core.conversation.prepare import made_tool_deps
from domo_core.tools.registry import TOOLS
from sqlalchemy import select
from support_batch1 import policy_of
from test_madetools_yes import deciders


async def decide(
    chat_server: ChatServer,
    session_factory: Any,
    tool_context: Any,
    c: Confirmation,
    who: Person,
    *,
    approve: bool,
    registry: Any = None,
) -> str:
    """``who`` says yes (or no, ``approve`` false) to the request ``c``, by the button; what came
    of it."""
    deps = made_tool_deps(app_turn_deps(chat_server.app))
    async with session_factory() as reader:
        decider = await reader.get(Person, who.id)
    assert decider is not None
    outcome, _ = await decide_confirmation(
        session_factory=session_factory,
        confirmation_id=c.id,
        decider=decider,
        approve=approve,
        via="button",
        reply_message_id=None,
        ctx_factory=deciders(tool_context, deps, session_factory),
        registry=registry or TOOLS,
        policy=await policy_of(session_factory),
        now=chat_server.clock(),
    )
    return outcome


async def waiting_requests(session_factory: Any) -> list[Confirmation]:
    """The requests that wait (``pending``), oldest first."""
    async with session_factory() as reader:
        found = await reader.scalars(
            select(Confirmation)
            .where(Confirmation.status == "pending")
            .order_by(Confirmation.created_at)
        )
        return list(found.all())
