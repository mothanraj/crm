"""Make leads.enquiry_number nullable (admin-added projects may have none).

Revision ID: p9a0b1c2d3e4
Revises: p8b9c0d1e2f3
"""
import sqlalchemy as sa
from alembic import op

revision = "p9a0b1c2d3e4"
down_revision = "p8b9c0d1e2f3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("leads", "enquiry_number", existing_type=sa.Text(), nullable=True)


def downgrade() -> None:
    # Backfill a unique placeholder for rows without an enquiry number so the
    # NOT NULL + UNIQUE constraint can be restored.
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "UPDATE leads SET enquiry_number = 'ENQ-NONE-' || id::text "
            "WHERE enquiry_number IS NULL"
        )
    )
    op.alter_column("leads", "enquiry_number", existing_type=sa.Text(), nullable=False)
