"""What a request's way through the code reads of access's word: go, someone else agrees first,
or not at all.

Access decides (``access.decide``, level 0 and the judge); these three shapes carry its word where
a single call, a chain, a program's gesture or a replayed yes waits for it (``tools.chain``,
``madetools.access_of``, ``confirmations.service``). They decide nothing themselves, and nothing
here is audited: access keeps the judge's verdicts (``access_verdicts``), the journal the acts.
"""

from dataclasses import dataclass, field
from typing import Literal

from domo_core.confirmations.asks import Ask

# Why it does not go: the base or a lock (``not_allowed``), a voice nobody knows
# (``untrusted_identity``), or a directive of the owner's on people (``owner_directive``).
RefusalReason = Literal["not_allowed", "untrusted_identity", "owner_directive"]


@dataclass(frozen=True)
class Allow:
    """It goes. ``rule``: the yes the one it is for gives first, when access asked their own
    (an "ask me first" they answer, a program's stop for their own yes)."""

    rule: Ask | None = None
    # Who decided, for the journal (``madetools.access_of``): never part of the decision.
    by: str | None = field(default=None, compare=False)


@dataclass(frozen=True)
class NeedsApproval:
    """Someone else agrees first: an adult or the owner (``access.decide`` says whom)."""

    approver: Literal["adult", "owner"]
    by: str | None = field(default=None, compare=False)


@dataclass(frozen=True)
class Refuse:
    """It does not go, and nobody is asked."""

    reason: RefusalReason
    by: str | None = field(default=None, compare=False)


Decision = Allow | NeedsApproval | Refuse
