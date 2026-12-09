"""The house heard with no model (0.18.0, spec 3.4): a tool asks to hear a device with
``domo.listen``, the core keeps the listen open in the gatekeeper (``madetools.listening``) and
hands what it hears, in batches of a second at most, to the tool's own ``event`` trigger
(``heard``), and to the ``event`` triggers other tools set with ``domo.when``.

The gatekeeper is a fake held in this process (``FakeListens``: what it was asked to open, and the
batches a test makes it hear); the sandbox is a ``FakeSandbox`` whose programs are coroutines, but
for the ``heard`` of the first test, which is the real ``home`` tool's code run against the core's
answers. Nothing in this path asks a model: nobody is woken, no wake is asked."""

import ast
import asyncio
import dataclasses
import json
import sys
import time
import types
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import domo_core.madetools.listening as listening_module
import pytest
from domo_common.gatekeeper_api import ListenBatch, ListenOpen, OutRequest, OutResponse
from domo_common.sandbox_api import JsonObject, RunRequest
from domo_core.accounts.models import Person
from domo_core.audit.models import AuditEntry
from domo_core.gatekeeper_client import ListenLost
from domo_core.madetools.held import is_held
from domo_core.madetools.launch import HOUSE, ForWhom, LaunchDeps, launch
from domo_core.madetools.listening import listen_supervisor, restart_wait
from domo_core.madetools.models import Listen, MadeTool, MadeToolTrigger
from domo_core.madetools.settings import set_for_tool
from domo_core.madetools.starters import STARTERS
from domo_core.outward.models import ServiceAccount, account_ref
from domo_core.outward.service import open_address
from domo_core.world.models import Presence, Thing
from domo_core.world.service import Seen, SeenPlace, apply
from fakes import FakeAsk, FakeRefused, FakeSandbox
from sqlalchemy import select
from test_madetools_handover import add_tool, by_program, deps_of

HOME_SHEET: dict[str, Any] = json.loads((STARTERS / "home" / "tool.json").read_text("utf-8"))
HOME_CODE = (STARTERS / "home" / "tool.py").read_text("utf-8")
HA_HOST = "192.168.1.30"
HA_PORT = 8123
HA_WS = f"ws://{HA_HOST}:{HA_PORT}/api/websocket"
OPENING: list[JsonObject] = [
    {"expect": {"type": "auth_required"}},
    {"send": {"type": "auth", "access_token": "$secret"}},
    {"expect": {"type": "auth_ok"}},
    {"send": {"id": 1, "type": "subscribe_events", "event_type": "state_changed"}},
    {"expect": {"id": 1, "type": "result", "success": True}},
]
KEEP: dict[str, str] = {
    "id": "event.data.entity_id",
    "state": "event.data.new_state.state",
    "at": "event.data.new_state.last_changed",
    "name": "event.data.new_state.attributes.friendly_name",
}
LISTEN: dict[str, Any] = {
    "do": "listen",
    "url": HA_WS,
    "opening": OPENING,
    "keep": KEEP,
    "when": {"type": "event"},
    "then": "heard",
    "catch_up": "sync",
    "account": "home",
}
SYNC_BEGIN: JsonObject = {"do": "begin", "operation": "sync"}


@pytest.fixture
async def alex(add_member) -> Person:
    return await add_member("Alex", "owner")


@pytest.fixture
async def dana(add_member, alex) -> Person:
    return await add_member("Dana", "adult")


class FakeListens:
    """The gatekeeper's listens, in this process: each listen it was asked to open (``opened``),
    those closed (``closed``), and, by listen, the batches a test makes it hear (``hear``,
    ``reopen``, ``lose``, ``close``), handed one per ``next``; a ``next`` with nothing to hand
    waits a little and answers an empty batch, as the gatekeeper does after its second. Its
    lookups (``out`` with ``resolve_only``) lead to the house."""

    def __init__(self) -> None:
        self.opened: list[ListenOpen] = []
        self.closed: list[str] = []
        self._queues: dict[str, asyncio.Queue[ListenBatch | str]] = {}
        self._numbered: dict[str, int] = {}
        self.nexts = 0
        # Whether each opening is said (``opened``); off, the subscription never held yet.
        self.says_opened = True

    def _queue(self, listen_id: str) -> "asyncio.Queue[ListenBatch | str]":
        return self._queues.setdefault(listen_id, asyncio.Queue())

    async def open_listen(self, ask: ListenOpen) -> None:
        self.opened.append(ask)
        if self.says_opened:
            # As the gatekeeper does once the subscription holds: the opening is news (R36).
            self.hear(ask.id, [], state="opened")
        else:
            self._queue(ask.id)

    async def listen_next(self, listen_id: str, after: int) -> ListenBatch:
        self.nexts += 1
        queue = self._queue(listen_id)
        try:
            async with asyncio.timeout(0.05):
                item = await queue.get()
        except TimeoutError:
            return ListenBatch(events=[], last=after, dropped=0, state="open")
        if item == "lost":
            raise ListenLost
        assert isinstance(item, ListenBatch)
        return item

    async def close_listen(self, listen_id: str) -> bool:
        self.closed.append(listen_id)
        return True

    async def out(self, request: OutRequest) -> OutResponse:
        assert request.resolve_only, "a listen sends nothing through the relay"
        return OutResponse(status=0, headers={}, body_b64="", zone="house", hops=0)

    def hear(
        self,
        listen_id: str,
        events: list[JsonObject],
        *,
        state: str = "open",
        dropped: int = 0,
        reason: str | None = None,
    ) -> None:
        last = self._numbered.get(listen_id, 0) + len(events)
        self._numbered[listen_id] = last
        self._queue(listen_id).put_nowait(
            ListenBatch(
                events=events,
                last=last,
                dropped=dropped,
                state=state,  # type: ignore[arg-type]
                reason=reason,
            )
        )

    def drained(self, listen_id: str) -> bool:
        """Whether every batch made for ``listen_id`` was handed over."""
        return self._queue(listen_id).empty()

    def reopen(self, listen_id: str) -> None:
        self.hear(listen_id, [], state="reopened")

    def lose(self, listen_id: str) -> None:
        self._queue(listen_id).put_nowait("lost")


def event(id_: str, state: str, **more: Any) -> JsonObject:
    return {"id": id_, "state": state, "at": None, "name": None, **more}


async def until[T](check: Callable[[], Awaitable[T]], seconds: float = 5.0) -> T:
    """What ``check`` gives once it is something, waited for ``seconds`` at most."""
    deadline = time.monotonic() + seconds
    while True:
        found = await check()
        if found:
            return found
        if time.monotonic() > deadline:
            raise AssertionError("not in time")
        await asyncio.sleep(0.02)


@asynccontextmanager
async def supervising(deps: LaunchDeps, gatekeeper: FakeListens) -> AsyncIterator[None]:
    """The supervisor of the listens running while the block runs, then stopped."""
    stop = asyncio.Event()
    task = asyncio.create_task(listen_supervisor(deps, gatekeeper, stop=stop, every=0.05))
    try:
        yield
    finally:
        stop.set()
        await asyncio.wait_for(task, 10)


def no_wake(woken: list[Any]) -> list[Any]:
    """The wakes a test's launches gave: any one would be a turn of a model."""
    return woken


def deps_with(
    session_factory, clock, sandbox: FakeSandbox, gatekeeper: FakeListens, woken: list[Any]
) -> LaunchDeps:
    return dataclasses.replace(
        deps_of(session_factory, clock, sandbox, woken), gatekeeper=gatekeeper
    )


async def opened(session_factory, tool_name: str, host: str = HA_HOST, port: int = HA_PORT) -> None:
    async with session_factory() as writer:
        await open_address(
            writer,
            tool_name=tool_name,
            host=host,
            port=port,
            on_host=False,
            by="domo",
            now=datetime.now(UTC),
        )
        await writer.commit()


async def house_account(session_factory, giver: Person) -> ServiceAccount:
    """The house's account ``home``, bound to Home Assistant's address."""
    async with session_factory() as writer:
        row = ServiceAccount(
            name="home",
            person_id=None,
            ref=account_ref(uuid.uuid4()),
            hosts=[{"host": HA_HOST, "port": HA_PORT}],
            place={"kind": "header", "name": "authorization", "template": "Bearer {value}"},
            given_by=giver.id,
            for_guests=False,
            for_domo=True,
        )
        writer.add(row)
        await writer.commit()
        return row


def answered(*asks: JsonObject) -> Callable[[RunRequest, FakeAsk], Awaitable[Any]]:
    """A program that asks each of ``asks`` and gives back each answer, or its refusal."""

    async def program(request: RunRequest, ask: FakeAsk) -> Any:
        met: list[Any] = []
        for question in asks:
            try:
                met.append(await ask(question))
            except FakeRefused as refused:
                met.append({"refused": refused.reason})
        return met

    return program


async def listened(deps: LaunchDeps, tool: MadeTool, person: Person | None = None) -> str:
    """``tool`` launched to listen (``do: start`` in the tests' programs): the listen's id."""
    came = await launch(
        deps,
        tool.id,
        arguments={"do": "start"},
        for_whom=HOUSE if person is None else ForWhom(person),
        cause="trigger",
    )
    assert came.status == "done", came.result
    [_, answer] = came.result  # type: ignore[misc]
    assert isinstance(answer, dict) and "listen" in answer, answer
    return str(answer["listen"])


Program = Callable[[RunRequest, FakeAsk], Awaitable[Any]]


def by_do(**programs: Program) -> Program:
    """A tool's program by the ``do`` of its arguments: ``start`` begins ``sync`` and listens to
    Home Assistant unless another one is given; a ``do`` not named gives back nothing."""

    async def program(request: RunRequest, ask: FakeAsk) -> Any:
        arguments = request.entry["arguments"]
        assert isinstance(arguments, dict)
        what = str(arguments.get("do"))
        found = programs.get(what)
        if found is None and what == "start":
            found = answered(SYNC_BEGIN, LISTEN)
        return None if found is None else await found(request, ask)

    return program


def ran_with(sandbox: FakeSandbox, what: str) -> list[JsonObject]:
    """The arguments of each run of ``do: what``, in order."""
    found = [request.entry["arguments"] for request in sandbox.runs]
    return [one for one in found if isinstance(one, dict) and one.get("do") == what]  # type: ignore[misc]


# --- the real home tool, run against the core's answers ----------------------------------------


class _Refused(Exception):  # noqa: N818 - the name a program reads
    def __init__(self, reason: str, detail: str | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


def real_home() -> Program:
    """The ``home`` tool's own code, run in a thread with a module ``domo`` whose functions ask
    the core through the run's ``ask``, as the sandbox's do."""

    async def program(request: RunRequest, ask: FakeAsk) -> Any:
        loop = asyncio.get_running_loop()

        def asked(do: str, fields: dict[str, Any]) -> Any:
            async def asking() -> Any:
                return await ask({"do": do, **fields})

            future = asyncio.run_coroutine_threadsafe(asking(), loop)
            try:
                return future.result(timeout=30)
            except FakeRefused as refused:
                raise _Refused(refused.reason, refused.detail) from None

        module = types.ModuleType("domo")
        module.Refused = _Refused  # type: ignore[attr-defined]
        module.dry_run = False  # type: ignore[attr-defined]
        module.begin = lambda operation, amount_cents=None: asked(  # type: ignore[attr-defined]
            "begin", {"operation": operation, "amount_cents": amount_cents}
        )
        module.read = lambda sql, params=(), space="common": asked(  # type: ignore[attr-defined]
            "read", {"sql": sql, "params": list(params), "space": space}
        )
        module.write = lambda sql, params=(), space="common": asked(  # type: ignore[attr-defined]
            "write", {"sql": sql, "params": list(params), "space": space}
        )
        module.wake = lambda content: asked("wake", {"content": content})  # type: ignore[attr-defined]
        module.world = lambda request: asked("world", {"request": request})  # type: ignore[attr-defined]
        names: dict[str, Any] = {"__name__": "home_tool"}
        held = sys.modules.get("domo")
        sys.modules["domo"] = module
        try:
            exec(compile(HOME_CODE, "tool.py", "exec"), names)
        finally:
            if held is None:
                del sys.modules["domo"]
            else:
                sys.modules["domo"] = held
        return await asyncio.to_thread(names["run"], request.entry)

    return program


async def seeded(session_factory, tool: MadeTool) -> None:
    """The hall of the house, with its desk light and its motion sensor, as a sync left them."""
    async with session_factory() as writer:
        await apply(
            writer,
            tool.id,
            places=[SeenPlace(source_id="area:hall", name="Hall", parent_source_id=None)],
            things=[
                Seen("light.desk", "Desk", "light", "area:hall", {"state": "off"}, [], None),
                Seen(
                    "binary_sensor.hall_motion",
                    "Hall motion",
                    "motion",
                    "area:hall",
                    {"state": "off"},
                    [],
                    None,
                ),
            ],  # fmt: skip
            now=datetime.now(UTC),
        )
        await writer.commit()


async def desk_state(session_factory) -> Any:
    async with session_factory() as reader:
        desk = (await reader.scalars(select(Thing).where(Thing.source_id == "light.desk"))).one()
        return desk.state


async def someone(session_factory) -> list[Presence]:
    async with session_factory() as reader:
        found = await reader.scalars(select(Presence).where(Presence.person_id.is_(None)))
        return list(found.all())


async def test_an_event_changes_a_thing_s_state_and_a_presence_without_a_model(
    session_factory, live_clock, alex
):
    tool = await add_tool(session_factory, "house", HOME_SHEET["operations"])
    await opened(session_factory, "house")
    account = await house_account(session_factory, alex)
    await seeded(session_factory, tool)
    gatekeeper = FakeListens()
    woken: list[Any] = []
    sandbox = by_program(house=by_do(heard=real_home()))
    deps = deps_with(session_factory, live_clock, sandbox, gatekeeper, woken)
    async with supervising(deps, gatekeeper):
        listen_id = await listened(deps, tool)
        await until(lambda: asyncio.sleep(0, gatekeeper.opened))
        [held] = gatekeeper.opened
        # What the gatekeeper holds: the tool's address, its account by reference alone, the
        # opening as the tool wrote it (the secret by its mark), the zone the core judged.
        assert held.id == listen_id
        assert held.url == HA_WS
        assert (held.open.host, held.open.port) == (HA_HOST, HA_PORT)
        assert held.account == account.ref
        assert [step.model_dump() for step in held.opening] == OPENING
        assert held.keep == KEEP and held.when == {"type": "event"}
        assert held.expect_zone == "house"
        gatekeeper.hear(
            listen_id,
            [
                event("light.desk", "on", at="2030-01-01T12:00:01+00:00"),
                event("binary_sensor.hall_motion", "on"),
            ],
        )

        async def desk_on_and_someone_in_the_hall() -> bool:
            here = [one for one in await someone(session_factory) if one.until is None]
            return await desk_state(session_factory) == {"state": "on"} and len(here) == 1

        await until(desk_on_and_someone_in_the_hall)
        [presence] = await someone(session_factory)
        assert (presence.source, presence.sure) == ("house_system", pytest.approx(0.6))
        gatekeeper.hear(listen_id, [event("binary_sensor.hall_motion", "off")])

        async def nobody_left() -> bool:
            return all(one.until is not None for one in await someone(session_factory))

        await until(nobody_left)
    # No turn of a model anywhere: nobody woken, no wake asked, and Domo not judged by a model.
    assert no_wake(woken) == []
    assert not [ask for ask in sandbox.asks if ask.get("do") == "wake"]
    heard = ran_with(sandbox, "heard")
    assert len(heard) == 2
    assert heard[0]["events"][0]["id"] == "light.desk"  # type: ignore[index]


async def test_events_arriving_during_a_run_are_merged_into_the_next(
    session_factory, live_clock, alex
):
    gate = asyncio.Event()
    started = asyncio.Event()

    async def held_heard(request: RunRequest, ask: FakeAsk) -> Any:
        await ask({"do": "begin", "operation": "heard"})
        started.set()
        await gate.wait()
        return None

    tool = await add_tool(session_factory, "house", HOME_SHEET["operations"])
    await opened(session_factory, "house")
    await house_account(session_factory, alex)
    gatekeeper = FakeListens()
    sandbox = by_program(house=by_do(heard=held_heard))
    deps = deps_with(session_factory, live_clock, sandbox, gatekeeper, [])
    async with supervising(deps, gatekeeper):
        listen_id = await listened(deps, tool)
        gatekeeper.hear(listen_id, [event("light.a", "on")])
        await asyncio.wait_for(started.wait(), 5)
        # While the first run waits, two batches come: they wait together for the next run.
        gatekeeper.hear(listen_id, [event("light.b", "on")])
        gatekeeper.hear(listen_id, [event("light.c", "on"), event("light.b", "off")])
        await until(lambda: asyncio.sleep(0, gatekeeper.drained(listen_id)))
        await asyncio.sleep(0.2)
        gate.set()
        await until(lambda: asyncio.sleep(0, len(ran_with(sandbox, "heard")) == 2))
        await asyncio.sleep(0.2)
    runs = ran_with(sandbox, "heard")
    assert len(runs) == 2
    assert [(one["id"], one["state"]) for one in runs[1]["events"]] == [  # type: ignore[index, union-attr]
        ("light.b", "on"),
        ("light.c", "on"),
        ("light.b", "off"),
    ]


async def test_events_the_gatekeeper_dropped_are_caught_up_once(session_factory, live_clock, alex):
    """A batch that says the gatekeeper dropped events (too many a second, too many waiting):
    the world would stay stale, so the tool catches up, once (item 18)."""
    tool = await add_tool(session_factory, "house", HOME_SHEET["operations"])
    await opened(session_factory, "house")
    await house_account(session_factory, alex)
    gatekeeper = FakeListens()
    gatekeeper.says_opened = False  # the drop's catch-up alone, not the first opening's
    sandbox = by_program(house=by_do(sync=answered(SYNC_BEGIN, LISTEN)))
    deps = deps_with(session_factory, live_clock, sandbox, gatekeeper, [])
    async with supervising(deps, gatekeeper):
        listen_id = await listened(deps, tool)
        gatekeeper.hear(listen_id, [event("light.a", "on")])
        await until(lambda: asyncio.sleep(0, ran_with(sandbox, "heard")))
        assert ran_with(sandbox, "sync") == []
        gatekeeper.hear(listen_id, [event("light.b", "on")], dropped=40)
        await until(lambda: asyncio.sleep(0, ran_with(sandbox, "sync")))
        await until(lambda: asyncio.sleep(0, len(ran_with(sandbox, "heard")) == 2))
    assert ran_with(sandbox, "sync") == [{"do": "sync"}]


async def test_events_the_core_dropped_while_a_run_waited_are_caught_up(
    session_factory, live_clock, alex, monkeypatch: pytest.MonkeyPatch
):
    """More events wait for a trigger's next run than it holds (``MOST_MERGED``): the oldest are
    dropped, and the tool catches up on what they said."""
    monkeypatch.setattr(listening_module, "MOST_MERGED", 2)
    gate = asyncio.Event()
    started = asyncio.Event()

    async def held_heard(request: RunRequest, ask: FakeAsk) -> Any:
        await ask({"do": "begin", "operation": "heard"})
        started.set()
        await gate.wait()
        return None

    tool = await add_tool(session_factory, "house", HOME_SHEET["operations"])
    await opened(session_factory, "house")
    await house_account(session_factory, alex)
    gatekeeper = FakeListens()
    gatekeeper.says_opened = False  # the drop's catch-up alone
    sandbox = by_program(house=by_do(heard=held_heard, sync=answered(SYNC_BEGIN, LISTEN)))
    deps = deps_with(session_factory, live_clock, sandbox, gatekeeper, [])
    async with supervising(deps, gatekeeper):
        listen_id = await listened(deps, tool)
        gatekeeper.hear(listen_id, [event("light.a", "on")])
        await asyncio.wait_for(started.wait(), 5)
        assert ran_with(sandbox, "sync") == []
        gatekeeper.hear(listen_id, [event(f"light.n{n}", "on") for n in range(5)])
        await until(lambda: asyncio.sleep(0, ran_with(sandbox, "sync")))
        gate.set()
        await until(lambda: asyncio.sleep(0, len(ran_with(sandbox, "heard")) == 2))
    assert ran_with(sandbox, "sync") == [{"do": "sync"}]
    assert [one["id"] for one in ran_with(sandbox, "heard")[1]["events"]] == [  # type: ignore[index, union-attr]
        "light.n3",
        "light.n4",
    ]


async def test_what_a_heard_run_that_failed_was_handed_is_caught_up(
    session_factory, live_clock, alex
):
    """A run handed events that fails (its program's error, events its tool does not take, the
    core) leaves the world as stale as dropped events would: the tool catches up, once."""

    async def failing(request: RunRequest, ask: FakeAsk) -> Any:
        await ask({"do": "begin", "operation": "heard"})
        await ask({"do": "nothing_of_the_kind"})
        return None

    tool = await add_tool(session_factory, "house", HOME_SHEET["operations"])
    await opened(session_factory, "house")
    await house_account(session_factory, alex)
    gatekeeper = FakeListens()
    # The opening unsaid: its own catch-up could otherwise be the sync waited for, before the
    # heard run has even begun.
    gatekeeper.says_opened = False
    sandbox = by_program(house=by_do(heard=failing, sync=answered(SYNC_BEGIN, LISTEN)))
    deps = deps_with(session_factory, live_clock, sandbox, gatekeeper, [])
    async with supervising(deps, gatekeeper):
        listen_id = await listened(deps, tool)
        gatekeeper.hear(listen_id, [event("light.a", "on")])
        await until(lambda: asyncio.sleep(0, ran_with(sandbox, "sync")))
        await asyncio.sleep(0.3)  # time for a second catch-up, were there one
    assert len(ran_with(sandbox, "heard")) == 1
    assert ran_with(sandbox, "sync") == [{"do": "sync"}]


async def test_two_heard_runs_of_one_listen_never_overlap(session_factory, live_clock, alex):
    running = 0
    most = 0

    async def slow_heard(request: RunRequest, ask: FakeAsk) -> Any:
        nonlocal running, most
        running += 1
        most = max(most, running)
        await asyncio.sleep(0.1)
        running -= 1
        return None

    tool = await add_tool(session_factory, "house", HOME_SHEET["operations"])
    await opened(session_factory, "house")
    await house_account(session_factory, alex)
    gatekeeper = FakeListens()
    sandbox = by_program(house=by_do(heard=slow_heard))
    deps = deps_with(session_factory, live_clock, sandbox, gatekeeper, [])
    async with supervising(deps, gatekeeper):
        listen_id = await listened(deps, tool)
        for number in range(12):
            gatekeeper.hear(listen_id, [event(f"light.l{number}", "on")])
            await asyncio.sleep(0.03)

        async def all_heard() -> bool:
            heard = ran_with(sandbox, "heard")
            return sum(len(one["events"]) for one in heard) == 12 and running == 0  # type: ignore[arg-type, misc]

        await until(all_heard)
    assert most == 1
    # Merged: fewer runs than batches, none of the events lost.
    assert len(ran_with(sandbox, "heard")) < 12


async def test_a_new_listen_catches_up_once_its_opening_is_said_never_before(
    session_factory, live_clock, alex
):
    # Ledger R36: what changed between the sync's reading and the subscription holding is missed
    # unless the tool catches up after the gatekeeper says the listen opened.
    tool = await add_tool(session_factory, "house", HOME_SHEET["operations"])
    await opened(session_factory, "house")
    await house_account(session_factory, alex)
    gatekeeper = FakeListens()
    gatekeeper.says_opened = False
    sandbox = by_program(house=by_do(sync=answered(SYNC_BEGIN, LISTEN)))
    deps = deps_with(session_factory, live_clock, sandbox, gatekeeper, [])
    async with supervising(deps, gatekeeper):
        await asyncio.sleep(0.2)  # the supervisor's first reading is past: this listen is new
        listen_id = await listened(deps, tool)
        await until(lambda: asyncio.sleep(0, gatekeeper.opened))
        await asyncio.sleep(0.3)
        assert ran_with(sandbox, "sync") == []  # not before the subscription holds
        gatekeeper.hear(listen_id, [], state="opened")
        await until(lambda: asyncio.sleep(0, ran_with(sandbox, "sync")))
        await asyncio.sleep(0.3)
    assert ran_with(sandbox, "sync") == [{"do": "sync"}]


async def test_a_reopened_listen_runs_sync(session_factory, live_clock, alex):
    tool = await add_tool(session_factory, "house", HOME_SHEET["operations"])
    await opened(session_factory, "house")
    await house_account(session_factory, alex)
    gatekeeper = FakeListens()
    gatekeeper.says_opened = False  # the reopening alone
    sandbox = by_program(house=by_do(sync=answered(SYNC_BEGIN, LISTEN)))
    deps = deps_with(session_factory, live_clock, sandbox, gatekeeper, [])
    async with supervising(deps, gatekeeper):
        listen_id = await listened(deps, tool)
        await until(lambda: asyncio.sleep(0, gatekeeper.opened))
        assert ran_with(sandbox, "sync") == []
        gatekeeper.reopen(listen_id)
        await until(lambda: asyncio.sleep(0, ran_with(sandbox, "sync")))
        await asyncio.sleep(0.3)
    # Synced once; the sync's own listen, the same, opened nothing again.
    assert ran_with(sandbox, "sync") == [{"do": "sync"}]
    assert len(gatekeeper.opened) == 1


async def test_a_listen_lost_by_the_gatekeeper_is_opened_again_and_sync_runs(
    session_factory, live_clock, alex
):
    tool = await add_tool(session_factory, "house", HOME_SHEET["operations"])
    await opened(session_factory, "house")
    await house_account(session_factory, alex)
    gatekeeper = FakeListens()
    sandbox = by_program(house=by_do(sync=answered(SYNC_BEGIN, LISTEN)))
    deps = deps_with(session_factory, live_clock, sandbox, gatekeeper, [])
    async with supervising(deps, gatekeeper):
        listen_id = await listened(deps, tool)
        # The first opening is said, and caught up on once.
        await until(lambda: asyncio.sleep(0, ran_with(sandbox, "sync")))
        gatekeeper.lose(listen_id)
        await until(lambda: asyncio.sleep(0, len(gatekeeper.opened) == 2))
        # The new subscription is said in its turn, and caught up on again.
        await until(lambda: asyncio.sleep(0, len(ran_with(sandbox, "sync")) == 2))
        # Heard again after it was opened again.
        gatekeeper.hear(listen_id, [event("light.a", "on")])
        await until(lambda: asyncio.sleep(0, ran_with(sandbox, "heard")))
    assert [one.id for one in gatekeeper.opened] == [listen_id, listen_id]
    assert ran_with(sandbox, "sync") == [{"do": "sync"}, {"do": "sync"}]


async def test_a_listen_is_held_only_while_the_gatekeeper_holds_it(
    session_factory, live_clock, alex
):
    # Review W4: access reads a thing as now only while its listen is held, not while its row
    # merely says open.
    tool = await add_tool(session_factory, "house", HOME_SHEET["operations"])
    await opened(session_factory, "house")
    await house_account(session_factory, alex)
    gatekeeper = FakeListens()
    sandbox = by_program(house=by_do(sync=answered(SYNC_BEGIN, LISTEN)))
    deps = deps_with(session_factory, live_clock, sandbox, gatekeeper, [])
    async with supervising(deps, gatekeeper):
        listen_id = await listened(deps, tool)
        await until(lambda: asyncio.sleep(0, is_held(uuid.UUID(str(listen_id)))))
    assert not is_held(uuid.UUID(str(listen_id)))


async def tool_state(session_factory, tool: MadeTool, state: str) -> None:
    async with session_factory() as writer:
        row = await writer.get(MadeTool, tool.id)
        assert row is not None
        row.state = state
        await writer.commit()


async def test_a_tool_set_aside_then_restored_catches_up_on_what_it_missed(
    session_factory, live_clock, alex
):
    """Set aside, a tool's listen is dropped (the house is not heard meanwhile); restored, it is
    held again and its tool catches up at once, as after a reconnection."""
    tool = await add_tool(session_factory, "house", HOME_SHEET["operations"])
    await opened(session_factory, "house")
    await house_account(session_factory, alex)
    gatekeeper = FakeListens()
    sandbox = by_program(house=by_do(sync=answered(SYNC_BEGIN, LISTEN)))
    deps = deps_with(session_factory, live_clock, sandbox, gatekeeper, [])
    async with supervising(deps, gatekeeper):
        listen_id = await listened(deps, tool)
        await until(lambda: asyncio.sleep(0, gatekeeper.opened))
        # Caught up once its first opening is said (R36).
        await until(lambda: asyncio.sleep(0, ran_with(sandbox, "sync")))
        await tool_state(session_factory, tool, "set_aside")
        await until(lambda: asyncio.sleep(0, listen_id in gatekeeper.closed))
        assert ran_with(sandbox, "sync") == [{"do": "sync"}]
        await tool_state(session_factory, tool, "ready")
        await until(lambda: asyncio.sleep(0, len(ran_with(sandbox, "sync")) >= 2))
    assert [one.id for one in gatekeeper.opened] == [listen_id, listen_id]
    assert ran_with(sandbox, "sync") == [{"do": "sync"}] * 2


# A tool of the assistant's own that is not ``home``: its listen names the operation that catches
# up on what it may have missed (``catch_up``), or none.
BELL_OPERATIONS: dict[str, Any] = {
    "watch": {"says": "Hears the doorbell.", "risks": []},
    "heard": {"says": "Takes in what the doorbell said.", "risks": []},
    "refresh": {"says": "Reads the doorbell again.", "risks": []},
    "ring": {"says": "Rings the doorbell.", "risks": ["physical"]},
}
BELL_WS = f"ws://{HA_HOST}:{HA_PORT}/bell"
BELL_LISTEN: dict[str, Any] = {
    "do": "listen",
    "url": BELL_WS,
    "opening": [{"send": {"listen": "rings"}}],
    "keep": {"id": "id", "state": "state"},
    "then": "heard",
}
WATCH_BEGIN: JsonObject = {"do": "begin", "operation": "watch"}


async def test_a_reopened_listen_relaunches_the_operation_its_tool_named(
    session_factory, live_clock, alex
):
    tool = await add_tool(session_factory, "bell", BELL_OPERATIONS)
    await opened(session_factory, "bell")
    gatekeeper = FakeListens()
    gatekeeper.says_opened = False  # the reopening alone
    sandbox = by_program(
        bell=by_do(start=answered(WATCH_BEGIN, {**BELL_LISTEN, "catch_up": "refresh"}))
    )
    deps = deps_with(session_factory, live_clock, sandbox, gatekeeper, [])
    async with supervising(deps, gatekeeper):
        listen_id = await listened(deps, tool)
        await until(lambda: asyncio.sleep(0, gatekeeper.opened))
        gatekeeper.reopen(listen_id)
        await until(lambda: asyncio.sleep(0, ran_with(sandbox, "refresh")))
        await asyncio.sleep(0.3)
    # The operation the tool named, never one the core knows of another tool.
    assert ran_with(sandbox, "refresh") == [{"do": "refresh"}]
    assert ran_with(sandbox, "sync") == []


async def test_a_listen_that_names_no_catch_up_relaunches_nothing(
    session_factory, live_clock, alex
):
    tool = await add_tool(session_factory, "bell", BELL_OPERATIONS)
    await opened(session_factory, "bell")
    gatekeeper = FakeListens()
    sandbox = by_program(bell=by_do(start=answered(WATCH_BEGIN, BELL_LISTEN)))
    deps = deps_with(session_factory, live_clock, sandbox, gatekeeper, [])
    async with supervising(deps, gatekeeper):
        listen_id = await listened(deps, tool)
        await until(lambda: asyncio.sleep(0, gatekeeper.opened))
        gatekeeper.reopen(listen_id)
        await until(lambda: asyncio.sleep(0, gatekeeper.drained(listen_id)))
        gatekeeper.lose(listen_id)
        await until(lambda: asyncio.sleep(0, len(gatekeeper.opened) == 2))
        await asyncio.sleep(0.3)
    # Only the launch that listened ran.
    assert [one.entry["arguments"] for one in sandbox.runs] == [{"do": "start"}]


async def test_catch_up_must_be_a_riskless_operation_of_the_tool(session_factory, live_clock, alex):
    tool = await add_tool(session_factory, "bell", BELL_OPERATIONS)
    await opened(session_factory, "bell")
    gatekeeper = FakeListens()
    sandbox = by_program(
        bell=by_do(
            start=answered(
                WATCH_BEGIN,
                {**BELL_LISTEN, "catch_up": "ring"},
                {**BELL_LISTEN, "catch_up": "nothing_like_it"},
                {**BELL_LISTEN, "catch_up": "Not a name"},
            )
        )
    )
    deps = deps_with(session_factory, live_clock, sandbox, gatekeeper, [])
    came = await launch(deps, tool.id, arguments={"do": "start"}, for_whom=HOUSE, cause="trigger")
    assert came.result == [
        None,
        {"refused": "not_riskless"},
        {"refused": "unknown_operation"},
        {"refused": "not_valid"},
    ]
    async with session_factory() as reader:
        assert (await reader.scalars(select(Listen))).all() == []


async def test_a_closed_listen_is_never_opened_again(session_factory, live_clock, alex):
    tool = await add_tool(session_factory, "house", HOME_SHEET["operations"])
    await opened(session_factory, "house")
    await house_account(session_factory, alex)
    gatekeeper = FakeListens()
    gatekeeper.says_opened = False  # closed before its subscription held
    sandbox = by_program(house=by_do())
    woken: list[Any] = []
    deps = deps_with(session_factory, live_clock, sandbox, gatekeeper, woken)
    async with supervising(deps, gatekeeper):
        listen_id = await listened(deps, tool)
        await until(lambda: asyncio.sleep(0, gatekeeper.opened))
        gatekeeper.hear(listen_id, [], state="closed", reason="account_not_found")

        async def closed() -> Listen | None:
            async with session_factory() as reader:
                row = await reader.get(Listen, uuid.UUID(listen_id))
                return row if row is not None and row.state == "closed" else None

        row = await until(closed)
        # Domo is told once the row is kept: waited for before the supervisor stops.
        await until(lambda: asyncio.sleep(0, woken))
        await asyncio.sleep(0.3)
    assert row is not None and row.last_error == "account_not_found"
    assert len(gatekeeper.opened) == 1
    assert ran_with(sandbox, "sync") == []
    # The house no longer hears it: that is in the journal, and Domo is told, as a tool in
    # trouble (the owner's wake), with the reason code alone.
    async with session_factory() as reader:
        lines = (
            await reader.scalars(select(AuditEntry).where(AuditEntry.action == "listen.closed"))
        ).all()
    [line] = lines
    assert line.actor == "domo"
    assert line.details == {"tool": "house", "listen": listen_id, "reason": "account_not_found"}
    [(whom, [told])] = woken
    assert whom == alex.id and told.tool == "house"
    assert told.content["trouble"] == "listen_closed"
    assert told.content["reason"] == "account_not_found"


class BrokenListens(FakeListens):
    """A gatekeeper whose ``next`` fails in a way the follower does not expect, every time (as
    a database that fails under it would): its follower ends."""

    def __init__(self) -> None:
        super().__init__()
        # Broken before anything is said: the catch-up waits for an opening said (R36).
        self.says_opened = False

    async def listen_next(self, listen_id: str, after: int) -> ListenBatch:
        await asyncio.sleep(0.01)
        raise RuntimeError("broken")


class StillClock:
    """The supervisor's monotonic clock, standing still until a test moves it: what a listen
    waits for is checked by the readings of the listens it lets pass, never by a clock a paused
    machine stretches."""

    def __init__(self) -> None:
        self.now = 1_000.0

    def monotonic(self) -> float:
        return self.now


async def test_a_listen_that_keeps_failing_is_followed_again_later_each_time(
    session_factory, live_clock, alex, monkeypatch: pytest.MonkeyPatch
):
    clock = StillClock()
    monkeypatch.setattr(listening_module, "time", clock)
    readings = [0]
    read_listens = listening_module._to_hold  # noqa: SLF001 - what the supervisor reads

    async def counted(deps: LaunchDeps) -> Any:
        readings[0] += 1
        return await read_listens(deps)

    monkeypatch.setattr(listening_module, "_to_hold", counted)

    async def readings_pass(count: int) -> None:
        """``count`` more readings of the listens by the supervisor."""
        until_then = readings[0] + count
        await until(lambda: asyncio.sleep(0, readings[0] >= until_then))

    tool = await add_tool(session_factory, "house", HOME_SHEET["operations"])
    await opened(session_factory, "house")
    await house_account(session_factory, alex)
    gatekeeper = BrokenListens()
    sandbox = by_program(house=by_do())
    deps = deps_with(session_factory, live_clock, sandbox, gatekeeper, [])
    async with supervising(deps, gatekeeper):
        await listened(deps, tool)
        await until(lambda: asyncio.sleep(0, len(gatekeeper.opened) >= 2))
        # Followed again once, then it waits: the token is not sent again at every reading of
        # the listens, however many pass. (It catches up once an opening is said, R36.)
        await readings_pass(5)
        assert len(gatekeeper.opened) == 2
        # Once its wait has passed, followed once more; then it waits longer.
        clock.now += restart_wait(0)
        await until(lambda: asyncio.sleep(0, len(gatekeeper.opened) >= 3))
        await readings_pass(5)
        assert len(gatekeeper.opened) == 3
        clock.now += restart_wait(0)
        await readings_pass(5)
        assert len(gatekeeper.opened) == 3
        clock.now += restart_wait(1)
        await until(lambda: asyncio.sleep(0, len(gatekeeper.opened) >= 4))


async def test_a_when_trigger_fires_only_on_its_match(session_factory, live_clock, alex, dana):
    alarm_set = answered(
        {"do": "begin", "operation": "run"},
        {
            "do": "when",
            "listen_tool": "house",
            "match": {"id": "alarm_control_panel.house", "state": "armed_away"},
            "arguments": {"n": 7},
        },
    )
    tool = await add_tool(session_factory, "house", HOME_SHEET["operations"])
    lights = await add_tool(session_factory, "lights")
    await opened(session_factory, "house")
    await house_account(session_factory, alex)
    gatekeeper = FakeListens()
    sandbox = by_program(house=by_do(), lights=by_do(start=alarm_set))
    deps = deps_with(session_factory, live_clock, sandbox, gatekeeper, [])
    async with supervising(deps, gatekeeper):
        listen_id = await listened(deps, tool)
        came = await launch(
            deps, lights.id, arguments={"do": "start"}, for_whom=ForWhom(dana), cause="trigger"
        )
        assert came.status == "done"
        [_, set_] = came.result  # type: ignore[misc]
        assert isinstance(set_, dict) and "trigger" in set_, set_
        gatekeeper.hear(
            listen_id,
            [
                event("alarm_control_panel.house", "disarmed"),
                event("light.hall", "armed_away"),
                event("alarm_control_panel.house", "armed_away"),
            ],
        )
        await until(lambda: asyncio.sleep(0, len(sandbox.runs) >= 4))
        await asyncio.sleep(0.3)
    lights_runs = [
        request.entry
        for request in sandbox.runs
        if request.entry["arguments"].get("n") == 7  # type: ignore[union-attr]
    ]
    [entry] = lights_runs
    assert entry["arguments"] == {
        "n": 7,
        "events": [event("alarm_control_panel.house", "armed_away")],
    }
    # Launched for whom it was set.
    assert entry["for"] == "Dana"
    async with session_factory() as reader:
        of_lights = select(MadeToolTrigger).where(MadeToolTrigger.tool_id == lights.id)
        trigger = (await reader.scalars(of_lights)).one()
    assert (trigger.kind, trigger.match) == (
        "event",
        {"id": "alarm_control_panel.house", "state": "armed_away"},
    )


async def test_listen_to_an_address_not_open_is_refused(session_factory, live_clock, alex):
    tool = await add_tool(session_factory, "house", HOME_SHEET["operations"])
    await opened(session_factory, "house", HA_HOST, 9999)
    await house_account(session_factory, alex)
    gatekeeper = FakeListens()
    sandbox = by_program(
        house=by_do(
            start=answered(
                SYNC_BEGIN,
                LISTEN,
                {**LISTEN, "url": f"wss://{HA_HOST}:{HA_PORT}/api/websocket"},
                {**LISTEN, "url": "ws://example.com:8123/api/websocket"},
            )
        )
    )
    deps = deps_with(session_factory, live_clock, sandbox, gatekeeper, [])
    came = await launch(deps, tool.id, arguments={"do": "start"}, for_whom=HOUSE, cause="trigger")
    assert came.result == [
        None,
        {"refused": "closed_address"},
        {"refused": "closed_address"},
        {"refused": "closed_address"},
    ]
    async with session_factory() as reader:
        assert (await reader.scalars(select(Listen))).all() == []


async def test_then_must_be_a_riskless_operation_of_the_tool(session_factory, live_clock, alex):
    tool = await add_tool(session_factory, "house", HOME_SHEET["operations"])
    await opened(session_factory, "house")
    await house_account(session_factory, alex)
    gatekeeper = FakeListens()
    sandbox = by_program(
        house=by_do(
            start=answered(
                SYNC_BEGIN, {**LISTEN, "then": "act"}, {**LISTEN, "then": "nothing_like_it"}
            )
        )
    )
    deps = deps_with(session_factory, live_clock, sandbox, gatekeeper, [])
    came = await launch(deps, tool.id, arguments={"do": "start"}, for_whom=HOUSE, cause="trigger")
    assert came.result == [None, {"refused": "not_riskless"}, {"refused": "unknown_operation"}]
    async with session_factory() as reader:
        assert (await reader.scalars(select(Listen))).all() == []


async def test_event_launches_do_not_use_up_the_day_s_launches(session_factory, live_clock, alex):
    tool = await add_tool(session_factory, "house", HOME_SHEET["operations"])
    async with session_factory() as writer:
        row = await writer.get(MadeTool, tool.id)
        assert row is not None
        await set_for_tool(writer, row, {"launches_per_day": 3})
        await writer.commit()
    await opened(session_factory, "house")
    await house_account(session_factory, alex)
    gatekeeper = FakeListens()
    sandbox = by_program(house=by_do())
    deps = deps_with(session_factory, live_clock, sandbox, gatekeeper, [])
    async with supervising(deps, gatekeeper):
        listen_id = await listened(deps, tool)
        for number in range(6):
            gatekeeper.hear(listen_id, [event(f"light.l{number}", "on")])
            await until(lambda n=number: asyncio.sleep(0, len(ran_with(sandbox, "heard")) > n))
    async with session_factory() as reader:
        row = await reader.get(MadeTool, tool.id)
        assert row is not None
    assert len(ran_with(sandbox, "heard")) == 6
    # Only the launch that listened was counted, never its catch-up once the listen opened (R36,
    # review W9); the tool is still ready.
    assert (row.state, row.launches_today) == ("ready", 1)


async def heard_lines(session_factory) -> list[AuditEntry]:
    async with session_factory() as reader:
        found = await reader.scalars(
            select(AuditEntry).where(AuditEntry.action == "listen.heard").order_by(AuditEntry.id)
        )
        return list(found.all())


async def test_the_journal_has_one_line_a_minute_per_listen(session_factory, live_clock, alex):
    tool = await add_tool(session_factory, "house", HOME_SHEET["operations"])
    await opened(session_factory, "house")
    await house_account(session_factory, alex)
    gatekeeper = FakeListens()
    # The opening unsaid: its catch-up's line could land before or after the lines counted once
    # the tool listened.
    gatekeeper.says_opened = False
    sandbox = by_program(house=by_do())
    deps = deps_with(session_factory, live_clock, sandbox, gatekeeper, [])
    async with session_factory() as reader:
        before = len((await reader.scalars(select(AuditEntry))).all())
    async with supervising(deps, gatekeeper):
        listen_id = await listened(deps, tool)
        async with session_factory() as reader:
            listened_lines = len((await reader.scalars(select(AuditEntry))).all())
        for number in range(5):
            gatekeeper.hear(listen_id, [event(f"light.l{number}", "on")], dropped=1)
            await until(lambda n=number: asyncio.sleep(0, len(ran_with(sandbox, "heard")) > n))
        await asyncio.sleep(0.2)
        assert len(await heard_lines(session_factory)) == 1
        live_clock.advance(timedelta(seconds=61))
        gatekeeper.hear(listen_id, [event("light.z", "on")])
        await until(lambda: asyncio.sleep(0, len(ran_with(sandbox, "heard")) == 6))
        await until(lambda: heard_lines_more_than(session_factory, 1))

        async def a_line_a_sync() -> bool:
            # A sync that began may not have written its line yet: waited for while the listen
            # runs, not raced.
            syncs = len(ran_with(sandbox, "sync"))
            async with session_factory() as reader:
                after = len((await reader.scalars(select(AuditEntry))).all())
            return after - listened_lines == 2 + syncs

        await until(a_line_a_sync)
    lines = await heard_lines(session_factory)
    assert len(lines) == 2
    assert all(line.actor == "domo" for line in lines)
    assert all(line.details["tool"] == "house" for line in lines)

    def summed(key: str) -> int:
        return sum(int(str(line.details[key])) for line in lines)

    assert (summed("events"), summed("dropped"), summed("launches")) == (6, 5, 6)
    # Nothing else of the event launches is written: not one line a launch. The events dropped
    # on the way had the tool catch up: those runs of its sync are launches like any other, each
    # with its line (access keeps no line of its own: level 0 decides them).
    assert ran_with(sandbox, "sync")
    assert listened_lines > before


async def heard_lines_more_than(session_factory, count: int) -> bool:
    return len(await heard_lines(session_factory)) > count


def test_the_wait_before_following_a_failing_listen_again_is_bounded():
    assert [restart_wait(times) for times in range(8)] == [1, 2, 4, 8, 16, 32, 60, 60]
    # Failing for days never overflows, nor waits longer than a minute.
    assert restart_wait(5_000) == 60


# --- catch-ups bounded (the review of the waves, Important 2) ------------------------------------


async def tool_row(session_factory, tool: MadeTool) -> MadeTool:
    async with session_factory() as reader:
        row = await reader.get(MadeTool, tool.id)
        assert row is not None
        return row


async def test_a_heard_that_keeps_failing_sets_its_tool_aside_though_each_catch_up_works(
    session_factory, live_clock, alex
):
    """A catch-up done never ends the tool's failures in a row: a ``heard`` that keeps failing,
    each failure caught up by a sync that works, sets its tool aside for its own failures, as any
    tool that keeps failing, instead of syncing the house after every event."""

    async def failing(request: RunRequest, ask: FakeAsk) -> Any:
        await ask({"do": "begin", "operation": "heard"})
        await ask({"do": "nothing_of_the_kind"})
        return None

    tool = await add_tool(session_factory, "house", HOME_SHEET["operations"])
    await opened(session_factory, "house")
    await house_account(session_factory, alex)
    gatekeeper = FakeListens()
    # The opening unsaid: its catch-up could be the sync waited for, and the next event then
    # merged with one whose run has not begun.
    gatekeeper.says_opened = False
    sandbox = by_program(house=by_do(heard=failing, sync=answered(SYNC_BEGIN, LISTEN)))
    deps = deps_with(session_factory, live_clock, sandbox, gatekeeper, [])
    async with supervising(deps, gatekeeper):
        listen_id = await listened(deps, tool)
        for number in range(1, 3):
            gatekeeper.hear(listen_id, [event(f"light.l{number}", "on")])
            await until(lambda: asyncio.sleep(0, len(ran_with(sandbox, "heard")) >= number))  # noqa: B023
            await until(lambda: asyncio.sleep(0, len(ran_with(sandbox, "sync")) >= number))  # noqa: B023
        twice = await until(lambda: _failed_twice(session_factory, tool))
        assert twice is not None and twice.state == "ready"
        gatekeeper.hear(listen_id, [event("light.l3", "on")])

        async def aside() -> MadeTool | None:
            found = await tool_row(session_factory, tool)
            return found if found.state == "set_aside" else None

        row = await until(aside)
    assert row is not None and "3 times in a row" in (row.aside_reason or "")
    assert len(ran_with(sandbox, "heard")) == 3


async def _failed_twice(session_factory, tool: MadeTool) -> MadeTool | None:
    """The tool's row once its last two runs of ``heard`` failed and its syncs have ended."""
    row = await tool_row(session_factory, tool)
    return row if row.failures_in_a_row == 2 else None


async def test_catch_ups_are_bounded_by_the_hour_and_none_is_lost(
    session_factory, live_clock, alex, monkeypatch: pytest.MonkeyPatch
):
    """A source the gatekeeper keeps dropping (a sustained storm) makes a catch-up asked at every
    batch: they go ``CATCH_UPS_PER_HOUR`` an hour at most; one asked past it waits for its turn,
    all asked meanwhile go together, and it runs once the hour has passed."""
    clock = StillClock()
    monkeypatch.setattr(listening_module, "time", clock)
    monkeypatch.setattr(listening_module, "CATCH_UPS_PER_HOUR", 2)
    monkeypatch.setattr(listening_module, "CATCH_UP_RECHECK_SECONDS", 0.01)
    tool = await add_tool(session_factory, "house", HOME_SHEET["operations"])
    await opened(session_factory, "house")
    await house_account(session_factory, alex)
    gatekeeper = FakeListens()
    # The opening unsaid: its catch-up would take one of the hour's two, and could be the sync
    # waited for while the next batch merges with one whose run has not begun.
    gatekeeper.says_opened = False
    sandbox = by_program(house=by_do(sync=answered(SYNC_BEGIN, LISTEN)))
    deps = deps_with(session_factory, live_clock, sandbox, gatekeeper, [])
    async with supervising(deps, gatekeeper):
        listen_id = await listened(deps, tool)
        for number in range(1, 3):
            gatekeeper.hear(listen_id, [event(f"light.l{number}", "on")], dropped=5)
            await until(lambda: asyncio.sleep(0, len(ran_with(sandbox, "heard")) >= number))  # noqa: B023
            await until(lambda: asyncio.sleep(0, len(ran_with(sandbox, "sync")) >= number))  # noqa: B023
        for number in range(3, 6):
            gatekeeper.hear(listen_id, [event(f"light.l{number}", "on")], dropped=5)
            await until(lambda: asyncio.sleep(0, len(ran_with(sandbox, "heard")) >= number))  # noqa: B023
        assert len(ran_with(sandbox, "sync")) == 2
        clock.now += 3_600
        await until(lambda: asyncio.sleep(0, len(ran_with(sandbox, "sync")) >= 3))
        assert len(ran_with(sandbox, "heard")) == 5
    # The three asked past the bound went as one.
    assert len(ran_with(sandbox, "sync")) == 3
    # The wait is never silent: one audit line says it, however many asked meanwhile.
    async with session_factory() as reader:
        waits = (
            await reader.scalars(
                select(AuditEntry).where(AuditEntry.action == "listen.catch_up_waits")
            )
        ).all()
    [wait] = waits
    assert wait.actor == "domo"
    assert wait.details == {"tool": "house", "listen": listen_id, "per_hour": 2}


def test_the_tests_opening_is_the_home_tools_own():
    """The opening these tests play against the fake gatekeeper is the one the starter ``home``
    really sends and waits for, its last answer included (the subscription's result)."""
    tree = ast.parse(HOME_CODE)
    [found] = [
        node.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "OPENING" for t in node.targets)
    ]
    assert ast.literal_eval(found) == OPENING
