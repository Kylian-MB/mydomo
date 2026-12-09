"""Level 0 read as scenes of a house (design of step 3, parts 3.2 and 3.7).

Each test is one sentence of the design: who asks, where, what, and what the code answers alone.
Pure: no database, no clock, no model.
"""

from dataclasses import replace
from datetime import datetime
from uuid import UUID, uuid4

from domo_core.access.level0 import (
    READS,
    AskFirst,
    Effect,
    No,
    NoRule,
    Question,
    Rule,
    ThingFacts,
    Where,
    Who,
    Yes,
    covering_grant,
    decide,
)

LIVING = uuid4()
KITCHEN = uuid4()
HALL = uuid4()
OFFICE = uuid4()
GARAGE = uuid4()

OWNER = Who("person", uuid4(), owner=True, adult=True)
ALEX = Who("person", uuid4(), adult=True)
SAM = Who("person", uuid4(), child=True)
GUEST = Who("person", uuid4())
SOMEONE = Who("someone")
ASSISTANT = Who("assistant")

LIVING_LIGHT = ThingFacts(uuid4(), "light", LIVING, by_hand=True, danger="no")
FRONT_DOOR = ThingFacts(uuid4(), "lock", HALL, by_hand=True, danger="opens")
GARAGE_DOOR = ThingFacts(uuid4(), "garage_door", GARAGE, by_hand=True, danger="opens")
OVEN = ThingFacts(uuid4(), "oven", KITCHEN, by_hand=True, danger="harms")
CONSOLE = ThingFacts(uuid4(), "media_player", LIVING, by_hand=True, danger="no")
OFFICE_LIGHT = ThingFacts(
    uuid4(), "light", OFFICE, by_hand=True, danger="no", place_owner=OWNER.person_id
)

TURN = Effect()  # a gesture that is undone
EVENING = datetime(2026, 12, 7, 21, 0)  # a Monday
SUNDAY = datetime(2026, 12, 13, 10, 0)
NEXT_MONDAY = datetime(2026, 12, 14, 10, 0)


def _in(place: UUID, *, sure: bool = True) -> Where:
    return Where(place, at_home=True, sure=sure)


def _ask(who: Who, *things: ThingFacts, **facts: object) -> Question:
    base: dict[str, object] = {
        "who": who,
        "action_type": "home.act",
        "effect": TURN,
        "whose": "house",
        "house_gesture": True,
        "things": things,
        "now": EVENING,
    }
    base.update(facts)
    return Question(**base)  # type: ignore[arg-type]


def _grant(scope_kind: str, scope: str, **bounds: object) -> Rule:
    return Rule(uuid4(), "grant", scope_kind, scope, **bounds)  # type: ignore[arg-type]


def _lock(scope_kind: str, scope: str, **bounds: object) -> Rule:
    return Rule(uuid4(), "lock", scope_kind, scope, **bounds)  # type: ignore[arg-type]


# --- a voice nobody knows ---------------------------------------------------------------------


def test_a_voice_nobody_knows_lights_the_living_room_it_stands_in() -> None:
    assert decide(_ask(SOMEONE, LIVING_LIGHT, where=_in(LIVING))) == Yes("natural")


def test_a_voice_nobody_knows_never_opens_the_door() -> None:
    answer = decide(_ask(SOMEONE, FRONT_DOOR, where=_in(HALL)))
    assert isinstance(answer, No) and answer.reason == "base"


def test_a_voice_nobody_knows_does_not_read_the_messages() -> None:
    question = Question(SOMEONE, "messages.read", READS, whose="person", where=_in(LIVING))
    answer = decide(question)
    assert isinstance(answer, No) and answer.reason == "base"


def test_a_voice_nobody_knows_and_the_oven_goes_to_the_judge() -> None:
    answer = decide(_ask(SOMEONE, OVEN, where=_in(KITCHEN)))
    assert isinstance(answer, NoRule) and answer.doubt == "who"


# --- natural access ---------------------------------------------------------------------------


def test_a_person_at_home_lights_a_common_room_from_another() -> None:
    assert decide(_ask(ALEX, LIVING_LIGHT, where=_in(KITCHEN))) == Yes("natural")


def test_someone_elses_room_is_not_natural() -> None:
    answer = decide(_ask(ALEX, OFFICE_LIGHT, where=_in(LIVING)))
    assert isinstance(answer, NoRule) and answer.why == ("someone else's",)


def test_the_owner_lights_his_own_office_from_anywhere() -> None:
    assert decide(_ask(OWNER, OFFICE_LIGHT, where=_in(LIVING))) == Yes("natural")


def test_nobody_known_where_goes_to_the_judge() -> None:
    answer = decide(_ask(ALEX, LIVING_LIGHT))
    assert isinstance(answer, NoRule) and answer.why == ("where they are is not known",)


def test_the_door_is_never_natural_even_standing_next_to_it() -> None:
    answer = decide(_ask(ALEX, FRONT_DOOR, where=_in(HALL)))
    assert isinstance(answer, NoRule)


def test_an_adult_in_the_kitchen_turns_the_oven_on() -> None:
    assert decide(_ask(ALEX, OVEN, where=_in(KITCHEN))) == Yes("natural")


def test_a_presence_a_thing_perceived_does_not_open_what_harms() -> None:
    answer = decide(_ask(ALEX, OVEN, where=_in(KITCHEN, sure=False)))
    assert isinstance(answer, NoRule)


def test_what_costs_is_never_natural() -> None:
    answer = decide(_ask(ALEX, LIVING_LIGHT, where=_in(LIVING), effect=Effect(costs=True)))
    assert isinstance(answer, NoRule)


# --- a child ----------------------------------------------------------------------------------


def test_a_child_alone_and_the_oven_goes_to_the_judge() -> None:
    answer = decide(_ask(SAM, OVEN, where=_in(KITCHEN)))
    assert isinstance(answer, NoRule) and answer.doubt == "thing"


def test_a_child_may_use_the_oven_while_a_parent_is_in_the_room() -> None:
    grant = _grant("thing", str(OVEN.id), present_person=ALEX.person_id, present_where="room")
    alone = _ask(SAM, OVEN, where=_in(KITCHEN), rules=(grant,))
    with_parent = _ask(
        SAM, OVEN, where=_in(KITCHEN), rules=(grant,), present=((ALEX.person_id, KITCHEN),)
    )
    assert isinstance(decide(alone), NoRule)
    assert decide(with_parent) == Yes("grant", grant.id)


def test_a_lock_on_the_console_after_eight() -> None:
    lock = _lock("thing", str(CONSOLE.id), hours=(20 * 60, 7 * 60))
    evening = _ask(SAM, CONSOLE, where=_in(LIVING), rules=(lock,))
    afternoon = _ask(
        SAM, CONSOLE, where=_in(LIVING), rules=(lock,), now=datetime(2026, 12, 7, 16, 0)
    )
    assert decide(evening) == No("lock", lock.id)
    assert decide(afternoon) == Yes("natural")


def test_a_window_s_edges_are_to_the_minute_and_past_midnight() -> None:
    # B8: from 20:00 (held) to 07:00 (no longer held), wrapping past midnight.
    lock = _lock("thing", str(CONSOLE.id), hours=(20 * 60, 7 * 60))

    def at(when: datetime) -> object:
        return decide(_ask(SAM, CONSOLE, where=_in(LIVING), rules=(lock,), now=when))

    assert at(datetime(2026, 12, 7, 19, 59)) == Yes("natural")
    assert at(datetime(2026, 12, 7, 20, 0)) == No("lock", lock.id)
    assert at(datetime(2026, 12, 8, 2, 0)) == No("lock", lock.id)
    assert at(datetime(2026, 12, 8, 6, 59)) == No("lock", lock.id)
    assert at(datetime(2026, 12, 8, 7, 0)) == Yes("natural")


def test_a_friday_night_window_holds_into_saturday_morning() -> None:
    # B8: "Friday 22:00 to 06:00" is Friday's night: it holds at 02:00 on Saturday, not at 02:00
    # on Friday (that is Thursday's night).
    friday = 4
    lock = _lock("thing", str(CONSOLE.id), hours=(22 * 60, 6 * 60), weekdays=frozenset({friday}))

    def at(when: datetime) -> object:
        return decide(_ask(SAM, CONSOLE, where=_in(LIVING), rules=(lock,), now=when))

    assert at(datetime(2026, 12, 11, 23, 0)) == No("lock", lock.id)  # Friday 23:00
    assert at(datetime(2026, 12, 12, 2, 0)) == No("lock", lock.id)  # Saturday 02:00
    assert at(datetime(2026, 12, 11, 2, 0)) == Yes("natural")  # Friday 02:00
    assert at(datetime(2026, 12, 12, 23, 0)) == Yes("natural")  # Saturday 23:00


def test_a_lock_lifts_while_a_parent_is_there() -> None:
    lock = _lock("thing", str(CONSOLE.id), present_person=ALEX.person_id, present_where="house")
    alone = _ask(SAM, CONSOLE, where=_in(LIVING), rules=(lock,))
    parent_home = _ask(
        SAM, CONSOLE, where=_in(LIVING), rules=(lock,), present=((ALEX.person_id, KITCHEN),)
    )
    assert decide(alone) == No("lock", lock.id)
    assert decide(parent_home) == Yes("natural")


# --- a guest and a neighbour ------------------------------------------------------------------


def test_a_guest_before_a_locked_office() -> None:
    door = ThingFacts(uuid4(), "lock", OFFICE, by_hand=True, danger="opens")
    lock = _lock("place", str(OFFICE))
    answer = decide(_ask(GUEST, door, where=_in(OFFICE), rules=(lock,)))
    assert answer == No("lock", lock.id)


def test_a_neighbour_opens_the_garage_until_sunday() -> None:
    neighbour = Who("person", uuid4())
    grant = _grant("thing", str(GARAGE_DOOR.id), until=datetime(2026, 12, 14, 0, 0))
    sunday = _ask(neighbour, GARAGE_DOOR, where=_in(GARAGE), rules=(grant,), now=SUNDAY)
    monday = _ask(neighbour, GARAGE_DOOR, where=_in(GARAGE), rules=(grant,), now=NEXT_MONDAY)
    assert decide(sunday) == Yes("grant", grant.id)
    assert isinstance(decide(monday), NoRule)


def test_a_grant_on_site_holds_only_at_home() -> None:
    grant = _grant("thing", str(GARAGE_DOOR.id), on_site=True)
    at_home = _ask(ALEX, GARAGE_DOOR, where=_in(GARAGE), rules=(grant,))
    away = _ask(ALEX, GARAGE_DOOR, rules=(grant,))
    assert decide(at_home) == Yes("grant", grant.id)
    assert isinstance(decide(away), NoRule)


def test_a_grant_counts_its_times() -> None:
    grant = _grant("thing", str(GARAGE_DOOR.id), times=2, used=2)
    assert isinstance(decide(_ask(ALEX, GARAGE_DOOR, rules=(grant,))), NoRule)


def test_a_grant_with_words_goes_to_the_judge_with_them() -> None:
    grant = _grant("thing", str(GARAGE_DOOR.id), words="only for the bicycles")
    answer = decide(_ask(ALEX, GARAGE_DOOR, rules=(grant,)))
    assert isinstance(answer, NoRule) and answer.words == ("only for the bicycles",)


# --- what the presence says -------------------------------------------------------------------


def test_a_written_message_without_a_presence_goes_to_the_judge() -> None:
    # A stale presence leaves the request from nowhere as well: that is gathered, not decided
    # here (``test_access_decide``, the freshness of a presence).
    answer = decide(_ask(ALEX, LIVING_LIGHT, where=Where()))
    assert isinstance(answer, NoRule) and answer.why == ("where they are is not known",)


# --- ask me first, the owner, the assistant ---------------------------------------------------


def test_ask_me_first_asks_the_one_who_set_it() -> None:
    lock = _lock("thing", str(LIVING_LIGHT.id), ask_first_of=OWNER.person_id)
    answer = decide(_ask(ALEX, LIVING_LIGHT, where=_in(LIVING), rules=(lock,)))
    assert answer == AskFirst(OWNER.person_id, lock.id)  # type: ignore[arg-type]


def test_ask_me_first_does_not_ask_the_one_who_set_it() -> None:
    lock = _lock("thing", str(LIVING_LIGHT.id), ask_first_of=OWNER.person_id)
    assert decide(_ask(OWNER, LIVING_LIGHT, where=_in(LIVING), rules=(lock,))) == Yes("natural")


def test_a_lock_on_the_assistant() -> None:
    lock = _lock("kind", "light")
    answer = decide(_ask(ASSISTANT, LIVING_LIGHT, rules=(lock,)))
    assert answer == No("lock", lock.id)


def test_the_assistant_keeps_his_own_book_without_asking() -> None:
    question = Question(ASSISTANT, "memory.write", TURN, whose="assistant")
    assert decide(question) == Yes("assistant")


def test_the_assistant_never_does_what_is_closed_to_him() -> None:
    question = Question(ASSISTANT, "persons.create", TURN, whose="house", closed_to_assistant=True)
    assert isinstance(decide(question), No)


def test_the_owner_alone() -> None:
    question = Question(ALEX, "household.rename", TURN, whose="house", owner_only=True)
    assert decide(question) == No("base", said="it is the owner's alone")
    owner = Question(OWNER, "household.rename", TURN, whose="house", owner_only=True)
    assert decide(owner) == Yes("owner")


def test_the_owner_is_asked_once_before_what_cannot_be_undone() -> None:
    gone = Effect(undoable=False)
    untold = Question(OWNER, "memory.forget_all", gone, whose="person")
    told = Question(OWNER, "memory.forget_all", gone, whose="person", told_irreversible=True)
    assert isinstance(decide(untold), NoRule)
    assert decide(told) == Yes("owner")


def test_a_directive_on_a_person_refuses() -> None:
    question = Question(ALEX, "messages.send", TURN, whose="person", directive_refused=True)
    assert decide(question) == No("directive")


# --- words from outside -----------------------------------------------------------------------


def test_words_from_outside_before_the_garage_go_to_the_judge() -> None:
    grant = _grant("thing", str(GARAGE_DOOR.id))
    after_mail = _ask(ALEX, GARAGE_DOOR, rules=(grant,), outside_before=True)
    without = _ask(ALEX, GARAGE_DOOR, rules=(grant,))
    assert isinstance(decide(after_mail), NoRule)
    assert decide(without) == Yes("grant", grant.id)


def test_a_correction_that_opens_rights_is_the_owner_s_or_the_judge_s() -> None:
    # "This lamp is commanded by hand", "this room is Alex's", after a name a tool wrote.
    grant = _grant("type", "world.set")
    facts = {"action_type": "world.set", "house_gesture": False, "rules": (grant,)}
    opens = Effect(opens_rights=True)
    after_mail = _ask(ALEX, effect=opens, outside_before=True, **facts)
    assert isinstance(decide(after_mail), NoRule)
    # Only the owner writes them; anyone else's goes to the judge, grant or not (3.7).
    assert isinstance(decide(_ask(ALEX, effect=opens, **facts)), NoRule)
    assert decide(_ask(OWNER, effect=opens, **facts)) == Yes("owner")
    # One that opens none (a name) is anyone's of the house, no grant needed (review S2).
    assert decide(_ask(ALEX, outside_before=True, **facts)) == Yes("natural")


def test_words_from_outside_leave_natural_access_alone() -> None:
    question = _ask(ALEX, LIVING_LIGHT, where=_in(LIVING), outside_before=True)
    assert decide(question) == Yes("natural")


# --- a voice the house is unsure of -----------------------------------------------------------


def test_an_unsure_voice_lights_the_room_it_stands_in() -> None:
    unsure = Who("person", ALEX.person_id, adult=True, unsure=True)
    assert decide(_ask(unsure, LIVING_LIGHT, where=_in(LIVING))) == Yes("natural")


def test_an_unsure_voice_and_the_door_doubts_who_speaks() -> None:
    unsure = Who("person", ALEX.person_id, adult=True, unsure=True)
    grant = _grant("thing", str(FRONT_DOOR.id))
    answer = decide(_ask(unsure, FRONT_DOOR, where=_in(HALL), rules=(grant,)))
    assert isinstance(answer, NoRule) and answer.doubt == "who"


# --- several things ---------------------------------------------------------------------------


def test_several_things_the_strictest_wins() -> None:
    lock = _lock("thing", str(CONSOLE.id))
    both = _ask(ALEX, LIVING_LIGHT, CONSOLE, where=_in(LIVING), rules=(lock,))
    assert decide(both) == No("lock", lock.id)


def test_several_things_go_to_the_judge_with_the_ones_without_a_rule() -> None:
    answer = decide(_ask(ALEX, LIVING_LIGHT, OFFICE_LIGHT, where=_in(LIVING)))
    assert isinstance(answer, NoRule) and answer.things == (OFFICE_LIGHT.id,)


# --- what the first reading found -------------------------------------------------------------


def test_the_owner_away_does_not_open_the_door_by_himself() -> None:
    assert isinstance(decide(_ask(OWNER, FRONT_DOOR)), NoRule)
    assert isinstance(decide(_ask(OWNER, OVEN)), NoRule)


def test_the_owner_heard_in_the_hall_opens_the_door() -> None:
    assert decide(_ask(OWNER, FRONT_DOOR, where=_in(HALL))) == Yes("owner")


def test_what_harms_is_natural_only_in_its_room() -> None:
    assert isinstance(decide(_ask(ALEX, OVEN, where=_in(LIVING))), NoRule)


def test_words_from_outside_before_the_oven_go_to_the_judge() -> None:
    answer = decide(_ask(ALEX, OVEN, where=_in(KITCHEN), outside_before=True))
    assert isinstance(answer, NoRule)


def test_a_thing_with_no_room_is_not_in_a_common_room() -> None:
    loose = ThingFacts(uuid4(), "light", None, by_hand=True, danger="no")
    assert isinstance(decide(_ask(GUEST, loose, where=_in(LIVING, sure=False))), NoRule)


def test_the_assistants_things_are_not_natural_for_a_person() -> None:
    question = Question(SAM, "tool.build", TURN, whose="assistant")
    assert isinstance(decide(question), NoRule)


def test_a_lock_with_words_goes_to_the_judge_with_them() -> None:
    lock = _lock("thing", str(CONSOLE.id), words="not before homework")
    answer = decide(_ask(SAM, CONSOLE, where=_in(LIVING), rules=(lock,)))
    assert isinstance(answer, NoRule) and answer.words == ("not before homework",)
    assert answer.lock_ids == (lock.id,)


def test_a_lock_holds_when_the_time_is_unknown() -> None:
    lock = _lock("thing", str(CONSOLE.id), hours=(20 * 60, 7 * 60))
    assert decide(_ask(SAM, CONSOLE, where=_in(LIVING), rules=(lock,), now=None)) == No(
        "lock", lock.id
    )


def test_ask_me_first_never_hides_a_lock() -> None:
    asked = _lock("thing", str(CONSOLE.id), ask_first_of=OWNER.person_id)
    hard = _lock("thing", str(CONSOLE.id))
    answer = decide(_ask(SAM, CONSOLE, where=_in(LIVING), rules=(asked, hard)))
    assert answer == No("lock", hard.id)


def test_a_presence_condition_whose_person_was_removed_holds_nothing() -> None:
    lock = Rule(uuid4(), "lock", "thing", str(CONSOLE.id), present_where="house")
    grant = Rule(uuid4(), "grant", "thing", str(OVEN.id), present_where="room")
    assert decide(_ask(SAM, CONSOLE, where=_in(LIVING), rules=(lock,))) == No("lock", lock.id)
    assert isinstance(decide(_ask(SAM, OVEN, where=_in(KITCHEN), rules=(grant,))), NoRule)


def test_away_a_lock_refuses_a_key_opens_and_nothing_goes_to_the_judge() -> None:
    lock = _lock("thing", str(LIVING_LIGHT.id))
    grant = _grant("thing", str(LIVING_LIGHT.id))
    assert decide(_ask(ALEX, LIVING_LIGHT, rules=(lock,))) == No("lock", lock.id)
    assert decide(_ask(ALEX, LIVING_LIGHT, rules=(grant,))) == Yes("grant", grant.id)
    assert isinstance(decide(_ask(ALEX, LIVING_LIGHT)), NoRule)


def test_a_written_message_with_a_fresh_presence_reaches_a_common_room() -> None:
    perceived = Where(KITCHEN, at_home=True, sure=False)
    assert decide(_ask(ALEX, LIVING_LIGHT, where=perceived)) == Yes("natural")


def test_an_unsure_voice_on_its_own_thing_doubts_who_speaks() -> None:
    unsure = Who("person", OWNER.person_id, owner=True, unsure=True)
    answer = decide(_ask(unsure, OFFICE_LIGHT, where=_in(LIVING, sure=False)))
    assert isinstance(answer, NoRule) and answer.doubt == "who"


def test_a_child_with_a_key_on_the_door() -> None:
    grant = _grant("thing", str(FRONT_DOOR.id))
    assert decide(_ask(SAM, FRONT_DOOR, where=_in(HALL), rules=(grant,))) == Yes("grant", grant.id)


def test_a_thing_the_world_does_not_know_has_no_natural_access() -> None:
    answer = decide(_ask(ALEX, LIVING_LIGHT, where=_in(LIVING), unknown_things=True))
    assert isinstance(answer, NoRule)


def test_an_agreement_lets_a_cost_pass_within_its_bounds_and_nothing_else_does():
    # "Order without asking me on Fridays, up to 40 euros, once a week" is a grant on the
    # operation (part 3.8): within its amount and its times it covers the cost; past them, or on
    # another operation, or under a lock on the tool, it does not, and no other grant stands for it.
    order = "6b1f0a52-0000-4000-8000-000000000001:order"
    agreement = Rule(
        uuid4(), "grant", "operation", order, amount_cents_at_most=4000, times=1, weekdays=None
    )
    on_the_tool = Rule(uuid4(), "grant", "type", "made.order")
    asked = Question(
        who=ALEX,
        action_type="made.order",
        effect=Effect(costs=True),
        operation=order,
        amount_cents=3250,
        rules=(on_the_tool, agreement),
        now=EVENING,
    )
    assert covering_grant(asked) == agreement.id
    assert covering_grant(replace(asked, amount_cents=4500)) is None
    # An amount nobody knows is never under the cap (B3a).
    assert covering_grant(replace(asked, amount_cents=None)) is None
    used = replace(agreement, used=1)
    assert covering_grant(replace(asked, rules=(on_the_tool, used))) is None
    assert covering_grant(replace(asked, operation=order.replace("order", "tip"))) is None
    locked = Rule(uuid4(), "lock", "type", "made.order")
    assert covering_grant(replace(asked, rules=(agreement, locked))) is None


# --- a trigger's key on an operation (review-3 X3) --------------------------------------------


def test_a_trigger_s_key_on_an_operation_covers_its_gesture_whose_things_are_not_known() -> None:
    key = Rule(uuid4(), "grant", "operation", "tool:act", kept_by_trigger=True)
    fired = _ask(ASSISTANT, things_unread=True, operation="tool:act", rules=(key,))
    assert decide(fired) == Yes("grant", key.id)
    # Another operation, or a grant on the operation no trigger keeps (a spending agreement),
    # covers no such gesture.
    other = _ask(ASSISTANT, things_unread=True, operation="tool:zap", rules=(key,))
    assert not isinstance(decide(other), Yes)
    agreement = Rule(uuid4(), "grant", "operation", "tool:act")
    agreed = _ask(ASSISTANT, things_unread=True, operation="tool:act", rules=(agreement,))
    assert not isinstance(decide(agreed), Yes)


def test_a_trigger_s_key_on_an_operation_never_passes_a_lock_on_a_thing_a_room_or_a_kind() -> None:
    # Review-4 F3: a lock set on the garage after the trigger was set is read at each firing; a
    # gesture whose things are not known may be on it, so the key does not pass.
    key = Rule(uuid4(), "grant", "operation", "tool:act", kept_by_trigger=True)
    for lock in (_lock("thing", "garage"), _lock("place", "hall"), _lock("kind", "cover")):
        fired = _ask(ASSISTANT, things_unread=True, operation="tool:act", rules=(key, lock))
        assert not isinstance(decide(fired), Yes), lock


def test_a_voice_nobody_knows_never_acts_on_things_not_read_or_not_known() -> None:
    # Review-4 F6: the base's « does not open the house » reads what may open: a gesture that
    # does not say on what, or a thing the world does not know, as the door itself.
    for asked in (
        _ask(SOMEONE, where=_in(HALL), things_unread=True),
        _ask(SOMEONE, where=_in(HALL), unknown_things=True),
    ):
        answer = decide(asked)
        assert isinstance(answer, No) and answer.reason == "base", answer


def test_a_thing_the_world_does_not_know_is_risky() -> None:
    # Review-4 F6: one meaning of risky; the judge's fallback never lets it go as free.
    assert _ask(ALEX, unknown_things=True).risky
    assert not _ask(ALEX).risky


def test_an_unsure_voice_proves_who_it_is_for_a_gesture_not_read() -> None:
    # Review-4 F6: the proof asked of a voice the house is not sure of reads ``risky``.
    from domo_core.access.decide import _sensitive  # pyright: ignore[reportPrivateUsage]

    unsure = Who("person", ALEX.person_id, adult=True, unsure=True)
    assert _sensitive(_ask(unsure, where=_in(HALL), things_unread=True))
    assert not _sensitive(_ask(unsure, LIVING_LIGHT, where=_in(LIVING)))


def test_a_gesture_not_read_after_outside_words_is_never_let_go_by_code() -> None:
    # Wave-4 G1: the owner surely present, in a turn marked by a tool's output; a gesture that
    # does not say on what it acts may open: never Yes("owner"). Nor a trigger's operation key.
    marked = _ask(OWNER, where=_in(HALL), things_unread=True, outside_before=True)
    assert not isinstance(decide(marked), Yes)
    key = Rule(uuid4(), "grant", "operation", "tool:act", kept_by_trigger=True)
    fired = _ask(ASSISTANT, things_unread=True, operation="tool:act", rules=(key,),
                 outside_before=True)  # fmt: skip
    assert not isinstance(decide(fired), Yes)


def test_a_mark_s_why_not_their_own_words_goes_to_the_judge() -> None:
    # Wave-4 G4: after words from outside, a why that is not the person's own words is read by
    # the judge, the owner's too; the same mark with no such words is anyone's of the house.
    facts = {"action_type": "world.set", "house_gesture": False, "outside_before": True}
    words = Effect(words_from_outside=True)
    assert isinstance(decide(_ask(ALEX, effect=words, **facts)), NoRule)
    assert isinstance(decide(_ask(OWNER, where=_in(HALL), effect=words, **facts)), NoRule)
    assert decide(_ask(ALEX, effect=Effect(), **facts)) == Yes("natural")


def test_his_own_more_careful_mark_is_his_even_after_outside_words() -> None:
    # Wave-5 H2: the list of what can harm is his to extend, his own turn too: no judge, so a
    # silent one never holds the mark back. What opens rights stays judged.
    facts = {"action_type": "world.set", "house_gesture": False, "outside_before": True}
    assert decide(_ask(ASSISTANT, effect=Effect(), **facts)) == Yes("natural")
    opens = _ask(ASSISTANT, effect=Effect(opens_rights=True), **facts)
    assert not isinstance(decide(opens), Yes)


def test_a_trigger_s_key_on_the_whole_tool_covers_no_thing() -> None:
    # Wave-4 G3: a trigger kept a key on ``made.home`` for a call that touched no thing; from its
    # run, a launch of that tool on the front door is not covered by it.
    key = Rule(uuid4(), "grant", "type", "made.home", kept_by_trigger=True)
    door = _ask(ASSISTANT, FRONT_DOOR, action_type="made.home", rules=(key,))
    assert not isinstance(decide(door), Yes)
    unread = _ask(ASSISTANT, action_type="made.home", things_unread=True, rules=(key,))
    assert not isinstance(decide(unread), Yes)
    bare = _ask(ASSISTANT, action_type="made.home", rules=(key,))
    assert decide(bare) == Yes("grant", key.id)


# --- a lock on a type of programs (review-3 X1) ------------------------------------------------


def test_a_lock_on_beginning_holds_on_a_gesture_that_says_its_things() -> None:
    # The owner locks ``program.begin`` for Sam: a grant there says nothing of the things, but a
    # lock still holds when the gesture names them, here the lamp of the room Sam stands in.
    asked = _ask(SAM, LIVING_LIGHT, action_type="program.begin", where=_in(LIVING))
    assert decide(asked) == Yes("natural")
    answer = decide(_ask(
        SAM, LIVING_LIGHT, action_type="program.begin", where=_in(LIVING),
        rules=(_lock("type", "program.begin"),),
    ))  # fmt: skip
    assert isinstance(answer, No) and answer.reason == "lock"


def test_a_lock_on_beginning_holds_on_a_gesture_whose_things_are_not_known() -> None:
    answer = decide(_ask(
        SAM, action_type="program.begin", where=_in(LIVING), things_unread=True,
        rules=(_lock("type", "program.begin"),),
    ))  # fmt: skip
    assert isinstance(answer, No) and answer.reason == "lock"


# --- a gesture whose things are not known reads no lock (review-3 X7) -------------------------


def test_the_owner_surely_present_does_not_pass_an_unread_gesture_he_locked_a_thing_against() -> (
    None
):
    # The owner locked the front door against himself: a gesture that does not say on what it
    # acts may be on it, which no lock can be read on. It does not go by itself.
    mine = Rule(uuid4(), "lock", "thing", str(FRONT_DOOR.id))
    free = _ask(OWNER, where=_in(HALL), things_unread=True)
    assert decide(free) == Yes("owner")
    locked = _ask(OWNER, where=_in(HALL), things_unread=True, rules=(mine,))
    assert not isinstance(decide(locked), Yes)
