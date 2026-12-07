"""What several rewritten test modules share for step 3 (natural access), beside ``access_support``.

The owner holds every grant of the house by the base (ruling R5): what he asks goes at once, and an
"ask me first" he set on himself does not bind him. A test that needs a request of his to wait
therefore puts a lock with a condition in words on him, set by himself (on anyone else, set by the
owner): level 0 has no rule for it, and the judge reads the words (design of step 3, part 3.2, "une
condition dite en mots"). The fake model's judge then answers what the test scripts (``ASK``).
"""

import uuid
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any

from domo_core.access import grants as access_grants
from domo_core.access.grants import Bounds, On
from domo_core.access.models import AccessLock
from domo_core.accounts.actors import actor_of
from domo_core.accounts.models import Person
from domo_core.llm.catalog import UNKNOWN_PRICES, shipped_catalog
from domo_core.llm.models import Provider, ProviderModel, new_provider_id
from domo_core.llm.router import Route
from domo_core.llm.spending import reserve
from domo_core.llm.spending_models import ModelCall, SpendingLimit
from sqlalchemy import select

# The words of such a lock: only the judge reads them.
IN_WORDS = "only when I say so twice"


async def judged_for(session_factory: Any, person: Person, *action_types: str) -> None:
    """Each of ``action_types`` asked by ``person`` goes to the judge: a lock with a condition in
    words on ``person``, set by the owner (by himself when ``person`` is the owner; by ``person``
    when the household has no owner, written as it is: a test's setting, not a gesture of
    anyone's), committed."""
    async with session_factory() as writer:
        owner = await writer.scalar(select(Person).where(Person.role == "owner").limit(1))
        for action_type in action_types:
            if owner is not None:
                await access_grants.set_lock(
                    writer,
                    actor_of(owner),
                    On("person", person_id=person.id),
                    "type",
                    action_type,
                    "a lock of the test",
                    Bounds(words=IN_WORDS),
                )
                continue
            writer.add(
                AccessLock(
                    subject_kind="person",
                    person_id=person.id,
                    scope_kind="type",
                    scope=action_type,
                    reason="a lock of the test",
                    set_by=f"person:{person.id}",
                    words=IN_WORDS,
                    weekdays=[],
                )
            )
        await writer.commit()


# What the fake judge says for a request to wait for a yes, in the judge of access's own words
# (``access.judge.read_verdict``): the chat pilots' ``say_with_tool`` hands the judge its words as
# they are, and its old default ("yes") is no verdict of access's (the judge then falls back).
ASK = "ask: it waits for a yes"


# --- models' keys and their spending (as ``test_spending`` makes them, which this batch does not
# import: another batch rewrites it) -------------------------------------------------------------

PILOT_MODELS = ("example-haiku-1", "example-sonnet-1", "example-opus-1")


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


async def add_spent(
    session_factory: Any, provider_id: str, usd: str, *, person_id: uuid.UUID, at: datetime
) -> None:
    """A call of ``person_id`` on the key, settled at ``usd``, made at ``at`` (committed)."""
    async with session_factory() as writer:
        writer.add(
            ModelCall(
                provider_id=provider_id,
                person_id=person_id,
                task="conversation",
                model_id="example-sonnet-1",
                status="settled",
                reserved_usd=Decimal(usd),
                cost_usd=Decimal(usd),
                started_at=at,
                settled_at=at,
            )
        )
        await writer.commit()


def route_on(key: Provider, *, model_id: str = "example-sonnet-1") -> Route:
    """The conversation's route on ``key`` at the prices of a model the catalog does not know."""
    return Route(
        provider=key,
        model_id=model_id,
        level="medium",
        prices=UNKNOWN_PRICES,
        task="conversation",
        price_known=False,
    )


async def try_reserve(
    session_factory: Any, key: Provider, person: Person, clock: Any, usd: str
) -> Any:
    """``reserve`` for ``person`` on ``key``, committed: an id if the call fits."""
    async with session_factory() as session:
        reserved = await reserve(
            session,
            route=route_on(key),
            person_id=person.id,
            max_usd=Decimal(usd),
            now=clock(),
            catalog=shipped_catalog(),
            zone=None,
        )
        await session.commit()
    return reserved
