"""``access.decide_now`` against the database: the facts gathered, level 0, the judge (a fake, once
at most), whom to ask (design of step 3, parts 3.1, 3.4, 3.5 and 3.7)."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import MappingProxyType
from uuid import uuid4

import pytest
from domo_core.access import grants
from domo_core.access.actor import Actor, domo_actor
from domo_core.access.again import at_the_yes
from domo_core.access.decide import Ask, Go, Stop, Verdict, decide_now
from domo_core.access.grants import Bounds, NotAllowed, On
from domo_core.access.level0 import NoRule, Question
from domo_core.access.models import STARTING_ROLES, PersonRole
from domo_core.access.question import Asking, whose_of
from domo_core.accounts.models import Person
from domo_core.actions.catalog import DEFAULT_POLICY, OpenKind
from domo_core.actions.described import DescribedAction
from domo_core.household.settings import update_policy_setting
from domo_core.madetools.held import held_now
from domo_core.madetools.models import Listen, MadeTool
from domo_core.world.models import Place, Presence, Thing
from sqlalchemy import select

NOW = datetime(2026, 12, 7, 18, 0, tzinfo=UTC)
HOME = "made.home"
POLICY = replace(
    DEFAULT_POLICY,
    known=DEFAULT_POLICY.known | {HOME},
    kinds=MappingProxyType(
        {HOME: OpenKind(HOME, False, False, True, False, MappingProxyType({}), "The house.")}
    ),
)
GESTURE = DescribedAction("core", HOME, None, "read", "household", {"for_house": True})
# The same gesture for the person of the turn (not for the house).
THEIR_GESTURE = DescribedAction("core", HOME, None, "read", "household", {"for_house": False})


class FakeJudge:
    """Answers ``verdict`` and keeps what it was asked."""

    def __init__(self, verdict: Verdict | None = None) -> None:
        self.verdict = verdict or Verdict("do")
        self.asked: list[tuple[Question, NoRule, str]] = []

    async def __call__(
        self, question: Question, why: NoRule, action: DescribedAction, case: str
    ) -> Verdict:
        self.asked.append((question, why, case))
        return self.verdict


async def _person(session, name: str, role: str = "adult", *, child: bool = False) -> Person:
    person = Person(display_name=name, role=role, is_child=child or role == "child")
    session.add(person)
    await session.flush()
    await grants.start_person(session, person, domo_actor())
    return person


def _actor(person: Person, **marks: object) -> Actor:
    return Actor(person.id, person.role, child=person.is_child, **marks)  # type: ignore[arg-type]


@pytest.fixture
async def house(session):
    owner = await _person(session, "the owner", "owner")
    alex = await _person(session, "Alex")
    sam = await _person(session, "Sam", "child")
    tool = MadeTool(name="home", description="The house.", parameters={"type": "object"})
    session.add(tool)
    await session.flush()
    living = Place(name="Living room", names=[], pinned=[])
    kitchen = Place(name="Kitchen", names=[], pinned=[])
    office = Place(name="Office", names=[], pinned=[], owner_person_id=owner.id)
    hall = Place(name="Hall", names=[], pinned=[])
    session.add_all([living, kitchen, office, hall])
    await session.flush()

    def thing(source: str, kind: str, place: Place) -> Thing:
        return Thing(tool_id=tool.id, source_id=source, kind=kind, place_id=place.id,
                     names=[], can=[], pinned=[], state={"state": "off"}, state_at=NOW)  # fmt: skip

    light = thing("light.living", "light", living)
    oven = thing("switch.oven", "switch", kitchen)
    oven.harms_or_opens = "harms"
    door = thing("lock.front", "lock", hall)
    desk = thing("light.desk", "light", office)
    sensor = thing("binary_sensor.kitchen", "binary_sensor", kitchen)
    session.add_all([light, oven, door, desk, sensor])
    await session.flush()
    return {
        "owner": owner, "alex": alex, "sam": sam, "living": living, "kitchen": kitchen,
        "office": office, "hall": hall, "light": light, "oven": oven, "door": door, "desk": desk,
        "sensor": sensor,
    }  # fmt: skip


def _perceived(person: Person, house: dict, since: datetime) -> Presence:
    """``person`` in the kitchen, as the kitchen's sensor perceived it."""
    return Presence(
        person_id=person.id,
        place_id=house["kitchen"].id,
        source="house_system",
        detail=str(house["sensor"].id),
        sure=0.75,
        since=since,
    )


async def _decide(session, asking: Asking, judge=None, **more: object):
    return await decide_now(
        session,
        asking,
        GESTURE,
        POLICY,
        judge or FakeJudge(),
        NOW,
        **more,  # type: ignore[arg-type]
    )


async def test_a_new_person_holds_the_starting_role_of_their_kind(session, house):
    held = await session.scalars(
        select(PersonRole.role_id).where(PersonRole.person_id == house["sam"].id)
    )
    assert list(held) == [STARTING_ROLES["child"]]
    owners = await session.scalars(
        select(PersonRole.role_id).where(PersonRole.person_id == house["owner"].id)
    )
    assert list(owners) == []


async def test_a_voice_in_the_living_room_lights_it_without_a_model(session, house):
    judge = FakeJudge()
    asking = Asking(_actor(house["alex"]), "voice", house["living"].id, things=(house["light"].id,))
    outcome = await _decide(session, asking, judge)
    assert isinstance(outcome, Go) and outcome.by == "natural"
    assert outcome.model_calls == 0 and outcome.steps <= 5 and judge.asked == []


async def test_a_written_message_reads_a_fresh_presence_of_the_house(session, house):
    alex = house["alex"]
    session.add(_perceived(alex, house, NOW - timedelta(minutes=5)))
    await session.flush()
    asking = Asking(_actor(alex), "written", things=(house["light"].id,))
    assert isinstance(await _decide(session, asking), Go)


async def test_an_old_presence_of_the_house_gives_nothing(session, house):
    alex = house["alex"]
    house["sensor"].state_at = NOW - timedelta(hours=2)
    session.add(_perceived(alex, house, NOW - timedelta(hours=2)))
    await session.flush()
    judge = FakeJudge(Verdict("ask"))
    asking = Asking(_actor(alex), "written", things=(house["light"].id,))
    outcome = await _decide(session, asking, judge)
    assert isinstance(outcome, Ask) and outcome.model_calls == 1
    assert judge.asked[0][1].why == ("where they are is not known",)


def _listen(house, *, state: str, last_event_at=None, held: bool = True) -> Listen:
    """A listen of the house's tool (the tool of every thing of ``house``); ``held``: the
    gatekeeper holds it now (``madetools.held``), when it is open."""
    listen = Listen(
        id=uuid4(), tool_id=house["sensor"].tool_id, url="wss://home.example/api/websocket",
        opening=[], keep={}, when={}, operation="watch", state=state,
        opened_at=NOW - timedelta(hours=3), last_event_at=last_event_at,
    )  # fmt: skip
    if state == "open" and held:
        held_now(listen.id)
    return listen


async def test_a_presence_that_does_not_change_is_read_while_its_tool_listens(session, house):
    # Design 3.7 as amended: the last reading is not the last change. A sensor that saw Alex in
    # the kitchen two hours ago and has said nothing since is still read: its tool listens.
    alex = house["alex"]
    house["sensor"].state_at = NOW - timedelta(hours=2)
    session.add(_perceived(alex, house, NOW - timedelta(hours=2)))
    session.add(_listen(house, state="open"))
    await session.flush()
    judge = FakeJudge(Verdict("ask"))
    asking = Asking(_actor(alex), "written", things=(house["light"].id,))
    outcome = await _decide(session, asking, judge)
    assert isinstance(outcome, Go) and outcome.by == "natural" and judge.asked == []


async def test_a_listen_open_but_not_connected_keeps_no_presence_fresh(session, house):
    # Review W4: "open" is the row's wish; only a listen the gatekeeper holds now reads the thing
    # now. Open and never connected, a sensor that saw Alex two hours ago is not read.
    alex = house["alex"]
    house["sensor"].state_at = NOW - timedelta(hours=2)
    session.add(_perceived(alex, house, NOW - timedelta(hours=2)))
    session.add(_listen(house, state="open", held=False))
    await session.flush()
    asking = Asking(_actor(alex), "written", things=(house["light"].id,))
    outcome = await _decide(session, asking, FakeJudge(Verdict("ask")))
    assert not (isinstance(outcome, Go) and outcome.by == "natural"), outcome


async def test_a_presence_is_fresh_a_quarter_of_an_hour_after_its_listen_stops(session, house):
    alex = house["alex"]
    house["sensor"].state_at = NOW - timedelta(hours=2)
    session.add(_perceived(alex, house, NOW - timedelta(hours=2)))
    listen = _listen(house, state="closed", last_event_at=NOW - timedelta(minutes=10))
    session.add(listen)
    await session.flush()
    asking = Asking(_actor(alex), "written", things=(house["light"].id,))
    outcome = await _decide(session, asking, FakeJudge(Verdict("ask")))
    assert isinstance(outcome, Go) and outcome.by == "natural"
    # Twenty minutes after the listen last heard something: no longer fresh.
    listen.last_event_at = NOW - timedelta(minutes=20)
    await session.flush()
    judge = FakeJudge(Verdict("ask"))
    outcome = await _decide(session, asking, judge)
    assert isinstance(outcome, Ask) and judge.asked[0][1].why == ("where they are is not known",)


async def test_a_thing_seen_at_its_tool_s_last_sync_is_read_then(session, house):
    # A tool that does not listen: the thing is read at its tool's last sync (``seen_at``).
    alex = house["alex"]
    house["sensor"].state_at = NOW - timedelta(hours=2)
    house["sensor"].seen_at = NOW - timedelta(minutes=5)
    session.add(_perceived(alex, house, NOW - timedelta(hours=2)))
    await session.flush()
    asking = Asking(_actor(alex), "written", things=(house["light"].id,))
    outcome = await _decide(session, asking, FakeJudge(Verdict("ask")))
    assert isinstance(outcome, Go) and outcome.by == "natural"


async def test_what_someone_said_never_places_a_person(session, house):
    alex = house["alex"]
    session.add(Presence(person_id=alex.id, place_id=house["living"].id, source="told",
                         sure=0.9, since=NOW))  # fmt: skip
    await session.flush()
    judge = FakeJudge(Verdict("do_not", reason="nobody knows where he is"))
    outcome = await _decide(session, Asking(_actor(alex), things=(house["light"].id,)), judge)
    assert isinstance(outcome, Stop) and outcome.reason == "judge"


async def test_the_judge_is_asked_once_and_the_code_says_whom_to_ask(session, house):
    judge = FakeJudge(Verdict("ask", reason="the door opens the house"))
    asking = Asking(_actor(house["alex"]), "voice", house["hall"].id, things=(house["door"].id,))
    outcome = await _decide(session, asking, judge)
    assert isinstance(outcome, Ask)
    assert (outcome.ask, outcome.approver, outcome.concerned_id) == (
        "yes", "owner", house["owner"].id,
    )  # fmt: skip
    assert len(judge.asked) == 1 and outcome.model_calls == 1 and outcome.steps <= 5


async def test_a_child_asks_an_adult_for_the_house(session, house):
    judge = FakeJudge(Verdict("ask"))
    asking = Asking(_actor(house["sam"]), "voice", house["hall"].id, things=(house["door"].id,))
    outcome = await _decide(session, asking, judge)
    assert isinstance(outcome, Ask) and outcome.approver == "adult" and outcome.concerned_id is None


async def test_an_unsure_voice_proves_who_it_is_for_the_door(session, house):
    # The owner's voice, unsure, proves who it is; another adult's never answers for the house's
    # door with their own proof (review W2): the owner says yes.
    judge = FakeJudge(Verdict("ask", doubt="who"))
    owner = _actor(house["owner"], standing="unsure")
    asking = Asking(owner, "voice", house["hall"].id, things=(house["door"].id,))
    outcome = await _decide(session, asking, judge)
    assert isinstance(outcome, Ask) and outcome.ask == "proof" and outcome.approver == "self"
    unsure = _actor(house["alex"], standing="unsure")
    asking = Asking(unsure, "voice", house["hall"].id, things=(house["door"].id,))
    outcome = await _decide(session, asking, judge)
    assert isinstance(outcome, Ask) and (outcome.ask, outcome.approver) == ("yes", "owner")


async def test_an_unsure_voice_that_invites_proves_who_it_is(session, house):
    # B6 (R15, R77): an invitation opens the house: from a voice the house is not sure of, the
    # judge's doubt on who speaks asks a proof, never a plain yes of the same voice; taken for
    # another adult than the owner, the owner's yes (review W2).
    judge = FakeJudge(Verdict("ask", doubt="who"))
    unsure = _actor(house["alex"], standing="unsure")
    invite = DescribedAction("core", "household.invite", "Tom", "write", "household", {})
    outcome = await decide_now(
        session, Asking(unsure, "voice", house["hall"].id), invite, POLICY, judge, NOW
    )
    assert isinstance(outcome, Ask) and (outcome.ask, outcome.approver) == ("yes", "owner")
    owner = _actor(house["owner"], standing="unsure")
    outcome = await decide_now(
        session, Asking(owner, "voice", house["hall"].id), invite, POLICY, judge, NOW
    )
    assert isinstance(outcome, Ask) and (outcome.ask, outcome.approver) == ("proof", "self")


async def test_someone_elses_room_asks_its_owner(session, house):
    judge = FakeJudge(Verdict("ask"))
    asking = Asking(_actor(house["alex"]), "voice", house["living"].id, things=(house["desk"].id,))
    outcome = await _decide(session, asking, judge)
    assert isinstance(outcome, Ask) and outcome.concerned_id == house["owner"].id


async def test_a_doubt_on_who_speaks_never_lets_them_answer_for_someone_else(session, house):
    # The judge's "ask who" asks a proof of the speaker only where their own yes would do: a
    # child's gesture still waits for an adult (a child who proves who he is does not turn the
    # oven on: the live evaluation), someone else's thing for its owner, a lock with words for
    # the one who set it.
    alex, sam = house["alex"], house["sam"]
    who = FakeJudge(Verdict("ask", doubt="who"))
    oven = Asking(_actor(sam), "voice", house["kitchen"].id, things=(house["oven"].id,))
    child = await _decide(session, oven, who)
    assert isinstance(child, Ask) and (child.approver, child.ask) == ("adult", "yes")
    desk = Asking(_actor(alex), "voice", house["living"].id, things=(house["desk"].id,))
    theirs = await _decide(session, desk, who)
    assert isinstance(theirs, Ask) and theirs.concerned_id == house["owner"].id
    lock = await grants.set_lock(session, _actor(house["owner"]), On("person", alex.id), "thing",
                                 str(house["light"].id), "not after ten",
                                 Bounds(words="not after ten unless Dana agrees"))  # fmt: skip
    light = Asking(_actor(alex), "voice", house["living"].id, things=(house["light"].id,))
    locked = await _decide(session, light, who)
    assert isinstance(locked, Ask) and locked.rule_id == lock.id
    assert locked.concerned_id == house["owner"].id


async def test_what_harms_in_a_childs_own_room_is_answered_by_an_adult(session, house):
    # Review N10: Sam's own heater in his own room: the judge's ask is never his to answer, nor
    # a voice's taken, unsurely, for him.
    sam = house["sam"]
    heater = Thing(tool_id=house["oven"].tool_id, source_id="switch.heater", kind="switch",
                   place_id=house["living"].id, names=[], can=[], pinned=[],
                   state={"state": "off"}, state_at=NOW, owner_person_id=sam.id,
                   harms_or_opens="harms")  # fmt: skip
    session.add(heater)
    await session.flush()
    asks = FakeJudge(Verdict("ask"))
    for actor in (_actor(sam), _actor(sam, standing="unsure")):
        asking = Asking(actor, "voice", house["living"].id, things=(heater.id,))
        found = await decide_now(session, asking, THEIR_GESTURE, POLICY, asks, NOW)
        assert isinstance(found, Ask) and (found.approver, found.ask) == ("adult", "yes"), found


async def test_a_childs_gesture_whose_things_are_not_known_is_answered_by_an_adult(session, house):
    # Review-3 T1: a gesture that does not say on what it acts may be on what harms or opens:
    # the judge's ask on it is never the child's own to answer.
    asks = FakeJudge(Verdict("ask"))
    unread = Asking(_actor(house["sam"]), "voice", house["living"].id, things_unread=True)
    found = await decide_now(session, unread, THEIR_GESTURE, POLICY, asks, NOW)
    assert isinstance(found, Ask) and (found.approver, found.ask) == ("adult", "yes"), found


async def test_a_lock_with_words_the_assistant_set_is_answered_by_the_owner(session, house):
    # Review I1: a lock with words he set has no person behind it; the one it holds back never
    # answers it.
    sam = house["sam"]
    lock = await grants.set_lock(session, domo_actor(), On("person", sam.id), "thing",
                                 str(house["light"].id), "not after nine",
                                 Bounds(words="not after nine unless homework done"))  # fmt: skip
    light = Asking(_actor(sam), "voice", house["living"].id, things=(house["light"].id,))
    found = await _decide(session, light, FakeJudge(Verdict("ask")))
    assert isinstance(found, Ask) and found.rule_id == lock.id
    assert (found.approver, found.concerned_id) == ("owner", house["owner"].id)


async def test_the_owner_away_does_not_act_unread_on_the_house_by_himself(session, house):
    # Review N6: away, what harms or opens goes to the judge (3.6); a gesture that does not say
    # on what may be on it.
    away = Asking(_actor(house["owner"]), "written", None, things_unread=True)
    found = await _decide(session, away, FakeJudge(Verdict("ask")))
    assert not isinstance(found, Go) or found.by != "owner", found


async def test_a_key_on_the_tool_never_passes_a_lock_on_things_it_does_not_say(session, house):
    # Review W1: Alex holds a key on the whole house tool; the front door is locked for him. A
    # gesture whose things are not said may be on the door: the key does not pass it.
    alex = house["alex"]
    await grants.give(session, _actor(house["owner"]), On("person", alex.id), "type", "made.home",
                      "the house")  # fmt: skip
    await grants.set_lock(session, _actor(house["owner"]), On("person", alex.id), "thing",
                          str(house["door"].id), "not the door")  # fmt: skip
    unread = Asking(_actor(alex), "voice", house["living"].id, things_unread=True)
    found = await _decide(session, unread, FakeJudge(Verdict("ask")))
    assert not isinstance(found, Go), found


async def test_a_doubt_on_who_asks_for_the_house_is_answered_by_the_owner(session, house):
    # Review W2: an unsure voice taken for an adult who is not the owner, on the front door of
    # the house: their own proof would answer for the house. The owner says yes, as without the
    # doubt.
    alex = house["alex"]
    door = Asking(_actor(alex, standing="unsure"), "voice", house["living"].id,
                  things=(house["door"].id,))  # fmt: skip
    found = await _decide(session, door, FakeJudge(Verdict("ask", "who")))
    assert isinstance(found, Ask), found
    assert (found.approver, found.concerned_id) == ("owner", house["owner"].id), found


async def test_a_lock_set_by_an_adult_on_a_child_wins(session, house):
    alex, sam = house["alex"], house["sam"]
    lock = await grants.set_lock(session, _actor(alex), On("person", sam.id), "thing",
                                 str(house["light"].id), "bedtime")  # fmt: skip
    judge = FakeJudge()
    asking = Asking(_actor(sam), "voice", house["living"].id, things=(house["light"].id,))
    outcome = await _decide(session, asking, judge)
    assert isinstance(outcome, Stop) and outcome.rule_id == lock.id and judge.asked == []


async def test_a_timed_lock_reads_the_households_time_when_none_is_given(session, house):
    # B8: a caller that gives no local time does not leave a timed lock always holding: the
    # household's time zone is read. NOW is 18:00 UTC, 08:00 in Honolulu (UTC-10).
    alex, sam = house["alex"], house["sam"]
    await update_policy_setting(
        session, key="household.time_zone", value="Pacific/Honolulu", by=house["owner"].id,
        now=NOW,
    )  # fmt: skip
    lock = await grants.set_lock(session, _actor(alex), On("person", sam.id), "thing",
                                 str(house["light"].id), "bedtime",
                                 Bounds(hours=(20 * 60, 7 * 60)))  # fmt: skip
    asking = Asking(_actor(sam), "voice", house["living"].id, things=(house["light"].id,))
    outcome = await _decide(session, asking, FakeJudge(Verdict("do")))
    assert not (isinstance(outcome, Stop) and outcome.rule_id == lock.id), outcome


async def test_a_lock_yields_only_in_a_real_emergency_and_the_owner_is_told(session, house):
    sam = house["sam"]
    await grants.set_lock(session, _actor(house["owner"]), On("person", sam.id), "thing",
                          str(house["door"].id), "not alone")  # fmt: skip
    asking = Asking(_actor(sam), "voice", house["hall"].id, things=(house["door"].id,))
    calm = await _decide(session, asking, FakeJudge(Verdict("do")))
    assert isinstance(calm, Stop)
    fire = await _decide(session, asking, FakeJudge(Verdict("do")), emergency=True)
    assert isinstance(fire, Go) and fire.tell_owner and fire.model_calls == 1
    silent = await _decide(session, asking, FakeJudge(Verdict("do", fallback=True)), emergency=True)
    assert isinstance(silent, Stop)


async def test_ask_me_first_reaches_the_judge_in_a_real_emergency(session, house):
    # B2: the parent away, a fire, the door: an "ask me first" yields as a lock does.
    sam = house["sam"]
    await grants.set_lock(session, _actor(house["owner"]), On("person", sam.id), "thing",
                          str(house["door"].id), "ask me", ask_me_first=True)  # fmt: skip
    asking = Asking(_actor(sam), "voice", house["hall"].id, things=(house["door"].id,))
    calm = FakeJudge(Verdict("do"))
    assert isinstance(await _decide(session, asking, calm), Ask) and calm.asked == []
    fire = await _decide(session, asking, FakeJudge(Verdict("do")), emergency=True)
    assert isinstance(fire, Go) and fire.tell_owner and fire.model_calls == 1
    silent = await _decide(session, asking, FakeJudge(Verdict("do", fallback=True)), emergency=True)
    assert isinstance(silent, Ask) and silent.concerned_id == house["owner"].id


async def test_ask_me_first_asks_the_one_who_set_it(session, house):
    alex = house["alex"]
    await grants.set_lock(session, _actor(house["owner"]), On("everyone"), "thing",
                          str(house["light"].id), "my lamp", ask_me_first=True)  # fmt: skip
    asking = Asking(_actor(alex), "voice", house["living"].id, things=(house["light"].id,))
    outcome = await _decide(session, asking)
    assert isinstance(outcome, Ask) and outcome.concerned_id == house["owner"].id
    assert outcome.model_calls == 0


async def test_a_grant_from_the_owner_opens_the_door_on_site(session, house):
    alex = house["alex"]
    await grants.give(session, _actor(house["owner"]), On("person", alex.id), "thing",
                      str(house["door"].id), "the keys", Bounds(on_site=True))  # fmt: skip
    at_door = Asking(_actor(alex), "voice", house["hall"].id, things=(house["door"].id,))
    away = Asking(_actor(alex), "written", things=(house["door"].id,))
    assert isinstance(await _decide(session, at_door), Go)
    assert isinstance(await _decide(session, away, FakeJudge(Verdict("ask"))), Ask)


async def test_a_grant_given_a_number_of_times_runs_out(session, house):
    # A grant with times and no period is counted in all: each act it lets through uses one,
    # and once used up it lets nothing through (it never counted before: review of the wave).
    alex = house["alex"]
    await grants.give(session, _actor(house["owner"]), On("person", alex.id), "thing",
                      str(house["door"].id), "twice", Bounds(times=2))  # fmt: skip
    asking = Asking(_actor(alex), "voice", house["hall"].id, things=(house["door"].id,))
    assert [isinstance(await _decide(session, asking), Go) for _ in range(2)] == [True, True]
    third = await _decide(session, asking, FakeJudge(Verdict("ask")))
    assert not isinstance(third, Go)


async def test_a_role_grant_reaches_whoever_holds_it(session, house):
    alex = house["alex"]
    await grants.give(session, domo_actor(), On("role", role_id=STARTING_ROLES["adult"]), "thing",
                      str(house["door"].id), "adults open the door")  # fmt: skip
    asking = Asking(_actor(alex), "voice", house["hall"].id, things=(house["door"].id,))
    assert isinstance(await _decide(session, asking), Go)


async def test_who_may_write_access(session, house):
    owner, alex, sam = house["owner"], house["alex"], house["sam"]
    with pytest.raises(NotAllowed):
        await grants.give(session, _actor(alex), On("person", sam.id), "thing",
                          str(house["door"].id), "the house is not hers")  # fmt: skip
    with pytest.raises(NotAllowed):
        await grants.give(session, domo_actor(), On("person", alex.id), "kind", "lock", "direct")
    with pytest.raises(NotAllowed):
        await grants.set_lock(session, _actor(sam), On("person", alex.id), "all", "", "no")
    with pytest.raises(NotAllowed):
        await grants.set_lock(session, _actor(alex), On("person", owner.id), "all", "", "no")
    # Anyone locks what is theirs: the owner's office.
    lock = await grants.set_lock(session, _actor(owner), On("everyone"), "place",
                                 str(house["office"].id), "my office")  # fmt: skip
    with pytest.raises(NotAllowed):
        await grants.end(session, _actor(alex), lock, NOW)
    with pytest.raises(NotAllowed):
        await grants.end(session, domo_actor(), lock, NOW)
    await grants.end(session, _actor(owner), lock, NOW)
    assert lock.ended_at == NOW


async def test_an_ended_lock_holds_no_more(session, house):
    sam = house["sam"]
    lock = await grants.set_lock(session, _actor(house["alex"]), On("person", sam.id), "thing",
                                 str(house["light"].id), "bedtime")  # fmt: skip
    await grants.end(session, _actor(house["alex"]), lock, NOW)
    asking = Asking(_actor(sam), "voice", house["living"].id, things=(house["light"].id,))
    assert isinstance(await _decide(session, asking), Go)


def test_a_type_the_subjects_do_not_declare_is_the_houses():
    alex = Actor(uuid4(), "adult")
    house_set = DescribedAction("core", "house.set", None, "permissions", "household")
    rename = DescribedAction("core", "texts.rewrite", None, "self_profile", "household")
    assert whose_of(house_set, alex) == ("house", None)
    assert whose_of(rename, alex) == ("person", alex.person_id)


async def test_a_microphone_heard_earlier_meets_no_condition(session, house):
    alex, sam = house["alex"], house["sam"]
    session.add(Presence(person_id=alex.id, place_id=house["kitchen"].id, source="microphone",
                         sure=0.9, since=NOW - timedelta(minutes=5)))  # fmt: skip
    await session.flush()
    await grants.give(session, _actor(house["owner"]), On("person", sam.id), "thing",
                      str(house["oven"].id), "with a parent",
                      Bounds(present_person_id=alex.id, present_where="room"))  # fmt: skip
    asking = Asking(_actor(sam), "voice", house["kitchen"].id, things=(house["oven"].id,))
    assert isinstance(await _decide(session, asking, FakeJudge(Verdict("ask"))), Ask)


async def test_nobody_locks_the_owner(session, house):
    owner, alex = house["owner"], house["alex"]
    await grants.set_lock(session, domo_actor(), On("everyone"), "thing",
                          str(house["light"].id), "quiet hours")  # fmt: skip
    with pytest.raises(NotAllowed):
        await grants.set_lock(session, domo_actor(), On("person", owner.id), "all", "", "no")
    asking = Asking(_actor(owner), "voice", house["living"].id, things=(house["light"].id,))
    assert isinstance(await _decide(session, asking), Go)
    theirs = Asking(_actor(alex), "voice", house["living"].id, things=(house["light"].id,))
    assert isinstance(await _decide(session, theirs), Stop)


async def test_the_starting_bundles_let_a_child_keep_a_memory_without_the_judge(session, house):
    judge = FakeJudge(Verdict("do_not"))
    keep = DescribedAction("core", "memory.keep", None, "self_profile", "household")
    outcome = await decide_now(session, Asking(_actor(house["sam"])), keep, POLICY, judge, NOW)
    assert isinstance(outcome, Go) and judge.asked == []


def test_the_starting_marks_are_the_design_s():
    # Design 3.7 as amended, on the kinds a house system gives (review W7): harms, the water
    # heater; opens, a lock, the garage door, the alarm; a thermostat is neither. An oven or a
    # space heater comes as a switch: the assistant marks it, the first sync telling him how.
    from domo_core.access.marks import danger

    assert danger("water_heater", None) == "harms"
    assert danger("switch", None) == "no"
    assert danger("switch", "harms") == "harms"
    assert [danger(kind, None) for kind in ("lock", "garage_door", "alarm_control_panel")] == [
        "opens"
    ] * 3
    assert danger("climate", None) == "no"


async def test_a_lock_on_someone_binds_an_unsure_voice(session, house):
    # Design 3.8, "une voix pas sûre" (review I6, R71): the lock that replaced the setting binds a
    # voice the house is not sure of, which may be someone it does not know; a sure voice is free.
    await grants.set_lock(
        session, _actor(house["owner"]), On("someone"), "type", GESTURE.action_type, "not unknown"
    )
    await session.flush()
    things = (house["light"].id,)
    unsure = Asking(
        _actor(house["alex"], standing="unsure"), "voice", house["living"].id, things=things
    )
    outcome = await _decide(session, unsure, FakeJudge(Verdict("do")))
    assert isinstance(outcome, Stop) and outcome.reason == "lock"
    sure = Asking(_actor(house["alex"]), "voice", house["living"].id, things=things)
    assert isinstance(await _decide(session, sure, FakeJudge(Verdict("do"))), Go)


async def test_a_requesters_own_yes_is_read_as_who_they_are_now(session, house):
    # Review W8: Sam's own yes to his request to turn the oven on is read as who he is now, a
    # child: an adult says yes, never his own yes alone.
    sam = house["sam"]
    found = await at_the_yes(
        session, _actor(sam), GESTURE, POLICY, FakeJudge(Verdict("do")), NOW,
        (house["oven"].id,), answered=frozenset({sam.id}),
    )  # fmt: skip
    assert isinstance(found, Ask) and found.approver == "adult", found
    # An adult's own yes to a gesture of their own: theirs is enough.
    alex = house["alex"]
    found = await at_the_yes(
        session, _actor(alex), THEIR_GESTURE, POLICY, FakeJudge(Verdict("ask")), NOW,
        answered=frozenset({alex.id}),
    )  # fmt: skip
    assert isinstance(found, Go), found


async def test_his_idea_at_the_yes_reads_the_speaker_s_locks_on_its_things(session, house):
    """Review A2: the yes to an idea of his made in someone's turn reads the locks set for them
    on the things it touches, not only those on the act."""
    from domo_core.confirmations.decisions import Allow, Refuse
    from domo_core.confirmations.service import idea_decided_with_the_speaker

    alex, sam = house["alex"], house["sam"]
    await grants.set_lock(session, _actor(alex), On("person", sam.id), "thing",
                          str(house["light"].id), "bedtime")  # fmt: skip
    light = (house["light"].id,)
    held = await idea_decided_with_the_speaker(
        session, _actor(sam), GESTURE, POLICY, Allow(), NOW, light
    )
    assert isinstance(held, Refuse)
    elsewhere = await idea_decided_with_the_speaker(
        session, _actor(sam), GESTURE, POLICY, Allow(), NOW, (house["door"].id,)
    )
    assert isinstance(elsewhere, Allow)


async def test_a_step_reads_the_locks_that_ask_set_since_its_chain_was_asked(session, house):
    """Review A2: a chain's step stops on a lock with words or an "ask me first" set since the
    chain was asked (nobody can be asked while it runs); one set before was read then."""
    from domo_core.access.again import held_back

    alex, sam = house["alex"], house["sam"]
    from sqlalchemy import func

    asked_at = await session.scalar(select(func.clock_timestamp()))
    assert asked_at is not None
    lock = await grants.set_lock(session, _actor(alex), On("person", sam.id), "thing",
                                 str(house["light"].id), "after dinner",
                                 Bounds(words="after dinner only"))  # fmt: skip
    light = (house["light"].id,)
    since = await held_back(session, _actor(sam), GESTURE, POLICY, NOW, light, since=asked_at)
    assert since is not None and since.rule_id == lock.id
    before = await held_back(
        session, _actor(sam), GESTURE, POLICY, NOW, light, since=asked_at + timedelta(days=1)
    )
    assert before is None


async def test_an_older_ask_me_first_never_hides_a_lock_with_words_set_since(session, house):
    """Review-3 X8: the step reads every lock set since its chain was asked, not only the one
    that holds it back first: an older "ask me first" (read when it was decided) does not hide
    a newer lock with words."""
    from domo_core.access.again import held_back
    from sqlalchemy import func

    alex, sam = house["alex"], house["sam"]
    light = (house["light"].id,)
    await grants.set_lock(session, _actor(alex), On("person", sam.id), "thing",
                          str(house["light"].id), "ask me", ask_me_first=True)  # fmt: skip
    asked_at = await session.scalar(select(func.clock_timestamp()))
    assert asked_at is not None
    newer = await grants.set_lock(session, _actor(alex), On("person", sam.id), "thing",
                                  str(house["light"].id), "after dinner",
                                  Bounds(words="after dinner only"))  # fmt: skip
    held = await held_back(session, _actor(sam), GESTURE, POLICY, NOW, light, since=asked_at)
    assert held is not None and held.rule_id == newer.id


async def test_his_idea_at_the_yes_reads_a_lock_with_words_set_since_it_was_asked(session, house):
    """Review-3 X8: the idea path passes when it was asked: a lock with words set on the speaker
    since then holds it back, as a chain's step."""
    from domo_core.confirmations.decisions import Allow, Refuse
    from domo_core.confirmations.service import idea_decided_with_the_speaker
    from sqlalchemy import func

    alex, sam = house["alex"], house["sam"]
    asked_at = await session.scalar(select(func.clock_timestamp()))
    assert asked_at is not None
    await grants.set_lock(session, _actor(alex), On("person", sam.id), "thing",
                          str(house["light"].id), "after dinner",
                          Bounds(words="after dinner only"))  # fmt: skip
    held = await idea_decided_with_the_speaker(
        session, _actor(sam), GESTURE, POLICY, Allow(), NOW, (house["light"].id,), since=asked_at
    )
    assert isinstance(held, Refuse)


# --- Ruling 5 of the third check: the real paths ``support_batch1.judged_for`` stands for -----


async def test_an_act_with_no_rule_reaches_the_judge_with_no_lock(session, house):
    # No rule on the front door for an adult: the judge is asked with no lock behind it, and his
    # do lets it go.
    judge = FakeJudge(Verdict("do"))
    asking = Asking(_actor(house["alex"]), "voice", house["hall"].id, things=(house["door"].id,))
    outcome = await _decide(session, asking, judge)
    assert isinstance(outcome, Go) and outcome.by == "judge" and outcome.rule_id is None
    [(_, why, _)] = judge.asked
    assert why.lock_ids == () and why.words == ()


async def test_a_lock_with_words_someone_else_set_asks_that_setter(session, house):
    # Alex set a lock with words on Sam's lamp: the judge's ask goes to Alex, never to Sam.
    alex, sam = house["alex"], house["sam"]
    lock = await grants.set_lock(session, _actor(alex), On("person", sam.id), "thing",
                                 str(house["light"].id), "not after nine",
                                 Bounds(words="not after nine unless homework done"))  # fmt: skip
    judge = FakeJudge(Verdict("ask"))
    asking = Asking(_actor(sam), "voice", house["living"].id, things=(house["light"].id,))
    found = await _decide(session, asking, judge)
    assert isinstance(found, Ask) and found.rule_id == lock.id
    assert found.concerned_id == alex.id
    [(_, why, _)] = judge.asked
    assert why.lock_ids == (lock.id,)


async def test_the_judge_reads_a_lock_with_words_again_at_the_yes(session, house):
    # At the yes, a lock with words on the request's thing is read by the judge again: his
    # do_not stops it, whoever said yes.
    alex, sam = house["alex"], house["sam"]
    lock = await grants.set_lock(session, _actor(alex), On("person", sam.id), "thing",
                                 str(house["light"].id), "not after nine",
                                 Bounds(words="not after nine unless homework done"))  # fmt: skip
    judge = FakeJudge(Verdict("do_not", reason="it is ten"))
    found = await at_the_yes(
        session, _actor(sam), GESTURE, POLICY, judge, NOW, (house["light"].id,),
        answered=frozenset({house["owner"].id}),
    )  # fmt: skip
    assert isinstance(found, Stop) and found.reason == "judge"
    [(_, why, _)] = judge.asked
    assert why.lock_ids == (lock.id,)


async def test_the_gate_reads_a_timed_lock_in_utc_when_no_time_zone_is_set(session, house):
    """Review B8: with no time zone set, the gate reads a timed lock in UTC, as ``decide_now``
    does: a lock from 20:00 to 07:00 does not hold at 18:00 UTC, and holds at 21:00."""
    from domo_core.access.gate import gate_of

    sam = house["sam"]
    await grants.set_lock(session, _actor(house["alex"]), On("person", sam.id), "type", HOME,
                          "bedtime", Bounds(hours=(20 * 60, 7 * 60)))  # fmt: skip
    day = await gate_of(session, _actor(sam), POLICY, NOW)
    assert day.open(HOME)
    night = await gate_of(session, _actor(sam), POLICY, NOW + timedelta(hours=3))
    assert not night.open(HOME)


async def test_a_timed_lock_follows_the_household_s_summer_time(session, house):
    """Review B8: the household's time zone with its summer time. In Brussels a lock from 20:00
    to 07:00 holds at 18:30 UTC in July (20:30 there) and not in January (19:30 there)."""
    sam = house["sam"]
    await update_policy_setting(
        session, key="household.time_zone", value="Europe/Brussels", by=house["owner"].id,
        now=NOW,
    )  # fmt: skip
    lock = await grants.set_lock(session, _actor(house["alex"]), On("person", sam.id), "thing",
                                 str(house["light"].id), "bedtime",
                                 Bounds(hours=(20 * 60, 7 * 60)))  # fmt: skip
    asking = Asking(_actor(sam), "voice", house["living"].id, things=(house["light"].id,))

    async def held_at(at: datetime) -> bool:
        outcome = await decide_now(session, asking, GESTURE, POLICY, FakeJudge(Verdict("do")), at)
        return isinstance(outcome, Stop) and outcome.rule_id == lock.id

    # 18:30 UTC is 20:30 in summer (UTC+2) and 19:30 in winter (UTC+1).
    assert await held_at(datetime(2026, 7, 1, 18, 30, tzinfo=UTC))
    assert not await held_at(datetime(2026, 1, 15, 18, 30, tzinfo=UTC))


async def test_a_thing_s_own_mark_wins_over_its_kind_s_which_wins_over_the_code_s(session, house):
    # Design 3.7 (review C2, minor): a thing's own mark, else the household's on its kind, else
    # the code's; the household never lowers a kind of the code's list, a thing's own mark may.
    from domo_core.access.question import things_of
    from domo_core.world.models import WorldKind

    light, door = house["light"], house["door"]

    async def marks() -> dict[object, str]:
        found = await things_of(session, (light.id, door.id))
        return {facts.id: facts.danger for facts in found}

    assert await marks() == {light.id: "no", door.id: "opens"}
    session.add_all(
        [
            WorldKind(kind="light", harms_or_opens="harms"),
            WorldKind(kind=door.kind, harms_or_opens="no"),
        ]
    )
    await session.flush()
    assert await marks() == {light.id: "harms", door.id: "opens"}
    light.harms_or_opens, door.harms_or_opens = "no", "no"
    await session.flush()
    assert await marks() == {light.id: "no", door.id: "no"}
