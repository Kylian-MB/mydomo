"""What the tests rewritten for natural access (batch 5) share: the models a live server's calls
were answered by.

Access asks the factory for the judge's model before it knows whether the judge is asked
(``conversation.access_step``): what the server's factory was asked (``ChatServer.requested``) is
no longer the models that answered. ``record_the_models_called`` writes down, for each call a
model of the server's factory answers, its model and its system prompt.
"""

from typing import Any

import chat_support
import pytest
from chat_support import ChatServer


def record_the_models_called(monkeypatch: pytest.MonkeyPatch) -> None:
    """From now on, each call a model of a server's factory answers is written down on that
    server (``models_called``)."""
    slot = chat_support._SlotModel  # pyright: ignore[reportPrivateUsage]

    class Recording(slot):
        def __init__(self, server: ChatServer) -> None:
            super().__init__(server)
            self._called = server.__dict__.setdefault("models_called", [])
            self._model_id = server.requested[-1][1]

        def stream(self, **kwargs: Any) -> Any:
            self._called.append((self._model_id, kwargs["system"]))
            return super().stream(**kwargs)

    monkeypatch.setattr(chat_support, "_SlotModel", Recording)


def models_called(server: ChatServer) -> list[tuple[str, str]]:
    """Each call a model of ``server``'s factory answered: its model and its system prompt, in
    order (``record_the_models_called``)."""
    return server.__dict__.setdefault("models_called", [])
