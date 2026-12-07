"""Access: grants, locks, the roles a person holds, the judge's verdicts (design of step 3).

* four tables (``access.models``): ``access_grants``, ``access_locks``, ``person_roles``,
  ``access_verdicts``;
* ``roles`` takes ``starting``, and the three starting roles (adult, child, guest) are written
  with their fixed ids; a made role may no longer take their names, a starting role carries them;
* each person who is not the owner holds the starting role of their kind of record, and the made
  role they carried, if any (``persons.made_role_id`` stays until the old rights are removed);
* ``places`` takes ``owner_person_id`` (whose room; null: common), ``things`` takes ``by_hand``
  and ``harms_or_opens`` (the thing's own marks, over its kind's);
* the world's ``locked`` (the fields a sync must not write again) becomes ``pinned``: a lock is
  now something else.

Nothing is converted from the old rights (decision 0032: the assistant is not installed anywhere;
this is for a development database). Going back down drops what was added.

Revision ID: 0087
Revises: 0086
Create Date: 2026-12-07
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0087"
down_revision: str | None = "0086"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NOW = sa.text("clock_timestamp()")
_EMPTY_LIST = sa.text("'[]'::jsonb")
_UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"

# As ``access.models.STARTING_ROLES``: copied, a migration does not import the application.
_STARTING = {
    "adult": "00000000-0000-4000-8000-00000000a001",
    "child": "00000000-0000-4000-8000-00000000a002",
    "guest": "00000000-0000-4000-8000-00000000a003",
}


def _author(table: str, column: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(
        f"{column} = 'domo' OR {column} ~ '^person:{_UUID}$'",
        name=op.f(f"ck_{table}_{column}_format"),
    )


def _rule_columns(table: str) -> list[Any]:
    def ck(text: str, name: str) -> sa.CheckConstraint:
        return sa.CheckConstraint(text, name=op.f(f"ck_{table}_{name}"))

    def fk(column: str, target: str, ondelete: str) -> sa.ForeignKeyConstraint:
        return sa.ForeignKeyConstraint(
            [column],
            [f"{target}.id"],
            name=op.f(f"fk_{table}_{column}_{target}"),
            ondelete=ondelete,
        )

    return [
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("subject_kind", sa.Text(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=True),
        sa.Column("role_id", sa.Uuid(), nullable=True),
        sa.Column("scope_kind", sa.Text(), nullable=False),
        sa.Column("scope", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("hours_from", sa.Integer(), nullable=True),
        sa.Column("hours_to", sa.Integer(), nullable=True),
        sa.Column(
            "weekdays",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=_EMPTY_LIST,
            nullable=False,
        ),
        sa.Column("present_person_id", sa.Uuid(), nullable=True),
        sa.Column("present_where", sa.Text(), nullable=True),
        sa.Column("words", sa.Text(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("set_by", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        ck(
            "subject_kind IN ('person', 'role', 'everyone', 'someone', 'assistant')",
            "subject_kind_values",
        ),
        ck(
            "(subject_kind = 'person') = (person_id IS NOT NULL)"
            " AND (subject_kind = 'role') = (role_id IS NOT NULL)",
            "subject_matches",
        ),
        ck("scope_kind IN ('type', 'thing', 'place', 'kind', 'all')", "scope_kind_values"),
        ck("(scope_kind = 'all') = (scope = '')", "scope_matches"),
        ck("char_length(scope) <= 100", "scope_length"),
        ck(
            "(hours_from IS NULL) = (hours_to IS NULL)"
            " AND (hours_from IS NULL OR (hours_from BETWEEN 0 AND 1439"
            " AND hours_to BETWEEN 0 AND 1440))",
            "hours_bounds",
        ),
        ck("jsonb_typeof(weekdays) = 'array'", "weekdays_is_an_array"),
        ck("present_person_id IS NULL OR present_where IS NOT NULL", "present_matches"),
        ck("present_where IN ('room', 'house')", "present_where_values"),
        ck("char_length(words) BETWEEN 1 AND 300", "words_length"),
        ck("char_length(reason) BETWEEN 1 AND 300", "reason_length"),
        _author(table, "set_by"),
        fk("person_id", "persons", "CASCADE"),
        fk("role_id", "roles", "CASCADE"),
        fk("present_person_id", "persons", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
    ]


def _rule_indexes(table: str) -> None:
    for column in ("person_id", "role_id"):
        op.create_index(
            f"ix_{table}_{column}",
            table,
            [column],
            postgresql_where=sa.text("ended_at IS NULL"),
        )


def upgrade() -> None:
    # The world's ``locked`` is ``pinned``.
    for table in ("places", "things"):
        op.alter_column(table, "locked", new_column_name="pinned")
        op.drop_constraint(op.f(f"ck_{table}_locked_is_an_array"), table, type_="check")
        op.create_check_constraint(
            op.f(f"ck_{table}_pinned_is_an_array"), table, "jsonb_typeof(pinned) = 'array'"
        )
    op.add_column("places", sa.Column("owner_person_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_places_owner_person_id_persons"),
        "places",
        "persons",
        ["owner_person_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("things", sa.Column("by_hand", sa.Boolean(), nullable=True))
    op.add_column("things", sa.Column("harms_or_opens", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_things_harms_or_opens_values"),
        "things",
        "harms_or_opens IN ('no', 'harms', 'opens')",
    )

    # The starting roles.
    op.add_column(
        "roles",
        sa.Column("starting", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.drop_constraint(op.f("ck_roles_name_free"), "roles", type_="check")
    op.create_check_constraint(
        op.f("ck_roles_name_free"),
        "roles",
        "starting OR name_key NOT IN ('owner', 'adult', 'child', 'guest')",
    )
    for kind, ident in _STARTING.items():
        op.execute(
            sa.text(
                "INSERT INTO roles (id, name, name_key, base, created_by, reason, starting)"
                " VALUES (CAST(:id AS uuid), :kind, :kind, :kind, 'domo',"
                " 'a starting role', true)"
            ).bindparams(id=ident, kind=kind)
        )

    op.create_table(
        "access_grants",
        *_rule_columns("access_grants"),
        sa.Column("amount_cents_at_most", sa.Integer(), nullable=True),
        sa.Column("times", sa.Integer(), nullable=True),
        sa.Column("used", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("on_site", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.CheckConstraint(
            "amount_cents_at_most >= 0", name=op.f("ck_access_grants_amount_positive")
        ),
        sa.CheckConstraint("times >= 1", name=op.f("ck_access_grants_times_positive")),
        sa.CheckConstraint("used >= 0", name=op.f("ck_access_grants_used_positive")),
    )
    _rule_indexes("access_grants")

    op.create_table(
        "access_locks",
        *_rule_columns("access_locks"),
        sa.Column("ask_first_of", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(
            ["ask_first_of"],
            ["persons.id"],
            name=op.f("fk_access_locks_ask_first_of_persons"),
            ondelete="SET NULL",
        ),
    )
    _rule_indexes("access_locks")

    op.create_table(
        "person_roles",
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("role_id", sa.Uuid(), nullable=False),
        sa.Column("given_by", sa.Text(), nullable=False),
        sa.Column("given_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        _author("person_roles", "given_by"),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["persons.id"],
            name=op.f("fk_person_roles_person_id_persons"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["role_id"],
            ["roles.id"],
            name=op.f("fk_person_roles_role_id_roles"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("person_id", "role_id", name=op.f("pk_person_roles")),
    )
    op.create_index("ix_person_roles_role_id", "person_roles", ["role_id"])

    op.create_table(
        "access_verdicts",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=True),
        sa.Column("action_type", sa.Text(), nullable=False),
        sa.Column("case_kind", sa.Text(), nullable=False),
        sa.Column("verdict", sa.Text(), nullable=False),
        sa.Column("doubt", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("fallback", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("confirmation_id", sa.Uuid(), nullable=True),
        sa.Column("outcome", sa.Text(), nullable=True),
        sa.Column("outcome_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "verdict IN ('do', 'ask', 'do_not')", name=op.f("ck_access_verdicts_verdict_values")
        ),
        sa.CheckConstraint(
            "doubt IN ('thing', 'who')", name=op.f("ck_access_verdicts_doubt_values")
        ),
        sa.CheckConstraint(
            "case_kind IN ('act', 'reply', 'weigh', 'opening')",
            name=op.f("ck_access_verdicts_case_values"),
        ),
        sa.CheckConstraint(
            "char_length(action_type) BETWEEN 1 AND 100",
            name=op.f("ck_access_verdicts_action_type_length"),
        ),
        sa.CheckConstraint(
            "char_length(reason) <= 300", name=op.f("ck_access_verdicts_reason_length")
        ),
        sa.CheckConstraint(
            "outcome IN ('undone', 'corrected', 'nothing')",
            name=op.f("ck_access_verdicts_outcome_values"),
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["persons.id"],
            name=op.f("fk_access_verdicts_person_id_persons"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["confirmation_id"],
            ["confirmations.id"],
            name=op.f("fk_access_verdicts_confirmation_id_confirmations"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_access_verdicts")),
    )
    op.create_index("ix_access_verdicts_at", "access_verdicts", ["at"])

    # Each person who is not the owner holds the starting role of their kind, and their made role.
    for kind, ident in _STARTING.items():
        op.execute(
            sa.text(
                "INSERT INTO person_roles (person_id, role_id, given_by)"
                " SELECT id, CAST(:role AS uuid), 'domo' FROM persons WHERE role = :kind"
            ).bindparams(role=ident, kind=kind)
        )
    op.execute(
        "INSERT INTO person_roles (person_id, role_id, given_by)"
        " SELECT id, made_role_id, 'domo' FROM persons WHERE made_role_id IS NOT NULL"
        " ON CONFLICT DO NOTHING"
    )


def downgrade() -> None:
    op.drop_table("access_verdicts")
    op.drop_table("person_roles")
    op.drop_table("access_locks")
    op.drop_table("access_grants")
    op.execute("DELETE FROM roles WHERE starting")
    op.drop_constraint(op.f("ck_roles_name_free"), "roles", type_="check")
    op.create_check_constraint(
        op.f("ck_roles_name_free"), "roles", "name_key NOT IN ('owner', 'adult', 'child', 'guest')"
    )
    op.drop_column("roles", "starting")
    op.drop_constraint(op.f("ck_things_harms_or_opens_values"), "things", type_="check")
    op.drop_column("things", "harms_or_opens")
    op.drop_column("things", "by_hand")
    op.drop_constraint(op.f("fk_places_owner_person_id_persons"), "places", type_="foreignkey")
    op.drop_column("places", "owner_person_id")
    for table in ("places", "things"):
        op.drop_constraint(op.f(f"ck_{table}_pinned_is_an_array"), table, type_="check")
        op.alter_column(table, "pinned", new_column_name="locked")
        op.create_check_constraint(
            op.f(f"ck_{table}_locked_is_an_array"), table, "jsonb_typeof(locked) = 'array'"
        )
