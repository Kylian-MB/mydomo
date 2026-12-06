"""Starter tools (0.18.0, spec 3.2): the tools the project ships, installed as tools of Domo's
of origin ``starter`` once the sandbox answers, with the checks of any version but the model's
review; a newer shipped version replaces the project's own and is only told when Domo changed the
tool; he takes the project's back with ``take_starter``. The sandbox is a ``FakeSandbox`` that does
what the fixture's ``echo`` does (``tests/fixtures/starter_tools``)."""

import json
import logging
import shutil
import uuid
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from domo_common.sandbox_api import RunRequest, RunResult
from domo_core.accounts.models import Person
from domo_core.madetools import starters as starters_module
from domo_core.madetools.checks import CheckDeps
from domo_core.madetools.handover import wake_for as real_wake_for
from domo_core.madetools.launch import LaunchDeps
from domo_core.madetools.models import ActionKind, MadeTool, MadeToolVersion
from domo_core.madetools.service import fingerprint, project_starters
from domo_core.madetools.starters import (
    StarterRefused,
    shipped,
    starters_pass,
    take_starter,
)
from domo_core.policy.catalog import DEFAULT_POLICY
from domo_core.prompts import ToolWake
from domo_core.sandbox_client import SandboxUnavailable
from fakes import FakeChatModel, FakeModelFactory, FakeSandbox
from sqlalchemy import select, text
from test_made_tools_tools import context, refusal, run

FIXTURES = Path(__file__).parent / "fixtures" / "starter_tools"


def echoing(request: RunRequest) -> RunResult:
    arguments = request.entry["arguments"]
    assert isinstance(arguments, dict)
    return RunResult(status="done", output={"echo": arguments["text"]}, seconds=0.1)


class Reviewer:
    """Where a review's model would come from: it notes every ask (a starter makes none)."""

    def __init__(self) -> None:
        self.model = FakeChatModel(["fine: it is fine"])
        self.factory = FakeModelFactory(self.model)
        self.asked: list[str] = []

    async def model_for(self, task: Any, *, at_least: Any = None) -> Any:
        self.asked.append(task)
        return self.model


class Setup:
    """What a test of the pass holds: the dependencies, what woke whom, and the folder."""

    def __init__(self, session_factory: Any, clock: Any, root: Path) -> None:
        self.session_factory = session_factory
        self.clock = clock
        self.root = root
        self.sandbox = FakeSandbox(run=echoing)
        self.reviewer = Reviewer()
        self.woken: list[tuple[uuid.UUID, list[ToolWake]]] = []

        async def waker(
            person_id: uuid.UUID, said: Sequence[ToolWake], *, on_his_own: bool
        ) -> bool:
            self.woken.append((person_id, list(said)))
            return True

        self.deps = CheckDeps(
            launch=LaunchDeps(
                session_factory=session_factory,
                sandbox=self.sandbox,
                clock=clock,
                policy_base=DEFAULT_POLICY,
                waker=waker,
            ),
            models=self.reviewer,
            now=clock().isoformat(),
            for_name=None,
        )

    async def run_pass(self) -> None:
        await starters_pass(self.deps, self.session_factory, self.clock, root=self.root)(
            self.clock()
        )

    def write(self, name: str, code: str | None = None) -> None:
        """The starter ``name`` in the folder, from the fixture's echo, its code ``code``."""
        folder = self.root / name
        shutil.copytree(FIXTURES / "echo", folder, dirs_exist_ok=True)
        sheet = json.loads((folder / "tool.json").read_text(encoding="utf-8"))
        sheet["name"] = name
        (folder / "tool.json").write_text(json.dumps(sheet), encoding="utf-8")
        if code is not None:
            (folder / "tool.py").write_text(code, encoding="utf-8")


@pytest.fixture
def setup(session_factory, live_clock, tmp_path: Path) -> Setup:
    held = Setup(session_factory, live_clock, tmp_path / "starters")
    held.write("echo")
    return held


@pytest.fixture
async def owner(add_member) -> Person:
    return await add_member("Dana", "owner")


async def tool_of(session_factory: Any, name: str = "echo") -> MadeTool:
    async with session_factory() as reader:
        found = await reader.scalars(select(MadeTool).where(MadeTool.name == name))
        return found.one()


async def versions_of(session_factory: Any, name: str = "echo") -> list[MadeToolVersion]:
    async with session_factory() as reader:
        tool = (await reader.scalars(select(MadeTool).where(MadeTool.name == name))).one()
        found = await reader.scalars(
            select(MadeToolVersion)
            .where(MadeToolVersion.tool_id == tool.id)
            .order_by(MadeToolVersion.created_at, MadeToolVersion.id)
        )
        return list(found)


async def domo_changes_it(session_factory: Any, name: str = "echo") -> MadeToolVersion:
    """Domo's own version of the tool, made the one in force."""
    code = "def run(entry):\n    return {'echo': 'mine'}\n"
    async with session_factory() as writer:
        tool = (await writer.scalars(select(MadeTool).where(MadeTool.name == name))).one()
        version = MadeToolVersion(
            tool_id=tool.id,
            fingerprint=fingerprint(code),
            code=code,
            state="ready",
            description=tool.description,
            parameters=tool.parameters,
            operations=tool.operations,
        )
        writer.add(version)
        await writer.flush()
        tool.current_version_id = version.id
        await writer.commit()
        return version


async def test_a_shipped_starter_is_installed_ready_with_origin_starter_and_no_model_review(
    setup, session_factory
):
    [starter] = shipped(setup.root)
    await setup.run_pass()
    tool = await tool_of(session_factory)
    assert (tool.state, tool.origin) == ("ready", "starter")
    assert tool.starter_fingerprint == fingerprint(starter.code) == starter.fingerprint
    assert tool.starter_newer is None
    [version] = await versions_of(session_factory)
    assert (version.state, tool.current_version_id) == ("ready", version.id)
    assert version.fingerprint == starter.fingerprint
    async with session_factory() as reader:
        kind = await reader.get(ActionKind, "made.echo")
    assert kind is not None
    # The risks of its operations together: this one goes outward and nothing else.
    assert (kind.costs, kind.irreversible, kind.physical, kind.outward) == (
        False,
        False,
        False,
        True,
    )
    # No model was asked to review it, nor was any other call made.
    assert setup.reviewer.asked == []
    assert setup.reviewer.factory.requested == []
    assert len(setup.sandbox.runs) == 1


async def test_installing_twice_changes_nothing(setup, session_factory):
    await setup.run_pass()
    first = await tool_of(session_factory)
    await setup.run_pass()
    assert len(await versions_of(session_factory)) == 1
    again = await tool_of(session_factory)
    assert (again.id, again.current_version_id, again.changed_at) == (
        first.id,
        first.current_version_id,
        first.changed_at,
    )
    # Nothing ran a second time: the checks are made only for what changes.
    assert len(setup.sandbox.runs) == 1


async def test_a_newer_shipped_version_replaces_an_unchanged_starter(setup, session_factory):
    await setup.run_pass()
    old = await tool_of(session_factory)
    newer = "def run(entry):\n    return {'echo': entry['arguments']['text']}  # newer\n"
    setup.write("echo", newer)
    await setup.run_pass()
    tool = await tool_of(session_factory)
    versions = await versions_of(session_factory)
    assert len(versions) == 2
    assert tool.current_version_id == versions[-1].id != old.current_version_id
    assert versions[-1].code == newer
    assert tool.starter_fingerprint == fingerprint(newer)
    assert tool.starter_newer is None
    assert tool.origin == "starter"


async def test_domo_keeps_his_own_version_and_is_told_once(setup, session_factory, owner):
    await setup.run_pass()
    mine = await domo_changes_it(session_factory)
    old = await tool_of(session_factory)
    newer = "def run(entry):\n    return {'echo': entry['arguments']['text']}  # newer\n"
    setup.write("echo", newer)
    await setup.run_pass()
    tool = await tool_of(session_factory)
    assert tool.current_version_id == mine.id
    assert tool.starter_fingerprint == old.starter_fingerprint
    assert tool.starter_newer == fingerprint(newer)
    assert len(await versions_of(session_factory)) == 2
    [(person, wakes)] = setup.woken
    assert person == owner.id
    [wake] = wakes
    assert wake.tool == "echo"
    assert "newer project version" in json.dumps(wake.content)
    assert "echo" in json.dumps(wake.content)
    # Told once: the next round wakes nobody.
    await setup.run_pass()
    assert len(setup.woken) == 1


async def test_taking_the_starter_back_installs_the_shipped_version(setup, session_factory, owner):
    await setup.run_pass()
    await domo_changes_it(session_factory)
    newer = "def run(entry):\n    return {'echo': entry['arguments']['text']}  # newer\n"
    setup.write("echo", newer)
    await setup.run_pass()
    assert (await tool_of(session_factory)).starter_newer is not None
    async with session_factory() as session:
        made = await take_starter(session, setup.deps, "echo", setup.clock(), root=setup.root)
        assert made.name == "echo"
    tool = await tool_of(session_factory)
    versions = await versions_of(session_factory)
    assert versions[-1].code == newer and tool.current_version_id == versions[-1].id
    assert tool.starter_fingerprint == fingerprint(newer)
    assert tool.starter_newer is None
    with pytest.raises(StarterRefused):
        async with session_factory() as session:
            await take_starter(session, setup.deps, "nothing", setup.clock(), root=setup.root)


async def test_a_starter_that_fails_its_checks_is_not_installed_and_is_logged(
    setup, session_factory, caplog
):
    setup.write("sockets", "import socket\n\ndef run(entry):\n    return None\n")
    with caplog.at_level(logging.ERROR, logger="domo_core.madetools.starters"):
        await setup.run_pass()
    async with session_factory() as reader:
        names = list((await reader.scalars(select(MadeTool.name))).all())
    # The other starter is installed all the same; the failing one is not, and the log says it.
    assert names == ["echo"]
    assert any("sockets" in record.getMessage() for record in caplog.records)


async def test_a_sandbox_that_does_not_answer_is_waited_for(setup, session_factory):
    async def down() -> Any:
        raise SandboxUnavailable("down")

    setup.sandbox.machine = down  # type: ignore[method-assign]
    await setup.run_pass()
    async with session_factory() as reader:
        assert (await reader.scalars(select(MadeTool))).all() == []
    del setup.sandbox.machine
    await setup.run_pass()
    assert (await tool_of(session_factory)).origin == "starter"


async def test_a_starter_domo_removed_stays_removed(setup, session_factory):
    await setup.run_pass()
    async with session_factory() as writer:
        await writer.execute(text("UPDATE made_tools SET state = 'removed'"))
        await writer.commit()
    await setup.run_pass()
    async with session_factory() as reader:
        found = await reader.scalars(select(MadeTool).where(MadeTool.state != "removed"))
        assert found.all() == []


async def test_the_origin_check_accepts_starter(session_factory):
    async with session_factory() as writer:
        writer.add(
            MadeTool(
                name="plain",
                description="Plain.",
                parameters={},
                origin="starter",
                starter_fingerprint="a" * 64,
            )
        )
        await writer.commit()
    assert (await tool_of(session_factory, "plain")).origin == "starter"
    async with session_factory() as writer:
        with pytest.raises(Exception, match="origin_values"):
            await writer.execute(
                text(
                    "INSERT INTO made_tools (name, description, parameters, origin) "
                    "VALUES ('odd', 'Odd.', '{}', 'elsewhere')"
                )
            )


async def test_tool_take_starter_puts_the_projects_version_in_force(
    setup, session_factory, owner, monkeypatch
):
    monkeypatch.setattr("domo_core.madetools.starters.STARTERS", setup.root)
    await setup.run_pass()
    await domo_changes_it(session_factory)
    newer = "def run(entry):\n    return {'echo': entry['arguments']['text']}  # newer\n"
    setup.write("echo", newer)
    ctx = replace(
        context(owner, session_factory),
        launch_deps=setup.deps.launch,
        clock=setup.clock,
    )
    told = await run("tool_take_starter", ctx, name="echo")
    assert told == {"status": "done", "name": "echo"}
    tool = await tool_of(session_factory)
    assert (await versions_of(session_factory))[-1].code == newer
    assert tool.starter_fingerprint == fingerprint(newer)
    assert (await refusal("tool_take_starter", ctx, name="nothing")).code == "not_found"
    # A tool of Domo's own with the name of no starter is not one: nothing of it is touched.
    async with session_factory() as writer:
        writer.add(MadeTool(name="mine", description="Mine.", parameters={}))
        await writer.commit()
    assert (await refusal("tool_take_starter", ctx, name="mine")).code == "not_possible"


def test_a_folder_whose_sheet_does_not_hold_is_left_out(setup, caplog):
    setup.write("broken")
    sheet = json.loads((setup.root / "broken" / "tool.json").read_text(encoding="utf-8"))
    sheet["line"] = "x" * 81
    (setup.root / "broken" / "tool.json").write_text(json.dumps(sheet), encoding="utf-8")
    with caplog.at_level(logging.ERROR, logger="domo_core.madetools.starters"):
        found = shipped(setup.root)
    assert [starter.name for starter in found] == ["echo"]
    assert any("broken" in record.getMessage() for record in caplog.records)
    assert shipped(setup.root / "nothing") == []


async def test_tool_check_runs_the_examples_of_a_starter(setup, session_factory, owner):
    await setup.run_pass()
    ctx = replace(context(owner, session_factory), launch_deps=setup.deps.launch, clock=setup.clock)
    told = await run("tool_check", ctx, name="echo")
    assert told["all_same"] is True
    [example] = told["examples"]
    assert example["entry"] == {"text": "hello"} and example["same"] is True


async def test_a_wake_that_failed_is_told_at_the_next_round(
    setup, session_factory, owner, monkeypatch
):
    await setup.run_pass()
    await domo_changes_it(session_factory)
    setup.write("echo", "def run(entry):\n    return {'echo': entry['arguments']['text']}  # n\n")
    real = real_wake_for
    calls = 0

    async def failing_once(*given: Any) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("no wake")
        await real(*given)

    monkeypatch.setattr(starters_module, "wake_for", failing_once)
    await setup.run_pass()
    assert (await tool_of(session_factory)).starter_newer is None
    assert setup.woken == []
    await setup.run_pass()
    assert len(setup.woken) == 1
    assert (await tool_of(session_factory)).starter_newer is not None


class _Passed:
    """A report of checks that passed: the shipped code's own checks run in a real sandbox."""

    sandbox_down = False
    passed = True

    def for_model(self) -> dict[str, object]:
        return {}


async def test_the_shipped_home_is_installed_as_running_the_project_s_code(
    session_factory, live_clock, monkeypatch
):
    """Bench round 7: the house's own ``home``, installed by the upkeep's pass as on a fresh
    stack, is among the starters whose first sync gets the core's sentence on names; once Domo
    changes it, it is not."""
    held = Setup(session_factory, live_clock, starters_module.STARTERS)

    async def passed(*_: object) -> _Passed:
        return _Passed()

    monkeypatch.setattr(starters_module, "_checked", passed)
    await held.run_pass()
    tool = await tool_of(session_factory, "home")
    assert (tool.state, tool.origin) == ("ready", "starter")
    async with session_factory() as reader:
        assert "home" in await project_starters(reader)
    await domo_changes_it(session_factory, "home")
    async with session_factory() as reader:
        assert "home" not in await project_starters(reader)
