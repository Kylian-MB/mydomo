"""The library's index, and the ways a request took (0.18.0, spec 3.1, decision 0028).

Every tool, the project's starters and Domo's own, is one library. A turn carries its index
(``index_of``): a head line that says how to use it, then one line per ready tool the person may
use, by name. A starter's line is its sheet's (``madetools.starters``): its ``connect`` line while
no address is open for it (``connected_tools``), its ``line`` after; a tool of Domo's is the first
sentence of its description, ``MAX_LINE`` characters at most, quoted as data (``quoted``: a
description comes from the model that wrote the tool, which may have carried a person's or the
outside's words, so it stays inside its quotes and can never pass for a line of the code). A
starter's lines are the project's own, given as they are. The index holds no time and no count:
it is the same bytes while no tool changes, so that the provider's cache keeps it (it comes right
after the fixed text, ``prompts.build_system_prompt``). ``library_for`` reads it for someone as
they are now (a turn whose person changed role reads it again).

The code notes the way each request took (``note_way``, at the end of a turn that launched a tool
or ran a program, ``conversation.turn``): the tools called by their name (``direct``), a program
run by hand (``program``: the tools it names in its code, ``tools_named_in``, read, never run), or
both; how long the turn took and the tokens of the conversation's model. ``ways_of`` gives, for one
tool, how many times each way was taken in the last ``WAYS_KEPT_DAYS`` days and its median time and
tokens: ``library_look`` tells it, so that Domo learns which way is best in this house. A row is
kept ``WAYS_KEPT_DAYS`` days: older ones go when a new one is written. Times are the database's
own (``clock_timestamp``) on both sides."""

import json
import re
import statistics
import uuid
from collections.abc import Collection, Mapping, Sequence, Set
from datetime import timedelta
from functools import cache
from typing import Final

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.access.actor import Actor
from domo_core.actions.catalog import MADE_PREFIX, PolicyTables
from domo_core.llm.types import JsonObject
from domo_core.madetools.models import MadeTool, RequestWay, RequestWayKind
from domo_core.outward.models import OpenAddress
from domo_core.policy.rights import RightsTable
from domo_core.prompts import sendable

# The head line of the index: what the library is and how to use it (the fixed text says nothing
# of it: the consigne is full, spec 3.7).
HEAD: Final = (
    "Your tools (library_look gives one's sheet; t_<name> calls it, domo.tool in a program):"
)
# The longest line of one tool, past its name.
MAX_LINE: Final = 80
# How long the ways are kept, and the span ``ways_of`` reads.
WAYS_KEPT_DAYS: Final = 30
_KEPT: Final = timedelta(days=WAYS_KEPT_DAYS)
# How many of a tool's latest ways ``ways_of`` reads at most.
WAYS_READ_AT_MOST: Final = 500

_UNSEEN: Final = re.compile(r"[\s\x00-\x1f\x7f]+")
_FIRST_SENTENCE: Final = re.compile(r"^(.*?[.!?])(?=\s|$)")
# A tool a program launches: ``domo.tool("<name>", ...)`` with the name written out.
_NAMED_IN_A_PROGRAM: Final = re.compile(r"""domo\.tool\(\s*["']([a-z][a-z0-9_]{0,39})["']""")


@cache
def _starter_lines() -> Mapping[str, tuple[str, str]]:
    """Each starter's ``line`` and ``connect`` line, by name, as the project ships them (read
    once: the shipped files do not change while the core runs)."""
    # Here: the starters' module reaches the turns, which read this one.
    from domo_core.madetools.starters import shipped

    return {
        starter.name: (str(starter.sheet["line"]), str(starter.sheet["connect"]))
        for starter in shipped()
    }


def _one_line(words: str) -> str:
    """``words`` on one line: every run of spaces, line breaks and control characters is one
    space."""
    return _UNSEEN.sub(" ", words).strip()


def _cut(words: str) -> str:
    """``words``, ``MAX_LINE`` characters at most (an ellipsis says it was cut)."""
    if len(words) <= MAX_LINE:
        return words
    return f"{words[: MAX_LINE - 1].rstrip()}…"


def line_of(tool: MadeTool, connected: Set[str]) -> str:
    """The line of ``tool`` in the index, without its name: a starter's ``connect`` line while it
    is not connected, its ``line`` once it is; else the first sentence of its description."""
    lines = _starter_lines().get(tool.name) if tool.origin == "starter" else None
    if lines is not None:
        line, connect = lines
        return _cut(_one_line(line if tool.name in connected else connect))
    described = _one_line(tool.description)
    first = _FIRST_SENTENCE.match(described)
    return quoted(_cut(described if first is None else first.group(1)))


def quoted(words: str) -> str:
    """``words`` as data in a line of the context: sendable, inside its quotes, its own quotes
    and backslashes escaped (as ``prompts`` quotes what a person wrote)."""
    return json.dumps(sendable(words), ensure_ascii=False)


def index_of(tools: Sequence[MadeTool], connected: Set[str]) -> str:
    """The index of ``tools`` (the ready tools the person may use): the head line, then
    ``<name>: <line>`` for each, by name; ``""`` when there is none. ``connected`` names the
    tools that have an open address."""
    if not tools:
        return ""
    lines = [
        f"{tool.name}: {line_of(tool, connected)}" for tool in sorted(tools, key=lambda t: t.name)
    ]
    return "\n".join([HEAD, *lines])


async def connected_tools(session: AsyncSession) -> frozenset[str]:
    """The names of the tools that have an open address (``outward.service.open_for``)."""
    found = await session.scalars(
        select(OpenAddress.tool_name)
        .where(OpenAddress.closed_at.is_(None), OpenAddress.tool_name.is_not(None))
        .distinct()
    )
    return frozenset(name for name in found if name is not None)


async def library_for(
    session: AsyncSession, launcher: Actor, rights: RightsTable, policy: PolicyTables
) -> str:
    """The index of every ready tool ``launcher`` may launch (``made.<name>``, as the rights in
    force resolve it), with which are connected."""
    # Here: the service reaches the launches, which reach the turns that read this module.
    from domo_core.madetools.service import ready_tools

    tools = [
        tool
        for tool in await ready_tools(session)
        if rights.resolve(launcher, f"{MADE_PREFIX}{tool.name}", policy).allowed
    ]
    return index_of(tools, await connected_tools(session))


def tools_named_in(code: str) -> list[str]:
    """The tools a program's ``code`` launches by a name written out (``domo.tool("<name>",
    ...)``), each once, by name. Read, never run: a name built while it runs is not seen."""
    return sorted(set(_NAMED_IN_A_PROGRAM.findall(code)))


def way_of(*, direct: bool, program: bool) -> RequestWayKind:
    """The way of a request that called tools by their name (``direct``), ran a program
    (``program``), both or neither."""
    if direct and program:
        return "both"
    return "direct" if direct else "program" if program else "none"


async def note_way(
    session: AsyncSession,
    message_id: uuid.UUID,
    *,
    way: RequestWayKind,
    tools: Collection[str],
    seconds: float,
    tokens_in: int,
    tokens_out: int,
) -> None:
    """Note the way of the request answered by the reply ``message_id``, and let go of the ways
    older than ``WAYS_KEPT_DAYS``. Flushes, never commits."""
    await session.execute(delete(RequestWay).where(RequestWay.at < func.clock_timestamp() - _KEPT))
    session.add(
        RequestWay(
            message_id=message_id,
            way=way,
            tools=sorted(set(tools)),
            seconds=max(seconds, 0.0),
            tokens_in=max(tokens_in, 0),
            tokens_out=max(tokens_out, 0),
        )
    )
    await session.flush()


def _measured(rows: Sequence[RequestWay]) -> JsonObject:
    """How many ``rows``, and their median seconds and tokens (in and out) when there are any."""
    if not rows:
        return {"times": 0}
    return {
        "times": len(rows),
        "median_s": round(statistics.median(row.seconds for row in rows), 2),
        "median_tokens": round(statistics.median(row.tokens_in + row.tokens_out for row in rows)),
    }


async def ways_of(session: AsyncSession, name: str) -> JsonObject:
    """The ways the requests that used the tool ``name`` took in the last ``WAYS_KEPT_DAYS``
    days (``WAYS_READ_AT_MOST`` of the latest at most): ``direct`` and ``program``, a request that
    took both counted in each."""
    rows = list(
        await session.scalars(
            select(RequestWay)
            .where(
                RequestWay.tools.contains([name]),
                RequestWay.at >= func.clock_timestamp() - _KEPT,
            )
            .order_by(RequestWay.at.desc())
            .limit(WAYS_READ_AT_MOST)
        )
    )
    return {
        "direct": _measured([row for row in rows if row.way in ("direct", "both")]),
        "program": _measured([row for row in rows if row.way in ("program", "both")]),
    }
