"""The id of a browser's microphone, given by the core and never chosen by the page.

A microphone's place (``world.models.MicrophonePlace``) says where a voice heard there is: a page
that could name any microphone could claim to listen in a room it is not in. So the core gives
each browser a secret of its own, the cookie ``MICROPHONE_COOKIE`` (set when the conversation's
page is served, ``give_microphone``), which the page's script cannot read; the socket
(``channels.voice.routes``) makes the microphone's id from it: the device's part is a hash of the
secret, the page adds only the short part that tells the inputs of one device apart (a headset and
a room microphone of one browser are two microphones). Without the secret, no socket is opened.

The core keeps the device's part of each secret it gave (``world.models.MicrophoneGiven``): a
secret it never gave, however well formed, opens no socket, and a page that sends one is given a
new one.
"""

import hashlib
import re
import secrets
from datetime import timedelta
from typing import Final

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request
from starlette.responses import Response

from domo_core.world.models import MicrophoneGiven

MICROPHONE_COOKIE: Final = "domo_microphone"
# How long the browser keeps its microphone's secret: the browsers' own bound, about a year.
MICROPHONE_KEPT: Final = timedelta(days=400)
# The secret: 32 url-safe characters (24 random bytes).
_SECRET: Final = re.compile(r"[A-Za-z0-9_-]{32}")
# The device's part of an id: 16 hexadecimal digits of the secret's hash.
_DEVICE_DIGITS: Final = 16


def _secret_of(value: str | None) -> str | None:
    return value if value is not None and _SECRET.fullmatch(value) else None


def device_of(secret: str) -> str:
    """The device's part of the id of the microphone whose secret is ``secret``: its hash."""
    return hashlib.sha256(secret.encode()).hexdigest()[:_DEVICE_DIGITS]


async def given(session: AsyncSession, secret: str | None) -> bool:
    """Whether ``secret`` is a microphone's secret the core gave."""
    found = _secret_of(secret)
    if found is None:
        return False
    kept = await session.scalar(
        select(MicrophoneGiven.device).where(MicrophoneGiven.device == device_of(found))
    )
    return kept is not None


async def give_microphone(request: Request, response: Response, session: AsyncSession) -> None:
    """Give the browser of ``request`` its microphone's secret on ``response``, unless it has
    one the core gave; the one it has is kept as long again. A new one is kept (committed)."""
    secret = request.cookies.get(MICROPHONE_COOKIE)
    if secret is None or not await given(session, secret):
        secret = secrets.token_urlsafe(24)
        await session.execute(
            insert(MicrophoneGiven).values(device=device_of(secret)).on_conflict_do_nothing()
        )
        await session.commit()
    response.set_cookie(
        MICROPHONE_COOKIE,
        secret,
        max_age=int(MICROPHONE_KEPT.total_seconds()),
        path="/",
        secure=True,
        httponly=True,
        samesite="strict",
    )


def microphone_id(secret: str | None, input_part: str) -> str | None:
    """The id of the microphone of the browser whose secret is ``secret``, for its input
    ``input_part`` (the page's short part); ``None`` without a valid secret."""
    found = _secret_of(secret)
    if found is None:
        return None
    return f"{device_of(found)}:{input_part}"
