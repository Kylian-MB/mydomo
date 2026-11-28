"""A turn, prepared and run with no page: its events are data, and nothing in them is HTML."""

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from chat_support import ChatServer, Member, tool_results
from conversation_support import EVERYTHING, Collecting, request_of, said, stored, turn_deps
from domo_common.i18n import t
from domo_core.config import CoreSettings
from domo_core.conversation.channel import Abilities
from domo_core.conversation.events import Acted, Ended, Failed, Words
from domo_core.conversation.prepare import NoKey, prepare_turn
from domo_core.conversation.service import Conversation
from domo_core.gatekeeper_client import GatekeeperClient
from domo_core.llm import picker as picker_module
from domo_core.llm.models import ModelChoices, ModelLesson
from domo_core.llm.types import ChatUsage, Thinking, ToolCall
from domo_core.memory.models import Memory
from domo_core.prompts import JustDecided
from domo_core.trust.models import TrustFact
from fakes import FakeChatModel, fake_factory
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


async def test_a_turn_gives_words_then_ends(
    chat_server: ChatServer,
    owner_member: Member,
    settings: CoreSettings,
    gk_client: GatekeeperClient,
):
    owner = owner_member.person
    deps = turn_deps(
        session_factory=chat_server.session_factory,
        model=FakeChatModel(["Hel", "lo"]),
        settings=settings,
        gatekeeper=gk_client,
        clock=chat_server.clock,
    )
    reply = await said(chat_server.session_factory, owner, "Hi")
    deps.streaming_replies.add(reply.id)
    turn = await prepare_turn(
        deps, person=owner, reply=reply, request=request_of(owner, chat_server.clock())
    )
    listener = Collecting()
    assert await turn.run(listener) == "spoke"
    assert listener.events == [Words("Hel"), Words("lo"), Ended("complete")]
    kept = await stored(chat_server.session_factory, reply.id)
    assert (kept.content, kept.status) == ("Hello", "complete")
    assert reply.id not in deps.streaming_replies  # the turn let go of its claim


async def test_a_tool_call_gives_its_card_as_data(
    chat_server: ChatServer,
    owner_member: Member,
    settings: CoreSettings,
    gk_client: GatekeeperClient,
):
    owner = owner_member.person
    model = FakeChatModel(tool_script=[ToolCall("c1", "household_list", "{}"), "Voilà."])
    deps = turn_deps(
        session_factory=chat_server.session_factory,
        model=model,
        settings=settings,
        gatekeeper=gk_client,
        clock=chat_server.clock,
    )
    reply = await said(chat_server.session_factory, owner, "Who is here?")
    turn = await prepare_turn(
        deps, person=owner, reply=reply, request=request_of(owner, chat_server.clock())
    )
    listener = Collecting()
    await turn.run(listener)
    [acted] = [event for event in listener.events if isinstance(event, Acted)]
    assert acted.record.card["key"] == "action.card.done.household.list"
    assert all("<" not in repr(event) for event in listener.events)
    assert listener.events[-1] == Ended("complete")


async def test_a_turn_with_no_key_fails_with_its_reason(
    session_factory: async_sessionmaker[AsyncSession],
    owner_member: Member,
    settings: CoreSettings,
    gk_client: GatekeeperClient,
    live_clock: Callable[[], datetime],
):
    # No key at all in the household: nobody is answered, not even by an upkeep turn.
    owner = owner_member.person
    deps = turn_deps(
        session_factory=session_factory,
        model=FakeChatModel(["never asked"]),
        settings=settings,
        gatekeeper=gk_client,
        clock=live_clock,
    )
    reply = await said(session_factory, owner, "Hi")
    conversation = Conversation(deps)
    listener = Collecting()
    with pytest.raises(NoKey):
        await conversation.answer(owner, reply.id, request_of(owner, live_clock()), listener)
    assert listener.events == [Failed(reason="no_key"), Ended("error")]
    kept = await stored(session_factory, reply.id)
    assert (kept.status, kept.failure) == ("error", "no_key")
    assert reply.id not in deps.streaming_replies


async def test_what_shows_once_is_not_made_when_the_channel_cannot_show_it(
    chat_server: ChatServer,
    owner_member: Member,
    settings: CoreSettings,
    gk_client: GatekeeperClient,
):
    owner = owner_member.person
    invite = ToolCall("c1", "household_invite", '{"display_name":"Dana","role":"guest"}')
    model = FakeChatModel(tool_script=[invite, "Dana est invitée."], judge="do")
    deps = turn_deps(
        session_factory=chat_server.session_factory,
        model=model,
        settings=settings,
        gatekeeper=gk_client,
        clock=chat_server.clock,
    )
    reply = await said(chat_server.session_factory, owner, "Invite Dana for two days.")
    nowhere_to_show_it_once = Abilities(
        buttons=EVERYTHING.buttons,
        shows_once=False,
        safe_screen=EVERYTHING.safe_screen,
        hears_unasked=EVERYTHING.hears_unasked,
        proof_kinds=EVERYTHING.proof_kinds,
    )
    turn = await prepare_turn(
        deps,
        person=owner,
        reply=reply,
        request=request_of(owner, chat_server.clock(), nowhere_to_show_it_once),
    )
    listener = Collecting()
    await turn.run(listener)
    [acted] = [event for event in listener.events if isinstance(event, Acted)]
    assert acted.record.status == "done"
    assert "invitation" in acted.record.card
    assert acted.record.card_once is None
    [result] = tool_results(model.calls)
    assert result["link"] == "waits_for_them"


async def test_an_answer_cut_short_with_nothing_said_gives_the_sentence_of_the_catalog(
    chat_server: ChatServer,
    owner_member: Member,
    settings: CoreSettings,
    gk_client: GatekeeperClient,
):
    owner = owner_member.person
    model = FakeChatModel([], usage=ChatUsage(10, 2048, cut_short=True))
    deps = turn_deps(
        session_factory=chat_server.session_factory,
        model=model,
        settings=settings,
        gatekeeper=gk_client,
        clock=chat_server.clock,
    )
    reply = await said(chat_server.session_factory, owner, "Hi")
    turn = await prepare_turn(
        deps, person=owner, reply=reply, request=request_of(owner, chat_server.clock())
    )
    listener = Collecting()
    # A cut reply does not count as Domo having spoken.
    assert await turn.run(listener) == "silent"
    sentence = t("chat.cut_short", "en")
    assert listener.events == [Words(sentence), Ended("complete")]
    kept = await stored(chat_server.session_factory, reply.id)
    assert (kept.content, kept.status) == (sentence, "complete")
    # A turn gives each call a level: an answer that was all thinking is asked again once.
    limits = [call.max_output_tokens for call in model.calls]
    assert len(limits) == 2 and limits[1] == 2 * limits[0]
    assert [call.thinking for call in model.calls] == [
        Thinking("none", 1024),
        Thinking("none", 4096),
    ]
    async with chat_server.session_factory() as reader:
        [lesson] = (await reader.execute(select(ModelLesson))).scalars().all()
    assert lesson.last_reason == "thought until its room was full and said nothing"


async def test_a_turn_s_first_call_asks_no_thinking_by_default(
    chat_server: ChatServer,
    owner_member: Member,
    settings: CoreSettings,
    gk_client: GatekeeperClient,
):
    """« Sans réflexion »: until he sets otherwise, every call of a turn is asked not to
    think, in a bounded room; what he set is asked from the first call on."""
    owner = owner_member.person

    async def calls_of_a_turn(text: str) -> list[Thinking | None]:
        model = FakeChatModel(tool_script=[ToolCall("c1", "household_list", "{}"), "Voilà."])
        deps = turn_deps(
            session_factory=chat_server.session_factory,
            model=model,
            settings=settings,
            gatekeeper=gk_client,
            clock=chat_server.clock,
        )
        reply = await said(chat_server.session_factory, owner, text)
        turn = await prepare_turn(
            deps, person=owner, reply=reply, request=request_of(owner, chat_server.clock())
        )
        assert await turn.run(Collecting()) == "spoke"
        return [call.thinking for call in model.calls]

    assert await calls_of_a_turn("Who is here?") == [Thinking("none", 1024)] * 2
    async with chat_server.session_factory() as writer:
        writer.add(ModelChoices(scope="household", choices={"thinking": "high"}))
        await writer.commit()
    assert await calls_of_a_turn("And now?") == [Thinking("high", 16384)] * 2


async def test_an_answer_cut_short_in_a_turn_that_may_stay_silent_says_nothing(
    chat_server: ChatServer,
    owner_member: Member,
    settings: CoreSettings,
    gk_client: GatekeeperClient,
):
    owner = owner_member.person
    deps = turn_deps(
        session_factory=chat_server.session_factory,
        model=FakeChatModel([], usage=ChatUsage(10, 2048, cut_short=True)),
        settings=settings,
        gatekeeper=gk_client,
        clock=chat_server.clock,
    )
    reply = await said(chat_server.session_factory, owner, "Hi")
    turn = await prepare_turn(
        deps,
        person=owner,
        reply=reply,
        request=request_of(owner, chat_server.clock()),
        silent_ok=True,
    )
    listener = Collecting()
    await turn.run(listener)
    assert listener.events == [Ended("complete")]


@pytest.mark.parametrize(("from_outside", "origin"), [(True, "external"), (False, "deduced")])
async def test_a_decision_wake_of_a_made_tool_marks_the_turn_and_closes_no_trust(
    chat_server: ChatServer,
    owner_member: Member,
    add_member,
    settings: CoreSettings,
    gk_client: GatekeeperClient,
    from_outside: bool,
    origin: str,
):
    # The turn a decision wakes him for carries what the decided request gave: from a made tool
    # or a program it is text nobody of the house said (``JustDecided.from_outside``). The mark
    # still says where a memory kept there comes from (nobody wrote in this turn: from outside,
    # no person's words); it no longer closes a fact of trust: he
    # weighs the source.
    owner = owner_member.person
    await add_member("Sam Martin", "adult")
    call = ToolCall(
        "c1",
        "trust_note",
        '{"person": "Sam", "outcome": "held", "how": "seen", "about": "The boiler was off."}',
    )
    keep = ToolCall(
        "c2",
        "memory_keep",
        '{"content": "The boiler was off.", "subject": "the boiler", "kind": "fact", '
        '"private": false, "core": false}',
    )
    deps = turn_deps(
        session_factory=chat_server.session_factory,
        model=FakeChatModel(tool_script=[call, keep, "ok"]),
        settings=settings,
        gatekeeper=gk_client,
        clock=chat_server.clock,
    )
    reply = await said(chat_server.session_factory, owner, "Hi")
    decided = JustDecided(
        request_id="r",
        description="A made tool ran",
        outcome="executed",
        decided_by="the person",
        via="button",
        result={"status": "done"},
        woken=True,
        from_outside=from_outside,
    )
    turn = await prepare_turn(
        deps,
        person=owner,
        reply=reply,
        request=request_of(owner, chat_server.clock()),
        decided=decided,
    )
    await turn.run(Collecting())
    async with chat_server.session_factory() as session:
        count = await session.scalar(select(func.count()).select_from(TrustFact))
        origins = list(await session.scalars(select(Memory.origin)))
    assert count == 1
    assert origins == [origin]


# --- a raise of his thinking that waits for his next request -----------------------------------


async def _thinking_of_a_turn(
    deps, chat_server: ChatServer, owner, model: FakeChatModel, text: str | None, **started
) -> list[Thinking | None]:
    """The levels a turn of ``owner`` asked of ``model``: one that answers ``text``, or one the
    assistant starts himself (``started``: what ``prepare_turn`` is told of it)."""
    deps = replace(deps, model_factory=fake_factory(model))
    reply = await said(chat_server.session_factory, owner, text or "Hi")
    turn = await prepare_turn(
        deps, person=owner, reply=reply, request=request_of(owner, chat_server.clock()), **started
    )
    await turn.run(Collecting())
    return [call.thinking for call in model.calls]


async def test_the_request_after_a_think_more_starts_higher(
    chat_server: ChatServer,
    owner_member: Member,
    settings: CoreSettings,
    gk_client: GatekeeperClient,
    monkeypatch: pytest.MonkeyPatch,
):
    """On a key whose level cannot change within a request, a raise is for his next request in
    the conversation: that one starts higher, once."""
    monkeypatch.setattr(picker_module, "MID_TURN_RAISE", {"openai_compatible": "never"})
    owner = owner_member.person
    raising = FakeChatModel(
        tool_script=[ToolCall("c1", "think_more", '{"why": "a mistake to understand"}'), "ok"]
    )
    deps = turn_deps(
        session_factory=chat_server.session_factory,
        model=raising,
        settings=settings,
        gatekeeper=gk_client,
        clock=chat_server.clock,
    )

    asked = await _thinking_of_a_turn(deps, chat_server, owner, raising, "Why did it fail?")
    assert asked == [Thinking("none", 1024), Thinking("none", 1024)]
    [result] = tool_results(raising.calls)
    assert (result["thinking"], result["from"]) == ("low", "your next request")

    following = FakeChatModel(["ok"])
    asked = await _thinking_of_a_turn(deps, chat_server, owner, following, "And now?")
    assert asked == [Thinking("low", 2048)]
    after = FakeChatModel(["ok"])
    assert await _thinking_of_a_turn(deps, chat_server, owner, after, "And then?") == [
        Thinking("none", 1024)
    ]


async def test_a_turn_he_starts_himself_does_not_use_the_raise_up(
    chat_server: ChatServer,
    owner_member: Member,
    settings: CoreSettings,
    gk_client: GatekeeperClient,
):
    owner = owner_member.person
    woken = FakeChatModel(["ok"])
    deps = turn_deps(
        session_factory=chat_server.session_factory,
        model=woken,
        settings=settings,
        gatekeeper=gk_client,
        clock=chat_server.clock,
    )
    reply = await said(chat_server.session_factory, owner, "Hi")
    deps.shelves.recent(reply.conversation_id).carry_thinking("medium", chat_server.clock())
    decided = JustDecided(
        request_id="r",
        description="A note was left",
        outcome="executed",
        decided_by="the person",
        via="button",
        result={"status": "done"},
        woken=True,
    )

    # A turn a decision woke him for answers no message of theirs: the raise waits.
    asked = await _thinking_of_a_turn(deps, chat_server, owner, woken, None, decided=decided)
    assert asked == [Thinking("none", 1024)]
    answering = FakeChatModel(["ok"])
    asked = await _thinking_of_a_turn(deps, chat_server, owner, answering, "So?")
    assert asked == [Thinking("medium", 8192)]
    # Ten minutes later it is forgotten.
    deps.shelves.recent(reply.conversation_id).carry_thinking("high", chat_server.clock())
    chat_server.clock.advance(timedelta(minutes=11))
    late = FakeChatModel(["ok"])
    assert await _thinking_of_a_turn(deps, chat_server, owner, late, "Still there?") == [
        Thinking("none", 1024)
    ]
