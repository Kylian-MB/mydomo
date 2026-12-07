"""What a former owner wrote, after a hand-over of the house (``people.owners_rules``).

Alex owns the house and writes rules; he gives the house to Dana. Nothing he wrote is dropped or
frozen: each rule stays in force, marked as written by a former owner, and the assistant is told of
them. He judges each: go over it with Dana, keep it (a mark: it stays Alex's), or remove it himself,
judged and shown as any gesture of his, the judge being told whose rule it was and when the house
changed hands. A rule of the owner of now is never his to lift; Dana removes any.
"""

import json
import uuid
from typing import Any

import pytest
from domo_core.access.actor import domo_actor
from domo_core.accounts.models import Person
from domo_core.actions.catalog import KEPT_RULES_FACT
from domo_core.actions.described import CUT_MARK, MAX_FACT_TEXT_LENGTH
from domo_core.conversation import execution as execution_module
from domo_core.conversation.execution import handle_tool_call
from domo_core.household.service import transfer_ownership
from domo_core.household.settings import GUESTS_OWN_KEY, update_policy_setting
from domo_core.llm.models import ProviderUser
from domo_core.llm.types import ToolCall
from domo_core.people import directives, made_roles, owners_rules
from domo_core.people.forget import KEPT_WORDS_TOLD
from domo_core.people.models import MadeRole, OwnerDirective, RoleAccess
from domo_core.policy.models import PolicyRight, PolicySetting
from domo_core.prompts import build_system_prompt
from sqlalchemy import select
from test_concerned_person import _people, _turn
from test_own_idea import LIVE, Judged, mark
from test_spending import add_key

REASON = "Dana lets Tom in the garage now, Alex's old rule no longer fits"


@pytest.fixture
def judged(monkeypatch: pytest.MonkeyPatch) -> Judged:
    judge = Judged()
    monkeypatch.setattr(execution_module, "judge", judge)
    return judge


def _call(tool: str, **arguments: Any) -> ToolCall:
    return ToolCall(uuid.uuid4().hex[:8], tool, json.dumps(arguments))


async def _run(ctx: Any, reply_id: uuid.UUID, *calls: ToolCall) -> Any:
    record = None
    for call in calls:
        record = await handle_tool_call(call, ctx=ctx, reply_id=reply_id)
    return record


async def _fresh(session_factory: Any, person: Person) -> Person:
    async with session_factory() as reader:
        found = await reader.get(Person, person.id)
        assert found is not None
        return found


async def _alex_writes(session_factory: Any, people: dict[str, Person]) -> dict[str, str]:
    """Alex, the owner, writes one rule of each kind: "Tom never leaves notes" (a right),
    Paul withdrawn (a directive), a line on the role Nanny, Sam's line on the house's key, and
    "guests bring their own key" (a setting). Their references."""
    alex, tom, sam, paul = people["Alex"], people["Tom"], people["Sam"], people["Paul"]
    general = await add_key(session_factory, alex.id, general=True)
    async with session_factory() as writer:
        deny = PolicyRight(
            person_id=tom.id,
            action_type="note.leave",
            access="deny",
            summary="Tom never leaves notes.",
            owner_words="Tom never leaves notes",
            created_by=alex.id,
        )
        writer.add(deny)
        owner = await writer.get(Person, alex.id)
        withdrawn = await writer.get(Person, paul.id)
        assert owner is not None and withdrawn is not None
        directive = await directives.set_directive(
            writer,
            kind="withdraw",
            person=withdrawn,
            description=None,
            except_words=None,
            until=None,
            owner=owner,
            now=LIVE,
        )
        nanny = await made_roles.create(
            writer, name="Nanny", base="adult", allow=(), deny=(), by="domo", reason="x", now=LIVE
        )
        await made_roles.change(
            writer,
            nanny,
            name=None,
            allow=(),
            deny=("device.entrust",),
            forget=(),
            by=f"person:{alex.id}",
            reason=None,
            now=LIVE,
            by_owner=True,
        )
        line = ProviderUser(
            provider_id=general.id,
            scope="person",
            person_id=sam.id,
            allowed=True,
            set_by=alex.id,
            as_owner=True,
        )
        writer.add(line)
        await update_policy_setting(writer, key=GUESTS_OWN_KEY, value=True, by=alex.id, now=LIVE)
        await writer.commit()
        return {
            "right": f"right:{deny.id}",
            "directive": f"directive:{directive.id}",
            "role_line": f"role_line:{nanny.id}:device.entrust",
            "key_line": f"key_line:{line.id}",
            "setting": f"setting:{GUESTS_OWN_KEY}",
        }


async def _hand_over(session_factory: Any, old: Person, new: Person) -> int:
    """The house goes from ``old`` to ``new``; how many former owner's rules the hand-over says."""
    async with session_factory() as writer:
        giving = await writer.get(Person, old.id)
        taking = await writer.get(Person, new.id)
        assert giving is not None and taking is not None
        done = await transfer_ownership(writer, old_owner=giving, new_owner=taking, now=LIVE)
        await writer.commit()
    return done.former_rules


async def _house(session_factory: Any) -> dict[str, Person]:
    return await _people(
        session_factory,
        ("Alex", "owner"),
        ("Dana", "adult"),
        ("Tom", "guest"),
        ("Sam", "guest"),
        ("Paul", "adult"),
        grants=False,
    )


async def test_nothing_is_a_former_owner_s_before_the_house_changes_hands(session_factory):
    people = await _house(session_factory)
    await _alex_writes(session_factory, people)
    async with session_factory() as reader:
        assert await owners_rules.former_rules(reader, LIVE) == []
        rule = await owners_rules.find(reader, f"setting:{GUESTS_OWN_KEY}", LIVE)
        assert rule is not None and rule.whose == "owner"


async def test_after_the_hand_over_every_rule_alex_wrote_stays_and_is_marked_his(
    session_factory,
):
    """Each rule Alex wrote stays in force and is listed as a former owner's; the hand-over says
    how many; Paul stays withdrawn and the line still binds the role."""
    people = await _house(session_factory)
    refs = await _alex_writes(session_factory, people)
    assert await _hand_over(session_factory, people["Alex"], people["Dana"]) == len(refs)
    async with session_factory() as reader:
        former = await owners_rules.former_rules(reader, LIVE)
        assert {rule.ref: rule.kind for rule in former} == {ref: kind for kind, ref in refs.items()}
        assert all(rule.writer == people["Alex"].id and not rule.kept for rule in former)
        assert await directives.under_directive(reader, people["Paul"].id, LIVE) is not None
        line = await reader.scalar(select(RoleAccess).where(RoleAccess.by_owner.is_(True)))
        assert line is not None and line.set_by == people["Alex"].id
        assert await reader.get(PolicySetting, GUESTS_OWN_KEY) is not None


async def test_the_new_owner_s_turn_is_told_of_the_former_owner_s_rules(session_factory):
    """The rules are given as data at the start of the new owner's turns (and of the assistant's
    own); a directive Alex set says it is a former owner's."""
    people = await _house(session_factory)
    await _alex_writes(session_factory, people)
    await _hand_over(session_factory, people["Alex"], people["Dana"])
    async with session_factory() as reader:
        rules = await owners_rules.former_rules(reader, LIVE)
        rows = tuple(rule.as_json() for rule in rules)
        ruled = await directives.shown(reader, LIVE)
    assert ruled[0]["former_owner"] is True
    prompt = build_system_prompt(display_name="Dana", role="owner", can_act=True, former_rules=rows)
    assert "Rules an earlier owner of the house wrote" in prompt
    assert "Tom never leaves notes." in prompt


async def test_the_assistant_removes_a_former_owner_s_rule_judged_with_whose_it_was(
    session_factory, judged
):
    """In Dana's turn the assistant judges Alex's "Tom never leaves notes" no longer fits: his own
    gesture, judged, the judge told it was a former owner's and when the house changed hands."""
    people = await _house(session_factory)
    refs = await _alex_writes(session_factory, people)
    await _hand_over(session_factory, people["Alex"], people["Dana"])
    dana = await _fresh(session_factory, people["Dana"])
    ctx, reply_id, _ = await _turn(session_factory, dana)
    remove = _call("owner_rule_remove", rule=refs["right"], reason=REASON)
    done = await _run(ctx, reply_id, mark(REASON), remove)
    assert done.status == "done", done.model_result
    [case] = [c for c in judged.cases if c.action["type"] == "people.owner_rule_remove"]  # type: ignore[index]
    facts = case.action["facts"]  # type: ignore[index]
    assert facts["former_owner"] is True  # type: ignore[index]
    assert facts["written_by"] == f"person:{people['Alex'].id}"  # type: ignore[index]
    assert facts["changed_hands_on"] == LIVE.date().isoformat()  # type: ignore[index]
    async with session_factory() as reader:
        right = await reader.get(PolicyRight, uuid.UUID(refs["right"].removeprefix("right:")))
        assert right is not None and right.revoked_at is not None


async def test_the_assistant_lifts_a_former_owner_s_withdrawal_and_nothing_is_given_back(
    session_factory, judged
):
    people = await _house(session_factory)
    refs = await _alex_writes(session_factory, people)
    await _hand_over(session_factory, people["Alex"], people["Dana"])
    dana = await _fresh(session_factory, people["Dana"])
    ctx, reply_id, _ = await _turn(session_factory, dana)
    remove = _call("owner_rule_remove", rule=refs["directive"], reason=REASON)
    assert (await _run(ctx, reply_id, mark(REASON), remove)).status == "done"
    async with session_factory() as reader:
        assert await directives.under_directive(reader, people["Paul"].id, LIVE) is None
        paul = await reader.get(Person, people["Paul"].id)
        assert paul is not None and paul.state == "gone"
        directive = await reader.get(
            OwnerDirective, uuid.UUID(refs["directive"].removeprefix("directive:"))
        )
        assert directive is not None and directive.lifted_by is None


async def test_a_rule_of_the_owner_of_now_is_never_the_assistant_s_to_lift(session_factory):
    people = await _house(session_factory)
    refs = await _alex_writes(session_factory, people)
    tool = owner_rule_tool("owner_rule_remove")
    ctx, _, _ = await _turn(session_factory, people["Alex"])
    with pytest.raises(Exception) as refused:
        await tool.describe({"rule": refs["right"], "reason": REASON}, domo_actor(), ctx)
    assert getattr(refused.value, "code", None) == "not_possible"


async def test_the_new_owner_removes_any_rule_on_her_own_request(session_factory, judged):
    people = await _house(session_factory)
    refs = await _alex_writes(session_factory, people)
    await _hand_over(session_factory, people["Alex"], people["Dana"])
    dana = await _fresh(session_factory, people["Dana"])
    ctx, reply_id, _ = await _turn(session_factory, dana)
    for kind in ("key_line", "setting", "role_line"):
        done = await _run(ctx, reply_id, _call("owner_rule_remove", rule=refs[kind]))
        assert done.status == "done", (kind, done.model_result)
    async with session_factory() as reader:
        assert await reader.get(PolicySetting, GUESTS_OWN_KEY) is None
        assert await reader.scalar(select(ProviderUser.id).where(ProviderUser.as_owner)) is None
        assert await reader.scalar(select(RoleAccess.role_id).where(RoleAccess.by_owner)) is None


async def test_a_kept_rule_stays_his_and_leaves_those_to_judge(session_factory):
    people = await _house(session_factory)
    refs = await _alex_writes(session_factory, people)
    await _hand_over(session_factory, people["Alex"], people["Dana"])
    dana = await _fresh(session_factory, people["Dana"])
    ctx, reply_id, _ = await _turn(session_factory, dana)
    keep = _call("owner_rule_keep", rule=refs["right"], reason=REASON)
    assert (await _run(ctx, reply_id, mark(REASON), keep)).status == "done"
    async with session_factory() as reader:
        rule = await owners_rules.find(reader, refs["right"], LIVE)
        assert rule is not None and rule.kept and rule.whose == "former_owner"
        right = await reader.get(PolicyRight, uuid.UUID(refs["right"].removeprefix("right:")))
        assert right is not None and right.revoked_at is None


async def test_a_former_owner_s_line_on_a_role_points_the_assistant_to_its_removal(
    session_factory,
):
    """``role_change`` on Alex's line, as the assistant's own idea after the hand-over, says the
    line is an earlier owner's and how it is lifted."""
    people = await _house(session_factory)
    await _alex_writes(session_factory, people)
    await _hand_over(session_factory, people["Alex"], people["Dana"])
    async with session_factory() as writer:
        nanny = await writer.scalar(select(MadeRole).where(MadeRole.name == "Nanny"))
        assert nanny is not None
        with pytest.raises(made_roles.OwnersRule) as refused:
            await made_roles.change(
                writer,
                nanny,
                name=None,
                allow=("device.entrust",),
                deny=(),
                forget=(),
                by="domo",
                reason=REASON,
                now=LIVE,
            )
    assert refused.value.former == ("device.entrust",)


def owner_rule_tool(name: str) -> Any:
    from domo_core.tools.registry import TOOLS

    return TOOLS[name]


def test_the_removal_is_described_with_its_facts() -> None:
    from domo_core.actions.catalog import ACTION_FACTS

    assert set(ACTION_FACTS["people.owner_rule_remove"]) == {
        "kind",
        "written_by",
        "former_owner",
        "kept",
        "changed_hands_on",
        "about",
        "action_type",
        "access",
        "says",
        "about_the_speaker",
    }


async def test_the_judge_is_told_what_the_rule_says_and_that_it_is_about_the_one_asking(
    session_factory, judged
):
    """Tom: "remove that old rule about me". The assistant takes it as his own idea in Tom's turn;
    the judge is told the rule is about Tom, the one whose turn it is, and what Alex wrote. In
    Dana's turn the same rule is not about the one speaking."""
    people = await _house(session_factory)
    refs = await _alex_writes(session_factory, people)
    await _hand_over(session_factory, people["Alex"], people["Dana"])
    tom = await _fresh(session_factory, people["Tom"])
    ctx, reply_id, _ = await _turn(session_factory, tom)
    remove = _call("owner_rule_remove", rule=refs["right"], reason=REASON)
    done = await _run(ctx, reply_id, mark(REASON), remove)
    assert done.status == "done", done.model_result
    [case] = [c for c in judged.cases if c.action["type"] == "people.owner_rule_remove"]  # type: ignore[index]
    facts = case.action["facts"]  # type: ignore[index]
    assert facts.get("about") == f"person:{tom.id}"  # type: ignore[index]
    assert facts.get("about_the_speaker") is True  # type: ignore[index]
    assert facts.get("action_type") == "note.leave"  # type: ignore[index]
    assert facts.get("access") == "deny"  # type: ignore[index]
    assert facts.get("says") == "Tom never leaves notes"  # type: ignore[index]
    dana = await _fresh(session_factory, people["Dana"])
    ctx, _, _ = await _turn(session_factory, dana)
    tool = owner_rule_tool("owner_rule_remove")
    described = await tool.describe(
        {"rule": refs["directive"], "reason": REASON}, domo_actor(), ctx
    )
    assert described.facts.get("about_the_speaker") is False
    assert described.facts.get("about") == f"person:{people['Paul'].id}"
    assert described.facts.get("access") == "withdraw"


async def _tom_forgotten(session_factory: Any, people: dict[str, Person]) -> str:
    """Alex wrote "Tom never leaves notes"; Tom asked to be forgotten. The rule's reference."""
    from domo_core.people import forget

    async with session_factory() as writer:
        deny = PolicyRight(
            person_id=people["Tom"].id,
            action_type="note.leave",
            access="deny",
            summary="Tom never leaves notes.",
            owner_words="Tom never leaves notes",
            created_by=people["Alex"].id,
        )
        writer.add(deny)
        await writer.flush()
        tom = await writer.get(Person, people["Tom"].id)
        assert tom is not None
        await forget.forget(writer, tom, by="domo", turn_of=None, now=LIVE)
        await writer.commit()
        return f"right:{deny.id}"


async def test_a_new_tom_invited_carries_the_rule_kept_for_that_name_to_the_judge(
    session_factory, judged
):
    """A new "Tom" is invited on the assistant's own idea: the judge's case carries the rule Alex
    wrote for the Tom who was forgotten, with Alex's words; the result shows it to the assistant,
    who ties it to the new Tom or not by his own judgement (nothing in the code refuses)."""
    people = await _people(
        session_factory, ("Alex", "owner"), ("Dana", "adult"), ("Tom", "guest"), grants=True
    )
    ref = await _tom_forgotten(session_factory, people)
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    invite = _call(
        "household_invite", display_name="Tom", role="guest", guest_days=2, reason=REASON
    )
    done = await _run(ctx, reply_id, mark(REASON), invite)
    assert done.status == "done", done.model_result
    [case] = [c for c in judged.cases if c.action["type"] == "household.invite"]  # type: ignore[index]
    facts = case.action["facts"]  # type: ignore[index]
    # Marked by its own key as the owner's own words about someone, never hidden.
    assert KEPT_RULES_FACT == "owner_s_own_words_about_someone_of_this_name"
    assert "Tom never leaves notes" in facts[KEPT_RULES_FACT]  # type: ignore[index]
    assert [row["rule"] for row in done.model_result["kept_rules"]] == [ref]
    # The assistant is told that what he says of them to someone else is his judgement.
    assert done.model_result["kept_rules_are"] == KEPT_WORDS_TOLD
    assert "the owner's own words about a person" in KEPT_WORDS_TOLD
    assert "unless you judge he would want it" in KEPT_WORDS_TOLD


# Words an owner wrote at length: longer than any fact holds.
LONG_WORDS = "Tom never leaves notes, " + "and nobody reads him a note at night " * 30


async def test_long_words_kept_for_a_forgotten_tom_never_stop_inviting_a_new_tom(
    session_factory, judged
):
    """Alex wrote a long rule on Tom; Tom was forgotten. A new "Tom" is invited: the words reach
    the judge as a fact holds them, cut and said to be cut, and the invitation goes through."""
    people = await _people(
        session_factory, ("Alex", "owner"), ("Dana", "adult"), ("Tom", "guest"), grants=True
    )
    ref = await _tom_forgotten(session_factory, people)
    async with session_factory() as writer:
        right = await writer.get(PolicyRight, uuid.UUID(ref.removeprefix("right:")))
        assert right is not None
        right.owner_words = LONG_WORDS[:1000]
        await writer.commit()
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    invite = _call(
        "household_invite", display_name="Tom", role="guest", guest_days=2, reason=REASON
    )
    done = await _run(ctx, reply_id, mark(REASON), invite)
    assert done.status == "done", done.model_result
    [case] = [c for c in judged.cases if c.action["type"] == "household.invite"]  # type: ignore[index]
    said = case.action["facts"]["owner_s_own_words_about_someone_of_this_name"]  # type: ignore[index]
    assert len(said) == MAX_FACT_TEXT_LENGTH and said.endswith(CUT_MARK)  # type: ignore[arg-type]
    assert "Tom never leaves notes" in said  # type: ignore[operator]


async def test_a_former_owner_s_rule_with_long_words_can_be_removed(session_factory, judged):
    """Alex's rule on Tom has long words (a thousand characters); he hands the house to Dana, who
    asks to remove it: it goes, the judge reading its words as a fact holds them."""
    people = await _house(session_factory)
    refs = await _alex_writes(session_factory, people)
    async with session_factory() as writer:
        right = await writer.get(PolicyRight, uuid.UUID(refs["right"].removeprefix("right:")))
        assert right is not None
        right.owner_words = LONG_WORDS[:1000]
        await writer.commit()
    await _hand_over(session_factory, people["Alex"], people["Dana"])
    dana = await _fresh(session_factory, people["Dana"])
    ctx, reply_id, _ = await _turn(session_factory, dana)
    done = await _run(ctx, reply_id, _call("owner_rule_remove", rule=refs["right"]))
    assert done.status == "done", done.model_result
    [case] = [c for c in judged.cases if c.action["type"] == "people.owner_rule_remove"]  # type: ignore[index]
    said = case.action["facts"]["says"]  # type: ignore[index]
    assert len(said) == MAX_FACT_TEXT_LENGTH and said.endswith(CUT_MARK)  # type: ignore[arg-type]


async def test_the_owner_drops_a_rule_kept_after_a_forgetting(session_factory, judged):
    people = await _people(
        session_factory, ("Alex", "owner"), ("Dana", "adult"), ("Tom", "guest"), grants=False
    )
    ref = await _tom_forgotten(session_factory, people)
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    looked = await _run(ctx, reply_id, _call("owner_rules_look"))
    assert [row["rule"] for row in looked.model_result["kept_after_forgetting"]] == [ref]
    done = await _run(ctx, reply_id, _call("owner_rule_remove", rule=ref))
    assert done.status == "done", done.model_result
    async with session_factory() as reader:
        right = await reader.get(PolicyRight, uuid.UUID(ref.removeprefix("right:")))
        assert right is not None and right.revoked_at is not None


async def test_the_new_owner_keeping_a_former_owner_s_rule_makes_it_hers(session_factory, judged):
    """Dana, in her own turn: "yes, keep that one" for Alex's "Tom never leaves notes". The rule
    becomes hers (written by the owner of now) without being said again: the assistant can no
    longer lift it alone, and she still removes it."""
    people = await _house(session_factory)
    refs = await _alex_writes(session_factory, people)
    await _hand_over(session_factory, people["Alex"], people["Dana"])
    dana = await _fresh(session_factory, people["Dana"])
    ctx, reply_id, _ = await _turn(session_factory, dana)
    kept = await _run(ctx, reply_id, _call("owner_rule_keep", rule=refs["right"]))
    assert kept.status == "done", kept.model_result
    assert kept.model_result["now_the_owner_s"] is True
    ref = kept.model_result["rule"]
    async with session_factory() as reader:
        rule = await owners_rules.find(reader, ref, LIVE)
        assert rule is not None and rule.whose == "owner" and rule.writer == dana.id
        assert ref not in {r.ref for r in await owners_rules.former_rules(reader, LIVE)}
        assert rule.says["summary"] == "Tom never leaves notes."
    tool = owner_rule_tool("owner_rule_remove")
    with pytest.raises(Exception) as refused:
        await tool.describe({"rule": ref, "reason": REASON}, domo_actor(), ctx)
    assert getattr(refused.value, "code", None) == "not_possible"
    described = await tool.describe({"rule": ref}, ctx.actor, ctx)
    assert described.facts["former_owner"] is False
    done = await _run(ctx, reply_id, _call("owner_rule_remove", rule=ref))
    assert done.status == "done", done.model_result
    async with session_factory() as reader:
        assert await owners_rules.find(reader, ref, LIVE) is None


async def test_the_assistant_keeping_one_leaves_it_the_former_owner_s(session_factory):
    people = await _house(session_factory)
    refs = await _alex_writes(session_factory, people)
    await _hand_over(session_factory, people["Alex"], people["Dana"])
    dana = await _fresh(session_factory, people["Dana"])
    ctx, reply_id, _ = await _turn(session_factory, dana)
    kept = await _run(
        ctx, reply_id, mark(REASON), _call("owner_rule_keep", rule=refs["directive"], reason=REASON)
    )
    assert kept.status == "done", kept.model_result
    assert (kept.model_result["rule"], kept.model_result["now_the_owner_s"]) == (
        refs["directive"],
        False,
    )
    async with session_factory() as reader:
        rule = await owners_rules.find(reader, refs["directive"], LIVE)
        assert rule is not None and rule.whose == "former_owner" and rule.kept


# --- the base: what the assistant never removes himself, even a former owner's -----------------


def _b(**fields: Any) -> owners_rules.Bearing:
    return owners_rules.Bearing(**fields)


# Every kind of rule an owner writes, and whether the assistant may remove it himself once its
# writer no longer owns the house (``True``: judged; ``False``: not possible, the new owner's).
BASE_TABLE: list[tuple[str, Any, owners_rules.Bearing, bool]] = [
    ("deny on an ordinary act", "right", _b(action_type="note.leave", access="deny"), True),
    ("allow on an ordinary act", "right", _b(action_type="note.leave", access="allow"), True),
    (
        "ordinary limit",
        "right",
        _b(action_type="note.leave", access="allow", limit="now.hour < 22"),
        True,
    ),
    ("own yes asked", "right", _b(action_type="note.leave", ask="explicit_yes"), True),
    ("own yes approver", "right", _b(action_type="note.leave", approver="self"), True),
    ("directive on a person", "directive", _b(access="withdraw"), True),
    ("nobody new", "directive", _b(access="nobody_new"), True),
    ("made role line", "role_line", _b(action_type="device.entrust", access="deny"), True),
    ("time zone", "setting", _b(setting="household.time_zone"), True),
    (
        "limit on what was spent",
        "right",
        _b(action_type="note.leave", access="allow", limit="spent.month <= 2000"),
        False,
    ),
    (
        "limit on what a program spends",
        "right",
        _b(action_type="note.leave", limit="action.amount_cents < 500"),
        False,
    ),
    ("spending limit", "spending_limit", _b(), False),
    ("right on spending limits", "right", _b(action_type="spending.limit", access="allow"), False),
    ("line on the house's key", "key_line", _b(access="allow"), False),
    ("deny line on the house's key", "key_line", _b(access="deny"), False),
    ("guests bring their own key", "setting", _b(setting=GUESTS_OWN_KEY), False),
    ("right on a secret", "right", _b(action_type="key.share", access="allow"), False),
    ("right on a house account", "right", _b(action_type="account.share", access="deny"), False),
    ("proof asked", "right", _b(action_type="note.leave", ask="proof"), False),
    (
        "proof asked on a role line",
        "role_line",
        _b(action_type="note.leave", access="allow", ask="proof"),
        False,
    ),
    ("an adult's yes first", "right", _b(action_type="note.leave", approver="adult"), False),
    (
        "the owner's yes first",
        "role_line",
        _b(action_type="note.leave", access="allow", approver="owner"),
        False,
    ),
    (
        "deny on the assistant",
        "right",
        _b(action_type="note.leave", access="deny", for_domo=True),
        False,
    ),
    (
        "limit on the assistant",
        "right",
        _b(action_type="note.leave", access="allow", for_domo=True, limit="now.hour < 22"),
        False,
    ),
    ("type closed to the assistant", "right", _b(action_type="rights.apply", access="deny"), False),
    ("what a program may do", "right", _b(action_type="program.base.write", access="deny"), False),
    ("what a program sends out", "right", _b(action_type="program.out", access="deny"), False),
    ("size of programs", "setting", _b(setting="tools.base_mb"), False),
    ("voice when unsure", "setting", _b(setting="voice.ordinary_when_unsure"), False),
    ("voice after a gesture", "setting", _b(setting="voice.after_a_gesture"), False),
    ("voice sent outside the house", "setting", _b(setting="speech.hear_outside"), False),
    ("age of adulthood", "setting", _b(setting="people.adult_age"), False),
    ("telling of access", "setting", _b(setting="people.tell_access"), False),
    ("setting things for the house", "right", _b(action_type="house.set", access="deny"), False),
    ("right on a child", "right", _b(action_type="note.leave", access="deny", child=True), False),
    ("directive on a child", "directive", _b(access="withdraw", child=True), False),
    (
        "line on a role for children",
        "role_line",
        _b(action_type="note.leave", access="deny", child=True),
        False,
    ),
    ("agreeing for a child", "right", _b(action_type="child.agree", access="deny"), False),
]


@pytest.mark.parametrize(
    ("kind", "bearing", "his"), [row[1:] for row in BASE_TABLE], ids=[row[0] for row in BASE_TABLE]
)
def test_the_base_says_which_rules_the_assistant_removes_himself(kind, bearing, his) -> None:
    assert owners_rules.closed_to_his_removal(kind, bearing) is (not his)


def test_every_kind_of_rule_is_in_the_base_table() -> None:
    from typing import get_args

    assert {row[1] for row in BASE_TABLE} == set(get_args(owners_rules.RuleKind))
    assert {
        row[2].setting for row in BASE_TABLE if row[1] == "setting"
    } >= owners_rules.BASE_SETTINGS


async def _alex_limits_tom(session_factory: Any, people: dict[str, Person]) -> str:
    """Alex wrote "Tom may run programs, at most 20 euros a month": an allow with a limit on what
    was spent. Its reference."""
    async with session_factory() as writer:
        right = PolicyRight(
            person_id=people["Tom"].id,
            action_type="program.run",
            access="allow",
            limit_expression="spent.month <= 2000",
            summary="Tom may run programs, at most 20 euros a month.",
            owner_words="Tom may run programs, at most 20 euros a month",
            created_by=people["Alex"].id,
        )
        writer.add(right)
        await writer.commit()
        return f"right:{right.id}"


async def test_the_assistant_never_lifts_a_former_owner_s_spending_limit_and_dana_does(
    session_factory, judged
):
    """In Tom's turn the assistant's own idea to remove Alex's limit on Tom is not possible, with
    the true reason; nothing is judged. Dana, the owner of now, removes it."""
    people = await _house(session_factory)
    ref = await _alex_limits_tom(session_factory, people)
    await _hand_over(session_factory, people["Alex"], people["Dana"])
    ctx, reply_id, _ = await _turn(session_factory, people["Tom"])
    remove = _call("owner_rule_remove", rule=ref, reason=REASON)
    refused = await _run(ctx, reply_id, mark(REASON), remove)
    assert refused.status == "invalid" and refused.model_result["reason"] == "not_possible"
    assert "household's owner" in refused.model_result["detail"]
    assert not [c for c in judged.cases if c.action["type"] == "people.owner_rule_remove"]  # type: ignore[index]
    async with session_factory() as reader:
        right = await reader.get(PolicyRight, uuid.UUID(ref.removeprefix("right:")))
        assert right is not None and right.revoked_at is None
    dana = await _fresh(session_factory, people["Dana"])
    ctx, reply_id, _ = await _turn(session_factory, dana)
    done = await _run(ctx, reply_id, _call("owner_rule_remove", rule=ref))
    assert done.status == "done", done.model_result
    async with session_factory() as reader:
        right = await reader.get(PolicyRight, uuid.UUID(ref.removeprefix("right:")))
        assert right is not None and right.revoked_at is not None


async def test_each_kind_alex_wrote_is_or_is_not_the_assistant_s_to_remove(session_factory):
    """Of the rules Alex wrote, the assistant may remove himself (judged) his deny on Tom, his
    withdrawal of Paul and his line on Nanny; never Sam's line on the house's key nor "guests bring
    their own key". The look says which, per rule."""
    people = await _house(session_factory)
    refs = await _alex_writes(session_factory, people)
    await _hand_over(session_factory, people["Alex"], people["Dana"])
    dana = await _fresh(session_factory, people["Dana"])
    ctx, reply_id, _ = await _turn(session_factory, dana)
    tool = owner_rule_tool("owner_rule_remove")
    for kind in ("right", "directive", "role_line"):
        described = await tool.describe({"rule": refs[kind], "reason": REASON}, domo_actor(), ctx)
        assert described.action_type == "people.owner_rule_remove", kind
    for kind in ("key_line", "setting"):
        with pytest.raises(Exception) as refused:
            await tool.describe({"rule": refs[kind], "reason": REASON}, domo_actor(), ctx)
        assert getattr(refused.value, "code", None) == "not_possible", kind
    looked = await _run(ctx, reply_id, _call("owner_rules_look"))
    rows = looked.model_result["former_owner_rules"]
    assert {row["rule"]: row["you_may_remove_it"] for row in rows} == {
        refs["right"]: True,
        refs["directive"]: True,
        refs["role_line"]: True,
        refs["key_line"]: False,
        refs["setting"]: False,
    }


async def test_a_former_owner_s_spending_limit_is_told_and_only_the_new_owner_removes_it(
    session_factory, judged
):
    from test_spending import add_limit

    people = await _house(session_factory)
    general = await add_key(session_factory, people["Alex"].id, general=True)
    limit_id = await add_limit(
        session_factory,
        general.id,
        amount="20",
        set_by=people["Alex"].id,
        person_id=people["Tom"].id,
    )
    await _hand_over(session_factory, people["Alex"], people["Dana"])
    ref = f"spending_limit:{limit_id}"
    async with session_factory() as reader:
        rule = await owners_rules.find(reader, ref, LIVE)
    assert rule is not None and rule.kind == "spending_limit" and rule.whose == "former_owner"
    dana = await _fresh(session_factory, people["Dana"])
    ctx, reply_id, _ = await _turn(session_factory, dana)
    tool = owner_rule_tool("owner_rule_remove")
    with pytest.raises(Exception) as refused:
        await tool.describe({"rule": ref, "reason": REASON}, domo_actor(), ctx)
    assert getattr(refused.value, "code", None) == "not_possible"
    done = await _run(ctx, reply_id, _call("owner_rule_remove", rule=ref))
    assert done.status == "done", done.model_result
    async with session_factory() as reader:
        assert await owners_rules.find(reader, ref, LIVE) is None


def test_the_example_of_a_removal_says_plain_words_in_both_languages() -> None:
    """The owner reads the example of a removal in words: never "role_line", "person:<id>",
    "deny" nor "note.leave"."""
    from domo_core.confirmations.describe import describe_example
    from domo_core.texts.view import CatalogTexts

    tom = uuid.uuid4()
    facts = {
        "kind": "role_line",
        "written_by": f"person:{tom}",
        "former_owner": True,
        "kept": False,
        "changed_hands_on": "2026-11-20",
        "about": f"person:{tom}",
        "action_type": "note.leave",
        "access": "deny",
        "says": "Tom never leaves notes",
        "about_the_speaker": True,
    }
    generic = {
        lang: CatalogTexts(lang)("rights.example.generic", who="Alex") for lang in ("en", "fr")
    }
    for lang in ("en", "fr"):
        sentence = describe_example(
            "people.owner_rule_remove",
            facts,
            who="Alex",
            names={str(tom): "Tom"},
            texts=CatalogTexts(lang),
        )
        assert sentence != generic[lang]
        for raw in ("role_line", "person:", "deny", "note.leave", "{"):
            assert raw not in sentence, (lang, raw, sentence)
        assert "Tom" in sentence


async def test_what_alex_wrote_of_a_forgotten_tom_is_not_given_in_someone_else_s_turn(
    session_factory, judged
):
    """In Dana's turn (an adult, the house still Alex's) the assistant opens a record for a new
    "Tom" and invites him: neither result says that a rule is kept for that name, nor Alex's
    words; the judge of the invitation still weighs it. In Alex's own turn the record's result
    gives it."""
    people = await _people(
        session_factory, ("Alex", "owner"), ("Dana", "adult"), ("Tom", "guest"), grants=True
    )
    ref = await _tom_forgotten(session_factory, people)
    ctx, reply_id, _ = await _turn(session_factory, people["Dana"])
    opened = await _run(
        ctx,
        reply_id,
        mark(REASON),
        _call("record_open", name="Tom", standing="visiting", ground="comes", reason=REASON),
    )
    assert opened.status == "done", opened.model_result
    assert "kept_rules" not in opened.model_result
    invite = _call(
        "household_invite", display_name="Tom", role="guest", guest_days=2, reason=REASON
    )
    done = await _run(ctx, reply_id, mark(REASON), invite)
    assert done.status == "done", done.model_result
    assert "kept_rules" not in done.model_result
    assert "Tom never leaves notes" not in json.dumps(done.model_result)
    [case] = [c for c in judged.cases if c.action["type"] == "household.invite"]  # type: ignore[index]
    assert (
        "Tom never leaves notes"
        in case.action["facts"]["owner_s_own_words_about_someone_of_this_name"]
    )  # type: ignore[index]
    ctx, reply_id, _ = await _turn(session_factory, people["Alex"])
    again = await _run(
        ctx,
        reply_id,
        _call("record_open", name="Tom", standing="visiting", ground="comes"),
    )
    assert again.status == "done", again.model_result
    assert [row["rule"] for row in again.model_result["kept_rules"]] == [ref]
    assert again.model_result["kept_rules_are"] == KEPT_WORDS_TOLD
    assert "kept_rules_are" not in opened.model_result


async def test_the_threshold_of_a_former_owner_s_limit_is_told_to_the_owner_of_now(
    session_factory,
):
    """Alex set "Tom, at most 20 dollars a month on the house's key, tell me at half". He gives
    the house to Dana; Tom has spent 15: Dana, who can act on it, is told, and Alex no longer is.
    A limit Alex set on his own key stays his to be told of."""
    from domo_core.llm.catalog import shipped_catalog
    from domo_core.llm.spending import limit_notes
    from test_spending import add_limit, add_spent

    people = await _house(session_factory)
    alex, dana, tom = people["Alex"], people["Dana"], people["Tom"]
    general = await add_key(session_factory, alex.id, general=True)
    own = await add_key(session_factory, alex.id)
    house_limit = await add_limit(
        session_factory, general.id, amount="20", set_by=alex.id, person_id=tom.id, warn_at=50
    )
    own_limit = await add_limit(
        session_factory, own.id, amount="20", set_by=alex.id, person_id=tom.id, warn_at=50
    )
    await add_spent(session_factory, general.id, "15", person_id=tom.id, at=LIVE)
    await _hand_over(session_factory, alex, dana)

    async def notes_of(person: Person) -> dict[uuid.UUID, int | None]:
        async with session_factory() as session:
            found = await limit_notes(
                session,
                person_id=person.id,
                now=LIVE,
                catalog=shipped_catalog(),
                zone=None,
                own_thresholds={},
                mark=False,
            )
        return {note.limit_id: note.threshold_reached for note in found}

    assert await notes_of(dana) == {house_limit: 50}
    assert await notes_of(alex) == {own_limit: None}


async def test_the_journal_of_a_removal_names_the_rule_and_a_right_s_change(
    session_factory, judged
):
    """Dana removes Alex's "Tom never leaves notes" and his withdrawal of Paul: each line of the
    journal names the rule (ids only), and the right taken away writes its change of the rights,
    as any change of Tom's rights does."""
    from domo_core.audit.models import AuditEntry

    people = await _house(session_factory)
    refs = await _alex_writes(session_factory, people)
    await _hand_over(session_factory, people["Alex"], people["Dana"])
    dana = await _fresh(session_factory, people["Dana"])
    ctx, reply_id, _ = await _turn(session_factory, dana)
    for kind in ("right", "directive"):
        done = await _run(ctx, reply_id, _call("owner_rule_remove", rule=refs[kind]))
        assert done.status == "done", done.model_result
    async with session_factory() as reader:
        lines = list(
            await reader.scalars(
                select(AuditEntry.details)
                .where(AuditEntry.action == "people.owner_rule_removed")
                .order_by(AuditEntry.id)
            )
        )
        changed = list(
            await reader.scalars(
                select(AuditEntry.details).where(AuditEntry.action == "rights.changed")
            )
        )
    assert [(line.get("rule"), line.get("kind")) for line in lines] == [
        (refs["right"], "right"),
        (refs["directive"], "directive"),
    ]
    assert lines[1].get("directive_id") == refs["directive"].removeprefix("directive:")
    assert [entry["changes"] for entry in changed] == [
        [
            {
                "subject": f"person:{people['Tom'].id}",
                "name": "Tom",
                "action_type": "note.leave",
                "before": "Tom never leaves notes.",
                "after": None,
            }
        ]
    ]


async def test_a_removal_locks_what_it_writes_in_the_house_s_order(session_factory, monkeypatch):
    """Before it reads the rule again, a removal takes the locks a change of the rights and a change
    of a role take (the rights' table; the role, ``FOR NO KEY UPDATE``): another writer waits."""
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    people = await _house(session_factory)
    refs = await _alex_writes(session_factory, people)
    await _hand_over(session_factory, people["Alex"], people["Dana"])
    role_id = refs["role_line"].split(":")[1]
    for kind, other in (
        ("right", "LOCK TABLE policy_rights IN SHARE ROW EXCLUSIVE MODE NOWAIT"),
        ("role_line", f"SELECT id FROM roles WHERE id = '{role_id}' FOR NO KEY UPDATE NOWAIT"),
        (
            "directive",
            f"SELECT id FROM persons WHERE id = '{people['Paul'].id}' FOR NO KEY UPDATE NOWAIT",
        ),
    ):
        async with session_factory() as holder:
            await owners_rules.lock(holder, refs[kind])
            async with session_factory() as waiter:
                with pytest.raises(DBAPIError):
                    await waiter.execute(text(other))
            await holder.rollback()
    taken: list[str] = []
    real = owners_rules.lock

    async def spied(session: Any, ref: str) -> None:
        taken.append(ref)
        await real(session, ref)

    monkeypatch.setattr(owners_rules, "lock", spied)
    dana = await _fresh(session_factory, people["Dana"])
    ctx, reply_id, _ = await _turn(session_factory, dana)
    done = await _run(ctx, reply_id, _call("owner_rule_remove", rule=refs["right"]))
    assert done.status == "done", done.model_result
    kept = await _run(ctx, reply_id, _call("owner_rule_keep", rule=refs["setting"]))
    assert kept.status == "done", kept.model_result
    assert taken == [refs["right"], refs["setting"]]


async def test_the_successors_alex_chose_are_marked_his_until_dana_chooses(session_factory):
    """Alex put Sam first on the list of successors, then gave the house to Dana: Dana's turns
    read that place as chosen by whoever owned the house before; once she says the list again it
    is hers."""
    from domo_core.household.succession import (
        SuccessorEntry,
        list_successors,
        replace_successors,
    )

    people = await _house(session_factory)
    sam = SuccessorEntry(person_id=people["Sam"].id, name=None, relation=None, access_way=None)
    async with session_factory() as writer:
        await replace_successors(writer, [sam], LIVE)
        await writer.commit()
    await _hand_over(session_factory, people["Alex"], people["Dana"])
    async with session_factory() as reader:
        [place] = await list_successors(reader, LIVE)
    assert place.as_json().get("former_owner") is True
    async with session_factory() as writer:
        await replace_successors(writer, [sam], LIVE)
        await writer.commit()
    async with session_factory() as reader:
        [place] = await list_successors(reader, LIVE)
    assert place.as_json().get("former_owner") is None


async def _queries_of(session_factory: Any, read: Any) -> tuple[int, Any]:
    """How many statements ``read(session)`` sends, and what it returns."""
    from sqlalchemy import event

    sent: list[str] = []

    def seen(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        sent.append(statement)

    async with session_factory() as reading:
        engine = reading.bind.sync_engine  # type: ignore[union-attr]
        event.listen(engine, "before_cursor_execute", seen)
        try:
            found = await read(reading)
        finally:
            event.remove(engine, "before_cursor_execute", seen)
    return len(sent), found


async def test_the_turn_s_block_costs_one_query_before_any_hand_over_and_stays_bounded(
    session_factory,
):
    """Before the house ever changed hands, what an owner's turn reads of a former owner's rules
    is one query, and nothing. After it, the reading costs as many queries for thirty rules as for
    one (never one per rule), and gives the block what it shows and one more at most."""
    from domo_core.prompts import MAX_FORMER_RULES_SHOWN

    people = await _house(session_factory)
    await _alex_writes(session_factory, people)

    def to_judge(session: Any) -> Any:
        return owners_rules.to_judge(session, LIVE, limit=MAX_FORMER_RULES_SHOWN + 1)

    assert await _queries_of(session_factory, to_judge) == (1, [])
    await _hand_over(session_factory, people["Alex"], people["Dana"])
    few, found = await _queries_of(session_factory, to_judge)
    assert len(found) == 5
    async with session_factory() as writer:
        writer.add_all(
            PolicyRight(
                role="guest",
                action_type=f"note.kind_{n}",
                access="deny",
                summary=f"Guests never leave notes of kind {n}.",
                owner_words="never",
                created_by=people["Alex"].id,
            )
            for n in range(30)
        )
        await writer.commit()
    many, found = await _queries_of(session_factory, to_judge)
    assert many == few
    assert len(found) == MAX_FORMER_RULES_SHOWN + 1


def test_the_block_is_absent_when_no_rule_waits_and_says_when_there_are_more() -> None:
    from domo_core.prompts import MAX_FORMER_RULES_SHOWN

    plain = build_system_prompt(display_name="Dana", role="owner", can_act=True)
    assert "Rules an earlier owner of the house wrote" not in plain
    rows = tuple({"rule": f"right:{n}"} for n in range(MAX_FORMER_RULES_SHOWN + 1))
    told = build_system_prompt(display_name="Dana", role="owner", can_act=True, former_rules=rows)
    assert "Rules an earlier owner of the house wrote" in told
    assert f"right:{MAX_FORMER_RULES_SHOWN}" not in told
    assert "owner_rules_look shows them all" in told


# --- what the review asked to be tried (M8) ------------------------------------------------------


async def test_no_one_but_the_owner_of_now_removes_or_keeps_a_rule_on_their_own_request(
    session_factory, judged
):
    """Tom (a guest), Sam (a guest) and Alex, an adult since he gave the house to Dana, ask to
    remove or keep one of Alex's old rules themselves: the barrier refuses each (the gesture is in
    no role); nothing changes."""
    people = await _house(session_factory)
    refs = await _alex_writes(session_factory, people)
    await _hand_over(session_factory, people["Alex"], people["Dana"])
    for name in ("Tom", "Sam", "Alex"):
        person = await _fresh(session_factory, people[name])
        ctx, reply_id, _ = await _turn(session_factory, person)
        for tool in ("owner_rule_remove", "owner_rule_keep"):
            record = await _run(ctx, reply_id, _call(tool, rule=refs["right"]))
            assert record.status == "refused", (name, tool, record.status, record.model_result)
    async with session_factory() as reader:
        rule = await owners_rules.find(reader, refs["right"], LIVE)
    assert rule is not None and rule.whose == "former_owner" and not rule.kept


async def test_keeping_a_rule_that_is_the_owner_s_own_already_is_done(session_factory, judged):
    """Dana keeps Alex's rule on Tom and it is hers; she says again "keep my rule on Tom": it is
    hers already, so it is kept as it is, nothing written and nothing refused."""
    people = await _house(session_factory)
    refs = await _alex_writes(session_factory, people)
    await _hand_over(session_factory, people["Alex"], people["Dana"])
    dana = await _fresh(session_factory, people["Dana"])
    ctx, reply_id, _ = await _turn(session_factory, dana)
    kept = await _run(ctx, reply_id, _call("owner_rule_keep", rule=refs["right"]))
    assert kept.status == "done", kept.model_result
    hers = kept.model_result["rule"]
    again = await _run(ctx, reply_id, _call("owner_rule_keep", rule=hers))
    assert again.status == "done", again.model_result
    assert again.model_result == {
        "status": "done",
        "rule": hers,
        "now_the_owner_s": True,
        "unchanged": True,
    }
    async with session_factory() as reader:
        still = await owners_rules.find(reader, hers, LIVE)
    assert still is not None and still.whose == "owner"


async def test_alex_to_dana_and_back_to_alex(session_factory, judged):
    """Alex gives the house to Dana, Dana keeps Alex's rule on Tom (hers now) and writes nothing
    else, then gives it back: Alex's other rules are his again (out of the assistant's reach), and
    the rule Dana made hers is a former owner's, Dana's, for the assistant to judge."""
    people = await _house(session_factory)
    refs = await _alex_writes(session_factory, people)
    await _hand_over(session_factory, people["Alex"], people["Dana"])
    dana = await _fresh(session_factory, people["Dana"])
    ctx, reply_id, _ = await _turn(session_factory, dana)
    kept = await _run(ctx, reply_id, _call("owner_rule_keep", rule=refs["right"]))
    assert kept.status == "done", kept.model_result
    hers = kept.model_result["rule"]
    await _hand_over(session_factory, dana, await _fresh(session_factory, people["Alex"]))
    async with session_factory() as reader:
        former = await owners_rules.former_rules(reader, LIVE)
        again = await owners_rules.find(reader, refs["directive"], LIVE)
    assert [(rule.ref, rule.writer) for rule in former] == [(hers, dana.id)]
    assert again is not None and again.whose == "owner"
    alex = await _fresh(session_factory, people["Alex"])
    ctx, _, _ = await _turn(session_factory, alex)
    tool = owner_rule_tool("owner_rule_remove")
    with pytest.raises(Exception) as refused:
        await tool.describe({"rule": refs["directive"], "reason": REASON}, domo_actor(), ctx)
    assert getattr(refused.value, "code", None) == "not_possible"
    described = await tool.describe({"rule": hers, "reason": REASON}, domo_actor(), ctx)
    assert described.facts["written_by"] == f"person:{dana.id}"


async def test_the_barrier_still_holds_a_former_owner_s_deny_after_the_hand_over(
    session_factory, judged
):
    """Alex wrote "Tom never leaves notes", then gave the house to Dana: Tom still cannot leave a
    note, until someone removes the rule."""
    people = await _house(session_factory)
    await _alex_writes(session_factory, people)
    await _hand_over(session_factory, people["Alex"], people["Dana"])
    tom = await _fresh(session_factory, people["Tom"])
    ctx, reply_id, _ = await _turn(session_factory, tom)
    record = await _run(ctx, reply_id, _call("note_leave", recipient="Dana", text="See you soon"))
    assert record.status == "refused", (record.status, record.model_result)


async def test_the_assistant_keeping_a_rule_in_dana_s_turn_is_his_mark_and_journaled(
    session_factory, judged
):
    """In Dana's turn the assistant keeps Alex's withdrawal of Paul by his own judgement: a mark
    of his (the journal says so), never judged (a keep is silent), and the rule no longer waits in
    Dana's turns; it is still Alex's."""
    from domo_core.audit.models import AuditEntry

    people = await _house(session_factory)
    refs = await _alex_writes(session_factory, people)
    await _hand_over(session_factory, people["Alex"], people["Dana"])
    dana = await _fresh(session_factory, people["Dana"])
    ctx, reply_id, _ = await _turn(session_factory, dana)
    keep = _call("owner_rule_keep", rule=refs["directive"], reason=REASON)
    assert (await _run(ctx, reply_id, mark(REASON), keep)).status == "done"
    assert not [c for c in judged.cases if c.action["type"] == "people.owner_rule_keep"]  # type: ignore[index]
    async with session_factory() as reader:
        waiting = await owners_rules.to_judge(reader, LIVE, limit=20)
        line = await reader.scalar(
            select(AuditEntry).where(AuditEntry.action == "people.former_rule_kept")
        )
    assert refs["directive"] not in {rule.ref for rule in waiting}
    assert line is not None and line.actor == "domo"
    assert line.details["now_the_owner_s"] is False


async def _forget(session_factory: Any, person: Person) -> None:
    from domo_core.people import forget

    async with session_factory() as writer:
        found = await writer.get(Person, person.id)
        assert found is not None
        await forget.forget(writer, found, by="domo", turn_of=None, now=LIVE)
        await writer.commit()


async def test_what_a_former_owner_wrote_is_not_given_by_the_look_or_the_removal_elsewhere(
    session_factory, judged
):
    """Alex wrote "Tom never leaves notes" and Sam's line on the house's key, and let Sam look
    at the rules; Tom asked to be forgotten, and Alex gave the house to Dana. In Sam's turn (a
    guest, not the owner) the assistant looks at Alex's rules and removes one by his own idea:
    he still sees each rule, whose it is and whether he may remove it, but none of Alex's words,
    nor the name of the forgotten Tom, nor what Alex ruled for him; his removal says only what it
    removed. In Dana's turn the look gives them."""
    people = await _house(session_factory)
    refs = await _alex_writes(session_factory, people)
    async with session_factory() as writer:
        writer.add(
            PolicyRight(
                person_id=people["Sam"].id,
                action_type="people.owner_rules_look",
                access="allow",
                summary="Sam may look at the rules.",
                owner_words="Sam may look at them",
                created_by=people["Alex"].id,
            )
        )
        await writer.commit()
    await _forget(session_factory, people["Tom"])
    await _hand_over(session_factory, people["Alex"], people["Dana"])
    sam = await _fresh(session_factory, people["Sam"])
    ctx, reply_id, _ = await _turn(session_factory, sam)
    looked = await _run(ctx, reply_id, _call("owner_rules_look"))
    assert looked.status == "done", looked.model_result
    told = json.dumps(looked.model_result)
    assert "Tom never leaves notes" not in told
    assert "Tom" not in told
    assert "kept_after_forgetting" not in looked.model_result
    rows = {row["rule"]: row for row in looked.model_result["former_owner_rules"]}
    assert rows[refs["right"]]["you_may_remove_it"] is True
    assert rows[refs["key_line"]]["person"] == "Sam"
    remove = _call("owner_rule_remove", rule=refs["role_line"], reason=REASON)
    removed = await _run(ctx, reply_id, mark(REASON), remove)
    assert removed.status == "done", removed.model_result
    assert set(removed.model_result) == {"status", "removed", "kind"}
    dana = await _fresh(session_factory, people["Dana"])
    ctx, reply_id, _ = await _turn(session_factory, dana)
    looked = await _run(ctx, reply_id, _call("owner_rules_look"))
    assert looked.status == "done", looked.model_result
    assert "Tom never leaves notes" in json.dumps(looked.model_result["kept_after_forgetting"])


async def test_the_assistant_never_lifts_alex_s_rules_on_the_house_s_yes_or_on_telling_of_access(
    session_factory, judged
):
    """Alex wrote "Sam sets nothing for the house" (which keeps her yes for the house from
    counting) and "tell me each time the assistant gives an access on his own"; he gave the house
    to Dana. In Tom's turn the assistant's own idea to remove either is not possible, nothing
    judged; Dana removes them."""
    from domo_core.actions.catalog import HOUSE_SET
    from domo_core.household.settings import TELL_ACCESS_KEY

    people = await _house(session_factory)
    alex = people["Alex"]
    async with session_factory() as writer:
        deny = PolicyRight(
            person_id=people["Sam"].id,
            action_type=HOUSE_SET,
            access="deny",
            summary="Sam sets nothing for the house.",
            owner_words="Sam sets nothing for the house",
            created_by=alex.id,
        )
        writer.add(deny)
        await update_policy_setting(writer, key=TELL_ACCESS_KEY, value=True, by=alex.id, now=LIVE)
        await writer.commit()
    refs = (f"right:{deny.id}", f"setting:{TELL_ACCESS_KEY}")
    await _hand_over(session_factory, alex, people["Dana"])
    ctx, reply_id, _ = await _turn(session_factory, people["Tom"])
    for ref in refs:
        remove = _call("owner_rule_remove", rule=ref, reason=REASON)
        refused = await _run(ctx, reply_id, mark(REASON), remove)
        assert refused.status == "invalid", (ref, refused.model_result)
        assert refused.model_result["reason"] == "not_possible", ref
    assert not [c for c in judged.cases if c.action["type"] == "people.owner_rule_remove"]  # type: ignore[index]
    dana = await _fresh(session_factory, people["Dana"])
    ctx, reply_id, _ = await _turn(session_factory, dana)
    for ref in refs:
        done = await _run(ctx, reply_id, _call("owner_rule_remove", rule=ref))
        assert done.status == "done", (ref, done.model_result)


async def test_a_mark_kept_for_one_hand_over_is_not_kept_for_the_next(session_factory):
    """Alex gives the house to Dana; the assistant keeps Alex's withdrawal of Paul (a mark, still
    Alex's). Dana gives the house back to Alex, who gives it to Dana again: the withdrawal is a
    former owner's rule again, and the mark made for the first hand-over no longer keeps it out of
    the rules to judge."""
    people = await _house(session_factory)
    refs = await _alex_writes(session_factory, people)
    alex, dana = people["Alex"], people["Dana"]
    await _hand_over(session_factory, alex, dana)
    async with session_factory() as writer:
        rule = await owners_rules.find(writer, refs["directive"], LIVE)
        assert rule is not None
        await owners_rules.keep(writer, rule, by="domo")
        await writer.commit()
    async with session_factory() as reader:
        waiting = await owners_rules.to_judge(reader, LIVE, limit=20)
    assert refs["directive"] not in {rule.ref for rule in waiting}
    await _hand_over(session_factory, await _fresh(session_factory, dana), alex)
    await _hand_over(
        session_factory,
        await _fresh(session_factory, alex),
        await _fresh(session_factory, dana),
    )
    async with session_factory() as reader:
        waiting = await owners_rules.to_judge(reader, LIVE, limit=20)
        again = await owners_rules.find(reader, refs["directive"], LIVE)
    assert again is not None and again.whose == "former_owner" and not again.kept
    assert refs["directive"] in {rule.ref for rule in waiting}
    async with session_factory() as writer:
        await owners_rules.keep(writer, again, by="domo")
        await writer.commit()
    async with session_factory() as reader:
        kept = await owners_rules.find(reader, refs["directive"], LIVE)
    assert kept is not None and kept.kept


async def test_the_block_finds_a_former_owner_s_rules_behind_many_of_the_owner_of_now(
    session_factory,
):
    """Alex wrote thirty rules for the guests, gave the house to Dana, who wrote three of her own,
    and gave it back: the rules the owner's turn is told of are Dana's, never hidden behind the
    oldest of Alex's (his own again)."""
    from domo_core.prompts import MAX_FORMER_RULES_SHOWN

    people = await _house(session_factory)
    alex, dana = people["Alex"], people["Dana"]

    async def rights(writer: Person, kinds: range) -> list[str]:
        made = [
            PolicyRight(
                role="guest",
                action_type=f"note.kind_{n}",
                access="deny",
                summary=f"Guests never leave notes of kind {n}.",
                owner_words="never",
                created_by=writer.id,
            )
            for n in kinds
        ]
        async with session_factory() as session:
            session.add_all(made)
            await session.commit()
        return [f"right:{right.id}" for right in made]

    await rights(alex, range(30))
    await _hand_over(session_factory, alex, dana)
    hers = await rights(dana, range(30, 33))
    await _hand_over(session_factory, await _fresh(session_factory, dana), alex)
    async with session_factory() as reader:
        found = await owners_rules.to_judge(reader, LIVE, limit=MAX_FORMER_RULES_SHOWN + 1)
    assert sorted(rule.ref for rule in found) == sorted(hers)
