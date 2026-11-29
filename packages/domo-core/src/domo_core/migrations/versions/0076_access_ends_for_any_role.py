"""An invitation for any role may carry the days after which the access it gives ends.

``invitations.guest_days`` was a guest's stay only (``ck_invitations_guest_days_only_for_guests``).
For someone who is not a guest it now says when their access ends, their role unchanged, as
``household_change_role`` already lets it be set once they are here. Alembic logs only the first
paragraph of this docstring when it runs the step.

Going back down cancels the invitations that still wait with days for someone who is not a guest,
empties those days on every invitation (the rows that were used or ended keep their history
otherwise), and puts the old check back.

Revision ID: 0076
Revises: 0075
Create Date: 2026-11-28
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0076"
down_revision: str | None = "0075"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(
        op.f("ck_invitations_guest_days_only_for_guests"), "invitations", type_="check"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE invitations SET cancelled_at = now() WHERE guest_days IS NOT NULL "
        "AND role <> 'guest' AND accepted_at IS NULL AND cancelled_at IS NULL"
    )
    op.execute("UPDATE invitations SET guest_days = NULL WHERE role <> 'guest'")
    op.create_check_constraint(
        op.f("ck_invitations_guest_days_only_for_guests"),
        "invitations",
        "guest_days IS NULL OR role = 'guest'",
    )
