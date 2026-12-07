"""A trigger keeps a grant of its own: what it launches, for whom, decided when it was set.

A trigger is judged once, when it is set; each time it fires, level 0 alone decides its launch,
with the grant the trigger keeps (``access_grants.trigger_id``, ``madetools.triggers.grant_for``;
design of step 3, part 3.8). Such a grant counts only for its trigger's launches
(``access.question.rules_of``), and goes with its trigger. Going back down drops them.

Revision ID: 0090
Revises: 0089
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0090"
down_revision: str | None = "0089"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "access_grants",
        sa.Column(
            "trigger_id",
            sa.Uuid(),
            sa.ForeignKey("made_tool_triggers.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_access_grants_trigger_id",
        "access_grants",
        ["trigger_id"],
        postgresql_where=sa.text("trigger_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.execute("DELETE FROM access_grants WHERE trigger_id IS NOT NULL")
    op.drop_index("ix_access_grants_trigger_id", table_name="access_grants")
    op.drop_column("access_grants", "trigger_id")
