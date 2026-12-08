"""A program's gestures and the code's own launches go through level 0 (design of step 3, part
3.8; ledger R34, R35): a lock refuses, no rule outside a turn stops for the own yes, the turn's
judge is asked when there is one, and a trigger's launch reads the grant its trigger keeps."""

from datetime import UTC, datetime

from access_support import people_of as _people
from domo_core.access.actor import domo_actor
from domo_core.access.decide import Verdict
from domo_core.access.grants import On, give, keep_for_trigger, set_lock, trigger_grant_ids
from domo_core.access.level0 import NoRule, Question
from domo_core.accounts.actors import actor_of
from domo_core.actions.catalog import DEFAULT_POLICY, OpenKind
from domo_core.actions.described import DescribedAction
from domo_core.actions.open_catalog import add_kind, load_policy
from domo_core.confirmations.decisions import Allow, Refuse
from domo_core.madetools.access_of import program_decision
from domo_core.madetools.means import Chain
from domo_core.madetools.models import MadeTool, MadeToolTrigger
from sqlalchemy.ext.asyncio import AsyncSession

NOW = datetime(2026, 12, 7, 12, tzinfo=UTC)


async def _weather(session: AsyncSession) -> MadeTool:
    tool = MadeTool(name="weather", description="The weather.", parameters={"type": "object"})
    session.add(tool)
    await session.flush()
    kind = OpenKind(
        action_type="made.weather",
        costs=False,
        irreversible=False,
        physical=False,
        # It reaches outside the house: never natural, so level 0 has a rule only by a grant.
        outward=True,
        facts={},
        description="Say the weather.",
    )
    await add_kind(session, kind, now=NOW)
    return tool


def _gesture(action_type: str) -> DescribedAction:
    return DescribedAction(
        connector="program",
        action_type=action_type,
        target=None,
        effect="program",
        destination="household",
    )


async def test_a_gesture_of_a_bundle_goes_and_a_lock_refuses_it(session_factory):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    dana = actor_of(people["Dana"])
    async with session_factory() as session:
        found = await program_decision(
            session, dana, _gesture("program.wake"), DEFAULT_POLICY, NOW, judge=None
        )
        assert found == Allow()
        await set_lock(
            session,
            actor_of(people["Alex"]),
            On("person", people["Dana"].id),
            "type",
            "program.wake",
            "not now",
        )
        found = await program_decision(
            session, dana, _gesture("program.wake"), DEFAULT_POLICY, NOW, judge=None
        )
        assert found == Refuse("not_allowed")


async def test_no_rule_outside_a_turn_stops_and_in_a_turn_the_judge_says(session_factory):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    dana = actor_of(people["Dana"])
    asked: list[str] = []

    async def judge(question: Question, why: NoRule, action: DescribedAction) -> Verdict:
        asked.append(action.action_type)
        return Verdict("do")

    async with session_factory() as session:
        await _weather(session)
        policy = await load_policy(session, DEFAULT_POLICY)
        alone = await program_decision(
            session, dana, _gesture("made.weather"), policy, NOW, judge=None
        )
        assert alone == Allow(rule="yes")
        assert asked == []
        judged = await program_decision(
            session, dana, _gesture("made.weather"), policy, NOW, judge=judge
        )
        assert judged == Allow()
        assert asked == ["made.weather"]


async def test_a_trigger_s_grant_counts_for_its_launches_alone(session_factory):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    dana = people["Dana"]
    async with session_factory() as session:
        tool = await _weather(session)
        policy = await load_policy(session, DEFAULT_POLICY)
        trigger = MadeToolTrigger(tool_id=tool.id, kind="arrival", for_person_id=dana.id)
        session.add(trigger)
        await session.flush()
        await keep_for_trigger(session, domo_actor(), trigger.id, dana.id, "made.weather")
        grants = await trigger_grant_ids(session, trigger.id)
        launch = _gesture("made.weather")
        with_it = await program_decision(
            session, actor_of(dana), launch, policy, NOW, judge=None, grant_ids=grants
        )
        without = await program_decision(session, actor_of(dana), launch, policy, NOW, judge=None)
        assert (with_it, without) == (Allow(), Allow(rule="yes"))


async def test_a_programs_gesture_after_words_from_outside_goes_to_the_judge(session_factory):
    # Review I4: a program's gestures carry the outside mark (a marked turn, or an answer from
    # outside its chain read): a grant no longer passes what costs, the judge reads it.
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    dana = actor_of(people["Dana"])
    asked: list[bool] = []

    async def judge(question: Question, why: NoRule, action: DescribedAction) -> Verdict:
        asked.append(question.outside_before)
        return Verdict("ask")

    async with session_factory() as session:
        shop = OpenKind("made.shop", True, False, False, False, {}, "Buy things.")
        await add_kind(session, shop, now=NOW)
        await give(
            session, actor_of(people["Alex"]), On("person", people["Dana"].id), "type",
            "made.shop", "she shops for the house",
        )  # fmt: skip
        policy = await load_policy(session, DEFAULT_POLICY)
        plain = await program_decision(
            session, dana, _gesture("made.shop"), policy, NOW, judge=judge
        )
        assert plain == Allow() and asked == []
        marked = await program_decision(
            session, dana, _gesture("made.shop"), policy, NOW, judge=judge, outside_before=True
        )
        assert marked != Allow() and asked == [True]


def test_a_chain_is_marked_by_its_turn_or_by_what_it_read_from_outside():
    turn = [False]
    chain = Chain(outside=lambda: turn[0])
    assert not chain.marked()
    turn[0] = True
    assert chain.marked()
    read = Chain()
    read.read_outside = True
    assert read.marked()
