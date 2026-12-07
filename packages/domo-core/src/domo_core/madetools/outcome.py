"""What the card of a call says of its outcome, for what reads it after: the done check of a turn
(``conversation.turn``), what the assistant is handed of his earlier replies
(``conversation.prepare``), and the cards a launch of a tool of his leaves
(``madetools.offered.outcome_of``).

A launch that only stopped for a yes did not do the tool's work (``STOPPED_FOR_A_YES``). One that
ran and acted on nothing says so (``LEFT_NOTHING``), or that it only kept something of the
assistant's own (``LEFT_OWN``: a write of the tools' base, a put in the world): neither is an act.
One whose requests may already have left when it failed has an effect nobody knows
(``OUTCOME_UNKNOWN``), as an action given up on because it took too long (``"timeout"``): it is
never told as nothing done, nor done again blindly.
"""

from collections.abc import Mapping
from typing import Final

# What the card of a call says under ``"launch"`` when the tool's launch only stopped for a yes.
STOPPED_FOR_A_YES: Final = "stopped"
# The reason on the card of a launch of a program that failed once its requests may already have
# left: the sandbox stopped answering after the program asked something, its time or the machine
# ended it, or it failed after a request.
OUTCOME_UNKNOWN: Final = "outcome_unknown"
_EFFECT_UNKNOWN: Final = frozenset({"timeout", OUTCOME_UNKNOWN})

# The marks of the card of a launch done that acted on nothing (``"left"``).
LEFT_NOTHING: Final = "nothing"
LEFT_OWN: Final = "own"
_NO_ACT: Final = frozenset({LEFT_NOTHING, LEFT_OWN})


def left_nothing(card: Mapping[str, object] | None) -> bool:
    """Whether a stored card is that of a launch done whose requests acted on nothing (it only
    began, read, was refused before anything left, or kept something of the assistant's own): it
    is never an act."""
    return card is not None and card.get("left") in _NO_ACT


def kept_own(card: Mapping[str, object] | None) -> bool:
    """Whether a stored card is that of a launch done that acted on nothing and kept something
    of the assistant's own (``LEFT_OWN``): a write of the tools' base, a put in the world."""
    return card is not None and card.get("left") == LEFT_OWN


def effect_unknown(card: Mapping[str, object] | None) -> bool:
    """Whether a stored card is that of an action that failed with an effect nobody knows: given
    up on because it took too long, or a launch whose requests may already have left. Whether it
    happened is unknown: it is never told as nothing done, nor done again blindly."""
    return card is not None and card.get("reason") in _EFFECT_UNKNOWN
