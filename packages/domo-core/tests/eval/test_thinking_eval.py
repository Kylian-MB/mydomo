"""What a real model does with a level of thinking raised mid-turn and a tool list that grows.

"An action goes at once" rests on things read in the providers' documentation and tried by
nobody: that thinking asked off is off, that a level raised between two calls of one turn takes
effect, what that does to the provider's cache, that the cache marks keep the head of the tools
readable when a family of tools is added mid-turn, and that a history whose thinking blocks were
left out is accepted. A fake cannot say: this trial asks a real model, through the adapter the
application uses (``AnthropicChat`` or ``OpenAICompatChat``), and prints what it measured.

It asserts nothing about the model's answers: a refusal (400) of a second call is an outcome,
written in the table. It fails only on an error it did not expect (a key refused, a provider
that cannot be reached, a rate limit, a first plain call refused).

Like the other evaluations it is a development tool, outside the stack, skipped unless a model
is configured, and never part of the usual suites. Run it from the repository root with::

    EVAL_PROVIDER=anthropic EVAL_MODEL=<a medium model>,<a small model> \\
      EVAL_API_KEY_FILE=<a file holding the key> \\
      uv run --no-sync pytest -m live packages/domo-core/tests/eval/test_thinking_eval.py -s

``EVAL_MODEL`` is one model or several, separated by commas: each is tried in turn and gets its
own table. ``EVAL_PROVIDER`` is ``anthropic`` or ``openai`` (the default: an OpenAI-compatible
endpoint at ``EVAL_BASE_URL``); the key comes from ``EVAL_API_KEY`` or, so that it never sits in
a shell history, from the file ``EVAL_API_KEY_FILE`` (``KEY=value`` or the key alone), read when
it runs and never printed. ``EVAL_ONLY`` names the trials to make (``EVAL_ONLY=bd``; all by
default).

**What one run prints**, for each model: one row per call (what was sent about thinking and the
status of each request the adapter had to make, the seconds, the tokens in, read from the cache,
written to it, out, the thinking tokens the provider reported, the thinking blocks seen in its
stream, the dollars), then one line per trial that says what the rows decide:

- ``(a)`` a short answer and a plain tool call at ``none``: is thinking really off, what type
  the model accepted, how long a plain tool call takes;
- ``(b)`` a tool exchange whose first call is at ``none`` and whose second is at ``medium``,
  after the same second call left at ``none``: does a level raised from ``none`` take effect;
- ``(c)`` the same from ``low`` to ``medium``, beside ``low`` kept: does thinking rise, and what
  the raise costs the cache (nothing, the conversation, or everything is read again in full);
- ``(d)`` a tool list that grows between two calls: is the stable head of the tools still read
  from the cache;
- ``(e)`` a tool exchange at ``low`` whose thinking blocks are not handed back, with the same
  tools and with the tool list grown: is such a history accepted.

Then the calls and the dollars of the model, and a last line with the total of the run.

**It costs real money, and is bounded.** Thirteen calls per model (``MOST_CALLS`` is the most it
will ever make), answers of ``ANSWER_TOKENS`` at most, thinking rooms of ``TRIAL_ROOM`` (smaller
than the application's, so that a call's cost is bounded). Eight of the calls carry about six
thousand tokens of filler, because the provider's cache keeps nothing shorter than its minimum
(up to 4 096 tokens on some models); the others are a few hundred tokens. About 0.20 $ for a
medium model and 0.07 $ for a small one at the prices of 2026-11. The run stops asking once it
spent ``EVAL_MOST_USD`` (1 $ by default): the trials not made say so.

Every exchange starts with words of its own (the run's number and the trial's name), so that it
never reads a cache written by another exchange or by an earlier run.
"""

import json
import os
import time
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from pathlib import Path
from typing import Final

import httpx2
import pytest
from domo_core.llm.adapters.anthropic import AnthropicChat
from domo_core.llm.adapters.anthropic import (
    forget_what_models_want as forget_what_anthropic_models_want,
)
from domo_core.llm.adapters.openai_compat import OpenAICompatChat
from domo_core.llm.catalog import UNKNOWN_PRICES, Prices, shipped_catalog
from domo_core.llm.costs import CHARS_PER_TOKEN, cost_usd
from domo_core.llm.types import (
    AssistantToolCalls,
    ChatChunk,
    ChatMessage,
    ChatModel,
    ChatUsage,
    Effort,
    ErrorKind,
    HistoryItem,
    ModelCallError,
    Thinking,
    ToolCall,
    ToolDefinition,
    ToolResult,
)
from llm_support import ScriptedToolCall, anthropic_sse

# The most calls one model is ever asked (the trials make thirteen).
MOST_CALLS: Final = 16
# The dollars after which the run asks nothing more, unless ``EVAL_MOST_USD`` says otherwise.
MOST_USD: Final = Decimal("1.00")
# The room of an answer: every answer asked here is one line or one call.
ANSWER_TOKENS: Final = 300
# The room of the thinking, by level. Smaller than the application's (``THINKING_ROOM``), so
# that a call's cost is bounded; ``none`` has more than the application's 1 024, so that the
# trial can see thinking that would pass it.
TRIAL_ROOM: Final[Mapping[Effort, int]] = {"none": 2048, "low": 2048, "medium": 3072, "high": 4096}
# The room the application gives a call at ``none`` (``llm.types.THINKING_ROOM``): trial (a)
# says whether it is enough.
ROOM_AT_NONE: Final = 1024
# The tokens of filler in what the cache must keep: above the largest minimum a model has.
CACHED_TOKENS: Final = 5000
# The tokens of filler in the first words of a person, so that the conversation is a part of
# the cache that can be told from the tools and the system text.
SPOKEN_TOKENS: Final = 900
TRIALS: Final = "abcde"

_ROOMS: Final = ("kitchen", "hallway", "living room", "bathroom", "bedroom", "garage", "attic")
_KINDS: Final = ("lamp", "plug", "blind", "heater", "sensor", "speaker")

_LAMPS: Final = (
    '{"upstairs": {"lamp-3": "on", "lamp-7": "off", "lamp-9": "on", "lamp-12": "on"}, '
    '"downstairs": {"lamp-1": "on", "lamp-4": "off", "lamp-5": "off", "lamp-8": "on"}}'
)
_RULE: Final = (
    "as many lamps must be on upstairs as downstairs, by switching one lamp only: "
    "the one with the lowest number among those that work"
)
_SYSTEM: Final = "You are the assistant of a house. To read or change a device, call a tool."

_NO_PARAMETERS: Final = {"type": "object", "properties": {}}
_DEVICE_SET: Final = ToolDefinition(
    "device_set",
    "Switch a device of the house on or off.",
    {
        "type": "object",
        "properties": {
            "device": {"type": "string"},
            "state": {"type": "string", "enum": ["on", "off"]},
        },
        "required": ["device", "state"],
    },
)
_HOUSE_LAMPS: Final = ToolDefinition(
    "house_lamps", "The lamps of the house, by floor, and whether each is on.", _NO_PARAMETERS
)
_TOOLS_OPEN: Final = ToolDefinition(
    "tools_open",
    "Open a family of tools you need and were not given yet.",
    {"type": "object", "properties": {"family": {"type": "string"}}, "required": ["family"]},
)
_LAMP_SCENE: Final = ToolDefinition(
    "lamp_scene",
    "Set the lamps of a room to a scene.",
    {"type": "object", "properties": {"room": {"type": "string"}, "scene": {"type": "string"}}},
    stable=False,
)
_GARDEN_WATER: Final = ToolDefinition(
    "garden_water",
    "Water a part of the garden for some minutes.",
    {"type": "object", "properties": {"part": {"type": "string"}, "minutes": {"type": "integer"}}},
    stable=False,
)


def _filler(tokens: int) -> str:
    """A list of made-up devices that holds at least ``tokens`` tokens (four characters are
    counted for one, and a provider counts more), the same each time."""
    lines: list[str] = []
    size = 0
    number = 0
    while size < tokens * 4:
        number += 1
        line = (
            f"- device {number:03d}: a {_KINDS[number % len(_KINDS)]} in the "
            f"{_ROOMS[number % len(_ROOMS)]}, on circuit {number * 7 % 53}, "
            f"last seen at {number * 13 % 24:02d}:{number * 17 % 60:02d}."
        )
        lines.append(line)
        size += len(line) + 1
    return "\n".join(lines)


def _own(tool: ToolDefinition, words: str, *, more: str = "") -> ToolDefinition:
    """``tool`` with ``words`` at the start of its description (and ``more`` at its end): the
    tools are the first thing a provider's cache reads, so an exchange whose first tool starts
    with words of its own shares no cache with another."""
    return ToolDefinition(
        tool.name, f"[{words}] {tool.description}{more}", tool.parameters, stable=tool.stable
    )


# --- what the adapter really sent, and what came back ---------------------------------------


@dataclass(frozen=True)
class Sent:
    """One request the adapter made for a call: its status, what it said about thinking, and the
    provider's words when it was refused (about the request; trimmed)."""

    status: int
    about: str
    told: str = ""


def said_about_thinking(body: bytes) -> str:
    """What a request's body says about thinking, in a few characters: the type of ``thinking``
    (with its budget), the level of ``output_config`` or ``reasoning_effort``; ``nothing`` when
    it says nothing."""
    try:
        request: object = json.loads(body)
    except ValueError:
        return "?"
    if not isinstance(request, dict):
        return "?"
    parts: list[str] = []
    thinking: object = request.get("thinking")
    if isinstance(thinking, dict):
        kind = str(thinking.get("type"))
        budget: object = thinking.get("budget_tokens")
        parts.append(f"{kind}({budget})" if budget is not None else kind)
    config: object = request.get("output_config")
    if isinstance(config, dict) and "effort" in config:
        parts.append(str(config["effort"]))
    if "reasoning_effort" in request:
        parts.append(f"effort {request['reasoning_effort']}")
    return "+".join(parts) or "nothing"


def refusal_words(body: bytes) -> str:
    """The provider's words in the body of a refusal, on one line, 160 characters at most. They
    are about the request the trial wrote; a refusal never holds the key."""
    try:
        answer: object = json.loads(body)
    except ValueError:
        return ""
    error: object = answer.get("error") if isinstance(answer, dict) else None
    message: object = error.get("message") if isinstance(error, dict) else error
    return " ".join(str(message).split())[:160] if isinstance(message, str) else ""


def thinking_seen(stream: bytes) -> tuple[int, int]:
    """The thinking blocks a stream of events of the messages API holds, and the characters of
    thinking they carry (0 when the provider hides the text): what tells that a model thought
    when its usage does not say how many tokens. ``(0, 0)`` for any other stream."""
    blocks = chars = 0
    for line in stream.decode("utf-8", "replace").splitlines():
        if not line.startswith("data:"):
            continue
        try:
            event: object = json.loads(line[5:])
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "content_block_start":
            block: object = event.get("content_block")
            if isinstance(block, dict) and block.get("type") in ("thinking", "redacted_thinking"):
                blocks += 1
        elif event.get("type") == "content_block_delta":
            delta: object = event.get("delta")
            if isinstance(delta, dict) and delta.get("type") == "thinking_delta":
                chars += len(str(delta.get("thinking", "")))
    return blocks, chars


class _Kept(httpx2.AsyncByteStream):
    """A response's body, copied into ``into`` as it is read."""

    def __init__(self, inner: httpx2.AsyncByteStream, into: bytearray) -> None:
        self._inner = inner
        self._into = into

    async def __aiter__(self) -> AsyncIterator[bytes]:
        async for chunk in self._inner:
            self._into.extend(chunk)
            yield chunk

    async def aclose(self) -> None:
        await self._inner.aclose()


class Watch(httpx2.AsyncBaseTransport):
    """The transport of an adapter, watched: it passes every request on (to the network, or to
    ``inner`` in a test) and keeps what the request said about thinking, the status that came
    back, the provider's words of a refusal and the events of an answer. It reads no header, so
    it never sees the key."""

    def __init__(self, inner: httpx2.AsyncBaseTransport | None = None) -> None:
        self._given = inner
        self._real: httpx2.AsyncHTTPTransport | None = None
        self._sent: list[Sent] = []
        self._answer = bytearray()

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        await request.aread()
        about = said_about_thinking(request.content)
        # The body is watched as it comes: it must come as it is, not compressed.
        request.headers["accept-encoding"] = "identity"
        inner = self._given
        if inner is None:
            # The adapter closes its transport with each call: a new one is opened after.
            if self._real is None:
                self._real = httpx2.AsyncHTTPTransport(trust_env=False)
            inner = self._real
        response = await inner.handle_async_request(request)
        if response.status_code != 200:
            body = await response.aread()
            await response.aclose()
            self._sent.append(Sent(response.status_code, about, refusal_words(body)))
            return httpx2.Response(response.status_code, headers=response.headers, content=body)
        self._sent.append(Sent(200, about))
        stream = response.stream
        assert isinstance(stream, httpx2.AsyncByteStream)
        return httpx2.Response(
            200,
            headers=response.headers,
            stream=_Kept(stream, self._answer),
            extensions=response.extensions,
        )

    async def aclose(self) -> None:
        if self._real is not None:
            await self._real.aclose()
            self._real = None

    def take(self) -> tuple[tuple[Sent, ...], int, int]:
        """The requests made since the last time, and the thinking seen in their answer (blocks,
        characters); they are forgotten."""
        sent = tuple(self._sent)
        blocks, chars = thinking_seen(bytes(self._answer))
        self._sent.clear()
        self._answer.clear()
        return sent, blocks, chars


# --- one call, measured ---------------------------------------------------------------------


@dataclass(frozen=True)
class Measure:
    """One call of a trial: what was asked, what came back, how long it took, what it cost."""

    trial: str
    what: str
    seconds: float
    usage: ChatUsage | None
    text: str
    calls: tuple[ToolCall, ...]
    error: ErrorKind | None
    sent: tuple[Sent, ...]
    blocks: int
    thought_chars: int
    usd: Decimal
    made_up: bool = False

    @property
    def read(self) -> int:
        return 0 if self.usage is None else self.usage.cache_read_tokens

    @property
    def written(self) -> int:
        return 0 if self.usage is None else self.usage.cache_write_tokens

    @property
    def thinking(self) -> int:
        """How much the call thought: the tokens the provider reported, else those its thinking
        text makes, else the thinking blocks seen (their text hidden), else 0."""
        reported = 0 if self.usage is None else self.usage.thinking_tokens
        return reported or -(-self.thought_chars // CHARS_PER_TOKEN) or self.blocks

    @property
    def told(self) -> str:
        """The provider's words of the last refusal of the call."""
        return next((sent.told for sent in reversed(self.sent) if sent.told), "")


@dataclass
class Purse:
    """What the whole run spent, and the most it may."""

    most: Decimal
    spent: Decimal = Decimal(0)
    calls: int = 0


@dataclass
class Probe:
    """A model being tried: it makes the calls, measures them and keeps the rows."""

    model: ChatModel
    prices: Prices
    purse: Purse
    watch: Watch | None = None
    most_calls: int = MOST_CALLS
    calls: int = 0
    spent: Decimal = Decimal(0)
    measures: list[Measure] = field(default_factory=list[Measure])
    unexpected: list[str] = field(default_factory=list[str])
    # Why it asks nothing more (a cap reached, a key refused), or ``None``.
    stopped: str | None = None

    async def ask(
        self,
        trial: str,
        what: str,
        *,
        system: str,
        messages: Sequence[HistoryItem],
        level: Effort,
        tools: Sequence[ToolDefinition] = (),
        may_be_refused: bool = False,
    ) -> Measure | None:
        """Make one call at ``level`` and measure it; ``None`` when nothing more is asked (a cap,
        a key refused). A refusal of the request (``bad_request``) is an outcome when
        ``may_be_refused``; any other error, and a refusal elsewhere, is unexpected."""
        if self.stopped is None and self.calls >= self.most_calls:
            self.stopped = f"the cap of {self.most_calls} calls is reached"
        if self.stopped is None and self.purse.spent >= self.purse.most:
            self.stopped = f"the cap of {self.purse.most} $ is reached"
        if self.stopped is not None:
            return None
        self.calls += 1
        self.purse.calls += 1
        pieces: list[str] = []
        calls: list[ToolCall] = []
        usage: ChatUsage | None = None
        error: ErrorKind | None = None
        start = time.perf_counter()
        try:
            async for item in self.model.stream(
                system=system,
                messages=messages,
                max_output_tokens=ANSWER_TOKENS,
                tools=tools,
                thinking=Thinking(level, TRIAL_ROOM[level]),
            ):
                if isinstance(item, ChatChunk):
                    pieces.append(item.text)
                elif isinstance(item, ToolCall):
                    calls.append(item)
                else:
                    usage = item
        except ModelCallError as failed:
            error = failed.kind
        seconds = time.perf_counter() - start
        sent, blocks, chars = ((), 0, 0) if self.watch is None else self.watch.take()
        usd = Decimal(0) if usage is None else cost_usd(self.prices, usage)
        self.spent += usd
        self.purse.spent += usd
        measure = Measure(
            trial,
            what,
            seconds,
            usage,
            "".join(pieces),
            tuple(calls),
            error,
            sent,
            blocks,
            chars,
            usd,
        )
        self.measures.append(measure)
        if error is not None and not (error == "bad_request" and may_be_refused):
            self.unexpected.append(f"({trial}) {what}: {error} {measure.told}".rstrip())
        if error == "auth":
            self.stopped = "the key was refused"
        return measure

    async def first_call(
        self,
        trial: str,
        *,
        system: str,
        said: str,
        tools: Sequence[ToolDefinition],
        level: Effort,
        expected: ToolCall,
        result: str,
    ) -> tuple[Measure | None, list[HistoryItem]]:
        """The first call of a tool exchange, and the history its second call is sent: the
        person's words, the calls the model made and one result for each. A model that made no
        call is given the ``expected`` one (the row says so): the second call is what is tried.
        The thinking of the first call is not in the history: the adapter never hands it back."""
        history: list[HistoryItem] = [ChatMessage("user", said)]
        first = await self.ask(
            trial, f"call 1 at {level}", system=system, messages=history, level=level, tools=tools
        )
        if first is None or first.error is not None:
            return first, history
        calls = first.calls
        if not calls:
            calls = (expected,)
            first = replace(first, made_up=True)
            self.measures[-1] = first
        history.append(AssistantToolCalls(first.text, calls))
        history.extend(ToolResult(call.id, call.name, result) for call in calls)
        return first, history


# --- the trials -----------------------------------------------------------------------------


def _thought(measure: Measure) -> bool:
    return measure.thinking > 0


def _refused(measure: Measure) -> bool:
    return measure.error == "bad_request"


def _not_tried(trial: str, probe: Probe, *measures: Measure | None) -> str | None:
    """The line of a trial that could not be made (a call missing or failed), or ``None``."""
    if any(measure is None for measure in measures):
        return f"({trial}) not tried: {probe.stopped or 'a call before it failed'}"
    failed = [m for m in measures if m is not None and m.error not in (None, "bad_request")]
    if failed:
        return f"({trial}) not tried: {failed[0].what} failed ({failed[0].error})"
    return None


def reread(raised_read: int, control_read: int) -> str:
    """What a raised level made the provider read again in full, from the cache tokens the
    raised call read and those the same call read just before with the level kept (the tools,
    the system text and the first words of the conversation, which the first call wrote)."""
    if control_read == 0:
        return "the cache was not used even with the level kept: not measurable"
    if raised_read >= control_read:
        return "nothing is re-read"
    if raised_read > 0:
        return "the conversation is re-read once"
    return "everything is re-read once"


def answer_a(short: Measure, plain: Measure) -> str:
    """Trial (a): is thinking off at ``none``, and does the application's room cover it."""
    most = max(short.thinking, plain.thinking)
    cut = any(m.usage is not None and m.usage.cut_short for m in (short, plain))
    accepted = short.sent[-1].about if short.sent else "?"
    head = (
        f"(a) at none the model accepted '{accepted}'; thinking: {most} tokens "
        f"({short.blocks + plain.blocks} thinking blocks seen); "
        f"a plain tool call took {plain.seconds:.1f} s"
    )
    if cut:
        return f"{head} -> an answer was CUT at the ceiling: raise THINKING_ROOM['none'] above it"
    if most > ROOM_AT_NONE:
        return f"{head} -> above {ROOM_AT_NONE}: raise THINKING_ROOM['none'] to cover {most}"
    if most > 0:
        return f"{head} -> thinking is not fully off, but under {ROOM_AT_NONE}: the room stays"
    return f"{head} -> thinking is really off: THINKING_ROOM['none'] stays"


def answer_b(raised: Measure, control: Measure) -> str:
    """Trial (b): does a level raised from ``none`` between two calls of a turn take effect."""
    if _refused(raised):
        return (
            f"(b) raising none -> medium mid-turn was REFUSED ({raised.told or 'no words'}) "
            "-> not in the plan's table: MID_TURN_RAISE['anthropic'] cannot be 'always'"
        )
    head = (
        f"(b) call 2 raised from none to medium thought {raised.thinking} tokens "
        f"(kept at none: {control.thinking}); cache: {reread(raised.read, control.read)}"
    )
    if raised.thinking > control.thinking:
        return f"{head} -> the raise takes effect: MID_TURN_RAISE['anthropic'] becomes 'always'"
    return f"{head} -> no effect: MID_TURN_RAISE['anthropic'] stays 'when_thinking'"


def answer_c(raised: Measure, control: Measure) -> str:
    """Trial (c): does thinking rise from ``low`` to ``medium`` mid-turn, and what it costs."""
    if _refused(raised):
        return (
            f"(c) raising low -> medium mid-turn was REFUSED ({raised.told or 'no words'}) "
            "-> MID_TURN_RAISE['anthropic'] becomes 'never'"
        )
    again = reread(raised.read, control.read)
    head = (
        f"(c) call 2 raised from low to medium thought {raised.thinking} tokens "
        f"(kept at low: {control.thinking}); cache read {raised.read} against {control.read}"
    )
    if raised.thinking > control.thinking:
        return f"{head} -> thinking rises, as planned; think_more's description says: {again}"
    return (
        f"{head} -> NO RISE seen ({again}): if another run says the same, "
        "MID_TURN_RAISE['anthropic'] becomes 'never'"
    )


def answer_d(first: Measure, grown: Measure) -> str:
    """Trial (d): is the stable head of the tools read from the cache once the list grew."""
    if _refused(grown):
        return f"(d) the call with the grown tool list was REFUSED ({grown.told or 'no words'})"
    head = (
        f"(d) with the tool list grown, call 2 read {grown.read} tokens from the cache "
        f"(call 1 wrote {first.written})"
    )
    if grown.read > 0:
        return f"{head} -> the stable head is read from the cache: the second mark stays"
    if first.written == 0:
        return f"{head} -> the cache was not used at all (a model that has none?): not measurable"
    return (
        f"{head} -> nothing is kept: remove the second mark and ToolDefinition.stable; "
        "tools_open's description keeps 'everything is re-read once'"
    )


def answer_e(first: Measure, same: Measure, grown: Measure) -> str:
    """Trial (e): is a history whose thinking blocks were left out accepted, with the same tools
    and once the tool list grew."""
    thought = (
        f"call 1 thought {first.thinking} tokens, not handed back"
        if _thought(first)
        else "call 1 did NOT think, so nothing was left out: an acceptance proves less"
    )
    if _refused(same):
        return (
            f"(e) {thought}; with the tools unchanged the next call was REFUSED "
            f"({same.told or 'no words'}) -> build 'thinking handed back' before Task 12"
        )
    if _refused(grown):
        return (
            f"(e) {thought}; accepted with the tools unchanged, REFUSED once the tools grew "
            f"({grown.told or 'no words'}) -> an opening takes effect at the next request "
            "(Task 13 reads tools_now once per turn)"
        )
    return f"(e) {thought}; both next calls were accepted -> nothing more is built"


async def _trial_a(probe: Probe, run: str) -> str:
    short = await probe.ask(
        "a",
        "a short answer at none",
        system=f"[{run} a1] {_SYSTEM}",
        messages=[ChatMessage("user", "In one word: the colour of a clear sky at noon?")],
        level="none",
    )
    plain = await probe.ask(
        "a",
        "a plain tool call at none",
        system=_SYSTEM,
        messages=[ChatMessage("user", "Switch on the lamp of the hallway.")],
        level="none",
        tools=[_own(_DEVICE_SET, f"{run} a2")],
    )
    if (line := _not_tried("a", probe, short, plain)) is not None:
        return line
    assert short is not None and plain is not None
    if short.error is not None or plain.error is not None:
        return "(a) not tried: a plain call was refused"
    return answer_a(short, plain)


async def _raise_mid_turn(probe: Probe, run: str, trial: str, start: Effort) -> str:
    """Trials (b) and (c): one first call at ``start`` that reads the lamps, then the second
    call twice over the same history: kept at ``start``, and raised to ``medium``."""
    tools = [_own(_HOUSE_LAMPS, f"{run} {trial}"), _DEVICE_SET]
    system = f"{_SYSTEM} The devices of the house:\n{_filler(CACHED_TOKENS)}"
    said = (
        f"What I noted today:\n{_filler(SPOKEN_TOKENS)}\n\n"
        f"Read the lamps with house_lamps. Then tell me in one short line which lamp to "
        f"switch: {_RULE}."
    )
    first, history = await probe.first_call(
        trial,
        system=system,
        said=said,
        tools=tools,
        level=start,
        expected=ToolCall(f"toolu_trial_{trial}", "house_lamps", "{}"),
        result=_LAMPS,
    )
    raised = control = None
    if first is not None and first.error is None:
        # The level kept comes first: it reads what the first call left in the cache, and
        # the raised call is then compared with it (it can read as much, less, or nothing).
        control = await probe.ask(
            trial,
            f"call 2 kept at {start}",
            system=system,
            messages=history,
            level=start,
            tools=tools,
            may_be_refused=start != "none",
        )
        raised = await probe.ask(
            trial,
            "call 2 raised to medium",
            system=system,
            messages=history,
            level="medium",
            tools=tools,
            may_be_refused=True,
        )
    if (line := _not_tried(trial, probe, first, raised, control)) is not None:
        return line
    assert raised is not None and control is not None
    if _refused(control):
        return f"({trial}) call 2 was REFUSED with the level kept ({control.told or 'no words'})"
    return answer_b(raised, control) if trial == "b" else answer_c(raised, control)


async def _trial_d(probe: Probe, run: str) -> str:
    # The head of the tools is what the cache must keep: the filler is in its first tool.
    head = [
        _own(_HOUSE_LAMPS, f"{run} d", more=f" The devices:\n{_filler(CACHED_TOKENS)}"),
        _DEVICE_SET,
        _TOOLS_OPEN,
    ]
    said = "I want to water the lawn for five minutes. Open the family garden first."
    first, history = await probe.first_call(
        "d",
        system=_SYSTEM,
        said=said,
        tools=[*head, _LAMP_SCENE],
        level="none",
        expected=ToolCall("toolu_trial_d", "tools_open", '{"family": "garden"}'),
        result='{"opened": "garden"}',
    )
    grown = None
    if first is not None and first.error is None:
        grown = await probe.ask(
            "d",
            "call 2, a family added",
            system=_SYSTEM,
            messages=history,
            level="none",
            # The family added comes before the one that was there: all the two lists share is
            # the stable head, so only its own mark can make this call read the cache.
            tools=[*head, _GARDEN_WATER, _LAMP_SCENE],
            may_be_refused=True,
        )
    if (line := _not_tried("d", probe, first, grown)) is not None:
        return line
    assert first is not None and grown is not None
    return answer_d(first, grown)


async def _trial_e(probe: Probe, run: str) -> str:
    tools = [_own(_DEVICE_SET, f"{run} e"), _TOOLS_OPEN]
    said = f"The lamps now: {_LAMPS}. I want this: {_RULE}. Work it out, then do it with the tool."
    first, history = await probe.first_call(
        "e",
        system=_SYSTEM,
        said=said,
        tools=tools,
        level="low",
        expected=ToolCall("toolu_trial_e", "device_set", '{"device": "lamp-3", "state": "off"}'),
        result='{"done": true}',
    )
    same = grown = None
    if first is not None and first.error is None:
        same = await probe.ask(
            "e",
            "call 2 at low, same tools",
            system=_SYSTEM,
            messages=history,
            level="low",
            tools=tools,
            may_be_refused=True,
        )
        grown = await probe.ask(
            "e",
            "call 2 at low, a family added",
            system=_SYSTEM,
            messages=history,
            level="low",
            tools=[*tools, _GARDEN_WATER],
            may_be_refused=True,
        )
    if (line := _not_tried("e", probe, first, same, grown)) is not None:
        return line
    assert first is not None and same is not None and grown is not None
    return answer_e(first, same, grown)


_HEAD: Final = (
    f"{'':3} {'call':30} {'sent about thinking':40} {'s':>5} {'in':>6} {'read':>6} "
    f"{'write':>6} {'out':>5} {'think':>5} {'blk':>3} {'$':>7}  what came"
)


def _came(measure: Measure) -> str:
    if measure.error is not None:
        return f"{measure.error.upper()}: {measure.told}".rstrip(": ")
    parts = [f"call {call.name}" for call in measure.calls]
    if measure.made_up:
        parts.append("no call: one was made up")
    if measure.text and not measure.calls:
        parts.insert(0, f"text ({len(measure.text)} chars)")
    if measure.usage is not None and measure.usage.cut_short:
        parts.append("CUT SHORT")
    return ", ".join(parts) or "nothing"


def row(measure: Measure) -> str:
    """One line of the table: a call and what it measured."""
    sent = " > ".join(
        about if status == 200 else f"{status} {about}"
        for status, about in ((sent.status, sent.about) for sent in measure.sent)
    )
    usage = measure.usage or ChatUsage(0, 0)
    return (
        f"({measure.trial}) {measure.what:30} {sent or '-':40} {measure.seconds:5.1f} "
        f"{usage.input_tokens:6} {usage.cache_read_tokens:6} {usage.cache_write_tokens:6} "
        f"{usage.output_tokens:5} {usage.thinking_tokens:5} {measure.blocks:3} "
        f"{measure.usd:7.4f}  {_came(measure)}"
    )


async def try_model(probe: Probe, name: str, *, run: str, only: str = TRIALS) -> list[str]:
    """Make the trials named in ``only`` on one model; the lines to print: the table of its
    calls, what each trial decides, and what it cost."""
    answers: list[str] = []
    for trial in TRIALS:
        if trial not in only:
            continue
        if trial == "a":
            answers.append(await _trial_a(probe, run))
        elif trial == "b":
            answers.append(await _raise_mid_turn(probe, run, "b", "none"))
        elif trial == "c":
            answers.append(await _raise_mid_turn(probe, run, "c", "low"))
        elif trial == "d":
            answers.append(await _trial_d(probe, run))
        else:
            answers.append(await _trial_e(probe, run))
    return [
        "",
        f"=== {name} ===",
        _HEAD,
        *(row(measure) for measure in probe.measures),
        *answers,
        f"{name}: {probe.calls} calls, {probe.spent:.4f} $",
    ]


# --- the real models ------------------------------------------------------------------------


@dataclass(frozen=True)
class Asked:
    """What the environment asks to try: the provider, its address, the models."""

    provider: str
    base_url: str
    models: tuple[str, ...]
    only: str
    most_usd: Decimal


def asked_by(environ: Mapping[str, str]) -> Asked | str:
    """What ``environ`` asks to try, or why nothing is tried (the reason of the skip). The key
    is not read here."""
    models = tuple(
        name.strip() for name in environ.get("EVAL_MODEL", "").split(",") if name.strip()
    )
    if not models:
        return "set EVAL_MODEL (and EVAL_PROVIDER, EVAL_API_KEY_FILE) to run it"
    provider = environ.get("EVAL_PROVIDER", "openai")
    base_url = environ.get("EVAL_BASE_URL")
    if provider == "anthropic":
        if not environ.get("EVAL_API_KEY") and not environ.get("EVAL_API_KEY_FILE"):
            return "set EVAL_API_KEY_FILE (a file holding the key) to run it"
        base_url = base_url or "https://api.anthropic.com"
    elif not base_url:
        return "set EVAL_BASE_URL, or EVAL_PROVIDER=anthropic, to run it"
    only = "".join(trial for trial in TRIALS if trial in environ.get("EVAL_ONLY", TRIALS).lower())
    return Asked(
        provider,
        base_url,
        models,
        only or TRIALS,
        Decimal(environ.get("EVAL_MOST_USD") or MOST_USD),
    )


def _key() -> str:
    """The key: ``EVAL_API_KEY``, else the content of ``EVAL_API_KEY_FILE``. Never shown."""
    key = os.environ.get("EVAL_API_KEY")
    file = os.environ.get("EVAL_API_KEY_FILE")
    if not key and file:
        key = Path(file).read_text(encoding="utf-8").strip()
        if "=" in key:
            key = key.split("=", 1)[1].strip()
    return key or "not-needed"


def prices_of(provider: str, model: str) -> tuple[Prices, bool]:
    """The prices of ``model`` in the catalog the application ships, and whether they are
    known; a model that is not there is counted at the prices of an unknown one (the highest)."""
    kind = "anthropic" if provider == "anthropic" else "openai"
    info = shipped_catalog().lookup(kind, model)
    return (UNKNOWN_PRICES, False) if info is None else (info.prices, True)


@pytest.fixture
def asked() -> Asked:
    """What is tried, or a skip."""
    found = asked_by(os.environ)
    if isinstance(found, str):
        pytest.skip(found)
    return found


@pytest.mark.live
async def test_what_a_real_model_does_with_thinking_and_the_cache(asked: Asked):
    key = _key()
    run = uuid.uuid4().hex[:10]
    purse = Purse(asked.most_usd)
    unexpected: list[str] = []
    for name in asked.models:
        watch = Watch()
        model: ChatModel
        if asked.provider == "anthropic":
            model = AnthropicChat(base_url=asked.base_url, token=key, model=name, transport=watch)
        else:
            model = OpenAICompatChat(
                base_url=asked.base_url,
                token=key,
                model=name,
                token_limit="max_tokens",
                transport=watch,
            )
        prices, known = prices_of(asked.provider, name)
        probe = Probe(model, prices, purse, watch)
        lines = await try_model(probe, name, run=run, only=asked.only)
        if not known:
            lines.append(f"{name}: its prices are not known, the dollars are the highest there are")
        print("\n".join(lines))
        unexpected += [f"{name} {line}" for line in probe.unexpected]
    print(f"\ntotal: {purse.calls} calls, {purse.spent:.4f} $")
    assert not unexpected, "\n".join(unexpected)


# --- the trial itself, on fakes (pure, run everywhere) --------------------------------------

_PRICES = Prices(Decimal(3), Decimal(15), Decimal("0.3"), Decimal("3.75"))


class _Scripted:
    """A model that answers a first call with a tool call and a second with a line, counts as a
    provider with a cache would, and thinks when asked to. ``refuse`` says which calls it
    refuses, by what they are sent (``lambda **sent: ...``), and with which kind of error."""

    def __init__(self, *, refuse: object = None, kind: ErrorKind = "bad_request") -> None:
        self.calls: list[dict[str, object]] = []
        self._refuse = refuse
        self._kind: ErrorKind = kind

    async def stream(self, **sent: object):
        self.calls.append(sent)
        if callable(self._refuse) and self._refuse(**sent):
            raise ModelCallError(self._kind)
        messages = sent["messages"]
        tools = sent["tools"]
        thinking = sent["thinking"]
        assert isinstance(messages, list) and isinstance(thinking, Thinking)
        thought = 0 if thinking.effort == "none" else 40 if thinking.effort == "low" else 400
        if tools and len(messages) == 1:
            assert isinstance(tools, list)
            yield ToolCall(f"call_{len(self.calls)}", tools[0].name, "{}")
            yield ChatUsage(6000, 30 + thought, cache_write_tokens=5900, thinking_tokens=thought)
        else:
            yield ChatChunk("lamp-3")
            read = 5900 if tools else 0
            yield ChatUsage(6200, 10 + thought, cache_read_tokens=read, thinking_tokens=thought)


async def _tried(model: _Scripted, **options: object) -> tuple[Probe, list[str]]:
    most_calls = options.pop("most_calls", MOST_CALLS)
    most_usd = options.pop("most_usd", MOST_USD)
    assert isinstance(most_calls, int) and isinstance(most_usd, Decimal)
    probe = Probe(model, _PRICES, Purse(most_usd), most_calls=most_calls)
    only = str(options.pop("only", TRIALS))
    return probe, await try_model(probe, "test-model", run="r1", only=only)


async def test_one_run_makes_thirteen_calls_and_answers_the_five_trials():
    model = _Scripted()
    probe, lines = await _tried(model)
    assert len(model.calls) == 13 <= MOST_CALLS
    assert not probe.unexpected
    text = "\n".join(lines)
    assert "=== test-model ===" in lines
    assert sum(line.startswith(f"({trial}) ") for line in lines for trial in TRIALS) == 13 + 5
    assert "(a) at none the model accepted" in text and "thinking is really off" in text
    assert "(b) call 2 raised from none to medium thought 400 tokens" in text
    assert "becomes 'always'" in text
    assert "(c) call 2 raised from low to medium thought 400 tokens (kept at low: 40)" in text
    assert "thinking rises, as planned; think_more's description says: nothing is re-read" in text
    assert "(d) with the tool list grown, call 2 read 5900 tokens" in text
    assert "the second mark stays" in text
    assert "(e) call 1 thought 40 tokens, not handed back; both next calls were accepted" in text
    assert lines[-1] == f"test-model: 13 calls, {probe.spent:.4f} $"
    assert probe.spent == probe.purse.spent > 0


async def test_every_call_is_bounded_and_says_its_level():
    model = _Scripted()
    await _tried(model)
    for sent in model.calls:
        assert sent["max_output_tokens"] == ANSWER_TOKENS
        thinking = sent["thinking"]
        assert isinstance(thinking, Thinking) and thinking.room == TRIAL_ROOM[thinking.effort]
    levels = [sent["thinking"].effort for sent in model.calls]  # pyright: ignore
    assert levels == [
        *("none", "none"),
        *("none", "none", "medium"),
        *("low", "low", "medium"),
        *("none", "none"),
        *("low", "low", "low"),
    ]


async def test_the_exchanges_share_no_cache_and_the_cached_part_is_long_enough():
    model = _Scripted()
    await _tried(model)
    # What a provider's cache reads first (the first tool, else the system text) starts with
    # words no other exchange has; a second call starts as its first call did.
    starts: list[str] = []
    for sent in model.calls:
        tools = sent["tools"]
        assert isinstance(tools, list | tuple)
        starts.append(tools[0].description[:12] if tools else str(sent["system"])[:12])
    assert all(start.startswith("[r1 ") for start in starts)
    assert len(set(starts)) == 6
    # (b), (c): the system text holds the filler; (d): the first tool does.
    b_first, d_first = model.calls[2], model.calls[8]
    assert len(str(b_first["system"])) >= CACHED_TOKENS * 4
    d_tools = d_first["tools"]
    assert isinstance(d_tools, list)
    assert len(d_tools[0].description) >= CACHED_TOKENS * 4
    # (d): the stable tools come first; the family added comes right after them, before the
    # one that was there, so that the two lists share their stable head and nothing more.
    grown = model.calls[9]["tools"]
    assert isinstance(grown, list)
    assert [tool.stable for tool in grown] == [True, True, True, False, False]
    assert [tool.name for tool in grown][:3] == [tool.name for tool in d_tools][:3]
    assert [tool.name for tool in grown][3:] == ["garden_water", d_tools[3].name]
    # The history of a second call: the words, the calls of the first answer, their results;
    # the level kept is asked before the raised one, over the same history.
    assert model.calls[3]["messages"] == model.calls[4]["messages"]
    history = model.calls[3]["messages"]
    assert isinstance(history, list)
    assert [type(item) for item in history] == [ChatMessage, AssistantToolCalls, ToolResult]


async def test_a_model_that_makes_no_call_is_given_one_and_the_row_says_so():
    class Talks(_Scripted):
        async def stream(self, **sent: object):
            self.calls.append(sent)
            yield ChatChunk("I would rather talk.")
            yield ChatUsage(100, 10)

    model = Talks()
    probe, lines = await _tried(model, only="e")
    assert len(model.calls) == 3
    history = model.calls[1]["messages"]
    assert isinstance(history, list)
    made_up = history[1]
    assert isinstance(made_up, AssistantToolCalls) and made_up.calls[0].name == "device_set"
    assert history[2] == ToolResult("toolu_trial_e", "device_set", '{"done": true}')
    assert "no call: one was made up" in lines[3]
    assert "call 1 did NOT think" in lines[-2]
    assert not probe.unexpected


async def test_the_cap_of_calls_stops_the_run_and_the_trials_left_say_so():
    model = _Scripted()
    probe, lines = await _tried(model, most_calls=4)
    assert len(model.calls) == 4
    assert "(b) not tried: the cap of 4 calls is reached" in lines
    assert "(e) not tried: the cap of 4 calls is reached" in lines
    assert not probe.unexpected


async def test_the_cap_of_dollars_stops_the_run():
    model = _Scripted()
    probe, lines = await _tried(model, most_usd=Decimal("0.03"))
    # The fake counts some 6 000 tokens a call: the second call passes the cap.
    assert len(model.calls) == 2
    assert probe.purse.spent >= Decimal("0.03")
    assert "(b) not tried: the cap of 0.03 $ is reached" in lines
    assert "(e) not tried: the cap of 0.03 $ is reached" in lines


async def test_a_refused_second_call_is_an_outcome_not_a_failure():
    def thinks_after_a_call(**sent: object) -> bool:
        messages, thinking = sent["messages"], sent["thinking"]
        assert isinstance(messages, list) and isinstance(thinking, Thinking)
        return len(messages) > 1 and thinking.effort != "none"

    probe, lines = await _tried(_Scripted(refuse=thinks_after_a_call))
    text = "\n".join(lines)
    assert not probe.unexpected
    assert "(b) raising none -> medium mid-turn was REFUSED" in text
    assert "(c) call 2 was REFUSED with the level kept" in text
    assert "with the tools unchanged the next call was REFUSED" in text
    assert "build 'thinking handed back' before Task 12" in text
    assert "BAD_REQUEST" in text


async def test_a_refusal_only_once_the_tools_grew_says_what_task_13_does():
    def grew_while_thinking(**sent: object) -> bool:
        tools, thinking = sent["tools"], sent["thinking"]
        assert isinstance(tools, list) and isinstance(thinking, Thinking)
        return thinking.effort == "low" and any(tool.name == "garden_water" for tool in tools)

    probe, lines = await _tried(_Scripted(refuse=grew_while_thinking), only="e")
    assert not probe.unexpected
    assert "REFUSED once the tools grew" in lines[-2]
    assert "an opening takes effect at the next request" in lines[-2]


async def test_a_refused_key_is_unexpected_and_nothing_more_is_asked():
    model = _Scripted(refuse=lambda **_: True, kind="auth")
    probe, lines = await _tried(model)
    assert len(model.calls) == 1
    assert probe.unexpected == ["(a) a short answer at none: auth"]
    assert "(a) not tried: the key was refused" in lines
    assert "(e) not tried: the key was refused" in lines


async def test_a_first_plain_call_refused_is_unexpected():
    probe, lines = await _tried(_Scripted(refuse=lambda **_: True), only="d")
    assert probe.unexpected == ["(d) call 1 at none: bad_request"]
    assert "(d) not tried: call 1 at none failed (bad_request)" not in lines
    assert any(line.startswith("(d) not tried") for line in lines)


def _measured(
    *,
    thinking: int = 0,
    read: int = 0,
    written: int = 0,
    blocks: int = 0,
    chars: int = 0,
    error: ErrorKind | None = None,
    cut: bool = False,
    told: str = "",
) -> Measure:
    usage = ChatUsage(
        100,
        20 + thinking,
        cache_read_tokens=read,
        cache_write_tokens=written,
        cut_short=cut,
        thinking_tokens=thinking,
    )
    sent = (Sent(400, "adaptive+low", told),) if told else (Sent(200, "disabled"),)
    return Measure(
        "x",
        "a call",
        1.25,
        None if error else usage,
        "",
        (),
        error,
        sent,
        blocks,
        chars,
        Decimal(0),
    )


def test_what_was_re_read_is_told_from_the_cache_read():
    assert reread(6800, 6800) == "nothing is re-read"
    assert reread(7400, 6800) == "nothing is re-read"
    assert reread(5900, 6800) == "the conversation is re-read once"
    assert reread(0, 6800) == "everything is re-read once"
    assert "not measurable" in reread(0, 0)


def test_how_much_a_call_thought_is_read_from_what_the_provider_gives():
    assert _measured(thinking=300, blocks=1, chars=90).thinking == 300
    # No count from the provider: the text of its thinking, three characters a token.
    assert _measured(blocks=1, chars=91).thinking == 31
    # The text hidden too: the blocks are still thinking.
    assert _measured(blocks=2).thinking == 2
    assert _measured().thinking == 0


def test_trial_a_says_whether_the_room_at_none_is_enough():
    off = answer_a(_measured(), _measured())
    assert "accepted 'disabled'" in off and "really off" in off and "took 1.2 s" in off
    assert "not fully off" in answer_a(_measured(thinking=200), _measured())
    assert "raise THINKING_ROOM['none'] to cover 1500" in answer_a(
        _measured(), _measured(thinking=1500)
    )
    assert "CUT at the ceiling" in answer_a(_measured(thinking=2000, cut=True), _measured())


def test_trials_b_and_c_say_what_becomes_of_the_mid_turn_raise():
    kept = _measured(read=6800)
    assert "stays 'when_thinking'" in answer_b(_measured(read=6800), kept)
    assert "becomes 'always'" in answer_b(_measured(thinking=300, read=5900), kept)
    assert "the conversation is re-read once" in answer_b(_measured(thinking=300, read=5900), kept)
    # A model whose usage does not count thinking, but whose stream holds a thinking block.
    assert "becomes 'always'" in answer_b(_measured(blocks=1), kept)
    # A model that thinks as much with the level kept (it cannot switch off): no effect seen.
    always = _measured(thinking=300, read=6800)
    assert "stays 'when_thinking'" in answer_b(_measured(thinking=300, read=6800), always)
    refused = _measured(error="bad_request", told="thinking may not change")
    assert "cannot be 'always'" in answer_b(refused, kept)
    assert "thinking may not change" in answer_b(refused, kept)

    low = _measured(thinking=40, read=6800)
    rises = answer_c(_measured(thinking=500, read=0), low)
    assert "thinking rises, as planned" in rises and "everything is re-read once" in rises
    assert "NO RISE seen" in answer_c(_measured(thinking=40, read=6800), low)
    assert "becomes 'never'" in answer_c(refused, low)


def test_trial_d_says_whether_the_second_mark_stays():
    first = _measured(written=6000)
    assert "the second mark stays" in answer_d(first, _measured(read=5200))
    assert "remove the second mark and ToolDefinition.stable" in answer_d(first, _measured())
    assert "not measurable" in answer_d(_measured(), _measured())
    assert "REFUSED" in answer_d(first, _measured(error="bad_request"))


def test_trial_e_says_whether_thinking_must_be_handed_back():
    thought, fine = _measured(thinking=120), _measured()
    refused = _measured(error="bad_request", told="expected thinking")
    assert "nothing more is built" in answer_e(thought, fine, fine)
    assert "call 1 thought 120 tokens" in answer_e(thought, fine, fine)
    assert "proves less" in answer_e(_measured(), fine, fine)
    assert "before Task 12" in answer_e(thought, refused, refused)
    assert "(expected thinking)" in answer_e(thought, refused, fine)
    assert "at the next request" in answer_e(thought, fine, refused)


def test_a_row_shows_the_requests_the_tokens_and_the_dollars():
    measure = Measure(
        "c",
        "call 2 raised to medium",
        2.345,
        ChatUsage(7000, 450, cache_read_tokens=5900, cache_write_tokens=1100, thinking_tokens=400),
        "lamp-3",
        (),
        None,
        (Sent(400, "adaptive+medium", "no"), Sent(200, "enabled(3072)")),
        1,
        0,
        Decimal("0.0123"),
    )
    line = row(measure)
    assert line.startswith("(c) call 2 raised to medium")
    assert "400 adaptive+medium > enabled(3072)" in line
    assert line.split()[-10:-4] == ["7000", "5900", "1100", "450", "400", "1"]
    assert line.endswith("0.0123  text (6 chars)")
    assert len(_HEAD.split("what came")[0]) == len(line.split("text (6")[0])


def test_what_a_request_says_about_thinking_is_read_from_its_body():
    def said(**body: object) -> str:
        return said_about_thinking(json.dumps(body).encode())

    assert said(model="m") == "nothing"
    assert said(thinking={"type": "disabled"}) == "disabled"
    assert said(thinking={"type": "adaptive"}, output_config={"effort": "medium"}) == (
        "adaptive+medium"
    )
    assert said(thinking={"type": "enabled", "budget_tokens": 2048}) == "enabled(2048)"
    assert said(output_config={"effort": "low"}) == "low"
    assert said(reasoning_effort="minimal") == "effort minimal"
    assert said_about_thinking(b"not json") == "?"


def test_the_words_of_a_refusal_are_one_short_line():
    body = json.dumps({"type": "error", "error": {"type": "x", "message": "a\n  b " + "c" * 300}})
    words = refusal_words(body.encode())
    assert words.startswith("a b ccc") and len(words) == 160
    assert refusal_words(json.dumps({"error": "plain words"}).encode()) == "plain words"
    assert refusal_words(b"<html>") == "" and refusal_words(b"{}") == ""


def test_thinking_is_seen_in_a_stream_whatever_its_usage_says():
    assert thinking_seen(anthropic_sse(["hello"])) == (0, 0)
    assert thinking_seen(anthropic_sse(["hello"], thinking=["let me ", "see"])) == (1, 10)
    assert thinking_seen(b"data: [DONE]\n\ndata: {broken\n\n") == (0, 0)


class _Relay(httpx2.AsyncBaseTransport):
    """A provider that answers each request with the next of ``answers`` (a status and a body),
    and keeps the headers it was sent."""

    def __init__(self, *answers: tuple[int, bytes]) -> None:
        self._answers = list(answers)
        self.headers: list[httpx2.Headers] = []

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        self.headers.append(request.headers)
        status, body = self._answers.pop(0)
        kind = "text/event-stream" if status == 200 else "application/json"
        return httpx2.Response(status, headers={"content-type": kind}, content=body)


async def test_the_watch_keeps_what_the_real_adapter_sent_and_what_came_back():
    """The whole way with the adapter the application uses, on a fake provider: a model that
    cannot switch its thinking off refuses, is asked again, thinks and calls a tool."""
    forget_what_anthropic_models_want()
    refusal = {
        "type": "error",
        "error": {
            "type": "invalid_request_error",
            "message": 'thinking.type: use {"type": "between_tools"} for this model',
        },
    }
    answer = anthropic_sse(
        [],
        tool_calls=[ScriptedToolCall("device_set", ('{"device": "lamp-1", ', '"state": "on"}'))],
        thinking=["hm"],
        usage=(900, 60),
        cache=(700, 150),
        thinking_tokens=25,
    )
    relay = _Relay((400, json.dumps(refusal).encode()), (200, answer))
    watch = Watch(relay)
    model = AnthropicChat(
        base_url="http://provider.test", token="a-test-token", model="m", transport=watch
    )
    probe = Probe(model, _PRICES, Purse(MOST_USD), watch)
    try:
        measure = await probe.ask(
            "a",
            "a plain tool call at none",
            system=_SYSTEM,
            messages=[ChatMessage("user", "Switch on the lamp of the hallway.")],
            level="none",
            tools=[_DEVICE_SET],
        )
    finally:
        forget_what_anthropic_models_want()
    assert measure is not None and measure.error is None
    assert measure.sent == (
        Sent(400, "disabled", 'thinking.type: use {"type": "between_tools"} for this model'),
        Sent(200, "between_tools+low"),
    )
    assert [call.name for call in measure.calls] == ["device_set"]
    assert (measure.blocks, measure.thought_chars, measure.thinking) == (1, 2, 25)
    assert measure.usage == ChatUsage(
        1750, 60, cache_read_tokens=700, cache_write_tokens=150, thinking_tokens=25
    )
    # 900 plain at 3 $, 700 read at 0.3 $, 150 written at 3.75 $, 60 out at 15 $, per million.
    assert measure.usd == Decimal("0.0043725") == probe.purse.spent
    assert all(headers["accept-encoding"] == "identity" for headers in relay.headers)
    assert "400 disabled > between_tools+low" in row(measure)
    # Nothing is left for the next call.
    assert watch.take() == ((), 0, 0)


async def test_a_refusal_the_adapter_cannot_get_round_is_shown_with_its_words():
    forget_what_anthropic_models_want()
    refusal = {"type": "error", "error": {"type": "x", "message": "messages: thinking expected"}}
    relay = _Relay(*[(400, json.dumps(refusal).encode())] * 3)
    watch = Watch(relay)
    model = AnthropicChat(
        base_url="http://provider.test", token="a-test-token", model="m", transport=watch
    )
    probe = Probe(model, _PRICES, Purse(MOST_USD), watch)
    try:
        measure = await probe.ask(
            "e",
            "call 2 at low, same tools",
            system=_SYSTEM,
            messages=[ChatMessage("user", "hello")],
            level="low",
            tools=[_DEVICE_SET],
            may_be_refused=True,
        )
    finally:
        forget_what_anthropic_models_want()
    assert measure is not None and measure.error == "bad_request" and not probe.unexpected
    assert [sent.about for sent in measure.sent] == ["adaptive+low", "enabled(2048)", "nothing"]
    assert measure.told == "messages: thinking expected"
    assert "BAD_REQUEST: messages: thinking expected" in row(measure)
    assert measure.usd == 0


def test_what_is_tried_is_read_from_the_environment_and_nothing_without_it():
    reason = asked_by({})
    assert isinstance(reason, str) and "EVAL_MODEL" in reason
    # A hosted provider with no key is not asked: the call would only be refused.
    reason = asked_by({"EVAL_PROVIDER": "anthropic", "EVAL_MODEL": "m"})
    assert isinstance(reason, str) and "EVAL_API_KEY_FILE" in reason
    reason = asked_by({"EVAL_MODEL": "m"})
    assert isinstance(reason, str) and "EVAL_BASE_URL" in reason
    found = asked_by(
        {
            "EVAL_PROVIDER": "anthropic",
            "EVAL_MODEL": " medium-model, small-model ,",
            "EVAL_API_KEY_FILE": "a-file-that-is-not-read",
            "EVAL_ONLY": "DB",
            "EVAL_MOST_USD": "0.25",
        }
    )
    assert found == Asked(
        "anthropic",
        "https://api.anthropic.com",
        ("medium-model", "small-model"),
        "bd",
        Decimal("0.25"),
    )
    home = asked_by({"EVAL_MODEL": "m", "EVAL_BASE_URL": "http://localhost:11434/v1"})
    assert home == Asked("openai", "http://localhost:11434/v1", ("m",), TRIALS, MOST_USD)


def test_the_prices_come_from_the_shipped_catalog():
    known = next(iter(shipped_catalog().entries["anthropic"]))
    prices, found = prices_of("anthropic", known)
    assert found and prices.output > 0
    assert prices_of("anthropic", "a-model-nobody-knows") == (UNKNOWN_PRICES, False)


def test_the_filler_is_long_enough_and_the_same_each_time():
    assert len(_filler(CACHED_TOKENS)) >= CACHED_TOKENS * 4
    assert _filler(200) == _filler(200)
    assert _filler(CACHED_TOKENS).startswith(_filler(200))
