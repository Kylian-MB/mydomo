"""The adapter for OpenAI and for the servers that speak its chat completions API.

The SDK is pointed at the gatekeeper's relay and given the core's token as its API key; the
gatekeeper replaces it with the real key (or with none, for a local server) on the way out.

**How much the model thinks** (``types.Thinking``; ``think=False`` is read as no thinking and no
room). These servers have one ceiling for the reasoning and the answer together: the token limit
sent is the answer's room plus the thinking's. The level goes in ``reasoning_effort``, whose
values differ from one model to the next, and which a server may not know at all. So:

- no thinking asks ``"none"``, then ``"minimal"``, then ``"low"``, then says nothing;
- a level (``low``, ``medium``, ``high``) goes by its name, then nothing is said.

A step is taken each time the server refuses the request with a 400, a 404 or a 422
(``_support.refuses_a_setting``: the words of a refusal differ too much to be read, and that is
what a home server answers to a setting it does not know); any other error is the call's at
once. What worked is remembered for the server and the model, apart for the calls that do not
think and for those that do, for the life of the process (``_support.Learning``): the place
reached is kept as soon as a step is taken, so that a call cancelled in the middle (a judgement
that has two seconds) does not start over; when the request that says nothing is refused too,
the refusal was about something else (a model that knows no tools, say), that error is the
call's, and nothing stays remembered. Once a level went through, a call that is refused steps
down for itself only. A call that says nothing about thinking sends nothing about it.

Reasoning is never streamed as text here. How many of the output tokens it took, and how many
input tokens were written to the provider's cache, are reported when the server says.
"""

from collections.abc import AsyncGenerator, Sequence
from dataclasses import replace
from typing import Final, Literal

import httpx2
from openai import APIConnectionError, APIStatusError, AsyncOpenAI, omit
from openai.types.chat import (
    ChatCompletionMessageFunctionToolCallParam,
    ChatCompletionMessageParam,
    ChatCompletionToolParam,
)

from domo_core.llm.adapters._support import (
    Learning,
    PendingCall,
    asked_thinking,
    kind_for_status,
    log_failure,
    new_sdk_http_client,
    object_arguments_text,
    refuses_a_setting,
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
)

# OpenAI's own models want ``max_completion_tokens`` (the reasoning ones refuse ``max_tokens``);
# the servers that imitate the API know ``max_tokens``.
TokenLimitParameter = Literal["max_tokens", "max_completion_tokens"]

# A value of ``reasoning_effort`` this adapter sends.
_Level = Literal["none", "minimal", "low", "medium", "high"]
# What a call that asks for no thinking is sent, one after the other, while the server refuses.
_NO_THINKING: Final[tuple[_Level, ...]] = ("none", "minimal", "low")
# The two kinds of calls that say something about thinking: those that ask for none, and those
# that ask for some.
_Kind = Literal["off", "on"]
# Where each model starts among the things to try (``_levels``), by the relay's address of its
# server, its id and the kind of call. Kept for the life of the process, and learnt again after
# it. ``_settled`` holds those for which a request went through (``_support.Learning``).
_what_models_want: dict[tuple[str, str, _Kind], int] = {}
_settled: set[tuple[str, str, _Kind]] = set()


def forget_what_models_want() -> None:
    """Forget what the models were found to want about thinking (for the tests)."""
    _what_models_want.clear()
    _settled.clear()


def _levels(asked: Thinking | None) -> tuple[_Level | None, ...]:
    """What to send as ``reasoning_effort`` for a call, in the order to try; ``None`` is no such
    setting, and is always last."""
    if asked is None:
        return (None,)
    if asked.effort == "none":
        return (*_NO_THINKING, None)
    return (asked.effort, None)


class _EmptyStream(Exception):
    """The server answered 200 and sent no event at all: it is not a model (a web page, say)."""


def _classify(error: Exception) -> ErrorKind:
    if isinstance(error, APIStatusError):
        return kind_for_status(error.status_code)
    # Also the SDK's timeout, and the connection that breaks while the answer is being read.
    if isinstance(error, APIConnectionError | httpx2.TransportError):
        return "unreachable"
    return "upstream"


def _count(value: object) -> int:
    return value if isinstance(value, int) and value >= 0 else 0


def _request_messages(
    system: str, messages: Sequence[HistoryItem]
) -> list[ChatCompletionMessageParam]:
    request: list[ChatCompletionMessageParam] = []
    if system:
        request.append({"role": "system", "content": system})
    for message in messages:
        if isinstance(message, ChatMessage):
            if message.role == "user":
                request.append({"role": "user", "content": message.content})
            else:
                request.append({"role": "assistant", "content": message.content})
        elif isinstance(message, AssistantToolCalls):
            calls: list[ChatCompletionMessageFunctionToolCallParam] = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {
                        "name": call.name,
                        "arguments": object_arguments_text(call.arguments),
                    },
                }
                for call in message.calls
            ]
            request.append(
                {"role": "assistant", "content": message.text or None, "tool_calls": calls}
            )
        else:
            request.append(
                {"role": "tool", "tool_call_id": message.call_id, "content": message.content}
            )
    return request


def _request_tools(tools: Sequence[ToolDefinition]) -> list[ChatCompletionToolParam]:
    return [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.parameters,
            },
        }
        for tool in tools
    ]


class OpenAICompatChat:
    """A ``ChatModel`` on the chat completions API."""

    def __init__(
        self,
        *,
        base_url: str,
        token: str,
        model: str,
        token_limit: TokenLimitParameter,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url
        self._token = token
        self._model = model
        self._token_limit: TokenLimitParameter = token_limit
        self._transport = transport

    def __repr__(self) -> str:
        return f"OpenAICompatChat(base_url={self._base_url!r}, model={self._model!r})"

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
        request = _request_messages(system, messages)
        asked = asked_thinking(think, thinking)
        # One ceiling for the reasoning and the answer.
        ceiling = max_output_tokens + (0 if asked is None else asked.room)
        levels = _levels(asked)
        kind: _Kind = "off" if levels[0] == "none" else "on"

        failure: ErrorKind | None = None
        usage: ChatUsage | None = None
        # The calls of the answer, in the order they began, and the one each index stands for.
        calls: list[PendingCall] = []
        call_at: dict[int, PendingCall] = {}
        # Whether the answer stopped at the token limit.
        cut_by_the_limit = False
        try:
            # One SDK client (and one connection pool) per call, closed with the call.
            async with AsyncOpenAI(
                api_key=self._token,
                base_url=self._base_url,
                max_retries=0,
                timeout=sdk_timeout(),
                http_client=new_sdk_http_client(self._transport),
            ) as client:
                # Where this model starts among the levels to try.
                learning = Learning(
                    _what_models_want,
                    _settled,
                    (self._base_url, self._model, kind),
                    0,
                    model=self._model,
                )
                while True:
                    level = levels[min(learning.way, len(levels) - 1)]
                    try:
                        completion = await client.chat.completions.create(
                            model=self._model,
                            messages=request,
                            stream=True,
                            # Asks for the token counts; a server that ignores it sends none.
                            stream_options={"include_usage": True},
                            max_tokens=ceiling if self._token_limit == "max_tokens" else omit,
                            max_completion_tokens=(
                                ceiling if self._token_limit == "max_completion_tokens" else omit
                            ),
                            tools=_request_tools(tools) if tools else omit,
                            tool_choice="none" if tools and tool_choice == "none" else omit,
                            reasoning_effort=omit if level is None else level,
                        )
                        break
                    except APIStatusError as refused:
                        # A server that refuses the request while a level is being sent is
                        # asked again with the next thing to try. With none sent, the refusal
                        # was about something else; any other error is the call's at once.
                        if not refuses_a_setting(refused.status_code):
                            raise
                        if level is None:
                            if asked is not None:
                                learning.nothing_left()
                            raise
                        learning.step(learning.way + 1)
                if asked is not None:
                    learning.went_through()
                async with completion:
                    seen_an_event = False
                    async for chunk in completion:
                        seen_an_event = True
                        # Some servers repeat the counts in every chunk: the last ones count.
                        if chunk.usage is not None:
                            sent = chunk.usage.prompt_tokens_details
                            answered = chunk.usage.completion_tokens_details
                            usage = ChatUsage(
                                _count(chunk.usage.prompt_tokens),
                                _count(chunk.usage.completion_tokens),
                                cache_read_tokens=_count(
                                    sent.cached_tokens if sent is not None else 0
                                ),
                                cache_write_tokens=_count(
                                    sent.cache_write_tokens if sent is not None else 0
                                ),
                                # Reasoning is a part of the completion tokens.
                                thinking_tokens=_count(
                                    answered.reasoning_tokens if answered is not None else 0
                                ),
                            )
                        if chunk.choices:
                            if chunk.choices[0].finish_reason == "length":
                                cut_by_the_limit = True
                            delta = chunk.choices[0].delta
                            if delta.content:
                                yield ChatChunk(delta.content)
                            for piece in delta.tool_calls or []:
                                call = call_at.get(piece.index)
                                if call is None or (call.id and piece.id and call.id != piece.id):
                                    # The first piece of a call (or, for a server that gives
                                    # every call the same index, of another one).
                                    call = PendingCall()
                                    calls.append(call)
                                    call_at[piece.index] = call
                                call.id = call.id or piece.id or ""
                                if piece.function is not None:
                                    call.name = call.name or piece.function.name or ""
                                    if piece.function.arguments:
                                        call.arguments.append(piece.function.arguments)
                    if not seen_an_event:
                        raise _EmptyStream
        except Exception as error:
            failure = _classify(error)
            log_failure(failure, error)
        if failure is not None:
            # Raised outside the handler: the SDK's exception holds the request, and so the token.
            raise ModelCallError(failure)
        # Streamed once the response is released, and only the calls that are complete: a stream
        # that failed has none, and neither has an answer that ran out of tokens (the call being
        # written then is half a call, or looks like one with no arguments).
        for pending in [] if cut_by_the_limit else calls:
            if (tool_call := pending.complete()) is not None:
                yield tool_call
        if usage is not None:
            yield replace(usage, cut_short=cut_by_the_limit)
        elif cut_by_the_limit:
            yield ChatUsage(0, 0, cut_short=True)
