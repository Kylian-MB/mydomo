"""The one tool of a voice nobody knows (design of step 3, parts 3.2 and 3.8): a gesture of the
house in its microphone's room. Natural for what is commanded by hand there; never what opens the
house, by the code and with no judge; the judge for the rest; nothing with no room."""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from domo_core.access import grants
from domo_core.access.actor import domo_actor
from domo_core.access.decide import Verdict
from domo_core.accounts.models import Person
from domo_core.actions.described import DescribedAction
from domo_core.audit.models import AuditEntry
from domo_core.channels.voice import stranger_gesture
from domo_core.channels.voice.stranger import read_answer
from domo_core.channels.voice.stranger_gesture import Gesture, make_the_gesture, read_gesture
from domo_core.conversation import access_step
from domo_core.llm.types import JsonObject, ToolDefinition
from domo_core.madetools.models import MadeTool
from domo_core.tools.context import ToolContext, ToolOutcome
from domo_core.world.models import MicrophonePlace, Place, Thing
from sqlalchemy import select
from test_access_decide import HOME, POLICY

NOW = datetime(2026, 12, 7, 18, 0, tzinfo=UTC)


class HomeAct:
    """The ``home`` tool's act on a room, as the test sees it: the things of the room of that
    kind, done when it runs."""

    definition = ToolDefinition("t_home", "The house.", {"type": "object"})
    action_type = HOME

    def __init__(self) -> None:
        self.ran: list[JsonObject] = []

    async def describe(self, arguments: JsonObject, actor: Any, ctx: Any) -> DescribedAction:
        return DescribedAction("core", HOME, "home act", "physical", "household", {})

    async def touched(
        self, arguments: JsonObject, ctx: ToolContext
    ) -> tuple[tuple[Any, ...], bool]:
        async with ctx.session_factory() as session:
            ids = await session.scalars(
                select(Thing.id)
                .join(Place, Place.id == Thing.place_id)
                .where(
                    Place.id == uuid.UUID(str(arguments["place"])),
                    Thing.kind == arguments.get("kind"),
                )
            )
            return tuple(ids), False

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        self.ran.append(arguments)
        return ToolOutcome("done", {}, {"key": "action.card.done", "params": {}})


class Judged:
    def __init__(self) -> None:
        self.asked = 0
        self.verdict = Verdict("do")

    async def judge(self, *_: Any) -> Verdict:
        self.asked += 1
        return self.verdict


@pytest.fixture
async def house(session_factory, monkeypatch):
    async with session_factory() as writer:
        owner = Person(display_name="the owner", role="owner")
        writer.add(owner)
        await writer.flush()
        await grants.start_person(writer, owner, domo_actor())
        tool = MadeTool(name="home", description="The house.", parameters={"type": "object"})
        writer.add(tool)
        living = Place(name="Living room", names=[], pinned=[])
        kitchen = Place(name="Kitchen", names=[], pinned=[])
        hall = Place(name="Hall", names=[], pinned=[])
        writer.add_all([living, kitchen, hall])
        await writer.flush()

        def thing(source: str, kind: str, place: Place, danger: str | None = None) -> Thing:
            return Thing(tool_id=tool.id, source_id=source, kind=kind, place_id=place.id,
                         names=[], can=[], pinned=[], state={"state": "off"}, state_at=NOW,
                         harms_or_opens=danger)  # fmt: skip

        writer.add_all(
            [
                thing("light.living", "light", living),
                thing("switch.oven", "switch", kitchen, "harms"),
                thing("lock.front", "lock", hall),
            ]
        )
        writer.add_all(
            [
                MicrophonePlace(microphone="mic-living", place_id=living.id),
                MicrophonePlace(microphone="mic-kitchen", place_id=kitchen.id),
                MicrophonePlace(microphone="mic-hall", place_id=hall.id),
            ]
        )
        await writer.commit()
    home = HomeAct()
    judged = Judged()

    async def found(*_: Any) -> HomeAct:
        return home

    class _Judge:
        def __init__(self, *_: Any, **__: Any) -> None:
            self.kept: list[Any] = []

        async def __call__(self, *args: Any) -> Verdict:
            return await judged.judge(*args)

    monkeypatch.setattr(stranger_gesture, "offer_named", found)
    monkeypatch.setattr(stranger_gesture, "made_tool_deps", lambda turn: None)
    monkeypatch.setattr(stranger_gesture, "Conversation", lambda turn: SimpleNamespace(notify=None))
    monkeypatch.setattr(access_step, "AccessJudge", _Judge)
    turn = SimpleNamespace(
        session_factory=session_factory, gatekeeper=None, clock=lambda: NOW, registry={},
        policy=POLICY,
    )  # fmt: skip
    return SimpleNamespace(
        deps=SimpleNamespace(turn=turn),
        owner=owner,
        home=home,
        judged=judged,
        living=str(living.id),
    )


async def _gesture(house: Any, microphone: str, gesture: Gesture) -> str:
    return await make_the_gesture(
        house.deps, house.owner, microphone, gesture, said="x", models=None
    )


async def test_a_voice_nobody_knows_lights_the_room_it_is_in_with_no_judge(house):
    done = await make_the_gesture(
        house.deps, house.owner, "mic-living", Gesture("turn_on", "light"), said="x", models=None
    )
    assert done == "done"
    assert house.home.ran == [
        {"do": "act", "place": house.living, "service": "turn_on", "kind": "light"}
    ]
    assert house.judged.asked == 0


async def test_the_door_is_refused_by_the_code_with_no_judge(house):
    done = await make_the_gesture(
        house.deps, house.owner, "mic-hall", Gesture("unlock", "lock"), said="x", models=None
    )
    assert done == "not_done"
    assert house.home.ran == [] and house.judged.asked == 0


async def test_the_oven_is_the_judge_s_to_weigh(house):
    house.judged.verdict = Verdict("do_not", reason="not for a voice I do not know")
    done = await make_the_gesture(
        house.deps, house.owner, "mic-kitchen", Gesture("turn_off", "switch"), said="x", models=None
    )
    assert done == "not_done"
    assert house.judged.asked == 1 and house.home.ran == []


async def test_a_microphone_with_no_room_makes_no_gesture(house):
    done = await make_the_gesture(
        house.deps, house.owner, "mic-nowhere", Gesture("turn_on"), said="x", models=None
    )
    assert done == "none"
    assert house.home.ran == [] and house.judged.asked == 0


def test_the_answer_carries_the_gesture_and_what_to_say_if_not():
    answer = read_answer(
        '{"say": "Done.", "note": "A voice asked the light.", "gesture": {"service": "turn_on",'
        ' "kind": "light"}, "say_if_not": "I cannot."}'
    )
    assert answer is not None
    assert (answer.gesture, answer.say_if_not) == (Gesture("turn_on", "light"), "I cannot.")
    assert read_gesture({"kind": "light"}) is None
    assert read_gesture({"service": " turn_off ", "kind": ""}) == Gesture("turn_off")


async def test_a_gesture_decided_is_one_line_in_the_journal_never_words(house, session_factory):
    await make_the_gesture(
        house.deps, house.owner, "mic-living", Gesture("turn_on", "light"), said="the light",
        models=None,
    )  # fmt: skip
    async with session_factory() as reader:
        [entry] = await reader.scalars(
            select(AuditEntry).where(AuditEntry.action == "voice.stranger_gesture")
        )
    assert entry.details == {"microphone": "mic-living", "service": "turn_on", "done": "done"}
