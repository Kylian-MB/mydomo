"""The two marks of a thing that decide what is natural (design of step 3, part 3.7).

Whether a thing is commanded by hand (a light on the wall, a shutter, the knob of a lock) and
whether it can harm (the oven, a space heater, the water heater) or open the house (a lock, the
garage door, the alarm). A thermostat is neither: setting it is anyone's gesture at the wall. Each
kind of thing has a starting value here, in the code; a person of the house or the assistant
corrects it thing by thing ("this plug feeds the heater"), never a tool (``world.service``). A
thing's own value, when one was set, wins over its kind's.

Harming and opening are told apart, in one mark: a voice nobody knows is refused by the code what
opens the house, and judged for what harms (part 3.2).
"""

from typing import Final, Literal

Danger = Literal["no", "harms", "opens"]
DANGERS: Final[tuple[Danger, ...]] = ("no", "harms", "opens")

# What is commanded by hand, as a wall switch or a knob is: anyone in the room could do it.
BY_HAND_KINDS: Final = frozenset(
    {
        "light",
        "switch",
        "fan",
        "input_boolean",
        "cover",
        "garage_door",
        "lock",
        "climate",
        "media_player",
        "vacuum",
        "alarm_control_panel",
    }
)

# What can open the house or hurt someone, by kind.
DANGER_OF_KINDS: Final[dict[str, Danger]] = {
    "lock": "opens",
    "garage_door": "opens",
    "alarm_control_panel": "opens",
    "water_heater": "harms",
    "oven": "harms",
    "heater": "harms",
}


def by_hand(kind: str, own: bool | None) -> bool:
    """Whether a thing of ``kind`` is commanded by hand; ``own`` is the thing's own mark, set by
    a person or the assistant (``None``: none, the kind's)."""
    return own if own is not None else kind in BY_HAND_KINDS


def danger(kind: str, own: str | None) -> Danger:
    """Whether a thing of ``kind`` can harm or open; ``own`` as for ``by_hand``."""
    for value in DANGERS:
        if own == value:
            return value
    return DANGER_OF_KINDS.get(kind, "no")
