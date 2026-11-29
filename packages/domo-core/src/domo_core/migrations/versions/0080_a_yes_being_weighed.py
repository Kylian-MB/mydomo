"""A request keeps the yes of someone else that the assistant weighs before it runs.

``confirmations.weighing_by``, ``weighing_since`` and ``weighing_via``: whose yes (an adult's for
a child's request, or for a request about the whole house) is being weighed, since when, and how
it was given (``confirmations.weighing``); a time always comes with its way, and a person with a
time. ``confirmations.weighed_out_id``: the adult whose yes the assistant passed over for another
adult's (the request still waits for one). Rows that exist have none: nothing was being weighed.
Alembic logs only the first paragraph of this docstring when it runs the step.

Going back down drops the checks and the columns: a yes being weighed is then lost, and the
request waits for a yes as before this step.

Revision ID: 0080
Revises: 0079
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0080"
down_revision: str | None = "0079"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_VIAS = "'button', 'explicit_phrase', 'phrase', 'classifier', 'change', 'proof'"


def upgrade() -> None:
    op.add_column(
        "confirmations",
        sa.Column(
            "weighing_by",
            sa.Uuid(),
            sa.ForeignKey("persons.id", name="fk_confirmations_weighing_by_persons"),
            nullable=True,
        ),
    )
    op.add_column(
        "confirmations", sa.Column("weighing_since", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("confirmations", sa.Column("weighing_via", sa.Text(), nullable=True))
    op.add_column(
        "confirmations",
        sa.Column(
            "weighed_out_id",
            sa.Uuid(),
            sa.ForeignKey("persons.id", name="fk_confirmations_weighed_out_id_persons"),
            nullable=True,
        ),
    )
    op.create_check_constraint(
        op.f("ck_confirmations_weighing_via_values"),
        "confirmations",
        f"weighing_via IN ({_VIAS})",
    )
    op.create_check_constraint(
        op.f("ck_confirmations_weighing_since_with_its_way"),
        "confirmations",
        "(weighing_since IS NULL) = (weighing_via IS NULL)",
    )
    op.create_check_constraint(
        op.f("ck_confirmations_weighing_by_with_a_time"),
        "confirmations",
        "weighing_by IS NULL OR weighing_since IS NOT NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_confirmations_weighing_by_with_a_time"), "confirmations", type_="check"
    )
    op.drop_constraint(
        op.f("ck_confirmations_weighing_since_with_its_way"), "confirmations", type_="check"
    )
    op.drop_constraint(op.f("ck_confirmations_weighing_via_values"), "confirmations", type_="check")
    op.drop_column("confirmations", "weighed_out_id")
    op.drop_column("confirmations", "weighing_via")
    op.drop_column("confirmations", "weighing_since")
    op.drop_column("confirmations", "weighing_by")
