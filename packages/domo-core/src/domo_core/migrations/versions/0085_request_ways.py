"""The ways of a request: the tools Domo chose for a direct call, and what each way cost.

``made_tools`` takes ``direct`` (Domo chose the tool to be offered for a direct call in every
turn, before the others), and the table ``request_ways`` (``madetools.models.RequestWay``) notes
the way a turn that launched a tool or ran a program took, its time and its tokens. No data is
migrated: no tool was chosen and no way noted yet. Going back down drops both (the assistant is
not installed anywhere yet: this is for a development database).

Revision ID: 0085
Revises: 0084
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0085"
down_revision: str | None = "0084"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_REAL: sa.types.TypeEngine[float] = sa.REAL()


def upgrade() -> None:
    op.add_column(
        "made_tools",
        sa.Column("direct", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.create_table(
        "request_ways",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column("way", sa.Text(), nullable=False),
        sa.Column(
            "tools",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("seconds", _REAL, nullable=False),
        sa.Column("tokens_in", sa.Integer(), nullable=False),
        sa.Column("tokens_out", sa.Integer(), nullable=False),
        sa.Column(
            "at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "way IN ('direct', 'program', 'both', 'none')",
            name=op.f("ck_request_ways_way_values"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(tools) = 'array'", name=op.f("ck_request_ways_tools_is_an_array")
        ),
        sa.CheckConstraint(
            "seconds >= 0 AND tokens_in >= 0 AND tokens_out >= 0",
            name=op.f("ck_request_ways_counts_positive"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_request_ways")),
    )
    op.create_index("ix_request_ways_at", "request_ways", ["at"])


def downgrade() -> None:
    op.drop_index("ix_request_ways_at", table_name="request_ways")
    op.drop_table("request_ways")
    op.drop_column("made_tools", "direct")
