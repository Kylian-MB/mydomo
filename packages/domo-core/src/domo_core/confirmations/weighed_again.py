"""The yeses whose weighing was lost are weighed again by the upkeep (``confirmations.weighing``).

Someone else's yes held on a request while the assistant weighs it, held ``WEIGHING_HELD`` ago or
more with no verdict (the model did not answer: an error, the time up, no key, a spending limit
reached; or the core stopped during the call), is weighed again by a pass of the upkeep
(``weighed_again_pass``, when the core starts and every minute after), so that nobody is left
waiting on it: each such request is claimed (``claim``: the yes held again from the time of the
pass, so that two passes never weigh it twice and a yes given meanwhile is not taken for it),
committed, then weighed and carried out as at the yes (``service.weigh_held_again``, in the context
of the one who asked as after any yes), in a task of the application's wakes. Whatever came of it
that decided something wakes the assistant in the conversation of the one who asked, as after a
button (``conversation.starts.spawn_wake``); a model that still does not answer leaves it held, for
the next pass.

A yes whose giver is no longer in the household (forgotten, gone) is let go: the request waits for
a yes again, as before it was given. A pass that fails for one request is logged, by its kind, and
goes on with the others.
"""

import logging
import uuid
from collections.abc import Callable
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.accounts.actors import actor_of
from domo_core.accounts.models import Person
from domo_core.accounts.sessions import is_active
from domo_core.actions.catalog import PolicyTables
from domo_core.actions.open_catalog import load_policy
from domo_core.confirmations import weighing
from domo_core.confirmations.models import Confirmation
from domo_core.confirmations.service import may_decide, requester_context, weigh_held_again
from domo_core.conversation.prepare import TurnDeps, made_tool_deps, made_tool_finder
from domo_core.conversation.starts import Wakes, WakeVia, notifier, spawn_wake
from domo_core.policy.rights import load_rights
from domo_core.tools.context import ToolContext
from domo_core.upkeep import UpkeepPass

logger = logging.getLogger(__name__)


async def lost_weighings(session: AsyncSession, now: datetime) -> list[uuid.UUID]:
    """The requests that wait with a yes held ``WEIGHING_HELD`` ago or more (its weighing lost),
    oldest first. Reads only."""
    found = await session.execute(
        select(Confirmation.id)
        .where(
            Confirmation.status == "pending",
            Confirmation.weighing_since.is_not(None),
            Confirmation.weighing_since <= now - weighing.WEIGHING_HELD,
        )
        .order_by(Confirmation.weighing_since, Confirmation.id)
    )
    return list(found.scalars())


async def claim(
    session: AsyncSession, confirmation_id: uuid.UUID, now: datetime, *, policy: PolicyTables
) -> tuple[weighing.Held, Person] | None:
    """Claim the lost weighing of the request ``confirmation_id``, its row locked: its yes is held
    again from ``now`` (the same giver, the same way, as sure and with the same means and change),
    with the one who gave it. ``None`` when its weighing is no longer lost (weighed, answered,
    claimed by another pass); a yes whose giver is no longer in the household, or may no longer
    answer it (``service.may_decide``, under the catalog ``policy`` and the rights of now), is let
    go then: the request waits for a yes again. Flushed, not committed."""
    found = await session.execute(
        select(Confirmation)
        .where(Confirmation.id == confirmation_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    c = found.scalar_one_or_none()
    if c is None or not weighing.lost(c, now):
        return None
    held = weighing.held_of(c)
    giver = None if held is None else await session.get(Person, held.decider_id)
    if (
        held is None
        or giver is None
        or not is_active(giver, now)
        or not may_decide(c, giver, now, rights=await load_rights(session), policy=policy)
    ):
        weighing.release(c)
        await session.flush()
        return None
    again = weighing.again(c, held, now)
    await session.flush()
    return again, giver


def _wake_via(via: str) -> WakeVia:
    """How the assistant is told the yes was given, when its weighing again decided it."""
    match via:
        case "button":
            return "button"
        case "proof":
            return "proof"
        case _:
            return "words"


async def weigh_again(deps: TurnDeps, confirmation_id: uuid.UUID, now: datetime) -> None:
    """Claim the lost weighing of ``confirmation_id`` and weigh it again (see the module
    docstring), then wake the assistant for what it decided."""
    async with deps.session_factory() as session:
        # The catalog with the kinds of the assistant's tools laid over it, as a tap reads it
        # (``web.deps.policy_now``): a request of one of his tools is judged as it was asked.
        policy = await load_policy(session, deps.policy)
        claimed = await claim(session, confirmation_id, now, policy=policy)
        await session.commit()
    if claimed is None:
        return
    held, giver = claimed
    base = ToolContext(
        session_factory=deps.session_factory,
        actor=actor_of(giver),
        person=giver,
        conversation_id=confirmation_id,  # replaced by the request's own conversation
        # No page reads the upkeep: what a request makes for the one who asked waits on their
        # card.
        origin="",
        gatekeeper=deps.gatekeeper,
        clock=deps.clock,
        registry=deps.registry,
        policy=policy,
        reply_message_id=None,
        no_reader=True,
        text_writing=deps.text_writing,
        notify=notifier(deps),
        record_listeners=deps.record_listeners,
        # One of the assistant's tools, or a program run by hand, is found and run as a tap does.
        made_tool_named=made_tool_finder(deps),
        launch_deps=made_tool_deps(deps),
        owner_judge=weighing.owner_judge(
            deps.session_factory, lambda: deps.model_factory, deps.clock
        ),
    )
    outcome, record = await weigh_held_again(
        held,
        session_factory=deps.session_factory,
        ctx_factory=requester_context(base),
        registry=deps.registry,
        policy=policy,
        now=now,
    )
    spawn_wake(
        deps,
        confirmation_id=confirmation_id,
        outcome=outcome,
        record=record,
        decider=giver,
        via=_wake_via(held.via),
    )


def weighed_again_pass(deps_factory: Callable[[], TurnDeps], wakes: Wakes) -> UpkeepPass:
    """The pass of the upkeep that weighs again the yeses whose weighing was lost (see the module
    docstring), with what the application gives now (``deps_factory``, read at each pass): each
    one in a task of ``wakes``; one that fails is logged, by its kind, and the others go on."""

    async def weighings(now: datetime) -> None:
        deps = deps_factory()
        async with deps.session_factory() as session:
            lost = await lost_weighings(session, now)
        for confirmation_id in lost:
            wakes.spawn(_logged(deps, confirmation_id, now))

    return weighings


async def _logged(deps: TurnDeps, confirmation_id: uuid.UUID, now: datetime) -> None:
    try:
        await weigh_again(deps, confirmation_id, now)
    except Exception as error:
        logger.error("A yes could not be weighed again (%s)", type(error).__name__)
