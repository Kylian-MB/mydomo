"""Every caller of ``people.acts.tell_owner_of`` reads its clock once for the gesture and its
telling: the lookup finds the act written at that very time, so a caller reading a live clock twice
(it moves at each reading) would find nothing and never tell the owner. Read from the source, so
that a caller added later is checked too."""

import ast
from pathlib import Path

import domo_core

SOURCE = Path(domo_core.__file__).parent


def _callers() -> list[tuple[Path, ast.AsyncFunctionDef | ast.FunctionDef]]:
    found: list[tuple[Path, ast.AsyncFunctionDef | ast.FunctionDef]] = []
    for path in sorted(SOURCE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef))
                and node.name != "tell_owner_of"
                and any(_calls(inner, "tell_owner_of") for inner in ast.walk(node))
            ):
                found.append((path, node))
    return found


def _calls(node: ast.AST, name: str) -> bool:
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    return (isinstance(func, ast.Name) and func.id == name) or (
        isinstance(func, ast.Attribute) and func.attr == name
    )


def test_there_are_callers_to_check() -> None:
    assert len(_callers()) >= 6


def test_each_caller_reads_its_clock_once_and_tells_with_that_reading() -> None:
    for path, function in _callers():
        where = f"{path.relative_to(SOURCE)}::{function.name}"
        readings = [node for node in ast.walk(function) if _calls(node, "clock")]
        assert len(readings) == 1, f"{where} reads its clock {len(readings)} times"
        # The one reading is assigned to a name, and that very name is what the telling gets.
        [assigned] = [
            node.targets[0].id
            for node in ast.walk(function)
            if isinstance(node, ast.Assign)
            and node.value is readings[0]
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
        ] or [None]
        assert assigned is not None, f"{where} does not keep its clock reading in a name"
        for node in ast.walk(function):
            if _calls(node, "tell_owner_of"):
                assert isinstance(node, ast.Call)
                [now] = [one.value for one in node.keywords if one.arg == "now"]
                assert isinstance(now, ast.Name) and now.id == assigned, (
                    f"{where} tells with another time than its clock reading"
                )
