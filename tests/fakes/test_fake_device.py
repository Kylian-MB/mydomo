"""The fake device of the stack tests (``tests/fakes/fake_device/app.py``), run in this process on
a free port: the house it stands for (a listing that weighs like a real one, switches with plain
names, what a pass really changed), and that nothing is given without the token.

Ordinary unit tests (no Docker): the container only adds an image around the same file."""

import json
import threading
import time
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from typing import Any

import httpx
import pytest

from tests.fakes.fake_device import app

TOKEN = "device-test-token"
PLAIN = [
    "switch.living_room",
    "switch.office",
    "switch.kitchen",
    "switch.dining_room",
    "switch.hall",
    "switch.bedroom",
    "switch.small_bedroom",
    "switch.bathroom",
    "switch.laundry",
    "switch.terrace",
    "switch.garden_path",
    "switch.toilet",
]


@pytest.fixture
def house(monkeypatch: pytest.MonkeyPatch) -> Iterator[httpx.Client]:
    monkeypatch.setattr(app, "TOKEN", TOKEN)
    monkeypatch.setattr(app, "DELAY_SECONDS", 0.0)
    app.reset_house()
    server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with httpx.Client(
            base_url=f"http://127.0.0.1:{server.server_address[1]}",
            headers={"Authorization": f"Bearer {TOKEN}"},
            timeout=10,
        ) as client:
            yield client
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_the_listing_weighs_like_a_real_house(house: httpx.Client):
    answer = house.get("/house/states")
    assert answer.status_code == 200
    assert 120_000 <= len(answer.content) <= 136_000
    items: list[dict[str, Any]] = answer.json()
    assert len(items) == 1800
    assert all(set(item) == {"id", "state", "changed"} for item in items)
    assert all(item["state"] in ("on", "off") for item in items)
    ids = [item["id"] for item in items]
    assert len(set(ids)) == 1800
    switches = [name for name in ids if name.startswith("switch.")]
    assert len(switches) == 64
    assert [name for name in switches if name in PLAIN] == PLAIN
    for name in ids:
        kind, _, rest = name.partition(".")
        assert kind in ("switch", "sensor")
        assert name in PLAIN or (rest[0] == "r" and len(rest) == 5 and rest[1:].isdecimal())
    assert len([name for name in ids if name.startswith("sensor.")]) == 1800 - 64


def test_one_kind_is_listed_alone(house: httpx.Client):
    answer = house.get("/house/states", params={"kind": "switch"})
    switches = answer.json()
    assert len(switches) == 64 and all(item["id"].startswith("switch.") for item in switches)
    # A few kilobytes, against the whole house.
    assert 4_000 <= len(answer.content) <= 6_500
    assert house.get("/house/states", params={"kind": "curtain"}).json() == []


def test_after_a_reset_every_switch_is_on_and_nothing_changed(house: httpx.Client):
    house.post("/house/act", json={"ids": ["switch.office"], "state": "off"})
    assert house.post("/house/reset").status_code == 200
    switches = house.get("/house/states", params={"kind": "switch"}).json()
    assert {item["state"] for item in switches} == {"on"}
    assert house.get("/house/changed").json() == []


def test_a_reset_may_leave_some_things_off(house: httpx.Client):
    """A pass that must switch something on starts with it off: nothing has changed yet, and
    switching it on is then a change the house tells."""
    reset = house.post("/house/reset", params={"off": ["switch.living_room", "switch.hall"]})
    assert reset.status_code == 200
    switches = {
        item["id"]: item["state"]
        for item in house.get("/house/states", params={"kind": "switch"}).json()
    }
    assert (switches["switch.living_room"], switches["switch.hall"]) == ("off", "off")
    assert sorted(switches.values()).count("on") == 62
    assert house.get("/house/changed").json() == []
    house.post("/house/act", json={"ids": ["switch.living_room"], "state": "on"})
    assert house.get("/house/changed").json() == ["switch.living_room"]
    # A thing that does not exist: nothing is reset.
    assert house.post("/house/reset", params={"off": "switch.nowhere"}).status_code == 404
    assert house.get("/house/changed").json() == ["switch.living_room"]
    # A plain reset puts every switch on again.
    house.post("/house/reset")
    states = house.get("/house/states", params={"kind": "switch"}).json()
    assert {item["state"] for item in states} == {"on"}


def test_an_act_sets_the_things_named_and_says_how_they_are_after(house: httpx.Client):
    acted = house.post(
        "/house/act", json={"ids": ["switch.office", "switch.kitchen"], "state": "off"}
    )
    assert acted.status_code == 200
    assert [(item["id"], item["state"]) for item in acted.json()] == [
        ("switch.office", "off"),
        ("switch.kitchen", "off"),
    ]
    states = {item["id"]: item["state"] for item in house.get("/house/states").json()}
    assert (states["switch.office"], states["switch.kitchen"]) == ("off", "off")
    assert states["switch.living_room"] == "on"


def test_what_changed_is_told_in_order_and_only_what_really_changed(house: httpx.Client):
    house.post("/house/act", json={"ids": ["switch.kitchen"], "state": "off"})
    # Already on: no change.
    house.post("/house/act", json={"ids": ["switch.office"], "state": "on"})
    house.post("/house/act", json={"ids": ["switch.hall", "switch.kitchen"], "state": "off"})
    assert house.get("/house/changed").json() == ["switch.kitchen", "switch.hall"]
    # Back as it was: it did change during the pass, and is told once.
    house.post("/house/act", json={"ids": ["switch.kitchen"], "state": "on"})
    assert house.get("/house/changed").json() == ["switch.kitchen", "switch.hall"]


@pytest.mark.parametrize(
    "body",
    [
        {"ids": ["switch.nowhere"], "state": "off"},
        {"ids": [], "state": "off"},
        {"ids": "switch.office", "state": "off"},
        {"ids": ["switch.office"], "state": "dim"},
        {"ids": ["switch.office"]},
        ["switch.office"],
    ],
)
def test_an_act_that_cannot_be_read_or_names_nothing_changes_nothing(
    house: httpx.Client, body: Any
):
    answer = house.post("/house/act", json=body)
    assert answer.status_code in (400, 404)
    assert house.get("/house/changed").json() == []


def test_the_house_needs_the_token(house: httpx.Client):
    for method, path in (
        ("GET", "/house/states"),
        ("GET", "/house/changed"),
        ("POST", "/house/act"),
        ("POST", "/house/reset"),
    ):
        for headers in ({"Authorization": ""}, {"Authorization": "Bearer other"}):
            body = {"json": {}} if method == "POST" else {}
            answer = house.request(method, path, headers=headers, **body)
            assert answer.status_code == 401, (method, path)
    assert house.get("/house/changed").json() == []


def test_each_answer_of_the_house_waits_the_delay(
    house: httpx.Client, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(app, "DELAY_SECONDS", 0.2)
    began = time.monotonic()
    house.get("/house/states", params={"kind": "switch"})
    house.post("/house/act", json={"ids": ["switch.office"], "state": "off"})
    assert time.monotonic() - began >= 0.4
    # The health check does not wait.
    began = time.monotonic()
    assert house.get("/health").status_code == 200
    assert time.monotonic() - began < 0.2


def test_the_delay_is_read_in_milliseconds(monkeypatch: pytest.MonkeyPatch):
    assert app.delay_seconds({"FAKE_DEVICE_DELAY_MS": "400"}) == 0.4
    assert app.delay_seconds({}) == 0.0
    assert app.delay_seconds({"FAKE_DEVICE_DELAY_MS": "soon"}) == 0.0


def test_the_things_of_before_are_still_there(house: httpx.Client):
    assert house.get("/things").json() == {"things": ["lamp"]}
    assert house.post("/state/lamp", json={"state": "on"}).json() == {
        "thing": "lamp",
        "state": "on",
    }
    assert json.loads(house.get("/state/lamp").content) == {"thing": "lamp", "state": "on"}
