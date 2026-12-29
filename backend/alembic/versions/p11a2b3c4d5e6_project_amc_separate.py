"""Separate AMC from project progress (Project List only).

Progress (``project_status``) becomes only ONGOING / COMPLETED. AMC gets
its own ``amc_status`` (UNDER_AMC / NOT_UNDER_AMC) plus ``amc_end_date``:
completing a project starts a 1-year Under AMC term. Legacy rows whose
project_status was UNDER_AMC / NOT_UNDER_AMC become COMPLETED with the
matching AMC status; legacy Under AMC rows get a term ending 1 year
from the migration date.

Revision ID: p11a2b3c4d5e6
Revises: p10a1b2c3d4e5
"""
import sqlalchemy as sa
from alembic import op

revision = "p11a2b3c4d5e6"
down_revision = "p10a1b2c3d4e5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "leads",
        sa.Column("amc_status", sa.Text(), nullable=False, server_default="NOT_UNDER_AMC"),
    )
    op.add_column("leads", sa.Column("amc_end_date", sa.Date(), nullable=True))
    op.create_index("ix_leads_amc_status", "leads", ["amc_status"], unique=False)

    bind = op.get_bind()
    bind.execute(
        sa.text(
            "UPDATE leads SET project_status = 'COMPLETED', "
            "amc_status = 'UNDER_AMC', "
            "amc_end_date = (CURRENT_DATE + INTERVAL '1 year')::date "
            "WHERE project_status = 'UNDER_AMC'"
        )
    )
    bind.execute(
        sa.text(
            "UPDATE leads SET project_status = 'COMPLETED', "
            "amc_status = 'NOT_UNDER_AMC', amc_end_date = NULL "
            "WHERE project_status = 'NOT_UNDER_AMC'"
        )
    )

    op.drop_constraint("ck_leads_project_status", "leads", type_="check")
    op.create_check_constraint(
        "ck_leads_project_status",
        "leads",
        "project_status IN ('ONGOING', 'COMPLETED')",
    )


def downgrade() -> None:
    bind = op.get_bind()
    # Fold AMC back into project_status (lossy: plain COMPLETED rows that
    # were Not under AMC become NOT_UNDER_AMC, as before p6).
    bind.execute(
        sa.text(
            "UPDATE leads SET project_status = amc_status "
            "WHERE project_status = 'COMPLETED' "
            "AND amc_status IN ('UNDER_AMC', 'NOT_UNDER_AMC')"
        )
    )
    op.drop_constraint("ck_leads_project_status", "leads", type_="check")
    op.create_check_constraint(
        "ck_leads_project_status",
        "leads",
        "project_status IN ('ONGOING', 'COMPLETED', 'UNDER_AMC', 'NOT_UNDER_AMC')",
    )
    op.drop_index("ix_leads_amc_status", table_name="leads")
    op.drop_column("leads", "amc_end_date")
    op.drop_column("leads", "amc_status")
