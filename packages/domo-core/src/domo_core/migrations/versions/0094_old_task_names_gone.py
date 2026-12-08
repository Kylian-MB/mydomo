"""The two task names of the old access readers leave ``model_calls``.

``intent`` and ``rights_writer`` named calls of the readers step 3 removed (the one judge reads
what they read). The calls counted under them are counted as the judge's from now on, and the
constraint of ``model_calls.task`` no longer accepts them. Going back down accepts them again;
the calls stay the judge's (the assistant is not installed anywhere yet: this is for a
development database).

Revision ID: 0094
Revises: 0093
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0094"
down_revision: str | None = "0093"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_WITH_OLD = (
    "('conversation', 'judge', 'intent', 'rights_writer', 'key_check', 'upkeep', "
    "'writing', 'checking', 'arrival', 'memory', 'toolmaking', 'tool_review', "
    "'hear', 'say', 'voice_print', 'attention', 'heard_sorting', 'done_check')"
)
_WITHOUT_OLD = _WITH_OLD.replace("'intent', 'rights_writer', ", "")


def _set_tasks(tasks: str) -> None:
    op.drop_constraint(op.f("ck_model_calls_task_values"), "model_calls", type_="check")
    op.create_check_constraint(
        op.f("ck_model_calls_task_values"), "model_calls", f"task IN {tasks}"
    )


def upgrade() -> None:
    op.execute(
        sa.text("UPDATE model_calls SET task = 'judge' WHERE task IN ('intent', 'rights_writer')")
    )
    _set_tasks(_WITHOUT_OLD)


def downgrade() -> None:
    _set_tasks(_WITH_OLD)
