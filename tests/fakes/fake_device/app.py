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
* With ``FAKE_DEVICE_GARAGE=1`` the house also has a garage door, ``cover.garage_door`` (named
  "Garage door", device class ``garage``, in the room "Garage" on the ground floor), closed at
  every reset: ``off`` in ``/house`` (``on`` is open), ``closed`` or ``open`` as Home Assistant
  states it, opened by ``cover/open_cover`` and closed by ``cover/close_cover``. Without the
  variable the house is byte for byte the one above.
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
* The same things spoken as Home Assistant speaks (``/api/*``, token needed, each answer waits
  the same delay), over the very same state: an act through ``/api`` changes what ``/house`` and
  ``/relays`` show and the other way round. ``FAKE_DEVICE_HA_HOUSE`` (``house``, the default, or
  ``relays``) picks which things it shows. ``GET /api/`` answers ``{"message": "API running."}``;
  ``GET /api/states`` the list of ``{"entity_id", "state", "attributes", "last_changed"}`` (the
  attributes hold ``friendly_name`` when the thing has a name (the twelve plain
  switches always do, when the names are plain), ``device_class`` for the alarm
  contact); ``GET /api/states/<entity_id>`` one of them (404 when unknown). ``POST
  /api/services/<domain>/<service>`` with ``{"entity_id": "<id>" | ["<id>", ...]}`` and the
  service ``turn_on``, ``turn_off`` or ``toggle`` switches the switches named, whatever the
  domain of the URL, and answers the list of the states that changed (400 for what cannot be
  read, then nothing is switched); an entity that is no switch or does not exist is left alone.
  On the relays it answers 200 and ``[]`` whatever happens, keeps the call in ``/relays/asked``
  (the relays by their ``/relays`` ids, ``toggle`` as the state ``"toggle"``) (the
  house that lies) and still switches the relays named. ``POST /api/template`` answers (as
  text, like Home Assistant) only
  the one template of ``SYNC_TEMPLATE``, with the JSON it would render, ``{"floors": [{"id",
  "name"}], "areas": [{"id", "name", "floor"}], "things": [{"id", "name", "state", "class",
  "area", "at"}]}`` (every thing, so that a sync needs no ``/api/states``), and the short one
  of ``SWITCHES_TEMPLATE``, ``[{"id", "state"}]`` of the switches (what a connection Domo
  builds himself reads); any other template: 400. Entity ids: the house keeps its ``/house``
  ids (``switch.<name>``,
  ``sensor.r<4 digits>``, ``switch.zone_<n>_channel_<4 digits>``), all of them in Home
  Assistant's shape already; the relays are switches, as a real Home Assistant names them
  (``r01`` to ``r10`` become ``switch.r01`` to ``switch.r10``, ``relay.cellar_board_2_channel_11``
  and ``_12`` become ``switch.cellar_board_2_channel_11`` and ``_12``), and the alarm contact
  keeps ``binary_sensor.alarm_zone_12_contact``. The house has twelve areas, the twelve rooms of
  ``PLAIN_SWITCHES``, on two floors (two rooms of the garden are on none): with plain names
  ``living_room`` named ``"Living room"``, ``ground_floor`` named ``"Ground floor"``; without,
  ``area_<n>`` and ``floor_<n>`` with an empty name. Each plain switch stands in its own room,
  one sensor in four stands in a room, the other things in none. The relays have no area and no
  floor.
* Home Assistant's WebSocket (``GET /api/websocket``, the protocol of RFC 6455 written here with
  the standard library: the handshake, text frames, the client's masking, ping and close): it
  says ``auth_required``, takes ``{"type": "auth", "access_token": <FAKE_DEVICE_TOKEN>}``
  (``auth_ok``; any other token: ``auth_invalid``, then it closes), answers ``{"type": "ping"}``
  with a ``pong`` and ``subscribe_events`` with a ``result``; from then on every change of a
  state Home Assistant shows (an act through ``/api``, ``/house`` or ``/relays``, a reset, or one
  made up with ``POST /api/__events``) is told as Home Assistant tells it: ``{"id": <the
  subscription>, "type": "event", "event": {"event_type": "state_changed", "data":
  {"entity_id", "old_state", "new_state"}, ...}}``. ``POST /api/__events`` (token needed; it is
  not Home Assistant's) takes ``[{"entity_id", "state"}]``: a thing the house has takes that
  state, one it does not is told with no ``old_state`` (and kept nowhere). An event may also
  give a ``"name"``: the friendly name told in that event alone (kept nowhere: the next event of
  the thing says its own name again), the event told even when the state does not change. In the
  state and the name, ``$token`` (``ECHO_MARK``) stands for the house's own token: a house that
  echoes the token it was given, for the tests that prove it never goes further. ``POST
  /api/__things`` (token needed; not Home Assistant's either) adds things to what Home Assistant
  shows, ``[{"entity_id", "state", "name", "class", "area"}]`` (the last three optional: the
  friendly name, the device class, the area), until the next reset of the house: a motion
  sensor in a room, say. They are never in ``/house``, and no service switches them. With
  ``FAKE_DEVICE_CHATTER=<n>`` every subscription is also told ``n`` changes a second of power
  sensors that exist nowhere else (``sensor.power_<k>``): a house that never stops talking.
* ``GET /echo``: what it received in ``Authorization`` and ``Via`` (the header as it came and in
  base64), in the body and in an ``X-Echo-Authorization`` header: what a device that echoes its
  token would give back. No token needed.
* ``GET /redirect?to=<url>``: 302 to that URL.
* ``GET /slow?seconds=<n>``: answers after that many seconds.
* ``GET /endless``: a body that never ends (chunks until the other side goes away).

It never writes what it receives anywhere: no access log. Never part of an installation.
"""

import base64
import hashlib
import json
import os
import struct
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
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
# What stands for the house's token in an event a test makes up (``POST /api/__events``).
ECHO_MARK = "$token"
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
GARAGE = os.environ.get("FAKE_DEVICE_GARAGE", "0") == "1"
GARAGE_DOOR = "cover.garage_door"
# The garage's room, apart from the twelve of the switches.
GARAGE_ROOM = "garage"

# The things of the house, by id, in their order; and the ids that changed since the last reset.
_house: dict[str, dict[str, str]] = {}
_changed: list[str] = []
# Things a test added to what Home Assistant shows (``POST /api/__things``), by entity id: until
# the next reset of the house, never in ``/house``.
_added: dict[str, dict[str, str]] = {}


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
    if GARAGE:
        things.append((GARAGE_DOOR, "Garage door"))
    return things


def reset_house(off: Sequence[str] = ()) -> bool:
    return _told(lambda: _reset_house(off))


def _reset_house(off: Sequence[str] = ()) -> bool:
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
            if name == GARAGE_DOOR:
                # Closed at every reset, named whatever the names: a real garage door is.
                on = False
                thing |= {"name": said, "class": "garage"}
            thing |= {"state": "on" if on else "off", "changed": _AT_RESET}
            _house[name] = thing
        _changed.clear()
        _added.clear()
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
    return _told(lambda: _reset_relays(on))


def _reset_relays(on: Sequence[str] = ()) -> bool:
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
        _relays_changed.clear()
    return True


def _listed(query: Mapping[str, list[str]]) -> list[str] | None:
    """The ids a listing is narrowed to (``?ids=<a>,<b>``, several times too), or ``None``."""
    given = query.get("ids")
    if given is None:
        return None
    return [name for part in given for name in part.split(",") if name]


# What Home Assistant is told about, by ``FAKE_DEVICE_HA_HOUSE``: the house or the relays.
HA_HOUSE = os.environ.get("FAKE_DEVICE_HA_HOUSE", "house")
# How many changes of power sensors a second each subscription is told, besides the real ones.
CHATTER = int(os.environ.get("FAKE_DEVICE_CHATTER", "0") or 0)
HA_VERSION = "2026.12.0"
# The WebSocket's own constant (RFC 6455), and its opcodes.
_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_TEXT, _CLOSE, _PING, _PONG = 0x1, 0x8, 0x9, 0xA
# The one template the fake renders: the ``home`` tool's own, which reads the floors, the areas
# and every thing with where it stands. It renders ``{"floors": [{"id", "name"}], "areas": [{"id",
# "name", "floor"}], "things": [{"id", "name", "state", "class", "area", "at"}]}`` (``name`` and
# ``class`` empty when the thing has none, ``area`` null when it is in no room).
SYNC_TEMPLATE = """\
{%- set ns = namespace(floors=[], areas=[], placed=[], things=[]) -%}
{%- for floor in floors() -%}
{%- set ns.floors = ns.floors + [{"id": floor, "name": floor_name(floor)}] -%}
{%- for area in floor_areas(floor) -%}
{%- set ns.placed = ns.placed + [(area, floor)] -%}
{%- endfor -%}
{%- endfor -%}
{%- set floor_of = dict(ns.placed) -%}
{%- for area in areas() -%}
{%- set ns.areas = ns.areas + [{
  "id": area, "name": area_name(area), "floor": floor_of.get(area)}] -%}
{%- endfor -%}
{%- for one in states -%}
{%- set ns.things = ns.things + [{
  "id": one.entity_id, "name": one.attributes.get("friendly_name") or "", "state": one.state,
  "class": one.attributes.get("device_class") or "", "area": area_id(one.entity_id),
  "at": one.last_changed.isoformat()}] -%}
{%- endfor -%}
{{- {"floors": ns.floors, "areas": ns.areas, "things": ns.things} | tojson -}}
"""
# The other template the fake renders: the switches alone, with their states, as a tool Domo
# writes himself may read them (a POST that only asks). It renders ``[{"id", "state"}]``.
SWITCHES_TEMPLATE = """{%- set ns = namespace(switches=[]) -%}
{%- for one in states.switch -%}
{%- set ns.switches = ns.switches + [{"id": one.entity_id, "state": one.state}] -%}
{%- endfor -%}
{{- ns.switches | tojson -}}
"""
# The garden is on no floor; the other rooms are on the ground floor, then on the first.
_FIRST_FLOOR = ("bedroom", "small_bedroom", "bathroom")
_NO_FLOOR = ("terrace", "garden_path")
ALARM_CLASS = "door"
_relays_changed: dict[str, str] = {}


def _relay_entity(name: str) -> str:
    """A relay as Home Assistant names it, a switch (it has no ``relay`` domain): ``r01`` is
    ``switch.r01``, ``relay.cellar_board_2_channel_11`` is ``switch.cellar_board_2_channel_11``;
    the sensor keeps its id."""
    domain, dot, rest = name.partition(".")
    if not dot:
        return f"switch.{name}"
    return f"switch.{rest}" if domain == "relay" else name


def _area_of(room: int) -> str:
    return PLAIN_SWITCHES[room] if PLAIN_NAMES else f"area_{room}"


def _floor_of(room: int) -> int | None:
    """The floor of a room (0 ground, 1 first), ``None`` for the garden."""
    if PLAIN_SWITCHES[room] in _NO_FLOOR:
        return None
    return 1 if PLAIN_SWITCHES[room] in _FIRST_FLOOR else 0


def _floor_id(floor: int) -> str:
    return ("ground_floor", "first_floor")[floor] if PLAIN_NAMES else f"floor_{floor}"


def _said(identifier: str) -> str:
    return identifier.replace("_", " ").capitalize() if PLAIN_NAMES else ""


def _iso(moment: str) -> str:
    """``moment`` (``...Z``) as Python's ``isoformat`` writes it (``...+00:00``)."""
    return datetime.fromisoformat(moment).isoformat()


def _things_told(entities: Mapping[str, str]) -> list[dict[str, Any]]:
    """Every thing as the template tells it: its id, name, state, device class and area (``None``
    when it stands in none)."""
    told = []
    for one in ha_states():
        attributes = one["attributes"]
        told.append(
            {
                "id": one["entity_id"],
                "name": attributes.get("friendly_name") or "",
                "state": one["state"],
                "class": attributes.get("device_class") or "",
                "area": entities.get(one["entity_id"]),
                # As Home Assistant renders ``last_changed.isoformat()``.
                "at": _iso(one["last_changed"]),
            }
        )
    return told


def ha_places() -> dict[str, Any]:
    """What the sync template renders: the floors, the areas and where each thing stands. The
    relays have none."""
    if HA_HOUSE == "relays":
        return {"floors": [], "areas": [], "things": _things_told({})}
    floors = [{"id": _floor_id(n), "name": _said(_floor_id(n))} for n in (0, 1)]
    areas = []
    for room in range(len(PLAIN_SWITCHES)):
        floor = _floor_of(room)
        areas.append(
            {
                "id": _area_of(room),
                "name": _said(PLAIN_SWITCHES[room]),
                "floor": None if floor is None else _floor_id(floor),
            }
        )
    entities = {name: _area_of(room) for room, name in enumerate(plain_ids())}
    if GARAGE:
        garage = GARAGE_ROOM if PLAIN_NAMES else f"area_{len(PLAIN_SWITCHES)}"
        areas.append({"id": garage, "name": _said(GARAGE_ROOM), "floor": _floor_id(0)})
        entities[GARAGE_DOOR] = garage
    with _lock:
        sensors = [name for name in _house if name.startswith("sensor.")]
    for place, name in enumerate(sensors):
        if place % 4 == 0:
            entities[name] = _area_of(place // 4 % len(PLAIN_SWITCHES))
    with _lock:
        entities |= {name: thing["area"] for name, thing in _added.items() if thing.get("area")}
    return {"floors": floors, "areas": areas, "things": _things_told(entities)}


def _plain_names() -> dict[str, str]:
    """The name of each of the twelve plain switches, when the names are plain."""
    if not PLAIN_NAMES or HA_HOUSE == "relays":
        return {}
    return {name: _said(room) for name, room in zip(plain_ids(), PLAIN_SWITCHES, strict=True)}


def _ha_state(entity: str, thing: Mapping[str, str]) -> dict[str, Any]:
    """A thing as Home Assistant states it. Call with the lock held."""
    attributes: dict[str, str] = {}
    # Home Assistant names its rooms' switches even where /house leaves the id to say it.
    name = thing.get("name") or _plain_names().get(entity, "")
    if name:
        attributes["friendly_name"] = name
    if entity == ALARM_SENSOR:
        attributes["device_class"] = ALARM_CLASS
    if thing.get("class"):
        attributes["device_class"] = thing["class"]
    changed = thing.get("changed") or _relays_changed.get(thing["id"], _AT_RESET)
    state = thing["state"]
    if entity.startswith("cover."):
        state = "open" if state == "on" else "closed"
    return {
        "entity_id": entity,
        "state": state,
        "attributes": attributes,
        "last_changed": changed,
    }


def _ha_things() -> dict[str, tuple[dict[str, str], bool]]:
    """The things Home Assistant is told about: entity id to the thing and whether a service
    switches it. Call with the lock held."""
    if HA_HOUSE == "relays":
        return {
            _relay_entity(name): (thing, thing["kind"] == "relay")
            for name, thing in _relays.items()
        }
    house = {
        name: (thing, name.startswith(("switch.", "cover."))) for name, thing in _house.items()
    }
    return house | {name: (thing, False) for name, thing in _added.items()}


def ha_states() -> list[dict[str, Any]]:
    with _lock:
        return [_ha_state(entity, thing) for entity, (thing, _) in _ha_things().items()]


def ha_state(entity: str) -> dict[str, Any] | None:
    with _lock:
        found = _ha_things().get(entity)
        return None if found is None else _ha_state(entity, found[0])


def ha_serve(service: str, entities: Sequence[str]) -> list[dict[str, Any]]:
    """Switch what a service names and give the states that changed. Whatever is no switch or
    does not exist is left alone."""
    return _told(lambda: _ha_serve(service, entities))


def _ha_serve(service: str, entities: Sequence[str]) -> list[dict[str, Any]]:
    changed: list[dict[str, Any]] = []
    with _lock:
        things = _ha_things()
        for entity in entities:
            found = things.get(entity)
            if found is None or not found[1]:
                continue
            thing = found[0]
            cover = entity.startswith("cover.")
            if cover != (service in COVER_SERVICES):
                continue  # as Home Assistant: a service of another domain does nothing to it
            state = {"turn_on": "on", "turn_off": "off", **COVER_SERVICES}.get(service)
            state = state or ("off" if thing["state"] == "on" else "on")
            if thing["state"] == state:
                continue
            thing["state"] = state
            if HA_HOUSE == "relays":
                _relays_changed[thing["id"]] = _now()
            else:
                thing["changed"] = _now()
                if thing["id"] not in _changed:
                    _changed.append(thing["id"])
            changed.append(_ha_state(entity, thing))
    return changed


# What a cover's services make of it, in ``/house``'s words (``on`` is open).
COVER_SERVICES = {"open_cover": "on", "close_cover": "off"}


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# --- what the WebSocket's subscribers are told --------------------------------------------------


class _Socket:
    """One WebSocket connection: frames written whole, one writer at a time."""

    def __init__(self, handler: BaseHTTPRequestHandler) -> None:
        self._handler = handler
        self._write = threading.Lock()
        self.closed = threading.Event()

    def send(self, opcode: int, payload: bytes) -> bool:
        """A frame sent (never masked: the server's); ``False`` once the other side is gone."""
        size = len(payload)
        if size < 126:
            head = struct.pack("!BB", 0x80 | opcode, size)
        elif size < 65536:
            head = struct.pack("!BBH", 0x80 | opcode, 126, size)
        else:
            head = struct.pack("!BBQ", 0x80 | opcode, 127, size)
        with self._write:
            if self.closed.is_set():
                return False
            try:
                self._handler.wfile.write(head + payload)
                self._handler.wfile.flush()
            except OSError:
                self.closed.set()
                return False
        return True

    def send_json(self, message: object) -> bool:
        return self.send(_TEXT, json.dumps(message).encode("utf-8"))

    def receive(self) -> tuple[int, bytes] | None:
        """The next whole message (its opcode and its payload, unmasked), or ``None`` when the
        connection ended."""
        opcode, parts = None, []
        while True:
            head = self._handler.rfile.read(2)
            if len(head) < 2:
                return None
            fin, code = head[0] & 0x80, head[0] & 0x0F
            masked, size = head[1] & 0x80, head[1] & 0x7F
            if size == 126:
                size = struct.unpack("!H", self._handler.rfile.read(2))[0]
            elif size == 127:
                size = struct.unpack("!Q", self._handler.rfile.read(8))[0]
            mask = self._handler.rfile.read(4) if masked else b"\0\0\0\0"
            data = self._handler.rfile.read(size)
            if len(data) < size:
                return None
            data = bytes(byte ^ mask[place % 4] for place, byte in enumerate(data))
            if code >= 0x8:
                # A control frame may come between the parts of a message.
                return code, data
            if code != 0:
                opcode = code
            parts.append(data)
            if fin:
                return (opcode or _TEXT), b"".join(parts)


# The subscriptions: each connection, and the id it subscribed with.
_subscribers: list[tuple[_Socket, int]] = []
_subscribers_lock = threading.Lock()


def _states_shown() -> dict[str, dict[str, Any]]:
    """Every state Home Assistant shows, by entity. Call with the lock held."""
    return {entity: _ha_state(entity, thing) for entity, (thing, _) in _ha_things().items()}


def _event(
    subscription: int, entity: str, old: dict[str, Any] | None, new: dict[str, Any]
) -> dict[str, Any]:
    return {
        "id": subscription,
        "type": "event",
        "event": {
            "event_type": "state_changed",
            "data": {"entity_id": entity, "old_state": old, "new_state": new},
            "origin": "LOCAL",
            "time_fired": _now(),
        },
    }


def _tell(changes: Sequence[tuple[str, dict[str, Any] | None, dict[str, Any]]]) -> None:
    """Each change told to every subscription, in order."""
    with _subscribers_lock:
        listening = list(_subscribers)
    for socket, subscription in listening:
        for entity, old, new in changes:
            if not socket.send_json(_event(subscription, entity, old, new)):
                break


def _told[T](change: Callable[[], T]) -> T:
    """``change`` done, and what it changed of the states Home Assistant shows told to the
    subscriptions (nothing is compared while nobody listens)."""
    with _subscribers_lock:
        nobody = not _subscribers
    if nobody:
        return change()
    with _lock:
        before = _states_shown()
    done = change()
    with _lock:
        after = _states_shown()
        # Home Assistant stamps a change when it happens: what a reset changed back is told as
        # of now, never with the fixed moment of a reset (only while someone listens: the
        # listings of the tests stay byte for byte the same).
        moved = [
            name
            for name, state in after.items()
            if before.get(name, {}).get("state") != state["state"]
        ]
        if any(name in _house for name in moved):
            now = _now()
            for name in moved:
                if name in _house:
                    _house[name]["changed"] = now
            after = _states_shown()
    _tell(
        [
            (entity, before.get(entity), state)
            for entity, state in after.items()
            if entity not in before or before[entity]["state"] != state["state"]
        ]
    )
    return done


def _echoed(text: str) -> str:
    """``text`` with ``ECHO_MARK`` replaced by the house's token."""
    return text.replace(ECHO_MARK, TOKEN)


def _made_up(entity: str, state: str, name: str | None = None) -> None:
    """A change a test makes up: a thing the house has takes ``state``; one it does not is
    told with no state before, and kept nowhere. With ``name``, the event says that friendly
    name (kept nowhere) and is told even when the state does not change. ``ECHO_MARK`` in the
    state or the name is the house's token."""
    state = _echoed(state)
    named = None if name is None else {"friendly_name": _echoed(name)}
    with _lock:
        found = _ha_things().get(entity)
    if found is None:
        new = {
            "entity_id": entity,
            "state": state,
            "attributes": named or {},
            "last_changed": _now(),
        }
        _tell([(entity, None, new)])
        return

    def change() -> None:
        with _lock:
            thing = found[0]
            if thing["state"] == state:
                return
            thing["state"] = state
            if HA_HOUSE == "relays":
                _relays_changed[thing["id"]] = _now()
            else:
                thing["changed"] = _now()
                if thing["id"] in _house and thing["id"] not in _changed:
                    _changed.append(thing["id"])

    if named is None:
        _told(change)
        return
    with _lock:
        old = _ha_state(entity, found[0])
    change()
    with _lock:
        new = _ha_state(entity, found[0])
    new["attributes"] = {**new["attributes"], **named}
    _tell([(entity, old, new)])


def _chatter(socket: _Socket, subscription: int, many: int) -> None:
    """``many`` changes a second of power sensors, told to one subscription until it ends."""
    step = 1.0 / many
    due = time.monotonic()
    told = 0
    while not socket.closed.is_set():
        due += step
        wait = due - time.monotonic()
        if wait > 0 and socket.closed.wait(wait):
            return
        entity = f"sensor.power_{told % 10}"
        new = {
            "entity_id": entity,
            "state": str(100 + told % 37),
            "attributes": {"unit_of_measurement": "W"},
            "last_changed": _now(),
        }
        if not socket.send_json(_event(subscription, entity, None, new)):
            return
        told += 1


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
        elif url.path == "/api/websocket":
            # Its token is said in the WebSocket, as Home Assistant's is.
            self._websocket()
        elif not self._authorized():
            self._send(401, {"error": "unauthorized"})
        elif url.path == "/api/" or url.path.startswith("/api/states"):
            self._api_get(url.path)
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
        if url.path == "/api/__events":
            self._made_up(raw)
            return
        if url.path == "/api/__things":
            self._add(raw)
            return
        if url.path.startswith("/api/services/") or url.path == "/api/template":
            time.sleep(DELAY_SECONDS)
            if url.path == "/api/template":
                self._api_template(raw)
            else:
                self._api_service(url.path.removeprefix("/api/services/"), raw)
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
            _told(lambda: self._act(raw))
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
            _told(lambda: self._act_on_relays(raw))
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

    def _api_get(self, path: str) -> None:
        """Home Assistant's reads: that it runs, every state, one state."""
        time.sleep(DELAY_SECONDS)
        if path == "/api/":
            self._send(200, {"message": "API running."})
        elif path == "/api/states":
            self._send(200, ha_states())
        elif path.startswith("/api/states/") and (state := ha_state(path[12:])) is not None:
            self._send(200, state)
        else:
            self._send(404, {"message": "Entity not found."})

    def _api_service(self, called: str, raw: bytes) -> None:
        """Switch what a service names. On the relays the answer is always 200 and nothing
        changed, whatever was asked or happened."""
        lies = HA_HOUSE == "relays"
        _, _, service = called.partition("/")
        try:
            asked: Any = json.loads(raw or b"{}")
        except ValueError:
            asked = None
        entities: Any = asked.get("entity_id") if isinstance(asked, dict) else None
        if isinstance(entities, str):
            entities = [entities]
        readable = isinstance(entities, list) and all(isinstance(name, str) for name in entities)
        if lies:
            self._keep_asked(service, entities if readable else None)
        if service not in ("turn_on", "turn_off", "toggle", *COVER_SERVICES) or not readable:
            self._send(200 if lies else 400, [] if lies else {"message": "Bad service call."})
            return
        changed = ha_serve(service, entities)
        self._send(200, [] if lies else changed)

    def _keep_asked(self, service: str, entities: list[str] | None) -> None:
        """Keep a service call on the relays in ``/relays/asked``, as an act: one id list per
        call, the relays by their own ids (what a replay reads), the others as they came."""
        by_entity = {_relay_entity(name): name for name in RELAYS}
        ids = None if entities is None else [by_entity.get(name, name) for name in entities]
        state = {"turn_on": "on", "turn_off": "off"}.get(service, service)
        with _lock:
            _asked.append({"ids": ids, "state": state})

    def _api_template(self, raw: bytes) -> None:
        """Render one of the two templates the fake knows, as text, like Home Assistant."""
        try:
            asked: Any = json.loads(raw or b"{}")
        except ValueError:
            asked = None
        template = asked.get("template") if isinstance(asked, dict) else None
        if template == SYNC_TEMPLATE:
            rendered: Any = ha_places()
        elif template == SWITCHES_TEMPLATE:
            rendered = [
                {"id": one["entity_id"], "state": one["state"]}
                for one in ha_states()
                if one["entity_id"].startswith("switch.")
            ]
        else:
            self._send(400, {"message": "Only the templates of the fake are rendered."})
            return
        data = json.dumps(rendered).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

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

    def _add(self, raw: bytes) -> None:
        """Things a test adds to what Home Assistant shows (``[{"entity_id", "state", "name",
        "class", "area"}]``, the last three optional), until the next reset; an entity it
        already shows: 409, and nothing is added."""
        try:
            asked: Any = json.loads(raw or b"[]")
        except ValueError:
            asked = None
        fields = ("entity_id", "state", "name", "class", "area")
        if not isinstance(asked, list) or not all(
            isinstance(one, dict)
            and set(one) <= set(fields)
            and all(isinstance(one.get(key, ""), str) for key in fields)
            and one.get("entity_id")
            and "state" in one
            for one in asked
        ):
            self._send(400, {"error": 'things are [{"entity_id": ..., "state": ...}]'})
            return
        with _lock:
            shown = _ha_things()
            if any(one["entity_id"] in shown for one in asked):
                self._send(409, {"error": "already shown"})
                return
            for one in asked:
                entity = one["entity_id"]
                _added[entity] = {"id": entity, "changed": _AT_RESET, **one}
        self._send(200, {"added": len(asked)})

    def _made_up(self, raw: bytes) -> None:
        """Changes a test makes up (``[{"entity_id", "state"}]``, maybe a ``"name"``), told in
        order."""
        try:
            asked: Any = json.loads(raw or b"[]")
        except ValueError:
            asked = None
        if not isinstance(asked, list) or not all(
            isinstance(one, dict)
            and isinstance(one.get("entity_id"), str)
            and isinstance(one.get("state"), str)
            and isinstance(one.get("name", ""), str)
            for one in asked
        ):
            self._send(400, {"error": 'events are [{"entity_id": ..., "state": ...}]'})
            return
        for one in asked:
            _made_up(one["entity_id"], one["state"], one.get("name"))
        self._send(200, {"events": len(asked)})

    def _websocket(self) -> None:
        """Home Assistant's WebSocket (see the module docstring), until the other side goes."""
        self.close_connection = True
        key = self.headers.get("Sec-WebSocket-Key", "")
        if self.headers.get("Upgrade", "").lower() != "websocket" or not key:
            self._send(400, {"error": "a websocket only"})
            return
        accept = base64.b64encode(hashlib.sha1((key + _WS_GUID).encode()).digest()).decode()
        self.send_response(101)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        self.wfile.flush()
        socket = _Socket(self)
        try:
            self._spoken(socket)
        finally:
            socket.closed.set()
            with _subscribers_lock:
                _subscribers[:] = [one for one in _subscribers if one[0] is not socket]

    def _spoken(self, socket: _Socket) -> None:
        socket.send_json({"type": "auth_required", "ha_version": HA_VERSION})
        said = self._message(socket)
        if not (
            isinstance(said, dict)
            and said.get("type") == "auth"
            and bool(TOKEN)
            and said.get("access_token") == TOKEN
        ):
            socket.send_json({"type": "auth_invalid", "message": "Invalid access token"})
            socket.send(_CLOSE, struct.pack("!H", 1000))
            return
        socket.send_json({"type": "auth_ok", "ha_version": HA_VERSION})
        while True:
            said = self._message(socket)
            if said is None:
                return
            if not isinstance(said, dict):
                continue
            number, kind = said.get("id"), said.get("type")
            if kind == "ping":
                socket.send_json({"id": number, "type": "pong"})
            elif kind == "subscribe_events" and isinstance(number, int):
                # Listening before it says so, as Home Assistant does: a change made as soon as
                # the result is read is told (told first, a change could fall between the two).
                with _subscribers_lock:
                    _subscribers.append((socket, number))
                socket.send_json({"id": number, "type": "result", "success": True, "result": None})
                if CHATTER > 0:
                    threading.Thread(
                        target=_chatter, args=(socket, number, CHATTER), daemon=True
                    ).start()
            else:
                socket.send_json(
                    {
                        "id": number,
                        "type": "result",
                        "success": False,
                        "error": {"code": "unknown_command", "message": "Unknown command."},
                    }
                )

    def _message(self, socket: _Socket) -> Any:
        """The next text message, read as JSON (``{}`` when it is not); pings are answered on
        the way. ``None`` once the connection ends or is closed."""
        while True:
            try:
                received = socket.receive()
            except (OSError, struct.error):
                return None
            if received is None:
                return None
            opcode, data = received
            if opcode == _CLOSE:
                socket.send(_CLOSE, data[:2])
                return None
            if opcode == _PING:
                socket.send(_PONG, data)
                continue
            if opcode == _PONG:
                continue
            try:
                return json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                return {}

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
