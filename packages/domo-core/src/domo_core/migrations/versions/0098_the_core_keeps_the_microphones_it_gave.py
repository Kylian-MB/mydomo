"""The core keeps the microphones it gave (review C2).

``microphones_given``: the device's part of each microphone secret the core gave a browser (a
hash). A secret it never gave opens no voice socket. The secrets given before are not known: each
browser is given a new one at its next page.

Revision ID: 0098
Revises: 0097
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0098"
down_revision: str | None = "0097"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "microphones_given",
        sa.Column("device", sa.Text(), nullable=False),
        sa.Column(
            "given_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("device", name=op.f("pk_microphones_given")),
    )


def downgrade() -> None:
    op.drop_table("microphones_given")
