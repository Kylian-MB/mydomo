"""Starter tools: the tools the project ships, kept as Domo's (0.18.0, spec 3.2).

A starter is a folder of ``domo_core/starter_tools/`` (``shipped``): its code, ``tool.py`` (with
``run(entry)``, as any tool's), and its sheet, ``tool.json``: its ``name``, the ``line`` the index
shows of it once it is connected and the ``connect`` line it shows before, its ``description``
(200 characters at most), ``parameters`` (a JSON schema), ``operations`` (as Domo declares them,
``madetools.risks``), ``examples`` (``{entry, expected}``, as a build's: they are run as dry runs)
and ``settings`` (the tool's own bounds). Nothing in the folder is a secret.

The starters pass (``starters_pass``) installs them once the sandbox answers (a sandbox that does
not is tried again at the next round): each one goes through the checks of any version, but the
review (``checks.check`` with ``review=False``: the code is the project's own, nobody asks a
model), and becomes a ``MadeTool`` of origin ``starter`` with its kind ``made.<name>`` (the same
writes as a tool a build makes, ``build_writes.kind_opened`` and ``tool_added``). A starter that
fails its checks is not installed, and is logged; the others are.

The tool is Domo's from then on. What a newer shipped version does depends on whose version is in
force: while the version that came from the project is (its fingerprint is
``MadeTool.starter_fingerprint``) the new one replaces it, as a version a build makes
(``build_writes.made_current``); when Domo changed the tool, his version stays, he is told once,
by a wake of the house's like a tool's own (``starter_newer`` holds what he was told of), that a
newer project version exists, and he takes it back, or not, with ``tool_take_starter``
(``take_starter``). A starter whose tool was removed, a name a tool of his own holds, a tool set
aside and a tool whose change is being built are left as they are: what he decided stands. The
pass is idempotent: a second round finds nothing to do.

The audit log keeps that one was installed, replaced or taken back (``madetool.starter``: the
tool's name and which), never a word of its code."""

import json
import logging
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Final, Literal, cast

from domo_common.sandbox_api import JsonObject
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.audit.log import append_audit
from domo_core.db import SessionFactory
from domo_core.household.settings import load_policy_settings
from domo_core.madetools.build_writes import kind_opened, made_current, tool_added
from domo_core.madetools.checks import CheckDeps, CheckReport, check
from domo_core.madetools.handover import AskingTool, wake_for
from domo_core.madetools.models import NAME_PATTERN, MadeTool, MadeToolVersion
from domo_core.madetools.risks import (
    Operation,
    OperationsNotRight,
    kept_operations,
    read_operations,
)
from domo_core.madetools.service import build_in_progress, count_wake, fingerprint
from domo_core.madetools.settings import InvalidSetting, starts, value
from domo_core.madetools.settings import check as checked_settings
from domo_core.sandbox_client import SandboxUnavailable
from domo_core.upkeep import UpkeepPass

logger = logging.getLogger(__name__)

# Where the project's starters are: a folder of this package, one folder for each.
STARTERS: Final = Path(__file__).resolve().parent.parent / "starter_tools"
# The audit entry of a starter installed, replaced or taken back.
STARTER_KEPT: Final = "madetool.starter"
MAX_LINE: Final = 80
MAX_DESCRIPTION: Final = 200


@dataclass(frozen=True)
class Starter:
    """A starter as shipped: its ``name``, its ``code``, its ``sheet`` (``tool.json``, read) and
    the ``fingerprint`` of its code."""

    name: str
    code: str
    sheet: dict[str, object]
    fingerprint: str


class StarterRefused(Exception):
    """A starter that cannot be taken: ``why`` says it, in words Domo reads, and ``code`` is
    ``not_found`` when the project ships none of this name, else ``not_possible``."""

    def __init__(
        self, why: str, code: Literal["not_found", "not_possible"] = "not_possible"
    ) -> None:
        super().__init__(why)
        self.why: str = why
        self.code: Literal["not_found", "not_possible"] = code


def _sheet_problem(sheet: object, folder: str) -> str | None:
    """What is wrong with a starter's sheet, in a line, or ``None``: the sheet is read as data and
    never trusted (a starter is the project's, but a sheet that does not hold makes no tool)."""
    if not isinstance(sheet, dict):
        return "the sheet is not an object"
    given = cast(dict[str, object], sheet)
    name = given.get("name")
    if not isinstance(name, str) or re.fullmatch(NAME_PATTERN, name) is None:
        return "the name is not a tool's name"
    if name != folder:
        return "the folder is not named as the tool"
    for key, most in (("line", MAX_LINE), ("connect", MAX_LINE), ("description", MAX_DESCRIPTION)):
        text = given.get(key)
        if not isinstance(text, str) or not 1 <= len(text) <= most:
            return f"{key} is a text of 1 to {most} characters"
    if not isinstance(given.get("parameters"), dict):
        return "parameters is not an object"
    examples = given.get("examples")
    if not isinstance(examples, list) or not examples:
        return "there is no example"
    settings = given.get("settings", {})
    if not isinstance(settings, dict):
        return "settings is not an object"
    try:
        checked_settings(cast(dict[str, object], settings), for_a_tool=True)
        read_operations(given.get("operations", {}))
    except (InvalidSetting, OperationsNotRight) as wrong:
        return f"{wrong}"
    return None


def shipped(root: Path | None = None) -> list[Starter]:
    """The starters of ``root`` (the project's own folder when ``None``; a test gives its own),
    by name. A folder without its two files, or whose sheet does not hold, is logged and left
    out: it never stops the others."""
    folder = STARTERS if root is None else root
    found: list[Starter] = []
    if not folder.is_dir():
        return found
    for one in sorted(folder.iterdir()):
        code_file, sheet_file = one / "tool.py", one / "tool.json"
        if not one.is_dir() or not code_file.is_file() or not sheet_file.is_file():
            continue
        try:
            code = code_file.read_text(encoding="utf-8")
            sheet = json.loads(sheet_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            logger.error(
                "A starter tool could not be read (%s): %s", type(error).__name__, one.name
            )
            continue
        problem = _sheet_problem(sheet, one.name)
        if problem is not None:
            logger.error("A starter tool is not right (%s): %s", problem, one.name)
            continue
        found.append(Starter(one.name, code, cast(dict[str, object], sheet), fingerprint(code)))
    return found


def _operations(starter: Starter) -> dict[str, Operation]:
    return read_operations(starter.sheet.get("operations", {}))


def _own_settings(starter: Starter) -> dict[str, object]:
    return dict(cast(dict[str, object], starter.sheet.get("settings", {})))


async def _checked(deps: CheckDeps, starter: Starter, now: datetime) -> CheckReport:
    """The checks of the starter's code, but its review, as a version a build makes passes them:
    its examples run as dry runs, in the sandbox."""
    own = _own_settings(starter)
    description = str(starter.sheet["description"])
    return await check(
        replace(deps, now=now.isoformat()),
        code=starter.code,
        description=description,
        parameters=starter.sheet["parameters"],
        examples=cast(list[object], starter.sheet["examples"]),
        purpose=description,
        operations=_operations(starter),
        name=starter.name,
        settings=None if not own else {**starts(), **cast(dict[str, int], own)},
        review=False,
    )


def _version_of(
    starter: Starter, report: CheckReport, tool_id: uuid.UUID | None
) -> MadeToolVersion:
    """The version of the starter's code that passed, with what it makes its tool with."""
    return MadeToolVersion(
        tool_id=tool_id,
        fingerprint=starter.fingerprint,
        code=starter.code,
        state="ready",
        # The examples it passed with: no build keeps them, and ``tool_check`` runs them again.
        checks={
            **report.for_model(),
            "examples": list(cast(list[object], starter.sheet["examples"])),
        },
        description=str(starter.sheet["description"]),
        parameters=dict(cast(dict[str, object], starter.sheet["parameters"])),
        operations=kept_operations(_operations(starter)),
    )


async def _audit(session: AsyncSession, name: str, how: str) -> None:
    await append_audit(
        session, actor="system", action=STARTER_KEPT, details={"tool": name, "how": how}
    )


async def _installed(
    session: AsyncSession, starter: Starter, report: CheckReport, now: datetime
) -> MadeTool:
    """The tool of ``starter``, new: its kind, its row (origin ``starter``), its version in force.
    Flushed."""
    operations = _operations(starter)
    description = str(starter.sheet["description"])
    await kind_opened(session, starter.name, description, operations, now)
    version = _version_of(starter, report, None)
    tool = MadeTool(
        name=starter.name,
        description=description,
        parameters=dict(cast(dict[str, object], starter.sheet["parameters"])),
        operations=kept_operations(operations),
        settings=_own_settings(starter),
        origin="starter",
        starter_fingerprint=starter.fingerprint,
        created_at=now,
        changed_at=now,
    )
    await tool_added(session, tool, version)
    await _audit(session, starter.name, "installed")
    return tool


async def _replaced(
    session: AsyncSession, tool: MadeTool, starter: Starter, report: CheckReport, now: datetime
) -> JsonObject:
    """``starter``'s version made the one in force of ``tool`` (whose row the caller holds), as a
    version that passed makes one (``made_current``); what it came from is noted, and a newer
    version Domo was told of is no longer news. Flushed."""
    version = _version_of(starter, report, tool.id)
    session.add(version)
    await session.flush()
    told = await made_current(session, tool, version, now)
    tool.origin = "starter"
    tool.starter_fingerprint = starter.fingerprint
    tool.starter_newer = None
    await session.flush()
    return told


async def _own_version_in_force(session: AsyncSession, tool: MadeTool) -> bool:
    """Whether the version in force of ``tool`` is not the one that came from the project: Domo's
    own, or none that is sure."""
    if tool.current_version_id is None or tool.starter_fingerprint is None:
        return True
    current = await session.get(MadeToolVersion, tool.current_version_id)
    return current is None or current.fingerprint != tool.starter_fingerprint


type _Plan = tuple[str, MadeTool | None]


async def _planned(session: AsyncSession, starter: Starter) -> _Plan:
    """What the pass does of ``starter`` now: ``install`` (no tool of the name, none of this
    starter's removed), ``replace`` (its tool is ready, the version in force is the project's, and
    a newer one is shipped), ``tell`` (a newer one is shipped and the tool is Domo's now, or set
    aside; he was not told of this one) or ``nothing``. The tool, when there is one."""
    found = await session.scalars(select(MadeTool).where(MadeTool.name == starter.name))
    tools = list(found)
    live = [tool for tool in tools if tool.state != "removed"]
    if not live:
        # A starter Domo removed stays removed: it is not his to find back by itself.
        removed = any(tool.origin == "starter" for tool in tools)
        return ("nothing", None) if removed else ("install", None)
    tool = live[0]
    if tool.origin != "starter" or tool.starter_fingerprint == starter.fingerprint:
        return "nothing", tool
    if tool.state == "ready" and not await _own_version_in_force(session, tool):
        if await build_in_progress(session, tool.name) is not None:
            return "nothing", tool
        return "replace", tool
    if tool.starter_newer == starter.fingerprint:
        return "nothing", tool
    return "tell", tool


async def _tell(
    deps: CheckDeps, factory: SessionFactory, starter: Starter, tool_id: uuid.UUID, now: datetime
) -> None:
    """Note that Domo is told of ``starter``'s newer version and wake him with it (once: the note
    is made before; a tool's wakes a day are counted, as a program's own are)."""
    async with factory() as session:
        tool = await session.get(MadeTool, tool_id, with_for_update=True)
        if tool is None or tool.starter_newer == starter.fingerprint:
            return
        zone = (await load_policy_settings(session)).time_zone
        most = await value(session, "wakes_per_day", tool)
        if not await count_wake(session, tool, now, zone, most):
            return
        tool.starter_newer = starter.fingerprint
        await session.commit()
    content: JsonObject = {
        "starter": (
            f"a newer project version of your tool {starter.name} exists; yours, which you "
            "changed, stays as it is. Look at what you have (tool_look); tool_take_starter puts "
            "the project's version in force instead of yours"
        ),
    }
    try:
        await wake_for(deps.launch, None, AskingTool(tool_id, starter.name), content)
    except Exception:
        # Not told: the note is taken back, so that the next round tells him.
        async with factory() as session:
            tool = await session.get(MadeTool, tool_id, with_for_update=True)
            if tool is not None and tool.starter_newer == starter.fingerprint:
                tool.starter_newer = None
                await session.commit()
        raise


async def _one(deps: CheckDeps, factory: SessionFactory, starter: Starter, now: datetime) -> None:
    async with factory() as session:
        kind, tool = await _planned(session, starter)
        tool_id = None if tool is None else tool.id
    if kind == "nothing":
        return
    if kind == "tell":
        assert tool_id is not None
        await _tell(deps, factory, starter, tool_id, now)
        return
    report = await _checked(deps, starter, now)
    if report.sandbox_down:
        logger.info("A starter tool waits for the sandbox: %s", starter.name)
        return
    if not report.passed:
        logger.error("A starter tool failed its checks and was not installed: %s", starter.name)
        return
    async with factory() as session:
        # Looked at again, the row held: what a turn did while the checks ran stands.
        if tool_id is not None:
            await session.get(MadeTool, tool_id, with_for_update=True)
        again, tool = await _planned(session, starter)
        if again != kind:
            return
        if tool is None:
            await _installed(session, starter, report, now)
        else:
            await _replaced(session, tool, starter, report, now)
            await _audit(session, starter.name, "replaced")
        await session.commit()


def starters_pass(
    deps: CheckDeps,
    factory: SessionFactory,
    clock: Callable[[], datetime],
    *,
    root: Path | None = None,
) -> UpkeepPass:
    """The pass of the upkeep that installs the project's starters (``root``: where they are, the
    project's own folder by default) and brings them up (see the module docstring), once the
    sandbox answers; it is tried again at the next round when it does not. A starter that fails
    is logged, never stops the others."""

    async def keep_the_starters(now: datetime) -> None:
        starters = shipped(root)
        if not starters:
            return
        try:
            await deps.launch.sandbox.machine()
        except SandboxUnavailable:
            logger.debug("The starter tools wait: the sandbox did not answer")
            return
        for starter in starters:
            try:
                await _one(deps, factory, starter, clock())
            except Exception as error:
                logger.error(
                    "A starter tool could not be kept (%s): %s", type(error).__name__, starter.name
                )

    return keep_the_starters


async def take_starter(
    session: AsyncSession,
    deps: CheckDeps,
    name: str,
    now: datetime,
    *,
    root: Path | None = None,
    told: JsonObject | None = None,
) -> MadeTool:
    """The shipped version of the starter ``name`` made the one in force of its tool, over
    Domo's own (a tool of the project's removed since is made again): checked first, as the pass
    checks it. Committed. ``StarterRefused`` when no starter has this name, a tool of his own
    holds the name, a change of the tool is being built, the checks do not pass or the sandbox
    does not answer; nothing is written then. ``told`` receives what the change withdrew of the
    yeses given for the operations the tool no longer has or whose risks changed
    (``build_writes.made_current``), for Domo to tell whom it concerns."""
    starter = next((one for one in shipped(root) if one.name == name), None)
    if starter is None:
        raise StarterRefused("the project ships no starter tool of this name", "not_found")
    found = await session.scalars(
        select(MadeTool).where(MadeTool.name == name, MadeTool.state != "removed").with_for_update()
    )
    tool = found.first()
    if tool is not None and tool.origin != "starter":
        raise StarterRefused("a tool of your own has this name: it is not the project's starter")
    if tool is not None and await build_in_progress(session, name) is not None:
        raise StarterRefused("a change of this tool is being made: wait for it, or let it go")
    report = await _checked(deps, starter, now)
    if report.sandbox_down:
        raise StarterRefused("the sandbox does not answer now: try again later")
    if not report.passed:
        raise StarterRefused("the project's version failed its checks: it was not put in force")
    if tool is None:
        tool = await _installed(session, starter, report, now)
    else:
        changed = await _replaced(session, tool, starter, report, now)
        if told is not None:
            told.update(changed)
        await _audit(session, name, "taken")
    await session.commit()
    return tool


__all__ = [
    "STARTERS",
    "Starter",
    "StarterRefused",
    "shipped",
    "starters_pass",
    "take_starter",
]
