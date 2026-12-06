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
from pathlib import Path
from typing import Any

import jinja2
import pytest
from domo_common.sandbox_api import RunRequest, RunResult
from domo_core.madetools.models import MadeTool
from domo_core.madetools.starters import STARTERS, shipped
from sqlalchemy import select
from test_starters import Setup

from tests.fakes.fake_device import app
from tests.fakes.fake_device.serving import served

TOKEN = "home-test-token"
HOME = STARTERS / "home"
RELAY_SENSOR = "binary_sensor.alarm_zone_12_contact"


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

    def write(self, sql: str, params: list[Any] | None = None, space: str = "common") -> None:
        if sql.startswith("INSERT"):
            self.kept["base"] = str((params or [""])[0])

    def read(self, sql: str, params: Any = (), space: str = "common") -> list[dict[str, str]]:
        return [{"value": self.kept["base"]}] if "base" in self.kept else []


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
    # Up to five, one read each; never the whole listing.
    assert home.stub.asked == [
        ("GET", "api/states/switch.office"),
        ("GET", "api/states/switch.hall"),
        ("GET", "api/states/switch.nowhere"),
    ]
    ids = [f"switch.{name}" for name in app.PLAIN_SWITCHES[:8]]
    many = home.call(do="look", ids=ids)
    assert [thing["id"] for thing in many["things"]] == ids
    assert home.stub.asked == [("GET", "api/states")]


def test_look_never_returns_more_than_sixty_and_counts_the_rest(home: Home):
    sensors = [name for name in fake_states() if name.startswith("sensor.")]
    assert len(sensors) > 100
    found = home.call(do="look", kind="sensor")
    assert len(found["things"]) == 60
    assert found["more"] == len(sensors) - 60


def test_look_by_place_is_not_known_yet(home: Home):
    found = home.call(do="look", kind="switch", place="kitchen")
    assert found["place_unknown"] is True
    assert found["things"]


def test_act_groups_by_domain_and_reads_back_wanted_and_got(home: Home):
    found = home.call(do="act", ids=["switch.office", "sensor.r0006", "switch.hall"], state="off")
    posts = [path for method, path in home.stub.asked if method == "POST"]
    # One service call for each domain, never a second act.
    assert posts == ["api/services/switch/turn_off", "api/services/sensor/turn_off"]
    assert home.stub.asked[:2] == [("POST", path) for path in posts]
    # Then each thing is read back, once.
    assert [path for method, path in home.stub.asked[2:]] == [
        "api/states/switch.office",
        "api/states/sensor.r0006",
        "api/states/switch.hall",
    ]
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


def test_act_on_the_relays_tells_the_sensor_did_not_change(on_relays: Home):
    found = on_relays.call(do="act", ids=["switch.r03", RELAY_SENSOR], state="on")
    by_id = {thing["id"]: thing for thing in found["things"]}
    # The house answers 200 and nothing: only what is read back says what happened.
    assert by_id["switch.r03"]["wanted"] == "on" and by_id["switch.r03"]["got"] == "on"
    sensor = by_id[RELAY_SENSOR]
    assert sensor["wanted"] == "on" and sensor["got"] != sensor["wanted"]


def test_act_on_an_unknown_id_says_unknown(home: Home):
    found = home.call(do="act", ids=["switch.nowhere", "switch.office"], state="on")
    by_id = {thing["id"]: thing for thing in found["things"]}
    assert by_id["switch.nowhere"] == {
        "id": "switch.nowhere",
        "name": "",
        "wanted": "on",
        "got": "unknown",
    }
    assert by_id["switch.office"]["got"] == "on"


def test_look_with_a_wrong_token_says_so(home: Home):
    home.stub.token = "not-the-token"
    for arguments in ({"kind": "switch"}, {"ids": ["switch.office"]}, {"ids": ["a.b"] * 6}):
        found = home.call(do="look", **arguments)
        assert found == {
            "things": [],
            "more": 0,
            "error": "home_assistant_answered",
            "status": 401,
        }


def test_look_at_an_address_that_does_not_answer_says_why(home: Home):
    home.stub.refuse = "out_unreachable"
    found = home.call(do="look", kind="switch")
    assert found["things"] == [] and found["error"] == "refused"
    assert found["reason"] == "out_unreachable"


def test_a_missing_id_is_not_an_error_for_look(home: Home):
    found = home.call(do="look", ids=["switch.nowhere"])
    assert found == {"things": [], "more": 0}


def test_act_with_a_wrong_token_says_so(home: Home):
    home.stub.token = "not-the-token"
    found = home.call(do="act", ids=["switch.office", "sensor.r0006"], state="on")
    assert found["errors"] == [
        {"domain": "switch", "error": "home_assistant_answered", "status": 401},
        {"domain": "sensor", "error": "home_assistant_answered", "status": 401},
    ]
    # Not "unknown": the answer was 401, and each thing says so.
    for thing in found["things"]:
        assert thing["got"] == "unknown"
        assert thing["error"] == {"error": "home_assistant_answered", "status": 401}


def test_an_id_without_a_domain_is_unknown_and_never_posted(home: Home):
    found = home.call(do="act", ids=["office", "switch.hall"], state="on")
    assert [path for method, path in home.stub.asked if method == "POST"] == [
        "api/services/switch/turn_on"
    ]
    assert "api/states/office" not in [path for _, path in home.stub.asked]
    by_id = {thing["id"]: thing for thing in found["things"]}
    assert by_id["office"] == {"id": "office", "name": "", "wanted": "on", "got": "unknown"}
    assert by_id["switch.hall"]["got"] == "on"


def test_the_address_is_kept_for_the_next_calls(home: Home):
    home.call(do="look", ids=["switch.office"])
    assert home.stub.kept == {"base": home.base}
    # Not given again: the one kept is used.
    found = home.run({"arguments": {"do": "look", "ids": ["switch.office"]}})
    assert found["things"][0]["id"] == "switch.office"
    fresh = StubDomo()
    nothing = tool_in(fresh)["run"]({"arguments": {"do": "look"}})
    assert nothing["things"] == [] and "base" in nothing["error"]


def test_sync_and_heard_are_to_come(home: Home):
    assert home.call(do="sync") == {"todo": True}
    assert home.call(do="heard", events=[]) == {"todo": True}
    assert home.stub.begun[-2:] == ["sync", "heard"]
    assert home.stub.asked == []


def worlds_functions() -> dict[str, Any]:
    """Home Assistant's template functions, over the fake's own floors and areas."""
    places = app.ha_places()
    floors = {one["id"]: one["name"] for one in places["floors"]}
    areas = {one["id"]: one for one in places["areas"]}
    return {
        "floors": lambda: list(floors),
        "floor_name": lambda floor: floors[floor],
        "floor_areas": lambda floor: [name for name, one in areas.items() if one["floor"] == floor],
        "areas": lambda: list(areas),
        "area_name": lambda area: areas[area]["name"],
        "area_entities": lambda area: [
            name for name, where in places["entities"].items() if where == area
        ],
    }


def test_the_sync_template_renders_with_jinja():
    template = tool_in(StubDomo())["SYNC_TEMPLATE"]
    rendered = jinja2.Environment().from_string(template).render(**worlds_functions())
    assert json.loads(rendered) == app.ha_places()
    assert json.loads(rendered)["areas"], "the house has rooms"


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
