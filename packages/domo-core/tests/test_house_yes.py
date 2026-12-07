"""A request about the whole house that waits for an adult's yes takes the yes of any adult of the
house, whatever was said about the children: the right to agree for a child (``child.agree``) is
about the children, not about the house (the coordinator's ruling in the owner's name, 2026-11-28).
The assistant is told who gave it (where they stand, and that they may not say yes for the
children) and weighs it himself. An explicit rule of the owner comes first: the owner's own yes
asked, or a deny he wrote on setting things for the house (``house.set``). A yes for a child is
unchanged."""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from domo_core.access.actor import DOMO_SUBJECT_ID, Actor
from domo_core.accounts.actors import actor_of
from domo_core.actions.catalog import CHILD_AGREE, DEFAULT_POLICY, HOUSE_SET
from domo_core.actions.described import DescribedAction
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
from domo_core.policy.asks import Asked
from domo_core.policy.models import PolicyRight
from domo_core.policy.rights import load_rights
from domo_core.tools.context import InvalidArguments


async def _rule(session: Any, owner: Any, action_type: str, **parts: Any) -> None:
    session.add(
        PolicyRight(
            action_type=action_type,
            summary="The owner's rule.",
            owner_words="as I say",
            created_by=owner.id,
            **parts,
        )
    )
    await session.flush()


def _stop(approver: str = "adult") -> Any:
    return SimpleNamespace(for_person_id=None, approver=approver, why="approval", ask="yes")


def _ctx(decider: Any) -> Any:
    return SimpleNamespace(approved_by=decider.id, on_his_own=True, policy=DEFAULT_POLICY)


async def test_any_adult_says_yes_for_the_house_whatever_was_said_of_the_children(
    session, add_person
):
    """Alex took from Dana the right to say yes for the children. The assistant's own launch for
    the house waits for an adult's yes: Dana's counts, Paul's (a child) never; and a yes for Paul
    by Dana is still not hers."""
    alex = await add_person("Alex", "owner")
    dana = await add_person("Dana", "adult", standing="visiting")
    paul = await add_person("Paul", "child", is_child=True)
    await _rule(session, alex, CHILD_AGREE, person_id=dana.id, access="deny")
    rights = await load_rights(session)
    assert approves(
        "adult", dana, DOMO_SUBJECT_ID, rights=rights, policy=DEFAULT_POLICY, for_the_house=True
    )
    assert not approves(
        "adult", paul, DOMO_SUBJECT_ID, rights=rights, policy=DEFAULT_POLICY, for_the_house=True
    )
    assert not approves("adult", dana, paul.id, rights=rights, policy=DEFAULT_POLICY)
    assert await _given_for_the_house(session, _ctx(dana), _stop()) == "adult"
    assert await _given_for_the_house(session, _ctx(paul), _stop()) is None
    # The assistant is told who she is: where she stands, and what was taken from her.
    assert approver_facts(actor_of(dana), dana, rights=rights, policy=DEFAULT_POLICY) == {
        "standing": "visiting",
        "may_say_yes_for_children": False,
    }


async def test_the_owner_s_rule_on_the_house_comes_first(session, add_person):
    """Alex wrote that Dana sets nothing for the house: her yes for the house no longer counts;
    Sam's does. A request that asks the owner's own yes is his alone."""
    alex = await add_person("Alex", "owner")
    dana = await add_person("Dana", "adult")
    sam = await add_person("Sam", "adult")
    await _rule(session, alex, HOUSE_SET, person_id=dana.id, access="deny")
    rights = await load_rights(session)
    assert not approves(
        "adult", dana, DOMO_SUBJECT_ID, rights=rights, policy=DEFAULT_POLICY, for_the_house=True
    )
    assert approves(
        "adult", sam, DOMO_SUBJECT_ID, rights=rights, policy=DEFAULT_POLICY, for_the_house=True
    )
    assert await _given_for_the_house(session, _ctx(dana), _stop()) is None
    assert not approves("owner", sam, DOMO_SUBJECT_ID, rights=rights, policy=DEFAULT_POLICY)
    assert approves("owner", alex, DOMO_SUBJECT_ID, rights=rights, policy=DEFAULT_POLICY)
    assert await _given_for_the_house(session, _ctx(alex), _stop("owner")) == "owner"


async def test_the_owner_s_allow_on_the_house_lets_a_guest_s_yes_count(session, add_person):
    """Alex wrote that Sam, a guest, may set things for the house: her yes for the house counts,
    as his rule comes first both ways. Tom, a guest he wrote nothing for, still does not count."""
    alex = await add_person("Alex", "owner")
    sam = await add_person("Sam", "guest", standing="visiting")
    tom = await add_person("Tom", "guest")
    await _rule(session, alex, HOUSE_SET, person_id=sam.id, access="allow")
    rights = await load_rights(session)
    assert approves(
        "adult", sam, DOMO_SUBJECT_ID, rights=rights, policy=DEFAULT_POLICY, for_the_house=True
    )
    assert not approves(
        "adult", tom, DOMO_SUBJECT_ID, rights=rights, policy=DEFAULT_POLICY, for_the_house=True
    )
    assert await _given_for_the_house(session, _ctx(sam), _stop()) == "adult"
    assert await _given_for_the_house(session, _ctx(tom), _stop()) is None


async def test_a_deny_for_her_wins_over_an_allow_for_her_role(session, add_person):
    """Alex let every guest set things for the house, but wrote that Sam does not: the engine
    reads her own right first (``RightsTable.resolve``), so her yes for the house does not count;
    Tom's, a guest with no rule of his own, does."""
    alex = await add_person("Alex", "owner")
    sam = await add_person("Sam", "guest")
    tom = await add_person("Tom", "guest")
    await _rule(session, alex, HOUSE_SET, role="guest", access="allow")
    await _rule(session, alex, HOUSE_SET, person_id=sam.id, access="deny")
    rights = await load_rights(session)
    assert not rights.resolve(actor_of(sam), HOUSE_SET, DEFAULT_POLICY).allowed
    assert rights.resolve(actor_of(tom), HOUSE_SET, DEFAULT_POLICY).allowed
    assert not approves(
        "adult", sam, DOMO_SUBJECT_ID, rights=rights, policy=DEFAULT_POLICY, for_the_house=True
    )
    assert approves(
        "adult", tom, DOMO_SUBJECT_ID, rights=rights, policy=DEFAULT_POLICY, for_the_house=True
    )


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


async def test_an_adult_who_may_not_say_yes_for_the_children_sees_the_house_s_requests(
    session, add_person, add_conversation, add_account
):
    """Dana, from whom Alex took the right to say yes for the children, still finds the house's
    request that waits for an adult; Paul, a child, never."""
    now = datetime.now(UTC)
    alex = await add_person("Alex", "owner")
    dana = await add_person("Dana", "adult")
    paul = await add_person("Paul", "child", is_child=True)
    for person in (alex, dana, paul):
        await add_account(person, username=person.display_name.lower())
        await add_conversation(person)
    await _rule(session, alex, CHILD_AGREE, person_id=dana.id, access="deny")
    c = await _house_request(session, alex, add_conversation, now)
    settings = await load_policy_settings(session)
    found, total = await awaiting_approval(session, dana, settings, now, limit=10)
    assert ([one.id for one, _ in found], total) == ([c.id], 1)
    assert await awaiting_approval(session, paul, settings, now, limit=10) == ([], 0)


async def test_the_assistant_is_told_who_said_yes_for_the_house(
    session, add_person, add_conversation
):
    """Dana, passing through and without the right to say yes for the children, said yes to the
    house's request: the assistant, woken, reads who she is, to weigh that yes himself."""
    now = datetime.now(UTC)
    alex = await add_person("Alex", "owner")
    dana = await add_person("Dana", "adult", standing="visiting")
    await _rule(session, alex, CHILD_AGREE, person_id=dana.id, access="deny")
    c = await _house_request(session, alex, add_conversation, now)
    told = await just_decided(
        session, c, outcome="executed", record=None, decider=dana, via="button", woken=True
    )
    assert told.decided_by_facts == {"standing": "visiting", "may_say_yes_for_children": False}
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


async def test_his_idea_in_a_child_s_turn_takes_the_yes_for_a_child(
    session, add_person, add_conversation, add_account
):
    """Alex took from Dana the right to say yes for the children, and gave it to Sam, a guest who
    looks after Paul. The assistant's own idea in Paul's turn waits for an adult: it is a yes for
    Paul, so Dana's is not taken and she is not shown it; Sam's is, and she is."""
    now = datetime.now(UTC)
    alex = await add_person("Alex", "owner")
    dana = await add_person("Dana", "adult")
    sam = await add_person("Sam", "guest")
    paul = await add_person("Paul", "child", is_child=True)
    for person in (alex, dana, sam, paul):
        await add_account(person, username=person.display_name.lower())
        await add_conversation(person)
    await _rule(session, alex, CHILD_AGREE, person_id=dana.id, access="deny")
    await _rule(session, alex, CHILD_AGREE, person_id=sam.id, access="allow")
    c = await _idea_in_paul_s_turn(session, paul, add_conversation, now)
    rights = await load_rights(session)
    assert not may_decide(c, dana, now, rights=rights, policy=DEFAULT_POLICY)
    assert may_decide(c, sam, now, rights=rights, policy=DEFAULT_POLICY)
    settings = await load_policy_settings(session)
    assert await awaiting_approval(session, dana, settings, now, limit=10) == ([], 0)
    found, total = await awaiting_approval(session, sam, settings, now, limit=10)
    assert ([one.id for one, _ in found], total) == ([c.id], 1)
    try:
        await pending_to_approve(session, c.id, dana, now)
    except InvalidArguments:
        pass
    else:
        raise AssertionError("Dana's yes was taken for Paul")
    assert (await pending_to_approve(session, c.id, sam, now)).id == c.id


async def test_the_house_s_own_request_is_not_a_child_s(
    session, add_person, add_conversation, add_account
):
    """The same Sam, who may say yes for Paul, is a guest: the house's own request (made in a
    turn of the assistant's own) is not hers to agree to, and Dana's yes counts for it."""
    now = datetime.now(UTC)
    alex = await add_person("Alex", "owner")
    dana = await add_person("Dana", "adult")
    sam = await add_person("Sam", "guest")
    for person in (alex, dana, sam):
        await add_account(person, username=person.display_name.lower())
        await add_conversation(person)
    await _rule(session, alex, CHILD_AGREE, person_id=dana.id, access="deny")
    await _rule(session, alex, CHILD_AGREE, person_id=sam.id, access="allow")
    c = await _house_request(session, alex, add_conversation, now)
    rights = await load_rights(session)
    assert may_decide(c, dana, now, rights=rights, policy=DEFAULT_POLICY)
    assert not may_decide(c, sam, now, rights=rights, policy=DEFAULT_POLICY)
    settings = await load_policy_settings(session)
    assert await awaiting_approval(session, sam, settings, now, limit=10) == ([], 0)
