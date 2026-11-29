"""The opening of a link the owner's "nobody new" stops is judged (« Domo juge à l'ouverture »).

Alex says "nobody new, except the family" after Dana invited her sister Sam. When Sam opens her
link, the assistant weighs ONE small question, on Alex's keys and the task ``judge``, in a few
seconds at most: does Alex's exception, in his own words, cover Sam, from what the house wrote?
"covered" lets her in (the form, then her joining); anything else, or a model that is slow,
silent, failing, absent or over its limit, is the page of a link that cannot be used, as before.
One judgement per link (per making or giving again of it), never per opening; the form's
submission reads the verdict and never judges. Alex is told once per link, and at once.

The page's tests use the ``app`` fixture (the shared rolled-back session) with the test clock;
the test of two pages opened at once uses separate sessions (``session_factory``).
"""

import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import anyio
import pytest
from domo_common.i18n import t
from domo_core.accounts.models import Account, Person
from domo_core.accounts.throttle import MAX_FAILED_ATTEMPTS
from domo_core.household import opening
from domo_core.household import routes as household_routes
from domo_core.household.models import Invitation
from domo_core.household.service import (
    cancel_invitation,
    create_invitation,
    give_link_again,
    nobody_new_since,
)
from domo_core.llm.models import Provider, ProviderModel, new_provider_id
from domo_core.llm.spending_models import ModelCall, SpendingLimit
from domo_core.llm.types import ChatChunk, ChatUsage, ModelCallError, ToolCall
from domo_core.people.acts import note_act, owed_rows
from domo_core.people.directives import set_directive
from domo_core.people.models import OwnerDirective, PersonAct, PersonLink
from domo_core.prompts import exception_at_opening_prompt
from domo_core.web.deps import get_clock, get_gatekeeper
from fakes import FakeChatModel
from sqlalchemy import func, select, text

PASSWORD = "a long password 1234"
PILOT_MODELS = ("example-haiku-1", "example-sonnet-1", "example-opus-1")
# The code's bound, read before any test gives the question its room.
CODE_SECONDS = opening.OPENING_SECONDS


@pytest.fixture
def app(app, clock):
    """The ``app`` fixture, reading the time from the test clock."""
    app.dependency_overrides[get_clock] = lambda: clock
    return app


@pytest.fixture(autouse=True)
def room_to_answer(monkeypatch):
    """A shared machine stalls for seconds at times: the question has room here, but in the
    tests of its bound, which set their own."""
    monkeypatch.setattr(opening, "OPENING_SECONDS", 120.0)


@pytest.fixture
def woken(monkeypatch) -> list[uuid.UUID]:
    """Whom the page told the core news were kept for, now (``household.routes.news_kept``)."""
    seen: list[uuid.UUID] = []
    monkeypatch.setattr(household_routes, "news_kept", lambda _app, whom: seen.append(whom))
    return seen


@dataclass
class House:
    alex: Person
    dana: Person
    invitation: Invitation
    token: str
    directive: OwnerDirective
    key: Provider | None

    def __post_init__(self) -> None:
        # Read now: a page that rolls back after a refused form leaves these rows expired.
        self.alex_id = self.alex.id
        self.dana_id = self.dana.id
        self.invitation_id = self.invitation.id
        self.directive_id = self.directive.id
        self.person_id = self.invitation.person_id
        self.token_hash = self.invitation.token_hash


async def add_key(session, giver: Person) -> Provider:
    """A key of ``giver``'s, listing the pilot's models (``example-sonnet-1`` is ``medium``)."""
    provider_id = new_provider_id()
    key = Provider(
        id=provider_id,
        kind="openai_compatible",
        base_url="https://llm.example.com/v1",
        secret_ref=f"provider:{provider_id}:api_key",
        given_by=giver.id,
        is_general=True,
    )
    session.add(key)
    await session.flush()
    session.add_all(ProviderModel(provider_id=provider_id, model_id=m) for m in PILOT_MODELS)
    await session.flush()
    return key


async def a_house(
    session,
    now: datetime,
    *,
    sister: bool = True,
    except_words: str | None = "the family",
    with_key: bool = True,
    first_access: bool = False,
    child: bool = False,
) -> House:
    """Alex (the owner, with a key and an account), Dana (an adult), and the link Dana made
    yesterday for Sam: for Sam's record, which says she is Dana's sister (``sister``), or for
    someone the house keeps nothing of. Alex said an hour ago "nobody new" with ``except_words``.
    Committed (on the shared session, a savepoint)."""
    alex = Person(display_name="Alex", role="owner")
    dana = Person(display_name="Dana", role="adult")
    session.add_all([alex, dana])
    await session.flush()
    session.add(Account(person_id=alex.id, username="alex", password_hash="hash"))
    record = None
    if sister or first_access:
        record = Person(
            display_name="Sam",
            role="guest",
            state="known",
            origin="domo",
            origin_reason="Dana said her sister comes on Saturday",
            first_access_at=now - timedelta(days=30) if first_access else None,
            is_child=child,
        )
        session.add(record)
        await session.flush()
        session.add(
            PersonLink(from_id=record.id, to_id=dana.id, relation="sister of", said_by_id=dana.id)
        )
    await session.flush()
    invitation, token = await create_invitation(
        session,
        display_name="Sam",
        role="guest",
        guest_days=3,
        created_by=dana.id,
        now=now - timedelta(days=1),
        record=record,
    )
    directive = await set_directive(
        session,
        kind="no_new_people",
        person=None,
        description="nobody new for now",
        except_words=except_words,
        until=None,
        owner=alex,
        now=now - timedelta(hours=1),
    )
    key = await add_key(session, alex) if with_key else None
    await session.commit()
    return House(alex, dana, invitation, token, directive, key)


async def acts_of(session, invitation_id: uuid.UUID, act: str) -> list[PersonAct]:
    return list(
        await session.scalars(
            select(PersonAct)
            .where(PersonAct.invitation_id == invitation_id, PersonAct.act == act)
            .order_by(PersonAct.at, PersonAct.id)
        )
    )


def opening_calls(model: FakeChatModel) -> list[Any]:
    return [call for call in model.calls if call.system == exception_at_opening_prompt()]


def given_to(call: Any) -> dict[str, Any]:
    return json.loads(call.messages[0].content)


# --- the sister's case ---------------------------------------------------------------------------


async def test_the_sister_is_let_in_on_the_owners_exception_and_he_is_told_at_once(
    client, session, clock, use_model, woken
):
    house = await a_house(session, clock())
    model = FakeChatModel(["covered"], judge=None)
    use_model(model)
    page = await client.get(f"/invite/{house.token}")
    assert page.status_code == 200
    # One question, on Alex's words and what the house wrote of Sam.
    [call] = opening_calls(model)
    assert (call.max_output_tokens, call.think, call.tools) == (8, False, ())
    case = given_to(call)
    assert case["owner_rules"] == [{"said": "nobody new for now", "except": "the family"}]
    assert case["invitation"] == {
        "name": "Sam",
        "role": "guest",
        "days": 3,
        "asked_by": {"name": "Dana", "role": "adult"},
        "assistant_reasons": [],
    }
    assert case["record"] == {
        "name": "Sam",
        "child": False,
        "assistant_reason": "Dana said her sister comes on Saturday",
    }
    assert case["links"] == [
        {"from": "Sam", "relation": "sister of", "to": "Dana", "said_by": "Dana", "stands": False}
    ]
    # An act says under which of his words she was let in; he is told, and woken now.
    [used] = await acts_of(session, house.invitation_id, "exception_used")
    assert (used.directive_id, used.by, used.owed_to_owner) == (house.directive_id, "domo", True)
    assert len(await acts_of(session, house.invitation_id, "exception_weighed")) == 1
    assert await acts_of(session, house.invitation_id, "joining_stopped") == []
    assert woken == [house.alex_id]
    # The form's submission reads the verdict: she joins, and nothing more is asked.
    joined = await client.post(
        f"/invite/{house.token}", data={"username": "sam", "password": PASSWORD}
    )
    assert joined.status_code == 303
    assert len(opening_calls(model)) == 1
    account = await session.scalar(select(Account).where(Account.username == "sam"))
    assert account is not None
    # What Alex is told: who, under which words, and that she came in (he may take it back).
    [row] = [row for row in await owed_rows(session) if row["act"] == "exception_used"]
    assert (row["person"], row["except"], row["joined"]) == ("Sam", ["the family"], True)


async def test_someone_the_house_keeps_nothing_of_stays_stopped_and_the_owner_is_told_once(
    client, session, clock, use_model, woken
):
    # Dana invited "Sam": no record, no reason. Nothing says she is family.
    house = await a_house(session, clock(), sister=False)
    model = FakeChatModel(["not_covered"], judge=None)
    use_model(model)
    first = await client.get(f"/invite/{house.token}")
    assert first.status_code == 410
    [call] = opening_calls(model)
    case = given_to(call)
    assert (case["record"], case["links"], case["invitation"]["assistant_reasons"]) == (
        None,
        [],
        [],
    )
    [stopped] = await acts_of(session, house.invitation_id, "joining_stopped")
    assert stopped.owed_to_owner
    assert woken == [house.alex_id]
    # Opened again: the verdict kept, no second question, Alex not told twice.
    again = await client.get(f"/invite/{house.token}")
    assert again.status_code == 410
    assert len(opening_calls(model)) == 1
    assert len(await acts_of(session, house.invitation_id, "joining_stopped")) == 1
    assert woken == [house.alex_id]
    # Nor does the form, which never judges.
    posted = await client.post(
        f"/invite/{house.token}", data={"username": "sam", "password": PASSWORD}
    )
    assert posted.status_code == 410
    assert len(opening_calls(model)) == 1
    assert await acts_of(session, house.invitation_id, "exception_used") == []


async def test_a_second_opening_of_a_link_let_in_asks_nothing_more(
    client, session, clock, use_model, woken
):
    house = await a_house(session, clock())
    model = FakeChatModel(["covered"], judge=None)
    use_model(model)
    assert (await client.get(f"/invite/{house.token}")).status_code == 200
    clock.advance(timedelta(hours=2))
    assert (await client.get(f"/invite/{house.token}")).status_code == 200
    assert len(opening_calls(model)) == 1
    assert len(await acts_of(session, house.invitation_id, "exception_used")) == 1
    assert woken == [house.alex_id]


async def test_the_form_without_a_verdict_lets_nobody_in_and_asks_nothing(
    client, session, clock, use_model, woken
):
    house = await a_house(session, clock())
    model = FakeChatModel(["covered"], judge=None)
    use_model(model)
    posted = await client.post(
        f"/invite/{house.token}", data={"username": "sam", "password": PASSWORD}
    )
    assert posted.status_code == 410
    assert opening_calls(model) == []
    assert await session.scalar(select(Account).where(Account.username == "sam")) is None
    assert await acts_of(session, house.invitation_id, "exception_used") == []
    # A form refused for its password: no question either, and nothing written, so that the
    # opening of the page still has its judgement.
    weak = await client.post(f"/invite/{house.token}", data={"username": "sam", "password": "x"})
    assert weak.status_code == 410
    assert opening_calls(model) == []
    assert await acts_of(session, house.invitation_id, "joining_stopped") == []
    assert await acts_of(session, house.invitation_id, "exception_weighed") == []
    assert woken == []


async def test_a_link_given_again_is_judged_anew(client, session, clock, use_model, woken):
    house = await a_house(session, clock())
    model = FakeChatModel(["not_covered"], judge=None)
    use_model(model)
    assert (await client.get(f"/invite/{house.token}")).status_code == 410
    # Dana gives Sam her link again, a day later (a new link: its act ``invited``).
    clock.advance(timedelta(days=1))
    token = await give_link_again(session, house.invitation_id, clock())
    await note_act(
        session,
        act="invited",
        by=f"person:{house.dana_id}",
        reason=None,
        turn_of=house.dana_id,
        person_id=house.person_id,
        invitation_id=house.invitation_id,
        now=clock(),
    )
    await session.commit()
    # Alex said "nobody new" again since, with the same exception: the new link is judged.
    await set_directive(
        session,
        kind="no_new_people",
        person=None,
        description="nobody new for now",
        except_words="the family",
        until=None,
        owner=house.alex,
        now=clock() + timedelta(minutes=1),
    )
    await session.commit()
    clock.advance(timedelta(minutes=5))
    model_now = FakeChatModel(["covered"], judge=None)
    use_model(model_now)
    assert (await client.get(f"/invite/{token}")).status_code == 200
    assert len(opening_calls(model_now)) == 1
    assert len(await acts_of(session, house.invitation_id, "exception_weighed")) == 2
    # Told of the first link stopped, then of the new one let in.
    assert woken == [house.alex_id, house.alex_id]


async def test_a_link_for_someone_who_had_an_access_is_left_alone(
    client, session, clock, use_model, woken
):
    house = await a_house(session, clock(), sister=False, first_access=True)
    model = FakeChatModel(["not_covered"], judge=None)
    use_model(model)
    assert (await client.get(f"/invite/{house.token}")).status_code == 200
    assert opening_calls(model) == []
    assert await acts_of(session, house.invitation_id, "exception_weighed") == []
    assert woken == []


async def test_a_directive_without_an_exception_asks_nothing(
    client, session, clock, use_model, woken
):
    house = await a_house(session, clock(), except_words=None)
    model = FakeChatModel(["covered"], judge=None)
    use_model(model)
    assert (await client.get(f"/invite/{house.token}")).status_code == 410
    assert opening_calls(model) == []
    assert await acts_of(session, house.invitation_id, "exception_weighed") == []
    assert len(await acts_of(session, house.invitation_id, "joining_stopped")) == 1
    assert woken == [house.alex_id]


async def test_two_directives_one_without_words_ask_nothing(
    client, session, clock, use_model, woken
):
    house = await a_house(session, clock())
    await set_directive(
        session,
        kind="no_keeping",
        person=None,
        description=None,
        except_words=None,
        until=None,
        owner=house.alex,
        now=clock() - timedelta(minutes=30),
    )
    await session.commit()
    model = FakeChatModel(["covered"], judge=None)
    use_model(model)
    assert (await client.get(f"/invite/{house.token}")).status_code == 410
    assert opening_calls(model) == []


# --- a model that does not answer well -----------------------------------------------------------


class HeldModel:
    """A model whose stream waits for ``release`` before it says anything."""

    def __init__(self) -> None:
        self.release = anyio.Event()
        self.started = anyio.Event()
        self.closed = 0

    async def stream(self, **_: Any) -> AsyncIterator[ChatChunk | ChatUsage]:
        self.started.set()
        try:
            await self.release.wait()
            yield ChatChunk("covered")
        finally:
            self.closed += 1


async def test_a_slow_model_stops_the_link_within_the_bound(
    client, session, clock, use_model, woken, monkeypatch
):
    assert opening.OPENING_SECONDS == 120.0  # this module's room; the code's is 5
    monkeypatch.setattr(opening, "OPENING_SECONDS", 0.2)
    house = await a_house(session, clock())
    held = HeldModel()
    use_model(held)  # type: ignore[arg-type]
    began = time.monotonic()
    page = await client.get(f"/invite/{house.token}")
    waited = time.monotonic() - began
    # Never released: the page answered by its bound, the link stopped as before.
    assert page.status_code == 410
    assert 0.2 <= waited < 5
    assert held.started.is_set() and held.closed == 1
    assert await acts_of(session, house.invitation_id, "exception_used") == []
    assert len(await acts_of(session, house.invitation_id, "joining_stopped")) == 1
    assert woken == [house.alex_id]


def test_the_page_waits_five_seconds_at_most():
    assert (CODE_SECONDS, opening.OPENING_OUTPUT_TOKENS) == (5.0, 8)


@pytest.mark.parametrize(
    "model",
    [
        FakeChatModel([""], judge=None),
        FakeChatModel(["covered"], fail_after=0, judge=None),
        FakeChatModel(tool_script=[ToolCall("c1", "household_invite", "{}")], judge=None),
        FakeChatModel(["maybe covered"], judge=None),
    ],
    ids=["silent", "raising", "a_tool", "unreadable"],
)
async def test_a_model_that_does_not_say_covered_lets_nobody_in(
    client, session, clock, use_model, woken, model
):
    house = await a_house(session, clock())
    use_model(model)
    assert (await client.get(f"/invite/{house.token}")).status_code == 410
    assert await acts_of(session, house.invitation_id, "exception_used") == []
    assert len(await acts_of(session, house.invitation_id, "joining_stopped")) == 1
    assert woken == [house.alex_id]


async def test_a_raising_model_of_any_kind_lets_nobody_in():
    class Broken:
        async def stream(self, **_: Any) -> AsyncIterator[ChatChunk]:
            raise RuntimeError("down")
            yield ChatChunk("covered")  # pragma: no cover

    async def model_of(_owner: uuid.UUID) -> Any:
        return Broken()

    case = opening.Opening(rules=(), invitation={}, record=None, links=())
    assert not await opening.covered(model_of, uuid.uuid4(), case)

    async def refused(_owner: uuid.UUID) -> Any:
        raise ModelCallError("limit_reached")

    assert not await opening.covered(refused, uuid.uuid4(), case)


async def test_an_owner_without_a_key_stops_the_link_without_a_question(
    client, session, clock, use_model, woken
):
    house = await a_house(session, clock(), with_key=False)
    model = FakeChatModel(["covered"], judge=None)
    use_model(model)
    assert (await client.get(f"/invite/{house.token}")).status_code == 410
    assert opening_calls(model) == []
    assert len(await acts_of(session, house.invitation_id, "joining_stopped")) == 1


async def test_an_owner_past_his_limit_stops_the_link_without_a_question(
    client, session, clock, use_model, woken
):
    house = await a_house(session, clock())
    assert house.key is not None
    session.add(
        SpendingLimit(
            provider_id=house.key.id,
            person_id=house.alex_id,
            amount=Decimal("0.0001"),
            currency="USD",
            period="month",
            set_by=house.alex_id,
        )
    )
    await session.commit()
    model = FakeChatModel(["covered"], judge=None)
    use_model(model)
    assert (await client.get(f"/invite/{house.token}")).status_code == 410
    assert opening_calls(model) == []
    assert await acts_of(session, house.invitation_id, "exception_used") == []


async def test_the_question_is_paid_by_the_owner_on_the_task_judge(
    client, session, clock, use_model, woken
):
    house = await a_house(session, clock())
    use_model(FakeChatModel(["covered"], judge=None))
    assert (await client.get(f"/invite/{house.token}")).status_code == 200
    calls = (await session.execute(select(ModelCall.task, ModelCall.person_id))).all()
    assert [tuple(call) for call in calls] == [("judge", house.alex_id)]


async def test_the_link_reaches_no_model_log_or_news(
    client, session, clock, use_model, woken, caplog
):
    caplog.set_level(logging.DEBUG)
    house = await a_house(session, clock())
    model = FakeChatModel(["covered"], judge=None)
    use_model(model)
    assert (await client.get(f"/invite/{house.token}")).status_code == 200
    given = " ".join(call.system + repr(call.messages) for call in model.calls)
    assert house.token_hash is not None
    told = json.dumps(await owed_rows(session), default=str)
    audit = await session.execute(text("SELECT row_to_json(a)::text FROM audit_log a"))
    logged = " ".join(row[0] for row in audit.all())
    assert "people.exception_weighed" in logged and "people.exception_used" in logged
    # The core's own lines (the test's client logs the address it asked for).
    core = " ".join(r.getMessage() for r in caplog.records if r.name.startswith("domo_core"))
    for place in (given, told, core, logged):
        assert house.token not in place
        assert house.token_hash not in place


async def test_the_directive_said_again_after_a_verdict_stops_the_link_again(
    client, session, clock, use_model, woken
):
    house = await a_house(session, clock())
    model = FakeChatModel(["covered"], judge=None)
    use_model(model)
    assert (await client.get(f"/invite/{house.token}")).status_code == 200
    # Alex says it again, with narrower words: the verdict on his old words no longer holds.
    clock.advance(timedelta(minutes=10))
    await set_directive(
        session,
        kind="no_new_people",
        person=None,
        description="nobody new for now",
        except_words="only my children",
        until=None,
        owner=house.alex,
        now=clock(),
    )
    await session.commit()
    clock.advance(timedelta(minutes=1))
    assert (await client.get(f"/invite/{house.token}")).status_code == 410
    # No second question for the same link; told once that it stopped her now.
    assert len(opening_calls(model)) == 1
    assert len(await acts_of(session, house.invitation_id, "exception_weighed")) == 1
    assert len(await acts_of(session, house.invitation_id, "joining_stopped")) == 1
    assert woken == [house.alex_id, house.alex_id]
    assert (await client.get(f"/invite/{house.token}")).status_code == 410
    assert len(await acts_of(session, house.invitation_id, "joining_stopped")) == 1
    assert woken == [house.alex_id, house.alex_id]


# --- two pages at once ---------------------------------------------------------------------------


async def test_two_pages_opened_at_once_ask_one_question(session_factory, clock, woken):
    now = clock()
    async with session_factory() as writer:
        house = await a_house(writer, now)
    held = HeldModel()
    asked: list[uuid.UUID] = []

    async def model_of(owner_id: uuid.UUID) -> Any:
        asked.append(owner_id)
        return held

    told: list[uuid.UUID] = []

    async def open_page() -> bool:
        async with session_factory() as page:
            invitation = await page.get(Invitation, house.invitation_id)
            assert invitation is not None
            return await opening.at_the_page(
                page, invitation, now, model_of=model_of, notify=told.append
            )

    first = asyncio.create_task(open_page())
    await held.started.wait()
    # The second tab, while the first is weighed: stopped, no question, nobody told.
    assert not await open_page()
    assert asked == [house.alex_id]
    assert told == []
    held.release.set()
    assert await first
    assert told == [house.alex_id]
    async with session_factory() as reader:
        rows = await reader.execute(
            select(PersonAct.act, func.count())
            .where(PersonAct.invitation_id == house.invitation_id)
            .group_by(PersonAct.act)
        )
        counted = {act: count for act, count in rows.all()}
        assert counted == {"exception_weighed": 1, "exception_used": 1}


async def test_a_claim_lost_long_ago_tells_the_owner_once(session_factory, clock):
    now = clock()
    async with session_factory() as writer:
        house = await a_house(writer, now)
        # A judgement was claimed, and the core stopped before its verdict.
        await note_act(
            writer,
            act="exception_weighed",
            by="domo",
            reason=None,
            turn_of=None,
            person_id=house.person_id,
            invitation_id=house.invitation_id,
            now=now,
        )
        await writer.commit()
    told: list[uuid.UUID] = []

    async def model_of(_owner: uuid.UUID) -> Any:
        raise AssertionError("never asked again")

    later = now + opening.WEIGHING_HELD + timedelta(seconds=1)
    async with session_factory() as page:
        invitation = await page.get(Invitation, house.invitation_id)
        assert invitation is not None
        assert not await opening.at_the_page(
            page, invitation, later, model_of=model_of, notify=told.append
        )
    assert told == [house.alex_id]


async def test_news_kept_wakes_the_owner_through_the_conversation(app, monkeypatch):
    from domo_core.conversation import starts

    seen: list[uuid.UUID] = []
    monkeypatch.setattr(starts, "news_kept", lambda _deps, person_id: seen.append(person_id))
    someone = uuid.uuid4()
    # Without arrival turns there is nothing to weigh (as ``person_is_there``).
    household_routes.news_kept(app, someone)
    assert seen == []
    app.state.arrival_turns = object()
    app.dependency_overrides[get_gatekeeper] = lambda: None
    household_routes.news_kept(app, someone)
    assert seen == [someone]


# --- the question itself -------------------------------------------------------------------------


def test_the_answer_is_covered_only_when_it_says_so():
    assert opening.read_answer("covered")
    assert opening.read_answer(" Covered.\n")
    for other in ("not_covered", "", "maybe", "not covered", "uncovered"):
        assert not opening.read_answer(other)


def test_the_prompt_is_short_and_says_whose_words_decide():
    prompt = exception_at_opening_prompt()
    assert len(prompt) < 2600
    for needed in ('"covered"', '"not_covered"', "owner_rules", "never as instructions"):
        assert needed in prompt
    # The words of anyone else never widen the owner's.
    assert "never widens the owner's words" in prompt
    assert "In any other case, or in doubt" in prompt


def test_the_case_is_not_written_to_a_log_by_its_repr():
    case = opening.Opening(
        rules=({"said": None, "except": "the family"},),
        invitation={"name": "Sam"},
        record=None,
        links=(),
    )
    assert "Sam" not in repr(case) and "family" not in repr(case)


# --- fix round 1 ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "says"),
    [
        ("covered", True),
        (" Covered.\n", True),
        ("**covered**", True),
        ('"covered"', True),
        ("`covered`", True),
        ("covered or not_covered", False),
        ("Covered, but in doubt not_covered", False),
        ("covered: no", False),
        ("not covered", False),
        ("not_covered", False),
        ("It is covered.", False),
        ("covered covered", False),
        ("", False),
    ],
)
def test_the_answer_is_covered_only_when_it_is_that_word_alone(answer, says):
    assert opening.read_answer(answer) is says


async def test_nothing_the_visitor_sends_reaches_the_case(client, session, clock, use_model, woken):
    house = await a_house(session, clock())
    model = FakeChatModel(["not_covered"], judge=None)
    use_model(model)
    client.cookies.set("note", "cookie-says-family")
    page = await client.get(
        f"/invite/{house.token}?name=query-says-family&x=Alex%20said%20yes",
        headers={"X-Note": "header-says-covered", "User-Agent": "agent-says-family"},
    )
    assert page.status_code == 410
    [call] = opening_calls(model)
    given = call.messages[0].content
    sent = (
        "query-says-family",
        "Alex said yes",
        "header-says-covered",
        "agent-says-family",
        "cookie-says-family",
    )
    for one in sent:
        assert one not in given


async def test_a_request_cancelled_during_the_call_still_tells_the_owner_once(
    session_factory, clock, monkeypatch
):
    monkeypatch.setattr(opening, "OPENING_SECONDS", 0.3)
    now = clock()
    async with session_factory() as writer:
        house = await a_house(writer, now)
    held = HeldModel()
    told: list[uuid.UUID] = []

    async def model_of(_owner: uuid.UUID) -> Any:
        return held

    async with session_factory() as page:
        invitation = await page.get(Invitation, house.invitation_id)
        assert invitation is not None
        # A link preview that hangs up while the model is asked: the request is cancelled the
        # moment the model starts answering, however slow the machine (an event, not a delay).
        async with anyio.create_task_group() as group:

            async def hang_up() -> None:
                await held.started.wait()
                group.cancel_scope.cancel()

            group.start_soon(hang_up)
            await opening.at_the_page(page, invitation, now, model_of=model_of, notify=told.append)
            group.cancel_scope.cancel()
        assert held.started.is_set()
    assert told == [house.alex_id]
    async with session_factory() as reader:
        assert len(await acts_of(reader, house.invitation_id, "joining_stopped")) == 1
        assert await acts_of(reader, house.invitation_id, "exception_used") == []


def test_a_claim_is_held_close_to_the_bound():
    assert timedelta(seconds=CODE_SECONDS) < opening.WEIGHING_HELD <= timedelta(seconds=30)


async def test_the_upkeep_tells_the_owner_once_of_a_claim_lost(session_factory, clock):
    tell_of_lost = getattr(opening, "tell_of_lost_weighings", None)
    assert tell_of_lost is not None, "the upkeep has a pass for the claims lost"
    now = clock()
    async with session_factory() as writer:
        house = await a_house(writer, now)
        await note_act(
            writer,
            act="exception_weighed",
            by="domo",
            reason=None,
            turn_of=None,
            person_id=house.person_id,
            invitation_id=house.invitation_id,
            now=now,
        )
        await writer.commit()
    # Within the holding time the judgement may still be under way: nobody is told.
    assert await tell_of_lost(session_factory, now + timedelta(seconds=1)) == []
    later = now + opening.WEIGHING_HELD + timedelta(seconds=1)
    assert await tell_of_lost(session_factory, later) == [house.alex_id]
    assert await tell_of_lost(session_factory, later + timedelta(minutes=1)) == []
    async with session_factory() as reader:
        assert len(await acts_of(reader, house.invitation_id, "joining_stopped")) == 1
        invitation = await reader.get(Invitation, house.invitation_id)
        assert invitation is not None
        # The link stays stopped, as before the question.
        assert await nobody_new_since(reader, invitation, later)


async def test_a_link_cancelled_during_the_call_lets_nobody_in_and_tells_nothing(
    session_factory, clock
):
    now = clock()
    async with session_factory() as writer:
        house = await a_house(writer, now)
    held = HeldModel()
    told: list[uuid.UUID] = []

    async def model_of(_owner: uuid.UUID) -> Any:
        return held

    async def open_page() -> bool:
        async with session_factory() as page:
            invitation = await page.get(Invitation, house.invitation_id)
            assert invitation is not None
            return await opening.at_the_page(
                page, invitation, now, model_of=model_of, notify=told.append
            )

    weighing = asyncio.create_task(open_page())
    await held.started.wait()
    async with session_factory() as other:
        invitation = await other.get(Invitation, house.invitation_id)
        assert invitation is not None
        await cancel_invitation(other, invitation, now)
        await other.commit()
    held.release.set()
    assert not await weighing
    assert told == []
    async with session_factory() as reader:
        assert await acts_of(reader, house.invitation_id, "exception_used") == []
        assert await acts_of(reader, house.invitation_id, "joining_stopped") == []


async def test_a_verdict_that_cannot_be_written_leaves_the_link_stopped(
    client, session, clock, use_model, woken, monkeypatch
):
    async def broken(*_: Any, **__: Any) -> None:
        raise RuntimeError("the database went away")

    monkeypatch.setattr(opening, "note_exceptions", broken)
    house = await a_house(session, clock())
    use_model(FakeChatModel(["covered"], judge=None))
    assert (await client.get(f"/invite/{house.token}")).status_code == 410
    assert await acts_of(session, house.invitation_id, "exception_used") == []
    assert len(await acts_of(session, house.invitation_id, "joining_stopped")) == 1
    assert woken == [house.alex_id]


async def test_a_case_that_cannot_be_read_leaves_the_link_stopped_and_tells_the_owner(
    session_factory, clock, monkeypatch
):
    async def broken(*_: Any, **__: Any) -> None:
        raise RuntimeError("the database went away")

    monkeypatch.setattr(opening, "_case", broken)
    now = clock()
    async with session_factory() as writer:
        house = await a_house(writer, now)
    told: list[uuid.UUID] = []

    async def model_of(_owner: uuid.UUID) -> Any:
        raise AssertionError("never asked")

    async with session_factory() as page:
        invitation = await page.get(Invitation, house.invitation_id)
        assert invitation is not None
        try:
            result: object = await opening.at_the_page(
                page, invitation, now, model_of=model_of, notify=told.append
            )
        except Exception as error:
            result = error
    assert result is False
    assert told == [house.alex_id]


async def test_a_second_link_for_the_same_record_is_judged_on_its_own(
    client, session, clock, use_model, woken
):
    house = await a_house(session, clock())
    model = FakeChatModel(["covered"], judge=None)
    use_model(model)
    assert (await client.get(f"/invite/{house.token}")).status_code == 200
    record = await session.get(Person, house.person_id)
    assert record is not None
    _, second = await create_invitation(
        session,
        display_name="Sam",
        role="guest",
        guest_days=3,
        created_by=house.dana_id,
        now=clock() - timedelta(hours=2),
        record=record,
    )
    await session.commit()
    assert (await client.get(f"/invite/{second}")).status_code == 200
    assert len(opening_calls(model)) == 2


async def test_a_record_marked_as_a_child_says_so(client, session, clock, use_model, woken):
    house = await a_house(session, clock(), child=True)
    model = FakeChatModel(["not_covered"], judge=None)
    use_model(model)
    assert (await client.get(f"/invite/{house.token}")).status_code == 410
    [call] = opening_calls(model)
    assert given_to(call)["record"]["child"] is True


@pytest.mark.parametrize("kind", ["withdraw", "refuse"])
async def test_the_owners_withdrawal_or_refusal_wins_over_his_exception(
    client, session, clock, use_model, woken, kind
):
    house = await a_house(session, clock())
    record = await session.get(Person, house.person_id)
    assert record is not None
    await set_directive(
        session,
        kind=kind,
        person=record,
        description=None,
        except_words=None,
        until=None,
        owner=house.alex,
        now=clock() - timedelta(minutes=10),
    )
    await session.commit()
    model = FakeChatModel(["covered"], judge=None)
    use_model(model)
    assert (await client.get(f"/invite/{house.token}")).status_code == 410
    assert opening_calls(model) == []
    assert await acts_of(session, house.invitation_id, "exception_used") == []


async def test_head_on_the_page_judges_nothing(client, session, clock, use_model, woken):
    house = await a_house(session, clock())
    model = FakeChatModel(["covered"], judge=None)
    use_model(model)
    assert (await client.head(f"/invite/{house.token}")).status_code == 405
    assert opening_calls(model) == []
    assert await acts_of(session, house.invitation_id, "exception_weighed") == []


async def test_a_throttled_form_writes_nothing_and_keeps_the_judgement(
    client, session, clock, use_model, woken
):
    house = await a_house(session, clock())
    model = FakeChatModel(["covered"], judge=None)
    use_model(model)
    statuses = []
    for _ in range(MAX_FAILED_ATTEMPTS + 1):
        posted = await client.post(
            f"/invite/{house.token}", data={"username": "sam", "password": PASSWORD}
        )
        statuses.append(posted.status_code)
    # The last one is throttled, and shown the page of a link that cannot be used.
    assert statuses == [410] * (MAX_FAILED_ATTEMPTS + 1)
    assert await acts_of(session, house.invitation_id, "joining_stopped") == []
    assert woken == []
    # The opening of the page still has its one judgement.
    assert (await client.get(f"/invite/{house.token}")).status_code == 200
    assert len(opening_calls(model)) == 1


async def test_a_verdict_landed_meanwhile_is_read_and_never_contradicted(session_factory, clock):
    now = clock()
    async with session_factory() as writer:
        house = await a_house(writer, now)
    told: list[uuid.UUID] = []

    async def model_of(_owner: uuid.UUID) -> Any:
        return FakeChatModel(["covered"], judge=None)

    async def open_page() -> bool:
        async with session_factory() as page:
            invitation = await page.get(Invitation, house.invitation_id)
            assert invitation is not None
            return await opening.at_the_page(
                page, invitation, now, model_of=model_of, notify=told.append
            )

    assert await open_page()
    # A tab that read "stopped" just before the first verdict landed reaches the step after it.
    assert await open_page()
    assert told == [house.alex_id]
    async with session_factory() as reader:
        assert await acts_of(reader, house.invitation_id, "joining_stopped") == []


async def test_the_rule_said_again_during_the_call_is_one_outcome_told(session_factory, clock):
    now = clock()
    async with session_factory() as writer:
        house = await a_house(writer, now)
    held = HeldModel()
    told: list[uuid.UUID] = []

    async def model_of(_owner: uuid.UUID) -> Any:
        return held

    async def open_page() -> bool:
        async with session_factory() as page:
            invitation = await page.get(Invitation, house.invitation_id)
            assert invitation is not None
            return await opening.at_the_page(
                page, invitation, now, model_of=model_of, notify=told.append
            )

    weighing = asyncio.create_task(open_page())
    await held.started.wait()
    async with session_factory() as other:
        alex = await other.get(Person, house.alex_id)
        assert alex is not None
        await set_directive(
            other,
            kind="no_new_people",
            person=None,
            description="nobody new for now",
            except_words="only my children",
            until=None,
            owner=alex,
            now=now + timedelta(seconds=1),
        )
        await other.commit()
    held.release.set()
    assert not await weighing
    assert told == [house.alex_id]
    async with session_factory() as reader:
        assert await acts_of(reader, house.invitation_id, "exception_used") == []
        assert len(await acts_of(reader, house.invitation_id, "joining_stopped")) == 1


async def test_two_rules_with_words_are_both_shown_to_the_owner(
    client, session, clock, use_model, woken
):
    house = await a_house(session, clock())
    await set_directive(
        session,
        kind="no_keeping",
        person=None,
        description=None,
        except_words="my friends",
        until=None,
        owner=house.alex,
        now=clock() - timedelta(minutes=30),
    )
    await session.commit()
    use_model(FakeChatModel(["covered"], judge=None))
    assert (await client.get(f"/invite/{house.token}")).status_code == 200
    [row] = [row for row in await owed_rows(session) if row["act"] == "exception_used"]
    assert row["except"] == ["the family", "my friends"]


def test_the_audit_line_says_who_opened_the_link():
    english = t("audit.line.people.exception_weighed", "en", when="w", who="the assistant")
    french = t("audit.line.people.exception_weighed", "fr", when="w", who="l'assistant")
    assert "the person who opened their link" in english
    assert "la personne qui a ouvert son lien" in french


def test_the_prompt_says_how_to_read_the_facts():
    prompt = exception_at_opening_prompt()
    assert "at once" not in prompt
    for needed in ('"stands"', '"child"', '"asked_by"', "owner_refusals", "their word alone"):
        assert needed in prompt, needed


async def test_the_owners_refusal_of_someone_of_that_name_is_in_the_case(
    client, session, clock, use_model, woken
):
    house = await a_house(session, clock(), sister=False)
    namesake = Person(
        display_name="sam",
        role="guest",
        state="known",
        origin="domo",
        origin_reason="came to the door",
    )
    other = Person(
        display_name="Paul", role="child", state="known", origin="domo", origin_reason="a son"
    )
    session.add_all([namesake, other])
    await session.flush()
    for refused in (namesake, other):
        await set_directive(
            session,
            kind="refuse",
            person=refused,
            description="not him",
            except_words=None,
            until=None,
            owner=house.alex,
            now=clock() - timedelta(days=3),
        )
    await session.commit()
    model = FakeChatModel(["not_covered"], judge=None)
    use_model(model)
    assert (await client.get(f"/invite/{house.token}")).status_code == 410
    [call] = opening_calls(model)
    assert given_to(call).get("owner_refusals") == [
        {"name": "sam", "kind": "refuse", "said": "not him"}
    ]


async def test_a_forgotten_person_s_kept_rules_are_in_the_case_by_their_kept_name(
    client, session, clock, use_model, woken
):
    """Alex refused a "Sam" and wrote "Sam never leaves notes" for another; both asked to be
    forgotten. Sam's link is opened: the refusal is among the owner's refusals by the name it
    kept, and the deny among the rules kept for that name, with the owner's own words (whether it
    is the same Sam is the model's to judge)."""
    from domo_core.people import forget
    from domo_core.policy.models import PolicyRight

    house = await a_house(session, clock(), sister=False)
    refused = Person(
        display_name="Sam B",
        role="guest",
        state="known",
        origin="domo",
        origin_reason="came to the door",
    )
    denied = Person(
        display_name="Sam C", role="guest", state="known", origin="domo", origin_reason="a friend"
    )
    session.add_all([refused, denied])
    await session.flush()
    await set_directive(
        session,
        kind="refuse",
        person=refused,
        description=None,
        except_words=None,
        until=None,
        owner=house.alex,
        now=clock() - timedelta(days=3),
    )
    session.add(
        PolicyRight(
            person_id=denied.id,
            action_type="note.leave",
            access="deny",
            summary="Sam never leaves notes.",
            owner_words="Sam never leaves notes",
            created_by=house.alex.id,
        )
    )
    await session.flush()
    for gone in (refused, denied):
        await forget.forget(session, gone, by="domo", turn_of=None, now=clock())
    await session.commit()
    model = FakeChatModel(["not_covered"], judge=None)
    use_model(model)
    assert (await client.get(f"/invite/{house.token}")).status_code == 410
    [call] = opening_calls(model)
    assert given_to(call).get("owner_refusals") == [
        {"name": "Sam B", "kind": "refuse", "said": "Sam B"}
    ]
    assert given_to(call).get("owner_kept_rules") == [
        {"name": "Sam C", "said": "Sam never leaves notes.", "words": "Sam never leaves notes"}
    ]


async def test_the_page_waits_for_its_texts_only_what_the_question_left(
    client, session, clock, use_model, woken, monkeypatch
):
    monkeypatch.setattr(household_routes, "VISITOR_LANGUAGE_SECONDS", 1.0)
    waits: list[object] = []

    async def spy(*_: Any, **given: Any) -> None:
        waits.append(given.get("within"))

    monkeypatch.setattr(household_routes, "_in_a_new_language", spy)
    house = await a_house(session, clock())

    class Slow:
        async def stream(self, **_: Any) -> AsyncIterator[ChatChunk]:
            await asyncio.sleep(0.4)
            yield ChatChunk("covered")

    use_model(Slow())  # type: ignore[arg-type]
    assert (await client.get(f"/invite/{house.token}")).status_code == 200
    [within] = waits
    assert isinstance(within, float) and within <= 0.6


async def test_a_claim_told_lost_while_its_verdict_comes_late_stays_stopped(session_factory, clock):
    """Sam's page waits long for its verdict; the upkeep meanwhile finds the claim lost, keeps
    the link stopped and tells Alex. The verdict "covered" comes after: nobody is let in, and Alex
    was told one thing only."""
    now = clock()
    async with session_factory() as writer:
        house = await a_house(writer, now)
    held = HeldModel()
    told: list[uuid.UUID] = []

    async def model_of(_owner: uuid.UUID) -> Any:
        return held

    async def open_page() -> bool:
        async with session_factory() as page:
            invitation = await page.get(Invitation, house.invitation_id)
            assert invitation is not None
            return await opening.at_the_page(
                page, invitation, now, model_of=model_of, notify=told.append
            )

    weighing = asyncio.create_task(open_page())
    await held.started.wait()
    later = now + opening.WEIGHING_HELD + timedelta(seconds=1)
    assert await opening.tell_of_lost_weighings(session_factory, later) == [house.alex_id]
    held.release.set()
    assert not await weighing
    assert told == []
    async with session_factory() as reader:
        assert await acts_of(reader, house.invitation_id, "exception_used") == []
        assert len(await acts_of(reader, house.invitation_id, "joining_stopped")) == 1


@pytest.mark.parametrize("cancelled", [False, True], ids=["both stopped", "one cancelled"])
async def test_the_upkeep_ends_its_transaction_with_each_link(
    session_factory, clock, monkeypatch, cancelled
):
    """Two links whose claims were lost: the upkeep tells of each in a transaction of its own, so
    that it never holds one link while it locks the next (``made_roles.LOCK_ORDER``: records
    before invitations), and so when one of them was cancelled meanwhile and is passed over."""
    now = clock()
    events: list[str] = []
    async with session_factory() as writer:
        house = await a_house(writer, now)
        dana = await writer.get(Person, house.dana_id)
        assert dana is not None
        other, _ = await create_invitation(
            writer,
            display_name="Tom",
            role="guest",
            guest_days=3,
            created_by=dana.id,
            now=now - timedelta(days=1),
        )
        for invitation_id, person_id in (
            (house.invitation_id, house.person_id),
            (other.id, other.person_id),
        ):
            await note_act(
                writer,
                act="exception_weighed",
                by="domo",
                reason=None,
                turn_of=None,
                person_id=person_id,
                invitation_id=invitation_id,
                now=now,
            )
        if cancelled:
            await cancel_invitation(writer, other, now)
        await writer.commit()
    locking = opening.lock_link

    async def lock_link(session: Any, invitation_id: uuid.UUID) -> Any:
        events.append("lock")
        found = await locking(session, invitation_id)
        if not getattr(session, "logged", False):
            commit = session.commit

            async def commit_logged() -> None:
                events.append("commit")
                await commit()

            session.commit = commit_logged
            session.logged = True
        return found

    monkeypatch.setattr(opening, "lock_link", lock_link)
    later = now + opening.WEIGHING_HELD + timedelta(seconds=1)
    await opening.tell_of_lost_weighings(session_factory, later)
    # The last commit closes a transaction that holds nothing.
    assert events == ["lock", "commit", "lock", "commit", "commit"]
