"""The id of a browser's microphone, given by the core and never chosen by the page.

A microphone's place (``world.models.MicrophonePlace``) says where a voice heard there is: a page
that could name any microphone could claim to listen in a room it is not in. So the core gives
each browser a secret of its own, the cookie ``MICROPHONE_COOKIE`` (set when the conversation's
page is served, ``give_microphone``), which the page's script cannot read; the socket
(``channels.voice.routes``) makes the microphone's id from it: the device's part is a hash of the
secret, the page adds only the short part that tells the inputs of one device apart (a headset and
a room microphone of one browser are two microphones). Without the secret, no socket is opened.
"""

import hashlib
import re
import secrets
from datetime import timedelta
from typing import Final

from starlette.requests import Request
from starlette.responses import Response

MICROPHONE_COOKIE: Final = "domo_microphone"
# How long the browser keeps its microphone's secret: the browsers' own bound, about a year.
MICROPHONE_KEPT: Final = timedelta(days=400)
# The secret: 32 url-safe characters (24 random bytes).
_SECRET: Final = re.compile(r"[A-Za-z0-9_-]{32}")
# The device's part of an id: 16 hexadecimal digits of the secret's hash.
_DEVICE_DIGITS: Final = 16


def _secret_of(value: str | None) -> str | None:
    return value if value is not None and _SECRET.fullmatch(value) else None


def give_microphone(request: Request, response: Response) -> None:
    """Give the browser of ``request`` its microphone's secret on ``response``, unless it has
    one; the one it has is kept as long again."""
    secret = _secret_of(request.cookies.get(MICROPHONE_COOKIE)) or secrets.token_urlsafe(24)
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
    device = hashlib.sha256(found.encode()).hexdigest()[:_DEVICE_DIGITS]
    return f"{device}:{input_part}"
