"""Where the voice meets the people of the house (the merge of "voice on a computer"): what the
voice learnt of someone follows their record, and who speaks is judged with the marks of the
records involved."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from domo_core.accounts.actors import actor_of as accounts_actor_of
from domo_core.accounts.models import Person
from domo_core.actions.catalog import DEFAULT_POLICY
from domo_core.actions.described import DescribedAction
from domo_core.channels.voice import prints
from domo_core.channels.voice.models import VoiceMoment, VoicePrint, VoiceRef
from domo_core.channels.voice.speaker import voice_speaker
from domo_core.channels.voice.thresholds import VISIT_GAP
from domo_core.people import forget, merge, records
from domo_core.people.directives import set_directive
from domo_core.policy.barrier import Allow, NeedsApproval
from domo_core.policy.decision import decide_now
from sqlalchemy import func, select, update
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


async def test_a_record_with_a_voice_reference_is_forgotten_not_erased(session, add_person):
    """Even a record that never had an access, should it hold a voice reference: erasing it says
    so (forgetting is the way, which takes the voice with it), and forgetting it deletes it."""
    await add_person("Alex", "owner")
    sam = a_record("Sam", state="known", standing="visiting", role="guest", first_access_at=None)
    session.add(sam)
    await session.flush()
    await _voice_of(session, sam, "v-sam")
    with pytest.raises(records.NotPossible, match="holds_a_voice"):
        await records.erase(session, sam, by="domo", reason=MERGE_WHY, turn_of=None, now=NOW)
    await forget.forget(session, sam, by="domo", turn_of=None, now=NOW)
    assert await _count(session, VoiceRef) == 0
    assert await _count(session, VoicePrint) == 0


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


async def test_what_is_learnt_during_a_merge_stays_with_the_record_kept(session, add_person):
    """Tom's voice reference is older than Sam's; Tom merged into Sam, then Sam heard at his page:
    what follows his voice is written on Sam's own reference, never on the one that came with
    the merge, so a split gives Tom back his prints as they were."""
    await add_person("Alex", "owner")
    tom, sam = a_record("Tom"), a_record("Sam")
    session.add_all([tom, sam])
    await session.flush()
    toms = await learnt_voice(session, tom, TOM, microphone=KITCHEN)
    await learnt_voice(session, sam, SAM, microphone=KITCHEN)
    trace = await _merge(session, sam, tom)
    assert await _learn(session, sam, SAM, NOW + timedelta(minutes=1)) == "updated"
    await merge.split(session, trace, by="domo", reason=MERGE_WHY, turn_of=None, now=NOW)
    kept = list(await session.scalars(select(VoicePrint).where(VoicePrint.ref_id == toms.id)))
    assert {row.kind for row in kept} == {"base", "recent"}
    for row in kept:
        assert list(row.vector) == pytest.approx(TOM, abs=1e-6)
        assert row.utterances == 5


async def test_one_sentence_on_a_record_that_absorbed_a_voice_makes_no_base_of_it(
    session, add_person
):
    """Tom, whose voice was learnt on the kitchen microphone, merged into Sam by mistake; Sam has
    no voice of his own there. Tom speaks at the kitchen tablet signed in as Sam: his voice reads
    "for" the base that came with the merge, yet one sentence learns no base on Sam's own
    reference (only a candidate: the ladder is still to climb). After the split, nothing of
    Tom's voice reads as Sam's."""
    await add_person("Alex", "owner")
    tom, sam = a_record("Tom"), a_record("Sam")
    session.add_all([tom, sam])
    await session.flush()
    await learnt_voice(session, tom, TOM, microphone=KITCHEN)
    trace = await _merge(session, sam, tom)
    assert await _learn(session, sam, TOM, NOW + timedelta(minutes=1)) == "candidate"
    own = await prints._own_ref(session, sam.id)  # pyright: ignore[reportPrivateUsage]
    assert own is not None
    kinds = set(await session.scalars(select(VoicePrint.kind).where(VoicePrint.ref_id == own.id)))
    assert kinds == {"candidate"}
    await merge.split(session, trace, by="domo", reason=MERGE_WHY, turn_of=None, now=NOW)
    assert (await _read(session, sam, TOM, NOW + timedelta(minutes=2))).weighs != "for"
    assert (await _read(session, tom, TOM, NOW + timedelta(minutes=2))).weighs == "for"


async def test_a_voice_merged_into_someone_who_becomes_the_owner_goes_back_to_its_record(
    session, add_person
):
    """Tom merged into Dana by mistake: his voice moved with everything else. Then Alex hands the
    house to Dana: Tom's voice goes back to Tom's record, so at Dana's page it names Tom, never
    the owner, and nothing of it is learnt as hers. A split later gives Tom his voice as it was."""
    from domo_core.accounts.models import Account
    from domo_core.household.service import transfer_ownership

    alex = await add_person("Alex", "owner")
    tom, dana = a_record("Tom"), a_record("Dana")
    session.add_all([tom, dana])
    await session.flush()
    session.add(Account(person_id=dana.id, username="dana", password_hash="hash"))
    toms = await learnt_voice(session, tom, TOM, microphone=KITCHEN)
    trace = await _merge(session, dana, tom)
    assert await session.scalar(select(VoiceRef.person_id).where(VoiceRef.id == toms.id)) == dana.id
    await transfer_ownership(session, old_owner=alex, new_owner=dana, now=NOW)
    assert await session.scalar(select(VoiceRef.person_id).where(VoiceRef.id == toms.id)) == tom.id
    for speaker, learning in await _three_sentences_on_two_visits(session, dana, TOM):
        assert speaker.person_id == tom.id
        assert learning == "nothing"
    assert await _prints_of(session, dana) == 0
    await merge.split(session, trace, by="domo", reason=MERGE_WHY, turn_of=None, now=NOW)
    assert await session.scalar(select(VoiceRef.person_id).where(VoiceRef.id == toms.id)) == tom.id
    assert (await _read(session, tom, TOM, NOW)).weighs == "for"


async def test_on_a_tie_the_owner_is_never_the_one_named(session, add_person):
    """Two known voices exactly as near (twins: Alex's and Tom's prints alike): the nearest
    other is named in a set order, and never the owner over another person."""
    alex = await add_person("Alex", "owner")
    tom, dana = a_record("Tom"), a_record("Dana")
    session.add_all([tom, dana])
    await session.flush()
    # Whichever was learnt first, and whatever order the rows come back in.
    await learnt_voice(session, tom, TOM, microphone=KITCHEN)
    await learnt_voice(session, alex, TOM, microphone=KITCHEN)
    assert (await _read(session, dana, TOM, NOW)).best_other == tom.id
    # The rows of Tom's prints written again: they now come back after Alex's.
    await session.execute(
        update(VoicePrint)
        .where(VoicePrint.ref_id.in_(select(VoiceRef.id).where(VoiceRef.person_id == tom.id)))
        .values(utterances=VoicePrint.utterances + 1)
    )
    assert (await _read(session, dana, TOM, NOW)).best_other == tom.id


async def _heard_at(session: Any, page: Person, vector: tuple[float, ...], at: datetime) -> Any:
    """A sentence of ``vector`` at ``page``'s signed-in page, as the session takes it: who
    probably speaks, from the reading; learnt from as the page's person only when that is who
    the reading names (``session._keep_the_voice``'s ``sure``). The speaker and the learning."""
    reading = await _read(session, page, vector, at)
    speaker = voice_speaker(
        page_person=page,
        reading=reading,
        print_=print_of(vector),
        microphone=KITCHEN,
        signed_in_at=NOW,
        proofs=(),
        now=at,
    )
    learning = await prints.learn(
        session,
        person_id=page.id,
        microphone=KITCHEN,
        print_=print_of(vector),
        thresholds=THRESHOLDS,
        sure_otherwise=speaker.person_id == page.id,
        visit_at=at,
        now=at,
    )
    return speaker, learning


async def _prints_of(session: Any, who: Person) -> int:
    found = await session.scalar(
        select(func.count())
        .select_from(VoicePrint)
        .join(VoiceRef, VoiceRef.id == VoicePrint.ref_id)
        .where(VoiceRef.person_id == who.id)
    )
    return int(found or 0)


async def _three_sentences_on_two_visits(
    session: Any, page: Person, vector: tuple[float, ...]
) -> list[Any]:
    at = (NOW, NOW + timedelta(minutes=1), NOW + VISIT_GAP + timedelta(minutes=2))
    return [await _heard_at(session, page, vector, when) for when in at]


async def test_a_voice_wrongly_merged_into_an_owner_with_no_voice_is_never_his(session, add_person):
    """Tom, whose voice was learnt, merged into Alex by mistake, Alex's own voice not learnt: at
    Alex's signed-in page, Tom's voice still names Tom (merged, so nobody of the house: never
    Alex), and nothing of it is learnt as Alex's, sentence after sentence, visit after visit; at
    Dana's page it is Tom's too."""
    alex = await add_person("Alex", "owner")
    tom, dana = a_record("Tom"), a_record("Dana")
    session.add_all([tom, dana])
    await session.flush()
    await learnt_voice(session, tom, TOM, microphone=KITCHEN)
    await _merge(session, alex, tom)
    for speaker, learning in await _three_sentences_on_two_visits(session, alex, TOM):
        assert speaker.person_id == tom.id
        assert learning == "nothing"
    assert await _prints_of(session, alex) == 0
    assert (await _read(session, dana, TOM, NOW)).best_other == tom.id


async def test_a_voice_wrongly_merged_into_the_owner_never_reads_as_his(session, add_person):
    """The same with Alex's voice learnt: Tom's prints stay Tom's, at Alex's page too; nothing
    of Tom's voice is learnt as Alex's; a split leaves them Tom's."""
    alex = await add_person("Alex", "owner")
    tom = a_record("Tom")
    session.add(tom)
    await session.flush()
    await learnt_voice(session, tom, TOM, microphone=KITCHEN)
    await learnt_voice(session, alex, ALEX, microphone=KITCHEN)
    trace = await _merge(session, alex, tom)
    for speaker, learning in await _three_sentences_on_two_visits(session, alex, TOM):
        assert speaker.person_id == tom.id
        assert learning == "nothing"
    await merge.split(session, trace, by="domo", reason=MERGE_WHY, turn_of=None, now=NOW)
    assert (await _read(session, tom, TOM, NOW)).weighs == "for"


async def test_the_owners_second_record_merged_into_him_keeps_its_voice_to_itself(
    session, add_person
):
    """A second record of Alex, whose voice was learnt there, rightly merged into Alex: the data
    cannot tell it from the wrong merge above, so its voice still names that record (nobody of
    the house), never Alex, and nothing is learnt as his. The known cost: an owner with no voice
    learnt of his own is heard as nobody known at the voice until he proves who he is otherwise,
    or a split; giving that voice back to him would be a decision of his (owed, not built)."""
    alex = await add_person("Alex", "owner")
    second = a_record("Alex")
    session.add(second)
    await session.flush()
    await learnt_voice(session, second, ALEX, microphone=KITCHEN)
    await _merge(session, alex, second)
    for speaker, learning in await _three_sentences_on_two_visits(session, alex, ALEX):
        assert speaker.person_id == second.id
        assert learning == "nothing"
    assert await _prints_of(session, alex) == 0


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
