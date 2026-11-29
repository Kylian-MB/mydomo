"""What an owner wrote keeps saying who wrote it, so that it outlives a hand-over of the house.

* ``role_accesses.set_by``: the owner who said a line of his for a made role (``by_owner``);
* ``provider_users.as_owner``: a line on a key written by the owner of then;
* ``invitations.as_owner``: an invitation made by the owner of then (the end of access it sets);
* ``policy_rights.forgotten_name``, ``owner_directives.forgotten_name``,
  ``provider_users.forgotten_name`` and ``spending_limits.forgotten_name``: the name someone had
  when they were forgotten, kept beside a deny, a withdrawal, a refusal, a line on a key or a
  spending limit of the owner's that stays on their emptied record;
* ``former_rules_kept``: a rule of a former owner the assistant judged to keep as it is.

How the rows that exist read after this step: a line an owner said for a made role is marked as
the owner of now's; a line on a key, or an invitation, is marked as written as owner where the
owner of now wrote it, and as nobody's elsewhere (one a former owner wrote before this step reads
as nobody's, as it did before); rights, directives and settings get no mark, since whose they are
is read from their writer at every reading: a former owner's reads as his. Alembic logs only the
first paragraph of this docstring when it runs the step.

Going back down drops the columns and the table: a former owner's lines and keys are again read
as nobody's, and the names kept beside a deny, a withdrawal, a refusal, a line or a limit go.

Revision ID: 0079
Revises: 0078
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0079"
down_revision: str | None = "0078"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OWNER = "(SELECT id FROM persons WHERE role = 'owner' LIMIT 1)"
_UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_AUTHOR = f"\"by\" = 'domo' OR \"by\" ~ '^person:{_UUID}$'"


def upgrade() -> None:
    op.add_column(
        "role_accesses",
        sa.Column(
            "set_by",
            sa.Uuid(),
            sa.ForeignKey("persons.id", name="fk_role_accesses_set_by_persons"),
            nullable=True,
        ),
    )
    op.execute(f"UPDATE role_accesses SET set_by = {_OWNER} WHERE by_owner")
    op.create_check_constraint(
        op.f("ck_role_accesses_set_by_the_owner_s"),
        "role_accesses",
        "set_by IS NULL OR by_owner",
    )
    op.add_column(
        "provider_users",
        sa.Column("as_owner", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.execute(f"UPDATE provider_users SET as_owner = true WHERE set_by = {_OWNER}")
    op.add_column(
        "invitations",
        sa.Column("as_owner", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.execute(f"UPDATE invitations SET as_owner = true WHERE created_by = {_OWNER}")
    op.create_check_constraint(
        op.f("ck_invitations_as_owner_has_a_maker"),
        "invitations",
        "NOT as_owner OR created_by IS NOT NULL",
    )
    op.add_column("policy_rights", sa.Column("forgotten_name", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_policy_rights_forgotten_name_length"),
        "policy_rights",
        "char_length(forgotten_name) BETWEEN 1 AND 300",
    )
    op.add_column("owner_directives", sa.Column("forgotten_name", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_owner_directives_forgotten_name_length"),
        "owner_directives",
        "char_length(forgotten_name) BETWEEN 1 AND 300",
    )
    for table in ("provider_users", "spending_limits"):
        op.add_column(table, sa.Column("forgotten_name", sa.Text(), nullable=True))
        op.create_check_constraint(
            op.f(f"ck_{table}_forgotten_name_length"),
            table,
            "char_length(forgotten_name) BETWEEN 1 AND 300",
        )
    op.create_table(
        "former_rules_kept",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("rule", sa.Text(), nullable=False),
        sa.Column("writer_id", sa.Uuid(), nullable=False),
        sa.Column("by", sa.Text(), nullable=False),
        sa.Column(
            "kept_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "char_length(rule) BETWEEN 1 AND 200", name=op.f("ck_former_rules_kept_rule_length")
        ),
        sa.CheckConstraint(_AUTHOR, name=op.f("ck_former_rules_kept_by_format")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_former_rules_kept")),
    )
    op.create_index(
        "uq_former_rules_kept_rule_writer", "former_rules_kept", ["rule", "writer_id"], unique=True
    )


def downgrade() -> None:
    op.drop_index("uq_former_rules_kept_rule_writer", table_name="former_rules_kept")
    op.drop_table("former_rules_kept")
    for table in ("spending_limits", "provider_users"):
        op.drop_constraint(op.f(f"ck_{table}_forgotten_name_length"), table, type_="check")
        op.drop_column(table, "forgotten_name")
    op.drop_constraint(
        op.f("ck_policy_rights_forgotten_name_length"), "policy_rights", type_="check"
    )
    op.drop_column("policy_rights", "forgotten_name")
    op.drop_constraint(
        op.f("ck_owner_directives_forgotten_name_length"), "owner_directives", type_="check"
    )
    op.drop_column("owner_directives", "forgotten_name")
    op.drop_constraint(op.f("ck_invitations_as_owner_has_a_maker"), "invitations", type_="check")
    op.drop_column("invitations", "as_owner")
    op.drop_column("provider_users", "as_owner")
    op.drop_constraint(op.f("ck_role_accesses_set_by_the_owner_s"), "role_accesses", type_="check")
    op.drop_column("role_accesses", "set_by")
