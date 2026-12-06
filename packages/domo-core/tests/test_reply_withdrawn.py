"""A reply taken back (``conversation.events.Withdrawn``): the page replaces its bubble, the API
says so and its end says it too. (The voice: ``test_voice_listener``.)"""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import domo_core
from domo_core.channels.api.render import ApiListener, Render, as_data
from domo_core.channels.page.render import PageListener
from domo_core.conversation.events import AnswerGiven, Ended, Withdrawn, Words
from domo_core.texts.view import CatalogTexts

STATIC_DIR = Path(domo_core.__file__).parent / "web" / "static"


class _Relay:
    """What a listener gave its relay, in order."""

    def __init__(self) -> None:
        self.given: list[tuple[str, str]] = []
        self.reading = True

    async def open(self) -> None:
        return None

    async def emit(self, event: str, data: str) -> None:
        self.given.append((event, data))


def _now() -> datetime:
    return datetime(2026, 11, 29, 12, 0, tzinfo=UTC)


async def test_withdrawn_is_sent_as_replace_and_swaps_nothing():
    relay = _Relay()
    listener = PageListener(
        cast(Any, relay),
        person=cast(Any, None),
        domo="Domo",
        texts=CatalogTexts("en"),
        templates=cast(Any, None),
        session_factory=cast(Any, None),
        clock=_now,
        site=None,
    )
    await listener.emit(Words("It is on."))
    await listener.emit(AnswerGiven())
    await listener.emit(Withdrawn())
    await listener.emit(Words("I had not done it."))
    # Nothing is held back before, the answer given whole is nothing for the page, and the
    # event carries what stands of the words: here nothing.
    assert relay.given == [
        ("delta", "It is on."),
        ("replace", ""),
        ("delta", "I had not done it."),
    ]


async def test_what_stands_of_the_words_is_given_as_plain_text():
    relay = _Relay()
    listener = PageListener(
        cast(Any, relay),
        person=cast(Any, None),
        domo="Domo",
        texts=CatalogTexts("en"),
        templates=cast(Any, None),
        session_factory=cast(Any, None),
        clock=_now,
        site=None,
    )
    await listener.emit(Withdrawn(kept="It is <b>21</b> °C.\n\n"))
    # chat.js puts it in place as text: it is not escaped as the deltas are.
    assert relay.given == [("replace", "It is <b>21</b> °C.\n\n")]


def test_the_page_empties_the_words_of_the_reply_on_replace():
    script = (STATIC_DIR / "chat.js").read_text(encoding="utf-8")
    start = script.index('event.detail.type === "replace"')
    handled = script[start : start + 600]
    # Nothing is swapped, and the words go as text (never HTML); the cards stay.
    assert "event.preventDefault()" in handled
    assert ".message-text" in handled and "textContent = event.detail.data" in handled
    assert "innerHTML" not in handled
    assert "message-actions" not in handled


def _render() -> Render:
    return Render(
        person=cast(Any, None),
        texts=CatalogTexts("en"),
        session_factory=cast(Any, None),
        clock=_now,
    )


async def test_withdrawn_is_told_as_replaced_and_the_end_says_so():
    render = _render()
    told = [
        await render.event(event)
        for event in (
            Words("It is on."),
            AnswerGiven(),
            Withdrawn(kept="Before.\n\n"),
            Words("I had not."),
            Ended("complete"),
        )
    ]
    assert told == [
        ("words", {"text": "It is on."}),
        # The answer given whole is not told.
        None,
        ("replaced", {"kept": "Before.\n\n"}),
        ("words", {"text": "I had not."}),
        # A client that does not know ``replaced`` can tell its text is two answers glued.
        ("ended", {"status": "complete", "replaced": True}),
    ]


async def test_the_end_of_a_reply_nothing_was_taken_back_from_is_as_before():
    render = _render()
    assert await render.event(Words("Hello.")) == ("words", {"text": "Hello."})
    assert await render.event(Ended("complete")) == ("ended", {"status": "complete"})


async def test_the_listener_of_the_api_gives_replaced_to_its_relay():
    relay = _Relay()
    listener = ApiListener(cast(Any, relay), _render())
    await listener.emit(AnswerGiven())
    await listener.emit(Withdrawn())
    await listener.emit(Ended("complete"))
    assert relay.given == [
        ("replaced", as_data({"kept": ""})),
        ("ended", as_data({"status": "complete", "replaced": True})),
    ]
