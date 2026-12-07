"""Level 0 read again when a yes comes (design of step 3, part 3.4): a request that waited runs on
the yes, unless the base or a lock set since holds it back. No model is called and no grant is
read: the yes answered what the code had no rule for.

``goes_at_once`` is level 0 alone for what no model call asks: a click on a page, or which link
an idea of the assistant's is for. It says yes only when the code does.
"""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.actor import Actor
from domo_core.access.level0 import No, Yes, decide, holds_back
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


async def goes_at_once(
    session: AsyncSession,
    actor: Actor,
    action: DescribedAction,
    policy: PolicyTables,
    now: datetime,
) -> bool:
    """Whether the code alone lets ``actor`` do ``action`` now: level 0 says yes (natural access,
    a grant, the owner). No judge is asked: nothing anyone said is there for it to read, so what
    only a model could weigh is not a yes here. Reads only."""
    settings = await load_policy_settings(session)
    local = now.astimezone(settings.time_zone) if settings.time_zone else now
    question = await gather(session, Asking(actor, "written"), action, policy, now, local_now=local)
    return isinstance(decide(question), Yes)
