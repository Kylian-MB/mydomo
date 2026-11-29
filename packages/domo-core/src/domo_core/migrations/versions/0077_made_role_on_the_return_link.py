"""A return link keeps the made role someone comes back with, until they use it.

``invitations.made_role_id``: the role made for the household a return link gives once it is
used (``household.service.accept_return``), while that role still exists and its base is the
link's role: the one the bring-back named, else the one the record carries and keeps for a
return. Until then the record keeps what it carried. Empty: no made role comes back with the
link. The role's row dropped empties it. Alembic logs only the first paragraph of this docstring
when it runs the step.

Going back down puts the made role each open return link names back on the record it is for (the
record carried it from the moment the link was made, before this step), unless that role was
deleted since, then drops the column.

Revision ID: 0077
Revises: 0076
Create Date: 2026-11-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0077"
down_revision: str | None = "0076"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "invitations",
        sa.Column(
            "made_role_id",
            sa.Uuid(),
            sa.ForeignKey(
                "roles.id", name="fk_invitations_made_role_id_roles", ondelete="SET NULL"
            ),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.execute(
        "UPDATE persons SET made_role_id = invitations.made_role_id FROM invitations "
        "WHERE invitations.person_id = persons.id AND invitations.kind = 'return' "
        "AND invitations.made_role_id IS NOT NULL AND invitations.accepted_at IS NULL "
        "AND invitations.cancelled_at IS NULL AND invitations.expires_at > now() "
        "AND EXISTS (SELECT 1 FROM roles WHERE roles.id = invitations.made_role_id "
        "AND roles.deleted_at IS NULL)"
    )
    op.drop_constraint("fk_invitations_made_role_id_roles", "invitations", type_="foreignkey")
    op.drop_column("invitations", "made_role_id")
