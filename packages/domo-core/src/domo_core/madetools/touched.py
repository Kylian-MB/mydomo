"""What a call of a tool of the assistant's touches in the world, whatever started it: a call in
a turn (``madetools.offered``), a launch a trigger, a program or the code makes
(``madetools.launch``), and every operation its program begins (``madetools.means``): the effect
of a gesture is read thing by thing on every path (design of step 3, part 3.7, review C1).

The things a call touches are those it names in the argument that carries them for the operation
it calls (``Operation.targets``; unknown identifiers are skipped and said); when it names none but
a room (``PLACE_ARGUMENT``), the things of that room something can be done to, as the program's
look by room finds them; when it names neither, every thing of the tool something can be done to
(an act on the whole house). A call of an operation that acts in the house but declares no
argument for its things is a gesture whose things are not known (``Touched.unread``): never
natural access (level 0). So is a launch that names no operation of a tool of several when one
of them acts in the house (review N3): which one it is, its program alone says, and the build
does not hold a tool to the ``do`` convention."""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, cast

from domo_common.sandbox_api import JsonObject
from sqlalchemy import Select, String, func, literal, select
from sqlalchemy import cast as cast_
from sqlalchemy.ext.asyncio import AsyncSession

from domo_core.madetools.risks import Operation
from domo_core.memory.models import Memory
from domo_core.world import service as world
from domo_core.world.models import Thing

# The argument by which a call of a tool of several operations names the one it calls.
CALLED_BY: Final = "do"
# The argument by which a call of a tool that acts on things names a place instead of the things
# it acts on (a convention of a tool's form, as ``do`` is): the things there are what it is about.
PLACE_ARGUMENT: Final = "place"
# The arguments by which a call of the house's form says its gesture (the convention ``home``
# follows): the service, else the state wanted (``on``, ``off``); a call on a room or on the whole
# house is about the things that take that gesture (``Thing.can``), as the program finds them
# (review-3 question 1).
SERVICE_ARGUMENT: Final = "service"
STATE_ARGUMENT: Final = "state"
# The argument by which such a call keeps only things of a kind (``light``).
KIND_ARGUMENT: Final = "kind"
SERVICE_OF_STATE: Final = {"on": "turn_on", "off": "turn_off"}
# How many things of a room are read to find those an act there is about (the program's own look
# by place reads as many, and acts on some of them at most).
ROOM_MOST: Final = 300


@dataclass(frozen=True)
class Touched:
    """What a call touches: the things (``ids``, in the order named), those the household's rules
    name among them (``ruled``), whether it names one the world does not know (``unknown``),
    whether it acts in the house without saying on what (``unread``), and whether the operation
    it calls declares an argument for its things (``targeted``: a key on the whole tool never
    stands for them, ``access.grants.keep_for_trigger``)."""

    ids: tuple[uuid.UUID, ...] = ()
    ruled: tuple[str, ...] = ()
    unknown: bool = False
    unread: bool = False
    targeted: bool = False
    # A gesture whose things are not known but whose operation is named: that operation
    # (``<tool id>:<operation>``), on which a trigger keeps its key (review-3 X3).
    operation: str | None = None

    @property
    def whole(self) -> bool:
        """Whether a key on the whole tool may stand for this call: it acts on no thing it names,
        nor on things it does not say (review N9)."""
        return not (self.targeted or self.unread)


# A call that touches no thing and says it acts on none.
NOTHING: Final = Touched()


def called_of(operations: Mapping[str, Operation], arguments: JsonObject) -> str | None:
    """The operation a call names: its only one when the tool has one, else the one its ``do``
    names (how the tools of the house name it); ``None`` when it names none."""
    if len(operations) == 1:
        return next(iter(operations))
    named = arguments.get(CALLED_BY)
    return named if isinstance(named, str) and named in operations else None


def gesture_of(arguments: JsonObject) -> str | None:
    """The service a call of the house's form asks for (``SERVICE_ARGUMENT``, else the one its
    state means); ``None`` when it says none."""
    service = arguments.get(SERVICE_ARGUMENT)
    if isinstance(service, str) and service:
        return service
    state = arguments.get(STATE_ARGUMENT)
    return SERVICE_OF_STATE.get(state) if isinstance(state, str) else None


def unread(operations: Mapping[str, Operation], arguments: JsonObject) -> bool:
    """Whether the call acts in the house without saying on what (see the module docstring)."""
    called = called_of(operations, arguments)
    if called is None:
        # No operation named: what its program begins is not known before it runs, so a tool
        # one of whose operations acts in the house is a gesture whose things are not known.
        return any(operation.risks.physical for operation in operations.values())
    operation = operations[called]
    return operation.risks.physical and operation.targets is None


async def _ruled(session: AsyncSession, touched: Select[uuid.UUID]) -> tuple[str, ...]:
    """The ids of the things ``touched`` selects that a lesson is kept on (``thing:<id>``,
    ``Memory.lesson_subject_key``), whoever it is for: the judge's case reads them as its rules
    say when the launch is put to the judge (``confirmations.case``). One query, whatever the
    number of things: the things are never listed in Python, the rules are few."""
    keys = select(literal("thing:") + cast_(touched.subquery().c.id, String))
    rows = await session.scalars(
        select(Memory.lesson_subject_key)
        .where(Memory.kind == "lesson", Memory.lesson_subject_key.in_(keys))
        .distinct()
        .order_by(Memory.lesson_subject_key)
    )
    return tuple(str(key).removeprefix("thing:") for key in rows.all())


async def touched_by(
    session: AsyncSession,
    tool_id: uuid.UUID,
    operations: Mapping[str, Operation],
    arguments: JsonObject,
) -> Touched:
    """What a call of the tool ``tool_id`` with ``arguments`` touches (see the module docstring).
    Reads only."""
    called = called_of(operations, arguments)
    argument = None if called is None else operations[called].targets
    if argument is None:
        not_said = unread(operations, arguments)
        # A key on that very operation only for a tool holding no thing in the world (design of
        # step 3, part 3.8; review-4 F3): one that does is keyed on its things or not at all.
        holds = (
            not_said
            and (
                await session.scalar(
                    select(Thing.id)
                    .where(Thing.tool_id == tool_id, Thing.gone_at.is_(None))
                    .limit(1)
                )
            )
            is not None
        )
        return Touched(
            unread=not_said,
            operation=(
                f"{tool_id}:{called}" if not_said and called is not None and not holds else None
            ),
        )
    named: list[str] = []
    given: object = arguments.get(argument)
    if isinstance(given, str):
        named.append(given)
    elif isinstance(given, list):
        named.extend(item for item in cast(list[object], given) if isinstance(item, str))
    room = arguments.get(PLACE_ARGUMENT)
    touched = select(Thing.id).where(Thing.tool_id == tool_id, Thing.gone_at.is_(None))
    gesture = gesture_of(arguments)
    # What can take the gesture, when it says one that a thing of the tool takes; else (none
    # said, or a ``service`` in a sense of its own) anything something can be done to
    # (review-4 F2).
    taken = (
        gesture is not None
        and (await session.scalar(touched.where(Thing.can.contains([gesture])).limit(1)))
        is not None
    )
    can = Thing.can.contains([gesture]) if taken else func.jsonb_array_length(Thing.can) > 0
    kind = arguments.get(KIND_ARGUMENT)
    if isinstance(kind, str) and kind:
        # Of that kind only, as the program keeps them (its kind, or its id's domain): « éteins
        # les lumières » is never read on every switch (wave-4 G6).
        can = can & ((Thing.kind == kind) | Thing.source_id.startswith(f"{kind}."))
    if named:
        touched = touched.where(Thing.source_id.in_(set(named)))
    elif isinstance(room, str) and room.strip():
        # A room and no ids: what the world holds there (as the program's look by room finds
        # it: the place of that very name, ``world.look``, and as many) that something can be
        # done to; the program acts on some of these at most.
        looked = await world.look(session, room=room, tool_id=tool_id, most=ROOM_MOST)
        held = [] if looked.widened else [one.ref.partition(":")[2] for one in looked.things]
        touched = touched.where(Thing.source_id.in_(set(held)), can)
        # In the order the room's look gives them; what there does not take the gesture is not
        # what the call is about, never a thing the world does not know.
        rows = await session.execute(touched.add_columns(Thing.source_id))
        ids = {source_id: str(thing_id) for thing_id, source_id in rows.all()}
        known = list(dict.fromkeys(ids[source] for source in held if source in ids))
        if held and not known and isinstance(kind, str) and kind:
            # A room the world knows, that its kind narrowed to nothing: a tool may read ``kind``
            # in a sense of its own, so what it acts on is not read; judged (wave-5 H3). A room
            # nobody knows stays as it is (R124).
            return Touched(unread=True, targeted=True)
        ruled = await _ruled(session, touched)
        return Touched(tuple(uuid.UUID(one) for one in known), ruled, False, targeted=True)
    else:
        # Neither: the whole house, every thing that takes the gesture.
        touched = touched.where(can)
    rows = await session.execute(touched.add_columns(Thing.source_id))
    ids = {source_id: str(thing_id) for thing_id, source_id in rows.all()}
    ruled = await _ruled(session, touched)
    if named:
        known = list(dict.fromkeys(ids[source] for source in named if source in ids))
    else:
        known = list(ids.values())
        if not known:
            # The whole house and no thing the world holds takes it: what the program acts on
            # is the house system's own list, never read here; judged (review-4 F2).
            return Touched(unread=True, targeted=True)
    unknown = any(source not in ids for source in named)
    return Touched(tuple(uuid.UUID(one) for one in known), ruled, unknown, targeted=True)
