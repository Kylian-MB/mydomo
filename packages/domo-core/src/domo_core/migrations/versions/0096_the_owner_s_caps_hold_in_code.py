"""The owner's caps hold in code (review W8).

A lock may hold only past a cap: a number of times, in all or per calendar day, week or month,
counted in ``access_lock_uses`` (the assistant's acts in a person's turn count with theirs); an
amount; a stay of so many days. Nothing is converted: every column starts empty.

Revision ID: 0096
Revises: 0095
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0096"
down_revision: str | None = "0095"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHECKS = {
    "times_positive": "times >= 1",
    "per_values": "per IN ('day', 'week', 'month')",
    "per_needs_times": "per IS NULL OR times IS NOT NULL",
    "amount_positive": "amount_cents_at_most >= 0",
    "stay_positive": "stay_days_at_most >= 0",
}


def upgrade() -> None:
    op.add_column("access_locks", sa.Column("times", sa.Integer(), nullable=True))
    op.add_column("access_locks", sa.Column("per", sa.Text(), nullable=True))
    op.add_column("access_locks", sa.Column("amount_cents_at_most", sa.Integer(), nullable=True))
    op.add_column("access_locks", sa.Column("stay_days_at_most", sa.Integer(), nullable=True))
    for name, rule in _CHECKS.items():
        op.create_check_constraint(op.f(f"ck_access_locks_{name}"), "access_locks", rule)
    op.create_table(
        "access_lock_uses",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("lock_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("person_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["lock_id"],
            ["access_locks.id"],
            name=op.f("fk_access_lock_uses_lock_id_access_locks"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["persons.id"],
            name=op.f("fk_access_lock_uses_person_id_persons"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_access_lock_uses")),
    )
    op.create_index(
        "ix_access_lock_uses_lock_id_person_id_at",
        "access_lock_uses",
        ["lock_id", "person_id", "at"],
    )


def downgrade() -> None:
    op.drop_index("ix_access_lock_uses_lock_id_person_id_at", table_name="access_lock_uses")
    op.drop_table("access_lock_uses")
    for name in reversed(list(_CHECKS)):
        op.drop_constraint(op.f(f"ck_access_locks_{name}"), "access_locks", type_="check")
    op.drop_column("access_locks", "stay_days_at_most")
    op.drop_column("access_locks", "amount_cents_at_most")
    op.drop_column("access_locks", "per")
    op.drop_column("access_locks", "times")
