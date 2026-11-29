"""Voice prints follow the record of the person they are of (spec 6.5, 6.10; Task 27).

The voice keeps its own store: ``voice_refs.person_id`` is the link to the person (``ON DELETE
CASCADE`` erases a voice with its person), made by ``prints`` itself; the voice claims nothing in
``person_channel_refs`` and listens to none of the records' notices (``people.hooks``). The
records' own paths handle the voice's tables directly, and they are the one mechanism: a merge
moves ``voice_refs`` and ``voice_moments`` with every other row that names a record, except onto
the owner's record (``people.merge``), a split puts back what moved, and forgetting deletes them
with their prints (``people.forget``); a record that may be erased never had an access, so never
a voice learnt (prints are learnt for a signed-in person only, and a record that absorbed a voice
keeps that access in its past).

Joining this store with ``person_channel_refs`` stays owed (the owner's ruling, 2026-11-28). It is
risky: a lookup that read the wrong store would find every voice nobody's and erase its prints.

What is left here is the upkeep's pass of the voice: the passing prints, the unknown voices and
the moments past their end swept at each round (``prints.sweep``). Nothing here logs a reference,
a person or a print.
"""

import logging
from collections.abc import Awaitable, Callable
from datetime import datetime

from domo_core.channels.voice.prints import sweep
from domo_core.db import SessionFactory

logger = logging.getLogger(__name__)


def voice_upkeep_pass(session_factory: SessionFactory) -> Callable[[datetime], Awaitable[None]]:
    """The upkeep's pass of the voice (``upkeep.UpkeepPass``): the passing prints, the unknown
    voices and the moments past their end swept at each round, in a transaction of its own (a
    sweep that fails is logged by the upkeep and tried again at the next round)."""

    async def keep_the_voices(now: datetime) -> None:
        async with session_factory() as session:
            swept = await sweep(session, now)
            await session.commit()
        if swept:
            logger.debug("%d voice row(s) past their end swept", swept)

    return keep_the_voices
