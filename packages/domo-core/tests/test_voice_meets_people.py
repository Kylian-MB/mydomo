"""Where the voice meets the people of the house (the merge of "voice on a computer"): what the
voice learnt of someone follows their record, and who speaks is judged with the marks of the
records involved."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from domo_core.accounts.actors import actor_of as accounts_actor_of
from domo_core.accounts.models import Person
from domo_core.channels.voice import prints
from domo_core.channels.voice.models import VoiceMoment, VoicePrint, VoiceRef
from domo_core.channels.voice.thresholds import VISIT_GAP
from domo_core.people import forget, merge, records
from domo_core.people.directives import set_directive
from domo_core.policy.actions import DescribedAction
from domo_core.policy.barrier import Allow, NeedsApproval
from domo_core.policy.catalog import DEFAULT_POLICY
from domo_core.policy.decision import decide_now
from sqlalchemy import func, select
from voice_support import ALEX, DANA, SAM, THRESHOLDS, TOM, learnt_voice, print_of, with_cosine

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
MERGE_WHY = "Alex said Sam and Tom are one person"


def a_record(name: str, **columns: Any) -> Person:
    """Someone who lives here and has an access, with no account."""
    values: dict[str, Any] = {
        "role": "adult",
        "state": "has_access",
        "standing": "lives_here",
        "first_access_at": NOW - timedelta(days=3),
    } | columns
    return Person(display_name=name, **values)


async def _voice_of(session: Any, person: Person, reference: str) -> VoiceRef:
    """A voice learnt for ``person``: its reference, a print, and a moment reserved for them."""
    ref = VoiceRef(reference=reference, person_id=person.id)
    session.add(ref)
    await session.flush()
    session.add(
        VoicePrint(ref_id=ref.id, microphone="mic", kind="base", model="m", vector=[0.1, 0.2])
    )
    session.add(
        VoiceMoment(
            person_id=person.id,
            microphone="mic",
            purpose="phrase_agree",
            expires_at=NOW + timedelta(minutes=5),
        )
    )
    await session.flush()
    return ref


async def _count(session: Any, model: Any) -> int:
    return await session.scalar(select(func.count()).select_from(model)) or 0


async def test_a_forgotten_person_leaves_no_voice_behind(session, add_person):
    await add_person("Alex", "owner")
    dana = a_record("Dana")
    session.add(dana)
    await session.flush()
    await _voice_of(session, dana, "v-dana")
    await forget.forget(session, dana, by="domo", turn_of=None, now=NOW)
    assert await _count(session, VoiceRef) == 0
    assert await _count(session, VoicePrint) == 0
    assert await _count(session, VoiceMoment) == 0


async def test_a_refused_person_forgotten_leaves_no_voice_either(session, add_person):
    """The owner's refusal stays with its description to know them again, never with their
    voice: kept minimum or not, the voice goes (decision 12, "description only")."""
    alex = await add_person("Alex", "owner")
    dana = a_record("Dana")
    session.add(dana)
    await session.flush()
    await _voice_of(session, dana, "v-dana")
    await set_directive(
        session,
        kind="refuse",
        person=dana,
        description=None,
        except_words=None,
        until=None,
        owner=alex,
        now=NOW,
    )
    await forget.forget(session, dana, by=f"person:{alex.id}", turn_of=alex.id, now=NOW)
    assert await _count(session, VoiceRef) == 0
    assert await _count(session, VoicePrint) == 0
    assert await _count(session, VoiceMoment) == 0


async def test_a_record_merged_into_a_forgotten_one_leaves_no_voice_either(session, add_person):
    await add_person("Alex", "owner")
    tom, sam = a_record("Tom"), a_record("Sam", state="known", standing="visiting", role="guest")
    session.add_all([tom, sam])
    await session.flush()
    await _voice_of(session, sam, "v-sam")
    await merge.merge(
        session, kept=tom, absorbed=sam, by="domo", reason=MERGE_WHY, turn_of=None, now=NOW
    )
    # The voice follows the record kept...
    moved = await session.scalar(select(VoiceRef.person_id).where(VoiceRef.reference == "v-sam"))
    assert moved == tom.id
    # ...and goes with it.
    await forget.forget(session, tom, by="domo", turn_of=None, now=NOW)
    assert await _count(session, VoiceRef) == 0
    assert await _count(session, VoicePrint) == 0


async def test_the_owner_keeps_his_voice_since_he_is_never_forgotten(session, add_person):
    alex = await add_person("Alex", "owner")
    await _voice_of(session, alex, "v-alex")
    with pytest.raises(records.NotPossible):
        await forget.forget(session, alex, by="domo", turn_of=None, now=NOW)
    assert await _count(session, VoicePrint) == 1


async def test_a_merge_into_the_owner_never_gives_him_the_other_persons_voice(session, add_person):
    """Tom merged into Alex, the owner, by mistake: Tom's voice stays on Tom's record (merged, so
    nobody known to the voice) and never reads as Alex's; a split gives Tom back his voice."""
    alex = await add_person("Alex", "owner")
    tom = a_record("Tom")
    session.add(tom)
    await session.flush()
    await _voice_of(session, tom, "v-tom")
    trace = await merge.merge(
        session, kept=alex, absorbed=tom, by="domo", reason=MERGE_WHY, turn_of=None, now=NOW
    )
    assert trace.kept_id == alex.id
    on = await session.scalar(select(VoiceRef.person_id).where(VoiceRef.reference == "v-tom"))
    assert on == tom.id
    moments = set(await session.scalars(select(VoiceMoment.person_id)))
    assert moments == {tom.id}
    assert await _count(session, VoicePrint) == 1
    await merge.split(session, trace, by="domo", reason=MERGE_WHY, turn_of=None, now=NOW)
    back = await session.scalar(select(VoiceRef.person_id).where(VoiceRef.reference == "v-tom"))
    assert back == tom.id
    assert await _count(session, VoicePrint) == 1


async def test_a_split_gives_a_moved_voice_back(session, add_person):
    """Between two records that are not the owner's, the voice moves with the merge, and a split
    puts it back on the record it came from, prints and moment with it."""
    await add_person("Alex", "owner")
    sam, tom = a_record("Sam"), a_record("Tom")
    session.add_all([sam, tom])
    await session.flush()
    await _voice_of(session, tom, "v-tom")
    trace = await merge.merge(
        session, kept=sam, absorbed=tom, by="domo", reason=MERGE_WHY, turn_of=None, now=NOW
    )
    on = await session.scalar(select(VoiceRef.person_id).where(VoiceRef.reference == "v-tom"))
    assert on == sam.id
    assert set(await session.scalars(select(VoiceMoment.person_id))) == {sam.id}
    await merge.split(session, trace, by="domo", reason=MERGE_WHY, turn_of=None, now=NOW)
    back = await session.scalar(select(VoiceRef.person_id).where(VoiceRef.reference == "v-tom"))
    assert back == tom.id
    assert set(await session.scalars(select(VoiceMoment.person_id))) == {tom.id}
    assert await _count(session, VoicePrint) == 1


async def test_a_record_that_holds_a_voice_is_never_erased(session, add_person):
    """Erasing deletes no voice: a voice is learnt only for someone who had an access, and a
    record that absorbed one keeps that access in its past (``first_access_at``), so neither may
    be erased; the voice is never left on an emptied row."""
    await add_person("Alex", "owner")
    tom = a_record("Tom")
    sam = a_record("Sam", state="known", standing="visiting", role="guest", first_access_at=None)
    session.add_all([tom, sam])
    await session.flush()
    await _voice_of(session, tom, "v-tom")
    with pytest.raises(records.NotPossible, match="has_been_here"):
        await records.erase(session, tom, by="domo", reason=MERGE_WHY, turn_of=None, now=NOW)
    await merge.merge(
        session, kept=sam, absorbed=tom, by="domo", reason=MERGE_WHY, turn_of=None, now=NOW
    )
    with pytest.raises(records.NotPossible, match="has_been_here"):
        await records.erase(session, sam, by="domo", reason=MERGE_WHY, turn_of=None, now=NOW)
    on = await session.scalar(select(VoiceRef.person_id).where(VoiceRef.reference == "v-tom"))
    assert on == sam.id
    assert await _count(session, VoicePrint) == 1


# --- the prints a merge leaves behind ------------------------------------------------------------

KITCHEN = "kitchen"


async def _learn(session: Any, who: Person, vector: tuple[float, ...], at: datetime) -> str:
    return await prints.learn(
        session,
        person_id=who.id,
        microphone=KITCHEN,
        print_=print_of(vector),
        thresholds=THRESHOLDS,
        sure_otherwise=True,
        visit_at=at,
        now=at,
    )


async def _read(session: Any, who: Person, vector: tuple[float, ...], at: datetime) -> Any:
    return await prints.read_voice(
        session,
        person_id=who.id,
        microphone=KITCHEN,
        print_=print_of(vector),
        thresholds=THRESHOLDS,
        now=at,
    )


async def _merge(session: Any, kept: Person, absorbed: Person) -> Any:
    return await merge.merge(
        session, kept=kept, absorbed=absorbed, by="domo", reason=MERGE_WHY, turn_of=None, now=NOW
    )


async def test_after_a_merge_the_unlike_sentences_count_on_one_candidate(session, add_person):
    """Tom merged into Sam (one person, two records): Sam's record holds two references, each with
    a candidate on the kitchen microphone. The unlike sentences always count on the same one (the
    person's reference), so two in a row restart it, as for anyone."""
    await add_person("Alex", "owner")
    sam, tom = a_record("Sam"), a_record("Tom")
    session.add_all([sam, tom])
    await session.flush()
    assert await _learn(session, tom, SAM, NOW) == "candidate"
    assert await _learn(session, sam, SAM, NOW) == "candidate"
    await _merge(session, sam, tom)
    refs = list(await session.scalars(select(VoiceRef).where(VoiceRef.person_id == sam.id)))
    assert len(refs) == 2
    unlike = with_cosine(SAM, 0.35, DANA)
    for minutes in (1, 2):
        assert await _learn(session, sam, unlike, NOW + timedelta(minutes=minutes)) == "candidate"
    theirs = await prints.reference_for(
        session, person_id=sam.id, print_=print_of(SAM), microphone=KITCHEN, now=NOW
    )
    candidates = {
        reference: row
        for row, reference in (
            await session.execute(
                select(VoicePrint, VoiceRef.reference)
                .join(VoiceRef, VoiceRef.id == VoicePrint.ref_id)
                .where(VoiceRef.person_id == sam.id, VoicePrint.kind == "candidate")
            )
        ).all()
    }
    restarted = candidates.pop(theirs)
    assert list(restarted.vector) == pytest.approx(unlike, abs=1e-6)
    assert (restarted.utterances, restarted.misses) == (1, 0)
    [left] = candidates.values()
    assert (tuple(left.vector), left.misses) == (SAM, 0)


async def test_a_voice_wrongly_merged_into_the_owner_never_reads_as_his(session, add_person):
    """Tom merged into Alex by mistake: Tom's prints stay on Tom's record and never read as
    Alex's own; set aside for Alex, they are still Tom's for anyone else; a split leaves them
    Tom's."""
    alex = await add_person("Alex", "owner")
    tom, dana = a_record("Tom"), a_record("Dana")
    session.add_all([tom, dana])
    await session.flush()
    await learnt_voice(session, tom, TOM, microphone=KITCHEN)
    await learnt_voice(session, alex, ALEX, microphone=KITCHEN)
    trace = await _merge(session, alex, tom)
    heard = await _read(session, alex, TOM, NOW)
    assert (heard.weighs, heard.degree) == ("unknown", 0.0)
    assert heard.best_other is None
    assert (await _read(session, dana, TOM, NOW)).best_other == tom.id
    # Heard at Alex's page as if it were him: nothing of it is learnt as his.
    assert await _learn(session, alex, TOM, NOW) == "nothing"
    await merge.split(session, trace, by="domo", reason=MERGE_WHY, turn_of=None, now=NOW)
    assert (await _read(session, tom, TOM, NOW)).weighs == "for"


async def test_the_owners_voice_is_learnt_again_after_his_second_record_is_merged(
    session, add_person
):
    """A second record of Alex, whose voice was learnt there, merged into Alex: its prints stay
    on it (never read as Alex's), and no longer stand in the way of learning Alex's own voice
    again at that microphone. A split makes them another known person's again."""
    alex = await add_person("Alex", "owner")
    second = a_record("Alex")
    session.add(second)
    await session.flush()
    await learnt_voice(session, second, ALEX, microphone=KITCHEN)
    trace = await _merge(session, alex, second)
    # Never read as his: his own voice is not learnt yet.
    assert (await _read(session, alex, ALEX, NOW)).learnt is False
    later = NOW
    found = await _learn(session, alex, ALEX, later)
    assert found == "candidate"
    while found == "candidate":
        later += VISIT_GAP
        found = await _learn(session, alex, ALEX, later)
    assert found == "learnt"
    assert await _learn(session, alex, ALEX, later + timedelta(minutes=1)) == "updated"
    assert (await _read(session, alex, ALEX, later)).weighs == "for"
    # Split: the other record is someone known again, and its prints count as theirs.
    await merge.split(session, trace, by="domo", reason=MERGE_WHY, turn_of=None, now=later)
    on = await session.scalars(
        select(VoiceRef.person_id).join(VoicePrint, VoicePrint.ref_id == VoiceRef.id).distinct()
    )
    assert set(on) == {alex.id, second.id}
    assert (await _read(session, alex, ALEX, later)).best_other == second.id
    assert await _learn(session, alex, ALEX, later + VISIT_GAP) == "nothing"


# --- someone heard at another person's page --------------------------------------------------


KEY_ADD = DescribedAction("core", "key.add", None, "permissions", "household")


async def test_at_a_childs_page_the_childs_side_is_read_with_the_child_mark(session, add_person):
    """Dana, an adult, heard unsure at the page of Paul, a record marked as a child though his
    role is an adult's: Paul's side of the decision is his record's, child mark included, so an
    adult's agreement is asked as for Paul himself."""
    await add_person("Alex", "owner")
    dana = a_record("Dana")
    paul = a_record("Paul", is_child=True)
    session.add_all([dana, paul])
    await session.flush()
    as_paul = await decide_now(
        session,
        replace(accounts_actor_of(paul), standing="unsure"),
        KEY_ADD,
        DEFAULT_POLICY,
        NOW,
    )
    assert isinstance(as_paul, NeedsApproval) and as_paul.approver == "adult"
    alone = await decide_now(
        session,
        replace(accounts_actor_of(dana), standing="unsure"),
        KEY_ADD,
        DEFAULT_POLICY,
        NOW,
    )
    assert isinstance(alone, Allow)
    at_pauls_page = await decide_now(
        session,
        replace(accounts_actor_of(dana), standing="unsure", page_person_id=paul.id),
        KEY_ADD,
        DEFAULT_POLICY,
        NOW,
    )
    assert isinstance(at_pauls_page, NeedsApproval) and at_pauls_page.approver == "adult"
    assert at_pauls_page.judge_identity
