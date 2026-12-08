"""A launch that is not a direct call is read thing by thing too (design of step 3, part 3.7,
review C1): a trigger's fire, a launch for later and the operations a program begins carry the
things their arguments name, and a gesture in the house that does not say on what is never
natural access."""

from typing import Any

from access_support import people_of
from domo_core.madetools.launch import ForWhom, launch
from domo_core.madetools.models import ActionKind
from domo_core.world.models import Place, Thing
from fakes import FakeAsk
from test_madetools_handover import add_tool, by_program, deps_of

TARGETED: dict[str, Any] = {
    "act": {"says": "acts on things", "risks": ["physical"], "targets": "ids"},
}
UNTARGETED: dict[str, Any] = {"act": {"says": "acts on the house", "risks": ["physical"]}}


async def _begins(request: Any, ask: FakeAsk) -> None:
    await ask({"do": "begin", "operation": "act"})


async def _house(session_factory: Any, operations: dict[str, Any]) -> Any:
    """Sam (a child) and Dana; the tool ``home`` that acts on the hall's lock and the living
    room's lamp; committed."""
    people = await people_of(
        session_factory, ("Alex", "owner"), ("Dana", "adult"), ("Sam", "child")
    )
    tool = await add_tool(session_factory, "home", operations)
    async with session_factory() as writer:
        kind = await writer.get(ActionKind, "made.home")
        assert kind is not None
        kind.physical = True
        hall = Place(name="Hall", names=[], pinned=[])
        living = Place(name="Living room", names=[], pinned=[])
        writer.add_all([hall, living])
        await writer.flush()
        for source, kind_of, place in (
            ("lock.front", "lock", hall),
            ("light.living", "light", living),
        ):
            thing = Thing(tool_id=tool.id, source_id=source, kind=kind_of, place_id=place.id,
                          names=[], can=["turn_on"], pinned=[], state={"state": "off"})  # fmt: skip
            writer.add(thing)
        await writer.commit()
    return people, tool


async def test_a_childs_trigger_on_the_front_door_is_refused_at_its_fire(
    session_factory, live_clock
):
    # « à 23 h, déverrouille la porte d'entrée », said by a child: the launch names the lock.
    people, tool = await _house(session_factory, TARGETED)
    sandbox = by_program(home=_begins)
    deps = deps_of(session_factory, live_clock, sandbox, [])
    fired = await launch(
        deps, tool.id, arguments={"do": "act", "ids": ["lock.front"]},
        for_whom=ForWhom(people["Sam"]), cause="trigger",
    )  # fmt: skip
    assert fired.status == "refused"
    assert sandbox.runs == []


async def test_a_gesture_that_does_not_say_on_what_is_never_natural(session_factory, live_clock):
    # The operation acts in the house and declares no argument for its things: nobody can tell
    # what it touches, so a child's launch of it is not natural access.
    people, tool = await _house(session_factory, UNTARGETED)
    sandbox = by_program(home=_begins)
    deps = deps_of(session_factory, live_clock, sandbox, [])
    fired = await launch(
        deps, tool.id, arguments={}, for_whom=ForWhom(people["Sam"]), cause="trigger"
    )
    assert fired.status == "refused"
    assert sandbox.runs == []
