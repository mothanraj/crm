"""Add indexes for documented hot query paths that had no matching index.

Revision ID: j3a4b5c6d7e8
Revises: i2a3b4c5d6f7
"""
from alembic import op

revision = "j3a4b5c6d7e8"
down_revision = "i2a3b4c5d6f7"
branch_labels = None
depends_on = None

INDEXES = {
    "ix_leads_status_id": "CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON leads (status_id)",
    "ix_leads_source_id": "CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON leads (source_id)",
    "ix_leads_product_id": "CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON leads (product_id)",
    "ix_leads_sla_state_deadline": "CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON leads (sla_state, sla_deadline)",
    "ix_leads_next_followup_at": "CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON leads (next_followup_at)",
    "ix_lead_assignments_emp_current": "CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON lead_assignments (employee_id, is_current)",
    "ix_lead_activities_type_at": "CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON lead_activities (activity_type, activity_at)",
    "ix_notifications_user_unread": "CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON notifications (user_id, is_read, created_at DESC)",
    "ix_lead_status_history_lead_changed": "CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON lead_status_history (lead_id, changed_at)",
}


def upgrade() -> None:
    # CONCURRENTLY must run outside a transaction so writes are not blocked.
    with op.get_context().autocommit_block():
        for name, template in INDEXES.items():
            op.execute(template.format(name=name))


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name in INDEXES:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
