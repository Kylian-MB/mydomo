"""The hook at the end of an answer (``run_turn``'s ``before_done``): asked with the answer
that would end the turn; when it gives a message (twice in a turn at most), the turn is handed
back to the model with it, and the answer handed back stands until something of the next gets
out (no database, no web)."""

from collections.abc import AsyncGenerator, Sequence

from domo_core.chat.agent import (
    ActionRecord,
    ActionTaken,
    AskedAgain,
    TextDelta,
    TurnDone,
    TurnFailed,
    run_turn,
)
from domo_core.llm.types import (
    ChatChunk,
    ChatMessage,
    ChatModel,
    ChatUsage,
    HistoryItem,
    ModelCallError,
    Thinking,
    ToolCall,
    ToolChoice,
    ToolDefinition,
)
from fakes import DEFAULT_USAGE, FakeChatModel, FixedModels

TOOLS = (ToolDefinition("switch", "Switch a thing.", {"type": "object", "properties": {}}),)
CUT = ChatUsage(10, 32, cut_short=True)
GAP = "[the system] nothing was done"
TWICE = ChatUsage(DEFAULT_USAGE.input_tokens * 2, DEFAULT_USAGE.output_tokens * 2)

type Item = str | ToolCall | ChatUsage | ModelCallError


class Answers:
    """A model whose each call streams the next list of items: texts, calls, a usage, or an
    error it raises there. Once used up, a call streams nothing but the usage."""

    def __init__(self, *answers: Sequence[Item]) -> None:
        self._answers = list(answers)
        self.calls: list[list[HistoryItem]] = []
        self.tools: list[tuple[ToolDefinition, ...]] = []
        self.choices: list[ToolChoice] = []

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
        self.calls.append(list(messages))
        self.tools.append(tuple(tools))
        self.choices.append(tool_choice)
        items = self._answers.pop(0) if self._answers else ()
        counted = False
        for item in items:
            if isinstance(item, ModelCallError):
                raise item
            if isinstance(item, str):
                yield ChatChunk(item)
            else:
                counted = counted or isinstance(item, ChatUsage)
                yield item
        if not counted:
            yield DEFAULT_USAGE


class Hook:
    """``before_done``: notes what it is asked, and gives ``says`` (the same every time)."""

    def __init__(self, says: str | None = GAP) -> None:
        self.asked: list[str] = []
        # Whether he could act in the answer that follows, as each question told it.
        self.may_act: list[bool] = []
        self._says = says

    async def __call__(self, answer: str, may_act: bool) -> str | None:
        self.asked.append(answer)
        self.may_act.append(may_act)
        return self._says


class Sequenced(Hook):
    """``before_done`` giving each of ``says`` in turn (``None`` once they are used up)."""

    def __init__(self, *says: str | None) -> None:
        super().__init__()
        self._next = list(says)

    async def __call__(self, answer: str, may_act: bool) -> str | None:
        await super().__call__(answer, may_act)
        return self._next.pop(0) if self._next else None


class OnceOnly(FixedModels):
    """The models of a turn whose key reaches its limit after the first call."""

    def __init__(self, model: ChatModel) -> None:
        super().__init__(model)
        self.asked = 0

    async def conversation(self) -> ChatModel:
        self.asked += 1
        if self.asked > 1:
            raise ModelCallError("limit_reached")
        return self.model


async def done(call: ToolCall, *, over_limit: bool = False) -> ActionRecord:
    return ActionRecord(
        tool_name=call.name,
        action_type="made.house",
        status="done",
        confirmation_id=None,
        model_result={"status": "done"},
        card={"key": "action.card.done", "params": {}},
    )


async def collect(model, **overrides):
    arguments = {
        "models": FixedModels(model),
        "system_prompt": "S",
        "history": [ChatMessage("user", "switch the desk on")],
        "max_output_tokens": 32,
    } | overrides
    return [event async for event in run_turn(**arguments)]


async def test_before_done_is_asked_with_the_answer_and_its_message_is_sent_back_after_it():
    model, hook = Answers(["It is ", "on."], ["I had not done it."]), Sequenced(GAP)
    events = await collect(model, before_done=hook)
    assert events == [
        TextDelta("It is "),
        TextDelta("on."),
        AskedAgain(),
        TextDelta("I had not done it."),
        TurnDone(TWICE),
    ]
    # The answer that replaced it is asked about in its turn.
    assert hook.asked == ["It is on.", "I had not done it."]
    # The second call reads the first answer, then the message, after the conversation.
    assert model.calls[1] == [
        ChatMessage("user", "switch the desk on"),
        ChatMessage("assistant", "It is on."),
        ChatMessage("user", GAP),
    ]


async def test_it_hands_back_twice_per_turn_at_most():
    model = Answers(["It is on."], ["It is on, really."], ["I had not."], ["Never asked for."])
    hook = Hook()
    events = await collect(model, before_done=hook)
    # The answer that replaced the first is asked about too, and handed back once more; the
    # third stands, as he wrote it.
    assert hook.asked == ["It is on.", "It is on, really."]
    assert [type(event) for event in events] == [
        TextDelta,
        AskedAgain,
        TextDelta,
        AskedAgain,
        TextDelta,
        TurnDone,
    ]
    assert events[-2] == TextDelta("I had not.")
    assert len(model.calls) == 3
    # The third call reads both answers and both messages, in their order.
    assert model.calls[2][1:] == [
        ChatMessage("assistant", "It is on."),
        ChatMessage("user", GAP),
        ChatMessage("assistant", "It is on, really."),
        ChatMessage("user", GAP),
    ]


async def test_a_second_answer_the_hook_lets_go_ends_the_turn():
    model = Answers(["It is on."], ["I had not done it."], ["Never asked for."])
    hook = Sequenced(GAP, None)
    events = await collect(model, before_done=hook)
    assert hook.asked == ["It is on.", "I had not done it."]
    assert [type(event) for event in events] == [TextDelta, AskedAgain, TextDelta, TurnDone]
    assert len(model.calls) == 2


async def test_an_empty_third_answer_leaves_the_second():
    model, hook = Answers(["It is on."], ["It is on, really."], []), Hook()
    events = await collect(model, before_done=hook)
    assert events == [
        TextDelta("It is on."),
        AskedAgain(),
        TextDelta("It is on, really."),
        AskedAgain(),
        TurnDone(ChatUsage(DEFAULT_USAGE.input_tokens * 3, DEFAULT_USAGE.output_tokens * 3)),
    ]


async def test_it_is_asked_when_the_last_answer_made_calls_that_could_not_be_handled():
    # No round left: the calls of the answer are dropped, the purest done with nothing done.
    call = ToolCall("c1", "switch", "{}")
    model, hook = Answers(["Done.", call], ["I could not."]), Sequenced(GAP)
    events = await collect(
        model, before_done=hook, tools=TOOLS, handle_tool_call=done, max_tool_rounds=0
    )
    assert hook.asked == ["Done.", "I could not."]
    assert events == [
        TextDelta("Done."),
        AskedAgain(),
        TextDelta("I could not."),
        TurnDone(TWICE),
    ]
    # The calls that were not handled are not sent back: his words alone.
    assert model.calls[1][-2:] == [ChatMessage("assistant", "Done."), ChatMessage("user", GAP)]


async def test_it_is_asked_when_the_turn_fell_back_to_no_tools():
    model, hook = FakeChatModel(["Done."], refuse_tools=True), Hook(None)
    events = await collect(model, before_done=hook, tools=TOOLS, handle_tool_call=done)
    assert hook.asked == ["Done."]
    assert events == [TextDelta("Done."), TurnDone(DEFAULT_USAGE, without_tools=True)]


async def test_he_may_act_in_the_answer_that_follows():
    call = ToolCall("c1", "switch", "{}")
    model, hook = Answers(["It is on."], [call], ["Now it is on."]), Sequenced(GAP)
    events = await collect(model, before_done=hook, tools=TOOLS, handle_tool_call=done)
    assert [type(event) for event in events] == [
        TextDelta,
        AskedAgain,
        ActionTaken,
        TextDelta,
        TurnDone,
    ]
    assert events[-2] == TextDelta("Now it is on.")
    # The same tools, the same rounds left: the call after the gap could act.
    assert model.tools[1] == TOOLS and model.choices[1] == "auto"
    assert hook.asked == ["It is on.", "Now it is on."]


async def test_the_second_answer_does_not_begin_with_the_separator_of_a_round():
    model, hook = Answers(["It is on."], ["I had not done it."]), Sequenced(GAP)
    events = await collect(model, before_done=hook)
    assert events[1:3] == [AskedAgain(), TextDelta("I had not done it.")]


async def test_an_empty_second_answer_leaves_the_first():
    model, hook = Answers(["It is on."], []), Hook()
    events = await collect(model, before_done=hook)
    assert events == [TextDelta("It is on."), AskedAgain(), TurnDone(TWICE)]


async def test_a_second_answer_of_spaces_alone_leaves_the_first():
    model, hook = Answers(["It is on."], ["\n", "  "]), Hook()
    events = await collect(model, before_done=hook)
    assert events == [TextDelta("It is on."), AskedAgain(), TurnDone(TWICE)]


async def test_the_spaces_a_second_answer_begins_with_are_not_given():
    model, hook = Answers(["It is on."], ["\n\n", "I had ", " not."]), Sequenced(GAP)
    events = await collect(model, before_done=hook)
    assert events[2:] == [TextDelta("I had "), TextDelta(" not."), TurnDone(TWICE)]


async def test_a_second_call_that_fails_leaves_the_first_answer_complete():
    model, hook = Answers(["It is on."], [ModelCallError("limit_reached")]), Hook()
    events = await collect(model, before_done=hook)
    assert events == [TextDelta("It is on."), AskedAgain(), TurnDone(DEFAULT_USAGE)]
    assert not any(isinstance(event, TurnFailed) for event in events)


async def test_a_model_that_cannot_be_had_for_the_second_call_leaves_the_first_answer():
    events = await collect(None, models=OnceOnly(Answers(["It is on."])), before_done=Hook())
    assert events == [TextDelta("It is on."), AskedAgain(), TurnDone(DEFAULT_USAGE)]


async def test_a_second_call_refused_for_its_form_is_not_asked_again_without_tools():
    # The fall back to no tools is for the first request of a turn only.
    model = Answers(["It is on."], [ModelCallError("bad_request")], ["Never asked for."])
    events = await collect(model, before_done=Hook(), tools=TOOLS, handle_tool_call=done)
    assert events == [TextDelta("It is on."), AskedAgain(), TurnDone(DEFAULT_USAGE)]
    assert len(model.calls) == 2


async def test_a_second_answer_cut_short_with_nothing_said_leaves_the_first():
    model, hook = Answers(["It is on."], [CUT], ["Never asked for."]), Hook()
    events = await collect(model, before_done=hook)
    done_event = events[-1]
    assert events[:2] == [TextDelta("It is on."), AskedAgain()] and len(events) == 3
    assert isinstance(done_event, TurnDone) and not done_event.cut_short
    # Not asked again with more room: the first answer stands.
    assert len(model.calls) == 2


async def test_a_second_answer_that_only_made_calls_it_may_not_make_leaves_the_first():
    call = ToolCall("c1", "switch", "{}")
    model = Answers(["Done.", call], [call])
    events = await collect(
        model, before_done=Hook(), tools=TOOLS, handle_tool_call=done, max_tool_rounds=0
    )
    assert events == [TextDelta("Done."), AskedAgain(), TurnDone(TWICE)]


async def test_once_something_of_the_second_answer_got_out_a_failure_is_a_failure():
    model = Answers(["It is on."], ["I had ", ModelCallError("upstream")])
    events = await collect(model, before_done=Hook())
    assert events == [
        TextDelta("It is on."),
        AskedAgain(),
        TextDelta("I had "),
        TurnFailed("upstream", "I had "),
    ]


async def test_an_answer_that_was_cut_is_not_asked_about():
    model, hook = Answers(["It is o", CUT]), Hook()
    events = await collect(model, before_done=hook)
    assert hook.asked == []
    assert isinstance(events[-1], TurnDone) and events[-1].cut_short


async def test_an_answer_cut_short_with_calls_it_may_not_make_is_not_asked_about():
    # No round left, and the answer stopped at the token limit: what it said is not whole.
    call = ToolCall("c1", "switch", "{}")
    model, hook = Answers(["It is o", call, CUT]), Hook()
    events = await collect(
        model, before_done=hook, tools=TOOLS, handle_tool_call=done, max_tool_rounds=0
    )
    assert hook.asked == []
    assert not any(isinstance(event, AskedAgain) for event in events)


async def test_the_hook_is_told_whether_he_could_act_after_it():
    call = ToolCall("c1", "switch", "{}")
    with_tools = Hook(None)
    await collect(Answers(["Done."]), before_done=with_tools, tools=TOOLS, handle_tool_call=done)
    no_round = Hook(None)
    await collect(
        Answers(["Done.", call]),
        before_done=no_round,
        tools=TOOLS,
        handle_tool_call=done,
        max_tool_rounds=0,
    )
    no_tools = Hook(None)
    await collect(Answers(["Done."]), before_done=no_tools)
    fell_back = Hook(None)
    await collect(
        FakeChatModel(["Done."], refuse_tools=True),
        before_done=fell_back,
        tools=TOOLS,
        handle_tool_call=done,
    )
    assert with_tools.may_act == [True]
    assert no_round.may_act == no_tools.may_act == fell_back.may_act == [False]


async def test_an_answer_with_no_words_is_not_asked_about():
    hook = Hook()
    events = await collect(Answers([]), before_done=hook)
    assert hook.asked == [] and events == [TurnDone(DEFAULT_USAGE)]
    spaces = Hook()
    await collect(Answers(["  \n"]), before_done=spaces)
    assert spaces.asked == []


async def test_an_answer_that_called_and_was_handled_is_not_asked_about_but_the_last_one_is():
    call = ToolCall("c1", "switch", "{}")
    model, hook = Answers([call], ["It is on."]), Hook(None)
    events = await collect(model, before_done=hook, tools=TOOLS, handle_tool_call=done)
    assert hook.asked == ["It is on."]
    assert [type(event) for event in events] == [ActionTaken, TextDelta, TurnDone]


async def test_without_the_hook_nothing_changes():
    with_none = await collect(Answers(["It is ", "on."]), before_done=None)
    without = await collect(Answers(["It is ", "on."]))
    assert (
        with_none
        == without
        == [
            TextDelta("It is "),
            TextDelta("on."),
            TurnDone(DEFAULT_USAGE),
        ]
    )


async def test_a_hook_that_gives_nothing_ends_the_turn_as_before():
    hook = Hook(None)
    events = await collect(Answers(["It is on."]), before_done=hook)
    assert events == [TextDelta("It is on."), TurnDone(DEFAULT_USAGE)]
    assert hook.asked == ["It is on."]
