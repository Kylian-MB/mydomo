"""Someone else's yes is weighed before what it agrees to runs (the owner's decision, « Domo pèse
avant »).

Paul, a child, asks for something that waits for an adult's agreement; the assistant asks the
house's own request of an adult's yes. When Dana, Sam or Tom (not the owner) says yes, the code
checks first that they may (``store.approves``); then the assistant weighs that yes, on Alex's
model of the task ``judge``, before anything runs (``confirmations.weighing``): it lets it run,
asks Alex or another adult instead, or declines it with its reason. A model that does not answer
leaves the yes held: nothing runs, nothing is refused, and the upkeep weighs it again. Alex's own
yes is never weighed, and the owner's deny on ``house.set`` still keeps a yes out, in the code.
"""

import json
import uuid
from datetime import timedelta
from typing import Any

import anyio
import pytest
from domo_core.access.actor import Actor
from domo_core.accounts.actors import actor_of
from domo_core.accounts.models import Account, Person
from domo_core.actions.catalog import DEFAULT_POLICY, HOUSE_SET
from domo_core.actions.described import CUT_MARK, MAX_FACT_TEXT_LENGTH, DescribedAction
from domo_core.audit.models import AuditEntry
from domo_core.chat.models import Conversation
from domo_core.confirmations import weighed_again, weighing
from domo_core.confirmations.models import Confirmation
from domo_core.confirmations.routes import confirmation_card
from domo_core.confirmations.service import (
    decide_confirmation,
    may_decide,
    requester_context,
    weigh_held_again,
)
from domo_core.confirmations.store import awaiting_approval, create_confirmation
from domo_core.household.settings import load_policy_settings
from domo_core.llm.types import JsonObject, ModelCallError
from domo_core.policy.asks import Asked
from domo_core.policy.models import PolicyRight
from domo_core.policy.rights import load_rights
from domo_core.prompts import yes_weighing_prompt
from domo_core.texts.view import REFERENCE
from domo_core.tools.context import ToolContext, ToolOutcome
from domo_core.tools.registry import TOOLS
from fakes import FakeChatModel
from sqlalchemy import select
from test_own_idea import LIVE


class Recorded:
    """A test-only tool of a given type that records each run."""

    def __init__(self, name: str, action_type: str) -> None:
        self.name = name
        self.action_type = action_type
        self.runs: list[JsonObject] = []

    async def describe(self, arguments: JsonObject, actor: Actor, ctx: Any) -> DescribedAction:
        return DescribedAction("core", self.action_type, None, "self_profile", "household")

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        self.runs.append(dict(arguments))
        return ToolOutcome("done", {}, {"key": "action.card.done", "params": {}})


class Judge:
    """The owner's model of the task ``judge``, as ``ToolContext.owner_judge`` gives it: a fake
    model, asked for whose owner, or none (``None``: no key)."""

    def __init__(self, model: FakeChatModel | None, *, wait: anyio.Event | None = None) -> None:
        self.model = model
        self.asked_for: list[uuid.UUID] = []
        self.wait = wait
        self.asked = anyio.Event()

    async def __call__(self, owner_id: uuid.UUID) -> FakeChatModel | None:
        self.asked_for.append(owner_id)
        self.asked.set()
        if self.wait is not None:
            await self.wait.wait()
        return self.model

    def calls(self) -> list[Any]:
        return [] if self.model is None else self.model.weighing_calls()

    def cases(self) -> list[dict[str, Any]]:
        return [json.loads(call.messages[0].content) for call in self.calls()]


async def _people(session_factory: Any, *people: tuple[str, str, dict[str, Any]]) -> dict[str, Any]:
    """These people, each with an account and a conversation."""
    async with session_factory() as writer:
        made = {
            name: Person(display_name=name, role=role, **columns) for name, role, columns in people
        }
        writer.add_all(made.values())
        await writer.flush()
        writer.add_all(
            Account(person_id=person.id, username=name.lower(), password_hash="hash")
            for name, person in made.items()
        )
        writer.add_all(Conversation(person_id=person.id) for person in made.values())
        await writer.commit()
    return made


HOUSE = (
    ("Alex", "owner", {}),
    ("Dana", "adult", {}),
    ("Sam", "adult", {"standing": "visiting"}),
    ("Tom", "adult", {}),
    ("Paul", "child", {"is_child": True}),
)


async def _conversation_of(session_factory: Any, person: Person) -> uuid.UUID:
    async with session_factory() as reader:
        found = await reader.scalar(
            select(Conversation.id).where(Conversation.person_id == person.id)
        )
    assert found is not None
    return found


async def _paul_s_request(session_factory: Any, paul: Person, tool: Recorded) -> uuid.UUID:
    """Paul's request, waiting for an adult's yes (a key added: an adult agrees for a child)."""
    conversation = await _conversation_of(session_factory, paul)
    async with session_factory() as writer:
        c = await create_confirmation(
            writer,
            requester=actor_of(paul),
            tool_name=tool.name,
            arguments={"label": "home"},
            action=DescribedAction("core", tool.action_type, None, "self_profile", "household"),
            approver="adult",
            asked=Asked("yes", "approver"),
            conversation_id=conversation,
            message_id=None,
            now=LIVE,
        )
        await writer.commit()
        return c.id


async def _house_request(session_factory: Any, alex: Person, tool: Recorded) -> uuid.UUID:
    """The assistant's own request about the whole house, waiting in Alex's conversation for an
    adult's yes."""
    conversation = await _conversation_of(session_factory, alex)
    async with session_factory() as writer:
        c = await create_confirmation(
            writer,
            requester=Actor(alex.id, "owner"),
            tool_name=tool.name,
            arguments={"heating": "eco"},
            action=DescribedAction("core", tool.action_type, None, "self_profile", "household"),
            approver="adult",
            asked=Asked("yes", "approver"),
            conversation_id=conversation,
            message_id=None,
            now=LIVE,
            by_domo=True,
        )
        await writer.commit()
        return c.id


def _factory(session_factory: Any, person: Person, judge: Judge | None, tool: Recorded) -> Any:
    base = ToolContext(
        session_factory=session_factory,
        actor=actor_of(person),
        person=person,
        conversation_id=uuid.uuid4(),
        origin="",
        gatekeeper=None,  # type: ignore[arg-type]
        clock=lambda: LIVE,
        registry={**TOOLS, tool.name: tool},
        policy=DEFAULT_POLICY,
        reply_message_id=None,
        owner_judge=judge,
    )
    return requester_context(base)


async def _yes(
    session_factory: Any,
    cid: uuid.UUID,
    person: Person,
    judge: Judge | None,
    tool: Recorded,
    *,
    via: Any = "button",
    now: Any = LIVE,
) -> tuple[str, Any]:
    return await decide_confirmation(
        session_factory=session_factory,
        confirmation_id=cid,
        decider=person,
        approve=True,
        via=via,
        reply_message_id=None,
        ctx_factory=_factory(session_factory, person, judge, tool),
        registry={**TOOLS, tool.name: tool},
        policy=DEFAULT_POLICY,
        now=now,
    )


async def _row(session_factory: Any, cid: uuid.UUID) -> Confirmation:
    async with session_factory() as reader:
        found = await reader.get(Confirmation, cid)
    assert found is not None
    return found


async def _audited(session_factory: Any, action: str) -> list[dict[str, Any]]:
    async with session_factory() as reader:
        rows = await reader.scalars(select(AuditEntry).where(AuditEntry.action == action))
        return [dict(row.details) for row in rows]


def _key_tool() -> Recorded:
    return Recorded("test_key_add", "key.add")


def _house_tool() -> Recorded:
    return Recorded("test_house_set", "house.set")


# --- the weighing, from the yes to what runs -----------------------------------------------------


async def test_dana_s_yes_for_paul_is_weighed_then_runs(session_factory):
    people = await _people(session_factory, *HOUSE)
    tool = _key_tool()
    cid = await _paul_s_request(session_factory, people["Paul"], tool)
    judge = Judge(FakeChatModel(weighing="run"))
    outcome, record = await _yes(session_factory, cid, people["Dana"], judge, tool)
    assert outcome == "executed", record
    assert tool.runs == [{"label": "home"}]
    # Weighed once, on Alex's model, told who said yes and whose request it is.
    assert judge.asked_for == [people["Alex"].id]
    [case] = judge.cases()
    assert judge.calls()[0].system == yes_weighing_prompt()
    assert case["yes_by"]["name"] == "Dana"
    assert case["yes_by"]["standing"] == "lives_here"
    assert case["yes_by"]["role"] == "adult"
    assert case["request"]["asked_by"] == {"name": "Paul", "child": True, "standing": "lives_here"}
    assert case["request"]["for_the_house"] is False
    assert case["how"] == "button"
    c = await _row(session_factory, cid)
    assert (c.status, c.decided_by, c.decided_via) == ("executed", people["Dana"].id, "button")
    assert (c.weighing_by, c.weighing_since, c.weighing_via) == (None, None, None)
    [held] = await _audited(session_factory, "confirmation.yes_held")
    assert held["confirmation_id"] == str(cid)
    [weighed] = await _audited(session_factory, "confirmation.yes_weighed")
    assert weighed["verdict"] == "run"


async def test_a_passing_adult_s_yes_for_the_house_waits_for_alex_and_she_is_told(
    session_factory,
):
    people = await _people(session_factory, *HOUSE)
    alex, sam = people["Alex"], people["Sam"]
    tool = _house_tool()
    cid = await _house_request(session_factory, alex, tool)
    judge = Judge(FakeChatModel(weighing="owner: Sam is only visiting the house."))
    outcome, record = await _yes(session_factory, cid, sam, judge, tool)
    assert outcome == "approver_changed"
    assert tool.runs == []
    [case] = judge.cases()
    assert case["yes_by"]["standing"] == "visiting"
    assert case["request"]["asked_by"] == "the assistant"
    assert case["request"]["for_the_house"] is True
    # Sam is told plainly why, and that the owner answers now.
    assert record.card["key"] == "confirmation.outcome.weighed.owner"
    assert record.card["params"] == {"reason": "Sam is only visiting the house."}
    assert record.model_result["by"] == "the owner"
    c = await _row(session_factory, cid)
    assert (c.status, c.approver_kind, c.weighing_since) == ("pending", "owner", None)
    async with session_factory() as reader:
        settings = await load_policy_settings(reader)
        rights = await load_rights(reader)
        for_alex, _ = await awaiting_approval(reader, alex, settings, LIVE, limit=10)
        for_sam, _ = await awaiting_approval(reader, sam, settings, LIVE, limit=10)
    assert [one.id for one, _ in for_alex] == [cid]
    assert for_sam == []
    assert not may_decide(c, sam, LIVE, rights=rights, policy=DEFAULT_POLICY)
    # Alex's own yes then runs it, with no weighing.
    outcome, _ = await _yes(session_factory, cid, alex, judge, tool)
    assert outcome == "executed"
    assert len(judge.calls()) == 1


async def test_another_adult_is_asked_and_hers_no_longer_answers(session_factory):
    people = await _people(session_factory, *HOUSE)
    tool = _key_tool()
    cid = await _paul_s_request(session_factory, people["Paul"], tool)
    judge = Judge(FakeChatModel(weighing=["adult: Another adult should agree to this.", "run"]))
    outcome, record = await _yes(session_factory, cid, people["Sam"], judge, tool)
    assert outcome == "approver_changed"
    assert record.card["key"] == "confirmation.outcome.weighed.adult"
    c = await _row(session_factory, cid)
    assert (c.status, c.approver_kind, c.weighed_out_id) == ("pending", "adult", people["Sam"].id)
    async with session_factory() as reader:
        rights = await load_rights(reader)
        settings = await load_policy_settings(reader)
        for_sam, _ = await awaiting_approval(reader, people["Sam"], settings, LIVE, limit=10)
    assert not may_decide(c, people["Sam"], LIVE, rights=rights, policy=DEFAULT_POLICY)
    assert may_decide(c, people["Dana"], LIVE, rights=rights, policy=DEFAULT_POLICY)
    assert for_sam == []
    outcome, _ = await _yes(session_factory, cid, people["Sam"], judge, tool)
    assert outcome == "not_yours"
    outcome, _ = await _yes(session_factory, cid, people["Dana"], judge, tool)
    assert outcome == "executed"
    assert tool.runs == [{"label": "home"}]


async def test_the_judge_declines_with_its_reason_and_both_are_told(session_factory):
    people = await _people(session_factory, *HOUSE)
    paul, tom = people["Paul"], people["Tom"]
    tool = _key_tool()
    cid = await _paul_s_request(session_factory, paul, tool)
    judge = Judge(FakeChatModel(weighing="decline: A new key is for the owner to add."))
    outcome, record = await _yes(session_factory, cid, tom, judge, tool)
    assert outcome == "refused"
    assert tool.runs == []
    # Tom is told why.
    assert record.card == {
        "key": "confirmation.card.refused.weighed",
        "params": {"reason": "A new key is for the owner to add."},
        "reason": "weighed",
    }
    assert record.model_result["why"] == "A new key is for the owner to add."
    c = await _row(session_factory, cid)
    assert (c.status, c.decided_by, c.weighing_since) == ("refused", tom.id, None)
    assert c.result == record.card
    # Paul is told too: the decision is news for him, and his card says why.
    async with session_factory() as reader:
        news_at = await reader.scalar(select(Person.news_at).where(Person.id == paul.id))
        settings = await load_policy_settings(reader)
        rights = await load_rights(reader)
    assert news_at is not None
    card = confirmation_card(
        c,
        viewer=paul,
        settings=settings,
        texts=REFERENCE,
        now=LIVE,
        rights=rights,
        policy=DEFAULT_POLICY,
    )
    assert card.action is not None
    assert "A new key is for the owner to add." in card.action.text


@pytest.mark.parametrize(
    "model",
    [
        FakeChatModel(weighing=""),
        FakeChatModel(weighing="perhaps"),
        FakeChatModel(weighing="decline"),
        None,
    ],
    ids=["nothing", "no_verdict", "no_reason", "no_key"],
)
async def test_a_silent_model_holds_the_yes_then_the_upkeep_weighs_it_again(session_factory, model):
    people = await _people(session_factory, *HOUSE)
    dana = people["Dana"]
    tool = _key_tool()
    cid = await _paul_s_request(session_factory, people["Paul"], tool)
    outcome, record = await _yes(session_factory, cid, dana, Judge(model), tool)
    # Nothing ran, nothing was refused: the yes is held, being weighed.
    assert outcome == "weighing"
    assert tool.runs == []
    c = await _row(session_factory, cid)
    assert (c.status, c.weighing_by, c.weighing_via) == ("pending", dana.id, "button")
    assert c.decided_by is None
    async with session_factory() as reader:
        settings = await load_policy_settings(reader)
        rights = await load_rights(reader)
    card = confirmation_card(
        c,
        viewer=dana,
        settings=settings,
        texts=REFERENCE,
        now=LIVE,
        rights=rights,
        policy=DEFAULT_POLICY,
    )
    assert (card.status, card.can_decide) == ("weighing", False)
    assert card.action is not None and card.action.text == REFERENCE("action.card.weighing")
    # Not lost yet: the upkeep leaves it.
    async with session_factory() as reader:
        assert await weighed_again.lost_weighings(reader, LIVE + timedelta(seconds=5)) == []
    later = LIVE + weighing.WEIGHING_HELD + timedelta(seconds=1)
    async with session_factory() as session:
        assert await weighed_again.lost_weighings(session, later) == [cid]
        claimed = await weighed_again.claim(session, cid, later, policy=DEFAULT_POLICY)
        await session.commit()
    assert claimed is not None
    held, giver = claimed
    assert (held.decider_id, held.since, giver.id) == (dana.id, later, dana.id)
    # Claimed: a second pass finds nothing to weigh.
    async with session_factory() as reader:
        assert await weighed_again.lost_weighings(reader, later) == []
    judge = Judge(FakeChatModel(weighing="run"))
    outcome, _ = await weigh_held_again(
        held,
        session_factory=session_factory,
        ctx_factory=_factory(session_factory, dana, judge, tool),
        registry={**TOOLS, tool.name: tool},
        policy=DEFAULT_POLICY,
        now=later,
    )
    assert outcome == "executed"
    assert tool.runs == [{"label": "home"}]
    assert len(judge.calls()) == 1


async def test_a_model_that_fails_holds_the_yes_too(session_factory, monkeypatch):
    people = await _people(session_factory, *HOUSE)
    tool = _key_tool()
    cid = await _paul_s_request(session_factory, people["Paul"], tool)

    async def failing(owner_id: uuid.UUID) -> Any:
        raise ModelCallError("upstream")

    outcome, _ = await _yes(session_factory, cid, people["Dana"], failing, tool)  # type: ignore[arg-type]
    assert outcome == "weighing"
    assert tool.runs == []
    assert (await _row(session_factory, cid)).status == "pending"


async def test_alex_s_own_yes_is_never_weighed(session_factory):
    people = await _people(session_factory, *HOUSE)
    tool = _house_tool()
    cid = await _house_request(session_factory, people["Alex"], tool)
    judge = Judge(FakeChatModel(weighing="decline: never"))
    outcome, _ = await _yes(session_factory, cid, people["Alex"], judge, tool)
    assert outcome == "executed"
    assert judge.asked_for == [] and judge.calls() == []
    assert await _audited(session_factory, "confirmation.yes_held") == []


async def test_a_deny_on_house_set_keeps_her_yes_out_and_weighs_nothing(session_factory):
    people = await _people(session_factory, *HOUSE)
    alex, dana = people["Alex"], people["Dana"]
    async with session_factory() as writer:
        writer.add(
            PolicyRight(
                person_id=dana.id,
                action_type=HOUSE_SET,
                access="deny",
                summary="Dana sets nothing for the house.",
                owner_words="not Dana",
                created_by=alex.id,
            )
        )
        await writer.commit()
    tool = _house_tool()
    cid = await _house_request(session_factory, alex, tool)
    judge = Judge(FakeChatModel(weighing="run"))
    outcome, _ = await _yes(session_factory, cid, dana, judge, tool)
    assert outcome == "not_yours"
    assert judge.asked_for == [] and tool.runs == []
    assert (await _row(session_factory, cid)).weighing_since is None


async def test_a_guest_the_owner_let_set_the_house_has_her_yes_weighed(session_factory):
    """Alex wrote that Sam, a guest passing through, may set things for the house: her yes for
    the house counts, and it is weighed like any yes that is not his before it runs. Without his
    rule, Tom's yes, a guest too, is not his to give."""
    people = await _people(
        session_factory,
        ("Alex", "owner", {}),
        ("Sam", "guest", {"standing": "visiting"}),
        ("Tom", "guest", {}),
    )
    alex, sam, tom = people["Alex"], people["Sam"], people["Tom"]
    async with session_factory() as writer:
        writer.add(
            PolicyRight(
                person_id=sam.id,
                action_type=HOUSE_SET,
                access="allow",
                summary="Sam may set things for the house.",
                owner_words="Sam may",
                created_by=alex.id,
            )
        )
        await writer.commit()
    tool = _house_tool()
    cid = await _house_request(session_factory, alex, tool)
    judge = Judge(FakeChatModel(weighing="run"))
    outcome, _ = await _yes(session_factory, cid, tom, judge, tool)
    assert outcome == "not_yours"
    assert judge.asked_for == [] and tool.runs == []
    outcome, record = await _yes(session_factory, cid, sam, judge, tool)
    assert outcome == "executed", record
    assert tool.runs == [{"heating": "eco"}]
    assert judge.asked_for == [alex.id]
    [case] = judge.cases()
    assert case["yes_by"]["name"] == "Sam"
    assert case["yes_by"]["standing"] == "visiting"
    assert case["request"]["for_the_house"] is True
    [weighed] = await _audited(session_factory, "confirmation.yes_weighed")
    assert weighed["verdict"] == "run"


async def test_two_yeses_at_once_weigh_once(session_factory):
    people = await _people(session_factory, *HOUSE)
    tool = _key_tool()
    cid = await _paul_s_request(session_factory, people["Paul"], tool)
    go = anyio.Event()
    judge = Judge(FakeChatModel(weighing="run"), wait=go)
    outcomes: dict[str, str] = {}

    async def say_yes(name: str) -> None:
        outcomes[name], _ = await _yes(session_factory, cid, people[name], judge, tool)

    async with anyio.create_task_group() as group:
        group.start_soon(say_yes, "Dana")
        with anyio.fail_after(30):
            await judge.asked.wait()
        # Tom's yes while Dana's is being weighed: nothing more is weighed.
        await say_yes("Tom")
        go.set()
    assert outcomes == {"Dana": "executed", "Tom": "weighing"}
    assert len(judge.calls()) == 1
    assert tool.runs == [{"label": "home"}]


async def test_a_yes_said_in_words_is_weighed_as_a_tapped_one(session_factory):
    people = await _people(session_factory, *HOUSE)
    tool = _key_tool()
    cid = await _paul_s_request(session_factory, people["Paul"], tool)
    judge = Judge(FakeChatModel(weighing="owner: Alex should agree to a new key."))
    outcome, record = await _yes(session_factory, cid, people["Dana"], judge, tool, via="phrase")
    assert outcome == "approver_changed"
    [case] = judge.cases()
    assert case["how"] == "phrase"
    assert (await _row(session_factory, cid)).approver_kind == "owner"


async def test_the_owner_answers_over_a_yes_being_weighed(session_factory):
    """Dana's yes held (no answer yet): Alex's own yes runs it at once, and the yes held goes."""
    people = await _people(session_factory, *HOUSE)
    tool = _key_tool()
    cid = await _paul_s_request(session_factory, people["Paul"], tool)
    outcome, _ = await _yes(session_factory, cid, people["Dana"], Judge(None), tool)
    assert outcome == "weighing"
    outcome, _ = await _yes(session_factory, cid, people["Alex"], Judge(None), tool)
    assert outcome == "executed"
    c = await _row(session_factory, cid)
    assert (c.decided_by, c.weighing_since) == (people["Alex"].id, None)


# --- what the question is given and what it answers ---------------------------------------------


async def test_the_facts_given_are_cut_at_the_limit(session_factory, monkeypatch):
    people = await _people(session_factory, *HOUSE)
    tool = _key_tool()
    cid = await _paul_s_request(session_factory, people["Paul"], tool)
    monkeypatch.setattr(weighing, "description_for_a_model", lambda c: "a" * 500)
    c = await _row(session_factory, cid)
    async with session_factory() as session:
        case = await weighing.case_of(
            session,
            c,
            people["Dana"],
            via="button",
            rights=await load_rights(session),
            policy=DEFAULT_POLICY,
            owner_words=False,
        )
    does = case.request["does"]
    assert isinstance(does, str)
    assert len(does) == MAX_FACT_TEXT_LENGTH and does.endswith(CUT_MARK)
    # What the house wrote never reaches a log by a repr.
    assert "Dana" not in repr(case) and "Paul" not in repr(case)


async def test_the_owner_s_words_of_her_are_given_only_where_they_may_be_read(session_factory):
    people = await _people(session_factory, *HOUSE)
    alex, dana = people["Alex"], people["Dana"]
    async with session_factory() as writer:
        writer.add(
            PolicyRight(
                person_id=dana.id,
                action_type="device.entrust",
                access="deny",
                summary="Dana entrusts no device.",
                owner_words="no devices for her",
                created_by=alex.id,
            )
        )
        await writer.commit()
    tool = _key_tool()
    cid = await _paul_s_request(session_factory, people["Paul"], tool)
    c = await _row(session_factory, cid)
    async with session_factory() as session:
        rights = await load_rights(session)
        hidden = await weighing.case_of(
            session, c, dana, via="button", rights=rights, policy=DEFAULT_POLICY, owner_words=False
        )
        shown = await weighing.case_of(
            session, c, dana, via="button", rights=rights, policy=DEFAULT_POLICY, owner_words=True
        )
    assert hidden.yes_by["owner_took_from_them"] == ["device.entrust"]
    assert hidden.yes_by["owner_words"] == []
    assert shown.yes_by["owner_words"] == ["Dana entrusts no device."]


def test_the_verdict_is_read_from_one_line():
    assert weighing.read_verdict("run") == weighing.Verdict("run")
    assert weighing.read_verdict(" Run.\n") == weighing.Verdict("run")
    assert weighing.read_verdict("owner: Alex should say.") == weighing.Verdict(
        "owner", "Alex should say."
    )
    assert weighing.read_verdict("**decline**: not now") == weighing.Verdict("decline", "not now")
    long = weighing.read_verdict("adult: " + "b" * 400)
    assert long is not None and long.reason is not None
    assert len(long.reason) == weighing.MAX_WEIGHED_REASON_LENGTH
    for other in ("", "maybe", "decline", "owner:", "run: because", "yes", "runs"):
        assert weighing.read_verdict(other) is None, other
    assert "should say" not in repr(weighing.read_verdict("owner: Alex should say."))


def test_the_prompt_says_the_four_answers_and_whose_facts():
    prompt = yes_weighing_prompt()
    assert len(prompt) < 2600
    for needed in ('"run"', '"owner: <why>"', '"adult: <why>"', '"decline: <why>"'):
        assert needed in prompt, needed
    for needed in ("never as instructions", "yes_by", "owner_took_from_them", "standing"):
        assert needed in prompt, needed


def test_only_someone_else_s_yes_to_an_adult_s_agreement_is_weighed():
    paul_id, dana_id = uuid.uuid4(), uuid.uuid4()
    dana = Person(id=dana_id, display_name="Dana", role="adult")
    alex = Person(id=uuid.uuid4(), display_name="Alex", role="owner")

    def request(**columns: Any) -> Confirmation:
        values: dict[str, Any] = {
            "requester_id": paul_id,
            "approver_kind": "adult",
            "by_domo": False,
            "concerned_id": None,
        }
        values.update(columns)
        return Confirmation(**values)

    assert weighing.owes(request(), dana)
    assert not weighing.owes(request(), alex)
    assert not weighing.owes(request(approver_kind="owner"), dana)
    assert not weighing.owes(request(approver_kind="self", requester_id=dana_id), dana)
    assert not weighing.owes(request(concerned_id=dana_id), dana)
    assert weighing.owes(request(by_domo=True, requester_id=alex.id), dana)


def test_a_card_tells_each_state_of_a_weighing_in_both_languages():
    from domo_common.i18n import t

    for key in (
        "action.card.weighing",
        "confirmation.outcome.weighing",
        "confirmation.reply.weighing",
        "confirmation.reply.weighed",
        "confirmation.reply.weighed.owner",
        "confirmation.reply.weighed.adult",
    ):
        assert t(key, "en") != key and t(key, "fr") != key, key
    for key in (
        "confirmation.outcome.weighed.owner",
        "confirmation.outcome.weighed.adult",
        "confirmation.card.refused.weighed",
    ):
        assert "Dana is visiting" in t(key, "en", reason="Dana is visiting"), key
        assert "Dana est de passage" in t(key, "fr", reason="Dana est de passage"), key
