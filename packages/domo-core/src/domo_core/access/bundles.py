"""What the starting roles and the assistant hold at the start (design of step 3, part 3.5).

The three starting roles (adult, child, guest) are bundles of grants in the table ``roles``, no
longer lists in the code; the assistant holds his own grants the same way. Their first content is
what each could do in 0.18.0 without the judge weighing it: the types the role was
allowed (``catalog.ALLOWED_ACTIONS``, the assistant's ``DOMO_ACTIONS``) that the judge never
weighed (``catalog.needs_the_judge`` false), less what a role never carries (the owner's own
types and the base, ``grants.NEVER_IN_A_ROLE``). What the judge weighed in 0.18.0 stays with
him: no grant opens it. A tool of the assistant's (``made.*``) and the things of the world are
never in a bundle: natural access, a grant on a thing, or the judge. A child's or a guest's
bundle holds no ``world.set``: a correction that opens no right (a name, a mark made more careful)
is natural to anyone of the house (``level0._natural``, review S2); one that opens rights (a room,
whose a thing is, a mark loosened) is the owner's or the judge's, whoever writes it (part 3.7).

Two kinds of types are new in step 3: giving and locking access (``access.give``,
``access.withdraw``, ``access.lock``, ``access.unlock``) are never in a bundle (who may write is
the code's, whether now access's), and looking at access is the judge's (who holds what is the
household's own business); saying an emergency is in every bundle that holds the assistant's own
mark (``confirmation.own_idea``), as that mark is (``STEP_3``).

Migration 0088 writes the 0.18.0 list as it was, frozen, and 0089 adds ``STEP_3``;
``tests/test_access_bundles.py`` checks that the two agree with this module, and the tests'
database is seeded from here.
"""

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

from domo_core.access.grants import NEVER_IN_A_ROLE
from domo_core.actions.catalog import (
    ACCESS_ACTIONS,
    ALLOWED_ACTIONS,
    DOMO_ACTIONS,
    EMERGENCY,
    is_made,
    needs_the_judge,
)

_WORLD: Final = frozenset({"world.set"})
# The types step 3 adds to the bundles that hold the assistant's own mark (migration 0089).
STEP_3: Final = frozenset({EMERGENCY})
# Never in a bundle: the code says who may write access.
_WRITES_ACCESS: Final = ACCESS_ACTIONS - {"access.look"}


def _quiet(types: frozenset[str]) -> tuple[str, ...]:
    return tuple(
        sorted(
            kind
            for kind in types
            if not needs_the_judge(kind)
            and not is_made(kind)
            and kind not in NEVER_IN_A_ROLE
            and kind not in _WRITES_ACCESS
        )
    )


# The grants on types each starting role, and the assistant, hold at the start.
STARTING_GRANTS: Final[Mapping[str, tuple[str, ...]]] = MappingProxyType(
    {
        "adult": _quiet(ALLOWED_ACTIONS["adult"]),
        "child": _quiet(ALLOWED_ACTIONS["child"] - _WORLD),
        "guest": _quiet(ALLOWED_ACTIONS["guest"] - _WORLD),
        "assistant": _quiet(DOMO_ACTIONS),
    }
)
