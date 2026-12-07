"""One call of the model through access (design of step 3, part 3.1): who asks, how and where,
the things it touches, then ``access.decide_now`` with the judge of the turn.

``conversation.execution`` asks it for every call that is not a chain: it answers ``Go``, ``Ask``
or ``Stop`` (``access.decide``), or why nothing could be decided (``not_read``,
``took_too_long``: nothing runs, it may be tried again). The judge's verdict is audited and kept
inside (``access.judge``); the caller records the rest.
"""

import logging
from collections.abc import Sequence
from typing import Final, Literal, Protocol, runtime_checkable
from uuid import UUID

import anyio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.actor import Actor
from domo_core.access.again import held_back
from domo_core.access.decide import Outcome, decide_now
from domo_core.access.judge import JUDGE_SECONDS, AccessJudge, TurnContext
from domo_core.access.level0 import No
from domo_core.access.question import Asking
from domo_core.actions.described import DescribedAction
from domo_core.household.settings import load_policy_settings
from domo_core.llm.types import JsonObject
from domo_core.memory.models import Memory
from domo_core.tools.context import OwnIdea, ToolContext
from domo_core.world.models import MicrophonePlace

logger = logging.getLogger(__name__)

# How long gathering the facts may take, the judge's call apart.
_FACTS_SECONDS: Final = 5.0
# The memories already recalled in the turn the judge reads, at most.
_MEMORIES: Final = 8

Undecided = Literal["not_read", "took_too_long"]
# How the judge is told of a voice nobody knows.
_SOMEONE: Final = "a voice the house does not know"


@runtime_checkable
class TouchesThings(Protocol):
    """A tool whose call acts on things of the world says which (``madetools.offered``)."""

    async def touched(
        self, arguments: JsonObject, ctx: ToolContext
    ) -> tuple[tuple[UUID, ...], bool]:
        """The ids of the things the call touches, and whether it names one the world does not
        know."""
        ...


async def _heard_at(session: AsyncSession, ctx: ToolContext) -> UUID | None:
    speaker = ctx.speaker
    if speaker is None or speaker.channel != "voice" or speaker.microphone is None:
        return None
    return await session.scalar(
        select(MicrophonePlace.place_id).where(MicrophonePlace.microphone == speaker.microphone)
    )


async def _memories(session: AsyncSession, ids: Sequence[UUID]) -> tuple[str, ...]:
    if not ids:
        return ()
    rows = await session.scalars(select(Memory.content).where(Memory.id.in_(ids)).limit(_MEMORIES))
    return tuple(rows)


def _words(ctx: ToolContext) -> tuple[str, ...]:
    said = () if ctx.said is None else (ctx.said,)
    return (*said, *ctx.said_later)


async def asking_of(
    session: AsyncSession,
    ctx: ToolContext,
    actor: Actor,
    things: tuple[UUID, ...],
    *,
    in_their_turn: bool,
    unknown_things: bool = False,
) -> Asking:
    """How the call was asked: the channel and the microphone's room of the sentence, words from
    outside before it in the turn, the things it touches."""
    speaker = ctx.speaker
    channel: Literal["voice", "written", "none"] = (
        "none" if actor.subject == "domo" and ctx.on_his_own
        else "voice" if speaker is not None and speaker.channel == "voice"
        else "written"
    )  # fmt: skip
    return Asking(
        actor=actor,
        channel=channel,
        heard_at=await _heard_at(session, ctx) if channel == "voice" else None,
        outside_before=ctx.outside_text,
        in_their_turn=in_their_turn,
        things=things,
        unknown_things=unknown_things,
    )


async def held_for(
    ctx: ToolContext,
    tool: object,
    arguments: JsonObject,
    action: DescribedAction,
    person: Actor,
) -> No | Undecided | None:
    """What holds ``person`` back from the call (``access.again``: the base, a lock on them or on
    one of its things), for an act of the assistant's in their turn; ``None``: nothing does."""
    with anyio.move_on_after(_FACTS_SECONDS):
        try:
            things: tuple[UUID, ...] = ()
            if isinstance(tool, TouchesThings):
                things, _ = await tool.touched(arguments, ctx)
            async with ctx.session_factory() as session:
                return await held_back(session, person, action, ctx.policy, ctx.clock(), things)
        except Exception as error:
            logger.error("What holds a person back could not be read (%s)", type(error).__name__)
            return "not_read"
    logger.error("Reading what holds a person back took too long")
    return "took_too_long"


async def decided(
    ctx: ToolContext,
    tool: object,
    arguments: JsonObject,
    action: DescribedAction,
    actor: Actor,
    *,
    idea: OwnIdea | None,
    in_their_turn: bool = True,
    danger: str | None = None,
) -> Outcome | Undecided:
    """Whether the call runs now (see the module docstring); ``danger``: the real danger Domo
    said for it (``emergency``), which the judge reads when a lock forbids it."""
    things: tuple[UUID, ...] = ()
    unknown = False
    with anyio.move_on_after(_FACTS_SECONDS + JUDGE_SECONDS):
        try:
            if isinstance(tool, TouchesThings):
                things, unknown = await tool.touched(arguments, ctx)
            model = None if ctx.models is None else await ctx.models.model_for("judge")
            async with ctx.session_factory() as session:
                now = ctx.clock()
                settings = await load_policy_settings(session)
                local = now.astimezone(settings.time_zone) if settings.time_zone else now
                asking = await asking_of(
                    session, ctx, actor, things, in_their_turn=in_their_turn,
                    unknown_things=unknown,
                )  # fmt: skip
                context = TurnContext(
                    # A voice nobody knows is nobody of the house: never the page's person.
                    name=_SOMEONE if actor.standing == "unknown" else ctx.person.display_name,
                    words=_words(ctx),
                    memories=await _memories(session, sorted(ctx.memories_found)),
                    idea=None if idea is None else (idea.reason or "his own idea"),
                    says=action.target or "",
                    extra={} if danger is None else {"danger": danger},
                )
                judge = AccessJudge(session, model, context, local)
                outcome = await decide_now(
                    session, asking, action, ctx.policy, judge, now,
                    local_now=local, emergency=danger is not None,
                )  # fmt: skip
                await session.commit()
                return outcome
        except Exception as error:
            logger.error("Access could not be decided (%s)", type(error).__name__)
            return "not_read"
    logger.error("Deciding access took too long")
    return "took_too_long"
