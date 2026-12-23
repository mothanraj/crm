"""Downloaded-snapshot columns on employee quotation templates.

The admin Quotation Report reflects only the last downloaded revision, so
the download endpoint snapshots payload/ref/date here. Nullable/defaulted:
existing saved-but-never-downloaded templates stay out of the report until
downloaded once (no backfill).

Revision ID: c4e6a8b0d2f1
Revises: a9b8c7d6e5f4
"""
import sqlalchemy as sa
from alembic import op

revision = "c4e6a8b0d2f1"
down_revision = "a9b8c7d6e5f4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("employee_quotation_templates",
                  sa.Column("downloaded_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("employee_quotation_templates",
                  sa.Column("downloaded_ref", sa.Text(), nullable=False, server_default=""))
    op.add_column("employee_quotation_templates",
                  sa.Column("downloaded_payload", sa.Text(), nullable=False, server_default=""))
    op.add_column("employee_quotation_templates",
                  sa.Column("downloaded_date", sa.Date(), nullable=True))


def downgrade() -> None:
    op.drop_column("employee_quotation_templates", "downloaded_date")
    op.drop_column("employee_quotation_templates", "downloaded_payload")
    op.drop_column("employee_quotation_templates", "downloaded_ref")
    op.drop_column("employee_quotation_templates", "downloaded_at")
