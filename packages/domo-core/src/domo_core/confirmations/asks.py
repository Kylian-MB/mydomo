"""The vocabulary of a request that waits for a yes: what it asks for and who asked it.

A request asks for one of three things, from the least demanding (``ASKS``): a ``yes`` (any clear
yes, in words or the button), an ``explicit_yes`` (a firm yes in the person's own words, read by
its meaning, or the button) and a ``proof`` (the person proves it is them). The most demanding
wins (``most_demanding``). Who asked it is noted beside it (``AskedBy``): a lock or a rule of
someone's (``rule``: an "ask me first", a stop of a program), the judge of access (``judge``),
the assistant himself (``domo``) or the approver's own wish (``approver``). No type asks a yes by
default (2026-11-15). What is stored is never guessed: anything unknown is a ``ValueError``.
Whose yes (``Approver``) is access's word (``access.decide``).
"""

from dataclasses import dataclass
from typing import Final, Literal

Ask = Literal["yes", "explicit_yes", "proof"]
# From the least demanding to the most.
ASKS: Final[tuple[Ask, ...]] = ("yes", "explicit_yes", "proof")

AskedBy = Literal["rule", "judge", "domo", "approver"]
ASKED_BY: Final[tuple[AskedBy, ...]] = ("rule", "judge", "domo", "approver")


@dataclass(frozen=True)
class Asked:
    """What a request asks for, who asked it, and why (one line, 200 characters at most).
    ``warned``: the judge asked it only because of something the person must know first
    (its ``warn``), which ``why`` tells. ``before_doubt``: the judge asked it only because the
    code was not sure of who asks, and this is what the rules ask without that doubt; a later yes
    the code is sure of is held to it (``Confirmation.ask_before_doubt``, final fix wave, case 10).
    """

    ask: Ask
    by: AskedBy
    why: str | None = None
    warned: bool = False
    before_doubt: Ask | None = None


def most_demanding(*asks: Ask | None) -> Ask | None:
    """The most demanding of the asks given; ``None`` when every one is ``None``."""
    best: Ask | None = None
    for ask in asks:
        if ask is not None and (best is None or ASKS.index(ask) > ASKS.index(best)):
            best = ask
    return best


def most_demanding_asked(*candidates: Asked | None) -> Asked | None:
    """The most demanding of what ``candidates`` ask, with who asked it and why; on a tie, the
    first one given. ``None`` when none asks anything."""
    best: Asked | None = None
    for asked in candidates:
        if asked is not None and (best is None or ASKS.index(asked.ask) > ASKS.index(best.ask)):
            best = asked
    return best


def as_ask(value: object) -> Ask | None:
    """A stored ask; ``None`` stays ``None``, anything unknown is a ``ValueError``."""
    if value is None:
        return None
    for ask in ASKS:
        if value == ask:
            return ask
    raise ValueError(f"not an ask: {value!r}")


def as_asked_by(value: object) -> AskedBy | None:
    """The same for who asked."""
    if value is None:
        return None
    for by in ASKED_BY:
        if value == by:
            return by
    raise ValueError(f"not an asker: {value!r}")
