"""Area column on leads (Project List location pickers).

The Area picker follows State and District in the Add Project dialog and
project card location editor. It defaults to "" so existing projects keep
their current address/state/district until edited.

Revision ID: p13a2b3c4d5e6
Revises: p12a2b3c4d5e6
"""
import sqlalchemy as sa
from alembic import op

revision = "p13a2b3c4d5e6"
down_revision = "p12a2b3c4d5e6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "leads",
        sa.Column("area", sa.Text(), nullable=False, server_default=""),
    )


def downgrade() -> None:
    op.drop_column("leads", "area")
