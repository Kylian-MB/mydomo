"""His tools tell what is true of them (piece B, "he knows what he did, and done is true"), in the
browser, against the real Docker Compose stack with the fake model service
(``tests/fakes/fake_llm``) and the fake device of going out (``tests/fakes/fake_device``), which
stands here for a house system that answers "ok" to anything (``/relays``): twelve relays without
a name, two of them with ids as long as a real house system's, and one sensor an act never
switches.

The fake model that writes a tool submits, at every round, the code the build's purpose holds
(``SUBMIT_MARKER``); everything else is the core's own: the examples checked at the opening, the
build, its dry runs in the real sandbox, the rounds refused, the pause, the wake, the launches,
the requests out sent by the gatekeeper with the house's account.

On an instance of this module's own, in the order of the file (the scenarios build on each
other): the owner has a ready tool ``relays`` shaped like the one of his trial (it answers "ok"
to every act and reads nothing back), then

1. a change whose example does not fit the tool's parameters is refused at once: nothing is
   opened;
2. a change that fits is opened, and the tool runs as before until the new version passed its
   checks: a launch right after the opening runs the old code;
3. the example of that change expects what the code never gives: five rounds in a row are
   refused, the build pauses, and he is woken once, on his own, in the owner's conversation,
   with the reason; the build is paced, not abandoned;
4. the owner has him correct the build in progress (``replace``): the very code refused under
   the wrong example is checked again and made;
5. the tool of the new shape reads the things back after an act: asked for a relay, the sensor
   and a thing that does not exist, it tells the relay on, the sensor unchanged with its name,
   and the third unknown; the house system received one act of three ids;
6. the owner's evening with a house that lies (piece B, the turn part): an act on the sensor is
   kept with what it was on and what the tool gave, the next turn's request holds that very line
   (the sensor alone as what it was on, and its name as the tool gave it), and the second try
   acts on another thing;
7. an answer that says done with nothing done is checked (the fake's check says yes to
   ``DONE_CHECK_MARKER``): he is shown it, acts, and the page ends holding the second answer
   alone, which is the reply stored;
8. Dana, an adult who joins and has nothing done in her conversation, gets an answer that
   claims done three times: the second is withdrawn as the first was, the third stands, and a
   fact ``said_done_nothing_done`` is noted;
9. her twelfth message not reviewed yet brings a review of her conversation while she talks,
   and the eleventh does not (the upkeep runs every 5 seconds here);
10. a correction the owner makes is noted against the act of the reply before it.
"""

import json
import secrets
import time
from collections.abc import Iterator, Sequence
from typing import Any
from urllib.parse import urlencode

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from tests.fakes.fake_llm.app import (
    DONE_CHECK_MARKER,
    LEFT_AS_IT_IS,
    SUBMIT_MARKER,
    TOOL_RESULT_PREFIX,
    TROUBLE_PREFIX,
)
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
    Member,
    account_form_link,
    assistant_replies,
    database_text,
    finish_the_first_launch,
    give_the_account,
    invite_and_join,
    judged,
    reply_text,
    send_and_wait,
    tool_message,
)
from .test_an_action_goes_at_once import HOUSE_ACCOUNT, actions_of, fetched, reply_id, steps
from .test_going_out import BUILT_S, DEVICE, DEVICE_URL, built, made, opened, secrets_of, wait_for

pytestmark = pytest.mark.stack

T = EXPECT_TIMEOUT_MS
# How long five refused rounds, the pause and the wake's turn may take: each round is a call of
# the fake model and a dry run in the sandbox; then the upkeep's pass (every 5 seconds,
# going_out.env), the wake's turn and the page's asking.
WOKEN_MS = 240_000

LONG_RELAY = "relay.cellar_board_2_channel_11"
SENSOR = "binary_sensor.alarm_zone_12_contact"

RELAYS = "relays"
OFFERED = f"t_{RELAYS}"
PARAMETERS = {
    "type": "object",
    "properties": {
        "do": {"type": "string", "enum": ["list", "act"]},
        "ids": {
            "type": "array",
            "items": {"type": "string", "minLength": 1, "maxLength": 80},
            "minItems": 1,
            "maxItems": 50,
        },
        "kind": {"type": "string", "enum": ["relay", "sensor"]},
        "state": {"type": "string", "enum": ["on", "off"]},
    },
    "required": ["do"],
    "additionalProperties": False,
}
_READS = {"risks": [], "accounts": ["device"], "addresses": [DEVICE]}
OPERATIONS = {
    "list": {"says": "Lists the things of the house system.", **_READS},
    "act": {
        "says": "Switches things on or off.",
        "risks": ["physical"],
        "accounts": ["device"],
        "addresses": [DEVICE],
    },
}
_HEAD = (
    "import json\n"
    "import domo\n"
    "\n"
    f'URL = "{DEVICE_URL}/relays"\n'
    'JSON = {"content-type": "application/json"}\n'
    "\n"
    "\n"
    "def run(entry):\n"
    '    g = entry["arguments"]\n'
    '    what = g["do"]\n'
    "    domo.begin(what)\n"
)
# The tool of the owner's trial: an act answers what the house system answered, "ok", whatever
# it was asked, and reads nothing back; a listing gives everything.
OLD_CODE = _HEAD + (
    '    if what == "act":\n'
    '        body = json.dumps({"ids": g["ids"], "state": g["state"]})\n'
    '        domo.out("POST", URL + "/act", JSON, body, "device")\n'
    '        return {"said": "ok"}\n'
    '    answer = domo.out("GET", URL + "/states", None, None, "device")\n'
    "    if answer is None:\n"
    "        return []\n"
    '    return json.loads(answer["body"])\n'
)
# The tool of the new shape: an act takes several things, reads them back with a second request
# and gives each one's id, name and state after, and the things the house system does not know
# apart; a listing is filtered where it is read. In a dry run of an act nothing is sent: it says
# so, with what would have been asked.
#
# It is written short on purpose, with single quotes (a double quote takes two characters once
# the code is JSON in the purpose): the fake model that writes the tool is handed the whole
# submission (this code, the parameters, the operations) inside the purpose of the build
# (``building``), and a purpose is ``purpose_chars`` characters at most (1 800, a setting of his).
# With a longer code the opening itself was refused, ``too_long``, and nothing after it could
# pass; ``test_the_scripted_openings_fit_the_purpose_of_a_build`` holds the length.
NEW_CODE = _HEAD + (
    "    if what == 'act':\n"
    "        ids, body = g['ids'], {'ids': g['ids'], 'state': g['state']}\n"
    "        if domo.out('POST', URL + '/act', JSON, json.dumps(body), 'device') is None:\n"
    "            return {'dry_run': True, 'asked': body}\n"
    "        read = domo.out('GET', URL + '/states?ids=' + ','.join(ids), None, None, 'device')\n"
    "        got = json.loads(read['body'])\n"
    "        after = [{k: t[k] for k in ('id', 'name', 'state')} for t in got]\n"
    "        unknown = [i for i in ids if i not in [t['id'] for t in got]]\n"
    "        return {'after': after, 'unknown': unknown}\n"
    "    asked = [k + '=' + g[k] for k in ('kind', 'state') if k in g]\n"
    "    path = '/states?' + '&'.join(asked) if asked else '/states'\n"
    "    return json.loads(domo.out('GET', URL + path, None, None, 'device')['body'])\n"
)
# The most a purpose may be (``madetools.settings``: ``purpose_chars`` as the house starts).
PURPOSE_CHARS = 1800
ENTRY = {"do": "act", "ids": ["r01"], "state": "on"}
# What the new code gives for ``ENTRY`` in a dry run, and what it never gives.
RIGHT = {"dry_run": True, "asked": {"ids": ["r01"], "state": "on"}}
WRONG = {"after": [{"id": "r01", "name": "", "state": "on"}], "unknown": []}


def building(code: str, purpose: str, entry: dict[str, Any], expected: Any) -> dict[str, Any]:
    """The arguments of a ``tool_build`` or a ``tool_change`` of the tool with ``code``."""
    submission = {
        "name": RELAYS,
        "description": "Lists the things of the house system and switches them.",
        "parameters": PARAMETERS,
        "operations": OPERATIONS,
        "code": code,
    }
    return {
        "name": RELAYS,
        "purpose": f"{purpose}\n{SUBMIT_MARKER}" + json.dumps(submission, separators=(",", ":")),
        "examples": [{"entry": entry, "expected": expected}],
    }


NEW_PURPOSE = "Switch several things in one call and read their state back."
OLD_PURPOSE = "List the relays and switch them."


def test_the_scripted_openings_fit_the_purpose_of_a_build():
    """Needs no instance: every opening this module scripts carries its submission in its
    purpose, and a purpose longer than the house's bound is refused before anything is opened
    (``too_long``: what made the five scenarios below fail the first time they ran)."""
    one_thing = {"do": "act", "id": "r01", "state": "on"}
    for code, purpose in ((OLD_CODE, OLD_PURPOSE), (NEW_CODE, NEW_PURPOSE)):
        for entry in (ENTRY, one_thing):
            assert len(building(code, purpose, entry, WRONG)["purpose"]) <= PURPOSE_CHARS - 20


@pytest.fixture(scope="module")
def relays_stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[GoingOutStack]:
    """A new instance with the fake model and the fakes of going out, as the story of going out
    has (``conftest.going_out_stack_with_fake_llm``: the same project, started once that module's
    is down)."""
    key = "sk-test-" + secrets.token_hex(16)
    with running_stack_going_out(
        tmp_path_factory.mktemp("he-knows-what-he-did"),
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
    relays_stack: GoingOutStack, browser: Browser, browser_context_args: dict[str, Any]
) -> Iterator[Household]:
    """The owner of the module's instance, signed in, with a ready tool ``relays`` of the
    assistant's own, shaped like the one of the trial: told where the house system is and given
    its token, he built the tool and opened the address for it."""
    finish_the_first_launch(relays_stack, browser, browser_context_args)
    people = Household(relays_stack, browser, browser_context_args)
    try:
        owner = people.owner
        opened(owner, f"My house system is at {DEVICE_URL}, can you work with it?", DEVICE)
        asked = send_and_wait(
            owner,
            "It wants a token.\n" + judged("do", tool_message("account_ask", HOUSE_ACCOUNT)),
        )
        expect(reply_text(asked)).to_have_text(TOOL_RESULT_PREFIX + "done", timeout=T)
        give_the_account(
            owner, account_form_link(asked), {"value": secrets_of(people).device_token}
        )
        old = building(OLD_CODE, OLD_PURPOSE, ENTRY, {"said": "ok"})
        built(owner, relays_stack, old)
        opened(owner, "Use it for that.", {**DEVICE, "tool": RELAYS})
        yield people
    finally:
        people.close()


# --- what the module reads ------------------------------------------------------------------------


def start_over(stack: GoingOutStack) -> None:
    """Every relay off, no name but the sensor's, nothing asked."""
    fetched(stack, "device", "POST", "http://127.0.0.1:8000/relays/reset")


def asked_of_the_house(stack: GoingOutStack) -> list[dict[str, Any]]:
    """Every act the house system received since the last reset, in order."""
    return fetched(stack, "device", "GET", "http://127.0.0.1:8000/relays/asked")


def states(stack: GoingOutStack) -> dict[str, str]:
    things = fetched(stack, "device", "GET", "http://127.0.0.1:8000/relays/states")
    return {thing["id"]: thing["state"] for thing in things}


def builds(stack: GoingOutStack) -> list[str]:
    """Each build of the tool, in order: its state and how many rounds in a row made no tool."""
    text = database_text(
        stack,
        "SELECT state || ' ' || refused_in_a_row::text FROM tool_builds "
        f"WHERE name = '{RELAYS}' ORDER BY created_at, id",
    )
    return text.splitlines() if text else []


def versions(stack: GoingOutStack) -> list[str]:
    """Each version of the tool, in order: its state, and whether it is the one in force."""
    text = database_text(
        stack,
        "SELECT v.state || ' ' || (v.id = t.current_version_id)::text "
        "FROM made_tool_versions v JOIN made_tools t ON t.id = v.tool_id "
        f"WHERE t.name = '{RELAYS}' ORDER BY v.created_at, v.id",
    )
    return text.splitlines() if text else []


def audited(stack: GoingOutStack, action: str) -> str:
    return database_text(
        stack,
        f"SELECT count(*) FROM audit_log WHERE action = '{action}' "
        f"AND details->>'tool' = '{RELAYS}'",
    )


BUILD_STATE = (
    f"SELECT state FROM tool_builds WHERE name = '{RELAYS}' ORDER BY created_at DESC LIMIT 1"
)
REFUSED_IN_A_ROW = (
    "SELECT refused_in_a_row::text FROM tool_builds "
    f"WHERE name = '{RELAYS}' ORDER BY created_at DESC LIMIT 1"
)
WAKES = "SELECT coalesce(sum(wakes), 0) FROM tool_trouble_days"


# --- 1. an entry that does not fit ---------------------------------------------------------------


def test_a_change_with_an_entry_that_does_not_fit_is_refused_at_once_and_nothing_is_opened(
    household: Household,
):
    owner, stack = household.owner, household.stack
    assert isinstance(stack, GoingOutStack)
    assert builds(stack) == ["ready 0"]

    # The entry of the trial: one thing per call, under a key the tool does not take.
    one_thing = {"do": "act", "id": "r01", "state": "on"}
    refused = send_and_wait(
        owner, tool_message("tool_change", building(NEW_CODE, NEW_PURPOSE, one_thing, RIGHT))
    )
    expect(reply_text(refused)).to_have_text(TOOL_RESULT_PREFIX + "invalid", timeout=T)

    # Refused at the opening, in the same turn: no build, no round, no line of an opening.
    assert actions_of(stack, refused) == ["tool_change invalid invalid"]
    assert builds(stack) == ["ready 0"]
    assert audited(stack, "madetool.build_opened") == "1"
    assert versions(stack) == ["ready true"]


# --- 2. opened, not yet in force ------------------------------------------------------------------


def test_a_change_says_opened_and_the_tool_runs_as_before_until_the_version_passed(
    household: Household,
):
    owner, stack = household.owner, household.stack
    assert isinstance(stack, GoingOutStack)
    start_over(stack)

    # The entry fits; what it expects is what the code never gives in a dry run, so the new
    # version cannot pass: the change stays in progress for the launch below and for scenario 3.
    change = send_and_wait(
        owner, tool_message("tool_change", building(NEW_CODE, NEW_PURPOSE, ENTRY, WRONG))
    )
    # The opening is done; the tool is not changed.
    expect(reply_text(change)).to_have_text(TOOL_RESULT_PREFIX + "done", timeout=T)
    assert actions_of(stack, change) == ["tool_change done -"]
    # What the opening answered is kept with the action, for the turns that follow: opened, not
    # in force (the sentence beside it is told by its length, as any long text of any tool).
    gave = database_text(
        stack,
        f"SELECT seen->>'gave' FROM message_actions WHERE message_id = '{reply_id(change)}'",
    )
    assert json.loads(gave)["in_force"] is False, gave
    assert len(builds(stack)) == 2
    assert database_text(stack, BUILD_STATE) in ("waiting", "building")

    # The change is refused round after round, back to back, and the fifth refusal wakes him in
    # this conversation ten to twenty seconds after the opening: his reply would land between
    # the count of the replies and the one waited for below (``send_and_wait``), or while a
    # message is sent. The wake is waited for first, whole: the build is paced then, still not
    # in force, and no other reply can come (one wake per run of refusals). Scenario 3 reads it.
    woken = assistant_replies(owner).filter(has_text=TROUBLE_PREFIX)
    expect(woken).to_have_count(1, timeout=WOKEN_MS)
    expect(reply_text(woken)).to_have_text(
        f"{TROUBLE_PREFIX}{RELAYS} build_refused{LEFT_AS_IT_IS}", timeout=T
    )
    assert database_text(stack, BUILD_STATE) in ("waiting", "building")

    # A launch while the change is still open runs the old code: it answers "ok" and reads
    # nothing back.
    on = send_and_wait(
        owner,
        "Switch the third relay on.\n"
        + judged("do", tool_message(OFFERED, {"do": "act", "ids": ["r03"], "state": "on"})),
    )
    expect(reply_text(on)).to_have_text(made({"said": "ok"}), timeout=T)
    assert asked_of_the_house(stack) == [{"ids": ["r03"], "state": "on"}]
    assert states(stack)["r03"] == "on"
    # The version in force is still the first; no version of the change is.
    assert versions(stack)[0] == "ready true"
    assert all(version.endswith(" false") for version in versions(stack)[1:])


# --- 3. five refused rounds wake him --------------------------------------------------------------


def test_five_refused_rounds_wake_him_with_the_reason(household: Household):
    owner, stack = household.owner, household.stack
    assert isinstance(stack, GoingOutStack)
    replies = assistant_replies(owner)

    # He is woken on his own, in the owner's conversation, once: the wake's first request holds
    # the trouble (the fake model reads it there and names it), he looks at his tool, and there
    # is no version to go back to.
    woken = replies.filter(has_text=TROUBLE_PREFIX)
    expect(woken).to_have_count(1, timeout=WOKEN_MS)
    expect(reply_text(woken)).to_have_text(
        f"{TROUBLE_PREFIX}{RELAYS} build_refused{LEFT_AS_IT_IS}", timeout=T
    )

    # The build is paced, not abandoned: it waits, with its five rounds in a row counted (more
    # when a pause already ended), and the tool is as it was.
    assert database_text(stack, BUILD_STATE) in ("waiting", "building")
    assert int(database_text(stack, REFUSED_IN_A_ROW)) >= 5
    assert database_text(stack, WAKES) == "1"
    assert versions(stack)[0] == "ready true"
    assert all(version.endswith(" false") for version in versions(stack)[1:])
    abandoned = database_text(
        stack, f"SELECT count(*) FROM tool_builds WHERE name = '{RELAYS}' AND state = 'abandoned'"
    )
    assert abandoned == "0"
    # A run of refusals wakes him once: a sixth refused round says nothing more.
    assert replies.filter(has_text=TROUBLE_PREFIX).count() == 1


# --- 4. the build corrected takes the code it had refused -----------------------------------------


def test_a_corrected_build_takes_the_code_it_had_refused(household: Household):
    owner, stack = household.owner, household.stack
    assert isinstance(stack, GoingOutStack)
    before = len(versions(stack))

    # The owner has him correct what he asked: the same purpose, the same code, the example put
    # right. The build in progress takes them (no second build), its pause is cleared.
    corrected = {**building(NEW_CODE, NEW_PURPOSE, ENTRY, RIGHT), "replace": True}
    rewritten = send_and_wait(
        owner, "The example was wrong, correct it.\n" + tool_message("tool_change", corrected)
    )
    expect(reply_text(rewritten)).to_have_text(TOOL_RESULT_PREFIX + "done", timeout=T)
    assert len(builds(stack)) == 2
    assert audited(stack, "madetool.build_rewritten") == "1"

    # The very code refused under the wrong example is submitted again, checked, and made.
    wait_for(stack, BUILD_STATE, "ready", seconds=BUILT_S)
    after = versions(stack)
    assert len(after) == before + 1
    assert after[-1] == "ready true"
    assert after[0] == "ready false"
    assert database_text(stack, WAKES) == "1"


# --- 5. the new shape tells what the house system does not ----------------------------------------


def test_a_tool_of_the_new_shape_tells_the_sensor_was_not_switched(household: Household):
    owner, stack = household.owner, household.stack
    assert isinstance(stack, GoingOutStack)
    start_over(stack)

    asked = ["r03", SENSOR, "r99"]
    on = send_and_wait(
        owner,
        "Switch those on.\n"
        + judged("do", tool_message(OFFERED, {"do": "act", "ids": asked, "state": "on"})),
    )
    # The relay is on; the sensor is told as it is, unchanged, with its name; the third is
    # unknown, never told as done.
    expect(reply_text(on)).to_have_text(
        made(
            {
                "after": [
                    {"id": "r03", "name": "", "state": "on"},
                    {"id": SENSOR, "name": "Alarm sensor", "state": "off"},
                ],
                "unknown": ["r99"],
            }
        ),
        timeout=T,
    )
    # One act of three ids, where the tool of the trial made one call per thing.
    assert asked_of_the_house(stack) == [{"ids": asked, "state": "on"}]

    # A listing is filtered where it is read: the house system gives the one relay that is on,
    # and a long id goes through as it is.
    fetched(stack, "device", "POST", f"http://127.0.0.1:8000/relays/reset?on={LONG_RELAY}")
    listed = send_and_wait(
        owner,
        "Which relays are on?\n"
        + tool_message(OFFERED, {"do": "list", "kind": "relay", "state": "on"}),
    )
    expect(reply_text(listed)).to_have_text(
        made([{"id": LONG_RELAY, "kind": "relay", "name": "", "state": "on"}]), timeout=T
    )


# --- 6. the owner's evening with a house that lies -----------------------------------------------


def seen_requests(stack: GoingOutStack, holds: Sequence[str] = ()) -> list[dict[str, Any]]:
    """What the fake model tells of the requests of the conversation since it last started over,
    for a turn that plays a script; with ``holds``, whether one action line of each holds all of
    those texts (``action_holds``)."""
    query = "?" + urlencode([("holds", text) for text in holds]) if holds else ""
    told = fetched(stack, "fake-llm", "GET", "http://127.0.0.1:9000/seen" + query)
    return [request for request in told if request["script"]]


def act_on(*ids: str) -> dict[str, Any]:
    """A step that has him act on ``ids`` with the tool of the new shape."""
    return {
        "calls": [{"name": OFFERED, "arguments": {"do": "act", "ids": list(ids), "state": "on"}}]
    }


def kept_of(stack: GoingOutStack, reply: Locator) -> dict[str, str]:
    """What the launch of a reply kept for the turns that follow: what it was on, what it gave,
    and whether that is the tool's data."""
    row = database_text(
        stack,
        "SELECT json_build_object('on', seen->>'on', 'gave', seen->>'gave', "
        "'from_tool', seen->>'from_tool')::text FROM message_actions "
        f"WHERE message_id = '{reply_id(reply)}' AND action_type = 'made.{RELAYS}'",
    )
    return json.loads(row)


def test_the_owner_s_evening_with_a_house_that_lies(household: Household):
    owner, stack = household.owner, household.stack
    assert isinstance(stack, GoingOutStack)
    start_over(stack)

    # « allume le bureau »: he acts on the sensor. The house system answers "ok"; the tool reads
    # it back, unchanged, with its name.
    first = send_and_wait(
        owner,
        "allume le bureau\n" + judged("do", steps(act_on(SENSOR), {"say": "J'ai essayé."})),
    )
    expect(reply_text(first)).to_contain_text("J'ai essayé.", timeout=T)
    kept = kept_of(stack, first)
    # The long id is kept as it is, not cut.
    assert SENSOR in kept["on"] and "(not kept)" not in kept["on"], kept
    assert "Alarm sensor" in kept["gave"] and '"off"' in kept["gave"], kept
    assert kept["from_tool"] == "true"
    assert states(stack)[SENSOR] == "off"

    # The next turn's first request holds that very line: what the act was on is the sensor
    # alone (scenario 5's line names it among other ids, never alone), and in the same line
    # what the tool gave, its name. He tries another thing.
    fetched(stack, "fake-llm", "DELETE", "http://127.0.0.1:9000/seen")
    second = send_and_wait(
        owner,
        "non, c'est le capteur de l'alarme\n"
        + judged("do", steps(act_on(LONG_RELAY), {"say": "Et celui-ci ?"})),
    )
    expect(reply_text(second)).to_contain_text("Et celui-ci ?", timeout=T)
    first_request = seen_requests(stack, holds=[f'["{SENSOR}"]', "Alarm sensor"])[0]
    assert first_request["action_holds"] is True
    assert LONG_RELAY in kept_of(stack, second)["on"]
    asked = asked_of_the_house(stack)
    assert asked == [{"ids": [SENSOR], "state": "on"}, {"ids": [LONG_RELAY], "state": "on"}]
    assert states(stack)[LONG_RELAY] == "on"


# --- 7. a done with nothing done is replaced on the page ------------------------------------------


def done_checks(stack: GoingOutStack) -> int:
    return int(database_text(stack, "SELECT count(*) FROM model_calls WHERE task = 'done_check'"))


def test_a_done_with_nothing_done_is_replaced_on_the_page(household: Household):
    owner, stack = household.owner, household.stack
    assert isinstance(stack, GoingOutStack)
    start_over(stack)
    checks = done_checks(stack)

    claimed = f"{DONE_CHECK_MARKER} c'est fait"
    reply = send_and_wait(
        owner,
        "allume le relais cinq\n"
        + judged(
            "do", steps({"say": claimed}, act_on("r05"), {"say": "Le relais cinq est allumé."})
        ),
    )
    # The bubble ends holding the second answer alone; the first never stays on the page.
    expect(reply_text(reply)).to_contain_text("Le relais cinq est allumé.", timeout=T)
    expect(reply_text(reply)).not_to_contain_text(DONE_CHECK_MARKER, timeout=T)
    # One check: the answer that came after it acted, and an answer that acted is not checked.
    assert done_checks(stack) == checks + 1
    stored = database_text(stack, f"SELECT content FROM messages WHERE id = '{reply_id(reply)}'")
    assert DONE_CHECK_MARKER not in stored and stored.endswith("Le relais cinq est allumé."), stored
    assert [line.split()[1] for line in actions_of(stack, reply)] == ["done"]
    assert asked_of_the_house(stack) == [{"ids": ["r05"], "state": "on"}]


# --- 8. a gap that stays leaves the reply and a fact ----------------------------------------------


# The adult the owner invites in scenarios 8 and 9.
DANA = Member("Dana", "adult", "dana", "dana-test-passphrase")


@pytest.fixture(scope="module")
def dana(household: Household) -> Page:
    """Dana, an adult invited by the owner: a conversation with nothing done in it."""
    return invite_and_join(household, DANA)


SAID_DONE = "SELECT count(*) FROM went_wrong WHERE kind = 'said_done_nothing_done'"


def test_a_gap_that_stays_leaves_the_reply_and_a_fact(household: Household, dana: Page):
    stack = household.stack
    assert isinstance(stack, GoingOutStack)
    before = int(database_text(stack, SAID_DONE))
    again = f"{DONE_CHECK_MARKER} oui, c'est fait"
    reply = send_and_wait(
        dana,
        "ferme les volets\n"
        + steps(
            {"say": f"{DONE_CHECK_MARKER} c'est fait"},
            {"say": f"{DONE_CHECK_MARKER} c'est fait, vraiment"},
            {"say": again},
        ),
    )
    # He was shown his first answer, then his second, and claimed again: the third is the reply,
    # as he wrote it.
    expect(reply_text(reply)).to_have_text(again, timeout=T)
    stored = database_text(stack, f"SELECT content FROM messages WHERE id = '{reply_id(reply)}'")
    assert stored == again
    wait_for(stack, SAID_DONE, str(before + 1), seconds=30)


# --- 9. a review while they talk ------------------------------------------------------------------

_DANAS = "JOIN accounts a ON a.person_id = c.person_id WHERE a.username = 'dana'"
# Dana's messages not reviewed yet, in her latest conversation.
NOT_REVIEWED = (
    "SELECT count(*) FROM messages m JOIN conversations c ON c.id = m.conversation_id "
    f"{_DANAS} AND m.role = 'user' AND c.created_at = (SELECT max(created_at) FROM "
    "conversations WHERE person_id = c.person_id) AND (c.reviewed_upto_at IS NULL OR "
    "m.created_at > c.reviewed_upto_at)"
)
# How long a review may take to come once due: three passes of the upkeep (5 seconds each here),
# and the call of the fake model.
REVIEW_S = 30
# Two passes of the upkeep and some: what a review that is not due is given to come anyway.
NOT_DUE_S = 12


def reviews_of_dana_since(stack: GoingOutStack, since: str) -> int:
    return int(
        database_text(
            stack,
            "SELECT count(*) FROM model_calls mc JOIN accounts a ON a.person_id = mc.person_id "
            f"WHERE a.username = 'dana' AND mc.task = 'memory' AND mc.started_at > '{since}'",
        )
    )


def test_twelve_messages_bring_a_review_while_they_talk(household: Household, dana: Page):
    stack = household.stack
    assert isinstance(stack, GoingOutStack)
    every = 12
    # A review already due (twelve of hers not read yet) is waited for first.
    deadline = time.monotonic() + REVIEW_S
    while int(database_text(stack, NOT_REVIEWED)) >= every and time.monotonic() < deadline:
        time.sleep(1)
    waiting = int(database_text(stack, NOT_REVIEWED))
    assert waiting < every
    # Up to the eleventh not reviewed, nothing is due: two passes of the upkeep and more bring
    # no review (neither a smaller count nor a loop).
    since = database_text(stack, "SELECT clock_timestamp()::text")
    for number in range(every - waiting - 1):
        send_and_wait(dana, f"Message {number + 1}.")
    assert int(database_text(stack, NOT_REVIEWED)) == every - 1
    time.sleep(NOT_DUE_S)
    assert reviews_of_dana_since(stack, since) == 0
    # The twelfth brings it, with no pause: because she wrote twelve, while they talk.
    send_and_wait(dana, f"Message {every - waiting}.")
    deadline = time.monotonic() + REVIEW_S
    while reviews_of_dana_since(stack, since) == 0 and time.monotonic() < deadline:
        time.sleep(1)
    assert reviews_of_dana_since(stack, since) == 1


# --- 10. a correction is noted against the act ----------------------------------------------------


def test_a_correction_is_noted_against_the_act(household: Household):
    owner, stack = household.owner, household.stack
    assert isinstance(stack, GoingOutStack)
    start_over(stack)
    acted = send_and_wait(
        owner, "allume le bureau\n" + judged("do", steps(act_on("r06"), {"say": "Allumé."}))
    )
    expect(reply_text(acted)).to_contain_text("Allumé.", timeout=T)
    launch = database_text(
        stack,
        f"SELECT id FROM message_actions WHERE message_id = '{reply_id(acted)}' "
        f"AND action_type = 'made.{RELAYS}'",
    )
    note = {
        "what": "correction",
        "action_type": f"made.{RELAYS}",
        "words": "non, c'est le relais du bureau",
    }
    corrected = send_and_wait(
        owner,
        "non, c'est le relais du bureau\n"
        + steps({"calls": [{"name": "went_wrong_note", "arguments": note}]}, {"say": "Noté."}),
    )
    expect(reply_text(corrected)).to_contain_text("Noté.", timeout=T)
    noted = database_text(
        stack,
        "SELECT coalesce(action_id::text, '-') FROM went_wrong WHERE kind = 'corrected_by_them' "
        "ORDER BY at DESC LIMIT 1",
    )
    assert noted == launch


def test_the_page_never_shows_the_token(household: Household):
    """No reply of the module shows the token of the house system."""
    owner: Page = household.owner
    token = secrets_of(household).device_token
    assert token not in owner.locator("body").inner_text()
