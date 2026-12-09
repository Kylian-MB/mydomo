"""The one tool of a voice nobody knows: a gesture of the house, in the room its microphone is in
(design of step 3, parts 3.2 and 3.8).

The voice is "someone, in this room" to access (``access.level0``): what is commanded by hand in
that room goes (natural access); what opens the house never does, by the code and with no judge
(the base: someone nobody knows does not come in); any other gesture has no rule, and the judge
weighs it. Nothing else is offered to the voice: no reading, no buying, no setting. A microphone
with no place makes no gesture, nor does a house with no ``home`` tool ready.

The gesture goes through the ``home`` tool the assistant made (``madetools.offered``), as its
``act`` on the room's things: its launch is decided by ``conversation.access_step`` as any call
is, then run. Nobody can be asked a yes for a voice nobody knows: what access would ask first is
not done, and the voice is told so in the assistant's own words (``Answer.say_if_not``).
"""

import logging
import uuid
from dataclasses import dataclass
from typing import Final, Literal

import anyio
from sqlalchemy import select

from domo_core.access.actor import Actor
from domo_core.access.decide import Go
from domo_core.accounts.models import Person
from domo_core.audit.log import append_audit
from domo_core.channels.voice.deps import VoiceDeps
from domo_core.conversation import access_step
from domo_core.conversation.execution import execute_allowed
from domo_core.conversation.prepare import made_tool_deps
from domo_core.conversation.service import Conversation
from domo_core.conversation.speaker import Speaker
from domo_core.llm.picker import ModelPicker
from domo_core.llm.types import JsonObject
from domo_core.madetools.offered import offer_named, offered_name
from domo_core.tools.context import InvalidArguments, ToolContext
from domo_core.world.models import MicrophonePlace, Place

logger = logging.getLogger(__name__)

# The tool a gesture goes through, and its operation on a room.
HOME_TOOL: Final = "home"
_ACT: Final = "act"
# How long a service or a kind may be, as the model says it.
_MOST: Final = 60
# How long a gesture may take, decided and done.
GESTURE_SECONDS: Final = 20.0
# No conversation holds what is done for a voice nobody knows.
_NO_CONVERSATION: Final = uuid.UUID(int=0)

Done = Literal["done", "not_done", "none"]


@dataclass(frozen=True)
class Gesture:
    """A gesture the voice asked, as the assistant read it: the service (``turn_on``,
    ``open_cover``...) and, when it says one, the kind of things (``light``)."""

    service: str
    kind: str | None = None


def read_gesture(value: object) -> Gesture | None:
    """``{"service", "kind"}`` from the assistant's answer; ``None`` when there is no service."""
    if not isinstance(value, dict):
        return None
    service, kind = value.get("service"), value.get("kind")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    if not isinstance(service, str) or not service.strip() or len(service) > _MOST:
        return None
    kept = kind.strip() if isinstance(kind, str) and 0 < len(kind.strip()) <= _MOST else None
    return Gesture(service.strip(), kept)


def stranger_actor(page_person: Person) -> Actor:
    """The voice nobody knows, as access sees it: someone, with no rights of anyone's (the page's
    person only lends their page)."""
    return Actor(page_person.id, "guest", standing="unknown")


async def _room(deps: VoiceDeps, microphone: str) -> str | None:
    """The room the microphone is in, by its id (what ``world.look`` finds a room by); ``None``
    when it has none."""
    async with deps.turn.session_factory() as session:
        place = await session.scalar(
            select(Place.id)
            .join(MicrophonePlace, MicrophonePlace.place_id == Place.id)
            .where(MicrophonePlace.microphone == microphone, Place.gone_at.is_(None))
        )
    return None if place is None else str(place)


async def make_the_gesture(
    deps: VoiceDeps,
    page_person: Person,
    microphone: str,
    gesture: Gesture,
    *,
    said: str,
    models: ModelPicker | None,
) -> Done:
    """Do ``gesture`` in the room of ``microphone`` for a voice nobody knows that ``said`` it, if
    access lets it go now (see the module docstring), the judge on ``models`` (the page person's
    key, as the answer): ``done``, ``not_done`` (refused, asked first, failed, too long), or
    ``none`` (no room, no tool). Never raises; one line in the journal when something was
    decided (``voice.stranger_gesture``: what came of it, never words)."""
    done: Done = "not_done"
    with anyio.move_on_after(GESTURE_SECONDS):
        try:
            done = await _made(deps, page_person, microphone, gesture, said, models)
        except Exception as error:
            logger.error("A gesture for a voice nobody knows failed (%s)", type(error).__name__)
    if done != "none":
        try:
            async with deps.turn.session_factory() as session:
                await append_audit(
                    session,
                    actor="system",
                    action="voice.stranger_gesture",
                    details={"microphone": microphone, "service": gesture.service, "done": done},
                )
                await session.commit()
        except Exception as error:
            logger.error("A gesture for a voice nobody knows was not audited (%s)",
                         type(error).__name__)  # fmt: skip
    return done


async def _made(
    deps: VoiceDeps,
    page_person: Person,
    microphone: str,
    gesture: Gesture,
    said: str,
    models: ModelPicker | None,
) -> Done:
    turn = deps.turn
    room = await _room(deps, microphone)
    if room is None:
        return "none"
    tool = await offer_named(turn.session_factory, made_tool_deps(turn), offered_name(HOME_TOOL))
    if tool is None:
        return "none"
    actor = stranger_actor(page_person)
    ctx = ToolContext(
        session_factory=turn.session_factory,
        actor=actor,
        person=page_person,
        conversation_id=_NO_CONVERSATION,
        origin="",
        gatekeeper=turn.gatekeeper,
        clock=turn.clock,
        registry=turn.registry,
        policy=turn.policy,
        reply_message_id=None,
        no_reader=True,
        notify=Conversation(turn).notify,
        speaker=Speaker(None, "voice", microphone=microphone),
        models=models,
        said=said,
    )
    arguments: JsonObject = {"do": _ACT, "place": room, "service": gesture.service}
    if gesture.kind is not None:
        arguments["kind"] = gesture.kind
    try:
        action = await tool.describe(arguments, actor, ctx)
    except InvalidArguments as error:
        logger.info("A gesture for a voice nobody knows was not understood (%s)", error.code)
        return "not_done"
    outcome = await access_step.decided(ctx, tool, arguments, action, actor, idea=None)
    if not isinstance(outcome, Go):
        logger.info(
            "A gesture for a voice nobody knows was not done (%s)",
            outcome if isinstance(outcome, str) else type(outcome).__name__,
        )
        return "not_done"
    record = await execute_allowed(tool, tool.definition.name, tool.action_type, arguments, ctx)
    return "done" if record.status == "done" else "not_done"
