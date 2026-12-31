"""Backfill state/district/area for converted project leads.

CRM-converted leads and older imports only carry free-text city/location/
address. This resolves them with app.services.location_resolver and fills the
structured columns *only when they are empty* — values already picked/edited
in the Project List are never overwritten.

Usage (PowerShell, from backend/):
  .\\.venv\\Scripts\\python.exe scripts\\backfill_project_locations.py --dry-run
  .\\.venv\\Scripts\\python.exe scripts\\backfill_project_locations.py
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.db.session import SessionLocal
from app.models import Lead, LeadStatus
from app.services.location_resolver import resolve_location


def backfill_locations(db, dry_run: bool = False) -> dict:
    """Fill missing state/district/area on active Converted leads.

    Returns a small stats dict. Safe to call from tests with their own session.
    """
    converted_id = (
        db.query(LeadStatus.id).filter(LeadStatus.name == "Converted").scalar()
    )
    q = db.query(Lead).filter(Lead.is_active.is_(True))
    if converted_id is not None:
        q = q.filter(Lead.status_id == converted_id)
    leads = q.all()

    stats = {"scanned": len(leads), "updated": 0, "unresolved": 0, "skipped": 0}
    unresolved_examples: list[str] = []
    for lead in leads:
        if (lead.district or "").strip():
            stats["skipped"] += 1
            continue
        loc = resolve_location(lead.city, lead.location, lead.address)
        if not loc["district"]:
            stats["unresolved"] += 1
            if len(unresolved_examples) < 15:
                unresolved_examples.append(
                    f"{lead.enquiry_number or lead.id}: city={lead.city!r} address={(lead.address or '')[:60]!r}"
                )
            continue
        stats["updated"] += 1
        if not dry_run:
            lead.state = loc["state"]
            lead.district = loc["district"]
            # Only fill area when we actually resolved one; never blank an
            # existing area (district was empty but area could be legacy text).
            if loc["area"] and not (lead.area or "").strip():
                lead.area = loc["area"]
    if not dry_run:
        db.commit()
    stats["unresolved_examples"] = unresolved_examples
    return stats


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="Report changes without writing")
    args = ap.parse_args()

    db = SessionLocal()
    try:
        stats = backfill_locations(db, dry_run=args.dry_run)
    finally:
        db.close()

    mode = "DRY RUN" if args.dry_run else "APPLIED"
    print(f"[{mode}] scanned={stats['scanned']} updated={stats['updated']} "
          f"already-filled={stats['skipped']} unresolved={stats['unresolved']}")
    for ex in stats["unresolved_examples"]:
        print("  unresolved:", ex)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
