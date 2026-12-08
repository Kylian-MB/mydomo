"""A chain's step reads the locks set since it was asked (review A2).

``confirmations.asked_in_the_base_at``: when a request was asked, by the database's clock, the
one a lock's ``created_at`` is written by; a step stops on a lock that asks or has words set
after it. A request already stored takes the time of this migration.

Revision ID: 0097
Revises: 0096
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0097"
down_revision: str | None = "0096"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "confirmations",
        sa.Column(
            "asked_in_the_base_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("confirmations", "asked_in_the_base_at")
