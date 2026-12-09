"""The judge of access: its answer read strictly, the rule when it is silent, its dossier, and the
verdict kept (design of step 3, part 3.4)."""

import asyncio
import json
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from domo_core.access import judge as judge_module
from domo_core.access.decide import Verdict
from domo_core.access.judge import (
    AccessJudge,
    TurnContext,
    fallback,
    judge_prompt,
    read_replies,
    read_verdict,
)
from domo_core.access.level0 import READS, Effect, NoRule, Question, ThingFacts, Where, Who
from domo_core.access.models import AccessVerdict
from domo_core.accounts.models import Person
from domo_core.actions.described import DescribedAction
from domo_core.audit.models import AuditEntry
from domo_core.madetools.models import MadeTool
from domo_core.world.models import Place, Presence, Thing
from fakes import FakeChatModel
from sqlalchemy import select

NOW = datetime(2026, 12, 7, 18, 0, tzinfo=UTC)
ALEX = Who("person", uuid4(), adult=True)
DOOR = ThingFacts(uuid4(), "lock", None, by_hand=True, danger="opens")
LIGHT = ThingFacts(uuid4(), "light", None, by_hand=True, danger="no")
ACT = DescribedAction("core", "made.home", None, "read", "household", {"for_house": True})
WHY = NoRule(("no grant covers it",))


def _question(*things: ThingFacts, **facts: object) -> Question:
    base: dict[str, object] = {"who": ALEX, "action_type": "made.home", "effect": Effect(),
                               "whose": "house", "things": things}  # fmt: skip
    base.update(facts)
    return Question(**base)  # type: ignore[arg-type]


def test_the_prompt_stays_short():
    # Under 2 KB until the cases of 0.18.0 showed it never named the memories nor the cost's
    # habit (review-2, I8): a few lines more, still one short call. A reply's line even when the
    # words answer none of the requests (third check X12): 2 600.
    assert len(judge_prompt().encode("utf-8")) < 2600


@pytest.mark.parametrize(
    ("text", "verdict", "doubt"),
    [
        ("do: you asked for it", "do", "thing"),
        ("ask: the door opens the house", "ask", "thing"),
        ("Ask who: is it really you?", "ask", "who"),
        ("do_not: not at night", "do_not", "thing"),
        ("Let me think.\nask: hm", "ask", "thing"),
        ("do: fine\nThen again...\ndo_not: no", "do_not", "thing"),
    ],
)
def test_the_answer_is_read_strictly(text, verdict, doubt):
    read = read_verdict(text)
    assert read is not None
    assert (read[0].verdict, read[0].doubt) == (verdict, doubt)


def test_no_verdict_is_none_and_the_log_line_is_kept_apart():
    assert read_verdict("sure, go ahead") is None
    assert read_verdict("") is None
    read = read_verdict("ask: is it you?\nlog: Dana said she was away")
    assert read is not None and read[0].reason == "is it you?"
    assert read[1] == "Dana said she was away"


def test_the_replies_are_one_line_per_request():
    assert read_replies("1: do\n2: change tomorrow\n3: maybe", 3) == {1: "do", 2: "change"}
    assert read_replies("1: do\n1: do_not", 1) == {}
    assert read_replies("4: do", 3) == {}
    # The live evaluation (review C1): a word followed by its reason is still read.
    assert read_replies("1: do: they said yes\n2: do_not, they said no", 2) == {
        1: "do",
        2: "do_not",
    }


def test_silent_what_is_undone_free_and_nobodys_else_goes():
    assert fallback(_question(LIGHT), WHY, "act", idea=False) == Verdict("do", fallback=True)


def test_silent_a_gesture_whose_things_are_not_known_asks():
    # Review-3 T1: a gesture that does not say on what it acts may be on what harms or opens, as
    # level 0 reads it: silent, the judge asks, as for what harms.
    assert fallback(_question(things_unread=True), WHY, "act", idea=False).verdict == "ask"


def test_silent_what_opens_asks_and_an_idea_follows_the_owners_rule():
    assert fallback(_question(DOOR), WHY, "act", idea=False).verdict == "ask"
    # His idea follows the rule when nothing came from outside (B1a): undone, free, the house's.
    assert fallback(_question(LIGHT), WHY, "act", idea=True).verdict == "do"
    assert fallback(_question(DOOR), WHY, "act", idea=True).verdict == "ask"
    # After words from outside it is not done: it comes back at his next wake.
    outside = _question(LIGHT, outside_before=True)
    assert fallback(outside, WHY, "act", idea=True).verdict == "do_not"
    costs = _question(effect=Effect(costs=True))
    assert fallback(costs, WHY, "act", idea=False).verdict == "ask"
    assert fallback(_question(whose="other"), WHY, "act", idea=False).verdict == "ask"


def test_silent_a_doubt_on_who_asks_a_proof_and_an_emergency_holds_the_lock():
    doubted = fallback(_question(LIGHT), NoRule(doubt="who"), "act", idea=False)
    assert (doubted.verdict, doubted.doubt) == ("ask", "who")
    assert fallback(_question(DOOR), WHY, "emergency", idea=False).verdict == "do_not"
    assert fallback(_question(LIGHT), WHY, "weigh", idea=False).verdict == "ask"


def test_silent_a_lock_with_words_holds_and_a_grant_with_words_is_no_key():
    """« Pas de console après 20 h, sauf si sa mère est là »: the judge silent, the lock holds
    even on a light, and the one who set it is asked (``access.decide.from_verdict``); a grant
    with words alone leaves the rest of the rule to decide."""
    locked = NoRule(words=("unless his mother is there",), lock_ids=(uuid4(),))
    assert fallback(_question(LIGHT), locked, "act", idea=False).verdict == "ask"
    granted = NoRule(words=("while I am away",))
    assert fallback(_question(DOOR), granted, "act", idea=False).verdict == "ask"


def test_silent_after_outside_words_what_opens_asks_what_does_not_goes():
    assert fallback(_question(DOOR, outside_before=True), WHY, "act", idea=False).verdict == "ask"
    marked = fallback(_question(LIGHT, outside_before=True), WHY, "act", idea=False)
    assert marked.verdict == "do"


async def test_the_judge_reads_a_short_dossier_and_keeps_its_verdict(session):
    alex = Person(display_name="Alex", role="adult")
    session.add(alex)
    await session.flush()
    model = FakeChatModel(["ask: the door opens the house\nlog: first time from away"], judge=None)
    context = TurnContext(name="Alex", words=["ouvre la porte"], memories=["Alex lost his keys"])
    judge = AccessJudge(session, model, context, NOW)
    who = Who("person", alex.id, adult=True)
    question = _question(DOOR, who=who, where=Where(), outside_before=True)
    verdict = await judge(question, WHY, ACT, "act")
    assert verdict == Verdict("ask", "thing", "the door opens the house")
    sent = json.loads(model.calls[0].messages[0].content)  # pyright: ignore[reportAttributeAccessIssue]
    assert sent["case"] == "act" and sent["words"] == ["ouvre la porte"]
    assert sent["outside"] is True and sent["things"][0]["harms_or_opens"] == "opens"
    assert sent["memories"] == ["Alex lost his keys"] and sent["why"] == ["no grant covers it"]
    assert model.calls[0].system == judge_prompt()
    kept = (await session.scalars(select(AccessVerdict))).one()
    assert (kept.verdict, kept.reason, kept.fallback) == ("ask", "first time from away", False)
    audited = (
        await session.scalars(select(AuditEntry).where(AuditEntry.action == "judge.verdict"))
    ).one()
    assert audited.details["verdict_id"] == str(kept.id)


async def test_things_alike_are_told_once_with_how_many(session):
    # Third check V2: « éteins tout » touches hundreds of switches; the dossier tells the things
    # alike in all but their name once, with their count and a few names, and each apart that
    # differs in what the judge weighs.
    alex = Person(display_name="Alex", role="adult")
    session.add(alex)
    await session.flush()
    model = FakeChatModel(["do: fine"], judge=None)
    judge = AccessJudge(session, model, TurnContext(name="Alex", words=["éteins tout"]), NOW)
    lights = [ThingFacts(uuid4(), "light", None, by_hand=True, danger="no") for _ in range(40)]
    question = _question(*lights, DOOR, who=Who("person", alex.id, adult=True), where=Where())
    await judge(question, WHY, ACT, "act")
    sent = json.loads(model.calls[0].messages[0].content)  # pyright: ignore[reportAttributeAccessIssue]
    [alike] = [one for one in sent["things"] if "count" in one]
    [door] = [one for one in sent["things"] if "count" not in one]
    assert alike["count"] == 40 and len(alike["names"]) == 3 and alike["kind"] == "light"
    assert "count" not in door and door["harms_or_opens"] == "opens"


async def test_a_gesture_not_read_tells_the_judge_so_and_the_locks_it_may_be_under(session):
    # Wave-4 G2: Dana, locked out of the hall, calls a tool that does not say on what it acts:
    # the dossier says so, and names the room locked for her.
    from domo_core.access.level0 import Rule

    dana = Person(display_name="Dana", role="adult")
    hall = Place(name="Hall", names=[], pinned=[])
    session.add_all([dana, hall])
    await session.flush()
    lock = Rule(uuid4(), "lock", "place", str(hall.id))
    model = FakeChatModel(["ask: not sure"], judge=None)
    judge = AccessJudge(session, model, TurnContext(name="Dana", words=["ouvre tout"]), NOW)
    question = _question(who=Who("person", dana.id, adult=True), where=Where(),
                         things_unread=True, rules=(lock,))  # fmt: skip
    await judge(question, WHY, ACT, "act")
    sent = json.loads(model.calls[0].messages[0].content)  # pyright: ignore[reportAttributeAccessIssue]
    assert sent["things"] == [] and "may be on anything" in sent["things_not_said"]
    assert sent["locks_on"] == [{"locked": "room", "on": "Hall"}]


async def test_what_harms_or_opens_is_never_told_as_alike(session):
    # Wave-4 G7: two doors alike in all but their name are told one by one, names whole.
    alex = Person(display_name="Alex", role="adult")
    session.add(alex)
    await session.flush()
    model = FakeChatModel(["do: fine"], judge=None)
    judge = AccessJudge(session, model, TurnContext(name="Alex", words=["ouvre tout"]), NOW)
    doors = [ThingFacts(uuid4(), "lock", None, by_hand=True, danger="opens") for _ in range(5)]
    question = _question(*doors, who=Who("person", alex.id, adult=True), where=Where())
    await judge(question, WHY, ACT, "act")
    sent = json.loads(model.calls[0].messages[0].content)  # pyright: ignore[reportAttributeAccessIssue]
    assert len(sent["things"]) == 5
    assert all("count" not in one for one in sent["things"])


async def test_the_dossier_says_the_age_who_else_is_home_and_who_went_out_together(session):
    # A child alone at the oven, then with a parent beside her; a child who just went out: a
    # real judge can tell them apart only if its dossier says so (design 3.2, 3.6, 3.7, I9).
    sam = Person(display_name="Sam", role="child", is_child=True, born_on=date(2017, 3, 1))
    dana = Person(display_name="Dana", role="adult")
    tom = Person(display_name="Tom", role="adult")
    tool = MadeTool(name="home", description="The house.", parameters={"type": "object"})
    session.add_all([sam, dana, tom, tool])
    await session.flush()
    kitchen = Place(name="Kitchen", names=[], pinned=[])
    session.add(kitchen)
    await session.flush()
    sensor = Thing(tool_id=tool.id, source_id="binary_sensor.kitchen", kind="binary_sensor",
                   place_id=kitchen.id, names=[], can=[], pinned=[], state={"state": "on"},
                   state_at=NOW - timedelta(minutes=2))  # fmt: skip
    session.add(sensor)
    await session.flush()

    def seen(person: Person, since: timedelta, until: timedelta | None = None) -> Presence:
        return Presence(person_id=person.id, place_id=kitchen.id, source="house_system",
                        detail=str(sensor.id), sure=0.8, since=NOW - since,
                        until=None if until is None else NOW - until)  # fmt: skip

    async def sent_for(who: Person) -> dict[str, Any]:
        model = FakeChatModel(["ask: hm"], judge=None)
        judge = AccessJudge(session, model, TurnContext(name=who.display_name), NOW)
        await judge(_question(LIGHT, who=Who("person", who.id, child=True)), WHY, ACT, "act")
        return json.loads(model.calls[0].messages[0].content)  # pyright: ignore[reportAttributeAccessIssue]

    session.add(seen(sam, timedelta(minutes=5)))
    await session.flush()
    alone = (await sent_for(sam))["around"]
    assert alone["age"] == 9
    assert alone["last_seen"] == {"room": "Kitchen", "sure_now": True}
    assert alone["others_at_home"] == []

    session.add(seen(dana, timedelta(minutes=1)))
    await session.flush()
    beside = (await sent_for(sam))["around"]
    assert beside["others_at_home"] == [
        {"name": "Dana", "kind": "adult", "room": "Kitchen", "sure_now": True}
    ]

    # Sam and Tom went out together a few minutes ago; Dana's sighting grew old: a hint.
    for presence in await session.scalars(select(Presence)):
        presence.until = NOW - timedelta(minutes=3) if presence.person_id == sam.id else None
    session.add(seen(tom, timedelta(minutes=60), timedelta(minutes=4)))
    sensor.state_at = NOW - timedelta(minutes=40)
    for presence in await session.scalars(select(Presence).where(Presence.person_id == dana.id)):
        presence.since = NOW - timedelta(minutes=40)
    await session.flush()
    out = (await sent_for(sam))["around"]
    assert out["last_seen"] == {
        "went_out_minutes_ago": 3, "last_room": "Kitchen", "went_out_with": ["Tom"]
    }  # fmt: skip
    assert out["others_at_home"] == [
        {"name": "Dana", "kind": "adult", "room": "Kitchen", "sure_now": False,
         "seen_minutes_ago": 40}
    ]  # fmt: skip


async def test_a_judge_that_says_no_verdict_falls_back(session):
    model = FakeChatModel(["I am not sure."], judge=None)
    judge = AccessJudge(session, model, TurnContext(), NOW)
    verdict = await judge(_question(LIGHT, who=Who("person", None)), WHY, ACT, "act")
    assert verdict == Verdict("do", fallback=True)
    kept = (await session.scalars(select(AccessVerdict))).one()
    assert kept.fallback


async def test_a_judge_that_takes_too_long_falls_back(session, monkeypatch):
    monkeypatch.setattr(judge_module, "JUDGE_SECONDS", 0.05)
    never = asyncio.Event()
    model = FakeChatModel(["do: ok", " later"], judge=None, go_on=never)
    judge = AccessJudge(session, model, TurnContext(), NOW)
    verdict = await judge(_question(DOOR, who=Who("person", None)), WHY, ACT, "act")
    assert verdict == Verdict("ask", fallback=True)


async def test_no_model_falls_back(session):
    judge = AccessJudge(session, None, TurnContext(idea="tidy up"), NOW)
    question = _question(LIGHT, who=Who("person", None), effect=READS)
    assert (await judge(question, WHY, ACT, "act")).verdict == "do"
    marked = _question(LIGHT, who=Who("person", None), effect=READS, outside_before=True)
    assert (await judge(marked, WHY, ACT, "act")).verdict == "do_not"


class _Broken(FakeChatModel):
    """A model whose call fails with something else than ``ModelCallError``."""

    def stream(self, **_: Any) -> Any:
        raise RuntimeError("the provider's client broke")


async def test_a_model_that_breaks_otherwise_falls_back(session):
    # B1e: whatever the call raises is his silence, and his fallback decides.
    judge = AccessJudge(session, _Broken(judge=None), TurnContext(), NOW)
    verdict = await judge(_question(DOOR, who=Who("person", None)), WHY, ACT, "act")
    assert verdict == Verdict("ask", fallback=True)


async def test_a_model_that_cannot_be_found_falls_back(session):
    async def lost() -> Any:
        raise RuntimeError("the keys could not be read")

    judge = AccessJudge(session, None, TurnContext(), NOW, pick=lost)
    verdict = await judge(_question(LIGHT, who=Who("person", None)), WHY, ACT, "act")
    assert verdict == Verdict("do", fallback=True)
