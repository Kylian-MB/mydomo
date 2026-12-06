"""The house connected through the conversation, acted on and heard (0.18.0, spec
``2026-12-05-etape-2-la-maison-et-la-bibliotheque``, part 7), in the browser, against the real
Docker Compose stack with the fake model service (``tests/fakes/fake_llm``) and the fake device
of going out (``tests/fakes/fake_device``, on the egress network, as a house system on another
machine: ``tests/stack/compose.going-out.yaml``), which speaks as Home Assistant does: its REST
API, its template, its WebSocket, over a house of 1 800 things, twelve of them switches named
after their room.

The fake model plays what the owner types (``/tool <name> <json>``: one call, then what its
result says; ``#steps [...]``: one step per call of a turn), and the script a test sets for the
turns a tool wakes Domo for (``PUT /wake``). Everything else is the core's own: the starter tool
``home`` (look, act, sync, heard), the address opened for it, the account typed into the
gatekeeper's one-time form in the browser, the world it fills, the listen the gatekeeper holds
on the house's WebSocket and the launches of ``heard`` it brings, with no model.

On an instance of this module's own, in the order of the file (the scenarios build on each
other):

1. "connecte Home Assistant": Domo opens the address for ``home`` and asks for its token; the
   owner types it in the form; Domo syncs: the world has the 1 800 things, the listen is open,
   and the first sync wakes Domo, who names the living room "salon";
2. "allume le salon": one direct act of ``home``, read back, and the living room is on;
3. "éteins tout": one program, which looks and acts through ``home``, and every switch is off;
4. an event of the house changes a thing and a presence in the world within seconds, with no
   call of a model (a motion sensor added to the house and synced first);
5. a thing Domo renamed keeps its name over a new sync;
6. a house that echoes its token in an event never gets it further than the gatekeeper: the
   world stores ``[REDACTED]``, and neither the database nor the logs hold the token;
7. Domo builds his own connection, with no starter's privilege: a tool of origin ``domo``, made
   through a build (its checks in the sandbox, the fake reviewer) from the means the project
   ships, reads the house's switches in one request, puts them in the world, listens to the
   house's WebSocket, and what the house says next reaches the world through it.
"""

import json
import secrets
import time
from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Browser, expect

from tests.fakes.fake_llm.app import STEPS_PREFIX, SUBMIT_MARKER, TOOL_RESULT_PREFIX, WAKE_PATH
from tests.stack.stack_support import (
    FAKE_LLM_COMPOSE_FILES,
    FAKE_LLM_KEY_VARIABLE,
    GOING_OUT_FAKES,
    GoingOutStack,
    running_stack_going_out,
)

from .support import (
    EXPECT_TIMEOUT_MS,
    GOING_OUT_ENV_FILE,
    GOING_OUT_HOST_DEVICE_PORT,
    GOING_OUT_PROJECT,
    GOING_OUT_SITE,
    Household,
    account_form_link,
    database_text,
    finish_the_first_launch,
    give_the_account,
    judged,
    reply_text,
    send_and_wait,
    tool_message,
)
from .test_going_out import DEVICE, DEVICE_URL, built, made, opened, secrets_of

pytestmark = pytest.mark.stack

T = EXPECT_TIMEOUT_MS
# How long the starter tools may take to be installed once the sandbox answers, and how long a
# wake, or what the house said, may take to reach the world on a loaded machine.
READY_S = 180
WOKEN_S = 90
HEARD_S = 30
# The bound of the proof: an event of the house is in the world within three seconds. It is
# reported, never asserted: a paused runner stretches any clock; the test checks the order of
# what happens (heard, in the world, and no turn of a model before or after).
EVENT_S = 3.0

HOME = "home"
# The house's account of Home Assistant: a token, in a header (and in the WebSocket's login,
# where the tool's opening says).
HOME_ACCOUNT = {
    "name": HOME,
    "for": "house",
    "hosts": [DEVICE],
    "place": {"kind": "header", "name": "authorization", "template": "Bearer {value}"},
}
# What the fake house has: two floors and twelve rooms, 1 800 things, 64 of them switches.
PLACES = 14
THINGS = 1800
SWITCHES = 64
# What the first sync's wake has Domo say of the living room, and what the owner renames.
SALON = "salon"
# A motion sensor test 4 adds to the house, in the living room (test 5 still finds it).
MOTION = {
    "entity_id": "binary_sensor.living_room_motion",
    "state": "off",
    "name": "Living room motion",
    "class": "motion",
    "area": "living_room",
}
# How long the no-model check watches after the events, in seconds.
NO_TURN_S = 5.0
OFFICE_NAME = "Lampe du bureau"

# "éteins tout", as one program: it looks for the switches that are on through ``home`` and
# switches them off, a few at a time (a look tells 60 things at most: it looks again until none
# is left), and says how many it found off once read back.
ALL_OFF_CODE = (
    "import domo\n"
    "\n"
    "\n"
    "def run(entry):\n"
    '    domo.begin("all_off")\n'
    "    off = 0\n"
    "    for _ in range(4):\n"
    '        seen = domo.tool("home", {"do": "look", "kind": "switch", "state": "on"})\n'
    '        ids = [thing["id"] for thing in seen["things"]]\n'
    "        if not ids:\n"
    "            break\n"
    "        for start in range(0, len(ids), 32):\n"
    "            done = domo.tool(\n"
    '                "home", {"do": "act", "ids": ids[start : start + 32], "state": "off"}\n'
    "            )\n"
    '            off += sum(1 for thing in done["things"] if thing["got"] == "off")\n'
    '    return {"off": off}\n'
)
ALL_OFF = {
    "code": ALL_OFF_CODE,
    "arguments": {},
    "operations": {
        "all_off": {"says": "Switches off every switch that is on.", "risks": ["physical"]}
    },
}

# Test 7: the connection Domo builds himself, from the means the project ships (``domo.out``,
# ``domo.world``, ``domo.listen``), with the house's account the owner gave in test 1. Its sync
# reads the house once, keeps its switches, puts them in the world and listens to the house; what
# the house then says comes back to ``heard``, which puts each state in the world. A reconnection
# catches up with a sync (``catch_up``). In a dry run nothing is sent: it says what it was asked.
OWN = "house_switches"
OWN_CODE = (
    "import json\n"
    "import domo\n"
    "\n"
    f'BASE = "{DEVICE_URL}"\n'
    "OPENING = [\n"
    '    {"expect": {"type": "auth_required"}},\n'
    '    {"send": {"type": "auth", "access_token": "$secret"}},\n'
    '    {"expect": {"type": "auth_ok"}},\n'
    '    {"send": {"id": 1, "type": "subscribe_events", "event_type": "state_changed"}},\n'
    "]\n"
    'KEEP = {"id": "event.data.entity_id", "state": "event.data.new_state.state"}\n'
    "\n"
    "\n"
    "def heard(events):\n"
    "    states = [\n"
    '        {"id": one["id"], "state": {"state": one["state"]}}\n'
    "        for one in events\n"
    '        if isinstance(one, dict) and str(one.get("id", "")).startswith("switch.")\n'
    '        and isinstance(one.get("state"), str)\n'
    "    ]\n"
    "    if states:\n"
    '        domo.world({"do": "put", "states": states[:300]})\n'
    '    return {"heard": len(states)}\n'
    "\n"
    "\n"
    "def sync(given):\n"
    "    if domo.dry_run:\n"
    '        return {"dry_run": True, "asked": given}\n'
    '    answer = domo.out("GET", BASE + "/api/states", None, None, account="home")\n'
    '    listed = json.loads(answer["body"]) if answer["status"] == 200 else []\n'
    "    things = [\n"
    "        {\n"
    '            "id": one["entity_id"],\n'
    '            "kind": "switch",\n'
    '            "name": (one.get("attributes") or {}).get("friendly_name"),\n'
    '            "state": {"state": one["state"]},\n'
    '            "can": ["turn_on", "turn_off"],\n'
    "        }\n"
    "        for one in listed\n"
    '        if isinstance(one, dict) and str(one.get("entity_id", "")).startswith("switch.")\n'
    "    ]\n"
    '    domo.world({"do": "sync_begin"})\n'
    "    for start in range(0, len(things), 300):\n"
    '        domo.world({"do": "put", "things": things[start : start + 300]})\n'
    '    gone = domo.world({"do": "sync_end"})["gone"]\n'
    "    listen = domo.listen(\n"
    '        "ws" + BASE[len("http") :] + "/api/websocket",\n'
    "        OPENING,\n"
    "        KEEP,\n"
    '        when={"type": "event"},\n'
    '        then="heard",\n'
    '        account="home",\n'
    '        catch_up="sync",\n'
    "    )\n"
    '    return {"things": len(things), "gone": gone, "listening": "listen" in listen}\n'
    "\n"
    "\n"
    "def run(entry):\n"
    '    given = entry["arguments"]\n'
    '    domo.begin(given["do"])\n'
    '    if given["do"] == "heard":\n'
    '        return heard(given.get("events") or [])\n'
    "    return sync(given)\n"
)
OWN_SUBMISSION = {
    "name": OWN,
    "description": "Puts the house's switches in the world and keeps them as the house says.",
    "parameters": {
        "type": "object",
        "properties": {
            "do": {"type": "string", "enum": ["sync", "heard"]},
            "events": {"type": "array", "items": {"type": "object"}, "maxItems": 2000},
        },
        "required": ["do"],
        "additionalProperties": False,
    },
    "operations": {
        "sync": {
            "says": "Reads the house's switches, puts them in the world and hears the house.",
            "risks": [],
            "accounts": [HOME],
            "addresses": [DEVICE],
        },
        "heard": {"says": "Puts in the world what the house said of its switches.", "risks": []},
    },
    "code": OWN_CODE,
}
# What a purpose may hold for this build (the submission is in it, as the fake model reads it).
PURPOSE_ROOM = 4000
OWN_BUILD = {
    "name": OWN,
    "purpose": "Keep the house's switches in the world, as the house says them, with its account."
    f"\n{SUBMIT_MARKER}" + json.dumps(OWN_SUBMISSION, separators=(",", ":")),
    "examples": [
        {"entry": {"do": "sync"}, "expected": {"dry_run": True, "asked": {"do": "sync"}}},
        {
            "entry": {"do": "heard", "events": [{"id": "switch.kitchen", "state": "on"}]},
            "expected": {"heard": 1},
        },
    ],
}


@pytest.fixture(scope="module")
def house_stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[GoingOutStack]:
    """A new instance with the fake model and the fakes of going out, as the story of going out
    has (``conftest.going_out_stack_with_fake_llm``: the same project, started once that module's
    is down)."""
    key = "sk-test-" + secrets.token_hex(16)
    with running_stack_going_out(
        tmp_path_factory.mktemp("the-house"),
        GOING_OUT_SITE,
        files=(*FAKE_LLM_COMPOSE_FILES, GOING_OUT_FAKES),
        project=GOING_OUT_PROJECT,
        env_file=GOING_OUT_ENV_FILE,
        host_device_port=GOING_OUT_HOST_DEVICE_PORT,
        extra_env={FAKE_LLM_KEY_VARIABLE: key},
    ) as info:
        yield info


@pytest.fixture(scope="module")
def household(
    house_stack: GoingOutStack, browser: Browser, browser_context_args: dict[str, Any]
) -> Iterator[Household]:
    """The owner of the module's instance, signed in, once the starter tool ``home`` is ready."""
    finish_the_first_launch(house_stack, browser, browser_context_args)
    wait_for(house_stack, f"SELECT state FROM made_tools WHERE name = '{HOME}'", "ready", READY_S)
    people = Household(house_stack, browser, browser_context_args)
    try:
        yield people
    finally:
        people.close()


# --- the fakes, asked from inside their own containers (they publish no port) ---------------------

_SEND = (
    "import os, sys, urllib.request as u\n"
    "method, url, body = sys.argv[1], sys.argv[2], sys.argv[3]\n"
    "token = os.environ.get('FAKE_DEVICE_TOKEN')\n"
    "headers = {'Content-Type': 'application/json'}\n"
    "if token:\n"
    "    headers['Authorization'] = 'Bearer ' + token\n"
    "data = None if method == 'GET' else body.encode()\n"
    "request = u.Request(url, method=method, headers=headers, data=data)\n"
    "opener = u.build_opener(u.ProxyHandler({}))\n"
    "sys.stdout.write(opener.open(request, timeout=30).read().decode())\n"
)


def asked(stack: GoingOutStack, service: str, method: str, url: str, body: Any = None) -> Any:
    """What ``url`` answers to ``method`` with ``body`` (JSON), asked from inside the container
    of ``service`` (the device's own token goes with it there; it is never read here)."""
    sent = "" if body is None else json.dumps(body)
    result = stack.exec(service, ["python", "-c", _SEND, method, url, sent])
    if result.returncode != 0:
        raise AssertionError(f"{method} {url} failed in {service}: exit {result.returncode}")
    return json.loads(result.stdout)


def the_house(stack: GoingOutStack, method: str, path: str, body: Any = None) -> Any:
    return asked(stack, "device", method, f"http://127.0.0.1:8000{path}", body)


def wake_script(stack: GoingOutStack, *script: dict[str, Any]) -> None:
    """What the fake model plays when a tool wakes Domo (nothing: as before)."""
    asked(stack, "fake-llm", "PUT", f"http://127.0.0.1:9000{WAKE_PATH}", list(script))


def steps(*script: dict[str, Any]) -> str:
    """The message that makes the fake model play ``script``, one step per call."""
    return STEPS_PREFIX + json.dumps(list(script), ensure_ascii=False, separators=(",", ":"))


def calls(*made_calls: tuple[str, dict[str, Any]]) -> dict[str, Any]:
    return {"calls": [{"name": name, "arguments": arguments} for name, arguments in made_calls]}


# --- what the core keeps ------------------------------------------------------------------------


def wait_for(stack: GoingOutStack, query: str, expected: str, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while (found := database_text(stack, query)) != expected and time.monotonic() < deadline:
        time.sleep(0.5)
    assert found == expected, (query, found)


def state_of(source_id: str) -> str:
    """The query of the state the world holds of the thing ``source_id`` of ``home``."""
    return (
        "SELECT th.state->>'state' FROM things th JOIN made_tools t ON t.id = th.tool_id "
        f"WHERE t.name = '{HOME}' AND th.source_id = '{source_id}' AND th.gone_at IS NULL"
    )


def turns(stack: GoingOutStack) -> int:
    """The calls of a model made for a turn (``conversation``: a person's, or a wake's). The
    other tasks (a review of the memory after a turn, the upkeep) run in the background, on their
    own time, whatever the house says."""
    query = "SELECT count(*) FROM model_calls WHERE task = 'conversation'"
    return int(database_text(stack, query))


def quiet_turns(stack: GoingOutStack) -> int:
    """``turns`` once it no longer moves (the same over two reads a second apart): what an
    earlier turn still had to write is in."""
    deadline = time.monotonic() + WOKEN_S
    last = turns(stack)
    while True:
        time.sleep(1)
        now = turns(stack)
        if now == last or time.monotonic() > deadline:
            assert now == last, "the turns never stopped"
            return now
        last = now


def someone_in(place: str) -> str:
    """The query of how many presences of someone (no person named) the house's sensors keep
    open in ``place``."""
    return (
        "SELECT count(*) FROM presence p JOIN places pl ON pl.id = p.place_id "
        f"WHERE pl.name = '{place}' AND pl.gone_at IS NULL AND p.person_id IS NULL "
        f"AND p.source = '{HOME}' AND p.until IS NULL"
    )


def actions_of(stack: GoingOutStack, reply: Any) -> list[str]:
    """Each action of a reply: its tool and how it ended."""
    message_id = reply.get_attribute("data-message-id")
    text = database_text(
        stack,
        "SELECT tool_name || ' ' || status FROM message_actions "
        f"WHERE message_id = '{message_id}' ORDER BY created_at, id",
    )
    return text.splitlines() if text else []


def switches_on(stack: GoingOutStack) -> list[str]:
    return [thing["id"] for thing in the_house(stack, "GET", "/house/states?kind=switch&state=on")]


# --- 1. connecting Home Assistant ---------------------------------------------------------------


def test_connecting_home_assistant_in_the_conversation(household: Household):
    owner, stack = household.owner, household.stack
    assert isinstance(stack, GoingOutStack)
    the_house(stack, "POST", "/house/reset")

    # The owner says where it is: Domo opens the address for home and asks for its token.
    address = {**DEVICE, "tool": HOME}
    told = send_and_wait(
        owner,
        f"connecte Home Assistant, il est à {DEVICE_URL}\n"
        + judged(
            "do",
            steps(
                calls(("address_open", address)),
                calls(("account_ask", HOME_ACCOUNT)),
                {"say": "Il me faut son jeton."},
            ),
        ),
    )
    expect(reply_text(told)).to_have_text("Il me faut son jeton.", timeout=T)
    assert actions_of(stack, told) == ["address_open done", "account_ask done"]
    live = database_text(
        stack,
        f"SELECT count(*) FROM open_addresses WHERE tool_name = '{HOME}' AND host = 'device' "
        "AND port = 8000 AND closed_at IS NULL",
    )
    assert live == "1"

    # The owner types the token in the form, from his browser to the vault.
    saved = give_the_account(
        owner, account_form_link(told), {"value": secrets_of(household).device_token}
    )
    assert secrets_of(household).device_token not in saved

    # Domo syncs: the first sync wakes him, and he names the living room in the house's language.
    wake_script(
        stack,
        calls(("world_set", {"place_name": "Living room", "names": [SALON]})),
        {"say": "Le salon, c'est noté."},
    )
    try:
        synced = send_and_wait(
            owner,
            "voilà\n" + judged("do", tool_message(f"t_{HOME}", {"do": "sync", "base": DEVICE_URL})),
        )
        expect(reply_text(synced)).to_have_text(
            made({"places": PLACES, "things": THINGS, "gone": 0}), timeout=T
        )
        things = "SELECT count(*) FROM things WHERE gone_at IS NULL"
        assert database_text(stack, things) == str(THINGS)
        assert database_text(stack, "SELECT count(*) FROM places WHERE gone_at IS NULL") == str(
            PLACES
        )
        listen = (
            "SELECT l.state || ' ' || coalesce(l.last_error, '-') FROM listens l "
            f"JOIN made_tools t ON t.id = l.tool_id WHERE t.name = '{HOME}'"
        )
        wait_for(stack, listen, "open -", HEARD_S)
        named = "SELECT names::text FROM places WHERE name = 'Living room' AND gone_at IS NULL"
        wait_for(stack, named, json.dumps([SALON]), WOKEN_S)
        expect(owner.locator(".message.assistant", has_text="Le salon, c'est noté.")).to_have_count(
            1, timeout=WOKEN_S * 1000
        )
    finally:
        wake_script(stack)


# --- 2. "allume le salon" -----------------------------------------------------------------------


def test_allume_le_salon_acts_and_reads_back(household: Household):
    owner, stack = household.owner, household.stack
    assert isinstance(stack, GoingOutStack)
    living_room = the_house(stack, "GET", "/house/plain")[0]
    the_house(stack, "POST", f"/house/reset?off={living_room}")
    assert living_room not in switches_on(stack)

    act = {"do": "act", "ids": [living_room], "state": "on"}
    lit = send_and_wait(owner, "allume le salon\n" + judged("do", tool_message(f"t_{HOME}", act)))
    read_back = {"id": living_room, "name": "Living room", "wanted": "on", "got": "on"}
    expect(reply_text(lit)).to_have_text(made({"things": [read_back]}), timeout=T)
    assert actions_of(stack, lit) == [f"t_{HOME} done"]
    assert living_room in switches_on(stack)


# --- 3. "éteins tout" ---------------------------------------------------------------------------


def test_eteins_tout_is_one_program(household: Household):
    owner, stack = household.owner, household.stack
    assert isinstance(stack, GoingOutStack)
    the_house(stack, "POST", "/house/reset")
    assert len(switches_on(stack)) == SWITCHES

    dark = send_and_wait(
        owner, "éteins tout\n" + judged("do", tool_message("program_run", ALL_OFF))
    )
    expect(reply_text(dark)).to_have_text(made({"off": SWITCHES}), timeout=T)
    # One call of the model's: the program did the rest.
    assert actions_of(stack, dark) == ["program_run done"]
    assert switches_on(stack) == []


# --- 4. an event of the house, with no model ------------------------------------------------------


def test_an_event_of_the_house_changes_the_world_with_no_model_call(household: Household):
    """After tests 1 to 3 (the module's stack, the house connected and every switch off)."""
    owner, stack = household.owner, household.stack
    assert isinstance(stack, GoingOutStack)
    kitchen = "switch.kitchen"
    # What the program switched off was heard: the world has it off.
    wait_for(stack, state_of(kitchen), "off", HEARD_S)

    # A motion sensor in the living room, which Domo syncs into the world.
    the_house(stack, "POST", "/api/__things", [MOTION])
    synced = send_and_wait(
        owner,
        "il y a un détecteur dans le salon\n"
        + judged("do", tool_message(f"t_{HOME}", {"do": "sync"})),
    )
    expect(reply_text(synced)).to_have_text(
        made({"places": PLACES, "things": THINGS + 1, "gone": 0}), timeout=T
    )
    assert database_text(stack, state_of(MOTION["entity_id"])) == "off"
    assert database_text(stack, someone_in("Living room")) == "0"
    calls_before = quiet_turns(stack)

    # The kitchen goes on, and someone moves in the living room.
    events = [
        {"entity_id": kitchen, "state": "on"},
        {"entity_id": MOTION["entity_id"], "state": "on"},
    ]
    the_house(stack, "POST", "/api/__events", events)
    told_at = time.monotonic()
    heard = f"SELECT ({state_of(kitchen)}) || ' ' || ({someone_in('Living room')})"
    deadline = told_at + HEARD_S
    while (found := database_text(stack, heard)) != "on 1" and time.monotonic() < deadline:
        time.sleep(0.1)
    assert found == "on 1", found
    print(f"an event of the house reached the world in {time.monotonic() - told_at:.2f} s "
          f"(the proof's bound: {EVENT_S} s)")  # fmt: skip
    # No turn of a model was made for it: the world changed by itself.
    assert turns(stack) == calls_before
    # The sensor goes off: the presence it made ends.
    off = [{"entity_id": MOTION["entity_id"], "state": "off"}]
    the_house(stack, "POST", "/api/__events", off)
    wait_for(stack, someone_in("Living room"), "0", HEARD_S)

    # Nothing woke Domo: no turn called a model for any of it, watched a while after.
    watched_until = time.monotonic() + NO_TURN_S
    while time.monotonic() < watched_until:
        assert turns(stack) == calls_before
        time.sleep(0.5)
    assert turns(stack) == calls_before


# --- 5. a renamed thing keeps its name ------------------------------------------------------------


def test_a_renamed_thing_keeps_its_name_after_sync(household: Household):
    owner, stack = household.owner, household.stack
    assert isinstance(stack, GoingOutStack)
    office = "switch.office"
    renamed = send_and_wait(
        owner,
        f"appelle la lumière du bureau « {OFFICE_NAME} »\n"
        + tool_message("world_set", {"thing": f"{HOME}:{office}", "name": OFFICE_NAME}),
    )
    expect(reply_text(renamed)).to_have_text(TOOL_RESULT_PREFIX + "done", timeout=T)

    synced = send_and_wait(
        owner, "resynchronise la maison\n" + judged("do", tool_message(f"t_{HOME}", {"do": "sync"}))
    )
    expect(reply_text(synced)).to_have_text(
        made({"places": PLACES, "things": THINGS + 1, "gone": 0}), timeout=T
    )
    name = (
        "SELECT th.name || ' | ' || th.source_name FROM things th "
        f"JOIN made_tools t ON t.id = th.tool_id WHERE t.name = '{HOME}' "
        f"AND th.source_id = '{office}' AND th.gone_at IS NULL"
    )
    assert database_text(stack, name) == f"{OFFICE_NAME} | Office"
    # The motion sensor of test 4 is still in the house. What the first wake named stays too.
    named = "SELECT names::text FROM places WHERE name = 'Living room' AND gone_at IS NULL"
    assert database_text(stack, named) == json.dumps([SALON])


# --- 6. nothing secret leaves by the listen -------------------------------------------------------


def test_nothing_secret_leaves_by_the_listen(household: Household):
    owner, stack = household.owner, household.stack
    assert isinstance(stack, GoingOutStack)
    token = secrets_of(household).device_token
    hall = "switch.hall"

    # A house that echoes its token, in a thing's state and its friendly name.
    the_house(
        stack,
        "POST",
        "/api/__events",
        [{"entity_id": hall, "state": "$token", "name": "Hall $token"}],
    )
    wait_for(stack, state_of(hall), "[REDACTED]", HEARD_S)

    # Nowhere in the core's database, nor in the logs of the core, the sandbox or the gatekeeper.
    dump = stack.exec("db", ["pg_dump", "--username=domo", "--dbname=domo", "--data-only"])
    assert dump.returncode == 0, dump.stderr
    assert "[REDACTED]" in dump.stdout
    assert token not in dump.stdout
    for service in ("core", "sandbox", "gatekeeper"):
        assert token not in stack.logs(service), service
    assert token not in owner.locator("body").inner_text()


# --- 7. Domo builds his own connection ----------------------------------------------------------


def own_state_of(source_id: str) -> str:
    """The query of the state the world holds of the thing ``source_id`` of Domo's own tool."""
    return (
        "SELECT th.state->>'state' FROM things th JOIN made_tools t ON t.id = th.tool_id "
        f"WHERE t.name = '{OWN}' AND th.source_id = '{source_id}' AND th.gone_at IS NULL"
    )


def test_domo_builds_his_own_connection_from_the_project_s_means(household: Household):
    """After test 1 (the house's account given). A tool nobody shipped: built, checked and
    reviewed as any of Domo's, it goes out once, fills the world, listens, and hears."""
    owner, stack = household.owner, household.stack
    assert isinstance(stack, GoingOutStack)
    # Its purpose carries the whole submission the fake model writes back: Domo gives himself
    # the room for it (a setting of his own, as any build may need).
    roomier = send_and_wait(
        owner,
        "prends de la place pour l'écrire\n"
        + judged("do", tool_message("tools_settings", {"set": {"purpose_chars": PURPOSE_ROOM}})),
    )
    expect(reply_text(roomier)).to_have_text(TOOL_RESULT_PREFIX + "done", timeout=T)
    built(owner, stack, OWN_BUILD)
    origin = f"SELECT origin || ' ' || state FROM made_tools WHERE name = '{OWN}'"
    assert database_text(stack, origin) == "domo ready"

    # Its address is opened for it, as for any tool of his; the account is the house's.
    opened(owner, "Use the house for it.", {**DEVICE, "tool": OWN})
    switches = [
        one["entity_id"]
        for one in the_house(stack, "GET", "/api/states")
        if str(one["entity_id"]).startswith("switch.")
    ]
    synced = send_and_wait(
        owner,
        "garde les interrupteurs\n" + judged("do", tool_message(f"t_{OWN}", {"do": "sync"})),
    )
    expect(reply_text(synced)).to_have_text(
        made({"things": len(switches), "gone": 0, "listening": True}), timeout=T
    )
    count = (
        "SELECT count(*) FROM things th JOIN made_tools t ON t.id = th.tool_id "
        f"WHERE t.name = '{OWN}' AND th.gone_at IS NULL"
    )
    assert database_text(stack, count) == str(len(switches))
    listen = (
        "SELECT l.state || ' ' || coalesce(l.catch_up, '-') FROM listens l "
        f"JOIN made_tools t ON t.id = l.tool_id WHERE t.name = '{OWN}'"
    )
    wait_for(stack, listen, "open sync", HEARD_S)

    # What the house says next reaches the world through Domo's own tool.
    kitchen = "switch.kitchen"
    was = database_text(stack, own_state_of(kitchen))
    now = "off" if was == "on" else "on"
    the_house(stack, "POST", "/api/__events", [{"entity_id": kitchen, "state": now}])
    # Only its own ``heard`` writes its own things: the state came through its listen.
    wait_for(stack, own_state_of(kitchen), now, HEARD_S)
