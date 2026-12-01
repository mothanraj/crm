"""Merge the two open Alembic heads.

Revision ID: h1a2b3c4d5e6
Revises: e2f3a4b5c6d7, g8b9c0d1e2f3
"""
from alembic import op  # noqa: F401

revision = "h1a2b3c4d5e6"
down_revision = ("e2f3a4b5c6d7", "g8b9c0d1e2f3")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
