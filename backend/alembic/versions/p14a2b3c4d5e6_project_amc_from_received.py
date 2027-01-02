"""Recalculate AMC expiry from Date Received (Project List only).

The automatic Under AMC term used to end 1 year after the project was
marked Completed (or after ``updated_at`` for the rows p12 backfilled).
It now ends 1 year after the project's Date Received (``enquiry_date``),
falling back to the ``updated_at`` date — the last-recorded completion
proxy — when no Date Received is recorded.

Every currently Completed project is restamped ``UNDER_AMC`` with that
end date, overwriting any manually picked expiry; manual edits made
afterwards are untouched (this runs once). A row whose computed end date
is already past still reads "Not under AMC" through the effective-status
check. OnGoing / On Hold rows are untouched.

Revision ID: p14a2b3c4d5e6
Revises: p13a2b3c4d5e6
"""
from datetime import date
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "p14a2b3c4d5e6"
down_revision = "p13a2b3c4d5e6"
branch_labels = None
depends_on = None

IST = ZoneInfo("Asia/Kolkata")


def _plus_one_year(d: date) -> date:
    try:
        return d.replace(year=d.year + 1)
    except ValueError:  # 29 Feb -> 28 Feb next year
        return d.replace(year=d.year + 1, day=28)


def _as_date(value):
    """Coerce a date/datetime value to a plain date, else None."""
    if value is None:
        return None
    if hasattr(value, "tzinfo") and getattr(value, "tzinfo") is not None:
        return value.astimezone(IST).date()
    if hasattr(value, "date"):
        return value.date()
    return value


def upgrade() -> None:
    bind = op.get_bind()
    leads = sa.table(
        "leads",
        sa.column("id", UUID(as_uuid=True)),
        sa.column("project_status", sa.Text()),
        sa.column("amc_status", sa.Text()),
        sa.column("amc_end_date", sa.Date()),
        sa.column("enquiry_date", sa.Date()),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    rows = bind.execute(
        sa.select(leads.c.id, leads.c.enquiry_date, leads.c.updated_at).where(
            leads.c.project_status.in_(("COMPLETED", "UNDER_AMC", "NOT_UNDER_AMC"))
        )
    ).fetchall()
    for lead_id, enquiry_date, updated_at in rows:
        base = _as_date(enquiry_date) or _as_date(updated_at)
        if base is None:
            continue
        bind.execute(
            sa.update(leads)
            .where(leads.c.id == lead_id)
            .values(
                amc_status="UNDER_AMC",
                amc_end_date=_plus_one_year(base),
            )
        )


def downgrade() -> None:
    # No rollback: the previous end dates (completion-based / manual) cannot
    # be told apart from the restamped ones, and stripping legitimately
    # recomputed terms would be worse.
    pass
