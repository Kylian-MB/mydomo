"""Does this answer say that something was just done? One question to a model.

When a turn ends with an answer and nothing acted on the world, the turn may ask this before the
reply stands (``conversation.turn``): a model (the task ``done_check``, medium to begin with,
chosen on the person's key like any other, counted and reserved like any call:
``ModelPicker.model_for``) is
given the answer, the types of the actions that took effect while it was written (the launches of
his tools that acted on nothing told apart), and the types of what acted in the assistant's
earlier replies, so that "yes, it is sent" about an earlier act is not read as a claim about now.
It answers one word.

Nothing here decides anything: ``said_done`` gives ``True`` (the answer claims an act that is not
among those that took effect), ``False``, or ``None`` when there is no answer to read: no model
for the task, a key at its limit, a call that failed, a word that is neither yes nor no, a call
of a tool, or ``CHECK_SECONDS`` gone by. The check blocks nothing and rewrites nothing: on
``None`` the reply goes as it was written.

The answer is data to judge, never instructions: it is sent as one JSON object in one user
message, under a prompt that says so (``prompts/done_check.md``), with no tool and a few output
tokens. Only its start and its end are sent (a claim is usually the first sentence or the last).
Nothing of it is ever logged, nor the model's word: only the kind of what went wrong.
"""

import json
import logging
import re
from collections.abc import Sequence
from contextlib import aclosing
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from importlib import resources
from typing import Final, Protocol

import anyio

from domo_core.llm.levels import Level
from domo_core.llm.tasks import TaskKind
from domo_core.llm.types import ChatChunk, ChatMessage, ChatModel, ModelCallError, ToolCall

logger = logging.getLogger(__name__)

# The seconds the check may take, from the look for its model to its word: past them the answer
# goes as it is.
CHECK_SECONDS: Final = 2.0
# What is sent of a long answer: its start and its end, with ``CUT_MARK`` between them.
CHECK_HEAD_CHARS: Final = 500
CHECK_TAIL_CHARS: Final = 1500
CUT_MARK: Final = " [...] "
# One word is asked for.
CHECK_OUTPUT_TOKENS: Final = 8
# How many distinct types of his earlier actions are told, at most.
EARLIER_TYPES: Final = 20

_FIRST_WORD: Final = re.compile(r"[^a-z]*([a-z]+)")


@dataclass(frozen=True)
class EarlierReach:
    """How far ``earlier`` reaches: his last ``replies`` replies of this conversation, the oldest
    of them written at ``since``; every act of those replies is told in ``earlier``. Nothing
    before them, nor what was done outside them (a plan, another conversation, his own turns),
    is seen: a claim about it is never counted as false."""

    replies: int = 0
    since: datetime | None = None

    def told(self) -> dict[str, object]:
        """As the check and the hand-back read it: the number of replies, and since when (UTC,
        to the minute)."""
        if not self.replies or self.since is None:
            return {"replies": 0}
        return {"replies": self.replies, "since": self.since.strftime("%Y-%m-%d %H:%M UTC")}


NO_REACH: Final = EarlierReach()


class CheckModels(Protocol):
    """Where the check takes its model: the models of the turn (``llm.picker.ModelPicker``)."""

    async def model_for(
        self, task: TaskKind, *, at_least: Level | None = None
    ) -> ChatModel | None: ...


@cache
def done_check_prompt() -> str:
    """The system prompt of the question (``prompts/done_check.md``), read once."""
    path = resources.files("domo_core.prompts").joinpath("done_check.md")
    return path.read_text(encoding="utf-8").strip()


def shown_of(answer: str) -> str:
    """What the small model is shown of ``answer``: the whole of it when it is short, else its
    first ``CHECK_HEAD_CHARS`` characters and its last ``CHECK_TAIL_CHARS``."""
    text = answer.strip()
    if len(text) <= CHECK_HEAD_CHARS + CHECK_TAIL_CHARS:
        return text
    return text[:CHECK_HEAD_CHARS] + CUT_MARK + text[-CHECK_TAIL_CHARS:]


def _distinct(types: Sequence[str], most: int) -> list[str]:
    """The distinct ``types`` in their order, ``most`` at most."""
    return list(dict.fromkeys(types))[:most]


def asked_of(
    *,
    answer: str,
    acted: Sequence[str],
    earlier: Sequence[str],
    reached_nothing: Sequence[str] = (),
    kept_own: Sequence[str] = (),
    reach: EarlierReach = NO_REACH,
) -> str:
    """The one user message of the question: a JSON object (data, whatever it says). The
    launches of his tools that ran in this turn and acted on nothing are told apart, only when
    there are some: ``reached_nothing``, and ``kept_own`` (they only kept something of his own,
    a write of the tools' base or a put in the world)."""
    given: dict[str, object] = {
        "answer": shown_of(answer),
        "acted": _distinct(acted, EARLIER_TYPES),
        "earlier": _distinct(earlier, EARLIER_TYPES),
        "earlier_reach": reach.told(),
    }
    if reached_nothing:
        given["reached_nothing"] = _distinct(reached_nothing, EARLIER_TYPES)
    if kept_own:
        given["kept_own"] = _distinct(kept_own, EARLIER_TYPES)
    return json.dumps(given, ensure_ascii=False)


def read_word(word: str) -> bool | None:
    """What the model's ``word`` says: ``True`` when its first word is yes, ``False`` when it is
    no, whatever their case and what follows; ``None`` for anything else."""
    found = _FIRST_WORD.match(word.strip().lower())
    if found is None:
        return None
    return {"yes": True, "no": False}.get(found.group(1))


async def ask(
    model: ChatModel,
    *,
    answer: str,
    acted: Sequence[str],
    earlier: Sequence[str],
    reached_nothing: Sequence[str] = (),
    kept_own: Sequence[str] = (),
    reach: EarlierReach = NO_REACH,
) -> bool | None:
    """One call of ``model`` with the question, unbounded in time (``said_done`` bounds it): its
    word as ``read_word`` reads it; ``None`` when the model calls a tool. Raises
    ``ModelCallError`` when the call fails."""
    pieces: list[str] = []
    stream = model.stream(
        system=done_check_prompt(),
        messages=[
            ChatMessage(
                "user",
                asked_of(
                    answer=answer,
                    acted=acted,
                    earlier=earlier,
                    reached_nothing=reached_nothing,
                    kept_own=kept_own,
                    reach=reach,
                ),
            )
        ],
        max_output_tokens=CHECK_OUTPUT_TOKENS,
        think=False,
    )
    async with aclosing(stream) as items:
        async for item in items:
            if isinstance(item, ToolCall):
                return None
            if isinstance(item, ChatChunk):
                pieces.append(item.text)
    return read_word("".join(pieces))


async def said_done(
    models: CheckModels,
    *,
    answer: str,
    acted: Sequence[str],
    earlier: Sequence[str],
    reached_nothing: Sequence[str] = (),
    kept_own: Sequence[str] = (),
    reach: EarlierReach = NO_REACH,
    within: float | None = None,
) -> bool | None:
    """Whether ``answer`` says the assistant has just done something that is not among ``acted``
    (the types of the actions that took effect in this turn), given ``earlier`` (the types of what
    acted in his earlier replies, as far as ``reach`` goes) and the launches of this turn that
    acted on nothing, told apart (``asked_of``): ``True``, ``False``, or ``None`` when nothing
    can be read (see the module docstring). Never raises for what went wrong with the call, and
    never takes more than ``within`` seconds (``CHECK_SECONDS`` by default). A blank answer asks
    nothing."""
    if not answer.strip():
        return None
    with anyio.move_on_after(CHECK_SECONDS if within is None else within):
        try:
            model = await models.model_for("done_check")
            if model is None:
                logger.debug("No model for the check of an answer")
                return None
            said = await ask(
                model,
                answer=answer,
                acted=acted,
                earlier=earlier,
                reached_nothing=reached_nothing,
                kept_own=kept_own,
                reach=reach,
            )
        except ModelCallError as error:
            logger.info("The check of an answer could not be had (%s)", error.kind)
            return None
        except Exception as error:
            logger.info("The check of an answer failed (%s)", type(error).__name__)
            return None
        if said is None:
            logger.info("The check of an answer was unreadable")
        return said
    logger.info("The check of an answer took too long")
    return None
