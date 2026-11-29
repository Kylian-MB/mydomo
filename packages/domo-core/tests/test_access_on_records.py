"""The household's own tools work on a record without an account (spec 6.4, 6.9, ruling 13): giving
a role gives an access to someone only known, removing takes it away, bringing back gives it again,
and each may be the assistant's own act, traced with his reason. What the owner removes is a
directive; what the assistant removed he may bring back; the owner's role is never given."""

import asyncio
import json
import uuid
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from domo_core.accounts.models import Account, Person
from domo_core.accounts.passwords import hash_password
from domo_core.audit.models import AuditEntry
from domo_core.confirmations.models import Confirmation
from domo_core.conversation import execution as execution_module
from domo_core.conversation.execution import handle_tool_call
from domo_core.household.models import Invitation
from domo_core.household.service import (
    InvitationUnavailable,
    Returning,
    accept_return,
    check_return,
    create_return_invitation,
)
from domo_core.llm.types import JsonObject, ToolCall
from domo_core.people import directives, made_roles, owners_rules, records
from domo_core.people.directives import under_directive
from domo_core.people.models import MadeRole, OwnerDirective, PersonAct, RoleAccess
from domo_core.policy.models import PolicyRight
from domo_core.tools.household_admin import OWNER_ROLE_NEVER_GIVEN
from sqlalchemy import event, func, select, text, update
from sqlalchemy.exc import DBAPIError
from test_concerned_person import _people, _requests, _turn, _yes
from test_own_idea import LIVE, Judged, mark

REASON = "Alex said his parents are here for the weekend"


async def _records(session_factory: Any, *names: str, **values: Any) -> dict[str, Person]:
    """Records the assistant knows by name, with no account: ``known`` unless ``values`` say."""
    columns: dict[str, Any] = {
        "role": "guest",
        "state": "known",
        "standing": "visiting",
        "origin": "domo",
        "origin_reason": "Alex said they come",
    } | values
    async with session_factory() as writer:
        made = {name: Person(display_name=name, **columns) for name in names}
        writer.add_all(made.values())
        await writer.commit()
    return made


def _call(tool: str, **arguments: Any) -> ToolCall:
    return ToolCall(uuid.uuid4().hex[:8], tool, json.dumps(arguments))


async def _run(ctx: Any, reply_id: uuid.UUID, *calls: ToolCall) -> Any:
    record = None
    for call in calls:
        record = await handle_tool_call(call, ctx=ctx, reply_id=reply_id)
    return record


async def _person(session_factory: Any, person: Person) -> Person:
    async with session_factory() as reader:
        found = await reader.get(Person, person.id)
        assert found is not None
        return found


async def _acts(session_factory: Any, person: Person) -> list[PersonAct]:
    async with session_factory() as reader:
        found = await reader.scalars(
            select(PersonAct).where(PersonAct.person_id == person.id).order_by(PersonAct.at)
        )
        return list(found)


async def _count(session_factory: Any, model: Any) -> int:
    async with session_factory() as reader:
        return await reader.scalar(select(func.count()).select_from(model)) or 0


@pytest.fixture
def judged(monkeypatch: pytest.MonkeyPatch) -> Judged:
    judge = Judged()
    monkeypatch.setattr(execution_module, "judge", judge)
    return judge


async def test_give_the_house_to_my_parents_gives_access_to_two_records_without_accounts(
    session_factory, judged
):
    people = await _people(session_factory, ("Alex", "owner"), grants=False)
    parents = await _records(session_factory, "Sam", "Tom")
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    for name in ("Sam", "Tom"):
        record = await _run(
            ctx, reply_id, _call("household_change_role", person=name, role="adult")
        )
        assert record.status == "done", record.model_result
    for parent in parents.values():
        now = await _person(session_factory, parent)
        assert (now.state, now.role, now.first_access_at is not None) == (
            "has_access",
            "adult",
            True,
        )
        [act] = await _acts(session_factory, parent)
        assert (act.act, act.by, act.reason) == (
            "access_given",
            f"person:{people['Alex'].id}",
            None,
        )
    async with session_factory() as reader:
        owners = await reader.scalars(select(Account.person_id))
        assert set(owners) == {people["Alex"].id}
    assert await _count(session_factory, Confirmation) == 0


async def test_the_assistant_gives_access_on_his_own_and_it_is_his_line(session_factory, judged):
    people = await _people(session_factory, ("Alex", "owner"), grants=False)
    sam = (await _records(session_factory, "Sam"))["Sam"]
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    record = await _run(
        ctx,
        reply_id,
        mark(REASON),
        _call("household_change_role", person="Sam", role="guest", reason=REASON),
    )
    assert record.status == "done", record.model_result
    assert (await _person(session_factory, sam)).state == "has_access"
    [act] = await _acts(session_factory, sam)
    assert (act.act, act.by, act.reason, act.turn_of) == (
        "access_given",
        "domo",
        REASON,
        people["Alex"].id,
    )
    async with session_factory() as reader:
        line = await reader.scalar(
            select(AuditEntry).where(AuditEntry.action == "people.access_given")
        )
    assert line is not None and line.actor == "domo"
    assert line.details["act_id"] == str(act.id)
    assert REASON not in json.dumps(line.details)


async def test_the_assistant_s_own_call_has_its_reason_and_a_person_s_has_none(
    session_factory, judged
):
    people = await _people(session_factory, ("Alex", "owner"), grants=False)
    await _records(session_factory, "Sam")
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    without = await _run(
        ctx, reply_id, mark(REASON), _call("household_change_role", person="Sam", role="adult")
    )
    assert without.status == "invalid"
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    theirs = await _run(
        ctx, reply_id, _call("household_change_role", person="Sam", role="adult", reason=REASON)
    )
    assert theirs.status == "invalid"


async def test_an_adult_removes_through_the_assistant_not_by_right(session_factory, judged):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), grants=False)
    sam = (await _records(session_factory, "Sam", state="has_access"))["Sam"]
    ctx, reply_id, _ = await _turn(session_factory, people["Dana"])
    hers = await _run(ctx, reply_id, _call("household_remove", person="Sam"))
    assert hers.status == "refused"
    assert hers.model_result["reason"] == "not_allowed"
    assert (await _person(session_factory, sam)).state == "has_access"
    his = await _run(
        ctx,
        reply_id,
        mark("Dana says Sam left this morning"),
        _call("household_remove", person="Sam", reason="Dana says Sam left this morning"),
    )
    assert his.status == "done", his.model_result
    assert (await _person(session_factory, sam)).state == "gone"
    [act] = await _acts(session_factory, sam)
    assert (act.act, act.by, act.turn_of) == ("access_removed", "domo", people["Dana"].id)
    assert await _count(session_factory, OwnerDirective) == 0


async def test_what_the_owner_removes_is_a_directive(session_factory, judged):
    people = await _people(session_factory, ("Alex", "owner"), grants=False)
    sam = (await _records(session_factory, "Sam", state="has_access"))["Sam"]
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    removed = await _run(ctx, reply_id, _call("household_remove", person="Sam"))
    assert removed.status == "done", removed.model_result
    assert (await _person(session_factory, sam)).state == "withdrawn"
    async with session_factory() as reader:
        directive = await under_directive(reader, sam.id, LIVE)
    assert directive is not None and directive.kind == "withdraw"
    back = await _run(
        ctx,
        reply_id,
        mark("Sam is back in town"),
        _call("household_bring_back", person="Sam", role="guest", reason="Sam is back in town"),
    )
    assert back.status == "refused", back.model_result
    assert back.model_result["reason"] == "owner_directive"
    assert (await _person(session_factory, sam)).state == "withdrawn"


async def test_someone_the_assistant_removed_may_come_back_through_him(session_factory, judged):
    people = await _people(session_factory, ("Alex", "owner"), grants=False)
    sam = (await _records(session_factory, "Sam", state="has_access"))["Sam"]
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    gone = await _run(
        ctx,
        reply_id,
        mark("Sam went home"),
        _call("household_remove", person="Sam", reason="Sam went home"),
    )
    assert gone.status == "done", gone.model_result
    assert (await _person(session_factory, sam)).state == "gone"
    back = await _run(
        ctx,
        reply_id,
        mark("Sam is here again"),
        _call("household_bring_back", person="Sam", role="guest", reason="Sam is here again"),
    )
    assert back.status == "done", back.model_result
    now = await _person(session_factory, sam)
    assert (now.state, now.disabled_at) == ("has_access", None)
    # No account: the access is given at once, with no link.
    assert await _count(session_factory, Invitation) == 0
    acts = [(act.act, act.by, act.reason) for act in await _acts(session_factory, sam)]
    assert acts == [
        ("access_removed", "domo", "Sam went home"),
        ("access_given", "domo", "Sam is here again"),
    ]


async def test_a_made_role_is_given_by_its_name(session_factory, judged):
    people = await _people(session_factory, ("Alex", "owner"), grants=False)
    tom = (await _records(session_factory, "Tom"))["Tom"]
    async with session_factory() as writer:
        role = await made_roles.create(
            writer,
            name="Family friend",
            base="adult",
            allow=(),
            deny=(),
            by="domo",
            reason="Tom comes often",
            now=LIVE,
        )
        await writer.commit()
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    record = await _run(
        ctx, reply_id, _call("household_change_role", person="Tom", role="family friend")
    )
    assert record.status == "done", record.model_result
    now = await _person(session_factory, tom)
    assert (now.state, now.role, now.made_role_id) == ("has_access", "adult", role.id)


async def test_the_owners_role_is_never_given(session_factory, judged):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), grants=False)
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    for arguments in (
        {"person": "Dana", "role": "owner", "reason": "Alex is away for a year"},
        {"person": "Dana", "role": "Owner", "reason": "Alex is away for a year"},
    ):
        record = await _run(
            ctx,
            reply_id,
            mark("Alex is away for a year"),
            _call("household_change_role", **arguments),
        )
        assert record.status == "invalid", record.model_result
        assert record.model_result["detail"] == OWNER_ROLE_NEVER_GIVEN
    assert (await _person(session_factory, people["Dana"])).role == "adult"


async def test_changing_the_role_of_someone_who_has_access_leaves_its_trace(
    session_factory, judged
):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), grants=False)
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    record = await _run(
        ctx, reply_id, _call("household_change_role", person="Dana", role="guest", guest_days=3)
    )
    assert record.status == "done", record.model_result
    [act] = await _acts(session_factory, people["Dana"])
    assert (act.act, act.by) == ("access_given", f"person:{people['Alex'].id}")


async def test_leaving_goes_through_the_records_and_leaves_its_trace(session_factory, judged):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), grants=False)
    ctx, reply_id, _ = await _turn(session_factory, people["Dana"])
    record = await _run(ctx, reply_id, _call("household_leave"))
    assert record.status == "done", record.model_result
    assert (await _person(session_factory, people["Dana"])).state == "gone"
    [act] = await _acts(session_factory, people["Dana"])
    assert (act.act, act.by) == ("access_removed", f"person:{people['Dana'].id}")


# --- what acts only on the people of the house, and what no tool acts on -----------------------


async def test_a_tool_for_the_people_of_the_house_refuses_a_mere_record(session_factory, judged):
    people = await _people(session_factory, ("Alex", "owner"), grants=False)
    await _records(session_factory, "Tom")
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    calls: list[tuple[str, JsonObject]] = [
        ("note_leave", {"recipient": "Tom", "text": "Dinner is at eight"}),
        ("household_transfer_ownership", {"person": "Tom"}),
    ]
    for tool, arguments in calls:
        record = await _run(ctx, reply_id, _call(tool, **arguments))
        assert record.status in ("invalid", "refused"), (tool, record.model_result)
    assert (await _person(session_factory, people["Alex"])).role == "owner"


async def test_no_tool_acts_on_a_refused_merged_or_forgotten_record(session_factory, judged):
    people = await _people(session_factory, ("Alex", "owner"), grants=False)
    sam = (await _records(session_factory, "Sam", state="has_access"))["Sam"]
    tom = (await _records(session_factory, "Tom", state="refused"))["Tom"]
    async with session_factory() as writer:
        writer.add(
            OwnerDirective(kind="refuse", person_id=tom.id, set_by=people["Alex"].id, set_at=LIVE)
        )
        writer.add(
            Person(
                display_name="Paul",
                role="guest",
                state="gone",
                disabled_at=LIVE,
                merged_into_id=sam.id,
            )
        )
        writer.add(
            Person(
                display_name="Dana", role="guest", state="gone", disabled_at=LIVE, forgotten_at=LIVE
            )
        )
        await writer.commit()
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    refused = await _run(
        ctx,
        reply_id,
        mark("Tom asked to come"),
        _call("household_change_role", person="Tom", role="guest", reason="Tom asked to come"),
    )
    assert refused.status == "refused" and refused.model_result["reason"] == "owner_directive"
    for name in ("Paul", "Dana"):
        for tool, arguments in (
            ("household_change_role", {"role": "adult"}),
            ("household_remove", {}),
            ("household_bring_back", {"role": "adult"}),
        ):
            record = await _run(ctx, reply_id, _call(tool, person=name, **arguments))
            assert record.status == "invalid", (name, tool, record.model_result)
    assert (await _person(session_factory, tom)).state == "refused"


# --- fix round 1 -------------------------------------------------------------------------------


async def test_the_owner_s_removal_after_his_own_yes_is_still_his_withdrawal(
    session_factory, judged
):
    people = await _people(session_factory, ("Alex", "owner"), grants=False)
    alex = people["Alex"]
    sam = (await _records(session_factory, "Sam", state="has_access"))["Sam"]
    async with session_factory() as writer:
        # The owner's rule: ask him first before removing anyone.
        writer.add(
            PolicyRight(
                person_id=alex.id,
                action_type="household.remove",
                ask="yes",
                summary="Ask me first.",
                owner_words="ask me first",
                created_by=alex.id,
            )
        )
        await writer.commit()
    ctx, reply_id, _ = await _turn(session_factory, alex)
    waiting = await _run(ctx, reply_id, _call("household_remove", person="Sam"))
    assert waiting.status == "waiting", waiting.model_result
    [request] = await _requests(session_factory)
    # His yes comes later, by the button: no message of his is answered then.
    outcome, _ = await _yes(replace(ctx, reply_message_id=None), request, alex)
    assert outcome == "executed"
    assert (await _person(session_factory, sam)).state == "withdrawn"
    ctx, reply_id, _ = await _turn(session_factory, alex)
    back = await _run(
        ctx,
        reply_id,
        mark("Sam is back in town"),
        _call("household_bring_back", person="Sam", role="guest", reason="Sam is back in town"),
    )
    assert back.status == "refused" and back.model_result["reason"] == "owner_directive"


async def test_the_assistant_s_own_removal_in_the_owner_s_turn_is_no_directive(
    session_factory, judged
):
    people = await _people(session_factory, ("Alex", "owner"), grants=False)
    sam = (await _records(session_factory, "Sam", state="has_access"))["Sam"]
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    done = await _run(
        ctx,
        reply_id,
        mark("Sam went home"),
        _call("household_remove", person="Sam", reason="Sam went home"),
    )
    assert done.status == "done", done.model_result
    assert (await _person(session_factory, sam)).state == "gone"
    assert await _count(session_factory, OwnerDirective) == 0


async def _child(session_factory: Any) -> Person:
    """Paul, a child of the household, with access."""
    return (
        await _records(session_factory, "Paul", role="child", is_child=True, state="has_access")
    )["Paul"]


async def test_the_owner_lifts_the_mark_of_a_child_with_the_child_role(session_factory, judged):
    people = await _people(session_factory, ("Alex", "owner"), grants=False)
    paul = await _child(session_factory)
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    record = await _run(ctx, reply_id, _call("household_change_role", person="Paul", role="adult"))
    assert record.status == "done", record.model_result
    now = await _person(session_factory, paul)
    assert (now.role, now.is_child) == ("adult", False)


async def test_the_assistant_or_an_adult_with_the_right_leaves_the_mark_of_a_child(
    session_factory, judged
):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), grants=False)
    paul = await _child(session_factory)
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    his = await _run(
        ctx,
        reply_id,
        mark("Paul turned eighteen, Alex says"),
        _call(
            "household_change_role",
            person="Paul",
            role="adult",
            reason="Paul turned eighteen, Alex says",
        ),
    )
    assert his.status == "done", his.model_result
    now = await _person(session_factory, paul)
    assert (now.role, now.is_child) == ("adult", True)
    async with session_factory() as writer:
        found = await writer.get(Person, paul.id)
        assert found is not None
        found.role = "child"
        writer.add(
            PolicyRight(
                person_id=people["Dana"].id,
                action_type="household.change_role",
                access="allow",
                summary="Dana may change roles.",
                owner_words="she may",
                created_by=people["Alex"].id,
            )
        )
        await writer.commit()
    ctx, reply_id, _ = await _turn(session_factory, people["Dana"])
    hers = await _run(ctx, reply_id, _call("household_change_role", person="Paul", role="adult"))
    assert hers.status == "done", hers.model_result
    now = await _person(session_factory, paul)
    assert (now.role, now.is_child) == ("adult", True)


async def test_a_return_link_never_lifts_the_mark_of_a_child(session, add_person, add_account):
    alex = await add_person("Alex", "owner")
    paul = await add_person(
        "Paul", "adult", is_child=True, state="gone", disabled_at=LIVE - timedelta(days=3)
    )
    await add_account(paul, "paul", hash_password("old password"))
    _, token = await create_return_invitation(
        session,
        person=paul,
        role="adult",
        guest_days=None,
        display_name="Paul",
        created_by=alex.id,
        now=LIVE,
    )
    assert token is not None
    returning = await check_return(session, token=token, password="a new password", now=LIVE)
    await accept_return(session, returning, hash_password("a new password"), now=LIVE)
    back = await session.get(Person, paul.id, populate_existing=True)
    assert back is not None and (back.state, back.is_child) == ("has_access", True)


# --- the made role at a return (the coordinator's ruling) --------------------------------------


async def _away_with_a_made_role(session, add_person, add_account, base: str):
    """Paul, an adult who carries a role made for the household on ``base``, gone with his
    account (the assistant removed him: the made role is kept for a return), and that role."""
    role = await made_roles.create(
        session,
        name="Family friend",
        base=base,  # type: ignore[arg-type]
        allow=(),
        deny=(),
        by="domo",
        reason="Paul comes often",
        now=LIVE,
    )
    paul = await add_person(
        "Paul",
        base,
        state="gone",
        disabled_at=LIVE - timedelta(days=3),
        made_role_id=role.id,
    )
    await add_account(paul, "paul", hash_password("old password"))
    return paul, role


async def _comes_back(session, paul: Person, alex: Person, role: str = "adult") -> Person:
    _, token = await create_return_invitation(
        session,
        person=paul,
        role=role,  # type: ignore[arg-type]
        guest_days=None,
        display_name="Paul",
        created_by=alex.id,
        now=LIVE,
    )
    assert token is not None
    returning = await check_return(session, token=token, password="a new password", now=LIVE)
    await accept_return(session, returning, hash_password("a new password"), now=LIVE)
    back = await session.get(Person, paul.id, populate_existing=True)
    assert back is not None
    return back


async def test_a_return_link_brings_the_made_role_back_when_its_base_is_the_link_s(
    session, add_person, add_account
):
    alex = await add_person("Alex", "owner")
    paul, role = await _away_with_a_made_role(session, add_person, add_account, "adult")
    back = await _comes_back(session, paul, alex)
    assert (back.state, back.role, back.made_role_id) == ("has_access", "adult", role.id)


async def test_a_return_link_leaves_a_made_role_of_another_base_or_one_deleted(
    session, add_person, add_account
):
    alex = await add_person("Alex", "owner")
    paul, role = await _away_with_a_made_role(session, add_person, add_account, "adult")
    back = await _comes_back(session, paul, alex, role="guest")
    assert (back.role, back.made_role_id) == ("guest", None)
    # Nobody carries it any more: it is deleted, as any role left unused.
    await session.refresh(role)
    assert role.deleted_at is not None


async def test_bringing_back_says_the_made_role_that_comes_back(session_factory, judged):
    people = await _people(session_factory, ("Alex", "owner"), grants=False)
    async with session_factory() as writer:
        role = await made_roles.create(
            writer,
            name="Family friend",
            base="adult",
            allow=(),
            deny=(),
            by="domo",
            reason="Paul comes often",
            now=LIVE,
        )
        paul = Person(
            display_name="Paul",
            role="adult",
            state="gone",
            disabled_at=LIVE - timedelta(days=3),
            made_role_id=role.id,
        )
        writer.add(paul)
        await writer.flush()
        writer.add(Account(person_id=paul.id, username="paul", password_hash="hash"))
        await writer.commit()
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    record = await _run(ctx, reply_id, _call("household_bring_back", person="Paul", role="adult"))
    assert record.status == "done", record.model_result
    assert record.model_result["made_role"] == "Family friend"
    assert "made_role_not_given_back" not in record.model_result
    guest = await _run(ctx, reply_id, _call("household_bring_back", person="Paul", role="guest"))
    assert guest.status == "done", guest.model_result
    assert guest.model_result["made_role_not_given_back"] == "Family friend"
    assert "made_role" not in guest.model_result


async def test_someone_with_an_account_is_brought_back_with_a_made_role_named(
    session_factory, judged
):
    """Alex: "bring Paul back as a nanny" (Paul has an account, "nanny" a made role): done; the
    link carries the role's base and the made role, which is his once he is back (final review
    B M8), never before: until he uses the link, his record carries nothing new."""
    people = await _people(session_factory, ("Alex", "owner"), grants=False)
    async with session_factory() as writer:
        nanny = await made_roles.create(
            writer, name="Nanny", base="adult", allow=(), deny=(), by="domo", reason="x", now=LIVE
        )
        paul = Person(
            display_name="Paul", role="adult", state="gone", disabled_at=LIVE - timedelta(days=3)
        )
        writer.add(paul)
        await writer.flush()
        writer.add(Account(person_id=paul.id, username="paul", password_hash="hash"))
        await writer.commit()
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    record = await _run(ctx, reply_id, _call("household_bring_back", person="Paul", role="Nanny"))
    assert record.status == "done", record.model_result
    assert record.model_result["role"] == "adult"
    assert record.model_result["made_role"] == "Nanny"
    async with session_factory() as reader:
        found = await reader.get(Person, paul.id)
        link = await reader.scalar(select(Invitation).where(Invitation.person_id == paul.id))
    assert found is not None and found.made_role_id is None
    assert link is not None and link.made_role_id == nanny.id
    back = await _uses_the_link(session_factory, link, paul)
    assert (back.role, back.made_role_id) == ("adult", nanny.id)


async def _uses_the_link(session_factory: Any, link: Invitation, person: Person) -> Person:
    """``person`` comes back with the return link ``link`` (as the page does once the password
    is typed), and their record as it is then."""
    async with session_factory() as writer:
        returning = Returning(
            invitation_id=link.id,
            person_id=person.id,
            username=person.display_name.lower(),
            display_name=person.display_name,
        )
        await accept_return(writer, returning, hash_password("a new password"), now=LIVE)
        await writer.commit()
    async with session_factory() as reader:
        back = await reader.get(Person, person.id)
    assert back is not None
    return back


async def test_a_made_role_named_on_a_return_link_waits_on_the_link(session_factory, judged):
    """Sam left carrying "Cook" (kept for a return). Alex: "bring Sam back as a nanny". Sam never
    uses the link: his record still carries "Cook", never "Nanny". Once he uses it, "Nanny" is
    his. Dana, who carried "Nanny" too, leaving it does not delete it while Sam's link waits. A
    "Nanny" deleted before he uses the link gives him his plain role, "Cook" left."""
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), grants=False)
    async with session_factory() as writer:
        cook = await made_roles.create(
            writer, name="Cook", base="adult", allow=(), deny=(), by="domo", reason="x", now=LIVE
        )
        nanny = await made_roles.create(
            writer, name="Nanny", base="adult", allow=(), deny=(), by="domo", reason="x", now=LIVE
        )
        sam = Person(
            display_name="Sam",
            role="adult",
            state="gone",
            disabled_at=LIVE - timedelta(days=3),
            made_role_id=cook.id,
        )
        tom = Person(
            display_name="Tom",
            role="adult",
            state="gone",
            disabled_at=LIVE - timedelta(days=3),
            made_role_id=cook.id,
        )
        writer.add_all((sam, tom))
        await writer.flush()
        writer.add_all(
            Account(person_id=who.id, username=who.display_name.lower(), password_hash="hash")
            for who in (sam, tom)
        )
        dana = await writer.get(Person, people["Dana"].id)
        assert dana is not None
        dana.made_role_id = nanny.id
        await writer.commit()
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    for who in ("Sam", "Tom"):
        done = await _run(ctx, reply_id, _call("household_bring_back", person=who, role="Nanny"))
        assert done.status == "done", done.model_result
        assert done.model_result["made_role"] == "Nanny"
    async with session_factory() as writer:
        waiting = await writer.get(Person, sam.id)
        assert waiting is not None and waiting.made_role_id == cook.id
        her = await writer.get(Person, people["Dana"].id)
        assert her is not None
        await records.leave_role(writer, her, now=LIVE)
        await writer.commit()
        assert await made_roles.unused(writer, before=LIVE + timedelta(days=1), now=LIVE) == []
    async with session_factory() as reader:
        kept = await reader.get(MadeRole, nanny.id)
        sams = await reader.scalar(select(Invitation).where(Invitation.person_id == sam.id))
        toms = await reader.scalar(select(Invitation).where(Invitation.person_id == tom.id))
    assert kept is not None and kept.deleted_at is None
    assert sams is not None and toms is not None
    back = await _uses_the_link(session_factory, sams, sam)
    assert (back.role, back.made_role_id) == ("adult", nanny.id)
    async with session_factory() as writer:
        gone = await writer.get(MadeRole, nanny.id)
        assert gone is not None
        gone.deleted_at = LIVE
        await writer.commit()
    back = await _uses_the_link(session_factory, toms, tom)
    assert (back.role, back.made_role_id) == ("adult", None)


async def _gone_with_a_link_naming(session_factory: Any, alex: Person, role: MadeRole) -> Person:
    """Sam, gone with his account, and a return link (Alex's) that names ``role``."""
    async with session_factory() as writer:
        sam = Person(
            display_name="Sam", role="adult", state="gone", disabled_at=LIVE - timedelta(days=3)
        )
        writer.add(sam)
        await writer.flush()
        writer.add(Account(person_id=sam.id, username="sam", password_hash="hash"))
        await create_return_invitation(
            writer,
            person=sam,
            role="adult",
            guest_days=None,
            display_name="Sam",
            created_by=alex.id,
            now=LIVE,
            made_role_id=role.id,
        )
        await writer.commit()
    return sam


@pytest.mark.parametrize("ended", ["cancelled", "expired"])
async def test_a_return_link_that_ended_no_longer_keeps_a_made_role(session_factory, ended):
    """Sam's return link named "Nanny", then was cancelled (or its week passed). Dana, the last
    to carry "Nanny", leaves it: nothing keeps it any more, it is deleted as unused."""
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), grants=False)
    async with session_factory() as writer:
        nanny = await made_roles.create(
            writer, name="Nanny", base="adult", allow=(), deny=(), by="domo", reason="x", now=LIVE
        )
        dana = await writer.get(Person, people["Dana"].id)
        assert dana is not None
        dana.made_role_id = nanny.id
        await writer.commit()
    sam = await _gone_with_a_link_naming(session_factory, people["Alex"], nanny)
    async with session_factory() as writer:
        link = await writer.scalar(select(Invitation).where(Invitation.person_id == sam.id))
        assert link is not None
        if ended == "cancelled":
            link.cancelled_at = LIVE
        else:
            link.expires_at = LIVE - timedelta(seconds=1)
        her = await writer.get(Person, people["Dana"].id)
        assert her is not None
        await records.leave_role(writer, her, now=LIVE)
        await writer.commit()
    async with session_factory() as reader:
        gone = await reader.get(MadeRole, nanny.id)
    assert gone is not None and gone.deleted_at is not None


async def test_using_a_return_link_holds_its_made_role_until_it_is_settled(session_factory):
    """While Sam's link is being used, the "Nanny" it names is held: a deletion of it at that
    moment waits, and cannot leave Sam carrying a deleted role."""
    people = await _people(session_factory, ("Alex", "owner"), grants=False)
    async with session_factory() as writer:
        nanny = await made_roles.create(
            writer, name="Nanny", base="adult", allow=(), deny=(), by="domo", reason="x", now=LIVE
        )
        await writer.commit()
    sam = await _gone_with_a_link_naming(session_factory, people["Alex"], nanny)
    async with session_factory() as reader:
        link = await reader.scalar(select(Invitation).where(Invitation.person_id == sam.id))
    assert link is not None
    returning = Returning(
        invitation_id=link.id, person_id=sam.id, username="sam", display_name="Sam"
    )
    async with session_factory() as using, session_factory() as deleting:
        await accept_return(using, returning, hash_password("a new password"), now=LIVE)
        with pytest.raises(DBAPIError):
            await deleting.execute(
                select(MadeRole)
                .where(MadeRole.id == nanny.id)
                # What a deletion takes to mark the role deleted (an update of a column that
                # is not its key).
                .with_for_update(nowait=True, key_share=True)
            )
        await using.commit()


async def test_using_a_return_link_locks_the_role_before_the_person(session_factory):
    """The one lock order (``made_roles.LOCK_ORDER``): the role first, then the records, then the
    links. Using Sam's link, which names "Nanny" while his record carries it too, takes the
    role's lock, then his record's, then the link's, each FOR NO KEY UPDATE."""
    people = await _people(session_factory, ("Alex", "owner"), grants=False)
    async with session_factory() as writer:
        nanny = await made_roles.create(
            writer, name="Nanny", base="adult", allow=(), deny=(), by="domo", reason="x", now=LIVE
        )
        await writer.commit()
    sam = await _gone_with_a_link_naming(session_factory, people["Alex"], nanny)
    async with session_factory() as writer:
        carrier = await writer.get(Person, sam.id)
        assert carrier is not None
        carrier.made_role_id = nanny.id
        link = await writer.scalar(select(Invitation).where(Invitation.person_id == sam.id))
        await writer.commit()
    assert link is not None
    returning = Returning(
        invitation_id=link.id, person_id=sam.id, username="sam", display_name="Sam"
    )
    locks: list[str] = []

    def seen(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        if " FOR UPDATE" in statement or " FOR NO KEY UPDATE" in statement:
            locks.append(statement)

    async with session_factory() as using:
        engine = using.bind.sync_engine  # type: ignore[union-attr]
        event.listen(engine, "before_cursor_execute", seen)
        try:
            await accept_return(using, returning, hash_password("a new password"), now=LIVE)
            await using.commit()
        finally:
            event.remove(engine, "before_cursor_execute", seen)
    tables = [
        next((table for table in made_roles.LOCK_ORDER if f"FROM {table}" in lock), "other")
        for lock in locks
    ]
    # The one lock order: the role, then the person, then the link.
    assert set(made_roles.LOCK_ORDER) <= set(tables)
    assert [tables.index(table) for table in made_roles.LOCK_ORDER] == sorted(
        tables.index(table) for table in made_roles.LOCK_ORDER
    )
    # Never FOR UPDATE: a foreign key's check on one of these rows never waits for them.
    ours = [lock for lock, table in zip(locks, tables, strict=True) if table != "other"]
    assert all(" FOR NO KEY UPDATE" in lock for lock in ours), ours


async def test_leaving_a_role_someone_else_holds_does_not_wait_for_it(session_factory):
    """Dana leaves "Nanny", the last to carry it, while another act holds the role (a deletion
    of it under way): she leaves it at once, and its deletion as unused is left to that act or to
    the upkeep, never waited for with her record held."""
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), grants=False)
    async with session_factory() as writer:
        nanny = await made_roles.create(
            writer, name="Nanny", base="adult", allow=(), deny=(), by="domo", reason="x", now=LIVE
        )
        dana = await writer.get(Person, people["Dana"].id)
        assert dana is not None
        dana.made_role_id = nanny.id
        await writer.commit()
    async with session_factory() as holding, session_factory() as leaving:
        await holding.execute(
            select(MadeRole.id).where(MadeRole.id == nanny.id).with_for_update(key_share=True)
        )
        await leaving.execute(text("SET LOCAL lock_timeout = '3s'"))
        her = await leaving.get(Person, people["Dana"].id)
        assert her is not None
        await records.leave_role(leaving, her, now=LIVE)
        await leaving.commit()
        await holding.rollback()
    async with session_factory() as reader:
        role = await reader.get(MadeRole, nanny.id)
        left = await reader.get(Person, people["Dana"].id)
    assert left is not None and left.made_role_id is None
    assert role is not None and role.deleted_at is None


async def _waits_on_a_lock(session_factory: Any, task: "asyncio.Task[Any]") -> None:
    """Until ``task`` waits for a row another session holds (or ends first)."""
    for _ in range(400):
        if task.done():
            return
        async with session_factory() as probe:
            waiting = await probe.scalar(
                text(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE wait_event_type = 'Lock' AND datname = current_database()"
                )
            )
        if waiting:
            return
        await asyncio.sleep(0.05)
    raise AssertionError("nothing waited for a lock")


async def test_giving_a_role_a_return_link_holds_does_not_wait_for_it(session_factory):
    """While Sam's link that names "Nanny" is being used, another act gives Dana "Nanny" (her
    record held, the role named by a foreign key): it does not wait for the link's use, which
    holds "Nanny" the way a deletion does, so the two can never wait on each other."""
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), grants=False)
    async with session_factory() as writer:
        nanny = await made_roles.create(
            writer, name="Nanny", base="adult", allow=(), deny=(), by="domo", reason="x", now=LIVE
        )
        await writer.commit()
    sam = await _gone_with_a_link_naming(session_factory, people["Alex"], nanny)
    async with session_factory() as reader:
        link = await reader.scalar(select(Invitation).where(Invitation.person_id == sam.id))
    assert link is not None
    returning = Returning(
        invitation_id=link.id, person_id=sam.id, username="sam", display_name="Sam"
    )
    async with session_factory() as using, session_factory() as giving:
        await accept_return(using, returning, hash_password("a new password"), now=LIVE)
        await giving.execute(text("SET LOCAL lock_timeout = '3s'"))
        await giving.execute(
            update(Person).where(Person.id == people["Dana"].id).values(made_role_id=nanny.id)
        )
        await giving.commit()
        await using.commit()
    assert (await _person(session_factory, sam)).made_role_id == nanny.id
    assert (await _person(session_factory, people["Dana"])).made_role_id == nanny.id


async def test_the_owner_withdrawing_someone_who_uses_his_link_at_that_moment(session_factory):
    """Alex withdraws Sam while Sam uses his return link: the withdrawal holds Sam's record and
    then cancels his links; the link's use takes his record before his link, so it only waits.
    The withdrawal goes through, and the link then opens nothing."""
    people = await _people(session_factory, ("Alex", "owner"), grants=False)
    async with session_factory() as writer:
        nanny = await made_roles.create(
            writer, name="Nanny", base="adult", allow=(), deny=(), by="domo", reason="x", now=LIVE
        )
        await writer.commit()
    sam = await _gone_with_a_link_naming(session_factory, people["Alex"], nanny)
    async with session_factory() as reader:
        link = await reader.scalar(select(Invitation).where(Invitation.person_id == sam.id))
    assert link is not None
    returning = Returning(
        invitation_id=link.id, person_id=sam.id, username="sam", display_name="Sam"
    )
    password_hash = hash_password("a new password")

    async def uses_it() -> None:
        async with session_factory() as using:
            await accept_return(using, returning, password_hash, now=LIVE)
            await using.commit()

    async with session_factory() as withdrawing:
        # As the owner's tool holds the record it acts on.
        held = await withdrawing.scalar(
            select(Person).where(Person.id == sam.id).with_for_update(key_share=True)
        )
        assert held is not None
        use = asyncio.create_task(uses_it())
        await _waits_on_a_lock(session_factory, use)
        await withdrawing.execute(text("SET LOCAL lock_timeout = '3s'"))
        alex = await withdrawing.get(Person, people["Alex"].id)
        assert alex is not None
        await directives.set_directive(
            withdrawing,
            kind="withdraw",
            person=held,
            description=None,
            except_words=None,
            until=None,
            owner=alex,
            now=LIVE,
        )
        await withdrawing.commit()
    with pytest.raises(InvitationUnavailable):
        await use
    async with session_factory() as reader:
        cancelled = await reader.get(Invitation, link.id)
    assert cancelled is not None and cancelled.cancelled_at is not None
    assert cancelled.accepted_at is None
    assert (await _person(session_factory, sam)).state == "withdrawn"


async def test_a_record_given_another_role_while_its_deletion_waits_keeps_it(session_factory):
    """Dana and Tom carry "Nanny". Another act holds Dana's record when "Nanny" is deleted: the
    deletion waits for her. Meanwhile Dana is given "Cook" instead. Once it goes on, the
    deletion takes "Nanny" back from Tom only: Dana keeps "Cook" and is not told of "Nanny"."""
    people = await _people(
        session_factory, ("Alex", "owner"), ("Dana", "adult"), ("Tom", "adult"), grants=False
    )
    async with session_factory() as writer:
        nanny = await made_roles.create(
            writer, name="Nanny", base="adult", allow=(), deny=(), by="domo", reason="x", now=LIVE
        )
        cook = await made_roles.create(
            writer, name="Cook", base="adult", allow=(), deny=(), by="domo", reason="x", now=LIVE
        )
        await writer.execute(
            update(Person)
            .where(Person.id.in_((people["Dana"].id, people["Tom"].id)))
            .values(made_role_id=nanny.id)
        )
        await writer.commit()

    async def deletes_it() -> made_roles.Deleted:
        async with session_factory() as deleting:
            role = await deleting.get(MadeRole, nanny.id)
            assert role is not None
            done = await made_roles.delete(deleting, role, by="domo", reason="x", now=LIVE)
            await deleting.commit()
            return done

    async with session_factory() as changing:
        dana = await changing.scalar(
            select(Person).where(Person.id == people["Dana"].id).with_for_update(key_share=True)
        )
        assert dana is not None
        deletion = asyncio.create_task(deletes_it())
        await _waits_on_a_lock(session_factory, deletion)
        await records.leave_role(changing, dana, now=LIVE)
        dana.made_role_id = cook.id
        await changing.commit()
    deleted = await deletion
    assert deleted == made_roles.Deleted(carried=[people["Tom"].id], coming=[])
    assert (await _person(session_factory, people["Dana"])).made_role_id == cook.id
    assert (await _person(session_factory, people["Tom"])).made_role_id is None


async def test_a_role_given_after_it_was_found_unused_is_not_deleted_as_unused(session_factory):
    """The upkeep finds "Nanny" unused; before it deletes it, Dana is given "Nanny". Read again
    under its lock, it is wanted: it stays, and Dana keeps it."""
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), grants=False)
    async with session_factory() as writer:
        nanny = await made_roles.create(
            writer, name="Nanny", base="adult", allow=(), deny=(), by="domo", reason="x", now=LIVE
        )
        await writer.commit()
    async with session_factory() as cleaning:
        [found] = await made_roles.unused(cleaning, before=LIVE + timedelta(days=1), now=LIVE)
        async with session_factory() as giving:
            await giving.execute(
                update(Person).where(Person.id == people["Dana"].id).values(made_role_id=nanny.id)
            )
            await giving.commit()
        deleted = await made_roles.delete(
            cleaning, found, by="domo", reason=made_roles.UNUSED, now=LIVE
        )
        await cleaning.commit()
    assert deleted == made_roles.Deleted(carried=[], coming=[])
    async with session_factory() as reader:
        kept = await reader.get(MadeRole, nanny.id)
    assert kept is not None and kept.deleted_at is None
    assert (await _person(session_factory, people["Dana"])).made_role_id == nanny.id


async def test_a_role_deleted_meanwhile_is_not_deleted_again_by_its_last_carrier(session_factory):
    """Dana's act has "Nanny" read already when another act deletes it. Dana then leaves it: the
    role is read again once locked, and it is not deleted a second time (one trace)."""
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), grants=False)
    async with session_factory() as writer:
        nanny = await made_roles.create(
            writer, name="Nanny", base="adult", allow=(), deny=(), by="domo", reason="x", now=LIVE
        )
        dana = await writer.get(Person, people["Dana"].id)
        assert dana is not None
        dana.made_role_id = nanny.id
        await writer.commit()
    async with session_factory() as leaving:
        her = await leaving.get(Person, people["Dana"].id)
        stale = await leaving.get(MadeRole, nanny.id)
        assert her is not None and stale is not None and stale.deleted_at is None
        async with session_factory() as deleting:
            role = await deleting.get(MadeRole, nanny.id)
            assert role is not None
            await made_roles.delete(deleting, role, by="domo", reason="x", now=LIVE)
            await deleting.commit()
        await records.leave_role(leaving, her, now=LIVE)
        await leaving.commit()
    async with session_factory() as reader:
        traces = await reader.scalar(
            select(func.count())
            .select_from(PersonAct)
            .where(PersonAct.act == "role_deleted", PersonAct.role_id == nanny.id)
        )
    assert traces == 1


# --- a role's lines, rewritten while another act holds the role ----------------------------------


async def _nanny_with_a_line_of(session_factory: Any, writer: Person) -> MadeRole:
    """ "Nanny" (an adult's base) with a line ``writer`` said as owner: it allows ``plan.set``."""
    async with session_factory() as session:
        nanny = await made_roles.create(
            session, name="Nanny", base="adult", allow=(), deny=(), by="domo", reason="x", now=LIVE
        )
        session.add(
            RoleAccess(
                role_id=nanny.id,
                action_type="plan.set",
                access="allow",
                by_owner=True,
                set_by=writer.id,
            )
        )
        await session.commit()
        return nanny


async def _lines_of(session_factory: Any, role: MadeRole) -> list[tuple[str, str, bool, Any]]:
    async with session_factory() as reader:
        found = await reader.scalars(select(RoleAccess).where(RoleAccess.role_id == role.id))
        return sorted((line.action_type, line.access, line.by_owner, line.set_by) for line in found)


async def test_the_assistant_s_change_of_a_role_waits_for_the_owner_s_and_reads_his_line(
    session_factory,
):
    """Alex says a line for "Nanny" (``plan.set``, his own change, not committed yet) while the
    assistant changes the same type on the same role: the assistant's change waits for the role,
    reads its lines again once Alex's is committed, and finds his line in the way. Alex's line
    stays as he said it."""
    people = await _people(session_factory, ("Alex", "owner"), grants=False)
    async with session_factory() as writer:
        nanny = await made_roles.create(
            writer, name="Nanny", base="adult", allow=(), deny=(), by="domo", reason="x", now=LIVE
        )
        await writer.commit()

    async def his_change() -> Exception | None:
        async with session_factory() as changing:
            await changing.execute(text("SET LOCAL lock_timeout = '3s'"))
            role = await changing.get(MadeRole, nanny.id)
            assert role is not None
            try:
                await made_roles.change(
                    changing,
                    role,
                    name=None,
                    allow=(),
                    deny=("plan.set",),
                    forget=(),
                    by="domo",
                    reason="Nanny should not set plans",
                    now=LIVE,
                )
                await changing.commit()
            except Exception as error:  # noqa: BLE001 - what the change ended with is the test's
                return error
            return None

    async with session_factory() as alexs:
        role = await alexs.get(MadeRole, nanny.id)
        assert role is not None
        await made_roles.change(
            alexs,
            role,
            name=None,
            allow=("plan.set",),
            deny=(),
            forget=(),
            by=f"person:{people['Alex'].id}",
            reason=None,
            now=LIVE,
            by_owner=True,
        )
        assistant = asyncio.create_task(his_change())
        await _waits_on_a_lock(session_factory, assistant)
        await alexs.commit()
    ended = await assistant
    assert isinstance(ended, made_roles.OwnersRule), ended
    assert await _lines_of(session_factory, nanny) == [
        ("plan.set", "allow", True, people["Alex"].id)
    ]


async def test_removing_a_former_owner_s_line_never_removes_the_one_the_owner_says_again(
    session_factory,
):
    """Alex said a line for "Nanny" and handed the house to Dana. The assistant removes Alex's
    line (found and judged as Alex's) while Dana, the owner now, says that line again: her change
    waits for the role, and once the removal is done hers is written. The line in force is Dana's:
    only the very line that was judged was removed."""
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), grants=False)
    nanny = await _nanny_with_a_line_of(session_factory, people["Alex"])
    async with session_factory() as writer:
        await writer.execute(
            update(Person).where(Person.id == people["Alex"].id).values(role="adult")
        )
        await writer.execute(
            update(Person).where(Person.id == people["Dana"].id).values(role="owner")
        )
        await writer.commit()
    ref = f"role_line:{nanny.id}:plan.set"

    async def her_change() -> None:
        async with session_factory() as changing:
            await changing.execute(text("SET LOCAL lock_timeout = '3s'"))
            role = await changing.get(MadeRole, nanny.id)
            assert role is not None
            await made_roles.change(
                changing,
                role,
                name=None,
                allow=("plan.set",),
                deny=(),
                forget=(),
                by=f"person:{people['Dana'].id}",
                reason=None,
                now=LIVE,
                by_owner=True,
            )
            await changing.commit()

    async with session_factory() as removing:
        await owners_rules.lock(removing, ref)
        rule = await owners_rules.find(removing, ref, LIVE)
        assert rule is not None and rule.whose == "former_owner"
        dana = asyncio.create_task(her_change())
        await _waits_on_a_lock(session_factory, dana)
        await owners_rules.remove(removing, rule, by="domo", now=LIVE)
        await removing.commit()
    await dana
    assert await _lines_of(session_factory, nanny) == [
        ("plan.set", "allow", True, people["Dana"].id)
    ]


async def test_a_stay_shortened_while_another_act_removes_them_reads_them_again(session_factory):
    """Tom, a guest, stays five more days. Alex removes him (his record held, not committed yet)
    while the assistant shortens Tom's stay to three days: the shortening waits for Tom's record,
    reads him again, finds his stay no longer runs, and changes nothing of it."""
    people = await _people(session_factory, ("Alex", "owner"), grants=False)
    tom = (
        await _records(
            session_factory, "Tom", state="has_access", expires_at=LIVE + timedelta(days=5)
        )
    )["Tom"]
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    until = (LIVE + timedelta(days=3)).date().isoformat()

    async def shortens() -> Any:
        return await _run(
            ctx,
            reply_id,
            mark("Tom leaves earlier"),
            _call("record_complete", person="Tom", stay_until=until, reason="Tom leaves earlier"),
        )

    async with session_factory() as removing:
        held = await removing.scalar(
            select(Person).where(Person.id == tom.id).with_for_update(key_share=True)
        )
        assert held is not None
        shortening = asyncio.create_task(shortens())
        await _waits_on_a_lock(session_factory, shortening)
        held.state, held.disabled_at = "gone", LIVE
        await removing.commit()
    done = await shortening
    assert done.status == "done", done.model_result
    assert done.model_result.get("stay_not_changed") is True
    assert (await _person(session_factory, tom)).expires_at == LIVE + timedelta(days=5)


async def test_a_hand_over_locks_its_two_people_at_once_in_the_order_of_their_ids(
    session_factory, monkeypatch
):
    """Alex hands the house to Dana: the two records are locked in one statement, in the order of
    their ids (``made_roles.LOCK_ORDER``), as a merge or a split of the same two takes them."""
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), grants=False)
    monkeypatch.setattr(execution_module, "judge", Judged())
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    locks: list[tuple[str, str]] = []

    def seen(_conn: Any, _cursor: Any, statement: str, parameters: Any, *_: Any) -> None:
        if "FROM persons" in statement and " FOR NO KEY UPDATE" in statement:
            locks.append((statement, str(parameters)))

    async with session_factory() as probe:
        engine = probe.bind.sync_engine  # type: ignore[union-attr]
    event.listen(engine, "before_cursor_execute", seen)
    try:
        done = await _run(ctx, reply_id, _call("household_transfer_ownership", person="Dana"))
    finally:
        event.remove(engine, "before_cursor_execute", seen)
    assert done.status == "done", done.model_result
    _, first = locks[0]
    assert str(people["Alex"].id) in first and str(people["Dana"].id) in first
