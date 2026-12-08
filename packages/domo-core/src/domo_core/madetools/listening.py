"""The house heard (0.18.0, spec 3.4): a tool listens to a device of the house, and what it hears
reaches its triggers in batches of a second at most, with no model.

The core has no network: the gatekeeper holds the connection (``domo_gatekeeper.listen``). A tool
asks for it with ``domo.listen`` (``madetools.means``: its address open for the tool, judged as a
request out that writes nothing): the core keeps it as a row (``Listen``, one per tool and
address, asked again in place) with the tool's own ``event`` trigger on it, which launches the
operation ``then`` with ``{"do": then, "events": [...]}``. Another tool sets its own ``event``
trigger on that listen with ``domo.when``, fired only by the events whose fields equal its
``match``.

``listen_supervisor`` runs for as long as the application (``web.app``): every ``CHECK_SECONDS``
it reads the listens that are ``open`` (of a tool that is ready) and follows each one, a task per
listen (``_Follower``):

* it has the gatekeeper hold it (``open_listen``), with what the core judges for it now: the
  tool's open address (``closed_address`` else), the zone it leads to (an opened port of the host
  machine, the literal of an address, or the gatekeeper's lookup of a name), the reference of the
  house's account it names (never its value), and the opening, the fields and the filter the
  tool wrote. A refusal that would come back (anything but the gatekeeper out of reach) closes
  the listen for good: ``state`` ``closed``, its code in ``last_error``, nobody woken; asking the
  far side again would only hand it the token again. Domo opens it again by asking again (a
  tool's own operation does, when it asks to listen once more);
* it waits on what the listen hears (``listen_next``, a second at most each time): for each
  ``event`` trigger on it, the events its ``match`` fits are handed to its tool, launched for whom
  the trigger is (``launch.launch`` with ``heard``: not counted in the tool's launches of the
  day, nothing audited of it but what goes wrong). One run per trigger at a time: what comes while
  one runs waits and goes together to the next (``MOST_MERGED`` events at most, the oldest dropped
  and counted); events dropped, here or by the gatekeeper, and events handed to a run that did
  not end done, make the tool catch up (below);
* a listen the gatekeeper says opened (``opened``, the first time: what changed before the
  subscription held is missed, ledger R36) or reopened by itself (``reopened``) may have missed
  changes: its tool is launched with
  ``{"do": catch_up}``, the operation it named when it asked to listen (``Listen.catch_up``),
  one at a time, ``CATCH_UPS_PER_HOUR`` an hour at most (one asked past it waits, and covers all
  those asked meanwhile); nothing when it named none. A catch-up done does not end the tool's
  failures in a row (``launch``'s ``catching_up``): a ``heard`` that keeps failing sets its tool
  aside for its own failures, as any tool that keeps failing. So every listen held anew catches
  up once the gatekeeper says it opened: one found when the supervisor starts (the core was not
  listening while it was stopped), one the gatekeeper no longer holds (``ListenLost``: it
  restarted, and the listen is held again at once), one followed again after its follower
  failed, and one held again once its tool, set aside, is restored;
* one audit line ``listen.heard`` (``HEARD``) per listen and per ``AUDIT_EVERY`` at most says what
  it heard since the last one: the events, the launches and what was dropped (by the gatekeeper,
  or here); never an event.

Nothing here calls a model: a tool wakes Domo only when it decides to (``domo.wake``, bounded by
its ``wakes_per_day``). What goes wrong is logged by its kind, and never stops the supervisor."""

import asyncio
import logging
import time
import uuid
from collections import deque
from collections.abc import Awaitable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Final, Protocol, cast

from domo_common.gatekeeper_api import (
    ListenBatch,
    ListenOpen,
    OpenAddress,
    OutRequest,
    OutResponse,
    Zone,
)
from domo_common.sandbox_api import JsonObject
from pydantic import JsonValue, ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.actor import actor_label, domo_actor
from domo_core.access.grants import keep_for_trigger
from domo_core.accounts.models import Person
from domo_core.accounts.sessions import active_at
from domo_core.actions.catalog import MADE_PREFIX
from domo_core.audit.log import append_audit
from domo_core.gatekeeper_client import GatekeeperError, ListenLost, OutRefused
from domo_core.madetools.asks import ListenAsk, out_address
from domo_core.madetools.held import held_now, let_go
from domo_core.madetools.launch import HOUSE, ForWhom, LaunchDeps, launch
from domo_core.madetools.models import Listen, MadeTool, MadeToolTrigger
from domo_core.madetools.program_actions import trigger_arguments
from domo_core.madetools.risks import operations_of
from domo_core.madetools.schema import schema_problem
from domo_core.madetools.settings import told, value
from domo_core.madetools.trigger_key import Setter, judged_key, keep_key
from domo_core.outward.literal import is_an_address, literal_zone
from domo_core.outward.service import account_for, open_for
from domo_core.tools.context import InvalidArguments

logger = logging.getLogger(__name__)

# The audit line of what a listen heard, and how often it is written at most, per listen.
HEARD: Final = "listen.heard"
# The audit line of a listen closed for good.
CLOSED: Final = "listen.closed"
# The audit line of a catch-up that waits for its turn (``CATCH_UPS_PER_HOUR`` began this hour).
CATCH_UP_WAITS: Final = "listen.catch_up_waits"
AUDIT_EVERY: Final = timedelta(minutes=1)
# The most events that wait for one trigger's next run: the oldest go first.
MOST_MERGED: Final = 2_000
# How long a stop waits for Domo to be told of a listen closed for good.
TELL_SECONDS: Final = 30.0
# How often the supervisor reads the listens to hold.
CHECK_SECONDS: Final = 2.0
# How long a listen waits before the gatekeeper is asked again when it did not answer, at first
# and at most.
FIRST_RETRY_SECONDS: Final = 1.0
LONGEST_RETRY_SECONDS: Final = 60.0
# How many catch-ups one listen launches an hour at most (each is a launch of the day, a whole
# sync for some tools): one asked past it waits for its turn, and covers every one asked
# meanwhile. How often a catch-up that waits looks again.
CATCH_UPS_PER_HOUR: Final = 12
CATCH_UP_RECHECK_SECONDS: Final = 30.0
_HOUR_SECONDS: Final = 3_600.0
# How long the lookup of a listen's name may take, and the idle time it is given (it opens no
# session of a site).
LOOKUP_SECONDS: Final = 10
LOOKUP_IDLE_SECONDS: Final = 60
# The longest code kept in ``last_error``.
MOST_ERROR: Final = 100
# The refusals a listen is asked again after: the gatekeeper was out of reach, or answered
# something else. Any other is for good.
_NOT_FOR_GOOD: Final = frozenset({"unreachable", "failed", "too_slow"})
# The answer of a dry run, which keeps nothing.
DRY_ID: Final = str(uuid.UUID(int=0))
_SCHEMES: Final = {"ws": "http", "wss": "https"}


class ListenWay(Protocol):
    """What holds the listens (``gatekeeper_client.GatekeeperClient``): opens one (``OutRefused``
    when it may not be), hands what one heard (``ListenLost`` when it holds no such listen),
    closes one, and looks up where an address leads (``out`` with ``resolve_only``)."""

    async def open_listen(self, ask: ListenOpen, /) -> None: ...

    async def listen_next(self, listen_id: str, after: int, /) -> ListenBatch: ...

    async def close_listen(self, listen_id: str, /) -> bool: ...

    def out(self, request: OutRequest, /) -> Awaitable[OutResponse]: ...


class Lookup(Protocol):
    """What looks up where an address leads (``out`` with ``resolve_only``)."""

    def out(self, request: OutRequest, /) -> Awaitable[OutResponse]: ...


def http_of(url: str) -> str:
    """``url``, a ``ws`` or ``wss`` address, as the ``http`` or ``https`` one an open address is
    compared with and a name looked up by."""
    scheme, _, rest = url.partition("://")
    return f"{_SCHEMES.get(scheme.lower(), scheme)}://{rest}"


def address_open(open_now: list[OpenAddress], host: str, port: int) -> bool:
    """Whether ``host``:``port`` is one of ``open_now``."""
    return any(o.host.strip("[]") == host and o.port == port for o in open_now)


async def zone_of(
    lookup: Lookup, open_now: list[OpenAddress], host: str, port: int, http_url: str
) -> Zone:
    """Where ``host``:``port`` leads, as a program's request out is judged (rulings R12, R14): a
    port of the machine that hosts Domo opened as such, the literal of an address, or, for a
    name, what the gatekeeper's lookup finds. ``OutRefused`` with the lookup's refusal."""
    if any(o.on_host and o.host.strip("[]") == host and o.port == port for o in open_now):
        return "host"
    if is_an_address(host):
        return literal_zone(host)
    looked = OutRequest(
        method="GET",
        url=http_url,
        open=open_now,
        seconds=LOOKUP_SECONDS,
        most_bytes=0,
        session_idle_seconds=LOOKUP_IDLE_SECONDS,
        resolve_only=True,
    )
    return (await lookup.out(looked)).zone


# --- what a program asks ------------------------------------------------------------------------


async def keep_listen(
    session: AsyncSession, tool: MadeTool, ask: ListenAsk, operation: str, now: datetime
) -> uuid.UUID:
    """The listen ``ask`` of ``tool`` kept (its row, and its own ``event`` trigger that launches
    ``then``), in place of the one it had at that address; flushed. Asked again as it is, an open
    listen is not opened again (``opened_at`` is what makes the supervisor do so): an operation
    that asks again what it asked before costs nothing."""
    row = await session.scalar(
        select(Listen).where(Listen.tool_id == tool.id, Listen.url == ask.url).with_for_update()
    )
    if row is None:
        row = Listen(
            tool_id=tool.id,
            url=ask.url,
            opening=list(ask.opening),
            keep=dict(ask.keep),
            when=dict(ask.when),
            account=ask.account,
            operation=operation,
            catch_up=ask.catch_up,
            opened_at=now,
        )
        session.add(row)
        await session.flush()
    else:
        same = row.state == "open" and (row.opening, row.keep, row.when, row.account) == (
            ask.opening,
            ask.keep,
            ask.when,
            ask.account,
        )
        row.operation, row.catch_up = operation, ask.catch_up
        if not same:
            row.opening, row.keep, row.when = list(ask.opening), dict(ask.keep), dict(ask.when)
            row.account, row.state, row.last_error = ask.account, "open", None
            row.opened_at = now
    own = await session.scalar(
        select(MadeToolTrigger).where(
            MadeToolTrigger.tool_id == tool.id,
            MadeToolTrigger.listen_id == row.id,
            MadeToolTrigger.kind == "event",
            MadeToolTrigger.match.is_(None),
            MadeToolTrigger.state == "waiting",
        )
    )
    arguments: dict[str, object] = {"do": ask.then}
    if own is None:
        own = MadeToolTrigger(tool_id=tool.id, kind="event", listen_id=row.id, arguments=arguments)
        session.add(own)
        await session.flush()
        # The house's: judged now, with the listen; each time it fires, level 0 reads this grant.
        await keep_for_trigger(session, domo_actor(), own.id, None, f"{MADE_PREFIX}{tool.name}")
    elif own.arguments != arguments:
        own.arguments = arguments
    await session.flush()
    return row.id


async def event_trigger(
    session: AsyncSession,
    tool: MadeTool,
    *,
    listen_id: uuid.UUID,
    match: JsonObject,
    for_person_id: uuid.UUID | None,
    arguments: JsonObject,
    setter: Setter,
    now: datetime,
) -> MadeToolTrigger:
    """A waiting ``event`` trigger of ``tool`` (its row locked by the caller) on the listen
    ``listen_id``, for the events whose fields equal ``match``, for ``for_person_id`` (``None``:
    the house), with ``arguments``; flushed. ``InvalidArguments`` as for a time trigger
    (``program_actions.time_trigger``): arguments that do not fit the tool (with the events it is
    given), too long or with the shape of a secret, or the tool waits with its
    ``triggers_per_tool`` already. Its launch is decided now and kept as its key, as a time
    trigger's (``trigger_key``, review N2)."""
    chars = await value(session, "trigger_argument_chars", tool)
    trigger_arguments(tool.parameters, arguments, chars)
    problem = schema_problem(tool.parameters, {**arguments, "events": []})
    if problem is not None:
        raise InvalidArguments("invalid", f"the tool cannot be given the events: {problem}")
    waiting = await session.scalar(
        select(func.count())
        .select_from(MadeToolTrigger)
        .where(MadeToolTrigger.tool_id == tool.id, MadeToolTrigger.state == "waiting")
    )
    most = await value(session, "triggers_per_tool", tool)
    if (waiting or 0) >= most:
        raise InvalidArguments(
            "not_possible",
            f"this tool waits with enough triggers already; {told('triggers_per_tool', most)}",
            setting=("triggers_per_tool", most),
        )
    touched = await judged_key(session, tool, arguments, setter, now)
    trigger = MadeToolTrigger(
        tool_id=tool.id,
        kind="event",
        listen_id=listen_id,
        match=dict(match),
        for_person_id=for_person_id,
        arguments=dict(arguments),
    )
    session.add(trigger)
    await session.flush()
    # Each time it fires, level 0 alone reads this key.
    await keep_key(session, setter, trigger.id, for_person_id, tool, touched)
    return trigger


# --- the supervisor -----------------------------------------------------------------------------


@dataclass(frozen=True)
class _Held:
    """A listen to hold, as its row said when it was read."""

    id: uuid.UUID
    tool_id: uuid.UUID
    tool_name: str
    url: str
    opening: list[object]
    keep: dict[str, object]
    when: dict[str, object]
    account: str | None
    operation: str
    catch_up: str | None
    opened_at: datetime


@dataclass(frozen=True)
class _Trigger:
    """An ``event`` trigger on a listen, as read for one batch."""

    id: uuid.UUID
    tool_id: uuid.UUID
    for_person_id: uuid.UUID | None
    arguments: JsonObject
    match: JsonObject | None


@dataclass
class _Run:
    """The runs of one trigger: the events that wait for the next one, and the task running."""

    trigger: _Trigger
    waiting: deque[JsonObject] = field(default_factory=lambda: deque[JsonObject]())
    task: "asyncio.Task[None] | None" = None


@dataclass
class _Counts:
    """What a listen heard since its last audit line."""

    events: int = 0
    launches: int = 0
    dropped: int = 0

    def __bool__(self) -> bool:
        return bool(self.events or self.launches or self.dropped)


def fits(event: JsonObject, match: JsonObject | None) -> bool:
    """Whether ``event`` has every field of ``match`` with its value (any event, without one)."""
    return match is None or all(key in event and event[key] == want for key, want in match.items())


async def listen_open_of(deps: LaunchDeps, lookup: Lookup, held: _Held) -> ListenOpen | str:
    """What the gatekeeper is asked to hold for ``held``, judged now; or the code of why it may
    not be (see the module docstring)."""
    try:
        host, port = out_address(http_of(held.url))
    except ValueError:
        return "bad_request"
    async with deps.session_factory() as session:
        open_now = await open_for(session, held.tool_name)
        ref: str | None = None
        if held.account is not None:
            account = await account_for(
                session, name=held.account, for_person=None, on_his_own=True, is_guest=False
            )
            if account is None:
                return "account_not_found"
            ref = account.ref
        tool = await session.get(MadeTool, held.tool_id)
        operation = None if tool is None else operations_of(tool.operations).get(held.operation)
    address = next((o for o in open_now if o.host.strip("[]") == host and o.port == port), None)
    if address is None:
        return "closed_address"
    try:
        zone = await zone_of(lookup, open_now, host, port, http_of(held.url))
    except OutRefused as refused:
        return refused.refusal
    internet = zone != "host" and (zone == "internet" or literal_zone(host) == "internet")
    if internet and (operation is None or not operation.risks.outward):
        return "risk_not_declared"
    try:
        return ListenOpen.model_validate(
            {
                "id": str(held.id),
                "url": held.url,
                "open": address.model_dump(),
                "account": ref,
                "opening": held.opening,
                "keep": held.keep,
                "when": held.when,
                "expect_zone": zone,
            }
        )
    except ValidationError:
        return "bad_request"


def restart_wait(times: int) -> float:
    """How long a listen whose follower failed ``times`` times in a row waits before it is
    followed again: doubled each time, from ``FIRST_RETRY_SECONDS`` to ``LONGEST_RETRY_SECONDS``
    (the exponent bounded: a count that grows for days never overflows)."""
    return min(FIRST_RETRY_SECONDS * 2 ** min(max(times, 0), 16), LONGEST_RETRY_SECONDS)


class _Follower:
    """One listen followed (see the module docstring): held in the gatekeeper, its batches handed
    to its triggers, caught up when it may have missed something."""

    def __init__(self, deps: LaunchDeps, way: ListenWay, held: _Held) -> None:
        self.deps = deps
        self.way = way
        self.held = held
        self.closed_for_good = False
        # Whether a batch was handed over whole: a follower that did is no failure in a row.
        self.healthy = False
        self._task: asyncio.Task[None] | None = None
        self._runs: dict[uuid.UUID, _Run] = {}
        self._catching: asyncio.Task[None] | None = None
        # The wake that tells Domo the listen closed for good: never cancelled by a stop (the
        # supervisor stops a follower as soon as its row reads closed).
        self._telling: asyncio.Task[None] | None = None
        self._catch_up_again = False
        # When the catch-ups of the last hour began (``time.monotonic``): CATCH_UPS_PER_HOUR.
        self._caught: deque[float] = deque()
        self._counts = _Counts()
        self._written: datetime | None = None

    @property
    def done(self) -> bool:
        return self._task is not None and self._task.done()

    def start(self) -> None:
        self._task = asyncio.create_task(self._follow())

    async def stop(self) -> None:
        """Stop following: its task, its runs and its catch-up are cancelled and waited for; Domo
        told of a close for good first (``TELL_SECONDS`` at most)."""
        if self._telling is not None and not self._telling.done():
            await asyncio.wait({self._telling}, timeout=TELL_SECONDS)
        tasks = [self._task, self._catching, *(run.task for run in self._runs.values())]
        live = [task for task in tasks if task is not None and not task.done()]
        for task in live:
            task.cancel()
        for task in live:
            with suppress(asyncio.CancelledError, Exception):
                await task

    async def _follow(self) -> None:
        try:
            # Caught up once the gatekeeper says it opened (``opened``): not before, or a change
            # made before the subscription held would be missed (ledger R36).
            if not await self._opened():
                return
            held_now(self.held.id)
            after = 0
            wait = FIRST_RETRY_SECONDS
            while True:
                try:
                    batch = await self.way.listen_next(str(self.held.id), after)
                except ListenLost:
                    let_go(self.held.id)
                    logger.info("A listen of the tool %s was lost: held again", self.held.tool_name)
                    if not await self._opened():
                        return
                    held_now(self.held.id)
                    after = 0
                    continue
                except GatekeeperError:
                    # Out of reach: asked again, waiting longer each time; nothing is heard
                    # meanwhile (review W4).
                    let_go(self.held.id)
                    await asyncio.sleep(wait)
                    wait = min(wait * 2, LONGEST_RETRY_SECONDS)
                    continue
                wait = FIRST_RETRY_SECONDS
                held_now(self.held.id)
                after = batch.last
                try:
                    await self._take(batch)
                    self.healthy = True
                except Exception as error:
                    # What could not be handed is lost: the tool catches up instead, and the listen
                    # goes on (asking the gatekeeper to hold it again would reconnect it).
                    logger.error("A batch of a listen was lost (%s)", type(error).__name__)
                    self._catch_up()
                if batch.state in ("opened", "reopened"):
                    self._catch_up()
                elif batch.state == "closed":
                    await self._closed(batch.reason or "closed")
                    return
        except asyncio.CancelledError:
            raise
        except Exception as error:
            # Its kind alone; the supervisor follows it again, later each time, and catches it up.
            logger.error("A listen could not be followed (%s)", type(error).__name__)
        finally:
            let_go(self.held.id)

    async def _opened(self) -> bool:
        """The listen held by the gatekeeper: ``True`` once it is, ``False`` when it is closed
        for good. The gatekeeper out of reach is asked again, waiting longer each time."""
        wait = FIRST_RETRY_SECONDS
        while True:
            try:
                asked = await listen_open_of(self.deps, self.way, self.held)
            except Exception as error:
                # The database or the lookup failed: asked again, as an unreachable gatekeeper.
                logger.error("A listen could not be judged (%s)", type(error).__name__)
                asked = "failed"
            if isinstance(asked, str):
                code = asked
            else:
                try:
                    await self.way.open_listen(asked)
                except OutRefused as refused:
                    code = refused.refusal
                else:
                    return True
            if code not in _NOT_FOR_GOOD:
                await self._closed(code)
                return False
            await asyncio.sleep(wait)
            wait = min(wait * 2, LONGEST_RETRY_SECONDS)

    async def _closed(self, code: str) -> None:
        """The listen closed for good, with ``code``: kept on its row, audited (``CLOSED``), and
        Domo woken with it as a tool in trouble (``troubles``): the house no longer hears that
        device until its tool asks again."""
        self.closed_for_good = True
        code = code[:MOST_ERROR]
        logger.warning("A listen of the tool %s is closed: %s", self.held.tool_name, code)
        try:
            async with self.deps.session_factory() as session:
                row = await session.get(Listen, self.held.id, with_for_update=True)
                closed_now = row is not None and row.opened_at == self.held.opened_at
                if row is not None and closed_now:
                    row.state, row.last_error = "closed", code
                    await append_audit(
                        session,
                        actor=actor_label(domo_actor()),
                        action=CLOSED,
                        details={
                            "tool": self.held.tool_name,
                            "listen": str(self.held.id),
                            "reason": code,
                        },
                    )
                await session.commit()
        except Exception as error:
            logger.error("A closed listen could not be kept (%s)", type(error).__name__)
            return
        if closed_now:
            # Imported here: what wakes Domo launches tools in turn.
            from domo_core.madetools.troubles import Trouble, wake_for_trouble

            trouble = Trouble("listen_closed", self.held.tool_name, code, tool_id=self.held.tool_id)
            self._telling = asyncio.create_task(wake_for_trouble(self.deps, trouble))
            await asyncio.shield(self._telling)

    async def _take(self, batch: ListenBatch) -> None:
        """A batch: each trigger handed the events it fits, and what it says counted. Events the
        gatekeeper dropped leave the world stale: the tool catches up (once at a time)."""
        self._counts.events += len(batch.events)
        self._counts.dropped += batch.dropped
        if batch.dropped:
            self._catch_up()
        if batch.events:
            for trigger in await self._triggers():
                fitting = [one for one in batch.events if fits(one, trigger.match)]
                if fitting:
                    self._hand(trigger, fitting)
        await self._audited()

    async def _triggers(self) -> list[_Trigger]:
        """The waiting ``event`` triggers on this listen, of tools that are ready, for the house
        or someone who is in the household now."""
        now = self.deps.clock()
        async with self.deps.session_factory() as session:
            found = await session.scalars(
                select(MadeToolTrigger)
                .join(MadeTool, MadeTool.id == MadeToolTrigger.tool_id)
                .where(
                    MadeToolTrigger.listen_id == self.held.id,
                    MadeToolTrigger.kind == "event",
                    MadeToolTrigger.state == "waiting",
                    MadeTool.state == "ready",
                    or_(
                        MadeToolTrigger.for_person_id.is_(None),
                        MadeToolTrigger.for_person_id.in_(select(Person.id).where(active_at(now))),
                    ),
                )
                .order_by(MadeToolTrigger.created_at, MadeToolTrigger.id)
            )
            return [
                _Trigger(
                    id=row.id,
                    tool_id=row.tool_id,
                    for_person_id=row.for_person_id,
                    arguments=cast(JsonObject, dict(row.arguments)),
                    match=None if row.match is None else cast(JsonObject, dict(row.match)),
                )
                for row in found.all()
            ]

    def _hand(self, trigger: _Trigger, events: list[JsonObject]) -> None:
        """``events`` to ``trigger``'s next run: one starts now when none runs; else they wait
        with those already waiting, and go together once it ends. Counted as a launch when they
        make one."""
        run = self._runs.get(trigger.id)
        if run is None:
            run = self._runs[trigger.id] = _Run(trigger)
        run.trigger = trigger
        running = run.task is not None and not run.task.done()
        if not running or not run.waiting:
            self._counts.launches += 1
        run.waiting.extend(events)
        dropped = 0
        while len(run.waiting) > MOST_MERGED:
            run.waiting.popleft()
            dropped += 1
        if dropped:
            # What they said is lost to the world: the tool catches up on it.
            self._counts.dropped += dropped
            self._catch_up()
        if not running:
            run.task = asyncio.create_task(self._work(run))

    async def _work(self, run: _Run) -> None:
        """The runs of one trigger, one after the other, while events wait."""
        while run.waiting:
            events: list[JsonValue] = list(run.waiting)
            run.waiting.clear()
            trigger = run.trigger
            try:
                for_whom = HOUSE
                if trigger.for_person_id is not None:
                    async with self.deps.session_factory() as session:
                        person = await session.get(Person, trigger.for_person_id)
                    if person is None:
                        continue
                    for_whom = ForWhom(person)
                launched = await launch(
                    self.deps,
                    trigger.tool_id,
                    arguments={**trigger.arguments, "events": events},
                    for_whom=for_whom,
                    cause="trigger",
                    heard=True,
                    # Level 0 alone, with the grant the trigger kept when it was set.
                    trigger_id=trigger.id,
                )
            except asyncio.CancelledError:
                raise
            except Exception as error:
                logger.error("A trigger of a listen could not launch (%s)", type(error).__name__)
                # What it was handed is lost to the world: the tool catches up instead.
                self._catch_up()
                continue
            if launched.status not in ("done", "set_aside"):
                # A run that failed (its program, events its tool does not take, the core): what
                # it was handed is lost to the world, as dropped events are. A tool set aside is
                # no longer heard, and catches up once restored.
                self._catch_up()

    def _catch_up(self) -> None:
        """The listening tool launched with ``{"do": catch_up}``, the operation it named to catch
        up on what it may have missed: once at a time, and once more when asked again while it
        ran; ``CATCH_UPS_PER_HOUR`` an hour at most (``_turn_to_catch_up``). Nothing when it named
        none."""
        if self.held.catch_up is None:
            return
        if self._catching is not None and not self._catching.done():
            self._catch_up_again = True
            return
        self._catching = asyncio.create_task(self._catch_up_runs())

    async def _catch_up_runs(self) -> None:
        catch_up = self.held.catch_up
        assert catch_up is not None
        while True:
            await self._turn_to_catch_up()
            # Asked before it begins: this one covers it.
            self._catch_up_again = False
            self._caught.append(time.monotonic())
            try:
                async with self.deps.session_factory() as session:
                    # The listen's own trigger, the house's: its grant lets the catch-up through.
                    own = await session.scalar(
                        select(MadeToolTrigger.id).where(
                            MadeToolTrigger.listen_id == self.held.id,
                            MadeToolTrigger.kind == "event",
                            MadeToolTrigger.match.is_(None),
                            MadeToolTrigger.for_person_id.is_(None),
                        )
                    )
                await launch(
                    self.deps,
                    self.held.tool_id,
                    arguments={"do": catch_up},
                    for_whom=HOUSE,
                    cause="trigger",
                    catching_up=True,
                    trigger_id=own,
                )
            except asyncio.CancelledError:
                raise
            except Exception as error:
                logger.error("A listen's catch-up could not launch (%s)", type(error).__name__)
            if not self._catch_up_again:
                return

    async def _turn_to_catch_up(self) -> None:
        """Back once fewer than ``CATCH_UPS_PER_HOUR`` catch-ups began in the last hour. A wait is
        never silent: one audit line says it (``CATCH_UP_WAITS``) as it begins."""
        told = False
        while True:
            now = time.monotonic()
            while self._caught and now - self._caught[0] >= _HOUR_SECONDS:
                self._caught.popleft()
            if len(self._caught) < CATCH_UPS_PER_HOUR:
                return
            if not told:
                told = True
                await self._audit_the_wait()
            left = self._caught[0] + _HOUR_SECONDS - now
            await asyncio.sleep(min(left, CATCH_UP_RECHECK_SECONDS))

    async def _audit_the_wait(self) -> None:
        """The audit line of a catch-up that waits for its turn. Never raises: what goes wrong is
        logged by its kind, and the catch-up waits all the same."""
        try:
            async with self.deps.session_factory() as session:
                await append_audit(
                    session,
                    actor=actor_label(domo_actor()),
                    action=CATCH_UP_WAITS,
                    details={
                        "tool": self.held.tool_name,
                        "listen": str(self.held.id),
                        "per_hour": CATCH_UPS_PER_HOUR,
                    },
                )
                await session.commit()
        except Exception as error:
            logger.info("A catch-up's wait could not be audited (%s)", type(error).__name__)

    async def _audited(self) -> None:
        """The audit line of what was heard since the last one, once ``AUDIT_EVERY`` passed; the
        listen's ``last_event_at`` with it."""
        now = self.deps.clock()
        if not self._counts or (self._written is not None and now - self._written < AUDIT_EVERY):
            return
        counts, self._counts, self._written = self._counts, _Counts(), now
        async with self.deps.session_factory() as session:
            if counts.events:
                row = await session.get(Listen, self.held.id)
                if row is not None:
                    row.last_event_at = now
            await append_audit(
                session,
                actor=actor_label(domo_actor()),
                action=HEARD,
                details={
                    "tool": self.held.tool_name,
                    "listen": str(self.held.id),
                    "events": counts.events,
                    "launches": counts.launches,
                    "dropped": counts.dropped,
                },
            )
            await session.commit()


async def _to_hold(deps: LaunchDeps) -> list[_Held]:
    """The listens that are open, of tools that are ready."""
    async with deps.session_factory() as session:
        found = await session.execute(
            select(Listen, MadeTool.name)
            .join(MadeTool, MadeTool.id == Listen.tool_id)
            .where(Listen.state == "open", MadeTool.state == "ready")
            .order_by(Listen.opened_at, Listen.id)
        )
        return [
            _Held(
                id=row.id,
                tool_id=row.tool_id,
                tool_name=name,
                url=row.url,
                opening=list(row.opening),
                keep=dict(row.keep),
                when=dict(row.when),
                account=row.account,
                operation=row.operation,
                catch_up=row.catch_up,
                opened_at=row.opened_at,
            )
            for row, name in found.all()
        ]


async def listen_supervisor(
    deps: LaunchDeps, gatekeeper: ListenWay, *, stop: asyncio.Event, every: float = CHECK_SECONDS
) -> None:
    """Keep every open listen held and followed until ``stop`` is set (see the module
    docstring): the listens are read every ``every`` seconds; one new or asked again is followed
    anew, one no longer open (or whose tool is no longer ready) is closed in the gatekeeper. Never
    raises but for its cancellation."""
    followers: dict[uuid.UUID, _Follower] = {}
    # A listen whose follower failed: how many times in a row, and when it may be followed again.
    failed: dict[uuid.UUID, tuple[int, float]] = {}
    try:
        while not stop.is_set():
            try:
                held = await _to_hold(deps)
            except Exception as error:
                logger.error("The listens could not be read (%s)", type(error).__name__)
            else:
                for one in held:
                    found = followers.get(one.id)
                    same = found is not None and found.held.opened_at == one.opened_at
                    if same and found is not None and not found.done:
                        continue
                    if same:
                        # Its follower failed: followed again later each time (asking the
                        # gatekeeper to hold it again sends the token again).
                        # One that handed a batch over whole before it failed starts again from
                        # the first wait: a failure once a week never waits a minute.
                        times, not_before = (
                            (0, 0.0)
                            if found is not None and found.healthy
                            else failed.get(one.id, (0, 0.0))
                        )
                        if time.monotonic() < not_before:
                            continue
                        failed[one.id] = (times + 1, time.monotonic() + restart_wait(times))
                    else:
                        failed.pop(one.id, None)
                    if found is not None:
                        await found.stop()
                    follower = _Follower(deps, gatekeeper, one)
                    followers[one.id] = follower
                    follower.start()
                wanted = {one.id for one in held}
                for gone in [listen_id for listen_id in followers if listen_id not in wanted]:
                    failed.pop(gone, None)
                    follower = followers.pop(gone)
                    await follower.stop()
                    if not follower.closed_for_good:
                        with suppress(GatekeeperError):
                            await gatekeeper.close_listen(str(gone))
            with suppress(TimeoutError):
                async with asyncio.timeout(every):
                    await stop.wait()
    finally:
        for follower in followers.values():
            await follower.stop()
