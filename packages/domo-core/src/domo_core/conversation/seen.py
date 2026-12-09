"""What is kept of what a call was on and what it gave, reduced to short values (piece B).

``short_scalars`` is the one reduction, for every type of action and for whoever reads the result
(rulings B3, B17): each scalar is judged on its own, never a part as a whole.

1. A value under a key that names a secret is replaced by ``NOT_KEPT``, at any depth, whatever it
   is (``names_a_secret``): a key one of whose words (apart by ``_``, ``-``, ``.``, a space or a
   change of case) is, in any case, one of ``SECRET_WORDS``, alone or with an ``s`` (a plural
   holds several of them: ``codes``, ``tokens``), or ends with ``SECRET_ENDING`` (``doorcode``);
   or holds one of ``SECRET_INSIDE`` anywhere in it, its words joined or not (``sessionid``,
   ``accesstoken``, ``APIKEY``, ``Authorization``, ``mot_de_passe``). The short words count as a
   whole word only: ``keyboard``, ``author``, ``spinning``, ``passenger`` name no secret.
2. Numbers, booleans and null are kept.
3. A text that is a UUID is kept (an id of the code).
4. A text without a space under a key that names an id (``id``, ``ids``, or ending with ``_id``
   or ``_ids``; an item of a list under such a key too) is kept up to ``ID_CHARS`` characters,
   whatever its shape (a long id with a digit is the thing acted on); a longer one is told by
   its length, ``text(<n>)``. With a space it is no id: a text like any other (rules 5 and 6).
5. Any other text with the shape of a secret (``memory.service.refuses_secret_shapes``), as it
   came or as it would be kept (a mark that is not printed, put inside a token, hides nothing),
   is ``NOT_KEPT``, that scalar alone.
6. Any other text of ``SCALAR_CHARS`` characters at most is kept, without its control characters
   and line breaks; a longer one is ``text(<n>)``: no free text above that from anyone. A link in
   a text kept (rules 4 and 6) that carries user information or a query is cut to its scheme and
   its host first, whatever its length (``http://10.0.0.5/…``).
7. A key is cleaned and cut like a value, ``NOT_KEPT`` when it has the shape of a secret, and
   told by its length when it is a sentence (a space, and more than ``KEY_SENTENCE_CHARS``
   characters); below ``DEPTH`` levels of objects and lists, ``…``.

``seen_of`` is what is kept of a call with its action (``chat.models.MessageAction.seen``), for
the lines of the history a model is sent: what the call was on and what it gave, each reduced by
``short_scalars`` and bounded by ``fitted``. ``NO_SEEN`` and ``NOTE_WORDS`` are the types that
leave none; ``acts_on_the_world`` says which types act on anything.

Nothing here reads the database, and nothing here is a secret's guard on its own: the gatekeeper
keeps the secrets of the accounts from every program (what this reduces never held one of those).
"""

import json
import re
from typing import Final, cast
from urllib.parse import urlsplit

from pydantic import JsonValue

from domo_core.actions.catalog import (
    CHANGES_NOTHING,
    DELIVERY_ACTIONS,
    LEARNING_ACTIONS,
    MANNER_NOTE,
    MEMORY_ACTIONS,
    NAME_ACTIONS,
    PROGRAM_RUN,
    TRUST_ACTIONS,
    is_made,
)
from domo_core.memory.service import refuses_secret_shapes

type JsonObject = dict[str, JsonValue]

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
SECRET_WORDS: Final = frozenset(
    {
        "code",
        "pin",
        "key",
        "auth",
        "pwd",
        "otp",
        "pass",
        "login",
        "jwt",
        "sid",
        "cvv",
        "totp",
        # The house speaks French too.
        "mdp",
        "jeton",
        "cle",
        "clé",
    }
)
# A word of a key that ends with this names a code ("doorcode", "alarmcode", "keycode"; the cost
# is "postcode", "barcode", "statuscode", as ``code`` already costs "status_code").
SECRET_ENDING: Final = "code"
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
    "passkey",
    "pincode",
    "motdepasse",
)

# The longest key with a space that is kept as it is: a longer one is a sentence.
KEY_SENTENCE_CHARS: Final = 24
# What stands for the rest of a link cut to its scheme and host.
_CUT_LINK: Final = "…"
# A link inside a text: a scheme, ``://``, and what follows up to a space or a quote.
_LINK: Final = re.compile(r"""[A-Za-z][A-Za-z0-9+.\-]*://[^\s"'<>]+""")
_UUID: Final = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
# Where a key's words part: a separator, or a change of case ("apiKey", "APIKey").
_WORD_BREAK: Final = re.compile(r"[_\-.\s]+|(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def _words(key: str) -> list[str]:
    return [word.casefold() for word in _WORD_BREAK.split(key) if word]


def names_a_secret(key: str) -> bool:
    """Whether ``key`` names a secret (rule 1 of the module docstring): nothing under it is ever
    kept."""
    folded = key.casefold()
    words = _words(key)
    # As written, and with its words joined ("mot_de_passe", "MotDePasse", "api_key").
    joined = "".join(words)
    if any(word in folded or word in joined for word in SECRET_INSIDE):
        return True
    for word in words:
        one = word[:-1] if word.endswith("s") else word
        if word in SECRET_WORDS or one in SECRET_WORDS:
            return True
        if word.endswith(SECRET_ENDING) or one.endswith(SECRET_ENDING):
            return True
    return False


def _names_an_id(key: str) -> bool:
    words = _words(key)
    return bool(words) and words[-1] in ("id", "ids")


def _clean(text: str) -> str:
    """``text`` without its control characters, its line breaks and its direction marks."""
    return "".join(ch for ch in text if ch.isprintable())


def _cut_link(found: re.Match[str]) -> str:
    """A link as it is kept: whole when it carries neither user information nor a query, else
    its scheme and its host (with its port) only."""
    link = found.group()
    try:
        parts = urlsplit(link)
    except ValueError:
        return f"{link.split('://', 1)[0]}://{_CUT_LINK}"
    if "@" not in parts.netloc and not parts.query:
        return link
    return f"{parts.scheme}://{parts.netloc.rsplit('@', 1)[-1]}/{_CUT_LINK}"


def _text(value: str, key: str | None) -> str:
    cleaned = _clean(value)
    if _UUID.fullmatch(cleaned) is not None:
        return cleaned
    # An id is one piece: a text with a space under a key that names an id is a text like any
    # other (a sentence a device gives as its id must not sit on a line at twice the bound).
    an_id = key is not None and _names_an_id(key) and not any(ch.isspace() for ch in value)
    # Read as it came and as it would be kept: the cleaning must not make a token of two halves.
    if not an_id and (refuses_secret_shapes(value) or refuses_secret_shapes(cleaned)):
        return NOT_KEPT
    kept = _LINK.sub(_cut_link, cleaned)
    return kept if len(kept) <= (ID_CHARS if an_id else SCALAR_CHARS) else f"text({len(value)})"


def _key(name: str, taken: dict[str, JsonValue]) -> str:
    """A key as it is kept: cleaned and cut; one with the shape of a secret is ``NOT_KEPT``,
    and a long one with a space (a sentence) is told by its length. Two keys that would read
    the same are told apart by a number."""
    cleaned = _clean(name)
    if refuses_secret_shapes(name) or refuses_secret_shapes(cleaned):
        kept = NOT_KEPT
    elif len(cleaned) > KEY_SENTENCE_CHARS and any(ch.isspace() for ch in cleaned):
        kept = f"text({len(name)})"
    else:
        kept = cleaned[:SCALAR_CHARS]
    if kept not in taken:
        return kept
    return next(f"{kept}#{n}" for n in range(2, len(taken) + 3) if f"{kept}#{n}" not in taken)


def _reduced(value: JsonValue, key: str | None, depth: int) -> JsonValue:
    if key is not None and names_a_secret(key):
        return NOT_KEPT
    if isinstance(value, str):
        return _text(value, key)
    if isinstance(value, dict):
        if depth >= DEPTH:
            return DEEPER
        reduced: dict[str, JsonValue] = {}
        for name, item in value.items():
            reduced[_key(name, reduced)] = _reduced(item, name, depth + 1)
        return reduced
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


# --- what an action was on and what it gave ------------------------------------------------------

# How far back the history shows the detail of his acts: the newest ``SEEN_REPLIES`` replies that
# hold an action, up to ``SEEN_BLOCK - 1`` more (the edge moves once every ``SEEN_BLOCK`` such
# replies, so an old message of the history changes one turn in five, not at every turn), and
# ``SEEN_ACTIONS`` detailed actions at most (ruling B1: constants, not a lever of his).
SEEN_REPLIES: Final = 10
SEEN_BLOCK: Final = 5
SEEN_ACTIONS: Final = 24
# The share of the turn's history budget (its characters) the detailed lines may take: a third.
# With a short history of his choosing, one busy reply told in detail would push every reply out
# of the history; past the share, lines are short.
SEEN_HISTORY_SHARE: Final = 3
# The longest of each part kept, in characters.
SEEN_ON_CHARS: Final = 120
SEEN_GAVE_CHARS: Final = 180

# His own mind: what he keeps, learns, weighs, names and looks at of his own leaves no ``seen``
# and is never replayed (built from the catalog's constants: the catalog itself knows nothing of
# this).
NO_SEEN: Final[frozenset[str]] = (
    MEMORY_ACTIONS
    | LEARNING_ACTIONS
    | TRUST_ACTIONS
    | DELIVERY_ACTIONS
    | NAME_ACTIONS
    | {"shelf.look", "tools.open", "models.think_more", MANNER_NOTE}
)
# A note's words never come back in a later turn (its line names the note at most): every
# action on notes carries them, in what it is given (a note left: its text) or in what it gives
# (a note told, shown, listed), so none leaves a ``seen``. Told by the prefix of the type, so
# that an action on notes added later is covered too.
NOTE_PREFIX: Final = "note."
NOTE_WORDS: Final = frozenset(
    {"note.told", "note.show", "note.list_sent", "note.leave", "note.keep", "note.withdraw"}
)


def _is_about_a_note(action_type: str) -> bool:
    return action_type in NOTE_WORDS or action_type.startswith(NOTE_PREFIX)


# The argument that carries a yes already given to a launch: not what the call was on.
_YES_FOR: Final = "yes_for"
# What is put after a part cut at its bound.
_CUT: Final = "…"


def acts_on_the_world(action_type: str) -> bool:
    """Whether an action of this type acts on anything: everything outside what changes nothing
    (``actions.catalog.CHANGES_NOTHING``: the reads, his memory, his plans, the names). Nothing is
    subtracted for what is silent on the page: a program run by hand, a change or a removal of a
    tool, a gesture on people, a launch of his own tool are acts (ruling B4)."""
    return action_type not in CHANGES_NOTHING


# The looks and corrections of the world: what they give may hold names a source wrote, which
# their answer says (``tools.world_tools.READ_AS_SOURCE``, under ``read_as``).
_THE_WORLD: Final = frozenset({"world.look", "world.set"})


def _names_a_source_wrote(action_type: str, result: JsonObject) -> bool:
    """Whether what a look or a correction of the world gave holds names a source wrote."""
    return action_type in _THE_WORLD and "read_as" in result


def _from_a_program(action_type: str) -> bool:
    """Whether what a call of this type gives back is a program's output: a tool he made, or a
    program run by hand (``tools.context.brings_outside_text``, said here from the catalog)."""
    return is_made(action_type) or action_type == PROGRAM_RUN


def _json(value: JsonValue) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _the_list(value: JsonValue) -> tuple[tuple[str, ...], list[JsonValue]] | None:
    """The list ``value`` is, or the biggest one it holds under its keys (never inside another
    list), with the keys that lead to it; ``None`` when it holds none with an item."""
    found: tuple[tuple[str, ...], list[JsonValue]] | None = None
    todo: list[tuple[tuple[str, ...], JsonValue]] = [((), value)]
    while todo:
        path, inner = todo.pop()
        if isinstance(inner, list):
            if inner and (found is None or len(_json(inner)) > len(_json(found[1]))):
                found = (path, inner)
        elif isinstance(inner, dict) and len(path) < DEPTH:
            todo.extend(((*path, name), item) for name, item in inner.items())
    return found


def _with(value: JsonValue, path: tuple[str, ...], items: list[JsonValue]) -> JsonValue:
    """``value`` with the list at ``path`` replaced by ``items``; nothing of ``value`` changes."""
    if not path:
        return items
    inner = cast(dict[str, JsonValue], value)
    return {
        name: _with(item, path[1:], items) if name == path[0] else item
        for name, item in inner.items()
    }


def fitted(value: JsonValue, most: int) -> str:
    """``value`` as compact JSON when it fits ``most`` characters. Else, when it is or holds a
    list: the whole items of that list that fit, in order, then ``"+<n>"`` for the rest (an act
    on six things keeps the first ones with their names and states, never an item cut in two).
    Only when not even one item fits: its shape (``conversation.shelf.shape_of``: never its
    content), cut at the bound."""
    whole = _json(value)
    if len(whole) <= most:
        return whole
    listed = _the_list(value)
    if listed is not None:
        path, items = listed
        best: str | None = None
        for count in range(1, len(items)):
            rest: JsonValue = f"+{len(items) - count}"
            tried = _json(_with(value, path, [*items[:count], rest]))
            if len(tried) > most:
                break
            best = tried
        if best is not None:
            return best
    # Read late: the shelf reads the tools, which read this module's reduction.
    from domo_core.conversation.shelf import shape_of

    shape = _json(shape_of(value))
    return shape if len(shape) <= most else shape[:most] + _CUT


# The types that carry other calls: a chain's steps are calls of any tool (a note left or shown,
# a memory kept, a launch), and a change of a request is given the changed call's arguments and
# gives its result. What those calls' own types may not keep must not come back one level down.
CHAIN_TYPES: Final = frozenset({"chain.run", "chain.continue"})
AMEND: Final = "confirmation.amend"
# The tools of the code that quote a program: what a dry run got and said, the error of a
# launch, why a round was refused. Their line is the system's record (no label): nothing a
# program said is kept on it.
TOOL_CHECK: Final = "tool.check"
TOOL_LOOK: Final = "tool.look"
# What a step of a chain is told by: its place, its type, how it ended and the code of why.
_STEP_KEYS: Final = ("step", "action_type", "status", "reason")
# What an example of a check is told by: its place, whether it gave what was expected, how its
# dry run ended when it did not end done.
_EXAMPLE_KEYS: Final = ("example", "same", "status")
# The keys of a look under which a program is quoted, at any depth.
_QUOTES_A_PROGRAM: Final = frozenset({"error", "why"})


def _only(item: JsonValue, keys: tuple[str, ...]) -> JsonValue:
    """``item`` with nothing but ``keys``, its scalars only; ``{}`` for what is no object."""
    if not isinstance(item, dict):
        return {}
    return {
        key: item[key] for key in keys if key in item and not isinstance(item[key], dict | list)
    }


def _without(value: JsonValue, keys: frozenset[str], depth: int = 0) -> JsonValue:
    """``value`` without ``keys``, at any depth."""
    if depth > DEPTH:
        return DEEPER
    if isinstance(value, dict):
        return {
            name: _without(item, keys, depth + 1)
            for name, item in value.items()
            if name not in keys
        }
    if isinstance(value, list):
        return [_without(item, keys, depth + 1) for item in value]
    return value


def given_to_the_code(action_type: str, arguments: JsonObject) -> JsonObject:
    """What a call of ``action_type`` was on, before the reduction: its arguments without a yes
    it carried. A chain is on its steps' tools, by name, never their arguments; a change of a
    request is on the request, and names the arguments it changed, never their values nor the
    note said with it; a program run by hand is on what it was given, not on its code."""
    given: JsonObject = {name: item for name, item in arguments.items() if name != _YES_FOR}
    if action_type == PROGRAM_RUN:
        inner = given.get("arguments")
        return inner if isinstance(inner, dict) else {}
    if action_type in CHAIN_TYPES and "steps" in given:
        steps = given["steps"]
        names: list[JsonValue] = [
            tool if isinstance(tool := step.get("tool"), str) else None
            for step in (steps if isinstance(steps, list) else [])
            if isinstance(step, dict)
        ]
        given["steps"] = names
    if action_type == AMEND:
        given.pop("note", None)
        if "arguments" in given:
            changed = given["arguments"]
            names_changed: list[JsonValue] = [*sorted(changed)] if isinstance(changed, dict) else []
            given["arguments"] = names_changed
    return given


def told_by_the_code(action_type: str, result: JsonObject) -> JsonValue:
    """What a call of ``action_type`` gave, before the reduction: its result without its status.
    A chain gives its own keys and, per step, its place, its type, how it ended and the code of
    why, never what the step gave; a change of a request never gives the changed call's result;
    a check gives whether each example was the same and how it ended, never what was got,
    expected or said; a look gives no error of a launch and no reason of a refusal in words."""
    gave: JsonObject = {name: item for name, item in result.items() if name != "status"}
    if action_type in CHAIN_TYPES and "steps" in gave:
        steps = gave["steps"]
        gave["steps"] = [
            _only(step, _STEP_KEYS) for step in (steps if isinstance(steps, list) else [])
        ]
    elif action_type == AMEND:
        gave.pop("result", None)
    elif action_type == TOOL_CHECK:
        examples = gave.get("examples")
        ordered: JsonObject = {name: item for name, item in gave.items() if name != "examples"}
        if isinstance(examples, list):
            ordered["examples"] = [_only(example, _EXAMPLE_KEYS) for example in examples]
        return ordered
    elif action_type == TOOL_LOOK:
        return _without(gave, _QUOTES_A_PROGRAM)
    return gave


def _nothing(value: JsonValue) -> bool:
    """Whether ``value`` holds nothing to tell: no result, or an empty object or list."""
    return value is None or (isinstance(value, dict | list) and not value)


def seen_of(
    arguments: JsonObject | None, result: JsonObject, action_type: str | None
) -> dict[str, object] | None:
    """What is kept of a call that ended: what it was on (``on``: its arguments, without a yes
    it carried) and what it gave (``gave``: its result, without its status), each reduced by the
    one reduction (``short_scalars``) and bounded (``fitted``: ``SEEN_ON_CHARS``,
    ``SEEN_GAVE_CHARS``), a part with nothing in it left empty; and whether what it gave is a
    program's (``from_tool``: the line of the history labels it as the tool's data; a launch the
    code refused, or found invalid, gave the code's own words and is not labelled), or a look or
    a correction of the world that gave names a source wrote.

    The types that carry other calls or quote a program keep nothing of them
    (``given_to_the_code``, ``told_by_the_code``): a chain, a change of a request, a check and a
    look of one of his tools.

    ``None`` (nothing is kept) for his own mind (``NO_SEEN``), for every action on notes
    (``NOTE_WORDS``: their words never come back) and for a call whose name is no tool's.

    What a launch of a tool he made, or a program run by hand, gives the model is wrapped by the
    code (``{"launch": ..., "result": ..., "from": ...}``, and ``run``): ``gave`` is what the
    program returned, with how the launch ended before it only when it did not end done. A
    program run by hand was on what it was given (its own ``arguments``), not on its code."""
    if not action_type or action_type in NO_SEEN or _is_about_a_note(action_type):
        return None
    # The label is for what a program gave: a launch the code refused gave the code's words.
    from_tool = _from_a_program(action_type) and "launch" in result
    # Names a source wrote that the world gave back are the tool's data as well.
    sourced = _names_a_source_wrote(action_type, result)
    given: JsonValue = given_to_the_code(action_type, arguments or {})
    gave = told_by_the_code(action_type, result)
    if from_tool:
        returned = result.get("result")
        ended = result["launch"]
        gave = returned if ended == "done" else {"launch": ended, "result": returned}
    return {
        "on": fitted(short_scalars(given), SEEN_ON_CHARS) if given else "",
        "gave": "" if _nothing(gave) else fitted(short_scalars(gave), SEEN_GAVE_CHARS),
        "from_tool": from_tool or sourced,
    }
