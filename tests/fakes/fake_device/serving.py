"""The fake device served in this process: the one place the tests start and stop its server."""

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import ThreadingHTTPServer

from tests.fakes.fake_device import app


@contextmanager
def served() -> Iterator[int]:
    """The port of the fake device's handler served on a free local port, in a thread, until the
    block ends. The caller sets the module's token, delay and house first."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
