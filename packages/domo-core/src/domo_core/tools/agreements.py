"""``agreement_keep`` and ``agreement_drop``: the agreements that last (spec 5.3, 2026-11-18).

A person may let an operation of one of Domo's tools that costs pass without being asked each
time: "order without asking me on Fridays, up to 40 euros" is ``{"tool": "t_order", "operation":
"order", "amount_cents_at_most": 4000, "times": 1, "per": "week", "weekdays": [5], "for": "me"}``.
It is a grant on that operation (design of step 3, part 3.8: "des clés avec un montant, un nombre
de fois, des jours"; ``access_grants``, scope ``operation``, ``<tool id>:<operation>``): level 0
reads it when a launch begins that operation (``madetools.access_of.cost_granted``), never a
model: within its amount, on its weekdays (the tool says them Monday 1 to Sunday 7; a grant keeps
them Monday 0 to Sunday 6, in the household's zone), and its times per calendar day, ISO week or
month (``access_grants.per``, counted on what was declared under it). It is the person's own
grant (``me``), everyone's, a guest's too, given by them on themselves; for the house (``house``:
a grant on the assistant, whose launches spend for the house) at once by whom the rights allow
``house.set`` (the owner by default), or by Domo himself in a turn he acts in on his own, and
written as the assistant's (``set_by`` ``domo``: the house's spending is his to let pass once that
was allowed); anyone else's waits for the owner's yes, as Domo's request (``AsksItsYes``,
ruling R17, Task 27: ``ToolContext.may_set_for_the_house``), and is never kept without it. In such
a turn of his own nobody asked: an agreement is the house's, and one for the person whose
conversation it is (said so) is refused. Who may not launch a tool may not keep one on it (the
owner closed it to them, or to Domo: ``not_possible``). ``agreement_drop`` withdraws one: one's
own, or the house's the same way. Both are judged and shown like the other actions; what they
describe holds the tool's name, the operation and the bounds, never more.

The context of a turn lists the person's agreements, and the house's to the owner, as data
(``agreements_of``)."""

import uuid
from typing import Final, Literal, cast

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.actor import Actor, domo_actor
from domo_core.access.gate import gate_of
from domo_core.access.grants import Bounds, NotAllowed, On, end, give
from domo_core.access.models import AccessGrant
from domo_core.actions.catalog import MADE_PREFIX
from domo_core.actions.described import DescribedAction, FactValue
from domo_core.actions.open_catalog import load_policy
from domo_core.confirmations.asks import Asked
from domo_core.llm.types import JsonObject, ToolDefinition
from domo_core.madetools.models import OFFERED_PREFIX, MadeTool
from domo_core.madetools.risks import operations_of
from domo_core.madetools.service import tool_named
from domo_core.madetools.yes import operation_of, operation_scope, weekdays_told
from domo_core.prompts import AgreementLine
from domo_core.tools.context import (
    HOUSE_SET_ON_A_YES,
    InvalidArguments,
    ToolContext,
    ToolOutcome,
    WaitsForAYes,
    set_on_a_yes,
)

# The most an agreement lets through in one operation, in cents, and the most times per period.
MOST_CENTS: Final = 10_000_000
MOST_TIMES: Final = 1000
type Per = Literal["day", "week", "month"]
_PERIODS: Final[tuple[Per, ...]] = ("day", "week", "month")
_FOR: Final = ("me", "house")
_KEEP_KEYS: Final = frozenset(
    {"tool", "operation", "amount_cents_at_most", "times", "per", "weekdays", "for"}
)

_NO_TOOL: Final = "no tool of yours has this name"
_NO_OPERATION: Final = "this tool has no operation of this name"
_COSTS_NOTHING: Final = "this operation costs nothing: it needs no agreement"
_CLOSED: Final = "this tool is not open to the person: no agreement is kept on it. Nothing was done"
_HOUSE_NEEDS_THE_OWNER: Final = (
    "an agreement for the house is kept or withdrawn at once by the owner, by whom the rights "
    "allow it, or by you on your own; anyone else's waits for the owner's yes: call it on its "
    "own, and it waits for it. Nothing was done"
)
_NOT_YOURS: Final = "no agreement of theirs has this id"
_NOBODY_ASKED: Final = (
    "nobody asked you here, you act on your own: an agreement you keep here is the house's "
    "(for: house). Nothing was done"
)


class _Kept:
    """The arguments of an ``agreement_keep``, checked."""

    def __init__(self, arguments: JsonObject) -> None:
        if (
            not {"tool", "operation", "amount_cents_at_most", "times", "per"} <= set(arguments)
            or not set(arguments) <= _KEEP_KEYS
        ):
            raise InvalidArguments(
                "invalid",
                "the arguments are tool, operation, amount_cents_at_most, times, per, and "
                "weekdays and for",
            )
        tool, operation = arguments["tool"], arguments["operation"]
        if not isinstance(tool, str) or not isinstance(operation, str):
            raise InvalidArguments("invalid", "tool and operation are names")
        self.tool = tool.removeprefix(OFFERED_PREFIX)
        self.operation = operation
        self.amount = _whole(arguments["amount_cents_at_most"], MOST_CENTS, "amount_cents_at_most")
        self.times = _whole(arguments["times"], MOST_TIMES, "times")
        per: Per
        match arguments["per"]:
            case "day":
                per = "day"
            case "week":
                per = "week"
            case "month":
                per = "month"
            case _:
                raise InvalidArguments("invalid", "per is day, week or month")
        self.per: Per = per
        self.weekdays = _weekdays(arguments.get("weekdays"))
        whose = arguments.get("for")
        if whose is not None and whose not in _FOR:
            raise InvalidArguments("invalid", "for is me or house")
        self.for_house = whose == "house"
        # Said, not left to the default: in a turn of Domo's own, "me" is refused.
        self.for_me = whose == "me"


def _whole(value: object, most: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= most:
        raise InvalidArguments("invalid", f"{name} is a whole number from 1 to {most}")
    return value


def _weekdays(value: object) -> list[int] | None:
    if value is None:
        return None
    if not isinstance(value, list):
        raise InvalidArguments("invalid", "weekdays is a list of days, Monday 1 to Sunday 7")
    days = cast(list[object], value)
    if (
        not days
        or any(
            isinstance(day, bool) or not isinstance(day, int) or not 1 <= day <= 7 for day in days
        )
        or len(set(cast(list[int], days))) != len(days)
    ):
        raise InvalidArguments(
            "invalid", "weekdays is a list of days, Monday 1 to Sunday 7, each once"
        )
    return sorted(cast(list[int], days))


_WAITS_FOR_THE_OWNER: Final = WaitsForAYes(
    approver="owner", asked=Asked("yes", "approver", None), domo_asks=True
)


async def _may_launch(session: AsyncSession, ctx: ToolContext, name: str) -> bool:
    """Whether the person may launch the tool ``name`` (Domo himself in a turn he acts in on
    his own, ``ToolContext.turn_subject``; the owner may close a tool to someone): who may not
    launch it keeps no agreement on it (the base, or a lock on it)."""
    policy = await load_policy(session, ctx.policy)
    gate = await gate_of(session, ctx.turn_subject, policy, ctx.clock())
    return gate.open(f"{MADE_PREFIX}{name}")


async def _keepable(session: AsyncSession, kept: _Kept, ctx: ToolContext) -> MadeTool:
    """The tool the agreement is on, once it may be kept (see the module docstring); one for the
    house that waits for the owner's yes is not refused here (``_needs_the_owner``)."""
    if ctx.on_his_own:
        if kept.for_me:
            raise InvalidArguments("not_possible", _NOBODY_ASKED)
        # Nobody asked: it is the house's.
        kept.for_house = True
    tool = await tool_named(session, kept.tool)
    if tool is None:
        raise InvalidArguments("not_found", _NO_TOOL)
    if not await _may_launch(session, ctx, tool.name):
        raise InvalidArguments("not_possible", _CLOSED)
    operation = operations_of(tool.operations).get(kept.operation)
    if operation is None:
        raise InvalidArguments("not_found", _NO_OPERATION)
    if not operation.risks.costs:
        raise InvalidArguments("invalid", _COSTS_NOTHING)
    return tool


def _kept_described(kept: _Kept, tool: MadeTool) -> DescribedAction:
    facts: dict[str, FactValue] = {
        "tool": tool.name,
        "operation": kept.operation,
        "amount_cents_at_most": kept.amount,
        "times": kept.times,
        "per": kept.per,
        "for_house": kept.for_house,
    }
    return DescribedAction(
        connector="core",
        action_type=AgreementKeep.action_type,
        target=None,
        effect="own_requests",
        destination="household",
        facts=facts,
    )


class AgreementKeep:
    """Keep an agreement that lasts (see the module docstring)."""

    definition = ToolDefinition(
        name="agreement_keep",
        description=(
            "Keep a standing agreement: an operation of one of your tools that costs money passes "
            "without asking each time, within its bounds (an amount in cents at most, a number of "
            "times per day, week or month, and the weekdays it may happen on, Monday 1 to Sunday "
            '7). For the person you talk with ("me"), or for the house ("house": the launches '
            "made for the house: kept at once by whom the owner's rules allow it, or by you "
            "when you act on your own; anyone else's waits for the owner's yes). The tool "
            "is yours and serves anyone; someone it is closed to keeps no agreement on it. For a "
            "person, only when they asked for it in their words."
        ),
        parameters={
            "type": "object",
            "properties": {
                "tool": {"type": "string", "description": "The tool (t_<name>)."},
                "operation": {"type": "string", "description": "The operation of the tool."},
                "amount_cents_at_most": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MOST_CENTS,
                    "description": "The most it may cost each time, in cents of euros.",
                },
                "times": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MOST_TIMES,
                    "description": "How many times per period at most.",
                },
                "per": {"type": "string", "enum": list(_PERIODS)},
                "weekdays": {
                    "type": "array",
                    "items": {"type": "integer", "minimum": 1, "maximum": 7},
                    "description": "The days it may happen on (Monday 1 to Sunday 7); any day "
                    "when left out.",
                },
                "for": {"type": "string", "enum": list(_FOR)},
            },
            "required": ["tool", "operation", "amount_cents_at_most", "times", "per"],
            "additionalProperties": False,
        },
    )
    action_type = "agreement.keep"

    async def describe(
        self, arguments: JsonObject, actor: Actor, ctx: ToolContext
    ) -> DescribedAction:
        kept = _Kept(arguments)
        async with ctx.session_factory() as session:
            tool = await _keepable(session, kept, ctx)
        return _kept_described(kept, tool)

    async def _needs_the_owner(self, arguments: JsonObject, ctx: ToolContext) -> bool:
        kept = _Kept(arguments)
        async with ctx.session_factory() as session:
            await _keepable(session, kept, ctx)
            return kept.for_house and not await ctx.may_set_for_the_house(session)

    async def waits_for(self, arguments: JsonObject, ctx: ToolContext) -> WaitsForAYes | None:
        """One for the house asked by someone who may not set it: Domo's request waiting for the
        owner's yes (ruling R17), never refused. Any other: ``None``."""
        return _WAITS_FOR_THE_OWNER if await self._needs_the_owner(arguments, ctx) else None

    async def never_a_step(self, arguments: JsonObject, ctx: ToolContext) -> str | None:
        """One that waits for the owner's yes is never a step of a chain (``NeverAStep``)."""
        return _HOUSE_NEEDS_THE_OWNER if await self._needs_the_owner(arguments, ctx) else None

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        kept = _Kept(arguments)
        async with ctx.session_factory() as session:
            tool = await _keepable(session, kept, ctx)
            told_after = False
            if kept.for_house:
                if not await ctx.may_set_for_the_house(session):
                    # Run without the owner's yes: nothing is kept.
                    raise InvalidArguments("not_possible", _HOUSE_NEEDS_THE_OWNER)
                told_after = await set_on_a_yes(session, ctx)
            bounds = Bounds(
                # A grant counts its days from Monday 0.
                weekdays=() if kept.weekdays is None else [day - 1 for day in kept.weekdays],
                amount_cents_at_most=kept.amount,
                times=kept.times,
                per=kept.per,
            )
            try:
                row = await give(
                    session,
                    domo_actor() if kept.for_house else ctx.turn_subject,
                    On("assistant") if kept.for_house else On("person", person_id=ctx.person.id),
                    "operation",
                    operation_scope(tool.id, kept.operation),
                    f"a standing agreement on {tool.name}, {kept.operation}",
                    bounds,
                )
            except NotAllowed as refused:
                raise InvalidArguments("not_possible", f"{refused}. Nothing was done") from None
            agreement_id = row.id
            await session.commit()
        told: JsonObject = {"agreement": str(agreement_id)}
        if told_after:
            told["detail"] = HOUSE_SET_ON_A_YES
        return ToolOutcome(
            status="done",
            model_result=told,
            card={"key": "action.card.done.agreement.keep", "params": {}},
        )


def _drop_argument(arguments: JsonObject) -> uuid.UUID:
    if set(arguments) != {"id"}:
        raise InvalidArguments("invalid", 'the only argument is "id"')
    try:
        return uuid.UUID(str(arguments["id"]))
    except ValueError:
        raise InvalidArguments("invalid", "id is the id of an agreement") from None


async def _droppable(
    session: AsyncSession, agreement_id: uuid.UUID, ctx: ToolContext, *, lock: bool = False
) -> AccessGrant:
    """The agreement ``agreement_id`` in force (a grant on an operation), when this turn may
    withdraw it: one's own, or the house's (Domo on his own withdraws only the house's there);
    whether the house's may be withdrawn at once is ``_house_needs_the_owner``'s to say."""
    row = await session.get(AccessGrant, agreement_id, with_for_update=lock)
    if row is None or row.ended_at is not None or row.scope_kind != "operation":
        raise InvalidArguments("not_found", _NOT_YOURS)
    if row.subject_kind == "assistant":
        return row
    if row.subject_kind != "person" or row.person_id != ctx.person.id or ctx.on_his_own:
        raise InvalidArguments("not_found", _NOT_YOURS)
    return row


def _for_house(row: AccessGrant) -> bool:
    return row.subject_kind == "assistant"


async def _house_needs_the_owner(session: AsyncSession, row: AccessGrant, ctx: ToolContext) -> bool:
    """Whether withdrawing ``row`` waits for the owner's yes: the house's, asked by someone who
    may not set it (ruling R17)."""
    return _for_house(row) and not await ctx.may_set_for_the_house(session)


class AgreementDrop:
    """Withdraw an agreement that lasts (see the module docstring)."""

    definition = ToolDefinition(
        name="agreement_drop",
        description=(
            "Withdraw a standing agreement (agreement_keep), by its id: from then on that "
            "operation is asked again. The person's own, or the house's: at once by whom the "
            "owner's rules allow it, or by you on your own; anyone else's waits for the owner's "
            "yes."
        ),
        parameters={
            "type": "object",
            "properties": {"id": {"type": "string", "description": "The agreement's id."}},
            "required": ["id"],
            "additionalProperties": False,
        },
    )
    action_type = "agreement.drop"

    async def describe(
        self, arguments: JsonObject, actor: Actor, ctx: ToolContext
    ) -> DescribedAction:
        agreement_id = _drop_argument(arguments)
        async with ctx.session_factory() as session:
            row = await _droppable(session, agreement_id, ctx)
        return DescribedAction(
            connector="core",
            action_type=self.action_type,
            target=None,
            effect="own_requests",
            destination="household",
            facts={"for_house": _for_house(row)},
        )

    async def _needs_the_owner(self, arguments: JsonObject, ctx: ToolContext) -> bool:
        agreement_id = _drop_argument(arguments)
        async with ctx.session_factory() as session:
            row = await _droppable(session, agreement_id, ctx)
            return await _house_needs_the_owner(session, row, ctx)

    async def waits_for(self, arguments: JsonObject, ctx: ToolContext) -> WaitsForAYes | None:
        """The house's, withdrawn by someone who may not set it: Domo's request waiting for the
        owner's yes (ruling R17). Any other: ``None``."""
        return _WAITS_FOR_THE_OWNER if await self._needs_the_owner(arguments, ctx) else None

    async def never_a_step(self, arguments: JsonObject, ctx: ToolContext) -> str | None:
        """One that waits for the owner's yes is never a step of a chain (``NeverAStep``)."""
        return _HOUSE_NEEDS_THE_OWNER if await self._needs_the_owner(arguments, ctx) else None

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        agreement_id = _drop_argument(arguments)
        async with ctx.session_factory() as session:
            row = await _droppable(session, agreement_id, ctx, lock=True)
            if await _house_needs_the_owner(session, row, ctx):
                # Run without the owner's yes: nothing is withdrawn.
                raise InvalidArguments("not_possible", _HOUSE_NEEDS_THE_OWNER)
            # The house's was written as the assistant's: he ends it once that was allowed.
            by = domo_actor() if _for_house(row) else ctx.turn_subject
            try:
                await end(session, by, row, ctx.clock())
            except NotAllowed as refused:
                raise InvalidArguments("not_possible", f"{refused}. Nothing was done") from None
            await session.commit()
        return ToolOutcome(
            status="done",
            model_result={"withdrawn": str(agreement_id)},
            card={"key": "action.card.done.agreement.drop", "params": {}},
        )


async def _in_force(
    session: AsyncSession, person_id: uuid.UUID | None, *, house: bool
) -> list[AccessGrant]:
    """The grants on operations in force of ``person_id`` (``None``: nobody's), and the house's
    when ``house``, the oldest first."""
    whose = (AccessGrant.subject_kind == "person") & (AccessGrant.person_id == person_id)
    if house:
        whose = whose | (AccessGrant.subject_kind == "assistant")
    found = await session.scalars(
        select(AccessGrant)
        .where(whose, AccessGrant.scope_kind == "operation", AccessGrant.ended_at.is_(None))
        .order_by(AccessGrant.created_at, AccessGrant.id)
    )
    return list(found.all())


async def agreements_of(
    session: AsyncSession, ctx_person_id: uuid.UUID, *, owner: bool
) -> tuple[AgreementLine, ...]:
    """The agreements in force of the person ``ctx_person_id``, and the house's when they are the
    owner, the oldest first: each as the context gives it (``prompts.AgreementLine``, data). An
    agreement on a tool removed is left out."""
    grants = await _in_force(session, ctx_person_id, house=owner)
    on = {row.id: operation_of(row.scope) for row in grants}
    tool_ids = {found[0] for found in on.values() if found is not None}
    tools = await session.execute(
        select(MadeTool.id, MadeTool.name).where(
            MadeTool.id.in_(sorted(tool_ids)), MadeTool.state != "removed"
        )
    )
    names = {tool_id: name for tool_id, name in tools.all()}
    lines: list[AgreementLine] = []
    for row in grants:
        found = on[row.id]
        if found is None or found[0] not in names or row.times is None or row.per is None:
            continue
        lines.append(
            AgreementLine(
                id=str(row.id),
                tool=f"{OFFERED_PREFIX}{names[found[0]]}",
                operation=found[1],
                amount_cents_at_most=row.amount_cents_at_most or 0,
                times=row.times,
                per=row.per,
                weekdays=weekdays_told(row),
                for_house=_for_house(row),
            )
        )
    return tuple(lines)
