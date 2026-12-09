"""A running program's gestures, and the launches the code makes on its own, decided by access
(design of step 3, part 3.8), in the shape ``madetools.stops`` reads (``Decision``): its stops and
its yeses are kept as they are.

Each gesture goes through level 0 alone (``access.level0.decide``), for whom the launch is: a
``Yes`` lets it go, a ``No`` refuses it with its reason, an "ask me first" stops the run for the
setter's yes (the owner's when the owner set it, else an adult's). When the code has no rule:

* in a person's turn (``judge`` given: ``conversation.access_step.program_judge``), the judge
  reads it once per launch and kind of gesture (the caller keeps what it said:
  ``Means._said``), and its ``ask`` stops the run for whom the code says;
* outside a turn (a trigger, a launch for later, a listen), nobody can be asked now: the run
  stops for the yes of whom it is for (the owner's, for the house), as a rule of the owner's
  would stop it. A launch outside a turn is never stopped: it is refused (``launch._judged``).

What an operation a program begins costs passes without a yes when a grant on that very operation
covers it (``cost_granted``: what was a standing agreement, design of step 3, part 3.8).
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from typing import Final
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.actor import Actor
from domo_core.access.decide import Ask, Go, Stop, Verdict, asked_first, from_verdict
from domo_core.access.level0 import (
    AskFirst,
    No,
    NoRule,
    Question,
    Yes,
    covering_grant,
    decide,
    unread_under_a_lock,
)
from domo_core.access.question import Asking, gather
from domo_core.actions.catalog import PROGRAM_BEGIN, PolicyTables, is_made
from domo_core.actions.described import DescribedAction
from domo_core.audit.log import append_audit
from domo_core.confirmations.decisions import Allow, Decision, NeedsApproval, RefusalReason, Refuse
from domo_core.household.settings import load_policy_settings

# The judge of a person's turn, for a gesture the code has no rule for: the facts, why there was
# none, and the gesture.
type ProgramJudge = Callable[[Question, NoRule, DescribedAction], Awaitable[Verdict]]

# What a refusal of level 0 is told as (as ``conversation.execution`` tells a call's).
REFUSALS: Final[Mapping[str, RefusalReason]] = {
    "base": "not_allowed",
    "lock": "not_allowed",
    "directive": "owner_directive",
}


def _stop_for(ask: Ask) -> Decision:
    """An ``Ask`` of access as a program's stop: someone else's yes is an approval (the owner's
    or an adult's; a person access names is answered by the owner, a run waits in the turn of
    the one it is for), their own yes or proof a rule of theirs."""
    if ask.approver == "self" and ask.concerned_id is None:
        return Allow(rule="proof" if ask.ask == "proof" else "yes")
    return NeedsApproval("owner" if ask.approver == "owner" or ask.concerned_id else "adult")


async def audit_program_decision(
    session: AsyncSession,
    actor: Actor,
    action: DescribedAction,
    decision: Decision,
    *,
    tool: str,
    when: str,
) -> None:
    """One audit entry ``access.decision`` for a decision on a made tool (ruling 2 of the third
    check, B9): a launch's (``when`` "launch") or a trigger's key when set (``when`` "trigger"),
    as ``access.decide.audit_decision`` writes one for a direct call: who, the tool, ``go``,
    ``ask`` or ``stop``; never the call's arguments. Not committed."""
    details: dict[str, JsonValue] = {
        "tool": tool,
        "when": when,
        "action_type": action.action_type,
        "target": action.target,
        "rule_id": None,
    }
    # Who decided: the code (and by what: natural access, a grant, the owner), or the judge.
    details["by"] = decision.by or "code"
    match decision:
        case Allow(rule=None):
            details |= {"decision": "go"}
        case Allow(rule=ask):
            details |= {"decision": "ask", "ask": ask, "approver": "self"}
        case NeedsApproval(approver=approver):
            details |= {"decision": "ask", "ask": "yes", "approver": approver}
        case Refuse(reason=reason):
            details |= {"decision": "stop", "reason": reason}
    label = "domo" if actor.subject == "domo" else f"person:{actor.person_id}"
    await append_audit(session, actor=label, action="access.decision", details=details)


async def program_decision(
    session: AsyncSession,
    actor: Actor,
    action: DescribedAction,
    policy: PolicyTables,
    now: datetime,
    *,
    judge: ProgramJudge | None,
    things: Sequence[UUID] = (),
    unknown_things: bool = False,
    things_unread: bool = False,
    amount_cents: int | None = None,
    grant_ids: frozenset[UUID] | None = None,
    his_tools: bool = True,
    outside_before: bool = False,
    operation: str | None = None,
    uses_aside: tuple[UUID, ...] = (),
) -> Decision:
    """Access's word on ``action`` for ``actor`` (see the module docstring), as a ``Decision``.
    ``grant_ids``: the grants that count, when only some do (a trigger's own). ``things``: what the
    gesture touches (``unknown_things``: it names one the world does not know; ``things_unread``: it
    acts in the house without saying on what). ``outside_before``: words from outside came before
    it, in the turn or in what the chain's programs read (I4). Reads only, but for the judge's
    verdict, which it keeps. ``his_tools``: whether a tool of the assistant's launched for the house
    goes when level 0 has no rule (not one a trigger's run launches). ``operation``: the
    operation of a gesture whose things are not known (``Touched.operation``), which the key a
    trigger keeps on it covers (review-3 X3)."""
    settings = await load_policy_settings(session)
    local = now.astimezone(settings.time_zone) if settings.time_zone else now
    asking = Asking(
        actor,
        "none" if actor.subject == "domo" else "written",
        outside_before=outside_before,
        in_their_turn=judge is not None,
        things=tuple(things),
        unknown_things=unknown_things,
        things_unread=things_unread,
        amount_cents=amount_cents,
        grant_ids=grant_ids,
        operation=operation if things_unread else None,
        uses_aside=uses_aside,
    )
    question = await gather(session, asking, action, policy, now, local)
    answer = decide(question)
    match answer:
        case Yes():
            return Allow(by=answer.by)
        case No():
            return Refuse(REFUSALS[answer.reason], by=answer.reason)
        case AskFirst():
            return replace(_stop_for(await asked_first(session, answer, now)), by="ask first")
        case NoRule():
            mine = is_made(action.action_type) or action.action_type == PROGRAM_BEGIN
            if (
                actor.subject == "domo"
                and mine
                and his_tools
                and not (judge is not None and question.risky)
                and not unread_under_a_lock(question)
            ):
                # The assistant's own tools are his: launched for the house, a tool of his goes
                # once the base and the locks let it, as his rights opened every
                # tool of his to him before, and so does each operation its program begins (a
                # grant on beginning covers no thing: review N1). Not within a trigger's run:
                # what its key does not cover does not go (design of step 3, part 3.8). With a
                # judge at hand (his idea in a turn), a gesture on what harms or opens, or on
                # things not known, reads him, as the direct call does (review-3 T4).
                return Allow(by="his tools")
            if judge is None:
                return Allow(rule="yes", by="code")
            verdict = await judge(question, answer, action)
            outcome = await from_verdict(session, question, answer, verdict, now)
            match outcome:
                case Go():
                    return Allow(by="judge")
                case Stop():
                    return Refuse("not_allowed", by="judge")
                case Ask():
                    return replace(_stop_for(outcome), by="judge")


async def cost_granted(
    session: AsyncSession,
    actor: Actor,
    policy: PolicyTables,
    tool_type: str,
    operation: str,
    amount_cents: int,
    now: datetime,
    *,
    not_counting: UUID | None = None,
) -> UUID | None:
    """The grant that lets ``amount_cents`` of the operation a program begins pass without a yes,
    for whom the launch is (``actor``: the person, or the assistant for the house), or ``None``.
    ``tool_type`` is the tool's type (``made.<name>``), whose locks hold it back; ``operation`` is
    ``<tool id>:<operation>``. ``not_counting``: the declaration a relaunch replaces, not one more
    use. Level 0 alone, no model (``level0.covering_grant``); the caller holds the spending's lock
    (``means.Means._hold_spending``) until it declares under the grant found. Reads only."""
    settings = await load_policy_settings(session)
    local = now.astimezone(settings.time_zone) if settings.time_zone else now
    asking = Asking(
        actor,
        "none" if actor.subject == "domo" else "written",
        amount_cents=amount_cents,
        operation=operation,
        not_counting=not_counting,
    )
    action = DescribedAction(
        connector="program",
        action_type=tool_type,
        target=None,
        effect="program",
        destination="household",
    )
    question = await gather(session, asking, action, policy, now, local)
    return covering_grant(question)
