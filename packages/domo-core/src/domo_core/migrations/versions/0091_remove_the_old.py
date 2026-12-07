"""Step 3 ends: what the old rights kept goes, and access keeps the rest.

1. Standing agreements become grants (design of step 3, part 3.8: "des clés avec un montant, un
   nombre de fois, des jours"). A grant may be on an operation of one of the assistant's tools
   (``scope_kind`` ``operation``, ``<tool id>:<operation>``): that operation's cost passes without
   a yes. Its times count in all, or per calendar day, ISO week or month (``access_grants.per``),
   on what was declared spent under it (``declared_spending.grant_id``, in place of
   ``agreement_id``). ``standing_agreements`` goes: nothing is installed anywhere (decision 0032),
   so no agreement is carried over.

Going back down gives the old tables back, empty, and drops the grants and locks on operations.

Revision ID: 0091
Revises: 0090
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0091"
down_revision: str | None = "0090"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_UUID = sa.text("gen_random_uuid()")
NOW = sa.text("clock_timestamp()")
_OPERATION_RULE = "operation ~ '^[a-z][a-z0-9_]{0,29}$'"

_SCOPES_BEFORE = "scope_kind IN ('type', 'thing', 'place', 'kind', 'all')"
_SCOPES = "scope_kind IN ('type', 'thing', 'place', 'kind', 'operation', 'all')"


def _scopes(text: str) -> None:
    for table in ("access_grants", "access_locks"):
        op.drop_constraint(op.f(f"ck_{table}_scope_kind_values"), table, type_="check")
        op.create_check_constraint(op.f(f"ck_{table}_scope_kind_values"), table, text)


def _agreements_as_grants() -> None:
    _scopes(_SCOPES)
    op.add_column("access_grants", sa.Column("per", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_access_grants_per_values"), "access_grants", "per IN ('day', 'week', 'month')"
    )
    op.create_check_constraint(
        op.f("ck_access_grants_per_needs_times"),
        "access_grants",
        "per IS NULL OR times IS NOT NULL",
    )
    op.add_column(
        "declared_spending",
        sa.Column(
            "grant_id",
            sa.Uuid(),
            sa.ForeignKey(
                "access_grants.id",
                name=op.f("fk_declared_spending_grant_id_access_grants"),
                ondelete="SET NULL",
            ),
            nullable=True,
        ),
    )
    op.create_index("ix_declared_spending_grant_id", "declared_spending", ["grant_id"])
    op.drop_index("ix_declared_spending_agreement_id", table_name="declared_spending")
    op.drop_column("declared_spending", "agreement_id")
    op.drop_table("standing_agreements")


def _agreements_back() -> None:
    op.create_table(
        "standing_agreements",
        sa.Column("id", sa.Uuid(), server_default=NEW_UUID, nullable=False),
        sa.Column("tool_id", sa.Uuid(), nullable=False),
        sa.Column("operation", sa.Text(), nullable=False),
        sa.Column("for_person_id", sa.Uuid(), nullable=True),
        sa.Column("amount_cents_at_most", sa.Integer(), nullable=False),
        sa.Column("times", sa.Integer(), nullable=False),
        sa.Column("per", sa.Text(), nullable=False),
        sa.Column("weekdays", postgresql.ARRAY(sa.Integer()), nullable=True),
        sa.Column("given_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "amount_cents_at_most > 0", name=op.f("ck_standing_agreements_amount_positive")
        ),
        sa.CheckConstraint("times > 0", name=op.f("ck_standing_agreements_times_positive")),
        sa.CheckConstraint(
            "per IN ('day', 'week', 'month')", name=op.f("ck_standing_agreements_per_values")
        ),
        sa.CheckConstraint(_OPERATION_RULE, name=op.f("ck_standing_agreements_operation_format")),
        sa.CheckConstraint(
            "weekdays IS NULL OR (cardinality(weekdays) BETWEEN 1 AND 7 "
            "AND weekdays <@ ARRAY[1, 2, 3, 4, 5, 6, 7])",
            name=op.f("ck_standing_agreements_weekdays_values"),
        ),
        sa.ForeignKeyConstraint(
            ["tool_id"],
            ["made_tools.id"],
            name=op.f("fk_standing_agreements_tool_id_made_tools"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["for_person_id"],
            ["persons.id"],
            name=op.f("fk_standing_agreements_for_person_id_persons"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["given_by"],
            ["persons.id"],
            name=op.f("fk_standing_agreements_given_by_persons"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_standing_agreements")),
    )
    op.create_index("ix_standing_agreements_tool_id", "standing_agreements", ["tool_id"])
    op.create_index(
        "ix_standing_agreements_for_person_id", "standing_agreements", ["for_person_id"]
    )
    op.add_column(
        "declared_spending",
        sa.Column(
            "agreement_id",
            sa.Uuid(),
            sa.ForeignKey(
                "standing_agreements.id",
                name=op.f("fk_declared_spending_agreement_id_standing_agreements"),
                ondelete="SET NULL",
            ),
            nullable=True,
        ),
    )
    op.create_index("ix_declared_spending_agreement_id", "declared_spending", ["agreement_id"])
    op.drop_index("ix_declared_spending_grant_id", table_name="declared_spending")
    op.drop_column("declared_spending", "grant_id")
    op.drop_constraint(op.f("ck_access_grants_per_needs_times"), "access_grants", type_="check")
    op.drop_constraint(op.f("ck_access_grants_per_values"), "access_grants", type_="check")
    op.drop_column("access_grants", "per")
    op.execute("DELETE FROM access_grants WHERE scope_kind = 'operation'")
    op.execute("DELETE FROM access_locks WHERE scope_kind = 'operation'")
    _scopes(_SCOPES_BEFORE)


def upgrade() -> None:
    _agreements_as_grants()


def downgrade() -> None:
    _agreements_back()
