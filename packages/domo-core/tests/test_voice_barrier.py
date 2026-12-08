"""What the voice tells access of who speaks (spec 6.5 of the voice, audit POL-4), and what a
tool's operations say it may reach.

A sound too short to tell, a print that cannot be read or a voice to be learnt again leaves the
speaker unsure: access then weighs who speaks with its judge, never refuses out of hand (the old
barrier's list of what an unsure speaker may do, ``may_act_weakly``, is gone). What a launch may
reach is read from the operations its tool declares; "harmless" is read only where an operation
acts in the house alone."""

import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from domo_core.access.actor import Standing
from domo_core.accounts.models import Person
from domo_core.actions.catalog import Risks
from domo_core.channels.voice.prints import NOT_LEARNED, Reading, read_voice
from domo_core.channels.voice.speaker import voice_speaker
from domo_core.chat.models import Conversation, Message
from domo_core.conversation.speaker import Clue, Speaker, actor_of
from domo_core.llm.speech.client import Print
from domo_core.madetools.launch import ForWhom, launch, reach_of
from domo_core.madetools.models import MadeTool
from domo_core.madetools.settings import set_for_tool
from test_madetools_handover import add_tool as add_handover_tool
from test_madetools_in_turn import add_tool
from test_madetools_out import GET as OUT_GET
from test_madetools_out import FakeOut, account, going_out, opened, sending

LIVE = datetime.now(UTC)


def _now() -> datetime:
    return datetime.now(UTC)


# Acting in the house, declared harmless by him (a light): the owner's O1/O3.
HARMLESS = Risks(physical=True, harmless=True)


# --- a short sound (ruling T22) -------------------------------------------------------------------

SIGNED_IN = LIVE - timedelta(hours=1)
PRINT = Print(
    vector=(0.1,) * 4, model="m", seconds=0.4, pitch_hz=None, pitch_range_hz=None, rate=None
)
PROOF = Clue("proof", "for", "strong", "code", LIVE, means="password")


def _heard(alex: Person, *, short: bool, proofs: tuple[Clue, ...] = ()) -> Speaker:
    reading = Reading(
        weighs="unknown" if short else "for",
        degree=0.2 if short else 0.9,
        learnt=True,
        best_other=None,
        other_degree=0.0,
        intonation_fits=None,
        short=short,
    )
    return voice_speaker(
        page_person=alex,
        reading=reading,
        print_=PRINT,
        microphone="mic",
        signed_in_at=SIGNED_IN,
        proofs=proofs,
        now=LIVE,
    )


def test_a_short_yes_alone_is_unsure_and_one_joined_to_a_long_sentence_is_not() -> None:
    alex = Person(id=uuid.uuid4(), display_name="Alex", role="owner")
    for proofs in ((), (PROOF,)):
        alone = _heard(alex, short=True, proofs=proofs)
        assert alone.voice_too_short and not actor_of(alone, alex).trusted
    # Right after the person's own long sentence, joined to it: not short, sure.
    joined = _heard(alex, short=False)
    assert not joined.voice_too_short and actor_of(joined, alex).trusted


def test_a_sound_with_no_usable_print_is_too_short_to_tell() -> None:
    alex = Person(id=uuid.uuid4(), display_name="Alex", role="owner")
    unusable = replace(NOT_LEARNED, usable=False)
    speaker = voice_speaker(
        page_person=alex,
        reading=unusable,
        print_=PRINT,
        microphone="mic",
        signed_in_at=SIGNED_IN,
        proofs=(),
        now=LIVE,
    )
    assert speaker.voice_too_short
    # Too short to tell: access reads an unsure voice, which its judge weighs.
    assert not actor_of(speaker, alex).trusted


async def test_a_print_that_cannot_be_read_says_so(session_factory: Any) -> None:
    zeros = replace(PRINT, vector=(0.0,) * 4)
    async with session_factory() as session:
        reading = await read_voice(
            session,
            person_id=None,
            print_=zeros,
            microphone="mic",
            thresholds=None,
            recent=(),
            now=LIVE,
        )
    assert not reading.usable


# --- what a launch may reach ---------------------------------------------------------------------


async def _household(session_factory: Any) -> tuple[Person, Person, Conversation, uuid.UUID]:
    """Alex, the owner, and Paul, a child, with Alex's conversation and a reply in it."""
    async with session_factory() as writer:
        alex = Person(display_name="Alex", role="owner")
        paul = Person(display_name="Paul", role="child")
        writer.add_all([alex, paul])
        await writer.flush()
        conversation = Conversation(person_id=alex.id)
        writer.add(conversation)
        await writer.flush()
        writer.add(
            Message(
                conversation_id=conversation.id,
                role="user",
                content="invite Tom",
                status="complete",
                provenance="person",
            )
        )
        reply = Message(
            conversation_id=conversation.id,
            role="assistant",
            content="",
            status="complete",
            provenance="model",
        )
        writer.add(reply)
        await writer.flush()
        reply_id = reply.id
        await writer.commit()
    return alex, paul, conversation, reply_id


LIGHT_ON: dict[str, Any] = {
    "on": {"says": "Turns the light on.", "risks": ["physical"], "harmless": True}
}
WITH_MAIL: dict[str, Any] = {
    "on": {"says": "Turns the light on.", "risks": ["physical"], "harmless": True},
    "mail": {
        "says": "Writes to the house mail.",
        "risks": ["physical"],
        "harmless": True,
        "accounts": ["mail"],
    },
}
# Physical, not declared harmless: a lock (or any tool made before the declaration existed).
DOOR: dict[str, Any] = {"open": {"says": "Unlocks the front door.", "risks": ["physical"]}}
LIGHT_AND_DOOR: dict[str, Any] = {**LIGHT_ON, **DOOR}


async def _lights(session_factory: Any, operations: dict[str, Any], *, alone: bool) -> MadeTool:
    """A ready tool ``lights`` with ``operations``; ``alone``: its bounds keep it from launching
    another tool (``chain_depth`` 1)."""
    tool_id = await add_tool(session_factory, "lights", parameters={"type": "object"})
    async with session_factory() as writer:
        tool = await writer.get(MadeTool, tool_id)
        assert tool is not None
        tool.operations = operations
        if alone:
            await set_for_tool(writer, tool, {"chain_depth": 1})
        await writer.commit()
    async with session_factory() as reader:
        found = await reader.get(MadeTool, tool_id)
        assert found is not None
        return found


async def test_what_a_launch_may_reach_is_read_from_the_tool(session_factory: Any) -> None:
    alone = await _lights(session_factory, LIGHT_ON, alone=True)
    async with session_factory() as session:
        assert await reach_of(session, alone) == HARMLESS
        alone.operations = DOOR
        assert await reach_of(session, alone) == Risks(physical=True)
        alone.operations = LIGHT_AND_DOOR
        # One risky act makes the whole launch risky.
        assert await reach_of(session, alone) == Risks(physical=True)
        alone.operations = WITH_MAIL
        assert await reach_of(session, alone) is None
        alone.operations = {}
        assert await reach_of(session, alone) is None
        house: dict[str, Any] = {
            "on": {
                "says": "x",
                "risks": ["physical"],
                "addresses": [{"host": "192.168.1.9", "port": 80}],
            }
        }
        alone.operations = house
        assert await reach_of(session, alone) == Risks(physical=True)
        named: dict[str, Any] = {
            "on": {
                "says": "x",
                "risks": ["physical"],
                "addresses": [{"host": "lamp.example.com", "port": 80}],
            }
        }
        alone.operations = named
        assert await reach_of(session, alone) is None


@pytest.mark.parametrize("standing", ["unsure", "sure"])
async def test_an_account_the_operation_does_not_declare_is_not_used_for_a_doubted_run(
    session_factory: Any, standing: Standing
) -> None:
    # `lights` declares `physical` alone, on the things it names, and no account (ordinary at the
    # launch: one that does not say on what is never natural, review N3); the hub's house address
    # is open and a house account exists. Its program writes through that account.
    alex, _, _, _ = await _household(session_factory)
    on = {
        "on": {
            "says": "Turns the light on.",
            "risks": ["physical"],
            "harmless": True,
            "targets": "ids",
        }
    }
    tool = await add_handover_tool(session_factory, "lights", on)
    await opened(session_factory, "lights")
    hub = await account(session_factory, "hub", None, alex)
    gatekeeper = FakeOut()
    writes = {**OUT_GET, "method": "POST", "account": "hub"}
    deps = going_out(session_factory, _now, {"lights": sending(writes, operation="on")}, gatekeeper)
    came = await launch(deps, tool.id, arguments={}, for_whom=ForWhom(alex, standing), cause="turn")
    if standing == "unsure":
        # A doubted run does not even begin: it waits for the person's yes, and nothing went
        # out through the account.
        assert came.status == "stopped", came
        assert came.result["reason"] == "needs_yes"  # type: ignore[index]
        assert not came.may_have_acted
        assert gatekeeper.asked == [] and gatekeeper.sent == []
    else:
        assert came.status == "done", came
        assert came.result[0]["status"] == 200  # type: ignore[index]
        assert [request.account for request in gatekeeper.sent] == [hub.ref]


def test_a_voice_to_learn_again_is_unsure() -> None:
    # Task 27, ruling R: his erasure of a known voice leaves it "to be learnt again"; until it
    # is, a voice taken for that person at their page is not sure.
    alex = Person(id=uuid.uuid4(), display_name="Alex", role="owner")
    marked = replace(NOT_LEARNED, to_relearn=True)
    speaker = voice_speaker(
        page_person=alex,
        reading=marked,
        print_=PRINT,
        microphone="mic",
        signed_in_at=SIGNED_IN,
        proofs=(),
        now=LIVE,
    )
    assert speaker.person_id == alex.id and speaker.voice_too_short
    assert not actor_of(speaker, alex).trusted


# --- harmless declared by him, checked at the review (the owner, O1/O3, 2026-11-27) --------------


def test_harmless_is_read_only_on_an_operation_that_acts_in_the_house_alone() -> None:
    from domo_core.madetools.risks import OperationsNotRight, kept_operations, read_operations

    read = read_operations(LIGHT_AND_DOOR)
    assert read["on"].risks == HARMLESS
    # Undeclared (every tool made before): risky.
    assert read["open"].risks == Risks(physical=True)
    assert kept_operations(read) == LIGHT_AND_DOOR
    assert read_operations(
        {"on": {"says": "x", "risks": ["physical"], "harmless": False}}
    ) == read_operations({"on": {"says": "x", "risks": ["physical"]}})
    for wrong in (
        {"on": {"says": "x", "risks": ["physical", "costs"], "harmless": True}},
        {"on": {"says": "x", "risks": ["physical", "outward"], "harmless": True}},
        {"on": {"says": "x", "risks": [], "harmless": True}},
        {"on": {"says": "x", "risks": ["physical"], "harmless": "yes"}},
        {"on": {"says": "x", "risks": ["physical"], "harmless": 1}},
    ):
        with pytest.raises(OperationsNotRight):
            read_operations(wrong)
    with pytest.raises(ValueError):
        Risks(harmless=True)


def test_the_writer_and_the_reviewer_are_told_what_harmless_means() -> None:
    from domo_core.madetools.build import toolmaking_prompt
    from domo_core.madetools.checks import review_prompt

    writing = toolmaking_prompt()
    assert '"harmless": true' in writing
    for never in ("lock", "alarm", "garage", "heating", "oven", "valve"):
        assert never in writing.split('"harmless": true', 1)[1], never
    review = review_prompt()
    assert "harmless" in review
    for never in ("lock", "alarm", "garage", "heating", "oven", "valve"):
        assert never in review.split("harmless", 1)[1], never
