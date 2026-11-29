"""The timing lines (``domo_common.timing``): what one holds, and when it is shown."""

import logging
import re
import uuid

import pytest
from domo_common.timing import TIMINGS_VARIABLE, Steps, show_timings, timing_logger

LINE = re.compile(
    r"^timed: what=(?P<what>[a-z_.]+) id=(?P<id>\S+)(?P<steps>(?: [a-z_.]+_ms=\d+\.\d)+)$"
)


def test_a_line_holds_the_work_an_id_and_the_milliseconds_of_each_step(caplog):
    logger = timing_logger("domo_test_one")
    logger.setLevel(logging.DEBUG)
    ident = uuid.uuid4()
    steps = Steps(logger, "launch", ident)
    steps.done("judged")
    steps.add("sandbox", 0.25)
    steps.add("sandbox", 0.25)
    steps.done("kept")
    with caplog.at_level(logging.DEBUG, logger=logger.name):
        steps.log()
    [record] = caplog.records
    assert record.levelno == logging.DEBUG and record.name == "domo_test_one.timing"
    line = LINE.match(record.getMessage())
    assert line is not None
    assert (line["what"], line["id"]) == ("launch", str(ident))
    told = dict(part.split("_ms=") for part in line["steps"].split())
    assert list(told) == ["judged", "sandbox", "kept"]
    # A step named twice adds up.
    assert told["sandbox"] == "500.0"
    assert steps.milliseconds["sandbox"] == pytest.approx(500.0)


def test_a_line_takes_no_free_text():
    """The work and the steps are names of the code; the id is a UUID or a whole number: a
    word of a conversation, an address or a secret has no place to go."""
    logger = timing_logger("domo_test_two")
    with pytest.raises(ValueError):
        Steps(logger, "switch the light")
    with pytest.raises(TypeError):
        Steps(logger, "launch", "t_house")  # pyright: ignore[reportArgumentType]
    steps = Steps(logger, "launch", 20123)
    for wrong in ("https://example.test", "sk-1", "Step", "a b", ""):
        with pytest.raises(ValueError):
            steps.done(wrong)
        with pytest.raises(ValueError):
            steps.add(wrong, 1.0)


def test_nothing_is_written_unless_the_service_was_told_to(caplog):
    logger = timing_logger("domo_test_three")
    # A package nobody set up follows the root: INFO in a service, so no DEBUG line.
    with caplog.at_level(logging.INFO):
        steps = Steps(logger, "launch")
        steps.done("judged")
        steps.log()
    assert caplog.records == []
    assert show_timings("domo_test_three", {}) is False
    assert show_timings("domo_test_three", {TIMINGS_VARIABLE: "yes"}) is False
    assert not logger.isEnabledFor(logging.DEBUG)
    assert show_timings("domo_test_three", {TIMINGS_VARIABLE: "1"}) is True
    # Shown though the root stays at INFO, as a service sets it (its handler takes every
    # level); a work with no id says so.
    seen: list[str] = []

    class Keeps(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            seen.append(record.getMessage())

    root, handler = logging.getLogger(), Keeps()
    before = root.level
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    try:
        steps.log()
    finally:
        root.removeHandler(handler)
        root.setLevel(before)
        logger.setLevel(logging.NOTSET)
    assert [line.split(" judged_ms=")[0] for line in seen] == ["timed: what=launch id=-"]


def test_a_work_with_no_step_writes_no_line_and_a_skipped_wait_is_not_counted(caplog):
    logger = timing_logger("domo_test_four")
    logger.setLevel(logging.DEBUG)
    steps = Steps(logger, "run")
    with caplog.at_level(logging.DEBUG, logger=logger.name):
        steps.log()
    assert caplog.records == []
    steps.skip()
    steps.done("end")
    assert steps.milliseconds["end"] < 1000
