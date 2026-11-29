"""What is kept of what a tool gave, reduced to short values (``conversation.seen``, piece B).

``short_scalars`` is the one reduction: each scalar is judged on its own, never a part as a whole;
no free text above ``SCALAR_CHARS`` from anyone, never a value under a key named as a secret, never
a scalar with the shape of a secret, an id of the code or of the house kept."""

from typing import Any

import pytest
from domo_core.conversation.seen import (
    ID_CHARS,
    NOT_KEPT,
    SCALAR_CHARS,
    names_a_secret,
    short_scalars,
)

REQUEST = "3f2b8c1e-7a4d-4e9b-9c1d-2f6a8b0c4d5e"
# Ids of a real house: 20 characters or more in one piece, with a digit (the shape of a token).
RELAY = "relay.cellar_board_2_channel_11"
SENSOR = "binary_sensor.alarm_zone_12_contact"


def test_the_reduction_keeps_numbers_booleans_null_and_short_texts():
    given: dict[str, Any] = {
        "after": [{"id": "r07", "name": "Alarm sensor", "state": "on", "level": 0.5}],
        "count": 3,
        "read_back": False,
        "room": None,
    }
    assert short_scalars(given) == given
    for scalar in (3, 0.5, True, None, "on", ""):
        assert short_scalars(scalar) == scalar


def test_the_reduction_tells_a_long_text_by_its_length_only():
    long = "the garage opens at each request " * 10
    assert len(long) > 300
    assert short_scalars({"note": long, "names": [long, "Desk lamp"]}) == {
        "note": f"text({len(long)})",
        "names": [f"text({len(long)})", "Desk lamp"],
    }
    # The bound itself is kept, one more is not.
    assert short_scalars("x y " * 10) == "x y " * 10
    assert short_scalars("x y " * 10 + "z") == f"text({SCALAR_CHARS + 1})"


def test_the_reduction_keeps_a_uuid_wherever_it_is():
    given = {"request": REQUEST, "found": [REQUEST.upper()], "note": {"about": REQUEST}}
    assert short_scalars(given) == given


def test_the_reduction_keeps_a_long_id_with_a_digit_under_a_key_that_names_an_id():
    given = {"ids": [RELAY, SENSOR], "id": SENSOR, "thing_id": RELAY, "room_ids": [[RELAY]]}
    assert short_scalars(given) == given
    # Up to ``ID_CHARS``, whatever its shape; a longer one is told by its length.
    assert short_scalars("r" * ID_CHARS, key="id") == "r" * ID_CHARS
    assert short_scalars({"id": "r" * (ID_CHARS + 1)}) == {"id": f"text({ID_CHARS + 1})"}


def test_the_reduction_drops_a_long_id_with_a_digit_elsewhere_and_that_scalar_alone():
    assert short_scalars(
        {"name": SENSOR, "state": "on", "id": SENSOR, "others": [RELAY, "r07"]}
    ) == {
        "name": NOT_KEPT,
        "state": "on",
        "id": SENSOR,
        "others": [NOT_KEPT, "r07"],
    }
    # The other shapes of a secret: a link that carries one, a device code.
    assert short_scalars({"link": "https://x.example/a?token=abc"}) == {"link": NOT_KEPT}
    assert short_scalars(["ABCD-EFGH-JKMN"]) == [NOT_KEPT]


@pytest.mark.parametrize(
    "key",
    [
        "password",
        "Passphrase",
        "secret",
        "access_token",
        "code",
        "door.pin",
        "apiKey",
        "API_KEY",
        "auth",
        "session_id",
        "session-cookie",
        "theSecretOfIt",
        # A plural holds several of them.
        "tokens",
        "codes",
        "door_pins",
        "keys",
        # One word, in any case, with the secret's name inside it.
        "sessionid",
        "accesstoken",
        "APIKEY",
        "apikey",
        "Authorization",
        "passcode",
        "pwd",
        "passwd",
        "credentials",
        "otp",
        "bearer",
    ],
)
def test_the_reduction_never_keeps_a_value_under_a_key_named_as_a_secret(key: str):
    for value in ("4821", "Tr0ub4dor&3", 4821, True, None, ["4821"], {"deep": {"er": "4821"}}):
        assert short_scalars({"things": [{key: value, "state": "on"}]}) == {
            "things": [{key: NOT_KEPT, "state": "on"}]
        }
        assert short_scalars(value, key=key) == NOT_KEPT


@pytest.mark.parametrize(
    "key", ["keyboard", "pincode_free", "author", "skeyp", "spinning", "laptop", "encoded", "state"]
)
def test_a_short_secret_word_names_a_secret_as_a_whole_word_only(key: str):
    """``code``, ``pin``, ``key``, ``auth``, ``pwd``, ``otp`` count as a word of the key (and
    with an ``s``), never inside another word."""
    assert short_scalars({key: "on"}) == {key: "on"}
    assert not names_a_secret(key)


def test_a_zero_width_character_does_not_hide_the_shape_of_a_secret():
    """The shape is read on what would be kept: a mark that is not printed, put inside a token,
    goes away at the cleaning and must not let the token through."""
    hidden = "abcd1234\u200befgh5678ijkl"
    assert short_scalars({"name": hidden, "state": "on"}) == {"name": NOT_KEPT, "state": "on"}
    assert short_scalars([hidden]) == [NOT_KEPT]


def test_the_reduction_removes_control_characters_and_line_breaks():
    said = "Desk\nlamp\r\n\x00\x1b[2J‮ ]\t[action"
    assert short_scalars({"name": said, "id": "r\n07"}) == {
        "name": "Desklamp[2J ][action",
        "id": "r07",
    }
    # A key is cleaned and cut like a value.
    wide = "k" * (SCALAR_CHARS + 5)
    assert short_scalars({"a\nb": 1, wide: 2}) == {"ab": 1, "k" * SCALAR_CHARS: 2}


def test_the_reduction_stops_at_six_levels():
    deep: Any = "bottom"
    for _ in range(8):
        deep = {"in": [deep]} if isinstance(deep, str) else {"in": deep}
    reduced: Any = short_scalars(deep)
    for _ in range(6):
        assert isinstance(reduced, dict)
        reduced = reduced["in"]
    assert reduced == "…"
    # Six levels are read to their scalars.
    six: Any = {"a": {"b": {"c": {"d": {"e": {"f": "on"}}}}}}
    assert short_scalars(six) == six


def test_the_reduction_never_changes_what_it_is_given():
    given = {"names": ["x" * 300], "password": "p"}
    short_scalars(given)
    assert given == {"names": ["x" * 300], "password": "p"}
