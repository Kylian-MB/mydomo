"""What is kept of what a call was on and what it gave, reduced to short values (piece B).

``short_scalars`` is the one reduction, for every type of action and for whoever reads the result
(rulings B3, B17): each scalar is judged on its own, never a part as a whole.

1. A value under a key that names a secret is replaced by ``NOT_KEPT``, at any depth, whatever it
   is (``names_a_secret``): a key one of whose words (apart by ``_``, ``-``, ``.``, a space or a
   change of case) is, in any case, one of ``SECRET_WORDS``, alone or with an ``s`` (a plural
   holds several of them: ``codes``, ``tokens``); or holds one of ``SECRET_INSIDE`` anywhere in
   it (``sessionid``, ``accesstoken``, ``APIKEY``, ``Authorization``). The short words count as
   a whole word only: ``keyboard``, ``author``, ``spinning`` name no secret.
2. Numbers, booleans and null are kept.
3. A text that is a UUID is kept (an id of the code).
4. A text under a key that names an id (``id``, ``ids``, or ending with ``_id`` or ``_ids``; an
   item of a list under such a key too) is kept up to ``ID_CHARS`` characters, whatever its shape
   (a long id with a digit is the thing acted on); a longer one is told by its length,
   ``text(<n>)``.
5. Any other text with the shape of a secret (``memory.service.refuses_secret_shapes``), as it
   came or as it would be kept (a mark that is not printed, put inside a token, hides nothing),
   is ``NOT_KEPT``, that scalar alone.
6. Any other text of ``SCALAR_CHARS`` characters at most is kept, without its control characters
   and line breaks; a longer one is ``text(<n>)``: no free text above that from anyone.
7. A key is cleaned and cut like a value; below ``DEPTH`` levels of objects and lists, ``…``.

Nothing here reads the database, and nothing here is a secret's guard on its own: the gatekeeper
keeps the secrets of the accounts from every program (what this reduces never held one of those).
"""

import re
from typing import Final, cast

from pydantic import JsonValue

from domo_core.memory.service import refuses_secret_shapes

# The longest free text kept, and the longest key.
SCALAR_CHARS: Final = 40
# The longest text kept under a key that names an id.
ID_CHARS: Final = 80
# How many levels of objects and lists are read.
DEPTH: Final = 6
# What stands for a value that is not kept.
NOT_KEPT: Final = "(not kept)"
# What stands for what lies deeper than ``DEPTH``.
DEEPER: Final = "…"
# The words that name a secret in a key, as a whole word of it (alone or with an ``s``): short
# enough to sit inside ordinary words ("keyboard", "author", "spinning", "laptop").
SECRET_WORDS: Final = frozenset({"code", "pin", "key", "auth", "pwd", "otp"})
# The ones that name a secret wherever they are in a key, inside a word too ("sessionid",
# "accesstoken", "credentials").
SECRET_INSIDE: Final = (
    "password",
    "passphrase",
    "passcode",
    "passwd",
    "secret",
    "token",
    "session",
    "cookie",
    "authorization",
    "apikey",
    "credential",
    "bearer",
)

_UUID: Final = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
# Where a key's words part: a separator, or a change of case ("apiKey", "APIKey").
_WORD_BREAK: Final = re.compile(r"[_\-.\s]+|(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def _words(key: str) -> list[str]:
    return [word.casefold() for word in _WORD_BREAK.split(key) if word]


def names_a_secret(key: str) -> bool:
    """Whether ``key`` names a secret (rule 1 of the module docstring): nothing under it is ever
    kept."""
    folded = key.casefold()
    if any(word in folded for word in SECRET_INSIDE):
        return True
    return any(
        word in SECRET_WORDS or (word.endswith("s") and word[:-1] in SECRET_WORDS)
        for word in _words(key)
    )


def _names_an_id(key: str) -> bool:
    words = _words(key)
    return bool(words) and words[-1] in ("id", "ids")


def _clean(text: str) -> str:
    """``text`` without its control characters, its line breaks and its direction marks."""
    return "".join(ch for ch in text if ch.isprintable())


def _text(value: str, key: str | None) -> str:
    cleaned = _clean(value)
    if _UUID.fullmatch(cleaned) is not None:
        return cleaned
    if key is not None and _names_an_id(key):
        return cleaned if len(cleaned) <= ID_CHARS else f"text({len(value)})"
    # Read as it came and as it would be kept: the cleaning must not make a token of two halves.
    if refuses_secret_shapes(value) or refuses_secret_shapes(cleaned):
        return NOT_KEPT
    return cleaned if len(cleaned) <= SCALAR_CHARS else f"text({len(value)})"


def _reduced(value: JsonValue, key: str | None, depth: int) -> JsonValue:
    if key is not None and names_a_secret(key):
        return NOT_KEPT
    if isinstance(value, str):
        return _text(value, key)
    if isinstance(value, dict):
        if depth >= DEPTH:
            return DEEPER
        return {
            _clean(name)[:SCALAR_CHARS]: _reduced(item, name, depth + 1)
            for name, item in value.items()
        }
    if isinstance(value, list):
        if depth >= DEPTH:
            return DEEPER
        # An item of a list is under the list's key.
        return [_reduced(item, key, depth + 1) for item in cast(list[JsonValue], value)]
    return value


def short_scalars(value: JsonValue, *, key: str | None = None) -> JsonValue:
    """``value`` reduced to its short values (see the module docstring), as a new value: the
    objects and the lists keep their shape, each scalar is kept, told by its length
    (``text(<n>)``) or not kept (``NOT_KEPT``). ``key`` is the key ``value`` is under, when it is
    read apart from its object."""
    return _reduced(value, key, 0)
