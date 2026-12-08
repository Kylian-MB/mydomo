"""The listens the gatekeeper holds now for this core (review W4).

A listen's row says ``open`` while it is to be held: its wish, not that it is connected. While the
gatekeeper is out of reach, the far side lost, or the listen not yet opened, nothing is heard, and
a presence its things perceived is not read now. The follower of each listen
(``madetools.listening``) says here when it holds it and when it lets it go; access reads it
(``access.question``). In this process only: after a restart nothing is held until each follower
opens its listen again."""

from uuid import UUID

_held: set[UUID] = set()


def held_now(listen_id: UUID) -> None:
    """The gatekeeper holds the listen ``listen_id`` now."""
    _held.add(listen_id)


def let_go(listen_id: UUID) -> None:
    """The listen ``listen_id`` is not held now (lost, out of reach, closed, stopped)."""
    _held.discard(listen_id)


def is_held(listen_id: UUID) -> bool:
    """Whether the gatekeeper holds the listen ``listen_id`` now."""
    return listen_id in _held
