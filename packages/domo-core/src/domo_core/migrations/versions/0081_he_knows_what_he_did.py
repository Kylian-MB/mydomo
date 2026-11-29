"""What an action was on and what it gave is kept with it; one task and two kinds more.

``message_actions`` gains ``seen`` (what the call was on and what it gave, reduced to short
values and bounded: ``conversation.seen``), empty for every row there was: no data is migrated,
an old row is read as it always was. ``model_calls.task`` takes ``done_check`` (the small
model's one question about an answer) and ``went_wrong.kind`` takes ``corrected_by_them`` and
``said_done_nothing_done``. Going back down drops the column and the rows of the new values (the
assistant is not installed anywhere yet: this is for a development database).

Revision ID: 0081
Revises: 0075
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0081"
# The head of this tree. The revisions 0076 to 0080 come to main from another branch first:
# when main is taken into this branch, this is re-pointed to "0080".
down_revision: str | None = "0075"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_TASKS = (
    "('conversation', 'judge', 'intent', 'rights_writer', 'key_check', 'upkeep', "
    "'writing', 'checking', 'arrival', 'memory', 'toolmaking', 'tool_review', "
    "'hear', 'say', 'voice_print', 'attention', 'heard_sorting')"
)
# Merged with the task kinds other branches added (none up to 0075): never drop one.
_NEW_TASKS = _OLD_TASKS[:-1] + ", 'done_check')"

_OLD_KINDS = (
    "('refused', 'expired', 'judge_refused', 'warning_declined', 'undone', 'complaint', "
    "'wrong_verdict', 'asked_for_nothing', 'failed', 'build_abandoned', 'launch_refused')"
)
_NEW_KINDS = _OLD_KINDS[:-1] + ", 'corrected_by_them', 'said_done_nothing_done')"


def _set_tasks(tasks: str) -> None:
    op.drop_constraint(op.f("ck_model_calls_task_values"), "model_calls", type_="check")
    op.create_check_constraint(
        op.f("ck_model_calls_task_values"), "model_calls", f"task IN {tasks}"
    )


def _set_kinds(kinds: str) -> None:
    op.drop_constraint(op.f("ck_went_wrong_kind_values"), "went_wrong", type_="check")
    op.create_check_constraint(op.f("ck_went_wrong_kind_values"), "went_wrong", f"kind IN {kinds}")


def upgrade() -> None:
    op.add_column(
        "message_actions",
        sa.Column("seen", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.create_check_constraint(
        op.f("ck_message_actions_seen_length"),
        "message_actions",
        "seen IS NULL OR char_length(seen::text) <= 1000",
    )
    _set_tasks(_NEW_TASKS)
    _set_kinds(_NEW_KINDS)


def downgrade() -> None:
    # Only the values this revision added, by name: what another branch added is kept.
    op.execute(
        "DELETE FROM went_wrong WHERE kind IN ('corrected_by_them', 'said_done_nothing_done')"
    )
    _set_kinds(_OLD_KINDS)
    op.execute("DELETE FROM model_calls WHERE task IN ('done_check')")
    _set_tasks(_OLD_TASKS)
    op.drop_constraint(op.f("ck_message_actions_seen_length"), "message_actions", type_="check")
    op.drop_column("message_actions", "seen")
