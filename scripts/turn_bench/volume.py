"""Measure a house that never stops talking, with no model (0.18.0, spec part 7): what hearing
the house costs the product.

    uv run --no-sync python -m scripts.turn_bench.volume --chatter N --seconds S \\
        [--checkout <path>] [--label before|after] [--out <file.jsonl>] [--keep] [--dry-run]

It brings up the product built from ``--checkout`` (this branch by default) with the bench's
compose file (``compose.bench.yaml``), the fake house speaking as Home Assistant over the house
(``FAKE_DEVICE_HA_HOUSE=house``) and telling every listen ``N`` changes a second besides
(``FAKE_DEVICE_CHATTER``: power sensors that exist nowhere else).

``home`` is connected **by seeding**, with no model and no key of one: the owner is written in
the core (no first set-up through the page: there is no key to give it), the starter tool is
waited for until ready, then, through the core's own services in its container
(``IN_THE_CORE``, run by ``docker compose exec``): the address of the house opened for ``home``
and its account asked, whose one-time form is typed into (``seed.give_the_token``: the token
never in a command); then one ``sync`` of ``home`` launched by hand, as a trigger of the tool due
now, which the core's own runner of triggers launches with the application's means (the sandbox,
the gatekeeper, the world). The first sync opens the listen; its wake finds no model and calls
none.

Once the listen has written its first audit line (``listen.heard``: what it heard, launched and
dropped since the last one, once a minute at most), the window begins at that line; it lasts
``S`` seconds, during which ``docker stats --no-stream`` is sampled for the core and the sandbox;
then the script waits for the next ``listen.heard`` line, and the window ends there (the lines of
the window cover it whole). It prints, and adds as one JSON line to ``--out`` when given: the
events heard, the launches of ``heard`` (the audit's count) and their median and worst seconds
(their traces: the launches of ``home`` by a trigger in the window), what was dropped (by the
gatekeeper or the core), the gap between the traces and the audit's count, the processor of the
core, the sandbox and the gatekeeper, which holds the listen (mean and worst percent, a first
sample at 0 % skipped: ``docker stats`` has nothing to compare it with; and the processor seconds
the mean stands for over the seconds the audit's lines cover), the calls of a model added in the
window, and the wakes asked in it: the tool's count of the day (``made_tools.wakes_today``), the
wakes kept for later because their turn could not run (``made_tool_runs`` of kind ``wake``: the
stack has no key, so a wake may leave no call of a model), the wakes given up
(``madetool.wake_dropped``) and the turns that ended (``chat.turn``). None of either is
expected.

Only rows are read (``audit_log``, ``made_tool_launches``, ``model_calls``, ``things``,
``listens``): never an event's content. A development tool: never part of an installation,
never in the usual suites. It spends nothing.
"""

import argparse
import json
import os
import secrets
import statistics
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, cast

from scripts.turn_bench import run, seed
from scripts.turn_bench.measure import write_pass

# The owner of the house: the one person it has.
OWNER_ROLE: Final = "owner"
# The account of the house's Home Assistant, as the starter tool names it, and where its token
# goes.
TOKEN_PURPOSE: Final = "The token of the Home Assistant of the measure."
# How long the listen may take to write its first audit line, and the next one after the window
# (the core writes one a minute at most).
HEARD_WAIT_S: Final = 120.0
# How often the processor is sampled during the window.
SAMPLE_EVERY_S: Final = 5.0
# The services whose processor is sampled: the gatekeeper holds the listen.
SAMPLED: Final = ("core", "sandbox", "gatekeeper")

# Run in the core's container, with one JSON argument (``{"phase": ...}``); prints one JSON line.
IN_THE_CORE: Final = """
import asyncio, json, sys
from datetime import UTC, datetime
from sqlalchemy import select
from domo_common.gatekeeper_api import SecretRequestCreate, location_fields
from domo_core.accounts.models import Person
from domo_core.config import CoreSettings
from domo_core.db import create_engine, load_models, make_session_factory
from domo_core.gatekeeper_client import GatekeeperClient, load_core_token
from domo_core.gatekeeper_client import new_http_client as gatekeeper_http
from domo_core.madetools.models import MadeTool, MadeToolTrigger
from domo_core.outward.service import PLACE, ask_account, bindings_of, open_address

GIVEN = json.loads(sys.argv[1])


def now():
    return datetime.now(UTC)


async def main():
    load_models()
    settings = CoreSettings()
    factory = make_session_factory(create_engine(settings))
    http = gatekeeper_http()
    gatekeeper = GatekeeperClient(
        settings.gatekeeper_url, load_core_token(settings.core_token_file), http
    )
    try:
        if GIVEN["phase"] == "connect":
            found = await connect(factory, gatekeeper)
        else:
            found = await sync(factory)
    finally:
        await http.aclose()
    print(json.dumps(found))


async def connect(factory, gatekeeper):
    async with factory() as session:
        owner = (await session.scalars(select(Person).order_by(Person.created_at))).first()
        if owner is None:
            raise SystemExit("the house has no owner yet")
        await open_address(
            session,
            tool_name=GIVEN["tool"],
            host=GIVEN["host"],
            port=GIVEN["port"],
            on_host=False,
            by=str(owner.id),
            now=now(),
        )
        place = PLACE.validate_python(GIVEN["place"])
        asked = await ask_account(
            session,
            gatekeeper,
            name=GIVEN["account"],
            person_id=None,
            giver=owner,
            hosts=[(GIVEN["host"], GIVEN["port"])],
            place=place,
            by=str(owner.id),
            form=None,
        )
        view = await gatekeeper.create_secret_request(
            SecretRequestCreate(
                ref=asked.account.ref,
                purpose=GIVEN["purpose"],
                bindings=bindings_of(asked.account),
                fields=location_fields(place),
            )
        )
        await session.commit()
    if view.form_path is None:
        raise SystemExit("the vault gave no form for the token of the house")
    return {"form": view.form_path}


async def sync(factory):
    async with factory() as session:
        tool = await session.scalar(select(MadeTool).where(MadeTool.name == GIVEN["tool"]))
        if tool is None:
            raise SystemExit("the starter tool is not there")
        # Due now, for the house: the core's runner of triggers launches it at its next round.
        session.add(
            MadeToolTrigger(
                tool_id=tool.id,
                kind="time",
                due_at=now(),
                arguments=GIVEN["arguments"],
            )
        )
        await session.commit()
    return {"tool": str(tool.id)}


asyncio.run(main())
"""


@dataclass(frozen=True)
class Asked:
    """What a run of the volume was asked on its command line."""

    chatter: int
    seconds: int
    checkout: Path
    label: str
    out: Path | None
    keep: bool
    dry_run: bool


def arguments(argv: Sequence[str]) -> Asked:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.turn_bench.volume",
        description="Measure a chatty house with no model.",
        allow_abbrev=False,
    )
    parser.add_argument("--chatter", required=True, type=int)
    parser.add_argument("--seconds", required=True, type=int)
    parser.add_argument("--checkout", type=Path, default=run.REPO_ROOT)
    parser.add_argument("--label", choices=["before", "after"], default="after")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    given = parser.parse_args(list(argv))
    if given.chatter < 1:
        parser.error("--chatter is 1 change a second at least")
    if given.seconds < 1:
        parser.error("--seconds is 1 at least")
    return Asked(
        chatter=given.chatter,
        seconds=given.seconds,
        checkout=given.checkout,
        label=given.label,
        out=given.out,
        keep=given.keep,
        dry_run=given.dry_run,
    )


def bench_asked(asked: Asked) -> run.Asked:
    """The run of the bench the stack is brought up as: the tool ``home``, the house named."""
    return run.Asked(
        checkout=asked.checkout,
        label=asked.label,
        phrase="",
        expects="",
        passes=1,
        level="small",
        warm=False,
        warm_phrase=None,
        pause_minutes=0.0,
        pause_passes=None,
        out=asked.out or Path(os.devnull),
        dry_run=asked.dry_run,
        keep=asked.keep,
        tool=seed.HOME,
    )


def environment(asked: Asked, *, device_token: str) -> dict[str, str]:
    """The environment of the docker commands: the bench's, and the house chattering."""
    return run.stack_environment(bench_asked(asked), device_token=device_token) | {
        "FAKE_DEVICE_CHATTER": str(asked.chatter)
    }


def owner_given(password: str) -> dict[str, Any]:
    """The owner, written in the core (``seed.IN_THE_CORE``'s person)."""
    return {
        "phase": "person",
        "name": seed.OWNER_NAME,
        "username": seed.OWNER_USERNAME,
        "password": password,
        "role": OWNER_ROLE,
    }


def connect_given() -> dict[str, Any]:
    """What ``IN_THE_CORE`` opens for ``home``: the address of the house, and its account (a
    token, in a header, as the tool's listen places it too)."""
    return {
        "phase": "connect",
        "tool": seed.HOME,
        "account": seed.HOME,
        "host": seed.HOUSE_HOST,
        "port": seed.HOUSE_PORT,
        "place": {"kind": "header", "name": "authorization", "template": "Bearer {value}"},
        "purpose": TOKEN_PURPOSE,
    }


def sync_given() -> dict[str, Any]:
    """The ``sync`` of ``home`` launched by hand, through a trigger due now."""
    return {
        "phase": "sync",
        "tool": seed.HOME,
        "arguments": {"do": "sync", "base": seed.HOUSE_URL},
    }


# --- what is read -----------------------------------------------------------------------------


def _number(value: object) -> float:
    return float(str(value)) if value is not None else 0.0


def heard_of(lines: Sequence[Mapping[str, object]], *, since: float) -> dict[str, Any]:
    """What the ``listen.heard`` lines written after ``since`` (``at``, ``details``) say: the
    events, the launches and the dropped, summed, and the seconds they cover (from ``since`` to
    the last of them)."""
    after = [line for line in lines if _number(line.get("at")) > since]
    summed = {"events": 0, "launches": 0, "dropped": 0}
    for line in after:
        details = cast(Mapping[str, object], line.get("details") or {})
        for name in summed:
            summed[name] += int(_number(details.get(name)))
    last = max((_number(line.get("at")) for line in after), default=since)
    return summed | {"covered_seconds": round(last - since, 3)}


def launches_of(traces: Sequence[Mapping[str, object]]) -> dict[str, Any]:
    """The traces of the launches of ``heard``: how many, how many did not end done, and their
    median and worst seconds."""
    seconds = [_number(one.get("seconds")) for one in traces if one.get("seconds") is not None]
    return {
        "traced": len(traces),
        "failed": sum(1 for one in traces if one.get("status") != "done"),
        "median_seconds": round(statistics.median(seconds), 3) if seconds else None,
        "worst_seconds": round(max(seconds), 3) if seconds else None,
    }


def cpu_of(
    samples: Sequence[str], names: Mapping[str, str], *, seconds: float
) -> dict[str, dict[str, Any]]:
    """The processor of each service of ``names`` (its container's name), from the lines of
    ``docker stats`` (``<name>\\t<percent>%``): how many samples, the mean and the worst percent,
    and the processor seconds the mean stands for over ``seconds``. A first sample of a service
    that reads 0 % is skipped: ``docker stats --no-stream`` may have nothing to compare it with."""
    read: dict[str, list[float]] = {service: [] for service in names}
    skipped: dict[str, int] = dict.fromkeys(names, 0)
    by_name = {name: service for service, name in names.items()}
    for line in samples:
        name, _, percent = line.strip().partition("\t")
        service = by_name.get(name.strip())
        if service is None or not percent.strip().endswith("%"):
            continue
        try:
            value = float(percent.strip().removesuffix("%"))
        except ValueError:
            continue
        if value == 0 and not read[service] and not skipped[service]:
            skipped[service] = 1
            continue
        read[service].append(value)
    told: dict[str, dict[str, Any]] = {}
    for service, values in read.items():
        mean = round(statistics.fmean(values), 3) if values else None
        told[service] = {
            "samples": len(values),
            "skipped": skipped[service],
            "mean_percent": mean,
            "worst_percent": max(values) if values else None,
            "processor_seconds": None if mean is None else round(mean / 100 * seconds, 3),
        }
    return told


def wakes_of(
    before: Mapping[str, object],
    after: Mapping[str, object],
    *,
    kept: int,
    dropped: int,
    turns: int,
) -> dict[str, int]:
    """The wakes asked in the window: what the tool's count of the day (``wakes_today`` on its
    ``day``) went up by (from nothing on a new day), the wakes kept for later, those given up,
    and the turns that ended."""
    count_after = int(_number(after.get("wakes_today")))
    same_day = before.get("day") == after.get("day")
    counted = count_after - int(_number(before.get("wakes_today"))) if same_day else count_after
    return {"counted": counted, "kept": kept, "dropped": dropped, "turns": turns}


def measured_volume(
    asked: Asked,
    *,
    heard: Mapping[str, Any],
    launches: Mapping[str, Any],
    cpu: Mapping[str, Mapping[str, Any]],
    model_calls: Sequence[Mapping[str, object]],
    wakes: Mapping[str, int],
) -> dict[str, Any]:
    """The line of a run of the volume."""
    covered = float(heard.get("covered_seconds") or 0)
    events = int(heard.get("events") or 0)
    counted = int(heard.get("launches") or 0)
    return {
        "kind": "volume",
        "label": asked.label,
        "chatter": asked.chatter,
        "seconds": asked.seconds,
        "covered_seconds": covered,
        "events_heard": events,
        "events_per_second": round(events / covered, 3) if covered else None,
        "heard_launches": counted,
        "dropped": int(heard.get("dropped") or 0),
        "launches": dict(launches),
        # The traces of the window less the audit's count: a sync after a listen reopened is
        # traced too, and a launch may end on the other side of a line.
        "launches_gap": int(launches.get("traced") or 0) - counted,
        "cpu": {service: dict(values) for service, values in cpu.items()},
        "model_calls_added": len(model_calls),
        "model_calls_by_task": dict(Counter(str(call.get("task")) for call in model_calls)),
        "wakes": dict(wakes),
        "woke": sum(wakes.values()),
    }


def told(found: Mapping[str, Any]) -> str:
    """A run of the volume, in words."""
    launches = cast(Mapping[str, Any], found["launches"])
    lines = [
        f"{found['label']}: {found['chatter']} changes a second for {found['seconds']} s "
        f"(the audit's lines cover {found['covered_seconds']} s)",
        f"  events heard: {found['events_heard']} ({found['events_per_second']} a second)",
        f"  launches of heard: {found['heard_launches']} (traced {launches['traced']}, "
        f"{launches['failed']} not done), median {launches['median_seconds']} s, worst "
        f"{launches['worst_seconds']} s; traced minus counted: {found['launches_gap']}",
        f"  dropped: {found['dropped']}",
    ]
    for service, values in cast(Mapping[str, Mapping[str, Any]], found["cpu"]).items():
        lines.append(
            f"  {service} processor: mean {values['mean_percent']} %, worst "
            f"{values['worst_percent']} % ({values['samples']} samples, "
            f"{values['skipped']} first at 0 % skipped), about "
            f"{values['processor_seconds']} s of processor"
        )
    added = int(found["model_calls_added"])
    lines.append(
        f"  model calls added: {added}"
        + ("" if added == 0 else f" (must be 0): {found['model_calls_by_task']}")
    )
    woke = int(found["woke"])
    lines.append(
        f"  wakes asked: {woke}" + ("" if woke == 0 else f" (must be 0): {found['wakes']}")
    )
    return "\n".join(lines)


# --- the run ------------------------------------------------------------------------------------


def _heard_lines(stack: run.Stack) -> list[dict[str, object]]:
    return stack.rows(
        "SELECT extract(epoch FROM ts) AS at, details FROM audit_log "
        f"WHERE action = 'listen.heard' AND details->>'tool' = '{seed.HOME}' ORDER BY id"
    )


def _a_line_after(stack: run.Stack, at: float) -> float:
    """The time of the first ``listen.heard`` line written after ``at``, waited for."""
    deadline = time.monotonic() + HEARD_WAIT_S
    while time.monotonic() < deadline:
        later = [_number(line.get("at")) for line in _heard_lines(stack)]
        later = [one for one in later if one > at]
        if later:
            return min(later)
        time.sleep(1)
    raise RuntimeError("the listen of home wrote no line of what it heard")


def _wake_count(stack: run.Stack) -> dict[str, object]:
    """The tool's count of wakes of the day, and its day."""
    found = stack.rows(
        f"SELECT wakes_today, launches_day::text AS day FROM made_tools WHERE name = '{seed.HOME}'"
    )
    return found[0] if found else {}


def _between(stack: run.Stack, query: str, column: str, since: float, last: float) -> int:
    """How many rows of ``query`` have ``column`` in the window."""
    return run.count_of(
        stack,
        f"{query} AND extract(epoch FROM {column}) > {since} "
        f"AND extract(epoch FROM {column}) <= {last}",
    )


def _wakes(
    stack: run.Stack, before: Mapping[str, object], since: float, last: float
) -> dict[str, int]:
    return wakes_of(
        before,
        _wake_count(stack),
        kept=_between(
            stack,
            "SELECT count(*) AS n FROM made_tool_runs WHERE kind = 'wake'",
            "handed_over_at",
            since,
            last,
        ),
        dropped=_between(
            stack,
            "SELECT count(*) AS n FROM audit_log WHERE action = 'madetool.wake_dropped'",
            "ts",
            since,
            last,
        ),
        turns=_between(
            stack,
            "SELECT count(*) AS n FROM audit_log WHERE action = 'chat.turn'",
            "ts",
            since,
            last,
        ),
    )


def _container(stack: run.Stack, service: str) -> str:
    done = stack.compose("ps", "--format", "{{.Name}}", service)
    name = done.stdout.strip().splitlines()[-1] if done.stdout.strip() else ""
    if done.returncode != 0 or not name:
        raise RuntimeError(f"no container of {service}")
    return name


def _sample(names: Sequence[str]) -> list[str]:
    done = subprocess.run(
        ["docker", "stats", "--no-stream", "--format", "{{.Name}}\t{{.CPUPerc}}", *names],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    return done.stdout.splitlines() if done.returncode == 0 else []


def _connect(stack: run.Stack, device_token: str) -> None:
    """``home`` connected by seeding (see the module docstring), waited for until the world
    holds the house and its listen is open."""
    seed.in_the_core(stack, owner_given(secrets.token_urlsafe(18)))
    run.wait_ready(stack, seed.HOME)
    form = seed.in_the_core(stack, connect_given(), IN_THE_CORE)["form"]
    seed.give_the_token(stack, form, device_token)
    seed.in_the_core(stack, sync_given(), IN_THE_CORE)
    deadline = time.monotonic() + run.CONNECTED_S
    while time.monotonic() < deadline:
        things, listening = run.connected_now(stack)
        if things > 0 and listening:
            return
        time.sleep(1)
    raise RuntimeError("home was never synced and heard")


def _measure(asked: Asked) -> dict[str, Any]:
    device_token = "dt-" + secrets.token_hex(16)
    bench = bench_asked(asked)
    stack = run.Stack(bench, environment(asked, device_token=device_token))
    stack.up()
    try:
        _connect(stack, device_token)
        # The window begins at a line of the listen: the lines after it cover it whole.
        since = _a_line_after(stack, 0.0)
        counted_before = _wake_count(stack)
        names = {service: _container(stack, service) for service in SAMPLED}
        samples: list[str] = []
        ends = time.monotonic() + asked.seconds
        while time.monotonic() < ends:
            samples.extend(_sample(list(names.values())))
            time.sleep(max(0.0, min(SAMPLE_EVERY_S, ends - time.monotonic())))
        last = _a_line_after(stack, since + asked.seconds)
        lines = [one for one in _heard_lines(stack) if _number(one.get("at")) <= last]
        heard = heard_of(lines, since=since)
        traces = stack.rows(
            "SELECT l.seconds, l.status FROM made_tool_launches l "
            "JOIN made_tools t ON t.id = l.tool_id "
            f"WHERE t.name = '{seed.HOME}' AND l.cause = 'trigger' "
            f"AND extract(epoch FROM l.at) > {since} AND extract(epoch FROM l.at) <= {last}"
        )
        calls = stack.rows(
            "SELECT task FROM model_calls "
            f"WHERE extract(epoch FROM started_at) > {since} "
            f"AND extract(epoch FROM started_at) <= {last}"
        )
        return measured_volume(
            asked,
            heard=heard,
            launches=launches_of(traces),
            # Over the seconds the events cover, so that both are of the same span.
            cpu=cpu_of(samples, names, seconds=float(heard["covered_seconds"])),
            model_calls=calls,
            wakes=_wakes(stack, counted_before, since, last),
        )
    finally:
        if asked.keep:
            down = " ".join([*run.compose_command(bench), "down", "--volumes", "--remove-orphans"])
            print(
                f"--keep: the stack of the project {run.project_of(bench)} is still up (the "
                f"fake house's token in its vault's volume); to remove it:\n  {down}",
                flush=True,
            )
        else:
            stack.down()


def main(argv: Sequence[str] | None = None) -> int:
    asked = arguments(sys.argv[1:] if argv is None else argv)
    if asked.dry_run:
        command = run.compose_command(bench_asked(asked))
        print("would run:", " ".join([*command, "up", "--detach", "--build", "--wait"]))
        print(
            f"the house chattering {asked.chatter} changes a second; home connected by seeding, "
            f"with no model; then {asked.seconds} s heard and measured"
        )
        return 0
    found = _measure(asked)
    if asked.out is not None:
        write_pass(asked.out, found)
    print(told(found))
    print(json.dumps(found, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
