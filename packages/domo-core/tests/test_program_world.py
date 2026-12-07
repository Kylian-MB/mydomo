"""A tool's program puts and reads the things it commands through ``domo.world`` (0.18.0, spec
3.5): the code bounds it to the tool's own things, a trial writes nothing, a request needs a begun
operation and a list is 300 items at most."""

from typing import Any

import domo_core.prompts as prompts_module
import pytest
from domo_common.sandbox_api import JsonObject, RunRequest
from domo_core.accounts.actors import actor_of
from domo_core.accounts.models import Person
from domo_core.madetools.launch import ForWhom
from domo_core.madetools.means import Chain, LaunchScope, Means
from domo_core.madetools.offered import outcome_of
from domo_core.madetools.risks import read_operations
from domo_core.prompts import WORLD_FILLED_NAMING
from domo_core.world import program
from domo_core.world.models import Place, Thing
from domo_core.world.service import CONFIDENT
from fakes import FakeAsk, FakeRefused
from sqlalchemy import select
from test_madetools_handover import BEGIN, OPERATIONS, add_tool, by_program, deps_of
from test_madetools_means import launched


@pytest.fixture
async def dana(add_member) -> Person:
    await add_member("Alex", "owner")
    return await add_member("Dana", "adult")


def thing(id_: str, name: str | None = None, place: str | None = None, **more: Any) -> JsonObject:
    return {
        "id": id_, "name": name, "kind": "light", "place": place, "state": {"state": "off"},
        "can": ["turn_on", "turn_off"], "source_name": None, **more,
    }  # fmt: skip


def room(id_: str, name: str, parent: str | None = None) -> JsonObject:
    return {"id": id_, "name": name, "parent": parent}


async def things_in_base(session_factory) -> list[Thing]:
    async with session_factory() as reader:
        return list((await reader.scalars(select(Thing).order_by(Thing.source_id))).all())


async def test_a_tool_puts_and_looks_at_its_own_things_only(session_factory, live_clock, dana):
    async def home(request: RunRequest, ask: FakeAsk) -> Any:
        await ask(BEGIN)
        await ask({"do": "world", "request": {"do": "sync_begin"}})
        put = await ask(
            {
                "do": "world",
                "request": {
                    "do": "put",
                    "places": [room("floor", "Ground floor"), room("kitchen", "Kitchen", "floor")],
                    "things": [thing("light.desk", "Desk", "kitchen"), thing("light.hall")],
                },
            }
        )
        gone = await ask({"do": "world", "request": {"do": "sync_end"}})
        looked = await ask({"do": "world", "request": {"do": "look", "kind": "light"}})
        by_place = await ask({"do": "world", "request": {"do": "look", "place": "kitchen"}})
        return {"put": put, "gone": gone, "looked": looked, "by_place": by_place}

    async def garage(request: RunRequest, ask: FakeAsk) -> Any:
        await ask(BEGIN)
        await ask({"do": "world", "request": {"do": "put", "things": [thing("light.bench")]}})
        return await ask({"do": "world", "request": {"do": "look", "kind": "light"}})

    home_tool = await add_tool(session_factory, "lights")
    garage_tool = await add_tool(session_factory, "garage")
    deps = deps_of(session_factory, live_clock, by_program(lights=home, garage=garage), [])
    seen = (await launched(deps, home_tool, dana)).result
    assert seen["put"] == {"places": 2, "things": 2, "states": 0, "presence": 0}
    assert seen["gone"] == {"gone": 0}
    ids = {one["id"] for one in seen["looked"]["things"]}
    assert ids == {"light.desk", "light.hall"}
    desk = next(one for one in seen["looked"]["things"] if one["id"] == "light.desk")
    assert (desk["name"], desk["place"], desk["kind"], desk["state"]) == (
        "Desk", "Kitchen", "light", "off",
    )  # fmt: skip
    assert [one["id"] for one in seen["by_place"]["things"]] == ["light.desk"]
    # The other tool sees its own thing alone, and the first one's are still there.
    other = (await launched(deps, garage_tool, dana)).result
    assert [one["id"] for one in other["things"]] == ["light.bench"]
    assert len(await things_in_base(session_factory)) == 3
    async with session_factory() as reader:
        kitchen = (await reader.scalars(select(Place).where(Place.source_id == "kitchen"))).one()
        floor = (await reader.scalars(select(Place).where(Place.source_id == "floor"))).one()
    assert kitchen.parent_id == floor.id


async def test_a_put_in_the_world_is_no_act_on_the_house(session_factory, live_clock, dana):
    """A sync, or what the house said, puts Domo's own picture of the house: a launch that did
    nothing more reached nothing of the house, and is told apart as what it kept."""

    async def home(request: RunRequest, ask: FakeAsk) -> Any:
        await ask(BEGIN)
        await ask({"do": "world", "request": {"do": "put", "things": [thing("light.desk")]}})
        return await ask({"do": "world", "request": {"do": "look", "kind": "light"}})

    tool = await add_tool(session_factory, "lights")
    deps = deps_of(session_factory, live_clock, by_program(lights=home), [])
    came = await launched(deps, tool, dana)
    assert (came.status, came.reached, came.kept_own) == ("done", False, True)
    assert outcome_of(came).card["left"] == "own"


async def test_a_put_naming_another_tool_s_thing_changes_nothing_of_it(
    session_factory, live_clock, dana
):
    async def home(request: RunRequest, ask: FakeAsk) -> Any:
        await ask(BEGIN)
        return await ask(
            {"do": "world", "request": {"do": "put", "things": [thing("light.shared", "Home's")]}}
        )

    async def garage(request: RunRequest, ask: FakeAsk) -> Any:
        await ask(BEGIN)
        # Its own thing of the same identifier, and a state and a presence for an identifier it
        # does not command: the first is its own row, the others touch nothing.
        return await ask(
            {
                "do": "world",
                "request": {
                    "do": "put",
                    "things": [thing("light.shared", "Garage's")],
                    "states": [{"id": "light.only_home", "state": {"state": "on"}, "at": None}],
                    "presence": [
                        {
                            "person": None,
                            "place": None,
                            "thing": "light.only_home",
                            "sure": 0.5,
                            "source": "house_system",
                        }  # fmt: skip
                    ],
                },
            }
        )

    home_tool = await add_tool(session_factory, "lights")
    garage_tool = await add_tool(session_factory, "garage")
    await add_tool(session_factory, "x")
    deps = deps_of(session_factory, live_clock, by_program(lights=home, garage=garage), [])
    await launched(deps, home_tool, dana)
    async with session_factory() as writer:
        writer.add(
            Thing(
                tool_id=home_tool.id,
                source_id="light.only_home",
                kind="light",
                names=[],
                locked=[],
                state={"state": "off"},
            )  # fmt: skip
        )
        await writer.commit()
    await launched(deps, garage_tool, dana)
    rows = await things_in_base(session_factory)
    by_tool = {(row.tool_id, row.source_id): row for row in rows}
    assert by_tool[(home_tool.id, "light.shared")].name == "Home's"
    assert by_tool[(garage_tool.id, "light.shared")].name == "Garage's"
    assert by_tool[(home_tool.id, "light.only_home")].state == {"state": "off"}
    assert (garage_tool.id, "light.only_home") not in by_tool


async def test_a_dry_run_writes_nothing(session_factory, live_clock, dana):
    a = await add_tool(session_factory, "a")
    scope = LaunchScope(
        tool_name="a", tool_id=a.id, for_whom=ForWhom(dana), actor=actor_of(dana), depth=0,
        chain=Chain(), waited=False, path=("a",), dry_run=True,
        operations=read_operations(OPERATIONS),
    )  # fmt: skip
    means = Means(deps_of(session_factory, live_clock, by_program(), []), scope)
    assert await means.answer(BEGIN) == {"ok": None}
    for request in (
        {"do": "sync_begin"},
        {"do": "put", "things": [thing("light.desk")], "places": [room("r", "Room")]},
        {"do": "look"},
        {"do": "sync_end"},
    ):
        assert await means.answer({"do": "world", "request": request}) == {"ok": {"dry_run": True}}
    assert await things_in_base(session_factory) == []
    async with session_factory() as reader:
        assert (await reader.scalars(select(Place))).all() == []


async def test_world_needs_a_begun_operation(session_factory, live_clock, dana):
    async def program(request: RunRequest, ask: FakeAsk) -> Any:
        try:
            return await ask({"do": "world", "request": {"do": "look"}})
        except FakeRefused as refused:
            return refused.reason

    a = await add_tool(session_factory, "a")
    deps = deps_of(session_factory, live_clock, by_program(a=program), [])
    assert (await launched(deps, a, dana)).result == "no_operation"


async def test_a_put_of_more_than_three_hundred_is_refused_with_a_reason(
    session_factory, live_clock, dana
):
    async def program(request: RunRequest, ask: FakeAsk) -> Any:
        await ask(BEGIN)
        met: list[Any] = []
        many = [thing(f"light.n{number}") for number in range(301)]
        rooms = [room(f"r{number}", f"Room {number}") for number in range(301)]
        for put in (
            {"do": "put", "things": many},
            {"do": "put", "places": rooms},
            {"do": "fly"},
            {"do": "put", "things": [{"id": "light.x"}]},
            {"do": "put", "things": "not a list"},
            {"do": "put", "places": [room("r", "")]},
            {
                "do": "put",
                "presence": [
                    {"person": "nobody", "place": "r", "sure": 1, "source": "house_system"}
                ],
            },  # fmt: skip
        ):
            try:
                met.append(await ask({"do": "world", "request": put}))
            except FakeRefused as refused:
                met.append([refused.reason, refused.detail])
        exact = [thing(f"light.n{number}") for number in range(300)]
        met.append(await ask({"do": "world", "request": {"do": "put", "things": exact}}))
        return met

    a = await add_tool(session_factory, "a")
    deps = deps_of(session_factory, live_clock, by_program(a=program), [])
    met = (await launched(deps, a, dana)).result
    assert [one[0] for one in met[:7]] == ["too_big", "too_big", "not_valid"] + ["not_valid"] * 4
    assert "300" in met[0][1] and "300" in met[1][1]
    assert met[7] == {"places": 0, "things": 300, "states": 0, "presence": 0}
    # Nothing of a refused put was written: only the 300 of the last one.
    assert len(await things_in_base(session_factory)) == 300


def test_a_program_s_presence_is_the_house_s_and_never_sure_enough_to_outrank_a_voice():
    """A tool may be fed outside content: what it says of someone's presence is the house's
    (``house_system``), never a person's word (``told``) nor a microphone's, and never as sure as a
    confident presence (``CONFIDENT``), so that it cannot end a sure voice's nor resist one."""
    person = "7f0c2a52-56f3-4c7e-9b8f-0d7e2c1b5a11"
    for source in ("told", "microphone", "house_system"):
        asked = program.read(
            {
                "do": "put",
                "presence": [{"person": person, "place": "r", "sure": 1, "source": source}],
            }
        )
        assert isinstance(asked, program.Put)
        [seen] = asked.presence
        assert seen.source == "house_system", source
        assert seen.sure < CONFIDENT, source
    low = program.read(
        {"do": "put", "presence": [{"place": "r", "sure": 0.3, "source": "house_system"}]}
    )
    assert isinstance(low, program.Put) and low.presence[0].sure == 0.3


async def test_a_tool_that_fills_the_world_first_is_followed_by_the_core_s_sentence_on_names(
    session_factory, live_clock, dana
):
    """Any tool that puts its things in the world when it had none (a starter or one Domo wrote)
    is followed, in what wakes him and in what a launch gives back, by the core's sentence on
    names (item 8): never by what the tool says, and only the first time."""

    async def lamps(request: RunRequest, ask: FakeAsk) -> Any:
        await ask(BEGIN)
        await ask({"do": "wake", "content": {"filled": "lamps"}})
        await ask({"do": "world", "request": {"do": "put", "places": [room("hall", "Hall")]}})
        await ask({"do": "world", "request": {"do": "put", "things": [thing("light.a", "A")]}})
        return {"ok": True}

    tool = await add_tool(session_factory, "lamps")
    woken: list[Any] = []
    deps = deps_of(session_factory, live_clock, by_program(lamps=lamps), woken)
    first = await launched(deps, tool, dana)
    assert first.filled_world is True
    told = outcome_of(first).model_result
    assert told["world"] == WORLD_FILLED_NAMING
    [(_, [wake])] = woken
    assert wake.filled_world is True
    assert prompts_module._tool_wake_lines([wake])[1:] == [WORLD_FILLED_NAMING]
    # The tool's things are in the world now: the next launch is no first fill.
    again = await launched(deps, tool, dana)
    assert again.filled_world is False
    assert "world" not in outcome_of(again).model_result
    assert woken[1][1][0].filled_world is False


def test_the_sentence_on_names_gives_the_fact_he_judges_by_and_no_order():
    assert "world_set" in WORLD_FILLED_NAMING
    assert "matched" in WORLD_FILLED_NAMING and "another language" in WORLD_FILLED_NAMING
    assert WORLD_FILLED_NAMING.count(".") <= 1
    assert not WORLD_FILLED_NAMING.lower().startswith(("give", "name", "rename"))
