"""The times of the gatekeeper's steps (``domo_common.timing``): one DEBUG line per request out
of a program and per call relayed to a provider, on the logger ``domo_gatekeeper.timing``. A
line holds the names of the steps and their milliseconds: never a host, a path, a header, a
secret, nor the reference of one."""

import logging
import re

import httpx
import pytest
import respx
from domo_gatekeeper import __main__ as main
from domo_gatekeeper.errors import OutRefused
from test_out import TOKEN, Site, ask, make_relay, put_token
from test_relay import URL, call, read

TIMING = "domo_gatekeeper.timing"
LINE = re.compile(r"timed: what=(?P<what>[a-z]+) id=-(?P<steps>(?: [a-z]+_ms=\d+\.\d)+)")


def timed(caplog: pytest.LogCaptureFixture) -> list[tuple[str, list[str]]]:
    found: list[tuple[str, list[str]]] = []
    for record in caplog.records:
        if record.name != TIMING:
            continue
        assert record.levelno == logging.DEBUG
        line = LINE.fullmatch(record.getMessage())
        assert line is not None, record.getMessage()
        found.append((line["what"], [part.split("_ms=")[0] for part in line["steps"].split()]))
    return found


def text_of(caplog: pytest.LogCaptureFixture) -> str:
    return "\n".join(r.getMessage() for r in caplog.records if r.name == TIMING)


async def test_a_request_out_tells_the_times_of_its_steps(vault, caplog):
    ref = put_token(vault)
    relay = make_relay(vault)
    async with Site() as site:
        url = f"http://device.test:{site.port}/things?room=cellar"
        with caplog.at_level(logging.DEBUG, logger=TIMING):
            # The look-up the core asks first, then the send.
            await relay.send(ask(url, resolve_only=True))
            await relay.send(ask(url, account=ref))
    assert timed(caplog) == [
        ("lookup", ["resolved"]),
        ("out", ["resolved", "vault", "used", "sent", "answered"]),
    ]
    told = text_of(caplog)
    for words in ("device.test", str(site.port), "things", "cellar", TOKEN, ref, "authorization"):
        assert words not in told


async def test_a_request_out_refused_before_anything_was_looked_up_writes_no_line(vault, caplog):
    with caplog.at_level(logging.DEBUG, logger=TIMING), pytest.raises(OutRefused):
        await make_relay(vault).send(ask("http://127.0.0.1:1/", open=[]))
    assert timed(caplog) == []


@respx.mock
async def test_a_relayed_call_tells_the_vault_and_the_time_to_the_provider_s_answer(
    vault, http_client: httpx.AsyncClient, route_p1, caplog
):
    respx.post(URL).mock(return_value=httpx.Response(200, text="ok"))
    with caplog.at_level(logging.DEBUG, logger=TIMING):
        answer = await call(route_p1, vault, http_client)
        assert await read(answer) == b"ok"
    assert timed(caplog) == [("relay", ["vault", "answered"])]
    told = text_of(caplog)
    for words in ("real-key", "api.example.com", "messages", "provider:p1"):
        assert words not in told


def test_the_timing_lines_are_shown_only_when_the_environment_asks(monkeypatch):
    logger = logging.getLogger(TIMING)
    monkeypatch.delenv("DOMO_LOG_TIMINGS", raising=False)
    main.configure_logging()
    assert not logger.isEnabledFor(logging.DEBUG)
    monkeypatch.setenv("DOMO_LOG_TIMINGS", "1")
    try:
        main.configure_logging()
        assert logger.isEnabledFor(logging.DEBUG)
    finally:
        logger.setLevel(logging.NOTSET)
