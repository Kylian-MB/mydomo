"""A running program's gestures, and the launches the code makes on its own, decided by access
(design of step 3, part 3.8), in the shape ``policy.program`` reads (``Decision``): its stops and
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
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import datetime
from typing import Final
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.actor import Actor
from domo_core.access.decide import Ask, Go, Stop, Verdict, asked_first, from_verdict
from domo_core.access.level0 import AskFirst, No, NoRule, Question, Yes, decide
from domo_core.access.question import Asking, gather
from domo_core.actions.catalog import PolicyTables, is_made
from domo_core.actions.described import DescribedAction
from domo_core.household.settings import load_policy_settings
from domo_core.policy.barrier import Allow, Decision, NeedsApproval, RefusalReason, Refuse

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


async def program_decision(
    session: AsyncSession,
    actor: Actor,
    action: DescribedAction,
    policy: PolicyTables,
    now: datetime,
    *,
    judge: ProgramJudge | None,
    things: Sequence[UUID] = (),
    amount_cents: int | None = None,
    grant_ids: frozenset[UUID] | None = None,
) -> Decision:
    """Access's word on ``action`` for ``actor`` (see the module docstring), as a ``Decision``.
    ``grant_ids``: the grants that count, when only some do (a trigger's own). Reads only, but
    for the judge's verdict, which it keeps."""
    settings = await load_policy_settings(session)
    local = now.astimezone(settings.time_zone) if settings.time_zone else now
    asking = Asking(
        actor,
        "none" if actor.subject == "domo" else "written",
        in_their_turn=judge is not None,
        things=tuple(things),
        amount_cents=amount_cents,
        grant_ids=grant_ids,
    )
    question = await gather(session, asking, action, policy, now, local)
    answer = decide(question)
    match answer:
        case Yes():
            return Allow()
        case No():
            return Refuse(REFUSALS[answer.reason])
        case AskFirst():
            return _stop_for(await asked_first(session, answer, now))
        case NoRule():
            if actor.subject == "domo" and is_made(action.action_type):
                # The assistant's own tools are his: launched for the house, a tool of his goes
                # once the base and the locks let it (ledger R35), as his rights opened every
                # tool of his to him before.
                return Allow()
            if judge is None:
                return Allow(rule="yes")
            verdict = await judge(question, answer, action)
            outcome = await from_verdict(session, question, answer, verdict, now)
            match outcome:
                case Go():
                    return Allow()
                case Stop():
                    return Refuse("not_allowed")
                case Ask():
                    return _stop_for(outcome)
