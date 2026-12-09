"""The household's time zone applies to the bounds of a grant (restored by behaviour from the
tests of the old limits, ``test_policy_limits.py`` on ``main``).

A grant's hours are hours of the household's day, and a grant counted "per day" starts a new day
at the household's midnight, not at UTC's. The grants here are standing agreements on an
operation that costs (``access.level0.covering_grant``), read on a launch outside a turn: under
the agreement the order runs, outside it the run stops for a yes."""

from datetime import UTC, datetime, timedelta

import pytest
from conftest import FakeClock
from domo_core.accounts.models import Person
from fakes import FakeSandbox
from test_madetools_handover import add_tool, by_program
from test_madetools_yes import ORDER, Shop, an_agreement, deps_at, launched, spending


@pytest.fixture
async def alex(add_member) -> Person:
    return await add_member("Alex", "owner")


@pytest.fixture
async def dana(add_member, alex) -> Person:
    return await add_member("Dana", "adult")


async def agreement(session_factory, tool_id, dana: Person, **given) -> None:
    async with session_factory() as writer:
        writer.add(an_agreement(tool_id, dana.id, **given))
        await writer.commit()


def shop_for(shop: Shop) -> FakeSandbox:
    return by_program(order=shop)


async def test_a_grant_counted_per_day_starts_its_day_at_the_households_midnight(
    session_factory, dana, set_setting
):
    await set_setting("household.time_zone", "Pacific/Auckland")  # UTC+13 in November
    tool = await add_tool(session_factory, "order", ORDER)
    await agreement(session_factory, tool.id, dana, times=1, per="day")
    shop = Shop()
    # 23:00 on the 17th in Auckland.
    clock = FakeClock(datetime(2026, 11, 17, 10, 0, tzinfo=UTC))
    deps = deps_at(session_factory, clock, shop_for(shop), [])
    assert (await launched(deps, tool.id, dana)).status == "done"
    # 01:00 on the 18th there: the same day in UTC, a new day in the house.
    clock.advance(timedelta(hours=2))
    assert (await launched(deps, tool.id, dana)).status == "done"
    # An hour later: the same day in the house, its one time is used.
    clock.advance(timedelta(hours=1))
    assert (await launched(deps, tool.id, dana)).status == "stopped"
    assert shop.ordered == 2
    assert [spent.grant_id is not None for spent in await spending(session_factory)] == [True] * 2


async def test_without_a_time_zone_the_day_of_a_grant_is_utcs(session_factory, dana):
    tool = await add_tool(session_factory, "order", ORDER)
    await agreement(session_factory, tool.id, dana, times=1, per="day")
    shop = Shop()
    clock = FakeClock(datetime(2026, 11, 17, 10, 0, tzinfo=UTC))
    deps = deps_at(session_factory, clock, shop_for(shop), [])
    assert (await launched(deps, tool.id, dana)).status == "done"
    clock.advance(timedelta(hours=2))
    assert (await launched(deps, tool.id, dana)).status == "stopped"
    assert shop.ordered == 1


async def test_the_hours_of_a_grant_are_the_households_hours(session_factory, dana, set_setting):
    await set_setting("household.time_zone", "Europe/Brussels")  # UTC+1 in winter
    tool = await add_tool(session_factory, "order", ORDER)
    row = an_agreement(tool.id, dana.id, times=10, per="day")
    # From 09:00 to 17:00, kept in minutes of the day.
    row.hours_from, row.hours_to = 9 * 60, 17 * 60
    async with session_factory() as writer:
        writer.add(row)
        await writer.commit()
    shop = Shop()
    # 08:30 UTC is 09:30 in Brussels: inside the hours.
    clock = FakeClock(datetime(2026, 12, 8, 8, 30, tzinfo=UTC))
    deps = deps_at(session_factory, clock, shop_for(shop), [])
    assert (await launched(deps, tool.id, dana)).status == "done"
    # 16:30 UTC is inside 09:00 to 17:00 in UTC, but 17:30 in Brussels: outside.
    clock.advance(timedelta(hours=8))
    assert (await launched(deps, tool.id, dana)).status == "stopped"
    assert shop.ordered == 1
