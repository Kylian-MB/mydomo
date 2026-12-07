"""The assistant promises access to someone he does not know yet, keeps the promise the day he
recognises them, drops it, and looks at what waits: ``access_promise``, ``promise_keep``,
``promise_drop`` and ``promises_look``.

"Give access to my partner and her children": nobody can be given anything yet, so the promise is
noted with the role and where they stand (``people.promises``). Keeping it gives the access through
``people.records.give_access``, the single place that gives one, so the owner's directives and the
child mark hold, and the judge weighs it (``promise_keep`` is shown and judged: it gives an access;
the facts ``serves_the_speaker`` tells the judge when it goes to the person who speaks). Noting a
promise is giving an access later: it is shown and judged, so the owner may limit what someone
promises or have himself asked first, as for an invitation; when it waited for someone else's yes,
the promise keeps whose (``agreed_as``), and keeping the very stay it named is not asked of them
again. Dropping a promise gives nothing: it is silent, and an idea of the assistant's still reaches
it (``SILENT_YET_HIS_IDEA``), as does his look at what waits, in anyone's turn.

Whose act it is follows ``people.whose``: a call carries ``reason`` exactly when it is the
assistant's own, and only the owner's own request is an order. What the tools give back is data for
the assistant: he writes every text himself.
"""

from datetime import datetime
from typing import Final
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.actor import Actor
from domo_core.accounts.models import Person
from domo_core.accounts.sessions import is_active
from domo_core.actions.described import DescribedAction
from domo_core.audit.log import append_audit
from domo_core.household.service import (
    InvitationUnavailable,
    cancel_invitation,
    create_return_invitation,
    lock_display_names,
    name_in_use,
    open_return_invitation_of,
)
from domo_core.llm.types import JsonObject, ToolDefinition
from domo_core.people import directives, made_roles, promises, records, whose
from domo_core.people.acts import note_act, tell_owner
from domo_core.people.models import AccessPromise
from domo_core.tools.context import InvalidArguments, ToolContext, ToolOutcome
from domo_core.tools.household_admin import (
    audit_end_set,
    card_date,
    has_an_account,
    person_named,
    record_locked,
    role_named,
    whose_link,
)
from domo_core.tools.people_tools import record_named

# Who may have said yes to a promise when it was made, for someone else's request.
_AGREES: Final = frozenset({"adult", "owner"})

# What a call leaves under the reply.
_CARD: Final[JsonObject] = {"key": "action.card.done", "params": {}}
_FAILED: Final[JsonObject] = {"key": "action.card.failed", "params": {}}
_STANDINGS: Final = ("lives_here", "visiting", "elsewhere")
_PROMISE_PROPERTY: Final[JsonObject] = {
    "type": "string",
    "description": "The identifier of the promise (see promises_look).",
}
_WHY_NOT: Final = {
    "promise_over": "this promise was kept for its last person or dropped already",
    "the_owner": "the owner's role is never given",
    "not_a_record": "this record is not one any more",
    "not_kept": "this promise was kept for nobody yet",
}
_UNDER_A_DIRECTIVE: Final = (
    "the owner withdrew or refused this person's access: only the owner gives it back"
)
# What the assistant is told when a promise kept by a return link leaves the link waiting for
# the owner: whether the one who asked for the promise hears of it is his to judge. The code
# neither tells them nor keeps him from it.
TELLING_WHO_ASKED: Final = (
    "the return link waits for the owner: whether you tell the person who asked for this promise "
    "that it was kept and that the link waits for the owner is yours to judge"
)
_NAME_TAKEN: Final = (
    "someone in the household, or an invitation that waits, has this person's name now: bring "
    "them back with household_bring_back and a display_name that tells them apart"
)


def _only(arguments: JsonObject, allowed: frozenset[str], needed: frozenset[str]) -> None:
    keys = frozenset(arguments)
    if not needed <= keys or not keys <= allowed:
        raise InvalidArguments(
            "invalid",
            f"the arguments are {', '.join(sorted(needed))} and, if needed, "
            f"{', '.join(sorted(allowed - needed))}",
        )


def _text(arguments: JsonObject, argument: str) -> str:
    value = arguments.get(argument)
    if not isinstance(value, str) or not value.strip():
        raise InvalidArguments("invalid", f"{argument} is a text")
    return value


def _refused(error: records.NotPossible) -> InvalidArguments:
    return InvalidArguments("not_possible", _WHY_NOT.get(error.code, error.code))


async def _promise_named(session: AsyncSession, value: str, *, lock: bool = False) -> AccessPromise:
    """The promise whose identifier is ``value`` (``promise:<id>`` or bare), that waits;
    ``lock``: locked for the change (``FOR NO KEY UPDATE``, after the records and the links of
    ``people.made_roles.LOCK_ORDER``) and read again, so that a keeping or a drop that committed
    meanwhile is seen."""
    try:
        ident = UUID(value.strip().removeprefix("promise:"))
    except ValueError:
        ident = None
    found = None
    if ident is not None and lock:
        found = await session.scalar(
            select(AccessPromise)
            .where(AccessPromise.id == ident)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
    elif ident is not None:
        found = await session.get(AccessPromise, ident)
    if found is None or found.kept_at is not None or found.dropped_at is not None:
        raise InvalidArguments("not_found", "no promise that waits has this identifier")
    return found


class AccessPromiseTool:
    """Promise access to someone not known yet."""

    definition = ToolDefinition(
        name="access_promise",
        description=(
            "Note that access is promised to someone you do not know yet ('my partner and her "
            "children'): who they are in a few words, the role they will have (adult, child, "
            "guest, or the name of a role made for the household) and where they stand "
            "(lives_here, visiting, elsewhere); a guest stays days from the day the promise is "
            "kept. It gives nothing: the day you recognise them, open their record and keep it "
            "with promise_keep, without asking again. Only the household's owner promises as an "
            "order; anyone else's words make a promise of yours, weighed the day you keep it. "
            + whose.HIS_OWN_IDEA
        ),
        parameters={
            "type": "object",
            "properties": {
                "description": {
                    "type": "string",
                    "description": "Who it is for, in your own plain words.",
                    "minLength": 1,
                    "maxLength": promises.MAX_DESCRIPTION_LENGTH,
                },
                "role": {
                    "type": "string",
                    "description": "adult, child, guest, or the name of a role made for the house.",
                },
                "standing": {"type": "string", "enum": list(_STANDINGS)},
                "days": {
                    "type": "integer",
                    "description": "For a guest only: how many days they stay once let in.",
                    "minimum": 1,
                },
                "no_end": {
                    "type": "boolean",
                    "description": "For a guest: true when they stay as long as they like. Never "
                    "with days.",
                },
                "reason": whose.REASON_PROPERTY,
            },
            "required": ["description", "role", "standing"],
            "additionalProperties": False,
        },
    )
    action_type = "access.promise"

    @staticmethod
    def _read(arguments: JsonObject) -> tuple[str, str, int | None, bool]:
        _only(
            arguments,
            frozenset({"description", "role", "standing", "days", "no_end", "reason"}),
            frozenset({"description", "role", "standing"}),
        )
        standing = arguments["standing"]
        if standing not in _STANDINGS:
            raise InvalidArguments("invalid", "standing is lives_here, visiting or elsewhere")
        days = arguments.get("days")
        # From 1, with no upper bound: no length of stay is refused by the code (audit POL-5).
        if days is not None and (isinstance(days, bool) or not isinstance(days, int) or days < 1):
            raise InvalidArguments("invalid", "days is a whole number from 1")
        no_end = arguments.get("no_end", False)
        if not isinstance(no_end, bool):
            raise InvalidArguments("invalid", "no_end is true or false")
        if no_end and days is not None:
            raise InvalidArguments("invalid", "a stay has days or no end, not both")
        return _text(arguments, "description"), str(standing), days, no_end

    async def describe(
        self, arguments: JsonObject, actor: Actor, ctx: ToolContext
    ) -> DescribedAction:
        whose.check(arguments, actor)
        _, _, days, no_end = self._read(arguments)
        async with ctx.session_factory() as session:
            role, _ = await role_named(session, arguments["role"])
        # The role and the stay it promises: a right or a limit on promising reads them as on
        # inviting (a stay with no end is longer than any limit on days: ``access.question``).
        return DescribedAction(
            connector="core",
            action_type=self.action_type,
            target=None,
            effect="self_profile",
            destination="household",
            facts={"role": role, "days": days, "no_end": no_end and role == "guest"},
        )

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        description, standing, days, no_end = self._read(arguments)
        by = whose.by(arguments, ctx)
        async with ctx.session_factory() as session:
            role, made = await role_named(session, arguments["role"])
            agreed_as = await _agreed_as(session, ctx)
            try:
                row = await promises.promise(
                    session,
                    description=description,
                    role=role,
                    made_role=made,
                    standing=standing,  # type: ignore[arg-type]
                    guest_days=days,
                    no_end=no_end,
                    agreed_as=agreed_as,
                    asked_by=by,
                    is_order=whose.is_an_order(arguments, ctx),
                    reason=whose.reason_of(arguments),
                    turn_of=whose.turn_of(arguments, ctx),
                    now=ctx.clock(),
                )
            except ValueError as error:
                raise InvalidArguments("invalid", str(error)) from None
            noted: JsonObject = {"id": str(row.id), "is_order": row.is_order}
            await session.commit()
        return ToolOutcome(status="done", model_result=noted, card=_CARD)


async def _agreed_as(session: AsyncSession, ctx: ToolContext) -> str | None:
    """Whose yes the promise runs on, when it waited for someone else's (``ctx.approved_by``:
    the owner's or an adult's, as their role is now); ``None`` when nobody else said yes."""
    if ctx.approved_by is None or ctx.approved_by == ctx.person.id:
        return None
    agreed = await session.get(Person, ctx.approved_by)
    return None if agreed is None or agreed.role not in _AGREES else agreed.role


async def _stay_facts(
    session: AsyncSession, promised: AccessPromise, person: Person, now: datetime
) -> tuple[int | None, bool]:
    """The stay keeping ``promised`` gives ``person`` at ``now``, as its facts: the days it lasts
    (``promises.stay_of``; ``None``: none) and whether it has no end: a guest's stay with none, or
    the end of anyone else's access lifted (keeping the promise gives them a role for good). The
    same reading when the call is described and when it runs. Reads only."""
    _, lasts = await promises.stay_of(session, promised, person, now)
    no_end = lasts is None and (
        promised.role == "guest" or (person.expires_at is not None and person.expires_at > now)
    )
    return lasts, no_end


async def _asker(session: AsyncSession, promised: AccessPromise) -> Person | None:
    """The person whose words ``promised`` carries out (``promises.asked_for_by``), if any."""
    asker_id = await promises.asked_for_by(session, promised)
    return None if asker_id is None else await session.get(Person, asker_id)


def _as_promised(promised: AccessPromise, lasts: int | None, no_end: bool) -> bool:
    """Whether keeping ``promised`` gives the stay it named when it was made (its days, or no
    end, for a guest; anyone else stays for good, as it said): a yes given then
    (``AccessPromise.agreed_as``) covers it."""
    if promised.role != "guest":
        return True
    return (lasts, no_end) == (promised.guest_days, promised.no_end)


class PromiseKeep:
    """Keep a promise for someone now recognised."""

    definition = ToolDefinition(
        name="promise_keep",
        description=(
            "Keep a promise of access for someone you now recognise, without asking anyone again: "
            "they have access from now, with the role and where they stand the promise names. In "
            "doubt, give nothing and wait for another clue; speak of it to the household's owner "
            "only if it keeps someone waiting. Open their record first (record_open); name them as "
            "the household knows them, or by person:<id>. A promise may be for several people "
            "('her children'): keep it for each, and say last for the last one, so that it ends. "
            "Someone who already has access is given the role as a change of role. The owner's "
            "rules hold as for any access: nobody withdrawn or refused, nobody new while the "
            "household's owner wants nobody new. Someone's word about themselves is weighed: your "
            "judge is told when the access serves the one who speaks. The result says whether it "
            "was done, waits for a yes, or was not done. " + whose.HIS_OWN_IDEA
        ),
        parameters={
            "type": "object",
            "properties": {
                "promise": _PROMISE_PROPERTY,
                "person": {"type": "string", "description": "Their name, or person:<id>."},
                "last": {
                    "type": "boolean",
                    "description": "True when nobody else is to be kept by this promise.",
                },
                "reason": whose.REASON_PROPERTY,
                "exception_of": whose.EXCEPTION_PROPERTY,
            },
            "required": ["promise", "person"],
            "additionalProperties": False,
        },
    )
    action_type = "access.promise_keep"
    person_arguments: Final = ("person",)
    names_among: Final = "records"

    @staticmethod
    def _read(arguments: JsonObject) -> tuple[str, str, bool]:
        _only(
            arguments,
            frozenset({"promise", "person", "last", "reason", "exception_of"}),
            frozenset({"promise", "person"}),
        )
        last = arguments.get("last", False)
        if not isinstance(last, bool):
            raise InvalidArguments("invalid", "last is true or false")
        return _text(arguments, "promise"), _text(arguments, "person"), last

    async def acts_on(self, arguments: JsonObject, ctx: ToolContext) -> str | None:
        """Whom the call names, found by the name alone; nobody when the arguments are not
        accepted."""
        try:
            _, name, _ = self._read(arguments)
        except InvalidArguments:
            return None
        return await person_named(name, ctx, "records")

    async def describe(
        self, arguments: JsonObject, actor: Actor, ctx: ToolContext
    ) -> DescribedAction:
        whose.check(arguments, actor)
        promise_id, name, _ = self._read(arguments)
        now = ctx.clock()
        async with ctx.session_factory() as session:
            promised = await _promise_named(session, promise_id)
            person = await record_named(session, name, ctx)
            lasts, no_end = await _stay_facts(session, promised, person, now)
            asker = await _asker(session, promised)
            has_account = await has_an_account(session, person)
        return DescribedAction(
            connector="core",
            action_type=self.action_type,
            target=f"person:{person.id}",
            effect="permissions",
            destination="household",
            facts={
                "exception_of": whose.exception_of(arguments, actor),
                # The record that gets the access is the person whose turn it is: saying who one is
                # gives nothing by itself, and the judge is shown it.
                "serves_the_speaker": person.id == ctx.person.id,
                # The role and the stay the promise gives: a limit the owner wrote on them reads
                # them before any judgement, as for a role given.
                "role": promised.role,
                "days": lasts,
                "no_end": no_end,
                # Whose words it carries out, and whether the stay is the one they promised: the
                # access reads their own rules on promising too (``access.decide``).
                "asked_by": None if asker is None else f"person:{asker.id}",
                "as_promised": _as_promised(promised, lasts, no_end),
                # Whose yes it was made with, when it waited for someone else's: the very stay
                # it named is not asked of them again.
                "agreed_as": promised.agreed_as,
                # Where the record stands, and whether it has an account: someone who left with
                # one comes back by a return link (a new password), never on the old one.
                "state": person.state,
                "has_account": has_account,
            },
        )

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        promised_id, name, last = self._read(arguments)
        by = whose.by(arguments, ctx)
        now = ctx.clock()
        async with ctx.session_factory() as session:
            # Until the commit, as a bring-back takes it: the name a return link holds.
            await lock_display_names(session)
            await _promise_named(session, promised_id)
            person = await record_locked(session, name, ctx)
            # The record first, then the promise: read again once locked.
            promised = await _promise_named(session, promised_id, lock=True)
            lasts, no_end = await _stay_facts(session, promised, person, now)
            judged = ctx.described_action
            if judged is not None and (judged.facts.get("days"), judged.facts.get("no_end")) != (
                lasts,
                no_end,
            ):
                # After a yes, the stay keeping it gives now is not the one that was judged (an
                # end passed since, say): nothing is given, and the true facts come back for a
                # new request, judged as it is.
                return ToolOutcome(
                    status="failed",
                    model_result={"stay_changed": {"days": lasts, "no_end": no_end}},
                    card=_FAILED,
                )
            left = person.first_access_at is not None and not is_active(person, now)
            if left and await has_an_account(session, person):
                # They left with an account: a return link, never the old password nor passkeys.
                return await _by_a_return_link(session, promised, person, arguments, ctx, last)
            proposes = await records.may_propose_telling(session, person, by=by)
            # The days of the end it sets, if it sets one (none when it only keeps an end).
            sets, _ = await promises.stay_of(session, promised, person, now)
            try:
                await promises.keep(
                    session,
                    promised,
                    person,
                    by=by,
                    reason=whose.reason_of(arguments),
                    turn_of=whose.turn_of(arguments, ctx),
                    now=now,
                    seen=whose.seen(ctx),
                    by_owner=whose.by_the_owner(arguments, ctx),
                )
                await directives.note_exceptions(
                    session,
                    whose.exception_of(arguments, ctx.acting),
                    person_id=person.id,
                    turn_of=whose.turn_of(arguments, ctx),
                    now=now,
                )
                if last:
                    await promises.close(session, promised, now=now)
            except records.UnderDirective:
                raise InvalidArguments("not_possible", _UNDER_A_DIRECTIVE) from None
            except records.NotPossible as error:
                raise _refused(error) from None
            made = (
                None
                if promised.made_role_id is None
                else await made_roles.by_id(session, promised.made_role_id)
            )
            kept: JsonObject = {
                "person": person.display_name,
                "role": promised.role if made is None else made.name,
                "access_given": True,
                "promise_closed": last,
            }
            if proposes:
                kept["may_propose_telling"] = True
            owner = await records.owner_to_tell(session, person, now)
            if sets is not None:
                # The end it set: whose it is (``end_set_by``), last before the commit.
                await audit_end_set(session, person, days=sets, by=by)
            await session.commit()
        if owner is not None and ctx.notify is not None:
            # The owner asked to be told of each access given: a turn for them is due.
            ctx.notify(owner)
        return ToolOutcome(status="done", model_result=kept, card=_CARD)


async def _by_a_return_link(
    session: AsyncSession,
    promised: AccessPromise,
    person: Person,
    arguments: JsonObject,
    ctx: ToolContext,
    last: bool,
) -> ToolOutcome:
    """Keep ``promised`` for ``person``, who left and has an account, as a bring-back does
    (``tools.household_return``): a return link with what the promise names (its role, its made
    role, its days or no end), for whom a bring-back's link would be; the link that waited for
    them is replaced. Nothing of their old access opens before they use it (``accept_return``: a
    new password, their passkeys gone). The link is never told: whoever holds it shows it from
    their card, and the owner is told of the assistant's own (``tell_owner``). The owner's
    withdrawal holds (only his own keeping lifts it). Committed."""
    now = ctx.clock()
    by = whose.by(arguments, ctx)
    by_owner = whose.by_the_owner(arguments, ctx)
    directive = await directives.under_directive(session, person.id, now)
    if directive is not None and not by_owner:
        raise InvalidArguments("not_possible", _UNDER_A_DIRECTIVE)
    if directive is not None:
        await directives.lift_all_on(session, person.id, owner=ctx.person, now=now)
    replaced = await open_return_invitation_of(session, person.id, now)
    if await name_in_use(
        session,
        person.display_name,
        now=now,
        excluding_invitation=None if replaced is None else replaced.id,
    ):
        raise InvalidArguments("invalid", _NAME_TAKEN)
    if replaced is not None:
        try:
            await cancel_invitation(session, replaced, now)
        except InvitationUnavailable:
            replaced = None
    made = (
        None
        if promised.made_role_id is None
        else await made_roles.by_id(session, promised.made_role_id)
    )
    if made is not None and (made.deleted_at is not None or made.base != promised.role):
        made = None
    if made is None:
        made = await made_roles.kept_at_return(session, person, promised.role)
    his = whose.is_his_own(arguments, ctx)
    guest = promised.role == "guest"
    days = promised.guest_days if guest and not promised.no_end else None
    lasts, _ = await _stay_facts(session, promised, person, now)
    # Their right read on this very return, as the barrier would read a bring-back of theirs.
    asked = DescribedAction(
        connector="core",
        action_type="household.bring_back",
        target=f"person:{person.id}",
        effect="permissions",
        destination="household",
        facts={
            "person": f"person:{person.id}",
            "role": promised.role,
            "days": lasts,
            "no_end": guest and lasts is None,
            "returns": records.returns_now(person, now),
            "made_role": None if made is None else made.name,
            "has_account": True,
            "state": person.state,
            "exception_of": None,
            "serves_the_speaker": person.id == ctx.person.id,
        },
    )
    holder, _ = await whose_link(session, ctx, his, asked)
    invitation, _ = await create_return_invitation(
        session,
        person=person,
        role=promised.role,
        guest_days=days,
        no_end=guest and promised.no_end,
        display_name=person.display_name,
        created_by=None if his else ctx.person.id,
        now=now,
        with_token=False,
        link_for=holder if his else None,
        reason=whose.reason_of(arguments),
        made_role_id=None if made is None else made.id,
    )
    try:
        await promises.kept_by_a_link(
            session,
            promised,
            person,
            by=by,
            reason=whose.reason_of(arguments),
            turn_of=whose.turn_of(arguments, ctx),
            now=now,
        )
        if last:
            await promises.close(session, promised, now=now)
    except records.NotPossible as error:
        raise _refused(error) from None
    act = await note_act(
        session,
        act="invited",
        by=by,
        reason=whose.reason_of(arguments),
        turn_of=whose.turn_of(arguments, ctx),
        person_id=person.id,
        invitation_id=invitation.id,
        owed_to_owner=his,
        now=now,
    )
    owner = (
        await tell_owner(session, act, knows=lambda one: whose.owner_knows(ctx, one), now=now)
        if his
        else None
    )
    await directives.note_exceptions(
        session,
        whose.exception_of(arguments, ctx.acting),
        person_id=person.id,
        invitation_id=invitation.id,
        turn_of=whose.turn_of(arguments, ctx),
        now=now,
    )
    kept: JsonObject = {
        "person": person.display_name,
        "role": promised.role if made is None else made.name,
        "access_given": False,
        "return_link": True,
        "link": "waits_for_them" if holder == ctx.person.id else "waits_for_the_owner",
        "promise_closed": last,
    }
    if replaced is not None:
        kept["replaced_link"] = True
    asker = await _asker(session, promised)
    if asker is not None:
        # Who asked for the promise: the assistant's to tell, or not, what came of it.
        kept["promise_asked_by"] = {"person": f"person:{asker.id}", "name": asker.display_name}
        if holder != ctx.person.id:
            kept["telling_who_asked"] = TELLING_WHO_ASKED
    details: dict[str, str | int] = {
        "invitation_id": str(invitation.id),
        "person_id": str(person.id),
        "role": promised.role,
    }
    if invitation.guest_days is not None:
        details["guest_days"] = invitation.guest_days
    await append_audit(session, actor=by, action="household.bring_back_offered", details=details)
    await session.commit()
    if owner is not None and ctx.notify is not None:
        # The owner is owed the telling: a turn for him is due.
        ctx.notify(owner)
    params: JsonObject = {"name": person.display_name}
    dates: JsonObject = {"expires": card_date(invitation.expires_at)}
    also = ".replaced" if replaced is not None else ""
    card: JsonObject = {
        "key": f"action.card.done.household.bring_back{also}",
        "params": params,
        "dates": dates,
    }
    if holder == ctx.person.id:
        # Theirs to show, once, from the button of their card.
        card = {
            "key": f"action.card.done.household.bring_back.on_request{also}",
            "params": params,
            "dates": dates,
            "invitation": str(invitation.id),
        }
    return ToolOutcome(status="done", model_result=kept, card=card)


class PromiseDrop:
    """Drop a promise that is no longer wanted."""

    definition = ToolDefinition(
        name="promise_drop",
        description=(
            "Drop a promise of access that is no longer wanted (the person will not come, it was "
            "made by mistake). Nobody is kept by it from then on; what was given by keeping it "
            "stays. " + whose.HIS_OWN_IDEA
        ),
        parameters={
            "type": "object",
            "properties": {"promise": _PROMISE_PROPERTY, "reason": whose.REASON_PROPERTY},
            "required": ["promise"],
            "additionalProperties": False,
        },
    )
    action_type = "access.promise_drop"

    @staticmethod
    def _read(arguments: JsonObject) -> str:
        _only(arguments, frozenset({"promise", "reason"}), frozenset({"promise"}))
        return _text(arguments, "promise")

    async def describe(
        self, arguments: JsonObject, actor: Actor, ctx: ToolContext
    ) -> DescribedAction:
        whose.check(arguments, actor)
        async with ctx.session_factory() as session:
            promised = await _promise_named(session, self._read(arguments))
        return DescribedAction(
            connector="core",
            action_type=self.action_type,
            target=f"promise:{promised.id}",
            effect="self_profile",
            destination="household",
        )

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        by = whose.by(arguments, ctx)
        async with ctx.session_factory() as session:
            promised = await _promise_named(session, self._read(arguments), lock=True)
            try:
                await promises.drop(
                    session,
                    promised,
                    by=by,
                    reason=whose.reason_of(arguments),
                    turn_of=whose.turn_of(arguments, ctx),
                    now=ctx.clock(),
                )
            except records.NotPossible as error:
                raise _refused(error) from None
            await session.commit()
        return ToolOutcome(status="done", model_result={"dropped": True}, card=_CARD)


class PromisesLook:
    """Look at the promises of access that wait."""

    definition = ToolDefinition(
        name="promises_look",
        description=(
            "Look at the promises of access that wait: for each its identifier, who it is for, "
            "the role, where they stand, who asked, and who it was kept for so far. Only when "
            "the household's owner asks it or the idea is yours (a turn of your own, or after "
            "act_on_my_own: the day you recognise someone in anyone's turn)."
        ),
        parameters={"type": "object", "properties": {}, "additionalProperties": False},
    )
    action_type = "access.promises_look"

    @staticmethod
    def _allowed(ctx: ToolContext, actor: Actor) -> bool:
        return whose.may_see_every_record(ctx, actor)

    async def describe(
        self, arguments: JsonObject, actor: Actor, ctx: ToolContext
    ) -> DescribedAction:
        _only(arguments, frozenset(), frozenset())
        if not self._allowed(ctx, actor):
            raise InvalidArguments(
                "not_possible", "the promises are looked at for the owner or on your own"
            )
        return DescribedAction(
            connector="core",
            action_type=self.action_type,
            target=None,
            effect="read",
            destination="household",
        )

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        _only(arguments, frozenset(), frozenset())
        if not self._allowed(ctx, ctx.acting):
            raise InvalidArguments("not_possible", "the promises are looked at on request")
        async with ctx.session_factory() as session:
            shown = await promises.shown(session)
        return ToolOutcome(status="done", model_result={"promises": shown}, card=_CARD)
