"""The throwaway PostgreSQL of the tests: in memory, or on the disk where no tmpfs is possible."""

import warnings
from typing import Any, cast

import pytest
from docker.errors import APIError

from tests import throwaway_postgres as module
from tests.throwaway_postgres import (
    DATA_DIRECTORY,
    DATA_SIZE,
    full_database_said,
    throwaway_postgres,
    why_it_is_full,
)


class FakeDatabase:
    def __init__(self, *, refusal: APIError | None = None, logs: bytes = b"") -> None:
        self.refusal = refusal
        self.logs = logs
        self.calls: list[str] = []

    def start(self) -> None:
        self.calls.append("start")
        if self.refusal is not None:
            raise self.refusal

    def stop(self) -> None:
        self.calls.append("stop")

    def get_logs(self) -> tuple[bytes, bytes]:
        return b"", self.logs


def given(monkeypatch: pytest.MonkeyPatch, memory: FakeDatabase, disk: FakeDatabase) -> None:
    monkeypatch.setattr(module, "_database", lambda *, in_memory: memory if in_memory else disk)


def test_the_data_directory_is_memory_of_a_bounded_size():
    in_memory = module._database(in_memory=True)
    assert in_memory.tmpfs == {DATA_DIRECTORY: f"size={DATA_SIZE}"}
    assert module._database(in_memory=False).tmpfs == {}


def test_where_a_tmpfs_is_possible_nothing_is_said(monkeypatch: pytest.MonkeyPatch):
    memory, disk = FakeDatabase(), FakeDatabase()
    given(monkeypatch, memory, disk)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with throwaway_postgres() as database:
            assert cast(Any, database) is memory
    assert (memory.calls, disk.calls) == (["start", "stop"], [])


def test_an_engine_that_refuses_a_tmpfs_gets_the_disk_and_it_is_said(
    monkeypatch: pytest.MonkeyPatch,
):
    memory, disk = FakeDatabase(refusal=APIError("no tmpfs here")), FakeDatabase()
    given(monkeypatch, memory, disk)
    with (
        pytest.warns(UserWarning, match=r"writes to the disk.*no tmpfs here"),
        throwaway_postgres() as database,
    ):
        assert cast(Any, database) is disk
    assert (memory.calls, disk.calls) == (["start", "stop"], ["start", "stop"])


def test_a_full_database_is_said_by_its_name():
    full = FakeDatabase(
        logs=b'PANIC:  could not write to file "pg_wal/xlogtemp.65": No space left on device\n'
    )
    assert DATA_SIZE in (why_it_is_full(cast(Any, full)) or "")
    shared = b"ERROR:  could not resize shared memory segment: No space left on device\n"
    for logs in (b"LOG:  checkpoint complete\n", shared):
        assert why_it_is_full(cast(Any, FakeDatabase(logs=logs))) is None


def test_what_fails_on_a_full_database_fails_with_that_reason_alone():
    full = cast(Any, FakeDatabase(logs=b"PANIC:  No space left on device\n"))
    with pytest.raises(pytest.fail.Exception, match="is full"), full_database_said(full):
        raise ConnectionError
    reached = False
    with pytest.raises(pytest.fail.Exception, match="is full"), full_database_said(full):
        reached = True
    assert not reached  # known full: nothing is tried again
    with pytest.raises(ConnectionError), full_database_said(cast(Any, FakeDatabase())):
        raise ConnectionError
