"""Address/state/district columns on leads (Project List only).

The Project List location pickers store a free-text address plus the
state and district chosen from searchable dropdowns. All three default
to "" so existing projects start blank and keep showing their legacy
city/location text until edited.

Revision ID: p10a1b2c3d4e5
Revises: p9a0b1c2d3e4
"""
import sqlalchemy as sa
from alembic import op

revision = "p10a1b2c3d4e5"
down_revision = "p9a0b1c2d3e4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for col in ("address", "state", "district"):
        op.add_column(
            "leads",
            sa.Column(col, sa.Text(), nullable=False, server_default=""),
        )


def downgrade() -> None:
    for col in ("district", "state", "address"):
        op.drop_column("leads", col)
