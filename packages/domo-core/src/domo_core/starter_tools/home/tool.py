"""The home tool: the house through Home Assistant (a starter tool of the project's).

It reads and acts through Home Assistant's REST API with ``domo.out``, as the account named
``home`` (the address is the house's own, the token is in the vault: the gatekeeper puts it in
the request, the program never sees it). ``look`` reads things' states, filtered where they are
read; ``act`` does one gesture on several things and takes each one's state from the house
(the states its answer says changed, the others read back), so the result says what was wanted
and what was got, and says when nothing was sent or the house did none of it (``error``: an
act that reached nothing never reads as done; what the house answered is said plainly) (with
no ids, on the things of the ``place`` it names wholly, never one whose name only holds the
words, that can take the gesture, or on those of the whole house
not already in the state asked, 50 at most: an act on a room is judged on that room's things,
``madetools.offered``); ``sync`` puts the floors, the rooms and every thing of the house in the
world (``domo.world``), and ``look`` by place reads the things the world holds in that place.

A sync ends by asking to hear the house (``domo.listen``): Home Assistant's websocket, opened
with the token the gatekeeper puts where ``$secret`` stands, every change of state kept as its
``id``, ``state``, ``at`` and ``name``. What is heard comes back to ``heard`` in batches, with no
model: the last state of each thing goes in the world, a sensor that senses someone puts someone
in its place (and takes them out when it turns off). When the listen may have missed changes
(reconnected), ``sync`` runs again (``catch_up``). Domo is woken only for the things he asked
to hear (``heard`` with ``ids`` and no events: none by default).

A request refused for its address or its account (the house not connected yet) is told with the
call that lifts it, its arguments written out (``needs``: ``address_open`` for this tool, or
``account_ask`` for the account ``home`` of the household, its token a Bearer in the
``authorization`` header): Domo cannot guess the account's name nor where its token goes, and
judges what he does of it."""

import json
import re
from datetime import datetime

import domo

ACCOUNT = "home"
# This tool's name, for the address it opens.
TOOL = "home"
# Where the account's token goes: the header Home Assistant reads (and the websocket's login).
PLACE = {"kind": "header", "name": "authorization", "template": "Bearer {value}"}
# The refusals of a request that a call of Domo's can lift: what to call, by the refusal.
LIFTED_BY = {
    "closed_address": "address_open",
    "not_on_host": "address_open",
    "host_not_opened": "address_open",
    "account_not_yours": "account_ask",
    "account_removed": "account_ask",
}
# An address open as what it is not: opened again as a port of the machine that hosts Domo, or not.
ON_HOST = {"not_on_host": False, "host_not_opened": True}
# The calls that lift what the launch was refused (``needs``), filled as it goes.
NEEDED = {}
# How the first sync tells the calls that name the house's places and kinds in the household's
# language (Home Assistant's names may be in another).
_OWN_NAME = "<its name in the household's language>"
FIRST_NAMES = [
    {"place_name": "<a place above>", "names": [_OWN_NAME]},
    {"kind": "<a kind above>", "kind_names": [_OWN_NAME]},
    # What can harm that the house gives as a plain switch: no kind says it (review W7).
    {
        "thing": "<one that can harm, world_look: an oven, a heater on a switch>",
        "danger": "harms",
        "why": "<a few words>",
    },
]
# How the place Domo judges meant is written in a call the result offers him.
MEANT = "<the place it means, above>"
# An http or https address: its scheme, host (an IPv6 literal in brackets) and port.
_ADDRESS = re.compile(r"^(https?)://(?:[^@/?#]*@)?(\[[^\]/]*\]|[^/:?#]+)(?::(\d+))?", re.IGNORECASE)
# Most things one look gives back: the rest is counted, never listed.
MOST_THINGS = 60
# The most things one act acts on (its ``ids`` take as many): a room or the whole house beyond it
# is told how many more.
ACT_MOST = 50
# What an act that sent nothing to the house says, and what a thing nothing was sent for says:
# an act that reached nothing never reads as done.
NOTHING_SENT = "nothing was sent to the house"
NOT_A_THING = "no thing of the house has this id (its domain, a dot, its name): nothing was sent"
# The house answered it has no such thing (an off-line thing still has a state): told as it is.
NOT_IN_THE_HOUSE = (
    "the house has no thing with this id (world_look gives them): it did nothing for it"
)
# What an act whose requests were sent says when the house did none of it: it knew none of the
# things, or refused every request.
NOTHING_DONE = "the house did none of it"
# What the house's answer means, said plainly, by its status (any other is told as it is).
DID_NOTHING = {
    401: "the house refused the token: it did nothing",
    403: "the house refused the token: it did nothing",
    404: "the house does not know it: it did nothing",
}
FAILED = "the house failed while answering: it may or may not have done it"
# Up to this many ids are read one by one; more are read from the whole listing.
ONE_BY_ONE = 5
SERVICES = {"on": "turn_on", "off": "turn_off"}
# The keys of a service's data Home Assistant reads as the things it acts on.
TARGET_KEYS = ("entity_id", "device_id", "area_id", "floor_id", "label_id")
# What can be done to a thing, by its domain; any other domain has nothing to do to it.
CAN = {
    "light": ["turn_on", "turn_off", "toggle"],
    "switch": ["turn_on", "turn_off", "toggle"],
    "fan": ["turn_on", "turn_off", "toggle"],
    "input_boolean": ["turn_on", "turn_off", "toggle"],
    "cover": ["open_cover", "close_cover"],
    "lock": ["lock", "unlock"],
    "climate": ["set_temperature"],
}
# The most items the world takes in one put (its own bound): a big house is sent in pieces.
CHUNK = 300
# What the items of one put may weigh at most, as JSON, in bytes: under the 65 536 bytes of
# a request of the sandbox, with room for the rest of the line.
CHUNK_BYTES = 60000
# What the wake that follows the first sync may weigh at most, in bytes (under the launch's
# own bound at the start): a big house is told by the first names and kinds.
WAKE_BYTES = 3500
# A floor and a room may share an identifier in Home Assistant: the world's identifiers of its
# places say which they are.
FLOOR = "floor:"
AREA = "area:"
JSON = {"content-type": "application/json"}
# Where the address is kept, in the tools' base, once it was given.
KEEP = "CREATE TABLE IF NOT EXISTS home_base (name text PRIMARY KEY, value text)"
KEEP_ONE = (
    "INSERT INTO home_base (name, value) VALUES ('base', $1) "
    "ON CONFLICT (name) DO UPDATE SET value = $1"
)
KEPT = "SELECT value FROM home_base WHERE name = 'base'"
# What Domo asked to hear (a JSON list of ids), in the same table.
KEEP_HEAR = (
    "INSERT INTO home_base (name, value) VALUES ('hear', $1) "
    "ON CONFLICT (name) DO UPDATE SET value = $1"
)
KEPT_HEAR = "SELECT value FROM home_base WHERE name = 'hear'"
# What a listen to Home Assistant plays when it opens: its own websocket dance, the token where
# the mark stands (put in by the gatekeeper, never seen here), then every change of state. It is
# open once Home Assistant says it listens: a subscription it refuses closes the listen.
OPENING = [
    {"expect": {"type": "auth_required"}},
    {"send": {"type": "auth", "access_token": "$secret"}},
    {"expect": {"type": "auth_ok"}},
    {"send": {"id": 1, "type": "subscribe_events", "event_type": "state_changed"}},
    {"expect": {"id": 1, "type": "result", "success": True}},
]
HEARD_KEEP = {
    "id": "event.data.entity_id",
    "state": "event.data.new_state.state",
    "at": "event.data.new_state.last_changed",
    "name": "event.data.new_state.attributes.friendly_name",
}
# The kinds of things that sense someone in their place, how sure that makes the house, and
# where they live in Home Assistant.
SENSING = ("motion", "occupancy", "presence")
SOMEONE_SURE = 0.6
SENSORS = "binary_sensor."

# What the house says of its floors, rooms and things, in Home Assistant's template language,
# so that a sync is one request (the whole of ``/api/states``, with every attribute, may weigh
# more than a request out may bring back). It renders ``{"floors": [{"id", "name"}], "areas":
# [{"id", "name", "floor"}], "things": [{"id", "name", "state", "class", "area"}]}``: ``name``
# is the friendly name and ``class`` the device class (empty when there is none), ``area`` the
# room of the thing (null when it has none). The fake device renders exactly this text.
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
# The same, for a Home Assistant older than its floors (``floors()`` unknown: the template above
# is refused, 400): the rooms on no floor, never the whole sync lost.
NO_FLOORS_TEMPLATE = """{%- set ns = namespace(areas=[], things=[]) -%}
{%- for area in areas() -%}
{%- set ns.areas = ns.areas + [{"id": area, "name": area_name(area), "floor": none}] -%}
{%- endfor -%}
{%- for one in states -%}
{%- set ns.things = ns.things + [{
  "id": one.entity_id, "name": one.attributes.get("friendly_name") or "", "state": one.state,
  "class": one.attributes.get("device_class") or "", "area": area_id(one.entity_id),
  "at": one.last_changed.isoformat()}] -%}
{%- endfor -%}
{{- {"floors": [], "areas": ns.areas, "things": ns.things} | tojson -}}
"""
# What a sync says when the house's answer is not the whole house: nothing is changed.
NOT_THE_HOUSE = "not the whole house"
# The most characters the world takes in a text (an id, a name): a longer name is cut, a thing
# or a place whose id is longer is left out (its id is what it is), and the sync says how many.
MOST_TEXT = 300


def quote(text):
    """``text`` as a part of an address: what is not a plain character is percent-encoded."""
    kept = re.compile(r"[A-Za-z0-9_.~-]")
    return "".join(
        c if kept.fullmatch(c) else "".join(f"%{b:02X}" for b in c.encode("utf-8")) for c in text
    )


def _base(given):
    """The address of Home Assistant: the one given (and kept for the next calls), else the
    one kept; ``None`` when there is none."""
    said = str(given.get("base") or "").strip().rstrip("/")
    try:
        if said:
            domo.write(KEEP)
            domo.write(KEEP_ONE, [said])
            return said
        found = domo.read(KEPT)
    except domo.Refused:
        # The tools' base is not there: the address given is used, and not kept.
        return said or None
    if isinstance(found, list) and found and isinstance(found[0], dict):
        return str(found[0].get("value") or "") or None
    return None


def address_of(url):
    """The host and port of ``url`` (http or https), as an address is opened; ``None`` when it
    is not one."""
    found = _ADDRESS.match(url.strip())
    if found is None:
        return None
    scheme, host, port = found.groups()
    default = 443 if scheme.lower() == "https" else 80
    return host.strip("[]").lower(), int(port) if port else default


def _needs(reason, url):
    """Note the call that lifts the refusal ``reason`` of a request to ``url``, with its
    arguments written out: Domo reads it in what the launch gives (``needs``)."""
    call = LIFTED_BY.get(reason)
    address = address_of(url)
    if call is None or address is None:
        return
    host, port = address
    if call == "address_open":
        NEEDED[call] = {"host": host, "port": port, "tool": TOOL}
        if reason in ON_HOST:
            NEEDED[call]["on_host"] = ON_HOST[reason]
    else:
        hosts = [{"host": host, "port": port}]
        NEEDED[call] = {"name": ACCOUNT, "for": "house", "hosts": hosts, "place": PLACE}


class Broken(Exception):
    """Home Assistant did not answer as it should: its one argument says what, as data, for Domo
    to tell."""


def _send(method, url, headers, body):
    """One request as the account ``home``: its answer, or ``None`` (a trial sends nothing);
    ``Broken`` when the request was refused, whatever the reason."""
    try:
        return domo.out(method, url, headers, body, ACCOUNT)
    except domo.Refused as refused:
        _needs(refused.reason, url)
        raise Broken({"error": "refused", "reason": refused.reason}) from None


# What a 404 gives where it may (a trial's answer is ``None``: nothing is known of the house).
GONE = object()


def _checked(answer, missing_is_none=False):
    """The data of a good answer; ``None`` for a trial's, ``GONE`` for a 404 when it may be;
    ``Broken`` for any other answer (a wrong token, a wrong address: not "nothing there")."""
    if answer is None:
        return None
    status = answer.get("status") if isinstance(answer, dict) else None
    if status == 404 and missing_is_none:
        return GONE
    if status != 200:
        told = {"error": "home_assistant_answered", "status": status}
        if status in DID_NOTHING:
            told["said"] = DID_NOTHING[status]
        elif isinstance(status, int) and status >= 500:
            told["said"] = FAILED
        raise Broken(told)
    try:
        return json.loads(answer.get("body") or "null")
    except ValueError:
        raise Broken(
            {"error": "home_assistant_answered", "status": status, "said": "not json"}
        ) from None


def _get(base, path, missing_is_none=False):
    return _checked(_send("GET", base + path, None, None), missing_is_none)


def _thing(one):
    attributes = one.get("attributes") or {}
    entity = str(one.get("entity_id") or "")
    return {
        "id": entity,
        "name": str(attributes.get("friendly_name") or ""),
        "kind": entity.partition(".")[0],
        "state": str(one.get("state") or ""),
        "place": None,
        "device_class": str(attributes.get("device_class") or ""),
    }


def _read_some(base, ids):
    """The things of ``ids`` (a missing one is left out), read one by one or from the listing,
    and the ids the house says it has no thing of."""
    if len(ids) <= ONE_BY_ONE:
        found = [_get(base, "/api/states/" + quote(name), True) for name in ids]
        things = [_thing(one) for one in found if isinstance(one, dict)]
        return things, [n for n, one in zip(ids, found, strict=True) if one is GONE]
    listed = _get(base, "/api/states")
    wanted = set(ids)
    if not isinstance(listed, list):
        return [], []
    things = [_thing(one) for one in listed if one.get("entity_id") in wanted]
    held = {one["id"] for one in things}
    return things, [name for name in ids if name not in held]


def _world(request):
    """The world's answer to ``request``; ``Broken`` when it refuses (what it says is told)."""
    try:
        return domo.world(request)
    except domo.Refused as refused:
        raise Broken(
            {"error": "world_refused", "reason": refused.reason, "detail": refused.detail}
        ) from None


def _held_in(place, by="place"):
    """The things the world holds in ``place`` (by id, as the world tells them: name, place,
    kind), those of this tool alone, the places it tells instead when it holds none there (the
    world widens its answer then: that is no thing of this place), each as the world tells it
    (a name, or a name, an id and a thing it holds when two share the name), and whether those
    are the places the words fit (``fit``) rather than every place. ``by`` is ``room`` for an
    act: the place of that whole name (or id) only, else the places told to pick from."""
    answer = _world({"do": "look", by: place, "most": CHUNK})
    if not isinstance(answer, dict):
        return {}, [], False
    if answer.get("widened"):
        rooms = [one if isinstance(one, dict) else str(one) for one in answer.get("places") or []]
        return {}, rooms, bool(answer.get("fit"))
    held = {
        str(one["id"]): one
        for one in answer.get("things") or []
        if isinstance(one, dict) and "id" in one
    }
    return held, [], False


def _unknown_place(place, rooms, fit=False, act=None):
    """What a look in a place the world does not hold gives: the places it holds, and the call
    that gives the one meant the name ``place`` (Domo judges which, and names it once: the next
    look finds it). When the words fit several places (``fit``), those are told as
    ``places_fit`` instead of ``place_unknown``: Domo names the one he means (by its id when two
    share a name). Nothing more before the first sync: there is nothing to name."""
    told = {"things": [], "more": 0, "places_fit" if fit else "place_unknown": True}
    if rooms:
        told["places"] = rooms
        if act is not None:
            # An act: the same gesture on the place he judges meant comes first (« salon » for
            # « Living room »: he acts on the one that fits); naming it is for the next time.
            gesture = {key: act[key] for key in ("kind", "state", "service", "data") if key in act}
            NEEDED["t_" + TOOL] = {"do": "act", "place": MEANT, **gesture}
        named = {"place_name": MEANT, "names": [place]}
        NEEDED["world_set"] = named
    return told


def look(given, base):
    ids = list(given.get("ids") or [])
    held = None
    if given.get("place"):
        held, rooms, fit = _held_in(given["place"])
        if not held:
            # The world does not know this place (or nothing of the house is in it yet).
            return _unknown_place(str(given["place"]), rooms, fit)
        ids = [name for name in ids if name in held] if ids else list(held)
    missing = []
    if ids:
        things, missing = _read_some(base, ids)
    else:
        listed = _get(base, "/api/states")
        things = [_thing(one) for one in listed] if isinstance(listed, list) else []
    kind, state = given.get("kind"), given.get("state")
    # The filters are applied where the things are read: only the kept ones go further.
    if kind:
        things = [t for t in things if kind in (t["kind"], t["device_class"])]
    if state:
        things = [t for t in things if t["state"] == state]
    if held is not None:
        for thing in things:
            thing["place"] = (held.get(thing["id"]) or {}).get("place")
    told = [{k: v for k, v in t.items() if k != "device_class"} for t in things[:MOST_THINGS]]
    told = {"things": told, "more": max(0, len(things) - MOST_THINGS)}
    if missing:
        told["missing"] = missing
    return told


def _in_place(given, service):
    """The ids of the things of the room ``given`` names that can take ``service`` (of the kind
    it names, when it names one); else what to answer, nothing sent: the room unknown, or
    nothing of that kind there with what can be acted on there. The launch is judged on the
    things of that room (an act on a room is about them: ``offered._things``)."""
    place = str(given["place"])
    held, rooms, fit = _held_in(place, by="room")
    if not held:
        return None, {**_unknown_place(place, rooms, fit, given), "error": NOTHING_SENT}
    can = [one for name, one in held.items() if service in CAN.get(name.partition(".")[0], [])]
    kind = given.get("kind")
    ids = [
        str(one["id"])
        for one in can
        if not kind or kind in (one.get("kind"), str(one["id"]).partition(".")[0])
    ]
    if ids:
        # More than one act takes: those left are counted, never dropped without a word.
        return ids, None
    here = [{"id": str(one["id"]), "name": one.get("name"), "kind": one.get("kind")} for one in can]
    return None, {"things": [], "error": "nothing there can take this gesture", "here": here}


def _held_taking(service):
    """The ids of the things the world holds of this tool that can take ``service``: an act on
    the whole house is on those alone, the ones its launch was decided on; one the house added
    since the last sync waits for the next."""
    answer = _world({"do": "look", "can": service, "most": CHUNK})
    if not isinstance(answer, dict) or answer.get("widened"):
        return set()
    return {
        str(one["id"])
        for one in answer.get("things") or []
        if isinstance(one, dict) and "id" in one
    }


def _in_the_house(given, base, service, state):
    """« Éteins tout »: the ids of every thing of the house the world holds that can take
    ``service`` (of the kind given, when one is), not already in ``state``, read from the house
    at once, ``ACT_MOST`` at most; and what to tell besides (how many were already so, how many
    more, how many the world does not hold yet)."""
    held = _held_taking(service)
    listed = _get(base, "/api/states")
    kind = given.get("kind")
    ids, already, not_held = [], 0, 0
    for one in listed if isinstance(listed, list) else []:
        thing = _thing(one)
        if service not in CAN.get(thing["kind"], []):
            continue
        if thing["id"] not in held:
            not_held += 1
            continue
        if kind and kind not in (thing["kind"], thing["device_class"]):
            continue
        if state in SERVICES and thing["state"] == state:
            already += 1
            continue
        ids.append(thing["id"])
    told = {"already": already} if already or not ids else {}
    if not_held:
        # Never left out without a word: a sync puts them in the world.
        told["not_synced"] = not_held
    if len(ids) > ACT_MOST:
        told["more"] = len(ids) - ACT_MOST
    return ids[:ACT_MOST], told


def act(given, base):
    ids = list(dict.fromkeys(given.get("ids") or []))
    state = given.get("state")
    service = given.get("service") or SERVICES.get(state)
    told = {}
    if not ids and service:
        if given.get("place"):
            # « Allume le salon »: the things of the room that can take the gesture.
            ids, answer = _in_place(given, service)
            if ids and len(ids) > ACT_MOST:
                ids, told = ids[:ACT_MOST], {"more": len(ids) - ACT_MOST}
        else:
            # « Éteins tout »: those of the whole house.
            ids, answer = _in_the_house(given, base, service, state)
            told, answer = answer, None
        if answer is not None:
            return answer
        if not ids:
            return {"things": [], **told}
    if not ids or not service:
        return {
            "things": [],
            "error": "say which things (ids) and a state (on or off) or a service",
        }
    # What Home Assistant reads as more targets is never taken from data: the things an act is
    # on are those it names, the ones its launch was decided on (review N5).
    data = {
        key: value for key, value in (given.get("data") or {}).items() if key not in TARGET_KEYS
    }
    by_domain = {}
    for name in ids:
        # An id without a domain is no thing of Home Assistant's: nothing is sent for it.
        if "." in name:
            by_domain.setdefault(name.partition(".")[0], []).append(name)
    by_domain_ids = [name for names in by_domain.values() for name in names]
    errors = []
    # What the house says it changed: its own states of them, after the service (Home Assistant
    # answers a service with the states that changed while it ran).
    read = {}
    for domain, names in by_domain.items():
        body = json.dumps({**data, "entity_id": names})
        path = "/api/services/" + quote(domain) + "/" + quote(service)
        try:
            changed = _checked(_send("POST", base + path, JSON, body))
        except Broken as broken:
            errors.append({"domain": domain, **broken.args[0]})
            continue
        for one in changed if isinstance(changed, list) else []:
            if isinstance(one, dict) and one.get("entity_id") in names:
                read[one["entity_id"]] = _thing(one)
    # What was asked is never taken for done: a thing the house did not say it changed (already
    # so, or a house that answers nothing) is read back, once (one by one for a few, from the
    # whole listing for more: one request).
    failed = None
    absent = []
    unsaid = [n for n in ids if "." in n and n not in read]
    if unsaid:
        try:
            got, absent = _read_some(base, unsaid)
            read.update({one["id"]: one for one in got})
        except Broken as broken:
            failed = broken.args[0]
    things = []
    for name in ids:
        thing = {"id": name, "name": "", "wanted": state or service, "got": "unknown"}
        if "." not in name:
            thing["error"] = NOT_A_THING
        elif name in read:
            thing["name"], thing["got"] = read[name]["name"], read[name]["state"]
        elif failed is not None:
            thing["error"] = failed
        elif name in absent:
            thing["error"] = NOT_IN_THE_HOUSE
        things.append(thing)
    told = {"things": things, **told}
    if errors:
        told["errors"] = errors
    # An act that reached nothing never reads as done: no id of a thing (nothing sent), or the
    # house knew none of them, or refused every request (sent, and none of it done).
    refused_all = len(errors) == len(by_domain) and all(
        one.get("status") in DID_NOTHING for one in errors
    )
    if not by_domain:
        told["error"] = NOTHING_SENT
    elif set(absent) >= set(by_domain_ids) or refused_all:
        told["error"] = NOTHING_DONE
    return told


def _chunks(items):
    """``items`` in pieces of ``CHUNK`` at most that also weigh ``CHUNK_BYTES`` at most once
    sent (the sandbox refuses a request over its bound, whatever the items hold)."""
    pieces, piece, weight = [], [], 0
    for item in items:
        size = len(json.dumps(item).encode("utf-8")) + 2
        if piece and (len(piece) >= CHUNK or weight + size > CHUNK_BYTES):
            pieces.append(piece)
            piece, weight = [], 0
        piece.append(item)
        weight += size
    if piece:
        pieces.append(piece)
    return pieces


def _places_of(house):
    """The floors, then the rooms (each on its floor, by the world's identifiers of them)."""
    places = []
    for floor in house.get("floors") or []:
        places.append(
            {"id": FLOOR + str(floor["id"]), "name": str(floor.get("name") or floor["id"]),
             "parent": None}
        )  # fmt: skip
    for area in house.get("areas") or []:
        on = area.get("floor")
        places.append(
            {"id": AREA + str(area["id"]), "name": str(area.get("name") or area["id"]),
             "parent": FLOOR + str(on) if on else None}
        )  # fmt: skip
    return places


# The classes of a cover that open the house.
OPENINGS = ("garage", "gate", "door")


def _things_of(house):
    """Every thing the house lists, named or not: its kind (its device class when it has one, a
    door or a window, else its domain, a light or a switch), its room when it has one, its state
    and what can be done to it."""
    rooms = {AREA + str(area["id"]) for area in house.get("areas") or []}
    things = []
    for one in house.get("things") or []:
        entity = str(one.get("id") or "")
        if not entity:
            continue
        domain = entity.partition(".")[0]
        label = str(one.get("name") or "") or None
        room = AREA + str(one["area"]) if one.get("area") else None
        kind = str(one.get("class") or "") or domain
        if domain == "cover" and kind in OPENINGS:
            # What opens the house is told apart from a shutter: the garage, a gate, a door.
            kind = "garage_door"
        things.append(
            {
                "id": entity,
                "name": label,
                "kind": kind,
                "place": room if room in rooms else None,
                "state": {"state": str(one.get("state") or "")},
                "can": CAN.get(domain, []),
                "source_name": label,
                # Its state's moment by the house's own clock (``last_changed``).
                "at": _at(one.get("at")),
            }
        )
    return things


def _first_words(places, things):
    """What the first sync tells Domo, so that he names the rooms and kinds in the household's
    language: their names, cut to what a wake may weigh, and the call that names them written
    out (``needs``: what a tool says is data, never an instruction; the call is his to make)."""
    names = [place["name"] for place in places]
    kinds = sorted({thing["kind"] for thing in things})
    told = {"first_sync": "home", "places": names, "kinds": kinds}
    told["needs"] = {"world_set": FIRST_NAMES}
    while len(json.dumps(told, ensure_ascii=False).encode("utf-8")) > WAKE_BYTES:
        longer = max(("places", "kinds"), key=lambda key: len(told[key]))
        if not told[longer]:
            break
        told[longer] = told[longer][: len(told[longer]) // 2]
        # What could not be held is counted (``places_more``, ``kinds_more``), never dropped
        # without a word: the rest is in the world.
        told[longer + "_more"] = len(names if longer == "places" else kinds) - len(told[longer])
    return told


def ws_url_of(base):
    """The address of Home Assistant's websocket at ``base``: ``wss`` for ``https``, ``ws``
    for ``http``."""
    scheme, _, rest = base.partition("://")
    return ("wss" if scheme.lower() == "https" else "ws") + "://" + rest + "/api/websocket"


def _listened(base, told):
    """The house heard from now on (asked again at each sync: the same listen costs nothing);
    a refusal is said in what the sync tells."""
    try:
        domo.listen(
            ws_url_of(base),
            OPENING,
            HEARD_KEEP,
            when={"type": "event"},
            then="heard",
            account=ACCOUNT,
            catch_up="sync",
        )
    except domo.Refused as refused:
        told["listen_refused"] = refused.reason


def _read_house(base):
    """What the house says of its floors, rooms and things (``_whole``): one template, or,
    refused (a Home Assistant with no floors), the one without them. Empty for a trial's."""

    def asked(template):
        body = json.dumps({"template": template})
        answer = _send("POST", base + "/api/template", JSON, body)
        return {} if answer is None else _whole(_checked(answer))

    try:
        return asked(SYNC_TEMPLATE)
    except Broken as broken:
        if broken.args[0].get("status") != 400:
            raise
    return asked(NO_FLOORS_TEMPLATE)


def _whole(house):
    """``house`` when it is the whole house (its floors, rooms and things, each with its id);
    ``Broken`` otherwise: a malformed or partial answer must change nothing in the world (what
    it does not list would be gone)."""
    lists = (
        [house.get(key) for key in ("floors", "areas", "things")]
        if isinstance(house, dict)
        else [None]
    )
    whole = all(
        isinstance(listed, list)
        and all(isinstance(one, dict) and one.get("id") not in (None, "") for one in listed)
        for listed in lists
    )
    # A Home Assistant always lists some things (its home zone, the sun): an answer with none is
    # no house's, and must not make the world forget every thing.
    if not whole or not house["things"]:
        raise Broken({"error": "home_assistant_answered", "status": 200, "said": NOT_THE_HOUSE})
    return house


def _fitted(items, texts):
    """``items`` as the world takes them: each text of ``texts`` cut to ``MOST_TEXT``, an item
    whose id is longer left out; and how many were cut, and left out."""
    kept, cut, left_out = [], 0, 0
    for item in items:
        if len(item["id"]) > MOST_TEXT:
            left_out += 1
            continue
        long = [
            key for key in texts if isinstance(item.get(key), str) and len(item[key]) > MOST_TEXT
        ]
        if long:
            cut += 1
            item = {**item, **{key: item[key][:MOST_TEXT] for key in long}}
        kept.append(item)
    return kept, cut, left_out


def sync(base):
    """Puts the house in the world: floors, rooms, then every thing; what the house no longer
    lists is gone. The house is read first, once (one template), so that a house that does not
    answer never makes the world forget its things. The first sync wakes Domo as soon as it
    begins: a sync that fails half way must not lose it (the next one finds things already)."""
    first = not (_world({"do": "look", "most": 1}) or {}).get("things")
    house = _read_house(base)
    places, cut, left_out = _fitted(_places_of(house), ("name",))
    held = {one["id"] for one in places}
    things, more_cut, more_out = _fitted(_things_of(house), ("name", "source_name", "kind"))
    for thing in things:
        if thing["place"] not in held:
            # Its room was left out: of no known room.
            thing["place"] = None
    for place in places:
        if place["parent"] not in held:
            place["parent"] = None
    _world({"do": "sync_begin"})
    told = {"places": len(places), "things": len(things), "gone": 0}
    if cut + more_cut:
        told["names_cut"] = cut + more_cut
    if left_out + more_out:
        told["left_out"] = left_out + more_out
    if first and (places or things):
        try:
            domo.wake(_first_words(places, things))
        except domo.Refused as refused:
            told["wake_refused"] = refused.reason
    for chunk in _chunks(places):
        _world({"do": "put", "places": chunk})
    for chunk in _chunks(things):
        _world({"do": "put", "things": chunk})
    ended = _world({"do": "sync_end"})
    told["gone"] = int(ended.get("gone", 0)) if isinstance(ended, dict) else 0
    _listened(base, told)
    return told


def _at(value):
    """The moment of a change, as the world takes it; ``None`` (the world's now) when it cannot
    be read."""
    if not isinstance(value, str):
        return None
    try:
        at = datetime.fromisoformat(value)
    except ValueError:
        return None
    return at.isoformat() if at.tzinfo is not None else None


def _to_hear():
    """The ids Domo asked to hear (none by default)."""
    try:
        found = domo.read(KEPT_HEAR)
    except domo.Refused:
        return []
    if not (isinstance(found, list) and found and isinstance(found[0], dict)):
        return []
    try:
        ids = json.loads(found[0].get("value") or "[]")
    except ValueError:
        return []
    return [str(one) for one in ids] if isinstance(ids, list) else []


def _sensing(ids):
    """Which of ``ids`` are things of the world that sense someone."""
    found = set()
    for kind in SENSING:
        answer = _world({"do": "look", "kind": kind, "most": CHUNK})
        if not isinstance(answer, dict) or answer.get("widened"):
            continue
        for one in answer.get("things") or []:
            if isinstance(one, dict) and one.get("kind") == kind and one.get("id") in ids:
                found.add(one["id"])
    return found


def heard(given):
    """What the house said (``events``): the last state of each thing in the world, someone in
    the place of a sensor that senses them (gone when it turns off), and Domo woken with what he
    asked to hear. ``ids`` with no events: what he asks to hear from now on."""
    events = given.get("events")
    if events is None and "ids" in given:
        ids = [str(one) for one in given.get("ids") or []]
        domo.write(KEEP)
        domo.write(KEEP_HEAR, [json.dumps(ids)])
        return {"hearing": ids}
    last = {}
    for one in events or []:
        if not isinstance(one, dict):
            continue
        name, state = one.get("id"), one.get("state")
        if not isinstance(name, str) or not name or not isinstance(state, str):
            continue
        last[name] = one
    states = [
        {"id": name, "state": {"state": one["state"]}, "at": _at(one.get("at"))}
        for name, one in last.items()
    ]
    for chunk in _chunks(states):
        _world({"do": "put", "states": chunk})
    switched = [name for name in last if name.startswith(SENSORS)]
    if switched:
        sensing = _sensing(set(switched))
        here = [
            {"person": None, "place": None, "sure": SOMEONE_SURE, "source": "house_system",
             "thing": name}
            for name in switched
            if name in sensing and last[name]["state"] == "on"
        ]  # fmt: skip
        left = [name for name in switched if name in sensing and last[name]["state"] == "off"]
        if here or left:
            _world({"do": "put", "presence": here, "left": left})
    wanted = set(_to_hear()) if last else set()
    told = [one for one in events or [] if isinstance(one, dict) and one.get("id") in wanted]
    answer = {"states": len(states)}
    if told:
        try:
            domo.wake({"heard": told})
        except domo.Refused as refused:
            answer["wake_refused"] = refused.reason
    return answer


def run(entry):
    """What the launch gives, with the calls that lift what it was refused (``needs``)."""
    NEEDED.clear()
    told = _run(entry)
    if NEEDED and isinstance(told, dict):
        told["needs"] = dict(NEEDED)
    return told


def _run(entry):
    given = entry["arguments"]
    what = given["do"]
    domo.begin(what)
    if what == "heard":
        try:
            return heard(given)
        except Broken as broken:
            return {"states": 0, **broken.args[0]}
    base = _base(given)
    if not base:
        return {"things": [], "error": "give the address of Home Assistant (base) the first time"}
    try:
        if what == "sync":
            return sync(base)
        return look(given, base) if what == "look" else act(given, base)
    except Broken as broken:
        if what == "sync":
            return {"places": 0, "things": 0, "gone": 0, **broken.args[0]}
        return {"things": [], **({"more": 0} if what == "look" else {}), **broken.args[0]}
