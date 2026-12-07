"""A request's yes, read again by level 0 only (``access.again``), said as the decision the yes
path of ``confirmations.service`` reads: ``Refuse`` when the base or a lock set since holds it
back (a directive of the owner, or not allowed), ``Allow`` otherwise. Nobody else's agreement is
asked again on a yes: whom to ask was decided when the request was made (design of step 3, 3.4).
"""

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.actor import Actor
from domo_core.access.again import held_back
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
