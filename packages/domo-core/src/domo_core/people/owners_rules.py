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

Reads only, but ``keep`` and ``remove`` (``tools.owner_rule_tools``), which flush.
"""

from datetime import datetime
from typing import Final, Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.accounts.models import Person
from domo_core.audit.models import AuditEntry

__all__ = [
    "HANDED_OVER",
    "Whose",
    "changed_hands_at",
    "is_the_owner_now",
    "owner_now",
    "whose",
]

Whose = Literal["owner", "former_owner"]

# The journal's line of a hand-over of the house (``household.service.transfer_ownership``).
HANDED_OVER: Final = "household.ownership_transferred"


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
