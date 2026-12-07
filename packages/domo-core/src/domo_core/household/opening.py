"""The opening of a link that the owner's "nobody new" stops: the assistant judges his exception.

The owner said that nobody new is wanted (or kept), with an exception in his own words ("except the
family"); a link made before that is opened. Its page does not stop it at once: the assistant
weighs ONE small question, apart from any turn (``covered``): does the owner's exception, in his own
words, cover this person, from what the house wrote and only that (``Opening``: the owner's words,
the invitation, who asked for it and the assistant's own reasons, the record it is for and its
links, each said by whom). Nothing the visitor types is part of it: the question is asked when the
page is opened, before anything is typed. It is the one judge of access (``access.judge``, its
case ``opening``, design of step 3, part 3.8): ``do`` when the exception holds, anything else
not; on the task ``judge`` (a protected one: never a model under ``medium``), on the owner's keys
and under his limits (the caller's ``ModelOf``), in ``OPENING_SECONDS`` at most.

One judgement per link, per making or giving again of it (``household.service.link_made_at``),
never per opening (``at_the_page``): under the lock of the link (``service.lock_link``) an act
``exception_weighed`` claims it before the model is asked, and is committed so that nothing is held
meanwhile. A page opened while it is weighed (a second tab) gets the page of a link that cannot be
used, and starts no judgement; a link opened again later reads the verdict kept. "Covered" is kept
as an act ``exception_used`` of each directive (``people.directives.note_exceptions``), which
``service.nobody_new_since`` reads from then on: the form's submission never judges, it reads it,
and writes nothing (a refused or throttled form neither spends the judgement nor tells the owner).
Once claimed, the question and its verdict run shielded from the request's cancellation (a link
preview that hangs up still ends with the verdict written and the owner told); a claim the
core's stop lost is told by the upkeep (``tell_of_lost_weighings``) once ``WEIGHING_HELD`` passed.
"Covered" lets in only when what stops the link is still exactly the owner's words weighed, as he
said them; a closed link tells nothing; one outcome is told for a link.
Anything else — "ask", "do_not", a model that is slow, silent, failing or absent, a spending limit
reached, any error — is the page of a link that cannot be used, as before this question: the owner
is told, and the assistant may invite the person again.

The owner is told once per link, and at once (``Notify``: woken now, not at his next visit),
through ``people.acts.tell_owner``: of a link stopped (``joining_stopped``,
``service.tell_the_owner_nobody_new_came``), or of a link let through on his exception (the act
``exception_used``, so that he may see it and take the access back). The token of the link never
reaches the model, a log or the news: the question holds no part of it, and only the kind of a
failure is logged.
"""

import json
import logging
from collections.abc import Awaitable, Callable, Sequence
from contextlib import aclosing
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID

import anyio
from sqlalchemy import exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from domo_core.access.actor import DOMO_LABEL
from domo_core.access.judge import judge_prompt, read_verdict
from domo_core.accounts.models import Person
from domo_core.actions.subjects import owner_of_now
from domo_core.db import SessionFactory
from domo_core.household.models import Invitation
from domo_core.household.service import (
    INVITATION_TTL,
    is_open,
    link_made_at,
    lock_link,
    stopping_directives,
    tell_the_owner_nobody_new_came,
)
from domo_core.llm.types import (
    ChatChunk,
    ChatMessage,
    ChatModel,
    JsonObject,
    ModelCallError,
    ToolCall,
)
from domo_core.people.acts import note_act, tell_owner_of
from domo_core.people.directives import in_force, note_exceptions
from domo_core.people.models import OwnerDirective, PersonAct, PersonLink
from domo_core.text import first_name_key

logger = logging.getLogger(__name__)

# The longest the page waits for the question, the choice of the model included.
OPENING_SECONDS: Final = 5.0
# The longest answer asked of the model, in tokens: the verdict and a few words.
OPENING_OUTPUT_TOKENS: Final = 48
# A claim younger than this, with no verdict yet, is a judgement under way: a page opened then
# is stopped and tells nobody (the judgement will). Older, it was lost (the core stopped during
# the call): the link stays stopped, and the owner is told, by the next opening or by the upkeep
# (``tell_of_lost_weighings``). A judgement ends within ``OPENING_SECONDS`` and a few reads.
WEIGHING_HELD: Final = timedelta(seconds=20)

# The owner's model for the question: his id gives the model of the task ``judge`` on a key he may
# use, counted for him (``None`` when there is none).
ModelOf = Callable[[UUID], Awaitable[ChatModel | None]]
# The core told that news were kept for someone, once committed (``Conversation.notify``).
Notify = Callable[[UUID], None]


@dataclass(frozen=True)
class Opening:
    """What the question is given (see the module docstring): the owner's ``rules`` that stop the
    link (``said``, ``except``: his words), the ``invitation``, the ``record`` it is for (``None``
    for someone the house keeps nothing of), the ``links`` of that record, and the owner's
    refusals and withdrawals in force of someone of the same first name (``refusals``: whether
    it is the same person is the model's to judge, never the code's), someone forgotten known by
    the name their refusal kept; and the owner's denies kept for someone of that first name who
    was forgotten (``kept``: the name, the rule in plain words and his own words)."""

    rules: tuple[JsonObject, ...]
    invitation: JsonObject
    record: JsonObject | None
    links: tuple[JsonObject, ...]
    refusals: tuple[JsonObject, ...] = ()
    kept: tuple[JsonObject, ...] = ()

    def __repr__(self) -> str:
        # What the house wrote of someone never reaches a log by a repr.
        return f"Opening(rules={len(self.rules)}, links={len(self.links)})"

    def as_json(self) -> JsonObject:
        """The case the judge reads: the owner's rules are its ``rule_words``."""
        return {
            "case": "opening",
            "rule_words": list(self.rules),
            "invitation": self.invitation,
            "record": self.record,
            "links": list(self.links),
            "owner_refusals": list(self.refusals),
            "owner_kept_rules": list(self.kept),
        }


def read_answer(answer: str) -> bool:
    """Whether the judge's ``answer`` lets the person in: its verdict is ``do``; ``ask``,
    ``do_not`` or an answer that says no verdict do not."""
    read = read_verdict(answer)
    return read is not None and read[0].verdict == "do"


async def covered(model_of: ModelOf, owner_id: UUID, opening: Opening) -> bool:
    """Whether the owner's model says his exception covers the person of ``opening``: ``False``
    when he has no model for it, when the call fails (a spending limit reached included), calls a
    tool, says anything else, or takes longer than ``OPENING_SECONDS`` with the choice of the
    model. What it is given and what it answers are never logged."""
    pieces: list[str] = []
    given = json.dumps(opening.as_json(), ensure_ascii=False)
    with anyio.move_on_after(OPENING_SECONDS):
        try:
            model = await model_of(owner_id)
            if model is None:
                return False
            stream = model.stream(
                system=judge_prompt(),
                messages=[ChatMessage("user", given)],
                max_output_tokens=OPENING_OUTPUT_TOKENS,
                think=False,
            )
            async with aclosing(stream) as items:
                async for item in items:
                    if isinstance(item, ToolCall):
                        return False
                    if isinstance(item, ChatChunk):
                        pieces.append(item.text)
        except ModelCallError as error:
            logger.info("The owner's exception could not be weighed (%s)", error.kind)
            return False
        except Exception as error:
            # Whatever went wrong lets nobody in, and never leaves the page waiting.
            logger.warning("The owner's exception could not be weighed (%s)", type(error).__name__)
            return False
        return read_answer("".join(pieces))
    logger.info("The owner's exception took too long to weigh")
    return False


async def _since(
    session: AsyncSession, invitation_id: UUID, acts: Sequence[str], made_at: datetime
) -> PersonAct | None:
    """The latest of ``acts`` on the link, written since it was made."""
    return await session.scalar(
        select(PersonAct)
        .where(
            PersonAct.invitation_id == invitation_id,
            PersonAct.act.in_(acts),
            PersonAct.at >= made_at,
        )
        .order_by(PersonAct.at.desc(), PersonAct.id.desc())
        .limit(1)
    )


async def _name(session: AsyncSession, person_id: UUID | None) -> str | None:
    if person_id is None:
        return None
    return await session.scalar(select(Person.display_name).where(Person.id == person_id))


async def _refusals(session: AsyncSession, name: str, now: datetime) -> tuple[JsonObject, ...]:
    """The owner's refusals and withdrawals in force of a record whose first name reads as the
    first name of ``name`` (a record forgotten is known by the name its directive kept, or, kept
    before it had one, its description): facts for the question, which judges whether it is the
    same person."""
    first = first_name_key(name)
    if not first:
        return ()
    found = await session.execute(
        select(OwnerDirective, Person.display_name)
        .join(Person, Person.id == OwnerDirective.person_id)
        .where(OwnerDirective.kind.in_(("refuse", "withdraw")), in_force(now))
        .order_by(OwnerDirective.set_at, OwnerDirective.id)
    )
    rows: list[JsonObject] = []
    for directive, named in found.all():
        known_as = named or directive.forgotten_name or directive.description or ""
        if first_name_key(known_as) == first:
            rows.append({"name": known_as, "kind": directive.kind, "said": directive.description})
    return tuple(rows)


async def _kept(session: AsyncSession, name: str, now: datetime) -> tuple[JsonObject, ...]:
    """The owner's rights kept for someone forgotten of the first name of ``name`` (a deny, or a
    condition that holds them back: ``forget.kept_for_the_name``): the name, the rule in plain
    words and his own words."""
    # Not at the top: ``people.forget`` reads the household, which this module reads.
    from domo_core.people.forget import kept_for_the_name

    return tuple(
        {"name": row["name"], "said": row["said"], "words": row["words"]}
        for row in await kept_for_the_name(session, name, now)
        if row["kind"] in ("deny", "condition")
    )


async def _case(
    session: AsyncSession,
    invitation: Invitation,
    stopping: Sequence[OwnerDirective],
    now: datetime,
) -> Opening:
    """What the house wrote that the question is given (see the module docstring)."""
    rules = tuple({"said": d.description, "except": d.except_words} for d in stopping)
    if invitation.created_by is None:
        asked_by: object = "the assistant"
    else:
        asker = await session.get(Person, invitation.created_by)
        asked_by = None if asker is None else {"name": asker.display_name, "role": asker.role}
    reasons = [] if invitation.reason is None else [invitation.reason]
    given = await session.scalars(
        select(PersonAct.reason)
        .where(
            PersonAct.invitation_id == invitation.id,
            PersonAct.act.in_(("invited", "link_sent")),
            PersonAct.by == DOMO_LABEL,
            PersonAct.reason.is_not(None),
        )
        .order_by(PersonAct.at, PersonAct.id)
    )
    for reason in given:
        if reason is not None and reason not in reasons:
            reasons.append(reason)
    asked: JsonObject = {
        "name": invitation.display_name,
        "role": invitation.role,
        "days": invitation.guest_days,
        "asked_by": asked_by,
        "assistant_reasons": reasons,
    }
    record: JsonObject | None = None
    links: list[JsonObject] = []
    if invitation.person_id is not None:
        person = await session.get(Person, invitation.person_id)
        if person is not None:
            record = {
                "name": person.display_name,
                "child": person.is_child,
                # Why the assistant opened it himself, when he did.
                "assistant_reason": person.origin_reason if person.origin == "domo" else None,
            }
            one, other = aliased(Person), aliased(Person)
            found = await session.execute(
                select(PersonLink, one.display_name, other.display_name)
                .join(one, one.id == PersonLink.from_id)
                .join(other, other.id == PersonLink.to_id)
                .where(or_(PersonLink.from_id == person.id, PersonLink.to_id == person.id))
                .order_by(PersonLink.created_at, PersonLink.id)
            )
            for link, from_name, to_name in found.all():
                said_by = await _name(session, link.said_by_id)
                links.append(
                    {
                        "from": from_name,
                        "relation": link.relation,
                        "to": to_name,
                        "said_by": "the assistant" if link.said_by_id is None else said_by,
                        "stands": link.confirmed_at is not None,
                    }
                )
    return Opening(
        rules=rules,
        invitation=asked,
        record=record,
        links=tuple(links),
        refusals=await _refusals(session, invitation.display_name, now),
    )


@dataclass(frozen=True)
class _Claimed:
    """The one judgement of a link, claimed: whose model asks it (the owner's), the question, and
    the owner's words it weighs, with when he last said each (``weighed``: a word said again
    meanwhile is not the one weighed)."""

    owner_id: UUID
    opening: Opening
    weighed: dict[UUID, datetime]


async def _claim(session: AsyncSession, invitation_id: UUID, now: datetime) -> _Claimed | None:
    """Claim the one judgement of the link, under its lock: whose model asks it and what, or
    ``None`` when there is nothing to weigh (the link is closed or no longer stopped, a word that
    stops it has no exception, there is no owner) or it was weighed already, or stopped, since the
    link was made. The claim (an act ``exception_weighed``) is flushed: the caller commits it
    before the model is asked."""
    locked = await lock_link(session, invitation_id)
    if locked is None or not is_open(locked, now):
        return None
    stopping = await stopping_directives(session, locked, now)
    if not stopping or any(not directive.except_words for directive in stopping):
        return None
    made_at = await link_made_at(session, locked)
    if await _since(session, locked.id, ("exception_weighed", "joining_stopped"), made_at):
        return None
    try:
        owner = await owner_of_now(session, now)
    except LookupError:
        return None
    await note_act(
        session,
        act="exception_weighed",
        by=DOMO_LABEL,
        reason=None,
        turn_of=None,
        person_id=locked.person_id,
        invitation_id=locked.id,
        now=now,
    )
    return _Claimed(
        owner,
        await _case(session, locked, stopping, now),
        {directive.id: directive.set_at for directive in stopping},
    )


async def _let_in(
    session: AsyncSession, invitation_id: UUID, claimed: _Claimed, now: datetime
) -> tuple[bool, UUID | None]:
    """The verdict "covered", under the lock of the link: whether the link may be used now, and
    the owner's id when his news were kept. It is let in only when it is still open and what
    stops it is exactly the owner's words weighed, as he said them then (a word said again or a
    new one meanwhile was not weighed: the link stays stopped), and when the claim was not told
    lost meanwhile (``joining_stopped``, by the upkeep or another tab, while the verdict was on its
    way: the owner was told it stays stopped, and it does). Then an act ``exception_used`` of
    each, the last one owed and told to the owner (``tell_owner_of``). Flushed."""
    locked = await lock_link(session, invitation_id)
    if locked is None or not is_open(locked, now):
        return False, None
    stopping = await stopping_directives(session, locked, now)
    if not stopping:
        # Nothing stops it any more (the owner lifted his word): nothing to tell.
        return True, None
    made_at = await link_made_at(session, locked)
    if await _since(session, locked.id, ("joining_stopped",), made_at) is not None:
        return False, None
    if any(claimed.weighed.get(d.id) != d.set_at for d in stopping):
        return False, None
    await note_exceptions(
        session,
        ",".join(str(directive.id) for directive in stopping),
        person_id=locked.person_id,
        turn_of=None,
        now=now,
        invitation_id=locked.id,
    )
    told = await tell_owner_of(
        session, "exception_used", knows=lambda _owner: False, now=now, invitation_id=locked.id
    )
    return True, told


async def _under_way(session: AsyncSession, invitation_id: UUID, now: datetime) -> bool:
    """Whether the link is being weighed now: claimed since it was made, less than
    ``WEIGHING_HELD`` ago, and no verdict written since."""
    invitation = await session.get(Invitation, invitation_id)
    if invitation is None:
        return False
    made_at = await link_made_at(session, invitation)
    claim = await _since(session, invitation_id, ("exception_weighed",), made_at)
    if claim is None or now - claim.at >= WEIGHING_HELD:
        return False
    verdict = await _since(session, invitation_id, ("exception_used", "joining_stopped"), made_at)
    return verdict is None


async def at_the_page(
    session: AsyncSession,
    invitation: Invitation,
    now: datetime,
    *,
    model_of: ModelOf | None,
    notify: Notify,
) -> bool:
    """The page of a link ``service.nobody_new_since`` stops at ``now``: whether it may be used
    now (see the module docstring). ``model_of`` is the owner's model when the page is opened;
    ``None`` for the form's submission, which never judges, reads the verdict kept and writes
    nothing (a throttled or refused form never spends the judgement nor tells the owner). When it
    may not be used, the owner is told once per link (but while another page weighs it), and
    woken (``notify``) after the commit. Once claimed, the judgement and its verdict run shielded
    from the request's cancellation: a page left during the call still ends with its verdict
    written and the owner told. Any error is the page of a link that cannot be used. Commits."""
    invitation_id = invitation.id
    if model_of is None:
        return False
    try:
        claimed = await _claim(session, invitation_id, now)
    except Exception as error:
        # A case that cannot be read lets nobody in: the link is stopped, as without it.
        logger.warning("A link could not be weighed (%s)", type(error).__name__)
        await session.rollback()
        claimed = None
    if claimed is None:
        if await _under_way(session, invitation_id, now):
            # Another page weighs it: stopped, and the judgement tells the owner.
            await session.commit()
            return False
        return await _stopped(session, invitation_id, now, notify)
    # The claim is kept, and nothing is held while the model is asked.
    await session.commit()
    usable = False
    with anyio.CancelScope(shield=True):
        usable = await _judged(session, invitation_id, claimed, now, model_of, notify)
    return usable


async def _judged(
    session: AsyncSession,
    invitation_id: UUID,
    claimed: _Claimed,
    now: datetime,
    model_of: ModelOf,
    notify: Notify,
) -> bool:
    """The question of a claimed link and its verdict (``at_the_page``). The owner's rules kept
    for someone forgotten of that name are read here, once the claim is committed (``_kept``): the
    claim itself stays short."""
    opening = claimed.opening
    try:
        opening = replace(opening, kept=await _kept(session, str(opening.invitation["name"]), now))
    except Exception as error:
        # A fact that cannot be read leaves it out: the question is asked without it.
        logger.warning("The rules kept for a name could not be read (%s)", type(error).__name__)
        await session.rollback()
    if await covered(model_of, claimed.owner_id, opening):
        try:
            usable, told = await _let_in(session, invitation_id, claimed, now)
            if usable:
                await session.commit()
                if told is not None:
                    notify(told)
                return True
        except Exception as error:
            # Nothing half written lets anyone in: the link is stopped, as without it.
            logger.warning("A verdict could not be kept (%s)", type(error).__name__)
        await session.rollback()
    return await _stopped(session, invitation_id, now, notify)


async def _stopped(
    session: AsyncSession, invitation_id: UUID, now: datetime, notify: Notify
) -> bool:
    """The link stays stopped, and the owner is told once per link and woken once it committed:
    one outcome told for a link. Under its lock it is read again: a link closed meanwhile is
    stopped and tells nothing; one nothing stops any more (a verdict landed, the word lifted) may
    be used."""
    locked = await lock_link(session, invitation_id)
    if locked is None or not is_open(locked, now):
        await session.commit()
        return False
    if not await stopping_directives(session, locked, now):
        await session.commit()
        return True
    told = await tell_the_owner_nobody_new_came(session, locked, now)
    await session.commit()
    if told is not None:
        notify(told)
    return False


async def tell_of_lost_weighings(session_factory: SessionFactory, now: datetime) -> list[UUID]:
    """The links whose judgement was claimed more than ``WEIGHING_HELD`` before ``now`` (since
    they were made, within their life) and never got a verdict (the core stopped during the
    call): each stays stopped, as before the question, and the owner is told once of each
    (``_stopped``), in a transaction of its own (a link's record and invitation are held only
    while it is told: ``made_roles.LOCK_ORDER``). The owners to wake once committed, each once.
    Commits."""
    claimed = aliased(PersonAct)
    verdict = aliased(PersonAct)
    async with session_factory() as session:
        found = await session.scalars(
            select(claimed.invitation_id)
            .where(
                claimed.act == "exception_weighed",
                claimed.invitation_id.is_not(None),
                claimed.at <= now - WEIGHING_HELD,
                claimed.at > now - INVITATION_TTL - WEIGHING_HELD,
                ~exists().where(
                    verdict.invitation_id == claimed.invitation_id,
                    verdict.act.in_(("exception_used", "joining_stopped")),
                    verdict.at >= claimed.at,
                ),
            )
            .distinct()
        )
        told: list[UUID] = []
        for invitation_id in list(found):
            if invitation_id is None or await _under_way(session, invitation_id, now):
                continue
            invitation = await session.get(Invitation, invitation_id)
            if invitation is None:
                continue
            made_at = await link_made_at(session, invitation)
            if await _since(session, invitation_id, ("exception_weighed",), made_at) is None:
                continue
            locked = await lock_link(session, invitation_id)
            owner = None
            if (
                locked is not None
                and is_open(locked, now)
                and await stopping_directives(session, locked, now)
            ):
                owner = await tell_the_owner_nobody_new_came(session, locked, now)
            # Whatever came of it, what the link locked is let go before the next is locked.
            await session.commit()
            if owner is not None and owner not in told:
                told.append(owner)
        await session.commit()
    return told
