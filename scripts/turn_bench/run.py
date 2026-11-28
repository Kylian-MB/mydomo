"""Measure a turn on a real model, before and after: the product built from a checkout, a fake
house system beside it, a series of passes, and what each one did.

    EVAL_API_KEY_FILE=<a file holding the key> uv run --no-sync python -m scripts.turn_bench.run \\
        --checkout <path> --label before|after --phrase "<words>" \\
        --expects <id>=<state>[,...] --passes N --level medium|small \\
        [--warm [--warm-phrase "<words>"]] [--pause-minutes M [--pause-passes K]] \\
        --out <file.jsonl>

It brings up the product **built from** ``--checkout`` (its own ``compose.yaml``), with
``compose.bench.yaml`` on top: the fake house of this branch (``tests/fakes/fake_device``: 1 800
things, each answer 400 ms late), in a Compose project named after the label. It reads only what
exists before this piece too (the page; the tables ``messages``, ``message_actions``,
``model_calls``, ``made_tool_launches``, ``made_tools`` and ``audit_log``, read only; the core's
log), so the same script measures the product as it was. Of a launch it keeps the tool's name,
the name of the operation its program began, and times: never an argument of a call.

The key of the model is read from the file ``EVAL_API_KEY_FILE`` names (one line: ``KEY=value``
or the key alone) and typed into the vault's own form: never an argument, never printed, never in
the environment of a command. ``EVAL_PROVIDER`` is the kind of key (``anthropic`` by default).
A ``.env`` of the checkout is not read: Compose is given the empty ``bench.env`` instead.

Each pass starts from the same state: the house is reset (six of its 64 switches on,
``START_ON``, the others off; a switch the pass is expected to switch on starts off and one it
is expected to switch off starts on, so that what is expected is always a change), a new person
is seeded and signs in (a new conversation, nothing said before), one message is sent, and the
script waits for the reply to settle. A result kept aside stays the ten minutes of an
installation; nothing of a pass reaches the next one, which is another person's conversation.
With ``--warm`` a pass is two turns of one conversation: the phrase is said (not measured), the
script puts the house back to its start (the same switches on again), then the words of
``--warm-phrase`` are said and that second turn is the one measured: what a request costs when
he already holds the listing. Those words are how he is told the house changed (« I put lights
back on, switch it all off »): the script does not change it behind his back. Without the
option the phrase itself is said again, and by what he knows nothing changed.
With ``--pause-minutes M`` it waits M minutes before a pass (above
five the provider's cache has gone) and marks the pass ``after_a_pause``: every pass of the run,
or only the last K with ``--pause-passes K``.

One JSON line per pass is added to ``--out`` (``measure.measured``), and the summary of the file
is printed at the end (``measure.report``). ``--dry-run`` starts nothing: it prints the commands
and the passes it would make. ``--keep`` leaves the stack up at the end, to look at it: the key
of the model then stays in the vault's volume of the Compose project ``domo-bench-<label>``
until the next run of that label, or until the command the script prints is run.

A development tool: never part of an installation, never in the usual suites. It spends money on
the key it is given.
"""

import argparse
import io
import json
import os
import re
import secrets
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, cast
from urllib.parse import urlencode

import httpx
from playwright.sync_api import Browser, Page, sync_playwright

from scripts.turn_bench import seed
from scripts.turn_bench.measure import (
    EVERY_SWITCH,
    Rows,
    expected_of,
    measured,
    read_passes,
    report,
    write_pass,
)

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
BENCH_COMPOSE: Final = Path(__file__).resolve().parent / "compose.bench.yaml"
FAKE_DEVICE: Final = REPO_ROOT / "tests" / "fakes" / "fake_device"
KEY_FILE_VARIABLE: Final = "EVAL_API_KEY_FILE"
PROVIDER_VARIABLE: Final = "EVAL_PROVIDER"
# An env file with no setting, given to Compose so that it never reads the checkout's ``.env``.
BENCH_ENV: Final = Path(__file__).resolve().parent / "bench.env"
DELAY_MS: Final = "400"
# The switches that are on when a pass starts, of the 64 of the fake house: six, spread over the
# rooms, the living room's off. "Switch everything off" is then six acts, which one answer holds.
START_ON: Final = (
    "switch.kitchen",
    "switch.hall",
    "switch.bedroom",
    "switch.terrace",
    "switch.r0007",
    "switch.r0031",
)
UP_TIMEOUT_S: Final = 1800.0
READY_TIMEOUT_S: Final = 120.0
# The services whose log holds the times of their own steps (``domo_common.timing``), which the
# measure's compose file asks them to show: the core's log is read for the turn's lines too.
TIMED_SERVICES: Final = ("core", "sandbox", "gatekeeper")
# How long a reply may take to settle (the product before this piece took a minute and more).
REPLY_TIMEOUT_MS: Final = 600_000
# How long the rows of a turn may take to be written once its reply is settled on the page.
SETTLED_WAIT_S: Final = 30.0
# The ports and the networks of the two projects, apart from every stack of the tests.
_PORTS: Final = {"before": ("18483", "18103"), "after": ("18484", "18104")}
_NETWORKS: Final = {
    "before": ("10.247.130", "10.247.131", "10.247.132", "10.247.133"),
    "after": ("10.247.134", "10.247.135", "10.247.136", "10.247.137"),
}


@dataclass(frozen=True)
class Asked:
    """What a run was asked on its command line."""

    checkout: Path
    label: str
    phrase: str
    expects: str
    passes: int
    level: str
    warm: bool
    warm_phrase: str | None
    pause_minutes: float
    pause_passes: int | None
    out: Path
    dry_run: bool
    keep: bool


@dataclass(frozen=True)
class Planned:
    """A pass to make: its place in the run, and whether it waits first."""

    index: int
    after_a_pause: bool


def arguments(argv: Sequence[str]) -> Asked:
    """The command line, read. No option takes the key."""
    parser = argparse.ArgumentParser(
        prog="python -m scripts.turn_bench.run",
        description="Measure a turn on a real model (the key: the file EVAL_API_KEY_FILE names).",
        allow_abbrev=False,
    )
    parser.add_argument("--checkout", required=True, type=Path)
    parser.add_argument("--label", required=True, choices=sorted(_PORTS))
    parser.add_argument("--phrase", required=True)
    parser.add_argument("--expects", required=True)
    parser.add_argument("--passes", required=True, type=int)
    parser.add_argument("--level", required=True, choices=["medium", "small"])
    parser.add_argument("--warm", action="store_true")
    parser.add_argument("--warm-phrase", default=None)
    parser.add_argument("--pause-minutes", type=float, default=0.0)
    parser.add_argument("--pause-passes", type=int, default=None)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--keep", action="store_true")
    given, unknown = parser.parse_known_args(list(argv))
    if unknown:
        # Never repeated: someone may have typed a key where no option takes one.
        parser.error(f"{len(unknown)} argument(s) not known (the key is never an argument)")
    if given.passes < 1:
        parser.error("--passes must be at least 1")
    if given.warm_phrase is not None and not given.warm:
        parser.error("--warm-phrase is the second turn of a --warm pass")
    if given.warm_phrase is not None and not given.warm_phrase.strip():
        parser.error("--warm-phrase takes words")
    if given.pause_passes is not None and not 0 <= given.pause_passes <= given.passes:
        parser.error("--pause-passes is between 0 and --passes")
    try:
        expected = expected_of(given.expects)
    except ValueError as error:
        parser.error(str(error))
    if expected.get(EVERY_SWITCH) == "on":
        parser.error("every switch on is not measured: no turn switches 58 things on")
    return Asked(
        checkout=given.checkout,
        label=given.label,
        phrase=given.phrase,
        expects=given.expects,
        passes=given.passes,
        level=given.level,
        warm=given.warm,
        warm_phrase=given.warm_phrase,
        pause_minutes=given.pause_minutes,
        pause_passes=given.pause_passes,
        out=given.out,
        dry_run=given.dry_run,
        keep=given.keep,
    )


def said_in(asked: Asked) -> list[str]:
    """What is said in a pass, turn by turn; the last turn is the one measured. A warm pass
    says the phrase, then (the house put back to its start in between) the words of
    ``--warm-phrase``, or the phrase again when none were given."""
    if not asked.warm:
        return [asked.phrase]
    return [asked.phrase, asked.phrase if asked.warm_phrase is None else asked.warm_phrase]


def planned(asked: Asked) -> list[Planned]:
    """The passes of the run, in order: those that wait first come last."""
    paused = 0
    if asked.pause_minutes > 0:
        paused = asked.passes if asked.pause_passes is None else asked.pause_passes
    return [Planned(index, index >= asked.passes - paused) for index in range(asked.passes)]


def off_at_start(switches: Sequence[str], expected: Mapping[str, str]) -> list[str]:
    """The switches of ``switches`` (every switch of the house, in its order) a pass starts
    with off: all but ``START_ON``; a switch the pass is expected to switch on starts off and
    one it is expected to switch off starts on, so that what is expected is always a change
    the house tells."""
    return [
        name
        for name in switches
        if expected.get(name) == "on" or (name not in START_ON and expected.get(name) != "off")
    ]


def reset_path(off: Sequence[str]) -> str:
    """The request that puts the fake house back, with the things of ``off`` off."""
    return "/house/reset" + ("?" + urlencode([("off", name) for name in off]) if off else "")


# The name of a setting, as a file of settings writes it before ``=``.
_SETTING_NAME: Final = re.compile(r"[A-Z][A-Z0-9_]*")


def key_of(environ: Mapping[str, str]) -> str:
    """The key of the model: the first line that is neither empty nor a comment of the file
    ``EVAL_API_KEY_FILE`` names, as ``KEY=value`` (a name in capitals, then the key) or the key
    alone. A key that holds ``=`` itself is kept whole. Never shown."""
    named = environ.get(KEY_FILE_VARIABLE)
    if not named:
        raise SystemExit(f"set {KEY_FILE_VARIABLE} to a file holding the key of the model")
    lines = [line.strip() for line in Path(named).read_text(encoding="utf-8").splitlines()]
    key = next((line for line in lines if line and not line.startswith("#")), "")
    name, equals, value = key.partition("=")
    if equals and value.strip() and _SETTING_NAME.fullmatch(name.strip()):
        key = value.strip()
    if not key:
        raise SystemExit(f"the file {KEY_FILE_VARIABLE} names holds no key")
    return key


def project_of(asked: Asked) -> str:
    return f"domo-bench-{asked.label}"


def compose_command(asked: Asked) -> list[str]:
    """``docker compose`` for the product of the checkout with the fake house on top. The
    checkout's own ``.env`` is never read (an installation's settings, maybe its secrets, are
    not the measure's): Compose is given ``bench.env``, which sets nothing."""
    checkout = asked.checkout.resolve()
    return [
        "docker",
        "compose",
        "-p",
        project_of(asked),
        "--project-directory",
        str(checkout),
        "--env-file",
        str(BENCH_ENV),
        "-f",
        str(checkout / "compose.yaml"),
        "-f",
        str(BENCH_COMPOSE),
    ]


def stack_environment(asked: Asked, *, device_token: str) -> dict[str, str]:
    """The environment of the docker commands: the runner's, minus what could override the
    stack's settings and minus where the key is, plus the settings of the run. Never the key."""
    https, http = _PORTS[asked.label]
    core, lan, speech, speech_egress = _NETWORKS[asked.label]
    kept = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith(("DOMO_", "FAKE_", "EVAL_", "BENCH_"))
    }
    return kept | {
        "DOMO_HTTPS_PORT": https,
        "DOMO_HTTP_PORT": http,
        "DOMO_SITE_ADDRESSES": "localhost",
        "DOMO_BIND_ADDRESS": "127.0.0.1",
        "TZ": "UTC",
        "DOMO_CORE_NET_PREFIX": core,
        "DOMO_LAN_NET_PREFIX": lan,
        "DOMO_SPEECH_NET_PREFIX": speech,
        "DOMO_SPEECH_EGRESS_NET_PREFIX": speech_egress,
        "BENCH_FAKE_DEVICE": str(FAKE_DEVICE),
        "FAKE_DEVICE_TOKEN": device_token,
        "FAKE_DEVICE_DELAY_MS": DELAY_MS,
    }


class Stack:
    """The running product of a run: its page, and the commands of its Compose project."""

    def __init__(self, asked: Asked, environment: Mapping[str, str]) -> None:
        self._command = compose_command(asked)
        self._environment = dict(environment)
        self._base_url = f"https://localhost:{_PORTS[asked.label][0]}"

    @property
    def base_url(self) -> str:
        return self._base_url

    def compose(self, *args: str, timeout: float = 120.0) -> seed.Done:
        done = subprocess.run(
            [*self._command, *args],
            env=self._environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        return seed.Done(done.returncode, done.stdout, done.stderr)

    def exec(self, service: str, command: Sequence[str], *, timeout: float = 120.0) -> seed.Done:
        return self.compose("exec", "-T", service, *command, timeout=timeout)

    def logs(self, service: str) -> str:
        done = self.compose("logs", "--no-color", "--no-log-prefix", service)
        if done.returncode != 0:
            raise RuntimeError(f"`docker compose logs {service}` failed")
        return done.stdout

    def up(self) -> None:
        self.down()
        started = self.compose("up", "--detach", "--build", "--wait", timeout=UP_TIMEOUT_S)
        if started.returncode != 0:
            raise RuntimeError(f"`docker compose up` failed:\n{started.stderr[-4000:]}")
        deadline = time.monotonic() + READY_TIMEOUT_S
        while True:
            try:
                if httpx.get(f"{self.base_url}/ca.crt", verify=False, timeout=5).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            if time.monotonic() > deadline:
                raise RuntimeError(f"the page at {self.base_url} did not answer")
            time.sleep(1)

    def down(self) -> None:
        self.compose("down", "--volumes", "--remove-orphans", timeout=300.0)

    def rows(self, query: str) -> list[dict[str, object]]:
        """What ``query`` selects, each row a JSON object (read only)."""
        whole = f"SELECT coalesce(json_agg(t), '[]'::json) FROM ({query}) t"
        done = self.exec(
            "db",
            ["psql", "--username=domo", "--dbname=domo", "--no-psqlrc", "--tuples-only",
             "--no-align", "--command", whole],
        )  # fmt: skip
        if done.returncode != 0:
            raise RuntimeError("a query of the measure failed")
        loaded = json.loads(done.stdout.strip() or "[]")
        found: list[dict[str, object]] = []
        if isinstance(loaded, list):
            for row in loaded:  # pyright: ignore[reportUnknownVariableType]
                if isinstance(row, dict):
                    found.append({str(key): value for key, value in row.items()})  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
        return found

    def house(self, method: str, path: str) -> object:
        """What the fake house answers, asked from inside its own container (it publishes no
        port; its token never leaves it)."""
        code = (
            "import os, sys, urllib.request as u\n"
            "headers = {'Authorization': 'Bearer ' + os.environ['FAKE_DEVICE_TOKEN']}\n"
            "data = None if sys.argv[1] == 'GET' else b''\n"
            "url = 'http://127.0.0.1:8000' + sys.argv[2]\n"
            "request = u.Request(url, method=sys.argv[1], headers=headers, data=data)\n"
            "opener = u.build_opener(u.ProxyHandler({}))\n"
            "sys.stdout.write(opener.open(request, timeout=30).read().decode())\n"
        )
        done = self.exec("device", ["python", "-c", code, method, path])
        if done.returncode != 0:
            raise RuntimeError(f"the fake house did not answer {method} {path}")
        return json.loads(done.stdout)


def _marks(stack: Stack) -> dict[str, int]:
    """How many lines the log of each timed service holds now: where a pass begins in them."""
    return {service: len(stack.logs(service).splitlines()) for service in TIMED_SERVICES}


def _rows_of(
    stack: Stack, person_id: str, log_before: int | Mapping[str, int], turn: int = 0
) -> Rows | None:
    """The rows of the turn that answers the message number ``turn`` (from 0) of ``person_id``,
    the last one they sent, once that turn is settled; ``None`` while it is not. ``log_before``:
    where the pass begins in the logs (``_marks``), or in the core's alone."""
    marks = {"core": log_before} if isinstance(log_before, int) else dict(log_before)
    asked = stack.rows(
        "SELECT extract(epoch FROM m.created_at) AS at FROM messages m "
        "JOIN conversations c ON c.id = m.conversation_id "
        f"WHERE c.person_id = '{person_id}' AND m.role = 'user' "
        f"ORDER BY m.created_at OFFSET {int(turn)} LIMIT 1"
    )
    if not asked:
        return None
    # Only what came after their message is the pass's: never a turn of his own before it.
    since = float(str(asked[0]["at"]))
    ended = stack.rows(
        "SELECT extract(epoch FROM ts) AS at FROM audit_log "
        f"WHERE action = 'chat.turn' AND actor = 'person:{person_id}' "
        f"AND extract(epoch FROM ts) >= {since} ORDER BY id LIMIT 1"
    )
    if not ended:
        return None
    calls = stack.rows(
        "SELECT task, extract(epoch FROM started_at) AS started, "
        "extract(epoch FROM settled_at) AS settled, input_tokens, output_tokens, "
        "cache_read_tokens, cache_write_tokens, cost_usd::text AS cost_usd FROM model_calls "
        f"WHERE person_id = '{person_id}' AND extract(epoch FROM started_at) >= {since} "
        "ORDER BY started_at"
    )
    actions = stack.rows(
        "SELECT a.tool_name AS tool, a.status, extract(epoch FROM a.created_at) AS at "
        "FROM message_actions a JOIN messages m ON m.id = a.message_id "
        "JOIN conversations c ON c.id = m.conversation_id "
        f"WHERE c.person_id = '{person_id}' AND extract(epoch FROM a.created_at) >= {since} "
        "ORDER BY a.created_at"
    )
    launches = stack.rows(
        "SELECT t.name AS tool, extract(epoch FROM l.at) AS at, l.seconds, l.status "
        "FROM made_tool_launches l JOIN made_tools t ON t.id = l.tool_id "
        f"WHERE extract(epoch FROM l.at) >= {since} ORDER BY l.at"
    )
    # The operation each program began, from the audit's own line: the tool and the name of
    # the operation, never what a call was given.
    begins = stack.rows(
        "SELECT details->>'tool' AS tool, details->'facts'->>'operation' AS operation, "
        "extract(epoch FROM ts) AS at FROM audit_log "
        "WHERE action = 'policy.decision' AND details->>'action_type' = 'program.begin' "
        f"AND extract(epoch FROM ts) >= {since} ORDER BY id"
    )
    # The words of the turn: the bench's own house and persons, nobody real.
    said = stack.rows(
        "SELECT m.content AS reply FROM messages m "
        "JOIN conversations c ON c.id = m.conversation_id "
        f"WHERE c.person_id = '{person_id}' AND m.role = 'assistant' "
        f"AND extract(epoch FROM m.created_at) >= {since} ORDER BY m.created_at LIMIT 1"
    )
    changed = stack.house("GET", "/house/changed")
    switches = stack.house("GET", "/house/states?kind=switch")
    states: dict[str, str] = {}
    if isinstance(switches, list):
        for thing in switches:  # pyright: ignore[reportUnknownVariableType]
            if isinstance(thing, dict):
                states[str(thing.get("id"))] = str(thing.get("state"))  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
    return Rows(
        asked_at=since,
        ended_at=float(str(ended[0]["at"])),
        calls=calls,
        actions=actions,
        launches=launches,
        changed=[str(name) for name in changed] if isinstance(changed, list) else [],  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
        switches=states,
        log="\n".join(stack.logs("core").splitlines()[marks.get("core", 0) :]),
        other_logs={
            service: "\n".join(stack.logs(service).splitlines()[before:])
            for service, before in marks.items()
            if service != "core"
        },
        begins=begins,
        reply=str(said[0].get("reply") or "") if said else None,
    )


def _sign_in(page: Page, stack: Stack, username: str, password: str) -> None:
    """Sign in as the person of the pass."""
    page.goto(stack.base_url + "/login")
    page.fill("[name=username]", username)
    page.fill("[name=password]", password)
    page.click("form[action='/login'] button[type=submit]")
    page.wait_for_url("**/chat", timeout=seed.PAGE_TIMEOUT_MS)
    # What opening the page may have made him write (an arrival) is over first.
    page.wait_for_timeout(3000)


def _say(page: Page, phrase: str) -> None:
    """Send ``phrase`` in the conversation of ``page`` and wait for the reply to settle."""
    replies = page.locator(".message.assistant")
    before = replies.count()
    page.fill("#chat-form [name=text]", phrase)
    page.click('#chat-form [data-action="send"]')
    page.wait_for_function(
        "before => document.querySelectorAll('.message.assistant').length > before",
        arg=before,
        timeout=REPLY_TIMEOUT_MS,
    )
    page.wait_for_function(
        "before => { const all = document.querySelectorAll('.message.assistant');"
        " return all[before].getAttribute('aria-busy') !== 'true'; }",
        arg=before,
        timeout=REPLY_TIMEOUT_MS,
    )


def switches_of(stack: Stack) -> list[str]:
    """The ids of the switches of the fake house, in its order."""
    things = stack.house("GET", "/house/states?kind=switch")
    found: list[str] = []
    if isinstance(things, list):
        for thing in things:  # pyright: ignore[reportUnknownVariableType]
            if isinstance(thing, dict):
                found.append(str(thing.get("id")))  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
    if not found:
        raise RuntimeError("the fake house told no switch")
    return found


def _settled(
    stack: Stack, person_id: str, log_before: Mapping[str, int], index: int, turn: int
) -> Rows:
    """The rows of the turn ``turn`` of the pass ``index``, waited for until it is settled."""
    deadline = time.monotonic() + SETTLED_WAIT_S
    rows = _rows_of(stack, person_id, log_before, turn)
    while rows is None and time.monotonic() < deadline:
        time.sleep(1)
        rows = _rows_of(stack, person_id, log_before, turn)
    if rows is None:
        raise RuntimeError(f"the turn of pass {index} was never settled")
    return rows


def _one_pass(
    browser: Browser,
    stack: Stack,
    asked: Asked,
    one: Planned,
    expected: Mapping[str, str],
    start: str,
) -> dict[str, object]:
    """One pass: the house at its start (``start``, the request that resets it), a new person,
    what ``said_in`` gives, and what the last turn did. Between two turns of a warm pass the
    house is put back to its start: the words of the second turn are what tells him so."""
    if one.after_a_pause:
        print(f"pass {one.index}: waiting {asked.pause_minutes} minutes first", flush=True)
        time.sleep(asked.pause_minutes * 60)
    stack.house("POST", start)
    password = secrets.token_urlsafe(18)
    person_id, username = seed.new_person(stack, one.index, password)
    log_before = _marks(stack)
    said = said_in(asked)
    turn = 0
    context = browser.new_context(ignore_https_errors=True, locale="en-US")
    try:
        page = context.new_page()
        _sign_in(page, stack, username, password)
        _say(page, said[0])
        for words in said[1:]:
            # The turn before is over and written; the house goes back to its start, and the
            # next words are said in the same conversation.
            _settled(stack, person_id, log_before, one.index, turn)
            stack.house("POST", start)
            log_before = _marks(stack)
            turn += 1
            _say(page, words)
    finally:
        context.close()
    rows = _settled(stack, person_id, log_before, one.index, turn)
    return measured(
        rows,
        expected,
        label=asked.label,
        phrase=asked.phrase,
        index=one.index,
        after_a_pause=one.after_a_pause,
        warm=asked.warm,
        warm_phrase=said[-1] if asked.warm else None,
        level=asked.level,
    )


def _measure(asked: Asked, key: str) -> None:
    """Bring the product up, set it up, make the passes, write each one."""
    device_token = "dt-" + secrets.token_hex(16)
    stack = Stack(asked, stack_environment(asked, device_token=device_token))
    expected = expected_of(asked.expects)
    stack.up()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                context = browser.new_context(ignore_https_errors=True, locale="en-US")
                seed.first_setup(
                    context.new_page(),
                    stack,
                    kind=os.environ.get(PROVIDER_VARIABLE, "anthropic"),
                    key=key,
                    password=secrets.token_urlsafe(18),
                )
                context.close()
                seeded = seed.seed_house(stack, level=asked.level)
                seed.give_the_token(stack, seeded["form"], device_token)
                start = reset_path(off_at_start(switches_of(stack), expected))
                for one in planned(asked):
                    found = _one_pass(browser, stack, asked, one, expected, start)
                    write_pass(asked.out, found)
                    print(
                        f"pass {one.index}: {found['turn_seconds']} s, "
                        f"{found['model_calls']} calls of the model, acted={found['acted']}, "
                        f"right={found['right']}, {found['usd']} $",
                        flush=True,
                    )
            finally:
                browser.close()
    finally:
        if asked.keep:
            print(kept_notice(asked), flush=True)
        else:
            stack.down()


def kept_notice(asked: Asked) -> str:
    """What ``--keep`` leaves behind, said plainly, with the command that removes it."""
    down = " ".join([*compose_command(asked), "down", "--volumes", "--remove-orphans"])
    return (
        f"--keep: the stack of the project {project_of(asked)} is still up, and the key of the "
        "model is still in its vault's volume. It stays there until the next run with this "
        f"label, or until you run:\n  {down}"
    )


def main(argv: Sequence[str] | None = None) -> int:
    asked = arguments(sys.argv[1:] if argv is None else argv)
    out: object = sys.stdout
    if isinstance(out, io.TextIOWrapper):
        # A console that cannot show a letter of the phrase must not stop a run.
        cast(io.TextIOWrapper, out).reconfigure(errors="replace")
    if asked.dry_run:
        command = compose_command(asked)
        print("would run:", " ".join([*command, "up", "--detach", "--build", "--wait"]))
        print(f"level: {asked.level}; out: {asked.out}")
        words = said_in(asked)
        said = f"« {asked.phrase} » said once"
        if asked.warm:
            said = (
                f"« {words[0]} » said first, not measured, the house put back to its start, "
                f"then « {words[-1]} », measured"
            )
        for one in planned(asked):
            when = f"after {asked.pause_minutes} minutes" if one.after_a_pause else "at once"
            print(f"pass {one.index}: {said}, {when}, expecting {asked.expects}")
        if asked.keep:
            print(kept_notice(asked))
        return 0
    key = key_of(os.environ)
    _measure(asked, key)
    print(report(read_passes(asked.out)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
