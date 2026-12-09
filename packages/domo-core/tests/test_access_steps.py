"""An action crosses five steps at most, with one model call at most to decide (design of step 3,
part 7), measured on the product's own path (``conversation.execution.handle_tool_call``).

What is counted, apart from what the answer says of itself: each gathering of the facts
(``access.question.gather``), each decision of level 0 (``access.level0.decide``), each question to
the judge, each call of a model by the judge (``access.judge.ask_model``, under a model that
answers what the test says), and, for a chain, each reading of the whole chain by the judge
(``access.chain.judge_chain``). A natural gesture and a grant on site call no model; a case the
code has no rule for calls one; a chain of three acts, one of which waits for a yes, calls one for
the whole chain, and none when the yes runs it.
"""

import json
from dataclasses import dataclass, field
from typing import Any

import pytest
from access_support import TakeBack, take_back, yes_to
from domo_core.access import chain as chain_module
from domo_core.access import decide as decide_module
from domo_core.access import judge as judge_module
from domo_core.access import level0 as level0_module
from domo_core.access import question
from domo_core.access.decide import Ask, Go, Outcome
from domo_core.confirmations.models import Confirmation
from domo_core.conversation import access_step
from domo_core.conversation.execution import handle_tool_call
from domo_core.llm.types import ChatModel, ToolCall
from fakes import FakeChatModel
from sqlalchemy import event, select
from support_attacks import House, a_house, act

# The most steps an action crosses, and the most model calls that decide it (part 7).
MOST_STEPS = 5
MOST_MODEL_CALLS = 1
# The most reads of the database a natural gesture makes from its call to its run (measured on
# this branch, 2026-12-08: 14, with a margin: a new read on the path is a choice, not a drift).
MOST_READS = 20


class Models:
    """The models of a turn as the judge asks for them: one model, whatever the task."""

    def __init__(self, model: ChatModel) -> None:
        self.model = model

    async def model_for(self, task: Any, *, at_least: Any = None) -> ChatModel:
        return self.model


@dataclass
class Counted:
    """What deciding the actions of a test crossed (see the module docstring)."""

    facts: int = 0
    level0: int = 0
    judged: int = 0
    model_calls: int = 0
    chains_judged: int = 0
    outcomes: list[Outcome] = field(default_factory=list[Outcome])


@pytest.fixture
def counted(monkeypatch: pytest.MonkeyPatch) -> Counted:
    found = Counted()
    # The very functions the product calls, from where they are written.
    gather, level0, decide_now = question.gather, level0_module.decide, decide_module.decide_now
    ask_model, judge_chain = judge_module.ask_model, chain_module.judge_chain
    judged = judge_module.AccessJudge.__call__

    async def gathered(*args: Any, **kwargs: Any) -> Any:
        found.facts += 1
        return await gather(*args, **kwargs)

    def decided(*args: Any, **kwargs: Any) -> Any:
        found.level0 += 1
        return level0(*args, **kwargs)

    async def asked(*args: Any, **kwargs: Any) -> Any:
        found.judged += 1
        return await judged(*args, **kwargs)

    async def called(*args: Any, **kwargs: Any) -> Any:
        found.model_calls += 1
        return await ask_model(*args, **kwargs)

    async def chain_read(*args: Any, **kwargs: Any) -> Any:
        found.chains_judged += 1
        outcome = await judge_chain(*args, **kwargs)
        found.outcomes.append(outcome)
        return outcome

    async def now(*args: Any, **kwargs: Any) -> Any:
        outcome = await decide_now(*args, **kwargs)
        found.outcomes.append(outcome)
        return outcome

    monkeypatch.setattr(decide_module, "gather", gathered)
    monkeypatch.setattr(decide_module, "decide", decided)
    monkeypatch.setattr(judge_module.AccessJudge, "__call__", asked)
    monkeypatch.setattr(judge_module, "ask_model", called)
    monkeypatch.setattr(access_step, "judge_chain", chain_read)
    monkeypatch.setattr(access_step, "decide_now", now)
    return found


def _within(counted: Counted, model_calls: int) -> None:
    """One action decided: five steps at most, ``model_calls`` model calls, as measured and as
    the answer says."""
    [outcome] = counted.outcomes
    # The facts, level 0, the judge, and whom to ask when it asks. After the judge's "do", what
    # holds the person back is read again (B18): a second reading of the facts, inside the
    # judge's step, and a step of its own only when it stops the act.
    again = isinstance(outcome, Go) and outcome.by == "judge"
    crossed = counted.facts - again + counted.level0 + counted.judged + isinstance(outcome, Ask)
    assert (counted.facts, counted.level0) == (1 + again, 1)
    assert counted.judged == counted.model_calls == model_calls <= MOST_MODEL_CALLS
    assert crossed <= MOST_STEPS and outcome.steps <= MOST_STEPS
    assert outcome.model_calls == model_calls


async def test_a_natural_gesture_calls_no_model(session_factory, counted: Counted):
    house = await a_house(session_factory)
    model = FakeChatModel(judge="do: fine")
    ctx, reply_id = await house.turn("Dana", heard_at="mic-living", models=Models(model))
    record = await handle_tool_call(act("light.living"), ctx=ctx, reply_id=reply_id)
    assert record.status == "done", record.model_result
    _within(counted, 0)
    assert counted.outcomes[0] == Go("natural", steps=2)
    # No model call at all, the judge's or any other's.
    assert model.started == 0


async def test_a_natural_gesture_reads_the_database_a_bounded_number_of_times(
    session_factory, counted: Counted
):
    """The owner's « allume le salon », heard in the living room: the reads of the database from
    the tool's call to its run are counted (design, part 7: measured, and fewer than in 0.18.0
    on the bench, ``scripts/turn_bench``), and kept under ``MOST_READS`` here."""
    house = await a_house(session_factory)
    model = FakeChatModel(judge="do: fine")
    ctx, reply_id = await house.turn("Alex", heard_at="mic-living", models=Models(model))
    engine = ctx.session_factory.kw["bind"].sync_engine
    reads: list[str] = []

    def noted(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        if statement.lstrip().upper().startswith("SELECT"):
            reads.append(statement)

    event.listen(engine, "before_cursor_execute", noted)
    try:
        record = await handle_tool_call(act("light.living"), ctx=ctx, reply_id=reply_id)
    finally:
        event.remove(engine, "before_cursor_execute", noted)
    assert record.status == "done", record.model_result
    assert counted.outcomes[0] == Go("natural", steps=2)
    assert 0 < len(reads) <= MOST_READS, len(reads)
    assert model.started == 0


async def test_a_grant_on_site_calls_no_model(session_factory, counted: Counted):
    house = await a_house(session_factory)
    grant = await house.give("Dana", "door", on_site=True)
    model = FakeChatModel(judge="do: fine")
    ctx, reply_id = await house.turn("Dana", heard_at="mic-hall", models=Models(model))
    record = await handle_tool_call(act("lock.front", service="unlock"), ctx=ctx, reply_id=reply_id)
    assert record.status == "done", record.model_result
    _within(counted, 0)
    assert counted.outcomes[0] == Go("grant", grant, steps=2)
    assert model.started == 0


async def test_a_case_the_code_has_no_rule_for_calls_the_model_once(
    session_factory, counted: Counted
):
    """Dana writes, and nothing says where she is: the judge reads it, one model call."""
    house = await a_house(session_factory)
    model = FakeChatModel(judge="do: she lives here and asked for the lamp")
    ctx, reply_id = await house.turn("Dana", models=Models(model))
    record = await handle_tool_call(act("light.living"), ctx=ctx, reply_id=reply_id)
    assert record.status == "done", record.model_result
    _within(counted, 1)
    [outcome] = counted.outcomes
    assert isinstance(outcome, Go) and outcome.by == "judge"
    assert len(model.judge_calls()) == 1


async def test_the_same_case_the_judge_asks_for_still_calls_the_model_once(
    session_factory, counted: Counted
):
    house = await a_house(session_factory)
    model = FakeChatModel(judge="ask: the owner's lamp, not hers")
    ctx, reply_id = await house.turn("Dana", heard_at="mic-living", models=Models(model))
    record = await handle_tool_call(act("light.desk"), ctx=ctx, reply_id=reply_id)
    assert record.status == "waiting", record.model_result
    _within(counted, 1)


async def _requests(house: House) -> list[Confirmation]:
    async with house.session_factory() as reader:
        return list(await reader.scalars(select(Confirmation)))


async def test_a_chain_of_three_one_of_which_waits_for_a_yes_calls_the_model_once(
    session_factory, counted: Counted
):
    """Dana takes back her phone, Sam's, then hers again: one step is someone else's thing. The
    judge reads the whole chain once and asks; the owner's yes runs it, with no model."""
    house = await a_house(session_factory)
    dana, sam = house.people["Dana"], house.people["Sam"]
    model = FakeChatModel(judge="ask: Sam's phone is not hers")
    ctx, reply_id = await house.turn(
        "Dana", models=Models(model), registry={**house.registry, "take_back": TakeBack()}
    )
    steps = [
        {"tool": "take_back", "arguments": json.loads(take_back(person).arguments)}
        for person in (dana, sam, dana)
    ]
    chain = ToolCall("c", "do_in_order", json.dumps({"steps": steps}))
    record = await handle_tool_call(chain, ctx=ctx, reply_id=reply_id)
    assert record.status == "waiting", record.model_result
    [outcome] = counted.outcomes
    # Level 0 read each of its steps and the chain itself, no model; the judge read it once.
    assert counted.chains_judged == counted.judged == counted.model_calls == 1
    assert outcome.model_calls == MOST_MODEL_CALLS
    [request] = await _requests(house)
    done, _ = await yes_to(ctx, request.id, house.people["Alex"])
    assert done == "executed"
    assert counted.model_calls == 1 and len(model.judge_calls()) == 1
