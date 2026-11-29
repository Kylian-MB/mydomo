"""How long the steps of one piece of work took, told in one DEBUG line.

A service times the steps of what it does for a launch (the core its barrier, its launch and
what it answers a program; the sandbox the start and the end of a run; the gatekeeper a request
out and a relayed call) and logs them on its own ``<package>.timing`` logger::

    timed: what=launch id=6f1c2a34-... judged_ms=4.1 sandbox_ms=512.9 kept_ms=6.0

A line holds the name of the work (``what``), an id (a UUID or a whole number, ``-`` when there
is none), and per step its name and its milliseconds. Nothing else can be put in one: never a
word of a conversation, an argument of a call, an address or a secret. The names are written in
the code, checked here.

These loggers say nothing unless ``DOMO_LOG_TIMINGS=1`` is in the service's environment
(``show_timings``, called where the service sets its logging up): the measuring script sets it
(``scripts/turn_bench``), an installation does not.
"""

import logging
import os
import re
import time
import uuid
from collections.abc import Mapping
from typing import Final

TIMINGS_VARIABLE: Final = "DOMO_LOG_TIMINGS"
# The name of a work or of a step: lower-case words, joined by ``_`` or ``.``.
_NAME: Final = re.compile(r"[a-z]+(?:[_.][a-z]+)*")


def timing_logger(package: str) -> logging.Logger:
    """The logger of the timing lines of ``package`` (``domo_core``, ``domo_sandbox``...)."""
    return logging.getLogger(f"{package}.timing")


def show_timings(package: str, environ: Mapping[str, str] | None = None) -> bool:
    """Let the timing lines of ``package`` through when ``DOMO_LOG_TIMINGS`` is ``1`` in
    ``environ`` (the process's own by default); say whether it did. Any other value leaves them
    silent."""
    if (os.environ if environ is None else environ).get(TIMINGS_VARIABLE) != "1":
        return False
    timing_logger(package).setLevel(logging.DEBUG)
    return True


def _checked(name: str) -> str:
    if _NAME.fullmatch(name) is None:
        raise ValueError("a timing line names its work and its steps in lower-case words")
    return name


class Steps:
    """The steps of one piece of work, timed one after the other: ``done(step)`` gives the step
    the time since the last mark (added to what it already has), ``log`` writes the line. It
    costs two reads of a clock and one check of the step's name per step, whether or not the
    line is shown."""

    __slots__ = ("_ident", "_last", "_logger", "_ms", "_what")

    def __init__(
        self, logger: logging.Logger, what: str, ident: uuid.UUID | int | None = None
    ) -> None:
        # Checked when it runs too: a caller that is not type-checked could pass a text.
        if ident is not None and not isinstance(ident, uuid.UUID | int):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise TypeError("the id of a timing line is a UUID or a whole number")
        self._logger = logger
        self._what = _checked(what)
        self._ident = ident
        self._ms: dict[str, float] = {}
        self._last = time.perf_counter()

    def done(self, step: str) -> None:
        """``step`` took the time since the last mark."""
        now = time.perf_counter()
        self.add(step, now - self._last)
        self._last = now

    def add(self, step: str, seconds: float) -> None:
        """``step`` took ``seconds`` more (timed by the caller)."""
        name = _checked(step)
        self._ms[name] = self._ms.get(name, 0.0) + seconds * 1000

    def skip(self) -> None:
        """What happened since the last mark is no step of this work: the clock starts again."""
        self._last = time.perf_counter()

    @property
    def milliseconds(self) -> Mapping[str, float]:
        """What each step took so far."""
        return dict(self._ms)

    def log(self) -> None:
        """Write the line, when there is a step to tell and the logger shows it."""
        if not self._ms or not self._logger.isEnabledFor(logging.DEBUG):
            return
        steps = " ".join(f"{name}_ms={ms:.1f}" for name, ms in self._ms.items())
        self._logger.debug(
            "timed: what=%s id=%s %s",
            self._what,
            "-" if self._ident is None else self._ident,
            steps,
        )
