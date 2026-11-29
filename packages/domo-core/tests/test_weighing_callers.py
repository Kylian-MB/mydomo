"""Every path by which someone else's yes makes a request run goes through the one gate that holds
it for its weighing (``confirmations.service._held_for_weighing``, ``confirmations.weighing``).

A yes makes a stored request run in one place only, ``service._run_and_settle``: each function
that calls it must call the gate before it, so that a yes owed a weighing is held instead of run.
The other ways a request runs on (a chain continued, or resumed after an arrival) run under a yes
already given, and weighed then: they never take a new one. Read from the source, so that a path
added later is checked too."""

import ast
from pathlib import Path

import domo_core

SOURCE = Path(domo_core.__file__).parent
SERVICE = SOURCE / "confirmations" / "service.py"

# The functions of the service that make a request run after a yes, each through the gate.
RUNNERS = {
    "_decide",
    "_amend",
    "_run_his_change",
    "_amend_rights",
    "_amend_chain",
}
# Where the context of a run is told who said yes (``ToolContext.approved_by``): the run of a yes,
# and the rest of a chain under the yes already given (weighed when it was given).
APPROVED_BY = {
    ("confirmations/service.py", "_run_and_settle"),
    ("tools/chain.py", "run_under_the_same_yes"),
}


def _functions(path: Path) -> list[ast.AsyncFunctionDef | ast.FunctionDef]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [
        node for node in ast.walk(tree) if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef))
    ]


def _calls(node: ast.AST, name: str) -> list[ast.Call]:
    found: list[ast.Call] = []
    for inner in ast.walk(node):
        if isinstance(inner, ast.Call):
            func = inner.func
            if (isinstance(func, ast.Name) and func.id == name) or (
                isinstance(func, ast.Attribute) and func.attr == name
            ):
                found.append(inner)
    return found


def test_the_runners_of_a_yes_are_the_ones_known():
    runners = {
        function.name
        for function in _functions(SERVICE)
        if function.name != "_run_and_settle" and _calls(function, "_run_and_settle")
    }
    assert runners == RUNNERS


def test_each_runner_holds_a_yes_owed_a_weighing_before_it_runs():
    for function in _functions(SERVICE):
        if function.name not in RUNNERS:
            continue
        gates = _calls(function, "_held_for_weighing")
        runs = _calls(function, "_run_and_settle")
        assert gates, f"{function.name} runs a yes without the gate"
        first_gate = min(call.lineno for call in gates)
        assert all(run.lineno > first_gate for run in runs), function.name


def test_a_decision_and_a_change_weigh_what_they_held():
    """The two public ways of a yes (a decision, a change) weigh the yes they held."""
    by_name = {function.name: function for function in _functions(SERVICE)}
    for public in ("decide_confirmation", "amend_confirmation", "weigh_held_again"):
        assert _calls(by_name[public], "_weigh_the_held"), public
    # The weighed yes runs through the decision again, with every check of the code.
    assert _calls(by_name["_weigh_the_held"], "_decide")


def test_only_the_run_of_a_yes_and_a_chain_under_it_say_who_said_yes():
    found: set[tuple[str, str]] = set()
    for path in sorted(SOURCE.rglob("*.py")):
        for function in _functions(path):
            for call in _calls(function, "replace"):
                if any(keyword.arg == "approved_by" for keyword in call.keywords):
                    found.add((path.relative_to(SOURCE).as_posix(), function.name))
    assert found == APPROVED_BY
