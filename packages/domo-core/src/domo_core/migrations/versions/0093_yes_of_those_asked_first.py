"""A request keeps who already said yes to it as the setter of an "ask me first".

``confirmations.yes_of``: the people whose yes the request already has as the setters of an "ask me
first" on it (design of step 3, part 3.4). Another "ask me first" on the same act asks its own
setter next; their yes is never taken for another's. Empty for every request until now. Going
back down drops the column: a request that waited for a second setter then waits for one alone.

Revision ID: 0093
Revises: 0092
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0093"
down_revision: str | None = "0092"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "confirmations",
        sa.Column(
            "yes_of",
            postgresql.ARRAY(postgresql.UUID(as_uuid=True)),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("confirmations", "yes_of")
