"""Backfill the 1-year AMC term for projects already Completed at p11.

p11 added ``amc_status`` with a ``NOT_UNDER_AMC`` server default and only
converted rows whose old ``project_status`` was UNDER_AMC / NOT_UNDER_AMC.
Projects that were already plain COMPLETED kept that default with no end
date, so they wrongly read "Not under AMC" even though completing a
project is meant to start a 1-year Under AMC term.

This backfill gives those rows their term: Completed + NOT_UNDER_AMC +
no end date becomes UNDER_AMC ending one year after ``updated_at`` (the
last-recorded completion proxy; there is no completion timestamp). A row
completed more than a year ago gets a past end date and therefore still
reads "Not under AMC" through the effective-status check. Manual AMC
changes made by an admin afterwards are untouched — this runs once.

Revision ID: p12a2b3c4d5e6
Revises: p11a2b3c4d5e6
"""
from datetime import date
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "p12a2b3c4d5e6"
down_revision = "p11a2b3c4d5e6"
branch_labels = None
depends_on = None

IST = ZoneInfo("Asia/Kolkata")


def _plus_one_year(d: date) -> date:
    try:
        return d.replace(year=d.year + 1)
    except ValueError:  # 29 Feb -> 28 Feb next year
        return d.replace(year=d.year + 1, day=28)


def _completed_on(updated_at) -> date:
    if getattr(updated_at, "tzinfo", None) is not None:
        return updated_at.astimezone(IST).date()
    return updated_at.date()


def upgrade() -> None:
    bind = op.get_bind()
    leads = sa.table(
        "leads",
        sa.column("id", UUID(as_uuid=True)),
        sa.column("project_status", sa.Text()),
        sa.column("amc_status", sa.Text()),
        sa.column("amc_end_date", sa.Date()),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    rows = bind.execute(
        sa.select(leads.c.id, leads.c.updated_at).where(
            leads.c.project_status == "COMPLETED",
            leads.c.amc_status == "NOT_UNDER_AMC",
            leads.c.amc_end_date.is_(None),
        )
    ).fetchall()
    for lead_id, updated_at in rows:
        if updated_at is None:
            continue
        bind.execute(
            sa.update(leads)
            .where(leads.c.id == lead_id)
            .values(
                amc_status="UNDER_AMC",
                amc_end_date=_plus_one_year(_completed_on(updated_at)),
            )
        )


def downgrade() -> None:
    # No rollback: at this point a Completed row stamped NOT_UNDER_AMC with
    # no end date cannot be told apart from one an admin deliberately set
    # that way, and stripping legitimately-started AMC terms would be worse.
    pass
