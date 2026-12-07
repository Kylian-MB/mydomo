"""Helpers of the sixth batch of the rewritten tests of access (step 3): proofs, voices, wakes.

Under access, the judge asks a proof only when it doubts who speaks and the act is sensitive
(design of step 3, part 3.4: ``access.decide._whom``), and a person's own rename is natural
access: it goes at once, asking nothing. A test that needs a request waiting for the person's
proof has the assistant ask it himself (``ask_before_acting`` with ``ask: proof``), as
``test_voice_whose_turn`` does.
"""

import json
import uuid
from typing import Any

from domo_core.llm.types import ToolCall
from fakes import FakeChatModel

# The assistant asks a proof himself before his next call.
PROOF_FIRST = ToolCall(
    "p1", "ask_before_acting", json.dumps({"ask": "proof", "reason": "it does not sound like you"})
)


def asks_a_proof(
    name: str = "Alex B", *, said: str = "Prove it is you.", **model: Any
) -> FakeChatModel:
    """A model that renames the person ``name``, asking a proof first (``model``: more of the
    fake model's options, ``judge`` among them)."""
    return FakeChatModel(
        tool_script=[
            PROOF_FIRST,
            ToolCall("c1", "profile_rename", json.dumps({"name": name})),
            said,
        ],
        **model,
    )


async def proof_asked(pilot: Any, name: str = "Alex B") -> uuid.UUID:
    """A request of the pilot's person to be renamed ``name``, waiting for their proof; its id.
    The model the pilot had is put back afterwards."""
    previous = pilot.server.model
    pilot.use_model(asks_a_proof(name))
    try:
        reply = await pilot.say(f"Call me {name}.")
    finally:
        pilot.use_model(previous)
    rid = reply.pending_confirmation_id
    assert rid is not None, reply
    return rid
