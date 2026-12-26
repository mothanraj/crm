"""Single free-text contact-person column on leads.

Replaces the three contact_person_name/phone/email columns from
p2a3b4c5d6e7 with one free-text ``contact_person`` column: any existing
typed values are preserved by joining the non-empty parts with newlines
before the old columns are dropped.

Revision ID: p3b4c5d6e7f8
Revises: p2a3b4c5d6e7
"""
import sqlalchemy as sa
from alembic import op

revision = "p3b4c5d6e7f8"
down_revision = "p2a3b4c5d6e7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "leads",
        sa.Column("contact_person", sa.Text(), nullable=False, server_default=""),
    )
    op.execute(
        """
        UPDATE leads
        SET contact_person = concat_ws(
            chr(10),
            nullif(contact_person_name, ''),
            nullif(contact_person_phone, ''),
            nullif(contact_person_email, '')
        )
        WHERE coalesce(contact_person_name, '') <> ''
           OR coalesce(contact_person_phone, '') <> ''
           OR coalesce(contact_person_email, '') <> ''
        """
    )
    for col in ("contact_person_email", "contact_person_phone", "contact_person_name"):
        op.drop_column("leads", col)


def downgrade() -> None:
    for col in ("contact_person_name", "contact_person_phone", "contact_person_email"):
        op.add_column(
            "leads",
            sa.Column(col, sa.Text(), nullable=False, server_default=""),
        )
    op.drop_column("leads", "contact_person")
