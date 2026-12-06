"""A listen names what catches up: ``listens`` takes ``catch_up``, the operation of its tool
launched when the listen may have missed something (reopened, or the core restarted), none when
the tool named none: the core no longer knows the name of one tool's operation. No data is
migrated: no tool listens yet (the assistant is not installed anywhere: this is for a development
database).

Revision ID: 0086
Revises: 0085
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0086"
down_revision: str | None = "0085"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("listens", sa.Column("catch_up", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("listens", "catch_up")
