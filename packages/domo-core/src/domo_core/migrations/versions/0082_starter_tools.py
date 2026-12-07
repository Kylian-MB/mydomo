"""Starter tools: the tools the project ships, kept as Domo's.

``made_tools.origin`` takes ``starter`` (a tool installed from the project's own folder of
starters, ``madetools.starters``), and the tool keeps ``starter_fingerprint`` (the shipped code its
current version came from) and ``starter_newer`` (a newer shipped version Domo was told of). No
data is migrated: no row has a starter. Going back down turns the starters into tools of Domo's
and drops the columns (the assistant is not installed anywhere yet: this is for a development
database).

Revision ID: 0082
Revises: 0081
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0082"
down_revision: str | None = "0081"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _set_origins(origins: str) -> None:
    op.drop_constraint(op.f("ck_made_tools_origin_values"), "made_tools", type_="check")
    op.create_check_constraint(
        op.f("ck_made_tools_origin_values"), "made_tools", f"origin IN {origins}"
    )


def upgrade() -> None:
    _set_origins("('domo', 'project', 'starter')")
    op.add_column("made_tools", sa.Column("starter_fingerprint", sa.Text(), nullable=True))
    op.add_column("made_tools", sa.Column("starter_newer", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("made_tools", "starter_newer")
    op.drop_column("made_tools", "starter_fingerprint")
    op.execute("UPDATE made_tools SET origin = 'domo' WHERE origin = 'starter'")
    _set_origins("('domo', 'project')")
