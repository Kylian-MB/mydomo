"""The roles the assistant makes, under a ceiling held in code; the gestures on people that no role
holds; and who may agree for a child, a fact and never a role's name (S-J)."""

import json
import re
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import domo_core
import pytest
from access_support import invite, judge_with, mark
from domo_core.access.actor import Actor, domo_actor
from domo_core.access.decide import Verdict
from domo_core.access.gate import Gate, Gates, gate_of
from domo_core.access.models import STARTING_ROLES, AccessGrant, AccessLock
from domo_core.accounts.actors import actor_of
from domo_core.accounts.models import Account, Person
from domo_core.actions.catalog import (
    CHANGES_NOTHING,
    DEFAULT_POLICY,
    DOMO_ACTIONS,
    KNOWN_ACTIONS,
    NOT_ON_HIS_OWN,
    OWNER_DIRECTIVE_ACTIONS,
    OWNER_ONLY_ACTIONS,
    PEOPLE_GESTURES,
    ROLE_CEILING,
    SILENT_YET_HIS_IDEA,
    PolicyTables,
    actions_allowed,
    is_silent,
    needs_the_judge,
)
from domo_core.actions.described import DescribedAction
from domo_core.actions.subjects import HOUSE, SUBJECT_RULES, UNDOES, concerned_of, subject_of
from domo_core.conversation.execution import handle_tool_call
from domo_core.llm.types import JsonObject, ToolCall, ToolDefinition
from domo_core.people.made_roles import AboveTheCeiling, RoleNameTaken, change, create, delete
from domo_core.people.models import MadeRole
from domo_core.tools.context import ToolContext, ToolOutcome, tools_for
from domo_core.tools.registry import TOOLS
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from support_batch2 import action_of, call, facts
from test_concerned_person import _people, _turn
from test_own_idea import REASON, _actions, _ctx, _household

SOURCE = Path(domo_core.__file__).parent
WHEN = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)
WHY = "Tom's neighbour waters the plants"
NOW = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)

# The types of this plan, and how each is shown and judged (the brief's table).
NEW_TYPES = (
    "people.open",
    "people.complete",
    "people.look",
    "people.erase",
    "people.forget",
    "people.forget_me",
    "people.link",
    "people.unlink",
    "people.merge",
    "people.split",
    "people.mistake",
    "role.create",
    "role.change",
    "role.delete",
    "role.look",
    "access.promise",
    "access.promise_keep",
    "access.promise_drop",
    "access.promises_look",
    "household.send_link",
    "people.directive_set",
    "people.directive_lift",
    "people.directives_look",
)
SHOWN_AND_JUDGED = (
    "household.invite",
    "household.invite_again",
    "household.cancel_invitation",
    "household.change_role",
    "household.remove",
    "household.bring_back",
    "household.send_link",
    # Promising an access is giving it later: the owner may limit it or be asked first.
    "access.promise",
    "access.promise_keep",
    "people.merge",
    # A split may give an access back.
    "people.split",
    "role.create",
    "role.change",
    # Deleting a role people carry changes what they may do (ruling 20).
    "role.delete",
    "people.forget",
    "people.forget_me",
    "people.directive_set",
    "people.directive_lift",
    # A former owner's rule removed changes who may do what.
    "people.owner_rule_remove",
)
SILENT_YET_HIS = (
    "people.open",
    "people.complete",
    "people.erase",
    "people.link",
    "people.unlink",
    "people.mistake",
    "access.promise_drop",
    # A former owner's rule kept as it is: a mark.
    "people.owner_rule_keep",
)
READS = (
    "people.look",
    "role.look",
    "access.promises_look",
    "people.directives_look",
    "people.owner_rules_look",
)


def described(action_type: str, target: str | None = None, **facts: Any) -> DescribedAction:
    return DescribedAction("core", action_type, target, "household", "household", facts)


async def made_role(
    session: AsyncSession,
    name: str,
    base: str = "guest",
    *,
    allow: tuple[str, ...] = (),
    deny: tuple[str, ...] = (),
) -> MadeRole:
    return await create(
        session,
        name=name,
        base=base,  # type: ignore[arg-type]
        allow=allow,
        deny=deny,
        by="domo",
        reason=WHY,
        now=WHEN,
    )


def _subject(person: Person | None, role: str | None, assistant: bool) -> dict[str, Any]:
    if assistant:
        return {"subject_kind": "assistant"}
    if person is not None:
        return {"subject_kind": "person", "person_id": person.id}
    assert role is not None
    return {"subject_kind": "role", "role_id": STARTING_ROLES[role]}


async def owner_grant(
    session: AsyncSession,
    owner: Person,
    action_type: str,
    *,
    person: Person | None = None,
    role: str | None = None,
) -> None:
    """The owner's grant of ``action_type`` to ``person`` or a starting ``role`` (flushed)."""
    session.add(
        AccessGrant(
            **_subject(person, role, False),
            scope_kind="type",
            scope=action_type,
            reason="The owner's rule.",
            set_by=f"person:{owner.id}",
        )
    )
    await session.flush()


async def owner_lock(
    session: AsyncSession,
    owner: Person,
    action_type: str,
    *,
    person: Person | None = None,
    role: str | None = None,
    assistant: bool = False,
) -> None:
    """The owner's lock of ``action_type`` on ``person``, a starting ``role`` or the assistant
    (flushed)."""
    session.add(
        AccessLock(
            **_subject(person, role, assistant),
            scope_kind="type",
            scope=action_type,
            reason="The owner's rule.",
            set_by=f"person:{owner.id}",
        )
    )
    await session.flush()


async def gate(session: AsyncSession, actor: Actor, policy: PolicyTables = DEFAULT_POLICY) -> Gate:
    """What the base, the grants and the locks give ``actor`` now (``open``: nothing keeps a type
    from them; ``granted``: a grant holds on it too)."""
    return await gate_of(session, actor, policy, NOW)


async def with_account(session: AsyncSession, person: Person) -> Person:
    session.add(
        Account(person_id=person.id, username=person.display_name.lower(), password_hash="hash")
    )
    await session.flush()
    return person


# --- what a made role gives, and its ceiling -----------------------------------------------------


async def test_a_made_role_adds_and_removes_from_its_base(session, add_person):
    role = await made_role(session, "neighbour", allow=("note.leave",), deny=("models.step_up",))
    tom = await add_person("Tom", "guest", standing="visiting", made_role_id=role.id)
    sam = await add_person("Sam", "guest", standing="visiting")
    actor = actor_of(tom)
    assert actor.made_role == role.id
    his = await gate(session, actor)
    assert his.granted("note.leave")
    assert not his.open("models.step_up")
    # Without the role, the guest's starting bundle decides both.
    plain = await gate(session, actor_of(sam))
    assert not plain.granted("note.leave")
    assert plain.open("models.step_up")


@pytest.mark.parametrize("action_type", sorted(ROLE_CEILING))
async def test_the_ceiling_holds_at_write(session, action_type):
    with pytest.raises(AboveTheCeiling) as refused:
        await made_role(session, "neighbour", base="adult", allow=(action_type,))
    assert refused.value.types == (action_type,)
    assert await session.scalar(select(MadeRole.id).where(MadeRole.starting.is_(False))) is None


async def test_a_type_the_catalog_does_not_know_is_no_access(session):
    with pytest.raises(ValueError):
        await made_role(session, "neighbour", allow=("garden.water",))


async def test_the_owner_role_is_never_created_nor_copied(session):
    for name in ("Owner", " owner ", "ADULT", "guest"):
        with pytest.raises(RoleNameTaken):
            await made_role(session, name)
    with pytest.raises(AboveTheCeiling):
        await made_role(session, "steward", base="adult", allow=("household.transfer_ownership",))


async def test_a_made_role_s_name_is_taken_once(session):
    await made_role(session, "Neighbour")
    with pytest.raises(RoleNameTaken):
        await made_role(session, "neighbour")


async def test_a_grant_to_the_adults_never_reaches_a_child_marked_adult(session, add_person):
    alex = await add_person("Alex", "owner")
    paul = await add_person("Paul", "adult", is_child=True)
    # The owner's grant to every adult does not reach him: he holds the child's starting role.
    await owner_grant(session, alex, "device.entrust", role="adult")
    actor = actor_of(paul)
    assert actor.child
    assert not (await gate(session, actor)).granted("device.entrust")
    # The owner opens it to Paul himself: granted (whether it goes then is access's, no adult's
    # yes fixed in code).
    await owner_grant(session, alex, "device.entrust", person=paul)
    assert (await gate(session, actor)).granted("device.entrust")


async def test_the_owners_rule_on_the_base_role_beats_the_made_role(session, add_person):
    alex = await add_person("Alex", "owner")
    role = await made_role(session, "neighbour", allow=("note.leave",))
    tom = await add_person("Tom", "guest", made_role_id=role.id)
    await owner_lock(session, alex, "note.leave", role="guest")
    assert not (await gate(session, actor_of(tom))).open("note.leave")


async def test_a_deleted_role_gives_nothing(session, add_person):
    role = await made_role(session, "neighbour", allow=("note.leave",))
    tom = await add_person("Tom", "guest", made_role_id=role.id)
    assert (await gate(session, actor_of(tom))).granted("note.leave")
    await delete(session, role, by="domo", reason=WHY, now=WHEN)
    assert not (await gate(session, actor_of(tom))).granted("note.leave")


async def test_a_made_role_s_lock_hides_its_tool(session, add_person):
    # The list offers what nothing keeps from them; a role that denies a type keeps its tool out.
    role = await made_role(session, "neighbour", deny=("note.leave",))
    tom = await add_person("Tom", "guest", made_role_id=role.id)
    sam = await add_person("Sam", "guest")

    async def offered(person: Person) -> set[str]:
        gates = Gates(await gate(session, actor_of(person)), await gate(session, domo_actor()))
        return {
            tool.name for tool in tools_for(actor_of(person), TOOLS, DEFAULT_POLICY, gates=gates)
        }

    assert "note_leave" not in await offered(tom)
    assert "note_leave" in await offered(sam)


# --- who may agree for a child -------------------------------------------------------------------


_ROLE_COMPARED = re.compile(
    r"""\.role\s*(==|!=)\s*["']adult["']|["']adult["']\s*(==|!=)\s*\w+\.role"""
)
_ROLE_IN = re.compile(r"""\.role\s+(not\s+)?in\s+[^\n]*["']adult["']""")
_ROLE_GIVEN = re.compile(r"(may_agree_for_a_child|agrees_for_children)\(\s*[\w.]*\.role\b")


def test_no_check_of_who_agrees_reads_a_role_s_name():
    # ``store.agrees_for_others`` reads the kind of a record on purpose: it is the base of who
    # gives an adult's yes for someone else (design of step 3, 3.4 and 3.8), never a role's name
    # a made role or a grant changes.
    files = [path for path in (SOURCE / "confirmations").glob("*.py") if path.name != "store.py"]
    files.append(SOURCE / "madetools" / "offered.py")
    for path in files:
        text = path.read_text(encoding="utf-8")
        for pattern in (_ROLE_COMPARED, _ROLE_IN, _ROLE_GIVEN):
            assert not pattern.search(text), (path.name, pattern.pattern)


# --- the gestures on people ----------------------------------------------------------------------


def test_people_gestures_are_in_no_role():
    for role in ("adult", "child", "guest"):
        assert PEOPLE_GESTURES.isdisjoint(actions_allowed(role)), role
    assert actions_allowed("owner") >= PEOPLE_GESTURES
    assert PEOPLE_GESTURES <= DOMO_ACTIONS
    assert PEOPLE_GESTURES.isdisjoint(NOT_ON_HIS_OWN)
    assert OWNER_DIRECTIVE_ACTIONS <= OWNER_ONLY_ACTIONS
    assert {"people.look", "people.forget_me"} <= actions_allowed("guest")
    assert "child.agree" in actions_allowed("adult") and "child.agree" not in ROLE_CEILING


async def test_the_owner_may_open_a_gesture_to_one_person(session, add_person):
    alex = await add_person("Alex", "owner")
    dana = await add_person("Dana", "adult")
    tom = await add_person("Tom", "adult")
    await owner_grant(session, alex, "household.invite", person=dana)
    assert (await gate(session, actor_of(dana))).granted("household.invite")
    assert not (await gate(session, actor_of(tom))).granted("household.invite")


async def test_a_guest_announcing_a_friend_lets_the_assistant_act_in_his_own_name(
    session_factory, monkeypatch
):
    alex, sam, conversation, reply_id = await _household(session_factory)
    judged = judge_with(monkeypatch)
    ctx = _ctx(session_factory, sam, conversation)
    await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    record = await handle_tool_call(invite(his=True), ctx=ctx, reply_id=reply_id)
    assert record.status == "done"
    # The judge weighed it as his idea, with his reason.
    assert len(judged.asked) == 1
    assert judged.contexts[-1].idea == REASON
    # The owner's lock on Sam comes first, in code: no judge.
    async with session_factory() as writer:
        writer.add(
            AccessLock(
                subject_kind="person",
                person_id=sam.id,
                scope_kind="type",
                scope="household.invite",
                reason="Sam may not invite.",
                set_by=f"person:{alex.id}",
            )
        )
        await writer.commit()
    await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    again = await handle_tool_call(
        invite({"display_name": "Paul", "role": "guest", "guest_days": 1}, his=True),
        ctx=ctx,
        reply_id=reply_id,
    )
    assert again.status == "refused" and len(judged.asked) == 1


# --- subjects, undoing, shown or silent ----------------------------------------------------------


def test_every_new_type_has_its_subject_rule():
    assert set(NEW_TYPES) <= KNOWN_ACTIONS
    assert set(NEW_TYPES) <= set(SUBJECT_RULES)


def test_a_record_s_key_is_the_same_when_opened_and_when_erased():
    record = str(uuid.uuid4())
    turn = uuid.uuid4()
    opened = subject_of(described("people.open"), {"id": record}, turn)
    erased = subject_of(described("people.erase", f"person:{record}"), None, turn)
    assert opened.key == erased.key == f"person:{record}"
    assert opened.belongs_to == erased.belongs_to == HOUSE
    assert subject_of(described("people.open"), None, turn).key is None


def test_the_keys_of_links_merges_promises_and_directives():
    dana, alex = uuid.uuid4(), uuid.uuid4()
    turn = uuid.uuid4()
    link = described("people.link", **{"from": f"person:{dana}", "to": f"person:{alex}"})
    assert subject_of(link, None, turn).key == f"link:{dana}:{alex}"
    merged = described("people.split", kept=f"person:{alex}", absorbed=f"person:{dana}")
    assert subject_of(merged, None, turn).key == f"person:{alex}"
    kept = described("access.promise_keep", f"person:{dana}", promise="p1")
    assert subject_of(kept, None, turn).key == f"person:{dana}"
    assert subject_of(described("people.directive_set", kind="no_new_people"), None, turn).key == (
        "directive:no_new_people"
    )
    assert subject_of(described("people.forget_me", f"person:{turn}"), None, turn).belongs_to == (
        turn
    )


async def test_what_is_about_someone_of_the_house_is_the_owner_s_to_answer(session, add_person):
    alex = await with_account(session, await add_person("Alex", "owner"))
    dana = await with_account(session, await add_person("Dana", "adult"))
    for action_type in ("people.complete", "people.mistake", "household.send_link"):
        action = described(action_type, f"person:{dana.id}")
        subject = subject_of(action, None, dana.id)
        assert await concerned_of(session, subject, action, NOW) == alex.id


def test_the_new_undoing_types_name_known_types():
    for undoing in ("people.erase", "people.split", "people.unlink", "role.delete"):
        assert undoing in UNDOES
    for undoing, undone in UNDOES.items():
        assert undoing in KNOWN_ACTIONS and undone <= KNOWN_ACTIONS, undoing
    assert (
        UNDOES["people.mistake"]
        == UNDOES["people.directive_set"]
        == {
            "household.invite",
            "household.change_role",
            "household.bring_back",
            "access.promise_keep",
        }
    )
    assert {"household.invite", "access.promise_keep"} <= UNDOES["household.change_role"]


def test_each_people_type_is_shown_and_judged_as_the_table_says():
    for action_type in SHOWN_AND_JUDGED:
        assert not is_silent(action_type) and needs_the_judge(action_type), action_type
        assert action_type not in SILENT_YET_HIS_IDEA
    for action_type in SILENT_YET_HIS:
        assert is_silent(action_type) and not needs_the_judge(action_type), action_type
    # The look at a record is a read his own idea reaches (to check for a duplicate), and so is the
    # look at the promises that wait (the day he recognises someone, in anyone's turn), and the
    # look at the roles a review offers him on his own.
    his_reads = ("people.look", "access.promises_look", "role.look")
    assert {*SILENT_YET_HIS, *his_reads} == SILENT_YET_HIS_IDEA
    for action_type in (*READS, "child.agree"):
        assert is_silent(action_type) and action_type in CHANGES_NOTHING, action_type
        assert (action_type in SILENT_YET_HIS_IDEA) == (action_type in his_reads)


class OpenARecord:
    """A test-only tool of the type ``people.open``: a record opened (its id in the result)."""

    definition = ToolDefinition(
        name="open_a_record",
        description="Open a record.",
        parameters={"type": "object", "properties": {}, "additionalProperties": False},
    )
    action_type = "people.open"
    opened = str(uuid.uuid4())

    async def describe(self, arguments: JsonObject, actor: Actor, ctx: Any) -> DescribedAction:
        return described(self.action_type)

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        return ToolOutcome("done", {"id": self.opened}, {"key": "action.card.done", "params": {}})


async def test_a_silent_people_gesture_takes_the_mark_and_another_silent_tool_does_not(
    session_factory, monkeypatch
):
    _, sam, conversation, reply_id = await _household(session_factory)
    judged = judge_with(monkeypatch)
    ctx = replace(
        _ctx(session_factory, sam, conversation),
        registry={**TOOLS, "open_a_record": OpenARecord()},
    )
    await handle_tool_call(mark(), ctx=ctx, reply_id=reply_id)
    search = ToolCall("s", "memory_search", json.dumps({"words": "Tom"}))
    await handle_tool_call(search, ctx=ctx, reply_id=reply_id)
    assert ctx.own_idea is not None
    record = await handle_tool_call(
        ToolCall("o", "open_a_record", "{}"), ctx=ctx, reply_id=reply_id
    )
    assert record.status == "done"
    assert ctx.own_idea is None
    assert judged.asked == []
    stored = (await _actions(session_factory, reply_id))[-1]
    assert (stored.action_type, stored.by_domo, stored.idea_reason) == ("people.open", True, REASON)
    assert stored.subject_key == f"person:{OpenARecord.opened}"


async def test_the_owner_locks_a_new_gesture_away_from_the_assistant(session, add_person):
    alex = await add_person("Alex", "owner")
    assert (await gate(session, domo_actor())).granted("people.open")
    await owner_lock(session, alex, "people.open", assistant=True)
    assert not (await gate(session, domo_actor())).open("people.open")


# --- R55's cost: a role given at the invitation, then changed ------------------------------------


async def test_a_role_given_at_the_invitation_then_changed_is_noted_as_undone(
    session_factory, monkeypatch
):
    alex = (await _people(session_factory, ("Alex", "owner")))["Alex"]
    judge_with(monkeypatch, Verdict("do", reason="a friend of the house"))
    ctx, reply_id, _ = await _turn(session_factory, alex, on_his_own=True, reply_message_id=None)
    tom_as_adult = {"display_name": "Tom", "role": "adult"}
    assert (
        await handle_tool_call(invite(tom_as_adult, his=True), ctx=ctx, reply_id=reply_id)
    ).status == ("done")
    invited = await action_of(session_factory, "household.invite")
    async with session_factory() as writer:
        writer.add(Person(display_name="Tom", role="adult"))
        await writer.commit()
    ctx, reply_id, _ = await _turn(session_factory, alex, said="Tom is only passing by.")
    record = await handle_tool_call(
        call("household_change_role", {"person": "Tom", "role": "guest", "guest_days": 2}),
        ctx=ctx,
        reply_id=reply_id,
    )
    assert record.status == "done", record.model_result
    assert "undoes" in record.model_result
    undone = [fact for fact in await facts(session_factory) if fact.kind == "undone"]
    assert [fact.action_id for fact in undone] == [invited.id]


async def test_a_role_given_at_a_return_then_changed_is_noted_as_undone(
    session_factory, monkeypatch
):
    people = await _people(session_factory, ("Alex", "owner"), ("Tom", "adult"))
    alex, tom = people["Alex"], people["Tom"]
    async with session_factory() as writer:
        gone = await writer.get(Person, tom.id)
        assert gone is not None
        gone.disabled_at, gone.state = WHEN - timedelta(days=3), "gone"
        await writer.commit()
    judge_with(monkeypatch, Verdict("do", reason="Tom is back for good"))
    ctx, reply_id, _ = await _turn(session_factory, alex, on_his_own=True, reply_message_id=None)
    back = await handle_tool_call(
        # His own act, in a turn of his own: it carries his reason (``people.whose``).
        call(
            "household_bring_back",
            {"person": "Tom", "role": "adult", "reason": "Tom is back for good"},
        ),
        ctx=ctx,
        reply_id=reply_id,
    )
    assert back.status == "done", back.model_result
    brought = await action_of(session_factory, "household.bring_back")
    async with session_factory() as writer:
        returned = await writer.get(Person, tom.id)
        assert returned is not None
        returned.disabled_at, returned.state = None, "has_access"
        await writer.commit()
    ctx, reply_id, _ = await _turn(session_factory, alex, said="Tom is only passing by.")
    record = await handle_tool_call(
        call("household_change_role", {"person": "Tom", "role": "guest", "guest_days": 2}),
        ctx=ctx,
        reply_id=reply_id,
    )
    assert record.status == "done", record.model_result
    undone = [fact for fact in await facts(session_factory) if fact.kind == "undone"]
    assert [fact.action_id for fact in undone] == [brought.id]


# --- fix round 1 ---------------------------------------------------------------------------------


async def test_a_role_right_for_the_adults_never_reaches_a_child_marked_person(session, add_person):
    alex = await add_person("Alex", "owner")
    paul = await add_person("Paul", "adult", is_child=True)
    dana = await add_person("Dana", "adult")
    await owner_grant(session, alex, "household.invite", role="adult")
    assert (await gate(session, actor_of(dana))).granted("household.invite")
    assert not (await gate(session, actor_of(paul))).granted("household.invite")
    # A grant on the role "child" reaches every child-marked person (no adult's yes fixed in code).
    await owner_grant(session, alex, "household.invite", role="child")
    assert (await gate(session, actor_of(paul))).granted("household.invite")


@pytest.mark.parametrize("action_type", ["spending.limit", "household.invite", "policy.update"])
async def test_a_role_denies_nothing_above_its_ceiling_either(session, action_type):
    with pytest.raises(AboveTheCeiling):
        await made_role(session, "neighbour", deny=(action_type,))


async def test_a_change_refused_renames_nothing(session):
    role = await made_role(session, "neighbour")
    with pytest.raises(AboveTheCeiling):
        await change(
            session,
            role,
            name="gardener",
            allow=("policy.update",),
            deny=(),
            forget=(),
            by="domo",
            reason=WHY,
            now=WHEN,
        )
    assert (role.name, role.name_key) == ("neighbour", "neighbour")


async def test_a_role_s_name_is_kept_as_compared(session):
    role = await made_role(session, "  Big   Neighbour ")
    assert (role.name, role.name_key) == ("Big Neighbour", "big neighbour")
    with pytest.raises(RoleNameTaken):
        await made_role(session, "OWNER")


def test_forgetting_oneself_is_about_the_person_of_the_turn():
    turn = uuid.uuid4()
    subject = subject_of(described("people.forget_me"), None, turn)
    assert subject.key == f"person:{turn}" and subject.belongs_to == turn


def test_a_made_role_never_gives_what_the_assistant_does_not_have():
    """A role the assistant makes never lets its bearer change someone else's texts, nor open a
    port of the machine that hosts him: neither is his to give."""
    assert {"texts.for_someone", "net.open_host"} <= ROLE_CEILING


async def test_a_made_role_may_take_away_forget_me_and_leaving(session, add_person):
    """The assistant makes a role for Sam that takes away "forget me" and leaving the household:
    written, and it holds when read (the owner's answer of 2026-11-27, "Oui, Domo juge")."""
    role = await made_role(
        session, "lodger", base="adult", deny=("people.forget_me", "household.leave")
    )
    sam = await add_person("Sam", "adult", made_role_id=role.id)
    hers = await gate(session, actor_of(sam))
    for action_type in ("people.forget_me", "household.leave"):
        assert not hers.open(action_type)
    with pytest.raises(AboveTheCeiling):
        await made_role(session, "keeper", base="adult", allow=("household.leave",))
