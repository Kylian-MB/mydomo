"""Helpers the rewritten tests of the second batch share (design of step 3, natural access).

``without_starting_grant`` takes a type out of a starting role's bundle, so that the code has no
rule for it (the judge's in a turn, the own yes of whom it is for outside one). The others are
copies of small helpers of test modules this batch does not rewrite, kept here so that these tests
import on their own.
"""

import re
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from html import unescape
from typing import Any

from chat_support import PILOT_MODELS
from domo_core.access.models import STARTING_ROLES, AccessGrant
from domo_core.llm.models import Provider, ProviderModel, new_provider_id
from domo_core.llm.spending_models import SpendingLimit
from sqlalchemy import select, update


async def without_starting_grant(session_factory: Any, role: str, *scopes: str) -> None:
    """The starting role ``role`` (or the assistant, ``"assistant"``) no longer holds a grant on
    each of ``scopes`` (ended now, as ``access.grants.end`` ends one): what it was given at the
    start no longer opens it."""
    whose = (
        AccessGrant.subject_kind == "assistant"
        if role == "assistant"
        else AccessGrant.role_id == STARTING_ROLES[role]
    )
    async with session_factory() as writer:
        await writer.execute(
            update(AccessGrant)
            .where(
                whose,
                AccessGrant.scope_kind == "type",
                AccessGrant.scope.in_(scopes),
                AccessGrant.ended_at.is_(None),
            )
            .values(ended_at=datetime.now(UTC))
        )
        await writer.commit()


# --- the keys (as ``test_spending`` and ``test_key_tools`` write them) ---------------------------


async def add_key(
    session_factory: Any,
    giver: uuid.UUID,
    *,
    general: bool = False,
    models: Sequence[str] = PILOT_MODELS,
    kind: str = "openai_compatible",
    base_url: str = "https://llm.example.com/v1",
) -> Provider:
    """A key of ``giver`` with a key in the vault, listing ``models`` (committed)."""
    provider_id = new_provider_id()
    row = Provider(
        id=provider_id,
        kind=kind,
        base_url=base_url,
        secret_ref=f"provider:{provider_id}:api_key",
        given_by=giver,
        is_general=general,
    )
    async with session_factory() as writer:
        writer.add(row)
        await writer.flush()
        writer.add_all(ProviderModel(provider_id=provider_id, model_id=m) for m in models)
        await writer.commit()
    return row


async def add_limit(
    session_factory: Any,
    provider_id: str,
    *,
    amount: str,
    set_by: uuid.UUID,
    currency: str = "USD",
    period: str = "month",
    person_id: uuid.UUID | None = None,
    warn_at: int | None = None,
    role: str | None = None,
    split: str | None = None,
) -> uuid.UUID:
    """A firm limit on the key ``provider_id`` (for one person, a role, or the whole key),
    committed."""
    async with session_factory() as writer:
        limit = SpendingLimit(
            provider_id=provider_id,
            person_id=person_id,
            role=role,
            split=split,
            amount=Decimal(amount),
            currency=currency,
            period=period,
            warn_at_percent=warn_at,
            set_by=set_by,
        )
        writer.add(limit)
        await writer.commit()
        return limit.id


async def all_keys(chat: Any) -> list[Provider]:
    """Every key of the household (committed), oldest first."""
    async with chat.server.session_factory() as reader:
        found = await reader.execute(select(Provider).order_by(Provider.created_at, Provider.id))
        return list(found.scalars().all())


_KEY_NEW_BUTTON = re.compile(r'<button[^>]*data-action="key-new"[^>]*\bhx-get="([^"]+)"')


def key_new_button_url(fragment: str) -> str | None:
    """Where the "Add the key" button of a fragment goes, if it has one."""
    found = _KEY_NEW_BUTTON.search(fragment)
    return unescape(found.group(1)) if found else None


def error_of(reply: Any) -> str:
    """The ``error`` event of a reply (exactly one)."""
    (error,) = [event.data for event in reply.events if event.event == "error"]
    return error


def context_lines(system: str) -> list[str]:
    """The lines of the context block of a system prompt."""
    return system.split("\n\nContext\n", 1)[1].splitlines()
