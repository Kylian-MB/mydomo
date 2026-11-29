"""What an owner wrote on purpose, and whether it is the owner of now's or a former owner's.

One notion, read everywhere: a rule written as owner keeps its writer (``writer``), and it is the
owner's (``"owner"``) while that writer owns the house, a former owner's (``"former_owner"``) once
the house changed hands (``whose``). Nothing is dropped or frozen at a hand-over: a former owner's
rule stays in force, as it was written, until someone changes it. What differs is only who may lift
it: the owner of now changes any; a rule of the owner of now is never the assistant's to lift; a
former owner's is, by his judgement (``tools.owner_rule_tools``), judged and shown as any gesture of
his own, the judge being told whose rule it was and when the house changed hands.

Where each kind keeps its writer:

* a right (``policy_rights.created_by``): only an owner applies rights (``rights.apply`` is the
  owner's alone), so every right is an owner's rule;
* a directive on people (``owner_directives.set_by``): only an owner sets one;
* a line an owner said for a made role (``role_accesses.set_by``, with ``by_owner``);
* a line on a key written by the owner of then (``provider_users.set_by`` with ``as_owner``);
* a setting only the owner sets (``policy_settings.updated_by``, ``OWNERS_SETTINGS``);
* an end of access: an invitation made by the owner of then (``invitations.created_by`` with
  ``as_owner``), or a change of stay or of role whose journal entry says ``as_owner``.

A rule is named by a reference (``Rule.ref``): ``right:<id>``, ``directive:<id>``,
``role_line:<role id>:<action type>``, ``key_line:<id>`` or ``setting:<key>``. The rules of former
owners still in force are listed (``former_rules``), each said as data, with whether the assistant
judged to keep it as it is (``keep``: a mark, ``FormerRuleKept``; the rule stays, still a former
owner's). The owner of now keeping one himself makes it his (``adopt``: written by him from then
on, out of the assistant's reach), without his saying it again. Removing one
(``remove``) is what lifting it means for its kind: a right revoked, a directive ended (nothing
given back), a line of a role or of a key taken away (the role's base, or the key's other lines,
decide again), a setting back to its default.

Reads only, but ``keep`` and ``remove``, which flush.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.accounts.models import Person
from domo_core.audit.models import AuditEntry
from domo_core.llm.models import Provider, ProviderUser
from domo_core.llm.types import JsonObject
from domo_core.people.models import FormerRuleKept, MadeRole, OwnerDirective, RoleAccess
from domo_core.policy.models import PolicyRight, PolicySetting
from domo_core.policy.settings import (
    ADULT_AGE_KEY,
    GUESTS_OWN_KEY,
    HEAR_OUTSIDE_KEY,
    LIFETIME_KEY,
    TELL_ACCESS_KEY,
    TIME_ZONE_KEY,
    TOOLS_BASE_KEY,
    VOICE_GESTURE_KEY,
    VOICE_UNSURE_KEY,
    WRITER_SECONDS_KEY,
)

__all__ = [
    "HANDED_OVER",
    "OWNERS_SETTINGS",
    "Rule",
    "RuleKind",
    "Whose",
    "adopt",
    "changed_hands_at",
    "find",
    "former_rules",
    "is_the_owner_now",
    "keep",
    "names_of",
    "owner_now",
    "remove",
    "whose",
]

RuleKind = Literal["right", "directive", "role_line", "key_line", "setting"]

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
        WRITER_SECONDS_KEY,
        TOOLS_BASE_KEY,
        ADULT_AGE_KEY,
        TELL_ACCESS_KEY,
        GUESTS_OWN_KEY,
        HEAR_OUTSIDE_KEY,
        VOICE_UNSURE_KEY,
        VOICE_GESTURE_KEY,
    }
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


@dataclass(frozen=True)
class Rule:
    """One rule an owner wrote, in force: its reference (``ref``), its ``kind``, its writer, whose
    it is now (``whose``), whether the assistant judged to keep it as it is (``kept``), and what it
    says, as data (``says``: names and words someone wrote)."""

    ref: str
    kind: RuleKind
    writer: UUID
    whose: Whose
    kept: bool
    says: JsonObject

    def as_json(self, names: Mapping[UUID, str]) -> JsonObject:
        """The rule as the assistant reads it: its reference, kind, who wrote it (by name), whether
        it is a former owner's, whether it was kept, and what it says."""
        return {
            "rule": self.ref,
            "kind": self.kind,
            "written_by": names.get(self.writer, ""),
            "former_owner": self.whose == "former_owner",
            "kept": self.kept,
            **self.says,
        }


async def _name(session: AsyncSession, person_id: UUID | None) -> str | None:
    if person_id is None:
        return None
    return await session.scalar(select(Person.display_name).where(Person.id == person_id))


_Row = tuple[str, UUID, JsonObject]


async def _rights(session: AsyncSession) -> list[_Row]:
    found = await session.scalars(
        select(PolicyRight)
        .where(PolicyRight.revoked_at.is_(None))
        .order_by(PolicyRight.created_at, PolicyRight.id)
    )
    rows: list[_Row] = []
    for right in list(found):
        about: str | None
        if right.for_domo:
            about = "the assistant"
        elif right.person_id is not None:
            about = (await _name(session, right.person_id)) or right.forgotten_name
        elif right.role is not None:
            about = f"role:{right.role}"
        else:
            about = "everyone"
        says: JsonObject = {
            "about": about,
            "action_type": right.action_type,
            "summary": right.summary,
            "paused": right.paused_at is not None,
        }
        rows.append((f"right:{right.id}", right.created_by, says))
    return rows


async def _directives(session: AsyncSession, now: datetime) -> list[_Row]:
    # Not at the top: ``people.directives`` reads the household, which reads this module.
    from domo_core.people.directives import directives_now

    rows: list[_Row] = []
    for directive in await directives_now(session, now):
        says: JsonObject = {"directive": directive.kind, "set_at": directive.set_at.isoformat()}
        if directive.person_id is not None:
            says["person"] = (await _name(session, directive.person_id)) or directive.description
        if directive.description:
            says["said"] = directive.description
        if directive.except_words:
            says["except"] = directive.except_words
        if directive.until is not None:
            says["until"] = directive.until.isoformat()
        rows.append((f"directive:{directive.id}", directive.set_by, says))
    return rows


async def _role_lines(session: AsyncSession) -> list[_Row]:
    found = await session.execute(
        select(RoleAccess, MadeRole.name)
        .join(MadeRole, MadeRole.id == RoleAccess.role_id)
        .where(
            MadeRole.deleted_at.is_(None),
            RoleAccess.by_owner.is_(True),
            RoleAccess.set_by.is_not(None),
        )
        .order_by(MadeRole.created_at, RoleAccess.action_type)
    )
    rows: list[_Row] = []
    for line, name in found.all():
        if line.set_by is None:
            continue
        says: JsonObject = {
            "role": name,
            "action_type": line.action_type,
            "access": line.access,
            "summary": line.summary,
        }
        rows.append((f"role_line:{line.role_id}:{line.action_type}", line.set_by, says))
    return rows


async def _key_lines(session: AsyncSession) -> list[_Row]:
    found = await session.execute(
        select(ProviderUser, Provider.kind, Provider.is_general)
        .join(Provider, Provider.id == ProviderUser.provider_id)
        .where(ProviderUser.as_owner.is_(True), ProviderUser.scope == "person")
        .order_by(ProviderUser.set_at, ProviderUser.id)
    )
    rows: list[_Row] = []
    for line, kind, general in found.all():
        says: JsonObject = {
            "key": f"{kind} key, general" if general else f"{kind} key",
            "person": await _name(session, line.person_id),
            "may_use_it": line.allowed,
        }
        rows.append((f"key_line:{line.id}", line.set_by, says))
    return rows


async def _settings(session: AsyncSession) -> list[_Row]:
    found = await session.scalars(
        select(PolicySetting)
        .where(PolicySetting.key.in_(sorted(OWNERS_SETTINGS)))
        .order_by(PolicySetting.key)
    )
    rows: list[_Row] = []
    for row in found:
        says: JsonObject = {"setting": row.key, "value": row.value}
        rows.append((f"setting:{row.key}", row.updated_by, says))
    return rows


async def _all(session: AsyncSession, now: datetime) -> list[Rule]:
    owner = await owner_now(session)
    kept = {
        (rule, writer)
        for rule, writer in (
            await session.execute(select(FormerRuleKept.rule, FormerRuleKept.writer_id))
        ).all()
    }
    kinds: tuple[tuple[RuleKind, list[_Row]], ...] = (
        ("right", await _rights(session)),
        ("directive", await _directives(session, now)),
        ("role_line", await _role_lines(session)),
        ("key_line", await _key_lines(session)),
        ("setting", await _settings(session)),
    )
    rules: list[Rule] = []
    for kind, rows in kinds:
        for ref, writer, says in rows:
            owned = whose(writer, owner)
            if owned is not None:
                rules.append(Rule(ref, kind, writer, owned, (ref, writer) in kept, says))
    return rules


async def former_rules(session: AsyncSession, now: datetime) -> list[Rule]:
    """The rules of former owners in force at ``now``, by kind, the oldest first in each. Reads
    only."""
    return [rule for rule in await _all(session, now) if rule.whose == "former_owner"]


async def find(session: AsyncSession, ref: str, now: datetime) -> Rule | None:
    """The rule an owner wrote that ``ref`` names, in force at ``now``; ``None`` when there is
    none (a reference that names nothing, or a rule ended). Reads only."""
    return next((rule for rule in await _all(session, now) if rule.ref == ref), None)


async def names_of(session: AsyncSession, rules: Sequence[Rule]) -> dict[UUID, str]:
    """The display names of the writers of ``rules``."""
    writers = {rule.writer for rule in rules}
    if not writers:
        return {}
    found = await session.execute(
        select(Person.id, Person.display_name).where(Person.id.in_(writers))
    )
    return {person_id: name for person_id, name in found.all()}


async def keep(session: AsyncSession, rule: Rule, *, by: str) -> None:
    """Mark a former owner's ``rule`` kept as it is, by ``by`` (``domo`` or ``person:<id>``): it
    stays his and in force, and is no longer among those to judge. Kept already, nothing changes.
    Flushed."""
    if rule.kept:
        return
    session.add(FormerRuleKept(rule=rule.ref, writer_id=rule.writer, by=by))
    await session.flush()


async def adopt(session: AsyncSession, rule: Rule, *, owner: UUID, now: datetime) -> str:
    """The owner of now (``owner``) keeps a former owner's ``rule`` himself: from now on it is his
    rule, as he wrote it (the same words), and no longer the assistant's to lift. A right is
    replaced by the same right of his (a right is never rewritten: the old one is revoked at
    ``now``); every other kind takes him as its writer. The rule's reference after it. Flushed."""
    kind, _, rest = rule.ref.partition(":")
    if kind == "right":
        old = await session.get(PolicyRight, UUID(rest))
        if old is None:
            return rule.ref
        old.revoked_at = now
        await session.flush()
        new = PolicyRight(
            person_id=old.person_id,
            role=old.role,
            for_domo=old.for_domo,
            action_type=old.action_type,
            access=old.access,
            approver=old.approver,
            limit_expression=old.limit_expression,
            judge_question=old.judge_question,
            ask=old.ask,
            ask_when=old.ask_when,
            summary=old.summary,
            owner_words=old.owner_words,
            draft_id=old.draft_id,
            created_by=owner,
            paused_at=old.paused_at,
            forgotten_name=old.forgotten_name,
        )
        session.add(new)
        await session.flush()
        return f"right:{new.id}"
    if kind == "directive":
        directive = await session.get(OwnerDirective, UUID(rest))
        if directive is not None:
            directive.set_by = owner
    elif kind == "role_line":
        role_id, _, action_type = rest.partition(":")
        line = await session.get(RoleAccess, (UUID(role_id), action_type))
        if line is not None:
            line.set_by = owner
    elif kind == "key_line":
        key_line = await session.get(ProviderUser, UUID(rest))
        if key_line is not None:
            key_line.set_by, key_line.as_owner = owner, True
    else:
        setting = await session.get(PolicySetting, rest)
        if setting is not None:
            setting.updated_by = owner
    await session.flush()
    return rule.ref


async def remove(session: AsyncSession, rule: Rule, *, now: datetime) -> None:
    """Lift ``rule`` at ``now`` (see the module docstring): it no longer applies. Flushed."""
    kind, _, rest = rule.ref.partition(":")
    if kind == "right":
        right = await session.get(PolicyRight, UUID(rest))
        if right is not None and right.revoked_at is None:
            right.revoked_at = now
    elif kind == "directive":
        directive = await session.get(OwnerDirective, UUID(rest))
        if directive is not None:
            # Not at the top: ``people.directives`` reads the household, which reads this module.
            from domo_core.people.directives import end_one

            await end_one(session, directive, now)
    elif kind == "role_line":
        role_id, _, action_type = rest.partition(":")
        await session.execute(
            delete(RoleAccess).where(
                RoleAccess.role_id == UUID(role_id), RoleAccess.action_type == action_type
            )
        )
    elif kind == "key_line":
        await session.execute(delete(ProviderUser).where(ProviderUser.id == UUID(rest)))
    else:
        await session.execute(delete(PolicySetting).where(PolicySetting.key == rest))
    await session.flush()
