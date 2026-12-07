"""After "forget me", a lock an owner set on someone stays with their emptied record, with the name
they had (decisions 0009 and 0018: a rule written on a person stays, with their name); a grant on
them goes with them. The assistant finds the lock again by that name."""

from datetime import UTC, datetime

from domo_core.access.grants import On, give, set_lock
from domo_core.access.models import AccessGrant, AccessLock
from domo_core.accounts.actors import actor_of
from domo_core.people import forget, owners_rules
from sqlalchemy import select

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


async def test_a_lock_on_someone_forgotten_keeps_their_name_and_a_grant_goes(session, add_person):
    alex = await add_person("Alex", "owner")
    tom = await add_person("Tom", "guest")
    lock = await set_lock(
        session, actor_of(alex), On("person", tom.id), "type", "household.invite", "not Tom"
    )
    grant = await give(
        session, actor_of(alex), On("person", tom.id), "type", "note.leave", "Tom may leave notes"
    )
    lock_id, grant_id = lock.id, grant.id
    await forget.forget(session, tom, by="domo", turn_of=None, now=NOW)
    kept = await session.scalar(
        select(AccessLock).where(AccessLock.id == lock_id).execution_options(populate_existing=True)
    )
    assert kept is not None and kept.ended_at is None
    assert (kept.person_id, kept.forgotten_name) == (tom.id, "Tom")
    gone = await session.scalar(select(AccessGrant.id).where(AccessGrant.id == grant_id))
    assert gone is None
    # Listed with that name among what an owner ruled for someone forgotten, and found by it.
    [listed] = [
        row
        for row in await forget.kept_after_forgetting(session, NOW)
        if row["rule"] == f"lock:{lock_id}"
    ]
    assert (listed["name"], listed["kind"], listed["said"]) == ("Tom", "lock", "not Tom")
    assert [row["rule"] for row in await forget.kept_for_the_name(session, "Tom", NOW)] == [
        f"lock:{lock_id}"
    ]
    # The owner's rules name him so too, his record being emptied.
    found = await owners_rules.find(session, f"lock:{lock_id}", NOW)
    assert found is not None and found.says["about"] == "Tom"


async def test_a_lock_ended_before_the_forgetting_keeps_no_name(session, add_person):
    alex = await add_person("Alex", "owner")
    tom = await add_person("Tom", "guest")
    lock = await set_lock(
        session, actor_of(alex), On("person", tom.id), "type", "household.invite", "not Tom"
    )
    lock.ended_at = NOW
    await session.flush()
    await forget.forget(session, tom, by="domo", turn_of=None, now=NOW)
    kept = await session.get(AccessLock, lock.id, populate_existing=True)
    assert kept is None or kept.forgotten_name is None
