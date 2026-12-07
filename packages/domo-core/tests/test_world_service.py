"""The world: what a sync puts in it, what Domo's corrections keep over a source, how a thing is
found and who is where."""

import asyncio
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from domo_core.accounts.models import Person
from domo_core.madetools.models import MadeTool
from domo_core.world import service
from domo_core.world.models import Place, Thing
from domo_core.world.service import PresenceSeen, Seen, SeenPlace
from sqlalchemy import select

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
TURN = ["turn_on", "turn_off"]
RELAYS = [f"switch.r{number:02d}" for number in range(1, 11)] + [
    "relay.cellar_board_2_channel_11",
    "relay.cellar_board_2_channel_12",
]


async def tool_named(session, name: str = "lights") -> MadeTool:
    tool = MadeTool(name=name, description="Lights.", parameters={"type": "object"})
    session.add(tool)
    await session.flush()
    return tool


async def person_named(session, name: str) -> Person:
    person = Person(display_name=name, role="adult")
    session.add(person)
    await session.flush()
    return person


def relays() -> list[Seen]:
    seen = [Seen(source_id=id_, name=None, kind="switch", place_source_id=None, state=None,
                 can=TURN, source_name=None) for id_ in RELAYS]  # fmt: skip
    seen.append(
        Seen(
            source_id="binary_sensor.alarm_zone_12_contact",
            name="Alarm sensor",
            kind="binary_sensor",
            place_source_id=None,
            state={"state": "off"},
            can=[],
            source_name=None,
        )  # fmt: skip
    )
    return seen


def light(source_id: str = "light.desk", *, place: str | None = "room_1", name: str | None = "Desk",
          state: dict | None = None, source_name: str | None = None) -> Seen:  # fmt: skip
    return Seen(source_id=source_id, name=name, kind="light", place_source_id=place, state=state,
                can=TURN, source_name=source_name)  # fmt: skip


async def things_of(session, tool: MadeTool) -> list[Thing]:
    rows = await session.execute(select(Thing).where(Thing.tool_id == tool.id))
    return list(rows.scalars())


async def test_sync_puts_every_thing_in_named_or_not(session):
    tool = await tool_named(session)
    await service.sync_begin(session, tool.id, NOW)
    applied = await service.apply(session, tool.id, things=relays(), now=NOW)
    await service.sync_end(session, tool.id, NOW)
    assert applied.things == 13
    assert len(await things_of(session, tool)) == 13
    looked = await service.look(session, kind="switch")
    assert len(looked.things) == 12
    assert {thing.place for thing in looked.things} == {"unknown place"}
    assert not looked.widened


async def test_a_sync_keeps_what_domo_or_a_person_set(session):
    tool = await tool_named(session)
    owner = await person_named(session, "Ada")
    await service.apply(
        session, tool.id, places=[SeenPlace("room_1", "Office", None)],
        things=[light(place=None, name="Desk lamp")], now=NOW,
    )  # fmt: skip
    ref = "lights:light.desk"
    await service.set_thing(
        session, ref, name="Reading light", place="Living room", owner=owner.id, by="domo", now=NOW
    )
    # The source tells its old values again, with the thing in its own room.
    await service.apply(
        session, tool.id, places=[SeenPlace("room_1", "Office", None)],
        things=[light(place="room_1", name="Desk lamp")], now=NOW + timedelta(minutes=5),
    )  # fmt: skip
    looked = await service.look(session, words="reading")
    [thing] = looked.things
    assert (thing.name, thing.place, thing.owner) == ("Reading light", "Living room", "Ada")
    row = (await things_of(session, tool))[0]
    assert set(row.pinned) == {"name", "place", "owner"}
    # What was not corrected still follows the source.
    await service.apply(
        session, tool.id,
        things=[Seen("light.desk", "Desk lamp", "lamp", None, None, ["toggle"], None)],
        now=NOW + timedelta(minutes=6),
    )  # fmt: skip
    row = (await things_of(session, tool))[0]
    assert (row.kind, row.can, row.name) == ("lamp", ["toggle"], "Reading light")


async def test_a_thing_no_longer_listed_is_gone_not_deleted(session):
    tool = await tool_named(session)
    await service.sync_begin(session, tool.id, NOW)
    await service.apply(
        session, tool.id, things=[light(), light("light.hall", name="Hall")], now=NOW
    )
    assert await service.sync_end(session, tool.id, NOW) == 0
    later = NOW + timedelta(hours=1)
    await service.sync_begin(session, tool.id, later)
    await service.apply(session, tool.id, things=[light("light.hall", name="Hall")], now=later)
    assert await service.sync_end(session, tool.id, later) == 1
    rows = {row.source_id: row for row in await things_of(session, tool)}
    assert rows["light.desk"].gone_at == later
    assert rows["light.hall"].gone_at is None
    assert [thing.name for thing in (await service.look(session)).things] == ["Hall"]
    # It comes back when the source lists it again.
    await service.apply(session, tool.id, things=[light()], now=later + timedelta(hours=1))
    assert len((await service.look(session)).things) == 2


async def test_apply_never_touches_another_tool_s_things(session):
    home = await tool_named(session, "lights")
    other = await tool_named(session, "other")
    await service.apply(session, home.id, things=[light(name="Home desk")], now=NOW)
    await service.apply(session, other.id, things=[light(name="Other desk")], now=NOW)
    await service.sync_begin(session, other.id, NOW)
    await service.apply(
        session, other.id, states=[("light.desk", {"state": "on"}, NOW)], now=NOW
    )  # fmt: skip
    assert await service.sync_end(session, other.id, NOW) == 0
    [mine] = await things_of(session, home)
    assert (mine.name, mine.state, mine.gone_at) == ("Home desk", None, None)
    [theirs] = await things_of(session, other)
    assert theirs.name == "Other desk"
    assert theirs.state == {"state": "on"}
    # A sync of another tool that lists nothing does not make the home's things gone.
    await service.sync_begin(session, other.id, NOW)
    await service.sync_end(session, other.id, NOW)
    assert (await things_of(session, home))[0].gone_at is None


async def test_an_older_state_never_overwrites_a_newer_one(session):
    tool = await tool_named(session)
    await service.apply(session, tool.id, things=[light()], now=NOW)
    new = NOW + timedelta(minutes=10)
    old = NOW + timedelta(minutes=5)
    await service.apply(session, tool.id, states=[("light.desk", {"state": "on"}, new)], now=new)
    applied = await service.apply(
        session, tool.id, states=[("light.desk", {"state": "off"}, old)], now=new
    )  # fmt: skip
    assert applied.states == 0
    [row] = await things_of(session, tool)
    assert row.state == {"state": "on"}
    assert row.state_at == new
    [thing] = (await service.look(session, state="on")).things
    assert thing.state == "on"


async def test_look_finds_by_given_name_place_kind_name_and_source_label(session):
    tool = await tool_named(session)
    await service.apply(
        session, tool.id,
        places=[SeenPlace("room_1", "Living room", None), SeenPlace("room_2", "Kitchen", None)],
        things=[
            light("light.sofa", place="room_1", name="Sofa", source_name="Lampe canapé 7"),
            light("light.stove", place="room_2", name="Stove"),
        ],
        now=NOW,
    )  # fmt: skip
    await service.set_place(session, "Living room", names=["salon"], by="domo", now=NOW)
    await service.set_kind(session, "light", ["lumière"], NOW)
    [found] = (await service.look(session, words="lumière salon")).things
    assert found.ref == "lights:light.sofa"
    assert (await service.look(session, words="living sofa")).things[0].ref == "lights:light.sofa"
    assert (await service.look(session, words="canape")).things[0].ref == "lights:light.sofa"
    assert (await service.look(session, place="cuisine")).widened
    kitchen = await service.look(session, place="kitchen")
    assert [thing.ref for thing in kitchen.things] == ["lights:light.stove"]
    assert not kitchen.widened


async def test_look_matches_a_source_id(session):
    tool = await tool_named(session)
    await service.apply(session, tool.id, things=relays(), now=NOW)
    looked = await service.look(session, words="channel 12")
    assert [thing.ref for thing in looked.things] == ["lights:relay.cellar_board_2_channel_12"]
    assert not looked.widened


async def test_a_miss_gives_the_things_with_no_place_widened(session):
    tool = await tool_named(session)
    await service.apply(
        session, tool.id, places=[SeenPlace("room_1", "Kitchen", None)],
        things=[*relays(), light("light.stove", place="room_1", name="Stove")], now=NOW,
    )  # fmt: skip
    looked = await service.look(session, words="bureau", can="turn_on")
    assert looked.widened
    refs = {thing.ref for thing in looked.things}
    assert len(refs) == 12
    assert "lights:relay.cellar_board_2_channel_11" in refs
    assert "lights:relay.cellar_board_2_channel_12" in refs
    assert "lights:binary_sensor.alarm_zone_12_contact" not in refs
    assert "lights:light.stove" not in refs
    assert "Kitchen" in looked.places
    # No more than asked for, and what is left out is counted.
    few = await service.look(session, words="bureau", most=5)
    assert (len(few.things), few.more) == (5, 8)


async def test_a_miss_adds_the_rest_of_the_kind_asked(session):
    tool = await tool_named(session)
    await service.apply(
        session, tool.id, places=[SeenPlace("room_1", "Kitchen", None)],
        things=[*relays(), light("light.stove", place="room_1", name="Stove")], now=NOW,
    )  # fmt: skip
    looked = await service.look(session, words="bureau", kind="light")
    assert looked.widened
    assert [thing.ref for thing in looked.things] == ["lights:light.stove"]


async def test_presence_moves_a_person_from_one_place_to_another(session):
    person = await person_named(session, "Ada")
    await service.here(session, person.id, "Kitchen", "told", 0.6, NOW)
    later = NOW + timedelta(minutes=30)
    await service.here(session, person.id, "Office", "microphone", 0.9, later)
    from domo_core.world.models import Presence

    rows = (await session.execute(select(Presence).order_by(Presence.since))).scalars().all()
    assert [(row.source, row.until) for row in rows] == [("told", later), ("microphone", None)]
    around = await service.around(session, person.id, later)
    assert around is not None
    assert around.place == "Office"
    # Saying it again in the same place keeps one open row.
    await service.here(session, person.id, "office", "told", 0.7, later + timedelta(minutes=1))
    open_rows = (
        await session.execute(select(Presence).where(Presence.until.is_(None)))
    ).scalars().all()  # fmt: skip
    assert len(open_rows) == 1


async def test_around_gives_the_place_its_things_and_who_is_there(session):
    tool = await tool_named(session)
    dana = await person_named(session, "Ada")
    robin = await person_named(session, "Robin")
    await service.apply(
        session, tool.id, places=[SeenPlace("room_1", "Office", None)],
        things=[light(), light("light.hall", place=None, name="Hall")], now=NOW,
    )  # fmt: skip
    await service.here(session, dana.id, "Office", "told", 0.4, NOW)
    await service.here(session, dana.id, "Office", "microphone", 0.9, NOW)
    await service.here(session, robin.id, "Office", "house_system", 0.8, NOW)
    await service.here(session, None, "Office", "house_system", 0.5, NOW)
    around = await service.around(session, dana.id, NOW)
    assert around is not None
    assert around.place == "Office"
    assert [thing.ref for thing in around.things] == ["lights:light.desk"]
    assert sorted(around.people) == ["Robin", "someone"]
    nobody = await person_named(session, "Visitor")
    assert await service.around(session, nobody.id, NOW) is None


async def test_a_thing_with_no_such_ref_is_an_error_the_caller_words(session):
    with pytest.raises(service.NoSuchThing):
        await service.set_thing(session, "lights:light.nowhere", name="x", by="domo", now=NOW)


async def test_set_thing_makes_the_place_it_names_and_reuses_it_after(session):
    tool = await tool_named(session)
    await service.apply(session, tool.id, things=relays()[:2], now=NOW)
    await service.set_thing(session, "lights:switch.r01", place="Bureau", by="domo", now=NOW)
    await service.set_thing(session, "lights:switch.r02", place="bureau", by="domo", now=NOW)
    places = (await session.execute(select(Place))).scalars().all()
    assert [(place.name, place.tool_id) for place in places] == [("Bureau", None)]
    looked = await service.look(session, words="bureau")
    assert len(looked.things) == 2
    assert not looked.widened


async def test_a_look_can_be_kept_to_one_tool_s_things(session):
    mine = await tool_named(session, "lights")
    other = await tool_named(session, "garage")
    await service.apply(session, mine.id, things=[light("light.desk", place=None)], now=NOW)
    await service.apply(session, other.id, things=[light("light.bench", place=None)], now=NOW)
    both = await service.look(session, kind="light")
    assert {thing.ref for thing in both.things} == {"lights:light.desk", "garage:light.bench"}
    only = await service.look(session, kind="light", tool_id=mine.id)
    assert [thing.ref for thing in only.things] == ["lights:light.desk"]
    # Nothing found widens to the tool's own things only.
    widened = await service.look(session, words="nothing like it", tool_id=other.id)
    assert widened.widened and [thing.ref for thing in widened.things] == ["garage:light.bench"]


async def test_two_applies_of_one_tool_at_once_both_land(session_factory):
    async with session_factory() as writer:
        tool = await tool_named(writer)
        await writer.commit()
    first = session_factory()
    second = session_factory()
    async with first as one, second as two:
        await service.apply(one, tool.id, things=[light()], now=NOW)

        async def second_apply():
            await service.apply(
                two, tool.id, things=[light(name="Second"), light("light.hall")], now=NOW
            )
            await two.commit()

        task = asyncio.create_task(second_apply())
        await asyncio.sleep(0.5)  # the second waits for the first, it does not fail
        assert not task.done()
        await one.commit()
        await task
    async with session_factory() as reader:
        rows = await things_of(reader, tool)
        assert sorted(row.source_id for row in rows) == ["light.desk", "light.hall"]


async def test_a_miss_is_never_empty_when_the_house_has_things_with_places(session):
    tool = await tool_named(session)
    await service.apply(
        session, tool.id, places=[SeenPlace("room_1", "Kitchen", None)],
        things=[light("light.stove", place="room_1", name="Stove")], now=NOW,
    )  # fmt: skip
    looked = await service.look(session, words="garage")
    assert looked.widened
    assert [thing.ref for thing in looked.things] == ["lights:light.stove"]
    # With a power to give, the things that can come first; none can: every thing comes.
    assert (await service.look(session, words="garage", can="fly")).things


async def test_a_person_the_source_got_wrong_is_skipped_and_the_rest_applies(session):
    tool = await tool_named(session)
    person = await person_named(session, "Ada")
    seen = [
        PresenceSeen("not-a-person", "room_1", None, 0.5, "house_system"),
        PresenceSeen(str(uuid.uuid4()), "room_1", None, 0.5, "house_system"),
        PresenceSeen(str(person.id), "room_1", None, 0.9, "house_system"),
    ]
    applied = await service.apply(
        session, tool.id, places=[SeenPlace("room_1", "Office", None)], presence=seen, now=NOW
    )
    assert applied.presence == 1
    around = await service.around(session, person.id, NOW)
    assert around is not None and around.place == "Office"


async def test_a_sync_state_carries_the_source_s_own_moment_so_its_next_change_is_kept(session):
    """The house system's clock is an hour behind the core's: a sync's states are stamped with the
    moment the source gives (the system's own ``at``), never the core's now, so that a
    change it tells a minute later (by its own clock) is kept, not dropped as older. A sync whose
    state is older than one already heard leaves the newer one."""
    tool = await tool_named(session)
    behind = NOW - timedelta(hours=1)
    synced = replace(light(state={"state": "on"}), state_at=behind - timedelta(days=2))
    await service.apply(session, tool.id, things=[synced], now=NOW)
    [row] = await things_of(session, tool)
    assert row.state_at == behind - timedelta(days=2)
    heard = [("light.desk", {"state": "off"}, behind + timedelta(minutes=1))]
    assert (await service.apply(session, tool.id, states=heard, now=NOW)).states == 1
    await session.refresh(row)
    assert row.state == {"state": "off"}
    # The same sync again (the source still tells its old moment): the change heard stays.
    await service.apply(session, tool.id, things=[synced], now=NOW + timedelta(minutes=2))
    await session.refresh(row)
    assert row.state == {"state": "off"}
    # A source that gives no moment: the core's now, as before.
    plain = light("light.hall", state={"state": "on"})
    await service.apply(session, tool.id, things=[plain], now=NOW)
    hall = next(one for one in await things_of(session, tool) if one.source_id == "light.hall")
    assert hall.state_at == NOW


async def test_a_state_full_of_escapes_is_kept_short_enough_for_the_database(session):
    tool = await tool_named(session)
    heavy = {"state": "on", "text": '"' * 600 + "\\" * 300}
    await service.apply(session, tool.id, things=[light(state=heavy)], now=NOW)
    await service.apply(
        session, tool.id, states=[("light.desk", {"state": "off", "t": '"' * 900}, NOW)], now=NOW
    )
    [row] = await things_of(session, tool)
    assert row.state["state"] == "off"


async def test_a_less_sure_presence_does_not_end_a_surer_one_elsewhere(session):
    """An unsure voice heard at a microphone does not move a person the house is surer of: the
    surer presence stays open and stays where they are; a voice as sure, or surer, moves them."""
    from domo_core.world.models import Presence

    person = await person_named(session, "Ada")
    await service.here(session, person.id, "Office", "told", 0.8, NOW)
    await service.set_microphone(session, "mic-kitchen", "Kitchen", NOW)
    later = NOW + timedelta(minutes=5)
    assert await service.heard_at(session, "mic-kitchen", person.id, "unsure", later) == "Kitchen"
    open_rows = (
        await session.execute(select(Presence).where(Presence.until.is_(None)))
    ).scalars().all()  # fmt: skip
    assert sorted(row.source for row in open_rows) == ["microphone", "told"]
    around = await service.around(session, person.id, later)
    assert around is not None and around.place == "Office"
    # Heard surely: they are in the kitchen now, and no longer in the office.
    await service.heard_at(session, "mic-kitchen", person.id, "sure", later + timedelta(minutes=1))
    open_rows = (
        await session.execute(select(Presence).where(Presence.until.is_(None)))
    ).scalars().all()  # fmt: skip
    assert [row.source for row in open_rows] == ["microphone"]
    around = await service.around(session, person.id, later)
    assert around is not None and around.place == "Kitchen"


@pytest.mark.parametrize(
    ("first", "then", "moved"),
    [
        (("told", 1.0), ("microphone", 0.9), True),
        (("told", 1.0), ("microphone", 0.5), False),
        (("house_system", 0.8), ("microphone", 0.9), True),
    ],
)
async def test_a_confident_presence_moves_a_person_an_unsure_one_does_not(
    session, first, then, moved
):
    """A new presence elsewhere ends an older open one when it is confident (``CONFIDENT``) or at
    least as sure; an unsure one never ends a surer one."""
    person = await person_named(session, "Ada")
    await service.here(session, person.id, "Office", first[0], first[1], NOW)
    later = NOW + timedelta(minutes=5)
    await service.here(session, person.id, "Kitchen", then[0], then[1], later)
    around = await service.around(session, person.id, later)
    assert around is not None
    assert around.place == ("Kitchen" if moved else "Office")


async def test_a_room_is_a_place_of_that_whole_name_or_the_places_to_pick_from(session):
    """What an act on a room reads (``room``): the place of that whole name or of a name given to
    it, accents, capitals and small words aside; words that name no place wholly, or name several,
    find nothing and tell the places that hold them; words no place holds, every place."""
    tool = await tool_named(session)
    await service.apply(
        session, tool.id,
        places=[SeenPlace("p1", "Chambre parents", None), SeenPlace("p2", "Chambre enfant", None),
                SeenPlace("p3", "Salon d'été", None)],
        things=[light("light.a", place="p1"), light("light.b", place="p2"),
                light("light.c", place="p3")],
        now=NOW,
    )  # fmt: skip
    unclear = await service.look(session, room="la chambre")
    assert (unclear.things, unclear.widened) == ([], True)
    assert unclear.places == ["Chambre enfant", "Chambre parents"]
    assert (await service.look(session, room="salon")).places == ["Salon d'été"]
    exact = await service.look(session, room="la CHAMBRE enfant")
    assert [thing.ref for thing in exact.things] == ["lights:light.b"]
    assert not exact.widened
    assert [one.ref for one in (await service.look(session, room="salon d ete")).things] == [
        "lights:light.c"
    ]
    await service.set_place(session, "Salon d'été", names=["salon"], by="domo", now=NOW)
    assert [one.ref for one in (await service.look(session, room="Le salon")).things] == [
        "lights:light.c"
    ]
    nowhere = await service.look(session, room="garage")
    assert nowhere.widened and set(nowhere.places) == {
        "Chambre parents", "Chambre enfant", "Salon d'été"
    }  # fmt: skip
    # A look by place stays as wide as it was.
    assert len((await service.look(session, place="chambre")).things) == 2
    # Which it is: the places told fit the words (« la chambre »), or none does and every place
    # is told (« garage »).
    assert unclear.fit
    assert not nowhere.fit and not exact.fit


async def test_places_of_the_same_name_are_told_apart_by_their_id(session):
    """Two places of exactly the same name (two floors' « Chambre ») are told with their id and a
    thing in each, wherever places are listed: Domo names the one he means by its id, in an act on
    a room, a look by place or a correction."""
    tool = await tool_named(session)
    await service.apply(
        session, tool.id,
        places=[SeenPlace("p1", "Chambre", None), SeenPlace("p2", "Chambre", None),
                SeenPlace("p3", "Salon", None)],
        things=[light("light.a", place="p1", name="Lampe haut"),
                light("light.b", place="p2", name="Lampe bas"),
                light("light.c", place="p3")],
        now=NOW,
    )  # fmt: skip
    rows = {
        row.source_id: row
        for row in (await session.execute(select(Place).where(Place.tool_id == tool.id))).scalars()
    }
    up, down = str(rows["p1"].id), str(rows["p2"].id)
    both = await service.look(session, room="chambre")
    assert (both.things, both.widened, both.fit) == ([], True, True)
    assert sorted(both.places, key=lambda one: one["holds"]) == [  # type: ignore[index]
        {"name": "Chambre", "id": down, "holds": "Lampe bas"},
        {"name": "Chambre", "id": up, "holds": "Lampe haut"},
    ]
    # A place of a name of its own is told by its name, as before.
    nowhere = await service.look(session, room="garage")
    assert "Salon" in nowhere.places
    assert {"name": "Chambre", "id": up, "holds": "Lampe haut"} in nowhere.places
    # The one meant, by its id: an act on that room, a look in that place.
    assert [one.ref for one in (await service.look(session, room=up)).things] == ["lights:light.a"]
    assert [one.ref for one in (await service.look(session, place=down)).things] == [
        "lights:light.b"
    ]
    # A correction names it by its id too, and the names then tell them apart.
    await service.set_place(session, down, name="Chambre du bas", by="domo", now=NOW)
    alone = await service.look(session, room="chambre")
    assert ([one.ref for one in alone.things], alone.places) == (["lights:light.a"], ["Chambre"])


async def test_a_state_s_moment_from_a_tool_is_never_far_in_the_future(session):
    """A tool that tells a moment far ahead (a wrong clock, or worse) does not freeze the thing's
    state: the moment is kept a few minutes ahead of now at most, so the next change is kept."""
    tool = await tool_named(session)
    far = NOW + timedelta(days=365)
    ahead = replace(light(state={"state": "on"}), state_at=far)
    await service.apply(session, tool.id, things=[ahead], now=NOW)
    [row] = await things_of(session, tool)
    assert row.state_at is not None and row.state_at <= NOW + timedelta(minutes=5)
    later = NOW + timedelta(minutes=10)
    heard = [("light.desk", {"state": "off"}, later)]
    assert (await service.apply(session, tool.id, states=heard, now=later)).states == 1
    told_far = [("light.desk", {"state": "on"}, far)]
    await service.apply(session, tool.id, states=told_far, now=later)
    await session.refresh(row)
    assert row.state == {"state": "on"} and row.state_at <= later + timedelta(minutes=5)
    after = [("light.desk", {"state": "off"}, later + timedelta(minutes=6))]
    assert (await service.apply(session, tool.id, states=after, now=later)).states == 1


async def test_a_room_s_look_reads_that_room_and_a_miss_still_widens_to_the_house(session):
    """An act on a room reads that room's things alone (a big house is never read whole for it);
    what it does not find there widens, as any look, to the things of no known room."""
    tool = await tool_named(session)
    await service.apply(
        session,
        tool.id,
        places=[SeenPlace("room_1", "Office", None), SeenPlace("room_2", "Hall", None)],
        things=[
            light("light.desk", place="room_1"),
            light("light.hall", place="room_2", name="Hall lamp"),
            Seen("switch.r01", None, "switch", None, None, TURN, None),
        ],
        now=NOW,
    )
    office = await service.look(session, room="office")
    assert [one.ref for one in office.things] == ["lights:light.desk"] and not office.widened
    missed = await service.look(session, room="office", kind="switch")
    assert missed.widened and [one.ref for one in missed.things] == ["lights:switch.r01"]
