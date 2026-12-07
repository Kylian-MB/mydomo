"""Helpers of the third batch of the rewritten tests of access (step 3), copied from test modules
that another batch rewrites at the same time: a module here imports none of them, so each runs
whatever state the others are in."""

from domo_core.llm.models import Provider
from sqlalchemy import select


async def all_keys(chat) -> list[Provider]:
    """Every key of the household (committed), oldest first (as ``test_key_tools.all_keys``)."""
    async with chat.server.session_factory() as reader:
        found = await reader.execute(select(Provider).order_by(Provider.created_at, Provider.id))
        return list(found.scalars().all())
