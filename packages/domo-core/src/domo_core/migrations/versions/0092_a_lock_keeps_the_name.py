"""A lock on someone forgotten keeps the name they had, beside what the owner said of them.

``access_locks.forgotten_name``: the name a person had when they were forgotten ("forget me"),
written on each lock in force on them that forgetting keeps with their emptied record (decisions
0009 and 0018: a rule written on a person stays, with their name). Before step 3 the name was
kept on ``policy_rights`` (0079); 0091 dropped that table and converted nothing (the assistant is
not installed anywhere yet), so the names it held are dropped with it, not moved here: every lock
starts with none. A grant on someone forgotten goes with them, so it keeps no name. Going back
down drops the column: those locks are kept with no name again.

Revision ID: 0092
Revises: 0091
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0092"
down_revision: str | None = "0091"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("access_locks", sa.Column("forgotten_name", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_access_locks_forgotten_name_length"),
        "access_locks",
        "char_length(forgotten_name) BETWEEN 1 AND 300",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_access_locks_forgotten_name_length"), "access_locks", type_="check")
    op.drop_column("access_locks", "forgotten_name")
