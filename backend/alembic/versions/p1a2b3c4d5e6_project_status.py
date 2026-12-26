"""Project status on leads (Project List: ONGOING / COMPLETED).

Converted leads are surfaced as projects in the admin Project List; each
carries this status, defaulting to ONGOING so existing converted leads need
no backfill beyond the server default.

Revision ID: p1a2b3c4d5e6
Revises: c4e6a8b0d2f1
"""
import sqlalchemy as sa
from alembic import op

revision = "p1a2b3c4d5e6"
down_revision = "c4e6a8b0d2f1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "leads",
        sa.Column("project_status", sa.Text(), nullable=False, server_default="ONGOING"),
    )
    op.create_check_constraint(
        "ck_leads_project_status",
        "leads",
        "project_status IN ('ONGOING', 'COMPLETED')",
    )
    op.create_index("ix_leads_project_status", "leads", ["project_status"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_leads_project_status", table_name="leads")
    op.drop_constraint("ck_leads_project_status", "leads", type_="check")
    op.drop_column("leads", "project_status")
