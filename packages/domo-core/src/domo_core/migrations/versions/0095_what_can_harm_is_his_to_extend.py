"""The list of what can harm is the assistant's to extend (design of step 3, part 3.7).

A kind of thing gets a mark of its own (``world_kinds.harms_or_opens``), given by the assistant or
a person of the household to the whole kind, over the code's and under a thing's own; a thing and
a kind keep a few words of why they can harm or open (``danger_why``), read by the judge. Nothing
is converted: every column starts empty.

Revision ID: 0095
Revises: 0094
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0095"
down_revision: str | None = "0094"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("things", sa.Column("danger_why", sa.Text(), nullable=True))
    op.add_column("world_kinds", sa.Column("harms_or_opens", sa.Text(), nullable=True))
    op.add_column("world_kinds", sa.Column("danger_why", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_world_kinds_harms_or_opens_values"),
        "world_kinds",
        "harms_or_opens IN ('no', 'harms', 'opens')",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_world_kinds_harms_or_opens_values"), "world_kinds", type_="check")
    op.drop_column("world_kinds", "danger_why")
    op.drop_column("world_kinds", "harms_or_opens")
    op.drop_column("things", "danger_why")
