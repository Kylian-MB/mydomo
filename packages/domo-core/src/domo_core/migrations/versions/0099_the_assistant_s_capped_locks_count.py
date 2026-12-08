"""The assistant's capped locks count (review-3 X10).

``access_lock_uses.person_id`` may be empty: an act the assistant did for the house, or a voice
the house does not know, counts in a lock with a number of times whose subject is the assistant
or "someone" (it counted nothing before).

Revision ID: 0099
Revises: 0098
Create Date: 2026-12-08
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0099"
down_revision: str | None = "0098"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("access_lock_uses", "person_id", nullable=True)


def downgrade() -> None:
    op.execute("DELETE FROM access_lock_uses WHERE person_id IS NULL")
    op.alter_column("access_lock_uses", "person_id", nullable=False)
