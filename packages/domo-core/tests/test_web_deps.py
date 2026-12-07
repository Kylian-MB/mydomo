"""The dependencies the pages share: `current_person`, `require_owner` and `require_action`."""

from datetime import UTC, datetime, timedelta

import pytest
from domo_common.i18n import t
from domo_core.access.models import AccessLock
from domo_core.accounts.models import WebSession
from domo_core.accounts.sessions import SESSION_COOKIE, create_session
from domo_core.web.deps import get_clock
from sqlalchemy import select
from web_support import in_language, reads_in


def with_cookie(token: str) -> dict[str, str]:
    return {"cookie": f"{SESSION_COOKIE}={token}"}


async def test_a_visitor_without_a_session_is_sent_to_the_login(client):
    r = await client.get("/whoami")
    assert r.status_code == 303
    assert r.headers["location"] == "/login"


async def test_the_redirect_also_answers_unsafe_methods(client):
    r = await client.post("/whoami")
    assert r.status_code == 303
    assert r.headers["location"] == "/login"


@pytest.mark.parametrize("token", ["garbage", "x" * 4000, "../../etc/passwd"])
async def test_an_unknown_token_is_sent_to_the_login(client, owner_account, token):
    r = await client.get("/whoami", headers=with_cookie(token))
    assert r.status_code == 303
    assert r.headers["location"] == "/login"


async def test_an_expired_session_is_sent_to_the_login(client, session, owner_account):
    token = await create_session(session, owner_account.id, ttl=timedelta(seconds=-1))
    r = await client.get("/whoami", headers=with_cookie(token))
    assert r.status_code == 303
    assert r.headers["location"] == "/login"


async def test_a_valid_session_gives_the_person(client, session, owner_account):
    token = await create_session(session, owner_account.id, ttl=timedelta(days=1))
    r = await client.get("/whoami", headers=with_cookie(token))
    assert r.status_code == 200
    assert r.json() == {
        "id": str(owner_account.person_id),
        "name": "Owner",
        "role": "owner",
    }


async def test_a_removed_person_is_sent_to_the_login(client, session, add_person, add_account):
    member = await add_person("Member", "adult")
    account = await add_account(member, "member")
    token = await create_session(session, account.id, ttl=timedelta(days=1))
    assert (await client.get("/whoami", headers=with_cookie(token))).status_code == 200
    member.disabled_at = datetime.now(UTC)
    member.state = "gone"
    await session.flush()
    r = await client.get("/whoami", headers=with_cookie(token))
    assert r.status_code == 303
    assert r.headers["location"] == "/login"


async def test_the_session_is_checked_at_the_time_of_the_pages_clock(
    app, client, session, owner_account
):  # R36
    token = await create_session(session, owner_account.id, ttl=timedelta(days=1))
    later = datetime.now(UTC) + timedelta(days=2)
    app.dependency_overrides[get_clock] = lambda: lambda: later
    r = await client.get("/whoami", headers=with_cookie(token))
    assert r.status_code == 303
    assert r.headers["location"] == "/login"


async def test_using_a_session_records_that_it_was_seen(client, session, owner_account):
    token = await create_session(session, owner_account.id, ttl=timedelta(days=1))
    before = (await session.execute(select(WebSession.last_seen_at))).scalar_one()
    await client.get("/whoami", headers=with_cookie(token))
    after = (await session.execute(select(WebSession.last_seen_at))).scalar_one()
    assert after > before


# --- htmx requests ---------------------------------------------------------------------------


async def test_an_htmx_request_without_a_session_gets_401_and_a_redirect_header(client):
    r = await client.get("/whoami", headers={"HX-Request": "true"})
    assert r.status_code == 401
    assert r.headers["hx-redirect"] == "/login"
    assert "location" not in r.headers


async def test_an_htmx_post_is_answered_the_same_way(client):
    r = await client.post("/whoami", headers={"HX-Request": "true"})
    assert r.status_code == 401
    assert r.headers["hx-redirect"] == "/login"


async def test_a_request_that_only_looks_like_htmx_is_a_normal_one(client):
    r = await client.get("/whoami", headers={"HX-Request": "false"})
    assert r.status_code == 303
    assert "hx-redirect" not in r.headers


async def test_an_htmx_request_with_a_session_is_served(client, session, owner_account):
    token = await create_session(session, owner_account.id, ttl=timedelta(days=1))
    r = await client.get("/whoami", headers={"HX-Request": "true", **with_cookie(token)})
    assert r.status_code == 200


# --- require_owner ---------------------------------------------------------------------------


async def test_the_owner_passes_require_owner(client, session, owner_account):
    token = await create_session(session, owner_account.id, ttl=timedelta(days=1))
    r = await client.get("/owner-only", headers=with_cookie(token))
    assert r.status_code == 200


async def test_someone_who_is_not_the_owner_gets_403(client, session, add_person, add_account):
    member = await add_person("Member", "adult")
    account = await add_account(member, "member")
    token = await create_session(session, account.id, ttl=timedelta(days=1))
    r = await client.get("/owner-only", headers=with_cookie(token))
    assert r.status_code == 403
    assert "text/html" in r.headers["content-type"]
    assert t("error.forbidden.title", "en") in r.text
    await reads_in(session, member.id, "fr")
    french = await client.get("/owner-only", headers=with_cookie(token))
    assert in_language("fr", "error.forbidden.title") in french.text


async def test_require_owner_still_asks_visitors_to_log_in(client):
    r = await client.get("/owner-only")
    assert r.status_code == 303
    assert r.headers["location"] == "/login"


# --- require_action --------------------------------------------------------------------------


async def a_lock(session, setter, **fields) -> None:
    """A lock on inviting, set by ``setter`` (``person:<id>`` or ``domo``), written in the shared
    session (flushed)."""
    session.add(
        AccessLock(
            scope_kind="type",
            scope="household.invite",
            reason="a lock of the test",
            set_by=setter,
            **fields,
        )
    )
    await session.flush()


async def test_a_page_for_an_action_is_for_whoever_no_lock_keeps_from_it(
    client, session, owner_account, add_person, add_account
):
    adult = await add_person("Adult", "adult")
    child = await add_person("Child", "child")
    other = await add_person("Other", "child")
    tokens = {}
    for person, username in ((adult, "adult"), (child, "child"), (other, "other")):
        account = await add_account(person, username)
        tokens[username] = await create_session(session, account.id, ttl=timedelta(days=1))
    owner_token = await create_session(session, owner_account.id, ttl=timedelta(days=1))
    by_owner = f"person:{owner_account.person_id}"

    async def status(token: str) -> int:
        return (await client.get("/can-invite", headers=with_cookie(token))).status_code

    # The page reads what keeps the type from someone, not who would be asked (design of step 3,
    # ledger R47): with no lock, the page is open to every member of the household.
    assert [await status(owner_token), await status(tokens["adult"])] == [200, 200]
    assert [await status(tokens["child"]), await status(tokens["other"])] == [200, 200]

    # A lock on a person is theirs only; a lock on everyone the assistant set holds the others,
    # never the owner (ruling R21).
    await a_lock(session, by_owner, subject_kind="person", person_id=other.id)
    assert [await status(tokens["other"]), await status(tokens["child"])] == [403, 200]
    await a_lock(session, "domo", subject_kind="everyone")
    assert [await status(tokens["child"]), await status(tokens["adult"])] == [403, 403]
    assert await status(owner_token) == 200

    # The owner's own lock on himself holds him too: the page follows the same reading as the
    # tools a person is shown.
    await a_lock(session, by_owner, subject_kind="person", person_id=owner_account.person_id)
    assert await status(owner_token) == 403


async def test_a_page_for_an_action_still_asks_visitors_to_log_in(client):
    r = await client.get("/can-invite")
    assert r.status_code == 303
    assert r.headers["location"] == "/login"
