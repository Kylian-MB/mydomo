"""What the starting roles and the assistant hold at the start (design of step 3, part 3.5).

The three starting roles (adult, child, guest) are bundles of grants in the table ``roles``, no
longer lists in the code; the assistant holds his own grants the same way. Their first content is
what each could do in 0.18.0 without the judge weighing it (ledger R12): the types the role was
allowed (``catalog.ALLOWED_ACTIONS``, the assistant's ``DOMO_ACTIONS``) that the judge never
weighed (``catalog.needs_the_judge`` false), less what a role never carries (the owner's own
types and the base, ``grants.NEVER_IN_A_ROLE``). What the judge weighed in 0.18.0 stays with
him: no grant opens it. A tool of the assistant's (``made.*``) and the things of the world are
never in a bundle: natural access, a grant on a thing, or the judge. A child and a guest do not
correct the world (``world.set``: a room, whose a thing is, its marks) without the judge: those
facts open rights (part 3.7).

Migration 0088 writes this list as it is today, frozen; ``tests/test_access_bundles.py`` checks
that the two agree, and the tests' database is seeded from here.
"""

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

from domo_core.access.grants import NEVER_IN_A_ROLE
from domo_core.actions.catalog import ALLOWED_ACTIONS, DOMO_ACTIONS, is_made, needs_the_judge

_WORLD: Final = frozenset({"world.set"})


def _quiet(types: frozenset[str]) -> tuple[str, ...]:
    return tuple(
        sorted(
            kind
            for kind in types
            if not needs_the_judge(kind) and not is_made(kind) and kind not in NEVER_IN_A_ROLE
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
