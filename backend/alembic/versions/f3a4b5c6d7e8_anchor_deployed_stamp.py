"""Anchor the deployed DB stamp f3a4b5c6d7e8 in this repo's migration chain.

Revision ID: f3a4b5c6d7e8
Revises: j3a4b5c6d7e8

Deployed databases are stamped at f3a4b5c6d7e8 (one character off the
preceding j3a4b5c6d7e8), which this codebase did not contain — so
``alembic upgrade`` failed with "Can't locate revision". The revision it
represents in those databases created a pre-existing, unrelated
``quotation_templates`` (name/config/is_default) table, which is not part
of this codebase. This is therefore a no-op anchor: fresh databases pass
straight through, deployed ones can upgrade onward to create the
employee quotation templates table (a9b8c7d6e5f4).
"""

revision = "f3a4b5c6d7e8"
down_revision = "j3a4b5c6d7e8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
