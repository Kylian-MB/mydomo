"""The tools a turn declares to the model: a core, and families that come by need.

A turn used to declare every tool the person may use, about a hundred definitions in every call.
It now declares a core (what an everyday request uses, and every tool the assistant made
himself: a plain act on the house must never wait for an opening) and, after it, the families the
turn needs: those its context calls for (``conversation.prepare``: a request that waits, notes to
tell, a spoken turn...) and those he opened himself lately (``tools_open``, kept about ten
minutes: ``conversation.shelf.Recent``).

This table decides what is *declared*, never what he may do. Rights, the yes judge, the spending
limits and the owner's rules are decided at the call, on the whole registry, exactly as before:
a tool that is his to use and was not declared still runs when he calls it by its name
(``conversation.execution.handle_tool_call``), and ``tools_open`` lists every family with the
names of its tools, so that any name he reads anywhere leads to its family.

``tools_open`` (``ToolsOpen``) opens a family: its tools are declared from the next call of
the turn, and for about ten minutes in the conversation. A tool called by its name without
having been declared runs all the same; called with wrong arguments, it answers with its
parameters and its family opens (``open_family``, ``conversation.turn``).

One table by tool name, in one file: a new tool of the code is placed here (a test fails until
it is). A tool nobody placed is declared with the core: nothing is ever hidden by an oversight.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Final

from domo_core.access.actor import Actor
from domo_core.actions.described import DescribedAction
from domo_core.llm.types import JsonObject, ToolDefinition
from domo_core.madetools.models import OFFERED_PREFIX
from domo_core.policy.rights import load_rights
from domo_core.tools.context import InvalidArguments, ToolContext, ToolOutcome, tools_for

# The tool that opens a family (``ToolsOpen``).
TOOLS_OPEN: Final = "tools_open"

# What every turn declares: what an everyday request uses. His own choices of models are here
# (``models_choose``): changing his setting himself must not cost an opening.
CORE: Final[frozenset[str]] = frozenset(
    {
        "memory_keep",
        "memory_search",
        "plan_set",
        "act_on_my_own",
        "emergency",
        "ask_before_acting",
        "do_in_order",
        "chain_continue",
        "tool_find",
        "tool_build",
        "program_run",
        "went_wrong_note",
        # What he learns in silence: nobody asks for it, so nothing would prompt an opening.
        "texts_note",
        "trust_note",
        "household_list",
        "models_step_up",
        "models_choose",
        "think_more",
        "shelf_look",
        # The house's things and places: a plain act on the house starts by finding them.
        "world_look",
        "world_set",
        # The library: the turn carries its index, a sheet is read when needed (decision 0028).
        "library_look",
        TOOLS_OPEN,
    }
)

# The names of the families a turn's context may call for (``conversation.prepare``).
HOUSEHOLD: Final = "household"
NOTES: Final = "notes"
REQUESTS: Final = "requests"
MODELS: Final = "models"
MEMORY: Final = "memory"
PLANS: Final = "plans"
MY_TOOLS: Final = "my_tools"
GOING_OUT: Final = "going_out"
VOICE: Final = "voice"

# The longest a family says what it is about (it is told with every family's tools).
MAX_ABOUT: Final = 60


@dataclass(frozen=True)
class Family:
    """A family of tools: its name, what it is about in a few words, and the names of its
    tools."""

    name: str
    about: str
    tools: frozenset[str]


_FAMILIES: Final[tuple[Family, ...]] = (
    Family(
        HOUSEHOLD,
        "people, records, roles, access, names, devices, successors",
        frozenset(
            {
                "profile_rename",
                "household_leave",
                "household_invite",
                "household_change_role",
                "household_remove",
                "household_cancel_invitation",
                "invitation_link_again",
                "household_bring_back",
                "household_transfer_ownership",
                "house_name",
                "domo_name",
                "nickname_keep",
                "nickname_forget",
                "device_entrust",
                "device_list",
                "device_remove",
                "successors_show",
                "successors_set",
                "successors_note_death",
                "successors_undo_death",
                # The people the assistant makes himself: records and what links them, the roles
                # he makes, the access he promises, the owner's directives on people.
                "invitation_link_show",
                "invitation_send",
                "record_open",
                "record_complete",
                "record_look",
                "record_erase",
                "record_forget",
                "forget_me",
                "records_merge",
                "records_split",
                "access_mistake",
                "link_note",
                "link_drop",
                "role_create",
                "role_change",
                "role_delete",
                "roles_look",
                "access_promise",
                "promise_keep",
                "promise_drop",
                "promises_look",
                "directive_set",
                "directive_lift",
                "directives_look",
                # The rules a former owner wrote, left in force by a hand-over of the house.
                "owner_rules_look",
                "owner_rule_keep",
                "owner_rule_remove",
            }
        ),
    ),
    Family(
        NOTES,
        "notes left for someone, and the ones you were given",
        frozenset(
            {"note_leave", "note_list_sent", "note_withdraw", "note_keep", "note_told", "note_show"}
        ),
    ),
    Family(
        REQUESTS,
        "requests that wait for a yes: remind, lapse, change",
        frozenset(
            {
                "confirmation_remind",
                "confirmation_expire",
                "confirmation_require_explicit",
                "confirmation_amend",
                "asking_agreed",
            }
        ),
    ),
    Family(
        "rules",
        "settings, rights, access given and locks, standing agreements, what a word is worth",
        frozenset(
            {
                "access_look",
                "access_give",
                "access_withdraw",
                "lock_set",
                "lock_lift",
                "policy_show",
                "policy_update",
                "rights_propose",
                "rights_apply",
                "agreement_keep",
                "agreement_drop",
                "trust_look",
                "trust_correct",
            }
        ),
    ),
    Family(
        MODELS,
        "keys, spending and its limits, the levels of models",
        frozenset(
            {
                "model_rekey",
                "key_add",
                "key_remove",
                "key_share",
                "key_limit",
                "key_admin",
                "spending_show",
                "keys_house",
                "models_set_level",
                "models_refresh",
            }
        ),
    ),
    Family(
        "texts",
        "the texts people read: find, rewrite, language, writing",
        frozenset(
            {
                "texts_find",
                "texts_rewrite",
                "texts_restore",
                "texts_language",
                "texts_for_someone",
                "texts_rewrite_language",
                "writing_choose",
            }
        ),
    ),
    Family(
        MEMORY,
        "change or forget a memory, what went wrong and was asked",
        frozenset({"memory_change", "memory_forget", "went_wrong_asked"}),
    ),
    Family(
        PLANS,
        "change or cancel a plan, how a message was delivered",
        frozenset({"plan_change", "plan_cancel", "delivery_look"}),
    ),
    Family(
        MY_TOOLS,
        "your own tools: change, remove, look, time, bounds, upkeep",
        frozenset(
            {
                "tool_change",
                "tool_remove",
                "tool_look",
                "tool_launch_when",
                "tools_settings",
                "tool_set",
                "tool_back",
                "tool_check",
                "tool_take_starter",
            }
        ),
    ),
    Family(
        GOING_OUT,
        "addresses your programs reach, accounts they use",
        frozenset(
            {
                "address_open",
                "address_close",
                "addresses_look",
                "account_ask",
                "account_remove",
                "account_share",
                "accounts_look",
            }
        ),
    ),
    Family(
        VOICE,
        "spoken phrase, stop listening, a voice to unlearn",
        frozenset(
            {
                "spoken_phrase_agree",
                "spoken_phrase_change",
                "spoken_phrase_remove",
                "voice_stop_listening",
                "voice_unlearn",
                "speaker_manner_note",
            }
        ),
    ),
)

# The families, by name, in the order they are declared in and told in.
FAMILIES: Final[Mapping[str, Family]] = MappingProxyType(
    {family.name: family for family in _FAMILIES}
)

_FAMILY_OF: Final[Mapping[str, str]] = MappingProxyType(
    {tool: family.name for family in _FAMILIES for tool in sorted(family.tools)}
)


def family_of(name: str) -> str | None:
    """The family the tool ``name`` is in; ``None`` for a tool of the core, one the assistant
    made, and one nobody placed."""
    return _FAMILY_OF.get(name)


def in_the_core(name: str) -> bool:
    """Whether the tool ``name`` is declared in every turn: a tool of the core, one the
    assistant made (``t_<name>``), or one nobody placed in a family."""
    return name in CORE or name.startswith(OFFERED_PREFIX) or name not in _FAMILY_OF


def families_told() -> str:
    """Every family with the names of its tools, one line each: ``<name> (<about>): <tools>``.
    Any tool name he reads anywhere is in the core or on one of these lines."""
    return "\n".join(
        f"{family.name} ({family.about}): {', '.join(sorted(family.tools))}" for family in _FAMILIES
    )


def declared(
    allowed: Sequence[ToolDefinition], *, opened: Collection[str], needs: Collection[str]
) -> list[ToolDefinition]:
    """What a call declares among ``allowed`` (the tools the person may use, in the registry's
    order): the core first, in that order and marked stable (the same head in every call, which
    a provider's cache keeps), then, in the families' own order whatever the order they were
    opened in, the allowed tools of each family in ``opened`` or ``needs``, marked not stable.
    Never a tool that is not in ``allowed``: the rights decided that list.

    A turn that is not offered ``tools_open`` (a rule took it away, or its registry does not
    hold it) could never open a family: it is declared every family, as before this table."""
    wanted = {*opened, *needs}
    if not any(tool.name == TOOLS_OPEN for tool in allowed):
        wanted = set(FAMILIES)
    core = [replace(tool, stable=True) for tool in allowed if in_the_core(tool.name)]
    by_need = [
        replace(tool, stable=False)
        for family in _FAMILIES
        if family.name in wanted
        for tool in allowed
        if tool.name in family.tools
    ]
    return [*core, *by_need]


TOOLS_OPEN_ACTION_TYPE: Final = "tools.open"

# A silent act of his: no card of its own (``catalog.SILENT_ACTIONS``).
_SILENT_CARD: Final[JsonObject] = {"key": "action.card.done", "params": {}}


def open_family(ctx: ToolContext, family: str) -> None:
    """The family ``family`` is open from now: in this turn (``ToolContext.opened_here``) and,
    where something of the conversation is kept, for about ten minutes
    (``conversation.shelf.Recent``)."""
    ctx.opened_here.add(family)
    if ctx.recent is not None:
        ctx.recent.open_family(family, ctx.clock())


def _family_of_a_call(arguments: JsonObject) -> Family:
    if set(arguments) != {"family"}:
        raise InvalidArguments("invalid", "tools_open takes a family, and nothing else")
    name: object = arguments["family"]
    family = FAMILIES.get(name) if isinstance(name, str) else None
    if family is None:
        raise InvalidArguments("invalid", f"family must be one of: {', '.join(FAMILIES)}")
    return family


class ToolsOpen:
    """Open a family of tools (see the module docstring)."""

    definition = ToolDefinition(
        name=TOOLS_OPEN,
        description=(
            "You are shown a few tools; the others come by family: open one when you need it, "
            "it stays open about ten minutes. Opening takes one step of the request and costs "
            "one re-read of it outside the cache. You may also call a tool you know by its "
            "name: if the call is wrong you are given its parameters. What a tool does is still "
            "decided when you call it, as always. The families and their tools:\n" + families_told()
        ),
        parameters={
            "type": "object",
            "properties": {
                "family": {
                    "type": "string",
                    "enum": list(FAMILIES),
                    "description": "The family to open.",
                }
            },
            "required": ["family"],
            "additionalProperties": False,
        },
    )
    action_type = TOOLS_OPEN_ACTION_TYPE

    async def describe(
        self, arguments: JsonObject, actor: Actor, ctx: ToolContext
    ) -> DescribedAction:
        _family_of_a_call(arguments)
        return DescribedAction(
            connector="core",
            action_type=TOOLS_OPEN_ACTION_TYPE,
            target=None,
            effect="read",
            destination="household",
        )

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        family = _family_of_a_call(arguments)
        async with ctx.session_factory() as session:
            rights = await load_rights(session)
        # What the person may use, as a turn is offered it: the rights decide, never this table.
        theirs = [
            tool.name
            for tool in tools_for(
                ctx.actor, ctx.registry, ctx.policy, rights=rights, on_his_own=ctx.on_his_own
            )
            if tool.name in family.tools
        ]
        if not theirs:
            return ToolOutcome(
                status="failed",
                model_result={
                    "reason": "nothing_yours",
                    "detail": "nothing of this family is yours to use here",
                },
                card=_SILENT_CARD,
            )
        open_family(ctx, family.name)
        return ToolOutcome(
            status="done",
            model_result={"family": family.name, "tools": theirs},
            card=_SILENT_CARD,
        )
