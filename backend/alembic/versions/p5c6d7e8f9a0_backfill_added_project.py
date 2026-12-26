"""Backfill is_added_project for projects created before the flag existed.

Admin Add Project has always recorded ``lead_status_history.reason =
'admin add converted project'``; use that marker to flag those older rows so
their Project List cards show "Added project" instead of "View lead".

Revision ID: p5c6d7e8f9a0
Revises: p4b5c6d7e8f9
"""
from alembic import op

revision = "p5c6d7e8f9a0"
down_revision = "p4b5c6d7e8f9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE leads
        SET is_added_project = true
        WHERE id IN (
            SELECT lead_id FROM lead_status_history
            WHERE reason = 'admin add converted project'
        )
        """
    )


def downgrade() -> None:
    # No rollback: the backfilled rows are genuinely admin-added projects.
    pass
