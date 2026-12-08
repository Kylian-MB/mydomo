"""A request's yes, read again by level 0 only (``access.again``), said as the decision the yes
path of ``confirmations.service`` reads: ``Refuse`` when the base or a lock set since holds it
back (a directive of the owner, or not allowed), ``Allow`` otherwise. Nobody else's agreement is
asked again on a yes: whom to ask was decided when the request was made (design of step 3, 3.4).
"""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.actor import Actor
from domo_core.access.again import at_the_yes, held_back
from domo_core.access.decide import Ask, Go, Judge, Stop, audit_decision
from domo_core.actions.catalog import PolicyTables
from domo_core.actions.described import DescribedAction
from domo_core.confirmations.decisions import Allow, Decision, Refuse


async def decided_again(
    session: AsyncSession,
    actor: Actor,
    action: DescribedAction,
    policy: PolicyTables,
    now: datetime,
) -> Decision:
    """``Allow`` or ``Refuse`` for a yes on ``action`` (see the module docstring)."""
    held = await held_back(session, actor, action, policy, now)
    if held is None:
        return Allow()
    return Refuse("owner_directive" if held.reason == "directive" else "not_allowed")


async def decided_at_the_yes(
    session: AsyncSession,
    actor: Actor,
    action: DescribedAction,
    policy: PolicyTables,
    judge: Judge | None,
    now: datetime,
    things: Sequence[UUID] = (),
    *,
    answered: frozenset[UUID] = frozenset(),
    tool: str | None = None,
) -> Decision | Ask:
    """A yes read with every lock on the act and its ``things`` (``access.again.at_the_yes``):
    ``Allow``, ``Refuse``, or the ``Ask`` it waits for next (an "ask me first" of someone who has
    not said yes, the one who set a lock with words). What the code decided alone is audited,
    with the ``tool`` called (B9); not committed."""
    outcome = await at_the_yes(
        session, actor, action, policy, judge, now, things, answered=answered
    )
    if outcome.model_calls == 0:
        await audit_decision(session, actor, action, outcome, tool=tool)
    match outcome:
        case Go():
            return Allow()
        case Stop():
            return Refuse("owner_directive" if outcome.reason == "directive" else "not_allowed")
        case Ask():
            return outcome
