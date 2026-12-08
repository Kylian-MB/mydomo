"""The open catalog (spec 5.3): the kinds of action Domo opens for his tools live in the
database, join the catalog of the code once per turn (``load_policy``) and are judged like the
rest: by the barrier, the owner's rights, the limits, the writer of rights and the cards.

The service is tried on the shared rolled-back ``session``; the rights on a kind go through a turn
and the page that confirms them, as the owner would."""

import json
from datetime import UTC, datetime
from types import MappingProxyType
from uuid import uuid4

import pytest
from chat_support import last_audit
from domo_common.i18n import t
from domo_core.access.actor import Actor
from domo_core.access.gate import bare_gate, gate_of
from domo_core.access.models import AccessLock
from domo_core.accounts.actors import actor_of
from domo_core.actions.catalog import (
    DEFAULT_POLICY,
    KNOWN_ACTIONS,
    MADE_FACTS,
    OpenKind,
    PolicyTables,
    declared_facts,
    is_silent,
    needs_the_judge,
)
from domo_core.actions.open_catalog import KIND_ADDED, KindRefused, add_kind, load_policy
from domo_core.confirmations.describe import describe_type
from domo_core.madetools.models import ActionKind
from domo_core.texts.view import CatalogTexts
from support_batch1 import judged_for

NOW = datetime(2026, 11, 17, 10, 0, tzinfo=UTC)
SPLIT = "made.split"
DESCRIPTION = "Splits a bill between the people who shared it."


def kind(
    action_type: str = SPLIT,
    *,
    facts: dict[str, str] | None = None,
    **risks: bool,
) -> OpenKind:
    return OpenKind(
        action_type=action_type,
        costs=risks.get("costs", False),
        irreversible=risks.get("irreversible", False),
        physical=risks.get("physical", False),
        outward=risks.get("outward", False),
        facts=MappingProxyType(dict(facts or {})),  # type: ignore[arg-type]
        description=DESCRIPTION,
    )


def policy_with(*kinds: OpenKind) -> PolicyTables:
    """The code's catalog with ``kinds`` laid over it, as ``load_policy`` does."""
    return PolicyTables(
        DEFAULT_POLICY.known | {k.action_type for k in kinds},
        DEFAULT_POLICY.allowed,
        kinds=MappingProxyType({k.action_type: k for k in kinds}),
        domo=DEFAULT_POLICY.domo | {k.action_type for k in kinds},
    )


# --- the catalog of a turn -----------------------------------------------------------------------


async def test_with_no_kind_the_policy_of_a_turn_is_the_code_s(session):
    assert await load_policy(session) is DEFAULT_POLICY
    base = PolicyTables(frozenset({"household.list"}), MappingProxyType({}))
    assert await load_policy(session, base) is base


async def test_a_kind_is_known_and_the_assistant_s(session):
    await add_kind(session, kind(), now=NOW)
    policy = await load_policy(session)
    assert SPLIT in policy.known and policy.known >= KNOWN_ACTIONS
    assert policy.kinds[SPLIT] == kind()
    assert SPLIT in policy.domo
    # The code's own tables are untouched: no role's list names it.
    assert SPLIT not in DEFAULT_POLICY.known and DEFAULT_POLICY.kinds == {}
    assert policy.allowed == DEFAULT_POLICY.allowed
    # Laid over a policy that has it already, it changes nothing.
    assert await load_policy(session, policy) is policy


async def test_a_kind_is_open_to_everyone_like_any_type(session):
    # A tool is the assistant's: its kind is open to every role, guests included; whether a launch
    # goes is access's to decide when it is made.
    await add_kind(session, kind(), now=NOW)
    policy = await load_policy(session)
    for actor in (
        Actor(uuid4(), "adult"),
        Actor(uuid4(), "child", child=True),
        Actor(uuid4(), "guest"),
    ):
        assert bare_gate(actor, policy).open(SPLIT), actor.role
        # Unknown without the open catalog, as any type the code does not know.
        assert not bare_gate(actor, DEFAULT_POLICY).open(SPLIT), actor.role


async def test_an_owner_s_lock_on_a_kind_is_read_as_any_lock(session, add_person):
    await add_kind(session, kind(), now=NOW)
    policy = await load_policy(session)
    owner = await add_person("Owner", "owner")
    alex, dana = await add_person("Alex", "adult"), await add_person("Dana", "adult")
    session.add(
        AccessLock(
            subject_kind="person",
            person_id=alex.id,
            scope_kind="type",
            scope=SPLIT,
            reason="No.",
            set_by=f"person:{owner.id}",
        )
    )
    await session.flush()
    assert not (await gate_of(session, actor_of(alex), policy, NOW)).open(SPLIT)
    assert (await gate_of(session, actor_of(dana), policy, NOW)).open(SPLIT)


# --- opening a kind ------------------------------------------------------------------------------


async def test_opening_a_kind_writes_the_audit_entry_without_its_words(session):
    await add_kind(session, kind(), now=NOW)
    row = await session.get(ActionKind, SPLIT)
    assert row is not None
    assert (row.description, row.facts) == (DESCRIPTION, {})
    assert row.created_at == NOW
    audited = await last_audit(session, KIND_ADDED)
    assert audited.actor == "system"
    assert audited.details == {"action_type": SPLIT, "description_length": len(DESCRIPTION)}
    assert DESCRIPTION not in json.dumps(audited.details)


@pytest.mark.parametrize(
    ("opened", "why"),
    [
        (kind("household.invite"), "this is the name of an action type of the code"),
        (kind("split"), "the action type of a tool starts with made."),
    ],
)
async def test_a_kind_that_may_not_be_opened_is_refused(session, opened, why):
    with pytest.raises(KindRefused, match=why.replace(".", r"\.")):
        await add_kind(session, opened, now=NOW)
    assert await session.get(ActionKind, opened.action_type) is None


async def test_a_kind_carries_the_risks_of_its_tools_operations(session):
    # A tool may cost, be irreversible, act physically or go out: its kind says so (the union of
    # its operations' risks), and each request of its program is judged as it runs.
    await add_kind(session, kind(costs=True, irreversible=True, outward=True), now=NOW)
    row = await session.get(ActionKind, SPLIT)
    assert row is not None
    assert (row.costs, row.irreversible, row.physical, row.outward) == (True, True, False, True)
    policy = await load_policy(session)
    assert policy.kinds[SPLIT].costs and not policy.kinds[SPLIT].physical


async def test_a_row_that_does_not_read_back_is_left_out(session):
    session.add(ActionKind(action_type="made.odder", facts={"x": "colour"}, description="odd"))
    session.add(ActionKind(action_type="note.leave", description="odd"))
    await session.flush()
    assert await load_policy(session) is DEFAULT_POLICY


# --- never shown, never judged -------------------------------------------------------------------


def test_a_tool_s_action_is_silent_and_not_judged_by_its_prefix():
    for action_type in ("made.x", SPLIT):
        assert is_silent(action_type)
        assert not needs_the_judge(action_type)
    assert not any(t.startswith("made.") for t in KNOWN_ACTIONS)


# --- the words of people -------------------------------------------------------------------------


def test_a_kind_is_told_by_its_description():
    for language in ("en", "fr"):
        texts = CatalogTexts(language)
        kinds = policy_with(kind()).kinds
        assert describe_type(SPLIT, {}, texts, kinds=kinds) == DESCRIPTION
        # Without the kind, the general sentence, as for any type without its own.
        assert describe_type(SPLIT, {}, texts) == t("action.describe", language)


def test_a_kind_declares_the_facts_of_every_tool_and_its_own():
    assert declared_facts(SPLIT, policy_with(kind(facts={"people": "number"}))) == {
        **MADE_FACTS,
        "people": "number",
    }
    assert declared_facts(SPLIT, DEFAULT_POLICY) is None


# --- carried from the review of Task 5 ------------------------------------------------------------


@pytest.mark.parametrize(
    "name", ["made.", "made.Split", "made.1split", "made.split-it", "made.a.b"]
)
async def test_a_kind_is_named_after_a_tool(session, name):
    with pytest.raises(KindRefused, match="after made. comes the name of the tool"):
        await add_kind(session, kind(name), now=NOW)
    assert await session.get(ActionKind, name) is None
    await add_kind(session, kind("made." + "a" * 40), now=NOW)
    with pytest.raises(KindRefused, match="after made. comes the name of the tool"):
        await add_kind(session, kind("made." + "a" * 41), now=NOW)


async def test_the_turn_a_button_wakes_lays_the_kinds_over_the_code_s_catalog(
    adult_chat, session_factory, monkeypatch, lock_access
):
    # Review of Task 5: the woken turn was given the policy the request loaded, kinds and all, and
    # would keep a kind as it was then (``load_policy`` leaves a type its base knows).
    from domo_core.channels import turns

    given: list[PolicyTables] = []
    real = turns.turn_deps_of

    def turn_deps_of(*args, **kwargs):
        given.append(kwargs["policy"])
        return real(*args, **kwargs)

    monkeypatch.setattr(turns, "turn_deps_of", turn_deps_of)
    # A lock with words the code cannot check, set as her own (a test's setting), sends her note
    # to the judge, who asks her own yes (the setter's, I1).
    await judged_for(session_factory, adult_chat.person, "note.leave")
    reply = await adult_chat.say_with_tool(
        "note_leave", {"recipient": "Owner", "text": "x"}, judge="ask"
    )
    async with session_factory() as writer:
        writer.add(ActionKind(action_type=SPLIT, description=DESCRIPTION))
        await writer.commit()
    assert (await adult_chat.confirm_last(reply)).status == "executed"
    assert given, "no turn was woken"
    assert all(SPLIT not in policy.known for policy in given)
    assert given[-1] is DEFAULT_POLICY
