"""The ``home`` starter tool (0.18.0, spec 3.3): it looks at the house through Home Assistant's
REST API, filtered where things are read, and acts on several things at once, reading each one
back. Its code runs in this process against a stub of the program's ``domo`` module whose ``out``
does real HTTP to the fake device (``tests/fakes/fake_device``, served on a free port); the
account ``home`` gets the token as the gatekeeper would put it. The template of the sync is
rendered with ``jinja2`` over the fake's own rooms, and the tool is installed through the starters'
pass with the project's real folder."""

import json
import sys
import types
import urllib.error
import urllib.request
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import jinja2
import pytest
from domo_common.sandbox_api import MAX_ASK_BYTES, RunRequest, RunResult
from domo_core.madetools.models import MadeTool
from domo_core.madetools.settings import SETTINGS
from domo_core.madetools.starters import STARTERS, shipped
from domo_core.world.match import matches, words_of
from sqlalchemy import select
from test_starters import Setup

from tests.fakes.fake_device import app
from tests.fakes.fake_device.serving import served

TOKEN = "home-test-token"
HOME = STARTERS / "home"
RELAY_SENSOR = "binary_sensor.alarm_zone_12_contact"
# What an act that sent nothing says, and a thing nothing was sent for (the tool's own words).
NOTHING_SENT = "nothing was sent to the house"
NOT_A_THING = "no thing of the house has this id (its domain, a dot, its name): nothing was sent"
NOT_IN_THE_HOUSE = (
    "the house has no thing with this id (world_look gives them): it did nothing for it"
)
# An act whose requests were sent and that the house did none of (the tool's own words).
NOTHING_DONE = "the house did none of it"
# What the house's answer means, said plainly (the tool's own words).
REFUSED_TOKEN = "the house refused the token: it did nothing"


class Refused(Exception):  # noqa: N818 - the name a program reads
    def __init__(self, reason: str, detail: str | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


class StubDomo(types.ModuleType):
    """The program's ``domo`` module as a test holds it: what was begun and asked of ``out`` is
    noted; ``out`` goes to ``base`` over HTTP (the token put in for the account ``home``), or
    gives ``None`` as a dry run does; the tools' base is a dict."""

    def __init__(self, dry: bool = False) -> None:
        super().__init__("domo")
        self.dry = dry
        self.begun: list[str] = []
        self.asked: list[tuple[str, str]] = []
        self.kept: dict[str, str] = {}
        self.token = TOKEN
        self.refuse: str | None = None
        self.Refused = Refused
        self.dry_run = dry
        self.woken: list[Any] = []
        # The world of this tool, as the core keeps it: what was asked of it, in order, the
        # places and things it holds (by identifier) and which were seen in the sync begun.
        self.world_asked: list[dict[str, Any]] = []
        self.places: dict[str, dict[str, Any]] = {}
        self.things: dict[str, dict[str, Any]] = {}
        self.seen: set[str] = set()
        # A put that fails: the number of the put (from 1) the core refuses.
        self.fail_put: int | None = None
        self.puts = 0
        # The listens asked (``domo.listen``, as its arguments), and a refusal for the next.
        self.listened: list[dict[str, Any]] = []
        self.refuse_listen: str | None = None
        # The bodies of the requests out, in order.
        self.bodies: list[str | None] = []

    def begin(self, operation: str, amount_cents: int | None = None) -> None:
        self.begun.append(operation)

    def out(
        self,
        method: str,
        url: str,
        headers: dict[str, str] | None = None,
        body: str | None = None,
        account: str | None = None,
    ) -> dict[str, Any] | None:
        assert account == "home", "every request is the account home's"
        if self.refuse is not None:
            raise Refused(self.refuse)
        self.asked.append((method, url.partition("//")[2].partition("/")[2]))
        self.bodies.append(body)
        if self.dry:
            return None
        sent = dict(headers or {})
        sent["Authorization"] = f"Bearer {self.token}"
        request = urllib.request.Request(
            url, data=None if body is None else body.encode(), headers=sent, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=20) as answer:
                return {"status": answer.status, "headers": {}, "body": answer.read().decode()}
        except urllib.error.HTTPError as error:
            return {"status": error.code, "headers": {}, "body": error.read().decode()}

    def wake(self, content: Any) -> None:
        self.woken.append(content)

    def listen(
        self,
        url: str,
        opening: list[dict[str, Any]],
        keep: dict[str, str],
        when: dict[str, Any] | None = None,
        then: str = "heard",
        account: str | None = None,
        catch_up: str | None = None,
    ) -> dict[str, str] | None:
        """What the core answers a tool's ``domo.listen``: the listen's id (a trial's too)."""
        self.listened.append(
            {"url": url, "opening": opening, "keep": keep, "when": when, "then": then,
             "account": account, "catch_up": catch_up}
        )  # fmt: skip
        if self.refuse_listen is not None:
            raise Refused(self.refuse_listen)
        return {"listen": "00000000-0000-0000-0000-000000000001"}

    def world(self, request: dict[str, Any]) -> dict[str, Any]:
        """What the core answers a tool's ``domo.world``: the bounds it holds (a list is 300 at
        most), and the things and places of this tool, kept in memory."""
        self.world_asked.append(request)
        if self.dry:
            return {"dry_run": True}
        # The sandbox refuses a request over its bound, as it writes it (``json.dumps``).
        line = json.dumps({"ask": {"do": "world", "request": request}}).encode("utf-8")
        if len(line) > MAX_ASK_BYTES:
            raise Refused("too_big", f"a request is {MAX_ASK_BYTES} bytes at most")
        match request["do"]:
            case "sync_begin":
                self.seen = set()
                return {"begun": True}
            case "sync_end":
                gone = [name for name in self.things if name not in self.seen]
                for name in gone:
                    del self.things[name]
                return {"gone": len(gone)}
            case "put":
                self.puts += 1
                if self.fail_put == self.puts:
                    raise Refused("failed")
                for key in ("places", "things", "states", "presence"):
                    if len(request.get(key) or []) > 300:
                        raise Refused("too_big", f"{key} is 300 items at most")
                for place in request.get("places") or []:
                    self.places[place["id"]] = place
                for one in request.get("things") or []:
                    self.things[one["id"]] = one
                    self.seen.add(one["id"])
                return {}
            case "look":
                return self._look(request)
        raise Refused("not_valid", "do is one of look, sync_begin, put, sync_end")

    def _look(self, request: dict[str, Any]) -> dict[str, Any]:
        def where(one: dict[str, Any]) -> str | None:
            place = self.places.get(one["place"]) if one.get("place") else None
            return None if place is None else str(place["name"])

        if request.get("room"):
            # As ``world.service.look`` reads a room: the place of that whole name, else the
            # places whose names hold the words, told for Domo to pick.
            room = request["room"]
            held = sorted({name for one in self.things.values() if (name := where(one))})
            exact = [name for name in held if words_of(name) == words_of(room)]
            alike = exact if len(exact) > 1 else []
            alike = alike or ([name for name in held if matches(room, [name])] if not exact else [])
            if alike:
                return {"things": [], "places": alike, "widened": True, "more": 0, "fit": True}
            # No room holds the words: a place nobody holds.
            request = {**request, "place": exact[0] if exact else "(none)"}
        asked = [key for key in ("words", "place", "kind", "state", "can") if request.get(key)]
        found = [
            one
            for one in self.things.values()
            if (not request.get("place") or (where(one) or "").lower() == request["place"].lower())
            and (not request.get("kind") or one["kind"] == request["kind"])
        ]
        widened = not found and bool(asked)
        if widened:
            found = [one for one in self.things.values() if where(one) is None]
        most = request.get("most", 40)
        # Widened, the world tells every place of the tool by its name, as ``world.service.look``.
        places = [str(one["name"]) for one in self.places.values()] if widened else []
        told = [
            {"id": one["id"], "name": one["name"], "place": where(one) or "unknown place",
             "kind": one["kind"], "state": None, "age_s": None, "owner": None}
            for one in found[:most]
        ]  # fmt: skip
        more = max(0, len(found) - most)
        return {"things": told, "places": places, "widened": widened, "more": more}

    @staticmethod
    def _name_in(sql: str) -> str:
        """The row of the tool's table a statement names: what Domo asked to hear, or the
        address."""
        return "hear" if "'hear'" in sql else "base"

    def write(self, sql: str, params: list[Any] | None = None, space: str = "common") -> None:
        if sql.startswith("INSERT"):
            self.kept[self._name_in(sql)] = str((params or [""])[0])

    def read(self, sql: str, params: Any = (), space: str = "common") -> list[dict[str, str]]:
        name = self._name_in(sql)
        return [{"value": self.kept[name]}] if name in self.kept else []


def tool_in(stub: StubDomo) -> dict[str, Any]:
    """The code of the tool, run as a program's: its names, with ``domo`` the stub."""
    names: dict[str, Any] = {"__name__": "home_tool"}
    held = sys.modules.get("domo")
    sys.modules["domo"] = stub
    try:
        exec(compile((HOME / "tool.py").read_text(encoding="utf-8"), "tool.py", "exec"), names)
    finally:
        if held is None:
            del sys.modules["domo"]
        else:
            sys.modules["domo"] = held
    return names


class Home:
    """A tool over a fake device: ``call`` runs it with ``base`` given the first time."""

    def __init__(self, base: str) -> None:
        self.base = base
        self.stub = StubDomo()
        self.run = tool_in(self.stub)["run"]

    def call(self, **arguments: Any) -> Any:
        self.stub.asked.clear()
        return self.run({"arguments": {"base": self.base, **arguments}})


def serving(monkeypatch: pytest.MonkeyPatch, at: str) -> Iterator[Home]:
    monkeypatch.setattr(app, "TOKEN", TOKEN)
    monkeypatch.setattr(app, "DELAY_SECONDS", 0.0)
    monkeypatch.setattr(app, "HA_HOUSE", at)
    app.reset_house()
    app.reset_relays()
    with served() as port:
        yield Home(f"http://127.0.0.1:{port}")


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch) -> Iterator[Home]:
    yield from serving(monkeypatch, "house")


@pytest.fixture
def on_relays(monkeypatch: pytest.MonkeyPatch) -> Iterator[Home]:
    yield from serving(monkeypatch, "relays")


def fake_states() -> dict[str, dict[str, Any]]:
    return {one["entity_id"]: one for one in app.ha_states()}


def test_look_filters_at_the_source_by_kind_and_state(home: Home):
    home.call(do="act", ids=["switch.office", "switch.hall"], state="on")
    app.ha_serve("turn_off", ["switch.kitchen"])
    switches_on = {
        name
        for name, one in fake_states().items()
        if name.startswith("switch.") and one["state"] == "on"
    }
    found = home.call(do="look", kind="switch", state="on")
    # Only what was asked for goes further, and what does not fit is counted.
    assert len(found["things"]) + found["more"] == len(switches_on)
    assert {thing["id"] for thing in found["things"]} <= switches_on
    assert {thing["state"] for thing in found["things"]} == {"on"}
    assert {thing["kind"] for thing in found["things"]} == {"switch"}
    office = home.call(do="look", ids=["switch.office"])["things"][0]
    assert office == {
        "id": "switch.office",
        "name": "Office",
        "kind": "switch",
        "state": "on",
        "place": None,
    }
    off = home.call(do="look", kind="switch", state="off")
    assert {thing["state"] for thing in off["things"]} == {"off"}
    assert "switch.office" not in {thing["id"] for thing in off["things"]}


def test_look_by_a_device_class_finds_the_sensor_on_the_relays(on_relays: Home):
    found = on_relays.call(do="look", kind="door")
    assert [thing["id"] for thing in found["things"]] == [RELAY_SENSOR]
    assert found["things"][0]["name"] == "Alarm sensor"


def test_look_by_ids_reads_each_one(home: Home):
    few = home.call(do="look", ids=["switch.office", "switch.hall", "switch.nowhere"])
    assert [thing["id"] for thing in few["things"]] == ["switch.office", "switch.hall"]
    assert few["missing"] == ["switch.nowhere"]
    # Up to five, one read each; never the whole listing.
    assert home.stub.asked == [
        ("GET", "api/states/switch.office"),
        ("GET", "api/states/switch.hall"),
        ("GET", "api/states/switch.nowhere"),
    ]
    ids = [f"switch.{name}" for name in app.PLAIN_SWITCHES[:8]]
    many = home.call(do="look", ids=ids)
    assert [thing["id"] for thing in many["things"]] == ids
    assert "missing" not in many
    assert home.stub.asked == [("GET", "api/states")]


def test_look_never_returns_more_than_sixty_and_counts_the_rest(home: Home):
    sensors = [name for name in fake_states() if name.startswith("sensor.")]
    assert len(sensors) > 100
    found = home.call(do="look", kind="sensor")
    assert len(found["things"]) == 60
    assert found["more"] == len(sensors) - 60


def test_look_by_place_is_not_known_before_the_house_was_synced(home: Home):
    found = home.call(do="look", kind="switch", place="kitchen")
    assert found == {"things": [], "more": 0, "place_unknown": True}
    # Nothing was read at the house: what the world does not hold there is no thing of it.
    assert home.stub.asked == []


def test_act_groups_by_domain_and_reads_back_wanted_and_got(home: Home):
    found = home.call(do="act", ids=["switch.office", "sensor.r0006", "switch.hall"], state="off")
    posts = [path for method, path in home.stub.asked if method == "POST"]
    # One service call for each domain, never a second act.
    assert posts == ["api/services/switch/turn_off", "api/services/sensor/turn_off"]
    assert home.stub.asked[:2] == [("POST", path) for path in posts]
    # What the house said it changed is its own state of them; the rest is read back, once:
    # done is what the house holds, never what was asked.
    assert [path for method, path in home.stub.asked[2:]] == ["api/states/sensor.r0006"]
    by_id = {thing["id"]: thing for thing in found["things"]}
    assert by_id["switch.office"] == {
        "id": "switch.office",
        "name": "Office",
        "wanted": "off",
        "got": "off",
    }
    assert by_id["switch.hall"]["got"] == "off"
    assert by_id["sensor.r0006"]["wanted"] == "off"
    assert by_id["sensor.r0006"]["got"] == fake_states()["sensor.r0006"]["state"]
    again = home.call(do="act", ids=["switch.office"], state="on")
    assert again["things"][0]["got"] == "on"
    assert fake_states()["switch.office"]["state"] == "on"


def test_act_with_a_service_and_data(home: Home):
    found = home.call(do="act", ids=["switch.office"], service="toggle", data={"x": 1})
    assert home.stub.asked[0] == ("POST", "api/services/switch/toggle")
    assert found["things"][0]["wanted"] == "toggle"
    assert found["things"][0]["got"] == fake_states()["switch.office"]["state"]


def test_an_act_sends_no_target_hidden_in_its_data(home: Home):
    # Review N5: the living room's lamp named, and the garage hidden in data as an area: the
    # house is asked about the lamp alone, as the launch was decided on it.
    hidden = {"brightness": 50, "area_id": "garage", "device_id": "d", "floor_id": "f",
              "label_id": "l", "entity_id": ["cover.garage_door"]}  # fmt: skip
    home.call(do="act", ids=["switch.office"], state="on", data=hidden)
    [body] = [json.loads(sent) for sent in home.stub.bodies if sent is not None]
    assert body == {"brightness": 50, "entity_id": ["switch.office"]}


def test_act_on_the_relays_tells_the_sensor_did_not_change(on_relays: Home):
    found = on_relays.call(do="act", ids=["switch.r03", RELAY_SENSOR], state="on")
    by_id = {thing["id"]: thing for thing in found["things"]}
    # The house answers 200 and nothing: only what is read back says what happened.
    assert [path for method, path in on_relays.stub.asked if method == "GET"]
    assert by_id["switch.r03"]["wanted"] == "on" and by_id["switch.r03"]["got"] == "on"
    sensor = by_id[RELAY_SENSOR]
    assert sensor["wanted"] == "on" and sensor["got"] != sensor["wanted"]


def test_act_on_an_unknown_id_says_unknown(home: Home):
    found = home.call(do="act", ids=["switch.nowhere", "switch.office"], state="on")
    by_id = {thing["id"]: thing for thing in found["things"]}
    # The house answered 404 for it: it says there is no such thing, not a quiet "unknown".
    assert by_id["switch.nowhere"] == {
        "id": "switch.nowhere",
        "name": "",
        "wanted": "on",
        "got": "unknown",
        "error": NOT_IN_THE_HOUSE,
    }
    assert by_id["switch.office"]["got"] == "on" and "error" not in by_id["switch.office"]
    # One thing was reached: the act itself is not an act that reached nothing.
    assert "error" not in found


def test_act_on_only_missing_ids_says_the_house_did_none_of_it(home: Home):
    found = home.call(do="act", ids=["switch.nowhere", "switch.nowhere2"], state="on")
    # The request was sent: never "nothing was sent", but the house did none of it.
    assert ("POST", "api/services/switch/turn_on") in home.stub.asked
    assert found["error"] == NOTHING_DONE
    assert [thing["error"] for thing in found["things"]] == [NOT_IN_THE_HOUSE] * 2


def test_act_on_many_missing_ids_is_read_from_the_whole_listing(home: Home):
    ids = [f"switch.{name}" for name in app.PLAIN_SWITCHES[:6]] + ["switch.nowhere"]
    found = home.call(do="act", ids=ids, state="on")
    by_id = {thing["id"]: thing for thing in found["things"]}
    assert by_id["switch.nowhere"]["error"] == NOT_IN_THE_HOUSE
    assert all("error" not in by_id[name] for name in ids[:-1])
    assert "error" not in found


def test_act_on_the_relays_tells_the_made_up_id_is_not_a_thing(on_relays: Home):
    found = on_relays.call(do="act", ids=["switch.r03", "switch.r11"], state="on")
    by_id = {thing["id"]: thing for thing in found["things"]}
    assert by_id["switch.r11"]["error"] == NOT_IN_THE_HOUSE
    assert "error" not in by_id["switch.r03"]


def test_look_with_a_wrong_token_says_so(home: Home):
    home.stub.token = "not-the-token"
    for arguments in ({"kind": "switch"}, {"ids": ["switch.office"]}, {"ids": ["a.b"] * 6}):
        found = home.call(do="look", **arguments)
        assert found == {
            "things": [],
            "more": 0,
            "error": "home_assistant_answered",
            "status": 401,
            "said": REFUSED_TOKEN,
        }


def test_look_at_an_address_that_does_not_answer_says_why(home: Home):
    home.stub.refuse = "out_unreachable"
    found = home.call(do="look", kind="switch")
    assert found["things"] == [] and found["error"] == "refused"
    assert found["reason"] == "out_unreachable"


def test_a_request_refused_for_its_account_says_the_account_to_ask(home: Home):
    """A house not connected yet: the refusal comes with the call that connects it, its
    arguments written out (Domo cannot guess the account's name nor where its token goes)."""
    port = int(home.base.rpartition(":")[2])
    asked = {
        "account_ask": {
            "name": "home",
            "for": "house",
            "hosts": [{"host": "127.0.0.1", "port": port}],
            "place": {"kind": "header", "name": "authorization", "template": "Bearer {value}"},
        }
    }
    for reason in ("account_not_yours", "account_removed"):
        home.stub.refuse = reason
        synced = home.call(do="sync")
        assert synced == {
            "places": 0, "things": 0, "gone": 0, "error": "refused", "reason": reason,
            "needs": asked,
        }  # fmt: skip
        looked = home.call(do="look", kind="switch")
        assert looked["reason"] == reason and looked["needs"] == asked
        # Said once for the whole act, not for each thing.
        acted = home.call(do="act", ids=["switch.office", "light.desk"], state="on")
        assert acted["needs"] == asked
        assert "needs" not in json.dumps(acted["things"]) + json.dumps(acted["errors"])
    # An address not open yet: the call that opens it, for this tool.
    home.stub.refuse = "closed_address"
    closed = home.call(do="sync")
    assert closed["needs"] == {"address_open": {"host": "127.0.0.1", "port": port, "tool": "home"}}
    # Open as a port of the machine that hosts Domo while it leads to a device of the house (bench
    # round 7), or the other way round: the call opens it again as what it is.
    for reason, on_host in (("not_on_host", False), ("host_not_opened", True)):
        home.stub.refuse = reason
        opened = {"host": "127.0.0.1", "port": port, "tool": "home", "on_host": on_host}
        assert home.call(do="sync")["needs"] == {"address_open": opened}
    # Any other refusal needs nothing of him, and the next call that goes through says none.
    home.stub.refuse = "out_unreachable"
    assert "needs" not in home.call(do="sync")
    home.stub.refuse = None
    assert "needs" not in home.call(do="look", kind="switch")


def test_the_address_of_a_base_is_its_host_and_port():
    address_of = tool_in(StubDomo())["address_of"]
    assert address_of("http://device:8000") == ("device", 8000)
    assert address_of("https://HA.example.org/") == ("ha.example.org", 443)
    assert address_of("http://homeassistant.local") == ("homeassistant.local", 80)
    assert address_of("http://[fd00::5]:8123/api") == ("fd00::5", 8123)
    assert address_of("homeassistant.local:8123") is None


def test_a_missing_id_is_not_an_error_for_look(home: Home):
    found = home.call(do="look", ids=["switch.nowhere"])
    assert found == {"things": [], "more": 0, "missing": ["switch.nowhere"]}


def test_act_with_a_wrong_token_says_so(home: Home):
    home.stub.token = "not-the-token"
    found = home.call(do="act", ids=["switch.office", "sensor.r0006"], state="on")
    refused = {"error": "home_assistant_answered", "status": 401, "said": REFUSED_TOKEN}
    assert found["errors"] == [{"domain": "switch", **refused}, {"domain": "sensor", **refused}]
    # Not "unknown": the answer was 401, and each thing says so, as the act does, plainly.
    for thing in found["things"]:
        assert thing["got"] == "unknown"
        assert thing["error"] == refused
    assert found["error"] == NOTHING_DONE


def test_what_the_house_answered_is_said_plainly():
    checked = tool_in(StubDomo())
    for status, said in (
        (401, REFUSED_TOKEN),
        (403, REFUSED_TOKEN),
        (404, "the house does not know it: it did nothing"),
        (500, "the house failed while answering: it may or may not have done it"),
        (503, "the house failed while answering: it may or may not have done it"),
    ):
        with pytest.raises(checked["Broken"]) as broken:
            checked["_checked"]({"status": status, "body": ""})
        assert broken.value.args[0] == {
            "error": "home_assistant_answered", "status": status, "said": said,
        }  # fmt: skip
    # A status with no plain meaning is told as it is.
    with pytest.raises(checked["Broken"]) as broken:
        checked["_checked"]({"status": 418, "body": ""})
    assert broken.value.args[0] == {"error": "home_assistant_answered", "status": 418}


def test_an_id_without_a_domain_is_unknown_and_never_posted(home: Home):
    found = home.call(do="act", ids=["office", "switch.hall"], state="on")
    assert [path for method, path in home.stub.asked if method == "POST"] == [
        "api/services/switch/turn_on"
    ]
    assert "api/states/office" not in [path for _, path in home.stub.asked]
    by_id = {thing["id"]: thing for thing in found["things"]}
    # Nothing was sent for it, and the result says so: never a quiet "unknown".
    assert by_id["office"] == {
        "id": "office", "name": "", "wanted": "on", "got": "unknown", "error": NOT_A_THING,
    }  # fmt: skip
    assert by_id["switch.hall"]["got"] == "on" and "error" not in by_id["switch.hall"]
    assert "error" not in found
    # Nothing sent at all: the act says it reached nothing.
    home.stub.asked.clear()
    nothing = home.call(do="act", ids=["r08"], state="on")
    assert home.stub.asked == []
    assert nothing["error"] == NOTHING_SENT
    assert nothing["things"] == [
        {"id": "r08", "name": "", "wanted": "on", "got": "unknown", "error": NOT_A_THING}
    ]


def test_the_address_is_kept_for_the_next_calls(home: Home):
    home.call(do="look", ids=["switch.office"])
    assert home.stub.kept == {"base": home.base}
    # Not given again: the one kept is used.
    found = home.run({"arguments": {"do": "look", "ids": ["switch.office"]}})
    assert found["things"][0]["id"] == "switch.office"
    fresh = StubDomo()
    nothing = tool_in(fresh)["run"]({"arguments": {"do": "look"}})
    assert nothing["things"] == [] and "base" in nothing["error"]


def heard_by(stub: StubDomo, events: list[Any]) -> Any:
    return tool_in(stub)["run"]({"arguments": {"do": "heard", "events": events}})


def said(id_: str, state: str, at: str | None = None, name: str | None = None) -> dict[str, Any]:
    """An event as the listen keeps it: the fields of the home tool's ``keep``."""
    return {"id": id_, "state": state, "at": at, "name": name}


def put_of(stub: StubDomo, key: str) -> list[Any]:
    """Every item of ``key`` the tool put in the world, in order."""
    return [item for one in stub.world_asked if one["do"] == "put" for item in one.get(key) or []]


def test_sync_opens_the_listen_with_the_secret_by_reference(home: Home):
    told = home.call(do="sync")
    # What a sync says is unchanged: the listen is opened at its end, quietly.
    assert set(told) == {"places", "things", "gone"}
    [listened] = home.stub.listened
    port = home.base.rpartition(":")[2]
    assert listened == {
        "url": f"ws://127.0.0.1:{port}/api/websocket",
        "opening": [
            {"expect": {"type": "auth_required"}},
            {"send": {"type": "auth", "access_token": "$secret"}},
            {"expect": {"type": "auth_ok"}},
            {"send": {"id": 1, "type": "subscribe_events", "event_type": "state_changed"}},
            # Open once Home Assistant says it listens.
            {"expect": {"id": 1, "type": "result", "success": True}},
        ],
        "keep": {
            "id": "event.data.entity_id",
            "state": "event.data.new_state.state",
            "at": "event.data.new_state.last_changed",
            "name": "event.data.new_state.attributes.friendly_name",
        },
        "when": {"type": "event"},
        "then": "heard",
        "account": "home",
        # A reconnection catches up with a sync: the tool names it, the core knows no operation.
        "catch_up": "sync",
    }
    # The token never: the gatekeeper puts it where the mark stands.
    assert TOKEN not in json.dumps(listened)
    # After the world's sync ended.
    assert home.stub.world_asked[-1]["do"] == "sync_end"
    ws_url_of = tool_in(StubDomo())["ws_url_of"]
    assert ws_url_of("https://ha.example.org:8443") == "wss://ha.example.org:8443/api/websocket"
    assert ws_url_of("http://ha.local:8123") == "ws://ha.local:8123/api/websocket"
    # A listen refused is said, the sync itself done.
    home.stub.refuse_listen = "closed_address"
    again = home.call(do="sync")
    assert again["listen_refused"] == "closed_address" and again["gone"] == 0


def test_heard_keeps_the_last_state_of_each_thing():
    stub = StubDomo()
    told = heard_by(
        stub,
        [
            said("light.desk", "on", "2026-12-06T10:00:00.123456+00:00", "Desk"),
            said("person.someone", "home"),
            said("light.hall", "on"),
            said("light.desk", "off", "2026-12-06T10:00:02+00:00"),
            said("light.hall", "on", "not a time"),
            {"id": "light.broken"},
            "not an event",
        ],
    )
    assert told == {"states": 3}
    assert stub.begun == ["heard"]
    assert put_of(stub, "states") == [
        {"id": "light.desk", "state": {"state": "off"}, "at": "2026-12-06T10:00:02+00:00"},
        # A person's thing keeps where Home Assistant says they are.
        {"id": "person.someone", "state": {"state": "home"}, "at": None},
        # A time that cannot be read is no time: the world's now.
        {"id": "light.hall", "state": {"state": "on"}, "at": None},
    ]
    assert put_of(stub, "presence") == [] and put_of(stub, "left") == []
    # Nothing woke Domo: he asked to hear nothing.
    assert stub.woken == []
    assert stub.asked == []
    assert heard_by(StubDomo(), []) == {"states": 0}


def test_a_motion_sensor_on_puts_someone_in_its_place():
    stub = StubDomo()
    stub.things = {
        "binary_sensor.hall_motion": {"id": "binary_sensor.hall_motion", "name": None,
                                      "kind": "motion", "place": "area:hall"},
        "binary_sensor.office": {"id": "binary_sensor.office", "name": None,
                                 "kind": "occupancy", "place": "area:office"},
        "binary_sensor.front_door": {"id": "binary_sensor.front_door", "name": None,
                                     "kind": "door", "place": "area:hall"},
    }  # fmt: skip
    heard_by(
        stub,
        [
            said("binary_sensor.hall_motion", "on"),
            said("binary_sensor.front_door", "on"),
            said("binary_sensor.office", "off"),
        ],
    )
    someone = {"person": None, "place": None, "sure": 0.6, "source": "house_system"}
    assert put_of(stub, "presence") == [{**someone, "thing": "binary_sensor.hall_motion"}]
    # The one turning off ends the someone it put there; a door says nobody is anywhere.
    assert put_of(stub, "left") == ["binary_sensor.office"]
    stub.world_asked.clear()
    heard_by(stub, [said("binary_sensor.hall_motion", "off")])
    assert put_of(stub, "presence") == []
    assert put_of(stub, "left") == ["binary_sensor.hall_motion"]
    # Nothing that senses anyone: the world is not asked what senses.
    stub.world_asked.clear()
    heard_by(stub, [said("light.desk", "on")])
    assert [one["do"] for one in stub.world_asked] == ["put"]


def test_heard_wakes_domo_only_for_what_he_asked_to_hear():
    stub = StubDomo()
    run = tool_in(stub)["run"]
    assert run({"arguments": {"do": "heard", "ids": ["lock.front"]}}) == {"hearing": ["lock.front"]}
    heard_by(stub, [said("light.desk", "on"), said("lock.front", "unlocked")])
    assert stub.woken == [{"heard": [said("lock.front", "unlocked")]}]
    assert run({"arguments": {"do": "heard", "ids": []}}) == {"hearing": []}
    heard_by(stub, [said("lock.front", "locked")])
    assert len(stub.woken) == 1


def worlds_functions() -> dict[str, Any]:
    """Home Assistant's template functions, over the fake's own floors, areas and things."""
    places = app.ha_places()
    floors = {one["id"]: one["name"] for one in places["floors"]}
    areas = {one["id"]: one for one in places["areas"]}
    where = {one["id"]: one["area"] for one in places["things"]}
    # What ``states`` iterates in Home Assistant: each thing with its id, state and attributes.
    states = [
        types.SimpleNamespace(
            entity_id=one["entity_id"],
            state=one["state"],
            attributes=one["attributes"],
            last_changed=datetime.fromisoformat(one["last_changed"]),
        )
        for one in app.ha_states()
    ]
    return {
        "floors": lambda: list(floors),
        "floor_name": lambda floor: floors[floor],
        "floor_areas": lambda floor: [name for name, one in areas.items() if one["floor"] == floor],
        "areas": lambda: list(areas),
        "area_name": lambda area: areas[area]["name"],
        "states": states,
        "area_id": where.get,
    }


def test_the_sync_template_renders_with_jinja():
    template = tool_in(StubDomo())["SYNC_TEMPLATE"]
    rendered = jinja2.Environment().from_string(template).render(**worlds_functions())
    assert json.loads(rendered) == app.ha_places()
    assert json.loads(rendered)["areas"], "the house has rooms"
    assert len(json.loads(rendered)["things"]) == len(app.ha_states())


def test_the_template_is_the_home_tool_s_own(home: Home):
    template = tool_in(StubDomo())["SYNC_TEMPLATE"]
    assert template == app.SYNC_TEMPLATE
    # The fake renders no other: it answers this one, as Home Assistant would.
    request = urllib.request.Request(
        home.base + "/api/template",
        data=json.dumps({"template": template}).encode(),
        headers={"Authorization": f"Bearer {TOKEN}"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=20) as answer:
        assert json.loads(answer.read()) == app.ha_places()


def test_the_sheet_is_what_the_brief_says():
    [starter] = [one for one in shipped() if one.name == "home"]
    sheet = starter.sheet
    assert sheet["line"] == "your house through Home Assistant: look, act, sync"
    assert sheet["connect"] == "can connect to Home Assistant (address, then a token in the vault)"
    operations: dict[str, Any] = sheet["operations"]
    assert {name: one["risks"] for name, one in operations.items()} == {
        "look": [],
        "act": ["physical"],
        "sync": [],
        "heard": [],
    }
    assert operations["look"]["says"] == "reads things' states"
    assert operations["act"]["says"] == "acts on things and reads them back"
    properties = sheet["parameters"]["properties"]  # type: ignore[index]
    assert properties["do"]["enum"] == ["look", "act", "sync", "heard"]
    assert properties["ids"]["maxItems"] == 50
    assert set(properties) == {
        "do", "base", "ids", "place", "kind", "state", "service", "data", "events"
    }  # fmt: skip
    assert len(str(sheet["description"])) <= 200


def test_home_s_bounds_fit_a_tool_that_hears_a_house():
    """A door asked to be heard opens and shuts more than twenty times a day, and a household
    acts on its house more than two hundred: past its bounds the tool is set aside and the house
    goes deaf, so the starter carries its own (``settings``), above the start of every tool."""
    [starter] = [one for one in shipped() if one.name == "home"]
    own = starter.sheet["settings"]
    assert own == {"wakes_per_day": 200, "launches_per_day": 2000}
    assert own["wakes_per_day"] > SETTINGS["wakes_per_day"].start
    assert own["launches_per_day"] > SETTINGS["launches_per_day"].start


def dry_runner(request: RunRequest) -> RunResult:
    """What the sandbox does of a dry run: the code runs, ``out`` answers nothing."""
    stub = StubDomo(dry=True)
    names: dict[str, Any] = {"__name__": "home_tool"}
    held = sys.modules.get("domo")
    sys.modules["domo"] = stub
    try:
        exec(compile(request.code, "tool.py", "exec"), names)
        output = names["run"](request.entry)
    finally:
        if held is None:
            del sys.modules["domo"]
        else:
            sys.modules["domo"] = held
    return RunResult(status="done", output=output, seconds=0.1)


async def test_home_is_installed_as_a_starter_and_passes_the_checks(
    session_factory: Any, live_clock: Any, tmp_path: Path
):
    held = Setup(session_factory, live_clock, STARTERS)
    held.sandbox._run = dry_runner  # noqa: SLF001 - what answers the dry runs
    await held.run_pass()
    async with session_factory() as reader:
        tool = (await reader.scalars(select(MadeTool).where(MadeTool.name == "home"))).one()
    assert (tool.state, tool.origin) == ("ready", "starter")
    assert tool.current_version_id is not None
    # Its three examples ran as dry runs, and no model was asked for a review.
    assert len(held.sandbox.runs) == 3
    assert held.reviewer.asked == []
    assert all(run.entry["dry_run"] is True for run in held.sandbox.runs)


# --- sync: the house put in the world ------------------------------------------------------


def puts(home: Home, key: str) -> list[list[dict[str, Any]]]:
    """The lists of ``key`` the tool put in the world, one per put, in order."""
    return [one[key] for one in home.stub.world_asked if one["do"] == "put" and key in one]


def test_sync_puts_floors_areas_and_every_entity(home: Home):
    told = home.call(do="sync")
    states = fake_states()
    plan = app.ha_places()
    assert told == {
        "places": len(plan["floors"]) + len(plan["areas"]),
        "things": len(states),
        "gone": 0,
    }
    stub = home.stub
    assert stub.begun == ["sync"]
    # The floors come first, with no parent; each room has its floor as its parent.
    [placed] = puts(home, "places")
    assert [one["id"] for one in placed[:2]] == ["floor:ground_floor", "floor:first_floor"]
    assert all(one["parent"] is None for one in placed[:2])
    kitchen = stub.places["area:kitchen"]
    assert (kitchen["name"], kitchen["parent"]) == ("Kitchen", "floor:ground_floor")
    assert stub.places["area:terrace"]["parent"] is None
    assert stub.places["area:bedroom"]["parent"] == "floor:first_floor"
    # Every entity is a thing, named or not; the ones in a room have it as their place.
    assert set(stub.things) == set(states)
    kitchen_switch = [one["id"] for one in plan["things"] if one["area"] == "kitchen"][0]
    thing = stub.things[kitchen_switch]
    assert thing["place"] == "area:kitchen"
    assert (thing["kind"], thing["state"], thing["name"]) == (
        "switch", {"state": "on"}, "Kitchen",
    )  # fmt: skip
    assert thing["can"] == ["turn_on", "turn_off", "toggle"]
    # Its state is stamped with the house's own moment of it (``last_changed``), never the core's
    # now: what the house tells of it later is compared on the house's clock.
    when = datetime.fromisoformat(states[kitchen_switch]["last_changed"])
    assert datetime.fromisoformat(thing["at"]) == when
    nameless = stub.things["switch.r0000"]
    assert (nameless["name"], nameless["place"]) == (None, None)
    assert stub.things["sensor.r0064"]["can"] == []
    # The begin and the end bracket the puts.
    order = [one["do"] for one in stub.world_asked]
    assert order[1] == "sync_begin" and order[-1] == "sync_end"


def test_sync_on_the_relays_puts_thirteen_things_in_unknown_place(on_relays: Home):
    told = on_relays.call(do="sync")
    assert told == {"places": 0, "things": 13, "gone": 0}
    stub = on_relays.stub
    assert len(stub.things) == 13
    assert {one["place"] for one in stub.things.values()} == {None}
    assert puts(on_relays, "places") == []
    sensor = stub.things[RELAY_SENSOR]
    # A device class tells the kind better than the domain does.
    assert (sensor["kind"], sensor["can"]) == ("door", [])
    # The fake's relays are switches to Home Assistant, as a real one names them (e8db79a).
    assert stub.things["switch.cellar_board_2_channel_12"]["kind"] == "switch"
    assert stub.things["switch.r01"]["kind"] == "switch"


def test_the_first_sync_wakes_domo_with_places_and_kinds_and_the_second_does_not(home: Home):
    home.call(do="sync")
    [content] = home.stub.woken
    plan = app.ha_places()
    assert content["first_sync"] == "home"
    # The names are the house system's: the call that gives the household's own is written out
    # (``needs``, as a refused request says it: a tool's words are data, never an instruction).
    assert "asks" not in content
    assert content["needs"] == {
        "world_set": [
            {"place_name": "<a place above>", "names": ["<its name in the household's language>"]},
            {"kind": "<a kind above>", "kind_names": ["<its name in the household's language>"]},
            {
                "thing": "<one that can harm, world_look: an oven, a heater on a switch>",
                "danger": "harms",
                "why": "<a few words>",
            },
        ]
    }
    assert content["places"] == [one["name"] for one in plan["floors"] + plan["areas"]]
    assert content["kinds"] == ["sensor", "switch"]
    again = home.call(do="sync")
    assert again["gone"] == 0
    assert len(home.stub.woken) == 1


def test_a_sync_of_a_house_that_lost_things_tells_how_many_are_gone(home: Home):
    home.call(do="sync")
    home.stub.things["light.removed"] = {"id": "light.removed"}
    assert home.call(do="sync")["gone"] == 1


def test_a_house_that_does_not_answer_is_never_synced_empty(home: Home):
    home.call(do="sync")
    home.stub.refuse = "closed"
    home.stub.world_asked.clear()
    told = home.call(do="sync")
    assert told["error"] == "refused" and told["places"] == 0
    # Nothing was begun nor ended: the world still holds what it held.
    assert [one["do"] for one in home.stub.world_asked] == ["look"]
    assert len(home.stub.things) == len(fake_states())


def test_sync_sends_in_chunks_of_at_most_three_hundred(home: Home):
    home.call(do="sync")
    assert len(fake_states()) == 1800
    sent = [one for one in home.stub.world_asked if one["do"] == "put"]
    assert len(sent) >= 6
    for one in sent:
        assert all(len(one.get(key) or []) <= 300 for key in ("places", "things"))
    assert len(puts(home, "things")) == 6
    # The places are sent before the things.
    kinds = [("places" if "places" in one else "things") for one in sent]
    assert kinds == sorted(kinds, key=lambda name: name != "places")
    assert len(home.stub.things) == 1800


def test_look_by_place_reads_only_that_place_s_things(home: Home):
    home.call(do="sync")
    found = home.call(do="look", place="Kitchen")
    plan = app.ha_places()
    wanted = {one["id"] for one in plan["things"] if one["area"] == "kitchen"}
    assert {one["id"] for one in found["things"]} == wanted
    assert {one["place"] for one in found["things"]} == {"Kitchen"}
    # Another filter still applies where the things are read.
    sensors = home.call(do="look", place="Kitchen", kind="sensor")["things"]
    assert {one["id"] for one in sensors} == {name for name in wanted if name.startswith("sensor.")}
    assert sensors and len(sensors) < len(wanted)
    # A place the world does not hold ("salon", in a house whose rooms have their English names
    # only) is no thing found: the rooms it holds are told, with the call that gives the one it
    # means that name, so that Domo names the closest and acts on it instead of asking.
    nowhere = home.call(do="look", place="salon")
    rooms = [str(one["name"]) for one in home.stub.places.values()]
    assert nowhere == {
        "things": [], "more": 0, "place_unknown": True, "places": rooms,
        "needs": {"world_set": {"place_name": "<the place it means, above>", "names": ["salon"]}},
    }  # fmt: skip
    assert "Living room" in rooms


def test_act_on_a_place_acts_on_what_can_take_the_gesture_there(home: Home):
    """« Allume le salon »: one act names the room. The things the world holds there that can
    take the gesture are acted on and read back (the call is judged on those things: an act on a
    room is about them, ``offered._things``); the rest is left alone."""
    home.call(do="sync")
    app.reset_house(["switch.living_room"])
    found = home.call(do="act", place="Living room", state="on")
    assert [one["id"] for one in found["things"]] == ["switch.living_room"]
    assert found["things"][0]["got"] == "on" and "needs" not in found
    assert fake_states()["switch.living_room"]["state"] == "on"
    # One request to the house: it said the switch changed, nothing is read again.
    assert home.stub.asked == [("POST", "api/services/switch/turn_on")]
    # A kind the room has nothing of: nothing is sent, and what can be acted on there is told.
    app.reset_house(["switch.living_room"])
    home.stub.asked.clear()
    lights = home.call(do="act", place="Living room", kind="light", state="on")
    assert lights["things"] == [] and "error" in lights
    assert lights["here"] == [{"id": "switch.living_room", "name": "Living room", "kind": "switch"}]
    assert not [path for method, path in home.stub.asked if method == "POST"]
    # A room the world does not hold: what a look says of it, the call that names it included.
    salon = home.call(do="act", place="salon", state="on")
    assert salon["place_unknown"] is True and "Living room" in salon["places"]
    assert salon["error"] == NOTHING_SENT
    assert salon["needs"]["world_set"]["names"] == ["salon"]
    # The cold « salon » (item 11): the act itself, on the place he judges meant, is offered
    # first, the same gesture, so that he acts on the one that fits without asking; naming it
    # is for next time.
    assert list(salon["needs"]) == ["t_home", "world_set"]
    assert salon["needs"]["t_home"] == {
        "do": "act", "place": "<the place it means, above>", "state": "on"
    }  # fmt: skip
    # Ids given: the room changes nothing.
    both = home.call(do="act", ids=["switch.office"], place="Living room", state="off")
    assert [one["id"] for one in both["things"]] == ["switch.office"]


def test_act_on_a_room_acts_on_the_room_of_that_very_name_only(home: Home):
    """« Allume la chambre »: the room of that whole name is acted on, never another whose name
    only holds the word (« Small bedroom »). Words that name no room wholly: nothing is sent,
    the rooms that hold them are told with the call that names the one meant, for Domo to
    pick."""
    home.call(do="sync")
    app.reset_house([])
    found = home.call(do="act", place="bedroom", state="off")
    assert [one["id"] for one in found["things"]] == ["switch.bedroom"]
    assert fake_states()["switch.small_bedroom"]["state"] == "on"
    home.stub.asked.clear()
    small = home.call(do="act", place="small", state="off")
    assert not [path for method, path in home.stub.asked if method == "POST"]
    # The words fit a room, not wholly: told as places that fit, never as a room unknown.
    assert small == {
        "things": [], "more": 0, "places_fit": True, "places": ["Small bedroom"],
        "error": NOTHING_SENT,
        "needs": {
            "t_home": {"do": "act", "place": "<the place it means, above>", "state": "off"},
            "world_set": {"place_name": "<the place it means, above>", "names": ["small"]},
        },
    }  # fmt: skip
    # A look by place stays as it was.
    assert home.call(do="look", place="Small bedroom")["things"]


def test_act_on_a_room_two_places_share_tells_them_apart(home: Home):
    """« Allume la chambre » in a house of two rooms named « Bedroom »: nothing is sent, and the
    places that fit come as the world tells them, each with its id and a thing in it, for Domo to
    name the one he means by its id."""
    home.call(do="sync")
    home.stub.asked.clear()
    two = [
        {"name": "Bedroom", "id": "7d3c0f5e-0000-4000-8000-000000000001", "holds": "Desk lamp"},
        {"name": "Bedroom", "id": "7d3c0f5e-0000-4000-8000-000000000002", "holds": "Bed lamp"},
    ]
    home.stub._look = lambda request: {  # type: ignore[method-assign]
        "things": [], "places": two, "widened": True, "more": 0, "fit": True
    }  # fmt: skip
    found = home.call(do="act", place="bedroom", state="on")
    assert not [path for method, path in home.stub.asked if method == "POST"]
    assert found["places_fit"] is True and "place_unknown" not in found
    assert found["places"] == two


def test_act_on_neither_ids_nor_place_acts_on_the_whole_house(home: Home):
    """« Éteins tout »: one act, no ids. The house is read once and every thing that can take the
    gesture and is not already in the state asked is acted on, a nameless switch as well as a
    named one (in the live bench, Domo's own pick left two nameless switches on)."""
    app.reset_house()
    home.call(do="sync")
    switches = [name for name in fake_states() if name.startswith("switch.")]
    on = ["switch.kitchen", "switch.hall", "switch.r0007", "switch.r0031"]
    app.reset_house([name for name in switches if name not in on])
    found = home.call(do="act", state="off")
    assert sorted(one["id"] for one in found["things"]) == sorted(on)
    assert {one["got"] for one in found["things"]} == {"off"}
    assert not [
        name
        for name, one in fake_states().items()
        if name.startswith("switch.") and one["state"] == "on"
    ]
    # The sensors are never asked: no service of theirs.
    posted = [path for method, path in home.stub.asked if method == "POST"]
    assert posted == ["api/services/switch/turn_off"]
    # Nothing left to do: nothing is sent, and it says how many already were.
    home.stub.asked.clear()
    again = home.call(do="act", state="off")
    assert again["things"] == [] and again["already"] == len(switches)
    assert not [path for method, path in home.stub.asked if method == "POST"]
    # A kind: only that kind.
    app.reset_house()
    lights = home.call(do="act", kind="light", state="off")
    assert lights["things"] == [] and lights["already"] == 0


def test_act_on_the_whole_house_is_bounded(home: Home):
    app.reset_house()
    home.call(do="sync")
    found = home.call(do="act", service="toggle")
    assert len(found["things"]) == 50 and found["more"] == 14


def test_act_on_the_whole_house_never_acts_on_what_the_world_does_not_hold(home: Home):
    """Review-4 F2: the launch of « éteins tout » is decided on the things the world holds; a
    thing the house added since the last sync is not acted on, and it is said."""
    app.reset_house()
    home.call(do="sync")
    added = next(name for name in fake_states() if name.startswith("switch."))
    del home.stub.things[added]
    found = home.call(do="act", state="off")
    assert added not in {one["id"] for one in found["things"]}
    assert found["not_synced"] == 1
    assert fake_states()[added]["state"] == "on"


def test_sync_makes_one_request_to_the_house(home: Home):
    home.call(do="sync")
    assert home.stub.asked == [("POST", "api/template")]


def test_a_sync_of_a_house_with_long_names_stays_under_the_sandbox_s_bound(
    home: Home, monkeypatch: pytest.MonkeyPatch
):
    real = app.ha_states

    def named() -> list[dict[str, Any]]:
        return [
            {**one, "attributes": {"friendly_name": f"{one['entity_id']} " + "n" * 235}}
            for one in real()
        ]

    monkeypatch.setattr(app, "ha_states", named)
    told = home.call(do="sync")
    assert told["things"] == 1800 and "error" not in told
    sent = puts(home, "things")
    # 300 things of ~250 bytes of name do not fit one request: the pieces are cut by weight.
    assert len(sent) > 6 and all(len(one) <= 300 for one in sent)
    assert len(home.stub.things) == 1800


def test_a_first_sync_that_fails_after_one_put_has_woken_domo_and_the_next_does_not(home: Home):
    home.stub.fail_put = 3
    failed = home.call(do="sync")
    assert failed["error"] == "world_refused" and failed["things"] == 0
    assert len(home.stub.world_asked) > 3 and len(home.stub.woken) == 1
    # The things put before the failure are in the world: this is no first sync any more.
    home.stub.fail_put = None
    told = home.call(do="sync")
    assert told["things"] == 1800 and len(home.stub.woken) == 1


# --- a sync whose answer is not the whole house changes nothing (A6) ----------------------------


def answering(home: Home, answers: dict[str, dict[str, Any]]) -> list[str]:
    """``home``'s requests to the house answered by ``answers`` (by template: the tool's own, or
    the one with no floors), as a house that answers so would; the templates asked, in order."""
    templates = tool_in(StubDomo())
    by_text = {templates["SYNC_TEMPLATE"]: "floors", templates["NO_FLOORS_TEMPLATE"]: "no floors"}
    asked: list[str] = []

    def out(method: str, url: str, headers: Any = None, body: Any = None, account: Any = None):
        which = by_text[json.loads(body)["template"]]
        asked.append(which)
        return answers[which]

    home.stub.out = out  # type: ignore[method-assign]
    return asked


def test_a_sync_whose_answer_is_not_the_whole_house_changes_nothing_and_says_so(home: Home):
    home.call(do="sync")
    held = dict(home.stub.things)
    wrong_bodies = [
        "[]",
        "null",
        json.dumps({"floors": [], "areas": []}),
        json.dumps({"floors": [], "areas": [], "things": "all"}),
        json.dumps({"floors": [{"name": "Up"}], "areas": [], "things": []}),
        json.dumps({"floors": [], "areas": [{"name": "Hall"}], "things": []}),
        json.dumps({"floors": [], "areas": [], "things": [{"name": "Lamp"}, 3]}),
        # A house with no thing at all: a Home Assistant always lists some (its home zone, the
        # sun): no house answers so, and it never makes the world forget its things.
        json.dumps({"floors": [], "areas": [], "things": []}),
        json.dumps({"floors": [{"id": "up", "name": "Up"}], "areas": [], "things": []}),
    ]
    for body in wrong_bodies:
        home.stub.world_asked.clear()
        answering(home, {"floors": {"status": 200, "headers": {}, "body": body}})
        told = home.call(do="sync")
        assert told["error"] == "home_assistant_answered", body
        assert told["said"] == "not the whole house", body
        assert (told["places"], told["things"], told["gone"]) == (0, 0, 0)
        # Nothing was begun nor put: the world holds what it held.
        assert [one["do"] for one in home.stub.world_asked] == ["look"], body
        assert home.stub.things == held


def test_a_name_over_the_world_s_bound_is_cut_and_said_never_the_whole_sync_lost(home: Home):
    """One name of 400 characters (the world takes 300 at most) is cut and the result says how
    many were; one id over the bound cannot be cut (it is the thing): that thing is left out,
    and said. The rest of the house is synced."""
    house = app.ha_places()
    things = [
        {"id": "light.long", "name": "L" * 400, "state": "on", "class": "", "area": None},
        {"id": "light." + "x" * 400, "name": "Far", "state": "on", "class": "", "area": None},
        {"id": "light.plain", "name": "Plain", "state": "off", "class": "", "area": None},
    ]
    areas = [{"id": "big", "name": "R" * 400, "floor": None}]
    body = json.dumps({**house, "floors": [], "areas": areas, "things": things})
    answering(home, {"floors": {"status": 200, "headers": {}, "body": body}})
    told = home.call(do="sync")
    assert "error" not in told
    assert (told["places"], told["things"]) == (1, 2)
    assert (told["names_cut"], told["left_out"]) == (2, 1)
    assert len(home.stub.things["light.long"]["name"]) == 300
    assert "light.plain" in home.stub.things
    assert len(home.stub.places["area:big"]["name"]) == 300


def test_a_cover_that_opens_the_house_is_a_garage_door_and_a_shutter_stays_a_cover(home: Home):
    """A garage, a gate or a door that moves is what opens the house (``access.marks``): its kind
    says so; a shutter stays a cover."""
    house = app.ha_places()
    things = [
        {"id": "cover.garage", "name": "Garage", "state": "closed", "class": "garage",
         "area": None},
        {"id": "cover.gate", "name": "Gate", "state": "closed", "class": "gate", "area": None},
        {"id": "cover.shutter", "name": "Shutter", "state": "open", "class": "", "area": None},
        {"id": "binary_sensor.front", "name": "Front", "state": "off", "class": "door",
         "area": None},
    ]  # fmt: skip
    body = json.dumps({**house, "floors": [], "areas": [], "things": things})
    answering(home, {"floors": {"status": 200, "headers": {}, "body": body}})
    assert "error" not in home.call(do="sync")
    kinds = {key: one["kind"] for key, one in home.stub.things.items()}
    assert kinds == {
        "cover.garage": "garage_door",
        "cover.gate": "garage_door",
        "cover.shutter": "cover",
        "binary_sensor.front": "door",
    }


def test_a_house_with_no_floors_is_synced_with_its_rooms(home: Home):
    """A Home Assistant older than its floors answers the tool's template with an error: the
    rooms and things are read again without the floors, never the whole sync lost."""
    house = app.ha_places()
    alone = {**house, "floors": [], "areas": [{**one, "floor": None} for one in house["areas"]]}
    asked = answering(
        home,
        {
            "floors": {"status": 400, "headers": {}, "body": '{"message": "floors is undefined"}'},
            "no floors": {"status": 200, "headers": {}, "body": json.dumps(alone)},
        },
    )
    told = home.call(do="sync")
    assert asked == ["floors", "no floors"]
    assert "error" not in told
    assert told["places"] == len(house["areas"]) and told["things"] == len(house["things"])
    assert home.stub.places["area:kitchen"]["parent"] is None


def test_a_sync_refused_for_another_reason_is_not_asked_again(home: Home):
    asked = answering(home, {"floors": {"status": 401, "headers": {}, "body": '{"message": "no"}'}})
    told = home.call(do="sync")
    assert asked == ["floors"]
    assert told["error"] == "home_assistant_answered" and told["status"] == 401


# --- nothing is cut without a word (item 20) -----------------------------------------------------


def test_an_act_on_a_room_of_more_than_fifty_things_says_how_many_more(home: Home):
    app.reset_house()
    switches = [name for name in fake_states() if name.startswith("switch.")]
    assert len(switches) > 50
    held = [
        {"id": name, "name": name, "place": "Everything", "kind": "switch", "state": None}
        for name in switches
    ]
    home.stub._look = lambda request: {  # type: ignore[method-assign]
        "things": held, "places": [], "widened": False, "more": 0
    }  # fmt: skip
    found = home.call(do="act", place="Everything", service="toggle")
    assert len(found["things"]) == 50
    assert found["more"] == len(switches) - 50


def test_the_first_sync_s_wake_says_how_many_names_it_could_not_hold():
    first_words = tool_in(StubDomo())["_first_words"]
    places = [{"name": f"Room {number} " + "r" * 40} for number in range(300)]
    things = [{"kind": f"kind_{number}"} for number in range(40)]
    told = first_words(places, things)
    assert len(json.dumps(told, ensure_ascii=False).encode("utf-8")) <= 3500
    assert told["places_more"] == 300 - len(told["places"]) > 0
    assert told.get("kinds_more", 0) == 40 - len(told["kinds"])
    # A small house is told whole, with no count.
    small = first_words(places[:3], things[:2])
    assert "places_more" not in small and "kinds_more" not in small
