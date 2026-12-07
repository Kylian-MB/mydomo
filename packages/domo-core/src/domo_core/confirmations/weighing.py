"""Someone else's yes is weighed before what it agrees to runs (the owner's decision, « Domo pèse
avant »).

A yes given by someone other than the owner to a request that waits for an adult's agreement (a
child's request, ``child.agree``, or a request of the assistant's own about the whole house,
``store.about_the_house``), tapped on its card or said in words, changed or not, is weighed by the
assistant before the request runs (``owes``). The code first checks who may say yes at all
(``store.approves``: the rights not given, a deny the owner wrote on ``house.set``, a rule that
names an approver): the weighing comes after it, and never lets through a yes the code refuses.
The owner's own yes is never weighed.

ONE small question is asked, apart from any turn (``weigh``): is this yes enough, should the owner
or another adult answer instead, or should it not be done, from plain facts the code reads
(``YesCase``: what the request does, who asked it, who said yes, where they stand towards the
house, their role and what the owner took from them; the owner's own words of them only where
``people.whose.reads_the_owner_s_words`` lets them be read, which is never in the turn of
someone who is not the owner). It answers one line (``read_verdict``): ``run``, ``owner: why``,
``adult: why`` or ``decline: why``, on the task ``judge`` (a protected one: never a model under
``medium``), on the owner's keys and under his limits (``ModelOf``, as at the opening of a link,
``household.opening``), in ``WEIGHING_SECONDS`` at most.

The yes is held on the request while it is weighed (``hold``: ``weighing_by``, ``weighing_since``,
``weighing_via``; the request stays ``pending``), committed before the model is asked so that no
lock is held meanwhile; a second yes while it is weighed weighs nothing (``under_way``), and is
told so. A model that does not answer (an error, the time up, no key, a spending limit reached, a
word it cannot read) leaves the yes held: nothing runs and nothing is refused, the card says it is
being weighed, and the upkeep weighs it again once ``WEIGHING_HELD`` passed
(``confirmations.weighed_again``). What the model is given and what it answers are never logged:
only the kind of a failure is.
"""

import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Literal, cast

import anyio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.judge import judge_prompt
from domo_core.access.judge import read_verdict as read_access_verdict
from domo_core.accounts.actors import actor_of
from domo_core.accounts.models import Person
from domo_core.actions.catalog import PolicyTables
from domo_core.actions.described import cut_to_a_fact
from domo_core.confirmations.describe import description_for_a_model
from domo_core.confirmations.models import Confirmation
from domo_core.confirmations.store import about_the_house, requester_of
from domo_core.confirmations.who_agrees import agrees_for_children
from domo_core.db import SessionFactory
from domo_core.llm.factory import ModelFactory
from domo_core.llm.types import (
    ChatChunk,
    ChatMessage,
    ChatModel,
    JsonObject,
    ModelCallError,
    ToolCall,
)
from domo_core.people.models import MadeRole
from domo_core.policy.models import PolicyRight
from domo_core.policy.rights import RightsTable

logger = logging.getLogger(__name__)

# The longest the question waits for its answer, the choice of the model included (as at the
# opening of a link, ``household.opening.OPENING_SECONDS``).
WEIGHING_SECONDS: Final = 5.0
# The longest answer asked of the model, in tokens: a word and one short sentence.
WEIGHING_OUTPUT_TOKENS: Final = 80
# A yes held for less than this is being weighed: a second yes, or the page, waits for its
# verdict. Held longer, its weighing was lost (the model did not answer, or the core stopped
# during the call): the upkeep weighs it again, and a new yes may take its place.
WEIGHING_HELD: Final = timedelta(seconds=20)
# The longest reason kept of a verdict (``Confirmation.ask_reason`` holds 300, a card's line
# less).
MAX_WEIGHED_REASON_LENGTH: Final = 200
# What is trimmed around the verdict's word: spaces, plain punctuation and markup.
_AROUND: Final = " \t\r\n.,;:!?\"'`*_~#()[]<>"

# The owner's model for the question: his id gives the model of the task ``judge`` on a key he may
# use, counted for him (``None`` when there is none).
ModelOf = Callable[[uuid.UUID], Awaitable[ChatModel | None]]

# What the question may answer: the yes is enough (``run``), the owner (``owner``) or another adult
# (``adult``) should answer instead, or it should not be done (``decline``).
VerdictKind = Literal["run", "owner", "adult", "decline"]
_KINDS: Final[tuple[VerdictKind, ...]] = ("run", "owner", "adult", "decline")
# The ways a yes is given that may be held (``Confirmation.weighing_via``).
HeldVia = Literal["button", "explicit_phrase", "phrase", "classifier", "change", "proof"]
_VIAS: Final[tuple[HeldVia, ...]] = (
    "button",
    "explicit_phrase",
    "phrase",
    "classifier",
    "change",
    "proof",
)


@dataclass(frozen=True)
class Verdict:
    """What the question answered: its ``kind`` and, but for ``run``, why (``reason``, one short
    sentence of the model's, cut to ``MAX_WEIGHED_REASON_LENGTH``)."""

    kind: VerdictKind
    reason: str | None = None

    def __repr__(self) -> str:
        # The model's words never reach a log by a repr.
        return f"Verdict({self.kind})"


@dataclass(frozen=True)
class Held:
    """A yes held on a request while it is weighed: the request, who gave it, how, and since
    when (``Confirmation.weighing_since``: a yes held again since is another one); whether the
    code was sure it was theirs (``sure``) and the means of its proof (``means``), so that its
    weighing again takes it as it was given."""

    confirmation_id: uuid.UUID
    decider_id: uuid.UUID
    via: HeldVia
    since: datetime
    sure: bool = True
    means: str | None = None


def owes(c: Confirmation, decider: Person) -> bool:
    """Whether ``decider``'s yes to ``c`` is weighed before it runs: someone other than the owner,
    and other than the one who asked, answering a request that waits for an adult's agreement,
    and not one that the person it concerns answers alone (their own yes). That is a child's
    request or one about the whole house, and also a request a rule of the owner sends to an
    adult for someone else (weighed the same way: someone else's yes is never run unweighed)."""
    return (
        c.approver_kind == "adult"
        and decider.role != "owner"
        and decider.id != requester_of(c)
        and c.concerned_id is None
    )


def held_of(c: Confirmation) -> Held | None:
    """The yes held on ``c``, if one is: ``None`` when none is, or its giver was forgotten
    meanwhile (nobody's yes is held then)."""
    via = None if c.weighing_via is None else as_held_via(c.weighing_via)
    if c.weighing_since is None or c.weighing_by is None or via is None:
        return None
    sure = True if c.weighing_sure is None else c.weighing_sure
    return Held(c.id, c.weighing_by, via, c.weighing_since, sure, c.weighing_means)


def is_held(c: Confirmation) -> bool:
    """Whether a yes is held on ``c`` while it waits (``pending``): what its card shows as being
    weighed."""
    return c.status == "pending" and c.weighing_since is not None


def under_way(c: Confirmation, now: datetime) -> bool:
    """Whether the yes held on ``c`` is being weighed now: held less than ``WEIGHING_HELD`` ago
    by someone who is still known."""
    held = held_of(c)
    return c.status == "pending" and held is not None and now - held.since < WEIGHING_HELD


def lost(c: Confirmation, now: datetime) -> bool:
    """Whether the yes held on ``c`` lost its weighing: held ``WEIGHING_HELD`` ago or more, the
    request still waiting."""
    return c.status == "pending" and c.weighing_since is not None and not under_way(c, now)


def is_this(c: Confirmation, held: Held) -> bool:
    """Whether the yes held on ``c`` is still ``held``: the same giver, the same moment."""
    now_held = held_of(c)
    return (
        c.status == "pending"
        and now_held is not None
        and (now_held.decider_id, now_held.since) == (held.decider_id, held.since)
    )


def as_held_via(via: str) -> HeldVia | None:
    """``via`` as a way a held yes keeps, ``None`` for any other (the judge's leave)."""
    return next((one for one in _VIAS if one == via), None)


def hold(
    c: Confirmation,
    decider: Person,
    via: HeldVia,
    now: datetime,
    *,
    sure: bool = True,
    means: str | None = None,
    change: JsonObject | None = None,
) -> Held:
    """Hold ``decider``'s yes on ``c`` while it is weighed, from ``now``, with whether the code
    was sure of it, the means of its proof and, for a "yes, but", the change it asked (kept apart:
    the request is written with it only when the weighing lets it run). The request stays
    ``pending``. Not flushed: the caller commits it before the model is asked."""
    c.weighing_by = decider.id
    c.weighing_since = now
    c.weighing_via = via
    c.weighing_sure = sure
    c.weighing_means = means
    c.weighing_change = None if change is None else dict(change)
    return Held(c.id, decider.id, via, now, sure, means)


def again(c: Confirmation, held: Held, now: datetime) -> Held:
    """Hold the same yes ``held`` on ``c`` again from ``now`` (its weighing was lost), as it was
    given, its change kept. Not flushed."""
    c.weighing_since = now
    return Held(c.id, held.decider_id, held.via, now, held.sure, held.means)


def release(c: Confirmation) -> None:
    """Nothing is held on ``c`` any more (its yes runs, the request is answered otherwise, or
    the held yes is let go)."""
    c.weighing_by = None
    c.weighing_since = None
    c.weighing_via = None
    c.weighing_sure = None
    c.weighing_means = None
    c.weighing_change = None


@dataclass(frozen=True)
class YesCase:
    """What the question is given (see the module docstring): the ``request``, who said yes
    (``yes_by``) and how (``how``). Plain facts, each text cut to a fact."""

    request: JsonObject
    yes_by: JsonObject
    how: str

    def __repr__(self) -> str:
        # What the house wrote of someone never reaches a log by a repr.
        return "YesCase()"

    def as_json(self) -> JsonObject:
        return {"request": self.request, "yes_by": self.yes_by, "how": self.how}


def _fact(text: str | None) -> str | None:
    return None if text is None else cut_to_a_fact(text)


async def _role_name(session: AsyncSession, person: Person) -> str:
    """The role of ``person`` as the house calls it: the role the assistant made for them, else
    their base role."""
    made = actor_of(person).made_role
    if made is not None:
        name = await session.scalar(select(MadeRole.name).where(MadeRole.id == made))
        if name is not None:
            return cut_to_a_fact(name)
    return person.role


async def case_of(
    session: AsyncSession,
    c: Confirmation,
    decider: Person,
    *,
    via: str,
    rights: RightsTable,
    policy: PolicyTables,
    owner_words: bool,
) -> YesCase:
    """What the question is given for ``decider``'s yes to ``c`` given ``via``, under the
    ``rights`` and the catalog ``policy`` in force. ``owner_words``: the owner's own words of the
    one who said yes may be read here (``people.whose.reads_the_owner_s_words``); else none of
    them is given, only the kinds of actions he denied them. Reads only."""
    if c.by_domo and about_the_house(c):
        asked_by: object = "the assistant"
    else:
        asker = await session.get(Person, c.requester_id)
        asked_by = (
            None
            if asker is None
            else {
                "name": cut_to_a_fact(asker.display_name),
                "child": asker.is_child,
                "standing": asker.standing,
            }
        )
    request: JsonObject = {
        "does": cut_to_a_fact(description_for_a_model(c)),
        "for_the_house": about_the_house(c),
        "asked_by": cast(JsonObject, asked_by),
        "assistant_reason": _fact(c.idea_reason),
    }
    denied = await session.execute(
        select(PolicyRight.action_type, PolicyRight.summary)
        .where(
            PolicyRight.person_id == decider.id,
            PolicyRight.access == "deny",
            PolicyRight.revoked_at.is_(None),
            PolicyRight.paused_at.is_(None),
        )
        .order_by(PolicyRight.created_at, PolicyRight.id)
    )
    rows = denied.all()
    yes_by: JsonObject = {
        "name": cut_to_a_fact(decider.display_name),
        "role": await _role_name(session, decider),
        "standing": decider.standing,
        "may_say_yes_for_children": agrees_for_children(
            actor_of(decider), rights=rights, policy=policy
        ),
        "owner_took_from_them": [action_type for action_type, _ in rows],
        "owner_words": [cut_to_a_fact(summary) for _, summary in rows] if owner_words else [],
    }
    return YesCase(request=request, yes_by=yes_by, how=via)


def read_verdict(answer: str) -> Verdict | None:
    """The verdict the model's ``answer`` says, ``None`` when it says none (an answer that is not
    one of the four, a sentence, nothing): a verdict that cannot be read is no answer. The word
    is read once spaces, plain punctuation and markup around it are trimmed; what follows its
    colon is the reason, one line, cut to ``MAX_WEIGHED_REASON_LENGTH`` (none for ``run``)."""
    line = answer.strip().splitlines()[0] if answer.strip() else ""
    word, _, rest = line.partition(":")
    said = word.strip(_AROUND).lower()
    kind: VerdictKind | None = next((one for one in _KINDS if said == one), None)
    if kind is None:
        return None
    if kind == "run":
        return Verdict("run") if not rest.strip(_AROUND) else None
    reason = " ".join(rest.split())
    if not reason:
        return None
    if len(reason) > MAX_WEIGHED_REASON_LENGTH:
        reason = reason[: MAX_WEIGHED_REASON_LENGTH - 1] + "…"
    return Verdict(kind, reason)


def read_judged(answer: str) -> Verdict | None:
    """The judge's verdict on a yes (``access.judge.read_verdict``), as this module reads it:
    ``do`` lets the yes run, ``ask`` sends it to the owner, ``do_not`` declines it, with its
    reason cut to ``MAX_WEIGHED_REASON_LENGTH``; ``None`` when it says no verdict."""
    read = read_access_verdict(answer)
    if read is None:
        return None
    said = read[0]
    if said.verdict == "do":
        return Verdict("run")
    reason = said.reason
    if len(reason) > MAX_WEIGHED_REASON_LENGTH:
        reason = reason[: MAX_WEIGHED_REASON_LENGTH - 1] + "…"
    return Verdict("owner" if said.verdict == "ask" else "decline", reason)


async def weigh(
    model_of: ModelOf | None, owner_id: uuid.UUID | None, case: YesCase
) -> Verdict | None:
    """What the owner's model says of the yes of ``case``: ``None`` when there is no owner, no
    model for it (``model_of`` ``None``: nothing gives one here), when the call fails (a spending
    limit reached included), calls a tool, says nothing that reads as a verdict, or takes longer
    than ``WEIGHING_SECONDS`` with the choice of the model. What it is given and what it answers
    are never logged."""
    if model_of is None or owner_id is None:
        return None
    pieces: list[str] = []
    # The judge of access weighs it, in its case ``weigh`` (design of step 3, 3.8).
    given = json.dumps({"case": "weigh", **case.as_json()}, ensure_ascii=False)
    with anyio.move_on_after(WEIGHING_SECONDS):
        try:
            model = await model_of(owner_id)
            if model is None:
                return None
            stream = model.stream(
                system=judge_prompt(),
                messages=[ChatMessage("user", given)],
                max_output_tokens=WEIGHING_OUTPUT_TOKENS,
                think=False,
            )
            async with aclosing(stream) as items:
                async for item in items:
                    if isinstance(item, ToolCall):
                        return None
                    if isinstance(item, ChatChunk):
                        pieces.append(item.text)
        except ModelCallError as error:
            logger.info("A yes could not be weighed (%s)", error.kind)
            return None
        except Exception as error:
            # Whatever went wrong runs nothing and refuses nothing: the yes stays held.
            logger.warning("A yes could not be weighed (%s)", type(error).__name__)
            return None
        return read_judged("".join(pieces))
    logger.info("A yes took too long to weigh")
    return None


def owner_judge(
    session_factory: SessionFactory,
    model_factory: Callable[[], ModelFactory],
    clock: Callable[[], datetime],
) -> ModelOf:
    """The model of the task ``judge`` on a key the owner may use (a key past one of its limits
    is passed over), whose calls count for him: the weighing of a yes is his, as the opening of a
    link is (``household.routes``)."""

    async def model_of(owner_id: uuid.UUID) -> ChatModel | None:
        # Here: the texts' scheduler reads the confirmations' cards.
        from domo_core.texts.scheduler import person_models

        models = await person_models(session_factory, model_factory, clock, owner_id)
        return None if models is None else await models.model_for("judge")

    return model_of
