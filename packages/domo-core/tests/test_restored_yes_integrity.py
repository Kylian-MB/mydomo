"""What a yes still checks when it comes (spec 4.3.4, ledger R33), restored against level 0 and the
one judge: the stored call is described again, and runs only if it still is what the yes was given
to; a requester who left is never run as; and the base and the locks of now, read for the
requester as they are now, hold it back.
"""

import uuid
from typing import Any

import pytest
from access_support import LIVE
from domo_core.accounts.actors import actor_of
from domo_core.accounts.models import Account, Person
from domo_core.actions.catalog import DEFAULT_POLICY
from domo_core.actions.described import DescribedAction
from domo_core.chat.models import Conversation
from domo_core.confirmations.asks import Asked
from domo_core.confirmations.models import Confirmation
from domo_core.confirmations.service import decide_confirmation, requester_context
from domo_core.confirmations.store import create_confirmation
from domo_core.llm.types import JsonObject
from domo_core.tools.context import ToolContext, ToolOutcome
from domo_core.tools.registry import TOOLS
from sqlalchemy import select, update

TYPE = "note.leave"


class Retargeted:
    """A test-only tool: its call is described with ``target`` (changed by the test meanwhile, as
    when the person a name meant is no longer the one it means); ``fails``: describing it fails."""

    name = "test_retargeted"
    action_type = TYPE

    def __init__(self) -> None:
        self.target: str | None = "person:sam"
        self.fails = False
        self.runs: list[JsonObject] = []

    async def describe(self, arguments: JsonObject, actor: Any, ctx: Any) -> DescribedAction:
        if self.fails:
            raise ValueError("no such recipient")
        return DescribedAction("core", TYPE, self.target, "self_profile", "household")

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        self.runs.append(dict(arguments))
        return ToolOutcome("done", {}, {"key": "action.card.done", "params": {}})


async def _house(session_factory: Any) -> dict[str, Person]:
    """Alex the owner and Dana, an adult, each with an account and a conversation."""
    async with session_factory() as writer:
        made = {
            "Alex": Person(display_name="Alex", role="owner"),
            "Dana": Person(display_name="Dana", role="adult"),
        }
        writer.add_all(made.values())
        await writer.flush()
        writer.add_all(
            Account(person_id=person.id, username=name.lower(), password_hash="hash")
            for name, person in made.items()
        )
        writer.add_all(Conversation(person_id=person.id) for person in made.values())
        await writer.commit()
    return made


async def _dana_asks(
    session_factory: Any, dana: Person, tool: Retargeted, *, approver: Any = "self"
) -> uuid.UUID:
    """Dana's note, waiting for her own yes (or ``approver``'s)."""
    async with session_factory() as writer:
        conversation = await writer.scalar(
            select(Conversation.id).where(Conversation.person_id == dana.id)
        )
        assert conversation is not None
        c = await create_confirmation(
            writer,
            requester=actor_of(dana),
            tool_name=tool.name,
            arguments={"recipient": "Sam", "text": "Hello"},
            action=await tool.describe({}, None, None),
            approver=approver,
            asked=Asked("yes", "judge"),
            conversation_id=conversation,
            message_id=None,
            now=LIVE,
        )
        await writer.commit()
        return c.id


async def _yes(session_factory: Any, cid: uuid.UUID, person: Person, tool: Any) -> Any:
    async with session_factory() as reader:
        now_person = await reader.get(Person, person.id)
    assert now_person is not None
    ctx = ToolContext(
        session_factory=session_factory,
        actor=actor_of(now_person),
        person=now_person,
        conversation_id=uuid.uuid4(),
        origin="",
        gatekeeper=None,  # type: ignore[arg-type]
        clock=lambda: LIVE,
        registry={**TOOLS, tool.name: tool},
        policy=DEFAULT_POLICY,
        reply_message_id=None,
    )
    return await decide_confirmation(
        session_factory=session_factory,
        confirmation_id=cid,
        decider=now_person,
        approve=True,
        via="button",
        reply_message_id=None,
        ctx_factory=requester_context(ctx),
        registry=ctx.registry,
        policy=DEFAULT_POLICY,
        now=LIVE,
    )


async def _status(session_factory: Any, cid: uuid.UUID) -> str:
    async with session_factory() as reader:
        found = await reader.get(Confirmation, cid)
    assert found is not None
    return found.status


async def test_a_yes_as_it_was_asked_runs(session_factory):
    people = await _house(session_factory)
    tool = Retargeted()
    cid = await _dana_asks(session_factory, people["Dana"], tool)
    outcome, _ = await _yes(session_factory, cid, people["Dana"], tool)
    assert outcome == "executed"
    assert tool.runs == [{"recipient": "Sam", "text": "Hello"}]


@pytest.mark.parametrize("change", ["target", "fails"])
async def test_a_yes_to_a_call_that_no_longer_describes_the_same_action_does_not_run_it(
    session_factory, change
):
    """The name meant someone else when she asked, or means nobody now: her yes was given to
    another action, and nothing runs."""
    people = await _house(session_factory)
    tool = Retargeted()
    cid = await _dana_asks(session_factory, people["Dana"], tool)
    if change == "target":
        tool.target = "person:someone-else"
    else:
        tool.fails = True
    outcome, record = await _yes(session_factory, cid, people["Dana"], tool)
    assert outcome == "refused"
    assert record.card["reason"] == "no_longer_possible"
    assert tool.runs == []
    assert await _status(session_factory, cid) == "refused"


async def test_a_yes_to_a_call_of_another_type_now_does_not_run_it(session_factory):
    """The tool of that name now does something else: the stored call is never guessed."""
    people = await _house(session_factory)
    tool = Retargeted()
    cid = await _dana_asks(session_factory, people["Dana"], tool)
    tool.action_type = "profile.rename"
    outcome, _ = await _yes(session_factory, cid, people["Dana"], tool)
    assert outcome == "failed"
    assert tool.runs == []
    assert await _status(session_factory, cid) == "failed"


@pytest.mark.parametrize("now", ["guest", "child"])
async def test_a_requester_locked_out_by_their_new_role_gets_nothing_run(
    session_factory, lock_access, now
):
    """Dana asked as an adult; she is a guest or a child now, and the owner locks notes for that
    role: the lock of now holds her yes back."""
    people = await _house(session_factory)
    dana = people["Dana"]
    tool = Retargeted()
    cid = await _dana_asks(session_factory, dana, tool)
    async with session_factory() as writer:
        await writer.execute(
            update(Person).where(Person.id == dana.id).values(role=now, is_child=now == "child")
        )
        await writer.commit()
    await lock_access(TYPE, role=now, by=people["Alex"])
    outcome, _ = await _yes(session_factory, cid, dana, tool)
    assert outcome == "refused"
    assert tool.runs == []
    assert await _status(session_factory, cid) == "refused"


async def test_a_requester_who_left_is_never_run_as(session_factory):
    """Dana's note waits for Alex; she leaves the house before his yes: nothing runs as hers."""
    people = await _house(session_factory)
    dana = people["Dana"]
    tool = Retargeted()
    cid = await _dana_asks(session_factory, dana, tool, approver="owner")
    async with session_factory() as writer:
        await writer.execute(
            update(Person).where(Person.id == dana.id).values(disabled_at=LIVE, state="gone")
        )
        await writer.commit()
    outcome, record = await _yes(session_factory, cid, people["Alex"], tool)
    assert outcome == "refused"
    assert record.card["reason"] == "no_longer_possible"
    assert tool.runs == []
    assert await _status(session_factory, cid) == "refused"
