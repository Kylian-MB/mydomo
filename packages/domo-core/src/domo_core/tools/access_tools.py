"""The assistant writes access himself (design of step 3, part 3.5): ``access_give`` and
``access_withdraw`` (a grant: what someone may do beyond natural access), ``lock_set`` and
``lock_lift`` (a lock: what someone may not do, whatever else they hold), and ``access_look``.

Who may write what is ``access.grants``'s, in code: a grant by the one a thing belongs to, on it,
by the owner on what is the house's; the assistant by roles only; a lock by the owner on anyone, an
adult on a child, anyone on what is theirs. Whether it is done now is access's, as any call: giving
and lifting open rights (the fact ``opens_rights``: the owner's word, else the judge), and words
from outside alone never do it (level 0). A call judged as the assistant's own idea writes as him
(``ToolContext.acting``). The words of who asked are kept on the row, with the reason."""

import uuid
from dataclasses import replace
from datetime import UTC, datetime
from typing import Final, Literal, cast

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.actor import Actor
from domo_core.access.grants import Bounds, NotAllowed, On, ScopeKind, end, give, set_lock
from domo_core.access.models import AccessGrant, AccessLock
from domo_core.access.question import OPENS_RIGHTS
from domo_core.actions.catalog import KNOWN_ACTIONS
from domo_core.actions.described import DescribedAction
from domo_core.household.service import resolve_person
from domo_core.household.settings import load_policy_settings
from domo_core.llm.types import JsonObject, ToolDefinition
from domo_core.madetools.models import MadeTool
from domo_core.people.made_roles import name_key
from domo_core.people.models import MadeRole
from domo_core.tools.context import InvalidArguments, ToolContext, ToolOutcome
from domo_core.world.models import Place, Thing

# The longest reason and words kept on a row (the table's own bound).
MAX_WORDS: Final = 300
_WHO: Final = ("person", "role", "everyone", "someone")
_WHAT: Final = ("thing", "room", "kind", "action", "everything")
_BOUNDS: Final = ("until", "hours", "days", "times", "amount_cents")
_TEXTS: Final = ("reason", "their_words")


def _text(description: str) -> JsonObject:
    return {"type": "string", "minLength": 1, "maxLength": MAX_WORDS, "description": description}


_RULE_PROPERTIES: Final[JsonObject] = {
    "person": _text("Whom: a person's name"),
    "role": _text("Or a role's name"),
    "thing": _text("On what: a thing, <tool>:<id> as world_look gives it"),
    "room": _text("Or a room, its name or id"),
    "kind": _text("Or a kind of thing (light, lock...)"),
    "action": _text("Or one of your action types (note.leave...)"),
    "everything": {"type": "boolean"},
    "until": _text("Ends at, ISO date-time"),
    "hours": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2},
    "days": {"type": "array", "items": {"type": "integer"}, "description": "0 Monday..6 Sunday"},
    "times": {"type": "integer", "minimum": 1},
    "amount_cents": {"type": "integer", "minimum": 0},
    "reason": _text("Why, one sentence"),
    "their_words": _text("The words they said it with"),
}


def _one(arguments: JsonObject, names: tuple[str, ...], what: str) -> str:
    given = [name for name in names if arguments.get(name) not in (None, False, "")]
    if len(given) != 1:
        raise InvalidArguments("invalid", f"give exactly one of {', '.join(names)} ({what})")
    return given[0]


def _str(arguments: JsonObject, name: str) -> str | None:
    value = arguments.get(name)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_WORDS:
        raise InvalidArguments("invalid", f"{name} is a short text")
    return value.strip()


def _bounds(arguments: JsonObject) -> Bounds:
    until_text = _str(arguments, "until")
    try:
        until = None if until_text is None else datetime.fromisoformat(until_text)
    except ValueError:
        raise InvalidArguments("invalid", "until is an ISO date-time") from None
    hours = arguments.get("hours")
    days = arguments.get("days")
    times = arguments.get("times")
    amount = arguments.get("amount_cents")
    if hours is not None and not (
        isinstance(hours, list)
        and len(cast(list[object], hours)) == 2
        and all(isinstance(h, int) and 0 <= h <= 24 for h in cast(list[object], hours))
        and cast(list[int], hours)[0] < 24
        and cast(list[int], hours)[0] != cast(list[int], hours)[1]
    ):
        # From and to the same hour is no window (B8): all day is said with no hours.
        raise InvalidArguments(
            "invalid", "hours is [from, to], 0 to 24, two different hours (all day: no hours)"
        )
    if days is not None and not (
        isinstance(days, list)
        and all(isinstance(d, int) and 0 <= d <= 6 for d in cast(list[object], days))
    ):
        raise InvalidArguments("invalid", "days are 0 (Monday) to 6 (Sunday)")
    if times is not None and (not isinstance(times, int) or times < 1):
        raise InvalidArguments("invalid", "times is at least 1")
    if amount is not None and (not isinstance(amount, int) or amount < 0):
        raise InvalidArguments("invalid", "amount_cents is a whole number")
    per = arguments.get("per")
    if per is not None and (per not in ("day", "week", "month") or times is None):
        raise InvalidArguments("invalid", "per is day, week or month, with times")
    stay = arguments.get("stay_days")
    if stay is not None and (not isinstance(stay, int) or isinstance(stay, bool) or stay < 0):
        raise InvalidArguments("invalid", "stay_days is a whole number")
    # Told in hours, kept in minutes of the day (``access_grants.hours_from``, level 0).
    span = (
        None if hours is None else (cast(list[int], hours)[0] * 60, cast(list[int], hours)[1] * 60)
    )
    return Bounds(
        until=until,
        hours=span,
        weekdays=() if days is None else cast(list[int], days),
        words=_str(arguments, "their_words"),
        amount_cents_at_most=amount,
        times=times,
        per=per,  # type: ignore[arg-type]
        stay_days_at_most=stay,
    )


async def _whom(session: AsyncSession, arguments: JsonObject, ctx: ToolContext) -> On:
    who = _one(arguments, _WHO, "whom")
    if who in ("everyone", "someone"):
        return On(who)
    name = cast(str, _str(arguments, who))
    if who == "person":
        person = await resolve_person(session, name, now=ctx.clock(), speaker=ctx.person.id)
        return On("person", person_id=person.id)
    role = await session.scalar(
        select(MadeRole).where(MadeRole.name_key == name_key(name), MadeRole.deleted_at.is_(None))
    )
    if role is None:
        raise InvalidArguments("not_found", "no role has that name (roles_look gives them)")
    return On("role", role_id=role.id)


async def _scope(session: AsyncSession, arguments: JsonObject) -> tuple[ScopeKind, str, str]:
    """The scope a call names: its kind, its value, and how it reads to a person."""
    what = _one(arguments, _WHAT, "on what")
    if what == "everything":
        return "all", "", "everything"
    said = cast(str, _str(arguments, what))
    if what == "kind":
        return "kind", said, said
    if what == "action":
        if said not in KNOWN_ACTIONS and not said.startswith("made."):
            raise InvalidArguments("not_found", "not an action type you know")
        return "type", said, said
    if what == "thing":
        tool_name, _, source_id = said.partition(":")
        row = await session.scalar(
            select(Thing)
            .join(MadeTool, MadeTool.id == Thing.tool_id)
            .where(MadeTool.name == tool_name, Thing.source_id == source_id)
        )
        if row is None:
            raise InvalidArguments("not_found", "no thing has that reference (world_look)")
        return "thing", str(row.id), row.name or row.source_name or said
    try:
        by_id = await session.get(Place, uuid.UUID(said))
    except ValueError:
        by_id = None
    place = by_id or await session.scalar(
        select(Place).where(Place.gone_at.is_(None), Place.name.ilike(said)).limit(1)
    )
    if place is None:
        raise InvalidArguments("not_found", "no room has that name (world_look)")
    return "place", str(place.id), place.name


Kind = Literal["give", "lock"]


class _Write:
    """``access_give`` or ``lock_set`` (see the module docstring)."""

    def __init__(self, kind: Kind) -> None:
        self._kind = kind
        properties: JsonObject = dict(_RULE_PROPERTIES)
        if kind == "give":
            properties["on_site"] = {"type": "boolean", "description": "Only when they are there"}
            del properties["everything"]
            description = (
                "Give someone (a person or a role) an access beyond what they naturally have: on a "
                "thing, a room, a kind of thing or one of your actions, with an end, hours, days, "
                "a number of times or an amount if they said one. Only when the one it belongs to "
                "asks it, or a role you judge right."
            )
        else:
            properties["ask_me_first"] = {
                "type": "boolean",
                "description": "The one who sets it is asked first instead",
            }
            properties["per"] = {"enum": ["day", "week", "month"], "description": "times per"}
            properties["stay_days"] = {"type": "integer", "minimum": 0}
            description = (
                "Lock what someone (a person, a role, everyone, someone you do not recognise) may "
                "not do, whatever else they hold: on a thing, a room, a kind, one of your actions "
                "or everything, with an end, hours or days if said; or ask_me_first. A cap makes "
                "it hold only past it: times (per), amount_cents, stay_days (a stay longer or "
                "endless)."
            )
        self.definition = ToolDefinition(
            name="access_give" if kind == "give" else "lock_set",
            description=description,
            parameters={
                "type": "object",
                "properties": properties,
                "required": ["reason"],
                "additionalProperties": False,
            },
        )
        self.action_type = "access.give" if kind == "give" else "access.lock"

    def _check(self, arguments: JsonObject) -> None:
        allowed = set(_WHO) | set(_WHAT) | set(_BOUNDS) | set(_TEXTS)
        allowed |= {"on_site"} if self._kind == "give" else {"ask_me_first", "per", "stay_days"}
        if set(arguments) - allowed or _str(arguments, "reason") is None:
            raise InvalidArguments("invalid", "see the parameters; reason is required")
        if self._kind == "give" and (
            arguments.get("everything") or arguments.get("everyone") or arguments.get("someone")
        ):
            raise InvalidArguments("invalid", "a grant is for a person or a role, on one thing")
        _one(arguments, _WHO, "whom")
        _one(arguments, _WHAT, "on what")
        _bounds(arguments)

    async def describe(
        self, arguments: JsonObject, actor: Actor, ctx: ToolContext
    ) -> DescribedAction:
        self._check(arguments)
        return DescribedAction(
            connector="core",
            action_type=self.action_type,
            target=None,
            effect="permissions",
            destination="household",
            facts={OPENS_RIGHTS: True} if self._kind == "give" else {},
        )

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        self._check(arguments)
        bounds = _bounds(arguments)
        if self._kind == "give" and arguments.get("on_site") is True:
            bounds = replace(bounds, on_site=True)
        reason = cast(str, _str(arguments, "reason"))
        async with ctx.session_factory() as session:
            if bounds.until is not None and bounds.until.tzinfo is None:
                # An end said without a zone is the household's local time (B8).
                zone = (await load_policy_settings(session)).time_zone or UTC
                bounds = replace(bounds, until=bounds.until.replace(tzinfo=zone))
            on = await _whom(session, arguments, ctx)
            kind, scope, said = await _scope(session, arguments)
            try:
                if self._kind == "give":
                    row: AccessGrant | AccessLock = await give(
                        session, ctx.acting, on, kind, scope, reason, bounds
                    )
                else:
                    row = await set_lock(
                        session, ctx.acting, on, kind, scope, reason, bounds,
                        ask_me_first=arguments.get("ask_me_first") is True,
                    )  # fmt: skip
            except NotAllowed as refused:
                raise InvalidArguments("not_possible", str(refused)) from None
            await session.commit()
        return ToolOutcome(
            "done",
            {"id": str(row.id), "on": said},
            {"key": "action.card.done", "params": {}},
        )


class _End:
    """``access_withdraw`` or ``lock_lift``: end a grant or a lock by its id (``access_look``)."""

    def __init__(self, kind: Kind) -> None:
        self._kind = kind
        self.definition = ToolDefinition(
            name="access_withdraw" if kind == "give" else "lock_lift",
            description=(
                "Withdraw an access given (its id, from access_look)."
                if kind == "give"
                else "Lift a lock (its id, from access_look)."
            ),
            parameters={
                "type": "object",
                "properties": {"id": {"type": "string"}},
                "required": ["id"],
                "additionalProperties": False,
            },
        )
        self.action_type = "access.withdraw" if kind == "give" else "access.unlock"

    def _id(self, arguments: JsonObject) -> uuid.UUID:
        try:
            return uuid.UUID(str(arguments.get("id")))
        except ValueError:
            raise InvalidArguments("invalid", "id is one access_look gives") from None

    async def describe(
        self, arguments: JsonObject, actor: Actor, ctx: ToolContext
    ) -> DescribedAction:
        self._id(arguments)
        return DescribedAction(
            connector="core",
            action_type=self.action_type,
            target=None,
            effect="permissions",
            destination="household",
            facts={OPENS_RIGHTS: True} if self._kind == "lock" else {},
        )

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        model = AccessGrant if self._kind == "give" else AccessLock
        async with ctx.session_factory() as session:
            row = await session.get(model, self._id(arguments))
            if row is None:
                raise InvalidArguments("not_found", "no such id (access_look)")
            try:
                await end(session, ctx.acting, row, ctx.clock())
            except NotAllowed as refused:
                raise InvalidArguments("not_possible", str(refused)) from None
            await session.commit()
        return ToolOutcome("done", {"id": str(row.id)}, {"key": "action.card.done", "params": {}})


class AccessLook:
    """``access_look``: the grants and the locks in force, on a person or on everyone."""

    definition = ToolDefinition(
        name="access_look",
        description=(
            "See the accesses given and the locks in force (with their ids), on one person (their "
            "name) or on everyone if none is named."
        ),
        parameters={
            "type": "object",
            "properties": {"person": {"type": "string"}},
            "additionalProperties": False,
        },
    )
    action_type = "access.look"

    async def describe(
        self, arguments: JsonObject, actor: Actor, ctx: ToolContext
    ) -> DescribedAction:
        return DescribedAction("core", self.action_type, None, "read", "household")

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        name = _str(arguments, "person")
        async with ctx.session_factory() as session:
            person = (
                None
                if name is None
                else await resolve_person(session, name, now=ctx.clock(), speaker=ctx.person.id)
            )
            found: JsonObject = {}
            for label, model in (("given", AccessGrant), ("locks", AccessLock)):
                # The starting bundles (the starting roles', the assistant's own) are the
                # house's ground, not what was given.
                starting = select(MadeRole.id).where(MadeRole.starting.is_(True))
                query = select(model).where(
                    model.ended_at.is_(None),
                    or_(model.role_id.is_(None), model.role_id.not_in(starting)),
                )
                if model is AccessGrant:
                    query = query.where(model.subject_kind != "assistant")
                if person is not None:
                    query = query.where(
                        or_(model.person_id == person.id, model.subject_kind != "person")
                    )
                rows = list(await session.scalars(query.order_by(model.created_at)))
                found[label] = [_shown(row) for row in rows]
        return ToolOutcome("done", found, {"key": "action.card.done", "params": {}})


def _shown(row: AccessGrant | AccessLock) -> JsonObject:
    shown: JsonObject = {
        "id": str(row.id),
        "on": row.subject_kind if row.person_id is None else str(row.person_id),
        "scope": row.scope_kind if not row.scope else f"{row.scope_kind}:{row.scope}",
        "reason": row.reason,
        "set_by": row.set_by,
    }
    if row.role_id is not None:
        shown["role"] = str(row.role_id)
    if row.words:
        shown["their_words"] = row.words
    if row.until is not None:
        shown["until"] = row.until.isoformat()
    if row.hours_from is not None:
        shown["hours"] = [row.hours_from // 60, (row.hours_to or 0) // 60]
    if row.weekdays:
        shown["days"] = list(row.weekdays)
    if isinstance(row, AccessLock) and row.ask_first_of is not None:
        shown["ask_first"] = True
    caps = {
        "times": row.times,
        "per": row.per,
        "amount_cents": row.amount_cents_at_most,
        "stay_days": row.stay_days_at_most if isinstance(row, AccessLock) else None,
    }
    shown.update((name, value) for name, value in caps.items() if value is not None)
    return shown


AccessGive: Final = _Write("give")
LockSet: Final = _Write("lock")
AccessWithdraw: Final = _End("give")
LockLift: Final = _End("lock")
