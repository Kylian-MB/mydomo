"""The listen: a WebSocket the gatekeeper holds open for the core, which has no network.

A tool of Domo asks to hear a device of the house (an event bus): the core opens a listen
(``PUT /internal/listens/{id}``, ``ListenOpen``) and waits on it (``POST .../next``) as it waits
on a run of the sandbox. The gatekeeper knows nothing of what it listens to: it plays the short
opening the tool wrote, keeps the messages that match, and hands the core a few fields of each.

What guards a listen, mirroring a program's request (``out``), on every connection (the first
one and each one reopened):

1. The URL is ``ws`` or ``wss`` (``ws`` goes with an open address as ``http`` does, ``wss`` as
   ``https``), and its host and port are exactly those of the open address; it carries neither
   a user nor a fragment. Anything else is refused before anything is connected.
2. The name is resolved once and the address judged (``ProgramRelay.where``, ``reach.zone``):
   never reachable, the host machine (open only as such), or else; the zone must be the one the
   core judged (``zone_changed``).
3. The connection goes to that address, the name kept for the ``Host`` header and for TLS; no
   proxy, no redirect, no compression, and the handshake says it comes from a tool of Domo
   (``Via: 1.1 domo-out``): his own page refuses it.
4. The account is read from the vault each time: one value (never a user and a password),
   with a binding that allows that host and port, and in clear only towards the house or an
   opened port of the host machine. Its value goes only where a ``send`` of the opening has a
   string value that is exactly ``"$secret"``, and only as a login puts it: once, in the first
   ``send``, as a top-level value of a flat object; never inside a longer string, never a key,
   never anything that comes back. Anywhere else would let an opening have an honest far side
   send the token back changed (reversed by a template, say).
5. A message larger than ``MOST_MESSAGE_BYTES`` closes the connection (``too_big``) and is
   never read. A message is kept only when it is a JSON object that has every key and value of
   ``when``; then only the fields of ``keep``, scalars of ``MOST_KEPT_CHARS`` at most.
6. Each kept field is scrubbed (``Scrubber``) of the account's parts and of every secret of the
   vault, in the forms the scrubber knows; and a field that still holds a piece of the account's
   value of ``SHORTEST_PIECE`` characters or more is masked whole: as it is or reversed, and
   compared on letters and digits alone, case folded, so that a token cut across two fields,
   reversed, spaced or joined with commas gives nothing. The far side already holds the token:
   what is guarded is the core, and Domo's tools, ever reading it.
7. An event larger than ``MOST_EVENT_BYTES``, past ``MOST_EVENTS_A_SECOND``, or past
   ``MOST_WAITING`` waiting (the oldest goes) is dropped and counted.
8. A refusal is its code (``OutRefusalCode``), and the logs say the listen, its host and a code:
   never a message, never the text of an error.

A connection that drops is reopened by itself, after 1, 2, 4 … ``LONGEST_BACKOFF_SECONDS``
seconds (back to 1 only after a connection that stayed open ``STEADY_SECONDS``: a far side
that takes the opening and closes at once never gets the token every second), and the next
batch says ``reopened``: the core then has the tool catch up on what it missed. The first
opening is said too (``opened``, once the opening's last step passed: the subscription holds),
for what changed before it held is missed as well (ledger R36). A listen asked
again under its id replaces the one held: its events are numbered on from that one's (a number
of the replaced listen, asked late, acknowledges nothing new), and what that one heard that the
core never took is counted dropped (the core then has the tool catch up). A listen
whose address or account no longer passes, or whose opening gets an answer it did not expect,
is ``closed`` with its code, and the core decides. Listens are held in memory only: a
gatekeeper that restarts holds none, and the core opens them again.
"""

import asyncio
import json
import logging
import math
import ssl
import time
from collections import deque
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from typing import Any, Final, cast

import anyio.to_thread
import httpx
from domo_common.gatekeeper_api import (
    HeaderLocation,
    ListenBatch,
    ListenExpect,
    ListenOpen,
    ListenSend,
    ListenState,
    ListenStep,
    OutRefusalCode,
)
from domo_common.sandbox_api import JsonObject
from pydantic import JsonValue
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, WebSocketException
from websockets.frames import CloseCode
from websockets.uri import parse_uri

from domo_gatekeeper.errors import OutRefused
from domo_gatekeeper.out import VIA, ProgramRelay
from domo_gatekeeper.providers import binding_allows
from domo_gatekeeper.reach import IPAddress
from domo_gatekeeper.scrub import MASK, Scrubber
from domo_gatekeeper.vault import Vault, secret_parts, split_account

# --- Bounds ---------------------------------------------------------------------------------------

# A message read whole, at most: an event of a house is a few kilobytes; a larger one is no event
# worth keeping, and reading it would hold memory the far side chooses.
MOST_MESSAGE_BYTES: Final = 64 * 1024
# A kept event, its fields as JSON: twelve short fields fit; more is not "a few fields of it".
MOST_EVENT_BYTES: Final = 2 * 1024
# A kept field, in characters. A longer one is omitted, never cut: a secret cut in two is no
# longer the secret the scrubber looks for.
MOST_KEPT_CHARS: Final = 200
# Events kept a second: a busy house sends hundreds a minute, never two hundred a second; past it
# is a flood, dropped and counted, and the core never pays for it.
MOST_EVENTS_A_SECOND: Final = 200
# Events waiting for the core: ten seconds of the most a second. A core that falls behind loses
# the oldest, and the count says so.
MOST_WAITING: Final = 2_000
# How long an ``expect`` of the opening waits for its message: a slow device answers in a second.
EXPECT_SECONDS: Final = 10.0
# The handshake, and the close: a far side that does not answer is no reason to wait longer.
OPEN_SECONDS: Final = 10.0
CLOSE_SECONDS: Final = 2.0
# How long ``next`` waits for a first event: a batch a second at most, as the core expects.
NEXT_SECONDS: Final = 1.0
# The waits before reopening a dropped connection: 1, 2, 4 … 60 s. Soon enough for a device that
# restarts, never a hammering of one that is gone.
FIRST_BACKOFF_SECONDS: Final = 1.0
LONGEST_BACKOFF_SECONDS: Final = 60.0
# How long a connection stays open before a drop is news again (the wait back to the first):
# a far side that takes the opening and closes at once must not get the token every second.
STEADY_SECONDS: Final = 60.0
# The pieces of the account's value looked for in a kept field: eight characters, as the scrubber
# reasons for its encoded forms; shorter pieces turn up by chance in ordinary text.
SHORTEST_PIECE: Final = 8
# The one value an opening's ``send`` has the account's value put in.
SECRET_MARK: Final = "$secret"

# The scheme of the open address a WebSocket URL goes with.
_SCHEMES: Final = {"ws": "http", "wss": "https"}

logger = logging.getLogger(__name__)
# The connections' own log: ``websockets`` writes every frame at DEBUG, the token included. It
# writes to this logger, which says nothing at all.
_WIRE = logging.getLogger("domo_gatekeeper.listen.wire")
_WIRE.disabled = True
_WIRE.propagate = False


class _NotExpected(Exception):
    """The opening got a message other than the one it expects."""


@dataclass(frozen=True)
class _Judged:
    """A listen judged by rules 1 to 4, for one connection."""

    url: str
    host: str
    port: int
    address: IPAddress
    secure: bool
    secret: str | None
    scrubber: Scrubber
    pieces: "_Pieces"


class _NoRedirect(connect):
    """A connection that follows no redirect: the address judged is the one connected to."""

    def process_redirect(self, exc: Exception) -> Exception | str:
        return exc


# --- Reading a message ----------------------------------------------------------------------------


def _same(a: JsonValue, b: JsonValue) -> bool:
    # As JSON, so that ``true`` is not ``1``.
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def _matches(message: dict[str, JsonValue], wanted: JsonObject) -> bool:
    return all(key in message and _same(message[key], value) for key, value in wanted.items())


def _object(text: str | bytes) -> dict[str, JsonValue] | None:
    """A message as a JSON object; ``None`` for anything else (binary, not JSON, not an object)."""
    if not isinstance(text, str):
        return None
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return cast(dict[str, JsonValue], data) if isinstance(data, dict) else None


def _at(message: dict[str, JsonValue], path: str) -> tuple[bool, JsonValue]:
    """The value at a dotted path, read through the keys of objects only."""
    value: JsonValue = message
    for part in path.split("."):
        if not isinstance(value, dict) or part not in value:
            return False, None
        value = value[part]
    return True, value


def _with_secret(value: JsonValue, secret: str | None) -> JsonValue:
    """``value`` with every string value that is exactly ``SECRET_MARK`` replaced by ``secret``."""
    if isinstance(value, str):
        return secret if value == SECRET_MARK and secret is not None else value
    if isinstance(value, list):
        return [_with_secret(item, secret) for item in value]
    if isinstance(value, dict):
        return {key: _with_secret(item, secret) for key, item in value.items()}
    return value


def _secret_marks(value: JsonValue) -> int:
    """How many times ``SECRET_MARK`` stands as a whole value in ``value``."""
    if isinstance(value, str):
        return int(value == SECRET_MARK)
    if isinstance(value, list):
        return sum(_secret_marks(item) for item in value)
    if isinstance(value, dict):
        return sum(_secret_marks(item) for item in value.values())
    return 0


def _secret_placed(opening: list[ListenStep]) -> bool:
    """Whether the opening puts the account's value in, refused as ``bad_request`` when it does
    so anywhere but where a login does: in the first ``send``, as one top-level value of a flat
    object (every value a scalar). A second use, a nested one or one beside a structure is a
    way to have the far side transform the token and send it back changed (reversed, spaced,
    through a template), which no scrubbing can know all of."""
    sends = [step.send for step in opening if isinstance(step, ListenSend)]
    if any(_secret_marks(later) for later in sends[1:]):
        raise OutRefused("bad_request")
    if not sends or not _secret_marks(sends[0]):
        return False
    first = sends[0]
    flat = all(
        value is None or isinstance(value, str | int | float | bool) for value in first.values()
    )
    if not flat or list(first.values()).count(SECRET_MARK) != 1:
        raise OutRefused("bad_request")
    return True


def _letters(text: str) -> str:
    """The letters and digits of ``text``, case folded: what a token is once a far side has
    spaced it, joined it with commas or changed its case."""
    return "".join(char for char in text if char.isalnum()).casefold()


def _windows(text: str) -> set[str]:
    return {text[start : start + SHORTEST_PIECE] for start in range(len(text) - SHORTEST_PIECE + 1)}


@dataclass(frozen=True)
class _Pieces:
    """The pieces of the account's value looked for in a kept field: as it is and reversed, and
    its letters alone, as they are and reversed."""

    raw: frozenset[str]
    letters: frozenset[str]

    def found_in(self, text: str) -> bool:
        return bool(self.raw & _windows(text) or self.letters & _windows(_letters(text)))


def _pieces(secret: str | None) -> _Pieces:
    """Every piece of ``SHORTEST_PIECE`` characters of the account's value, in each form."""
    if secret is None:
        return _Pieces(frozenset(), frozenset())
    letters = _letters(secret)
    return _Pieces(
        raw=frozenset(_windows(secret) | _windows(secret[::-1])),
        letters=frozenset(_windows(letters) | _windows(letters[::-1])),
    )


def _scrubbed(text: str, judged: _Judged) -> str:
    """Rule 6 for one field."""
    scrubber = judged.scrubber
    data = text.encode("utf-8", errors="surrogatepass")
    masked = (scrubber.feed(data) + scrubber.flush()).decode("utf-8", errors="surrogatepass")
    return MASK if judged.pieces.found_in(masked) else masked


def _project(
    message: dict[str, JsonValue], keep: dict[str, str], judged: _Judged
) -> dict[str, JsonValue]:
    """The kept fields of ``message``: scalars only, each scrubbed; a missing one is omitted."""
    event: dict[str, JsonValue] = {}
    for name, path in keep.items():
        found, value = _at(message, path)
        if not found:
            continue
        if value is None or isinstance(value, bool):
            event[name] = value
        elif isinstance(value, int | float):
            text = json.dumps(value)
            if (isinstance(value, float) and not math.isfinite(value)) or len(
                text
            ) > MOST_KEPT_CHARS:
                continue
            event[name] = value if _scrubbed(text, judged) == text else MASK
        elif isinstance(value, str) and len(value) <= MOST_KEPT_CHARS:
            event[name] = _scrubbed(value, judged)
    return event


# --- One listen -----------------------------------------------------------------------------------


class _Listen:
    """A listen the gatekeeper holds: its task, and the events waiting for the core."""

    def __init__(
        self,
        ask: ListenOpen,
        judged: _Judged,
        judge: Callable[[ListenOpen], Awaitable["_Judged"]],
        ssl_context: ssl.SSLContext,
        vault: Vault,
    ) -> None:
        self.ask = ask
        self._judged = judged
        self._judge = judge
        self._ssl_context = ssl_context
        self._vault = vault
        self._waiting: deque[tuple[int, JsonObject]] = deque()
        self._numbered = 0
        self._dropped = 0
        self._state: ListenState = "opening"
        self._reason: str | None = None
        self._ever_open = False
        self._reopened = False
        self._first_opened = False
        self._second_started = -math.inf
        self._this_second = 0
        self._opened_at = -math.inf
        self._changed = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    @property
    def _where(self) -> str:
        return self.ask.open.host

    def start(self) -> None:
        self._task = asyncio.get_running_loop().create_task(self._run())

    def numbered_after(self, previous: "_Listen") -> None:
        """Number this listen's events on from ``previous``, the one it replaces (set as it is
        put in its place, before anything is heard): a number the core had of ``previous``,
        asked late, never acknowledges an event of this one."""
        self._numbered = previous._numbered

    def lost_with(self, previous: "_Listen") -> None:
        """Count as dropped what ``previous``, now stopped, heard and the core never took: the
        core then has the tool catch up."""
        if previous._waiting or previous._dropped:
            self._drop(len(previous._waiting) + previous._dropped)
            self._changed.set()

    async def stop(self) -> None:
        task = self._task
        if task is None or task.done():
            return
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        logger.info("Listen %s to %s closed: asked", self.ask.id, self._where)

    # --- The core's side ----------------------------------------------------------------------

    def _batch(self, after: int) -> ListenBatch:
        events = [event for number, event in self._waiting if number > after]
        last = self._waiting[-1][0] if events else after
        state: ListenState = self._state
        reason = self._reason
        if state == "open":
            if self._reopened:
                state, self._reopened = "reopened", False
            elif self._first_opened:
                state, self._first_opened, reason = "opened", False, None
            else:
                reason = None
        dropped, self._dropped = self._dropped, 0
        return ListenBatch(events=events, last=last, dropped=dropped, state=state, reason=reason)

    async def next(self, after: int) -> ListenBatch:
        if after > self._numbered:
            # A number of a listen this one replaced: everything waiting is new to the core.
            after = 0
        while self._waiting and self._waiting[0][0] <= after:
            self._waiting.popleft()
        # News waits for the core only while the listen is open (said in that batch).
        news = self._state == "open" and (self._reopened or self._first_opened)
        if not self._waiting and self._state != "closed" and not news:
            self._changed.clear()
            with suppress(TimeoutError):
                async with asyncio.timeout(NEXT_SECONDS):
                    await self._changed.wait()
        return self._batch(after)

    # --- The far side -------------------------------------------------------------------------

    def _drop(self, count: int = 1) -> None:
        self._dropped += count

    def _take(self, message: str | bytes, judged: _Judged) -> None:
        data = _object(message)
        if data is None or not _matches(data, self.ask.when):
            return
        event = _project(data, self.ask.keep, judged)
        if len(json.dumps(event, ensure_ascii=False).encode()) > MOST_EVENT_BYTES:
            self._drop()
            return
        now = time.monotonic()
        if now - self._second_started >= 1.0:
            self._second_started, self._this_second = now, 0
        if self._this_second >= MOST_EVENTS_A_SECOND:
            self._drop()
            return
        self._this_second += 1
        self._numbered += 1
        self._waiting.append((self._numbered, event))
        if len(self._waiting) > MOST_WAITING:
            self._waiting.popleft()
            self._drop()
        self._changed.set()

    async def _play_opening(self, connection: ClientConnection, judged: _Judged) -> None:
        for step in self.ask.opening:
            if isinstance(step, ListenExpect):
                async with asyncio.timeout(EXPECT_SECONDS):
                    message = await connection.recv()
                data = _object(message)
                if data is None or not _matches(data, step.expect):
                    raise _NotExpected
            else:
                sent = _with_secret(step.send, judged.secret)
                await connection.send(json.dumps(sent, ensure_ascii=False))

    def _opened(self) -> None:
        # Every opening is news, said once: a reopening (``reopened``), and the first one
        # (``opened``), after which the core catches up on what changed before it held.
        if self._ever_open:
            # A first opening not yet said is said as this reopening.
            self._reopened, self._first_opened = True, False
        else:
            self._reason = None
            self._first_opened = True
        self._changed.set()
        self._ever_open = True
        self._state = "open"
        self._opened_at = time.monotonic()

    async def _session(self, judged: _Judged) -> str:
        """One connection, from its opening to its end; what ended it, as a code."""
        # TLS to the name, though the connection goes to the address; nothing of it for ``ws``.
        tls: dict[str, Any] = (
            {"ssl": self._ssl_context, "server_hostname": judged.host} if judged.secure else {}
        )
        try:
            async with _NoRedirect(
                judged.url,
                host=str(judged.address),
                port=judged.port,
                proxy=None,
                compression=None,
                additional_headers={"Via": VIA},
                user_agent_header=None,
                open_timeout=OPEN_SECONDS,
                close_timeout=CLOSE_SECONDS,
                max_size=MOST_MESSAGE_BYTES,
                logger=_WIRE,
                **tls,
            ) as connection:
                await self._play_opening(connection, judged)
                if self.ask.account is not None:
                    await anyio.to_thread.run_sync(self._vault.mark_used, self.ask.account)
                self._opened()
                logger.info("Listen %s to %s opened", self.ask.id, self._where)
                async for message in connection:
                    self._take(message, judged)
        except ConnectionClosed as closed:
            frames = (closed.sent, closed.rcvd)
            if any(f is not None and f.code == CloseCode.MESSAGE_TOO_BIG for f in frames):
                return "too_big"
            return "dropped"
        except TimeoutError:
            return "too_slow"
        except (OSError, WebSocketException):
            return "unreachable"
        except KeyError:
            # The account left the vault while the connection opened: judged again next time.
            return "dropped"
        return "dropped"

    async def _run(self) -> None:
        judged: _Judged | None = self._judged
        wait = FIRST_BACKOFF_SECONDS
        while True:
            reason = "dropped"
            if judged is None:
                try:
                    judged = await self._judge(self.ask)
                except OutRefused as refused:
                    if refused.code != "unreachable":
                        self._close(refused.code)
                        return
                    reason = refused.code
            if judged is not None:
                try:
                    reason = await self._session(judged)
                except _NotExpected:
                    self._close("not_expected")
                    return
                except Exception as exc:  # noqa: BLE001 - a listen never dies without a word
                    # The class only: an error's text may carry what the far side sent.
                    logger.warning(
                        "Listen %s to %s failed: %s", self.ask.id, self._where, type(exc).__name__
                    )
                    reason = "failed"
                if self._state == "open" and time.monotonic() - self._opened_at >= STEADY_SECONDS:
                    wait = FIRST_BACKOFF_SECONDS
            self._state, self._reason, judged = "opening", reason, None
            logger.info(
                "Listen %s to %s dropped: %s; reopened in %g s",
                self.ask.id,
                self._where,
                reason,
                wait,
            )
            await asyncio.sleep(wait)
            wait = min(wait * 2, LONGEST_BACKOFF_SECONDS)

    def _close(self, code: str) -> None:
        self._state, self._reason = "closed", code
        self._changed.set()
        logger.info("Listen %s to %s closed: %s", self.ask.id, self._where, code)


# --- The listens ----------------------------------------------------------------------------------


class Listens:
    """The listens the gatekeeper holds, by the core's id: opened (or replaced), waited on, and
    closed (``close_all`` when the gatekeeper stops)."""

    def __init__(self, *, vault: Vault, relay: ProgramRelay, ssl_context: ssl.SSLContext) -> None:
        self._vault = vault
        self._relay = relay
        self._ssl_context = ssl_context
        self._held: dict[str, _Listen] = {}

    async def open(self, ask: ListenOpen) -> None:
        """Hold the listen ``ask`` (in place of one of the same id); ``OutRefused`` when it may
        not be, and nothing is connected."""
        judged = await self._judge(ask)
        listen = _Listen(ask, judged, self._judge, self._ssl_context, self._vault)
        # Replaced without a wait in between: two openings of one id never both run. Its numbers
        # go on from the one it replaces, and what that one still held is said lost.
        previous = self._held.get(ask.id)
        if previous is not None:
            listen.numbered_after(previous)
        self._held[ask.id] = listen
        listen.start()
        logger.info("Listen %s to %s opening", ask.id, ask.open.host)
        if previous is not None:
            await previous.stop()
            listen.lost_with(previous)

    async def next(self, id: str, after: int) -> ListenBatch | None:
        """What the listen ``id`` kept after the event ``after`` (waiting up to a second for a
        first one); ``None`` when no such listen is held."""
        listen = self._held.get(id)
        return None if listen is None else await listen.next(after)

    async def close(self, id: str) -> bool:
        """Close the listen ``id``; whether it was held."""
        listen = self._held.pop(id, None)
        if listen is None:
            return False
        await listen.stop()
        return True

    async def close_all(self) -> None:
        held, self._held = list(self._held.values()), {}
        for listen in held:
            await listen.stop()

    async def _judge(self, ask: ListenOpen) -> _Judged:
        """Rules 1 to 4, read anew: the address, its zone and the account as they are now."""
        url = _parse(ask.url)
        scheme = url.scheme if url is not None else ""
        if url is None or not scheme or not url.host:
            raise OutRefused("bad_request")
        if scheme not in _SCHEMES:
            raise OutRefused("closed_address")
        if url.fragment:
            raise OutRefused("bad_request")
        # Before anything is looked up, read or connected.
        placed = _secret_placed(ask.opening)
        if placed and ask.account is None:
            raise OutRefused("bad_request")
        host, port, address, zone = await self._relay.where(
            url.copy_with(scheme=_SCHEMES[scheme]), [ask.open]
        )
        if zone != ask.expect_zone:
            raise OutRefused("zone_changed")
        text = str(url)
        try:
            parsed = parse_uri(text)
        except WebSocketException:
            parsed = None
        if parsed is None or parsed.host.strip("[]") != host or parsed.port != port:
            # What the connection reads in the URL must be what was judged.
            raise OutRefused("bad_request")
        secret: str | None = None
        secrets: list[str]
        if ask.account is None:
            secrets = await anyio.to_thread.run_sync(self._vault.values)
        else:
            secret, secrets = await anyio.to_thread.run_sync(
                self._reveal, ask.account, host, port, scheme == "wss", zone
            )
        return _Judged(
            url=text,
            host=host,
            port=port,
            address=address,
            secure=scheme == "wss",
            secret=secret,
            scrubber=Scrubber(secrets),
            pieces=_pieces(secret),
        )

    def _reveal(
        self, ref: str, host: str, port: int, secure: bool, zone: str
    ) -> tuple[str, list[str]]:
        """Rule 4 (blocking: the vault): the account's value, and what events are scrubbed of,
        its own parts first."""
        try:
            value, bindings = self._vault.reveal_bound(ref)
        except KeyError:
            raise OutRefused("account_not_found") from None
        code: OutRefusalCode | None = None
        if split_account(value) is not None or not any(
            isinstance(b.location, HeaderLocation) and binding_allows(b, host, port)
            for b in bindings
        ):
            code = "account_not_for_address"
        elif not secure and zone not in ("house", "host"):
            code = "needs_https"
        if code is not None:
            raise OutRefused(code)
        return value, [*secret_parts(value), *self._vault.values()]


def _parse(url: str) -> httpx.URL | None:
    try:
        return httpx.URL(url)
    except (httpx.InvalidURL, TypeError, ValueError):
        return None
