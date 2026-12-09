"""Someone else's yes is weighed before what it agrees to runs (decision 0017, « Domo pèse
avant »), restored against the one judge of access.

Paul, a child, asks for something that waits for an adult's yes. When Dana or Tom (not the owner)
says yes, the code checks first that they may (``store.approves``); then one call of the judge, in
its case ``weigh`` (``confirmations.service._weighed_now``), lets it run, sends it to the owner,
or declines it with its reason. The owner's own yes is never weighed, nor is the yes of the one
who asked.
"""

import json
import uuid
from collections.abc import AsyncGenerator
from typing import Any

import anyio
from access_support import LIVE
from domo_core.access.grants import Bounds
from domo_core.accounts.actors import actor_of
from domo_core.accounts.models import Account, Person
from domo_core.actions.catalog import DEFAULT_POLICY
from domo_core.actions.described import DescribedAction
from domo_core.audit.models import AuditEntry
from domo_core.chat.models import Conversation
from domo_core.confirmations.asks import Asked
from domo_core.confirmations.models import Confirmation
from domo_core.confirmations.service import decide_confirmation, may_decide, requester_context
from domo_core.confirmations.store import create_confirmation
from domo_core.llm.types import ChatMessage, JsonObject
from domo_core.tools.context import ToolContext, ToolOutcome
from domo_core.tools.registry import TOOLS
from fakes import FakeChatModel
from sqlalchemy import select

# A type of the catalog a child's request may wait on an adult's yes for.
TYPE = "note.leave"


# A type that opens the house: a silent judge never lets it go (``access.judge.fallback``).
OPENS = "household.invite"


class Recorded:
    """A test-only tool of type ``action_type`` that records each run."""

    name = "test_recorded"

    def __init__(self, action_type: str = TYPE) -> None:
        self.action_type = action_type
        self.runs: list[JsonObject] = []

    async def describe(self, arguments: JsonObject, actor: Any, ctx: Any) -> DescribedAction:
        return DescribedAction("core", self.action_type, None, "self_profile", "household")

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        self.runs.append(dict(arguments))
        return ToolOutcome("done", {}, {"key": "action.card.done", "params": {}})


class Picker:
    """The judge's models of whoever decides: always ``model`` (``None``: no model at all)."""

    def __init__(self, model: Any) -> None:
        self.model = model

    async def model_for(self, kind: str) -> Any:
        return self.model

    async def note_failure(self, kind: str, reason: str) -> None:
        return None


async def _house(session_factory: Any) -> dict[str, Person]:
    """Alex the owner, Dana and Tom (adults), Paul (a child): each with an account and a
    conversation."""
    people = (
        ("Alex", "owner", False),
        ("Dana", "adult", False),
        ("Tom", "adult", False),
        ("Paul", "child", True),
    )
    async with session_factory() as writer:
        made = {
            name: Person(display_name=name, role=role, is_child=child)
            for name, role, child in people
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


async def _paul_asks(
    session_factory: Any, paul: Person, tool: Recorded, *, approver: Any = "adult"
) -> uuid.UUID:
    """``paul``'s request, waiting for an adult's yes (or ``approver``'s)."""
    async with session_factory() as writer:
        conversation = await writer.scalar(
            select(Conversation.id).where(Conversation.person_id == paul.id)
        )
        assert conversation is not None
        c = await create_confirmation(
            writer,
            requester=actor_of(paul),
            tool_name=tool.name,
            arguments={"text": "hello"},
            action=await tool.describe({}, None, None),
            approver=approver,
            asked=Asked("yes", "approver"),
            conversation_id=conversation,
            message_id=None,
            now=LIVE,
        )
        await writer.commit()
        return c.id


def _ctx(session_factory: Any, decider: Person, tool: Recorded, model: Any) -> ToolContext:
    return ToolContext(
        session_factory=session_factory,
        actor=actor_of(decider),
        person=decider,
        conversation_id=uuid.uuid4(),
        origin="",
        gatekeeper=None,  # type: ignore[arg-type]
        clock=lambda: LIVE,
        registry={**TOOLS, tool.name: tool},  # pyright: ignore[reportArgumentType]
        policy=DEFAULT_POLICY,
        reply_message_id=None,
        judge_models=Picker(model),  # type: ignore[arg-type]
    )


async def _answer(
    session_factory: Any,
    cid: uuid.UUID,
    person: Person,
    tool: Recorded,
    model: Any,
    *,
    approve: bool = True,
    via: Any = "button",
) -> tuple[str, Any]:
    ctx = _ctx(session_factory, person, tool, model)
    return await decide_confirmation(
        session_factory=session_factory,
        confirmation_id=cid,
        decider=person,
        approve=approve,
        via=via,
        reply_message_id=None,
        ctx_factory=requester_context(ctx),
        registry=ctx.registry,
        policy=DEFAULT_POLICY,
        now=LIVE,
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


def _cases(model: FakeChatModel) -> list[dict[str, Any]]:
    """The dossier of each weighing the judge was asked, as JSON."""
    return [json.loads(_text(call)) for call in model.weighing_calls()]


def _text(call: Any) -> str:
    """The one message a call of the judge is given."""
    (message,) = call.messages
    assert isinstance(message, ChatMessage)
    return message.content


# --- the weighing, from the yes to what runs -----------------------------------------------------


async def test_dana_s_yes_for_paul_is_weighed_then_runs(session_factory):
    people = await _house(session_factory)
    tool = Recorded()
    cid = await _paul_asks(session_factory, people["Paul"], tool)
    model = FakeChatModel(weighing="run")
    outcome, record = await _answer(session_factory, cid, people["Dana"], tool, model)
    assert outcome == "executed", record
    assert tool.runs == [{"text": "hello"}]
    # Weighed once, told who said yes, how, and whose request it is.
    [case] = _cases(model)
    assert case["case"] == "weigh"
    assert case["yes_by"] == {"name": "Dana", "standing": "lives_here"}
    assert case["how"] == "button"
    assert case["person"]["kind"] == "child"
    [weighed] = await _audited(session_factory, "confirmation.yes_weighed")
    assert (weighed["verdict"], weighed["by"]) == ("run", f"person:{people['Dana'].id}")


async def test_the_judge_declines_with_its_reason_and_both_are_told(session_factory):
    people = await _house(session_factory)
    paul, tom = people["Paul"], people["Tom"]
    tool = Recorded()
    cid = await _paul_asks(session_factory, paul, tool)
    model = FakeChatModel(weighing="decline: Paul's notes wait for his mother.")
    outcome, record = await _answer(session_factory, cid, tom, tool, model)
    assert outcome == "refused"
    assert tool.runs == []
    # Tom is told why.
    assert record.card == {
        "key": "confirmation.card.refused.weighed",
        "params": {"reason": "Paul's notes wait for his mother."},
        "reason": "weighed",
    }
    assert record.model_result["why"] == "Paul's notes wait for his mother."
    # Paul is told too: the request keeps the same card, and the refusal is news for him.
    c = await _row(session_factory, cid)
    assert (c.status, c.decided_by) == ("refused", tom.id)
    assert c.result == record.card
    async with session_factory() as reader:
        news_at = await reader.scalar(select(Person.news_at).where(Person.id == paul.id))
    assert news_at is not None
    [weighed] = await _audited(session_factory, "confirmation.yes_weighed")
    assert weighed["verdict"] == "decline"
    # The reason is the judge's to tell, never written to the audit of the weighing.
    assert "mother" not in json.dumps(weighed)


async def test_another_adult_is_asked_and_hers_no_longer_answers(session_factory):
    """The judge asks someone else: the request goes to the owner, Dana's yes no longer answers
    it, and she still sees it."""
    people = await _house(session_factory)
    alex, dana = people["Alex"], people["Dana"]
    tool = Recorded()
    cid = await _paul_asks(session_factory, people["Paul"], tool)
    model = FakeChatModel(weighing="owner: Alex should see this one.")
    outcome, record = await _answer(session_factory, cid, dana, tool, model)
    assert outcome == "approver_changed"
    assert tool.runs == []
    assert record.card["key"] == "confirmation.outcome.weighed.owner"
    assert record.card["params"] == {"reason": "Alex should see this one."}
    c = await _row(session_factory, cid)
    assert (c.status, c.approver_kind, c.weighed_out_id) == ("pending", "owner", dana.id)
    assert c.decided_by is None
    assert not may_decide(c, dana, LIVE)
    assert not may_decide(c, people["Tom"], LIVE)
    assert may_decide(c, alex, LIVE)
    outcome, _ = await _answer(session_factory, cid, dana, tool, model)
    assert outcome == "not_yours"
    # Alex's own yes then runs it, with no weighing.
    outcome, _ = await _answer(session_factory, cid, alex, tool, model)
    assert outcome == "executed"
    assert tool.runs == [{"text": "hello"}]
    assert len(model.weighing_calls()) == 1


async def test_the_owner_s_own_yes_is_never_weighed(session_factory):
    people = await _house(session_factory)
    tool = Recorded()
    cid = await _paul_asks(session_factory, people["Paul"], tool)
    model = FakeChatModel(weighing="decline: never")
    outcome, _ = await _answer(session_factory, cid, people["Alex"], tool, model)
    assert outcome == "executed"
    assert model.weighing_calls() == []
    assert await _audited(session_factory, "confirmation.yes_weighed") == []


async def test_a_yes_said_in_words_is_weighed_as_a_tapped_one(session_factory):
    people = await _house(session_factory)
    tool = Recorded()
    cid = await _paul_asks(session_factory, people["Paul"], tool)
    model = FakeChatModel(weighing="owner: Alex should see this one.")
    outcome, _ = await _answer(session_factory, cid, people["Dana"], tool, model, via="phrase")
    assert outcome == "approver_changed"
    [case] = _cases(model)
    assert case["how"] == "phrase"
    assert (await _row(session_factory, cid)).approver_kind == "owner"


async def test_a_silent_judge_never_lets_a_yes_for_what_opens_the_house_run(session_factory):
    """No model, or one that fails: Dana's yes to Paul's invitation runs nothing, and the request
    waits for the owner."""
    people = await _house(session_factory)
    for model in (None, FakeChatModel([], weighing=None, fail_after=0)):
        tool = Recorded(OPENS)
        cid = await _paul_asks(session_factory, people["Paul"], tool)
        outcome, _ = await _answer(session_factory, cid, people["Dana"], tool, model)
        assert outcome == "approver_changed"
        assert tool.runs == []
        c = await _row(session_factory, cid)
        assert (c.status, c.approver_kind) == ("pending", "owner")


async def test_a_silent_judge_never_lets_someone_elses_yes_run_unweighed(session_factory):
    """No model, or one that fails: Dana's yes to Paul's own free note runs nothing either, and
    the request waits for the owner (someone else's yes is never run unweighed)."""
    people = await _house(session_factory)
    for model in (None, FakeChatModel([], weighing=None, fail_after=0)):
        tool = Recorded()
        cid = await _paul_asks(session_factory, people["Paul"], tool)
        outcome, _ = await _answer(session_factory, cid, people["Dana"], tool, model)
        assert outcome == "approver_changed"
        assert tool.runs == []
        c = await _row(session_factory, cid)
        assert (c.status, c.approver_kind) == ("pending", "owner")


async def test_two_yeses_at_once_weigh_once(session_factory):
    people = await _house(session_factory)
    tool = Recorded()
    cid = await _paul_asks(session_factory, people["Paul"], tool)
    model = FakeChatModel(weighing="run")
    outcomes: dict[str, str] = {}

    async def say_yes(name: str) -> None:
        outcomes[name], _ = await _answer(session_factory, cid, people[name], tool, model)

    async with anyio.create_task_group() as group:
        group.start_soon(say_yes, "Dana")
        group.start_soon(say_yes, "Tom")
    assert sorted(outcomes.values()) == ["already_decided", "executed"]
    assert len(model.weighing_calls()) == 1
    assert tool.runs == [{"text": "hello"}]


class _Slow(FakeChatModel):
    """A judge that thinks until ``go`` is set; ``thinking`` is set once he is asked."""

    def __init__(self) -> None:
        super().__init__(weighing="run")
        self.thinking = anyio.Event()
        self.go = anyio.Event()

    async def stream(self, **kwargs: Any) -> AsyncGenerator[Any]:  # type: ignore[override]
        self.thinking.set()
        await self.go.wait()
        async for item in super().stream(**kwargs):
            yield item


async def test_a_no_said_while_a_yes_is_weighed_wins(session_factory):
    # Review W8: the weighing holds no lock while the judge thinks; Alex's no then wins, and
    # Dana's yes, weighed "run", runs nothing.
    people = await _house(session_factory)
    tool = Recorded()
    cid = await _paul_asks(session_factory, people["Paul"], tool)
    model = _Slow()
    outcomes: dict[str, str] = {}

    async def dana_says_yes() -> None:
        outcomes["Dana"], _ = await _answer(session_factory, cid, people["Dana"], tool, model)

    async with anyio.create_task_group() as group:
        group.start_soon(dana_says_yes)
        with anyio.fail_after(10):
            await model.thinking.wait()
            outcomes["Alex"], _ = await _answer(
                session_factory, cid, people["Alex"], tool, model, approve=False
            )
        model.go.set()
    assert outcomes == {"Alex": "refused", "Dana": "already_decided"}
    assert tool.runs == []
    assert (await _row(session_factory, cid)).status == "refused"


async def test_one_s_own_yes_is_never_weighed(session_factory):
    """Dana's request that waits for her own yes runs on it: nobody else's yes is in it."""
    people = await _house(session_factory)
    tool = Recorded()
    cid = await _paul_asks(session_factory, people["Dana"], tool, approver="self")
    model = FakeChatModel(weighing="decline: never")
    outcome, _ = await _answer(session_factory, cid, people["Dana"], tool, model)
    assert outcome == "executed"
    assert model.weighing_calls() == []
    assert await _audited(session_factory, "confirmation.yes_weighed") == []


async def test_the_owner_s_words_of_the_one_who_said_yes_never_reach_her_judge(
    session_factory, lock_access
):
    """Alex's lock with words on Dana's notes is his about her: the weighing of her yes, asked on
    her own models, is told who she is and where she stands, never his words."""
    people = await _house(session_factory)
    words = "Dana leaves no note after nine in the evening"
    await lock_access(TYPE, person=people["Dana"], bounds=Bounds(words=words))
    tool = Recorded()
    cid = await _paul_asks(session_factory, people["Paul"], tool)
    model = FakeChatModel(weighing="run")
    outcome, _ = await _answer(session_factory, cid, people["Dana"], tool, model)
    assert outcome == "executed"
    [call] = model.weighing_calls()
    assert "nine in the evening" not in _text(call)
    [case] = _cases(model)
    assert case["yes_by"] == {"name": "Dana", "standing": "lives_here"}
    assert case["rule_words"] == []
