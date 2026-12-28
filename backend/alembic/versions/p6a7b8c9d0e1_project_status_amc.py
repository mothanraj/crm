"""Project status: add UNDER_AMC / NOT_UNDER_AMC (AMC variants).

Revision ID: p6a7b8c9d0e1
Revises: p5c6d7e8f9a0
"""
from alembic import op

revision = "p6a7b8c9d0e1"
down_revision = "p5c6d7e8f9a0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_leads_project_status", "leads", type_="check")
    op.create_check_constraint(
        "ck_leads_project_status",
        "leads",
        "project_status IN ('ONGOING', 'COMPLETED', 'UNDER_AMC', 'NOT_UNDER_AMC')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_leads_project_status", "leads", type_="check")
    op.create_check_constraint(
        "ck_leads_project_status",
        "leads",
        "project_status IN ('ONGOING', 'COMPLETED')",
    )
