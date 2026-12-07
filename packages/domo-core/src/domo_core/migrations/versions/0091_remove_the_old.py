"""Step 3 ends: what the old rights kept goes, and access keeps the rest.

1. Standing agreements become grants (design of step 3, part 3.8: "des clés avec un montant, un
   nombre de fois, des jours"). A grant may be on an operation of one of the assistant's tools
   (``scope_kind`` ``operation``, ``<tool id>:<operation>``): that operation's cost passes without
   a yes. Its times count in all, or per calendar day, ISO week or month (``access_grants.per``),
   on what was declared spent under it (``declared_spending.grant_id``, in place of
   ``agreement_id``). ``standing_agreements`` goes: nothing is installed anywhere (decision 0032),
   so no agreement is carried over.
2. Someone else's yes is weighed by one call of the judge, under the request's lock
   (``confirmations.service._weighed_now``): nothing is held while it is weighed any more, so the
   columns of a yes held (``confirmations.weighing_*``) go. ``weighed_out_id`` stays: the adult
   whose yes was sent to the owner still sees the request. The setting of the rights writer
   (``rights_writer.seconds``) goes with the writer.
3. The judge's verdicts may be kept for the case ``emergency`` (``access_verdicts.case_kind``).
4. The old rights go (task 9 of step 3): ``policy_rights``, its drafts, the lines of the made roles
   (``role_accesses``: a role is its bundle of grants and locks since 0089) and the roles a kind of
   the assistant's tools was open to (``action_kinds.default_roles``: access decides who may launch
   one). The setting of a voice the house was not sure of (``voice.ordinary_when_unsure``) goes
   with the barrier that read it. Nothing is converted: nothing is installed anywhere (decision
   0032). What waited under the old rules is closed as expired by its lifetime, so that nothing
   decided by them runs after: the requests that wait for a yes, the chains that run or wait for
   an arrival (their steps not run are stopped), and the launches stopped for a yes not used yet.
   The journal is left as it is.

Going back down gives the old tables and columns back, empty, and drops the grants and locks on
operations. What was closed stays closed.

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


_VIAS = "'button', 'explicit_phrase', 'phrase', 'classifier', 'change', 'proof'"
_CASES_BEFORE = "case_kind IN ('act', 'reply', 'weigh', 'opening')"
_CASES = "case_kind IN ('act', 'emergency', 'reply', 'weigh', 'opening')"
_HELD_CHECKS = (
    "weighing_held_parts_with_a_time",
    "weighing_by_with_a_time",
    "weighing_since_with_its_way",
    "weighing_via_values",
)
_HELD_COLUMNS = (
    "weighing_change",
    "weighing_means",
    "weighing_sure",
    "weighing_via",
    "weighing_since",
    "weighing_by",
)


def _cases(text: str) -> None:
    op.drop_constraint(op.f("ck_access_verdicts_case_values"), "access_verdicts", type_="check")
    op.create_check_constraint(op.f("ck_access_verdicts_case_values"), "access_verdicts", text)


def _no_yes_held() -> None:
    for name in _HELD_CHECKS:
        op.drop_constraint(op.f(f"ck_confirmations_{name}"), "confirmations", type_="check")
    for column in _HELD_COLUMNS:
        op.drop_column("confirmations", column)
    op.execute("DELETE FROM policy_settings WHERE key = 'rights_writer.seconds'")


def _yes_held_back() -> None:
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
    op.add_column("confirmations", sa.Column("weighing_sure", sa.Boolean(), nullable=True))
    op.add_column("confirmations", sa.Column("weighing_means", sa.Text(), nullable=True))
    op.add_column(
        "confirmations",
        sa.Column("weighing_change", postgresql.JSONB(none_as_null=True), nullable=True),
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
    op.create_check_constraint(
        op.f("ck_confirmations_weighing_held_parts_with_a_time"),
        "confirmations",
        "weighing_since IS NOT NULL OR (weighing_sure IS NULL AND weighing_means IS NULL "
        "AND weighing_change IS NULL)",
    )


# What the old rights were, as 0090 left them (dumped from a database at 0090): given back empty
# when going down, with the names the earlier migrations' own downgrades drop.
_OLD_TABLES = (
    """
    CREATE TABLE policy_rights_drafts (
        id uuid DEFAULT gen_random_uuid() NOT NULL,
        created_by uuid NOT NULL,
        owner_words text NOT NULL,
        content jsonb NOT NULL,
        created_at timestamp with time zone DEFAULT clock_timestamp() NOT NULL,
        applied_at timestamp with time zone,
        CONSTRAINT ck_policy_rights_drafts_owner_words_length
            CHECK (char_length(owner_words) >= 1 AND char_length(owner_words) <= 1000),
        CONSTRAINT pk_policy_rights_drafts PRIMARY KEY (id),
        CONSTRAINT fk_policy_rights_drafts_created_by_persons
            FOREIGN KEY (created_by) REFERENCES persons(id)
    )
    """,
    """
    CREATE TABLE policy_rights (
        id uuid DEFAULT gen_random_uuid() NOT NULL,
        person_id uuid,
        role text,
        action_type text NOT NULL,
        access text,
        approver text,
        limit_expression text,
        judge_question text,
        summary text NOT NULL,
        owner_words text NOT NULL,
        draft_id uuid,
        created_by uuid NOT NULL,
        created_at timestamp with time zone DEFAULT clock_timestamp() NOT NULL,
        revoked_at timestamp with time zone,
        paused_at timestamp with time zone,
        ask text,
        ask_when text,
        for_domo boolean DEFAULT false NOT NULL,
        forgotten_name text,
        CONSTRAINT ck_policy_rights_access_values CHECK (access IN ('allow', 'deny')),
        CONSTRAINT ck_policy_rights_action_type_length CHECK (char_length(action_type) <= 100),
        CONSTRAINT ck_policy_rights_approver_values
            CHECK (approver IN ('self', 'adult', 'owner')),
        CONSTRAINT ck_policy_rights_ask_values
            CHECK (ask IN ('judge', 'never', 'yes', 'explicit_yes', 'proof')),
        CONSTRAINT ck_policy_rights_ask_when_length CHECK (char_length(ask_when) <= 300),
        CONSTRAINT ck_policy_rights_ask_when_needs_judge
            CHECK (ask_when IS NULL OR NOT (ask IS DISTINCT FROM 'judge')),
        CONSTRAINT ck_policy_rights_at_most_one_subject
            CHECK (NOT (person_id IS NOT NULL AND role IS NOT NULL)
                   AND NOT (for_domo AND (person_id IS NOT NULL OR role IS NOT NULL))),
        CONSTRAINT ck_policy_rights_everyone_only_asks
            CHECK (person_id IS NOT NULL OR role IS NOT NULL OR for_domo
                   OR (access IS NULL AND approver IS NULL AND limit_expression IS NULL)),
        CONSTRAINT ck_policy_rights_forgotten_name_length
            CHECK (char_length(forgotten_name) >= 1 AND char_length(forgotten_name) <= 300),
        CONSTRAINT ck_policy_rights_judge_needs_a_limit
            CHECK (judge_question IS NULL OR limit_expression IS NOT NULL),
        CONSTRAINT ck_policy_rights_judge_question_length
            CHECK (char_length(judge_question) <= 300),
        CONSTRAINT ck_policy_rights_limit_expression_length
            CHECK (char_length(limit_expression) <= 2000),
        CONSTRAINT ck_policy_rights_owner_words_length CHECK (char_length(owner_words) <= 1000),
        CONSTRAINT ck_policy_rights_role_values
            CHECK (role IN ('owner', 'adult', 'child', 'guest')),
        CONSTRAINT ck_policy_rights_summary_length
            CHECK (char_length(summary) >= 1 AND char_length(summary) <= 300),
        CONSTRAINT pk_policy_rights PRIMARY KEY (id),
        CONSTRAINT fk_policy_rights_created_by_persons
            FOREIGN KEY (created_by) REFERENCES persons(id),
        CONSTRAINT fk_policy_rights_draft_id_policy_rights_drafts
            FOREIGN KEY (draft_id) REFERENCES policy_rights_drafts(id),
        CONSTRAINT fk_policy_rights_person_id_persons
            FOREIGN KEY (person_id) REFERENCES persons(id)
    )
    """,
    """
    CREATE UNIQUE INDEX uq_policy_rights_subject_action_type ON policy_rights
        USING btree (person_id, role, for_domo, action_type) NULLS NOT DISTINCT
        WHERE revoked_at IS NULL
    """,
    """
    CREATE TABLE role_accesses (
        role_id uuid NOT NULL,
        action_type text NOT NULL,
        access character varying NOT NULL,
        by_owner boolean DEFAULT false NOT NULL,
        limit_expression text,
        judge_question text,
        approver text,
        ask text,
        summary text,
        set_by uuid,
        CONSTRAINT ck_role_accesses_access_values
            CHECK ((access)::text IN ('allow', 'deny')),
        CONSTRAINT ck_role_accesses_action_type_length
            CHECK (char_length(action_type) >= 1 AND char_length(action_type) <= 100),
        CONSTRAINT ck_role_accesses_approver_values
            CHECK (approver IN ('self', 'adult', 'owner')),
        CONSTRAINT ck_role_accesses_ask_values CHECK (ask IN ('yes', 'explicit_yes', 'proof')),
        CONSTRAINT ck_role_accesses_judge_needs_a_limit
            CHECK (judge_question IS NULL OR limit_expression IS NOT NULL),
        CONSTRAINT ck_role_accesses_judge_question_length
            CHECK (char_length(judge_question) <= 300),
        CONSTRAINT ck_role_accesses_limit_expression_length
            CHECK (char_length(limit_expression) <= 2000),
        CONSTRAINT ck_role_accesses_more_is_the_owner_s
            CHECK (by_owner OR (limit_expression IS NULL AND approver IS NULL AND ask IS NULL)),
        CONSTRAINT ck_role_accesses_set_by_the_owner_s CHECK (set_by IS NULL OR by_owner),
        CONSTRAINT ck_role_accesses_summary_length CHECK (char_length(summary) <= 300),
        CONSTRAINT pk_role_accesses PRIMARY KEY (role_id, action_type),
        CONSTRAINT fk_role_accesses_role_id_roles
            FOREIGN KEY (role_id) REFERENCES roles(id) ON DELETE CASCADE,
        CONSTRAINT fk_role_accesses_set_by_persons FOREIGN KEY (set_by) REFERENCES persons(id)
    )
    """,
)
# What waited under the old rules: requests waiting for a yes, chains running or waiting for an
# arrival.
_WAITING = "('pending', 'executing', 'waiting_arrival')"


def _close_what_waited() -> None:
    op.execute(
        "UPDATE confirmation_steps SET status = 'stopped' WHERE status = 'planned' "
        f"AND confirmation_id IN (SELECT id FROM confirmations WHERE status IN {_WAITING})"
    )
    op.execute(
        "UPDATE confirmations SET status = 'expired', expired_by = 'lifetime' "
        f"WHERE status IN {_WAITING}"
    )
    # A launch stopped for a yes keeps nothing once its yes is used; one not used waited.
    op.execute("DELETE FROM launch_stops WHERE yes_used_at IS NULL")


def _old_rights_gone() -> None:
    op.drop_table("role_accesses")
    op.drop_table("policy_rights")
    op.drop_table("policy_rights_drafts")
    op.drop_column("action_kinds", "default_roles")
    op.execute("DELETE FROM policy_settings WHERE key = 'voice.ordinary_when_unsure'")


def _old_rights_back() -> None:
    op.add_column(
        "action_kinds",
        sa.Column(
            "default_roles",
            postgresql.JSONB(),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    for statement in _OLD_TABLES:
        op.execute(statement)


def upgrade() -> None:
    _agreements_as_grants()
    _no_yes_held()
    _cases(_CASES)
    _close_what_waited()
    _old_rights_gone()


def downgrade() -> None:
    _old_rights_back()
    op.execute("DELETE FROM access_verdicts WHERE case_kind = 'emergency'")
    _cases(_CASES_BEFORE)
    _yes_held_back()
    _agreements_back()
