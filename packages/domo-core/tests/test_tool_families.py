"""What a turn declares to the model (``tools.families``): a core, and the families it needs or
he opened. The table decides what is declared, never what he may do."""

import ast
import json
import re
from dataclasses import asdict, replace
from datetime import timedelta
from pathlib import Path

import domo_core.prompts as prompts
import pytest
from chat_support import CORE_WEIGHT_BUDGET
from domo_core.access.actor import Actor, as_role
from domo_core.actions.described import DescribedAction
from domo_core.conversation import prepare
from domo_core.conversation.shelf import Shelves
from domo_core.llm.adapters.anthropic import _request_tools  # pyright: ignore[reportPrivateUsage]
from domo_core.llm.types import ToolDefinition
from domo_core.tools import families
from domo_core.tools.context import InvalidArguments, ToolContext
from domo_core.tools.families import (
    CORE,
    FAMILIES,
    MAX_ABOUT,
    declared,
    families_told,
    family_of,
    in_the_core,
)
from domo_core.tools.registry import TOOLS

ALLOWED = [tool.definition for tool in TOOLS.values()]
HOUSE = ToolDefinition(
    name="t_house",
    description="Lists what is on in the house and switches a thing on or off.",
    parameters={"type": "object", "properties": {}, "additionalProperties": False},
)


def names(tools: list[ToolDefinition]) -> list[str]:
    return [tool.name for tool in tools]


def weight(tools: list[ToolDefinition]) -> int:
    """The characters of the definitions as JSON: what a call is sent of them."""
    return sum(
        len(
            json.dumps(
                {"name": t.name, "description": t.description, "parameters": t.parameters},
                ensure_ascii=False,
            )
        )
        for t in tools
    )


def test_every_tool_of_the_registry_is_core_or_in_exactly_one_family():
    for name in TOOLS:
        homes = [family.name for family in FAMILIES.values() if name in family.tools]
        assert len(homes) + (name in CORE) == 1, (
            f"place the tool {name} in tools/families.py: in CORE or in exactly one family "
            f"(found in: {['core'] if name in CORE else []} {homes})"
        )
        assert family_of(name) == (homes[0] if homes else None)
        assert in_the_core(name) is (name in CORE)


def test_no_family_names_a_tool_that_does_not_exist():
    for family in FAMILIES.values():
        assert family.tools <= set(TOOLS), (family.name, family.tools - set(TOOLS))
        assert family.tools, family.name
    assert set(TOOLS) >= CORE, CORE - set(TOOLS)
    # No name of the code starts like a tool he made: those are always core.
    assert not [name for name in TOOLS if name.startswith("t_")]


def test_the_families_are_these_in_this_order_each_told_in_few_words():
    assert list(FAMILIES) == [
        "household",
        "notes",
        "requests",
        "rules",
        "models",
        "texts",
        "memory",
        "plans",
        "my_tools",
        "going_out",
        "voice",
    ]
    for name, family in FAMILIES.items():
        assert family.name == name
        assert 0 < len(family.about) <= MAX_ABOUT, name
    told = families_told().splitlines()
    assert len(told) == len(FAMILIES)
    assert told[1] == (
        "notes (notes left for someone, and the ones you were given): "
        "note_keep, note_leave, note_list_sent, note_show, note_told, note_withdraw"
    )
    assert len(families_told()) < 2600


def test_a_plain_turn_declares_the_core_and_his_tools_only():
    plain = declared([*ALLOWED, HOUSE], opened=(), needs=())

    assert names(plain) == [*(name for name in TOOLS if name in CORE), "t_house"]
    assert len(plain) == len(CORE) + 1 == 24
    assert all(tool.stable for tool in plain)
    # Against about 133 000 characters for the whole registry: a budget, raised knowingly.
    assert weight(plain) < CORE_WEIGHT_BUDGET
    assert weight(ALLOWED) > 130_000


def test_a_need_or_an_opening_adds_its_family_after_the_core_marked_not_stable():
    plain = declared([*ALLOWED, HOUSE], opened=(), needs=())

    with_notes = declared([*ALLOWED, HOUSE], opened=(), needs={"notes"})
    assert with_notes[: len(plain)] == plain
    added = with_notes[len(plain) :]
    assert names(added) == [name for name in TOOLS if name in FAMILIES["notes"].tools]
    assert not any(tool.stable for tool in added)
    # But for the mark, a definition is declared as the registry holds it.
    assert [asdict(tool) | {"stable": True} for tool in added] == [
        asdict(TOOLS[tool.name].definition) for tool in added
    ]
    assert declared([*ALLOWED, HOUSE], opened={"notes"}, needs=()) == with_notes
    # Needed and opened at once: declared once.
    assert declared([*ALLOWED, HOUSE], opened={"notes"}, needs={"notes"}) == with_notes
    # A family that does not exist adds nothing, and breaks nothing.
    assert declared([*ALLOWED, HOUSE], opened={"cellar"}, needs=()) == plain


def test_the_order_does_not_depend_on_the_order_of_opening():
    one = declared(ALLOWED, opened=("voice", "notes"), needs=("plans",))
    other = declared(ALLOWED, opened=("notes",), needs=("plans", "voice"))

    assert one == other
    families = [family_of(tool.name) for tool in one if not in_the_core(tool.name)]
    assert list(dict.fromkeys(families)) == ["notes", "plans", "voice"]


def test_only_what_the_person_may_use_is_declared():
    """The rights decided the list: a family opened declares nothing that is not in it."""
    guest = [tool for tool in ALLOWED if tool.name not in ("note_leave", "memory_keep")]

    shown = names(declared(guest, opened={"notes"}, needs=()))

    assert "note_leave" not in shown and "memory_keep" not in shown
    assert "note_told" in shown and "memory_search" in shown
    assert declared([], opened=FAMILIES, needs=()) == []


def test_a_tool_nobody_placed_is_declared():
    new = ToolDefinition(name="brand_new", description="A new tool.", parameters={})

    plain = declared([ALLOWED[0], new, *ALLOWED[1:]], opened=(), needs=())

    assert "brand_new" in names(plain)
    assert family_of("brand_new") is None and in_the_core("brand_new")
    assert next(tool for tool in plain if tool.name == "brand_new").stable


def _named_in(text: str) -> set[str]:
    return {name for name in TOOLS if re.search(rf"(?<![a-z_]){name}(?![a-z_])", text)}


def _brought_by_need() -> set[str]:
    """The families ``conversation.prepare`` adds to a turn's needs, read from its code: every
    name of a family given to ``needs.add`` or ``needs.update`` there."""
    tree = ast.parse(Path(prepare.__file__).read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "needs"
            and node.func.attr in ("add", "update")
        ):
            for inner in ast.walk(node):
                if isinstance(inner, ast.Name) and inner.id.isupper():
                    found.add(getattr(families, inner.id))
    return found


# The families a turn's context brings by itself (``conversation.prepare``): what a line of the
# context leans on comes with the line. The others (rules, texts) come only when he opens them.
BROUGHT_BY_NEED = _brought_by_need()


def test_the_families_brought_by_need_are_read_from_the_code():
    assert {
        "household",
        "notes",
        "requests",
        "models",
        "memory",
        "plans",
        "my_tools",
        "going_out",
        "voice",
    } == BROUGHT_BY_NEED
    assert set(FAMILIES) > BROUGHT_BY_NEED


def test_every_tool_the_fixed_text_or_a_context_line_names_is_core_or_comes_by_need():
    """A tool the fixed text or a line of the context tells him to use is declared without an
    opening: it is in the core, or in a family that the turn's context brings by itself. A new
    line that names a tool of a family nothing brings fails here, until the tool is core or the
    family comes with the line (and joins the set above)."""
    fixed = (Path(prompts.__file__).parent / "system.md").read_text(encoding="utf-8")
    constants = "\n".join(
        value for value in vars(prompts).values() if isinstance(value, str) and value
    )
    read = _named_in(fixed) | _named_in(constants)
    # The test reads something: these names are in the texts today.
    assert {"note_told", "texts_note", "confirmation_amend", "house_name"} <= read
    assert set(FAMILIES) > BROUGHT_BY_NEED
    for name in sorted(read):
        assert name in CORE or family_of(name) in BROUGHT_BY_NEED, (
            f"{name} is named in a text he reads in a plain turn, and is neither core nor in "
            "a family the context brings"
        )


def test_what_he_learns_in_silence_is_core():
    """Nobody asks him to note how to write to someone, or what a word was worth: nothing would
    prompt an opening, so these are declared in every turn."""
    assert {"texts_note", "trust_note", "went_wrong_note"} <= CORE
    assert family_of("went_wrong_asked") == "memory"


# --- he opens a family himself (``tools_open``) ------------------------------------------------


async def test_what_tools_open_describes_and_tells(tool_context: ToolContext):
    tool = TOOLS["tools_open"]
    assert tool.action_type == "tools.open"
    parameters = tool.definition.parameters
    assert parameters["required"] == ["family"]
    assert parameters["properties"]["family"]["enum"] == list(FAMILIES)
    told = tool.definition.description
    # Every family with the names of its tools, and what an opening costs.
    assert told.endswith(families_told())
    for words in ("about ten minutes", "one step of the request", "outside the cache"):
        assert words in told, words
    assert "call a tool you know by its name" in told
    assert await tool.describe({"family": "notes"}, tool_context.actor, tool_context) == (
        DescribedAction("core", "tools.open", None, "read", "household")
    )
    for wrong in ({}, {"family": "cellar"}, {"family": 3}, {"family": "notes", "other": 1}):
        with pytest.raises(InvalidArguments):
            await tool.describe(wrong, tool_context.actor, tool_context)


async def test_opening_a_family_gives_its_tools_and_keeps_it_open(
    tool_context: ToolContext, chat_server
):
    shelves = Shelves(minutes=10)
    recent = shelves.recent(tool_context.conversation_id)
    ctx = replace(tool_context, recent=recent)

    outcome = await TOOLS["tools_open"].execute({"family": "notes"}, ctx)

    assert outcome.status == "done"
    assert outcome.model_result == {
        "family": "notes",
        "tools": [name for name in TOOLS if name in FAMILIES["notes"].tools],
    }
    assert ctx.opened_here == {"notes"}
    assert recent.opened(chat_server.clock()) == ("notes",)
    # Open for ten minutes after its last opening, then closed.
    assert recent.opened(chat_server.clock() + timedelta(minutes=10)) == ("notes",)
    assert recent.opened(chat_server.clock() + timedelta(minutes=11)) == ()
    # Where nothing of the conversation is kept (someone heard at another person's page), it
    # is open for the turn all the same, on every copy of its context.
    heard = replace(tool_context, recent=None, opened_here=set())
    copy = replace(heard, said="x")
    assert (await TOOLS["tools_open"].execute({"family": "voice"}, copy)).status == "done"
    assert heard.opened_here == {"voice"}


async def test_a_family_with_nothing_for_this_person_says_so(
    tool_context: ToolContext, add_member, lock_access, chat_server
):
    """What keeps a type from the person decides what they may use, never the table (the base
    and the locks, design of step 3): a family none of whose tools is theirs gives nothing, and is
    not opened."""
    sam = await add_member("Sam", "guest")
    recent = Shelves(minutes=10).recent(tool_context.conversation_id)
    ctx = replace(tool_context, person=sam, actor=Actor(sam.id, as_role(sam.role)), recent=recent)
    # A lock on one of the notes keeps it from the guest: the others are told.
    await lock_access("note.withdraw", person=sam)
    some = await TOOLS["tools_open"].execute({"family": "notes"}, ctx)
    assert some.model_result["tools"] and set(some.model_result["tools"]) < FAMILIES["notes"].tools
    assert "note_withdraw" not in some.model_result["tools"]

    for name in FAMILIES["plans"].tools:
        await lock_access(TOOLS[name].action_type, person=sam)
    outcome = await TOOLS["tools_open"].execute({"family": "plans"}, ctx)

    assert outcome.status == "failed"
    assert outcome.model_result == {
        "reason": "nothing_yours",
        "detail": "nothing of this family is yours to use here",
    }
    assert ctx.opened_here == {"notes"}
    assert recent.opened(chat_server.clock()) == ("notes",)


def test_the_marks_of_the_cache_follow():
    """After an opening the request to the provider that caches keeps two marks on its tools:
    one on the last tool of the core (the stable head stays readable from the cache), one on
    the last tool declared."""
    plain = _request_tools(declared([*ALLOWED, HOUSE], opened=(), needs=()))
    assert [tool["name"] for tool in plain if "cache_control" in tool] == ["t_house"]

    opened = _request_tools(declared([*ALLOWED, HOUSE], opened={"notes"}, needs={"voice"}))
    marked = [tool["name"] for tool in opened if "cache_control" in tool]
    assert marked == ["t_house", [name for name in TOOLS if name in FAMILIES["voice"].tools][-1]]
    # The head is the same, definition for definition, mark for mark.
    assert opened[: len(plain)] == plain


def test_a_turn_that_cannot_open_a_family_is_declared_them_all():
    """Where the tool that opens families is not the turn's (a rule took it away, a registry
    without it), nothing could ever be opened: every family is declared, as before the table."""
    without = [tool for tool in ALLOWED if tool.name != "tools_open"]

    shown = declared(without, opened=(), needs=())

    assert sorted(names(shown)) == sorted(names(without))
    core = [name for name in names(without) if name in CORE]
    assert names(shown)[: len(core)] == core
    assert [tool.stable for tool in shown] == [tool.name in CORE for tool in shown]
