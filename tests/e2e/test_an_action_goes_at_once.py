"""A request on a whole house never sends the house to the model (piece A, "an action goes at
once"), in the browser, against the real Docker Compose stack with the fake model service
(``tests/fakes/fake_llm``) and the fake device of going out (``tests/fakes/fake_device``), which
stands for a house system: 1 800 things whose listing weighs what a real one does, 64 of them
switches, each answer 400 ms late.

The fake model plays a script the owner types (``#steps [...]``: one step per call of the
conversation's model) and tells the sizes of what it was sent (``GET /seen``: sizes and ids of
the code, never a word). Everything else is the core's own: the tool the assistant builds himself
for the house (three operations: list every thing, list one kind, act on one thing), the
programs run in the real sandbox, the requests out sent by the gatekeeper with the house's
account, the result kept aside, the look in it, the launches run together.

On an instance of this module's own, in the order of the file (the scenarios build on each
other):

1. "switch everything off": he lists the whole house (about 130 KB), looks in what was kept
   aside for the switches that are on, and switches six of them off in one answer. No request
   of the turn holds the listing, nor more than a core of tools; the six launches overlap;
2. the listing is still there at the next request, told with its age, and he can look in it;
3. nine acts in one answer: eight are done, the ninth waits for the next round.
"""

import json
import secrets
from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from tests.fakes.fake_llm.app import STEPS_PREFIX, SUBMIT_MARKER, TOOL_RESULT_PREFIX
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
from .test_going_out import DEVICE, DEVICE_URL, built, opened, secrets_of

pytestmark = pytest.mark.stack

T = EXPECT_TIMEOUT_MS
# How late each answer of the house is, in milliseconds: launches that run one after the other
# cannot look as if they ran together.
DELAY_MS = 400

# The house's account of its system: a token, in a header.
HOUSE_ACCOUNT = {
    "name": "device",
    "for": "house",
    "hosts": [DEVICE],
    "place": {"kind": "header", "name": "authorization", "template": "Bearer {value}"},
}

# The tool the assistant builds for the house, shaped like the one of the owner's trial: it lists
# everything, lists one kind, acts on one thing. In a dry run (the checks of its build) nothing is
# sent, and it says what it was asked.
HOUSE = "house"
HOUSE_CODE = (
    "import json\n"
    "import domo\n"
    "\n"
    f'URL = "{DEVICE_URL}"\n'
    "\n"
    "\n"
    "def run(entry):\n"
    '    given = entry["arguments"]\n'
    '    what = given["do"]\n'
    "    domo.begin(what)\n"
    '    if what == "act":\n'
    '        body = json.dumps({"ids": [given["id"]], "state": given["state"]})\n'
    '        headers = {"content-type": "application/json"}\n'
    '        answer = domo.out("POST", URL + "/house/act", headers, body, "device")\n'
    "        if answer is None:\n"
    '            return {"id": given["id"], "state": given["state"]}\n'
    '        after = json.loads(answer["body"])[0]\n'
    '        return {"id": after["id"], "state": after["state"]}\n'
    '    path = "/house/states"\n'
    '    if what == "list_kind":\n'
    '        path += "?kind=" + given["kind"]\n'
    '    answer = domo.out("GET", URL + path, None, None, "device")\n'
    "    if answer is None:\n"
    "        return []\n"
    '    return json.loads(answer["body"])\n'
)
_READS = {"risks": [], "accounts": ["device"], "addresses": [DEVICE]}
HOUSE_SUBMISSION = {
    "name": HOUSE,
    "description": "Lists the house and switches a thing.",
    "parameters": {
        "type": "object",
        "properties": {
            "do": {"type": "string", "enum": ["list_all", "list_kind", "act"]},
            "kind": {"type": "string"},
            "id": {"type": "string"},
            "state": {"type": "string", "enum": ["on", "off"]},
        },
        "required": ["do"],
        "additionalProperties": False,
    },
    "operations": {
        "list_all": {"says": "Lists every thing.", **_READS},
        "list_kind": {"says": "Lists one kind.", **_READS},
        "act": {
            "says": "Switches one thing on or off.",
            "risks": ["physical"],
            "accounts": ["device"],
            "addresses": [DEVICE],
        },
    },
    "code": HOUSE_CODE,
}
HOUSE_BUILD = {
    "name": HOUSE,
    "purpose": "List the house and switch a thing."
    f"\n{SUBMIT_MARKER}" + json.dumps(HOUSE_SUBMISSION, separators=(",", ":")),
    "examples": [
        {
            "entry": {"do": "act", "id": "switch.office", "state": "off"},
            "expected": {"id": "switch.office", "state": "off"},
        }
    ],
}
# The listing of the whole house weighs more than a program may write and than a launch's result
# may weigh by default (the sandbox weighs the first, the core the second): both bounds are his
# own settings, raised for this tool as he would raise them.
RESULT_BYTES = 262_144

# The switches a pass of "switch everything off" acts on (six of the 64: the limit of one answer
# is eight calls), and the nine of the last scenario.
SIX = [
    "switch.living_room",
    "switch.office",
    "switch.kitchen",
    "switch.dining_room",
    "switch.hall",
    "switch.bedroom",
]
NINE = [*SIX, "switch.small_bedroom", "switch.bathroom", "switch.laundry"]


@pytest.fixture(scope="module")
def slow_house_stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[GoingOutStack]:
    """A new instance with the fake model and the fakes of going out, as the story of going out
    has (``conftest.going_out_stack_with_fake_llm``: the same project, started once that module's
    is down), with a house whose every answer is ``DELAY_MS`` late."""
    key = "sk-test-" + secrets.token_hex(16)
    with running_stack_going_out(
        tmp_path_factory.mktemp("an-action-goes-at-once"),
        GOING_OUT_SITE,
        files=(*FAKE_LLM_COMPOSE_FILES, GOING_OUT_FAKES),
        project=GOING_OUT_PROJECT,
        env_file=GOING_OUT_ENV_FILE,
        host_device_port=GOING_OUT_HOST_DEVICE_PORT,
        extra_env={FAKE_LLM_KEY_VARIABLE: key, "FAKE_DEVICE_DELAY_MS": str(DELAY_MS)},
    ) as info:
        yield info


@pytest.fixture(scope="module")
def household(
    slow_house_stack: GoingOutStack, browser: Browser, browser_context_args: dict[str, Any]
) -> Iterator[Household]:
    """The owner of the module's instance, signed in, with a ready tool ``house`` of the
    assistant's own: told where the house system is and given its token, he built the tool,
    opened the address for it and raised the bound of what it may give back."""
    finish_the_first_launch(slow_house_stack, browser, browser_context_args)
    people = Household(slow_house_stack, browser, browser_context_args)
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
        built(owner, slow_house_stack, HOUSE_BUILD)
        opened(owner, "Use it for that.", {**DEVICE, "tool": HOUSE})
        bound = send_and_wait(
            owner,
            judged(
                "do",
                tool_message(
                    "tool_set",
                    {
                        "name": HOUSE,
                        "set": {"result_bytes": RESULT_BYTES, "output_bytes": RESULT_BYTES},
                    },
                ),
            ),
        )
        expect(reply_text(bound)).to_have_text(TOOL_RESULT_PREFIX + "done", timeout=T)
        yield people
    finally:
        people.close()


# --- the fakes, read from inside their own containers (they publish no port) ---------------------

_FETCH = (
    "import os, sys, urllib.request as u\n"
    "method, url, token = sys.argv[1], sys.argv[2], os.environ.get('FAKE_DEVICE_TOKEN')\n"
    "headers = {'Authorization': 'Bearer ' + token} if token else {}\n"
    "data = None if method == 'GET' else b''\n"
    "request = u.Request(url, method=method, headers=headers, data=data)\n"
    "opener = u.build_opener(u.ProxyHandler({}))\n"
    "sys.stdout.write(opener.open(request, timeout=30).read().decode())\n"
)


def fetched(stack: GoingOutStack, service: str, method: str, url: str) -> Any:
    """What ``url`` answers to ``method``, asked from inside the container of ``service`` (the
    device's own token goes with it there; it is never read here), as JSON."""
    result = stack.exec(service, ["python", "-c", _FETCH, method, url])
    if result.returncode != 0:
        raise AssertionError(f"{method} {url} failed in {service}: exit {result.returncode}")
    return json.loads(result.stdout)


def seen(stack: GoingOutStack) -> list[dict[str, Any]]:
    """The sizes of the requests the fake model received, since it was last asked to start
    over, for a turn that plays a script (what the core asks a model besides, by itself, is not
    the turn's)."""
    requests = fetched(stack, "fake-llm", "GET", "http://127.0.0.1:9000/seen")
    return [request for request in requests if request["script"]]


def start_over(stack: GoingOutStack) -> None:
    """Before a pass: the house back as it was (every switch on), and nothing seen yet."""
    fetched(stack, "fake-llm", "DELETE", "http://127.0.0.1:9000/seen")
    fetched(stack, "device", "POST", "http://127.0.0.1:8000/house/reset")


def changed(stack: GoingOutStack) -> list[str]:
    """What the pass really did: the things of the house whose state changed, in order."""
    return fetched(stack, "device", "GET", "http://127.0.0.1:8000/house/changed")


def steps(*script: dict[str, Any]) -> str:
    """The message that makes the fake model play ``script``, one step per call."""
    return STEPS_PREFIX + json.dumps(list(script), separators=(",", ":"))


def calls(*made: tuple[str, dict[str, Any]]) -> dict[str, Any]:
    return {"calls": [{"name": name, "arguments": arguments} for name, arguments in made]}


# The fake judge's do for the owner's acts on things the house has not read (review N6).
JUDGED_DO = judged("do", "")


def act(thing: str) -> tuple[str, dict[str, Any]]:
    return f"t_{HOUSE}", {"do": "act", "id": thing, "state": "off"}


def reply_id(reply: Locator) -> str:
    message_id = reply.get_attribute("data-message-id")
    assert message_id, "the reply has no message id"
    return message_id


def actions_of(stack: GoingOutStack, reply: Locator) -> list[str]:
    """Each action of a reply: its tool, how it ended and why, when it says."""
    text = database_text(
        stack,
        "SELECT tool_name || ' ' || status || ' ' || coalesce(summary->>'reason', '-') "
        f"FROM message_actions WHERE message_id = '{reply_id(reply)}' ORDER BY created_at, id",
    )
    return text.splitlines() if text else []


def last_acts(stack: GoingOutStack, count: int) -> list[tuple[float, float]]:
    """When each of the last ``count`` launches of the tool began and ended, in seconds (``at``
    is the end of a run, and ``seconds`` how long it ran)."""
    text = database_text(
        stack,
        "SELECT extract(epoch FROM l.at)::text || ' ' || l.seconds::text "
        "FROM made_tool_launches l JOIN made_tools t ON t.id = l.tool_id "
        f"WHERE t.name = '{HOUSE}' AND l.status = 'done' ORDER BY l.at DESC LIMIT {count}",
    )
    ended = [tuple(float(part) for part in line.split()) for line in text.splitlines()]
    return [(end - ran, end) for end, ran in ended]


def overlap(runs: list[tuple[float, float]]) -> bool:
    """Whether two of ``runs`` went on at the same time."""
    ordered = sorted(runs)
    return any(later[0] < earlier[1] for earlier, later in zip(ordered, ordered[1:], strict=False))


def log_lines(stack: GoingOutStack, start: str) -> list[str]:
    """The lines of the core's log that hold ``start``."""
    return [line for line in stack.logs("core").splitlines() if start in line]


# --- 1. switch everything off ---------------------------------------------------------------------


def test_switch_everything_off_never_sends_the_house_to_the_model(household: Household):
    owner, stack = household.owner, household.stack
    assert isinstance(stack, GoingOutStack)
    start_over(stack)
    model_calls_before = len(log_lines(stack, "model call: task=conversation "))

    # Typed, the owner is no sure presence and an act that names no thing the house knows is
    # read by the judge (review N6): the fake judge lets it through, as the real one would.
    reply = send_and_wait(
        owner,
        JUDGED_DO
        + steps(
            calls((f"t_{HOUSE}", {"do": "list_all"})),
            calls(("shelf_look", {"id": "r1", "where": {"state": "on"}, "contains": "switch."})),
            calls(*(act(thing) for thing in SIX)),
            {"say": "Six switched off."},
        ),
    )
    expect(reply_text(reply)).to_have_text("Six switched off.", timeout=T)

    # What the model was sent: four requests (more when a call was asked again on a loaded
    # machine), none with the house in it, none with more than a core of tools; nothing is kept
    # aside before the listing, and from the request after it on, it is an id and a shape.
    requests = seen(stack)
    assert len(requests) >= 4, requests
    for request in requests:
        assert request["biggest_message"] <= 20_000, requests
        assert request["tools"] <= 40, requests
    kept = [request["kept_aside"] for request in requests]
    assert kept[0] == [] and ["r1"] in kept, requests
    since = kept.index(["r1"])
    assert all(told == [] for told in kept[:since]), requests
    assert all(told == ["r1"] for told in kept[since:]), requests

    # What the pass really did, on the device.
    assert sorted(changed(stack)) == sorted(SIX)
    done = [f"t_{HOUSE} done -"] * 7
    assert sorted(actions_of(stack, reply)) == sorted([*done, "shelf_look done -"])

    # The six launches ran together: with every answer of the house 400 ms late, two of them
    # went on at the same time.
    runs = last_acts(stack, len(SIX))
    assert len(runs) == len(SIX)
    assert overlap(runs), runs

    # The times the measure needs are in the core's log.
    model_calls = len(log_lines(stack, "model call: task=conversation ")) - model_calls_before
    assert model_calls >= 4
    [ended] = log_lines(stack, f"turn ended: reply={reply_id(reply)} ")
    assert " status=complete " in ended and " kept_aside=1 " in ended


# --- 2. the listing is still there ----------------------------------------------------------------


def test_the_listing_is_still_there_at_the_next_request_with_its_age(household: Household):
    owner, stack = household.owner, household.stack
    assert isinstance(stack, GoingOutStack)
    fetched(stack, "fake-llm", "DELETE", "http://127.0.0.1:9000/seen")

    reply = send_and_wait(
        owner,
        steps(
            calls(("shelf_look", {"id": "r1", "where": {"id": "switch.terrace"}})),
            {"say": "Still there."},
        ),
    )
    expect(reply_text(reply)).to_have_text("Still there.", timeout=T)

    # The first request of the turn is told what is kept aside, by its id.
    requests = seen(stack)
    assert "r1" in requests[0]["kept_told"], requests
    # And the look still answers.
    assert actions_of(stack, reply) == ["shelf_look done -"]
    assert max(request["biggest_message"] for request in requests) <= 20_000


# --- 3. a ninth call waits for the next round -----------------------------------------------------


def test_a_ninth_call_waits_for_the_next_round(household: Household):
    owner, stack = household.owner, household.stack
    assert isinstance(stack, GoingOutStack)
    start_over(stack)

    reply = send_and_wait(
        owner,
        JUDGED_DO + steps(calls(*(act(thing) for thing in NINE)), {"say": "Eight switched off."}),
    )
    expect(reply_text(reply)).to_have_text("Eight switched off.", timeout=T)

    # Eight are done, in the order written; the ninth is refused, and nothing was sent for it.
    assert sorted(changed(stack)) == sorted(NINE[:8])
    made = actions_of(stack, reply)
    assert sorted(made) == sorted([*[f"t_{HOUSE} done -"] * 8, f"t_{HOUSE} invalid too_many"])
    assert made[-1] == f"t_{HOUSE} invalid too_many"


def test_the_page_never_shows_the_token(household: Household):
    """No reply of the module shows the token of the house system."""
    owner: Page = household.owner
    token = secrets_of(household).device_token
    assert token not in owner.locator("body").inner_text()
