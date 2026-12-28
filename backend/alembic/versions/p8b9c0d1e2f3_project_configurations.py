"""Project configurations on leads (Project List: JSON array of strings).

Revision ID: p8b9c0d1e2f3
Revises: p6a7b8c9d0e1
"""
import sqlalchemy as sa
from alembic import op

revision = "p8b9c0d1e2f3"
down_revision = "p6a7b8c9d0e1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "leads",
        sa.Column("configurations", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("leads", "configurations")
