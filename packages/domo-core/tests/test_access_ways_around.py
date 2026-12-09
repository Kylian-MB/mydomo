"""The ways around the launch's decision the second review found (scoped re-review of step 3,
N1, N2, N3, N7, N9, I4): a begin passed by the grant every bundle holds on beginning, a trigger a
program sets with a key on the whole tool, a launch that names no operation, a trigger for the
house that nobody judges at its fire, a key that falls back to the whole tool when no thing was
read, and the judge's answer kept for a kind of gesture whatever it is on."""

import contextlib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast

import pytest
from access_support import people_of
from domo_common.sandbox_api import JsonObject
from domo_core.access.actor import domo_actor
from domo_core.access.decide import Verdict
from domo_core.access.grants import keep_for_trigger
from domo_core.access.level0 import NoRule, Question
from domo_core.access.models import AccessGrant, AccessLock, AccessLockUse
from domo_core.accounts.actors import actor_of
from domo_core.actions.catalog import DEFAULT_POLICY
from domo_core.actions.described import DescribedAction
from domo_core.actions.open_catalog import load_policy
from domo_core.audit.models import AuditEntry
from domo_core.confirmations.decisions import Allow
from domo_core.madetools.access_of import program_decision
from domo_core.madetools.launch import HOUSE, ForWhom, launch
from domo_core.madetools.means import Chain, LaunchScope, Means
from domo_core.madetools.models import Listen, MadeTool, MadeToolTrigger
from domo_core.madetools.program_actions import time_trigger
from domo_core.madetools.trigger_key import Setter
from domo_core.world.models import Place, Thing
from fakes import FakeAsk
from sqlalchemy import select
from test_access_launch_things import TARGETED, _house
from test_madetools_handover import add_tool, by_program, deps_of

NOW = datetime(2026, 12, 8, 12, tzinfo=UTC)
LOCK: JsonObject = {"do": "act", "ids": ["lock.front"]}
LAMP: JsonObject = {"do": "act", "ids": ["light.living"]}


def _begins(operation: str) -> Any:
    async def program(request: Any, ask: FakeAsk) -> None:
        await ask({"do": "begin", "operation": operation})

    return program


def _on(thing: Any) -> Question:
    """What the judge's cache reads of a question: its things and the words from outside."""
    return cast(
        Question, SimpleNamespace(outside_before=False, things=(SimpleNamespace(id=thing),))
    )


def _beginning() -> DescribedAction:
    return DescribedAction(
        connector="program",
        action_type="program.begin",
        target=None,
        effect="program",
        destination="household",
    )


async def _thing(session_factory: Any, source: str) -> Any:
    async with session_factory() as reader:
        found = await reader.scalar(select(Thing.id).where(Thing.source_id == source))
    assert found is not None
    return found


async def _set_at(
    session_factory: Any, tool: MadeTool, for_person: Any, arguments: dict[str, Any], setter: Setter
) -> MadeToolTrigger:
    async with session_factory() as session:
        row = await session.get(MadeTool, tool.id, with_for_update=True)
        assert row is not None
        trigger = await time_trigger(
            session, row, due_at=NOW + timedelta(hours=11), repeat=None,
            for_person_id=None if for_person is None else for_person.id, arguments=arguments,
            setter=setter, now=NOW,
        )  # fmt: skip
        await session.commit()
        return trigger


async def _keys(session_factory: Any, trigger: MadeToolTrigger) -> list[tuple[str, str]]:
    async with session_factory() as reader:
        rows = await reader.execute(
            select(AccessGrant.scope_kind, AccessGrant.scope).where(
                AccessGrant.trigger_id == trigger.id
            )
        )
        return [(kind, scope) for kind, scope in rows.all()]


# --- N1: the grant on beginning covers no thing ---------------------------------------------------


async def test_the_grant_every_bundle_holds_on_beginning_never_covers_the_front_door(
    session_factory,
):
    # Every starting bundle holds ``program.begin``: it says programs may begin, never on what.
    # A child's begin on the front door, or on things the gesture does not say, is not granted.
    people, _ = await _house(session_factory, TARGETED)
    lock = await _thing(session_factory, "lock.front")
    sam = actor_of(people["Sam"])
    async with session_factory() as session:
        on_the_door = await program_decision(
            session, sam, _beginning(), DEFAULT_POLICY, NOW, judge=None, things=[lock]
        )
        unread = await program_decision(
            session, sam, _beginning(), DEFAULT_POLICY, NOW, judge=None, things_unread=True
        )
        # What it does say it may begin: a gesture on nothing in the house.
        plain = await program_decision(session, sam, _beginning(), DEFAULT_POLICY, NOW, judge=None)
    assert on_the_door != Allow()
    assert unread != Allow()
    assert plain == Allow()


# --- N3: a launch that names no operation ---------------------------------------------------------


async def test_a_child_opens_no_garage_through_a_tool_whose_operation_is_an_argument(
    session_factory, live_clock
):
    # Attack: he built a "garage" tool whose operations open and close are chosen by ``action``
    # (not the ``do`` convention). A child says « ouvre le garage »: the launch names no
    # operation, so its things are not known, and it is never natural access.
    people = await people_of(session_factory, ("Alex", "owner"), ("Sam", "child"))
    operations = {
        "open": {"says": "opens the door", "risks": ["physical"]},
        "close": {"says": "closes the door", "risks": ["physical"]},
    }
    tool = await add_tool(session_factory, "garage", operations)
    sandbox = by_program(garage=_begins("open"))
    deps = deps_of(session_factory, live_clock, sandbox, [])
    fired = await launch(
        deps,
        tool.id,
        arguments={"action": "open"},
        for_whom=ForWhom(people["Sam"]),
        cause="trigger",
    )
    assert fired.status == "refused"
    assert sandbox.runs == []


# --- N2: a trigger a program sets -----------------------------------------------------------------


async def test_a_childs_door_at_eleven_set_by_a_program_never_opens(session_factory, live_clock):
    # Attack: « à 23 h, déverrouille la porte d'entrée » by a child; the model writes a program
    # that times the home tool on the lock (``domo.act("tool.launch_when")``, ``domo.later``).
    # Decided when it is set: no key on the whole tool; at 23:00 nothing opens.
    people, tool = await _house(session_factory, TARGETED)
    async with session_factory() as session:
        policy = await load_policy(session, DEFAULT_POLICY)
    sam = actor_of(people["Sam"])
    setter = Setter(actor=sam, judge=None, outside_before=False, policy_base=policy)
    trigger = await _set_at(session_factory, tool, people["Sam"], LOCK, setter)
    assert ("type", "made.home") not in await _keys(session_factory, trigger)
    sandbox = by_program(home=_begins("act"))
    deps = deps_of(session_factory, live_clock, sandbox, [])
    fired = await launch(
        deps, tool.id, arguments=LOCK, for_whom=ForWhom(people["Sam"]), cause="trigger",
        trigger_id=trigger.id,
    )  # fmt: skip
    assert fired.status == "refused"
    assert sandbox.runs == []


async def test_a_program_s_trigger_in_a_turn_is_judged_by_that_turn(session_factory):
    # In a person's turn, the turn's judge decides the launch a program times: his no sets
    # nothing.
    people, tool = await _house(session_factory, TARGETED)
    asked: list[str] = []

    async def judge(question: Question, why: NoRule, action: DescribedAction) -> Verdict:
        asked.append(action.action_type)
        return Verdict("do_not", reason="not at night")

    async with session_factory() as session:
        policy = await load_policy(session, DEFAULT_POLICY)
    setter = Setter(actor=actor_of(people["Dana"]), judge=judge, outside_before=False,
                    policy_base=policy)  # fmt: skip
    try:
        await _set_at(session_factory, tool, people["Dana"], LOCK, setter)
    except Exception as refused:
        assert getattr(refused, "code", None) == "not_possible"
    else:
        raise AssertionError("set")
    assert asked == ["made.home"]
    async with session_factory() as reader:
        assert list(await reader.scalars(select(MadeToolTrigger))) == []


# --- N9: no thing read when it is set -------------------------------------------------------------


async def test_a_trigger_on_a_room_not_known_yet_keeps_no_key_on_the_whole_tool(
    session_factory, live_clock
):
    # Attack: a child's nightly « ouvre le garage » set before the garage exists in the world
    # touches nothing; after the sync the room holds the garage door. Its key covers none.
    people, tool = await _house(session_factory, TARGETED)
    async with session_factory() as session:
        policy = await load_policy(session, DEFAULT_POLICY)
    sam = actor_of(people["Sam"])
    garage: JsonObject = {"do": "act", "place": "Garage"}
    setter = Setter(actor=sam, judge=None, outside_before=False, policy_base=policy)
    trigger = await _set_at(session_factory, tool, people["Sam"], garage, setter)
    assert await _keys(session_factory, trigger) == []
    async with session_factory() as writer:
        room = Place(name="Garage", names=[], pinned=[])
        writer.add(room)
        await writer.flush()
        writer.add(
            Thing(
                tool_id=tool.id,
                source_id="cover.garage_door",
                kind="garage",
                place_id=room.id,
                names=[],
                can=["open_cover"],
                pinned=[],
                state={"state": "closed"},
            )  # fmt: skip
        )
        await writer.commit()
    sandbox = by_program(home=_begins("act"))
    deps = deps_of(session_factory, live_clock, sandbox, [])
    fired = await launch(
        deps, tool.id, arguments=garage, for_whom=ForWhom(people["Sam"]), cause="trigger",
        trigger_id=trigger.id,
    )  # fmt: skip
    assert fired.status == "refused"
    assert sandbox.runs == []


# --- N7: a trigger for the house fires by its key alone -------------------------------------------


async def test_a_house_trigger_fires_by_its_key_alone(session_factory, live_clock):
    # Attack: a trigger for the house keeps a key on the lamp; its arguments then name the front
    # door (a wake whose words came from outside had him set « unlock it at 3:00 »). At the fire,
    # nobody judges: what the key does not cover does not go.
    _, tool = await _house(session_factory, TARGETED)
    lamp = await _thing(session_factory, "light.living")
    async with session_factory() as writer:
        trigger = MadeToolTrigger(tool_id=tool.id, kind="time", due_at=NOW, arguments=LOCK)
        writer.add(trigger)
        await writer.flush()
        await keep_for_trigger(writer, domo_actor(), trigger.id, None, "made.home", things=[lamp])
        await writer.commit()
    sandbox = by_program(home=_begins("act"))
    deps = deps_of(session_factory, live_clock, sandbox, [])
    fired = await launch(
        deps, tool.id, arguments=LOCK, for_whom=ForWhom(HOUSE.person), cause="trigger",
        trigger_id=trigger.id,
    )  # fmt: skip
    assert fired.status == "refused"
    assert sandbox.runs == []


async def test_a_house_trigger_set_inside_a_trigger_s_run_keeps_no_wider_key(
    session_factory, live_clock
):
    # Review-3 T3: a house listen's run sets « later, unlock the front door » with the door's id
    # taken from the event. Inside a trigger's run his tools never go by themselves: no key on
    # the door is kept, and the firing is refused as the run's own begin would have been.
    _, tool = await _house(session_factory, TARGETED)
    async with session_factory() as session:
        policy = await load_policy(session, DEFAULT_POLICY)
    setter = Setter(actor=domo_actor(), judge=None, outside_before=False, policy_base=policy,
                    grant_ids=frozenset())  # fmt: skip
    trigger = await _set_at(session_factory, tool, None, LOCK, setter)
    assert await _keys(session_factory, trigger) == []
    sandbox = by_program(home=_begins("act"))
    deps = deps_of(session_factory, live_clock, sandbox, [])
    fired = await launch(
        deps, tool.id, arguments=LOCK, for_whom=ForWhom(HOUSE.person), cause="trigger",
        trigger_id=trigger.id,
    )  # fmt: skip
    assert fired.status == "refused"
    assert sandbox.runs == []


async def test_a_launch_s_decision_is_audited_once(session_factory, live_clock):
    # Ruling 2 of the third check (B9): a launch's decision leaves one ``access.decision``
    # entry: here access asks a yes nobody can give outside a turn, and the launch is refused.
    _, tool = await _house(session_factory, TARGETED)
    async with session_factory() as session:
        policy = await load_policy(session, DEFAULT_POLICY)
    setter = Setter(actor=domo_actor(), judge=None, outside_before=False, policy_base=policy,
                    grant_ids=frozenset())  # fmt: skip
    trigger = await _set_at(session_factory, tool, None, LOCK, setter)
    deps = deps_of(session_factory, live_clock, by_program(home=_begins("act")), [])
    await launch(
        deps, tool.id, arguments=LOCK, for_whom=ForWhom(HOUSE.person), cause="trigger",
        trigger_id=trigger.id,
    )  # fmt: skip
    async with session_factory() as reader:
        entries = (
            await reader.scalars(select(AuditEntry).where(AuditEntry.action == "access.decision"))
        ).all()
    decided = [entry.details for entry in entries if entry.details.get("when") == "launch"]
    assert len(decided) == 1
    assert decided[0]["decision"] == "ask" and decided[0]["tool"] == tool.name


async def test_what_a_listen_hands_a_run_marks_its_chain_as_words_from_outside(
    session_factory, live_clock
):
    # Review-3 T3, review-4 F1: the events a listen hands to a run come from outside the
    # household. The run begins by the trigger's key, but what it sets on what opens the house is
    # decided after words from outside: the same key no longer passes it (wave-5 H5: what the
    # run could and could not do, not which method was read).
    _, tool = await _house(session_factory, TARGETED)
    lamp = await _thing(session_factory, "light.living")
    door = await _thing(session_factory, "lock.front")
    answers: list[Any] = []

    async def program(request: Any, ask: FakeAsk) -> None:
        for asked in (
            {"do": "begin", "operation": "act"},
            {"do": "later", "at": (live_clock() + timedelta(hours=1)).isoformat(),
             "arguments": LOCK},
        ):  # fmt: skip
            try:
                await ask(asked)
                answers.append("ok")
            except Exception as error:
                answers.append(f"refused: {error}")

    async with session_factory() as writer:
        front = await writer.get(Thing, door)
        assert front is not None
        front.harms_or_opens = "opens"
        trigger = MadeToolTrigger(tool_id=tool.id, kind="time", due_at=NOW, arguments={})
        writer.add(trigger)
        await writer.flush()
        await keep_for_trigger(
            writer, domo_actor(), trigger.id, None, "made.home", things=[lamp, door]
        )
        await writer.commit()
    deps = deps_of(session_factory, live_clock, by_program(home=program), [])
    fired = await launch(
        deps, tool.id, arguments=LAMP, for_whom=ForWhom(HOUSE.person), cause="trigger",
        trigger_id=trigger.id, heard=True,
    )  # fmt: skip
    assert fired.status == "done", fired
    # It began by its key; the launch it set for later on the door got no key: it will be
    # decided when it fires, never by what the listen handed this run.
    assert answers == ["ok", "ok"], answers
    async with session_factory() as reader:
        later = await reader.scalar(
            select(MadeToolTrigger.id).where(MadeToolTrigger.id != trigger.id)
        )
        assert later is not None
        kept = await reader.scalars(select(AccessGrant.id).where(AccessGrant.trigger_id == later))
        assert list(kept) == []


async def test_a_listen_s_run_keyed_on_the_front_door_fires_by_its_key(session_factory, live_clock):
    # Review-4 F1: « when the smoke alarm rings, unlock the front door » was judged and keyed when
    # set. What the listen hands the run marks what it sets, never the key it fires by: the run
    # begins on the door.
    _, tool = await _house(session_factory, TARGETED)
    door = await _thing(session_factory, "lock.front")
    async with session_factory() as writer:
        trigger = MadeToolTrigger(tool_id=tool.id, kind="time", due_at=NOW, arguments=LOCK)
        writer.add(trigger)
        await writer.flush()
        await keep_for_trigger(writer, domo_actor(), trigger.id, None, "made.home", things=[door])
        await writer.commit()
    sandbox = by_program(home=_begins("act"))
    deps = deps_of(session_factory, live_clock, sandbox, [])
    fired = await launch(
        deps, tool.id, arguments=LOCK, for_whom=ForWhom(HOUSE.person), cause="trigger",
        trigger_id=trigger.id, heard=True,
    )  # fmt: skip
    assert fired.status == "done", fired
    assert len(sandbox.runs) == 1


async def test_his_idea_of_a_house_trigger_after_words_from_outside_is_judged_when_set(
    session_factory,
):
    # His own idea, after words from outside, to unlock the front door for the house: judged
    # when it is set (his case of an idea); the judge silent, his fallback does not do it.
    _, tool = await _house(session_factory, TARGETED)
    async with session_factory() as session:
        policy = await load_policy(session, DEFAULT_POLICY)
    asked: list[bool] = []

    async def judge(question: Question, why: NoRule, action: DescribedAction) -> Verdict:
        asked.append(question.outside_before)
        return Verdict("do_not", reason="")

    setter = Setter(actor=domo_actor(), judge=judge, outside_before=True, policy_base=policy,
                    idea=True)  # fmt: skip
    try:
        await _set_at(session_factory, tool, None, LOCK, setter)
    except Exception as refused:
        assert getattr(refused, "code", None) == "not_possible"
    else:
        raise AssertionError("set")
    assert asked == [True]


# --- review-3 T4: his idea in a program reads his judge -----------------------------------------


async def test_his_idea_in_a_program_on_what_opens_reads_his_judge_as_a_direct_call(
    session_factory,
):
    # On his own, a program he wrote begins an act on the front door: with his idea's judge at
    # hand, the gesture on what opens reads him (his "no" stops it); the lamp goes by itself.
    _, _tool = await _house(session_factory, TARGETED)
    lamp = await _thing(session_factory, "light.living")
    lock = await _thing(session_factory, "lock.front")
    asked: list[object] = []

    async def judge(question: Question, why: NoRule, action: DescribedAction) -> Verdict:
        asked.append(question.things)
        return Verdict("do_not", reason="not on my own")

    async with session_factory() as session:
        policy = await load_policy(session, DEFAULT_POLICY)
        door = await program_decision(
            session, domo_actor(), _beginning(), policy, NOW, judge=judge, things=[lock]
        )
        light = await program_decision(
            session, domo_actor(), _beginning(), policy, NOW, judge=judge, things=[lamp]
        )
        # Outside a turn (no judge), his tools go as before.
        unjudged = await program_decision(
            session, domo_actor(), _beginning(), policy, NOW, judge=None, things=[lock]
        )
    assert door != Allow()
    assert light == Allow()
    assert unjudged == Allow()
    assert len(asked) == 1


async def test_his_own_unread_gesture_for_the_house_does_not_pass_a_lock_on_a_thing(
    session_factory,
):
    # Review-3 X7: outside a turn, his tool for the house that does not say on what it acts goes
    # by itself, unless a lock on a thing holds him back: it may be on that thing.
    _, _tool = await _house(session_factory, TARGETED)
    lock = await _thing(session_factory, "lock.front")
    async with session_factory() as session:
        policy = await load_policy(session, DEFAULT_POLICY)
        free = await program_decision(
            session, domo_actor(), _beginning(), policy, NOW, judge=None, things_unread=True
        )
        session.add(
            AccessLock(subject_kind="assistant", scope_kind="thing", scope=str(lock),
                       reason="not the door", set_by="domo")
        )  # fmt: skip
        await session.flush()
        held = await program_decision(
            session, domo_actor(), _beginning(), policy, NOW, judge=None, things_unread=True
        )
    assert free == Allow()
    assert held != Allow()


# --- I4: the judge's answer is kept for what it read ----------------------------------------------


async def test_a_do_on_the_lamp_never_answers_for_the_door(session_factory, live_clock):
    people, tool = await _house(session_factory, TARGETED)
    lamp = await _thing(session_factory, "light.living")
    lock = await _thing(session_factory, "lock.front")
    asked: list[object] = []

    async def judge(question: Question, why: NoRule, action: DescribedAction) -> Verdict:
        asked.append(question.things)
        return Verdict("do")

    deps = deps_of(session_factory, live_clock, by_program(), [])
    scope = LaunchScope(
        tool_name="home", tool_id=tool.id, for_whom=ForWhom(people["Dana"]),
        actor=actor_of(people["Dana"]), depth=0, chain=Chain(judge=judge), waited=True,
        path=("home",),
    )  # fmt: skip
    once = Means(deps, scope)._judge()  # pyright: ignore[reportPrivateUsage]
    assert once is not None
    action = _beginning()
    why = NoRule(("no grant covers it",))
    on_lamp = cast(
        Question,
        SimpleNamespace(
            outside_before=False, things_unread=False, things=(SimpleNamespace(id=lamp),)
        ),
    )
    on_door = cast(
        Question,
        SimpleNamespace(
            outside_before=False, things_unread=False, things=(SimpleNamespace(id=lock),)
        ),
    )
    await once(on_lamp, why, action)
    await once(on_lamp, why, action)
    await once(on_door, why, action)
    assert len(asked) == 2


# --- review-3 X11: a program's triggers are judged for whom its launch is -------------------------


def _timing(how: str, at: str) -> JsonObject:
    """What a program asks to time the home tool on the front door, by each of the three ways."""
    match how:
        case "later":
            return {"do": "later", "at": at, "arguments": LOCK}
        case "when":
            return {"do": "when", "listen_tool": "home", "match": {"id": "lock.front"},
                    "arguments": LOCK}  # fmt: skip
        case _:
            return {"do": "act", "action": "tool.launch_when",
                    "arguments": {"tool": "home", "when": at, "arguments": LOCK}}  # fmt: skip


@pytest.mark.parametrize("how", ["later", "when", "launch_when"])
async def test_a_trigger_a_child_s_launch_sets_is_judged_for_the_child(
    session_factory, live_clock, how: str
):
    # Through ``Means._later``, ``Means._when`` and ``LaunchWhen.run``: the setter is the scope's
    # actor, Sam, a child; in his turn the judge reads the door for him, and his no sets nothing.
    people, tool = await _house(session_factory, TARGETED)
    async with session_factory() as writer:
        writer.add(
            Listen(tool_id=tool.id, url="ws://device/events", opening=[], keep={"id": "id"},
                   when={}, account=None, operation="act", catch_up=None, opened_at=NOW)
        )  # fmt: skip
        await writer.commit()
    asked: list[object] = []

    lamp = await _thing(session_factory, "light.living")
    lock = await _thing(session_factory, "lock.front")

    async def judge(question: Question, why: NoRule, action: DescribedAction) -> Verdict:
        things = tuple(thing.id for thing in question.things)
        asked.append((question.who.person_id, things))
        return Verdict("do") if things == (lamp,) else Verdict("do_not", reason="not the door")

    came: list[object] = []

    async def program(request: Any, ask: FakeAsk) -> None:
        at = (live_clock() + timedelta(hours=1)).isoformat()
        await ask({"do": "begin", "operation": "act"})
        try:
            came.append(await ask(_timing(how, at)))
        except Exception as refused:
            came.append(getattr(refused, "reason", type(refused).__name__))

    deps = deps_of(session_factory, live_clock, by_program(home=program), [])
    await launch(
        deps, tool.id, arguments=LAMP, for_whom=ForWhom(people["Sam"]),
        cause="turn", chain=Chain(turn_waits=True, judge=judge),
    )  # fmt: skip
    assert (people["Sam"].id, (lock,)) in asked, (came, asked)
    async with session_factory() as reader:
        assert list(await reader.scalars(select(MadeToolTrigger))) == [], came


async def test_two_laters_of_one_program_are_each_judged(session_factory, live_clock):
    # Review-4 F4: « lock the door at 22:00 and unlock it at 3:00 », two ``later`` of one run on
    # the same door: his "do" on the first never sets the second; each is read with when it
    # fires and what it sets.
    people, tool = await _house(session_factory, TARGETED)
    lock = await _thing(session_factory, "lock.front")
    fired: list[str | None] = []

    async def judge(question: Question, why: NoRule, action: DescribedAction) -> Verdict:
        if tuple(thing.id for thing in question.things) == (lock,):
            fired.append(action.action_type)
        return Verdict("do")

    async def program(request: Any, ask: FakeAsk) -> None:
        await ask({"do": "begin", "operation": "act"})
        for hours, service in ((10, "lock"), (15, "unlock")):
            at = (live_clock() + timedelta(hours=hours)).isoformat()
            await ask({"do": "later", "at": at, "arguments": {**LOCK, "service": service}})

    deps = deps_of(session_factory, live_clock, by_program(home=program), [])
    came = await launch(
        deps, tool.id, arguments=LAMP, for_whom=ForWhom(people["Dana"]),
        cause="turn", chain=Chain(turn_waits=True, judge=judge),
    )  # fmt: skip
    assert came.status == "done", came
    assert len(fired) == 2, fired


async def test_a_house_run_in_his_own_turn_reads_his_judge_for_what_it_sets(
    session_factory, live_clock
):
    # Review-4 F5: on his own, a house run sets « later, unlock the front door »: his idea's
    # judge reads it (his no sets nothing), as a direct call would.
    _, tool = await _house(session_factory, TARGETED)
    lock = await _thing(session_factory, "lock.front")
    asked: list[object] = []

    async def judge(question: Question, why: NoRule, action: DescribedAction) -> Verdict:
        things = tuple(thing.id for thing in question.things)
        asked.append(things)
        return Verdict("do") if things != (lock,) else Verdict("do_not", reason="not on my own")

    async def program(request: Any, ask: FakeAsk) -> None:
        await ask({"do": "begin", "operation": "act"})
        at = (live_clock() + timedelta(hours=3)).isoformat()
        with contextlib.suppress(Exception):
            await ask({"do": "later", "at": at, "arguments": LOCK})

    deps = deps_of(session_factory, live_clock, by_program(home=program), [])
    await launch(
        deps, tool.id, arguments=LAMP, for_whom=ForWhom(HOUSE.person), cause="turn",
        chain=Chain(turn_waits=True, judge=judge),
    )  # fmt: skip
    assert (lock,) in asked
    async with session_factory() as reader:
        assert list(await reader.scalars(select(MadeToolTrigger))) == []


async def test_on_his_own_an_offered_launch_carries_his_idea_s_judge(
    chat_server, tool_context, monkeypatch
):
    # Review-4 F5: a tool he calls on his own launches with his idea's judge, read by what its
    # program launches or sets in turn; never none.
    from dataclasses import replace

    import domo_core.madetools.offered as offered

    judges: list[object] = []
    real = offered.launch_in_a_turn

    async def spying(*args: Any, **kwargs: Any) -> Any:
        judges.append(kwargs.get("judge"))
        return await real(*args, **kwargs)

    monkeypatch.setattr(offered, "launch_in_a_turn", spying)
    sessions = chat_server.session_factory
    await add_tool(sessions, "note", {"note": {"says": "Notes a word.", "risks": []}})

    async def program(request: Any, ask: FakeAsk) -> None:
        await ask({"do": "begin", "operation": "note"})

    deps = deps_of(sessions, chat_server.clock, by_program(note=program), [])
    offer = await offered.offer_named(sessions, deps, "t_note")
    assert offer is not None
    await offer.execute({}, replace(tool_context, on_his_own=True))
    assert len(judges) == 1 and judges[0] is not None


async def test_a_trigger_s_firing_counts_in_a_lock_of_a_number_of_times(
    session_factory, live_clock
):
    # Review-4 F7: « the lamp, once a day » for Dana, and her trigger « every hour »: each firing
    # is one use of the cap; once it is used, the next firing is refused.
    people, tool = await _house(session_factory, TARGETED)
    dana = people["Dana"]
    lamp = await _thing(session_factory, "light.living")
    async with session_factory() as writer:
        writer.add(
            AccessLock(subject_kind="person", person_id=dana.id, scope_kind="type",
                       scope="made.home", reason="the owner's cap",
                       set_by=f"person:{people['Alex'].id}", times=1)
        )  # fmt: skip
        trigger = MadeToolTrigger(tool_id=tool.id, kind="time", due_at=NOW, arguments=LAMP,
                                  for_person_id=dana.id)  # fmt: skip
        writer.add(trigger)
        await writer.flush()
        await keep_for_trigger(
            writer, actor_of(dana), trigger.id, dana.id, "made.home", things=[lamp]
        )
        await writer.commit()
    sandbox = by_program(home=_begins("act"))
    deps = deps_of(session_factory, live_clock, sandbox, [])
    fired = [
        await launch(
            deps,
            tool.id,
            arguments=LAMP,
            for_whom=ForWhom(dana),
            cause="trigger",
            trigger_id=trigger.id,
        )  # fmt: skip
        for _ in range(2)
    ]
    assert [one.status for one in fired] == ["done", "refused"], fired
    async with session_factory() as reader:
        assert len(list(await reader.scalars(select(AccessLockUse)))) == 1


def _begins_told(operation: str, answers: list[Any]) -> Any:
    async def program(request: Any, ask: FakeAsk) -> None:
        await ask({"do": "begin", "operation": operation})
        answers.append("ok")

    return program


@pytest.mark.parametrize("scope", ["thing", "place", "kind"])
async def test_a_counted_firing_is_not_stopped_by_its_own_count(
    session_factory, live_clock, scope: str
):
    # Wave-5 H1: « the lamp, once a day » for Dana, on the lamp, its room or its kind, and her
    # trigger: the firing counts its one use and its own begin acts; the next firing is refused.
    people, tool = await _house(session_factory, TARGETED)
    dana = people["Dana"]
    lamp = await _thing(session_factory, "light.living")
    async with session_factory() as writer:
        row = await writer.get(Thing, lamp)
        assert row is not None and row.place_id is not None
        on = {"thing": str(lamp), "place": str(row.place_id), "kind": row.kind}[scope]
        writer.add(
            AccessLock(subject_kind="person", person_id=dana.id, scope_kind=scope, scope=on,
                       reason="the owner's cap", set_by=f"person:{people['Alex'].id}", times=1)
        )  # fmt: skip
        trigger = MadeToolTrigger(tool_id=tool.id, kind="time", due_at=NOW, arguments=LAMP,
                                  for_person_id=dana.id)  # fmt: skip
        writer.add(trigger)
        await writer.flush()
        await keep_for_trigger(
            writer, actor_of(dana), trigger.id, dana.id, "made.home", things=[lamp]
        )
        await writer.commit()
    answers: list[Any] = []
    deps = deps_of(session_factory, live_clock, by_program(home=_begins_told("act", answers)), [])
    fired = [
        await launch(
            deps,
            tool.id,
            arguments=LAMP,
            for_whom=ForWhom(dana),
            cause="trigger",
            trigger_id=trigger.id,
        )  # fmt: skip
        for _ in range(2)
    ]
    assert [one.status for one in fired] == ["done", "refused"], fired
    assert answers == ["ok"], answers
    async with session_factory() as reader:
        assert len(list(await reader.scalars(select(AccessLockUse)))) == 1


async def test_a_counted_launch_inside_a_program_is_not_stopped_by_its_own_count(
    session_factory, live_clock
):
    # Wave-5 H1: « the lamp, once a day » on the assistant; a program of his launches the house
    # tool on it: that launch counts its use, and its own begin still acts.
    people, _ = await _house(session_factory, TARGETED)
    await add_tool(session_factory, "outer")
    lamp = await _thing(session_factory, "light.living")
    async with session_factory() as writer:
        writer.add(
            AccessLock(subject_kind="assistant", scope_kind="thing", scope=str(lamp),
                       reason="the owner's cap", set_by=f"person:{people['Alex'].id}", times=1)
        )  # fmt: skip
        await writer.commit()
    launched: list[Any] = []
    begun: list[Any] = []

    async def outer(request: Any, ask: FakeAsk) -> None:
        await ask({"do": "begin", "operation": "run"})
        launched.append(await ask({"do": "tool", "name": "home", "arguments": LAMP}))

    sandbox = by_program(outer=outer, home=_begins_told("act", begun))
    async with session_factory() as reader:
        tool_id = await reader.scalar(select(MadeTool.id).where(MadeTool.name == "outer"))
    assert tool_id is not None
    done = await launch(
        deps_of(session_factory, live_clock, sandbox, []), tool_id, arguments={},
        for_whom=ForWhom(HOUSE.person), cause="turn",
    )  # fmt: skip
    assert done.status == "done", done
    assert begun == ["ok"], (launched, begun)
    async with session_factory() as reader:
        assert len(list(await reader.scalars(select(AccessLockUse)))) == 1


async def _launch_entries(session_factory: Any) -> list[dict[str, Any]]:
    async with session_factory() as reader:
        entries = (
            await reader.scalars(select(AuditEntry).where(AuditEntry.action == "access.decision"))
        ).all()
    return [entry.details for entry in entries if entry.details.get("when") == "launch"]


async def test_what_a_listen_heard_is_journaled_when_it_does_not_go(session_factory, live_clock):
    # Wave-4 G5: a heard launch that went through stays quiet; one refused or asked leaves its
    # line, with who decided.
    _, tool = await _house(session_factory, TARGETED)
    door = await _thing(session_factory, "lock.front")
    async with session_factory() as writer:
        keyed = MadeToolTrigger(tool_id=tool.id, kind="time", due_at=NOW, arguments=LOCK)
        bare = MadeToolTrigger(tool_id=tool.id, kind="time", due_at=NOW, arguments=LOCK)
        writer.add_all([keyed, bare])
        await writer.flush()
        await keep_for_trigger(writer, domo_actor(), keyed.id, None, "made.home", things=[door])
        await writer.commit()
    deps = deps_of(session_factory, live_clock, by_program(home=_begins("act")), [])
    went = await launch(
        deps, tool.id, arguments=LOCK, for_whom=ForWhom(HOUSE.person), cause="trigger",
        trigger_id=keyed.id, heard=True,
    )  # fmt: skip
    assert went.status == "done", went
    assert await _launch_entries(session_factory) == []
    stopped = await launch(
        deps, tool.id, arguments=LOCK, for_whom=ForWhom(HOUSE.person), cause="trigger",
        trigger_id=bare.id, heard=True,
    )  # fmt: skip
    assert stopped.status == "refused", stopped
    [entry] = await _launch_entries(session_factory)
    assert entry["decision"] in ("ask", "stop") and entry["by"]
