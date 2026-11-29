"""A promise of access may say that the stay it gives has no end.

``access_promises.no_end``: kept, the person stays as long as they like, instead of the stay of a
role given with no days (``people.promises.stay_of``). Never with ``guest_days``
(``ck_access_promises_days_or_no_end``). Rows that exist say ``false``, as they meant.
``access_promises.agreed_as``: whose yes a promise was made with, when it waited for someone
else's (``adult``, ``owner``): keeping the very stay it named is not asked of them again
(``policy.decision``). Rows that exist have none: nobody was asked. Alembic logs only the first
paragraph of this docstring when it runs the step.

Going back down drops the checks and the columns: a promise that waits with no end then gives, once
kept, the stay of a role given with no days, as before this step.

Revision ID: 0078
Revises: 0077
Create Date: 2026-11-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0078"
down_revision: str | None = "0077"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "access_promises",
        sa.Column("no_end", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_access_promises_days_or_no_end"),
        "access_promises",
        "NOT (no_end AND guest_days IS NOT NULL)",
    )
    op.add_column("access_promises", sa.Column("agreed_as", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_access_promises_agreed_as_values"),
        "access_promises",
        "agreed_as IN ('adult', 'owner')",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_access_promises_agreed_as_values"), "access_promises", type_="check"
    )
    op.drop_column("access_promises", "agreed_as")
    op.drop_constraint(op.f("ck_access_promises_days_or_no_end"), "access_promises", type_="check")
    op.drop_column("access_promises", "no_end")
