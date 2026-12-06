"""The world: places, things, the kinds of things, presence and the places of microphones.

Five tables (``world.models``). No data is migrated: nothing has a place yet.
Going back down drops them (the assistant is not installed anywhere yet: this is for a
development database).

Revision ID: 0083
Revises: 0082
Create Date: 2026-12-06
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0083"
down_revision: str | None = "0082"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_EMPTY_LIST = sa.text("'[]'::jsonb")
_NOW = sa.text("clock_timestamp()")
_REAL: sa.types.TypeEngine[float] = sa.REAL()


def _list_column(name: str) -> sa.Column[Any]:
    return sa.Column(
        name, postgresql.JSONB(astext_type=sa.Text()), server_default=_EMPTY_LIST, nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "places",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        _list_column("names"),
        sa.Column("parent_id", sa.Uuid(), nullable=True),
        sa.Column("tool_id", sa.Uuid(), nullable=True),
        sa.Column("source_id", sa.Text(), nullable=True),
        _list_column("locked"),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("gone_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.CheckConstraint(
            "jsonb_typeof(names) = 'array'", name=op.f("ck_places_names_is_an_array")
        ),
        sa.CheckConstraint(
            "jsonb_typeof(locked) = 'array'", name=op.f("ck_places_locked_is_an_array")
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["places.id"],
            name=op.f("fk_places_parent_id_places"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tool_id"], ["made_tools.id"], name=op.f("fk_places_tool_id_made_tools")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_places")),
    )
    op.create_index(
        "uq_places_tool_id_source_id",
        "places",
        ["tool_id", "source_id"],
        unique=True,
        postgresql_where=sa.text("source_id IS NOT NULL"),
    )

    op.create_table(
        "things",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("tool_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("source_name", sa.Text(), nullable=True),
        _list_column("names"),
        sa.Column("place_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("owner_person_id", sa.Uuid(), nullable=True),
        _list_column("can"),
        sa.Column("state", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("state_at", sa.DateTime(timezone=True), nullable=True),
        _list_column("locked"),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("gone_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.CheckConstraint(
            "jsonb_typeof(names) = 'array'", name=op.f("ck_things_names_is_an_array")
        ),
        sa.CheckConstraint("jsonb_typeof(can) = 'array'", name=op.f("ck_things_can_is_an_array")),
        sa.CheckConstraint(
            "jsonb_typeof(locked) = 'array'", name=op.f("ck_things_locked_is_an_array")
        ),
        sa.CheckConstraint(
            "state IS NULL OR char_length(state::text) <= 1024", name=op.f("ck_things_state_length")
        ),
        sa.ForeignKeyConstraint(
            ["tool_id"], ["made_tools.id"], name=op.f("fk_things_tool_id_made_tools")
        ),
        sa.ForeignKeyConstraint(
            ["place_id"], ["places.id"], name=op.f("fk_things_place_id_places"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["owner_person_id"],
            ["persons.id"],
            name=op.f("fk_things_owner_person_id_persons"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_things")),
    )
    op.create_index("uq_things_tool_id_source_id", "things", ["tool_id", "source_id"], unique=True)
    op.create_index("ix_things_place_id", "things", ["place_id"])

    op.create_table(
        "world_kinds",
        sa.Column("kind", sa.Text(), nullable=False),
        _list_column("names"),
        sa.Column("changed_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.CheckConstraint(
            "jsonb_typeof(names) = 'array'", name=op.f("ck_world_kinds_names_is_an_array")
        ),
        sa.PrimaryKeyConstraint("kind", name=op.f("pk_world_kinds")),
    )

    op.create_table(
        "presence",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=True),
        sa.Column("place_id", sa.Uuid(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("sure", _REAL, nullable=False),
        sa.Column("since", sa.DateTime(timezone=True), nullable=False),
        sa.Column("until", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "source IN ('house_system', 'microphone', 'told')",
            name=op.f("ck_presence_source_values"),
        ),
        sa.CheckConstraint("sure BETWEEN 0 AND 1", name=op.f("ck_presence_sure_range")),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["persons.id"],
            name=op.f("fk_presence_person_id_persons"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["place_id"],
            ["places.id"],
            name=op.f("fk_presence_place_id_places"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_presence")),
    )
    op.create_index(
        "ix_presence_place_id_open",
        "presence",
        ["place_id"],
        postgresql_where=sa.text("until IS NULL"),
    )
    op.create_index("ix_presence_person_id", "presence", ["person_id"])

    op.create_table(
        "microphone_places",
        sa.Column("microphone", sa.Text(), nullable=False),
        sa.Column("place_id", sa.Uuid(), nullable=False),
        sa.Column("set_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.ForeignKeyConstraint(
            ["place_id"],
            ["places.id"],
            name=op.f("fk_microphone_places_place_id_places"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("microphone", name=op.f("pk_microphone_places")),
    )


def downgrade() -> None:
    op.drop_table("microphone_places")
    op.drop_table("presence")
    op.drop_table("world_kinds")
    op.drop_table("things")
    op.drop_table("places")
