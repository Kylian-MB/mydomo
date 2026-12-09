"""Helpers of the third batch of the rewritten tests of access (step 3), copied from test modules
that another batch rewrites at the same time: a module here imports none of them, so each runs
whatever state the others are in."""

from typing import Any

import pytest
from access_support import FakeJudge, invite, judge_with, people_of, requests_of, turn_of
from domo_core.access.decide import Verdict
from domo_core.access.judge import TurnContext
from domo_core.access.level0 import NoRule, Question
from domo_core.accounts.models import Person
from domo_core.actions.described import DescribedAction
from domo_core.confirmations.models import Confirmation
from domo_core.conversation import access_step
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


class SeeingJudge(FakeJudge):
    """The shared judge of a test, which also keeps the actions it was asked about: the facts a
    tool gives its judge (what a split gives back, whom a record serves) are read there, and the
    shared ``FakeJudge`` keeps only the question, why and the case."""

    def __init__(self, *verdicts: Verdict) -> None:
        super().__init__(*verdicts)
        self.actions: list[DescribedAction] = []

    async def judge(
        self, question: Question, why: NoRule, action: DescribedAction, case: str
    ) -> Verdict:
        self.actions.append(action)
        return await super().judge(question, why, action, case)


def judge_seeing(monkeypatch: pytest.MonkeyPatch, *verdicts: Verdict) -> SeeingJudge:
    """As ``access_support.judge_with``, with a judge that keeps the actions it was asked about."""
    fake = SeeingJudge(*verdicts)

    class _Judge:
        def __init__(
            self, session: Any, model: Any, context: TurnContext, now: Any, **_: Any
        ) -> None:
            fake.contexts.append(context)
            self.kept: list[Any] = []

        async def __call__(self, *args: Any) -> Verdict:
            return await fake.judge(*args)

    monkeypatch.setattr(access_step, "AccessJudge", _Judge)
    return fake


def facts_seen(judge: SeeingJudge, action_type: str | None = None) -> dict[str, Any]:
    """The facts of the one action the judge was asked about (of ``action_type`` when given)."""
    [action] = [a for a in judge.actions if action_type in (None, a.action_type)]
    return dict(action.facts)
