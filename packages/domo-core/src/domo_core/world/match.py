"""How a search finds a thing, in code: the words of the search are looked for in the names, the
place, the kind and the source's own labels, without telling accents or capitals apart. No
model is asked: a miss costs nothing."""

import re
import unicodedata
from collections.abc import Iterable

# The small words of French, English, Dutch and German that carry no meaning in a search ("la
# lumière du salon"). A word of a single letter is dropped as well (``l'``, ``d'``).
STOP_WORDS = frozenset(
    {
        # French
        "le", "la", "les", "du", "de", "des", "au", "aux", "un", "une", "dans", "sur", "et",
        # English
        "the", "of", "in", "on", "at", "an", "and", "my",
        # Dutch
        "het", "een", "van", "op", "en",
        # German
        "der", "die", "das", "den", "dem", "im", "am", "ein", "eine", "und",
    }
)  # fmt: skip

_WORD = re.compile(r"[^\W_]+", re.UNICODE)


def folded(text: str) -> str:
    """``text`` without accents or capitals and with its spaces collapsed: what is compared."""
    decomposed = unicodedata.normalize("NFKD", text)
    bare = "".join(character for character in decomposed if not unicodedata.combining(character))
    return " ".join(bare.casefold().split())


def words_of(words: str) -> list[str]:
    """The words of a search that count: folded, two letters at least, no small word."""
    found = _WORD.findall(folded(words))
    return [word for word in found if len(word) >= 2 and word not in STOP_WORDS]


def matches(words: str, fields: Iterable[str]) -> bool:
    """Whether every word of ``words`` that counts is found in ``fields`` (as part of one of them
    or of all of them joined). A search of small words only finds nothing."""
    wanted = words_of(words)
    if not wanted:
        return False
    haystack = folded(" ".join(fields))
    return all(word in haystack for word in wanted)
