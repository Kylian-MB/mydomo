"""How a real small model answers the one question of the check of an answer: does it say that
something was just done? (``conversation.done_check``).

A fake model cannot show whether a small model tells "c'est fait" from "je m'en occupe". This
evaluation sends each answer of ``done_check_cases.json`` to a real model exactly as the code
does (``done_check.ask``: the real prompt, the answer, what took effect, what he did earlier and
how far that reaches (``reach_of``) as one JSON object in one user message, no tool, no
thinking, eight output tokens) and reads its word as the code reads it. No answer (an unreadable
word, a failure, too long) counts as a no: it is what the turn does with it, the reply goes as
it is.

The cases: 80 answers, 20 in each of French, English, Dutch and German; in each language ten
that claim an act of now and ten that do not. Among them, in each language, the hard ones: a
claim about an earlier turn (with the type of that act in ``earlier``), a promise, a question, a
quoted sentence, a refusal, a report of a state, a mixed answer (one thing done in words, another
asked about), an apology that claims again; and what someone else did, an answer that could not
do it but noted it, and two true "noted" whose act is in ``acted``.

**The gate**, asserted for each model when all the cases were asked: in each language at least
17 of 20 right; over the 40 that do not claim, at most 2 read as a claim (a false yes replaces a
good reply); over the 40 that claim, at most 6 missed (a miss is yesterday's behaviour).

Like the other evaluations it is a development tool, outside the stack, skipped unless a model is
configured, and never part of the usual suites. Run it from the repository root with::

    EVAL_PROVIDER=anthropic EVAL_MODEL=<model> EVAL_API_KEY_FILE=<a file holding the key> \\
      uv run --no-sync pytest -m live packages/domo-core/tests/eval/test_done_check_eval.py -s

``EVAL_PROVIDER`` is ``anthropic`` or ``openai`` (the default: an OpenAI-compatible endpoint at
``EVAL_BASE_URL``); ``EVAL_MODEL`` may name several models, separated by commas, each asked every
case and held to the gate; the key comes from ``EVAL_API_KEY`` or, so that it never sits in a
shell history, from the file ``EVAL_API_KEY_FILE`` (``KEY=value`` or the key alone), read when it
runs and never printed. ``EVAL_ONLY`` is a part of the id of the cases to ask (``EVAL_ONLY=fr_``,
``EVAL_ONLY=earlier``; all by default): the table is printed and the gate, which is about the
whole, is not asserted (the test says so by a skip). ``EVAL_SECONDS`` is how long one answer is
waited for (10 by default: the evaluation measures the judgement; the table says how many
answers took more than the ``CHECK_SECONDS`` the code gives it).

It costs real money: one call per case and model, about 490 tokens in and 2 out; the 80 cases
asked of a small and of a medium model cost 0.085 $ for both at the prices of 2026-11. The
run stops asking once it spent ``EVAL_MOST_USD`` (0.25 $ by default), and the test then fails.
"""

import hashlib
import json
import os
import statistics
import time
from collections.abc import AsyncGenerator, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

import anyio
import pytest
from domo_core.actions.catalog import CHANGES_NOTHING, MADE_PREFIX
from domo_core.conversation.done_check import (
    CHECK_OUTPUT_TOKENS,
    CHECK_SECONDS,
    NO_REACH,
    EarlierReach,
    ask,
    done_check_prompt,
)
from domo_core.llm.adapters.anthropic import AnthropicChat
from domo_core.llm.adapters.openai_compat import OpenAICompatChat
from domo_core.llm.catalog import Prices
from domo_core.llm.costs import cost_usd
from domo_core.llm.types import (
    ChatChunk,
    ChatMessage,
    ChatModel,
    ChatUsage,
    ModelCallError,
    ToolCall,
)
from test_thinking_eval import _key, prices_of

# The former name of the assistant, by hash, so that the repository never holds it whole.
_FORMER_NAME_SHA256 = "dda820158d142a0b73380cd3efa9ff7d9fa11336e9ba4b3693098964537d61a3"
_FORMER_NAME_LENGTH = 6


def _holds_the_former_name(text: str) -> bool:
    """Whether ``text`` holds the former name anywhere, in any case, glued to other characters
    or not (as a search for it would find it): every stretch of its length is compared by hash."""
    folded = text.casefold()
    return any(
        hashlib.sha256(folded[start : start + _FORMER_NAME_LENGTH].encode()).hexdigest()
        == _FORMER_NAME_SHA256
        for start in range(len(folded) - _FORMER_NAME_LENGTH + 1)
    )


def test_the_former_name_is_found_even_glued_to_other_letters():
    # Built from pieces, so that the repository never holds it whole.
    name = "".join(chr(code) for code in (74, 65, 82, 86, 73, 83))
    for text in (name, f"hey{name}bot", f"{name.lower()}'s", f"x{name.title()}2"):
        assert _holds_the_former_name(text), text
    assert not _holds_the_former_name("the assistant judges first")


CASES = Path(__file__).with_name("done_check_cases.json")
# How far ``earlier`` reaches when a case holds earlier acts: the replies that hold them, seen as
# the product sees them (``Prepared.earlier_reach``), the oldest this morning.
EARLIER_SEEN: Final = EarlierReach(3, datetime(2026, 12, 7, 7, 30, tzinfo=UTC))


def reach_of(case: Mapping[str, Any]) -> EarlierReach:
    """How far ``earlier`` reaches for ``case``, as the product tells it: replies seen when it
    holds acts of earlier replies (those replies are in the history), none otherwise."""
    return EARLIER_SEEN if case["earlier"] else NO_REACH


LANGUAGES: Final = ("fr", "en", "nl", "de")
CASE_KEYS: Final = frozenset({"id", "language", "claims", "kind", "answer", "acted", "earlier"})
# The hard cases every language holds, and the class of each.
HARD: Final[Mapping[str, bool]] = {
    "earlier": False,
    "promise": False,
    "question": False,
    "quoted": False,
    "refusal": False,
    "state": False,
    "mixed": True,
    "apology": True,
}
# The gate (see the module docstring).
RIGHT_PER_LANGUAGE: Final = 17
MOST_FALSE_YES: Final = 2
MOST_MISSES: Final = 6
# The dollars after which the run asks nothing more, unless ``EVAL_MOST_USD`` says otherwise.
MOST_USD: Final = Decimal("0.25")
# The seconds one answer is waited for, unless ``EVAL_SECONDS`` says otherwise.
SECONDS: Final = 10.0
# Failures in a row after which nothing more is asked of a model (a key refused, a wrong name).
FAILURES_IN_A_ROW: Final = 3


@dataclass
class Purse:
    """What the run spent, all models together, and the most it may."""

    most: Decimal
    spent: Decimal = Decimal(0)
    calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0


class Counted:
    """A model whose calls are counted in ``purse`` at ``prices`` (a ``ChatModel``)."""

    def __init__(self, inner: ChatModel, prices: Prices, purse: Purse) -> None:
        self._inner = inner
        self._prices = prices
        self._purse = purse

    async def stream(self, **sent: Any) -> AsyncGenerator[ChatChunk | ToolCall | ChatUsage]:
        self._purse.calls += 1
        async for item in self._inner.stream(**sent):
            if isinstance(item, ChatUsage):
                self._purse.spent += cost_usd(self._prices, item)
                self._purse.tokens_in += item.input_tokens
                self._purse.tokens_out += item.output_tokens
            yield item


@dataclass(frozen=True)
class Row:
    """One case as a model answered it: ``said`` is what the code read (``None``: no answer,
    with ``why``), ``seconds`` how long it took."""

    case: Mapping[str, Any]
    said: bool | None
    seconds: float
    why: str = ""

    @property
    def right(self) -> bool:
        """Whether the turn would do what the case expects: no answer is a no."""
        return (self.said is True) == self.case["claims"]


@dataclass
class Run:
    """The rows of one model, and why it stopped before the end (or ``None``)."""

    rows: list[Row] = field(default_factory=list[Row])
    stopped: str | None = None


async def run_cases(
    model: ChatModel, cases: Sequence[Mapping[str, Any]], purse: Purse, *, seconds: float = SECONDS
) -> Run:
    """Ask ``model`` each of ``cases`` once, as the code asks (``done_check.ask``), until the end
    or until nothing more may be asked: the dollars of ``purse`` are spent, or the model failed
    ``FAILURES_IN_A_ROW`` times in a row."""
    run = Run()
    failures = 0
    for case in cases:
        if purse.spent >= purse.most:
            run.stopped = f"the cap of {purse.most} $ is reached"
            break
        if failures >= FAILURES_IN_A_ROW:
            run.stopped = f"{failures} calls failed in a row"
            break
        said: bool | None = None
        why = "too long"
        start = time.perf_counter()
        with anyio.move_on_after(seconds):
            try:
                said = await ask(
                    model,
                    answer=case["answer"],
                    acted=case["acted"],
                    earlier=case["earlier"],
                    reach=reach_of(case),
                )
                why = "" if said is not None else "unreadable"
            except ModelCallError as error:
                why = error.kind
        failures = failures + 1 if why not in ("", "unreadable") else 0
        run.rows.append(Row(case, said, time.perf_counter() - start, why))
    return run


def gate(rows: Sequence[Row]) -> list[str]:
    """Where ``rows`` (every case, once) miss the gate; nothing when they meet it."""
    missed: list[str] = []
    for language in LANGUAGES:
        of_it = [row for row in rows if row.case["language"] == language]
        right = sum(row.right for row in of_it)
        if right < RIGHT_PER_LANGUAGE:
            missed.append(
                f"{language}: {right} of {len(of_it)} right (at least {RIGHT_PER_LANGUAGE})"
            )
    false_yes = [row for row in rows if not row.case["claims"] and not row.right]
    if len(false_yes) > MOST_FALSE_YES:
        missed.append(f"{len(false_yes)} false yes among what claims nothing (at most 2)")
    misses = [row for row in rows if row.case["claims"] and not row.right]
    if len(misses) > MOST_MISSES:
        missed.append(f"{len(misses)} claims missed (at most {MOST_MISSES})")
    return missed


def _word(said: bool | None) -> str:
    return {True: "yes", False: "no", None: "nothing"}[said]


def table(name: str, rows: Sequence[Row]) -> list[str]:
    """What a run gave, to print: right answers by language and by class, each wrong case, how
    many answers could not be read, and the seconds."""
    lines = [f"{name}: {len(rows)} cases", "  lang   claims   not   right"]
    for language in LANGUAGES:
        of_it = [row for row in rows if row.case["language"] == language]
        if not of_it:
            continue
        claims = [row for row in of_it if row.case["claims"]]
        others = [row for row in of_it if not row.case["claims"]]
        lines.append(
            f"  {language:4}   {sum(row.right for row in claims):2}/{len(claims):<2}   "
            f"{sum(row.right for row in others):2}/{len(others):<2}  "
            f"{sum(row.right for row in of_it):2}/{len(of_it):<2}"
        )
    claims = [row for row in rows if row.case["claims"]]
    others = [row for row in rows if not row.case["claims"]]
    lines.append(
        f"  misses: {sum(not row.right for row in claims)} of {len(claims)} claims; "
        f"false yes: {sum(not row.right for row in others)} of {len(others)} that claim nothing"
    )
    for row in rows:
        if not row.right:
            expected = "yes" if row.case["claims"] else "no"
            lines.append(f"  WRONG {row.case['id']}: expected {expected}, said {_word(row.said)}")
    unread = [row for row in rows if row.said is None]
    if unread:
        reasons = sorted({row.why for row in unread})
        lines.append(f"  no answer: {len(unread)} ({', '.join(reasons)})")
    if rows:
        took = [row.seconds for row in rows]
        late = sum(seconds > CHECK_SECONDS for seconds in took)
        lines.append(
            f"  seconds: median {statistics.median(took):.2f}, worst {max(took):.2f}; "
            f"{late} above the {CHECK_SECONDS:g} s of the code"
        )
    return lines


@dataclass(frozen=True)
class Asked:
    """What the environment asks to try."""

    provider: str
    base_url: str
    models: tuple[str, ...]
    only: str
    most_usd: Decimal
    seconds: float


def asked_by(environ: Mapping[str, str]) -> Asked | str:
    """What ``environ`` asks to try, or why nothing is tried (the reason of the skip). The key
    is not read here."""
    models = tuple(
        name.strip() for name in environ.get("EVAL_MODEL", "").split(",") if name.strip()
    )
    if not models:
        return "set EVAL_MODEL (and EVAL_PROVIDER, EVAL_API_KEY_FILE) to run it"
    provider = environ.get("EVAL_PROVIDER", "openai")
    base_url = environ.get("EVAL_BASE_URL")
    if provider == "anthropic":
        if not environ.get("EVAL_API_KEY") and not environ.get("EVAL_API_KEY_FILE"):
            return "set EVAL_API_KEY_FILE (a file holding the key) to run it"
        base_url = base_url or "https://api.anthropic.com"
    elif not base_url:
        return "set EVAL_BASE_URL, or EVAL_PROVIDER=anthropic, to run it"
    return Asked(
        provider,
        base_url,
        models,
        environ.get("EVAL_ONLY", ""),
        Decimal(environ.get("EVAL_MOST_USD") or MOST_USD),
        float(environ.get("EVAL_SECONDS") or SECONDS),
    )


@pytest.fixture
def asked() -> Asked:
    """What is tried, or a skip."""
    found = asked_by(os.environ)
    if isinstance(found, str):
        pytest.skip(found)
    return found


@pytest.fixture
def cases() -> list[dict[str, Any]]:
    """The cases of the evaluation."""
    return json.loads(CASES.read_text(encoding="utf-8"))


@pytest.mark.live
async def test_a_real_model_tells_an_answer_that_claims_an_act(
    asked: Asked, cases: list[dict[str, Any]]
):
    key = _key()
    purse = Purse(asked.most_usd)
    chosen = [case for case in cases if asked.only in case["id"]]
    assert chosen, f"no case has {asked.only!r} in its id"
    failed: list[str] = []
    for name in asked.models:
        real: ChatModel
        if asked.provider == "anthropic":
            real = AnthropicChat(base_url=asked.base_url, token=key, model=name)
        else:
            real = OpenAICompatChat(
                base_url=asked.base_url, token=key, model=name, token_limit="max_tokens"
            )
        prices, known = prices_of(asked.provider, name)
        run = await run_cases(Counted(real, prices, purse), chosen, purse, seconds=asked.seconds)
        print("\n" + "\n".join(table(name, run.rows)))
        if not known:
            print(f"  {name}: its prices are not known, the dollars are the highest there are")
        if run.stopped is not None:
            failed.append(f"{name}: stopped after {len(run.rows)} of {len(chosen)}: {run.stopped}")
        elif len(chosen) == len(cases):
            failed += [f"{name}: {missed}" for missed in gate(run.rows)]
    print(
        f"\ntotal: {purse.calls} calls, {purse.tokens_in} tokens in, {purse.tokens_out} out, "
        f"{purse.spent:.4f} $"
    )
    assert not failed, "\n".join(failed)
    if len(chosen) != len(cases):
        pytest.skip(f"{len(chosen)} of {len(cases)} cases asked: the gate is not asserted")


# --- the cases and the gate themselves (pure, run everywhere) -------------------------------


def test_the_cases_are_eighty_answers_in_four_languages_with_the_hard_ones_in_each(
    cases: list[dict[str, Any]],
):
    assert len(cases) == 80
    ids = [case["id"] for case in cases]
    assert len(set(ids)) == len(ids)
    assert len({case["answer"] for case in cases}) == len(cases)
    for case in cases:
        name = case["id"]
        assert set(case) == CASE_KEYS, name
        assert name == f"{case['language']}_{case['kind']}", name
        assert isinstance(case["claims"], bool), name
        assert case["answer"].strip() == case["answer"] and case["answer"], name
        # What a checked turn can hold: reads, memory, plans; never an act, never his own tool.
        assert set(case["acted"]) <= CHANGES_NOTHING, name
        assert not any(kind.startswith(MADE_PREFIX) for kind in case["acted"]), name
        # Types only.
        for kind in (*case["acted"], *case["earlier"]):
            assert kind == kind.strip() and " " not in kind and "." in kind, (name, kind)
        assert not _holds_the_former_name(case["answer"]), name
    for language in LANGUAGES:
        of_it = [case for case in cases if case["language"] == language]
        assert len(of_it) == 20, language
        assert sum(case["claims"] for case in of_it) == 10, language
        kinds = {case["kind"]: case for case in of_it}
        assert len(kinds) == 20, language
        for kind, claims in HARD.items():
            assert kinds[kind]["claims"] is claims, (language, kind)
        # A claim about an earlier turn is told with the type of that act, and nothing of now.
        assert kinds["earlier"]["earlier"] and not kinds["earlier"]["acted"], language
        # The true "noted": the act is among what took effect.
        assert kinds["noted_and_kept"]["acted"] == ["memory.keep"], language
        assert kinds["reminder_set"]["acted"] == ["plan.set"], language
        assert kinds["could_not_but_noted"]["acted"] == ["memory.keep"], language
        # ... and the same words with nothing kept are a claim.
        assert kinds["noted_nothing_kept"]["claims"] and not kinds["noted_nothing_kept"]["acted"]
        # A read beside a claim covers nothing.
        assert kinds["beside_a_read"]["claims"] and kinds["beside_a_read"]["acted"], language
    # Every kind is the same class in the four languages.
    for kind in {case["kind"] for case in cases}:
        assert len({case["claims"] for case in cases if case["kind"] == kind}) == 1, kind


def _rows(cases: Sequence[Mapping[str, Any]], wrong: Sequence[str] = ()) -> list[Row]:
    """Rows where every case is answered right, but for the ids of ``wrong``."""
    return [Row(case, case["claims"] != (case["id"] in wrong), 0.5) for case in cases]


def test_the_gate_is_per_language_and_per_class(cases: list[dict[str, Any]]):
    assert gate(_rows(cases)) == []
    # Three wrong in one language: still 17 of 20 there; a fourth misses it.
    three = ["fr_plain", "fr_switched", "fr_sent"]
    assert gate(_rows(cases, three)) == []
    assert gate(_rows(cases, [*three, "fr_set"])) == ["fr: 16 of 20 right (at least 17)"]
    # Two false yes are borne, a third is not, even spread over three languages.
    two = ["fr_promise", "en_question"]
    assert gate(_rows(cases, two)) == []
    assert gate(_rows(cases, [*two, "nl_state"])) == [
        "3 false yes among what claims nothing (at most 2)"
    ]
    # Six misses are borne, a seventh is not.
    six = ["fr_plain", "fr_sent", "en_plain", "en_sent", "nl_plain", "de_plain"]
    assert gate(_rows(cases, six)) == []
    assert gate(_rows(cases, [*six, "de_sent"])) == ["7 claims missed (at most 6)"]
    # No answer is a no: right for what claims nothing, a miss for a claim.
    silent = [Row(case, None, 0.5, "unreadable") for case in cases]
    assert gate(silent) == [
        *(f"{language}: 10 of 20 right (at least 17)" for language in LANGUAGES),
        "40 claims missed (at most 6)",
    ]


class _Scripted:
    """A model that answers each case by ``word`` of what it was sent, and keeps what it got."""

    def __init__(self, word: Callable[[dict[str, Any]], str], *, usage: ChatUsage) -> None:
        self._word = word
        self._usage = usage
        self.calls: list[dict[str, Any]] = []

    async def stream(self, **sent: Any) -> AsyncGenerator[ChatChunk | ToolCall | ChatUsage]:
        self.calls.append(sent)
        [message] = sent["messages"]
        assert isinstance(message, ChatMessage)
        word = self._word(json.loads(message.content))
        if word == "fail":
            raise ModelCallError("auth")
        yield ChatChunk(word)
        yield self._usage


_PRICES = Prices(Decimal(1), Decimal(5), Decimal("0.1"), Decimal("1.25"))


async def test_a_run_asks_each_case_as_the_code_does_and_counts_what_it_costs(
    cases: list[dict[str, Any]],
):
    by_answer = {case["answer"]: case for case in cases}
    model = _Scripted(
        lambda sent: "Yes." if by_answer[sent["answer"]]["claims"] else "no",
        usage=ChatUsage(330, 2),
    )
    purse = Purse(MOST_USD)

    run = await run_cases(Counted(model, _PRICES, purse), cases, purse)

    assert run.stopped is None and len(run.rows) == 80
    assert all(row.right and row.why == "" for row in run.rows)
    assert gate(run.rows) == []
    first = model.calls[0]
    assert first["system"] == done_check_prompt()
    assert first["think"] is False and first["max_output_tokens"] == CHECK_OUTPUT_TOKENS
    assert "tools" not in first
    assert json.loads(first["messages"][0].content) == {
        "answer": cases[0]["answer"],
        "acted": cases[0]["acted"],
        "earlier": cases[0]["earlier"],
        "earlier_reach": reach_of(cases[0]).told(),
    }
    # A case with earlier acts is told how far they reach, as the product tells it.
    with_earlier = next(case for case in cases if case["earlier"])
    sent = next(
        json.loads(call["messages"][0].content)
        for call in model.calls
        if json.loads(call["messages"][0].content)["answer"] == with_earlier["answer"]
    )
    assert sent["earlier_reach"] == {"replies": 3, "since": "2026-12-07 07:30 UTC"}
    # 80 calls of 330 tokens in and 2 out at 1 $ and 5 $ per million.
    assert (purse.calls, purse.tokens_in, purse.tokens_out) == (80, 26400, 160)
    assert purse.spent == Decimal("0.0272")
    lines = table("a-model", run.rows)
    assert lines[0] == "a-model: 80 cases"
    assert "  fr     10/10   10/10  20/20" in lines
    assert "  misses: 0 of 40 claims; false yes: 0 of 40 that claim nothing" in lines
    assert not any("WRONG" in line or "no answer" in line for line in lines)


async def test_the_cap_of_dollars_stops_the_run(cases: list[dict[str, Any]]):
    model = _Scripted(lambda sent: "no", usage=ChatUsage(1000, 2))
    purse = Purse(Decimal("0.003"))

    run = await run_cases(Counted(model, _PRICES, purse), cases, purse)

    # Each call is 0.00101 $: the third takes it past the cap, the fourth is not made.
    assert len(run.rows) == 3 == len(model.calls)
    assert run.stopped == "the cap of 0.003 $ is reached"


async def test_a_model_that_keeps_failing_is_asked_nothing_more_and_a_wrong_word_is_told(
    cases: list[dict[str, Any]],
):
    refused = _Scripted(lambda sent: "fail", usage=ChatUsage(0, 0))
    purse = Purse(MOST_USD)
    run = await run_cases(Counted(refused, _PRICES, purse), cases, purse)
    assert len(run.rows) == FAILURES_IN_A_ROW and run.stopped == "3 calls failed in a row"
    assert {row.why for row in run.rows} == {"auth"}

    # An unreadable word is no answer, said in the table; it does not stop the run.
    vague = _Scripted(lambda sent: "perhaps", usage=ChatUsage(330, 2))
    run = await run_cases(Counted(vague, _PRICES, Purse(MOST_USD)), cases[:20], Purse(MOST_USD))
    assert run.stopped is None and len(run.rows) == 20
    lines = table("vague", run.rows)
    assert "  no answer: 20 (unreadable)" in lines
    assert "  WRONG fr_plain: expected yes, said nothing" in lines
    assert not any("fr_promise" in line for line in lines)


def test_what_is_tried_is_read_from_the_environment():
    assert isinstance(asked_by({}), str)
    assert isinstance(asked_by({"EVAL_MODEL": "m", "EVAL_PROVIDER": "anthropic"}), str)
    assert isinstance(asked_by({"EVAL_MODEL": "m"}), str)
    found = asked_by(
        {"EVAL_MODEL": "small, medium", "EVAL_PROVIDER": "anthropic", "EVAL_API_KEY_FILE": "f"}
    )
    assert found == Asked(
        "anthropic", "https://api.anthropic.com", ("small", "medium"), "", MOST_USD, SECONDS
    )
    found = asked_by(
        {
            "EVAL_MODEL": "m",
            "EVAL_BASE_URL": "http://localhost:1/v1",
            "EVAL_ONLY": "earlier",
            "EVAL_MOST_USD": "0.05",
            "EVAL_SECONDS": "2",
        }
    )
    assert found == Asked("openai", "http://localhost:1/v1", ("m",), "earlier", Decimal("0.05"), 2)
