"""The listen: a WebSocket the gatekeeper holds open for the core, against a local server.

The far side is a ``websockets`` server on 127.0.0.1, which the fake resolver of ``test_out``
gives for the test names; the zone of that address is "house" unless a case says otherwise.
"""

import asyncio
import json
import ssl
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from typing import Any

import domo_gatekeeper.listen as listen_module
import httpx
import pytest
from domo_common.gatekeeper_api import ListenBatch, ListenOpen, Zone
from domo_gatekeeper.errors import OutRefused
from domo_gatekeeper.internal_api import create_internal_app
from domo_gatekeeper.listen import Listens
from domo_gatekeeper.providers import ProviderRegistry
from domo_gatekeeper.reach import IPAddress
from domo_gatekeeper.secret_requests import SecretRequestStore
from domo_gatekeeper.vault import Vault
from test_out import (
    LOCAL,
    TOKEN,
    Pki,
    make_relay,
    pki,  # noqa: F401 - the fixture, for wss
    put_token,
)
from websockets.asyncio.server import ServerConnection, serve

CORE_TOKEN = "core-token-for-tests"
BEARER = {"authorization": f"Bearer {CORE_TOKEN}"}

Script = Callable[[ServerConnection], Awaitable[None]]


# --- The far side ---------------------------------------------------------------------------------


class FarSide:
    """A local WebSocket server: each connection plays ``script``; what the gatekeeper sent on
    every connection is in ``received``, and ``connections`` counts them."""

    def __init__(self, script: Script, *, tls: ssl.SSLContext | None = None) -> None:
        self._script = script
        self._tls = tls
        self.received: list[Any] = []
        self.connections = 0
        self.port = 0
        self._server: Any = None

    async def __aenter__(self) -> "FarSide":
        self._server = await serve(self._handle, "127.0.0.1", 0, max_size=None, ssl=self._tls)
        self.port = next(iter(self._server.sockets)).getsockname()[1]
        return self

    async def __aexit__(self, *exc: object) -> None:
        self._server.close()
        await self._server.wait_closed()

    async def _handle(self, connection: ServerConnection) -> None:
        self.connections += 1
        await self._script(_Recorded(connection, self.received))  # type: ignore[arg-type]


class _Recorded:
    """A server connection that notes every message it receives."""

    def __init__(self, connection: ServerConnection, received: list[Any]) -> None:
        self._connection = connection
        self._received = received
        self.request = connection.request

    async def recv(self) -> Any:
        message = await self._connection.recv()
        self._received.append(json.loads(message))
        return message

    async def send(self, message: Any) -> None:
        await self._connection.send(message)

    async def close(self, code: int = 1000) -> None:
        await self._connection.close(code)

    async def wait_closed(self) -> None:
        await self._connection.wait_closed()


async def hold(connection: ServerConnection) -> None:
    """Keep the connection open until the gatekeeper closes it."""
    await connection.wait_closed()


def a_house_script(events: Sequence[Any], *, then: Script = hold) -> Script:
    """A small house: asks for the token, checks it, takes a subscription, then sends ``events``."""

    async def script(connection: ServerConnection) -> None:
        await connection.send(json.dumps({"type": "auth_required"}))
        auth = json.loads(await connection.recv())
        if auth.get("access_token") != TOKEN:
            await connection.send(json.dumps({"type": "auth_invalid"}))
            return
        await connection.send(json.dumps({"type": "auth_ok"}))
        await connection.recv()  # the subscription
        await connection.send(json.dumps({"id": 1, "type": "result", "success": True}))
        for event in events:
            await connection.send(event if isinstance(event, str | bytes) else json.dumps(event))
        await then(connection)

    return script


def an_event(entity: str, state: str, **extra: Any) -> dict[str, Any]:
    return {
        "id": 1,
        "type": "event",
        "event": {"data": {"entity_id": entity, "new_state": {"state": state, **extra}}},
    }


HOUSE_OPENING: list[dict[str, Any]] = [
    {"expect": {"type": "auth_required"}},
    {"send": {"type": "auth", "access_token": "$secret"}},
    {"expect": {"type": "auth_ok"}},
    {"send": {"id": 1, "type": "subscribe_events", "event_type": "state_changed"}},
    {"expect": {"type": "result", "success": True}},
]
HOUSE_KEEP = {"entity": "event.data.entity_id", "state": "event.data.new_state.state"}


def listen_to(
    port: int,
    *,
    id: str = "home.events",
    url: str | None = None,
    host: str = "device.test",
    open_port: int | None = None,
    account: str | None = "device:token",
    opening: Sequence[Mapping[str, Any]] | None = None,
    keep: Mapping[str, str] | None = None,
    when: Mapping[str, Any] | None = None,
    expect_zone: Zone = "house",
) -> ListenOpen:
    return ListenOpen.model_validate(
        {
            "id": id,
            "url": url or f"ws://{host}:{port}/api/websocket",
            "open": {"host": host, "port": open_port or port},
            "account": account,
            "opening": list(HOUSE_OPENING if opening is None else opening),
            "keep": dict(HOUSE_KEEP if keep is None else keep),
            "when": dict({"type": "event"} if when is None else when),
            "expect_zone": expect_zone,
        }
    )


def make_listens(
    vault: Vault,
    *,
    zones: Mapping[IPAddress, Zone] | None = None,
    tls: ssl.SSLContext | None = None,
) -> Listens:
    relay = make_relay(vault, zones=zones)
    return Listens(vault=vault, relay=relay, ssl_context=tls or ssl.create_default_context())


@asynccontextmanager
async def listening(vault: Vault, **kwargs: Any) -> AsyncIterator[Listens]:
    listens = make_listens(vault, **kwargs)
    try:
        yield listens
    finally:
        await listens.close_all()


async def batches_until(
    listens: Listens,
    id: str,
    done: Callable[[list[dict[str, Any]], list[ListenBatch]], bool],
    *,
    seconds: float = 8.0,
) -> tuple[list[dict[str, Any]], list[ListenBatch]]:
    """Ask for batches until ``done`` says enough (every event so far, every batch so far)."""
    events: list[dict[str, Any]] = []
    batches: list[ListenBatch] = []
    after = 0
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        batch = await listens.next(id, after)
        assert batch is not None
        batches.append(batch)
        events += batch.events
        after = batch.last
        if done(events, batches):
            return events, batches
    raise AssertionError(f"not done in time: {events!r} {batches!r}")


def at_least(count: int) -> Callable[[list[dict[str, Any]], list[ListenBatch]], bool]:
    return lambda events, _: len(events) >= count


# --- The listen -----------------------------------------------------------------------------------


async def test_the_opening_is_sent_with_the_secret_put_in_and_events_come_projected(vault):
    put_token(vault)
    script = a_house_script([an_event("light.kitchen", "on", brightness=200)])
    async with FarSide(script) as far, listening(vault) as listens:
        await listens.open(listen_to(far.port))
        events, batches = await batches_until(listens, "home.events", at_least(1))
    assert far.received[0] == {"type": "auth", "access_token": TOKEN}
    assert far.received[1]["type"] == "subscribe_events"
    # Only the kept paths, under the names the core gave them.
    assert events == [{"entity": "light.kitchen", "state": "on"}]
    # The first opening is said once (R36), in the batch that brings the event or before it;
    # every batch after it is open (review W9: never twice opened). A loaded runner may ask
    # before the subscription holds: those batches are still opening.
    states = [batch.state for batch in batches]
    assert states.count("opened") == 1
    first = states.index("opened")
    assert set(states[:first]) <= {"opening"} and set(states[first + 1 :]) <= {"open"}
    assert batches[-1].dropped == 0


async def test_the_first_opening_is_said_once_the_subscription_holds(vault):
    # What changed in the house before the subscription held is missed: the first opening is
    # news too (``opened``, said once), so the core has the tool catch up after it (R36).
    put_token(vault)
    async with FarSide(a_house_script([])) as far, listening(vault) as listens:
        await listens.open(listen_to(far.port))
        _, batches = await batches_until(
            listens, "home.events", lambda _, b: b[-1].state != "opening"
        )
        assert far.received[1]["type"] == "subscribe_events"
        assert batches[-1].state == "opened" and batches[-1].reason is None
        after = await listens.next("home.events", batches[-1].last)
    assert after is not None and after.state == "open"


async def test_only_messages_matching_when_are_kept(vault):
    put_token(vault)
    script = a_house_script(
        [
            {"type": "pong", "id": 2},
            an_event("light.hall", "off"),
            "not json at all",
            json.dumps([1, 2, 3]),
            b"\x00binary",
            an_event("light.desk", "on"),
        ]
    )
    async with FarSide(script) as far, listening(vault) as listens:
        await listens.open(listen_to(far.port))
        events, _ = await batches_until(listens, "home.events", at_least(2))
    assert events == [
        {"entity": "light.hall", "state": "off"},
        {"entity": "light.desk", "state": "on"},
    ]


async def test_a_missing_path_or_a_value_that_is_not_a_scalar_is_omitted(vault):
    put_token(vault)
    long_text = "x" * 201
    script = a_house_script(
        [
            {"type": "event", "event": {"data": {"entity_id": "sensor.a"}}},
            {"type": "event", "event": {"data": {"entity_id": ["a"], "new_state": long_text}}},
            {"type": "event", "event": {"data": {"entity_id": 3, "new_state": {"state": None}}}},
        ]
    )
    async with FarSide(script) as far, listening(vault) as listens:
        await listens.open(listen_to(far.port))
        events, _ = await batches_until(listens, "home.events", at_least(3))
    assert events == [{"entity": "sensor.a"}, {}, {"entity": 3, "state": None}]


async def test_next_waits_at_most_a_second(vault, monkeypatch: pytest.MonkeyPatch):
    """With nothing heard, ``next`` waits for something under a bound of a second
    (``NEXT_SECONDS``), then answers an empty batch: the bound it waits under is checked, never a
    clock, which a paused machine stretches."""
    waits: list[float] = []

    class Recording:
        """``asyncio`` as the module reads it, its timeouts noted."""

        def __getattr__(self, name: str) -> Any:
            return getattr(asyncio, name)

        def timeout(self, delay: float) -> asyncio.Timeout:
            waits.append(delay)
            return asyncio.timeout(delay)

    put_token(vault)
    async with FarSide(a_house_script([])) as far, listening(vault) as listens:
        await listens.open(listen_to(far.port))
        monkeypatch.setattr(listen_module, "asyncio", Recording())
        batch = await asyncio.wait_for(listens.next("home.events", 0), 30)
    assert batch is not None and batch.events == []
    assert listen_module.NEXT_SECONDS in waits and listen_module.NEXT_SECONDS == 1.0


async def test_next_answers_as_soon_as_an_event_comes(vault):
    put_token(vault)

    async def later(connection: ServerConnection) -> None:
        await asyncio.sleep(0.3)
        await connection.send(json.dumps(an_event("light.hall", "on")))
        await connection.wait_closed()

    async with FarSide(a_house_script([], then=later)) as far, listening(vault) as listens:
        await listens.open(listen_to(far.port))
        events, _ = await batches_until(listens, "home.events", at_least(1))
        assert events == [{"entity": "light.hall", "state": "on"}]


async def test_past_two_hundred_a_second_events_are_dropped_and_counted(vault):
    put_token(vault)
    flood = [an_event(f"sensor.n{n}", str(n)) for n in range(500)]
    async with FarSide(a_house_script(flood)) as far, listening(vault) as listens:
        started = time.monotonic()
        await listens.open(listen_to(far.port))

        def all_seen(events: list[dict[str, Any]], batches: list[ListenBatch]) -> bool:
            return len(events) + sum(b.dropped for b in batches) >= 500

        events, batches = await batches_until(listens, "home.events", all_seen)
        took = time.monotonic() - started
    dropped = sum(b.dropped for b in batches)
    # Every event is either kept or counted.
    assert len(events) + dropped == 500
    # The flood touched at most ``took + 1`` windows of a second, each keeping 200 at most,
    # whatever a slow machine does to the timing; the first window keeps its full 200.
    windows = int(took) + 1
    assert 200 <= len(events) <= 200 * windows
    assert windows >= 3 or dropped > 0
    # The first ones are the kept ones, in order.
    assert events[0] == {"entity": "sensor.n0", "state": "0"}


async def test_a_far_side_that_drops_at_once_is_not_hammered(vault):
    put_token(vault)

    async def drop_at_once(connection: ServerConnection) -> None:
        await connection.close()

    async with (
        FarSide(a_house_script([], then=drop_at_once)) as far,
        listening(vault) as listens,
    ):
        await listens.open(listen_to(far.port))
        await asyncio.sleep(4.5)
        connections = far.connections
    # Opened at 0, then after 1 s and 2 s more: the wait grows, though each connection opened
    # (reset every time, there would be one a second, 5 by now). The token is sent each time.
    assert 2 <= connections <= 3
    assert len([m for m in far.received if m.get("type") == "auth"]) == connections


async def test_a_dropped_connection_is_reopened_and_said(vault):
    put_token(vault)
    count = {"n": 0}

    async def drop_the_first(connection: ServerConnection) -> None:
        count["n"] += 1
        if count["n"] == 1:
            await connection.close()
            return
        await connection.wait_closed()

    events_then = [an_event("light.hall", "on")]
    script = a_house_script(events_then, then=drop_the_first)
    async with FarSide(script) as far, listening(vault) as listens:
        await listens.open(listen_to(far.port))

        def reopened(events: list[dict[str, Any]], batches: list[ListenBatch]) -> bool:
            return len(events) >= 2 and any(b.state == "reopened" for b in batches)

        events, batches = await batches_until(listens, "home.events", reopened)
        assert far.connections == 2
        # The opening was played again, with the secret put in again.
        assert [m for m in far.received if m.get("type") == "auth"] == [
            {"type": "auth", "access_token": TOKEN}
        ] * 2
        # Said once: the batch after is "open" again.
        after = await listens.next("home.events", batches[-1].last)
    assert after is not None and after.state == "open"
    assert events.count({"entity": "light.hall", "state": "on"}) == 2


async def test_a_secure_listen_checks_the_certificate_of_the_name(
    vault: Vault,
    pki: Pki,  # noqa: F811 - the fixture
):
    put_token(vault, host="site.test")
    script = a_house_script([an_event("light.kitchen", "on")])
    async with (
        FarSide(script, tls=pki.server) as far,
        listening(vault, zones={LOCAL: "internet"}, tls=pki.client) as listens,
    ):
        url = f"wss://site.test:{far.port}/api/websocket"
        await listens.open(listen_to(far.port, host="site.test", url=url, expect_zone="internet"))
        events, _ = await batches_until(listens, "home.events", at_least(1))
    assert events == [{"entity": "light.kitchen", "state": "on"}]
    # The connection went to the address, TLS to the name.
    assert "site.test" in pki.names_asked


async def test_a_secure_listen_to_a_name_the_certificate_is_not_for_never_opens(
    vault: Vault,
    pki: Pki,  # noqa: F811 - the fixture
):
    put_token(vault, host="device.test")
    async with (
        FarSide(a_house_script([]), tls=pki.server) as far,
        listening(vault, tls=pki.client) as listens,
    ):
        url = f"wss://device.test:{far.port}/api/websocket"
        await listens.open(listen_to(far.port, url=url))
        batch = await listens.next("home.events", 0)
    assert batch is not None and batch.state == "opening" and batch.reason == "unreachable"
    assert far.received == []


async def test_a_listen_to_an_address_not_open_is_refused(vault):
    put_token(vault)
    async with FarSide(a_house_script([])) as far, listening(vault) as listens:
        with pytest.raises(OutRefused) as caught:
            await listens.open(listen_to(far.port, open_port=far.port + 1))
        assert caught.value.code == "closed_address"
        # A scheme that is not a WebSocket's is no listen either.
        with pytest.raises(OutRefused) as caught:
            await listens.open(listen_to(far.port, url=f"http://device.test:{far.port}/"))
        assert caught.value.code == "closed_address"
        # The zone the core judged must be the one the name leads to now.
        with pytest.raises(OutRefused) as caught:
            await listens.open(listen_to(far.port, expect_zone="internet"))
        assert caught.value.code == "zone_changed"
        assert await listens.next("home.events", 0) is None
    assert far.connections == 0


async def test_an_address_that_is_never_reachable_is_refused(vault):
    put_token(vault)
    async with listening(vault, zones={LOCAL: "never"}) as listens:
        with pytest.raises(OutRefused) as caught:
            await listens.open(listen_to(8123))
    assert caught.value.code == "never_reachable"


async def test_an_account_bound_elsewhere_is_refused(vault):
    put_token(vault, host="other.test")
    async with FarSide(a_house_script([])) as far, listening(vault) as listens:
        with pytest.raises(OutRefused) as caught:
            await listens.open(listen_to(far.port))
        assert caught.value.code == "account_not_for_address"
        with pytest.raises(OutRefused) as caught:
            await listens.open(listen_to(far.port, account="nobody:token"))
        assert caught.value.code == "account_not_found"
    assert far.connections == 0


async def test_an_account_in_clear_goes_only_to_the_house(vault):
    put_token(vault)
    async with listening(vault, zones={LOCAL: "internet"}) as listens:
        with pytest.raises(OutRefused) as caught:
            await listens.open(listen_to(8123, expect_zone="internet"))
    assert caught.value.code == "needs_https"


async def test_a_closed_listen_is_no_longer_held(vault):
    put_token(vault)
    async with FarSide(a_house_script([])) as far, listening(vault) as listens:
        await listens.open(listen_to(far.port))
        assert await listens.close("home.events") is True
        assert await listens.next("home.events", 0) is None
        assert await listens.close("home.events") is False


async def test_a_subscription_the_house_refuses_closes_the_listen(vault):
    """The opening ends on the subscription's answer: a house that refuses it closes the listen,
    never one left open that hears nothing."""

    async def refusing(connection: ServerConnection) -> None:
        await connection.send(json.dumps({"type": "auth_required"}))
        await connection.recv()
        await connection.send(json.dumps({"type": "auth_ok"}))
        await connection.recv()  # the subscription
        refused = {"id": 1, "type": "result", "success": False, "error": {"code": "unknown"}}
        await connection.send(json.dumps(refused))
        await hold(connection)

    put_token(vault)
    async with FarSide(refusing) as far, listening(vault) as listens:
        await listens.open(listen_to(far.port))
        _, batches = await batches_until(
            listens, "home.events", lambda _, b: b[-1].state != "opening"
        )
    assert (batches[-1].state, batches[-1].reason) == ("closed", "not_expected")


def per_connection(*sent: Sequence[Any]) -> Script:
    """A house that sends ``sent[0]`` on its first connection, ``sent[1]`` on its second, ...,
    then holds each one open."""
    count = {"n": 0}

    async def script(connection: ServerConnection) -> None:
        count["n"] += 1
        await a_house_script(sent[min(count["n"], len(sent)) - 1])(connection)

    return script


async def waiting_until(listens: Listens, id: str, count: int) -> list[ListenBatch]:
    """Batches asked from the start (``after`` 0: nothing is acknowledged) until ``count``
    events wait."""
    batches: list[ListenBatch] = []
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        batch = await listens.next(id, 0)
        assert batch is not None
        batches.append(batch)
        if len(batch.events) >= count:
            return batches
    raise AssertionError(f"not {count} events in time: {batches!r}")


async def test_a_number_of_the_listen_it_replaced_never_acknowledges_a_new_event(vault):
    """The core's last number comes from the listen this one replaced: asked with it (a request
    still on its way), the new listen takes nothing away; numbers go on from where the replaced
    one stopped, so they are never told twice."""
    put_token(vault)
    first = [an_event(f"light.l{n}", "on") for n in range(3)]
    then = [an_event(f"light.n{n}", "off") for n in range(5)]
    async with FarSide(per_connection(first, then)) as far, listening(vault) as listens:
        await listens.open(listen_to(far.port))
        _, batches = await batches_until(listens, "home.events", at_least(3))
        last = batches[-1].last
        # Acknowledged: nothing of the first connection waits any more.
        await listens.next("home.events", last)
        await listens.open(listen_to(far.port, keep={**HOUSE_KEEP, "kind": "type"}))
        before = await waiting_until(listens, "home.events", 5)
        # A number of the replaced listen, late.
        await listens.next("home.events", last)
        after = await listens.next("home.events", 0)
    assert after is not None
    assert [one["entity"] for one in after.events] == [f"light.n{n}" for n in range(5)]
    assert after.last > last
    # Nothing was waiting in the listen replaced: nothing is said lost.
    assert sum(batch.dropped for batch in before) == 0


async def test_events_a_replaced_listen_still_held_are_counted_dropped(vault):
    """What the replaced listen heard and the core never took is lost with it: the listen that
    replaces it says so (``dropped``), and the core has the tool catch up."""
    put_token(vault)
    first = [an_event(f"light.l{n}", "on") for n in range(2)]
    async with FarSide(per_connection(first, [])) as far, listening(vault) as listens:
        await listens.open(listen_to(far.port))
        await waiting_until(listens, "home.events", 2)
        await listens.open(listen_to(far.port, keep={**HOUSE_KEEP, "kind": "type"}))
        batch = await listens.next("home.events", 0)
    assert batch is not None
    assert (batch.events, batch.dropped) == ([], 2)


# --- The routes -----------------------------------------------------------------------------------


@asynccontextmanager
async def internal(
    vault: Vault, listens: Listens, tmp_path: Any
) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient() as http_client:
        app = create_internal_app(
            vault=vault,
            requests=SecretRequestStore(tmp_path / "requests.db"),
            providers=ProviderRegistry(tmp_path / "providers.db"),
            http_client=http_client,
            core_token=CORE_TOKEN,
            listens=listens,
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://gk.test") as client:
            yield client


async def test_the_routes_open_wait_on_and_close_a_listen(vault, tmp_path):
    put_token(vault)
    script = a_house_script([an_event("light.kitchen", "on")])
    async with (
        FarSide(script) as far,
        listening(vault) as listens,
        internal(vault, listens, tmp_path) as client,
    ):
        body = listen_to(far.port).model_dump_json()
        r = await client.put("/internal/listens/home.events", headers=BEARER, content=body)
        assert r.status_code == 204
        events: list[Any] = []
        after = 0
        for _ in range(8):
            r = await client.post(
                "/internal/listens/home.events/next", headers=BEARER, json={"after": after}
            )
            assert r.status_code == 200
            batch = ListenBatch.model_validate(r.json())
            events += batch.events
            after = batch.last
            if events:
                break
        assert events == [{"entity": "light.kitchen", "state": "on"}]
        r = await client.delete("/internal/listens/home.events", headers=BEARER)
        assert r.status_code == 204
        r = await client.post(
            "/internal/listens/home.events/next", headers=BEARER, json={"after": after}
        )
        assert r.status_code == 404


async def test_the_routes_refuse_as_out_does(vault, tmp_path):
    put_token(vault, host="other.test")
    async with listening(vault) as listens, internal(vault, listens, tmp_path) as client:
        body = listen_to(8123).model_dump_json()
        r = await client.put("/internal/listens/home.events", headers=BEARER, content=body)
        assert (r.status_code, r.json()) == (403, {"code": "account_not_for_address"})
        # The id of the path and of the body are one.
        r = await client.put("/internal/listens/other", headers=BEARER, content=body)
        assert (r.status_code, r.json()) == (400, {"code": "bad_request"})
        r = await client.put("/internal/listens/home.events", headers=BEARER, content=b"{")
        assert (r.status_code, r.json()) == (400, {"code": "bad_request"})
        # The core's token, as for every route.
        r = await client.put("/internal/listens/home.events", content=body)
        assert r.status_code == 401
