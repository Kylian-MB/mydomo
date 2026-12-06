"""How a search for a thing finds it: no accents, no capitals, every word, no small words."""

from domo_core.world.match import folded, matches


def test_accents_and_capitals_do_not_matter():
    assert folded("Salle à manger") == folded("salle a MANGER")
    assert matches("salle a MANGER", ["Salle à manger"])
    assert matches("lumière", ["LUMIERE du bureau"])


def test_every_word_must_be_found():
    assert matches("lumiere salon", ["Lumière", "Salon"])
    assert not matches("lumiere cuisine", ["Lumière", "Salon"])


def test_stop_words_are_dropped():
    assert matches("la lumière du salon", ["lumière", "salon"])
    assert matches("the light in the kitchen", ["light", "kitchen"])
    assert matches("het licht van de keuken", ["licht", "keuken"])
    # Only small words: nothing to look for, so nothing is found by them.
    assert not matches("la du", ["la lumière du salon"])
    assert not matches("", ["salon"])


def test_a_word_of_one_letter_is_not_looked_for():
    assert matches("a lumiere", ["lumiere"])


def test_a_word_may_be_part_of_a_longer_one():
    assert matches("relay", ["Cellar_board_2 relay.cellar_board_2_channel_11"])
    assert matches("channel 11", ["relay.cellar_board_2_channel_11"])
