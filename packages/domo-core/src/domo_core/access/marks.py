"""The two marks of a thing that decide what is natural (design of step 3, part 3.7).

Whether a thing is commanded by hand (a light on the wall, a shutter, the knob of a lock) and
whether it can harm (the water heater; an oven or a space heater, which a house system gives as a
plain switch or outlet) or open the house (a lock, the garage door, the alarm). A thermostat is
neither: setting it is anyone's gesture at the wall. Each kind of thing has a starting value here,
in the code: only a start, on the kinds a house system gives (review W7). What it names no better
than a switch, the assistant marks himself: the first sync tells him how (``starter_tools.home``).
The assistant (or a person of the house) adds to it, thing by thing ("this cabinet holds the
knives") or for a whole kind (``world_kinds``), never a tool (``world.service``). A thing's own
value wins over its kind's in the household, which wins over the code's; a kind of the code's list
is never loosened as a whole (``kind_loosens_the_start``), only thing by thing. Adding is free;
loosening (``loosens``) gives a right, and is decided as one (``tools.world_tools``, design of step
3, part 3.7).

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
    # The design names them; a house system that gives them a kind of their own finds them here
    # (one that gives them as a plain switch, the assistant marks: review W7).
    "oven": "harms",
    "heater": "harms",
}


def by_hand(kind: str, own: bool | None) -> bool:
    """Whether a thing of ``kind`` is commanded by hand; ``own`` is the thing's own mark, set by
    a person or the assistant (``None``: none, the kind's)."""
    return own if own is not None else kind in BY_HAND_KINDS


# The most characters of the few words of why a thing or a kind can harm or open.
WHY_MOST: Final = 120


def _known(value: str | None) -> Danger | None:
    return next((one for one in DANGERS if one == value), None)


def kind_danger(kind: str, household: str | None = None) -> Danger:
    """Whether things of ``kind`` can harm or open: the household's mark on the kind
    (``household``), else the code's; a household mark never lowers a kind of the code's list."""
    start = DANGER_OF_KINDS.get(kind, "no")
    given = _known(household)
    if given is None or DANGERS.index(given) < DANGERS.index(start):
        return start
    return given


def danger(kind: str, own: str | None, household: str | None = None) -> Danger:
    """Whether a thing of ``kind`` can harm or open: its own mark (``own``, set by a person or the
    assistant), else its kind's (``kind_danger``, ``household`` the household's mark on it)."""
    return _known(own) or kind_danger(kind, household)


def loosens(before: Danger, after: Danger) -> bool:
    """Whether going from ``before`` to ``after`` makes a thing or a kind less dangerous (opens
    before harms before no): what gives a right, decided as such."""
    return DANGERS.index(after) < DANGERS.index(before)


def kind_loosens_the_start(kind: str, household: str | None) -> bool:
    """Whether ``household``, given as a whole kind's mark, would lower a kind of the code's
    list: refused, it is loosened thing by thing only."""
    given = _known(household)
    start = DANGER_OF_KINDS.get(kind, "no")
    return given is not None and DANGERS.index(given) < DANGERS.index(start)
