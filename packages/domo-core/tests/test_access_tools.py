"""The assistant writes access himself (design of step 3, part 3.5): ``access_give``,
``access_withdraw``, ``lock_set``, ``lock_lift`` and ``access_look``. Who may write what is the
code's; giving and lifting open rights, so only the owner's word does it at once, else the judge."""

import json
from typing import Any

import pytest
from domo_core.access.decide import Verdict
from domo_core.access.models import AccessGrant, AccessLock
from domo_core.access.question import roles_of
from domo_core.accounts.models import Person
from domo_core.conversation import access_step
from domo_core.conversation.execution import handle_tool_call
from domo_core.llm.types import ToolCall
from domo_core.people import made_roles
from domo_core.people.models import MadeRole
from domo_core.world.models import Place
from sqlalchemy import select
from test_access_wiring import FakeJudge, _answers
from test_concerned_person import _people, _turn
from test_own_idea import LIVE


@pytest.fixture
def judged(monkeypatch: pytest.MonkeyPatch) -> FakeJudge:
    fake = FakeJudge()

    class _Judge:
        def __init__(self, *_: Any) -> None:
            pass

        async def __call__(self, *args: Any) -> Verdict:
            return await fake.judge(*args)

    monkeypatch.setattr(access_step, "AccessJudge", _Judge)
    return fake


def _call(name: str, **arguments: Any) -> ToolCall:
    return ToolCall("a", name, json.dumps(arguments))


async def _rows(session_factory: Any, model: Any) -> list[Any]:
    async with session_factory() as reader:
        # The starting roles' bundles are grants too: only those written here are counted.
        query = select(model).where(model.ended_at.is_(None), model.subject_kind != "assistant")
        query = query.where(model.role_id.is_(None))
        return list(await reader.scalars(query))


async def test_the_owner_gives_dana_the_garage_door_with_her_words_and_no_judge(
    session_factory, judged: FakeJudge
):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    call = _call(
        "access_give", person="Dana", kind="garage_door", until="2026-12-13T20:00:00+00:00",
        reason="she parks there this week", their_words="let Dana open the garage this week",
    )  # fmt: skip
    record = await handle_tool_call(call, ctx=ctx, reply_id=reply_id)
    assert record.status == "done", record.model_result
    [grant] = await _rows(session_factory, AccessGrant)
    assert (grant.person_id, grant.scope_kind, grant.scope) == (
        people["Dana"].id, "kind", "garage_door",
    )  # fmt: skip
    assert grant.words == "let Dana open the garage this week"
    assert grant.set_by == f"person:{people['Alex'].id}"
    assert judged.asked == []


async def test_an_adult_giving_on_the_house_goes_to_the_judge_then_the_code_refuses(
    session_factory, judged: FakeJudge
):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), ("Paul", "adult"))
    ctx, reply_id, _ = await _turn(session_factory, people["Dana"])
    record = await handle_tool_call(
        _call("access_give", person="Paul", kind="garage_door", reason="he asked"),
        ctx=ctx, reply_id=reply_id,
    )  # fmt: skip
    # What opens rights is the owner's word or the judge's (ruling R26); who may write it, the
    # code's: the house is the owner's to give.
    [(_, why, _)] = judged.asked
    assert "it changes what opens rights" in why.why
    assert record.status != "done"
    assert await _rows(session_factory, AccessGrant) == []


async def test_dana_locks_her_room_for_everyone_and_lifts_it(session_factory, judged: FakeJudge):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    dana = people["Dana"]
    async with session_factory() as writer:
        writer.add(Place(name="Dana's room", names=[], pinned=[], owner_person_id=dana.id))
        await writer.commit()
    ctx, reply_id, _ = await _turn(session_factory, dana)
    record = await handle_tool_call(
        _call("lock_set", everyone=True, room="Dana's room", reason="nobody in my room"),
        ctx=ctx, reply_id=reply_id,
    )  # fmt: skip
    assert record.status == "done", record.model_result
    [lock] = await _rows(session_factory, AccessLock)
    assert (lock.subject_kind, lock.scope_kind) == ("everyone", "place")
    _answers(judged, Verdict("do", reason="her own lock"))
    record = await handle_tool_call(_call("lock_lift", id=str(lock.id)), ctx=ctx, reply_id=reply_id)
    assert record.status == "done", record.model_result
    assert await _rows(session_factory, AccessLock) == []


async def test_nobody_lifts_a_lock_they_did_not_set_but_the_owner(
    session_factory, judged: FakeJudge
):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"), ("Paul", "child"))
    alex, dana = people["Alex"], people["Dana"]
    ctx, reply_id, _ = await _turn(session_factory, dana)
    record = await handle_tool_call(
        _call("lock_set", person="Paul", kind="console", hours=[20, 24], reason="bedtime"),
        ctx=ctx, reply_id=reply_id,
    )  # fmt: skip
    assert record.status == "done", record.model_result
    [lock] = await _rows(session_factory, AccessLock)
    assert (lock.hours_from, lock.hours_to) == (20, 24)
    paul_ctx, paul_reply, _ = await _turn(session_factory, people["Paul"])
    _answers(judged, Verdict("do", reason="fine"))
    record = await handle_tool_call(
        _call("lock_lift", id=str(lock.id)), ctx=paul_ctx, reply_id=paul_reply
    )
    assert record.status != "done"
    assert len(await _rows(session_factory, AccessLock)) == 1
    alex_ctx, alex_reply, _ = await _turn(session_factory, alex)
    record = await handle_tool_call(
        _call("lock_lift", id=str(lock.id)), ctx=alex_ctx, reply_id=alex_reply
    )
    assert record.status == "done", record.model_result


async def test_access_look_shows_what_holds_for_a_person(session_factory, judged: FakeJudge):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    await handle_tool_call(
        _call("access_give", person="Dana", action="note.leave", times=3, reason="for the week"),
        ctx=ctx, reply_id=reply_id,
    )  # fmt: skip
    record = await handle_tool_call(_call("access_look", person="Dana"), ctx=ctx, reply_id=reply_id)
    assert record.status == "done", record.model_result
    [given] = record.model_result["given"]
    assert given["scope"] == "type:note.leave" and given["reason"] == "for the week"
    assert record.model_result["locks"] == []


async def test_a_call_with_two_targets_is_invalid(session_factory, judged: FakeJudge):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "adult"))
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    record = await handle_tool_call(
        _call("access_give", person="Dana", kind="light", action="note.leave", reason="x"),
        ctx=ctx, reply_id=reply_id,
    )  # fmt: skip
    assert record.status == "invalid"


async def test_a_made_role_is_a_bundle_of_grants_and_locks_its_holder_carries(session_factory):
    people = await _people(session_factory, ("Alex", "owner"), ("Dana", "guest"))
    dana = people["Dana"]
    async with session_factory() as writer:
        role = await made_roles.create(
            writer, name="Neighbour", base="guest", allow=["device.entrust"],
            deny=["memory.search"], by="domo", reason="a neighbour who helps", now=LIVE,
        )  # fmt: skip
        held = await writer.get(Person, dana.id)
        assert held is not None
        held.made_role_id = role.id
        await writer.commit()
    async with session_factory() as reader:
        grants = list(
            await reader.scalars(select(AccessGrant).where(AccessGrant.role_id == role.id))
        )
        locks = list(await reader.scalars(select(AccessLock).where(AccessLock.role_id == role.id)))
        assert [(g.scope, g.ended_at) for g in grants] == [("device.entrust", None)]
        assert [lock.scope for lock in locks] == ["memory.search"]
        assert role.id in await roles_of(reader, dana.id)
    async with session_factory() as writer:
        again = await writer.get(MadeRole, role.id)
        assert again is not None
        await made_roles.change(
            writer, again, name=None, allow=[], deny=[], forget=["device.entrust"], by="domo",
            reason="no longer", now=LIVE,
        )  # fmt: skip
        await writer.commit()
    async with session_factory() as reader:
        live = await reader.scalars(
            select(AccessGrant).where(
                AccessGrant.role_id == role.id, AccessGrant.ended_at.is_(None)
            )
        )
        assert list(live) == []
