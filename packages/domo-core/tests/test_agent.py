"""The turn: what the model streams, as events (no database, no web)."""

import asyncio
from typing import get_args

import pytest
from domo_core.chat.agent import (
    MAX_MORE_ROOM,
    MORE_ANSWER_FACTOR,
    MORE_ROOM_FACTOR,
    MORE_THINKING_FACTOR,
    ActionRecord,
    TextDelta,
    TurnDone,
    TurnFailed,
    run_turn,
)
from domo_core.llm.types import (
    ChatMessage,
    ChatUsage,
    ErrorKind,
    Thinking,
    ToolCall,
    ToolDefinition,
)
from fakes import DEFAULT_USAGE, FakeChatModel, FixedModels


def u(content: str) -> ChatMessage:
    return ChatMessage("user", content)


async def collect(model, **overrides):
    arguments = {
        "models": FixedModels(model),
        "system_prompt": "S",
        "history": [u("hi")],
        "max_output_tokens": 32,
    } | overrides
    return [event async for event in run_turn(**arguments)]


async def test_run_turn_yields_deltas_then_done():
    events = await collect(FakeChatModel(["Hel", "lo"]))
    assert events[:2] == [TextDelta("Hel"), TextDelta("lo")] and isinstance(events[2], TurnDone)
    assert len(events) == 3


async def test_run_turn_reports_failure_after_partial_text():
    model = FakeChatModel(["Hel", "lo"], fail_after=1, error_kind="upstream")
    assert await collect(model) == [TextDelta("Hel"), TurnFailed("upstream", "Hel")]


async def test_run_turn_reports_failure_before_any_text():
    model = FakeChatModel(["Hel"], fail_after=0, error_kind="auth")
    assert await collect(model) == [TurnFailed("auth", "")]


@pytest.mark.parametrize("kind", get_args(ErrorKind))
async def test_run_turn_keeps_the_kind_of_the_error(kind):
    model = FakeChatModel(["a", "b"], fail_after=2, error_kind=kind)
    assert await collect(model) == [TextDelta("a"), TextDelta("b"), TurnFailed(kind, "ab")]


async def test_run_turn_hands_over_the_usage_the_provider_reported():
    events = await collect(FakeChatModel(["x"], usage=ChatUsage(11, 7)))
    assert events[-1] == TurnDone(ChatUsage(11, 7))
    assert (await collect(FakeChatModel(["x"])))[-1] == TurnDone(DEFAULT_USAGE)


async def test_run_turn_done_has_no_usage_when_the_provider_reports_none():
    events = await collect(FakeChatModel(["x"], usage=None))
    assert events == [TextDelta("x"), TurnDone(None)]


async def test_run_turn_does_not_yield_empty_deltas():
    events = await collect(FakeChatModel(["", "a", ""]))
    assert events[:-1] == [TextDelta("a")]


async def test_run_turn_asks_the_model_with_the_prompt_the_history_and_the_limit():
    model = FakeChatModel(["x"])
    history = [u("one"), ChatMessage("assistant", "two"), u("three")]
    await collect(model, system_prompt="Be the assistant", history=history, max_output_tokens=77)
    assert [call.system for call in model.calls] == ["Be the assistant"]
    assert [call.messages for call in model.calls] == [history]
    assert [call.max_output_tokens for call in model.calls] == [77]


async def test_run_turn_closes_the_upstream_when_the_consumer_stops_early():
    model = FakeChatModel(["a", "b", "c"])
    events = run_turn(
        models=FixedModels(model), system_prompt="S", history=[u("hi")], max_output_tokens=32
    )
    assert await anext(events) == TextDelta("a")
    assert model.closed == 0
    await events.aclose()
    assert (model.started, model.closed) == (1, 1)


async def test_run_turn_closes_the_upstream_when_cancelled():
    model = FakeChatModel(["a", "b"], delay_s=60)  # waits a minute after its first chunk
    first_seen = asyncio.Event()
    seen: list[object] = []

    async def consume() -> None:
        async for event in run_turn(
            models=FixedModels(model), system_prompt="S", history=[u("hi")], max_output_tokens=32
        ):
            seen.append(event)
            first_seen.set()

    task = asyncio.create_task(consume())
    await asyncio.wait_for(first_seen.wait(), 5)
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert seen == [TextDelta("a")]
    assert (model.started, model.closed) == (1, 1)


async def test_run_turn_closes_the_upstream_after_a_failure():
    model = FakeChatModel(["a"], fail_after=1, error_kind="rate_limited")
    assert await collect(model) == [TextDelta("a"), TurnFailed("rate_limited", "a")]
    assert (model.started, model.closed) == (1, 1)


async def test_run_turn_closes_the_upstream_after_the_last_event():
    model = FakeChatModel(["a"])
    assert isinstance((await collect(model))[-1], TurnDone)
    assert (model.started, model.closed) == (1, 1)


# --- an answer cut by the token limit --------------------------------------------------------

CUT = ChatUsage(10, 32, cut_short=True)


async def test_with_no_level_given_the_old_rule_stands():
    """In the owner's trial of 0.7.5, the model spent its 2048 tokens on a call it could not
    finish: the call was dropped, nothing was said, and the reply was kept empty as if it were an
    answer. A caller that says nothing about thinking (the review of the memory) keeps that
    rule: the same round is asked again with four times the room, twice at most."""
    model = FakeChatModel([], usage=CUT)
    events = await collect(model)
    assert [call.thinking for call in model.calls] == [None, None, None]
    assert [call.max_output_tokens for call in model.calls] == [
        32,
        32 * MORE_ROOM_FACTOR,
        32 * MORE_ROOM_FACTOR**2,
    ]
    assert len(model.calls) == MAX_MORE_ROOM + 1
    # More room did not help: the turn ends, and says that it was cut short.
    [done] = events
    assert isinstance(done, TurnDone) and done.cut_short


async def test_an_answer_cut_after_some_words_is_not_asked_again():
    """What was said was shown already: asking again would say it twice."""
    model = FakeChatModel(["I will "], usage=CUT)
    events = await collect(model)
    assert len(model.calls) == 1
    assert events[0] == TextDelta("I will ")
    assert isinstance(events[-1], TurnDone) and events[-1].cut_short


async def test_an_answer_that_ended_by_itself_is_not_cut_short():
    events = await collect(FakeChatModel(["Hello"]))
    assert isinstance(events[-1], TurnDone) and not events[-1].cut_short


# --- what the person writes while the turn runs (spec 11.3) ------------------------------------


async def test_between_two_rounds_what_they_wrote_is_read_as_their_words():
    from domo_core.chat.agent import KEPT_MARKER, ActionRecord
    from domo_core.llm.types import ToolCall, ToolDefinition

    tool = ToolDefinition("rename", "Rename.", {"type": "object", "properties": {}})
    model = FakeChatModel(tool_script=[ToolCall("c1", "rename", "{}"), "Stopped."])
    asked: list[int] = []

    async def handle(call: ToolCall, *, over_limit: bool = False) -> ActionRecord:
        return ActionRecord("rename", "test.rename", "done", None, {"status": "done"}, {})

    async def between_rounds() -> list[str]:
        asked.append(len(model.calls))
        return ["no, stop", "really"]

    events = await collect(
        model, tools=(tool,), handle_tool_call=handle, between_rounds=between_rounds
    )
    assert isinstance(events[-1], TurnDone)
    # Asked once: after the round of calls, before the model is asked again.
    assert asked == [1]
    last = model.calls[1].messages[-1]
    assert isinstance(last, ChatMessage) and last.role == "user"
    assert last.content.startswith(KEPT_MARKER)
    assert last.content.index("no, stop") < last.content.index("really")


async def test_nothing_written_meanwhile_adds_nothing():
    from domo_core.chat.agent import ActionRecord
    from domo_core.llm.types import ToolCall, ToolDefinition, ToolResult

    tool = ToolDefinition("rename", "Rename.", {"type": "object", "properties": {}})
    model = FakeChatModel(tool_script=[ToolCall("c1", "rename", "{}"), "Done."])

    async def handle(call: ToolCall, *, over_limit: bool = False) -> ActionRecord:
        return ActionRecord("rename", "test.rename", "done", None, {"status": "done"}, {})

    async def between_rounds() -> list[str]:
        return []

    await collect(model, tools=(tool,), handle_tool_call=handle, between_rounds=between_rounds)
    assert isinstance(model.calls[1].messages[-1], ToolResult)


# --- how much each call thinks ---------------------------------------------------------------

NOTE = ToolDefinition("note", "Note something.", {"type": "object", "properties": {}})


class Levels:
    """What ``run_turn`` is given as ``thinking``: the level of each call, in turn (the last
    one from then on), and how many times it was asked."""

    def __init__(self, *levels: Thinking | None) -> None:
        self._levels = list(levels)
        self.asked = 0

    def __call__(self) -> Thinking | None:
        self.asked += 1
        return self._levels[min(self.asked, len(self._levels)) - 1]


async def _noted(call: ToolCall, *, over_limit: bool = False) -> ActionRecord:
    return ActionRecord("note", "test.note", "done", None, {"status": "done"}, {})


async def test_each_call_is_given_the_level_of_its_moment():
    """The level is asked before each call, so that what he raised during the turn holds from
    his next step."""
    model = FakeChatModel(tool_script=[ToolCall("c1", "note", "{}"), "Done."])
    levels = Levels(Thinking("none", 1024), Thinking("medium", 8192))
    events = await collect(model, tools=[NOTE], handle_tool_call=_noted, thinking=levels)
    assert isinstance(events[-1], TurnDone) and not events[-1].cut_short
    assert [call.thinking for call in model.calls] == [
        Thinking("none", 1024),
        Thinking("medium", 8192),
    ]
    assert levels.asked == 2
    # The answer's room is its own: the thinking's is beside it.
    assert [call.max_output_tokens for call in model.calls] == [32, 32]


async def test_an_answer_that_was_all_thinking_is_asked_again_once_with_more_room(caplog):
    """The owner's trial of 2026-11-27 lost 22 s then 98 s to an answer thrown away twice. A
    call that was given a level is asked again once, at the same level, with twice the answer's
    room and four times the thinking's, and the model gets a lesson."""
    all_thinking = ChatUsage(10, 3072, cut_short=True, thinking_tokens=3072)

    class ThinksThenAnswers(FakeChatModel):
        async def stream(self, **kwargs):
            first = not self.calls
            async for item in super().stream(**kwargs):
                if isinstance(item, ChatUsage):
                    yield all_thinking if first else DEFAULT_USAGE
                elif not first:
                    yield item

    model = ThinksThenAnswers(["Hello"])
    noted: list[str] = []
    with caplog.at_level("WARNING", logger="domo_core.chat.agent"):
        events = await collect(
            model,
            max_output_tokens=2048,
            thinking=lambda: Thinking("none", 1024),
            on_all_thinking=lambda: noted.append("all thinking"),
        )
    assert events[0] == TextDelta("Hello")
    assert isinstance(events[-1], TurnDone) and not events[-1].cut_short
    assert [call.max_output_tokens for call in model.calls] == [2048, 2048 * MORE_ANSWER_FACTOR]
    assert model.calls[1].max_output_tokens == 4096
    assert [call.thinking for call in model.calls] == [
        Thinking("none", 1024),
        Thinking("none", 1024 * MORE_THINKING_FACTOR),
    ]
    assert noted == ["all thinking"]
    # The log gives both rooms and the thinking tokens of that call, and no word of anyone's.
    [line] = [record.getMessage() for record in caplog.records]
    assert "3072 tokens of thinking" in line and "4096 tokens for the answer" in line
    assert "4096 for the thinking" in line and "level none" in line


async def test_cut_twice_the_turn_ends_cut_short():
    model = FakeChatModel([], usage=ChatUsage(10, 32, cut_short=True, thinking_tokens=32))
    noted: list[str] = []
    events = await collect(
        model,
        thinking=lambda: Thinking("low", 2048),
        on_all_thinking=lambda: noted.append("all thinking"),
    )
    # One retry, not two: then the turn says it was cut short, as before.
    assert len(model.calls) == 2
    assert [call.thinking for call in model.calls] == [
        Thinking("low", 2048),
        Thinking("low", 8192),
    ]
    [done] = events
    assert isinstance(done, TurnDone) and done.cut_short
    assert noted == ["all thinking"]


async def test_an_answer_cut_after_some_words_is_not_asked_again_at_a_level_either():
    model = FakeChatModel(["I will "], usage=CUT)
    noted: list[str] = []
    events = await collect(
        model, thinking=lambda: Thinking("high", 16384), on_all_thinking=lambda: noted.append("x")
    )
    assert len(model.calls) == 1 and noted == []
    assert isinstance(events[-1], TurnDone) and events[-1].cut_short


async def test_without_a_level_the_model_is_not_given_the_argument():
    """A model that knows no such argument is called as before: with no ``thinking``, and with
    one that gives nothing."""

    class KnowsNoThinking:
        def __init__(self) -> None:
            self.calls = 0

        async def stream(
            self, *, system, messages, max_output_tokens, tools=(), tool_choice="auto"
        ):
            self.calls += 1
            yield DEFAULT_USAGE

    model = KnowsNoThinking()
    events = await collect(model)
    assert events == [TurnDone(DEFAULT_USAGE)]
    events = await collect(model, thinking=lambda: None)
    assert events == [TurnDone(DEFAULT_USAGE)]
    assert model.calls == 2


async def test_a_level_but_no_thinking_counted_follows_the_old_rule():
    """A call given a level that did not think (the provider counted no thinking token, or
    reports none) and was cut with nothing said was writing a long answer: asked again twice
    with four times the room, its thinking's room unchanged, and no lesson about the model."""
    model = FakeChatModel([], usage=CUT)
    noted: list[str] = []
    events = await collect(
        model,
        thinking=lambda: Thinking("none", 1024),
        on_all_thinking=lambda: noted.append("all thinking"),
    )
    assert [call.max_output_tokens for call in model.calls] == [32, 128, 512]
    assert [call.thinking for call in model.calls] == [Thinking("none", 1024)] * 3
    [done] = events
    assert isinstance(done, TurnDone) and done.cut_short
    assert noted == []
