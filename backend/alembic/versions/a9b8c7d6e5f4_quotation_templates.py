"""Standalone quotation templates (employee menu, separate REF series Q0...).

Revision ID: a9b8c7d6e5f4
Revises: f3a4b5c6d7e8

The table is named ``employee_quotation_templates`` because deployed DBs
already contain an unrelated ``quotation_templates`` (name/config) table.
"""
import sqlalchemy as sa
from alembic import op

revision = "a9b8c7d6e5f4"
down_revision = "f3a4b5c6d7e8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "employee_quotation_templates",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("quotation_number", sa.Text(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Text(), nullable=False),
        sa.Column("quotation_date", sa.Date(), nullable=True),
        sa.Column("employee_id", sa.UUID(), nullable=False),
        sa.Column("to_name", sa.Text(), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["employee_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("quotation_number"),
        sa.UniqueConstraint("seq"),
    )
    op.create_index(op.f("ix_employee_quotation_templates_quotation_number"), "employee_quotation_templates", ["quotation_number"], unique=False)
    op.create_index(op.f("ix_employee_quotation_templates_seq"), "employee_quotation_templates", ["seq"], unique=False)
    op.create_index(op.f("ix_employee_quotation_templates_quotation_date"), "employee_quotation_templates", ["quotation_date"], unique=False)
    op.create_index(op.f("ix_employee_quotation_templates_employee_id"), "employee_quotation_templates", ["employee_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_employee_quotation_templates_employee_id"), table_name="employee_quotation_templates")
    op.drop_index(op.f("ix_employee_quotation_templates_quotation_date"), table_name="employee_quotation_templates")
    op.drop_index(op.f("ix_employee_quotation_templates_seq"), table_name="employee_quotation_templates")
    op.drop_index(op.f("ix_employee_quotation_templates_quotation_number"), table_name="employee_quotation_templates")
    op.drop_table("employee_quotation_templates")
