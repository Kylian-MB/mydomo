"""Listens: a device of the house a tool hears, and the ``event`` triggers on it.

The table ``listens`` (``madetools.models.Listen``), and ``made_tool_triggers`` takes the kind
``event`` with ``listen_id`` (the listen it fires on, gone with it) and ``match`` (the fields an
event must have). No data is migrated: no tool listens yet. Going back down drops the event
triggers and the table (the assistant is not installed anywhere yet: this is for a development
database).

Revision ID: 0084
Revises: 0083
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0084"
down_revision: str | None = "0083"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _set_kinds(kinds: str) -> None:
    op.drop_constraint(
        op.f("ck_made_tool_triggers_kind_values"), "made_tool_triggers", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_made_tool_triggers_kind_values"), "made_tool_triggers", f"kind IN {kinds}"
    )


def upgrade() -> None:
    op.create_table(
        "listens",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tool_id", sa.Uuid(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("opening", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("keep", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("when", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("account", sa.Text(), nullable=True),
        sa.Column("operation", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), server_default=sa.text("'open'"), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_event_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.CheckConstraint("state IN ('open', 'closed')", name=op.f("ck_listens_state_values")),
        sa.ForeignKeyConstraint(
            ["tool_id"],
            ["made_tools.id"],
            name=op.f("fk_listens_tool_id_made_tools"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_listens")),
    )
    op.create_index("uq_listens_tool_id_url", "listens", ["tool_id", "url"], unique=True)

    _set_kinds("('time', 'arrival', 'return', 'event')")
    op.add_column("made_tool_triggers", sa.Column("listen_id", sa.Uuid(), nullable=True))
    op.add_column(
        "made_tool_triggers",
        sa.Column("match", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.create_foreign_key(
        op.f("fk_made_tool_triggers_listen_id_listens"),
        "made_tool_triggers",
        "listens",
        ["listen_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_check_constraint(
        op.f("ck_made_tool_triggers_event_needs_listen"),
        "made_tool_triggers",
        "kind <> 'event' OR listen_id IS NOT NULL",
    )
    op.create_index("ix_made_tool_triggers_listen_id", "made_tool_triggers", ["listen_id"])


def downgrade() -> None:
    op.execute("DELETE FROM made_tool_triggers WHERE kind = 'event'")
    op.drop_index("ix_made_tool_triggers_listen_id", table_name="made_tool_triggers")
    op.drop_constraint(
        op.f("ck_made_tool_triggers_event_needs_listen"), "made_tool_triggers", type_="check"
    )
    op.drop_constraint(
        op.f("fk_made_tool_triggers_listen_id_listens"), "made_tool_triggers", type_="foreignkey"
    )
    op.drop_column("made_tool_triggers", "match")
    op.drop_column("made_tool_triggers", "listen_id")
    _set_kinds("('time', 'arrival', 'return')")
    op.drop_index("uq_listens_tool_id_url", table_name="listens")
    op.drop_table("listens")
