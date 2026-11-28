"""What a turn declares to the model (``tools.families``): a core, and the families it needs or
he opened. The table decides what is declared, never what he may do."""

import json
import re
from dataclasses import asdict
from pathlib import Path

import domo_core.prompts as prompts
from domo_core.llm.types import ToolDefinition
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
    # The tool that opens a family comes with the next commit.
    assert CORE - set(TOOLS) == {"tools_open"}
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
    assert len(plain) == len(CORE) == 17
    assert all(tool.stable for tool in plain)
    # Against about 133 000 characters for the whole registry.
    assert weight(plain) < 36_000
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


def test_every_tool_the_fixed_text_or_a_core_description_names_is_core_or_listed_by_its_family():
    """Any tool name he reads anywhere leads somewhere: it is declared in every turn, or it is
    on the line of its family, which the tool that opens families tells."""
    fixed = (Path(prompts.__file__).parent / "system.md").read_text(encoding="utf-8")
    constants = "\n".join(
        value for value in vars(prompts).values() if isinstance(value, str) and value
    )
    core = "\n".join(
        json.dumps(asdict(TOOLS[name].definition), ensure_ascii=False)
        for name in TOOLS
        if name in CORE
    )
    told = families_told()
    read = _named_in(fixed) | _named_in(constants) | _named_in(core)
    # The test reads something: these names are in the texts today.
    assert {"plan_set", "note_told", "models_choose", "confirmation_amend"} <= read
    for name in sorted(read):
        family = family_of(name)
        assert name in CORE or (
            family is not None and re.search(rf"(?<![a-z_]){name}(?![a-z_])", told)
        ), f"{name} is named in a text he reads and is neither core nor told with its family"
