"""What several rewritten test modules share for step 3 (natural access), beside ``access_support``.

The owner holds every grant of the house by the base (ruling R5): what he asks goes at once, and an
"ask me first" he set on himself does not bind him. A test that needs a request of his to wait
therefore puts a lock with a condition in words on him, set by himself (on anyone else, set by the
owner): level 0 has no rule for it, and the judge reads the words (design of step 3, part 3.2, "une
condition dite en mots"). The fake model's judge then answers what the test scripts (``ASK``).
"""

from collections.abc import Awaitable, Callable
from typing import Any

from domo_core.access.grants import Bounds
from domo_core.accounts.models import Person

# The words of such a lock: only the judge reads them.
IN_WORDS = "only when I say so twice"


async def judged_for(
    lock_access: Callable[..., Awaitable[Any]], person: Person, *action_types: str
) -> None:
    """Each of ``action_types`` asked by ``person`` goes to the judge: a lock with a condition in
    words on ``person``, set by the owner (by himself when ``person`` is the owner)."""
    for action_type in action_types:
        await lock_access(action_type, person=person, bounds=Bounds(words=IN_WORDS))


# What the fake judge says for a request to wait for a yes, in the judge of access's own words
# (``access.judge.read_verdict``): the chat pilots' ``say_with_tool`` hands the judge its words as
# they are, and its old default ("yes") is no verdict of access's (the judge then falls back).
ASK = "ask: it waits for a yes"
