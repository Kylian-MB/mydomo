"""What step 3 adds to the starting bundles: saying an emergency, where the assistant's own mark is.

The assistant says a real danger before the gesture that meets it (``confirmation.emergency``):
like his own mark (``confirmation.own_idea``), it changes nothing by itself, and every bundle that
holds that mark holds it too (``access.bundles.STEP_3``, ledger R32). Going back down removes it.

Revision ID: 0089
Revises: 0088
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0089"
down_revision: str | None = "0088"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ROLES = {
    "adult": "00000000-0000-4000-8000-00000000a001",
    "child": "00000000-0000-4000-8000-00000000a002",
    "guest": "00000000-0000-4000-8000-00000000a003",
}
_REASON = "a starting grant"

STEP_3_GRANTS: dict[str, tuple[str, ...]] = {
    "adult": ("confirmation.emergency",),
    "child": ("confirmation.emergency",),
    "guest": ("confirmation.emergency",),
    "assistant": ("confirmation.emergency",),
}


def upgrade() -> None:
    for holder, types in STEP_3_GRANTS.items():
        for kind in types:
            if holder == "assistant":
                op.execute(
                    sa.text(
                        "INSERT INTO access_grants"
                        " (subject_kind, scope_kind, scope, reason, set_by)"
                        " VALUES ('assistant', 'type', :kind, :reason, 'domo')"
                    ).bindparams(kind=kind, reason=_REASON)
                )
                continue
            op.execute(
                sa.text(
                    "INSERT INTO access_grants"
                    " (subject_kind, role_id, scope_kind, scope, reason, set_by)"
                    " VALUES ('role', CAST(:role AS uuid), 'type', :kind, :reason, 'domo')"
                ).bindparams(role=_ROLES[holder], kind=kind, reason=_REASON)
            )


def downgrade() -> None:
    op.execute(
        sa.text(
            "DELETE FROM access_grants WHERE reason = :reason AND set_by = 'domo'"
            " AND scope_kind = 'type' AND scope = 'confirmation.emergency'"
        ).bindparams(reason=_REASON)
    )
