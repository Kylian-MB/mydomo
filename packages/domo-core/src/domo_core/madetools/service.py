"""Looking up and keeping the tools Domo makes: builds, tools and their launches.

Nothing here runs a tool or judges who may launch one: a tool is Domo's, every ready one is
returned (``ready_tools``) and the barrier decides, later, who it may be launched for. None of the
functions commits: the caller owns the transaction. A tool's code is never put in an audit entry
or a log; nothing here knows the web.
"""

import hashlib
import uuid
from datetime import UTC, datetime
from typing import Final
from zoneinfo import ZoneInfo

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.accounts.models import Person
from domo_core.accounts.sessions import is_active
from domo_core.audit.log import append_audit
from domo_core.madetools.models import (
    MadeTool,
    MadeToolTrigger,
    MadeToolVersion,
    ToolBuild,
)

MAX_REASON: Final = 300
IN_PROGRESS: Final = ("waiting", "building")


def fingerprint(code: str) -> str:
    """The sha256 of a tool's code, in hex."""
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


async def build_in_progress(session: AsyncSession, name: str) -> ToolBuild | None:
    """The build of the tool ``name`` that is waiting or building, if there is one."""
    found = await session.execute(
        select(ToolBuild).where(ToolBuild.name == name, ToolBuild.state.in_(IN_PROGRESS))
    )
    return found.scalar_one_or_none()


async def open_build(
    session: AsyncSession,
    *,
    name: str,
    purpose: str,
    opened_by: uuid.UUID | None,
    examples: list[object],
    now: datetime,
    tool_id: uuid.UUID | None = None,
    from_run_id: uuid.UUID | None = None,
) -> ToolBuild:
    """Opens the build of the tool ``name`` (``opened_by``: in whose turn, whose key pays for
    it; ``None``: Domo on his own, the house's, the owner's key pays), starting from the program
    run by hand ``from_run_id`` when one is given, or gives back the one already waiting or
    building for that name (the database holds one per name, so two turns at once open one)."""
    existing = await build_in_progress(session, name)
    if existing is not None:
        return existing
    build = ToolBuild(
        name=name,
        purpose=purpose,
        opened_by=opened_by,
        examples=examples,
        tool_id=tool_id,
        from_run_id=from_run_id,
        last_progress_at=now,
        created_at=now,
    )
    try:
        async with session.begin_nested():
            session.add(build)
            await session.flush()
    except IntegrityError:
        # Another turn opened this name between the look and the insert.
        winner = await build_in_progress(session, name)
        if winner is None:
            raise
        return winner
    return build


async def builds_in_progress(session: AsyncSession) -> list[ToolBuild]:
    """The builds waiting or building, the oldest first."""
    found = await session.execute(
        select(ToolBuild)
        .where(ToolBuild.state.in_(IN_PROGRESS))
        .order_by(ToolBuild.created_at, ToolBuild.id)
    )
    return list(found.scalars())


async def ready_tools(session: AsyncSession) -> list[MadeTool]:
    """Every ready tool, by name: they are all Domo's, offered in anyone's turn (the barrier
    says who may use one). A tool is ready when its version in force is too (a tool without one is
    not offered)."""
    found = await session.execute(
        select(MadeTool)
        .join(MadeToolVersion, MadeToolVersion.id == MadeTool.current_version_id)
        .where(MadeTool.state == "ready", MadeToolVersion.state == "ready")
        .order_by(MadeTool.name)
    )
    return list(found.scalars())


async def project_starters(session: AsyncSession) -> frozenset[str]:
    """The names of the starters whose version in force is the project's own code (its
    fingerprint is the starter's): a starter Domo changed is his, and is not among them."""
    found = await session.execute(
        select(MadeTool.name)
        .join(MadeToolVersion, MadeToolVersion.id == MadeTool.current_version_id)
        .where(
            MadeTool.origin == "starter",
            MadeTool.starter_fingerprint.is_not(None),
            MadeToolVersion.fingerprint == MadeTool.starter_fingerprint,
        )
    )
    return frozenset(found.scalars())


async def tool_named(session: AsyncSession, name: str) -> MadeTool | None:
    """The tool called ``name`` in whatever state but removed (a removed tool frees its name)."""
    found = await session.execute(
        select(MadeTool).where(MadeTool.name == name, MadeTool.state != "removed")
    )
    return found.scalar_one_or_none()


async def set_aside(session: AsyncSession, tool: MadeTool, now: datetime, *, reason: str) -> None:
    """Sets the tool aside: it is no longer offered nor launched until it is made ready again (a
    new version that passed its checks). Its triggers are kept, paused: the upkeep neither fires
    nor moves them while it is aside, and once it is ready again a time that came meanwhile fires
    once, then its repeat goes on (``madetools.triggers``). ``reason`` (kept on the tool, at most
    300 characters) says nothing of the code."""
    tool.aside_reason = reason[:MAX_REASON] or None
    tool.state = "set_aside"
    tool.changed_at = now
    await session.flush()


async def count_launch(
    session: AsyncSession, tool: MadeTool, now: datetime, zone: ZoneInfo | None, most: int
) -> bool:
    """Counts a launch of the tool on the household's day (in ``zone``, else UTC): False, and
    nothing counted, once it was launched ``most`` times that day (its ``launches_per_day``, a
    setting of Domo's)."""
    await session.refresh(tool, with_for_update=True)
    _on_the_day(tool, now, zone)
    if tool.launches_today >= most:
        return False
    tool.launches_today += 1
    await session.flush()
    return True


def _on_the_day(tool: MadeTool, now: datetime, zone: ZoneInfo | None) -> None:
    """The counts of the day of ``tool`` start again on a new day of the household (in ``zone``,
    else UTC)."""
    day = now.astimezone(UTC if zone is None else zone).date()
    if tool.launches_day != day:
        tool.launches_day = day
        tool.launches_today = 0
        tool.wakes_today = 0


async def count_wake(
    session: AsyncSession, tool: MadeTool, now: datetime, zone: ZoneInfo | None, most: int
) -> bool:
    """Counts a time the tool asks to wake Domo, on the household's day (in ``zone``, else UTC):
    False, and nothing counted, once it asked ``most`` times that day (its ``wakes_per_day``, a
    setting of Domo's: each wake is a turn of a model, paid)."""
    await session.refresh(tool, with_for_update=True)
    _on_the_day(tool, now, zone)
    if tool.wakes_today >= most:
        return False
    tool.wakes_today += 1
    await session.flush()
    return True


async def cancel_triggers_of(session: AsyncSession, tool_ids: list[uuid.UUID]) -> int:
    """Cancels the triggers that wait of the tools ``tool_ids`` (they never fire again). How many
    were cancelled. Flushed, not committed."""
    if not tool_ids:
        return 0
    cancelled = await session.execute(
        update(MadeToolTrigger)
        .where(MadeToolTrigger.tool_id.in_(tool_ids), MadeToolTrigger.state == "waiting")
        .values(state="cancelled")
        .returning(MadeToolTrigger.id)
        .execution_options(synchronize_session=False)
    )
    return len(cancelled.all())


NOT_CHECKED: Final = "its build ended before its checks could run"
# Where a version keeps that its build's purpose and examples were replaced after it
# (``rewrite_build``): its report and its digest are of the old words, no round reads them.
BEFORE_REWRITE: Final = "before_rewrite"
REWRITTEN: Final = "madetool.build_rewritten"


async def payer_of(session: AsyncSession, build: ToolBuild, now: datetime) -> Person | None:
    """Who pays the rounds of ``build`` at ``now``, as the build pass reads it: the one who
    opened it while they are of the house; else (a build the assistant opened on his own, or
    whose opener left) the one the house's builds are paid by, the active holder of the house;
    ``None`` when there is nobody. The pause of a build is that person's brake
    (``tools.made_tools``: only their own correction clears it)."""
    if build.opened_by is not None:
        opener = await session.get(Person, build.opened_by)
        if opener is not None and is_active(opener, now):
            return opener
    found = await session.scalars(select(Person).where(Person.role == "owner"))
    return next((person for person in found.all() if is_active(person, now)), None)


async def rewrite_build(
    session: AsyncSession,
    build: ToolBuild,
    *,
    purpose: str,
    examples: list[object],
    now: datetime,
    keep_the_pace: bool,
    actor: str,
) -> ToolBuild | None:
    """The build in progress ``build`` takes ``purpose`` and ``examples`` instead of its own,
    under its row's lock; ``None``, and nothing is touched, when it is no longer in progress
    once the lock is held (it became ready or was abandoned meanwhile: an ended build is never
    set back to waiting). It is ``waiting`` again with ``now`` as its progress, so that the worker
    that held it loses it at its next write (``build_writes``) and the next pass takes it (a build
    left ``building`` would wait until it is stale). Its rounds, its waits, its tool, the run it
    started from and who opened it stay (meant: whoever corrects it, the one who opened it still
    pays). Its run of refusals and its pause start again, unless ``keep_the_pace`` (a turn nobody
    asked for: a wake buys no free rounds; or someone who did not open it: the pause is the
    brake of the one who pays). Its version waiting for its checks is refused
    (``refuse_unchecked``), and every version it has so far is marked ``BEFORE_REWRITE``: the
    next round is sent no report of the old words, and the same code may be submitted again
    (``build._last_report``). Audited (``REWRITTEN``, by ``actor``): the tool's name and how many
    examples, never a word of them. Flushed, not committed."""
    await session.flush()
    await session.refresh(build, with_for_update=True)
    if build.state not in IN_PROGRESS:
        return None
    build.purpose = purpose
    build.examples = examples
    build.state = "waiting"
    build.last_progress_at = now
    if not keep_the_pace:
        build.refused_in_a_row = 0
        build.not_before = None
    await refuse_unchecked(session, [build.id])
    found = await session.scalars(
        select(MadeToolVersion)
        .where(MadeToolVersion.build_id == build.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    for version in found.all():
        version.checks = {**version.checks, BEFORE_REWRITE: True}
    await session.flush()
    await append_audit(
        session,
        actor=actor,
        action=REWRITTEN,
        details={"tool": build.name, "examples": len(examples)},
    )
    return build


async def refuse_unchecked(session: AsyncSession, build_ids: list[uuid.UUID]) -> None:
    """The versions of the builds ``build_ids`` that still wait for their checks (``checking``)
    are refused: their build ended (abandoned, or its tool removed). Flushed, not committed."""
    if not build_ids:
        return
    await session.execute(
        update(MadeToolVersion)
        .where(MadeToolVersion.build_id.in_(build_ids), MadeToolVersion.state == "checking")
        .values(state="refused", checks={"passed": False, "not_checked": NOT_CHECKED})
        .execution_options(synchronize_session=False)
    )
