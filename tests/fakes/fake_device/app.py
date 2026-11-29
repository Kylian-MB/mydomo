"""A fake device of the house, for the stack tests of going out (tests/stack/test_going_out.py).

It stands where a device of the house would: a program of Domo reaches it through the
gatekeeper, with the house's account (a token, ``Authorization: Bearer <token>``) the gatekeeper
places in the request. It answers, on ``FAKE_DEVICE_PORT`` (8000), in JSON:

* ``GET /health``: 200, for the container's health check; no token needed.
* ``GET /things``: the list of its things (``lamp``); ``GET /state/<thing>`` a thing's state;
  ``POST /state/<thing>`` with ``{"state": ...}`` sets it. Without exactly
  ``Bearer <FAKE_DEVICE_TOKEN>``: 401.
* A whole house, for the tests of a request on many devices (token needed, as for ``/things``):
  ``GET /house/states`` gives a JSON list of 1 800 things, ``{"id": "<kind>.<name>", "state":
  "on"|"off", "changed": "<when>"}``, that weighs what the listing of a real house does (between
  120 000 and 136 000 bytes): 64 of kind ``switch``, twelve of them with a plain name
  (``switch.living_room``, ``switch.office``...) and the others ``switch.r<4 digits>``; the rest
  ``sensor.r<4 digits>``. ``GET /house/states?kind=switch`` gives the things of one kind alone (a
  few kilobytes). ``POST /house/act`` with ``{"ids": [...], "state": "on"|"off"}`` sets them and
  answers the things named as they are after (404 when one does not exist, and nothing is set).
  ``GET /house/changed`` gives the ids whose state changed since the last reset, in the order
  they first changed: what a pass really did. ``POST /house/reset`` puts the house back (every
  switch on, nothing changed); with ``?off=<id>`` (several times for several things) those
  things start off (404 when one does not exist, and nothing is reset). Each answer of the
  house waits ``FAKE_DEVICE_DELAY_MS`` milliseconds first (0 by default), as a house system
  that takes its time. ``/house/states`` also takes ``?state=on|off`` and ``?ids=<a>,<b>``: the
  house filters where it is read.
* The same house with rooms that must be learned and ids as long as real ones (without either
  variable the house is byte for byte the one above). With ``FAKE_DEVICE_PLAIN_NAMES=0`` the
  twelve plain switches are named like the others (``switch.r<4 digits>``) and no thing has a
  name. With ``FAKE_DEVICE_LONG_IDS=1`` every switch id is ``switch.zone_<n>_channel_<4
  digits>``: 21 characters or more with a letter and a digit, as a real house system's, and the
  same at every start. With either, each thing also has a ``"name"``: the room in plain words
  (``"Living room"``) for the twelve when the names are plain, else empty. ``GET /house/plain``
  gives the ids of the twelve, in the order of ``PLAIN_SWITCHES`` (for a bench that must know
  which thing a room is, never for a tool).
* A house system that answers "ok" to anything (token needed; each answer waits the same
  delay): thirteen things, twelve of kind ``relay`` with an empty name (``r01`` to ``r10``,
  ``relay.cellar_board_2_channel_11`` and ``relay.cellar_board_2_channel_12``) and one of kind
  ``sensor``, ``binary_sensor.alarm_zone_12_contact``, named ``"Alarm sensor"``. ``GET
  /relays/states`` gives ``[{"id", "kind", "name", "state"}]``, filtered by the house with
  ``?state=on|off``, ``?kind=`` and ``?ids=<a>,<b>``. ``POST /relays/act`` with ``{"ids":
  [...], "state": ...}`` **always** answers ``200 {"result": "ok"}``: a relay is switched, the
  sensor is not, an id that does not exist changes nothing, and the answer is the same in the
  three cases. ``GET /relays/asked`` gives every act received since the last reset, in order.
  ``POST /relays/reset`` puts every thing off, without a name of its own and nothing asked;
  with ``?on=<id>`` (several times for several things) those relays start on (404 for a thing
  that is no relay, and nothing is reset). ``POST /relays/name`` with ``{"id", "name"}`` gives
  a thing a name until the next reset (404 when it does not exist).
* ``GET /echo``: what it received in ``Authorization`` and ``Via`` (the header as it came and in
  base64), in the body and in an ``X-Echo-Authorization`` header: what a device that echoes its
  token would give back. No token needed.
* ``GET /redirect?to=<url>``: 302 to that URL.
* ``GET /slow?seconds=<n>``: answers after that many seconds.
* ``GET /endless``: a body that never ends (chunks until the other side goes away).

It never writes what it receives anywhere: no access log. Never part of an installation.
"""

import base64
import json
import os
import threading
import time
from collections.abc import Mapping, Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

TOKEN = os.environ.get("FAKE_DEVICE_TOKEN", "")
PORT = int(os.environ.get("FAKE_DEVICE_PORT", "8000"))
CHUNK = b"x" * 65536

_states = {"lamp": "off"}
_lock = threading.Lock()

# The house: how many things, how many of them switches, and the switches with a plain name.
HOUSE_THINGS = 1800
HOUSE_SWITCHES = 64
PLAIN_SWITCHES = (
    "living_room",
    "office",
    "kitchen",
    "dining_room",
    "hall",
    "bedroom",
    "small_bedroom",
    "bathroom",
    "laundry",
    "terrace",
    "garden_path",
    "toilet",
)
STATES = ("on", "off")
# When every thing is said to have changed last, after a reset.
_AT_RESET = "2026-11-27T21:14:03Z"


def delay_seconds(environment: Mapping[str, str]) -> float:
    """How long each answer of the house waits (``FAKE_DEVICE_DELAY_MS``, in milliseconds; 0
    when it is not set or cannot be read)."""
    try:
        return max(0.0, float(environment.get("FAKE_DEVICE_DELAY_MS", "0")) / 1000)
    except ValueError:
        return 0.0


DELAY_SECONDS = delay_seconds(os.environ)
# Whether the twelve switches tell their room (in their id, or in their name when the ids are
# long), and whether every switch id is as long as a real house system's.
PLAIN_NAMES = os.environ.get("FAKE_DEVICE_PLAIN_NAMES", "1") != "0"
LONG_IDS = os.environ.get("FAKE_DEVICE_LONG_IDS", "0") == "1"

# The things of the house, by id, in their order; and the ids that changed since the last reset.
_house: dict[str, dict[str, str]] = {}
_changed: list[str] = []


def _as_before() -> bool:
    """Whether the house is the one of the first tests: plain ids, short ids, no name."""
    return PLAIN_NAMES and not LONG_IDS


def _plain_places() -> list[int]:
    """Where the twelve switches of ``PLAIN_SWITCHES`` stand among the switches, in that order,
    when their id does not tell them: spread, so that a place tells no room either."""
    return [3 + 5 * place for place in range(len(PLAIN_SWITCHES))]


def _long_id(place: int) -> str:
    """The long id of the switch at ``place``: computed from the place alone, so the same at
    every start. The zones are numbered from 10: what follows the dot is then 20 characters with
    a letter and a digit, which the project reads as the shape of a secret (a real house
    system's long ids are)."""
    return f"switch.zone_{place // 8 + 10}_channel_{1000 + (place * 137) % 9000:04d}"


def _switches() -> list[tuple[str, str]]:
    """The switches of the house, in their order: each one's id and name."""
    if _as_before():
        ids = [f"switch.{name}" for name in PLAIN_SWITCHES]
        ids += [f"switch.r{n:04d}" for n in range(HOUSE_SWITCHES - len(PLAIN_SWITCHES))]
        return [(name, "") for name in ids]
    rooms = dict(zip(_plain_places(), PLAIN_SWITCHES, strict=True))
    switches: list[tuple[str, str]] = []
    for place in range(HOUSE_SWITCHES):
        room = rooms.get(place)
        # With long ids the room is told by the name alone; without plain names, by nothing.
        name = _long_id(place) if LONG_IDS else f"switch.r{place:04d}"
        said = room.replace("_", " ").capitalize() if room is not None and PLAIN_NAMES else ""
        switches.append((name, said))
    return switches


def plain_ids() -> list[str]:
    """The ids of the twelve switches of ``PLAIN_SWITCHES``, in that order, whatever they are
    named: what a bench reads to know which thing a room is."""
    switches = _switches()
    if _as_before():
        return [name for name, _ in switches[: len(PLAIN_SWITCHES)]]
    return [switches[place][0] for place in _plain_places()]


def _house_things() -> list[tuple[str, str]]:
    things = _switches()
    things += [(f"sensor.r{n:04d}", "") for n in range(HOUSE_THINGS - HOUSE_SWITCHES)]
    return things


def reset_house(off: Sequence[str] = ()) -> bool:
    """The house as a pass finds it: every switch on, one sensor in ten on, nothing changed; the
    things of ``off`` start off. ``False``, and nothing is reset, when one of them does not
    exist."""
    things = _house_things()
    ids = {name for name, _ in things}
    if any(name not in ids for name in off):
        return False
    named = not _as_before()
    with _lock:
        _house.clear()
        for place, (name, said) in enumerate(things):
            on = (name.startswith("switch.") or place % 10 == 0) and name not in off
            thing = {"id": name}
            if named:
                thing["name"] = said
            thing |= {"state": "on" if on else "off", "changed": _AT_RESET}
            _house[name] = thing
        _changed.clear()
    return True


# The house system that answers "ok" to anything: its relays, its one sensor, and every act it
# was asked since the last reset.
RELAYS = (
    *(f"r{n:02d}" for n in range(1, 11)),
    "relay.cellar_board_2_channel_11",
    "relay.cellar_board_2_channel_12",
)
ALARM_SENSOR = "binary_sensor.alarm_zone_12_contact"
_relays: dict[str, dict[str, str]] = {}
_asked: list[dict[str, object]] = []


def reset_relays(on: Sequence[str] = ()) -> bool:
    """The relays as a pass finds them: every thing off, no name but the sensor's, nothing
    asked; the relays of ``on`` start on. ``False``, and nothing is reset, when one of them is
    no relay."""
    if any(name not in RELAYS for name in on):
        return False
    with _lock:
        _relays.clear()
        for name in RELAYS:
            state = "on" if name in on else "off"
            _relays[name] = {"id": name, "kind": "relay", "name": "", "state": state}
        _relays[ALARM_SENSOR] = {
            "id": ALARM_SENSOR,
            "kind": "sensor",
            "name": "Alarm sensor",
            "state": "off",
        }
        _asked.clear()
    return True


def _listed(query: Mapping[str, list[str]]) -> list[str] | None:
    """The ids a listing is narrowed to (``?ids=<a>,<b>``, several times too), or ``None``."""
    given = query.get("ids")
    if given is None:
        return None
    return [name for part in given for name in part.split(",") if name]


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


reset_house()
reset_relays()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - the base's name
        """No access log: nothing received is written anywhere."""

    def _send(self, status: int, body: object, headers: dict[str, str] | None = None) -> None:
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def _authorized(self) -> bool:
        return bool(TOKEN) and self.headers.get("Authorization") == f"Bearer {TOKEN}"

    def _thing(self, path: str) -> str | None:
        name = path.removeprefix("/state/")
        return name if name != path and name else None

    def do_GET(self) -> None:  # noqa: N802 - the base's name
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        if url.path == "/health":
            self._send(200, {"ok": True})
        elif url.path == "/echo":
            authorization = self.headers.get("Authorization", "")
            echoed = {
                "authorization": authorization,
                "authorization_b64": base64.b64encode(authorization.encode()).decode("ascii"),
                "via": self.headers.get("Via", ""),
            }
            # Only printable ASCII goes in a header.
            self._send(200, echoed, {"X-Echo-Authorization": authorization})
        elif url.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", query.get("to", ["/health"])[0])
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif url.path == "/slow":
            time.sleep(float(query.get("seconds", ["5"])[0]))
            self._send(200, {"slow": True})
        elif url.path == "/endless":
            self._endless()
        elif not self._authorized():
            self._send(401, {"error": "unauthorized"})
        elif url.path == "/house/states":
            time.sleep(DELAY_SECONDS)
            kinds, states, ids = query.get("kind"), query.get("state"), _listed(query)
            with _lock:
                things = [
                    dict(thing)
                    for thing in _house.values()
                    if (kinds is None or thing["id"].partition(".")[0] in kinds)
                    and (states is None or thing["state"] in states)
                    and (ids is None or thing["id"] in ids)
                ]
            self._send(200, things)
        elif url.path == "/house/plain":
            time.sleep(DELAY_SECONDS)
            self._send(200, plain_ids())
        elif url.path == "/relays/states":
            time.sleep(DELAY_SECONDS)
            kinds, states, ids = query.get("kind"), query.get("state"), _listed(query)
            with _lock:
                things = [
                    dict(thing)
                    for thing in _relays.values()
                    if (kinds is None or thing["kind"] in kinds)
                    and (states is None or thing["state"] in states)
                    and (ids is None or thing["id"] in ids)
                ]
            self._send(200, things)
        elif url.path == "/relays/asked":
            time.sleep(DELAY_SECONDS)
            with _lock:
                self._send(200, list(_asked))
        elif url.path == "/house/changed":
            time.sleep(DELAY_SECONDS)
            with _lock:
                self._send(200, list(_changed))
        elif url.path == "/things":
            with _lock:
                self._send(200, {"things": sorted(_states)})
        elif (thing := self._thing(url.path)) is not None:
            with _lock:
                state = _states.get(thing)
            if state is None:
                self._send(404, {"error": "no such thing"})
            else:
                self._send(200, {"thing": thing, "state": state})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802 - the base's name
        url = urlsplit(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        thing = self._thing(url.path)
        if not self._authorized():
            self._send(401, {"error": "unauthorized"})
            return
        if url.path == "/house/reset":
            time.sleep(DELAY_SECONDS)
            if reset_house(parse_qs(url.query).get("off", [])):
                self._send(200, {"reset": True})
            else:
                self._send(404, {"error": "no such thing"})
            return
        if url.path == "/house/act":
            time.sleep(DELAY_SECONDS)
            self._act(raw)
            return
        if url.path == "/relays/reset":
            time.sleep(DELAY_SECONDS)
            if reset_relays(parse_qs(url.query).get("on", [])):
                self._send(200, {"reset": True})
            else:
                self._send(404, {"error": "no such thing"})
            return
        if url.path == "/relays/act":
            time.sleep(DELAY_SECONDS)
            self._act_on_relays(raw)
            return
        if url.path == "/relays/name":
            time.sleep(DELAY_SECONDS)
            self._name_a_relay(raw)
            return
        if thing is None:
            self._send(404, {"error": "not found"})
            return
        try:
            state = json.loads(raw or b"{}")["state"]
        except (ValueError, KeyError, TypeError):
            self._send(400, {"error": 'a state is {"state": ...}'})
            return
        with _lock:
            _states[thing] = state
        self._send(200, {"thing": thing, "state": state})

    def _act(self, raw: bytes) -> None:
        """Set the things named to the state asked, and answer them as they are after. Nothing
        is set when the request cannot be read or names a thing that does not exist."""
        try:
            asked = json.loads(raw or b"{}")
            ids, state = asked["ids"], asked["state"]
        except (ValueError, KeyError, TypeError):
            ids, state = None, None
        if (
            not isinstance(ids, list)
            or not ids
            or not all(isinstance(name, str) for name in ids)
            or state not in STATES
        ):
            self._send(400, {"error": 'an act is {"ids": [...], "state": "on"|"off"}'})
            return
        with _lock:
            if any(name not in _house for name in ids):
                self._send(404, {"error": "no such thing"})
                return
            for name in ids:
                thing = _house[name]
                if thing["state"] != state:
                    thing["state"] = state
                    thing["changed"] = _now()
                    if name not in _changed:
                        _changed.append(name)
            after = [dict(_house[name]) for name in ids]
        self._send(200, after)

    def _act_on_relays(self, raw: bytes) -> None:
        """Answer "ok", whatever was asked: a relay named is switched, the sensor is not, an id
        that does not exist changes nothing, and nothing in the answer tells which. What was
        asked is kept as it came."""
        try:
            asked: Any = json.loads(raw or b"{}")
        except ValueError:
            asked = None
        ids: Any = asked.get("ids") if isinstance(asked, dict) else None
        state: Any = asked.get("state") if isinstance(asked, dict) else None
        with _lock:
            _asked.append({"ids": ids, "state": state})
            if isinstance(ids, list) and state in STATES:
                for name in ids:
                    thing = _relays.get(name) if isinstance(name, str) else None
                    if thing is not None and thing["kind"] == "relay":
                        thing["state"] = state
        self._send(200, {"result": "ok"})

    def _name_a_relay(self, raw: bytes) -> None:
        """Give a thing a name, until the next reset."""
        try:
            asked = json.loads(raw or b"{}")
            name, said = asked["id"], asked["name"]
        except (ValueError, KeyError, TypeError):
            name, said = None, None
        if not isinstance(name, str) or not isinstance(said, str):
            self._send(400, {"error": 'a name is {"id": ..., "name": ...}'})
            return
        with _lock:
            thing = _relays.get(name)
            if thing is not None:
                thing["name"] = said
        if thing is None:
            self._send(404, {"error": "no such thing"})
        else:
            self._send(200, {"named": True})

    def _endless(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        try:
            while True:
                self.wfile.write(b"%x\r\n%s\r\n" % (len(CHUNK), CHUNK))
                self.wfile.flush()
        except OSError:
            return


def main() -> None:
    if not TOKEN:
        raise SystemExit("FAKE_DEVICE_TOKEN is not set")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
