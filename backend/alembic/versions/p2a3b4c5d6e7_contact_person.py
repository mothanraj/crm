"""Contact-person columns on leads (Project List).

The Project List shows a Contact Person column whose name/phone/email are
typed by the admin per converted lead. All three default to "" so existing
projects start blank.

Revision ID: p2a3b4c5d6e7
Revises: p1a2b3c4d5e6
"""
import sqlalchemy as sa
from alembic import op

revision = "p2a3b4c5d6e7"
down_revision = "p1a2b3c4d5e6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for col in ("contact_person_name", "contact_person_phone", "contact_person_email"):
        op.add_column(
            "leads",
            sa.Column(col, sa.Text(), nullable=False, server_default=""),
        )


def downgrade() -> None:
    for col in ("contact_person_email", "contact_person_phone", "contact_person_name"):
        op.drop_column("leads", col)
