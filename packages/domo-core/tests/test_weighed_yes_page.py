"""The card of a request whose yes is being weighed (``confirmations.weighing``), on the page: it
says so, asks for itself again until it resolves, and resolves to done, to waiting for the owner,
or to declined with the reason, after a reload and after a weighing that was lost too.

A child's note is the request used here, as in the approvals zone's tests: a right of the owner
says that an adult gives its yes. The adult answers with the card's button, through the page; the
owner's model of the server (``ChatServer.model``) answers the weighing.

The chat pilots talk with Domo on a live server (see ``chat_support.py``).
"""

import uuid
from datetime import timedelta

import pytest
from domo_core.confirmations import weighing
from domo_core.confirmations.weighed_again import weighed_again_pass
from domo_core.policy.models import PolicyRight
from domo_core.web.app import arrival_deps
from fakes import FakeChatModel

STATUS = 'data-confirmation-status="{}"'


@pytest.fixture(autouse=True)
def the_household(owner_member, adult_member, child_member):
    """The owner, an adult and a child."""


@pytest.fixture(autouse=True)
async def a_childs_note_waits_for_an_adult(the_household, grant) -> PolicyRight:
    return await grant("note.leave", role="child", approver="adult")


async def _waiting_note(child_chat) -> str:
    reply = await child_chat.say_with_tool(
        "note_leave", {"recipient": "Owner", "text": "peux-tu m'aider ?"}
    )
    return str(reply.pending_confirmation_id)


async def test_a_yes_being_weighed_shows_it_then_resolves_after_a_lost_weighing(
    child_chat, live_adult_client, chat_server, stored_notes
):
    card_id = await _waiting_note(child_chat)
    # The owner's model says nothing: the adult's yes is held.
    child_chat.use_model(FakeChatModel(weighing=""))
    answer = (await live_adult_client.post(f"/confirmations/{card_id}/approve")).text
    assert STATUS.format("weighing") in answer
    assert 'data-outcome="weighing"' in answer
    # The card asks for itself again, and so does a reload.
    assert f'hx-get="/confirmations/{card_id}"' in answer
    again = await live_adult_client.get(f"/confirmations/{card_id}")
    assert again.status_code == 200
    assert STATUS.format("weighing") in again.text
    assert 'data-action="confirm"' not in again.text
    assert await stored_notes() == []
    # The upkeep weighs it again once its weighing is lost; the model lets it run now.
    child_chat.use_model(FakeChatModel(weighing="run"))
    chat_server.clock.advance(weighing.WEIGHING_HELD + timedelta(seconds=1))
    app = chat_server.app
    await weighed_again_pass(arrival_deps(app), app.state.wakes)(chat_server.clock())
    await chat_server.wait_for_wakes()
    done = (await live_adult_client.get(f"/confirmations/{card_id}")).text
    assert STATUS.format("executed") in done
    assert "hx-get" not in done
    [note] = await stored_notes()
    assert note.text == "peux-tu m'aider ?"


async def test_a_yes_weighed_for_the_owner_says_so_and_waits(
    child_chat, live_adult_client, live_owner_client, stored_notes
):
    card_id = await _waiting_note(child_chat)
    child_chat.use_model(FakeChatModel(weighing="owner: The owner should see this note first."))
    answer = (await live_adult_client.post(f"/confirmations/{card_id}/approve")).text
    assert 'data-outcome="approver_changed"' in answer
    assert STATUS.format("pending") in answer
    assert "The owner should see this note first." in answer
    assert await stored_notes() == []
    # The owner finds it in his zone; his own yes is never weighed.
    assert f'data-confirmation-id="{card_id}"' in (await live_owner_client.get("/approvals")).text
    done = (await live_owner_client.post(f"/confirmations/{card_id}/approve")).text
    assert STATUS.format("executed") in done


async def test_a_yes_declined_says_why_to_the_adult_and_on_the_child_s_card(
    child_chat, live_adult_client, stored_notes
):
    card_id = await _waiting_note(child_chat)
    child_chat.use_model(FakeChatModel(weighing="decline: This note is not one to send now."))
    answer = (await live_adult_client.post(f"/confirmations/{card_id}/approve")).text
    assert STATUS.format("refused") in answer
    assert "This note is not one to send now." in answer
    assert await stored_notes() == []
    theirs = (await child_chat.client.get(f"/confirmations/{card_id}")).text
    assert STATUS.format("refused") in theirs
    assert "This note is not one to send now." in theirs


async def test_a_request_that_does_not_exist_reads_as_one_that_is_not_yours(live_adult_client):
    answer = await live_adult_client.get(f"/confirmations/{uuid.uuid4()}")
    assert answer.status_code == 200
    assert 'data-outcome="not_yours"' in answer.text


async def test_the_owner_s_card_of_a_yes_being_weighed_keeps_his_form(
    child_chat, live_adult_client, live_owner_client
):
    card_id = await _waiting_note(child_chat)
    child_chat.use_model(FakeChatModel(weighing=""))
    await live_adult_client.post(f"/confirmations/{card_id}/approve")
    theirs = (await live_adult_client.get(f"/confirmations/{card_id}")).text
    assert 'hx-trigger="every 3s"' in theirs
    his = (await live_owner_client.get(f"/confirmations/{card_id}")).text
    assert STATUS.format("weighing") in his
    assert 'data-action="confirm"' in his
    assert "hx-trigger" not in his
