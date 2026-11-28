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

One table by tool name, in one file: a new tool of the code is placed here (a test fails until
it is). A tool nobody placed is declared with the core: nothing is ever hidden by an oversight.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Final

from domo_core.llm.types import ToolDefinition
from domo_core.madetools.models import OFFERED_PREFIX

# What every turn declares: what an everyday request uses. His own choices of models are here
# (``models_choose``): changing his setting himself must not cost an opening.
CORE: Final[frozenset[str]] = frozenset(
    {
        "memory_keep",
        "memory_search",
        "plan_set",
        "act_on_my_own",
        "ask_before_acting",
        "do_in_order",
        "chain_continue",
        "tool_find",
        "tool_build",
        "program_run",
        "went_wrong_note",
        "household_list",
        "models_step_up",
        "models_choose",
        "think_more",
        "shelf_look",
        "tools_open",
    }
)

# The names of the families a turn's context may call for (``conversation.prepare``).
HOUSEHOLD: Final = "household"
NOTES: Final = "notes"
REQUESTS: Final = "requests"
MODELS: Final = "models"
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
        "people, roles, invitations, names, devices, successors",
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
        "settings, rights, standing agreements, what a word is worth",
        frozenset(
            {
                "policy_show",
                "policy_update",
                "rights_propose",
                "rights_apply",
                "agreement_keep",
                "agreement_drop",
                "trust_note",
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
                "texts_note",
                "texts_for_someone",
                "texts_rewrite_language",
                "writing_choose",
            }
        ),
    ),
    Family(
        "memory",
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
    Never a tool that is not in ``allowed``: the rights decided that list."""
    wanted = {*opened, *needs}
    core = [replace(tool, stable=True) for tool in allowed if in_the_core(tool.name)]
    by_need = [
        replace(tool, stable=False)
        for family in _FAMILIES
        if family.name in wanted
        for tool in allowed
        if tool.name in family.tools
    ]
    return [*core, *by_need]
