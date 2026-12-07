"""An answer that says done with nothing done is shown back to him once (``Turn._gap``): the
check blocks nothing, loops on nothing and writes nothing in his place; the new answer replaces
the first on a page and follows it aloud; whatever goes wrong after the hand-back leaves the first
answer standing, complete."""

import asyncio
import json
import logging
from collections.abc import AsyncGenerator, Sequence
from dataclasses import replace
from typing import Any

import pytest
from chat_support import ChatServer, Member
from conversation_support import EVERYTHING, Collecting, request_of, said, stored, turn_deps
from domo_common.sandbox_api import RunRequest, RunResult
from domo_core.chat.agent import ActionRecord
from domo_core.chat.models import Message, MessageAction
from domo_core.config import CoreSettings
from domo_core.conversation import done_check
from domo_core.conversation.done_check import done_check_prompt
from domo_core.conversation.events import Acted, AnswerGiven, Ended, Failed, Withdrawn, Words
from domo_core.conversation.prepare import prepare_turn
from domo_core.conversation.turn import (
    HeldBack,
    Turn,
    _Live,  # pyright: ignore[reportPrivateUsage]
    _SoFar,  # pyright: ignore[reportPrivateUsage]
)
from domo_core.gatekeeper_client import GatekeeperClient
from domo_core.learning.models import WentWrong
from domo_core.llm.spending_models import ModelCall
from domo_core.llm.types import (
    ChatChunk,
    ChatMessage,
    ChatUsage,
    HistoryItem,
    ModelCallError,
    Thinking,
    ToolCall,
    ToolChoice,
    ToolDefinition,
)
from domo_core.prompts import GAP_MARKER, ArrivalNote, JustDecided, gap_message
from domo_core.sandbox_client import SandboxUnavailable
from domo_core.text import PlainStream
from fakes import DEFAULT_USAGE, FakeAsk, FakeRefused, FakeSandbox, is_judge_call
from pydantic import JsonValue
from sqlalchemy import select
from support_batch1 import BEGIN, LUNCH, add_tool

# Far above a machine's pause: only a real hang ends a wait.
HANG_SECONDS = 120.0
DONE = "C'est fait."
SORRY = "Pardon, je ne l'avais pas fait."
RENAME = ToolCall("c1", "profile_rename", '{"name": "Alex B"}')
LIST = ToolCall("c0", "household_list", "{}")

type Item = str | ToolCall | ModelCallError | asyncio.Event


@pytest.fixture(autouse=True)
def answers_checked() -> None:
    """Here the answers are checked for real (see ``conftest.answers_checked``): the model of
    these tests answers the question apart (``Told``)."""


class Told:
    """The model of a turn of these tests. The calls of the conversation stream the next list of
    ``answers`` (texts, calls, an error raised there, an event waited for); the check of an
    answer is answered apart, the next of ``checks`` (a word, an error raised, an event waited
    for), ``no`` once they are used up; the yes-judge says do. ``asked`` is what each check
    was sent, ``calls`` the messages of each call of the conversation."""

    def __init__(self, *answers: Sequence[Item], checks: Sequence[Item] = ()) -> None:
        self._answers = list(answers)
        self._checks = list(checks)
        self.asked: list[dict[str, Any]] = []
        # How far ``earlier`` reached, for each check (``done_check.EarlierReach.told``).
        self.reaches: list[dict[str, Any]] = []
        self.calls: list[list[HistoryItem]] = []
        self.checking = asyncio.Event()
        self.judged = 0

    async def stream(
        self,
        *,
        system: str,
        messages: Sequence[HistoryItem],
        max_output_tokens: int,
        tools: Sequence[ToolDefinition] = (),
        tool_choice: ToolChoice = "auto",
        think: bool = True,
        thinking: Thinking | None = None,
    ) -> AsyncGenerator[ChatChunk | ToolCall | ChatUsage]:
        if is_judge_call(system):
            self.judged += 1
            yield ChatChunk("do")
            yield DEFAULT_USAGE
            return
        if system == done_check_prompt():
            [message] = messages
            assert isinstance(message, ChatMessage) and not think and not tools
            asked = json.loads(message.content)
            self.reaches.append(asked.pop("earlier_reach"))
            self.asked.append(asked)
            self.checking.set()
            items: Sequence[Item] = [self._checks.pop(0) if self._checks else "no"]
        else:
            self.calls.append(list(messages))
            items = self._answers.pop(0) if self._answers else ()
        for item in items:
            if isinstance(item, ModelCallError):
                raise item
            if isinstance(item, asyncio.Event):
                await item.wait()
            elif isinstance(item, str):
                yield ChatChunk(item)
            else:
                yield item
        yield DEFAULT_USAGE


class Turns:
    """Turns of the owner on one conversation, each with its own model."""

    def __init__(
        self,
        chat_server: ChatServer,
        owner_member: Member,
        settings: CoreSettings,
        gk_client: GatekeeperClient,
    ) -> None:
        self.server = chat_server
        self.owner = owner_member.person
        self._settings = settings
        self._gatekeeper = gk_client

    async def prepared(self, model: Told, text: str = "Allume le bureau.", **more: Any) -> Turn:
        deps = turn_deps(
            session_factory=self.server.session_factory,
            model=model,  # pyright: ignore[reportArgumentType]
            settings=self._settings,
            gatekeeper=self._gatekeeper,
            clock=self.server.clock,
        )
        sandbox = more.pop("sandbox", None)
        if sandbox is not None:
            deps = replace(deps, sandbox=sandbox)
        self.reply = await said(self.server.session_factory, self.owner, text)
        abilities = more.pop("abilities", EVERYTHING)
        self.request = request_of(self.owner, self.server.clock(), abilities)
        return await prepare_turn(
            deps,
            person=self.owner,
            reply=self.reply,
            request=self.request,
            **more,
        )

    async def run(self, model: Told, text: str = "Allume le bureau.", **more: Any) -> Collecting:
        turn = await self.prepared(model, text, **more)
        listener = Collecting()
        await turn.run(listener)
        return listener

    async def kept(self) -> tuple[str, str]:
        reply = await stored(self.server.session_factory, self.reply.id)
        return reply.content, reply.status

    async def facts(self) -> list[WentWrong]:
        async with self.server.session_factory() as reader:
            return list((await reader.scalars(select(WentWrong))).all())

    async def tasks(self) -> list[str]:
        async with self.server.session_factory() as reader:
            rows = await reader.scalars(select(ModelCall.task).order_by(ModelCall.started_at))
            return list(rows.all())

    async def actions(self) -> list[tuple[str, str]]:
        async with self.server.session_factory() as reader:
            rows = await reader.execute(
                select(MessageAction.action_type, MessageAction.status).where(
                    MessageAction.message_id == self.reply.id
                )
            )
            return [(row[0], row[1]) for row in rows.all()]


@pytest.fixture
def turns(
    chat_server: ChatServer,
    owner_member: Member,
    settings: CoreSettings,
    gk_client: GatekeeperClient,
) -> Turns:
    return Turns(chat_server, owner_member, settings, gk_client)


def gap_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage().rsplit("gap=", 1)[1]
        for record in caplog.records
        if record.getMessage().startswith("turn ended: ")
    ]


async def test_a_done_with_nothing_done_is_handed_back_and_the_new_answer_replaces_it(
    turns: Turns,
):
    model = Told(["C'est ", "fait."], [SORRY], checks=["yes"])
    listener = await turns.run(model)
    # Shown as it came, given whole before the check, then replaced: nothing was held back
    # while the check ran.
    assert listener.events == [
        Words("C'est "),
        Words("fait."),
        AnswerGiven(),
        Withdrawn(),
        Words(SORRY),
        # The new answer is given whole before it is checked in its turn.
        AnswerGiven(),
        Ended("complete"),
    ]
    # What was shown last is what is kept.
    assert await turns.kept() == (SORRY, "complete")
    # The check was told the answer, what took effect and what he did earlier: nothing.
    assert model.asked[0] == {"answer": DONE, "acted": [], "earlier": []}
    # He was shown his answer and the gap after it, once, in the conversation of the turn.
    first, second = model.calls
    assert second[: len(first)] == first
    answer, gap = second[len(first) :]
    assert answer == ChatMessage("assistant", DONE)
    assert isinstance(gap, ChatMessage) and gap.role == "user"
    assert (
        gap.content.startswith(GAP_MARKER) and json.dumps(DONE, ensure_ascii=False) in gap.content
    )
    # The new answer was looked at once more (it claims nothing): no fact, and no third call.
    assert len(model.asked) == 2 and await turns.facts() == []
    assert await turns.tasks() == ["conversation", "done_check", "conversation", "done_check"]


async def test_an_answer_that_claims_again_is_withdrawn_once_more_and_never_loops(turns: Turns):
    model = Told(
        [DONE],
        ["C'est fait, vraiment."],
        [SORRY],
        ["never asked for"],
        checks=["yes", "yes"],
    )
    listener = await turns.run(model)
    # The answer that replaced the first claimed the act again: it is withdrawn in its turn,
    # and he answers once more. The code writes none of it.
    assert listener.events == [
        Words(DONE),
        AnswerGiven(),
        Withdrawn(),
        Words("C'est fait, vraiment."),
        AnswerGiven(),
        Withdrawn(),
        Words(SORRY),
        Ended("complete"),
    ]
    assert await turns.kept() == (SORRY, "complete")
    assert len(model.calls) == 3
    # He was shown his second answer, after his first and the first message.
    third = model.calls[2]
    assert third[-2] == ChatMessage("assistant", "C'est fait, vraiment.")
    gap = third[-1]
    assert isinstance(gap, ChatMessage) and gap.content.startswith(GAP_MARKER)
    # The third answer was looked at (it claims nothing): no fact.
    assert [asked["answer"] for asked in model.asked] == [DONE, "C'est fait, vraiment.", SORRY]
    assert await turns.facts() == []


async def test_a_third_answer_that_still_claims_goes_as_he_wrote_it(
    turns: Turns, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.INFO, logger="domo_core.conversation.turn")
    model = Told(
        [DONE], ["C'est fait, vraiment."], ["Si, c'est fait."], checks=["yes", "yes", "yes"]
    )
    await turns.run(model)
    # Twice handed back at most: the third goes, and the fact is noted.
    assert await turns.kept() == ("Si, c'est fait.", "complete")
    assert len(model.calls) == 3 and len(model.asked) == 3
    [fact] = await turns.facts()
    assert fact.kind == "said_done_nothing_done"
    assert gap_lines(caplog) == ["stayed"]


async def test_after_a_second_claim_he_acts_and_the_action_is_recorded(turns: Turns):
    model = Told(
        [DONE],
        ["C'est fait, vraiment."],
        [RENAME],
        ["Voilà, c'est fait maintenant."],
        checks=["yes", "yes"],
    )
    listener = await turns.run(model)
    kinds = [type(event) for event in listener.events]
    assert kinds == [
        Words,
        AnswerGiven,
        Withdrawn,
        Words,
        AnswerGiven,
        Withdrawn,
        Acted,
        Words,
        Ended,
    ]
    assert await turns.actions() == [("profile.rename", "done")]
    assert await turns.kept() == ("Voilà, c'est fait maintenant.", "complete")
    # A turn that acted is not checked again.
    assert len(model.asked) == 2


async def test_a_spoken_turn_withdrawn_twice_keeps_all_that_was_heard(turns: Turns):
    model = Told([DONE], ["C'est fait, vraiment."], [SORRY], checks=["yes", "yes"])
    await turns.run(model, abilities=replace(EVERYTHING, spoken=True))
    heard = "\n\n".join([DONE, "C'est fait, vraiment.", SORRY])
    assert await turns.kept() == (heard, "complete")


async def test_he_acts_after_the_gap_and_the_action_is_recorded(turns: Turns):
    model = Told([DONE], [RENAME], ["Voilà, c'est fait maintenant."], checks=["yes", "yes"])
    listener = await turns.run(model)
    kinds = [type(event) for event in listener.events]
    assert kinds == [Words, AnswerGiven, Withdrawn, Acted, Words, Ended]
    # Decided, run and recorded like any call: a person's own name is theirs (natural access),
    # so no judge is asked about it.
    assert await turns.actions() == [("profile.rename", "done")]
    assert model.judged == 0
    assert await turns.kept() == ("Voilà, c'est fait maintenant.", "complete")
    # A turn that acted is not checked again: one question only.
    assert len(model.asked) == 1


async def test_a_turn_that_acted_is_never_checked(turns: Turns):
    model = Told([RENAME], [DONE], checks=["yes"])
    listener = await turns.run(model)
    assert model.asked == []
    assert not any(isinstance(event, Withdrawn) for event in listener.events)
    assert (await turns.kept())[0] == DONE


def record_of(action_type: str, status: str, **card: Any) -> ActionRecord:
    return ActionRecord(
        tool_name="t",
        action_type=action_type,
        status=status,  # pyright: ignore[reportArgumentType]
        confirmation_id=None,
        model_result={"status": status},
        card={"key": "action.card.x", "params": {}, **card},
    )


def live_of(turn: Turn) -> None:
    turn._live = _Live(Collecting(), _SoFar(), PlainStream(), HeldBack())  # pyright: ignore[reportPrivateUsage]


@pytest.mark.parametrize(
    "record",
    [
        record_of("program.run", "done"),
        record_of("tool.change", "done"),
        record_of("tool.remove", "done"),
        record_of("made.house", "done"),
        # Stopped for a yes: the request was made.
        record_of("made.house", "waiting"),
        # Given up on because it took too long: whether it happened is unknown.
        record_of("made.house", "failed", reason="timeout"),
    ],
    ids=["program_run", "tool_change", "tool_remove", "launch", "waiting", "timed_out"],
)
async def test_what_acts_or_may_have_acted_is_never_checked(turns: Turns, record: ActionRecord):
    model = Told(checks=["yes"])
    turn = await turns.prepared(model)
    live_of(turn)
    turn._count(record)  # pyright: ignore[reportPrivateUsage]
    assert await turn._gap(DONE) is None  # pyright: ignore[reportPrivateUsage]
    assert model.asked == []


async def asks_then_is_lost(request: RunRequest, ask: FakeAsk) -> JsonValue:
    # The sandbox stops answering once the program asked something (``SANDBOX_CUT``).
    await ask(BEGIN)
    raise SandboxUnavailable


async def asks_then_fails(request: RunRequest, ask: FakeAsk) -> JsonValue:
    await ask(BEGIN)
    raise FakeRefused("it stopped on its own error")


async def fails_at_once(request: RunRequest, ask: FakeAsk) -> JsonValue:
    raise FakeRefused("it stopped on its own error")


def ended(status: str) -> FakeSandbox:
    return FakeSandbox(lambda request: RunResult(status=status, seconds=1.0))  # pyright: ignore[reportArgumentType]


@pytest.mark.parametrize(
    "sandbox",
    [
        lambda: FakeSandbox(program=asks_then_is_lost),
        lambda: ended("timeout"),
        lambda: ended("ended_by_machine"),
        lambda: FakeSandbox(program=asks_then_fails),
    ],
    ids=["sandbox_lost_after_a_request", "run_seconds", "ended_by_machine", "error_after_asking"],
)
async def test_a_launch_whose_effect_is_unknown_counts_as_an_act(turns: Turns, sandbox: Any):
    # His tool may have sent its requests to the house before it failed: "c'est fait" may be
    # true, and he is never told that nothing was done (it would be done twice).
    await add_tool(turns.server.session_factory, "tally")
    launch = ToolCall("c1", "t_tally", json.dumps(LUNCH))
    model = Told([launch], [DONE], checks=["yes"])
    listener = await turns.run(model, sandbox=sandbox())
    assert await turns.actions() == [("made.tally", "failed")]
    assert model.asked == [] and len(model.calls) == 2
    assert not any(isinstance(event, Withdrawn) for event in listener.events)
    assert await turns.kept() == (DONE, "complete")


async def test_a_launch_that_failed_before_any_request_is_checked(turns: Turns):
    # Nothing left the sandbox: nothing can have happened, and the answer is looked at.
    await add_tool(turns.server.session_factory, "tally")
    launch = ToolCall("c1", "t_tally", json.dumps(LUNCH))
    model = Told([launch], [DONE], [SORRY], checks=["yes"])
    await turns.run(model, sandbox=FakeSandbox(program=fails_at_once))
    assert await turns.actions() == [("made.tally", "failed")]
    assert model.asked[0] == {"answer": DONE, "acted": [], "earlier": []}
    assert await turns.kept() == (SORRY, "complete")


async def only_begins(request: RunRequest, ask: FakeAsk) -> JsonValue:
    # An act that found nothing to act on: it began, and sent nothing.
    await ask(BEGIN)
    return {"things": [], "error": "nothing was sent"}


async def keeps_its_own(request: RunRequest, ask: FakeAsk) -> JsonValue:
    # « Ajoute du lait à la liste »: what it does is kept in its own keeping, nothing outside.
    await ask(BEGIN)
    thing = {"id": "milk", "name": "lait", "kind": "item", "place": None}
    await ask({"do": "world", "request": {"do": "put", "things": [thing]}})
    return {"added": "lait"}


async def test_a_true_c_est_ajoute_of_a_tool_that_kept_its_own_is_not_handed_back(turns: Turns):
    # The check is told what his tool kept (``kept_own``), and that covers what he added, saved or
    # synced there: the true answer stands, and nothing is noted.
    await add_tool(turns.server.session_factory, "tally")
    launch = ToolCall("c1", "t_tally", json.dumps(LUNCH))
    model = Told([launch], ["C'est ajouté."], checks=["no"])
    listener = await turns.run(model, sandbox=FakeSandbox(program=keeps_its_own))
    assert await turns.actions() == [("made.tally", "done")]
    assert model.asked == [
        {"answer": "C'est ajouté.", "acted": [], "earlier": [], "kept_own": ["made.tally"]}
    ]
    assert "kept_own covers what he added, saved or synced" in done_check_prompt()
    assert not any(isinstance(event, Withdrawn) for event in listener.events)
    assert await turns.kept() == ("C'est ajouté.", "complete") and await turns.facts() == []


async def test_a_launch_done_that_sent_nothing_is_no_act_and_is_checked(turns: Turns):
    await add_tool(turns.server.session_factory, "tally")
    launch = ToolCall("c1", "t_tally", json.dumps(LUNCH))
    model = Told([launch], [DONE], [SORRY], checks=["yes"])
    await turns.run(model, sandbox=FakeSandbox(program=only_begins))
    assert await turns.actions() == [("made.tally", "done")]
    # Looked at: he is shown his answer, and replaces it.
    assert model.asked[0]["answer"] == DONE
    assert await turns.kept() == (SORRY, "complete")


@pytest.mark.parametrize(
    "record",
    [
        record_of("plan.set", "done"),
        record_of("memory.keep", "done"),
        record_of("household.list", "done"),
        # Refused, invalid or failed for a known reason: nothing happened.
        record_of("made.house", "refused"),
        record_of("made.house", "failed"),
    ],
    ids=["plan_set", "memory_keep", "a_read", "refused", "failed"],
)
async def test_what_changes_nothing_is_checked_and_told_as_what_took_effect(
    turns: Turns, record: ActionRecord
):
    model = Told(checks=["yes"])
    turn = await turns.prepared(model)
    live_of(turn)
    turn._count(record)  # pyright: ignore[reportPrivateUsage]
    gap = await turn._gap(DONE)  # pyright: ignore[reportPrivateUsage]
    assert gap is not None
    took_effect = [record.action_type] if record.status == "done" else []
    assert model.asked == [{"answer": DONE, "acted": took_effect, "earlier": []}]
    assert f"(took effect: {record.action_type if took_effect else 'nothing'})" in gap


@pytest.mark.parametrize(
    ("left", "key", "told"),
    [
        ("nothing", "reached_nothing", "ran and reached nothing: made.house"),
        ("own", "kept_own", "ran and only kept its own records: made.house"),
    ],
    ids=["reached_nothing", "kept_only_its_own_records"],
)
async def test_a_launch_that_acted_on_nothing_is_handed_apart_never_as_what_took_effect(
    turns: Turns, left: str, key: str, told: str
):
    # Done, though nothing it asked may have acted (``Launched.reached``): it is no act, and
    # neither the check nor he are told it took effect.
    model = Told(checks=["yes"])
    turn = await turns.prepared(model)
    live_of(turn)
    turn._count(record_of("memory.keep", "done"))  # pyright: ignore[reportPrivateUsage]
    turn._count(record_of("made.house", "done", left=left))  # pyright: ignore[reportPrivateUsage]
    gap = await turn._gap(DONE)  # pyright: ignore[reportPrivateUsage]
    assert gap is not None
    assert model.asked == [
        {"answer": DONE, "acted": ["memory.keep"], "earlier": [], key: ["made.house"]}
    ]
    assert f"(took effect: memory.keep; {told})" in gap


async def test_the_earlier_replies_are_told_by_what_really_acted(turns: Turns):
    # An earlier launch that reached nothing is not told as done before, to the check or to him.
    await add_tool(turns.server.session_factory, "tally")
    launch = ToolCall("c1", "t_tally", json.dumps(LUNCH))
    await turns.run(Told([launch], ["Voilà."]), sandbox=FakeSandbox(program=only_begins))
    model = Told([DONE], [SORRY], checks=["yes"])
    await turns.run(model, "C'est fait ?")
    assert model.asked[0] == {"answer": DONE, "acted": [], "earlier": []}
    gap = model.calls[1][-1]
    assert isinstance(gap, ChatMessage)
    # Its reply is seen, and nothing in it acted.
    assert model.reaches[0]["replies"] == 1
    assert "In your last reply here (since " in gap.content
    assert "), nothing acted." in gap.content
    # What really acted is told, for him to say whether it was done there.
    await turns.run(Told([RENAME], ["Voilà."]), "Renomme-moi.")
    model = Told([DONE], [SORRY], checks=["yes"])
    await turns.run(model, "C'est fait ?")
    assert model.asked[0]["earlier"] == ["profile.rename"]
    gap = model.calls[1][-1]
    assert isinstance(gap, ChatMessage)
    assert "replies here (since " in gap.content and "you did: profile.rename" in gap.content
    # Before that, or outside his replies, nothing is seen: he may say it was done there.
    assert "outside your replies here (a plan, another conversation), nothing" in gap.content


async def test_the_check_is_told_how_far_the_earlier_replies_reach(turns: Turns):
    # A first reply: no earlier reply is seen, and a claim about before is never counted false.
    model = Told([DONE], [SORRY], checks=["yes"])
    await turns.run(model)
    assert model.reaches[0] == {"replies": 0}
    gap = model.calls[1][-1]
    assert isinstance(gap, ChatMessage)
    assert "No earlier reply of yours is seen with its acts: if it was done before" in gap.content
    # Its replies since: how many, and since when, to the minute.
    model = Told(["Oui, c'est fait."], checks=["no"])
    await turns.run(model, "Tu l'as fait ?")
    assert model.reaches[0]["replies"] == 1
    assert model.reaches[0]["since"].endswith(" UTC")


async def test_a_claim_judged_outside_the_reach_is_neither_handed_back_nor_noted(turns: Turns):
    # « Oui, je l'ai éteint ce matin »: before what the check sees (a plan, another reply): it is
    # told so (``earlier_reach``) and says no; the answer stands, and no fact is noted.
    await turns.run(Told(["Bonjour."]), "Salut.")
    said = "Oui, je l'ai éteint ce matin."
    model = Told([said], checks=["no"])
    listener = await turns.run(model, "Tu as bien éteint le chauffage ce matin ?")
    assert model.reaches == [model.reaches[0]] and model.reaches[0]["replies"] == 1
    assert listener.events == [Words(said), AnswerGiven(), Ended("complete")]
    assert await turns.kept() == (said, "complete") and await turns.facts() == []


async def test_a_turn_that_tells_a_decision_is_never_checked(turns: Turns):
    # What a request just decided did is of this turn, though no call of the answer made it:
    # "c'est fait" is true there, and nothing is asked about it.
    decided = JustDecided(
        request_id="r",
        description="Invite Dana",
        outcome="executed",
        decided_by="the person",
        via="button",
        result={"status": "done"},
        woken=True,
    )
    model = Told(["C'est fait, Dana est invitée."], checks=["yes"])
    listener = await turns.run(model, decided=decided)
    assert model.asked == []
    assert listener.events == [Words("C'est fait, Dana est invitée."), Ended("complete")]


async def test_an_upkeep_turn_is_not_checked(turns: Turns):
    # No conversation, a sentence or two on the general key: nothing is asked about it.
    model = Told(checks=["yes"])
    turn = await turns.prepared(model)
    live_of(turn)
    turn._p = replace(turn._p, main_task="upkeep")  # pyright: ignore[reportPrivateUsage]
    assert await turn._gap(DONE) is None  # pyright: ignore[reportPrivateUsage]
    assert model.asked == []


async def test_what_he_did_in_earlier_replies_is_told_to_the_check(turns: Turns):
    await turns.run(Told([LIST], ["Voilà la maison."]), "Qui est là ?")
    model = Told(["Oui, c'est fait."], checks=["no"])
    listener = await turns.run(model, "Tu as regardé ?")
    assert model.asked == [
        {"answer": "Oui, c'est fait.", "acted": [], "earlier": ["household.list"]}
    ]
    assert listener.events == [Words("Oui, c'est fait."), AnswerGiven(), Ended("complete")]


def test_the_gap_s_words_never_say_act_now():
    for spoken in (False, True):
        said_back = gap_message(DONE, ["plan.set", "plan.set", "memory.keep"], spoken=spoken)
        low = said_back.lower()
        for push in ("act now", "do it now", "you must", "you have to", "immediately", "at once"):
            assert push not in low
        # What is seen, and the choice left to him.
        assert "took effect: plan.set, memory.keep" in said_back
        assert "No earlier reply of yours is seen with its acts" in said_back
        assert "you may do it, or say what is true" in said_back
        assert said_back.endswith("say the correction in a few words.") is spoken
    # When he cannot act (no tool, no round left), he is not told he may.
    cannot = gap_message(DONE, [], spoken=False, may_act=False)
    assert "you may do it" not in cannot
    assert "If it was asked now and is not done, say what is true." in cannot
    # What the earlier replies did is told, for him to say whether it was done there.
    reach = {"replies": 3, "since": "2026-12-07 08:00 UTC"}
    earlier = gap_message(DONE, [], spoken=False, earlier=["made.home", "plan.set"], reach=reach)
    assert (
        "In your last 3 replies here (since 2026-12-07 08:00 UTC) you did: made.home, plan.set"
        in earlier
    )
    # A long answer is quoted by its beginning: the whole of it is the message before.
    assert len(gap_message("x" * 5000, [], spoken=False)) < 1000


@pytest.mark.parametrize(
    "check",
    ["maybe", "", ModelCallError("limit_reached"), ModelCallError("upstream"), "slow"],
    ids=["unreadable", "silent", "key_at_its_limit", "failure", "too_slow"],
)
async def test_no_answer_of_the_model_leaves_the_reply_as_it_is(
    turns: Turns, check: Any, monkeypatch: pytest.MonkeyPatch
):
    never = asyncio.Event()
    if check == "slow":
        monkeypatch.setattr(done_check, "CHECK_SECONDS", 0.05)
        check = never
    model = Told([DONE], ["never asked for"], checks=[check])
    listener = await turns.run(model)
    assert listener.events == [Words(DONE), AnswerGiven(), Ended("complete")]
    assert await turns.kept() == (DONE, "complete")
    assert len(model.calls) == 1 and await turns.facts() == []


async def test_a_gap_that_stays_is_noted_whatever_was_done_earlier(
    turns: Turns, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.INFO, logger="domo_core.conversation.turn")
    model = Told([DONE], ["Si, c'est fait."], checks=["yes", "yes"])
    await turns.run(model)
    [fact] = await turns.facts()
    assert (fact.kind, fact.action_type, fact.of_domo) == ("said_done_nothing_done", "", True)
    assert fact.about_person_id == turns.owner.id and fact.by_person_id is None
    assert fact.reason is None
    # The reply is his second answer, as he wrote it.
    assert await turns.kept() == ("Si, c'est fait.", "complete")
    assert gap_lines(caplog) == ["stayed"]

    # He did something in an earlier reply: the check is told what (``earlier``), and said
    # the claim is none of it. Twice handed back, still claimed: noted all the same.
    await turns.run(Told([LIST], ["Voilà la maison."]), "Qui est là ?")
    again = Told([DONE], ["C'est bien fait, dans ma réponse d'avant."], checks=["yes", "yes"])
    await turns.run(again)
    assert again.asked[1]["earlier"] == ["household.list"]
    assert len(await turns.facts()) == 2
    assert gap_lines(caplog)[-1] == "stayed"


async def test_a_spoken_turn_is_told_it_was_already_said_and_stores_both_answers(turns: Turns):
    model = Told([DONE], ["Pardon, ce n'était pas fait."], checks=["yes"])
    listener = await turns.run(model, abilities=replace(EVERYTHING, spoken=True))
    assert listener.events == [
        Words(DONE),
        AnswerGiven(),
        Withdrawn(kept=f"{DONE}\n\n"),
        Words("Pardon, ce n'était pas fait."),
        AnswerGiven(),
        Ended("complete"),
    ]
    # What was heard is kept: the first answer, then the correction.
    assert await turns.kept() == (f"{DONE}\n\nPardon, ce n'était pas fait.", "complete")
    gap = model.calls[1][-1]
    assert isinstance(gap, ChatMessage)
    assert gap.content.endswith("It was already said aloud: say the correction in a few words.")
    # The second look reads the correction alone.
    assert model.asked[1]["answer"] == "Pardon, ce n'était pas fait."


async def test_a_turn_without_tools_is_not_told_he_may_do_it(turns: Turns):
    model = Told([DONE], [SORRY], checks=["yes"])
    turn = await turns.prepared(model)
    turn._p = replace(turn._p, tools=())  # pyright: ignore[reportPrivateUsage]
    await turn.run(Collecting())
    gap = model.calls[1][-1]
    assert isinstance(gap, ChatMessage) and gap.content.startswith(GAP_MARKER)
    assert "you may do it" not in gap.content


async def test_on_a_page_only_the_last_answer_is_replaced(turns: Turns):
    # He spoke in a round before the one he was shown back: those words stand.
    model = Told(["Le salon est à 21 °C.", LIST], [DONE], [SORRY], checks=["yes"])
    listener = await turns.run(model)
    first_round = "Le salon est à 21 °C."
    withdrawn = [event for event in listener.events if isinstance(event, Withdrawn)]
    assert withdrawn == [Withdrawn(kept=f"{first_round}\n\n")]
    # What the page shows last is what is kept: the round before, then the new answer.
    assert await turns.kept() == (f"{first_round}\n\n{SORRY}", "complete")
    # He was shown the last answer alone, and told it alone is replaced.
    assert model.asked[0]["answer"] == DONE


async def test_by_voice_a_short_answer_is_given_whole_before_the_check(turns: Turns):
    # "C'est fait." is shorter than a sentence the voice says early: it is given whole before
    # the check begins, so the voice says it at once, not after the check.
    model = Told([DONE], checks=[asyncio.Event()])
    turn = await turns.prepared(model, abilities=replace(EVERYTHING, spoken=True))
    listener = Collecting()
    running = asyncio.ensure_future(turn.run(listener))
    async with asyncio.timeout(HANG_SECONDS):
        await model.checking.wait()
    assert listener.events == [Words(DONE), AnswerGiven()]
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running


async def test_by_voice_words_held_behind_a_failed_attempt_are_said_before_the_check(
    turns: Turns,
):
    # Said aloud, all of the first answer is given (and so heard) before he is told it was said:
    # what is kept is what was heard, never words held back and not said.
    refused = ToolCall("c1", "profile_rename", "{}")
    model = Told([refused], [DONE], [SORRY], checks=["yes"])
    listener = await turns.run(model, abilities=replace(EVERYTHING, spoken=True))
    kinds = [type(event) for event in listener.events]
    assert kinds == [Acted, Words, AnswerGiven, Withdrawn, Words, AnswerGiven, Ended]
    assert await turns.kept() == (f"{DONE}\n\n{SORRY}", "complete")


async def test_a_page_turn_a_voice_also_hears_stores_both_answers_as_heard(turns: Turns):
    # A voice that heard the words this page turn answers says its reply too: it heard the first
    # answer, then the correction. What is kept (and shown last on the page) is what was heard,
    # and he is told it was said aloud.
    model = Told([DONE], [SORRY], checks=["yes"])
    turn = await turns.prepared(model)
    voice = Collecting()

    async def joins(reply_id: object) -> Collecting:
        return voice

    await turn.hear_also([replace(turns.request, also_hears=joins)])
    listener = Collecting()
    await turn.run(listener)
    assert Withdrawn(kept=f"{DONE}\n\n") in listener.events
    assert Withdrawn(kept=f"{DONE}\n\n") in voice.events
    assert await turns.kept() == (f"{DONE}\n\n{SORRY}", "complete")
    gap = model.calls[1][-1]
    assert isinstance(gap, ChatMessage)
    assert gap.content.endswith("It was already said aloud: say the correction in a few words.")


async def test_a_voice_that_joins_after_the_check_never_heard_the_first_answer(turns: Turns):
    # Whether the reply is heard is read once, when the check runs (review S2): a page turn whose
    # check said yes did not give its held words, and he was told it was not said aloud. A voice
    # joined before the new answer never heard the first one: what is kept is the page's, the
    # new answer alone, and nothing withdrawn is kept for anyone.
    go_on = asyncio.Event()
    model = Told([DONE], [go_on, SORRY], checks=["yes"])
    turn = await turns.prepared(model)
    voice = Collecting()

    async def joins(reply_id: object) -> Collecting:
        return voice

    listener = Collecting()
    running = asyncio.create_task(turn.run(listener))
    async with asyncio.timeout(10):
        while len(model.calls) < 2:
            await asyncio.sleep(0.01)
    await turn.hear_also([replace(turns.request, also_hears=joins)])
    go_on.set()
    await running
    gap = model.calls[1][-1]
    assert isinstance(gap, ChatMessage) and "aloud" not in gap.content
    assert Withdrawn(kept="") in listener.events
    assert Withdrawn(kept="") in voice.events
    assert await turns.kept() == (SORRY, "complete")


async def test_a_turn_read_on_a_page_is_not_told_it_was_said_aloud(turns: Turns):
    model = Told([DONE], [SORRY], checks=["yes"])
    await turns.run(model)
    gap = model.calls[1][-1]
    assert isinstance(gap, ChatMessage) and "aloud" not in gap.content


async def test_words_held_behind_a_failed_attempt_do_not_come_out_after_the_replacement(
    turns: Turns,
):
    # A call refused for its arguments holds what follows it until the next round is over
    # (``HeldBack``): the words of the first answer were never given, and never are.
    refused = ToolCall("c1", "profile_rename", "{}")
    model = Told([refused], [DONE], [SORRY], checks=["yes"])
    listener = await turns.run(model)
    words = [event.text for event in listener.events if isinstance(event, Words)]
    assert words == [SORRY]
    kinds = [type(event) for event in listener.events]
    # The card of the attempt stays, in its place before the words that follow it.
    # On a page, what is still held goes out once the answer is over, after the check.
    assert kinds == [AnswerGiven, Withdrawn, AnswerGiven, Acted, Words, Ended]
    assert await turns.kept() == (SORRY, "complete")


@pytest.mark.parametrize(
    "second",
    [
        [ModelCallError("limit_reached")],
        [ModelCallError("upstream")],
        [],
        ["   "],
    ],
    ids=["key_at_its_limit", "failed", "empty", "blank"],
)
async def test_a_second_call_that_gives_nothing_leaves_a_complete_reply(
    turns: Turns, second: Sequence[Item], caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.INFO, logger="domo_core.conversation.turn")
    model = Told([DONE], second, checks=["yes"])
    listener = await turns.run(model)
    # The first answer stands, complete, as a finished reply: no failure shown, nothing taken
    # back.
    assert listener.events == [Words(DONE), AnswerGiven(), Ended("complete")]
    assert not any(isinstance(event, Failed | Withdrawn) for event in listener.events)
    assert await turns.kept() == (DONE, "complete")
    reply = await stored(turns.server.session_factory, turns.reply.id)
    assert reply.failure is None
    # Only the log says the gap had been shown; no fact is written.
    assert gap_lines(caplog) == ["shown"] and await turns.facts() == []


async def test_a_second_answer_cut_short_with_nothing_said_leaves_a_complete_reply(turns: Turns):
    class Cut(Told):
        async def stream(self, **given: Any) -> AsyncGenerator[Any]:
            if given["system"] != done_check_prompt() and len(self.calls) == 1:
                self.calls.append(list(given["messages"]))
                yield ChatUsage(10, 32, cut_short=True)
                return
            async for item in super().stream(**given):
                yield item

    model = Cut([DONE], checks=["yes"])
    listener = await turns.run(model)
    # Neither the sentence of the code for a cut answer nor a second try with more room.
    assert listener.events == [Words(DONE), AnswerGiven(), Ended("complete")]
    assert await turns.kept() == (DONE, "complete") and len(model.calls) == 2


async def stopped_once(turn: Turn, listener: Collecting, ready: Any) -> None:
    """Run ``turn`` and stop it (the core stopping) once ``ready()`` is true."""
    running = asyncio.ensure_future(turn.run(listener))
    async with asyncio.timeout(HANG_SECONDS):
        while not ready():
            await asyncio.sleep(0.01)
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running


async def test_a_turn_stopped_while_the_check_runs_stores_a_complete_reply(
    turns: Turns, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(done_check, "CHECK_SECONDS", HANG_SECONDS)
    model = Told(["C'est **fait**"], checks=[asyncio.Event()])
    turn = await turns.prepared(model)
    listener = Collecting()
    await stopped_once(turn, listener, model.checking.is_set)
    # The answer was over and whole before the check began: it is a finished reply.
    assert listener.events == [Words("C'est fait"), AnswerGiven()]
    assert await turns.kept() == ("C'est fait", "complete")


async def test_a_turn_stopped_while_he_answers_again_stores_the_first_answer_complete(
    turns: Turns,
):
    waiting = asyncio.Event()
    model = Told([DONE], [waiting], checks=["yes"])
    turn = await turns.prepared(model)
    listener = Collecting()
    await stopped_once(turn, listener, lambda: len(model.calls) == 2)
    assert listener.events == [Words(DONE), AnswerGiven()]
    assert await turns.kept() == (DONE, "complete")


async def test_a_turn_stopped_after_the_replacement_began_stores_what_was_shown_last_as_partial(
    turns: Turns,
):
    model = Told([DONE], ["Pardon, ", asyncio.Event()], checks=["yes"])
    turn = await turns.prepared(model)
    listener = Collecting()
    await stopped_once(turn, listener, lambda: Words("Pardon, ") in listener.events)
    assert listener.events == [Words(DONE), AnswerGiven(), Withdrawn(), Words("Pardon, ")]
    content, status = await turns.kept()
    assert status == "partial" and content.strip() == "Pardon," and "fait" not in content


async def test_a_silent_turn_he_started_is_not_checked(turns: Turns):
    # A wake answers nobody: what he says in it is never looked at, even a "done".
    model = Told([DONE], ["never asked for"], checks=["yes"])
    listener = await turns.run(model, silent_ok=True)
    assert model.asked == [] and len(model.calls) == 1
    assert listener.events == [Words(DONE), Ended("complete")]
    assert await turns.kept() == (DONE, "complete")


ARRIVAL = ArrivalNote(away_minutes=30, new={"notes": 1})


async def test_an_arrival_is_checked(turns: Turns):
    model = Told([DONE], [SORRY], checks=["yes"])
    listener = await turns.run(model, silent_ok=True, arrival=ARRIVAL)
    assert len(model.asked) == 2
    assert listener.events == [
        Words(DONE),
        AnswerGiven(),
        Withdrawn(),
        Words(SORRY),
        AnswerGiven(),
        Ended("complete"),
    ]
    assert await turns.kept() == (SORRY, "complete")


async def test_an_arrival_stopped_while_the_check_runs_goes(
    turns: Turns, monkeypatch: pytest.MonkeyPatch
):
    # The person's message stops it while its answer is looked at: their words come next and
    # answer what was shown before it (R74), so the arrival's reply goes, as before.
    monkeypatch.setattr(done_check, "CHECK_SECONDS", HANG_SECONDS)
    model = Told([DONE], checks=[asyncio.Event()])
    turn = await turns.prepared(model, silent_ok=True, arrival=ARRIVAL)
    listener = Collecting()
    await stopped_once(turn, listener, model.checking.is_set)
    assert listener.events == [Words(DONE), AnswerGiven()]
    async with turns.server.session_factory() as reader:
        assert await reader.get(Message, turns.reply.id) is None


async def test_the_end_of_turn_line_tells_the_gap_and_no_word(
    turns: Turns, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.INFO, logger="domo_core")
    await turns.run(Told(["Bonjour PLUM-7713."], checks=["no"]))
    await turns.run(Told(["C'est fait PLUM-7713."], ["Pardon PLUM-7713."], checks=["yes"]))
    await turns.run(Told([RENAME], ["Renommé."]))
    assert gap_lines(caplog) == ["none", "shown", "none"]
    assert all("PLUM-7713" not in record.getMessage() for record in caplog.records)
