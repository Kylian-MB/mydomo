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
  that takes its time.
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

# The things of the house, by id, in their order; and the ids that changed since the last reset.
_house: dict[str, dict[str, str]] = {}
_changed: list[str] = []


def _house_ids() -> list[str]:
    ids = [f"switch.{name}" for name in PLAIN_SWITCHES]
    ids += [f"switch.r{n:04d}" for n in range(HOUSE_SWITCHES - len(PLAIN_SWITCHES))]
    ids += [f"sensor.r{n:04d}" for n in range(HOUSE_THINGS - HOUSE_SWITCHES)]
    return ids


def reset_house(off: Sequence[str] = ()) -> bool:
    """The house as a pass finds it: every switch on, one sensor in ten on, nothing changed; the
    things of ``off`` start off. ``False``, and nothing is reset, when one of them does not
    exist."""
    ids = _house_ids()
    if any(name not in ids for name in off):
        return False
    with _lock:
        _house.clear()
        for place, name in enumerate(ids):
            on = (name.startswith("switch.") or place % 10 == 0) and name not in off
            _house[name] = {"id": name, "state": "on" if on else "off", "changed": _AT_RESET}
        _changed.clear()
    return True


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


reset_house()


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
            kinds = query.get("kind")
            with _lock:
                things = [
                    dict(thing)
                    for thing in _house.values()
                    if kinds is None or thing["id"].partition(".")[0] in kinds
                ]
            self._send(200, things)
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
