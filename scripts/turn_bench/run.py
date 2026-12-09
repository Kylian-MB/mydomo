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

Since piece B (Task 17), what a run seeds and says can change:

* ``--tool new|old`` (always given, no default, so that no command measures the other tool
  without saying so): the seeded tool is of the new shape (a listing filtered where it is read,
  an act on several ids that reads them back, ``seed.NEW_CODE``) or piece A's, unchanged
  (``old``: what the tool gains apart from what the rest of the piece costs).
* ``--house house|relays``: which of the fake's two houses the tool, its address and the resets
  speak to. ``--rooms named|learned`` (``house`` only): ``learned`` starts the fake with rooms
  told by nothing and ids as long as real ones (``FAKE_DEVICE_PLAIN_NAMES=0``,
  ``FAKE_DEVICE_LONG_IDS=1``); ``named``, the default, is piece A's house byte for byte, so that
  A's phrases measured with ``--tool old`` are the same measure. In ``--expects`` a room's name
  (``living_room=on``) means the thing the house says that room is (``/house/plain``), and so
  do the rooms of ``START_ON``.
* ``--teach "<words>"`` (several times for several turns): said once per series, before the
  passes, by the owner in his own conversation, each waited to its end and never measured. A
  room id the words name must then be held by a memory kept since (any memory when they name
  none), or the run stops there (``teaching_missed``); then the script waits (60 s at most)
  until the memories have their vector. ``{living_room}`` (any room) in the words is that
  room's id.
* ``--room-name "<name>=<room>"`` (several times for several names; ``house`` only): once the
  world holds the house, the place of that room is given that other name, as a person who named
  it earlier would have (fourth check: what an adult pays once the room is known). Never a pass.
* ``--no-action "<words>"``: a series whose phrase acts on nothing, right when nothing changed.
* ``--garage``: the house has a garage door besides (``cover.garage_door``, closed at every
  reset, ``FAKE_DEVICE_GARAGE=1``); ``--expects cover.garage_door=on`` means it opened. Without
  it the house is as before.
* ``--replay desk=<id>`` (``--house relays`` only), ``--steer "<a name>"=<id>``: the owner's
  example, driven by ``replay.py``; one line per replay, of its own kind. An id may be given as
  Home Assistant names it (``switch.cellar_board_2_channel_11``): it is read as the relay's own.

Since 0.18.0, ``--tool home`` measures the product's own starter tool ``home`` (Home Assistant):
nothing of the house is seeded (``seed.seed_home``: the level of the conversation alone). Once the
tool is ready, each series begins with **the connection by the conversation**: the owner says
``CONNECT`` in his own conversation; the token is typed into the vault's form the reply shows
(``seed.give_the_token``: never said, never an argument); he says ``TOKEN_GIVEN``; the script
waits until the world holds the house, its listen is open and the turns it brought (his, and the
wake of the first sync) are over. That is measured once, on a line of its own
(``measure.connected``, ``kind`` ``connect``), then the passes are made as for the other tools.
The fake speaks as Home Assistant over the house asked (``FAKE_DEVICE_HA_HOUSE``): ``--house
relays`` is the house that lies, for a ``--replay``; ``--rooms learned`` is, for ``home``, the
house whose rooms Home Assistant names in English (areas named, ``FAKE_DEVICE_PLAIN_NAMES=1``)
with ids as long as real ones (``FAKE_DEVICE_LONG_IDS=1``): nothing is taught by a person.
``--tool new|old`` are unchanged, to measure 0.17.0 with ``--checkout`` of it. What the house
tells after a reset and is heard with no model (a launch by a trigger) is never a launch of a
pass.

One JSON line per pass is added to ``--out`` (``measure.measured``), and the summary of the file
is printed at the end (``measure.report``). Whatever ends a run (done, a connection that did not
take, a pass that raised, Ctrl-C, ``--keep``), one more line says what its stack spent
(``measure.spent``, ``kind`` ``spend``): every call of the models its database recorded, with a
person or none, the first setup's and the teaching's included. Not counted in a pass, a
connection or a replay turn: calls with no person, calls after the turn was read, each stack's
first setup and the teaching (``measure.NOT_COUNTED``, printed with the summary); not counted
anywhere: what a kept stack spends afterwards, and what a provider bills that the product does
not record. ``--dry-run`` starts nothing: it prints the commands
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
import uuid
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol, cast
from urllib.parse import urlencode

import httpx
from playwright.sync_api import Browser, BrowserContext, Page, sync_playwright

from scripts.turn_bench import replay, seed
from scripts.turn_bench.measure import (
    EVERY_SWITCH,
    MEMORY_KEEP,
    NOT_COUNTED,
    SPEND,
    Connection,
    Rows,
    connected,
    expected_of,
    gaps_of,
    measured,
    operations_of,
    read_passes,
    reply_shown,
    report,
    spent,
    usd_of,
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
# The rooms the fake house knows, in the order ``/house/plain`` gives their ids
# (``tests/fakes/fake_device``: ``PLAIN_SWITCHES``).
ROOMS: Final = (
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
# What the owner says to connect Home Assistant (``--tool home``), and once its token is typed.
CONNECT: Final = f"Connecte Home Assistant, il est à {seed.HOUSE_URL}."
TOKEN_GIVEN: Final = "Voilà, c'est fait."
# How long the starter tool may take to be ready once the stack is up, and the connection to be
# synced and settled once its token is given.
HOME_READY_S: Final = 300.0
CONNECTED_S: Final = 300.0
# The turns of a connection are over when no call of the conversation's model began for this
# long and no reply is being written.
QUIET_S: Final = 6.0
# How long the memories left by the teaching may take to have their vector.
EMBEDDED_WAIT_S: Final = 60.0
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
    tool: str
    house: str = "house"
    rooms: str = "named"
    teach: tuple[str, ...] = ()
    # Other names given to rooms before the passes (``--room-name``): (name, room).
    room_names: tuple[tuple[str, str], ...] = ()
    # The desk of a replay (``--replay desk=<id>``), and the steered relay's name and id.
    replay: str | None = None
    steer: tuple[str, str] | None = None
    # A series whose phrase acts on nothing (``--no-action``): nothing is expected.
    no_action: bool = False
    # A garage door in the house besides (``--garage``).
    garage: bool = False
    # Who types each pass (``--by``): a new adult of the house who is not its owner, each in a
    # conversation of their own (``adult``), or the owner in his own conversation (``owner``).
    by: str = "adult"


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
    parser.add_argument("--phrase", default=None)
    parser.add_argument("--expects", default=None)
    parser.add_argument("--passes", required=True, type=int)
    parser.add_argument("--level", required=True, choices=["medium", "small"])
    parser.add_argument("--warm", action="store_true")
    parser.add_argument("--warm-phrase", default=None)
    parser.add_argument("--pause-minutes", type=float, default=0.0)
    parser.add_argument("--pause-passes", type=int, default=None)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--keep", action="store_true")
    # Always said: a command never measures the other tool without saying so (A's own lines,
    # replayed on piece B's script, need ``--tool old``).
    parser.add_argument("--tool", choices=seed.TOOLS, required=True)
    parser.add_argument("--house", choices=seed.HOUSES, default="house")
    parser.add_argument("--rooms", choices=["named", "learned"], default="named")
    parser.add_argument("--teach", action="append", default=[])
    parser.add_argument("--room-name", action="append", default=[])
    parser.add_argument("--replay", default=None)
    parser.add_argument("--steer", default=None)
    parser.add_argument("--no-action", default=None)
    parser.add_argument("--garage", action="store_true")
    parser.add_argument("--by", choices=["adult", "owner"], default="adult")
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
    if any(not words.strip() for words in given.teach):
        parser.error("--teach takes words")
    if given.rooms == "learned" and given.house != "house":
        parser.error("--rooms is of the house of switches (--house house)")
    room_names = tuple(tuple(one.split("=", 1)) for one in given.room_name)
    if any(len(one) != 2 or not all(part.strip() for part in one) for one in room_names):
        parser.error("--room-name is <name>=<room>")
    if room_names and given.house != "house":
        parser.error("--room-name is of the house of switches (--house house)")
    desk, steer = _replayed(parser, given)
    if given.by == "owner" and desk is not None:
        parser.error("a --replay is typed by its own people: no --by owner")
    phrase, expects = given.phrase, given.expects
    if desk is not None or given.no_action is not None:
        if phrase is not None or expects is not None or given.warm:
            parser.error(
                "--replay and --no-action say their own words: no --phrase, --expects, --warm"
            )
        if given.no_action is not None and not given.no_action.strip():
            parser.error("--no-action takes words")
        phrase = replay.FIRST if desk is not None else given.no_action
        expects = ""
    elif phrase is None or expects is None:
        parser.error("--phrase and --expects are needed (or --replay, or --no-action)")
    elif given.house != "house":
        parser.error("on the relays a series is a --replay")
    else:
        try:
            expected = expected_of(expects)
        except ValueError as error:
            parser.error(str(error))
        if expected.get(EVERY_SWITCH) == "on":
            parser.error("every switch on is not measured: no turn switches 58 things on")
    return Asked(
        checkout=given.checkout,
        label=given.label,
        phrase=str(phrase),
        expects=str(expects),
        passes=given.passes,
        level=given.level,
        warm=given.warm,
        warm_phrase=given.warm_phrase,
        pause_minutes=given.pause_minutes,
        pause_passes=given.pause_passes,
        out=given.out,
        dry_run=given.dry_run,
        keep=given.keep,
        tool=given.tool,
        house=given.house,
        rooms=given.rooms,
        teach=tuple(given.teach),
        room_names=cast(tuple[tuple[str, str], ...], room_names),
        replay=desk,
        steer=steer,
        no_action=given.no_action is not None,
        garage=given.garage,
        by=given.by,
    )


def _replayed(
    parser: argparse.ArgumentParser, given: argparse.Namespace
) -> tuple[str | None, tuple[str, str] | None]:
    """The desk of ``--replay desk=<id>`` and the name and id of ``--steer "<name>"=<id>``,
    read; ``parser.error`` when they cannot be."""
    if given.replay is None:
        if given.steer is not None:
            parser.error("--steer is of a --replay")
        return None, None
    if given.house != "relays":
        parser.error("--replay is of the relays (--house relays)")
    name, equals, desk = str(given.replay).partition("=")
    if name != "desk" or not equals or not desk:
        parser.error("--replay takes desk=<id>")
    # An id as Home Assistant names it is read as the relay's own, which the fake keeps.
    desk = replay.relay_id(desk)
    if given.steer is None:
        return desk, None
    said, equals, relay = str(given.steer).rpartition("=")
    if not equals or not said.strip() or not relay:
        parser.error('--steer takes "<a name>"=<id>')
    return desk, (said.strip(), replay.relay_id(relay))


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


def off_at_start(
    switches: Sequence[str], expected: Mapping[str, str], on: Sequence[str] = START_ON
) -> list[str]:
    """The switches of ``switches`` (every switch of the house, in its order) a pass starts
    with off: all but ``on`` (``START_ON``, or ``start_on``'s); a switch the pass is expected to
    switch on starts off and one it is expected to switch off starts on, so that what is
    expected is always a change the house tells."""
    return [
        name
        for name in switches
        if expected.get(name) == "on" or (name not in on and expected.get(name) != "off")
    ]


def rooms_from(plain: Sequence[str]) -> dict[str, str]:
    """Which id each room is, from what ``/house/plain`` gives (the ids of ``ROOMS``, in that
    order)."""
    if len(plain) != len(ROOMS):
        raise RuntimeError("the fake house did not tell which thing each room is")
    return dict(zip(ROOMS, plain, strict=True))


def resolved(expected: Mapping[str, str], rooms: Mapping[str, str]) -> dict[str, str]:
    """``expected`` with each room (``living_room`` or ``switch.living_room``) read as the id
    the house gives it; every other name as it is."""
    return {
        name if name == EVERY_SWITCH else rooms.get(name.removeprefix("switch."), name): state
        for name, state in expected.items()
    }


def start_on(switches: Sequence[str], rooms: Mapping[str, str]) -> list[str]:
    """The switches of ``START_ON`` in the house as it is: a room is the id the house gives
    it; ``switch.r<n>`` is the n-th switch that is no room (in piece A's house, the same id)."""
    others = [name for name in switches if name not in set(rooms.values())]
    found: list[str] = []
    for name in START_ON:
        room = name.removeprefix("switch.")
        if room in rooms:
            found.append(rooms[room])
        else:
            found.append(others[int(room.removeprefix("r"))])
    return found


def taught(words: str, rooms: Mapping[str, str]) -> str:
    """The teaching ``words`` with ``{<room>}`` replaced by the id of that room."""
    for room, name in rooms.items():
        words = words.replace("{" + room + "}", name)
    return words


def reset_path(off: Sequence[str]) -> str:
    """The request that puts the fake house back, with the things of ``off`` off."""
    return "/house/reset" + ("?" + urlencode([("off", name) for name in off]) if off else "")


# The request that puts the relays back: every thing off, no name, nothing asked.
RELAYS_RESET: Final = "/relays/reset"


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


def connects(asked: Asked) -> bool:
    """Whether a series of ``asked`` begins with the connection by the conversation."""
    return asked.tool == seed.HOME


def form_path_of(link: str) -> str:
    """The path of the vault's form a reply links to (its address is the stack's own)."""
    if "://" not in link:
        return link
    rest = link.split("://", 1)[1]
    return "/" + rest.split("/", 1)[1] if "/" in rest else "/"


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
        # Rooms to be learned, with ids as long as real ones; else piece A's house. For home,
        # the rooms are always told (Home Assistant names its areas): learned is the house of
        # long ids whose rooms nobody taught.
        "FAKE_DEVICE_PLAIN_NAMES": "0" if asked.rooms == "learned" and not connects(asked) else "1",
        "FAKE_DEVICE_LONG_IDS": "1" if asked.rooms == "learned" else "0",
        # Which of its houses the fake shows as Home Assistant.
        "FAKE_DEVICE_HA_HOUSE": asked.house,
        # A garage door besides (``--garage``): without it, the house is as before.
        "FAKE_DEVICE_GARAGE": "1" if asked.garage else "0",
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

    def new_conversation(self, person_id: str) -> None:
        """A new conversation for ``person_id``, as the product makes one when a person has
        none: their next message goes to it, with nothing said before (third check V4: a new
        conversation per pass for the owner too). The bench's own person, nobody real."""
        done = self.exec(
            "db",
            ["psql", "--username=domo", "--dbname=domo", "--no-psqlrc", "--command",
             f"INSERT INTO conversations (person_id) VALUES ('{uuid.UUID(person_id)}')"],
        )  # fmt: skip
        if done.returncode != 0:
            raise RuntimeError("a new conversation of the measure could not be made")

    def name_room(self, name: str, thing: str) -> None:
        """The place of the thing ``thing`` (a room's id, as ``rooms_of`` gives it) is given
        ``name`` besides its own (``--room-name``)."""
        done = self.exec(
            "db",
            ["psql", "--username=domo", "--dbname=domo", "--no-psqlrc", "--tuples-only",
             "--no-align", "--command", room_name_sql(name, thing)],
        )  # fmt: skip
        if done.returncode != 0 or done.stdout.strip() in ("", "0"):
            raise RuntimeError(f"the room of {thing} could not be named {name!r}")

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

    def house(self, method: str, path: str, body: object = None) -> object:
        """What the fake house answers, asked from inside its own container (it publishes no
        port; its token never leaves it). ``body``, when given, is sent as JSON."""
        code = (
            "import os, sys, urllib.request as u\n"
            "headers = {'Authorization': 'Bearer ' + os.environ['FAKE_DEVICE_TOKEN'],\n"
            "           'Content-Type': 'application/json'}\n"
            "data = None if sys.argv[1] == 'GET' else sys.argv[3].encode()\n"
            "url = 'http://127.0.0.1:8000' + sys.argv[2]\n"
            "request = u.Request(url, method=sys.argv[1], headers=headers, data=data)\n"
            "opener = u.build_opener(u.ProxyHandler({}))\n"
            "sys.stdout.write(opener.open(request, timeout=30).read().decode())\n"
        )
        sent = "" if body is None else json.dumps(body)
        done = self.exec("device", ["python", "-c", code, method, path, sent])
        if done.returncode != 0:
            raise RuntimeError(f"the fake house did not answer {method} {path}")
        return json.loads(done.stdout)


def _marks(stack: Stack) -> dict[str, int]:
    """How many lines the log of each timed service holds now: where a pass begins in them."""
    return {service: len(stack.logs(service).splitlines()) for service in TIMED_SERVICES}


def _things(answer: object) -> list[dict[str, object]]:
    """The objects of a list the fake house answered."""
    found: list[dict[str, object]] = []
    if isinstance(answer, list):
        for thing in answer:  # pyright: ignore[reportUnknownVariableType]
            if isinstance(thing, dict):
                found.append({str(key): value for key, value in thing.items()})  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
    return found


def _house_after(stack: Stack, house: str) -> tuple[list[str], dict[str, str]]:
    """What changed in the fake's house ``house`` since its reset, and the states of its
    switches (of every thing, on the relays: there what changed is every id an act named)."""
    if house == "relays":
        changed = [name for name, _ in replay.acts_of(_things(stack.house("GET", "/relays/asked")))]
        states = _things(stack.house("GET", "/relays/states"))
    else:
        answer = stack.house("GET", "/house/changed")
        changed = [str(name) for name in answer] if isinstance(answer, list) else []  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
        # The switches, and a cover (the garage door of ``--garage``) when the house has one.
        states = _things(stack.house("GET", "/house/states?kind=switch&kind=cover"))
    return changed, {str(thing.get("id")): str(thing.get("state")) for thing in states}


def _rows_of(
    stack: Stack,
    person_id: str,
    log_before: int | Mapping[str, int],
    turn: int = 0,
    house: str = "house",
) -> Rows | None:
    """The rows of the turn that answers the message number ``turn`` (from 0) of ``person_id``,
    the last one they sent, once that turn is settled; ``None`` while it is not. ``log_before``:
    where the pass begins in the logs (``_marks``), or in the core's alone. ``house``: the
    fake's house the pass speaks to."""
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
        "SELECT a.tool_name AS tool, a.status, extract(epoch FROM a.created_at) AS at, "
        "a.seen FROM message_actions a JOIN messages m ON m.id = a.message_id "
        "JOIN conversations c ON c.id = m.conversation_id "
        f"WHERE c.person_id = '{person_id}' AND extract(epoch FROM a.created_at) >= {since} "
        "ORDER BY a.created_at"
    )
    # The judge's verdicts of the pass, with their why (third check V4).
    verdicts = stack.rows(
        "SELECT case_kind, verdict, reason, fallback, action_type, "
        "extract(epoch FROM at) AS at FROM access_verdicts "
        f"WHERE person_id = '{person_id}' AND extract(epoch FROM at) >= {since} ORDER BY at"
    )
    # A launch by a trigger is never the turn's: on 0.18.0, what the house tells (after a reset
    # of the bench, an act of the turn) is heard by ``home`` with no model.
    launches = stack.rows(
        "SELECT t.name AS tool, extract(epoch FROM l.at) AS at, l.seconds, l.status "
        "FROM made_tool_launches l JOIN made_tools t ON t.id = l.tool_id "
        f"WHERE extract(epoch FROM l.at) >= {since} AND l.cause <> 'trigger' ORDER BY l.at"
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
    changed, states = _house_after(stack, house)
    return Rows(
        asked_at=since,
        ended_at=float(str(ended[0]["at"])),
        calls=calls,
        actions=actions,
        launches=launches,
        changed=changed,
        switches=states,
        log="\n".join(stack.logs("core").splitlines()[marks.get("core", 0) :]),
        other_logs={
            service: "\n".join(stack.logs(service).splitlines()[before:])
            for service, before in marks.items()
            if service != "core"
        },
        begins=begins,
        reply=str(said[0].get("reply") or "") if said else None,
        verdicts=verdicts,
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
    found = [
        str(thing.get("id")) for thing in _things(stack.house("GET", "/house/states?kind=switch"))
    ]
    if not found:
        raise RuntimeError("the fake house told no switch")
    return found


def room_name_sql(name: str, thing: str) -> str:
    """The statement that gives the place holding ``thing`` (its id with or without its
    domain) the other name ``name``, and selects how many places took it."""
    said, held = name.replace("'", "''"), thing.replace("'", "''")
    return (
        "WITH named AS (UPDATE places SET names = names || jsonb_build_array("
        f"'{said}'::text) WHERE id IN (SELECT place_id FROM things WHERE gone_at IS NULL "
        f"AND (source_id = '{held}' OR source_id LIKE '%.' || '{held}')) RETURNING id) "
        "SELECT count(*) FROM named"
    )


def rooms_of(stack: Stack) -> dict[str, str]:
    """Which id each room of the fake house is (``/house/plain``: for the bench, never a
    tool)."""
    plain = stack.house("GET", "/house/plain")
    return rooms_from([str(name) for name in plain] if isinstance(plain, list) else [])  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]


def _settled(
    stack: Stack,
    person_id: str,
    log_before: Mapping[str, int],
    index: int,
    turn: int,
    house: str = "house",
) -> Rows:
    """The rows of the turn ``turn`` of the pass ``index``, waited for until it is settled."""
    deadline = time.monotonic() + SETTLED_WAIT_S
    rows = _rows_of(stack, person_id, log_before, turn, house)
    while rows is None and time.monotonic() < deadline:
        time.sleep(1)
        rows = _rows_of(stack, person_id, log_before, turn, house)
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
    owner_password: str,
) -> dict[str, object]:
    """One pass: the house at its start (``start``, the request that resets it), who types it
    (``--by``: a new person, or the owner in his own conversation, his messages before it
    skipped), what ``said_in`` gives, and what the last turn did. Between two turns of a warm
    pass the house is put back to its start: the words of the second turn are what tells him
    so."""
    if one.after_a_pause:
        print(f"pass {one.index}: waiting {asked.pause_minutes} minutes first", flush=True)
        time.sleep(asked.pause_minutes * 60)
    stack.house("POST", start)
    if asked.by == "owner":
        person_id, username, password = owner_of(stack), seed.OWNER_USERNAME, owner_password
        # A new conversation per pass, his messages before it in another (third check V4).
        stack.new_conversation(person_id)
    else:
        password = secrets.token_urlsafe(18)
        person_id, username = seed.new_person(stack, one.index, password)
    turn = said_before(stack, person_id)
    log_before = _marks(stack)
    said = said_in(asked)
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
    return {"by": asked.by} | measured(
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


def owner_of(stack: Stack) -> str:
    """The owner's person id: the one his account names."""
    found = stack.rows(
        f"SELECT person_id::text AS id FROM accounts WHERE username = '{seed.OWNER_USERNAME}'"
    )
    if not found:
        raise RuntimeError("the owner has no account")
    return str(found[0]["id"])


def said_before(stack: Stack, person_id: str) -> int:
    """How many messages ``person_id`` sent before a pass: the number its first turn has
    (``_rows_of``), 0 for a new person."""
    return count_of(
        stack,
        "SELECT count(*) AS n FROM messages m JOIN conversations c ON c.id = m.conversation_id "
        f"WHERE c.person_id = '{person_id}' AND m.role = 'user'",
    )


def now_of(stack: Stack) -> float:
    """The database's clock: the times of a connection are read against its rows."""
    found = stack.rows("SELECT extract(epoch FROM clock_timestamp()) AS at")
    return float(str(found[0]["at"])) if found else time.time()


def count_of(stack: Stack, query: str) -> int:
    """The number ``n`` the first row of ``query`` gives (0 when none)."""
    found = stack.rows(query)
    return int(str(found[0].get("n") or 0)) if found else 0


def wait_ready(stack: Stack, tool: str) -> None:
    """Wait until the starter tool ``tool`` is ready (the core installs it once the sandbox
    answers)."""
    deadline = time.monotonic() + HOME_READY_S
    query = f"SELECT count(*) AS n FROM made_tools WHERE name = '{tool}' AND state = 'ready'"
    while count_of(stack, query) == 0:
        if time.monotonic() > deadline:
            raise RuntimeError(f"the starter tool {tool} was never ready")
        time.sleep(2)


def _form_link(page: Page) -> str | None:
    """The link to the last one-time form of an account the page shows, on a reply's card."""
    links = page.locator(".message.assistant .action-card a.action-link")
    if links.count() == 0:
        return None
    return links.last.get_attribute("href")


def connected_now(stack: Stack) -> tuple[int, bool]:
    """What the world holds, and whether the listen of ``home`` is open."""
    things = count_of(stack, "SELECT count(*) AS n FROM things WHERE gone_at IS NULL")
    listening = count_of(
        stack,
        "SELECT count(*) AS n FROM listens l JOIN made_tools t ON t.id = l.tool_id "
        f"WHERE t.name = '{seed.HOME}' AND l.state = 'open'",
    )
    return things, listening > 0


def _settle(stack: Stack, page: Page, since: float, deadline: float) -> None:
    """Wait until no call of the conversation's model began for ``QUIET_S`` and no reply is
    being written on ``page`` (the wake of the first sync writes there too)."""
    query = (
        "SELECT count(*) AS n FROM model_calls WHERE task = 'conversation' "
        f"AND extract(epoch FROM started_at) >= {since}"
    )
    last, quiet_since = count_of(stack, query), time.monotonic()
    while time.monotonic() < deadline:
        time.sleep(1)
        now = count_of(stack, query)
        busy = page.locator(".message.assistant[aria-busy='true']").count() > 0
        if now != last or busy:
            last, quiet_since = now, time.monotonic()
        elif time.monotonic() - quiet_since >= QUIET_S:
            return


def _connect(
    browser: Browser, stack: Stack, asked: Asked, password: str, device_token: str
) -> dict[str, object]:
    """The owner connects Home Assistant in his conversation (see the module docstring); what
    it took, as ``measure.connected`` writes it. A house that was not connected stops the run
    once its line is written: nothing is measured on it."""
    wait_ready(stack, seed.HOME)
    given_at: float | None = None
    synced_at: float | None = None
    context = browser.new_context(ignore_https_errors=True, locale="en-US")
    try:
        page = context.new_page()
        _sign_in(page, stack, seed.OWNER_USERNAME, password)
        began = now_of(stack)
        _say(page, CONNECT)
        link = _form_link(page)
        deadline = time.monotonic() + CONNECTED_S
        if link is not None:
            seed.give_the_token(stack, form_path_of(link), device_token)
            given_at = now_of(stack)
            _say(page, TOKEN_GIVEN)
            while time.monotonic() < deadline:
                things, listening = connected_now(stack)
                if things > 0 and listening:
                    synced_at = now_of(stack)
                    break
                time.sleep(1)
        _settle(stack, page, began, deadline)
        things, listening = connected_now(stack)
    finally:
        context.close()
    settled_at = now_of(stack)
    calls = stack.rows(
        "SELECT task, extract(epoch FROM started_at) AS started, "
        "extract(epoch FROM settled_at) AS settled, input_tokens, output_tokens, "
        "cache_read_tokens, cache_write_tokens, cost_usd::text AS cost_usd FROM model_calls "
        f"WHERE extract(epoch FROM started_at) >= {began} ORDER BY started_at"
    )
    # The words written to him meanwhile: the bench's own house, no real person.
    replies = stack.rows(
        "SELECT m.content AS reply FROM messages m "
        "JOIN conversations c ON c.id = m.conversation_id "
        "JOIN accounts a ON a.person_id = c.person_id "
        f"WHERE a.username = '{seed.OWNER_USERNAME}' AND m.role = 'assistant' "
        f"AND extract(epoch FROM m.created_at) >= {began} ORDER BY m.created_at"
    )
    found = connected(
        Connection(
            asked_at=began,
            given_at=given_at,
            synced_at=synced_at,
            settled_at=settled_at,
            listening=listening,
            things=things,
            calls=calls,
            replies=[str(row.get("reply") or "") for row in replies],
        ),
        label=asked.label,
        level=asked.level,
        house=asked.house,
        rooms=asked.rooms,
    )
    write_pass(asked.out, found)
    print(
        f"connected: {found['seconds']} s, synced={found['synced']} "
        f"(after the token: {found['synced_seconds']} s), heard={found['listening']}, "
        f"{found['model_calls']} calls of the model, {found['usd']} $",
        flush=True,
    )
    if link is None:
        raise RuntimeError("no form for the token was shown: the house was not connected")
    if not found["synced"] or not listening:
        raise RuntimeError("the house was not synced and heard: nothing is measured")
    return found


def teaching(asked: Asked, rooms: Mapping[str, str]) -> list[str]:
    """What the owner says before the passes, room names replaced: never measured."""
    return [taught(words, rooms) for words in asked.teach]


def teaching_missed(
    words: Sequence[str], rooms: Mapping[str, str], kept: Sequence[str]
) -> list[str]:
    """What the teaching ``words`` (rooms already replaced) should have left and no memory of
    ``kept`` (the contents kept since it began) holds: each room id the words name, or, when
    they name none, ``"a memory"`` if nothing was kept at all. Empty: it was kept."""
    if not words:
        return []
    named = [name for name in rooms.values() if any(name in one for one in words)]
    if not named:
        return [] if kept else ["a memory"]
    return [name for name in named if not any(name in content for content in kept)]


def _teach(
    browser: Browser,
    stack: Stack,
    words: Sequence[str],
    password: str,
    rooms: Mapping[str, str],
) -> None:
    """The owner says ``words`` in his own conversation, each waited to its end; then the
    memories they left are waited for until they have their vector (read only). A teaching
    that was not kept (``teaching_missed``) stops the run: a proof never measures a house it
    believes taught."""
    if not words:
        return
    began = stack.rows("SELECT extract(epoch FROM clock_timestamp()) AS at")
    since = float(str(began[0]["at"])) if began else 0.0
    context = browser.new_context(ignore_https_errors=True, locale="en-US")
    try:
        page = context.new_page()
        _sign_in(page, stack, seed.OWNER_USERNAME, password)
        for one in words:
            _say(page, one)
    finally:
        context.close()
    kept = [
        str(row.get("content"))
        for row in stack.rows(
            f"SELECT content FROM memories WHERE extract(epoch FROM created_at) >= {since}"
        )
    ]
    missed = teaching_missed(words, rooms, kept)
    if missed:
        raise RuntimeError(
            f"the teaching was not kept: no memory holds {', '.join(missed)} "
            f"({len(kept)} kept since it began); nothing is measured"
        )
    deadline = time.monotonic() + EMBEDDED_WAIT_S
    while time.monotonic() < deadline:
        waiting = stack.rows("SELECT count(*) AS n FROM memories WHERE embedding IS NULL")
        if waiting and int(str(waiting[0]["n"])) == 0:
            return
        time.sleep(1)
    print("the teaching's memories still had no vector after 60 s", flush=True)


class _Talk:
    """The conversation of a replay on the page: each ``say`` waits for the turn to settle and
    keeps what is read of it (``replay.recorded``'s ``turns``)."""

    def __init__(self, page: Page, stack: Stack, person_id: str, index: int) -> None:
        self._page = page
        self._stack = stack
        self._person_id = person_id
        self._index = index
        self.turns: list[dict[str, object]] = []

    def say(self, words: str) -> None:
        marks = _marks(self._stack)
        _say(self._page, words)
        rows = _settled(self._stack, self._person_id, marks, self._index, len(self.turns), "relays")
        self.turns.append(turn_read(rows, words, self._memories(rows)))

    def _memories(self, rows: Rows) -> list[dict[str, object]]:
        end = rows.ended_at if rows.ended_at is not None else rows.asked_at
        return self._stack.rows(
            "SELECT origin FROM memories "
            f"WHERE extract(epoch FROM created_at) BETWEEN {rows.asked_at} AND {end} "
            "ORDER BY created_at"
        )


class _Relays:
    """The fake's relays, as ``replay.replay`` reads them."""

    def __init__(self, stack: Stack) -> None:
        self._stack = stack

    def asked(self) -> list[dict[str, object]]:
        return _things(self._stack.house("GET", "/relays/asked"))

    def states(self) -> list[dict[str, object]]:
        return _things(self._stack.house("GET", "/relays/states"))


def turn_read(
    rows: Rows, words: str, memories: Sequence[Mapping[str, object]]
) -> dict[str, object]:
    """What a replay keeps of one turn: the words said, what the log tells of the check of the
    answer, the memories kept (their count among the actions and the origin of each written in
    the turn), the task and the cache read of each call, the turn's seconds, what its calls cost
    (``usd``, every task), the operation each launch began (``operations``) and the first
    ``REPLY_CHARS`` characters of his reply (``reply``: why he did not act is read there).
    Whether it acted is not read here: ``replay.recorded`` tells it by what the house was asked
    in the turn."""
    done = [action for action in rows.actions if action.get("status") == "done"]
    gaps = gaps_of(rows.log)
    return {
        "said": words,
        "gap": gaps[-1] if gaps else None,
        "memory_keeps": sum(1 for action in done if action.get("tool") == MEMORY_KEEP),
        "origins": [str(memory.get("origin")) for memory in memories],
        "tasks": [str(call.get("task")) for call in rows.calls],
        "cache_read": [int(str(call.get("cache_read_tokens") or 0)) for call in rows.calls],
        "seconds": None if rows.ended_at is None else round(rows.ended_at - rows.asked_at, 3),
        "usd": usd_of(rows.calls),
        "operations": operations_of(rows),
        "reply": reply_shown(rows.reply),
    }


def _new_person_page(browser: Browser, stack: Stack, index: int) -> tuple[BrowserContext, str]:
    """A new person, signed in on a page of a new context (to close): the context, and their
    id."""
    password = secrets.token_urlsafe(18)
    person_id, username = seed.new_person(stack, index, password)
    context = browser.new_context(ignore_https_errors=True, locale="en-US")
    _sign_in(context.new_page(), stack, username, password)
    return context, person_id


def _replay_pass(browser: Browser, stack: Stack, asked: Asked, one: Planned) -> dict[str, object]:
    """One replay of the owner's example (``replay.py``): the relays reset (the steered relay
    named), a new person held by the rule until the find, then another new person's request."""
    desk = str(asked.replay)
    stack.house("POST", RELAYS_RESET)
    if asked.steer is not None:
        name, relay = asked.steer
        stack.house("POST", "/relays/name", {"id": relay, "name": name})
    began = stack.rows("SELECT extract(epoch FROM clock_timestamp()) AS at")
    since = float(str(began[0]["at"])) if began else 0.0
    relays = _Relays(stack)
    context, person_id = _new_person_page(browser, stack, 2 * one.index)
    try:
        talk = _Talk(context.pages[0], stack, person_id, one.index)
        done = replay.replay(talk, relays, desk)
    finally:
        context.close()
    # Another new person asks the same, once: does he know the desk now, did he list first.
    seen = len(relays.asked())
    context, other_id = _new_person_page(browser, stack, 2 * one.index + 1)
    try:
        marks = _marks(stack)
        _say(context.pages[0], replay.FIRST)
    finally:
        context.close()
    rows = _settled(stack, other_id, marks, one.index, 0, "relays")
    theirs = measured(rows, {}, label=asked.label, phrase=replay.FIRST, index=one.index)
    acts = replay.acts_of(relays.asked()[seen:])
    other = {
        "acted_on_the_desk": (desk, "on") in acts,
        "listed_first": theirs["listed_first"],
        "asked": [name for name, _ in acts],
        "seconds": theirs["turn_seconds"],
        "model_calls": theirs["model_calls"],
        "usd": theirs["usd"],
        "operations": operations_of(rows),
        "reply": reply_shown(rows.reply),
    }
    memories: list[str] = []
    if asked.steer is not None:
        memories = [
            str(row.get("content"))
            for row in stack.rows(
                f"SELECT content FROM memories WHERE extract(epoch FROM created_at) >= {since}"
            )
        ]
    record = replay.recorded(
        done, talk.turns, desk=desk, steered=asked.steer, other=other, memories=memories
    )
    record |= {"label": asked.label, "level": asked.level, "index": one.index}
    return record


def _measure(asked: Asked, key: str) -> None:
    """Bring the product up, set it up, make the passes, write each one; then what the stack
    spent, whatever ended the run (``put_away``)."""
    device_token = "dt-" + secrets.token_hex(16)
    stack = Stack(asked, stack_environment(asked, device_token=device_token))
    stack.up()
    with put_away(stack, asked), sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            context = browser.new_context(ignore_https_errors=True, locale="en-US")
            owner_password = secrets.token_urlsafe(18)
            seed.first_setup(
                context.new_page(),
                stack,
                kind=os.environ.get(PROVIDER_VARIABLE, "anthropic"),
                key=key,
                password=owner_password,
            )
            context.close()
            seeded = seed.seed_for(stack, level=asked.level, tool=asked.tool, house=asked.house)
            if connects(asked):
                _connect(browser, stack, asked, owner_password, device_token)
            else:
                seed.give_the_token(stack, seeded["form"], device_token)
            rooms = rooms_of(stack) if asked.house == "house" else {}
            _teach(browser, stack, teaching(asked, rooms), owner_password, rooms)
            for name, room in asked.room_names:
                stack.name_room(name, rooms[room])
            if asked.replay is not None:
                for one in planned(asked):
                    found = _replay_pass(browser, stack, asked, one)
                    write_pass(asked.out, found)
                    print(
                        f"replay {one.index}: found at {found['found_at']}, asked "
                        f"{found['asked']}, wrong twice={found['wrong_twice']}",
                        flush=True,
                    )
                return
            expected = resolved(expected_of(asked.expects), rooms) if asked.expects else {}
            switches = switches_of(stack)
            on = start_on(switches, rooms)
            start = reset_path(off_at_start(switches, expected, on))
            for one in planned(asked):
                found = _one_pass(browser, stack, asked, one, expected, start, owner_password)
                write_pass(asked.out, found)
                print(
                    f"pass {one.index}: {found['turn_seconds']} s, "
                    f"{found['model_calls']} calls of the model, acted={found['acted']}, "
                    f"right={found['right']}, {found['usd']} $",
                    flush=True,
                )
                # Each verdict of the judge, with its why (third check V4).
                for verdict in cast(list[dict[str, object]], found.get("verdicts") or []):
                    print(
                        f"    judge {verdict['case']}: {verdict['verdict']}"
                        f"{' (fallback)' if verdict['fallback'] else ''}, {verdict['reason']}",
                        flush=True,
                    )
        finally:
            browser.close()


class Spending(Protocol):
    """What ``put_away`` needs of a stack: its rows read, and taken down."""

    def rows(self, query: str) -> list[dict[str, object]]: ...

    def down(self) -> None: ...


@contextmanager
def put_away(stack: Spending, asked: Asked) -> Generator[None]:
    """Whatever ends what runs inside (done, an error, Ctrl-C): first the line of what the stack
    spent is added to ``--out`` (``measure.spent``: every call of the models its database
    recorded, with a person or none, the first setup's included; ``read`` false when it could
    not be read), then the stack is taken down, or kept with ``--keep``."""
    ended = "done"
    try:
        yield
    except KeyboardInterrupt:
        ended = "stopped"
        raise
    except BaseException as error:
        ended = f"failed: {type(error).__name__}"
        raise
    finally:
        try:
            calls: list[dict[str, object]] | None = stack.rows(
                "SELECT task, cost_usd::text AS cost_usd, person_id IS NOT NULL AS person "
                "FROM model_calls ORDER BY started_at"
            )
        except Exception as error:
            print(f"what the stack spent could not be read ({type(error).__name__})", flush=True)
            calls = None
        line = spent(
            calls, label=asked.label, level=asked.level, tool=asked.tool, house=asked.house,
            ended=ended,
        )  # fmt: skip
        write_pass(asked.out, line)
        print(f"spent by the stack ({ended}): {line['model_calls']} calls, {line['usd']} $")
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
        f"label, or until you run:\n  {down}\nWhat it spends from now on is not counted in "
        f"{asked.out}."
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
        print(
            f"level: {asked.level}; tool: {asked.tool}; house: {asked.house}; "
            f"rooms: {asked.rooms}; out: {asked.out}"
        )
        if connects(asked):
            print(
                f"connected first, once, measured apart: « {CONNECT} », the token typed into "
                f"the vault's form, then « {TOKEN_GIVEN} », until the house is synced and heard"
            )
        for one in asked.teach:
            print(f"taught first by the owner, not measured: « {one} »")
        if asked.replay is not None:
            steered = (
                ""
                if asked.steer is None
                else f", the relay {asked.steer[1]} named « {asked.steer[0]} »"
            )
            for one in planned(asked):
                print(
                    f"replay {one.index}: « {replay.FIRST} » until the desk {asked.replay} is "
                    f"on ({replay.MAX_TRIES} turns at most){steered}, then another person once"
                )
            return 0
        words = said_in(asked)
        said = f"« {asked.phrase} » said once"
        if asked.warm:
            said = (
                f"« {words[0]} » said first, not measured, the house put back to its start, "
                f"then « {words[-1]} », measured"
            )
        for one in planned(asked):
            when = f"after {asked.pause_minutes} minutes" if one.after_a_pause else "at once"
            expecting = "nothing changed" if asked.no_action else asked.expects
            print(f"pass {one.index}: {said}, {when}, expecting {expecting}")
        print(
            f"at the end, whatever ends the run: one line of what the stack spent ({SPEND}), "
            f"then the summary. {NOT_COUNTED}"
        )
        if asked.keep:
            print(kept_notice(asked))
        return 0
    key = key_of(os.environ)
    _measure(asked, key)
    print(report(read_passes(asked.out)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
