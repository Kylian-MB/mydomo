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
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.level0 import AskFirst, No, NoRule, Question, Yes, decide
from domo_core.access.question import Asking, gather
from domo_core.actions.catalog import PolicyTables
from domo_core.actions.described import DescribedAction
from domo_core.actions.subjects import owner_of_now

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


def _sensitive(question: Question) -> bool:
    effect = question.effect
    if effect.costs or effect.irreversible or effect.outward or question.whose == "other":
        return True
    return any(
        thing.danger != "no" or thing.whose() not in (None, question.who.person_id)
        for thing in question.things
    )


async def _whom(
    session: AsyncSession, question: Question, doubt: Literal["thing", "who"], now: datetime
) -> tuple[Literal["yes", "proof"], Approver, UUID | None]:
    """Whom to ask, and what (part 3.4)."""
    who = question.who
    if doubt == "who" and who.kind == "person":
        return ("proof" if _sensitive(question) else "yes"), "self", None
    things_of_others = {
        theirs
        for thing in question.things
        if (theirs := thing.whose()) is not None and theirs != who.person_id
    }
    other = question.belongs_to if question.whose == "other" else None
    if other is None and len(things_of_others) == 1:
        other = next(iter(things_of_others))
    owner = await owner_of_now(session, now)
    if other is not None:
        return "yes", ("owner" if other == owner else "adult"), other
    house = question.whose == "house" or any(thing.whose() is None for thing in question.things)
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
) -> Outcome:
    """Whether the assistant does ``action`` now, asked as ``asking`` says (see the module
    docstring)."""
    count = _Count()
    question = await gather(session, asking, action, policy, now, local_now)
    count.step("facts")
    answer = decide(question)
    count.step("level 0")
    match answer:
        case Yes():
            return Go(answer.by, answer.rule_id, steps=count.steps)
        case AskFirst():
            owner = await owner_of_now(session, now)
            count.step("whom")
            approver: Approver = "owner" if answer.of == owner else "adult"
            return Ask(
                "yes", approver, answer.of, ("ask me first",), rule_id=answer.rule_id,
                steps=count.steps,
            )  # fmt: skip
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
    if verdict.verdict == "do":
        return Go("judge", reason=verdict.reason, steps=count.steps, model_calls=count.model_calls)
    if verdict.verdict == "do_not":
        return Stop("judge", verdict.reason, steps=count.steps, model_calls=count.model_calls)
    ask, approver, concerned = await _whom(session, question, verdict.doubt, now)
    count.step("whom")
    return Ask(
        ask, approver, concerned, answer.why, verdict.reason, steps=count.steps,
        model_calls=count.model_calls,
    )  # fmt: skip
