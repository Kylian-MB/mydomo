"""What the bench of 0.19.0 found costs a judge's call it should not (review S1, S2).

A non-owner adult typing « allume le salon », with no presence known, had two calls of the judge a
turn: the look at the room, then the act. Reading the state of a common room is anyone's of the
house wherever they are; acting there still asks that they be at home. A name written after a
tool's words went to the judge and waited for the owner: a name is no right.
"""

import uuid

from domo_core.access.level0 import (
    READS,
    Effect,
    NoRule,
    Question,
    ThingFacts,
    Who,
    Yes,
    decide,
)

ROOM = uuid.uuid4()
LAMP = ThingFacts(uuid.uuid4(), "light", ROOM, by_hand=True, danger="no")
TURNED_ON = Effect()


def _who(**marks: bool) -> Who:
    return Who("person", uuid.uuid4(), **marks)  # type: ignore[arg-type]


def _asked(who: Who, effect: Effect, **facts: object) -> Question:
    base: dict[str, object] = {
        "who": who,
        "action_type": "made.home",
        "effect": effect,
        "whose": "house",
        "house_gesture": True,
        "things": (LAMP,),
    }
    return Question(**(base | facts))  # type: ignore[arg-type]


def test_reading_a_common_room_is_anyone_s_of_the_house_wherever_they_are() -> None:
    for who in (_who(adult=True), _who(child=True), _who(owner=True, adult=True)):
        assert decide(_asked(who, READS)) == Yes("natural")


def test_acting_in_a_common_room_still_asks_that_they_be_at_home() -> None:
    assert isinstance(decide(_asked(_who(adult=True), TURNED_ON)), NoRule)


def test_a_guest_or_an_unsure_voice_reads_a_common_room_only_at_home() -> None:
    assert isinstance(decide(_asked(_who(), READS)), NoRule)
    assert isinstance(decide(_asked(_who(adult=True, unsure=True), READS)), NoRule)


def _named(who: Who, **facts: object) -> Question:
    base: dict[str, object] = {"who": who, "action_type": "world.set", "whose": "house"}
    return Question(**(base | facts))  # type: ignore[arg-type]


def test_a_name_or_a_more_careful_mark_is_anyone_s_of_the_house() -> None:
    changed = Effect()
    for who in (_who(adult=True), _who(child=True), _who()):
        assert decide(_named(who, effect=changed)) == Yes("natural"), who
        # A name written after a tool's words is no right either.
        assert decide(_named(who, effect=changed, outside_before=True)) == Yes("natural"), who


def test_what_opens_rights_in_the_world_is_still_judged() -> None:
    opens = Effect(opens_rights=True)
    assert isinstance(decide(_named(_who(adult=True), effect=opens, outside_before=True)), NoRule)
    assert isinstance(decide(_named(_who(child=True), effect=opens)), NoRule)
