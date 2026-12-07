"""What an owner wrote on purpose, and whether it is the owner of now's or a former owner's.

One notion, read everywhere: a rule written as owner keeps its writer (``writer``), and it is the
owner's (``"owner"``) while that writer owns the house, a former owner's (``"former_owner"``) once
the house changed hands (``whose``). Nothing is dropped or frozen at a hand-over: a former owner's
rule stays in force, as it was written, until someone changes it. What differs is only who may lift
it: the owner of now changes any; a rule of the owner of now is never the assistant's to lift; a
former owner's is, by his judgement (``tools.owner_rule_tools``), judged and shown as any gesture of
his own, the judge being told whose rule it was, what it says and whom it is about, unless it
belongs to the base (``closed_to_his_removal``): then he looks, keeps it or goes over it with the
new owner, and she alone removes it or keeps it as hers.

Where each kind keeps its writer:

* a grant or a lock a person wrote (``access_grants.set_by``, ``access_locks.set_by``, as
  ``person:<id>``): whose it is follows whether its writer owns the house now; one the assistant
  wrote is none of an owner's;
* a directive on people (``owner_directives.set_by``): only an owner sets one;
* a line on the house's key written by the owner of then (``provider_users.set_by`` with
  ``as_owner``; a line on someone's own key is the choice of its giver, not a rule of the house);
* a setting only the owner sets (``policy_settings.updated_by``, ``OWNERS_SETTINGS``);
* a spending limit on the house's key set by an owner (``spending_limits.set_by``: the owner of
  now, or someone who handed the house over, as the journal says);
* an end of access: an invitation made by the owner of then (``invitations.created_by`` with
  ``as_owner``), or a change of stay or of role whose journal entry says ``as_owner``.

A rule is named by a reference (``Rule.ref``): ``grant:<id>``, ``lock:<id>``, ``directive:<id>``,
``key_line:<id>``, ``setting:<key>`` or ``spending_limit:<id>``. The rules of former owners still in
force are listed (``former_rules``), each said as data, with whether the assistant judged to keep it
as it is (``keep``: a mark, ``FormerRuleKept``; the rule stays, still a former owner's) and whether
he may remove it himself. The owner of now keeping one himself makes it his (``adopt``: written by
him from then on, out of the assistant's reach), without his saying it again. Removing one
(``remove``) is what lifting it means for its kind: a grant or a lock ended, a directive ended
(nothing given back), a line of a key taken away (the key's other lines decide again), a setting
back to its default, a spending limit taken away.

Reads only, but ``keep``, ``adopt`` and ``remove``, which flush.
"""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final, Literal
from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.models import AccessGrant, AccessLock
from domo_core.accounts.actors import is_child
from domo_core.accounts.models import Person
from domo_core.actions.catalog import (
    CHILD_AGREE,
    CLOSED_TO_DOMO,
    HOUSE_SET,
    PROGRAM_OUT,
    PROGRAM_TYPES,
    SECRET_TYPES,
)
from domo_core.audit.log import append_audit
from domo_core.audit.models import AuditEntry
from domo_core.household.models import PolicySetting
from domo_core.household.settings import (
    ADULT_AGE_KEY,
    GUESTS_OWN_KEY,
    HEAR_OUTSIDE_KEY,
    LIFETIME_KEY,
    TELL_ACCESS_KEY,
    TIME_ZONE_KEY,
    TOOLS_BASE_KEY,
    VOICE_GESTURE_KEY,
)
from domo_core.llm.models import Provider, ProviderUser
from domo_core.llm.spending_models import SpendingLimit
from domo_core.llm.types import JsonObject
from domo_core.people.models import FormerRuleKept, MadeRole, OwnerDirective

__all__ = [
    "BASE_SETTINGS",
    "BASE_TYPES",
    "HANDED_OVER",
    "OWNERS_SETTINGS",
    "Bearing",
    "Rule",
    "RuleKind",
    "Whose",
    "adopt",
    "changed_hands_at",
    "closed_to_his_removal",
    "find",
    "former_owners",
    "former_rules",
    "is_the_owner_now",
    "keep",
    "lock",
    "owner_now",
    "remove",
    "speaks_of",
    "to_judge",
    "whose",
]

RuleKind = Literal["grant", "lock", "directive", "key_line", "setting", "spending_limit"]

Whose = Literal["owner", "former_owner"]

# The journal's line of a hand-over of the house (``household.service.transfer_ownership``).
HANDED_OVER: Final = "household.ownership_transferred"
# The settings only the owner sets (``policy_update``, the owner's alone): his rules. Not the
# house's language (it follows the owner's own), the name of the assistant, nor the rules of the
# keys a right may give (``keys_house``).
OWNERS_SETTINGS: Final = frozenset(
    {
        LIFETIME_KEY,
        TIME_ZONE_KEY,
        TOOLS_BASE_KEY,
        ADULT_AGE_KEY,
        TELL_ACCESS_KEY,
        GUESTS_OWN_KEY,
        HEAR_OUTSIDE_KEY,
        VOICE_GESTURE_KEY,
    }
)
# The settings of the base (the owner's ruling of 2026-11-29): who spends on the house's key, what
# a program may hold, the voice's safety, whether what is heard may go outside the house (privacy),
# the age a child becomes an adult at, and the owner's check on the assistant himself: being told
# each time he gives an access on his own (a limit on him).
BASE_SETTINGS: Final = frozenset(
    {
        GUESTS_OWN_KEY,
        TELL_ACCESS_KEY,
        TOOLS_BASE_KEY,
        VOICE_GESTURE_KEY,
        HEAR_OUTSIDE_KEY,
        ADULT_AGE_KEY,
    }
)
# The action types a rule of the base bears on: what is closed to the assistant himself (secrets,
# keys and accounts, spending limits, who may do what), the secrets, what a program tries,
# agreeing for a child, and setting things for the house (a deny on it keeps that person's yes
# for the house from counting: another person's agreement, ``who_agrees.agrees_for_the_house``).
BASE_TYPES: Final = (
    CLOSED_TO_DOMO
    | SECRET_TYPES
    | {"spending.limit", CHILD_AGREE, HOUSE_SET, PROGRAM_OUT}
    | PROGRAM_TYPES
)
# The kinds that are all of the base: a line on the house's key, a spending limit.
_BASE_KINDS: Final[frozenset[RuleKind]] = frozenset({"key_line", "spending_limit"})
# A limit that reads what was spent: by the programs of the assistant's tools (``spent``), or what
# a program says it spends (``amount_cents``).
_READS_SPENDING: Final = re.compile(r"\b(spent|amount_cents)\b")
# What the assistant is asked before: a proof is of the base, a yes of one's own is not. Whose yes
# comes first: another person's is of the base, one's own (``self``) is not.
_PROOF: Final = "proof"
# What a rule says in words someone wrote, and where it names the person it is about. The reason
# of a grant or a lock is its writer's own words too.
_WORDS: Final = frozenset({"summary", "said", "except", "reason"})
_NAMES: Final = frozenset({"about", "person"})
_OWN_YES: Final = "self"
# How an author label names a person (``access.actor.actor_label``).
_PERSON_LABEL: Final = "person:"


@dataclass(frozen=True)
class Bearing:
    """What a rule bears on, as the base reads it (``closed_to_his_removal``): the action type and
    its access (for a directive, its kind), what is asked before (``ask``), whose yes first
    (``approver``), its limit, whether it is the assistant's own (``for_domo``), the setting it
    is, and whether it bears on a child (a child's record, the child role, or a made role on the
    child base)."""

    action_type: str = ""
    access: str = ""
    ask: str | None = None
    approver: str | None = None
    limit: str | None = None
    for_domo: bool = False
    setting: str = ""
    child: bool = False


def closed_to_his_removal(kind: RuleKind, bearing: Bearing) -> bool:
    """Whether a rule of ``kind`` that bears on ``bearing`` belongs to the base, which the
    assistant never removes himself, whoever wrote it (the owner's ruling of 2026-11-29): a
    spending limit or a limit that reads what was spent, any line on the house's key, who spends
    on it, a secret; a proof or another person's yes asked first; a limit on the assistant himself
    or on what a program does; the voice's safety; whether what is heard may go outside the house;
    the age of adulthood, and what bears on a child. Everything else of a former owner's he may
    remove by his judgement, judged."""
    if kind in _BASE_KINDS:
        return True
    if kind == "setting":
        return bearing.setting in BASE_SETTINGS
    restrains = bool(bearing.ask or bearing.approver or bearing.limit)
    return (
        bearing.child
        or bearing.action_type in BASE_TYPES
        or bearing.ask == _PROOF
        or (bearing.approver is not None and bearing.approver != _OWN_YES)
        or (bearing.limit is not None and _READS_SPENDING.search(bearing.limit) is not None)
        or (bearing.for_domo and (bearing.access == "deny" or restrains))
    )


async def owner_now(session: AsyncSession) -> UUID | None:
    """The owner of now, whatever their state; ``None`` before the house has one."""
    return await session.scalar(select(Person.id).where(Person.role == "owner").limit(1))


async def is_the_owner_now(session: AsyncSession, person_id: UUID | None) -> bool:
    """Whether ``person_id`` owns the house now: what a writer reads to mark what they write as
    the owner's (``as_owner``)."""
    return person_id is not None and person_id == await owner_now(session)


def whose(writer: UUID | None, owner: UUID | None) -> Whose | None:
    """Whose rule a rule written as owner by ``writer`` is, ``owner`` owning the house now: his
    (``"owner"``), a former owner's (``"former_owner"``), or ``None`` when nobody wrote it as
    owner."""
    if writer is None:
        return None
    return "owner" if writer == owner else "former_owner"


async def changed_hands_at(session: AsyncSession) -> datetime | None:
    """When the house last changed hands (the journal's last hand-over), ``None`` if never."""
    return await session.scalar(
        select(AuditEntry.ts)
        .where(AuditEntry.action == HANDED_OVER)
        .order_by(AuditEntry.id.desc())
        .limit(1)
    )


async def former_owners(session: AsyncSession) -> set[UUID]:
    """Who handed the house over, as the journal's hand-overs say."""
    found = await session.scalars(
        select(AuditEntry.details).where(AuditEntry.action == HANDED_OVER)
    )
    owners: set[UUID] = set()
    for details in found:
        giver = details.get("from")
        if isinstance(giver, str) and giver.startswith("person:"):
            owners.add(UUID(giver.removeprefix("person:")))
    return owners


@dataclass(frozen=True)
class Rule:
    """One rule an owner wrote, in force: its reference (``ref``), its ``kind``, its writer (and
    the writer's name), whose it is now (``whose``), whether the assistant judged to keep it as it
    is (``kept``), what it says, as data (``says``: names and words someone wrote), what it bears
    on (``bearing``), whom it is about (``about``: ``person:<id>``, ``role:<role>``, ``domo``,
    ``everyone`` or ``house``), whom it binds (``binds``: the subjects a speaker is matched
    against) and the owner's own words, where kept (``words``)."""

    ref: str
    kind: RuleKind
    writer: UUID
    whose: Whose
    kept: bool
    says: JsonObject
    bearing: Bearing = field(default_factory=Bearing)
    about: str = "house"
    binds: frozenset[str] = frozenset()
    words: str = ""
    writer_name: str = ""
    # Whether the person it is about (if any) is someone of now, under their name: not a record
    # emptied by a forgetting (``forgotten_at``), whose name only the owner's rule keeps.
    named: bool = True

    @property
    def base(self) -> bool:
        """Whether it belongs to the base: never the assistant's to remove himself."""
        return closed_to_his_removal(self.kind, self.bearing)

    @property
    def his_to_remove(self) -> bool:
        """Whether the assistant may remove it himself, judged: a former owner's, not of the
        base."""
        return self.whose == "former_owner" and not self.base

    def as_json(self) -> JsonObject:
        """The rule as the assistant reads it: its reference, kind, who wrote it (by name), whether
        it is a former owner's, whether it was kept, whether he may remove it himself, and what it
        says."""
        return {**self._head(), **self.says}

    def as_json_without_words(self) -> JsonObject:
        """The rule as it is read in a turn of someone else than the owner and the assistant
        (``whose.reads_the_owner_s_words``): as ``as_json``, without the words someone wrote
        (``_WORDS``) and, for a person no longer named (``named``: forgotten), without the name
        the rule keeps."""
        told: JsonObject = {key: value for key, value in self.says.items() if key not in _WORDS}
        if self.about.startswith("person:") and not self.named:
            for key in _NAMES & told.keys():
                told[key] = None
        return {**self._head(), **told}

    def _head(self) -> JsonObject:
        return {
            "rule": self.ref,
            "kind": self.kind,
            "written_by": self.writer_name,
            "former_owner": self.whose == "former_owner",
            "kept": self.kept,
            "you_may_remove_it": self.his_to_remove,
        }


@dataclass(frozen=True)
class _Raw:
    """A rule read from its table, before the people it names are read (once, for all)."""

    kind: RuleKind
    ref: str
    writer: UUID | None
    person_id: UUID | None
    build: Callable[[Person | None], tuple[JsonObject, Bearing, str, frozenset[str], str]]


def _named(person: Person | None) -> str | None:
    return None if person is None else person.display_name or None


def _child(person: Person | None) -> bool:
    return person is not None and is_child(person)


def _written_as(set_by: str) -> UUID | None:
    """The person an author label names (``person:<uuid>``); ``None`` for the assistant's."""
    if not set_by.startswith(_PERSON_LABEL):
        return None
    try:
        return UUID(set_by.removeprefix(_PERSON_LABEL))
    except ValueError:
        return None


async def _access(session: AsyncSession, limit: int | None, not_by: UUID | None) -> list[_Raw]:
    """The grants and locks in force that a person wrote (``set_by`` ``person:<id>``): only an
    owner writes a grant on the house or a lock on anyone, and every one a person wrote is kept
    here with its writer, so that ``whose`` says whether that person owns the house now."""
    rows: list[_Raw] = []
    for model in (AccessGrant, AccessLock):
        query = (
            select(model, MadeRole.name, MadeRole.base, MadeRole.starting)
            .outerjoin(MadeRole, MadeRole.id == model.role_id)
            .where(model.ended_at.is_(None), model.set_by.startswith(_PERSON_LABEL))
            .order_by(model.created_at, model.id)
            .limit(limit)
        )
        if not_by is not None:
            query = query.where(model.set_by != f"{_PERSON_LABEL}{not_by}")
        found = await session.execute(query)
        for row, role_name, role_base, starting in found.all():
            kind: RuleKind = "grant" if isinstance(row, AccessGrant) else "lock"

            def build(
                person: Person | None,
                row: AccessGrant | AccessLock = row,
                kind: RuleKind = kind,
                role_name: str | None = role_name,
                role_base: str | None = role_base,
                starting: bool | None = starting,
            ) -> tuple[JsonObject, Bearing, str, frozenset[str], str]:
                shown: str | None
                if row.subject_kind == "assistant":
                    shown, about, binds = "the assistant", "domo", frozenset({"domo"})
                elif row.subject_kind == "person":
                    # Someone forgotten is known by the name the lock kept (``people.forget``).
                    kept = row.forgotten_name if isinstance(row, AccessLock) else None
                    shown = _named(person) or kept
                    about = f"person:{row.person_id}"
                    binds = frozenset({about})
                elif row.subject_kind == "role":
                    shown = about = f"role:{role_name}"
                    marks = {f"made_role:{row.role_id}"}
                    if starting and role_base is not None:
                        # A starting role is held by every record of its kind.
                        marks.add(f"role:{role_base}")
                    binds = frozenset(marks)
                else:
                    shown = about = row.subject_kind
                    binds = frozenset({row.subject_kind})
                says: JsonObject = {
                    "about": shown,
                    "scope": row.scope_kind if not row.scope else f"{row.scope_kind}:{row.scope}",
                    "reason": row.reason,
                }
                if row.words:
                    says["said"] = row.words
                if row.until is not None:
                    says["until"] = row.until.isoformat()
                spends = isinstance(row, AccessGrant) and row.amount_cents_at_most is not None
                bearing = Bearing(
                    action_type=row.scope if row.scope_kind == "type" else "",
                    access="allow" if kind == "grant" else "deny",
                    ask="yes" if isinstance(row, AccessLock) and row.ask_first_of else None,
                    # A grant within an amount reads what is spent, as a limit on spending did.
                    limit="amount_cents" if spends else None,
                    for_domo=row.subject_kind == "assistant",
                    child=_child(person) or role_base == "child",
                )
                return says, bearing, about, binds, row.words or row.reason

            writer = _written_as(row.set_by)
            rows.append(_Raw(kind, f"{kind}:{row.id}", writer, row.person_id, build))
    return rows


async def _directives(
    session: AsyncSession, now: datetime, limit: int | None, not_by: UUID | None
) -> list[_Raw]:
    # Not at the top: ``people.directives`` reads the household, which reads this module.
    from domo_core.people.directives import directives_now

    found = [
        one for one in await directives_now(session, now) if not_by is None or one.set_by != not_by
    ]
    rows: list[_Raw] = []
    for directive in found[:limit]:

        def build(
            person: Person | None, directive: OwnerDirective = directive
        ) -> tuple[JsonObject, Bearing, str, frozenset[str], str]:
            says: JsonObject = {"directive": directive.kind, "set_at": directive.set_at.isoformat()}
            about = "house"
            binds: frozenset[str] = frozenset()
            if directive.person_id is not None:
                says["person"] = _named(person) or directive.forgotten_name or directive.description
                about = f"person:{directive.person_id}"
                binds = frozenset({about})
            if directive.description:
                says["said"] = directive.description
            if directive.except_words:
                says["except"] = directive.except_words
            if directive.until is not None:
                says["until"] = directive.until.isoformat()
            bearing = Bearing(access=directive.kind, child=_child(person))
            return says, bearing, about, binds, directive.description or ""

        rows.append(
            _Raw(
                "directive",
                f"directive:{directive.id}",
                directive.set_by,
                directive.person_id,
                build,
            )
        )
    return rows


async def _key_lines(session: AsyncSession, limit: int | None, not_by: UUID | None) -> list[_Raw]:
    # The house's key alone: a line on someone's own key is its giver's choice, not a house rule.
    found = await session.execute(
        select(ProviderUser, Provider.kind)
        .join(Provider, Provider.id == ProviderUser.provider_id)
        .where(
            ProviderUser.as_owner.is_(True),
            ProviderUser.scope == "person",
            Provider.is_general.is_(True),
            ProviderUser.set_by.is_distinct_from(not_by),
        )
        .order_by(ProviderUser.set_at, ProviderUser.id)
        .limit(limit)
    )
    rows: list[_Raw] = []
    for line, kind in found.all():

        def build(
            person: Person | None, line: ProviderUser = line, kind: str = kind
        ) -> tuple[JsonObject, Bearing, str, frozenset[str], str]:
            says: JsonObject = {
                "key": f"{kind} key, general",
                "person": _named(person) or line.forgotten_name,
                "may_use_it": line.allowed,
            }
            about = f"person:{line.person_id}"
            bearing = Bearing(access="allow" if line.allowed else "deny")
            return says, bearing, about, frozenset({about}), ""

        rows.append(_Raw("key_line", f"key_line:{line.id}", line.set_by, line.person_id, build))
    return rows


async def _settings(session: AsyncSession, limit: int | None, not_by: UUID | None) -> list[_Raw]:
    found = await session.scalars(
        select(PolicySetting)
        .where(
            PolicySetting.key.in_(sorted(OWNERS_SETTINGS)),
            PolicySetting.updated_by.is_distinct_from(not_by),
        )
        .order_by(PolicySetting.key)
        .limit(limit)
    )
    rows: list[_Raw] = []
    for row in found:

        def build(
            _person: Person | None, row: PolicySetting = row
        ) -> tuple[JsonObject, Bearing, str, frozenset[str], str]:
            says: JsonObject = {"setting": row.key, "value": row.value}
            return says, Bearing(setting=row.key), "house", frozenset(), ""

        rows.append(_Raw("setting", f"setting:{row.key}", row.updated_by, None, build))
    return rows


async def _spending_limits(
    session: AsyncSession, owners: set[UUID], most: int | None
) -> list[_Raw]:
    # The limits an owner set on the house's key (the owner of now, or someone who handed the
    # house over): a limit on someone's own key is its giver's.
    if not owners:
        return []
    found = await session.execute(
        select(SpendingLimit, Provider.kind)
        .join(Provider, Provider.id == SpendingLimit.provider_id)
        .where(Provider.is_general.is_(True), SpendingLimit.set_by.in_(owners))
        .order_by(SpendingLimit.set_at, SpendingLimit.id)
        .limit(most)
    )
    rows: list[_Raw] = []
    for limit, kind in found.all():

        def build(
            person: Person | None, limit: SpendingLimit = limit, kind: str = kind
        ) -> tuple[JsonObject, Bearing, str, frozenset[str], str]:
            says: JsonObject = {
                "key": f"{kind} key, general",
                "amount": str(limit.amount),
                "currency": limit.currency,
                "period": limit.period,
            }
            if limit.person_id is not None:
                about = f"person:{limit.person_id}"
                says["person"] = _named(person) or limit.forgotten_name
            elif limit.role is not None:
                about = f"role:{limit.role}"
                says["role"] = limit.role
                says["split"] = limit.split
            else:
                about = "everyone"
            return says, Bearing(action_type="spending.limit"), about, frozenset({about}), ""

        ref = f"spending_limit:{limit.id}"
        rows.append(_Raw("spending_limit", ref, limit.set_by, limit.person_id, build))
    return rows


async def _people(session: AsyncSession, ids: Iterable[UUID]) -> dict[UUID, Person]:
    """The records ``ids`` name, read at once."""
    wanted = set(ids)
    if not wanted:
        return {}
    found = await session.scalars(select(Person).where(Person.id.in_(wanted)))
    return {person.id: person for person in found}


async def _all(session: AsyncSession, now: datetime, *, per_kind: int | None = None) -> list[Rule]:
    """Every rule an owner wrote in force at ``now``; with ``per_kind``, the oldest of each kind
    only, enough for ``per_kind`` of them not kept (the marks kept are counted in)."""
    owner = await owner_now(session)
    # A mark counts for the hand-over it was made after only: a later one puts the rule before
    # the assistant again (for the owner of then).
    handed = (
        select(func.max(AuditEntry.ts)).where(AuditEntry.action == HANDED_OVER).scalar_subquery()
    )
    kept = {
        (rule, writer)
        for rule, writer in (
            await session.execute(
                select(FormerRuleKept.rule, FormerRuleKept.writer_id).where(
                    FormerRuleKept.kept_at >= handed
                )
            )
        ).all()
    }
    limit = None if per_kind is None else per_kind + len(kept)
    owners = await former_owners(session)
    if owner is not None:
        owners.add(owner)
    # Bounded, each kind reads only the rules of others than the owner of now: his own (his
    # again after a round trip of the house) never hide a former owner's.
    not_by = None if per_kind is None else owner
    raws = [
        *await _access(session, limit, not_by),
        *await _directives(session, now, limit, not_by),
        *await _key_lines(session, limit, not_by),
        *await _settings(session, limit, not_by),
        *await _spending_limits(session, owners if not_by is None else owners - {not_by}, limit),
    ]
    people = await _people(
        session,
        [raw.person_id for raw in raws if raw.person_id is not None]
        + [raw.writer for raw in raws if raw.writer is not None],
    )
    rules: list[Rule] = []
    for raw in raws:
        owned = whose(raw.writer, owner)
        if owned is None or raw.writer is None:
            continue
        person = None if raw.person_id is None else people.get(raw.person_id)
        says, bearing, about, binds, words = raw.build(person)
        writer = people.get(raw.writer)
        named = raw.person_id is None or (
            person is not None and person.forgotten_at is None and bool(person.display_name)
        )
        rules.append(
            Rule(
                ref=raw.ref,
                kind=raw.kind,
                writer=raw.writer,
                whose=owned,
                kept=(raw.ref, raw.writer) in kept,
                says=says,
                bearing=bearing,
                about=about,
                binds=binds,
                words=words,
                writer_name="" if writer is None else writer.display_name,
                named=named,
            )
        )
    return rules


async def former_rules(session: AsyncSession, now: datetime) -> list[Rule]:
    """The rules of former owners in force at ``now``, by kind, the oldest first in each. Reads
    only."""
    return [rule for rule in await _all(session, now) if rule.whose == "former_owner"]


async def to_judge(session: AsyncSession, now: datetime, *, limit: int) -> list[Rule]:
    """The rules of former owners in force at ``now`` that the assistant has not judged yet
    (not kept), the oldest first in each kind, ``limit`` at most: what the owner's turns are told
    (``conversation.prepare``). One query when the house never changed hands (then there is none);
    else as many queries whatever the number of rules, each bounded. Reads only."""
    if await changed_hands_at(session) is None:
        return []
    rules = await _all(session, now, per_kind=limit)
    return [rule for rule in rules if rule.whose == "former_owner" and not rule.kept][:limit]


async def find(session: AsyncSession, ref: str, now: datetime) -> Rule | None:
    """The rule an owner wrote that ``ref`` names, in force at ``now``; ``None`` when there is
    none (a reference that names nothing, or a rule ended). Reads only."""
    return next((rule for rule in await _all(session, now) if rule.ref == ref), None)


def speaks_of(rule: Rule, speaker: Person | None) -> bool:
    """Whether ``rule`` binds ``speaker`` (the person whose turn it is, or who asked): it names
    them, their role, their made role, or everyone. ``False`` with nobody."""
    if speaker is None:
        return False
    marks = {f"person:{speaker.id}", f"role:{speaker.role}", "everyone"}
    if speaker.made_role_id is not None:
        marks.add(f"made_role:{speaker.made_role_id}")
    return bool(rule.binds & marks)


async def lock(session: AsyncSession, ref: str) -> None:
    """Lock what removing or keeping the rule ``ref`` writes, before it is read again (``find``, in
    the same transaction): the row of a grant or a lock; the record a directive is on, then the
    directive, in ``people.made_roles.LOCK_ORDER`` (records, then what is on them), each ``FOR NO
    KEY UPDATE``; the row of a key's line, a setting or a spending limit. Called first in the
    transaction, so a lock taken after a wait is read again. A reference that names nothing locks
    nothing."""
    kind, _, rest = ref.partition(":")
    if kind == "setting":
        await session.execute(
            select(PolicySetting.key)
            .where(PolicySetting.key == rest)
            .with_for_update(key_share=True)
        )
        return
    try:
        ident = UUID(rest.partition(":")[0])
    except ValueError:
        return
    if kind in ("grant", "lock"):
        model = AccessGrant if kind == "grant" else AccessLock
        await session.execute(
            select(model.id).where(model.id == ident).with_for_update(key_share=True)
        )
    elif kind == "directive":
        person_id = await session.scalar(
            select(OwnerDirective.person_id).where(OwnerDirective.id == ident)
        )
        if person_id is not None:
            await session.execute(
                select(Person.id).where(Person.id == person_id).with_for_update(key_share=True)
            )
        await session.execute(
            select(OwnerDirective.id)
            .where(OwnerDirective.id == ident)
            .with_for_update(key_share=True)
        )
    elif kind == "key_line":
        await session.execute(
            select(ProviderUser.id).where(ProviderUser.id == ident).with_for_update(key_share=True)
        )
    elif kind == "spending_limit":
        await session.execute(
            select(SpendingLimit.id)
            .where(SpendingLimit.id == ident)
            .with_for_update(key_share=True)
        )


async def keep(session: AsyncSession, rule: Rule, *, by: str) -> None:
    """Mark a former owner's ``rule`` kept as it is, by ``by`` (``domo`` or ``person:<id>``): it
    stays his and in force, and is no longer among those to judge. Kept already, nothing changes;
    kept before the last hand-over (a mark that no longer counts), the mark is made again.
    Flushed."""
    if rule.kept:
        return
    again = await session.scalar(
        update(FormerRuleKept)
        .where(FormerRuleKept.rule == rule.ref, FormerRuleKept.writer_id == rule.writer)
        .values(by=by, kept_at=func.clock_timestamp())
        .returning(FormerRuleKept.id)
        .execution_options(synchronize_session=False)
    )
    if again is None:
        session.add(FormerRuleKept(rule=rule.ref, writer_id=rule.writer, by=by))
    await session.flush()


async def adopt(session: AsyncSession, rule: Rule, *, owner: UUID, now: datetime) -> str:
    """The owner of now (``owner``) keeps a former owner's ``rule`` himself: from now on it is his
    rule, as he wrote it (the same words), and no longer the assistant's to lift: it takes him as
    its writer. The rule's reference after it. Flushed."""
    kind, _, rest = rule.ref.partition(":")
    if kind in ("grant", "lock"):
        row = await session.get(AccessGrant if kind == "grant" else AccessLock, UUID(rest))
        if row is not None:
            row.set_by = f"{_PERSON_LABEL}{owner}"
    elif kind == "directive":
        directive = await session.get(OwnerDirective, UUID(rest))
        if directive is not None:
            directive.set_by = owner
    elif kind == "key_line":
        key_line = await session.get(ProviderUser, UUID(rest))
        if key_line is not None:
            key_line.set_by, key_line.as_owner = owner, True
    elif kind == "spending_limit":
        limit = await session.get(SpendingLimit, UUID(rest))
        if limit is not None:
            limit.set_by = owner
    else:
        setting = await session.get(PolicySetting, rest)
        if setting is not None:
            setting.updated_by = owner
    await session.flush()
    return rule.ref


async def _remove_limit(session: AsyncSession, limit_id: UUID, *, by: str) -> None:
    limit = await session.get(SpendingLimit, limit_id)
    if limit is None:
        return
    taken: dict[str, str | None] = {
        "provider_id": limit.provider_id,
        "person": None if limit.person_id is None else str(limit.person_id),
    }
    if limit.role is not None:
        taken = {**taken, "role": limit.role, "split": limit.split}
    await session.delete(limit)
    await session.flush()
    await append_audit(session, actor=by, action="spending.limit_removed", details=taken)


async def remove(session: AsyncSession, rule: Rule, *, by: str, now: datetime) -> None:
    """Lift ``rule`` at ``now`` (see the module docstring), ``by`` (``domo`` or ``person:<id>``)
    removing it: it no longer applies. Flushed."""
    kind, _, rest = rule.ref.partition(":")
    if kind in ("grant", "lock"):
        row = await session.get(AccessGrant if kind == "grant" else AccessLock, UUID(rest))
        if row is not None and row.ended_at is None:
            # Ended, never deleted (ledger R14): the history keeps it.
            row.ended_at = now
            await session.flush()
            await append_audit(
                session,
                actor=by,
                action="access.ended",
                details={"rule": rule.ref, "reason": row.reason},
            )
    elif kind == "directive":
        directive = await session.get(OwnerDirective, UUID(rest))
        if directive is not None:
            # Not at the top: ``people.directives`` reads the household, which reads this module.
            from domo_core.people.directives import end_one

            await end_one(session, directive, now)
    elif kind == "key_line":
        await session.execute(delete(ProviderUser).where(ProviderUser.id == UUID(rest)))
    elif kind == "spending_limit":
        await _remove_limit(session, UUID(rest), by=by)
    else:
        await session.execute(delete(PolicySetting).where(PolicySetting.key == rest))
    await session.flush()
