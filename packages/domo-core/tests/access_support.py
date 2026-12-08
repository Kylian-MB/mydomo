"""What the tests of access share (design of step 3): a household with conversations, a turn in
one person's conversation, a test-only tool that takes back someone's device, the judge of a test,
the assistant's mark of his own idea, and a yes given to a waiting request.

The judge of a test replaces ``access.judge.AccessJudge`` where the turn builds it
(``conversation.access_step``): every judge of a call, a chain, a program's gesture, a yes in
words or someone else's yes goes through it. It answers ``do`` unless told otherwise, and keeps
what it was asked.
"""

import json
import uuid
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest
from domo_core.access.actor import Actor
from domo_core.access.decide import Verdict
from domo_core.access.judge import TurnContext, keep_verdict
from domo_core.access.level0 import NoRule, Question
from domo_core.access.models import AccessGrant
from domo_core.accounts.actors import actor_of
from domo_core.accounts.models import Account, Person
from domo_core.actions.catalog import DEFAULT_POLICY
from domo_core.actions.described import DescribedAction
from domo_core.chat.models import Conversation, Message
from domo_core.confirmations.models import Confirmation
from domo_core.confirmations.service import decide_confirmation, requester_context
from domo_core.conversation import access_step
from domo_core.learning.models import WentWrong
from domo_core.llm.types import JsonObject, ToolCall, ToolDefinition
from domo_core.tools.context import ToolContext, ToolOutcome
from domo_core.tools.registry import TOOLS
from sqlalchemy import select

# A real moment, not a clock: what a request keeps is compared with the database's own times.
LIVE = datetime.now(UTC)
REASON = "Sam says his friend Tom comes tonight"
INVITE_TOM: JsonObject = {"display_name": "Tom", "role": "guest", "guest_days": 1}


# --- the judge of a test ------------------------------------------------------------------------


class FakeJudge:
    """The judge of the test: what it was asked (the question, why the code had no rule, the
    case), the context of each turn it was built for (who speaks, their words, the assistant's
    idea), and what it answers in turn (the last answer again once they run out)."""

    def __init__(self, *verdicts: Verdict) -> None:
        self.asked: list[tuple[Question, NoRule, str]] = []
        self.contexts: list[TurnContext] = []
        self.verdicts: tuple[Verdict, ...] = verdicts or (Verdict("do"),)

    def answers(self, *verdicts: Verdict) -> None:
        """From now on, it answers ``verdicts`` (counted from its first question)."""
        self.verdicts = verdicts

    async def judge(
        self, question: Question, why: NoRule, action: DescribedAction, case: str
    ) -> Verdict:
        self.asked.append((question, why, case))
        return self.verdicts[min(len(self.asked), len(self.verdicts)) - 1]


def judge_with(
    monkeypatch: pytest.MonkeyPatch, *verdicts: Verdict, keeps: bool = False
) -> FakeJudge:
    """The judge of the test answers ``verdicts`` (``do`` when none) from now on; ``keeps``: it
    keeps and audits each verdict as the judge of access does (``access.judge.keep_verdict``)."""
    fake = FakeJudge(*verdicts)

    class _Judge:
        def __init__(
            self, session: Any, model: Any, context: TurnContext, now: Any, **_: Any
        ) -> None:
            fake.contexts.append(context)
            self.session = session
            self.kept: list[uuid.UUID] = []

        async def __call__(
            self, question: Question, why: NoRule, action: DescribedAction, case: Any
        ) -> Verdict:
            verdict = await fake.judge(question, why, action, case)
            if keeps:
                row = await keep_verdict(
                    self.session, person_id=question.who.person_id, action=action, case=case,
                    verdict=verdict, noted=verdict.reason,
                )  # fmt: skip
                self.kept.append(row.id)
            return verdict

    monkeypatch.setattr(access_step, "AccessJudge", _Judge)
    return fake


# --- a household and a turn ---------------------------------------------------------------------


async def people_of(
    session_factory: Any, *people: tuple[str, str], inviters: tuple[str, ...] = ()
) -> dict[str, Person]:
    """These people (name, role), each with an account and a conversation; ``inviters`` hold a
    grant to invite, given by the owner (the first person when there is no owner)."""
    async with session_factory() as writer:
        made = {name: Person(display_name=name, role=role) for name, role in people}
        writer.add_all(made.values())
        await writer.flush()
        # Whoever answers for a thing has an account (``concerned_of``).
        writer.add_all(
            Account(person_id=person.id, username=name.lower(), password_hash="hash")
            for name, person in made.items()
        )
        writer.add_all(Conversation(person_id=person.id) for person in made.values())
        giver = next(
            (person for person in made.values() if person.role == "owner"),
            next(iter(made.values())),
        )
        writer.add_all(
            AccessGrant(
                subject_kind="person",
                person_id=made[name].id,
                scope_kind="type",
                scope="household.invite",
                reason=f"{name} may invite",
                set_by=f"person:{giver.id}",
            )
            for name in inviters
        )
        await writer.commit()
    return made


async def conversation_of(session_factory: Any, person: Person) -> Conversation:
    async with session_factory() as reader:
        return (
            await reader.scalars(select(Conversation).where(Conversation.person_id == person.id))
        ).one()


async def reply_in(session_factory: Any, conversation: Conversation) -> uuid.UUID:
    """A reply of the assistant's in ``conversation``, committed: what a turn's calls hang on."""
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


class TakeBack:
    """A test-only tool: take back a device of the person its argument names (a thing of theirs,
    ``device.remove`` with the fact ``person``); ``why``, optional, changes nothing but the
    arguments (what a change of a waiting request may change)."""

    definition = ToolDefinition(
        name="take_back",
        description="Take back a device.",
        parameters={
            "type": "object",
            "properties": {"person": {"type": "string"}, "why": {"type": "string"}},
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


def take_back(person: Person) -> ToolCall:
    """A call of ``take_back`` on ``person``'s device."""
    return ToolCall("t", "take_back", json.dumps({"person": str(person.id)}))


async def turn_of(
    session_factory: Any, person: Person, **changes: Any
) -> tuple[ToolContext, uuid.UUID, list[uuid.UUID]]:
    """A turn in ``person``'s conversation (``changes`` to its context; ``take_back`` among its
    tools), its reply, and who was notified of news in it."""
    conversation = await conversation_of(session_factory, person)
    reply_id = await reply_in(session_factory, conversation)
    notified: list[uuid.UUID] = []
    ctx = ToolContext(
        session_factory=session_factory,
        actor=actor_of(person),
        person=person,
        conversation_id=conversation.id,
        origin="",
        gatekeeper=None,  # type: ignore[arg-type]
        clock=lambda: LIVE,
        registry={**TOOLS, "take_back": TakeBack()},
        policy=DEFAULT_POLICY,
        reply_message_id=uuid.uuid4(),
        notify=notified.append,
    )
    return replace(ctx, **changes), reply_id, notified


# --- what a turn leaves ---------------------------------------------------------------------------


async def requests_of(session_factory: Any) -> list[Confirmation]:
    """Every request of the household."""
    async with session_factory() as reader:
        return list(await reader.scalars(select(Confirmation)))


async def facts_noted(session_factory: Any) -> list[WentWrong]:
    """Every fact noted of what went wrong (``went_wrong``)."""
    async with session_factory() as reader:
        return list(await reader.scalars(select(WentWrong)))


async def yes_to(ctx: ToolContext, request_id: uuid.UUID, decider: Person) -> tuple[str, Any]:
    """``decider`` says yes to the request with the button, in the moment of ``ctx``."""
    return await decide_confirmation(
        session_factory=ctx.session_factory,
        confirmation_id=request_id,
        decider=decider,
        approve=True,
        via="button",
        reply_message_id=None,
        ctx_factory=requester_context(ctx),
        registry=ctx.registry,
        policy=DEFAULT_POLICY,
        now=LIVE,
    )


# --- the assistant's own idea ---------------------------------------------------------------------


def mark(reason: str = REASON) -> ToolCall:
    """The assistant marks his next action as his own idea (``act_on_my_own``)."""
    return ToolCall("m", "act_on_my_own", json.dumps({"reason": reason}))


def invite(arguments: JsonObject = INVITE_TOM, *, his: bool = False) -> ToolCall:
    """Inviting Tom (or ``arguments``); ``his``: as the assistant's own act, with his reason."""
    return ToolCall(
        "i", "household_invite", json.dumps({**arguments, "reason": REASON} if his else arguments)
    )
