"""Whether the assistant does it now: the one question of access (design of step 3, part 3.1).

``decide_now`` gathers the facts of the request (``access.question``), asks level 0
(``access.level0``), and only when the code has no rule, the judge, once (``Judge``: given as a
parameter, ``access.judge`` in the product, a fake in a test). It answers:

* ``Go``: do it now;
* ``Ask``: ask first; whom and with which proof is the code's (part 3.4), never the judge's: the
  one who set an "ask me first"; the person themselves for what they asked; the one the thing
  belongs to; for a thing of the house, the owner (an adult of the house for a child); a proof of
  who speaks when the doubt is on who and the act is sensitive;
* ``Stop``: do not, with the reason (the base, a lock, a directive, the judge).

A lock that the owner set never yields, except in a real emergency (the owner's answer of
2026-12-06): only when the request says so (``emergency``) and the judge, reading it, says do;
then ``Go`` with ``tell_owner``, and the caller tells the owner at once.

Five steps at most and one model call at most (part 7): each answer counts them.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Final, Literal
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.actor import Actor, as_role
from domo_core.access.grants import use_grant
from domo_core.access.level0 import (
    AskFirst,
    No,
    NoRule,
    Question,
    Yes,
    covered_by_a_key,
    decide,
    holds_back,
    setter_of,
)
from domo_core.access.question import OPENS_THE_HOUSE, Asking, gather
from domo_core.accounts.models import Person
from domo_core.actions.catalog import PolicyTables
from domo_core.actions.described import DescribedAction
from domo_core.actions.subjects import owner_of_now
from domo_core.audit.log import append_audit

Approver = Literal["self", "adult", "owner"]
JudgeCase = Literal["act", "emergency"]


@dataclass(frozen=True)
class Verdict:
    """What the judge says: ``do``, ``ask`` or ``do_not``; what it doubts; one line of reason;
    ``fallback``: the judge did not answer in time and the rule of part 3.4 decided."""

    verdict: Literal["do", "ask", "do_not"]
    doubt: Literal["thing", "who"] = "thing"
    reason: str = ""
    fallback: bool = False


# The judge: the request's facts, why the code did not decide, which case. One model call.
Judge = Callable[[Question, NoRule, DescribedAction, JudgeCase], Awaitable[Verdict]]


@dataclass(frozen=True)
class Go:
    by: Literal["owner", "natural", "grant", "assistant", "judge", "emergency"]
    rule_id: UUID | None = None
    tell_owner: bool = False
    reason: str = ""
    steps: int = 0
    model_calls: int = 0
    # The judge's kept verdict that let it through (``access_verdicts``), when his model did: the
    # act it leads to is tied to it (``judge.acted``, B13).
    verdict_id: UUID | None = None
    # It went by the judge's fallback, his model silent (review-5 W1): what only his reading
    # would let in (a why from outside) is not written.
    fallback: bool = False


@dataclass(frozen=True)
class Ask:
    """Ask first: ``ask`` a yes or a proof of who speaks, of ``approver`` (``concerned_id``: the
    person who answers, ``None`` for the one who asks)."""

    ask: Literal["yes", "proof"]
    approver: Approver
    concerned_id: UUID | None = None
    why: tuple[str, ...] = ()
    said: str = ""
    rule_id: UUID | None = None
    steps: int = 0
    model_calls: int = 0


# The fact by which the assistant says the owner should agree first (``actions.catalog``), and
# why it is asked.
OWNER_FIRST: Final = "owner_first"
OWNER_FIRST_WHY: Final = "the assistant asks the owner to agree first"


@dataclass(frozen=True)
class Stop:
    reason: Literal["base", "lock", "directive", "judge"]
    said: str = ""
    rule_id: UUID | None = None
    steps: int = 0
    model_calls: int = 0


Outcome = Go | Ask | Stop


@dataclass
class _Count:
    steps: int = 0
    model_calls: int = 0
    seen: list[str] = field(default_factory=list[str])

    def step(self, name: str) -> None:
        self.steps += 1
        self.seen.append(name)


# What opens the house to someone (an invitation, bringing someone back, a role): from a voice the
# house is not sure of, a proof (B6).
def _sensitive(question: Question) -> bool:
    effect = question.effect
    if effect.costs or effect.irreversible or effect.outward or question.whose == "other":
        return True
    if question.who.unsure and (effect.opens_rights or question.action_type in OPENS_THE_HOUSE):
        # A voice the house is not sure of opening the house, or writing a fact that opens
        # rights, proves who it is (B6); a signed-in page the judge doubts says yes.
        return True
    # What may harm or open, its things not read included (review-4 F6), or someone else's.
    return question.risky or any(
        thing.whose() not in (None, question.who.person_id) for thing in question.things
    )


async def _owner_now(session: AsyncSession, now: datetime) -> UUID | None:
    """The owner of now; ``None`` when the household has none (after a death, before a successor
    takes the role): whom to ask is still said, and whoever stores the request finds nobody to ask
    (``conversation.execution``) rather than nothing decided."""
    try:
        return await owner_of_now(session, now)
    except LookupError:
        return None


async def whom(
    session: AsyncSession, question: Question, doubt: Literal["thing", "who"], now: datetime
) -> tuple[Literal["yes", "proof"], Approver, UUID | None]:
    """Whom to ask, and what (part 3.4). A doubt on who speaks asks them a proof only where
    their own yes would do: a child's gesture still waits for an adult, someone else's thing for
    its owner (the one who would answer it otherwise vouches for both)."""
    who = question.who
    things_of_others = {
        theirs
        for thing in question.things
        if (theirs := thing.whose()) is not None and theirs != who.person_id
    }
    other = question.belongs_to if question.whose == "other" else None
    if other is None and len(things_of_others) == 1:
        other = next(iter(things_of_others))
    house = question.whose == "house" or any(thing.whose() is None for thing in question.things)
    # Their proof answers for what is theirs, or what a key of theirs covers; for the house,
    # otherwise only the owner's (review W2): a guest or another adult would answer for the house
    # with their own proof.
    mine = who.owner or not house or covered_by_a_key(question)
    if doubt == "who" and who.kind == "person" and not who.child and other is None and mine:
        return ("proof" if _sensitive(question) else "yes"), "self", None
    owner = await _owner_now(session, now)
    if other is not None:
        return "yes", ("owner" if other == owner else "adult"), other
    if who.child and question.risky:
        # What harms or opens is never answered by a child (3.2), their own thing included, nor
        # by a voice taken for them (review N10): an adult says yes.
        return "yes", "adult", None
    if who.kind == "assistant":
        if question.whose == "person" and question.belongs_to is not None:
            # His idea on a person's own thing: that person says yes (part 3.3).
            return "yes", "self", question.belongs_to
        return "yes", "owner", owner
    if house and not who.owner:
        return "yes", ("adult" if who.child else "owner"), (None if who.child else owner)
    return "yes", "self", None


async def decide_now(
    session: AsyncSession,
    asking: Asking,
    action: DescribedAction,
    policy: PolicyTables,
    judge: Judge,
    now: datetime,
    *,
    local_now: datetime | None = None,
    emergency: bool = False,
    tool: str | None = None,
) -> Outcome:
    """Whether the assistant does ``action`` now, asked as ``asking`` says (see the module
    docstring). What the code decided alone, with no model, is audited (``access.decision``,
    ``audit_decision``, with the ``tool`` called); the judge's verdicts are audited where they
    are kept."""
    outcome = await _decided_now(
        session, asking, action, policy, judge, now, local_now=local_now, emergency=emergency
    )
    if (
        isinstance(outcome, Go)
        and outcome.by not in ("owner", "emergency")
        and action.facts.get(OWNER_FIRST) is True
    ):
        # The assistant judged that the owner should agree first (an invitation's
        # ``owner_first``): what would go waits for the owner's yes.
        outcome = Ask(
            "yes", "owner", why=(OWNER_FIRST_WHY,), steps=outcome.steps,
            model_calls=outcome.model_calls,
        )  # fmt: skip
    if isinstance(outcome, Go) and outcome.by == "grant" and outcome.rule_id is not None:
        # A grant given a number of times uses one each time it lets an act through.
        await use_grant(session, outcome.rule_id)
    if outcome.model_calls == 0:
        await audit_decision(session, asking.actor, action, outcome, tool=tool)
    return outcome


async def audit_decision(
    session: AsyncSession,
    actor: Actor,
    action: DescribedAction,
    outcome: Outcome,
    *,
    tool: str | None = None,
) -> None:
    """One audit entry ``access.decision`` for a decision of the code (B9, as the journal kept one
    for each before): who asked, the tool called (``None`` when the caller does not know it: the
    action type names a tool of the assistant's), the type and target of the action, ``go``,
    ``ask`` or ``stop``, by what, and the rule; never the call's arguments. Not committed."""
    details: dict[str, JsonValue] = {
        "tool": tool,
        "action_type": action.action_type,
        "target": action.target,
        "rule_id": None if outcome.rule_id is None else str(outcome.rule_id),
    }
    match outcome:
        case Go():
            details |= {"decision": "go", "by": outcome.by}
        case Ask():
            details |= {"decision": "ask", "ask": outcome.ask, "approver": outcome.approver}
        case Stop():
            details |= {"decision": "stop", "reason": outcome.reason}
    label = "domo" if actor.subject == "domo" else f"person:{actor.person_id}"
    await append_audit(session, actor=label, action="access.decision", details=details)


async def _decided_now(
    session: AsyncSession,
    asking: Asking,
    action: DescribedAction,
    policy: PolicyTables,
    judge: Judge,
    now: datetime,
    *,
    local_now: datetime | None,
    emergency: bool,
) -> Outcome:
    """``decide_now``, not audited."""
    count = _Count()
    question = await gather(session, asking, action, policy, now, local_now)
    count.step("facts")
    answer = decide(question)
    count.step("level 0")
    match answer:
        case Yes():
            return Go(answer.by, answer.rule_id, steps=count.steps)
        case AskFirst() if emergency:
            # An "ask me first" in a real emergency, as a lock (B2): the judge reads the danger;
            # his own do lets it go and the owner is told, anything else asks its setter.
            verdict = await judge(
                question, NoRule(("an ask me first, in an emergency",)), action, "emergency"
            )
            count.step("judge")
            count.model_calls += 1
            if verdict.verdict == "do" and not verdict.fallback:
                return Go(
                    "emergency", answer.rule_id, tell_owner=True, reason=verdict.reason,
                    steps=count.steps, model_calls=count.model_calls,
                )  # fmt: skip
            count.step("whom")
            asked = await asked_first(session, answer, now)
            return replace(asked, steps=count.steps, model_calls=count.model_calls)
        case AskFirst():
            count.step("whom")
            return replace(await asked_first(session, answer, now), steps=count.steps)
        case No() if answer.reason == "lock" and emergency:
            verdict = await judge(
                question, NoRule(("a lock, in an emergency",)), action, "emergency"
            )
            count.step("judge")
            count.model_calls += 1
            if verdict.verdict == "do" and not verdict.fallback:
                return Go(
                    "emergency", answer.rule_id, tell_owner=True, reason=verdict.reason,
                    steps=count.steps, model_calls=count.model_calls,
                )  # fmt: skip
            return Stop(
                "lock", answer.said, answer.rule_id, steps=count.steps,
                model_calls=count.model_calls,
            )  # fmt: skip
        case No():
            return Stop(answer.reason, answer.said, answer.rule_id, steps=count.steps)
        case NoRule():
            pass
    verdict = await judge(question, answer, action, "act")
    count.step("judge")
    count.model_calls += 1
    outcome = await from_verdict(session, question, answer, verdict, now)
    if isinstance(outcome, Go):
        # The judge took time: what holds the person back is read again, as they are now (a
        # role changed meanwhile, a lock set meanwhile), and wins (B18).
        held = await _held_now(session, asking, action, policy, now, local_now)
        if held is not None:
            count.step("again")
            return Stop(
                held.reason, held.said, held.rule_id, steps=count.steps,
                model_calls=count.model_calls,
            )  # fmt: skip
    if isinstance(outcome, Ask):
        count.step("whom")
    return replace(outcome, steps=count.steps, model_calls=count.model_calls)


async def _held_now(
    session: AsyncSession,
    asking: Asking,
    action: DescribedAction,
    policy: PolicyTables,
    now: datetime,
    local_now: datetime | None,
) -> No | None:
    """What holds the one who asks back once the judge said do (``level0.holds_back``: the base
    and the locks without a condition), their role and marks read again from their record."""
    actor = asking.actor
    if actor.subject == "person":
        # The record itself, read again (``populate_existing``): what gathers the facts reads it
        # from the session, where the one read before the judge would otherwise stay.
        person = await session.scalar(
            select(Person)
            .where(Person.id == actor.person_id)
            .execution_options(populate_existing=True)
        )
        if person is not None:
            actor = replace(actor, role=as_role(person.role), child=person.is_child)
    question = await gather(session, replace(asking, actor=actor), action, policy, now, local_now)
    held = holds_back(question)
    return held if isinstance(held, No) else None


async def asked_first(session: AsyncSession, answer: AskFirst, now: datetime) -> Ask:
    """An "ask me first" lock: the yes of the one who set it (the owner where he is, anyone else
    in their own conversation), and nothing else."""
    owner = await _owner_now(session, now)
    approver: Approver = "owner" if answer.of == owner else "adult"
    return Ask("yes", approver, answer.of, ("ask me first",), rule_id=answer.rule_id)


def _set_by_nobody(question: Question) -> frozenset[UUID]:
    """The locks among the question's rules no person set (the assistant's own)."""
    return frozenset(
        rule.id for rule in question.rules if rule.kind == "lock" and rule.set_by is None
    )


async def from_verdict(
    session: AsyncSession, question: Question, why: NoRule, verdict: Verdict, now: datetime
) -> Outcome:
    """What the judge's ``verdict`` on ``question`` (which the code had no rule for, ``why``)
    comes to: ``Go``, ``Stop``, or ``Ask`` of whom the code says (part 3.4). Also for a chain,
    whose steps the judge reads once as a whole (``access.chain``)."""
    if verdict.verdict == "do":
        return Go("judge", reason=verdict.reason, fallback=verdict.fallback)
    if verdict.verdict == "do_not":
        return Stop("judge", verdict.reason)
    setter = setter_of(question, why)
    if setter is not None:
        # A lock with words the judge does not see met, or did not read: it holds, and the one
        # who set it is asked (their yes is their exception to it), whatever the doubt.
        owner = await _owner_now(session, now)
        approver: Approver = "owner" if setter == owner else "adult"
        return Ask("yes", approver, setter, why.why, verdict.reason, rule_id=why.lock_ids[0])
    his = next((lock for lock in why.lock_ids if lock in _set_by_nobody(question)), None)
    if his is not None:
        # A lock with words the assistant set has no person to answer for it: the owner does,
        # never the one it holds back (review I1).
        owner = await _owner_now(session, now)
        return Ask("yes", "owner", owner, why.why, verdict.reason, rule_id=his)
    ask, approver, concerned = await whom(session, question, verdict.doubt, now)
    return Ask(ask, approver, concerned, why.why, verdict.reason)
