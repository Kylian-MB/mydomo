"""The tables of access (design of step 3, part 3.5).

* ``access_grants``: what a person, a role, everyone, a voice nobody knows ("someone") or the
  assistant may do beyond natural access: on a type, a thing, a place, a kind, an operation of a
  tool of the assistant's or everything, with an end, hours, days, an amount, a number of times
  (in all, or per calendar day, week or month: ``per``), a presence, words the judge alone reads,
  or "on site" (only while surely at home). The design calls it a key; ``key`` already names a
  model's key in the code. A grant on an operation (``<tool id>:<operation>``) is what was a
  standing agreement (design of step 3, part 3.8): that operation's cost passes without a yes.
* ``access_locks``: what they may not do, with the same bounds; "ask me first" (``ask_first_of``)
  is a lock the setter's yes opens. A lock may hold only past a cap, in code (review W8): a number
  of times (in all, or per calendar day, week or month), an amount, a stay of so many days.
* ``access_lock_uses``: each act a lock with a number of times covered and let go, for whom it
  was done (the assistant's acts in their turn count with theirs).
* ``person_roles``: the roles a person holds, several at once. A role is a named bundle of grants
  and locks (``people.models.MadeRole``, table ``roles``); the three starting ones are marked
  ``starting`` and never removed.
* ``access_verdicts``: each verdict of the judge and what came of it (``undone`` for now; see
  ``AccessVerdict``): the examples the reflex (level 1) will learn from at step 4.

An author (``set_by``, ``given_by``) is the text ``domo`` or ``person:<uuid>``
(``access.actor.actor_label``). A grant or a lock is ended by ``ended_at`` (kept, for the
history), never deleted, except with the person or role it is on.
"""

import uuid
from datetime import datetime
from typing import Final, Literal

from sqlalchemy import CheckConstraint, ForeignKey, Index, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from domo_core.db import Base
from domo_core.people.models import author_rule

SubjectKind = Literal["person", "role", "everyone", "someone", "assistant"]
ScopeKind = Literal["type", "thing", "place", "kind", "operation", "all"]
Per = Literal["day", "week", "month"]
Verdict = Literal["do", "ask", "do_not"]

# The three starting roles, by the kind of record they start from (``persons.role``). Their ids are
# fixed: the migration writes them and the code finds them without a query.
STARTING_ROLES: Final[dict[str, uuid.UUID]] = {
    "adult": uuid.UUID("00000000-0000-4000-8000-00000000a001"),
    "child": uuid.UUID("00000000-0000-4000-8000-00000000a002"),
    "guest": uuid.UUID("00000000-0000-4000-8000-00000000a003"),
}

_SUBJECT_RULE = (
    "(subject_kind = 'person') = (person_id IS NOT NULL)"
    " AND (subject_kind = 'role') = (role_id IS NOT NULL)"
)
_SCOPE_RULE = "(scope_kind = 'all') = (scope = '')"
_HOURS_RULE = (
    "(hours_from IS NULL) = (hours_to IS NULL)"
    " AND (hours_from IS NULL OR (hours_from BETWEEN 0 AND 1439 AND hours_to BETWEEN 0 AND 1440))"
)
# A presence condition names a place to be; its person, once removed, is null and the condition
# never holds again (a grant stops, a lock stays).
_PRESENT_RULE = "present_person_id IS NULL OR present_where IS NOT NULL"


def _rule_checks() -> tuple[CheckConstraint, ...]:
    return (
        CheckConstraint(
            "subject_kind IN ('person', 'role', 'everyone', 'someone', 'assistant')",
            name="subject_kind_values",
        ),
        CheckConstraint(_SUBJECT_RULE, name="subject_matches"),
        CheckConstraint(
            "scope_kind IN ('type', 'thing', 'place', 'kind', 'operation', 'all')",
            name="scope_kind_values",
        ),
        CheckConstraint(_SCOPE_RULE, name="scope_matches"),
        CheckConstraint("char_length(scope) <= 100", name="scope_length"),
        CheckConstraint(_HOURS_RULE, name="hours_bounds"),
        CheckConstraint("jsonb_typeof(weekdays) = 'array'", name="weekdays_is_an_array"),
        CheckConstraint(_PRESENT_RULE, name="present_matches"),
        CheckConstraint("present_where IN ('room', 'house')", name="present_where_values"),
        CheckConstraint("char_length(words) BETWEEN 1 AND 300", name="words_length"),
        CheckConstraint("char_length(reason) BETWEEN 1 AND 300", name="reason_length"),
        CheckConstraint(author_rule("set_by"), name="set_by_format"),
    )


class _Rule:
    """The columns a grant and a lock share."""

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    subject_kind: Mapped[str]
    person_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("persons.id", ondelete="CASCADE")
    )
    role_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("roles.id", ondelete="CASCADE"))
    scope_kind: Mapped[str]
    scope: Mapped[str] = mapped_column(server_default=text("''"))
    until: Mapped[datetime | None]
    hours_from: Mapped[int | None]
    hours_to: Mapped[int | None]
    # Days of the week, 0 Monday to 6 Sunday; empty: every day.
    weekdays: Mapped[list[int]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    present_person_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("persons.id", ondelete="SET NULL")
    )
    present_where: Mapped[str | None]
    words: Mapped[str | None]
    reason: Mapped[str]
    set_by: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=func.clock_timestamp())
    ended_at: Mapped[datetime | None]


class AccessGrant(_Rule, Base):
    """What a subject may do beyond natural access (see the module docstring)."""

    __tablename__ = "access_grants"
    __table_args__ = (
        *_rule_checks(),
        CheckConstraint("amount_cents_at_most >= 0", name="amount_positive"),
        CheckConstraint("times >= 1", name="times_positive"),
        CheckConstraint("used >= 0", name="used_positive"),
        CheckConstraint("per IN ('day', 'week', 'month')", name="per_values"),
        CheckConstraint("per IS NULL OR times IS NOT NULL", name="per_needs_times"),
        Index("ix_access_grants_person_id", "person_id", postgresql_where=text("ended_at IS NULL")),
        Index("ix_access_grants_role_id", "role_id", postgresql_where=text("ended_at IS NULL")),
        Index(
            "ix_access_grants_trigger_id",
            "trigger_id",
            postgresql_where=text("trigger_id IS NOT NULL"),
        ),
    )

    amount_cents_at_most: Mapped[int | None]
    times: Mapped[int | None]
    used: Mapped[int] = mapped_column(server_default=text("0"), default=0)
    # ``times`` counts within the calendar day, ISO week or month of now in the household's zone,
    # on what was declared spent under the grant (``madetools.models.DeclaredSpending``); none: in
    # all, on ``used``.
    per: Mapped[str | None]
    on_site: Mapped[bool] = mapped_column(server_default=text("false"), default=False)
    # The trigger this grant is kept for (``madetools.triggers``): it counts for that trigger's
    # launches alone (``access.question.rules_of``), and goes with it.
    trigger_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("made_tool_triggers.id", ondelete="CASCADE")
    )


class AccessLock(_Rule, Base):
    """What a subject may not do (see the module docstring)."""

    __tablename__ = "access_locks"
    __table_args__ = (
        *_rule_checks(),
        CheckConstraint(
            "char_length(forgotten_name) BETWEEN 1 AND 300", name="forgotten_name_length"
        ),
        Index("ix_access_locks_person_id", "person_id", postgresql_where=text("ended_at IS NULL")),
        Index("ix_access_locks_role_id", "role_id", postgresql_where=text("ended_at IS NULL")),
        CheckConstraint("times >= 1", name="times_positive"),
        CheckConstraint("per IN ('day', 'week', 'month')", name="per_values"),
        CheckConstraint("per IS NULL OR times IS NOT NULL", name="per_needs_times"),
        CheckConstraint("amount_cents_at_most >= 0", name="amount_positive"),
        CheckConstraint("stay_days_at_most >= 0", name="stay_positive"),
    )

    # The setter of an "ask me first"; once removed, null: the lock stays, a plain one.
    ask_first_of: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("persons.id", ondelete="SET NULL")
    )
    # The name the person it is on had when they were forgotten (``people.forget``): the lock
    # stays with their emptied record, and this is how it is known again (decisions 0009, 0018).
    forgotten_name: Mapped[str | None]
    # Caps (review W8): the lock holds once ``times`` acts it covers were done for the person, in
    # all or in the calendar ``per`` of now (``access_lock_uses``); for a cost over
    # ``amount_cents_at_most`` or not known; for a stay over ``stay_days_at_most`` days or with
    # no end. With none, it always holds.
    times: Mapped[int | None]
    per: Mapped[str | None]
    amount_cents_at_most: Mapped[int | None]
    stay_days_at_most: Mapped[int | None]


class AccessLockUse(Base):
    """An act a lock with a number of times covered and let go, for ``person_id`` (``None``: the
    assistant for the house, or a voice the house does not know, review-3 X10)."""

    __tablename__ = "access_lock_uses"
    __table_args__ = (
        Index("ix_access_lock_uses_lock_id_person_id_at", "lock_id", "person_id", "at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    lock_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("access_locks.id", ondelete="CASCADE"))
    person_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("persons.id", ondelete="CASCADE")
    )
    at: Mapped[datetime]


class PersonRole(Base):
    """A role a person holds."""

    __tablename__ = "person_roles"
    __table_args__ = (
        CheckConstraint(author_rule("given_by"), name="given_by_format"),
        Index("ix_person_roles_role_id", "role_id"),
    )

    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("persons.id", ondelete="CASCADE"), primary_key=True
    )
    role_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True
    )
    given_by: Mapped[str]
    given_at: Mapped[datetime] = mapped_column(server_default=func.clock_timestamp())


class AccessVerdict(Base):
    """A verdict of the judge: for whom, on what, which verdict, the doubt, the reason, whether it
    came from the model or the rule when it did not answer (``fallback``), and what came of it
    (``outcome``, with ``outcome_at``). Written now: ``undone``, when someone undid the act his
    model's ``do`` let through (``learning.undone.note_undoing``). Not written yet, for the
    reflex of step 4 (review C2 minor): ``corrected``, ``nothing`` and ``confirmation_id`` (the
    request a verdict ``ask`` led to)."""

    __tablename__ = "access_verdicts"
    __table_args__ = (
        CheckConstraint("verdict IN ('do', 'ask', 'do_not')", name="verdict_values"),
        CheckConstraint("doubt IN ('thing', 'who')", name="doubt_values"),
        CheckConstraint(
            "case_kind IN ('act', 'emergency', 'reply', 'weigh', 'opening')", name="case_values"
        ),
        CheckConstraint("char_length(action_type) BETWEEN 1 AND 100", name="action_type_length"),
        CheckConstraint("char_length(reason) <= 300", name="reason_length"),
        CheckConstraint("outcome IN ('undone', 'corrected', 'nothing')", name="outcome_values"),
        Index("ix_access_verdicts_at", "at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    at: Mapped[datetime] = mapped_column(server_default=func.clock_timestamp())
    person_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("persons.id", ondelete="SET NULL")
    )
    action_type: Mapped[str]
    case_kind: Mapped[str]
    verdict: Mapped[str]
    doubt: Mapped[str]
    reason: Mapped[str]
    fallback: Mapped[bool] = mapped_column(server_default=text("false"), default=False)
    confirmation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("confirmations.id", ondelete="SET NULL")
    )
    outcome: Mapped[str | None]
    outcome_at: Mapped[datetime | None]
