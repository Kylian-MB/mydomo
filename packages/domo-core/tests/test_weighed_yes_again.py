"""What becomes of a yes held while it is weighed, when something else happens meanwhile
(``confirmations.weighing``): a "yes, but" is never written onto the request before its weighing
lets it run; the owner always has his buttons, the others once the weighing was lost; the upkeep
weighs a yes as sure, and with the means of its proof, as it was given; a verdict on a yes that no
longer counts only lets it go; a no given meanwhile wins; a decline is the assistant's own.

The same household as ``test_weighed_yes``: Alex the owner, Dana and Tom who live here, Sam an
adult visiting, Paul a child."""

import uuid
from datetime import timedelta
from typing import Any

import anyio
import pytest
from domo_core.accounts.actors import actor_of
from domo_core.accounts.models import Person
from domo_core.actions.catalog import CHILD_AGREE, DEFAULT_POLICY
from domo_core.confirmations import weighed_again, weighing
from domo_core.confirmations.judge import Judgement
from domo_core.confirmations.models import Confirmation
from domo_core.confirmations.routes import card_now, changers_of, confirmation_card
from domo_core.confirmations.service import (
    amend_confirmation,
    decide_confirmation,
    weigh_held_again,
)
from domo_core.conversation import execution as execution_module
from domo_core.household.settings import load_policy_settings
from domo_core.learning.models import WentWrong
from domo_core.policy.models import PolicyRight
from domo_core.policy.rights import load_rights
from domo_core.texts.view import REFERENCE
from domo_core.tools.context import ToolContext
from domo_core.tools.registry import TOOLS
from fakes import FakeChatModel
from sqlalchemy import select, update
from test_own_idea import LIVE, Judged
from test_weighed_yes import (
    HOUSE,
    Judge,
    Recorded,
    _audited,
    _conversation_of,
    _factory,
    _house_request,
    _house_tool,
    _key_tool,
    _paul_s_request,
    _people,
    _row,
    _yes,
)

LATER = LIVE + weighing.WEIGHING_HELD + timedelta(seconds=1)


async def _answer(
    session_factory: Any,
    cid: uuid.UUID,
    person: Person,
    judge: Any,
    tool: Recorded,
    *,
    approve: bool = True,
    via: Any = "button",
    now: Any = LIVE,
    means: str | None = None,
) -> tuple[str, Any]:
    return await decide_confirmation(
        session_factory=session_factory,
        confirmation_id=cid,
        decider=person,
        approve=approve,
        via=via,
        reply_message_id=None,
        ctx_factory=_factory(session_factory, person, judge, tool),
        registry={**TOOLS, tool.name: tool},
        policy=DEFAULT_POLICY,
        now=now,
        means=means,
    )


async def _dana_says_yes_but(
    session_factory: Any, people: dict[str, Any], judge: Any, monkeypatch: Any
) -> tuple[uuid.UUID, Recorded, str]:
    """Dana answers Paul's request "yes, but in the office"; the yes-judge asks nothing more."""
    monkeypatch.setattr(execution_module, "judge", Judged(Judgement("do")))
    tool = _key_tool()
    cid = await _paul_s_request(session_factory, people["Paul"], tool)
    dana = people["Dana"]
    ctx = ToolContext(
        session_factory=session_factory,
        actor=actor_of(dana),
        person=dana,
        conversation_id=await _conversation_of(session_factory, dana),
        origin="",
        gatekeeper=None,  # type: ignore[arg-type]
        clock=lambda: LIVE,
        registry={**TOOLS, tool.name: tool},
        policy=DEFAULT_POLICY,
        reply_message_id=None,
        change_grant=cid,
        owner_judge=judge,
    )
    outcome, _, _ = await amend_confirmation(
        session_factory=session_factory,
        confirmation_id=cid,
        new_arguments={"label": "office"},
        ask_again=False,
        ctx=ctx,
        now=LIVE,
        note="Dana prefers the office",
    )
    return cid, tool, outcome


async def _deny_dana_the_children(session_factory: Any, people: dict[str, Any]) -> None:
    async with session_factory() as writer:
        writer.add(
            PolicyRight(
                person_id=people["Dana"].id,
                action_type=CHILD_AGREE,
                access="deny",
                summary="Dana says no yes for the children.",
                owner_words="not Dana",
                created_by=people["Alex"].id,
            )
        )
        await writer.commit()


# --- a "yes, but" ------------------------------------------------------------------------


async def test_a_weighed_yes_but_runs_the_change_and_says_who_changed_it(
    session_factory, monkeypatch
):
    people = await _people(session_factory, *HOUSE)
    judge = Judge(FakeChatModel(weighing="run"))
    cid, tool, outcome = await _dana_says_yes_but(session_factory, people, judge, monkeypatch)
    assert outcome == "executed"
    assert tool.runs == [{"label": "office"}]
    assert [case["how"] for case in judge.cases()] == ["change"]
    c = await _row(session_factory, cid)
    assert (c.amended_arguments, c.decided_by, c.decided_via) == (
        {"label": "office"},
        people["Dana"].id,
        "change",
    )
    assert c.approver_note == "Dana prefers the office"
    assert c.weighing_change is None
    async with session_factory() as reader:
        changed = await changers_of(reader, [c], {})
    assert changed == {cid: (people["Dana"].id, "adult")}


async def test_a_yes_but_passed_on_leaves_the_request_as_it_was(session_factory, monkeypatch):
    people = await _people(session_factory, *HOUSE)
    judge = Judge(FakeChatModel(weighing=["adult: Another adult should agree.", "run"]))
    cid, tool, outcome = await _dana_says_yes_but(session_factory, people, judge, monkeypatch)
    assert outcome == "approver_changed"
    assert tool.runs == []
    c = await _row(session_factory, cid)
    assert (c.arguments, c.amended_arguments, c.approver_note) == ({"label": "home"}, None, None)
    assert (c.status, c.weighing_since, c.weighing_change) == ("pending", None, None)
    async with session_factory() as reader:
        assert await changers_of(reader, [c], {}) == {}
    # Tom's yes runs what Paul asked, not Dana's change.
    outcome, _ = await _yes(session_factory, cid, people["Tom"], judge, tool)
    assert outcome == "executed"
    assert tool.runs == [{"label": "home"}]


async def test_a_held_yes_but_lost_and_answered_by_another_leaves_the_request_as_it_was(
    session_factory, monkeypatch
):
    people = await _people(session_factory, *HOUSE)
    cid, tool, outcome = await _dana_says_yes_but(session_factory, people, Judge(None), monkeypatch)
    assert outcome == "weighing"
    c = await _row(session_factory, cid)
    assert (c.arguments, c.amended_arguments, c.approver_note) == ({"label": "home"}, None, None)
    outcome, _ = await _yes(
        session_factory, cid, people["Tom"], Judge(FakeChatModel(weighing="run")), tool, now=LATER
    )
    assert outcome == "executed"
    assert tool.runs == [{"label": "home"}]


async def test_a_decline_is_the_assistant_s_and_says_a_change_was_declined(
    session_factory, monkeypatch
):
    people = await _people(session_factory, *HOUSE)
    judge = Judge(FakeChatModel(weighing="decline: Not this one."))
    cid, _, outcome = await _dana_says_yes_but(session_factory, people, judge, monkeypatch)
    assert outcome == "refused"
    async with session_factory() as reader:
        facts = list(
            await reader.scalars(select(WentWrong).where(WentWrong.confirmation_id == cid))
        )
    assert [(fact.kind, fact.by_domo) for fact in facts] == [("judge_refused", True)]
    decided = [
        line
        for line in await _audited(session_factory, "confirmation.decided")
        if line["confirmation_id"] == str(cid)
    ]
    assert [line["changed"] for line in decided] == [True]


# --- who may answer while it is held -------------------------------------------------------------


async def test_the_owner_and_after_a_lost_weighing_the_others_have_their_buttons(session_factory):
    people = await _people(session_factory, *HOUSE)
    tool = _key_tool()
    cid = await _paul_s_request(session_factory, people["Paul"], tool)
    assert (await _yes(session_factory, cid, people["Dana"], Judge(None), tool))[0] == "weighing"
    c = await _row(session_factory, cid)
    async with session_factory() as reader:
        settings = await load_policy_settings(reader)
        rights = await load_rights(reader)

    def card(viewer: Person, now: Any) -> Any:
        return confirmation_card(
            c,
            viewer=viewer,
            settings=settings,
            texts=REFERENCE,
            now=now,
            rights=rights,
            policy=DEFAULT_POLICY,
        )

    alex, tom = people["Alex"], people["Tom"]
    assert (card(alex, LIVE).status, card(alex, LIVE).can_decide) == ("weighing", True)
    assert not card(tom, LIVE).can_decide
    assert card(tom, LATER).can_decide


@pytest.mark.parametrize("who", ["Tom", "Dana", "Alex"])
async def test_a_no_while_a_yes_is_weighed_wins(session_factory, who):
    people = await _people(session_factory, *HOUSE)
    tool = _key_tool()
    cid = await _paul_s_request(session_factory, people["Paul"], tool)
    go = anyio.Event()
    judge = Judge(FakeChatModel(weighing="run"), wait=go)
    outcomes: dict[str, str] = {}

    async def dana_says_yes() -> None:
        outcomes["yes"], _ = await _yes(session_factory, cid, people["Dana"], judge, tool)

    async with anyio.create_task_group() as group:
        group.start_soon(dana_says_yes)
        with anyio.fail_after(30):
            await judge.asked.wait()
        outcomes["no"], _ = await _answer(
            session_factory, cid, people[who], Judge(None), tool, approve=False
        )
        go.set()
    assert outcomes == {"no": "refused", "yes": "already_decided"}
    assert tool.runs == []
    assert (await _row(session_factory, cid)).status == "refused"


# --- the upkeep ----------------------------------------------------------------------------------


async def _claimed(session_factory: Any, cid: uuid.UUID) -> Any:
    async with session_factory() as session:
        claimed = await weighed_again.claim(session, cid, LATER, policy=DEFAULT_POLICY)
        await session.commit()
    return claimed


async def _again(session_factory: Any, held: Any, giver: Person, tool: Recorded, model: Any) -> Any:
    outcome, _ = await weigh_held_again(
        held,
        session_factory=session_factory,
        ctx_factory=_factory(session_factory, giver, Judge(model), tool),
        registry={**TOOLS, tool.name: tool},
        policy=DEFAULT_POLICY,
        now=LATER,
    )
    return outcome


async def test_the_upkeep_weighs_a_yes_as_sure_as_it_was_given(session_factory):
    people = await _people(session_factory, *HOUSE)
    dana = people["Dana"]
    tool = _key_tool()
    cid = await _paul_s_request(session_factory, people["Paul"], tool)
    # The judge raised it to a firm yes only because he doubted who spoke.
    async with session_factory() as writer:
        await writer.execute(
            update(Confirmation)
            .where(Confirmation.id == cid)
            .values(ask="explicit_yes", ask_before_doubt="yes")
        )
        await writer.commit()
    outcome, _ = await _answer(session_factory, cid, dana, Judge(None), tool, via="phrase")
    assert outcome == "weighing"
    claimed = await _claimed(session_factory, cid)
    assert claimed is not None
    assert await _again(session_factory, claimed[0], dana, tool, FakeChatModel()) == "executed"
    assert tool.runs == [{"label": "home"}]


async def test_the_upkeep_keeps_the_means_of_a_proof(session_factory):
    people = await _people(session_factory, *HOUSE)
    dana = people["Dana"]
    tool = _key_tool()
    cid = await _paul_s_request(session_factory, people["Paul"], tool)
    outcome, _ = await _answer(
        session_factory, cid, dana, Judge(None), tool, via="proof", means="password"
    )
    assert outcome == "weighing"
    claimed = await _claimed(session_factory, cid)
    assert claimed is not None
    assert await _again(session_factory, claimed[0], dana, tool, FakeChatModel()) == "executed"
    decided = [
        line
        for line in await _audited(session_factory, "confirmation.decided")
        if line["confirmation_id"] == str(cid)
    ]
    assert [line.get("means") for line in decided] == ["password"]


@pytest.mark.parametrize("verdict", ["decline: No.", "owner: The owner.", "adult: Another.", "run"])
async def test_a_verdict_on_a_yes_that_no_longer_counts_only_lets_it_go(session_factory, verdict):
    people = await _people(session_factory, *HOUSE)
    dana = people["Dana"]
    tool = _key_tool()
    cid = await _paul_s_request(session_factory, people["Paul"], tool)
    assert (await _yes(session_factory, cid, dana, Judge(None), tool))[0] == "weighing"
    held = weighing.held_of(await _row(session_factory, cid))
    assert held is not None
    await _deny_dana_the_children(session_factory, people)
    outcome = await _again(session_factory, held, dana, tool, FakeChatModel(weighing=verdict))
    assert outcome not in ("refused", "approver_changed", "executed")
    c = await _row(session_factory, cid)
    assert (c.status, c.approver_kind, c.weighing_since) == ("pending", "adult", None)
    assert (c.decided_by, c.weighed_out_id) == (None, None)
    assert tool.runs == []


async def test_a_verdict_on_a_request_past_its_lifetime_only_lets_it_go(session_factory):
    people = await _people(session_factory, *HOUSE)
    dana = people["Dana"]
    tool = _key_tool()
    cid = await _paul_s_request(session_factory, people["Paul"], tool)
    assert (await _yes(session_factory, cid, dana, Judge(None), tool))[0] == "weighing"
    held = weighing.held_of(await _row(session_factory, cid))
    assert held is not None
    async with session_factory() as writer:
        await writer.execute(
            update(Confirmation)
            .where(Confirmation.id == cid)
            .values(created_at=LIVE - timedelta(days=400))
        )
        await writer.commit()
    outcome = await _again(session_factory, held, dana, tool, FakeChatModel(weighing="decline: x"))
    assert outcome == "expired"
    assert (await _row(session_factory, cid)).status == "expired"


async def test_the_upkeep_lets_go_a_yes_whose_giver_lost_the_right(session_factory):
    people = await _people(session_factory, *HOUSE)
    tool = _key_tool()
    cid = await _paul_s_request(session_factory, people["Paul"], tool)
    assert (await _yes(session_factory, cid, people["Dana"], Judge(None), tool))[0] == "weighing"
    await _deny_dana_the_children(session_factory, people)
    assert await _claimed(session_factory, cid) is None
    assert (await _row(session_factory, cid)).weighing_since is None


# --- the minors ----------------------------------------------------------------------------------


async def test_another_adult_when_there_is_none_is_the_owner(session_factory):
    people = await _people(
        session_factory,
        ("Alex", "owner", {}),
        ("Dana", "adult", {}),
        ("Paul", "child", {"is_child": True}),
    )
    tool = _key_tool()
    cid = await _paul_s_request(session_factory, people["Paul"], tool)
    judge = Judge(FakeChatModel(weighing="adult: Another adult should agree."))
    outcome, record = await _yes(session_factory, cid, people["Dana"], judge, tool)
    assert outcome == "approver_changed"
    assert record.card["approver"] == "owner"
    assert (await _row(session_factory, cid)).approver_kind == "owner"


async def test_the_one_who_said_yes_still_sees_the_card_once_passed_on(session_factory):
    people = await _people(session_factory, *HOUSE)
    tool = _house_tool()
    cid = await _house_request(session_factory, people["Alex"], tool)
    judge = Judge(FakeChatModel(weighing="owner: The owner should say."))
    assert (await _yes(session_factory, cid, people["Sam"], judge, tool))[0] == "approver_changed"
    card = await card_now(session_factory, cid, viewer=people["Sam"], texts=REFERENCE, now=LIVE)
    assert card is not None and card.status == "pending" and not card.can_decide


# --- fix round 2 ---------------------------------------------------------------------------------


async def test_a_card_reloads_itself_only_for_who_has_nothing_to_answer_on_it(session_factory):
    people = await _people(session_factory, *HOUSE)
    tool = _key_tool()
    cid = await _paul_s_request(session_factory, people["Paul"], tool)
    assert (await _yes(session_factory, cid, people["Dana"], Judge(None), tool))[0] == "weighing"
    c = await _row(session_factory, cid)
    async with session_factory() as reader:
        settings = await load_policy_settings(reader)
        rights = await load_rights(reader)

    def card(viewer: Person, now: Any) -> Any:
        return confirmation_card(
            c,
            viewer=viewer,
            settings=settings,
            texts=REFERENCE,
            now=now,
            rights=rights,
            policy=DEFAULT_POLICY,
        )

    # The owner may answer it: his card never reloads under his form.
    assert card(people["Alex"], LIVE).poll_seconds is None
    assert card(people["Alex"], LATER).poll_seconds is None
    # Paul, who waits, sees it come while it is weighed, and later still once it was lost.
    assert card(people["Paul"], LIVE).poll_seconds == 3
    assert card(people["Paul"], LATER).poll_seconds == 30
    # Tom may answer once it was lost: no reload then.
    assert card(people["Tom"], LIVE).poll_seconds == 3
    assert card(people["Tom"], LATER).poll_seconds is None


async def test_the_owner_s_card_says_what_his_yes_must_be_while_a_yes_is_weighed(
    session_factory,
):
    people = await _people(session_factory, *HOUSE)
    tool = _key_tool()
    cid = await _paul_s_request(session_factory, people["Paul"], tool)
    async with session_factory() as writer:
        await writer.execute(
            update(Confirmation)
            .where(Confirmation.id == cid)
            .values(ask="explicit_yes", asked_by="rule", ask_why=None)
        )
        await writer.commit()
    assert (await _yes(session_factory, cid, people["Dana"], Judge(None), tool))[0] == "weighing"
    c = await _row(session_factory, cid)
    async with session_factory() as reader:
        settings = await load_policy_settings(reader)
        rights = await load_rights(reader)
    card = confirmation_card(
        c,
        viewer=people["Alex"],
        settings=settings,
        texts=REFERENCE,
        now=LIVE,
        rights=rights,
        policy=DEFAULT_POLICY,
    )
    assert card.can_decide
    assert card.asked == REFERENCE("confirmation.asked.rule.explicit_yes.yours")


async def test_a_run_replay_sent_to_the_owner_by_a_new_rule_keeps_the_change_apart(
    session_factory, monkeypatch
):
    people = await _people(session_factory, *HOUSE)
    cid, tool, outcome = await _dana_says_yes_but(session_factory, people, Judge(None), monkeypatch)
    assert outcome == "weighing"
    held = weighing.held_of(await _row(session_factory, cid))
    assert held is not None
    # Meanwhile Alex wants to answer Paul's new keys himself.
    async with session_factory() as writer:
        writer.add(
            PolicyRight(
                person_id=people["Paul"].id,
                action_type="key.add",
                access="allow",
                approver="owner",
                summary="Paul's keys wait for the owner.",
                owner_words="I answer for his keys",
                created_by=people["Alex"].id,
            )
        )
        await writer.commit()
    outcome = await _again(session_factory, held, people["Dana"], tool, FakeChatModel())
    assert outcome == "approver_changed"
    assert tool.runs == []
    c = await _row(session_factory, cid)
    assert (c.approver_kind, c.arguments, c.amended_arguments) == (
        "owner",
        {"label": "home"},
        None,
    )
    assert c.weighing_change is None
    async with session_factory() as reader:
        assert await changers_of(reader, [c], {}) == {}


async def test_another_adult_nobody_can_reach_is_no_other_adult(session_factory):
    people = await _people(
        session_factory,
        ("Alex", "owner", {}),
        ("Dana", "adult", {}),
        ("Paul", "child", {"is_child": True}),
    )
    # Tom lives here but has no account: nobody can reach him for a yes.
    async with session_factory() as writer:
        writer.add(Person(display_name="Tom", role="adult"))
        await writer.commit()
    tool = _key_tool()
    cid = await _paul_s_request(session_factory, people["Paul"], tool)
    judge = Judge(FakeChatModel(weighing="adult: Another adult should agree."))
    outcome, record = await _yes(session_factory, cid, people["Dana"], judge, tool)
    assert outcome == "approver_changed"
    assert record.card["approver"] == "owner"
