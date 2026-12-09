"""A voice the house is not sure of, through today's access (level 0 and one judge).

Restored by behaviour from the old ``test_voice_barrier.py``: the doubt on who speaks goes to the
judge, never lowers the base, a lock or an "ask me first", and travels with what is launched for
that voice (a nested launch, a launch for later, an account the operation does not declare).
"""

import json
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from access_support import FakeJudge, invite, mark, people_of, requests_of, turn_of
from domo_core.access.actor import Standing
from domo_core.access.decide import Verdict
from domo_core.access.grants import Bounds, On, set_lock
from domo_core.access.level0 import (
    AskFirst,
    Effect,
    No,
    NoRule,
    Question,
    Rule,
    ThingFacts,
    Where,
    Who,
    decide,
)
from domo_core.accounts.actors import actor_of
from domo_core.accounts.models import Person
from domo_core.actions.described import DescribedAction
from domo_core.conversation.execution import handle_tool_call
from domo_core.llm.types import JsonObject, ToolCall, ToolDefinition
from domo_core.madetools.launch import ForWhom, launch
from domo_core.madetools.means import (
    ACCOUNT_NOT_DECLARED_WHEN_UNSURE,
    NOT_LATER_WHEN_UNSURE,
    Chain,
)
from domo_core.madetools.models import MadeTool, MadeToolTrigger
from domo_core.tools.context import ToolContext, ToolOutcome
from fakes import FakeAsk, FakeRefused
from sqlalchemy import select
from support_attacks import a_house, act
from test_madetools_handover import BEGIN, add_tool, by_program, deps_of
from test_madetools_out import GET as OUT_GET
from test_madetools_out import FakeOut, account, going_out, opened

# --- level 0: the doubt never lowers the base, a lock or an "ask me first" -----------------------

ROOM = uuid.uuid4()
LAMP = ThingFacts(uuid.uuid4(), "light", ROOM, by_hand=True, danger="no")
UNDONE = Effect()


def _who(*, unsure: bool, **marks: bool) -> Who:
    return Who("person", uuid.uuid4(), unsure=unsure, **marks)  # type: ignore[arg-type]


def _asked(who: Who, *things: ThingFacts, **facts: Any) -> Question:
    base: dict[str, Any] = {
        "who": who,
        "action_type": "home.act",
        "effect": UNDONE,
        "whose": "house",
        "house_gesture": True,
        "things": things,
        "where": Where(ROOM, at_home=True, sure=True),
    }
    return Question(**(base | facts))


def test_an_unsure_voice_keeps_the_base_of_the_person_it_seems_to_be() -> None:
    # What is the owner's alone stays refused to an unsure child, with no judge...
    child = _who(unsure=True, child=True)
    assert decide(_asked(child, owner_only=True)) == No("base", said="it is the owner's alone")
    # ...and an unsure owner is not refused: the judge weighs who speaks.
    owner = _who(unsure=True, owner=True, adult=True)
    answer = decide(_asked(owner, owner_only=True))
    assert isinstance(answer, NoRule) and answer.doubt == "who"


def test_a_lock_refuses_an_unsure_voice_before_any_doubt() -> None:
    who = _who(unsure=True, adult=True)
    lock = Rule(uuid.uuid4(), "lock", "thing", str(LAMP.id))
    assert decide(_asked(who, LAMP, rules=(lock,))) == No("lock", lock.id)


def test_an_ask_me_first_still_asks_an_unsure_voice() -> None:
    who = _who(unsure=True, adult=True)
    setter = uuid.uuid4()
    lock = Rule(uuid.uuid4(), "lock", "thing", str(LAMP.id), ask_first_of=setter)
    assert decide(_asked(who, LAMP, rules=(lock,))) == AskFirst(setter, lock.id)


# --- a turn's call ----------------------------------------------------------------------------


def _unsure(ctx: ToolContext) -> ToolContext:
    ctx.actor = replace(ctx.actor, standing="unsure")
    return ctx


async def test_unsure_and_sensitive_goes_to_the_judge_with_the_doubt(
    session_factory: Any, judged: FakeJudge
) -> None:
    people = await people_of(session_factory, ("Alex", "owner"))
    ctx, reply_id, _ = await turn_of(session_factory, people["Alex"])
    record = await handle_tool_call(invite(), ctx=_unsure(ctx), reply_id=reply_id)
    assert record.status == "done", record.model_result
    [(question, why, _)] = judged.asked
    assert question.who.unsure and why.doubt == "who"


async def test_a_silent_judge_asks_an_unsure_voice_a_proof(session_factory: Any) -> None:
    # No judge's model: he is silent, and a doubt on who speaks asks a proof, never does it.
    people = await people_of(session_factory, ("Alex", "owner"))
    ctx, reply_id, _ = await turn_of(session_factory, people["Alex"])
    record = await handle_tool_call(invite(), ctx=_unsure(ctx), reply_id=reply_id)
    assert record.status == "waiting", record.model_result
    [request] = await requests_of(session_factory)
    assert request.ask == "proof"


async def test_a_lock_on_an_unsure_voice_refuses_with_no_judge(
    session_factory: Any, judged: FakeJudge
) -> None:
    people = await people_of(
        session_factory, ("Alex", "owner"), ("Dana", "adult"), inviters=("Dana",)
    )
    async with session_factory() as writer:
        await set_lock(
            writer, actor_of(people["Alex"]), On("person", people["Dana"].id), "type",
            "household.invite", "not Dana",
        )  # fmt: skip
        await writer.commit()
    ctx, reply_id, _ = await turn_of(session_factory, people["Dana"])
    record = await handle_tool_call(invite(), ctx=_unsure(ctx), reply_id=reply_id)
    assert (record.status, record.model_result["reason"]) == ("refused", "not_allowed")
    assert judged.asked == []


async def test_an_ask_me_first_still_asks_its_setter_for_an_unsure_voice(
    session_factory: Any, judged: FakeJudge
) -> None:
    people = await people_of(
        session_factory, ("Alex", "owner"), ("Dana", "adult"), inviters=("Dana",)
    )
    async with session_factory() as writer:
        await set_lock(
            writer, actor_of(people["Alex"]), On("person", people["Dana"].id), "type",
            "household.invite", "ask Alex first", Bounds(), ask_me_first=True,
        )  # fmt: skip
        await writer.commit()
    ctx, reply_id, _ = await turn_of(session_factory, people["Dana"])
    record = await handle_tool_call(invite(), ctx=_unsure(ctx), reply_id=reply_id)
    assert record.status == "waiting", record.model_result
    assert judged.asked == []
    [request] = await requests_of(session_factory)
    assert request.approver_kind == "owner"


def _chain_of_invites() -> ToolCall:
    tom = {"display_name": "Tom", "role": "guest", "guest_days": 1}
    steps = [
        {"tool": "household_invite", "arguments": tom},
        {"tool": "household_invite", "arguments": {**tom, "display_name": "Sam"}},
    ]
    return ToolCall("c", "do_in_order", json.dumps({"steps": steps}))


async def test_an_unsure_voices_chain_is_judged_once_with_the_doubt(
    session_factory: Any, judged: FakeJudge
) -> None:
    judged.answers(Verdict("ask", "who"))
    people = await people_of(session_factory, ("Alex", "owner"))
    ctx, reply_id, _ = await turn_of(session_factory, people["Alex"])
    record = await handle_tool_call(_chain_of_invites(), ctx=_unsure(ctx), reply_id=reply_id)
    assert record.status == "waiting", record.model_result
    [(question, why, _)] = judged.asked
    assert question.who.unsure and why.doubt == "who"
    # The same voice is asked a proof, as for a single invite (B6, R15 and R77).
    [request] = await requests_of(session_factory)
    assert (request.approver_kind, request.ask) == ("self", "proof")


async def test_a_sure_owners_chain_of_invites_goes_with_no_judge(
    session_factory: Any, judged: FakeJudge
) -> None:
    people = await people_of(session_factory, ("Alex", "owner"))
    ctx, reply_id, _ = await turn_of(session_factory, people["Alex"])
    record = await handle_tool_call(_chain_of_invites(), ctx=ctx, reply_id=reply_id)
    assert record.status == "done", record.model_result
    assert judged.asked == []


class _PlanLike:
    """A test-only tool of the type ``plan.set``: a plan an unsure voice sets runs later."""

    definition = ToolDefinition(
        name="plan_like",
        description="A plan.",
        parameters={"type": "object", "properties": {}, "additionalProperties": False},
    )
    action_type = "plan.set"

    async def describe(self, arguments: Any, actor: Any, ctx: Any) -> DescribedAction:
        return DescribedAction("core", self.action_type, None, "self_profile", "household")

    async def execute(self, arguments: Any, ctx: ToolContext) -> ToolOutcome:
        return ToolOutcome("done", {}, {"key": "action.card.done", "params": {}})


@pytest.mark.parametrize("standing", ["unsure", "sure"])
async def test_an_unsure_voices_plan_goes_to_the_judge(
    session_factory: Any, judged: FakeJudge, standing: Standing
) -> None:
    people = await people_of(session_factory, ("Alex", "owner"))
    ctx, reply_id, _ = await turn_of(session_factory, people["Alex"])
    ctx = replace(ctx, registry={**ctx.registry, "plan_like": _PlanLike()})
    ctx.actor = replace(ctx.actor, standing=standing)
    record = await handle_tool_call(ToolCall("p", "plan_like", "{}"), ctx=ctx, reply_id=reply_id)
    assert record.status == "done", record.model_result
    if standing == "unsure":
        [(question, why, _)] = judged.asked
        assert question.who.unsure and why.doubt == "who"
    else:
        assert judged.asked == []


async def test_his_idea_in_an_unsure_voices_turn_weighs_the_doubt_at_the_mark(
    session_factory: Any, judged: FakeJudge
) -> None:
    people = await people_of(session_factory, ("Alex", "owner"))
    ctx, reply_id, _ = await turn_of(session_factory, people["Alex"])
    ctx = _unsure(ctx)
    await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    await handle_tool_call(invite(his=True), ctx=ctx, reply_id=reply_id)
    question, why, _ = judged.asked[0]
    assert question.action_type == "confirmation.own_idea"
    assert question.who.unsure and why.doubt == "who"


@pytest.mark.parametrize("standing", ["unsure", "sure"])
async def test_a_tool_acting_as_the_assistant_keeps_the_doubt_on_who_asks(
    session_factory: Any, judged: FakeJudge, standing: Standing
) -> None:
    # Removing one of his tools at an unsure voice's word: the doubt on who asks reaches the
    # judge (review W8); a sure voice has him do it as his own, no judge asked.
    people = await people_of(session_factory, ("Alex", "owner"))
    await add_tool(session_factory, "tally")
    ctx, reply_id, _ = await turn_of(session_factory, people["Alex"])
    ctx.actor = replace(ctx.actor, standing=standing)
    call = ToolCall("r", "tool_remove", json.dumps({"name": "tally"}))
    record = await handle_tool_call(call, ctx=ctx, reply_id=reply_id)
    assert record.status == "done", record.model_result
    if standing == "unsure":
        [(question, why, _)] = judged.asked
        assert question.who.unsure and why.doubt == "who"
    else:
        assert judged.asked == []


# --- a tool of the assistant's in the house -------------------------------------------------


async def test_an_unsure_voice_lights_the_room_it_stands_in_with_no_judge(
    session_factory: Any, judged: FakeJudge
) -> None:
    house = await a_house(session_factory)
    ctx, reply_id = await house.turn("Dana", heard_at="mic-living")
    record = await handle_tool_call(act("light.living"), ctx=_unsure(ctx), reply_id=reply_id)
    assert record.status == "done", record.model_result
    assert judged.asked == []
    assert house.ran == [{"do": "act", "ids": ["light.living"], "service": "turn_on"}]


@pytest.mark.parametrize("standing", ["unsure", "sure"])
async def test_the_door_for_a_key_holder_doubts_only_an_unsure_voice(
    session_factory: Any, judged: FakeJudge, standing: Standing
) -> None:
    house = await a_house(session_factory)
    await house.give("Dana", "door", on_site=True)
    ctx, reply_id = await house.turn("Dana", heard_at="mic-hall")
    ctx.actor = replace(ctx.actor, standing=standing)
    record = await handle_tool_call(act("lock.front", service="unlock"), ctx=ctx, reply_id=reply_id)
    assert record.status == "done", record.model_result
    if standing == "unsure":
        [(question, why, _)] = judged.asked
        assert question.who.unsure and why.doubt == "who"
    else:
        assert judged.asked == []
    assert len(house.ran) == 1


async def test_a_silent_judge_keeps_the_door_shut_for_an_unsure_voice(
    session_factory: Any,
) -> None:
    house = await a_house(session_factory)
    await house.give("Dana", "door", on_site=True)
    ctx, reply_id = await house.turn("Dana", heard_at="mic-hall")
    unlock = act("lock.front", service="unlock")
    record = await handle_tool_call(unlock, ctx=_unsure(ctx), reply_id=reply_id)
    assert record.status == "waiting", record.model_result
    [request] = await requests_of(session_factory)
    assert request.ask == "proof"
    assert house.ran == []


async def test_at_someone_elses_page_the_room_is_lit_and_the_rest_is_doubted(
    session_factory: Any, judged: FakeJudge
) -> None:
    house = await a_house(session_factory)
    ctx, reply_id = await house.turn("Alex", heard_at="mic-living")
    # Alex, sure of his voice, heard at Dana's page: unsure of who speaks.
    ctx.actor = replace(ctx.actor, page_person_id=house.people["Dana"].id)
    record = await handle_tool_call(act("light.living"), ctx=ctx, reply_id=reply_id)
    assert record.status == "done", record.model_result
    assert judged.asked == []
    record = await handle_tool_call(invite(), ctx=ctx, reply_id=reply_id)
    [(question, why, _)] = judged.asked
    assert question.who.unsure and why.doubt == "who"


# --- what is launched for an unsure voice keeps the doubt -------------------------------------


def _now() -> datetime:
    return datetime.now(UTC)


class _TurnJudge:
    """The judge of a person's turn, as a chain reads it: ``do`` to a program's begin, ``says``
    to the rest; it keeps each gesture's type, whether who asks is unsure, and the doubt."""

    def __init__(self, says: str = "do") -> None:
        self.says = says
        self.asked: list[tuple[str, bool, str]] = []

    async def __call__(self, question: Question, why: NoRule, action: DescribedAction) -> Verdict:
        self.asked.append((action.action_type, question.who.unsure, why.doubt))
        verdict = "do" if action.action_type == "program.begin" else self.says
        return Verdict(verdict)  # type: ignore[arg-type]


async def _outer(session_factory: Any) -> MadeTool:
    async with session_factory() as reader:
        found = await reader.scalars(select(MadeTool).where(MadeTool.name == "outer"))
        outer = found.first()
    return outer if outer is not None else await add_tool(session_factory, "outer")


async def _run_for(
    session_factory: Any, person: Person, program: Any, standing: Standing, judge: _TurnJudge
) -> Any:
    """``program`` run as the tool ``outer`` in ``person``'s turn, the code as sure of who asked
    it as ``standing`` says, the turn's judge ``judge``."""
    outer = await _outer(session_factory)
    deps = deps_of(session_factory, _now, by_program(outer=program), [])
    came = await launch(
        deps, outer.id, arguments={}, for_whom=ForWhom(person, standing), cause="turn",
        chain=Chain(judge=judge),
    )  # fmt: skip
    assert came.status == "done", came
    return came.result


def _asks_each(*names: str) -> Any:
    """A program that asks each tool of ``names`` in turn: what each gave back, or its refusal."""

    async def program(request: Any, ask: FakeAsk) -> Any:
        said: list[Any] = []
        await ask(BEGIN)
        for name in names:
            try:
                said.append(await ask({"do": "tool", "name": name, "arguments": {}}))
            except FakeRefused as refused:
                said.append(refused.reason)
        return said

    return program


@pytest.mark.parametrize("standing", ["unsure", "sure"])
async def test_a_nested_launch_keeps_the_doubt_on_who_asks(
    session_factory: Any, standing: Standing
) -> None:
    people = await people_of(session_factory, ("Alex", "owner"))
    await add_tool(session_factory, "bulb")
    # The turn's judge asks for the nested launch: nobody can say yes inside a run.
    judge = _TurnJudge("ask")
    said = await _run_for(session_factory, people["Alex"], _asks_each("bulb"), standing, judge)
    if standing == "unsure":
        assert said == ["needs_agreement"]
        assert ("made.bulb", True, "who") in judge.asked
    else:
        assert said == [None]
        assert judge.asked == []


async def test_a_nested_launch_for_an_unsure_voice_goes_when_the_judge_says_do(
    session_factory: Any,
) -> None:
    people = await people_of(session_factory, ("Alex", "owner"))
    await add_tool(session_factory, "bulb")
    judge = _TurnJudge("do")
    said = await _run_for(session_factory, people["Alex"], _asks_each("bulb"), "unsure", judge)
    assert said == [None]
    assert judge.asked == [("program.begin", True, "who"), ("made.bulb", True, "who")]


@pytest.mark.parametrize("standing", ["unsure", "sure"])
async def test_a_doubted_run_sets_no_launch_for_later(
    session_factory: Any, standing: Standing
) -> None:
    people = await people_of(session_factory, ("Alex", "owner"))
    at = (_now() + timedelta(hours=3)).replace(microsecond=0).isoformat()
    for_later: tuple[JsonObject, ...] = (
        {
            "do": "act",
            "action": "tool.launch_when",
            "arguments": {"tool": "outer", "when": at, "arguments": {}},
        },
        {"do": "later", "at": at, "arguments": {}},
    )

    async def program(request: Any, ask: FakeAsk) -> Any:
        said: list[Any] = []
        await ask(BEGIN)
        for asked in for_later:
            try:
                said.append(await ask(asked))
            except FakeRefused as refused:
                said.append([refused.reason, refused.detail])
        return said

    # Even a judge that says ``do`` to everything does not let a doubted run time a launch.
    said = await _run_for(session_factory, people["Alex"], program, standing, _TurnJudge("do"))
    async with session_factory() as reader:
        triggers = (await reader.scalars(select(MadeToolTrigger))).all()
    if standing == "unsure":
        assert said == [["needs_agreement", NOT_LATER_WHEN_UNSURE]] * 2
        assert triggers == []
    else:
        assert all(not isinstance(answer, list) for answer in said)
        assert len(triggers) == 2


def _sends(asked: JsonObject) -> Any:
    """A program that begins ``on``, then sends ``asked``: what it read, or why it was refused."""

    async def program(request: Any, ask: FakeAsk) -> Any:
        await ask({"do": "begin", "operation": "on"})
        try:
            return [await ask(asked)]
        except FakeRefused as refused:
            return [[refused.reason, refused.detail]]

    return program


@pytest.mark.parametrize("standing", ["unsure", "sure"])
async def test_a_doubted_run_uses_no_account_its_operation_does_not_declare(
    session_factory: Any, standing: Standing
) -> None:
    # `lights` declares `physical` alone and no account; the house account `hub` exists, and its
    # program writes through it. The turn's judge lets the begin go, so the run reaches the send.
    people = await people_of(session_factory, ("Alex", "owner"))
    alex = people["Alex"]
    on = {"on": {"says": "Turns the light on.", "risks": ["physical"], "harmless": True}}
    tool = await add_tool(session_factory, "lights", on)
    await opened(session_factory, "lights")
    hub = await account(session_factory, "hub", None, alex)
    gatekeeper = FakeOut()
    writes = {**OUT_GET, "method": "POST", "account": "hub"}
    deps = going_out(session_factory, _now, {"lights": _sends(writes)}, gatekeeper)
    came = await launch(
        deps, tool.id, arguments={}, for_whom=ForWhom(alex, standing), cause="turn",
        chain=Chain(judge=_TurnJudge("do")),
    )  # fmt: skip
    assert came.status == "done", came
    if standing == "unsure":
        assert came.result == [["needs_agreement", ACCOUNT_NOT_DECLARED_WHEN_UNSURE]]
        assert gatekeeper.asked == [] and gatekeeper.sent == []
    else:
        assert came.result[0]["status"] == 200  # type: ignore[index]
        assert [request.account for request in gatekeeper.sent] == [hub.ref]
