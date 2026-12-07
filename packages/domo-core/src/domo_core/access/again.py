"""Level 0 read again when a yes comes (design of step 3, part 3.4): a request that waited runs on
the yes, unless the base or a lock set since holds it back. No model is called and no grant is
read: the yes answered what the code had no rule for.
"""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.actor import Actor
from domo_core.access.level0 import No, holds_back
from domo_core.access.question import Asking, gather
from domo_core.actions.catalog import PolicyTables
from domo_core.actions.described import DescribedAction
from domo_core.household.settings import load_policy_settings


async def held_back(
    session: AsyncSession,
    actor: Actor,
    action: DescribedAction,
    policy: PolicyTables,
    now: datetime,
    things: Sequence[UUID] = (),
) -> No | None:
    """Why ``action``, asked by ``actor`` and said yes to, may not run now (``level0.holds_back``),
    or ``None``: it runs. Reads only."""
    settings = await load_policy_settings(session)
    local = now.astimezone(settings.time_zone) if settings.time_zone else now
    asking = Asking(actor, "written", things=tuple(things))
    question = await gather(session, asking, action, policy, now, local_now=local)
    return holds_back(question)
