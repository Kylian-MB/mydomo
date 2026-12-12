"""The throwaway PostgreSQL of the tests (``pgvector/pgvector:pg17``, through testcontainers).

Nothing of it has to survive a crash, so it waits on no disk (``fsync`` off) and, where the engine
allows it, writes to none: its data directory is a tmpfs, memory of the machine that runs the
engine. ``DATA_SIZE`` bounds each database, one per pytest worker; only what is used is taken.
Where the engine refuses a tmpfs, the data go to the disk and a warning says so.
"""

import warnings
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from docker.errors import APIError
from testcontainers.community.postgres import PostgresContainer

IMAGE = "pgvector/pgvector:pg17"
DATA_DIRECTORY = "/var/lib/postgresql/data"
DATA_SIZE = "1g"
COMMAND = "postgres -c fsync=off -c synchronous_commit=off -c full_page_writes=off"
# The log of past changes is kept short (1 GB by default before it is recycled): it is memory here.
IN_MEMORY_COMMAND = f"{COMMAND} -c max_wal_size=256MB"
_NO_ROOM = b"No space left on device"
# The databases that ran out of room, each with what to say of it.
_full: dict[PostgresContainer, str] = {}


@contextmanager
def throwaway_postgres() -> Iterator[PostgresContainer]:
    """The database, started and ready, removed at the end."""
    database = _database(in_memory=True)
    try:
        database.start()
    except APIError as error:
        database.stop()
        warnings.warn(
            f"the test database writes to the disk: no tmpfs on this engine ({error})",
            stacklevel=2,
        )
        database = _database(in_memory=False)
        database.start()
    try:
        yield database
    finally:
        database.stop()


def _database(*, in_memory: bool) -> PostgresContainer:
    database = PostgresContainer(IMAGE, driver="asyncpg")
    if not in_memory:
        return database.with_command(COMMAND)
    # Passed to Docker as it is: the options of a tmpfs mount.
    return database.with_command(IN_MEMORY_COMMAND).with_tmpfs_mount(
        DATA_DIRECTORY, f"size={DATA_SIZE}"
    )


@contextmanager
def full_database_said(database: PostgresContainer) -> Iterator[None]:
    """Full, the database stops and every test fails in a way of its own: what fails inside fails
    with the one reason instead, and what comes after fails at once, without trying."""
    if database in _full:
        pytest.fail(_full[database], pytrace=False)
    try:
        yield
    except Exception:
        full = why_it_is_full(database)
        if full is None:
            raise
        _full[database] = full
        pytest.fail(full, pytrace=False)


def why_it_is_full(database: PostgresContainer) -> str | None:
    """What to say when the database ran out of room, read in its log; ``None`` when it did not."""
    lines = b"\n".join(database.get_logs()).splitlines()
    # The memory its processes share is another room (``/dev/shm``), with its own bound.
    if not any(_NO_ROOM in line and b"shared memory" not in line for line in lines):
        return None
    return (
        f"The test database is full: its data outgrew the {DATA_SIZE} of memory it is given "
        "(DATA_SIZE in tests/throwaway_postgres.py), or the disk where it has no tmpfs."
    )
