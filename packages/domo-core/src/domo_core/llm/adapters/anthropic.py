"""The adapter for Anthropic's messages API.

The SDK is pointed at the gatekeeper's relay and given the core's token as its API key (the SDK
sends it in ``x-api-key``, or as ``Authorization: Bearer`` from its version 2 on; the relay
accepts both); the gatekeeper drops it and puts the real key, in ``x-api-key``, on the way out.

**How much the model thinks** (``types.Thinking``; ``think=False`` is read as no thinking and no
room). The provider has one ceiling, ``max_tokens``, for the thinking and the answer together: it
is sent the answer's room plus the thinking's. A call that says nothing about thinking sends
nothing about it, and the model does what it does by default.

*No thinking* (the level ``none``). The current models think before they answer unless told not
to, and the thinking counts in ``max_tokens``: asked for one word in four tokens, they sent a
thinking block cut short and no text (measured 2026-11-15). So such a call says
``thinking: {"type": "disabled"}``. Not every model takes that:

- a model whose thinking cannot be disabled refuses it (400) and names the type to send instead
  (``"between_tools"`` today: it does not think before it answers, and what it writes between two
  tool calls comes back as thinking blocks). The call is made once more with the type the
  provider named (``_named_instead``: never one that turns thinking on);
- a model that knows no such parameter, or names nothing to send, refuses it (400, about
  ``thinking``): the call is made once more without it.

Every request made after ``disabled`` was refused also asks the lowest level there is,
``output_config: {"effort": "low"}``: a model that cannot switch its thinking off thinks a lot
when nothing is said (the answers thrown away in the first real trial). A model that refuses the
effort is asked once more without it (keeping the type, when the refusal is about the effort
alone). So four requests at most.

*Some thinking* (``low``, ``medium``, ``high``): ``thinking: {"type": "adaptive"}`` and the level
in ``output_config``. A model that refuses that (400, about it) is asked once with a budget in
tokens instead (``{"type": "enabled", "budget_tokens": ...}``: the thinking's room, at least the
provider's minimum and under the ceiling) and no ``output_config``, then once with nothing. So
three requests at most.

A refusal after that, a refusal that is not about thinking or the effort, and any other error
are the call's error. A budget that cannot be accepted (the ceiling is not above the provider's
least budget) is not sent: that call says nothing, and nothing is learnt from it.

What worked is remembered for the model, apart for the calls that do not think and for those
that do, for the life of the process (``_what_models_want``: a type's name and whether the level
is sent, no secret; ``_support.Learning``): the place reached is kept as soon as a step is taken,
so that a call cancelled in the middle does not start over, and taken back when everything was
refused. Once a way went through, a call that is refused steps down for itself only. And nothing
is learnt about thinking from a call whose history holds tool calls: the thinking of the answer
that called is not handed back, so such a refusal can be about the conversation, not the model.

**The provider's cache.** What a request holds before a mark (``cache_control``) is read from
the cache when a later request starts with the same: the tools, then the system text, then the
conversation. The system text is marked; so is the last tool, and the last of the stable tools
when others follow it (``ToolDefinition.stable``); and, when the call declares tools, the last
block of the conversation, so that a round of a turn does not pay again in full for what the
rounds before it brought (a long result of a tool above all). Four marks, the most a request
takes.

Whatever was asked, thinking never comes out as text: only ``text_delta`` pieces are streamed,
and a thinking block (its ``thinking_delta`` and ``signature_delta``) is skipped, and not handed
back with the history. A model that thinks anyway is still bounded by the ceiling, and says so
(``cut_short``); how many of its output tokens were thinking is reported when the provider says
(``ChatUsage.thinking_tokens``).
"""

import re
from collections.abc import AsyncGenerator, Sequence
from dataclasses import dataclass
from typing import Final, Literal, cast

import httpx2
from anthropic import APIConnectionError, APIStatusError, AsyncAnthropic, omit
from anthropic.types import (
    CacheControlEphemeralParam,
    ContentBlockParam,
    MessageParam,
    OutputConfigParam,
    TextBlockParam,
    ThinkingConfigParam,
    ToolParam,
    ToolResultBlockParam,
)

from domo_core.llm.adapters._support import (
    Learning,
    PendingCall,
    arguments_as_object,
    asked_thinking,
    kind_for_status,
    log_failure,
    new_sdk_http_client,
    sdk_timeout,
)
from domo_core.llm.types import (
    AssistantToolCalls,
    ChatChunk,
    ChatMessage,
    ChatUsage,
    ErrorKind,
    HistoryItem,
    ModelCallError,
    Thinking,
    ToolCall,
    ToolChoice,
    ToolDefinition,
    ToolResult,
)

# The mark that tells the provider to cache what comes before it. A request takes four at most:
# here, two on the tools, one on the system text and one on the conversation.
_CACHE_MARK: Final[CacheControlEphemeralParam] = {"type": "ephemeral"}
# The stop reasons of an answer that ran out of room: what it was writing is cut.
_LIMIT_STOP_REASONS = ("max_tokens", "model_context_window_exceeded")

# What a model is sent first when it is asked not to think.
_DISABLED: Final = "disabled"
# The types that turn thinking on (or need more than their name): never sent for a call that
# asked not to think, even when the provider's text names them.
_THINKING_TYPES: Final = frozenset({"enabled", "adaptive"})
# A type of ``thinking`` as the provider's refusal writes it: ``{"type": "between_tools"}``.
_NAMED_TYPE: Final = re.compile(r'\{\s*"type"\s*:\s*"([a-z_]{1,40})"\s*\}')
# The least budget of thinking the provider takes, in tokens.
_LEAST_BUDGET: Final = 1024
# The lowest level there is, for a model whose thinking cannot be switched off.
_LOWEST_EFFORT: Final = "low"

# The two kinds of calls that say something about thinking: those that ask for none, and those
# that ask for some. What a model wants is learnt apart for each.
_Kind = Literal["off", "on"]


@dataclass(frozen=True)
class _Way:
    """What a request says about thinking: the type of ``thinking`` (``None``: no such
    parameter) and whether ``output_config`` carries a level."""

    type: str | None
    effort: bool


# What a call is sent first: no thinking, and nothing more; or adaptive thinking at its level.
_FIRST: Final[dict[_Kind, _Way]] = {
    "off": _Way(_DISABLED, effort=False),
    "on": _Way("adaptive", effort=True),
}
# What each model was found to want, by model id and kind of call. A model that is not here is
# sent ``_FIRST``. Kept for the life of the process, and learnt again after it. ``_settled``
# holds those for which a request went through (``_support.Learning``).
_what_models_want: dict[tuple[str, _Kind], _Way] = {}
_settled: set[tuple[str, _Kind]] = set()


def forget_what_models_want() -> None:
    """Forget what the models were found to want about thinking (for the tests)."""
    _what_models_want.clear()
    _settled.clear()


def _refusal_about_thinking(error: APIStatusError) -> str | None:
    """The provider's words when it refused the request (400) because of ``thinking`` or of the
    level asked (``effort``, ``output_config``), else ``None``. They are read here and nowhere
    else: never logged, never given to the caller."""
    if error.status_code != 400:
        return None
    body: object = error.body
    if not isinstance(body, dict):
        return None
    inner: object = cast(dict[str, object], body).get("error")
    if not isinstance(inner, dict):
        return None
    message: object = cast(dict[str, object], inner).get("message")
    if not isinstance(message, str):
        return None
    folded = message.casefold()
    if not any(word in folded for word in ("thinking", "effort", "output_config")):
        return None
    return message


def _about_the_effort_alone(message: str) -> bool:
    """Whether ``message`` (a refusal about thinking or the level) is about the level and says
    nothing of ``thinking``."""
    return "thinking" not in message.casefold()


def _named_instead(message: str, sent: Sequence[str | None]) -> str | None:
    """The type of ``thinking`` that ``message`` (a refusal) says to send instead: the first one
    it names that was not ``sent`` yet and does not turn thinking on, or ``None``."""
    names: list[str] = _NAMED_TYPE.findall(message)
    for name in names:
        if name not in sent and name not in _THINKING_TYPES:
            return name
    return None


def _next_way(
    way: _Way,
    kind: _Kind,
    told: str,
    *,
    sent: Sequence[_Way],
    followed_a_name: bool,
    effort_refused: bool,
) -> _Way | None:
    """What to send after ``way`` was refused with the words ``told``, or ``None`` when nothing
    is left to try (see the module docstring). ``sent`` are the ways refused so far, ``way``
    included; ``followed_a_name`` says that a type the provider named was sent already, and
    ``effort_refused`` that the level was refused already."""
    if kind == "on":
        if way.type == "adaptive":
            return _Way("enabled", effort=False)
        return None if way.type is None else _Way(None, effort=False)
    if way.effort and _about_the_effort_alone(told):
        # The level is what was refused: the type stays.
        return _Way(way.type, effort=False)
    if way.type is not None:
        # The type is what was refused: the one the provider names instead, once, else none;
        # and the lowest level with it, unless that was refused before.
        named = None if followed_a_name else _named_instead(told, [tried.type for tried in sent])
        return _Way(named, effort=not effort_refused)
    return _Way(None, effort=False) if way.effort else None


def _thinking_param(way: _Way, asked: Thinking, max_tokens: int) -> ThinkingConfigParam | None:
    """The ``thinking`` of a request made the ``way`` given, or ``None`` for no parameter."""
    if way.type is None:
        return None
    if way.type == "enabled":
        # A budget in tokens: the thinking's room, at least what the provider takes, and under
        # the ceiling (a ceiling with no place for it is never asked this way: ``stream``).
        budget = max(_LEAST_BUDGET, min(asked.room, max_tokens - 1))
        return {"type": "enabled", "budget_tokens": budget}
    return cast(ThinkingConfigParam, {"type": way.type})


def _output_config(way: _Way, asked: Thinking) -> OutputConfigParam | None:
    """The ``output_config`` of a request made the ``way`` given: the level asked, or the lowest
    one for a call that asked for no thinking; ``None`` for no parameter."""
    if not way.effort:
        return None
    return {"effort": _LOWEST_EFFORT if asked.effort == "none" else asked.effort}


class _EmptyStream(Exception):
    """The server answered 200 and sent no event at all: it is not the API (a web page, say)."""


def _classify(error: Exception) -> ErrorKind:
    if isinstance(error, APIStatusError):
        return kind_for_status(error.status_code)
    # The SDK does not wrap the errors of a body that breaks while it is read.
    if isinstance(error, APIConnectionError | httpx2.TransportError):
        return "unreachable"
    return "upstream"


def _request_messages(messages: Sequence[HistoryItem], *, mark: bool) -> list[MessageParam]:
    """The conversation as the API wants it. With ``mark``, the last block of the last message
    carries the cache mark: what comes before it (the whole conversation so far) is read from
    the provider's cache when the next round sends it again."""
    request: list[MessageParam] = []
    # The results of the calls of one answer, which the API wants together, in one user message.
    results: list[ToolResultBlockParam] | None = None
    # The blocks of the last message, when it is made of blocks (else it is a text).
    last_blocks: list[ContentBlockParam] | list[ToolResultBlockParam] | None = None
    for message in messages:
        if isinstance(message, ToolResult):
            block: ToolResultBlockParam = {
                "type": "tool_result",
                "tool_use_id": message.call_id,
                "content": message.content,
            }
            if results is None:
                results = [block]
                request.append({"role": "user", "content": results})
                last_blocks = results
            else:
                results.append(block)
            continue
        results = None
        if isinstance(message, AssistantToolCalls):
            content: list[ContentBlockParam] = []
            if message.text:
                content.append({"type": "text", "text": message.text})
            content.extend(
                {
                    "type": "tool_use",
                    "id": call.id,
                    "name": call.name,
                    "input": arguments_as_object(call.arguments),
                }
                for call in message.calls
            )
            request.append({"role": "assistant", "content": content})
            last_blocks = content
        elif message.role == "user":
            request.append({"role": "user", "content": message.content})
            last_blocks = None
        else:
            request.append({"role": "assistant", "content": message.content})
            last_blocks = None
    if not mark or not request:
        return request
    if last_blocks is not None:
        if last_blocks:
            # Every kind of block built above (text, tool_use, tool_result) takes the mark.
            cast(dict[str, object], last_blocks[-1])["cache_control"] = _CACHE_MARK
        return request
    last = messages[-1]
    # A text becomes one text block for the mark (an empty one cannot carry it).
    if isinstance(last, ChatMessage) and last.content:
        marked: TextBlockParam = {
            "type": "text",
            "text": last.content,
            "cache_control": _CACHE_MARK,
        }
        request[-1] = {"role": last.role, "content": [marked]}
    return request


def _request_system(system: str) -> list[TextBlockParam]:
    # The fixed text is marked for the provider's cache: what comes before the mark is reused.
    return [{"type": "text", "text": system, "cache_control": _CACHE_MARK}]


def _request_tools(tools: Sequence[ToolDefinition]) -> list[ToolParam]:
    request: list[ToolParam] = [
        {"name": tool.name, "description": tool.description, "input_schema": tool.parameters}
        for tool in tools
    ]
    # The mark on the last definition covers all of them.
    request[-1]["cache_control"] = _CACHE_MARK
    # The stable tools come first: a mark of their own on the last of them keeps them readable
    # from the cache when the tools declared after them change.
    stable = [at for at, tool in enumerate(tools) if tool.stable]
    if stable and stable[-1] < len(tools) - 1:
        request[stable[-1]]["cache_control"] = _CACHE_MARK
    return request


class AnthropicChat:
    """A ``ChatModel`` on the messages API."""

    def __init__(
        self,
        *,
        base_url: str,
        token: str,
        model: str,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url
        self._token = token
        self._model = model
        self._transport = transport

    def __repr__(self) -> str:
        return f"AnthropicChat(base_url={self._base_url!r}, model={self._model!r})"

    async def stream(
        self,
        *,
        system: str,
        messages: Sequence[HistoryItem],
        max_output_tokens: int,
        tools: Sequence[ToolDefinition] = (),
        tool_choice: ToolChoice = "auto",
        think: bool = True,
        thinking: Thinking | None = None,
    ) -> AsyncGenerator[ChatChunk | ToolCall | ChatUsage]:
        # A conversation with tools is sent again at the next round: it is marked for the
        # cache. A call with no tool (the judge, the short calls) or that may call none (the
        # last round of a turn) is never read again, and would pay for the writing of a cache
        # nobody reads.
        request = _request_messages(messages, mark=bool(tools) and tool_choice != "none")
        # What the call says about thinking: its level, else no thinking and no room for a call
        # asked not to think, else nothing.
        asked = asked_thinking(think, thinking)
        # One ceiling for the thinking and the answer.
        max_tokens = max_output_tokens + (0 if asked is None else asked.room)
        kind: _Kind = "off" if asked is None or asked.effort == "none" else "on"

        failure: ErrorKind | None = None
        input_tokens: int | None = None
        output_tokens: int | None = None
        cache_read = 0
        cache_write = 0
        thinking_tokens = 0
        # The tool_use blocks being received, by position in the answer, and the finished ones.
        receiving: dict[int, PendingCall] = {}
        finished: list[PendingCall] = []
        # Whether the answer stopped at the token limit.
        cut_by_the_limit = False
        try:
            # One SDK client (and one connection pool) per call, closed with the call.
            async with AsyncAnthropic(
                api_key=self._token,
                base_url=self._base_url,
                max_retries=0,
                timeout=sdk_timeout(),
                http_client=new_sdk_http_client(self._transport),
            ) as client:
                # How the request speaks of thinking: what the model is known to want, else
                # the first thing to try (nothing at all for a call that says nothing).
                learning = Learning(
                    _what_models_want,
                    _settled,
                    (self._model, kind),
                    _FIRST[kind],
                    model=self._model,
                    # A refusal that speaks of thinking can be about a history with tool calls.
                    learns=not (
                        kind == "on"
                        and any(isinstance(item, AssistantToolCalls) for item in messages)
                    ),
                )
                sent: list[_Way] = []
                followed_a_name = effort_refused = False
                while True:
                    if learning.way.type == "enabled" and max_tokens <= _LEAST_BUDGET:
                        # No budget fits under this ceiling: nothing is said, for this call.
                        learning.alone()
                        learning.way = _Way(None, effort=False)
                    way = learning.way
                    about = None if asked is None else _thinking_param(way, asked, max_tokens)
                    level = None if asked is None else _output_config(way, asked)
                    try:
                        events = await client.messages.create(
                            model=self._model,
                            max_tokens=max_tokens,
                            system=_request_system(system) if system else omit,
                            messages=request,
                            tools=_request_tools(tools) if tools else omit,
                            tool_choice=(
                                {"type": "none"} if tools and tool_choice == "none" else omit
                            ),
                            thinking=omit if about is None else about,
                            output_config=omit if level is None else level,
                            stream=True,
                        )
                        break
                    except APIStatusError as refused:
                        # A model that does not take what it was sent about thinking is asked
                        # again with the next thing to try (``_next_way``). Anything else is
                        # the call's error.
                        if asked is None or (told := _refusal_about_thinking(refused)) is None:
                            raise
                        sent.append(way)
                        after = _next_way(
                            way,
                            kind,
                            told,
                            sent=sent,
                            followed_a_name=followed_a_name,
                            effort_refused=effort_refused,
                        )
                        if after is None:
                            learning.nothing_left()
                            raise
                        if kind == "off" and after.type not in (None, way.type):
                            followed_a_name = True
                        effort_refused = effort_refused or (way.effort and not after.effort)
                        learning.step(after)
                if asked is not None:
                    learning.went_through()
                async with events:
                    seen_an_event = False
                    async for event in events:
                        seen_an_event = True
                        if event.type == "message_start":
                            input_tokens = event.message.usage.input_tokens
                            output_tokens = event.message.usage.output_tokens
                            cache_read = event.message.usage.cache_read_input_tokens or 0
                            cache_write = event.message.usage.cache_creation_input_tokens or 0
                        elif event.type == "message_delta":
                            # Cumulative counts: the last ones are the total.
                            output_tokens = event.usage.output_tokens
                            if event.usage.input_tokens is not None:
                                input_tokens = event.usage.input_tokens
                            if event.usage.cache_read_input_tokens is not None:
                                cache_read = event.usage.cache_read_input_tokens
                            if event.usage.cache_creation_input_tokens is not None:
                                cache_write = event.usage.cache_creation_input_tokens
                            if event.usage.output_tokens_details is not None:
                                thinking_tokens = event.usage.output_tokens_details.thinking_tokens
                            if event.delta.stop_reason in _LIMIT_STOP_REASONS:
                                cut_by_the_limit = True
                        elif event.type == "content_block_start":
                            if event.content_block.type == "tool_use":
                                receiving[event.index] = PendingCall(
                                    event.content_block.id, event.content_block.name
                                )
                        elif event.type == "content_block_delta":
                            if event.delta.type == "text_delta" and event.delta.text:
                                yield ChatChunk(event.delta.text)
                            elif event.delta.type == "input_json_delta":
                                # The arguments of a tool_use block, in pieces (the delta of any
                                # other kind of block is of no interest).
                                call = receiving.get(event.index)
                                if call is not None:
                                    call.arguments.append(event.delta.partial_json)
                        elif event.type == "content_block_stop":
                            if (done := receiving.pop(event.index, None)) is not None:
                                finished.append(done)
                    if not seen_an_event:
                        raise _EmptyStream
        except Exception as error:
            failure = _classify(error)
            log_failure(failure, error)
        if failure is not None:
            # Raised outside the handler: the SDK's exception holds the request, and so the token.
            raise ModelCallError(failure)
        # Streamed once the response is released, and only the blocks that were completed, of an
        # answer that did not run out of tokens (a block closed by the limit is cut, and one cut
        # before its arguments looks like a call with none).
        for pending in [] if cut_by_the_limit else finished:
            if (tool_call := pending.complete()) is not None:
                yield tool_call
        if input_tokens is not None or output_tokens is not None:
            # Anthropic's input count leaves the cache out: the whole input is the three together.
            yield ChatUsage(
                (input_tokens or 0) + cache_read + cache_write,
                output_tokens or 0,
                cache_read_tokens=cache_read,
                cache_write_tokens=cache_write,
                cut_short=cut_by_the_limit,
                thinking_tokens=thinking_tokens,
            )
        elif cut_by_the_limit:
            yield ChatUsage(0, 0, cut_short=True)
