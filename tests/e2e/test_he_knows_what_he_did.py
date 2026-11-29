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
   and the third unknown; the house system received one act of three ids.
"""

import json
import secrets
from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, expect

from tests.fakes.fake_llm.app import (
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
    account_form_link,
    assistant_replies,
    database_text,
    finish_the_first_launch,
    give_the_account,
    judged,
    reply_text,
    send_and_wait,
    tool_message,
)
from .test_an_action_goes_at_once import HOUSE_ACCOUNT, actions_of, fetched, reply_id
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
        + tool_message(OFFERED, {"do": "act", "ids": ["r03"], "state": "on"}),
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
        "Switch those on.\n" + tool_message(OFFERED, {"do": "act", "ids": asked, "state": "on"}),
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


def test_the_page_never_shows_the_token(household: Household):
    """No reply of the module shows the token of the house system."""
    owner: Page = household.owner
    token = secrets_of(household).device_token
    assert token not in owner.locator("body").inner_text()
