"""Added-project flag on leads.

Admin-created projects (Add Project) are stored as Converted leads so they
appear in Project List, but are flagged ``is_added_project`` so every
lead-based view, count and report can exclude them. Existing rows default to
false, so no backfill is needed.

Revision ID: p4b5c6d7e8f9
Revises: p3b4c5d6e7f8
"""
import sqlalchemy as sa
from alembic import op

revision = "p4b5c6d7e8f9"
down_revision = "p3b4c5d6e7f8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "leads",
        sa.Column("is_added_project", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index("ix_leads_is_added_project", "leads", ["is_added_project"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_leads_is_added_project", table_name="leads")
    op.drop_column("leads", "is_added_project")
