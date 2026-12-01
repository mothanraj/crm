"""Enable RLS on employee diary tables added after the original RLS migration.

Revision ID: i2a3b4c5d6f7
Revises: h1a2b3c4d5e6
"""
from alembic import op

revision = "i2a3b4c5d6f7"
down_revision = "h1a2b3c4d5e6"
branch_labels = None
depends_on = None

TABLES = ("daily_remarks", "daily_tile_overrides")


def upgrade() -> None:
    for table in TABLES:
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
    # Supabase roles don't exist on a plain Postgres install, so revoke only
    # where present. No policies are created: the backend uses service-role
    # credentials and authorises in application code.
    op.execute(
        """
        DO $$ DECLARE r RECORD; BEGIN
          FOR r IN SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated') LOOP
            EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA public FROM %I', r.rolname);
          END LOOP;
        END $$;
        """
    )


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"ALTER TABLE public.{table} DISABLE ROW LEVEL SECURITY")
