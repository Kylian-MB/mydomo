"""A request about the whole house that waits for an adult's yes takes the yes of any adult of the
house (the coordinator's ruling in the owner's name, 2026-11-28). Who gives an adult's yes is the
base of access (design of step 3, 3.4 and 3.8): the owner or an adult of the house, by the kind of
their record; never a child, never a guest, and no grant or right changes it. Whether that yes is
enough is the assistant's to weigh: he is told who gave it (where they stand). A yes for a child
follows the same base."""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from domo_core.access.actor import DOMO_SUBJECT_ID, Actor
from domo_core.accounts.actors import actor_of
from domo_core.actions.catalog import DEFAULT_POLICY
from domo_core.actions.described import DescribedAction
from domo_core.confirmations.asks import Asked
from domo_core.confirmations.chain import just_decided
from domo_core.confirmations.service import may_decide
from domo_core.confirmations.store import (
    approver_facts,
    approves,
    awaiting_approval,
    create_confirmation,
    pending_to_approve,
)
from domo_core.household.settings import load_policy_settings
from domo_core.madetools.offered import _given_for_the_house
from domo_core.tools.context import InvalidArguments


def _stop(approver: str = "adult") -> Any:
    return SimpleNamespace(for_person_id=None, approver=approver, why="approval", ask="yes")


def _ctx(decider: Any) -> Any:
    return SimpleNamespace(approved_by=decider.id, on_his_own=True, policy=DEFAULT_POLICY)


async def test_any_adult_says_yes_for_the_house_never_a_child_nor_a_guest(session, add_person):
    """The assistant's own launch for the house waits for an adult's yes: Dana's counts, even
    passing through; Paul's (a child) and Sam's (a guest) never."""
    await add_person("Alex", "owner")
    dana = await add_person("Dana", "adult", standing="visiting")
    paul = await add_person("Paul", "child", is_child=True)
    sam = await add_person("Sam", "guest", standing="visiting")
    assert approves("adult", dana, DOMO_SUBJECT_ID, for_the_house=True)
    assert not approves("adult", paul, DOMO_SUBJECT_ID, for_the_house=True)
    assert not approves("adult", sam, DOMO_SUBJECT_ID, for_the_house=True)
    assert await _given_for_the_house(session, _ctx(dana), _stop()) == "adult"
    assert await _given_for_the_house(session, _ctx(paul), _stop()) is None
    assert await _given_for_the_house(session, _ctx(sam), _stop()) is None
    # The assistant is told who she is: where she stands, to weigh her yes himself.
    assert approver_facts(actor_of(dana), dana) == {
        "standing": "visiting",
        "may_say_yes_for_children": True,
    }


async def test_the_owner_s_own_yes_is_his_alone(session, add_person):
    """A request that asks the owner's own yes is his alone: an adult's does not give it."""
    alex = await add_person("Alex", "owner")
    sam = await add_person("Sam", "adult")
    assert not approves("owner", sam, DOMO_SUBJECT_ID)
    assert approves("owner", alex, DOMO_SUBJECT_ID)
    assert await _given_for_the_house(session, _ctx(alex), _stop("owner")) == "owner"


async def _house_request(session: Any, alex: Any, add_conversation: Any, now: Any) -> Any:
    """The assistant's own launch for the house, waiting in Alex's conversation for an adult's
    yes."""
    conversation = await add_conversation(alex)
    return await create_confirmation(
        session,
        requester=Actor(alex.id, "owner"),
        tool_name="tool_heating",
        arguments={},
        action=DescribedAction("made", "made.heating", None, "program", "household"),
        approver="adult",
        asked=Asked("yes", "approver"),
        conversation_id=conversation.id,
        message_id=None,
        now=now,
        by_domo=True,
    )


async def test_an_adult_sees_the_house_s_requests_a_child_never(
    session, add_person, add_conversation, add_account
):
    """Dana finds the house's request that waits for an adult; Paul, a child, never."""
    now = datetime.now(UTC)
    alex = await add_person("Alex", "owner")
    dana = await add_person("Dana", "adult")
    paul = await add_person("Paul", "child", is_child=True)
    for person in (alex, dana, paul):
        await add_account(person, username=person.display_name.lower())
        await add_conversation(person)
    c = await _house_request(session, alex, add_conversation, now)
    settings = await load_policy_settings(session)
    found, total = await awaiting_approval(session, dana, settings, now, limit=10)
    assert ([one.id for one, _ in found], total) == ([c.id], 1)
    assert await awaiting_approval(session, paul, settings, now, limit=10) == ([], 0)


async def test_the_assistant_is_told_who_said_yes_for_the_house(
    session, add_person, add_conversation
):
    """Dana, passing through, said yes to the house's request: the assistant, woken, reads who
    she is, to weigh that yes himself."""
    now = datetime.now(UTC)
    alex = await add_person("Alex", "owner")
    dana = await add_person("Dana", "adult", standing="visiting")
    c = await _house_request(session, alex, add_conversation, now)
    told = await just_decided(
        session, c, outcome="executed", record=None, decider=dana, via="button", woken=True
    )
    assert told.decided_by_facts == {"standing": "visiting", "may_say_yes_for_children": True}
    # The owner's own yes needs no such words.
    owners = await just_decided(
        session, c, outcome="executed", record=None, decider=alex, via="button", woken=True
    )
    assert owners.decided_by_facts is None


async def _idea_in_paul_s_turn(session: Any, paul: Any, add_conversation: Any, now: Any) -> Any:
    """The assistant's own idea, marked in Paul's turn (``act_on_my_own``), waiting for an
    adult's yes: a yes for a child, not one for the house."""
    conversation = await add_conversation(paul)
    return await create_confirmation(
        session,
        requester=Actor(paul.id, "child", child=True),
        tool_name="tool_tv",
        arguments={},
        action=DescribedAction("made", "made.tv", None, "program", "household"),
        approver="adult",
        asked=Asked("yes", "approver"),
        conversation_id=conversation.id,
        message_id=None,
        now=now,
        by_domo=True,
        idea_reason="Paul asked for the cartoon",
    )


async def test_his_idea_in_a_child_s_turn_takes_an_adult_s_yes_never_a_guest_s(
    session, add_person, add_conversation, add_account
):
    """The assistant's own idea in Paul's turn waits for an adult: Dana's yes is taken and she is
    shown it; Sam, a guest who looks after Paul, is not: no grant makes a guest's yes an
    adult's (the base)."""
    now = datetime.now(UTC)
    alex = await add_person("Alex", "owner")
    dana = await add_person("Dana", "adult")
    sam = await add_person("Sam", "guest")
    paul = await add_person("Paul", "child", is_child=True)
    for person in (alex, dana, sam, paul):
        await add_account(person, username=person.display_name.lower())
        await add_conversation(person)
    c = await _idea_in_paul_s_turn(session, paul, add_conversation, now)
    assert may_decide(c, dana, now)
    assert not may_decide(c, sam, now)
    assert not may_decide(c, paul, now)
    settings = await load_policy_settings(session)
    assert await awaiting_approval(session, sam, settings, now, limit=10) == ([], 0)
    found, total = await awaiting_approval(session, dana, settings, now, limit=10)
    assert ([one.id for one, _ in found], total) == ([c.id], 1)
    try:
        await pending_to_approve(session, c.id, sam, now)
    except InvalidArguments:
        pass
    else:
        raise AssertionError("Sam's yes was taken for Paul")
    assert (await pending_to_approve(session, c.id, dana, now)).id == c.id


async def test_the_house_s_own_request_is_not_a_guest_s_to_agree_to(
    session, add_person, add_conversation, add_account
):
    """Sam, a guest, does not agree to the house's own request (made in a turn of the
    assistant's own); Dana's yes counts for it."""
    now = datetime.now(UTC)
    alex = await add_person("Alex", "owner")
    dana = await add_person("Dana", "adult")
    sam = await add_person("Sam", "guest")
    for person in (alex, dana, sam):
        await add_account(person, username=person.display_name.lower())
        await add_conversation(person)
    c = await _house_request(session, alex, add_conversation, now)
    assert may_decide(c, dana, now)
    assert not may_decide(c, sam, now)
    settings = await load_policy_settings(session)
    assert await awaiting_approval(session, sam, settings, now, limit=10) == ([], 0)
