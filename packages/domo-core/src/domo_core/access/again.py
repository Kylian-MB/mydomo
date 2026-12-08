"""Level 0 read again when a yes comes (design of step 3, part 3.4): a request that waited runs on
the yes, unless the base or a lock holds it back. No grant is read: the yes answered what the code
had no rule for. ``held_back`` reads the base and the locks without a condition alone, no model;
``at_the_yes`` reads every lock on the act and its things: an "ask me first" of someone who has
not said yes yet asks them next, and a lock with words goes to the judge (one call at most), whose
``ask``, or silence, asks the one who set it.

``goes_at_once`` is level 0 alone for what no model call asks: a click on a page, or which link
an idea of the assistant's is for. It says yes only when the code does.
"""

from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.actor import Actor, domo_actor
from domo_core.access.decide import (
    Ask,
    Go,
    Judge,
    Outcome,
    Stop,
    asked_first,
    from_verdict,
    whom,
)
from domo_core.access.judge import fallback
from domo_core.access.level0 import AskFirst, No, NoRule, Question, Yes, decide, holds_back
from domo_core.access.question import Asking, gather
from domo_core.actions.catalog import PolicyTables
from domo_core.actions.described import DescribedAction
from domo_core.household.settings import load_policy_settings
from domo_core.people.directives import refusal_for


async def held_back(
    session: AsyncSession,
    actor: Actor,
    action: DescribedAction,
    policy: PolicyTables,
    now: datetime,
    things: Sequence[UUID] = (),
    *,
    his_act: bool = False,
    since: datetime | None = None,
) -> No | None:
    """Why ``action``, asked by ``actor`` and said yes to, may not run now (``level0.holds_back``:
    the base and the locks without a condition), or ``None``: it runs. ``his_act``: it is the
    assistant's act in ``actor``'s turn; an owner's directive that holds ``actor`` back lets it
    through when the exception the assistant named is one the owner's words allow
    (``people.directives.refusal_for``: only he names one). ``since``: when it was decided (a
    chain's step, review A2): an "ask me first" or a lock with words set since then holds it back
    too, as nobody can be asked nor the judge read while it runs; those set before were read when
    it was decided. Reads only."""
    question = await _question(session, actor, action, policy, now, things, his_act=his_act)
    held = holds_back(question, his_act=his_act)
    if isinstance(held, No):
        return held
    if since is not None and held is not None:
        newer = _set_since(question, held, since)
        if newer is not None:
            return No("lock", newer)
    return await his_side(session, actor, action, policy, now)


def _set_since(question: Question, held: AskFirst | NoRule, since: datetime) -> UUID | None:
    """The first of the locks ``held`` is about that was set after ``since``, or ``None``."""
    ids = (held.rule_id,) if isinstance(held, AskFirst) else held.lock_ids
    for rule in question.rules:
        if rule.id in ids and rule.set_at is not None and rule.set_at > since:
            return rule.id
    return None


async def his_side(
    session: AsyncSession,
    actor: Actor,
    action: DescribedAction,
    policy: PolicyTables,
    now: datetime,
) -> No | None:
    """For an act of a person's that is the assistant's own too (``DescribedAction.also_domo``: a
    note in his name, ruling R29), what holds him back on it (the base, a lock on him without a
    condition): the stricter of the two stands (B17). ``None`` for any other act. Reads only."""
    if not action.also_domo or actor.subject != "person":
        return None
    held = await binding(session, domo_actor(), action, policy, now)
    return held if isinstance(held, No) else None


async def binding(
    session: AsyncSession,
    actor: Actor,
    action: DescribedAction,
    policy: PolicyTables,
    now: datetime,
    things: Sequence[UUID] = (),
    *,
    his_act: bool = False,
) -> No | AskFirst | NoRule | None:
    """Every lock that binds ``actor`` on ``action`` and its ``things`` (``level0.holds_back``),
    as ``held_back`` reads the base: a lock without a condition, an "ask me first" of someone
    else, a lock with words. Reads only."""
    question = await _question(session, actor, action, policy, now, things, his_act=his_act)
    return holds_back(question, his_act=his_act)


async def _question(
    session: AsyncSession,
    actor: Actor,
    action: DescribedAction,
    policy: PolicyTables,
    now: datetime,
    things: Sequence[UUID],
    *,
    his_act: bool,
) -> Question:
    """The facts ``binding`` reads: a directive the assistant's named exception lets through is
    not read as refusing his act."""
    settings = await load_policy_settings(session)
    local = now.astimezone(settings.time_zone) if settings.time_zone else now
    asking = Asking(actor, "written", things=tuple(things))
    question = await gather(session, asking, action, policy, now, local_now=local)
    if (
        his_act
        and question.directive_refused
        and await refusal_for(session, domo_actor(), action, now) is None
    ):
        question = replace(question, directive_refused=False)
    return question


async def at_the_yes(
    session: AsyncSession,
    actor: Actor,
    action: DescribedAction,
    policy: PolicyTables,
    judge: Judge | None,
    now: datetime,
    things: Sequence[UUID] = (),
    *,
    answered: frozenset[UUID] = frozenset(),
) -> Outcome:
    """Whether ``action``, asked by ``actor`` and said yes to by ``answered`` (the one who answers
    now included), runs now: ``Go``; ``Stop`` for the base or a lock without a condition; ``Ask``
    of the next one who set an "ask me first" on it or on one of its ``things``, or of the one who
    set a lock with words the judge (``judge``; ``None``, or silent: his own fallback) does not see
    met. The judge's ``do_not`` stops it.

    The one who asked answering their own request is decided again as who they are now (review
    W8): who became a child or a guest since gives no yes the code would not let them give now;
    what level 0 leaves to the judge goes to whom his ask would go, theirs alone if it is theirs
    (the judge is not asked again: his question is what they answer)."""
    settings = await load_policy_settings(session)
    local = now.astimezone(settings.time_zone) if settings.time_zone else now
    asking = Asking(actor, "written", things=tuple(things))
    question = await gather(session, asking, action, policy, now, local_now=local)
    his = await his_side(session, actor, action, policy, now)
    if his is not None:
        return Stop(his.reason, his.said, his.rule_id)
    held = holds_back(question, answered)
    if held is None and actor.person_id in answered:
        return await _as_they_are_now(session, question, now)
    match held:
        case None:
            return Go("natural")
        case No():
            return Stop(held.reason, held.said, held.rule_id)
        case AskFirst():
            return await asked_first(session, held, now)
        case NoRule():
            verdict = (
                fallback(question, held, "act", idea=False)
                if judge is None
                else await judge(question, held, action, "act")
            )
            return await from_verdict(session, question, held, verdict, now)


async def _as_they_are_now(session: AsyncSession, question: Question, now: datetime) -> Outcome:
    """The requester's own yes, read as level 0 reads who they are now (``at_the_yes``)."""
    answer = decide(question)
    match answer:
        case Yes():
            return Go("natural")
        case No():
            return Stop(answer.reason, answer.said, answer.rule_id)
        case AskFirst():
            return await asked_first(session, answer, now)
        case NoRule():
            ask, approver, concerned = await whom(session, question, answer.doubt, now)
            if approver == "self" and concerned in (None, question.who.person_id):
                return Go("natural")
            return Ask(ask, approver, concerned, answer.why)


async def goes_at_once(
    session: AsyncSession,
    actor: Actor,
    action: DescribedAction,
    policy: PolicyTables,
    now: datetime,
) -> bool:
    """Whether the code alone lets ``actor`` do ``action`` now: level 0 says yes (natural access,
    a grant, the owner). No judge is asked: nothing anyone said is there for it to read, so what
    only a model could weigh is not a yes here. Reads only."""
    settings = await load_policy_settings(session)
    local = now.astimezone(settings.time_zone) if settings.time_zone else now
    question = await gather(session, Asking(actor, "written"), action, policy, now, local_now=local)
    return isinstance(decide(question), Yes)
