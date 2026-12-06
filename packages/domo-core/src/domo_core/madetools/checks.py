"""The checks of a version of a tool before its first use (spec 6), all automatic, in this order,
the first that fails ending them (the most costly come last; the report keeps what ran):

1. its parameters are within the part of JSON Schema the core reads (``schema.unsupported``);
2. its code uses only what a tool may (``imports.forbidden``, by ``ast``, never executed), its
   texts and its examples have no shape of a secret, its description is one plain line of
   1 to ``MAX_DESCRIPTION`` characters (``secret_shape``, a finding of this check), and there is
   at least one example to check it against;
3. the analyser, in the sandbox (``Sandbox.scan``): a finding of severity medium or high fails
   (the launcher answers a high ``B000`` when it could not read the code);
4. the dry runs, in the sandbox, on the build's examples: each one is given its example's
   ``entry`` as its arguments, the time of now, for whom it runs (the name of whoever opened the
   build, or none for the house) and that it is a dry run (``"dry_run": true``, which the program
   reads as ``domo.dry_run``), the time limit of the tool but ``dry_run_seconds`` at most (an
   example is quick), and its ``memory_mb`` and ``output_bytes`` (what the sandbox's machine
   cannot give is ``not_here``, said with the setting); it passes when it ends ``done`` with
   what a tool may give back, its result itself (``launch.result_of``: any JSON value of
   ``result_bytes`` at most), equal to the example's ``expected`` as JSON. A dry run keeps
   nothing and is no launch: its program's requests are answered by what answers a real launch
   (``means.Means``), in a dry run, with the operations the tool declares (see
   ``madetools.means``: what is refused for real by its form is refused alike; a ``begin`` is
   let through, an action, a tool, a later launch and a wake do nothing; the reads and writes
   run in one transaction of the tools' base, rolled back when the dry run ends), within the
   bounds of the build's tool (``madetools.settings``: its own, else the house's, else the
   starts; the build reads them and gives them, ``settings``);
5. the review, by another call of a model (the task ``tool_review``, never under ``medium``,
   ``prompts/tool_review.md``): it is given the purpose, the description, the parameters, the
   operations and their risks (with the accounts and addresses each one names), the addresses open
   for the tool now (``open_addresses``: host, port, whether a port of the machine that hosts
   Domo), the accounts its operations name (``accounts``), and the code, as data, and answers
   ``fine: <reason>`` or
   ``alert: <reason>``; anything else is an alert. No model, a call that fails or takes too long:
   ``unavailable``.

A dry run reads the tools' base for real, so what it returned may hold what the household
keeps there: the model that writes the tool is never given it, and it is never kept. A dry run
that ended ``done`` without the expected result tells where the two differ instead
(``differences``: the paths, the kind of each side, and a value only when it is a short scalar
under the one reduction of ``conversation.seen.short_scalars``), ``DIFFERS_MOST`` paths at most:
that is what the next round reads and what is kept with the version.

A sandbox that does not answer during 3 or 4 (``SandboxUnavailable``), or a review
``unavailable``, is no answer at all: the report ``waits`` and nothing of it is kept (the build
keeps the submission and checks it again later). ``CheckReport.for_model`` is what the model
that wrote the code reads of it at its next round, and is kept with the version
(``MadeToolVersion.checks``);
``CheckReport.audited`` is what the audit log keeps (results and counts, never the code, a
finding's words or the reviewer's).

``refusal_of`` reads why a round of a build made no tool from what was kept of it (a version's
``checks``, or nothing when the round kept no version): which of seven (the five checks, a round
that could not be settled, a round with nothing submitted) and why, in one line
(``refusal_in_a_line``); ``tool_look`` shows it of a build in progress, and Domo is woken with it
when the rounds keep being refused (``madetools.troubles``).
"""

import json
from collections.abc import Mapping, Sequence
from contextlib import aclosing
from dataclasses import dataclass, field
from functools import cache
from importlib import resources
from typing import Final, Literal, Protocol, cast

import anyio
from domo_common.gatekeeper_api import OpenAddress
from domo_common.sandbox_api import ANSWER_CEILING_BYTES, JsonObject, RunRequest, ScanFinding
from pydantic import JsonValue

from domo_core.conversation.seen import NOT_KEPT, SCALAR_CHARS, names_a_secret, short_scalars
from domo_core.llm.levels import Level
from domo_core.llm.tasks import TaskKind
from domo_core.llm.types import ChatChunk, ChatMessage, ChatModel, ModelCallError
from domo_core.madetools.imports import forbidden, secret_literals
from domo_core.madetools.launch import HOUSE, LaunchDeps, NotAResult, not_here, result_of
from domo_core.madetools.means import Chain, LaunchScope, Means, too_many_requests
from domo_core.madetools.risks import Operation, accounts_named, kept_operations
from domo_core.madetools.schema import same_json, unsupported
from domo_core.madetools.settings import starts, wait_for
from domo_core.memory.service import (
    refuses_secret_shapes,
    refuses_secrets_beside_thing_ids,
)
from domo_core.policy.roles import domo_actor
from domo_core.sandbox_client import SandboxNotHere, SandboxUnavailable
from domo_core.text import is_plain_line

MAX_DESCRIPTION: Final = 200
# What a reason of the reviewer keeps at most.
MAX_REVIEW_REASON: Final = 300
# The severities of the analyser that fail the check.
BLOCKING: Final = frozenset({"MEDIUM", "HIGH"})
# How much the review may write (it may think first); how long it may take is Domo's
# ``review_seconds``.
REVIEW_OUTPUT_TOKENS: Final = 4000

type Review = Literal["fine", "alert", "unavailable", "not_run"]
type Result = Literal["pass", "fail", "not_run"]

# The rules a version is reviewed under, kept with its report (``checks["rules"]``). 2: a tool
# that acts on things gives the state read after the act, keeps the names, takes several things
# in one call and filters a listing where it reads it (asked of the writer, ``toolmaking.md``, and
# checked by the reviewer, ``tool_review.md``: no dry run can prove a read-back, where ``out``
# sends nothing). 3: a listing whose filters match nothing never comes back empty, it widens
# (``nothing_matched``, ``wider``). A version made under fewer says so at a look (``tool_look``).
RULES: Final = 3

# How many paths the difference of a dry run tells at most.
DIFFERS_MOST: Final = 20
# How the whole result is named in a path, when the two differ at the top.
_TOP: Final = "(the result)"
# What a side that is not there is told as.
_MISSING: Final = "missing"

# What the line of a refusal keeps at most.
MAX_REFUSAL: Final = 300
# What is said of a round that kept no version, when the round left no note of its own.
NO_SUBMISSION: Final = "the writer submitted nothing"
# The checks, in the order they run.
_CHECKS: Final = ("parameters", "imports", "scan", "dry_runs", "review")

type RefusedFor = Literal[
    "parameters", "imports", "scan", "dry_runs", "review", "unsettled", "no_submission"
]

_SECRET: Final = "a text has the shape of a secret (a key, a token, a code): none goes in a tool"
_BAD_OUTPUT: Final = "bad_output"
_NO_EXAMPLE: Final = "there is no example to check it against"
# What the review says when none was asked (``check`` with ``review=False``).
NOT_REVIEWED: Final = "no review was asked: the code is the project's own"


class ReviewModels(Protocol):
    """Where the review's model comes from (``llm.picker.ModelPicker``)."""

    async def model_for(
        self, task: TaskKind, *, at_least: Level | None = None
    ) -> ChatModel | None: ...


@dataclass(frozen=True)
class CheckDeps:
    """What the checks need: what a launch needs (``launch``: the sandbox, the database, the
    clock, the catalog and the tools' base, which answer the dry runs; nobody is woken by them),
    where the review's model comes from (``None``: there is no model), the time a dry run is given
    (ISO, in the household's zone) and the name it is given of whom it runs for (``None``: the
    house)."""

    launch: LaunchDeps
    models: ReviewModels | None
    now: str
    for_name: str | None


@dataclass(frozen=True)
class DryRun:
    """One dry run: the example (from 1), how it ended (a status of the sandbox, or
    ``bad_output`` when what it gave back is not what a tool may), whether its result was the
    expected one, the last line of its error when it stopped on one, and the result it gave
    (``got``: ``None`` unless it ended ``done``; Domo reads it with ``tool_check``, the model that
    writes a tool never), and, when it ended ``done`` without the expected result, where the two
    differ (``differs``, ``differences``: what the model that writes is told instead)."""

    example: int
    status: str
    matched: bool
    error: str | None = None
    # What it gave, for Domo: not part of what the run was (it compares by its form alone).
    got: JsonValue = field(default=None, compare=False)
    # Where what it gave differs from what was expected, reduced: never the result itself.
    differs: list[JsonObject] | None = field(default=None, compare=False)

    @property
    def passed(self) -> bool:
        return self.status == "done" and self.matched


def _kind(value: object) -> str:
    """The kind of one side of a difference: never its content."""
    if isinstance(value, dict):
        return f"object({len(cast(dict[str, object], value))} keys)"
    if isinstance(value, list):
        return f"list({len(cast(list[object], value))})"
    if isinstance(value, str):
        return f"text({len(value)})"
    if isinstance(value, bool):
        return "boolean"
    if value is None:
        return "null"
    return "number"


def _short_value(value: JsonValue, key: str | None) -> tuple[bool, JsonValue]:
    """Whether ``value`` (under ``key``) is a scalar the one reduction keeps
    (``conversation.seen.short_scalars``: short, under no key named as a secret, with no shape of
    a secret), and what it keeps of it."""
    if isinstance(value, dict | list):
        return False, None
    kept = short_scalars(value, key=key)
    if kept == NOT_KEPT and value != NOT_KEPT:
        return False, None
    if isinstance(value, str) and kept != value and kept == f"text({len(value)})":
        return False, None
    return True, kept


def _step(path: str, name: str) -> str:
    """The path of the key ``name`` under ``path`` (a key is cut like any kept text)."""
    name = "".join(ch for ch in name if ch.isprintable())[:SCALAR_CHARS]
    return f"{path}.{name}" if path else name


def _object(value: object) -> dict[str, JsonValue] | None:
    return cast(dict[str, JsonValue], value) if isinstance(value, dict) else None


def _items(value: object) -> list[JsonValue] | None:
    return cast(list[JsonValue], value) if isinstance(value, list) else None


def differences(got: JsonValue, expected: JsonValue) -> list[JsonObject]:
    """Where ``got`` (what a dry run returned) differs from ``expected``, ``DIFFERS_MOST`` paths at
    most, in the order of ``expected``: for each, its ``path`` (``after[0].state``), the kind of
    each side (``got``, ``expected``: ``object(n keys)``, ``list(n)``, ``text(n)``, ``number``,
    ``boolean``, ``null``, or ``missing``), and the side's value (``got_value``,
    ``expected_value``) only when it is a short scalar the one reduction keeps. Nothing else of
    ``got`` is in it: a long text read from the base is told by its length, and nothing at or
    anywhere below a key that names a secret is told by more than its kind."""
    found: list[JsonObject] = []
    # Read without recursion: what is still to compare, the last first. ``hidden``: a key on the
    # way down names a secret, so no value below it is told.
    todo: list[tuple[str, str | None, bool, object, object]] = [("", None, False, got, expected)]
    absent = object()
    while todo and len(found) < DIFFERS_MOST:
        path, key, hidden, mine, theirs = todo.pop()
        ours, others = _object(mine), _object(theirs)
        if ours is not None and others is not None:
            names = [*others, *(name for name in ours if name not in others)]
            todo.extend(
                (
                    _step(path, name),
                    name,
                    hidden or names_a_secret(name),
                    ours.get(name, absent),
                    others.get(name, absent),
                )
                for name in reversed(names)
            )
            continue
        items, wanted = _items(mine), _items(theirs)
        if items is not None and wanted is not None:
            todo.extend(
                (
                    f"{path}[{place}]",
                    key,
                    hidden,
                    items[place] if place < len(items) else absent,
                    wanted[place] if place < len(wanted) else absent,
                )
                for place in reversed(range(max(len(items), len(wanted))))
            )
            continue
        if mine is not absent and theirs is not absent and same_json(mine, theirs):
            continue
        told: JsonObject = {"path": path or _TOP}
        for side, value in (("got", mine), ("expected", theirs)):
            if value is absent:
                told[side] = _MISSING
                continue
            told[side] = _kind(value)
            short, kept = _short_value(cast(JsonValue, value), key)
            if short and not hidden:
                told[f"{side}_value"] = kept
        found.append(told)
    return found


def _blocking(finding: ScanFinding) -> bool:
    return finding.severity.upper() in BLOCKING


@dataclass
class CheckReport:
    """What the checks said of one version (see the module docstring). A check that did not run
    (an earlier one failed) is ``None`` (``scan``, ``dry_runs``) or ``not_run`` (``review``).
    ``parameters`` and ``imports`` are the findings of the first two checks, one line each."""

    parameters: list[str] = field(default_factory=lambda: [])
    imports: list[str] = field(default_factory=lambda: [])
    scan: list[ScanFinding] | None = None
    dry_runs: list[DryRun] | None = None
    review: Review = "not_run"
    review_reason: str = ""
    sandbox_down: bool = False

    @property
    def waits(self) -> bool:
        """Whether the checks could not be made (the sandbox or the reviewer did not answer):
        nothing of it counts."""
        return self.sandbox_down or self.review == "unavailable"

    @property
    def passed(self) -> bool:
        """No finding in the first two checks, none of severity medium or high from the analyser,
        every dry run ``done`` with the expected result, and the review ``fine``."""
        return (
            not self.parameters
            and not self.imports
            and self.scan is not None
            and not any(_blocking(finding) for finding in self.scan)
            and self.dry_runs is not None
            and all(run.passed for run in self.dry_runs)
            and self.review == "fine"
        )

    def results(self) -> dict[str, Result]:
        """How each of the five checks went."""
        scan_ok = self.scan is not None and not any(_blocking(f) for f in self.scan)
        runs_ok = self.dry_runs is not None and all(run.passed for run in self.dry_runs)
        review: Result = "not_run"
        if self.review in ("fine", "alert"):
            review = "pass" if self.review == "fine" else "fail"
        return {
            "parameters": "fail" if self.parameters else "pass",
            "imports": "not_run" if self.parameters else ("fail" if self.imports else "pass"),
            "scan": "not_run" if self.scan is None else ("pass" if scan_ok else "fail"),
            "dry_runs": "not_run" if self.dry_runs is None else ("pass" if runs_ok else "fail"),
            "review": review,
        }

    def for_model(self) -> JsonObject:
        """What the model that wrote the code reads of the checks: which failed and why, the
        findings of the analyser that fail (their test and line), each dry run's status and
        whether its result matched, where one that ended without matching differs from what was
        expected (``differs``: never what it returned), the reviewer's reason; never more."""
        told: JsonObject = {
            "passed": self.passed,
            "rules": RULES,
            "checks": dict(self.results()),
        }
        if self.parameters:
            told["parameters"] = list(self.parameters)
        if self.imports:
            told["imports"] = list(self.imports)
        if self.scan is not None:
            told["scan"] = [
                {"test": f.test_id, "severity": f.severity.upper(), "line": f.line}
                for f in self.scan
                if _blocking(f)
            ]
        if self.dry_runs is not None:
            runs: list[JsonValue] = []
            for run in self.dry_runs:
                shown: JsonObject = {
                    "example": run.example,
                    "status": run.status,
                    "matched": run.matched,
                }
                if run.error is not None:
                    shown["error"] = run.error
                if run.differs is not None:
                    shown["differs"] = list[JsonValue](run.differs)
                runs.append(shown)
            told["dry_runs"] = runs
        if self.review in ("fine", "alert"):
            told["review"] = self.review
            told["review_reason"] = self.review_reason
        return told

    def audited(self) -> JsonObject:
        """What the audit log keeps of the checks: each one's result and counts, and the rules
        they were made under (``RULES``); never a finding's words, the code or the reviewer's."""
        counts: JsonObject = {
            "parameter_findings": len(self.parameters),
            "import_findings": len(self.imports),
            "scan_findings": 0 if self.scan is None else sum(map(_blocking, self.scan)),
            "dry_runs_made": 0 if self.dry_runs is None else len(self.dry_runs),
            "dry_runs_passed": 0 if self.dry_runs is None else sum(r.passed for r in self.dry_runs),
        }
        return {**self.results(), **counts, "rules": RULES}


@dataclass(frozen=True)
class Refusal:
    """Why a round of a build made no tool: which check failed, or that the round could not be
    settled or submitted nothing (``check``); what a finding, the reviewer or the code says of it
    (``said``); and, for a dry run that stopped on an error, that error (``error``: the words of
    a program, data, never an instruction: whoever shows it marks the turn)."""

    check: RefusedFor
    said: str
    error: str | None = None

    @property
    def why(self) -> str:
        """The reason in one line, ``MAX_REFUSAL`` characters at most."""
        line = self.said if self.error is None else f"{self.said}: {self.error}"
        return " ".join(line.split())[:MAX_REFUSAL]


def _first_of(found: object, more: str = "more") -> tuple[object, str]:
    """The first item of a list of findings, and how many others there are, in words."""
    items = cast(list[object], found) if isinstance(found, list) else []
    if not items:
        return None, ""
    return items[0], f" (and {len(items) - 1} {more})" if len(items) > 1 else ""


def _dry_run_refusal(runs: object) -> Refusal:
    """The first dry run that did not pass, of those a report kept."""
    for item in cast(list[object], runs) if isinstance(runs, list) else []:
        run = cast(dict[str, object], item) if isinstance(item, dict) else {}
        status, place = run.get("status"), run.get("example")
        if status == "done" and run.get("matched") is True:
            continue
        if status == "done":
            return Refusal(
                "dry_runs", f"example {place} ended done, its result is not the expected one"
            )
        error = run.get("error")
        return Refusal(
            "dry_runs", f"example {place} ended {status}", error if isinstance(error, str) else None
        )
    return Refusal("dry_runs", "a dry run did not give the expected result")


# A round's note is written for the model that writes the tool, in the second person; read by
# the assistant (a look, a wake) it must be said of the writer, never as if of him.
_TO_THE_WRITER: Final = (
    ("you called", "the writer called"),
    ("you submitted", "the writer submitted"),
    ("your submission", "the writer's submission"),
)


def _of_the_writer(note: str) -> str:
    for said, of_the_writer in _TO_THE_WRITER:
        if note.startswith(said):
            return of_the_writer + note[len(said) :]
    return note


def refusal_of(checks: Mapping[str, object] | None, *, note: str | None = None) -> Refusal | None:
    """Why the round that kept ``checks`` (a version's ``MadeToolVersion.checks``) made no tool;
    ``None`` for what is no refusal read here (a version that passed, one that waits for its
    checks, one its build's end refused unchecked). Without ``checks`` the round kept no version:
    nothing was submitted, and ``note`` is what the round said of itself."""
    if checks is None:
        return Refusal("no_submission", _of_the_writer(note) if note else NO_SUBMISSION)
    if "unsettled" in checks:
        said = checks["unsettled"]
        return Refusal("unsettled", said if isinstance(said, str) else "it could not be settled")
    results = checks.get("checks")
    if checks.get("passed") is not False or not isinstance(results, dict):
        return None
    words = cast(dict[str, object], results)
    failed = next((name for name in _CHECKS if words.get(name) == "fail"), None)
    if failed == "parameters" or failed == "imports":
        first, more = _first_of(checks.get(failed))
        return Refusal(failed, f"{first if isinstance(first, str) else 'a finding'}{more}")
    if failed == "scan":
        first, more = _first_of(checks.get("scan"))
        finding = cast(dict[str, object], first) if isinstance(first, dict) else {}
        return Refusal(
            "scan",
            f"{finding.get('test')} ({finding.get('severity')}) at line "
            f"{finding.get('line')}{more}",
        )
    if failed == "dry_runs":
        return _dry_run_refusal(checks.get("dry_runs"))
    if failed == "review":
        reason = checks.get("review_reason")
        return Refusal("review", reason if isinstance(reason, str) and reason else "an alert")
    return None


def refusal_in_a_line(
    checks: Mapping[str, object] | None, *, note: str | None = None
) -> tuple[str, str] | None:
    """Which check refused the round that kept ``checks``, and why, in one line of
    ``MAX_REFUSAL`` characters at most (``refusal_of``): one of ``parameters``, ``imports``,
    ``scan`` with a finding, ``dry_runs`` with a dry run's status and error, ``review`` with the
    reviewer's reason; ``unsettled`` when the kept checks say so; ``no_submission`` with ``note``
    when there is no version to read."""
    refusal = refusal_of(checks, note=note)
    return None if refusal is None else (refusal.check, refusal.why)


def _description_findings(description: str) -> list[str]:
    if not description.strip() or len(description) > MAX_DESCRIPTION:
        return [f"the description is 1 to {MAX_DESCRIPTION} characters"]
    if not is_plain_line(description):
        return ["the description is one plain line"]
    return []


def _texts_of(value: object) -> list[str]:
    """Every text in ``value``, keys and values, at any depth."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        found: list[str] = []
        for key, item in cast(dict[object, object], value).items():
            if isinstance(key, str):
                found.append(key)
            found.extend(_texts_of(item))
        return found
    if isinstance(value, list):
        return [text for item in cast(list[object], value) for text in _texts_of(item)]
    return []


def _code_findings(code: str, description: str, examples: Sequence[object]) -> list[str]:
    found = forbidden(code)
    found.extend(f"line {line}: {_SECRET}" for line in secret_literals(code))
    found.extend(_description_findings(description))
    # An example names things of the house: a thing's identifier is no secret there (only
    # there: the description and the code are read by the plain guard).
    if refuses_secret_shapes(description) or any(
        refuses_secrets_beside_thing_ids(text) for text in _texts_of(list(examples))
    ):
        found.append(_SECRET)
    return found


def _schema_of(parameters: object) -> JsonObject:
    """The parameters of a tool as an object (``{}`` when they are not one)."""
    return cast(JsonObject, parameters) if isinstance(parameters, dict) else {}


def _example(item: object) -> tuple[JsonObject, JsonValue]:
    """The arguments and the expected result of an example (``tools.made_tools`` checked its
    shape: ``{entry, expected}``)."""
    example = cast(dict[str, JsonValue], item) if isinstance(item, dict) else {}
    entry = example.get("entry")
    return (cast(JsonObject, entry) if isinstance(entry, dict) else {}), example.get("expected")


async def _dry_run(
    deps: CheckDeps,
    code: str,
    place: int,
    item: object,
    max_seconds: int,
    operations: Mapping[str, Operation],
    name: str | None,
    parameters: JsonObject,
    settings: Mapping[str, int],
) -> DryRun:
    arguments, expected = _example(item)
    request = RunRequest(
        code=code,
        entry={"arguments": arguments, "now": deps.now, "for": deps.for_name, "dry_run": True},
        max_seconds=min(max_seconds, settings["dry_run_seconds"]),
        memory_mb=settings["memory_mb"],
        output_bytes=settings["output_bytes"],
        answer_bytes=min(settings["result_bytes"], ANSWER_CEILING_BYTES),
    )
    # A trial for nobody: as the house, judged by no one's rights, its requests done without
    # effect (``madetools.means``). The tool's own name is its path: it may not launch itself.
    means = Means(
        deps.launch,
        LaunchScope(
            tool_name=None,
            tool_id=None,
            for_whom=HOUSE,
            actor=domo_actor(),
            depth=0,
            chain=Chain(),
            waited=False,
            path=() if name is None else (name,),
            dry_run=True,
            operations=operations,
            parameters=parameters,
            settings=settings,
        ),
    )
    try:
        ran = await deps.launch.sandbox.run(request, answer=means.answer)
    except SandboxNotHere as refused:
        # Its machine cannot give what the tool's settings ask: said with the setting.
        return DryRun(place, "not_here", False, str(not_here(refused, settings)["reason"]))
    finally:
        await means.end()
    if means.too_many:
        # The core stopped it, as it would a launch.
        return DryRun(place, ran.status, False, too_many_requests(settings["requests_per_launch"]))
    if ran.status != "done":
        # The program's words, or else the sandbox's own note on how it ended.
        return DryRun(place, ran.status, False, ran.error if ran.error is not None else ran.note)
    try:
        result = result_of(ran.output, settings["result_bytes"])
    except NotAResult as wrong:
        return DryRun(place, _BAD_OUTPUT, False, str(wrong))
    matched = same_json(result, expected)
    return DryRun(
        place,
        "done",
        matched,
        got=result,
        differs=None if matched else differences(result, expected),
    )


async def dry_runs(
    deps: CheckDeps,
    *,
    code: str,
    examples: Sequence[object],
    max_seconds: int,
    operations: Mapping[str, Operation],
    name: str | None,
    parameters: JsonObject,
    settings: Mapping[str, int],
) -> list[DryRun]:
    """The dry runs of ``code`` on ``examples`` (``{entry, expected}``), one after the other (see
    the module docstring, check 4): nothing of them is kept. Raises ``SandboxUnavailable`` when the
    sandbox does not answer. ``tools.made_tools``'s ``tool_check`` runs them on a tool's version in
    force."""
    return [
        await _dry_run(deps, code, place, item, max_seconds, operations, name, parameters, settings)
        for place, item in enumerate(examples, start=1)
    ]


@cache
def review_prompt() -> str:
    """The system prompt of the review (``prompts/tool_review.md``), read once."""
    path = resources.files("domo_core.prompts").joinpath("tool_review.md")
    return path.read_text(encoding="utf-8").strip()


def read_review(text: str) -> tuple[Literal["fine", "alert"], str]:
    """The reviewer's answer: ``fine`` only when it begins with ``fine:`` (the word in any case),
    with its reason; anything else is an ``alert``, with the reason it gave after ``alert:``, or
    else that it answered nothing readable. The reason is one plain line, ``MAX_REVIEW_REASON``
    characters at most."""
    lines = text.strip().splitlines()
    first = lines[0].strip() if lines else ""
    word, colon, reason = first.partition(":")
    reason = reason.strip()[:MAX_REVIEW_REASON].rstrip()
    if not is_plain_line(reason):
        reason = ""
    if colon and word.strip().casefold() == "fine":
        return "fine", reason
    if colon and word.strip().casefold() == "alert":
        return "alert", reason or "the reviewer gave no reason"
    return "alert", "the reviewer's answer was neither fine nor alert"


async def _review(
    models: ReviewModels | None,
    *,
    purpose: str,
    code: str,
    description: str,
    parameters: object,
    operations: Mapping[str, Operation],
    open_addresses: Sequence[OpenAddress],
    seconds: int,
) -> tuple[Review, str]:
    """The review of a code by another call of a model (see the module docstring), ``seconds`` at
    most (Domo's ``review_seconds``)."""
    model = None if models is None else await models.model_for("tool_review")
    if model is None:
        return "unavailable", ""
    case = {
        "purpose": purpose,
        "description": description,
        "parameters": parameters,
        "operations": kept_operations(operations),
        "open_addresses": [address.model_dump(mode="json") for address in open_addresses],
        "accounts": list(accounts_named(operations)),
        "code": code,
    }
    pieces: list[str] = []
    with anyio.move_on_after(wait_for(seconds)):
        try:
            stream = model.stream(
                system=review_prompt(),
                messages=[ChatMessage("user", json.dumps(case, ensure_ascii=False))],
                max_output_tokens=REVIEW_OUTPUT_TOKENS,
            )
            async with aclosing(stream) as items:
                async for item in items:
                    if isinstance(item, ChatChunk):
                        pieces.append(item.text)
        except ModelCallError:
            return "unavailable", ""
        return read_review("".join(pieces))
    return "unavailable", ""


async def check(
    deps: CheckDeps,
    *,
    code: str,
    description: str,
    parameters: object,
    examples: Sequence[object],
    purpose: str = "",
    max_seconds: int | None = None,
    operations: Mapping[str, Operation] | None = None,
    name: str | None = None,
    settings: Mapping[str, int] | None = None,
    open_addresses: Sequence[OpenAddress] = (),
    review: bool = True,
) -> CheckReport:
    """The five checks of a version (see the module docstring), in order, the first that fails
    ending them. ``purpose`` is what the tool must do (for the reviewer), ``open_addresses`` the
    addresses open for the tool now (for the reviewer: nothing is opened), ``max_seconds`` the time
    of a launch of the tool (a dry run takes ``dry_run_seconds`` at most; ``None``: the
    ``run_seconds`` of ``settings``), ``operations`` those the tool declares (a ``begin`` of any
    other is refused, as it would be when it runs), ``name`` the tool's (a dry run that launches it
    is refused, as it would be), ``settings`` the bounds of the dry runs (``None``: the starts).
    ``review=False`` leaves out the review alone (a starter tool is the project's own code, read by
    its authors: no model is asked, and the review is ``fine`` with ``NOT_REVIEWED`` as its
    reason; the other four checks run as for any version). It never raises for what the sandbox
    or the model do: a sandbox that does not answer is ``sandbox_down``, a reviewer that does not,
    ``unavailable``."""
    bounds = starts() if settings is None else settings
    seconds = bounds["run_seconds"] if max_seconds is None else max_seconds
    declared = operations or {}
    schema = _schema_of(parameters)
    report = CheckReport(parameters=unsupported(parameters))
    if report.parameters:
        return report
    report.imports = _code_findings(code, description, examples)
    if not examples:
        report.imports.append(_NO_EXAMPLE)
    if report.imports:
        return report
    try:
        report.scan = list((await deps.launch.sandbox.scan(code)).findings)
        if any(_blocking(finding) for finding in report.scan):
            return report
        report.dry_runs = await dry_runs(
            deps,
            code=code,
            examples=examples,
            max_seconds=seconds,
            operations=declared,
            name=name,
            parameters=schema,
            settings=bounds,
        )
    except SandboxUnavailable:
        report.sandbox_down = True
        return report
    if not all(run.passed for run in report.dry_runs):
        return report
    if not review:
        report.review, report.review_reason = "fine", NOT_REVIEWED
        return report
    report.review, report.review_reason = await _review(
        deps.models,
        purpose=purpose,
        code=code,
        description=description,
        parameters=parameters,
        operations=declared,
        open_addresses=open_addresses,
        seconds=bounds["review_seconds"],
    )
    return report
