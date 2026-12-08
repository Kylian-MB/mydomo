"""The reader of a yes in words (``confirmations.replies``, B7): it answers within the judge's
three seconds, and when it is silent (it fails, it takes longer) the turn's own model reads the
reply instead, so that nobody is made to say it again for want of a reader."""

from collections.abc import AsyncIterator
from typing import Any

import anyio
import pytest
from domo_core.confirmations import replies
from domo_core.confirmations.replies import Reading, ShownRequest, read_replies
from domo_core.llm.types import ChatChunk

REQUEST = ShownRequest(number=1, says="rename Alex to Alex B", ask=None, asked_by=None)


class _Hangs:
    """A reader that never answers."""

    def __init__(self) -> None:
        self.calls = 0

    async def stream(self, **_: Any) -> AsyncIterator[Any]:
        self.calls += 1
        await anyio.sleep_forever()
        yield ChatChunk("1: do")  # pragma: no cover


class _Breaks:
    """A reader that fails with an error no provider names."""

    def __init__(self) -> None:
        self.calls = 0

    async def stream(self, **_: Any) -> AsyncIterator[Any]:
        self.calls += 1
        raise RuntimeError("broken")
        yield  # pragma: no cover


class _Says:
    """A reader that answers ``text``."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.calls = 0

    async def stream(self, **_: Any) -> AsyncIterator[Any]:
        self.calls += 1
        yield ChatChunk(self.text)


async def _read(model: Any, in_context: Any = None) -> tuple[Reading, ...]:
    return await read_replies(
        "vas-y, fais-le", [REQUEST], speaker=None, before=(), model=model, in_context=in_context
    )


async def test_a_reader_that_takes_too_long_is_cut_and_the_turns_model_reads_it(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(replies, "JUDGE_SECONDS", 0.05)
    hangs, turn = _Hangs(), _Says("1: do")
    with anyio.fail_after(5):
        [reading] = await _read(hangs, turn)
    assert reading.verdict == "approve"
    assert (hangs.calls, turn.calls) == (1, 1)


async def test_a_reader_that_breaks_is_silent_and_the_turns_model_reads_it():
    breaks, turn = _Breaks(), _Says("1: do_not")
    [reading] = await _read(breaks, turn)
    assert reading.verdict == "refuse"
    assert turn.calls == 1


async def test_a_reader_that_answers_is_the_only_one_asked():
    reader, turn = _Says("1: do"), _Says("1: do_not")
    [reading] = await _read(reader, turn)
    assert reading.verdict == "approve"
    assert turn.calls == 0


async def test_an_unclear_word_is_a_word_and_both_silent_leave_it_unclear():
    reader, turn = _Says("1: ask"), _Says("1: do")
    [reading] = await _read(reader, turn)
    assert reading.verdict == "unclear" and turn.calls == 0
    [silent] = await _read(_Breaks(), _Breaks())
    assert silent.verdict == "unclear"


async def test_an_answer_with_no_line_is_an_answer_and_nobody_else_is_asked():
    # Only a silent reader (it fails, it takes longer) hands the reply on: one that answered,
    # but gave the request no line, leaves it unclear at the cost of one call.
    reader, turn = _Says("I am not sure what they mean."), _Says("1: do")
    [reading] = await _read(reader, turn)
    assert reading.verdict == "unclear"
    assert (reader.calls, turn.calls) == (1, 0)
