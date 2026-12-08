"""Whether a type is open to someone at all, read once for many types: what a list of tools, a
card's buttons or a step of the code ask before anything is asked of access for one act.

A gate holds the facts that do not depend on the act (who asks, the grants and the locks on them,
the household's time) and answers for one type with no I/O:

* ``open``: the base does not keep the type from them (the owner's alone, closed to the
  assistant, a person's own outside their turn, a voice nobody knows outside the house's
  gestures) and no lock without a condition holds it (level 0's ``holds_back``). Anything else
  stays open: whether the act goes is access's to decide when it is asked (natural access, a
  grant, the judge), never a list's;
* ``granted``: open, and a grant without words on the type, or on everything, holds now: for
  what the base keeps from someone unless it was given them (a port of the machine for the
  assistant, a person's requests in a turn he acts in on his own).

A type the catalog does not know is never open. Reads only.
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.actor import Actor, domo_actor
from domo_core.access.level0 import (
    No,
    Question,
    Rule,
    Who,
    asked_first_by,
    holds_back,
    type_grant,
)
from domo_core.access.question import roles_of, rules_of, who_of
from domo_core.actions.catalog import (
    CLOSED_TO_DOMO,
    NOT_ON_HIS_OWN,
    OWNER_ONLY_ACTIONS,
    PolicyTables,
)
from domo_core.household.settings import load_policy_settings


@dataclass(frozen=True)
class Gate:
    """The base and the rules of one actor, at one moment (``gate_of``)."""

    who: Who
    rules: tuple[Rule, ...]
    policy: PolicyTables
    now: datetime | None = None
    in_their_turn: bool = True

    def _question(self, action_type: str) -> Question:
        return Question(
            who=self.who,
            action_type=action_type,
            owner_only=action_type in OWNER_ONLY_ACTIONS,
            closed_to_assistant=action_type in CLOSED_TO_DOMO,
            person_proper=action_type in NOT_ON_HIS_OWN,
            in_their_turn=self.in_their_turn,
            rules=self.rules,
            now=self.now,
        )

    def open(self, action_type: str) -> bool:
        """Whether neither the base nor a lock keeps ``action_type`` from them."""
        if action_type not in self.policy.known:
            return False
        # An "ask me first" or a lock with words leaves it open: asked, or judged, when used.
        return not isinstance(holds_back(self._question(action_type)), No)

    @property
    def owner(self) -> bool:
        """Whether it is the owner's gate: he holds every grant of the house by the base."""
        return self.who.owner

    def asks_first(self, action_type: str) -> bool:
        """Whether an "ask me first" lock holds ``action_type`` for them: open, yet not at once,
        the yes of the one who set it first (never theirs: a lock they set asks nobody)."""
        if action_type not in self.policy.known:
            return False
        return asked_first_by(self._question(action_type)) is not None

    def granted(self, action_type: str) -> bool:
        """Whether ``action_type`` is open and a grant on it holds now (the owner's, by the
        base: ledger R5)."""
        if self.owner:
            return self.open(action_type)
        if action_type not in self.policy.known:
            return False
        return type_grant(self._question(action_type)) is not None


async def gate_of(
    session: AsyncSession,
    actor: Actor,
    policy: PolicyTables,
    now: datetime,
    *,
    in_their_turn: bool = True,
) -> Gate:
    """The gate of ``actor`` now: their roles, the grants and locks on them, in the household's
    time (with no time zone set, UTC, as ``access.decide`` reads it: review B8).
    ``in_their_turn``: the person asks in their own turn (a turn the assistant acts in on his own
    is not theirs). Reads only."""
    settings = await load_policy_settings(session)
    local = now.astimezone(settings.time_zone) if settings.time_zone else now
    roles: frozenset[UUID] = frozenset()
    if actor.subject == "person":
        roles = await roles_of(session, actor.person_id)
    who = who_of(actor, roles)
    rules = await rules_of(session, who, local_now=local)
    return Gate(who, rules, policy, local, in_their_turn)


def bare_gate(actor: Actor, policy: PolicyTables) -> Gate:
    """The base alone for ``actor``, with no grant and no lock read: what a caller that read none
    knows (a lock it did not read is not there for it)."""
    return Gate(who_of(actor), (), policy)


@dataclass(frozen=True)
class Gates:
    """The gates of one turn: the person's, and the assistant's for his own acts in it."""

    person: Gate
    assistant: Gate


async def gates_of(
    session: AsyncSession, actor: Actor, policy: PolicyTables, now: datetime
) -> Gates:
    """The person's gate and the assistant's, now (``gate_of``). Reads only."""
    return Gates(
        await gate_of(session, actor, policy, now),
        await gate_of(session, domo_actor(), policy, now, in_their_turn=False),
    )
