"""The adapter for Google's Gemini API.

The SDK is pointed at the gatekeeper's relay and given the core's token as its API key (it sends
it in ``x-goog-api-key``); the gatekeeper replaces it with the real key on the way out.

This SDK runs on classic ``httpx``. It is given an HTTP client of the core's making, so that the
timeouts, the redirects and the proxies are the core's choice, and so that every response is
closed when the call ends.

The SDK gives each request one timeout of its own (none unless ``HttpOptions.timeout`` is set,
which then is one scalar for connect, read, write and pool, and a ``X-Server-Timeout`` header for
the provider), replacing the client's. A request hook puts the core's four timeouts back just
before the request is sent.

**How much the model thinks** (``types.Thinking``; ``think=False`` is read as no thinking and no
room). The provider has one ceiling, ``max_output_tokens``, for the thinking and the answer
together: it is sent the answer's room plus the thinking's. The models do not take the same
setting:

- a model whose id holds ``2.5`` takes a budget in tokens (``thinking_budget``): 0 for no
  thinking, then 128 (the least of the one that cannot switch it off); for a level, the
  thinking's room, 24 576 at most;
- any other model takes a level (``thinking_level``), and refuses a budget: ``minimal`` for no
  thinking, then ``low``; a level by its name.

A step is taken each time the provider refuses the request with a 400, a 404 or a 422
(``_support.refuses_a_setting``), and after the last setting nothing is said about thinking; any
other error is the call's at once. What worked is remembered for the model, apart for the calls
that do not think and for those that do, for the life of the process (``_support.Learning``):
the place reached is kept as soon as a step is taken, so that a call cancelled in the middle does
not start over; when the request that says nothing is refused too, that error is the call's and
nothing stays remembered. Once a setting went through, a call that is refused steps down for
itself only. A level with no room to think on a ``2.5`` model sends no budget (0 would switch
thinking off): nothing is said for that call, and nothing is learnt from it. A call that says
nothing about thinking sends nothing.

Thinking summaries are never streamed as text. Thinking tokens are billed as output: they are
counted in the output tokens and told apart (``ChatUsage.thinking_tokens``). An answer that
stopped at the token limit (``MAX_TOKENS``) says so (``cut_short``) and streams no call.
"""

import base64
import binascii
import json
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from dataclasses import replace
from typing import Final, Literal, cast

import httpx
from google import genai
from google.genai import errors, types

from domo_core.gatekeeper_client import new_http_client
from domo_core.llm.adapters._support import (
    Learning,
    PendingCall,
    arguments_as_object,
    asked_thinking,
    kind_for_status,
    log_failure,
    refuses_a_setting,
)
from domo_core.llm.types import (
    AssistantToolCalls,
    ChatChunk,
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

# The models that take a budget of thinking in tokens are those whose id holds this.
_BUDGET_FAMILY: Final = "2.5"
# The budgets tried for no thinking: off, then the least of a model that cannot switch it off.
_NO_THINKING_BUDGETS: Final = (0, 128)
# The largest budget a model of that family takes.
_LARGEST_BUDGET: Final = 24_576
# The levels tried for no thinking, and the level of each of ours.
_NO_THINKING_LEVELS: Final = (types.ThinkingLevel.MINIMAL, types.ThinkingLevel.LOW)
_LEVELS: Final = {
    "low": types.ThinkingLevel.LOW,
    "medium": types.ThinkingLevel.MEDIUM,
    "high": types.ThinkingLevel.HIGH,
}
# The two kinds of calls that say something about thinking: those that ask for none, and those
# that ask for some.
_Kind = Literal["off", "on"]
# Where each model starts among the things to try (``_settings``), by model id and kind of call.
# Kept for the life of the process, and learnt again after it. ``_settled`` holds those for which
# a request went through (``_support.Learning``).
_what_models_want: dict[tuple[str, _Kind], int] = {}
_settled: set[tuple[str, _Kind]] = set()


def forget_what_models_want() -> None:
    """Forget what the models were found to want about thinking (for the tests)."""
    _what_models_want.clear()
    _settled.clear()


def _no_budget_fits(model: str, asked: Thinking | None) -> bool:
    """Whether ``asked`` is a level with no room to think on a model that takes a budget: the
    budget would be 0, which switches thinking off (or is refused)."""
    return (
        asked is not None and asked.effort != "none" and _BUDGET_FAMILY in model and asked.room <= 0
    )


def _settings(model: str, asked: Thinking | None) -> tuple[types.ThinkingConfig | None, ...]:
    """What to send as the thinking config of a call to ``model``, in the order to try; ``None``
    is no config, and is always last."""
    if asked is None or _no_budget_fits(model, asked):
        return (None,)
    if _BUDGET_FAMILY in model:
        budgets = (
            _NO_THINKING_BUDGETS if asked.effort == "none" else (min(asked.room, _LARGEST_BUDGET),)
        )
        return (*(types.ThinkingConfig(thinking_budget=budget) for budget in budgets), None)
    levels = _NO_THINKING_LEVELS if asked.effort == "none" else (_LEVELS[asked.effort],)
    return (*(types.ThinkingConfig(thinking_level=level) for level in levels), None)


async def _close(stream: object) -> None:
    """Release the response behind a stream of the SDK."""
    aclose = getattr(stream, "aclose", None)
    if aclose is not None:
        await aclose()


class _EmptyStream(Exception):
    """The server answered 200 and sent no chunk at all: it is not the API (a web page, say)."""


def _classify(error: Exception) -> ErrorKind:
    if isinstance(error, errors.APIError):
        return kind_for_status(error.code)
    # The SDK does not wrap the errors of the HTTP library.
    if isinstance(error, httpx.TransportError):
        return "unreachable"
    return "upstream"


def _count(value: int | None) -> int:
    return value if isinstance(value, int) and value >= 0 else 0


def _response_object(content: str) -> JsonObject:
    """What a tool returned as the object Gemini wants for a function response: the result itself
    when it is a JSON object, else the text under ``output``."""
    try:
        parsed: object = json.loads(content)
    except ValueError:
        return {"output": content}
    return cast(JsonObject, parsed) if isinstance(parsed, dict) else {"output": content}


def _signature_to_state(signature: bytes | None) -> str | None:
    """The thought signature of a function call as the text kept in ``ToolCall.provider_state``."""
    return base64.b64encode(signature).decode("ascii") if signature else None


def _state_to_signature(state: str | None) -> bytes | None:
    """The thought signature kept in ``provider_state``, to send back with the call. A state that
    is not ours (not base64) is not sent: a bad value must not make the whole call fail."""
    if not state:
        return None
    try:
        return base64.b64decode(state, validate=True)
    except (binascii.Error, ValueError):
        return None


def _request_contents(messages: Sequence[HistoryItem]) -> list[types.Content]:
    """The history as Gemini's contents.

    Gemini names no call: the results of an answer's calls come in one user content, one
    ``function_response`` per call, in the order of the calls and with their names.
    """
    contents: list[types.Content] = []
    # The function responses of the last answer's calls, to become one user content.
    results: list[types.Part] = []

    def end_results() -> None:
        if results:
            contents.append(types.Content(role="user", parts=list(results)))
            results.clear()

    for message in messages:
        if isinstance(message, ToolResult):
            results.append(
                types.Part(
                    function_response=types.FunctionResponse(
                        name=message.name, response=_response_object(message.content)
                    )
                )
            )
            continue
        end_results()
        if isinstance(message, AssistantToolCalls):
            parts = [types.Part(text=message.text)] if message.text else []
            parts.extend(
                types.Part(
                    function_call=types.FunctionCall(
                        name=call.name, args=arguments_as_object(call.arguments)
                    ),
                    thought_signature=_state_to_signature(call.provider_state),
                )
                for call in message.calls
            )
            contents.append(types.Content(role="model", parts=parts))
        else:
            contents.append(
                types.Content(
                    role="model" if message.role == "assistant" else "user",
                    parts=[types.Part(text=message.content)],
                )
            )
    end_results()
    return contents


def _request_tools(tools: Sequence[ToolDefinition]) -> list[types.Tool]:
    """The tools as function declarations. A tool with no parameter declares none: Gemini refuses
    an object schema without properties."""
    declarations = [
        types.FunctionDeclaration(
            name=tool.name,
            description=tool.description,
            parameters_json_schema=tool.parameters if tool.parameters.get("properties") else None,
        )
        for tool in tools
    ]
    return [types.Tool(function_declarations=declarations)]


def apply_client_timeouts(timeout: httpx.Timeout) -> Callable[[httpx.Request], Awaitable[None]]:
    """A request hook that gives every request the client's four timeouts."""

    async def hook(request: httpx.Request) -> None:
        request.extensions["timeout"] = timeout.as_dict()

    return hook


class _ResponseTracker:
    """Remembers the responses of an HTTP client, to close them when the call is over: the SDK
    leaves a streamed response open until its generators are finalized."""

    def __init__(self) -> None:
        self._responses: list[httpx.Response] = []

    async def track(self, response: httpx.Response) -> None:
        self._responses.append(response)

    async def aclose(self) -> None:
        for response in self._responses:
            await response.aclose()


class GoogleChat:
    """A ``ChatModel`` on the Gemini API."""

    def __init__(self, *, base_url: str, token: str, model: str) -> None:
        self._base_url = base_url
        self._token = token
        self._model = model

    def __repr__(self) -> str:
        return f"GoogleChat(base_url={self._base_url!r}, model={self._model!r})"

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
        # The list the library takes holds any of its kinds of content (the images among them once
        # ``pillow`` is installed): ours are all ``Content``.
        contents: list[types.ContentUnion] = [*_request_contents(messages)]
        asked = asked_thinking(think, thinking)
        # One ceiling for the thinking and the answer.
        ceiling = max_output_tokens + (0 if asked is None else asked.room)
        settings = _settings(self._model, asked)
        kind: _Kind = "off" if asked is None or asked.effort == "none" else "on"
        # A call that says nothing, or whose budget cannot be sent, teaches nothing.
        learns = asked is not None and not _no_budget_fits(self._model, asked)

        def config_with(setting: types.ThinkingConfig | None) -> types.GenerateContentConfig:
            return types.GenerateContentConfig(
                system_instruction=system or None,
                max_output_tokens=ceiling,
                thinking_config=setting,
                tools=_request_tools(tools) if tools else None,
                # The tools are declared but the model may not call any (the last round of a
                # turn).
                tool_config=(
                    types.ToolConfig(
                        function_calling_config=types.FunctionCallingConfig(
                            mode=types.FunctionCallingConfigMode.NONE
                        )
                    )
                    if tools and tool_choice == "none"
                    else None
                ),
                # The SDK would run the functions it is given as Python callables; none is, but
                # the core is the one that runs tools, behind the policy barrier.
                automatic_function_calling=(
                    types.AutomaticFunctionCallingConfig(disable=True) if tools else None
                ),
            )

        failure: ErrorKind | None = None
        usage: ChatUsage | None = None
        calls: list[PendingCall] = []
        # Whether the answer stopped at the token limit.
        cut_by_the_limit = False
        tracker = _ResponseTracker()
        http = new_http_client()
        http.event_hooks["request"].append(apply_client_timeouts(http.timeout))
        http.event_hooks["response"].append(tracker.track)
        client: genai.Client | None = None
        try:
            client = genai.Client(
                api_key=self._token,
                vertexai=False,
                http_options=types.HttpOptions(base_url=self._base_url, httpx_async_client=http),
            )
            # Where this model starts among the settings to try.
            learning = Learning(
                _what_models_want,
                _settled,
                (self._model, kind),
                0,
                model=self._model,
                learns=learns,
            )
            while True:
                setting = settings[min(learning.way, len(settings) - 1)] if learns else None
                stream = await client.aio.models.generate_content_stream(  # pyright: ignore[reportUnknownMemberType]
                    model=self._model, contents=contents, config=config_with(setting)
                )
                try:
                    # The request is sent when the first chunk is asked for: a refusal comes here.
                    chunk = await anext(stream, None)
                except BaseException as error:
                    await _close(stream)
                    # A provider that refuses the request while a setting is being sent is
                    # asked again with the next thing to try. With none sent, the refusal was
                    # about something else; any other error is the call's at once.
                    if isinstance(error, errors.APIError) and refuses_a_setting(error.code):
                        if setting is not None:
                            learning.step(learning.way + 1)
                            continue
                        learning.nothing_left()
                    raise
                break
            try:
                if chunk is None:
                    raise _EmptyStream
                learning.went_through()
                while chunk is not None:
                    counts = chunk.usage_metadata
                    if counts is not None:
                        # Thinking tokens are billed as output.
                        thoughts = _count(counts.thoughts_token_count)
                        usage = ChatUsage(
                            _count(counts.prompt_token_count),
                            _count(counts.candidates_token_count) + thoughts,
                            cache_read_tokens=_count(counts.cached_content_token_count),
                            thinking_tokens=thoughts,
                        )
                    for candidate in chunk.candidates or []:
                        if candidate.finish_reason == types.FinishReason.MAX_TOKENS:
                            cut_by_the_limit = True
                        if candidate.content is None:
                            continue
                        for part in candidate.content.parts or []:
                            if part.thought:
                                continue
                            if part.text:
                                yield ChatChunk(part.text)
                            elif part.function_call is not None:
                                # Gemini sends a call whole, with no identifier; Gemini 3 adds
                                # a thought signature, which it wants back with the call.
                                calls.append(
                                    PendingCall(
                                        name=part.function_call.name or "",
                                        arguments=[json.dumps(part.function_call.args or {})],
                                        provider_state=_signature_to_state(part.thought_signature),
                                    )
                                )
                        break
                    chunk = await anext(stream, None)
            finally:
                await _close(stream)
        except Exception as error:
            failure = _classify(error)
            log_failure(failure, error)
        finally:
            await tracker.aclose()
            await http.aclose()
            if client is not None:
                client.close()
        if failure is not None:
            # Raised outside the handler: the SDK's exception holds the request, and so the token.
            raise ModelCallError(failure)
        # Streamed once the response is released, and only for an answer that did not run out of
        # tokens: such an answer is not trusted to have said what it meant.
        for pending in [] if cut_by_the_limit else calls:
            if (tool_call := pending.complete()) is not None:
                yield tool_call
        if usage is not None:
            yield replace(usage, cut_short=cut_by_the_limit)
        elif cut_by_the_limit:
            yield ChatUsage(0, 0, cut_short=True)
