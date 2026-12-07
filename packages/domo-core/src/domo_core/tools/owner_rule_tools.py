"""The rules an owner wrote that a former owner's hand-over left in force: ``owner_rules_look``,
``owner_rule_keep`` and ``owner_rule_remove``.

When the house changes hands, what the former owner wrote on purpose stays in force, marked as his
(``people.owners_rules``): his rights, his directives on people, his lines on the roles made for the
household and on the keys, his settings. The assistant is told of them, and judges each: go over it
with the new owner, keep it, or remove it himself. Until he has, a rule applies as it did.

Looking changes nothing. The assistant keeping one is a mark that he judged it should stay as it
is: the rule stays the former owner's, and leaves the list of those to judge. The owner of now
keeping one himself, in his own words ("yes, keep that one"), makes it his
(``owners_rules.adopt``): written by him from then on, out of the assistant's reach, without his
saying it again in full. Removing one lifts it (``owners_rules.remove``): the owner of now removes
any on his own request; the assistant removes a former owner's on his own judgement, shown and
judged as any gesture of his, the judge being told whose rule it was, when the house changed
hands, what it says, whom it is about and whether it binds the one whose turn it is (the facts).
A rule of the owner of now is never the assistant's to lift, nor is a rule of
the base, whoever wrote it (``owners_rules.closed_to_his_removal``: spending, keys and secrets, a
proof or another person's yes, a limit on him or on programs, the voice's safety, whether what is
heard leaves the house, a child): he
looks, keeps it or goes over it with the owner, who alone removes it. Whether the owner
is told is the assistant's judgement (``tell_owner``). What the tools give back is data for the
assistant: he writes every text himself.
"""

from datetime import datetime
from typing import Final
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.actor import Actor
from domo_core.actions.described import DescribedAction, cut_to_a_fact
from domo_core.audit.log import append_audit
from domo_core.llm.types import JsonObject, ToolDefinition
from domo_core.people import owners_rules, whose
from domo_core.people.acts import note_act, tell_owner_of
from domo_core.people.forget import kept_after_forgetting
from domo_core.people.owners_rules import Rule
from domo_core.tools.context import InvalidArguments, ToolContext, ToolOutcome

# What a call leaves under the reply.
_CARD: Final[JsonObject] = {"key": "action.card.done", "params": {}}
_RULE_PROPERTY: Final[JsonObject] = {
    "type": "string",
    "description": "The rule, as owner_rules_look gives it (its rule field).",
    "minLength": 1,
    "maxLength": 200,
}
_NOT_FOUND: Final = "no rule an owner wrote is in force under this reference: see owner_rules_look"
_THE_OWNERS: Final = "this rule is the household owner's: only his own request changes it"
_THE_BASE: Final = (
    "this rule guards what only the household's owner decides (spending, keys or secrets, a "
    "proof or someone else's yes, a limit on you or on programs, the voice's safety, whether what "
    "is heard leaves the house, a child): "
    "it stays until the household's owner removes it or keeps it as his own; you may go over it "
    "with him"
)


def _only(arguments: JsonObject, allowed: frozenset[str], needed: frozenset[str]) -> None:
    keys = frozenset(arguments)
    if not needed <= keys or not keys <= allowed:
        raise InvalidArguments(
            "invalid",
            f"the arguments are {', '.join(sorted(needed))} and, if needed, "
            f"{', '.join(sorted(allowed - needed))}",
        )


def _ref(arguments: JsonObject) -> str:
    value = arguments.get("rule")
    if not isinstance(value, str) or not value.strip() or len(value) > 200:
        raise InvalidArguments("invalid", "rule is the reference owner_rules_look gives")
    return value.strip()


async def _found(session: AsyncSession, ref: str, now: datetime) -> Rule:
    rule = await owners_rules.find(session, ref, now)
    if rule is None:
        raise InvalidArguments("not_found", _NOT_FOUND)
    return rule


async def _facts(session: AsyncSession, rule: Rule, ctx: ToolContext) -> dict[str, object]:
    """The facts of a gesture on ``rule``: its kind, who wrote it, whether a former owner did, the
    day the house last changed hands (``None`` if never), whom it is about, its action type and
    access (for a directive, its kind), the words it was written with (data, its writer's), and
    whether it binds the one whose turn it is (none in a turn of the assistant's own)."""
    handed = await owners_rules.changed_hands_at(session)
    speaker = None if ctx.on_his_own else ctx.person
    return {
        "kind": rule.kind,
        "written_by": f"person:{rule.writer}",
        "former_owner": rule.whose == "former_owner",
        "kept": rule.kept,
        "changed_hands_on": None if handed is None else handed.date().isoformat(),
        "about": rule.about,
        "action_type": rule.bearing.action_type,
        "access": rule.bearing.access,
        # As a fact holds them: cut, and said so, past its length.
        "says": cut_to_a_fact(rule.words),
        "about_the_speaker": owners_rules.speaks_of(rule, speaker),
    }


def _the_owner_or_his_own(arguments: JsonObject, actor: Actor, rule: Rule) -> None:
    """A rule of the owner of now is changed only by his own request, and so is a rule of the base
    whoever wrote it (``owners_rules.closed_to_his_removal``): the assistant's own idea on one is
    ``not_possible``. Anyone else's call goes on: the rules say whether it is theirs."""
    if actor.subject != "domo":
        return
    if rule.whose == "owner":
        raise InvalidArguments("not_possible", _THE_OWNERS)
    if not rule.his_to_remove:
        raise InvalidArguments("not_possible", _THE_BASE)


class OwnerRulesLook:
    """Look at the rules a former owner wrote that are still in force."""

    definition = ToolDefinition(
        name="owner_rules_look",
        description=(
            "Look at the rules an earlier owner of the house wrote that are still in force "
            "(rights, directives on people, lines on roles or keys, settings, spending limits): "
            "each with its "
            "reference, what it says, who wrote it, whether you kept it and whether you may "
            "remove it yourself. They apply as written "
            "until someone changes them; whether to go over one with the household's owner, keep "
            "it (owner_rule_keep) or remove it (owner_rule_remove) is your judgement. Also what "
            "an owner ruled for people who asked to be forgotten, with the name each had."
        ),
        parameters={"type": "object", "properties": {}, "additionalProperties": False},
    )
    action_type = "people.owner_rules_look"

    async def describe(
        self, arguments: JsonObject, actor: Actor, ctx: ToolContext
    ) -> DescribedAction:
        _only(arguments, frozenset(), frozenset())
        return DescribedAction(
            connector="core",
            action_type=self.action_type,
            target=None,
            effect="read",
            destination="household",
        )

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        now = ctx.clock()
        async with ctx.session_factory() as session:
            rules = await owners_rules.former_rules(session, now)
            handed = await owners_rules.changed_hands_at(session)
            # The owner's words, and what he ruled for a name, only where they may be read: in the
            # owner's turns and the assistant's own (``whose.reads_the_owner_s_words``).
            words = whose.reads_the_owner_s_words(ctx)
            listed: JsonObject = {
                "former_owner_rules": [
                    rule.as_json() if words else rule.as_json_without_words() for rule in rules
                ],
                "changed_hands_at": None if handed is None else handed.isoformat(),
            }
            if words:
                # What an owner ruled for people who asked to be forgotten, with the name each had.
                listed["kept_after_forgetting"] = await kept_after_forgetting(session, now)
        return ToolOutcome(status="done", model_result=listed, card=_CARD)


class OwnerRuleKeep:
    """Keep a former owner's rule as it is."""

    definition = ToolDefinition(
        name="owner_rule_keep",
        description=(
            "Keep a rule an earlier owner of the house wrote as it is. When you judged it should "
            "stay, it stays in force, still his, and leaves the rules you have to judge. When the "
            "household's owner says to keep it, it becomes his own rule. " + whose.HIS_OWN_IDEA
        ),
        parameters={
            "type": "object",
            "properties": {"rule": _RULE_PROPERTY, "reason": whose.REASON_PROPERTY},
            "required": ["rule"],
            "additionalProperties": False,
        },
    )
    action_type = "people.owner_rule_keep"

    async def describe(
        self, arguments: JsonObject, actor: Actor, ctx: ToolContext
    ) -> DescribedAction:
        _only(arguments, frozenset({"rule", "reason"}), frozenset({"rule"}))
        whose.check(arguments, actor)
        ref = _ref(arguments)
        async with ctx.session_factory() as session:
            await _found(session, ref, ctx.clock())
        return DescribedAction(
            connector="core",
            action_type=self.action_type,
            target=f"rule:{ref}",
            effect="self_profile",
            destination="household",
        )

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        ref = _ref(arguments)
        by = whose.by(arguments, ctx)
        async with ctx.session_factory() as session:
            # What keeping it writes is locked first, then the rule is read again.
            await owners_rules.lock(session, ref)
            rule = await _found(session, ref, ctx.clock())
            if rule.whose == "owner":
                # The owner's own already: kept as it is, nothing to write.
                unchanged: JsonObject = {"rule": ref, "now_the_owner_s": True, "unchanged": True}
                return ToolOutcome(status="done", model_result=unchanged, card=_CARD)
            theirs = whose.by_the_owner(arguments, ctx)
            if theirs:
                # The owner of now keeps it himself: his rule from now on.
                kept = await owners_rules.adopt(
                    session, rule, owner=ctx.acting.person_id, now=ctx.clock()
                )
            else:
                await owners_rules.keep(session, rule, by=by)
                kept = ref
            await append_audit(
                session,
                actor=by,
                action="people.former_rule_kept",
                details={"rule": ref, "kept_as": kept, "now_the_owner_s": theirs},
            )
            await session.commit()
        result: JsonObject = {"rule": kept, "now_the_owner_s": theirs}
        return ToolOutcome(status="done", model_result=result, card=_CARD)


class OwnerRuleRemove:
    """Remove a rule an owner wrote: a former owner's, or on the owner's own request."""

    definition = ToolDefinition(
        name="owner_rule_remove",
        description=(
            "Remove a rule an earlier owner of the house wrote, when you judge it should go, or "
            "any rule the household's owner asks to remove himself (see owner_rules_look): it no "
            "longer applies. A directive lifted gives nothing back; a line of a role or of a key "
            "goes, and the role's base or the key's other lines decide again; a setting goes back "
            "to what it is by default. A rule of the household's owner of now is his alone to "
            "change, and so is one owner_rules_look says you may not remove yourself (it guards "
            "spending, keys, a proof, a limit on you, a child...). "
            + whose.TELL_OWNER_IS_YOURS
            + " "
            + whose.HIS_OWN_IDEA
        ),
        parameters={
            "type": "object",
            "properties": {
                "rule": _RULE_PROPERTY,
                "reason": whose.REASON_PROPERTY,
                "tell_owner": whose.TELL_OWNER_PROPERTY,
            },
            "required": ["rule"],
            "additionalProperties": False,
        },
    )
    action_type = "people.owner_rule_remove"

    async def describe(
        self, arguments: JsonObject, actor: Actor, ctx: ToolContext
    ) -> DescribedAction:
        _only(arguments, frozenset({"rule", "reason", "tell_owner"}), frozenset({"rule"}))
        whose.check(arguments, actor)
        whose.tells_the_owner(arguments, actor)
        ref = _ref(arguments)
        async with ctx.session_factory() as session:
            rule = await _found(session, ref, ctx.clock())
            _the_owner_or_his_own(arguments, actor, rule)
            facts = await _facts(session, rule, ctx)
        return DescribedAction(
            connector="core",
            action_type=self.action_type,
            target=f"rule:{ref}",
            effect="permissions",
            destination="household",
            facts=facts,  # type: ignore[arg-type]
        )

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        # One reading of the clock: the act is found again by its time (``tell_owner_of``).
        now = ctx.clock()
        ref = _ref(arguments)
        by = whose.by(arguments, ctx)
        async with ctx.session_factory() as session:
            # What removing it writes is locked first, then the rule is read again.
            await owners_rules.lock(session, ref)
            rule = await _found(session, ref, now)
            _the_owner_or_his_own(arguments, ctx.acting, rule)
            await owners_rules.remove(session, rule, by=by, now=now)
            kind, _, rest = ref.partition(":")
            await note_act(
                session,
                act="owner_rule_removed",
                by=by,
                reason=whose.reason_of(arguments),
                turn_of=whose.turn_of(arguments, ctx),
                directive_id=UUID(rest) if kind == "directive" else None,
                role_id=UUID(rest.partition(":")[0]) if kind == "role_line" else None,
                rule=ref,
                rule_kind=rule.kind,
                now=now,
            )
            owner = (
                await tell_owner_of(
                    session,
                    "owner_rule_removed",
                    knows=lambda one: whose.owner_knows(ctx, one),
                    now=now,
                )
                if whose.tells_the_owner(arguments, ctx.acting)
                else None
            )
            await session.commit()
        if owner is not None and ctx.notify is not None:
            ctx.notify(owner)
        removed: JsonObject = {
            "removed": ref,
            "kind": rule.kind,
            **(rule.says if whose.reads_the_owner_s_words(ctx) else {}),
        }
        return ToolOutcome(status="done", model_result=removed, card=_CARD)
