"""A guest and the assistant's own word (restored by behaviour from ``test_notes_of_domo.py`` on
``main``).

On ``main`` a guest could leave no note at all (the guest's role table), so a note "from me" in a
guest's turn was always refused. Under natural access a guest is offered the note tools, and a
note in the assistant's name is held back by what holds him back (B17): a lock on his notes
stops it in a guest's turn too, and nothing is left."""

from chat_support import ChatPilot
from domo_core.notes.models import Note
from sqlalchemy import select

FROM_ME = {"from": "me"}


async def test_a_lock_on_him_leaves_no_note_in_his_name_from_a_guest_s_turn(
    owner_chat: ChatPilot, guest_chat: ChatPilot, session_factory, lock_access
):
    await lock_access("note.leave", subject="assistant")
    reply = await guest_chat.say_with_tool(
        "note_leave",
        {"recipient": owner_chat.person.display_name, "text": "Hi", **FROM_ME},
        judge="do",
    )
    assert reply.actions == [{"tool": "note_leave", "status": "refused", "reason": "not_allowed"}]
    async with session_factory() as reader:
        assert list(await reader.scalars(select(Note))) == []


async def test_a_guest_s_note_in_his_name_goes_to_the_judge(
    owner_chat: ChatPilot, guest_chat: ChatPilot, session_factory
):
    # Review W8: a note in the assistant's name is his word; a guest's natural access to notes
    # does not give it. The judge reads it: his do_not leaves nothing.
    reply = await guest_chat.say_with_tool(
        "note_leave",
        {"recipient": owner_chat.person.display_name, "text": "Hi", **FROM_ME},
        judge="do_not",
    )
    assert reply.actions[0]["status"] == "refused", reply.actions
    async with session_factory() as reader:
        assert list(await reader.scalars(select(Note))) == []
