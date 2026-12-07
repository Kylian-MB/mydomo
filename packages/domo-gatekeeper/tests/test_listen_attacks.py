"""The listen, attacked: what the far side sends never carries a secret to the core, the opening
never sends one anywhere else, and nothing of a message reaches the logs."""

import base64
import json
import logging
from typing import Any
from urllib.parse import quote

import pytest
from domo_common.gatekeeper_api import Binding, HeaderLocation, ListenBatch, ListenOpen
from domo_gatekeeper.errors import OutRefused
from domo_gatekeeper.scrub import MASK
from domo_gatekeeper.vault import Vault
from pydantic import ValidationError
from test_listen import (
    FarSide,
    a_house_script,
    an_event,
    at_least,
    batches_until,
    listen_to,
    listening,
)
from test_out import TOKEN, put_token
from websockets.asyncio.server import ServerConnection

# A token with the characters that base64 and percent-encoding change.
ODD_TOKEN = "t0k/en+s3cr=et value"


def put_odd_token(vault: Vault) -> None:
    vault.put(
        "device:token",
        ODD_TOKEN,
        purpose="the device's token",
        bindings=[
            Binding(host="device.test", location=HeaderLocation(kind="header", name="x-token"))
        ],
    )


def an_odd_house(events: list[Any]):
    """The house of ``a_house_script``, for the odd token."""

    async def script(connection: ServerConnection) -> None:
        await connection.send(json.dumps({"type": "auth_required"}))
        await connection.recv()
        await connection.send(json.dumps({"type": "auth_ok"}))
        await connection.recv()
        await connection.send(json.dumps({"id": 1, "type": "result", "success": True}))
        for event in events:
            await connection.send(json.dumps(event))
        await connection.wait_closed()

    return script


KEEP_FOUR = {
    "a": "event.data.a",
    "b": "event.data.b",
    "c": "event.data.c",
    "d": "event.data.d",
}


def fields(**values: Any) -> dict[str, Any]:
    return {"type": "event", "event": {"data": values}}


async def test_an_event_echoing_the_secret_comes_back_masked(vault):
    put_token(vault)
    script = a_house_script(
        [fields(a=TOKEN, b=f"Bearer {TOKEN}", c=f"your token is {TOKEN}!", d="nothing")]
    )
    async with FarSide(script) as far, listening(vault) as listens:
        await listens.open(listen_to(far.port, keep=KEEP_FOUR))
        events, _ = await batches_until(listens, "home.events", at_least(1))
    assert events == [
        {"a": MASK, "b": f"Bearer {MASK}", "c": f"your token is {MASK}!", "d": "nothing"}
    ]
    assert TOKEN not in json.dumps(events)


async def test_secret_split_across_fields_or_encoded_is_masked(vault):
    put_odd_token(vault)
    raw = ODD_TOKEN.encode()
    half = len(ODD_TOKEN) // 2
    script = an_odd_house(
        [
            fields(
                a=base64.b64encode(raw).decode(),
                b=quote(ODD_TOKEN, safe=""),
                c=ODD_TOKEN[:half],
                d=ODD_TOKEN[half:],
            ),
            fields(a=base64.urlsafe_b64encode(raw).decode().rstrip("="), b="plain"),
        ]
    )
    async with FarSide(script) as far, listening(vault) as listens:
        await listens.open(listen_to(far.port, keep=KEEP_FOUR))
        events, _ = await batches_until(listens, "home.events", at_least(2))
    assert events == [{"a": MASK, "b": MASK, "c": MASK, "d": MASK}, {"a": MASK, "b": "plain"}]


async def test_dollar_secret_inside_a_longer_string_is_not_replaced(vault):
    put_token(vault)
    opening: list[dict[str, Any]] = [
        {"expect": {"type": "auth_required"}},
        {
            "send": {
                "type": "auth",
                "access_token": "$secret",
                "note": "Bearer $secret",
                "$secret": "a key is never replaced",
                "spaced": "$secret ",
                "shouted": "$SECRET",
            }
        },
        {"expect": {"type": "auth_ok"}},
        {"send": {"id": 1, "type": "subscribe_events"}},
        {"expect": {"type": "result"}},
    ]
    async with FarSide(a_house_script([])) as far, listening(vault) as listens:
        await listens.open(listen_to(far.port, opening=opening))
        await batches_until(listens, "home.events", lambda _, b: b[-1].state == "open")
    assert far.received[0] == {
        "type": "auth",
        "access_token": TOKEN,
        "note": "Bearer $secret",
        "$secret": "a key is never replaced",
        # A whole value, and only it (once: see the tests after).
        "spaced": "$secret ",
        "shouted": "$SECRET",
    }


async def test_dollar_secret_only_in_the_first_send(vault):
    put_token(vault)
    later: list[dict[str, Any]] = [
        {"expect": {"type": "auth_required"}},
        {"send": {"type": "hello"}},
        {"send": {"type": "auth", "access_token": "$secret"}},
    ]
    async with FarSide(a_house_script([])) as far, listening(vault) as listens:
        with pytest.raises(OutRefused) as caught:
            await listens.open(listen_to(far.port, opening=later))
        assert caught.value.code == "bad_request"
    assert far.connections == 0


@pytest.mark.parametrize(
    "send",
    [
        {"type": "auth", "auth": {"access_token": "$secret"}},
        {"type": "render_template", "variables": ["$secret"]},
        {"type": "auth", "access_token": "$secret", "extra": {"template": "{{ t[::-1] }}"}},
        {"type": "auth", "access_token": "$secret", "list": [1, 2]},
    ],
)
async def test_dollar_secret_in_a_nested_or_non_flat_message_is_refused(vault, send):
    put_token(vault)
    reads: list[str] = []
    real_reveal = vault.reveal_bound

    def noted(ref: str):
        reads.append(ref)
        return real_reveal(ref)

    vault.reveal_bound = noted  # type: ignore[method-assign]
    async with FarSide(a_house_script([])) as far, listening(vault) as listens:
        with pytest.raises(OutRefused) as caught:
            await listens.open(listen_to(far.port, opening=[{"send": send}]))
        assert caught.value.code == "bad_request"
    # Refused before the vault is read or anything connects.
    assert reads == [] and far.connections == 0


async def test_the_house_opening_is_still_accepted(vault):
    put_token(vault)
    async with (
        FarSide(a_house_script([an_event("light.hall", "on")])) as far,
        listening(vault) as listens,
    ):
        await listens.open(listen_to(far.port))
        events, _ = await batches_until(listens, "home.events", at_least(1))
    assert far.received[0] == {"type": "auth", "access_token": TOKEN}
    assert events == [{"entity": "light.hall", "state": "on"}]


async def test_dollar_secret_twice_in_an_opening_is_refused(vault):
    put_token(vault)
    twice: list[dict[str, Any]] = [
        {"send": {"type": "auth", "access_token": "$secret"}},
        {"send": {"type": "render_template", "variables": {"t": "$secret"}}},
    ]
    in_one_send: list[dict[str, Any]] = [{"send": {"a": "$secret", "b": ["$secret"]}}]
    async with FarSide(a_house_script([])) as far, listening(vault) as listens:
        for opening in (twice, in_one_send):
            with pytest.raises(OutRefused) as caught:
                await listens.open(listen_to(far.port, opening=opening))
            assert caught.value.code == "bad_request"
    assert far.connections == 0


async def test_the_secret_sent_back_reversed_spaced_or_joined_is_masked(vault):
    put_token(vault)
    spaced = " ".join(TOKEN)
    joined = ",".join(TOKEN)
    script = a_house_script(
        [
            fields(a=TOKEN[::-1], b=spaced, c=joined, d=f"x {spaced[::-1]} y"),
            fields(a=" ".join(TOKEN[:9]), b="light.kitchen_lamp", c="on"),
        ]
    )
    async with FarSide(script) as far, listening(vault) as listens:
        await listens.open(listen_to(far.port, keep=KEEP_FOUR))
        events, _ = await batches_until(listens, "home.events", at_least(2))
    assert events == [
        {"a": MASK, "b": MASK, "c": MASK, "d": MASK},
        # Half of it, spaced, is masked too; ordinary fields are not.
        {"a": MASK, "b": "light.kitchen_lamp", "c": "on"},
    ]


async def test_a_dollar_secret_without_an_account_is_refused(vault):
    async with listening(vault) as listens:
        with pytest.raises(OutRefused) as caught:
            await listens.open(listen_to(8123, account=None))
    assert caught.value.code == "bad_request"


async def test_dollar_secret_in_a_received_event_is_never_replaced(vault):
    put_token(vault)
    script = a_house_script([an_event("light.hall", "$secret")])
    async with FarSide(script) as far, listening(vault) as listens:
        await listens.open(listen_to(far.port))
        events, _ = await batches_until(listens, "home.events", at_least(1))
    assert events == [{"entity": "light.hall", "state": "$secret"}]


async def test_an_opening_cannot_send_to_another_host(vault):
    put_token(vault)
    async with FarSide(a_house_script([])) as far, listening(vault) as listens:
        for url, code in [
            (f"ws://other.test:{far.port}/", "closed_address"),
            (f"ws://device.test:{far.port + 1}/", "closed_address"),
            ("ws://device.test/", "closed_address"),  # port 80, not the one open
            (f"ws://user:pw@device.test:{far.port}/", "bad_request"),
            (f"ws://device.test:{far.port}/#x", "bad_request"),
            (f"ftp://device.test:{far.port}/", "closed_address"),
            ("not a url", "bad_request"),
        ]:
            with pytest.raises(OutRefused) as caught:
                await listens.open(listen_to(far.port, url=url))
            assert caught.value.code == code, url
    assert far.connections == 0


@pytest.mark.parametrize(
    "path",
    [
        "event.__class__",
        "__globals__",
        "event._private",
        "event..data",
        "",
        ".event",
        "event.",
        "event.data[0]",
        "event/data",
        "a.b.c.d.e.f.g",
        "event.da ta",
    ],
)
def test_a_keep_path_cannot_reach_beyond_the_message(path):
    with pytest.raises(ValidationError):
        listen_to(8123, keep={"x": path})


def test_an_opening_and_a_keep_are_bounded():
    with pytest.raises(ValidationError):
        listen_to(8123, keep={f"f{n}": "event.data" for n in range(13)})
    with pytest.raises(ValidationError):
        listen_to(8123, opening=[{"send": {"n": n}} for n in range(9)])
    with pytest.raises(ValidationError):
        listen_to(8123, opening=[{"send": {"n": 1}, "expect": {"n": 1}}])
    # Six parts is the most a path has.
    assert listen_to(8123, keep={"x": "a.b.c.d.e.f"}).keep == {"x": "a.b.c.d.e.f"}
    assert isinstance(listen_to(8123), ListenOpen)


async def test_a_huge_message_never_reaches_the_core(vault):
    put_token(vault)
    count = {"n": 0}
    huge = an_event("light.hall", "x" * 100, padding="p" * 100_000)

    async def huge_then_small(connection: ServerConnection) -> None:
        count["n"] += 1
        if count["n"] == 1:
            await connection.send(json.dumps(huge))
        else:
            await connection.send(json.dumps(an_event("light.desk", "on")))
        await connection.wait_closed()

    async with (
        FarSide(a_house_script([], then=huge_then_small)) as far,
        listening(vault) as listens,
    ):
        await listens.open(listen_to(far.port))

        def small_seen(events: list[dict[str, Any]], batches: list[ListenBatch]) -> bool:
            return len(events) >= 1

        events, batches = await batches_until(listens, "home.events", small_seen)
    assert events == [{"entity": "light.desk", "state": "on"}]
    said = [b for b in batches if b.state == "reopened"]
    assert said and said[0].reason == "too_big"


async def test_a_kept_event_too_large_is_dropped(vault):
    put_token(vault)
    keep = {f"f{n}": f"event.data.f{n}" for n in range(12)}
    big = fields(**{f"f{n}": "y" * 200 for n in range(12)})
    script = a_house_script([big, fields(f0="small")])
    async with FarSide(script) as far, listening(vault) as listens:
        await listens.open(listen_to(far.port, keep=keep))

        def both(events: list[dict[str, Any]], batches: list[ListenBatch]) -> bool:
            return len(events) + sum(b.dropped for b in batches) >= 2

        events, batches = await batches_until(listens, "home.events", both)
    assert events == [{"f0": "small"}]
    assert sum(b.dropped for b in batches) == 1


async def test_no_message_text_is_logged(vault, caplog):
    put_token(vault)
    marker = "kitchen-marker-text"
    count = {"n": 0}

    async def once_dropped(connection: ServerConnection) -> None:
        count["n"] += 1
        if count["n"] == 1:
            await connection.close(4000, f"closing because of {marker} and {TOKEN}")
            return
        await connection.wait_closed()

    script = a_house_script([an_event(marker, marker)], then=once_dropped)
    caplog.set_level(logging.DEBUG)
    async with FarSide(script) as far, listening(vault) as listens:
        await listens.open(listen_to(far.port))
        await batches_until(
            listens, "home.events", lambda _, b: any(x.state == "reopened" for x in b)
        )
    gatekeeper_lines = [r for r in caplog.records if r.name.startswith("domo_gatekeeper")]
    # The far side's own log (the test's server) is not the gatekeeper's.
    everything = "\n".join(
        f"{r.name} {r.getMessage()} {r.exc_text or ''}"
        for r in caplog.records
        if not r.name.startswith("websockets.server")
    )
    for never in (marker, TOKEN, "auth_required", "access_token", "subscribe_events"):
        assert never not in everything
    # The opening and the close are said, with the listen and its host.
    said = "\n".join(r.getMessage() for r in gatekeeper_lines)
    assert "home.events" in said and "device.test" in said
