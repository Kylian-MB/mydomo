"""The owner's caps hold in code (review W8: "they are the owner's limits").

A lock may hold only past a cap (``access.models.AccessLock``, ``level0._past_a_cap``): a number
of times, in all or per calendar day, week or month; an amount; a stay of so many days. A lock
with a number of times counts each act it covered and let go, for the person it was done for
(``count_done``): their own acts and the assistant's in their turn ("from me"), and a request of
theirs run after a yes. The count is written when the act is done, never by a model.
"""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.actor import Actor
from domo_core.access.level0 import counted_locks
from domo_core.access.models import AccessLock, AccessLockUse
from domo_core.access.question import Asking, gather
from domo_core.actions.catalog import PolicyTables
from domo_core.actions.described import DescribedAction


async def count_done(
    session: AsyncSession,
    actor: Actor,
    action: DescribedAction,
    policy: PolicyTables,
    now: datetime,
    things: Sequence[UUID] = (),
) -> tuple[UUID, ...]:
    """One more use of each lock with a number of times that covers ``action``, done for
    ``actor``: a person, the assistant on his own or a voice nobody knows (those two counted with
    no person, review-3 X10). Reads the locks only when one has a number of times. Flushed, not
    committed. Returns the uses written: the run of that very act sets them aside (wave-5 H1)."""
    any_counted = await session.scalar(
        select(AccessLock.id)
        .where(AccessLock.times.is_not(None), AccessLock.ended_at.is_(None))
        .limit(1)
    )
    if any_counted is None:
        return ()
    # Here, not at the top: the household's settings read the access tables.
    from domo_core.household.settings import load_policy_settings

    settings = await load_policy_settings(session)
    local = now.astimezone(settings.time_zone) if settings.time_zone else now
    his = actor.subject == "domo"
    asking = Asking(actor, "none" if his else "written", things=tuple(things))
    question = await gather(session, asking, action, policy, now, local_now=local)
    person_id = None if his or actor.standing == "unknown" else actor.person_id
    uses = [
        AccessLockUse(lock_id=lock_id, person_id=person_id, at=now)
        for lock_id in counted_locks(question)
    ]
    session.add_all(uses)
    await session.flush()
    return tuple(use.id for use in uses)
