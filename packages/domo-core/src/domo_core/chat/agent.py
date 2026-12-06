"""One turn of the conversation: the model's answer, and the actions it takes, as events.

``run_turn`` asks the model to continue the conversation and turns what it streams into
``TextDelta`` events, then a ``TurnDone`` (with the token usage, when the provider reported it)
or, when the model fails, a ``TurnFailed`` that carries the text received so far. It knows
nothing of the database or of the web: the caller stores the text and shows it.

The model is asked of ``models`` (``llm.picker.TurnModels``) before each round: each round takes
the route of its moment, and what changed during the turn (a key removed, a step up) holds for the
rounds that follow. When there is none (``ModelCallError``, ``no_model``), the turn fails as when
the model fails.

Tools
-----

With ``tools``, the model may answer with calls. The turn then goes in rounds: each call of the
answer is handed to ``handle_tool_call`` (which puts it through the policy barrier and, if
allowed, runs it: see ``conversation.execution``), an ``ActionTaken`` event reports what came of
it (with its round, and whether it is the last call of that round), and the model is asked
again with its answer (``AssistantToolCalls``) and one ``ToolResult`` per call, in the order of
the calls, added to the conversation. After ``max_tool_rounds`` such rounds, the last answer is
asked with the tools still declared (the conversation now holds calls and results, which some
providers refuse without them) but ``tool_choice="none"``: the model must
answer in words. A call it makes anyway, or a call made when no tool was offered, is not handled.
The calls of an answer that failed are not handled either: it is not an answer.

Before the model is asked again after a round of calls, ``between_rounds`` (when given) says what
the person wrote meanwhile: it joins the conversation as one message of theirs, after
``KEPT_MARKER``.

One answer may make ``max_calls_per_answer`` calls (8 by default). The calls beyond that are
handed over with ``over_limit=True``: the handler records them as refused without running them,
and the model gets a result for each of them all the same (a provider wants one per call).

Calls that run together
-----------------------

The calls of an answer are handled one after the other, in the order the model wrote them. With
``together`` (the caller's: which calls may run at the same time, the launches of the assistant's
own tools in ``conversation.turn``), consecutive calls it says yes to, among those the answer may
make, are handled at once, ``together_at_once`` at a time; any other call is handled alone, in its
place, once every call before it ended. Whatever ran together, the ``ActionTaken`` events and the
results the model gets are in the order of the calls, given once the calls that ran together have
all ended: one that failed leaves the others done, each with its own result.

A round whose every call could not be acted on (``invalid``: a name that is no tool's, or
arguments that are not a JSON object or that the tool rejected as such: the reasons
``unknown_tool`` and ``invalid``) is a mistake the code sees: ``models.retry_up()`` is asked, and
the next round, which has the errors in its history, is the new try, one level up while the turn
may still go up (spec 4.6). Such calls never ran, so a new try never does an action twice. A call
refused for any other reason (a name that means nobody, too many calls) is no such mistake.

The text of every round is the reply; when a round speaks after an earlier one did, a blank line
separates them.

A model that does not know tools (decision D6) refuses a request that declares them
(``bad_request``), on the first call of the turn: that call is then made once more without the
tools, and with ``system_prompt_without_tools`` when the caller gave one (the prompt that tells
Domo it cannot act). The log says so. The turn goes on in words only. A ``bad_request`` after a
round of calls is not that (the model took the tools), and a request without the tools could
not carry the calls and results of the conversation anyway: it ends the turn like any failure.

Release
-------

The model's stream is released whatever happens: at the end of each round, when the turn fails,
when the caller stops reading (``aclose``) and when the task is cancelled. The release is
shielded from the cancellation, so that the connection to the provider is closed properly and not
abandoned half way (and the provider stops generating, and charging, for a reply nobody reads).
"""

import json
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Final, Literal, Protocol
from uuid import UUID

import anyio

from domo_core.llm.picker import TurnModels
from domo_core.llm.types import (
    AssistantToolCalls,
    ChatChunk,
    ChatMessage,
    ChatUsage,
    ErrorKind,
    HistoryItem,
    JsonObject,
    ModelCallError,
    Thinking,
    ToolCall,
    ToolChoice,
    ToolDefinition,
    ToolResult,
)

logger = logging.getLogger(__name__)

# How long the release of the model's stream may take once the turn is over or cancelled.
_RELEASE_SECONDS = 5.0
# What separates the text of a round from the text of the round before.
_ROUND_SEPARATOR = "\n\n"
# How many calls of one answer are run, by default (the others are recorded as refused).
MAX_CALLS_PER_ANSWER = 8
# How many calls of one answer run at the same time, among those that may run together
# (``run_turn``'s ``together``), when the caller does not say (``together_at_once``). A turn
# says: the places of the sandbox, the assistant's setting ``places``
# (``madetools.settings``), whose start this figure repeats. A wave is never wider than the
# places: a launch over them has not begun (the time a turn waits for it before handing it
# over does not run, and under a stop it never starts), instead of queueing in the sandbox
# with its handler already running.
TOGETHER_AT_ONCE: Final = 4
# How many times in a turn an answer that would end it may be handed back (``before_done``): the
# answer that replaced the first may be handed back once more, and the next one stands.
MOST_HANDED_BACK: Final = 2

# An answer that stopped at the token limit before it said anything is asked again with more
# room: this many times at most, each time with this many times the tokens (the account of the
# call keeps the model's own limit and the spending limits).
MAX_MORE_ROOM = 2
MORE_ROOM_FACTOR = 4
# When the caller gave the call a level of thinking (``run_turn``'s ``thinking``), such an answer
# was all thinking: it is asked again once only, at the same level, with this many times the
# answer's room and this many times the thinking's (the owner's trial of 2026-11-27 lost 22 s then
# 98 s to two such retries).
MAX_MORE_THINKING_ROOM = 1
MORE_ANSWER_FACTOR = 2
MORE_THINKING_FACTOR = 4
# Why a call could not be acted on when the model made a mistake of form: a name that is no
# tool's, or arguments that cannot be read (``conversation.execution.invalid_record``). A call
# with wrong arguments to a tool that was not declared to it (``not_open``, ``conversation.turn``)
# is no mistake of the model: it was never shown the tool's parameters.
_MISFIRES: Final = frozenset({"unknown_tool", "invalid"})

# The line of the code that comes first in the person's turn added between two rounds, before what
# they wrote while the turn ran (``between_rounds``): their own words, never an instruction of
# the system.
KEPT_MARKER: Final = (
    "[they wrote this while you were answering: stop, change or go on, as you judge. What is done "
    "stays done]"
)
# What separates that line and each of their texts.
_KEPT_SEPARATOR: Final = "\n\n"

ActionStatus = Literal["done", "waiting", "refused", "invalid", "failed"]


@dataclass(frozen=True)
class ActionRecord:
    """What came of one call of the model: the action as the chat stores and shows it.

    ``tool_name`` is the name the model called; ``action_type`` the type of action of the catalog
    (``None`` when the name is no tool's). ``status``: ``done``; ``waiting`` for a yes (the
    confirmation is ``confirmation_id``, once there is one); ``refused`` by the barrier;
    ``invalid`` (unknown tool, arguments that are not a JSON object or that the tool rejected);
    ``failed``. ``model_result`` is what the model is given back, as JSON; ``card`` what the
    people see (stored with the reply). ``card_once`` is shown once and never stored, nor in the
    repr (see ``tools.context.ToolOutcome``). ``action_id`` is the action as it was stored with
    the reply (``message_actions``), once it is: the head of its card is kept with it
    (``texts.cards``).
    """

    tool_name: str
    action_type: str | None
    status: ActionStatus
    confirmation_id: UUID | None
    model_result: JsonObject
    card: JsonObject
    card_once: JsonObject | None = field(default=None, repr=False)
    action_id: UUID | None = None


@dataclass(frozen=True)
class TextDelta:
    """A piece of the answer, in the order it arrives."""

    text: str


@dataclass(frozen=True)
class ActionTaken:
    """A call of the model was handled: ``record`` is what came of it.

    ``round`` is the round of calls the call belongs to (1 for the calls of the first answer,
    then one more for each answer that called again), and ``closes_round`` says that it is the
    last call of that round handled: the model is asked again next, or the turn ends. A caller
    that tells the rounds apart reads them; neither counts when events are compared."""

    record: ActionRecord
    round: int = field(default=1, compare=False)
    closes_round: bool = field(default=True, compare=False)


@dataclass(frozen=True)
class TurnDone:
    """The answer is complete. ``usage`` is what the provider counted, if it said (the sum of
    every round). ``without_tools``: the model did not know tools, and answered without them
    (decision D6), so it could call none. ``cut_short``: the last answer stopped at the token
    limit, more room did not help (or the model had begun to speak): what it was writing then, a
    call included, is lost, and the caller says so."""

    usage: ChatUsage | None
    without_tools: bool = False
    cut_short: bool = False


@dataclass(frozen=True)
class TurnFailed:
    """The model failed. ``kind`` says why, ``partial_text`` is the answer received before."""

    kind: ErrorKind
    partial_text: str


@dataclass(frozen=True)
class AskedAgain:
    """The answer that would have ended the turn was shown back to the model with a message of
    the caller (``run_turn``'s ``before_done``), and the model is asked again. That answer
    stands until something of the next one is given (a ``TextDelta`` or an ``ActionTaken``): what
    is given from then on replaces it. When nothing is, the turn ends ``TurnDone`` on it."""


TurnEvent = TextDelta | ActionTaken | AskedAgain | TurnDone | TurnFailed


class ToolCallHandler(Protocol):
    """Handles one call of the model and says what came of it.

    ``over_limit`` is set for a call beyond the number of calls an answer may make: it must not
    run, only be recorded as refused (``invalid``, ``too_many``)."""

    def __call__(self, call: ToolCall, *, over_limit: bool = False) -> Awaitable[ActionRecord]: ...


def _misfired(record: ActionRecord) -> bool:
    """Whether a call could not be acted on because of a mistake of the model's form."""
    return record.status == "invalid" and record.model_result.get("reason") in _MISFIRES


async def _handled_together(
    handle_tool_call: ToolCallHandler, calls: Sequence[ToolCall], at_once: int
) -> list[ActionRecord]:
    """Handle ``calls`` at the same time, ``at_once`` at a time, and give their records
    in the order of the calls, once all ended. A handler reports every outcome as a record; should
    one raise all the same (a bug), the others go to their end and keep their own results, and
    that call alone is given the ordinary record of a failure (``_failed_in_a_run``): what the
    others did is never lost with it. Only the kind of the error is logged.

    Under a stop (the caller is cancelled) the calls in flight go to their end when their handler
    holds them (``conversation.turn.Turn._handle``), those that wait for a place never start,
    and nothing is given: the caller notes each call as it ends."""
    records: list[ActionRecord | None] = [None] * len(calls)
    places = anyio.CapacityLimiter(at_once)

    async def handle(position: int, call: ToolCall) -> None:
        async with places:
            try:
                records[position] = await handle_tool_call(call)
            except Exception as error:
                logger.error(
                    "A call handled with others failed unexpectedly (%s)", type(error).__name__
                )
                records[position] = _failed_in_a_run(call)

    async with anyio.create_task_group() as group:
        for position, call in enumerate(calls):
            group.start_soon(handle, position, call)
    return [record for record in records if record is not None]


def _failed_in_a_run(call: ToolCall) -> ActionRecord:
    """The record of a call whose handler raised while it ran with others: a failure, as the
    model and the people are told any failure (the card every failed action has)."""
    card: JsonObject = {"key": "action.card.failed", "params": {}}
    return ActionRecord(call.name, None, "failed", None, {"status": "failed"}, card)


def _added(total: ChatUsage | None, usage: ChatUsage) -> ChatUsage:
    if total is None:
        return usage
    return ChatUsage(
        total.input_tokens + usage.input_tokens, total.output_tokens + usage.output_tokens
    )


async def run_turn(
    *,
    models: TurnModels,
    system_prompt: str,
    history: Sequence[HistoryItem],
    max_output_tokens: int,
    tools: Sequence[ToolDefinition] = (),
    handle_tool_call: ToolCallHandler | None = None,
    max_tool_rounds: int = 4,
    system_prompt_without_tools: str | None = None,
    max_calls_per_answer: int = MAX_CALLS_PER_ANSWER,
    between_rounds: Callable[[], Awaitable[Sequence[str]]] | None = None,
    thinking: Callable[[], Thinking | None] | None = None,
    on_all_thinking: Callable[[], None] | None = None,
    tools_now: Callable[[], Sequence[ToolDefinition]] | None = None,
    together: Callable[[ToolCall], bool] | None = None,
    together_at_once: int = TOGETHER_AT_ONCE,
    before_done: Callable[[str, bool], Awaitable[str | None]] | None = None,
) -> AsyncGenerator[TurnEvent]:
    """Ask the model of ``models`` to continue ``history`` and stream what it says and does as
    events (the model is asked for again before each round).

    The last event is always a ``TurnDone`` or a ``TurnFailed``. Failures of the model
    (``ModelCallError``) become a ``TurnFailed``; anything else is a bug and propagates, and so
    does what ``handle_tool_call`` raises for a call handled alone (it is expected to report every
    outcome as a record); for a call handled with others, that call alone is told failed
    (``_handled_together``). ``tools`` need a ``handle_tool_call`` (``ValueError`` otherwise). A
    caller that may stop early wraps the generator in ``contextlib.aclosing``.

    ``between_rounds`` is asked, after each round of calls and before the model is asked again,
    for what the person wrote meanwhile: their texts, oldest first, are added to the conversation
    as one message of theirs, after ``KEPT_MARKER`` (nothing when there are none).

    ``thinking`` is asked, once the model of a call is known, how much that call thinks and in
    how much room (``llm.picker.ModelPicker.thinking_now``): the call is given it, and is told
    nothing about thinking when there is no ``thinking`` or it gives ``None`` (the model's own
    default then). An answer cut at the limit with nothing said and no call is asked again: when
    its call was given a level and really thought (the provider counted thinking tokens for it),
    once, at the same level, with ``MORE_ANSWER_FACTOR`` times the answer's room and
    ``MORE_THINKING_FACTOR`` times the thinking's, after ``on_all_thinking()`` (a lesson about the
    model); when it was given no level, or counted no thinking (a long answer or a call was
    being written: no lesson), ``MAX_MORE_ROOM`` times with ``MORE_ROOM_FACTOR`` times the room,
    the thinking's room as it was. The room it got stays for the rest of the turn.

    ``tools_now`` is asked before each call of the model for the tools that call declares (a
    family of tools opened during the turn is declared from the next call on); without it, and
    once the turn fell back to no tools at all, ``tools`` are declared in every call. What is
    declared is never what may be called: ``handle_tool_call`` decides that.

    ``together`` says of a call whether it may run at the same time as its neighbours: a run of
    consecutive calls it says yes to (among the first ``max_calls_per_answer``) is handled at
    once, ``together_at_once`` at a time (one at least: ``ValueError`` otherwise; a call over
    that number begins only when one of those before it ended), and its events and results are
    given in the order of the calls once the run is over; every other call is handled alone, in
    its place. Without it, every call is handled alone.

    ``before_done`` is asked, as long as it handed the turn back fewer than
    ``MOST_HANDED_BACK`` times, with the text of the answer that is about to end the turn and
    whether a call of the answer that follows could be handled (tools, and a round left): an
    answer with words that made no call, or made calls that are not handled (no round left), and
    was not cut short (with or without calls); also when the turn fell back to no tools. When it
    gives a message, the conversation of the turn gains that answer (its words alone) and the
    message as the person's side, ``AskedAgain`` is yielded and the model is asked again, with
    the same tools and the rounds it has left: it may act, and each call is handled like any
    other; the answer that would end the turn after it is asked about in its turn. **The answer
    handed back stands until something of the next is given**: when the next
    call cannot be had or fails before it gave anything (a limit reached between the two calls
    included), stops at the token limit with nothing said, or says nothing (spaces are
    nothing: those a new answer begins with are not given) and makes no call that is handled,
    the turn ends ``TurnDone``, not cut and not failed, and nothing of that
    call was yielded. Once a piece of text or an action of it was yielded, the turn goes on as
    any turn does. ``before_done`` decides nothing here: what it raises is a bug and propagates.
    """
    if together_at_once < 1:
        raise ValueError("together_at_once is one at least")
    if tools and handle_tool_call is None:
        raise ValueError("Tools need a handle_tool_call")
    if max_tool_rounds < 0:
        raise ValueError("max_tool_rounds cannot be negative")
    if max_calls_per_answer < 1:
        raise ValueError("max_calls_per_answer must be at least 1")
    messages: list[HistoryItem] = list(history)
    offered = tuple(tools)
    retried_without_tools = False
    rounds = 0
    more_room = 0
    more_thinking_room = 0
    # How many times the thinking's room of a call is multiplied (an answer that was all
    # thinking).
    thinking_factor = 1
    received: list[str] = []
    usage: ChatUsage | None = None
    # How many times ``before_done`` handed the turn back, and whether the model was asked again
    # after it and nothing of that new answer was given yet: the answer before it stands.
    handed_back = 0
    first_stands = False
    while True:
        if tools_now is not None and not retried_without_tools:
            offered = tuple(tools_now())
        may_call = bool(offered) and rounds < max_tool_rounds
        tool_choice: ToolChoice = "none" if offered and not may_call else "auto"
        prompt = system_prompt
        if retried_without_tools and system_prompt_without_tools is not None:
            prompt = system_prompt_without_tools
        try:
            model = await models.conversation()
        except ModelCallError as error:
            if first_stands:
                logger.info(
                    "No model for the answer asked again (%s): the first stands", error.kind
                )
                yield TurnDone(usage, without_tools=retried_without_tools)
                return
            yield TurnFailed(error.kind, "".join(received))
            return
        level = None if thinking is None else thinking()
        if level is not None and thinking_factor != 1:
            level = Thinking(level.effort, level.room * thinking_factor)
        # A level is passed on only when the call has one: a model that knows no such argument
        # is called as before.
        stream = (
            model.stream(
                system=prompt,
                messages=list(messages),
                max_output_tokens=max_output_tokens,
                tools=offered,
                tool_choice=tool_choice,
            )
            if level is None
            else model.stream(
                system=prompt,
                messages=list(messages),
                max_output_tokens=max_output_tokens,
                tools=offered,
                tool_choice=tool_choice,
                thinking=level,
            )
        )
        # What the provider counted for this call alone (the turn's sum keeps no thinking).
        thought = 0
        spoke_before = bool(received)
        text: list[str] = []
        calls: list[ToolCall] = []
        failure: ErrorKind | None = None
        cut_short = False
        try:
            async for item in stream:
                if isinstance(item, ChatChunk):
                    if first_stands and not item.text.strip():
                        # Asked again, the spaces a new answer begins with are not given: an
                        # answer of spaces alone replaces nothing.
                        continue
                    if item.text:
                        if spoke_before and not text:
                            received.append(_ROUND_SEPARATOR)
                            yield TextDelta(_ROUND_SEPARATOR)
                        text.append(item.text)
                        received.append(item.text)
                        first_stands = False
                        yield TextDelta(item.text)
                elif isinstance(item, ToolCall):
                    calls.append(item)
                else:
                    cut_short = cut_short or item.cut_short
                    thought += item.thinking_tokens
                    usage = _added(usage, item)
        except ModelCallError as error:
            failure = error.kind
        finally:
            # Before the next event is handed over, so that a caller who sees it knows the
            # upstream connection is gone.
            with anyio.move_on_after(_RELEASE_SECONDS, shield=True):
                await stream.aclose()
        if first_stands and (failure is not None or (cut_short and not calls)):
            # Asked again, the model gave nothing before it failed or stopped at the token
            # limit: the answer before it is the turn's, complete.
            logger.info(
                "The answer asked again %s before it said anything: the first stands",
                "stopped at the token limit" if failure is None else f"failed ({failure})",
            )
            yield TurnDone(usage, without_tools=retried_without_tools)
            return
        if failure is not None:
            if failure == "bad_request" and offered and rounds == 0 and not text and not calls:
                # D6: a model that does not know tools. Once, the same call without them.
                logger.warning(
                    "The model refused the first request of the turn, which offered tools (it "
                    "may not know them): it is asked again without them, and the assistant cannot "
                    "act "
                    "in this reply"
                )
                offered = ()
                retried_without_tools = True
                continue
            yield TurnFailed(failure, "".join(received))
            return
        if cut_short and not calls:
            # The answer stopped at the token limit: a call it was writing is lost. Nothing said
            # yet: the same round again, with more room. Otherwise the turn ends, and says so.
            if (
                not text
                and level is not None
                and thought > 0
                and more_thinking_room < MAX_MORE_THINKING_ROOM
            ):
                # The call had a level and thought (the provider counted it): the answer was
                # all thinking. Once more, at the same level, with more of both rooms.
                more_thinking_room += 1
                max_output_tokens *= MORE_ANSWER_FACTOR
                thinking_factor *= MORE_THINKING_FACTOR
                if on_all_thinking is not None:
                    on_all_thinking()
                logger.warning(
                    "The answer stopped at the token limit before it said anything (level %s, "
                    "%d tokens of thinking counted): asked again once with more room (%d tokens "
                    "for the answer, %d for the thinking)",
                    level.effort,
                    thought,
                    max_output_tokens,
                    level.room * MORE_THINKING_FACTOR,
                )
                continue
            if not text and (level is None or thought == 0) and more_room < MAX_MORE_ROOM:
                # No level, or no thinking counted: an answer or a call was being written.
                more_room += 1
                max_output_tokens *= MORE_ROOM_FACTOR
                logger.info(
                    "The answer stopped at the token limit before it said anything: asked again "
                    "with more room (%d tokens)",
                    max_output_tokens,
                )
                continue
            logger.warning("The answer stopped at the token limit: the turn ends cut short")
            yield TurnDone(usage, without_tools=retried_without_tools, cut_short=True)
            return
        if calls and not may_call:
            logger.warning(
                "The model made %d tool call(s) it was not allowed to make: not handled",
                len(calls),
            )
        if not calls or not may_call or handle_tool_call is None:
            answer = "".join(text)
            if (
                before_done is not None
                and handed_back < MOST_HANDED_BACK
                and not cut_short
                and answer.strip()
            ):
                message = await before_done(answer, may_call and handle_tool_call is not None)
                if message is not None:
                    handed_back += 1
                    # His words alone (calls that were not handled are not sent back), then
                    # the message; what the next answer gives replaces this one.
                    messages.append(ChatMessage("assistant", answer))
                    messages.append(ChatMessage("user", message))
                    received = []
                    first_stands = True
                    yield AskedAgain()
                    continue
            yield TurnDone(usage, without_tools=retried_without_tools)
            return
        results: list[ToolResult] = []
        records: list[ActionRecord] = []
        position = 0
        while position < len(calls):
            # The calls from here that run together: a run of one is a call handled alone.
            end = position + 1
            last = min(len(calls), max_calls_per_answer)
            if together is not None and position < last and together(calls[position]):
                while end < last and together(calls[end]):
                    end += 1
            if end - position > 1:
                # Nothing is given while they run: the events and the results come after, in the
                # order of the calls.
                handled = await _handled_together(
                    handle_tool_call, calls[position:end], together_at_once
                )
            elif position < max_calls_per_answer:
                handled = [await handle_tool_call(calls[position])]
            else:
                handled = [await handle_tool_call(calls[position], over_limit=True)]
            for call, record in zip(calls[position:end], handled, strict=True):
                records.append(record)
                first_stands = False
                yield ActionTaken(record, round=rounds + 1, closes_round=len(records) == len(calls))
                content = json.dumps(record.model_result, ensure_ascii=False)
                results.append(ToolResult(call.id, call.name, content))
            position = end
        messages.append(AssistantToolCalls("".join(text), tuple(calls)))
        messages.extend(results)
        rounds += 1
        if between_rounds is not None:
            written = await between_rounds()
            if written:
                messages.append(ChatMessage("user", _KEPT_SEPARATOR.join([KEPT_MARKER, *written])))
        if all(_misfired(record) for record in records):
            went_up = models.retry_up()
            logger.info(
                "No call of the round could be acted on: the next round is a new try%s",
                " one level up" if went_up else "",
            )
