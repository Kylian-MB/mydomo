"""One call of the model through access (design of step 3, part 3.1): who asks, how and where,
the things it touches, then ``access.decide_now`` with the judge of the turn.

``conversation.execution`` asks it for every call that is not a chain: it answers ``Go``, ``Ask``
or ``Stop`` (``access.decide``), or why nothing could be decided (``not_read``,
``took_too_long``: nothing runs, it may be tried again). The judge's verdict is audited and kept
inside (``access.judge``); the caller records the rest. ``judged_once`` asks the judge alone, for
what is no call of the model: who said a yes or a no in words, a proof given against the voice,
someone else's yes.
"""

import logging
from collections.abc import Sequence
from typing import TYPE_CHECKING, Final, Literal, Protocol, runtime_checkable
from uuid import UUID

import anyio
from pydantic import JsonValue
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.actor import Actor
from domo_core.access.again import held_back
from domo_core.access.chain import judge_chain
from domo_core.access.decide import Approver, Ask, Go, Outcome, Verdict, asked_first, decide_now
from domo_core.access.judge import JUDGE_SECONDS, AccessJudge, Case, TurnContext
from domo_core.access.level0 import No, NoRule, Question
from domo_core.access.question import Asking, gather
from domo_core.actions.described import DescribedAction
from domo_core.household.settings import PolicySettings, load_policy_settings
from domo_core.llm.types import JsonObject
from domo_core.memory.models import Memory
from domo_core.naming import name_shown
from domo_core.texts.view import REFERENCE
from domo_core.tools.context import OwnIdea, ToolContext

if TYPE_CHECKING:
    from domo_core.madetools.access_of import ProgramJudge
    from domo_core.tools.chain import ChainPlan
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


def _named(ctx: ToolContext, actor: Actor, settings: PolicySettings) -> str:
    """The name the judge reads for who acts: a voice nobody knows is nobody of the house, never
    the page's person; in a turn he acts in on his own, the assistant himself (by the house's name
    for him), never the person whose conversation he acts in."""
    if actor.standing == "unknown":
        return _SOMEONE
    if actor.subject == "domo" and ctx.on_his_own:
        return name_shown(None, settings.house_domo_name)
    return ctx.person.display_name


def _words(ctx: ToolContext) -> tuple[str, ...]:
    """The person's words the judge reads. In a turn a plan woke the assistant for, the exact
    words the plans due keep (checked when they were set; none for a plan he made alone): nobody
    wrote anything then, and what they asked is in those words."""
    if ctx.due_plans:
        return tuple(plan.their_words for plan in ctx.due_plans if plan.their_words)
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
                return await held_back(
                    session, person, action, ctx.policy, ctx.clock(), things, his_act=True
                )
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
    # Here, not at the top: the describing reads the confirmations, which read this.
    from domo_core.confirmations.describe import describe_for_people

    things: tuple[UUID, ...] = ()
    unknown = False
    with anyio.move_on_after(_FACTS_SECONDS + JUDGE_SECONDS):
        try:
            if isinstance(tool, TouchesThings):
                things, unknown = await tool.touched(arguments, ctx)
            models = ctx.models
            async with ctx.session_factory() as session:
                now = ctx.clock()
                settings = await load_policy_settings(session)
                local = now.astimezone(settings.time_zone) if settings.time_zone else now
                asking = await asking_of(
                    session, ctx, actor, things, in_their_turn=in_their_turn,
                    unknown_things=unknown,
                )  # fmt: skip
                context = TurnContext(
                    name=_named(ctx, actor, settings),
                    words=_words(ctx),
                    memories=await _memories(session, sorted(ctx.memories_found)),
                    idea=None if idea is None else (idea.reason or "his own idea"),
                    # What the call does in plain words, as a chain's steps are told: never a
                    # bare id the judge cannot read ("person:<id>").
                    says=describe_for_people(action, arguments, REFERENCE),
                    extra={} if danger is None else {"danger": danger},
                )
                judge = AccessJudge(session, None, context, local)
                # The judge's model is found only if the code leaves the call to him.
                judge.pick = None if models is None else lambda: models.model_for("judge")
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


async def judged_once(
    ctx: ToolContext,
    actor: Actor,
    action: DescribedAction,
    *,
    says: str,
    case: Case = "act",
    why: tuple[str, ...] = (),
    doubt: Literal["thing", "who"] = "thing",
    extra: dict[str, JsonValue] | None = None,
) -> Verdict | Undecided:
    """The judge's verdict on ``action`` asked by ``actor``, read once with the turn's words
    (``says``: what it does, in plain words; ``extra``: what the case adds), kept and committed
    (``access.judge``). When the model does not answer in time, its own fallback decides
    (``access.judge.fallback``); ``not_read`` or ``took_too_long`` when the facts themselves could
    not be read."""
    with anyio.move_on_after(_FACTS_SECONDS + JUDGE_SECONDS):
        try:
            model = None if ctx.models is None else await ctx.models.model_for("judge")
            async with ctx.session_factory() as session:
                now = ctx.clock()
                settings = await load_policy_settings(session)
                local = now.astimezone(settings.time_zone) if settings.time_zone else now
                asking = await asking_of(session, ctx, actor, (), in_their_turn=True)
                question = await gather(session, asking, action, ctx.policy, now, local)
                context = TurnContext(
                    name=_named(ctx, actor, settings),
                    words=_words(ctx),
                    memories=await _memories(session, sorted(ctx.memories_found)),
                    says=says,
                    extra={} if extra is None else extra,
                )
                verdict = await AccessJudge(session, model, context, local)(
                    question, NoRule(why=why, doubt=doubt), action, case
                )
                await session.commit()
                return verdict
        except Exception as error:
            logger.error("The judge could not be asked (%s)", type(error).__name__)
            return "not_read"
    logger.error("Asking the judge took too long")
    return "took_too_long"


async def chain_decided(
    ctx: ToolContext, plan: "ChainPlan", actor: Actor, *, idea: OwnIdea | None
) -> Outcome | Undecided:
    """Whether a chain whose steps level 0 read (``plan.access``, its refusals already out) runs
    now: every step goes, ``Go``; an "ask me first" on a step asks its setter; when one step at
    least has no rule, the judge reads the whole chain once (``access.chain.judge_chain``: one
    model call for the chain, design of step 3, part 3.8)."""
    # Here, not at the top: the chain's describing reads the confirmations, which read this.
    from domo_core.confirmations.describe import describe_chain

    found = plan.access
    if found.asked is None and found.no_rule is None:
        return Go("natural")
    with anyio.move_on_after(_FACTS_SECONDS + JUDGE_SECONDS):
        try:
            async with ctx.session_factory() as session:
                now = ctx.clock()
                if found.asked is not None:
                    return await asked_first(session, found.asked, now)
                assert found.no_rule is not None
                model = None if ctx.models is None else await ctx.models.model_for("judge")
                settings = await load_policy_settings(session)
                local = now.astimezone(settings.time_zone) if settings.time_zone else now
                asking = await asking_of(
                    session, ctx, actor, (), in_their_turn=actor.subject != "domo" or ctx.on_his_own
                )
                context = TurnContext(
                    name=_named(ctx, actor, settings),
                    words=_words(ctx),
                    memories=await _memories(session, sorted(ctx.memories_found)),
                    idea=None if idea is None else (idea.reason or "his own idea"),
                    says=describe_chain(plan.arguments, REFERENCE),
                )
                judge = AccessJudge(session, model, context, local)
                outcome = await judge_chain(
                    session, asking, plan.action, ctx.policy, judge, now, found.no_rule,
                    local_now=local, steps_effect=found.effect,
                )  # fmt: skip
                await session.commit()
                return outcome
        except Exception as error:
            logger.error("A chain's access could not be decided (%s)", type(error).__name__)
            return "not_read"
    logger.error("Deciding a chain's access took too long")
    return "took_too_long"


def chain_approver(ask: Ask) -> Approver:
    """Whose yes a chain waits for when access asks one: the person themselves, any adult (for a
    child), or the owner. A chain is never moved to a person named (ruling R34 of 0.12: it waits in
    the conversation it was asked in): when access names one (whose thing it is, who set "ask me
    first"), the owner answers in their place (ledger R33)."""
    if ask.concerned_id is not None and ask.approver != "owner":
        return "owner"
    return ask.approver


def program_judge(ctx: ToolContext, actor: Actor) -> "ProgramJudge":
    """The judge of the turn of ``ctx`` for a program's gesture the code has no rule for
    (``madetools.access_of``): it reads the gesture with the turn's words, keeps its verdict
    (``access.judge``) and commits it."""

    async def judge(question: Question, why: NoRule, action: DescribedAction) -> Verdict:
        model = None if ctx.models is None else await ctx.models.model_for("judge")
        async with ctx.session_factory() as session:
            now = ctx.clock()
            settings = await load_policy_settings(session)
            local = now.astimezone(settings.time_zone) if settings.time_zone else now
            context = TurnContext(
                name=_named(ctx, actor, settings),
                words=_words(ctx),
                memories=await _memories(session, sorted(ctx.memories_found)),
                says=action.target or "",
            )
            verdict = await AccessJudge(session, model, context, local)(
                question, why, action, "act"
            )
            await session.commit()
            return verdict

    return judge
