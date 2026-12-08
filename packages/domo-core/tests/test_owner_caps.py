"""The owner's caps hold in code (review W8: "they are the owner's limits").

A lock may hold only past a cap: a number of times, in all or per day (the assistant's acts in a
person's turn counted with theirs, "from me"), an amount, a stay of so many days or with no end.
Before, a lock took no cap: "Dana invites for sixty days at most" was a lock on every invitation,
or words for the judge.
"""

import json
import uuid
from typing import Any

import pytest
from access_support import INVITE_TOM, FakeJudge, invite, mark, people_of, turn_of
from domo_core.access.grants import Bounds, On, set_lock
from domo_core.access.level0 import Effect, No, Question, Rule, Who, counted_locks, decide
from domo_core.access.models import AccessLock, AccessLockUse
from domo_core.accounts.actors import actor_of
from domo_core.accounts.models import Person
from domo_core.conversation.execution import handle_tool_call
from domo_core.llm.types import ToolCall
from sqlalchemy import func, select

# --- level 0 ---------------------------------------------------------------------------------

DANA = Who("person", uuid.uuid4(), adult=True)


def _asked(*rules: Rule, **facts: Any) -> Question:
    base: dict[str, Any] = {"who": DANA, "action_type": "household.invite", "rules": rules}
    return Question(**(base | facts))


def _lock(**caps: Any) -> Rule:
    return Rule(uuid.uuid4(), "lock", "type", "household.invite", **caps)


def test_a_lock_on_a_stay_holds_past_it_and_for_no_end() -> None:
    lock = _lock(stay_days_at_most=60)
    assert decide(_asked(lock, gives_a_stay=True, stay_days=61)) == No("lock", lock.id)
    assert decide(_asked(lock, gives_a_stay=True, stay_days=None)) == No("lock", lock.id)
    assert not isinstance(decide(_asked(lock, gives_a_stay=True, stay_days=60)), No)


def test_a_lock_on_a_number_of_times_holds_once_they_are_used() -> None:
    lock = _lock(times=2, used=1)
    assert not isinstance(decide(_asked(lock)), No)
    assert counted_locks(_asked(lock)) == (lock.id,)
    used = _lock(times=2, used=2)
    assert decide(_asked(used)) == No("lock", used.id)
    assert counted_locks(_asked(used)) == ()


def test_a_lock_on_an_amount_holds_over_it_or_unknown() -> None:
    lock = _lock(amount_cents_at_most=500)
    costs = Effect(costs=True)
    assert decide(_asked(lock, effect=costs, amount_cents=900)) == No("lock", lock.id)
    assert decide(_asked(lock, effect=costs)) == No("lock", lock.id)
    assert not isinstance(decide(_asked(lock, effect=costs, amount_cents=400)), No)
    # What costs nothing is under any amount.
    assert not isinstance(decide(_asked(lock)), No)


def test_a_lock_with_no_cap_always_holds() -> None:
    lock = _lock()
    assert decide(_asked(lock, gives_a_stay=True, stay_days=1)) == No("lock", lock.id)


# --- through a turn ----------------------------------------------------------------------------


async def _locked_for(session_factory: Any, people: dict[str, Person], bounds: Bounds) -> None:
    async with session_factory() as writer:
        await set_lock(
            writer, actor_of(people["Alex"]), On("person", people["Dana"].id), "type",
            "household.invite", "the owner's cap", bounds,
        )  # fmt: skip
        await writer.commit()


async def test_the_owner_s_sixty_days_stop_an_invitation_with_no_end(
    session_factory: Any, judged: FakeJudge
) -> None:
    people = await people_of(
        session_factory, ("Alex", "owner"), ("Dana", "adult"), inviters=("Dana",)
    )
    await _locked_for(session_factory, people, Bounds(stay_days_at_most=60))
    for arguments, refused in (
        ({"display_name": "Tom", "role": "guest", "no_end": True}, True),
        ({"display_name": "Tom", "role": "guest", "guest_days": 61}, True),
        ({"display_name": "Tom", "role": "guest", "guest_days": 3}, False),
    ):
        ctx, reply_id, _ = await turn_of(session_factory, people["Dana"])
        record = await handle_tool_call(invite(arguments), ctx=ctx, reply_id=reply_id)
        said = (record.status, record.model_result.get("reason"))
        assert (said == ("refused", "not_allowed")) is refused, (arguments, record.model_result)


@pytest.mark.parametrize("his_first", [False, True])
async def test_a_daily_count_counts_the_assistant_s_acts_in_their_turn(
    session_factory: Any, judged: FakeJudge, his_first: bool
) -> None:
    # One invitation a day for Dana: whichever comes first, hers or the assistant's own in her
    # turn ("from me"), counts, and the other is refused.
    people = await people_of(
        session_factory, ("Alex", "owner"), ("Dana", "adult"), inviters=("Dana",)
    )
    await _locked_for(session_factory, people, Bounds(times=1, per="day"))
    sam = {"display_name": "Sam", "role": "guest", "guest_days": 1}
    outcomes: list[str] = []
    for his, arguments in ((his_first, INVITE_TOM), (not his_first, sam)):
        ctx, reply_id, _ = await turn_of(session_factory, people["Dana"])
        if his:
            await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
        record = await handle_tool_call(invite(arguments, his=his), ctx=ctx, reply_id=reply_id)
        outcomes.append(record.status)
    assert outcomes == ["done", "refused"]
    async with session_factory() as reader:
        assert await reader.scalar(select(func.count()).select_from(AccessLockUse)) == 1


async def test_a_number_of_times_on_the_assistant_s_lock_counts_his_acts(
    session_factory: Any,
) -> None:
    # Review-3 X10: the owner caps the assistant's own invitations; his acts for the house count,
    # with no person, and the cap is read back for him.
    from datetime import UTC, datetime

    from domo_core.access.actor import domo_actor
    from domo_core.access.caps import count_done
    from domo_core.access.question import Asking, gather
    from domo_core.actions.catalog import DEFAULT_POLICY
    from domo_core.actions.described import DescribedAction

    now = datetime(2026, 12, 8, 12, tzinfo=UTC)
    async with session_factory() as writer:
        lock = AccessLock(subject_kind="assistant", scope_kind="type", scope="household.invite",
                          reason="the owner's cap", set_by="domo", times=1)  # fmt: skip
        writer.add(lock)
        await writer.commit()
    action = DescribedAction(connector="core", action_type="household.invite", target=None,
                             effect="other", destination="household")  # fmt: skip
    async with session_factory() as session:
        await count_done(session, domo_actor(), action, DEFAULT_POLICY, now)
        await session.commit()
    async with session_factory() as reader:
        question = await gather(reader, Asking(domo_actor(), "none"), action, DEFAULT_POLICY, now)
        [rule] = [rule for rule in question.rules if rule.id == lock.id]
        assert rule.used == 1
        assert decide(question) == No("lock", lock.id)


async def test_a_cap_is_set_and_shown_by_the_lock_tool(session_factory: Any) -> None:
    people = await people_of(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    ctx, reply_id, _ = await turn_of(session_factory, people["Alex"])
    arguments = {
        "person": "Dana", "action": "household.invite", "times": 2, "per": "week",
        "stay_days": 60, "reason": "the owner's cap",
    }  # fmt: skip
    call = ToolCall("l", "lock_set", json.dumps(arguments))
    record = await handle_tool_call(call, ctx=ctx, reply_id=reply_id)
    assert record.status == "done", record.model_result
    async with session_factory() as reader:
        lock = await reader.scalar(select(AccessLock))
    assert lock is not None
    assert (lock.times, lock.per, lock.stay_days_at_most) == (2, "week", 60)
