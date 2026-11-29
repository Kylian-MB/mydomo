"""Voice prints follow the record of the person they are of (Task 27).

The voice keeps its own store (``voice_refs``) and claims nothing among the records' channel
references; the records' own paths move and delete its rows (``people.merge``, ``people.forget``:
``test_voice_meets_people``). What ``channels.voice.people`` keeps is the upkeep's pass of the
voice, which sweeps what is past its end."""

from datetime import timedelta

import pytest
from domo_core.channels.voice import people
from domo_core.channels.voice.models import VoiceRef
from domo_core.people import hooks
from domo_core.people.models import ChannelRef
from sqlalchemy import func, select
from voice_support import ALEX, NOW, learnt_voice, person


async def test_a_learnt_voice_is_in_the_voices_store_only(session):
    """The two stores are not one: the records' hooks know no voice, so a lookup there would read
    every learnt voice as nobody's (why joining them stays owed, ``channels.voice.people``)."""
    alex = await person(session)
    reference = (await learnt_voice(session, alex, ALEX)).reference
    owner = await session.scalar(select(VoiceRef.person_id).where(VoiceRef.reference == reference))
    assert owner == alex.id
    assert await hooks.person_of_ref(session, channel="voice", reference=reference) is None
    assert await session.scalar(select(func.count()).select_from(ChannelRef)) == 0


async def test_the_upkeep_pass_sweeps_at_each_round(session_factory, monkeypatch):
    swept: list[object] = []

    async def counted(session, now) -> int:
        swept.append(now)
        return 0

    monkeypatch.setattr(people, "sweep", counted)
    one_pass = people.voice_upkeep_pass(session_factory)
    for minutes in (0, 1, 61):
        await one_pass(NOW + timedelta(minutes=minutes))
    assert swept == [NOW + timedelta(minutes=minutes) for minutes in (0, 1, 61)]


async def test_a_failing_sweep_is_tried_again_at_the_next_round(session_factory, monkeypatch):
    """A sweep that fails raises to the upkeep, which logs it and makes the pass again."""
    calls: list[object] = []

    async def broken(session, now) -> int:
        calls.append(now)
        raise RuntimeError("the sweep failed")

    monkeypatch.setattr(people, "sweep", broken)
    one_pass = people.voice_upkeep_pass(session_factory)
    for minutes in (0, 1):
        with pytest.raises(RuntimeError):
            await one_pass(NOW + timedelta(minutes=minutes))
    assert calls == [NOW, NOW + timedelta(minutes=1)]
