"""The yes of a program's operation, and the agreements that last (spec 5.3, 5.8).

When a request of a running program needs a yes (``policy.program.judge_request``), nothing is
done: the run stops there (``stop``: a ``launch_stops`` row, with the arguments of the launch and
their digest), and Domo is woken with what was to be done. He asks, in his own words; the yes he
is given runs the launch again, once (``take_yes``): the same tool, for the same one, with the same
arguments, for that operation and up to its amount. A yes is never used twice.

An operation that costs passes without a yes when a grant on that operation covers it (what was
a standing agreement: ``access.level0.covering_grant``, read through
``madetools.access_of.cost_granted``): kept for that tool, that operation and the same one (a
person, or the house), not withdrawn, within its amount, on its weekdays, and fewer times than it
allows over the current calendar day, ISO week or month in the household's zone, counted on what
was declared under it (``access.question``). It is read under the lock a begin takes on the
spending of the one it spends for (``means.Means._hold_spending``), held until the caller commits
what it declares (``declare``): two launches at once under "once a week" pass once.

What a program says an operation costs is declared (``declare``: ``declared_spending``), apart
from what models cost; the owner's limits read it as ``spent`` (``spent_by``, ``policy.facts``).
A person's own earlier spendings of the same kind (``spent_like``) and their grants on the
tool's operations (``operation_grants``) are what the judge weighs a cost of theirs with
(``offered``)."""

import hashlib
import json
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING, Literal
from zoneinfo import ZoneInfo

from domo_common.sandbox_api import JsonObject
from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from domo_core.access.models import AccessGrant
from domo_core.access.question import times_used
from domo_core.household.settings import load_policy_settings
from domo_core.madetools.models import DeclaredSpending, LaunchStop
from domo_core.policy.asks import Ask
from domo_core.policy.program import Why
from domo_core.policy.rights import Approver

# Whose yes, from the least demanding to the most.
_APPROVERS: tuple[Approver, ...] = ("self", "adult", "owner")

if TYPE_CHECKING:
    from domo_core.madetools.means import LaunchScope

type Period = Literal["day", "week", "month"]


def digest_of(arguments: JsonObject) -> str:
    """The sha256 (hex) of ``arguments`` as canonical JSON: two launches with the same arguments
    have the same digest, whatever the order of their keys."""
    canonical = json.dumps(arguments, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def period_start(per: Period, now: datetime, zone: ZoneInfo | None) -> datetime:
    """When the calendar ``per`` (day, ISO week from Monday, month) that holds ``now`` began, in
    the household's zone (UTC when it is not set)."""
    local = now.astimezone(zone or UTC)
    day = local.date()
    if per == "week":
        day -= timedelta(days=local.isoweekday() - 1)
    elif per == "month":
        day = day.replace(day=1)
    return datetime.combine(day, time(), tzinfo=zone or UTC)


def _for(
    column: InstrumentedAttribute[uuid.UUID | None], for_person_id: uuid.UUID | None
) -> ColumnElement[bool]:
    """That ``column`` is ``for_person_id``'s, or the house's (``NULL``) for ``None``."""
    return column.is_(None) if for_person_id is None else column == for_person_id


async def stop(
    session: AsyncSession,
    scope: "LaunchScope",
    operation: str | None,
    why: Why,
    approver: Approver,
    ask: Ask,
    arguments: JsonObject,
    amount_cents: int | None,
    *,
    occurrence: int = 0,
    answered_before: Sequence[JsonObject] = (),
    declared: Mapping[str, JsonObject] | None = None,
) -> uuid.UUID:
    """The row of a launch stopped for a yes (``launch_stops``), for the tool, or the program run
    by hand, and the one of ``scope`` (``None`` for the house), with the yeses the stopped run was
    given (``answered_before``, each at its place) and the money it had declared, by begin
    (``declared``: ``"<operation>#<occurrence>"`` → ``{"id", "cents"}``); ``occurrence`` is which
    begin of ``operation`` the run was in (from 1; 0 before any). Flushed, its id returned."""
    if scope.tool_id is None and scope.hand_run_id is None:
        raise ValueError("only the launch of a tool or of a program run by hand stops for a yes")
    person = scope.for_whom.person
    row = LaunchStop(
        tool_id=scope.tool_id,
        hand_run_id=None if scope.tool_id is not None else scope.hand_run_id,
        for_person_id=None if person is None else person.id,
        operation=operation,
        occurrence=occurrence,
        amount_cents=amount_cents,
        why=why,
        approver=approver,
        ask=ask,
        arguments=dict(arguments),
        arguments_digest=digest_of(arguments),
        answered_before=list(answered_before),
        declared=dict(declared or {}),
    )
    session.add(row)
    await session.flush()
    return row.id


async def stop_named(
    session: AsyncSession, stop_id: uuid.UUID, *, tool_id: uuid.UUID | None
) -> LaunchStop | None:
    """The stop ``stop_id`` of the tool ``tool_id`` (``None``: of a program run by hand) whose yes
    is not used yet; ``None`` otherwise."""
    row = await session.get(LaunchStop, stop_id, populate_existing=True)
    if row is None or row.tool_id != tool_id or row.yes_used_at is not None:
        return None
    return row


async def take_yes(
    session: AsyncSession,
    stop_id: uuid.UUID,
    *,
    tool_id: uuid.UUID | None,
    for_person_id: uuid.UUID | None,
    arguments: JsonObject,
    given_by: Approver,
    now: datetime | None = None,
) -> LaunchStop | None:
    """The yes given for the stop ``stop_id``, taken once (``yes_used_at`` set, flushed): ``None``
    when it was taken already, or when the stop is of another tool (``tool_id``; ``None``: a
    program run by hand), for someone else, or with other arguments. ``given_by`` is who really
    gave it, as an approver: kept on the stop (``yes_approver``), never more than the stop asked,
    and what the relaunch carries. The row is locked until the caller commits."""
    row = await session.get(LaunchStop, stop_id, with_for_update=True, populate_existing=True)
    if (
        row is None
        or row.yes_used_at is not None
        or row.tool_id != tool_id
        or row.for_person_id != for_person_id
        or row.arguments_digest != digest_of(arguments)
    ):
        return None
    row.yes_used_at = now or datetime.now(UTC)
    asked = _APPROVERS.index(row.approver)
    row.yes_approver = _APPROVERS[min(asked, _APPROVERS.index(given_by))]
    await session.flush()
    return row


async def declare(
    session: AsyncSession,
    *,
    for_person_id: uuid.UUID | None,
    tool_id: uuid.UUID | None,
    operation: str,
    amount_cents: int,
    grant_id: uuid.UUID | None,
    at: datetime,
) -> uuid.UUID | None:
    """Keep what a program said an operation let through costs (``declared_spending``), of the
    tool ``tool_id`` (``None``: a program run by hand), with the grant on that operation it passed
    under (``None``: a yes); its id. Nothing for nothing spent. Flushed."""
    if amount_cents <= 0:
        return None
    row = DeclaredSpending(
        for_person_id=for_person_id,
        tool_id=tool_id,
        operation=operation,
        amount_cents=amount_cents,
        grant_id=grant_id,
        at=at,
    )
    session.add(row)
    await session.flush()
    return row.id


async def carried_over(
    session: AsyncSession, declaration: DeclaredSpending, now: datetime, zone: ZoneInfo | None
) -> bool:
    """Whether ``declaration`` passed under a grant counted per period in an earlier period of it
    (its day, week or month) than the one that holds ``now``: let through now, it is a use of this
    period, to be read under the grants again like any other."""
    if declaration.grant_id is None:
        return False
    grant = await session.get(AccessGrant, declaration.grant_id)
    if grant is None or grant.per not in ("day", "week", "month"):
        return False
    per: Period = "day" if grant.per == "day" else "week" if grant.per == "week" else "month"
    return declaration.at < period_start(per, now, zone)


async def declare_again(
    session: AsyncSession,
    declaration_id: uuid.UUID,
    *,
    amount_cents: int,
    grant_id: uuid.UUID | None,
    at: datetime,
) -> None:
    """The declaration an earlier run made for a begin, as a relaunch lets that begin through:
    what it costs now (lower, or more after its own yes), what it passes under now, and counted
    in the period it is spent in. The ledger holds, for each begin, what was really let through
    last, once. Flushed."""
    row = await session.get(DeclaredSpending, declaration_id, with_for_update=True)
    if row is not None:
        row.amount_cents = amount_cents
        row.grant_id = grant_id
        row.at = at
        await session.flush()


async def spent_by(
    session: AsyncSession,
    for_person_id: uuid.UUID | None,
    now: datetime,
    zone: ZoneInfo | None,
    *,
    leaving_out: uuid.UUID | None = None,
) -> dict[str, int]:
    """What programs declared spending for ``for_person_id`` (``None``: the house), in cents, over
    the current calendar day, ISO week and month in the household's zone; without the declaration
    ``leaving_out`` (a relaunch's begin whose money it is: counted once, as the begin's amount)."""
    starts = {per: period_start(per, now, zone) for per in ("day", "week", "month")}
    amount = DeclaredSpending.amount_cents
    at = DeclaredSpending.at
    row = (
        await session.execute(
            select(
                func.coalesce(func.sum(amount).filter(at >= starts["day"]), 0),
                func.coalesce(func.sum(amount).filter(at >= starts["week"]), 0),
                func.coalesce(func.sum(amount).filter(at >= starts["month"]), 0),
            ).where(
                _for(DeclaredSpending.for_person_id, for_person_id),
                at >= min(starts.values()),
                *([] if leaving_out is None else [DeclaredSpending.id != leaving_out]),
            )
        )
    ).one()
    day, week, month = (int(value) for value in row)
    return {"day": day, "week": week, "month": month}


async def spent_like(
    session: AsyncSession,
    *,
    person_id: uuid.UUID,
    tool_id: uuid.UUID | None,
    operation: str,
    limit: int = 5,
) -> list[tuple[date, int]]:
    """The person's own last ``limit`` spendings for ``operation`` of the tool ``tool_id``
    (``None``: of programs run by hand), the latest first: each by its day in the household's
    zone and its amount in cents. Never anyone else's: what the yes-judge weighs a cost of theirs
    with (habit)."""
    zone = (await load_policy_settings(session)).time_zone or UTC
    found = await session.execute(
        select(DeclaredSpending.at, DeclaredSpending.amount_cents)
        .where(
            DeclaredSpending.for_person_id == person_id,
            _for(DeclaredSpending.tool_id, tool_id),
            DeclaredSpending.operation == operation,
        )
        .order_by(DeclaredSpending.at.desc(), DeclaredSpending.id)
        .limit(limit)
    )
    return [(at.astimezone(zone).date(), amount) for at, amount in found.all()]


def operation_scope(tool_id: uuid.UUID, operation: str) -> str:
    """The scope of a grant on ``operation`` of the tool ``tool_id`` (``access.level0``: what was
    a standing agreement)."""
    return f"{tool_id}:{operation}"


def operation_of(scope: str) -> tuple[uuid.UUID, str] | None:
    """The tool and the operation a grant's scope names (``operation_scope``); ``None``: not one."""
    tool, _, operation = scope.partition(":")
    try:
        return uuid.UUID(tool), operation
    except ValueError:
        return None


def weekdays_told(row: AccessGrant) -> tuple[int, ...] | None:
    """A grant's days as an agreement says them, Monday 1 to Sunday 7; ``None``: any day."""
    return tuple(day + 1 for day in row.weekdays) if row.weekdays else None


async def operation_grants(
    session: AsyncSession, *, person_id: uuid.UUID, tool_id: uuid.UUID, now: datetime
) -> list[tuple[AccessGrant, str, int]]:
    """The person's own grants on operations of the tool ``tool_id`` that still count (their
    agreements), the oldest first: each with its operation and how many of its times were used in
    its period of now (counted by the code, in the household's zone). What the judge weighs a cost
    of theirs with (``offered``)."""
    settings = await load_policy_settings(session)
    local = now.astimezone(settings.time_zone) if settings.time_zone else now
    rows = await session.scalars(
        select(AccessGrant)
        .where(
            AccessGrant.subject_kind == "person",
            AccessGrant.person_id == person_id,
            AccessGrant.scope_kind == "operation",
            AccessGrant.scope.startswith(f"{tool_id}:"),
            AccessGrant.ended_at.is_(None),
        )
        .order_by(AccessGrant.created_at, AccessGrant.id)
    )
    found: list[tuple[AccessGrant, str, int]] = []
    for row in rows.all():
        on = operation_of(row.scope)
        if on is not None:
            found.append((row, on[1], await times_used(session, row, local, None)))
    return found
