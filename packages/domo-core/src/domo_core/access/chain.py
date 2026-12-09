"""A chain of actions through access (design of step 3, part 3.8; decision 0008).

A chain is asked once and its steps run later, one after the other, after a yes or at once. Each
step is decided with the facts of the moment the person asked (``ChainBasis``, stored with the
request: ``confirmations.chain_basis``): who they were (their role then), where they were, and the
grants given to them themselves that were in force then. What the chain itself takes from the
person on the way never stops its next steps (handing the owner's role over, then leaving), and a
grant given since opens nothing it did not open then.

When the chain is asked for (``tools.chain.DoInOrder.plan``), each step goes through level 0
alone (``step_answer``): a ``No`` refuses the chain, an "ask me first" asks its setter, and when
one step at least has no rule, the judge reads the whole chain once (``judge_chain``: one model
call for the chain, one question, one yes). Once said yes to, or let through, each step reads
level 0 again before it runs (``access.again``): the base, and a lock set meanwhile, win.

``judged_actor`` is who a step is decided as: the person as the database holds them now, with
the role they had when they asked, as long as the steps done so far are the only change to it
(handing the owner's role over is the one step that changes it: they become an adult); with
their role of now when someone else changed it.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Final, cast
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.actor import Actor, Role, as_role, asked_as
from domo_core.access.again import his_side
from domo_core.access.decide import Judge, Outcome, from_verdict
from domo_core.access.level0 import (
    Answer,
    AskFirst,
    Effect,
    No,
    NoRule,
    Question,
    Where,
    decide,
)
from domo_core.access.models import AccessGrant
from domo_core.access.question import Asking, gather, where_of, who_of
from domo_core.actions.catalog import PolicyTables
from domo_core.actions.described import DescribedAction

_FIELDS: Final = frozenset({"role", "where", "grant_ids"})
_WHERE_FIELDS: Final = frozenset({"place_id", "at_home", "sure"})
# The step by which a chain changes the role of the one who asked.
_HANDS_THE_ROLE_OVER: Final = "household.transfer_ownership"


@dataclass(frozen=True)
class ChainBasis:
    """What a chain remembers of the one who asked, as they were when they asked: their
    ``role``, ``where`` they were, and the ids of the grants given to them themselves then
    (``grant_ids``). Stored with the request of the chain."""

    role: Role
    where: Where
    grant_ids: frozenset[UUID]

    def as_json(self) -> dict[str, object]:
        """The basis as it is stored: the role, where, and the ids as texts, in order."""
        return {
            "role": self.role,
            "where": {
                "place_id": None if self.where.place_id is None else str(self.where.place_id),
                "at_home": self.where.at_home,
                "sure": self.where.sure,
            },
            "grant_ids": sorted(str(grant) for grant in self.grant_ids),
        }

    @classmethod
    def from_json(cls, data: object) -> "ChainBasis":
        """The inverse of ``as_json``. ``ValueError`` unless ``data`` is exactly what it writes: a
        stored basis that does not read back is never guessed."""
        if not isinstance(data, Mapping) or frozenset(cast(Mapping[str, object], data)) != _FIELDS:
            raise ValueError("the basis of a chain is a role, where, and the ids of grants")
        stored = cast(Mapping[str, object], data)
        role, where, grant_ids = stored["role"], stored["where"], stored["grant_ids"]
        if not isinstance(role, str):
            raise ValueError("the role of a chain's basis is a text")
        if (
            not isinstance(where, Mapping)
            or frozenset(cast(Mapping[str, object], where)) != _WHERE_FIELDS
        ):
            raise ValueError("where a chain was asked is a place, at home, and sure")
        at = cast(Mapping[str, object], where)
        place, at_home, sure = at["place_id"], at["at_home"], at["sure"]
        if place is not None and not isinstance(place, str):
            raise ValueError("the place of a chain's basis is an id")
        if not isinstance(at_home, bool) or not isinstance(sure, bool):
            raise ValueError("at home and sure are true or false")
        if not isinstance(grant_ids, list):
            raise ValueError("the grants of a chain's basis are a list of ids")
        ids: set[UUID] = set()
        for grant in cast(list[object], grant_ids):
            if not isinstance(grant, str):
                raise ValueError("the id of a grant is a text")
            ids.add(UUID(grant))
        return cls(
            as_role(role),
            Where(None if place is None else UUID(place), at_home=at_home, sure=sure),
            frozenset(ids),
        )


async def basis_of(session: AsyncSession, asking: Asking, now: datetime) -> ChainBasis:
    """What a chain asked as ``asking`` says remembers of the one who asked, now: their role,
    where they are (the microphone's room of the sentence, or a fresh presence) and the ids of
    the grants given to them themselves in force. Reads only."""
    actor = asking.actor
    who = who_of(actor)
    where = await where_of(session, asking, who, now)
    if actor.subject == "domo":
        mine = AccessGrant.subject_kind == "assistant"
    else:
        mine = AccessGrant.person_id == actor.person_id
    found = await session.scalars(
        select(AccessGrant.id).where(
            mine, AccessGrant.ended_at.is_(None), AccessGrant.trigger_id.is_(None)
        )
    )
    return ChainBasis(actor.role, where, frozenset(found))


def judged_actor(actor_now: Actor, basis: ChainBasis, done: Sequence[DescribedAction]) -> Actor:
    """The person as a step of their chain is decided as (see the module docstring)."""
    me = f"person:{actor_now.person_id}"
    handed_over = any(
        action.action_type == _HANDS_THE_ROLE_OVER and action.facts.get("from") == me
        for action in done
    )
    expected: Role = "adult" if handed_over else basis.role
    return asked_as(actor_now, basis.role) if actor_now.role == expected else actor_now


def in_chain(asking: Asking, basis: ChainBasis | None) -> Asking:
    """``asking`` with the facts of the ask a chain remembers (``basis``): where the person was
    and their grants then. Without a basis, the facts of now."""
    if basis is None:
        return asking
    return replace(asking, where=basis.where, grant_ids=basis.grant_ids)


async def step_answer(
    session: AsyncSession,
    asking: Asking,
    action: DescribedAction,
    policy: PolicyTables,
    now: datetime,
    *,
    local_now: datetime | None = None,
) -> tuple[Question, Answer]:
    """Level 0 alone on a step of a chain, asked as ``asking`` says (``in_chain`` for a step
    decided with the facts of the ask): the facts, and the answer. Reads only."""
    question = await gather(session, asking, action, policy, now, local_now)
    # A step that is the assistant's own act too is refused by what holds him back (B17).
    his = await his_side(session, asking.actor, action, policy, now)
    return question, decide(question) if his is None else his


@dataclass(frozen=True)
class Steps:
    """What level 0 said of the steps of a chain, and of the chain itself, as one: ``refused``
    (the first ``No``, with its index among the answers), else ``asked`` (the first "ask me
    first"), else ``no_rule`` (every step that had none, as one ``NoRule`` for the judge), else
    nothing: every step goes."""

    refused: tuple[int, No] | None = None
    asked: AskFirst | None = None
    no_rule: NoRule | None = None
    # What the steps do, the strictest of each (a silent judge reads it, not the chain's own).
    effect: Effect | None = None


def strictest(effects: Sequence[Effect]) -> Effect | None:
    """The effects of a chain's steps as one: it reads only if they all do, is undone only if
    each is; it costs, leaves the house or opens rights if one does."""
    if not effects:
        return None
    return Effect(
        reads=all(e.reads for e in effects),
        undoable=all(e.undoable or e.reads for e in effects),
        costs=any(e.costs for e in effects),
        outward=any(e.outward for e in effects),
        opens_rights=any(e.opens_rights for e in effects),
    )


def together(answers: Sequence[Answer], effects: Sequence[Effect] = ()) -> Steps:
    """The answers of level 0 on the steps of a chain (in order, the chain's own last) as one;
    ``effects``: what its steps do."""
    asked: AskFirst | None = None
    none: list[NoRule] = []
    for index, answer in enumerate(answers):
        match answer:
            case No():
                return Steps(refused=(index, answer))
            case AskFirst():
                asked = asked or answer
            case NoRule():
                none.append(answer)
            case _:
                pass
    if asked is not None:
        return Steps(asked=asked)
    if not none:
        return Steps()
    locks = tuple(dict.fromkeys(lock for rule in none for lock in rule.lock_ids))
    why = tuple(dict.fromkeys(w for rule in none for w in rule.why))
    words = tuple(dict.fromkeys(w for rule in none for w in rule.words))
    doubt = "who" if any(rule.doubt == "who" for rule in none) else "thing"
    things = tuple(dict.fromkeys(t for rule in none for t in rule.things))
    return Steps(
        no_rule=NoRule(why, words, doubt, things, lock_ids=locks), effect=strictest(effects)
    )


async def judge_chain(
    session: AsyncSession,
    asking: Asking,
    chain: DescribedAction,
    policy: PolicyTables,
    judge: Judge,
    now: datetime,
    why: NoRule,
    *,
    local_now: datetime | None = None,
    steps_effect: Effect | None = None,
) -> Outcome:
    """The judge reads the whole chain once (``chain``: its own action, which says its steps),
    for the steps the code had no rule for (``why``), and whom to ask is the code's: one model
    call. ``asking.things`` are the things its steps touch; ``steps_effect``: what they do, the
    question's effect (a silent judge's fallback reads it, never the chain's own alone)."""
    question = await gather(session, asking, chain, policy, now, local_now)
    if steps_effect is not None:
        question = replace(question, effect=steps_effect)
    verdict = await judge(question, why, chain, "act")
    outcome = await from_verdict(session, question, why, verdict, now)
    return replace(outcome, model_calls=1)
