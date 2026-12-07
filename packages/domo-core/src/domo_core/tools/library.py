"""``library_look``: Domo reads the sheet of one tool of his library (0.18.0, spec 3.1, decision
0028).

The turn carries the library's index, one line per tool (``madetools.library_index``); the sheet
is read on demand: what the tool is for, its operations (what each does, its risks, the argument
that carries the things it acts on, the accounts it uses), its parameters, up to three examples
(those of the build that made the version in force, or those a starter passed with), whether it
has an open address (``connected``), whether the project ships a newer version of a starter than
the one Domo kept (``newer_from_project``), and how each way went for it lately (``ways``: called
directly, or from a program, with how long and how many tokens). The tool is opened for the rest
of the turn: its definition is declared from the next call (``ToolContext.opened_tools``, read by
``conversation.turn``), as a family ``tools_open`` opens is; any tool of his is callable by its
name all the same (``ToolContext.made_tool_named``, the path ``tool_find`` relies on).

The call is Domo's own act (``ActsAsDomo``), looks at what the person may use only (a tool closed
to them is ``not_possible``, as ``tool_look``'s guard), changes nothing (``library.look``:
``actions.catalog.TOOL_READ_ACTIONS``), and is silent: never judged, never shown."""

import re
from typing import Final, Literal, cast

from domo_core.access.actor import Actor
from domo_core.actions.catalog import MADE_PREFIX
from domo_core.actions.described import DescribedAction
from domo_core.actions.open_catalog import load_policy
from domo_core.llm.types import JsonObject, ToolDefinition
from domo_core.madetools.library_index import ways_of
from domo_core.madetools.models import NAME_PATTERN, OFFERED_PREFIX, MadeToolVersion, ToolBuild
from domo_core.madetools.offered import definition_of
from domo_core.madetools.risks import RISK_WORDS, operations_of
from domo_core.madetools.service import tool_named
from domo_core.outward.service import open_for
from domo_core.policy.rights import load_rights
from domo_core.tools.context import InvalidArguments, ToolContext, ToolOutcome

LIBRARY_LOOK: Final = "library.look"
# How many examples a sheet gives at most.
EXAMPLES_SHOWN: Final = 3

_CARD: Final[JsonObject] = {"key": "action.card.done", "params": {}}
_NO_TOOL: Final = "no tool of your library has this name: the index lists them"
_CLOSED: Final = "this tool is not open to the person you are talking with"


def _name_of(arguments: JsonObject) -> str:
    """The tool's name of the household in ``arguments`` (``t_<name>`` is the same tool)."""
    if set(arguments) != {"name"} or not isinstance(arguments["name"], str):
        raise InvalidArguments("invalid", "library_look takes a tool's name, and nothing else")
    name = arguments["name"].strip().removeprefix(OFFERED_PREFIX)
    if re.fullmatch(NAME_PATTERN, name) is None:
        raise InvalidArguments("not_found", _NO_TOOL)
    return name


def _sheet_operations(raw: object) -> JsonObject:
    """What each operation does, its risks and, when it says them, the argument that carries the
    things it acts on and the accounts it uses (what to ask for when it is refused one)."""
    told: JsonObject = {}
    for name, operation in operations_of(raw).items():
        one: JsonObject = {
            "says": operation.says,
            "risks": [word for word in RISK_WORDS if getattr(operation.risks, word)],
        }
        if operation.targets is not None:
            one["targets"] = operation.targets
        if operation.accounts:
            one["accounts"] = list(operation.accounts)
        told[name] = one
    return told


class LibraryLook:
    """Read one tool's sheet, and open the tool for the rest of the turn."""

    # Domo's own act, in anyone's turn: judged with his own rights.
    acts_as_domo: Literal[True] = True

    definition = ToolDefinition(
        name="library_look",
        description=(
            "Read one tool's sheet. A simple act: call t_<name> directly. To read, choose, then "
            "act on several things: one program_run that calls domo.tool(...) — lists stay in "
            "the program. A program that worked can be kept as a tool."
        ),
        parameters={
            "type": "object",
            "properties": {"name": {"type": "string", "description": "A name of the index."}},
            "required": ["name"],
            "additionalProperties": False,
        },
    )
    action_type = LIBRARY_LOOK

    async def describe(
        self, arguments: JsonObject, actor: Actor, ctx: ToolContext
    ) -> DescribedAction:
        name = _name_of(arguments)
        return DescribedAction(
            connector="core",
            action_type=LIBRARY_LOOK,
            target=f"tool:{name}",
            effect="read",
            destination="household",
        )

    async def execute(self, arguments: JsonObject, ctx: ToolContext) -> ToolOutcome:
        name = _name_of(arguments)
        async with ctx.session_factory() as session:
            tool = await tool_named(session, name)
            if tool is None or tool.state != "ready":
                raise InvalidArguments("not_found", _NO_TOOL)
            policy = await load_policy(session)
            rights = await load_rights(session)
            if not rights.resolve(ctx.turn_subject, f"{MADE_PREFIX}{name}", policy).allowed:
                raise InvalidArguments("not_possible", _CLOSED)
            version = (
                None
                if tool.current_version_id is None
                else await session.get(MadeToolVersion, tool.current_version_id)
            )
            build = (
                None
                if version is None or version.build_id is None
                else await session.get(ToolBuild, version.build_id)
            )
            kept = None if version is None else version.checks.get("examples")
            examples = (
                list(build.examples)
                if build is not None
                else list(cast(list[object], kept))
                if isinstance(kept, list)
                else []
            )
            connected = bool(await open_for(session, name))
            ways = await ways_of(session, name)
            definition = definition_of(tool)
            sheet: JsonObject = {
                "name": tool.name,
                "description": tool.description,
                "operations": _sheet_operations(tool.operations),
                "parameters": dict(tool.parameters),
                "examples": examples[:EXAMPLES_SHOWN],
                "connected": connected,
                "newer_from_project": tool.starter_newer is not None,
                "ways": ways,
            }
        # Declared from the next call of the turn.
        ctx.opened_tools[definition.name] = definition
        return ToolOutcome(status="done", model_result=sheet, card=_CARD)
