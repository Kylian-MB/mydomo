"""The home tool: the house through Home Assistant (a starter tool of the project's).

It reads and acts through Home Assistant's REST API with ``domo.out``, as the account named
``home`` (the address is the house's own, the token is in the vault: the gatekeeper puts it in
the request, the program never sees it). ``look`` reads things' states, filtered where they are
read; ``act`` does one gesture on several things and reads each one back, so the result says what
was wanted and what was got; ``sync`` and ``heard`` are the world's (they come later)."""

import json
import re

import domo

ACCOUNT = "home"
# Most things one look gives back: the rest is counted, never listed.
MOST_THINGS = 60
# Up to this many ids are read one by one; more are read from the whole listing.
ONE_BY_ONE = 5
SERVICES = {"on": "turn_on", "off": "turn_off"}
JSON = {"content-type": "application/json"}
# Where the address is kept, in the tools' base, once it was given.
KEEP = "CREATE TABLE IF NOT EXISTS home_base (name text PRIMARY KEY, value text)"
KEEP_ONE = (
    "INSERT INTO home_base (name, value) VALUES ('base', $1) "
    "ON CONFLICT (name) DO UPDATE SET value = $1"
)
KEPT = "SELECT value FROM home_base WHERE name = 'base'"

# What the house says of its floors, rooms and where each thing stands, in Home Assistant's
# template language: the floors, the areas (each on its floor, or on none) and, for each thing
# that has one, its area. The fake device renders exactly this text.
SYNC_TEMPLATE = """\
{%- set ns = namespace(floors=[], areas=[], placed=[], entities=[]) -%}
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
{%- for entity in area_entities(area) -%}
{%- set ns.entities = ns.entities + [(entity, area)] -%}
{%- endfor -%}
{%- endfor -%}
{{- {"floors": ns.floors, "areas": ns.areas, "entities": dict(ns.entities)} | tojson -}}
"""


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


class Broken(Exception):
    """Home Assistant did not answer as it should: its one argument says what, as data, for Domo
    to tell."""


def _send(method, url, headers, body):
    """One request as the account ``home``: its answer, or ``None`` (a trial sends nothing);
    ``Broken`` when the request was refused, whatever the reason."""
    try:
        return domo.out(method, url, headers, body, ACCOUNT)
    except domo.Refused as refused:
        raise Broken({"error": "refused", "reason": refused.reason}) from None


def _checked(answer, missing_is_none=False):
    """The data of a good answer; ``None`` for a trial's, and for a 404 when it may be; ``Broken``
    for any other answer (a wrong token, a wrong address: that is not "nothing there")."""
    if answer is None:
        return None
    status = answer.get("status") if isinstance(answer, dict) else None
    if status == 404 and missing_is_none:
        return None
    if status != 200:
        raise Broken({"error": "home_assistant_answered", "status": status})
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
    """The things of ``ids`` (a missing one is left out), read one by one or from the listing."""
    if len(ids) <= ONE_BY_ONE:
        found = [_get(base, "/api/states/" + quote(name), True) for name in ids]
        return [_thing(one) for one in found if isinstance(one, dict)]
    listed = _get(base, "/api/states")
    wanted = set(ids)
    if not isinstance(listed, list):
        return []
    return [_thing(one) for one in listed if one.get("entity_id") in wanted]


def look(given, base):
    ids = list(given.get("ids") or [])
    if ids:
        things = _read_some(base, ids)
    else:
        listed = _get(base, "/api/states")
        things = [_thing(one) for one in listed] if isinstance(listed, list) else []
    kind, state = given.get("kind"), given.get("state")
    # The filters are applied where the things are read: only the kept ones go further.
    if kind:
        things = [t for t in things if kind in (t["kind"], t["device_class"])]
    if state:
        things = [t for t in things if t["state"] == state]
    told = [{k: v for k, v in t.items() if k != "device_class"} for t in things[:MOST_THINGS]]
    found = {"things": told, "more": max(0, len(things) - MOST_THINGS)}
    if given.get("place"):
        # The world answers by place once it is there; until then the place is not known.
        found["place_unknown"] = True
    return found


def act(given, base):
    ids = list(dict.fromkeys(given.get("ids") or []))
    state = given.get("state")
    service = given.get("service") or SERVICES.get(state)
    if not ids or not service:
        return {
            "things": [],
            "error": "say which things (ids) and a state (on or off) or a service",
        }
    data = given.get("data") or {}
    by_domain = {}
    for name in ids:
        # An id without a domain is no thing of Home Assistant's: nothing is sent for it.
        if "." in name:
            by_domain.setdefault(name.partition(".")[0], []).append(name)
    errors = []
    for domain, names in by_domain.items():
        body = json.dumps({**data, "entity_id": names})
        path = "/api/services/" + quote(domain) + "/" + quote(service)
        try:
            _checked(_send("POST", base + path, JSON, body))
        except Broken as broken:
            errors.append({"domain": domain, **broken.args[0]})
    # What the house answers to a service is not trusted: each thing is read back, once.
    things = []
    for name in ids:
        thing = {"id": name, "name": "", "wanted": state or service, "got": "unknown"}
        if "." in name:
            try:
                read = _get(base, "/api/states/" + quote(name), True)
            except Broken as broken:
                thing["error"] = broken.args[0]
            else:
                if isinstance(read, dict):
                    got = _thing(read)
                    thing["name"], thing["got"] = got["name"], got["state"]
        things.append(thing)
    told = {"things": things}
    if errors:
        told["errors"] = errors
    return told


def run(entry):
    given = entry["arguments"]
    what = given["do"]
    domo.begin(what)
    if what in ("sync", "heard"):
        return {"todo": True}
    base = _base(given)
    if not base:
        return {"things": [], "error": "give the address of Home Assistant (base) the first time"}
    try:
        return look(given, base) if what == "look" else act(given, base)
    except Broken as broken:
        return {"things": [], **({"more": 0} if what == "look" else {}), **broken.args[0]}
