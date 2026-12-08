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
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Final, Literal, Protocol, runtime_checkable
from uuid import UUID

import anyio
from pydantic import JsonValue
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.actor import Actor
from domo_core.access.again import binding, his_side
from domo_core.access.chain import judge_chain
from domo_core.access.decide import (
    Approver,
    Ask,
    Go,
    Judge,
    JudgeCase,
    Outcome,
    Stop,
    Verdict,
    asked_first,
    audit_decision,
    decide_now,
)
from domo_core.access.judge import JUDGE_SECONDS, AccessJudge, Case, TurnContext
from domo_core.access.level0 import AskFirst, No, NoRule, Question
from domo_core.access.question import Asking, gather
from domo_core.actions.described import DescribedAction
from domo_core.household.settings import PolicySettings, load_policy_settings
from domo_core.llm.types import ChatModel, JsonObject
from domo_core.memory.models import Memory
from domo_core.naming import name_shown
from domo_core.texts.view import REFERENCE
from domo_core.tools.context import OwnIdea, ToolContext, judges_with

if TYPE_CHECKING:
    from domo_core.madetools.access_of import ProgramJudge
    from domo_core.tools.chain import ChainPlan
from domo_core.world.models import MicrophonePlace

logger = logging.getLogger(__name__)

# How long gathering the facts may take, the judge's call apart.
_FACTS_SECONDS: Final = 5.0
# How long deciding may take in all: the facts, finding the judge's model and his call, each
# bounded on its own (``access.judge``): past it nothing runs, though the judge's own bounds
# let his fallback decide first (B1e).
_DECIDING_SECONDS: Final = _FACTS_SECONDS + 2 * JUDGE_SECONDS
# What the judge leaves of it for his fallback to decide and be kept (review B1e): slow facts
# and a slow judge together still end in his fallback, never in nothing decided.
_FALLBACK_SECONDS: Final = 1.0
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


@runtime_checkable
class SaysItsThingsUnread(Protocol):
    """A tool that says when a call acts in the house without saying on what
    (``madetools.touched.unread``): never natural access."""

    async def unread(self, arguments: JsonObject, ctx: ToolContext) -> bool: ...


async def stored_things(
    ctx: ToolContext, tool_name: str, arguments: JsonObject
) -> tuple[tuple[UUID, ...], bool]:
    """The things a stored call (a waiting request's ``tool_name`` and ``arguments``) touches, and
    whether it names one the world does not know, read again now by its tool, one of the registry
    or of the assistant's own (``TouchesThings``); none for a tool that does not say."""
    tool: object = ctx.registry.get(tool_name)
    if tool is None and ctx.made_tool_named is not None:
        tool = await ctx.made_tool_named(tool_name)
    if isinstance(tool, TouchesThings):
        return await tool.touched(arguments, ctx)
    return (), False


async def _judge_model(ctx: ToolContext) -> ChatModel | None:
    """The judge's model on ``ctx``'s judge models (``judges_with``), found within
    ``JUDGE_SECONDS``; ``None`` without one, or when it cannot be found in time: he is then
    silent, and his fallback decides (B1e)."""
    picker = judges_with(ctx)
    if picker is None:
        return None
    try:
        with anyio.fail_after(JUDGE_SECONDS):
            return await picker.model_for("judge")
    except Exception as error:
        logger.error("The judge's model could not be found (%s)", type(error).__name__)
        return None


def _lesson(ctx: ToolContext) -> Callable[[str], Awaitable[None]] | None:
    """How the judge notes a lesson about its model (``ModelPicker.note_failure``): on the
    picker it asks (``judges_with``), ``None`` when there is none."""
    models = judges_with(ctx)
    if models is None:
        return None

    async def lesson(reason: str) -> None:
        await models.note_failure("judge", reason)

    return lesson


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
    things_unread: bool = False,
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
        things_unread=things_unread,
    )


async def held_for(
    ctx: ToolContext,
    tool: object,
    arguments: JsonObject,
    action: DescribedAction,
    person: Actor,
) -> No | AskFirst | NoRule | Undecided | None:
    """What binds ``person`` on the call (``access.again.binding``: the base, a lock on them or on
    one of its things, an "ask me first" of someone else, a lock with words), for an act of the
    assistant's in their turn; ``None``: nothing does."""
    with anyio.move_on_after(_FACTS_SECONDS):
        try:
            things: tuple[UUID, ...] = ()
            if isinstance(tool, TouchesThings):
                things, _ = await tool.touched(arguments, ctx)
            async with ctx.session_factory() as session:
                return await binding(
                    session, person, action, ctx.policy, ctx.clock(), things, his_act=True
                )
        except Exception as error:
            logger.error("What holds a person back could not be read (%s)", type(error).__name__)
            return "not_read"
    logger.error("Reading what holds a person back took too long")
    return "took_too_long"


async def his_side_of(ctx: ToolContext, action: DescribedAction) -> No | Undecided | None:
    """What holds the assistant back on a person's act that is his own too (``also_domo``,
    ``access.again.his_side``, B17); ``None``: nothing does, or it is not his."""
    if not action.also_domo or ctx.actor.subject != "person":
        return None
    with anyio.move_on_after(_FACTS_SECONDS):
        try:
            async with ctx.session_factory() as session:
                return await his_side(session, ctx.actor, action, ctx.policy, ctx.clock())
        except Exception as error:
            logger.error(
                "What holds the assistant back could not be read (%s)", type(error).__name__
            )
            return "not_read"
    logger.error("Reading what holds the assistant back took too long")
    return "took_too_long"


async def asked_for(ctx: ToolContext, answer: AskFirst) -> Ask | Undecided:
    """Whom an "ask me first" asks (``access.decide.asked_first``), read now; ``not_read`` or
    ``took_too_long`` when it could not be."""
    with anyio.move_on_after(_FACTS_SECONDS):
        try:
            async with ctx.session_factory() as session:
                return await asked_first(session, answer, ctx.clock())
        except Exception as error:
            logger.error("Whom to ask first could not be read (%s)", type(error).__name__)
            return "not_read"
    logger.error("Reading whom to ask first took too long")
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
    tool_name: str | None = None,
) -> Outcome | Undecided:
    """Whether the call runs now (see the module docstring); ``danger``: the real danger Domo
    said for it (``emergency``), which the judge reads when a lock forbids it; ``tool_name``:
    the name it was called by, for the audit."""
    # Here, not at the top: the describing reads the confirmations, which read this.
    from domo_core.confirmations.describe import describe_for_people

    things: tuple[UUID, ...] = ()
    unknown = unread = False
    deadline = anyio.current_time() + _DECIDING_SECONDS - _FALLBACK_SECONDS
    with anyio.move_on_after(_DECIDING_SECONDS):
        try:
            if isinstance(tool, TouchesThings):
                things, unknown = await tool.touched(arguments, ctx)
            if isinstance(tool, SaysItsThingsUnread):
                unread = await tool.unread(arguments, ctx)
            models = judges_with(ctx)
            async with ctx.session_factory() as session:
                now = ctx.clock()
                settings = await load_policy_settings(session)
                local = now.astimezone(settings.time_zone) if settings.time_zone else now
                asking = await asking_of(
                    session, ctx, actor, things, in_their_turn=in_their_turn,
                    unknown_things=unknown, things_unread=unread,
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
                judge = AccessJudge(
                    session, None, context, local, lesson=_lesson(ctx), deadline=deadline
                )
                # The judge's model is found only if the code leaves the call to him.
                judge.pick = None if models is None else lambda: models.model_for("judge")
                outcome = await decide_now(
                    session, asking, action, ctx.policy, judge, now,
                    local_now=local, emergency=danger is not None,
                    tool=tool_name or _tool_name(tool, action),
                )  # fmt: skip
                await session.commit()
                if isinstance(outcome, Go) and outcome.by == "judge" and judge.kept:
                    outcome = replace(outcome, verdict_id=judge.kept[-1])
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
    call: tuple[str, JsonObject] | None = None,
    idea: str | None = None,
) -> Verdict | Undecided:
    """The judge's verdict on ``action`` asked by ``actor``, read once with the turn's words
    (``says``: what it does, in plain words; ``extra``: what the case adds; ``call``: the stored
    call's tool and arguments, whose things the judge reads, ``stored_things``; ``idea``: why it is
    the assistant's own idea, when it is), kept and committed
    (``access.judge``). When the model does not answer in time, its own fallback decides
    (``access.judge.fallback``); ``not_read`` or ``took_too_long`` when the facts themselves could
    not be read."""
    with anyio.move_on_after(_DECIDING_SECONDS):
        try:
            things, unknown = ((), False) if call is None else await stored_things(ctx, *call)
            model = await _judge_model(ctx)
            async with ctx.session_factory() as session:
                now = ctx.clock()
                settings = await load_policy_settings(session)
                local = now.astimezone(settings.time_zone) if settings.time_zone else now
                asking = await asking_of(
                    session, ctx, actor, things, in_their_turn=True, unknown_things=unknown
                )
                question = await gather(session, asking, action, ctx.policy, now, local)
                context = TurnContext(
                    name=_named(ctx, actor, settings),
                    words=_words(ctx),
                    memories=await _memories(session, sorted(ctx.memories_found)),
                    idea=idea,
                    says=says,
                    extra={} if extra is None else extra,
                )
                verdict = await AccessJudge(session, model, context, local, lesson=_lesson(ctx))(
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
    with anyio.move_on_after(_DECIDING_SECONDS):
        try:
            async with ctx.session_factory() as session:
                now = ctx.clock()
                if found.asked is not None:
                    return await asked_first(session, found.asked, now)
                assert found.no_rule is not None
                model = await _judge_model(ctx)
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
                judge = AccessJudge(session, model, context, local, lesson=_lesson(ctx))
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


def _tool_name(tool: object, action: DescribedAction) -> str:
    """The name of the tool called, for the audit: a registry tool's ``name``, else the type of
    the action (``made.<name>`` for one of the assistant's)."""
    name = getattr(tool, "name", None)
    return name if isinstance(name, str) else action.action_type


async def audit_refused(
    ctx: ToolContext, actor: Actor, action: DescribedAction, held: No, tool_name: str
) -> None:
    """The audit entry of a refusal the code made before access was asked (the base or a lock
    on the person, for an act of the assistant's in their turn; a lock on him): ``stop``, by
    what, and the rule (B9). Committed; a failure is logged, never raised: the refusal stands."""
    try:
        async with ctx.session_factory() as session:
            stop = Stop(held.reason, held.said, held.rule_id)
            await audit_decision(session, actor, action, stop, tool=tool_name)
            await session.commit()
    except Exception as error:
        logger.error("A refusal could not be audited (%s)", type(error).__name__)


def chain_approver(ask: Ask) -> Approver:
    """Whose yes a chain waits for when access asks one: the person themselves, any adult (for a
    child), or the owner. A chain is never moved to a person named (ruling R34 of 0.12: it waits in
    the conversation it was asked in): when access names one (whose thing it is, who set "ask me
    first"), the owner answers in their place."""
    if ask.concerned_id is not None and ask.approver != "owner":
        return "owner"
    return ask.approver


def yes_judge(ctx: ToolContext, actor: Actor, says: str) -> Judge:
    """The judge of a yes read again (``access.again.at_the_yes``), for a request of ``actor``
    that does ``says`` in plain words: one call with the words of the moment of the yes, on the
    judge's models of ``ctx`` (``judges_with``), its verdict kept (``access.judge``) and
    committed."""

    async def judge(
        question: Question, why: NoRule, action: DescribedAction, case: JudgeCase
    ) -> Verdict:
        model = await _judge_model(ctx)
        async with ctx.session_factory() as session:
            now = ctx.clock()
            settings = await load_policy_settings(session)
            local = now.astimezone(settings.time_zone) if settings.time_zone else now
            context = TurnContext(
                name=_named(ctx, actor, settings),
                words=_words(ctx),
                memories=await _memories(session, sorted(ctx.memories_found)),
                says=says,
            )
            verdict = await AccessJudge(session, model, context, local, lesson=_lesson(ctx))(
                question, why, action, case
            )
            await session.commit()
            return verdict

    return judge


def program_judge(ctx: ToolContext, actor: Actor, *, idea: str | None = None) -> "ProgramJudge":
    """The judge of the turn of ``ctx`` for a program's gesture the code has no rule for
    (``madetools.access_of``): it reads the gesture with the turn's words, keeps its verdict
    (``access.judge``) and commits it. ``idea``: why it is the assistant's own idea, when it
    is (his fallback then reads it as his)."""

    async def judge(question: Question, why: NoRule, action: DescribedAction) -> Verdict:
        model = await _judge_model(ctx)
        async with ctx.session_factory() as session:
            now = ctx.clock()
            settings = await load_policy_settings(session)
            local = now.astimezone(settings.time_zone) if settings.time_zone else now
            context = TurnContext(
                name=_named(ctx, actor, settings),
                words=_words(ctx),
                memories=await _memories(session, sorted(ctx.memories_found)),
                says=action.target or "",
                idea=idea,
            )
            verdict = await AccessJudge(session, model, context, local, lesson=_lesson(ctx))(
                question, why, action, "act"
            )
            await session.commit()
            return verdict

    return judge
