import re
from calendar import month_abbr, monthrange
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from collections import defaultdict
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse, StreamingResponse
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.deps import current_user
from app.db.session import get_db
from app.models import DailyRemark, DailyTileOverride, Lead, LeadActivity, LeadAssignment, LeadSource, LeadStatus, LeadStatusHistory, Notification, Product, Quotation, QuotationTemplate, SiteVisit, User
from app.schemas import DailyRemarkIn, DailyRemarkUpdate, DailyTileIn
from app.services.lead_service import NOT_ADDED_PROJECT
from app.services.normalize import CANONICAL_PRODUCTS, CANONICAL_SOURCES, canonical_source
from app.services.pricing import PRODUCT_PRICES, calc_lead_value, price_for_product
from app.services.ttl_cache import TTLCache, register

router = APIRouter(prefix="/api", tags=["dashboard"])
_EMPLOYEE_DASHBOARD_CACHE = register(TTLCache(ttl_seconds=60, maxsize=512))

# Status buckets used by Excel Details Report / Live Dashboard
STATUS_PROSPECT = "A - Prospect"
STATUS_FOLLOWUP = "In Followup"
STATUS_RNR = "RNR / Not reachable"
STATUS_NOT_INT = ("Not Interested", "Not Interested/Spam")
STATUS_QUOTE = "Quotation sent"
STATUS_CONVERTED = "Converted"
STATUS_PIPELINE = "A+ - Immediate"
STATUS_NEW = "New Lead"
STATUS_ASSIGNED = "Assigned"
STATUS_MEETING = "Meeting"
CUSTOMER_REVIEW_ORDER = ["A+ (Immediate)", "A (3-6 months)", "B (6-9 months)", "C (Planning Stage)"]
CUSTOMER_REVIEW_ALIASES = {
    "A+": "A+ (Immediate)",
    "A": "A (3-6 months)",
    "B (1 year)": "B (6-9 months)",
    "C (plan stage)": "C (Planning Stage)",
    "Planning Stage": "C (Planning Stage)",
}
DASHBOARD_MAPPED = {
    STATUS_FOLLOWUP, STATUS_PROSPECT, STATUS_RNR, STATUS_PIPELINE,
    "Not Interested", "Not Interested/Spam", STATUS_CONVERTED, STATUS_NEW,
    STATUS_ASSIGNED, STATUS_MEETING,
}


_XLSX_ILLEGAL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_XLSX_MAX_CELL = 32000
# Excel custom format: Indian digit grouping (lakh/crore) with the rupee sign.
_RUPEE_FORMAT = '[>=10000000]"₹"##\\,##\\,##\\,##0;[>=100000]"₹"##\\,##\\,##0;"₹"##,##0'


def _xlsx_cell(value):
    """Make arbitrary CRM text safe for openpyxl.

    Excel rejects control characters (openpyxl raises IllegalCharacterError)
    and silently drops anything past 32,767 chars, so strip and cap first.
    Numbers/dates are passed through untouched.
    """
    if not isinstance(value, str):
        return value
    text = _XLSX_ILLEGAL_CHARS.sub("", value)
    if len(text) > _XLSX_MAX_CELL:
        text = text[:_XLSX_MAX_CELL] + "... (truncated)"
    return text


def _xlsx_download(
    filename: str, headers: list[str], rows: list[list], title: str = "Report",
    column_formats: dict[int, str] | None = None,
):
    wb = Workbook()
    ws = wb.active
    ws.title = title[:31]
    ws.append([_xlsx_cell(v) for v in headers])
    for row in rows:
        ws.append([_xlsx_cell(v) for v in row])
    for col, fmt in (column_formats or {}).items():
        for (cell,) in ws.iter_rows(min_row=2, min_col=col, max_col=col):
            cell.number_format = fmt
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _parse_date(value: str | None, field: str) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError as exc:
        raise HTTPException(400, f"Invalid {field}. Use YYYY-MM-DD") from exc


def _resolve_range(
    mode: str = "custom",
    month: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    week: str | None = None,
    year: str | None = None,
) -> tuple[date | None, date | None, str]:
    mode_l = (mode or "custom").lower().strip()
    if mode_l in ("month", "month-wise", "monthly"):
        if not month:
            today = date.today()
            month = f"{today.year:04d}-{today.month:02d}"
        try:
            y, m = map(int, month.split("-")[:2])
            start = date(y, m, 1)
            end = date(y, m, monthrange(y, m)[1])
        except Exception as exc:
            raise HTTPException(400, "Invalid month. Use YYYY-MM") from exc
        return start, end, "month"
    if mode_l in ("year", "yearly", "year-wise"):
        try:
            y = int((year or month or str(date.today().year))[:4])
            start = date(y, 1, 1)
            end = date(y, 12, 31)
        except Exception as exc:
            raise HTTPException(400, "Invalid year. Use YYYY") from exc
        today = date.today()
        if end > today:
            end = today
        return start, end, "year"
    if mode_l in ("week", "weekly", "week-wise"):
        # Chosen day → 7 calendar days (start through start+6).
        start = _parse_date(week or from_date, "week") or date.today()
        end = start + timedelta(days=6)
        return start, end, "week"
    start = _parse_date(from_date, "from_date")
    end = _parse_date(to_date, "to_date")
    today = date.today()
    if end and end > today:
        end = today
    if start and start > today:
        start = today
    if start and end and start > end:
        raise HTTPException(400, "from_date must be on or before to_date")
    return start, end, "custom"


def _is_employee(u: User | None) -> bool:
    return bool(u is not None and u.role is not None and u.role.name == "EMPLOYEE")


def _require_reports(u: User) -> None:
    if not u.role or u.role.name != "ADMIN":
        raise HTTPException(403, "Reports require an admin role")


def _parse_uuid(value: str | None, field: str) -> UUID | None:
    if not value:
        return None
    try:
        return UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        raise HTTPException(400, f"Invalid {field} filter")


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


SLA_FILTERS = ("PENDING", "OVERDUE", "COMPLETED", "NOT_INTERESTED")


def _detailed_lead_filters(
    search: str = "",
    status: str = "",
    source: str = "",
    employee: str = "",
    customer_review: str = "",
    sla: str = "",
    starred: str = "",
    sort: str = "",
) -> dict:
    """Lead-page filters shared by the Detailed Lead Report table, Excel and PDF."""
    sla = (sla or "").strip()
    if sla and sla not in SLA_FILTERS:
        raise HTTPException(400, "Invalid sla filter")
    return {
        "search": (search or "").strip(),
        "status": _parse_uuid(status, "status"),
        "source": _parse_uuid(source, "source"),
        "employee": _parse_uuid(employee, "employee"),
        "customer_review": (customer_review or "").strip(),
        "sla": sla,
        "starred": (starred or "").strip().lower() in ("1", "true", "yes"),
        "sort": (sort or "").strip(),
    }


def _emp_clauses(u: User | None):
    return [Lead.primary_employee_id == u.id] if _is_employee(u) else []


def _date_filter(start: date | None, end: date | None, u: User | None = None):
    clauses = [Lead.is_active.is_(True), NOT_ADDED_PROJECT, *_emp_clauses(u)]
    if start:
        clauses.append(Lead.enquiry_date >= start)
    if end:
        clauses.append(Lead.enquiry_date <= end)
    return and_(*clauses)


def _norm_progress_bucket(name: str | None) -> str | None:
    """Map a status/outcome name to a report progress column key."""
    if not name:
        return None
    n = str(name).strip()
    if n == STATUS_FOLLOWUP:
        return "in_followup"
    if n == STATUS_MEETING:
        return "meeting"
    if n == "Site Visit":
        return "site_visit"
    if n == STATUS_QUOTE:
        return "quote_sent"
    if n == STATUS_CONVERTED:
        return "converted"
    if n in STATUS_NOT_INT:
        return "not_interested"
    return None


def _empty_progress_counts() -> dict:
    return {
        "total": 0,
        "in_followup": 0,
        "meeting": 0,
        "site_visit": 0,
        "quote_sent": 0,
        "converted": 0,
        "not_interested": 0,
    }


def _normalize_history_category(raw: str | None) -> str | None:
    label = (raw or "").strip()
    if not label:
        return None
    label = CUSTOMER_REVIEW_ALIASES.get(label, label)
    if label in CUSTOMER_REVIEW_ORDER:
        return label
    return None


def _dashboard_history_payload(
    db: Session, start: date | None, end: date | None, mode: str,
) -> dict:
    """Dashboard-style report counting every work-progress activity in the period.

    The month/year selects the period. Progress tiles count each Work Progress
    activity in that period across all leads (a lead's multiple activities each
    count, like the employee Daily Report). Total Leads counts distinct leads
    that had activity in the period; Pending / Converted are lead counts.
    """
    activity_day = func.date(func.timezone("Asia/Kolkata", LeadActivity.activity_at))
    act_filters = [
        Lead.is_active.is_(True), NOT_ADDED_PROJECT,
        LeadActivity.activity_type == "Work Progress",
    ]
    if start:
        act_filters.append(activity_day >= start)
    if end:
        act_filters.append(activity_day <= end)

    act_rows = (
        db.query(
            LeadActivity.lead_id,
            LeadActivity.outcome,
            LeadActivity.customer_review,
            Lead.lead_value,
            Lead.quantity_num,
            Lead.quotation_value,
            LeadSource.name,
            Product.name,
            LeadStatus.name,
        )
        .join(Lead, Lead.id == LeadActivity.lead_id)
        .outerjoin(LeadSource, Lead.source_id == LeadSource.id)
        .outerjoin(Product, Lead.product_id == Product.id)
        .outerjoin(LeadStatus, Lead.status_id == LeadStatus.id)
        .filter(*act_filters)
        .all()
    )

    progress_keys = ("in_followup", "meeting", "site_visit", "quote_sent", "converted", "not_interested")
    progress_tiles = {k: 0 for k in progress_keys}
    lead_ids: set = set()

    # Quotation Sent in this report follows the quotation report's source of
    # truth: saved quotation forms.  Use the quotation date, not the lead
    # enquiry date or employee work-progress events.
    quote_history_q = (
        db.query(func.count(func.distinct(Quotation.lead_id)))
        .join(Lead, Lead.id == Quotation.lead_id)
        .filter(
            Lead.is_active.is_(True), NOT_ADDED_PROJECT,
            Quotation.quotation_date.isnot(None),
        )
    )
    if start:
        quote_history_q = quote_history_q.filter(Quotation.quotation_date >= start)
    if end:
        quote_history_q = quote_history_q.filter(Quotation.quotation_date <= end)
    quote_history_count = _as_rupee(quote_history_q.scalar())

    progress_tiles = {
        "in_followup": 0,
        "meeting": 0,
        "site_visit": 0,
        "quote_sent": 0,
        "converted": 0,
        "not_interested": 0,
    }
    total_lead_value = 0.0
    total_quotation_value = 0.0
    total_cars = 0.0
    assigned_count = 0
    converted_ids: set = set()
    converted_lead_value = 0.0

    by_source: dict[str, dict] = {name: _empty_progress_counts() for name in CANONICAL_SOURCES}
    by_product: dict[str, dict] = {name: _empty_progress_counts() for name in CANONICAL_PRODUCTS}
    by_category: dict[str, dict] = {name: _empty_progress_counts() for name in CUSTOMER_REVIEW_ORDER}
    category_leads: dict[str, set] = {name: set() for name in CUSTOMER_REVIEW_ORDER}
    lead_values: dict = {}
    lead_cars: dict = {}
    lead_quotes: dict = {}
    current_status: dict = {}
    converted_ids: set = set()
    category_leads: dict[str, set] = {name: set() for name in CUSTOMER_REVIEW_ORDER}
    category_progress: dict[str, dict] = {name: {k: 0 for k in progress_keys} for name in CUSTOMER_REVIEW_ORDER}
    src_leads: dict[str, set] = {name: set() for name in CANONICAL_SOURCES}
    prod_leads: dict[str, set] = {name: set() for name in CANONICAL_PRODUCTS}
    src_progress: dict[str, dict] = {}
    prod_progress: dict[str, dict] = {}

    for lid, outcome, review, lead_value, cars, quote_val, src_name, prod_name, st_name in act_rows:
        key = _norm_progress_bucket(outcome)
        cat = _normalize_history_category(review)
        lead_ids.add(lid)
        current_status[lid] = st_name
        if lid not in lead_values:
            lead_values[lid] = _as_rupee(lead_value)
            lead_cars[lid] = cars or 0
            lead_quotes[lid] = quote_val
        if key:
            progress_tiles[key] += 1
            if cat:
                category_progress[cat][key] += 1
            if key == "converted":
                converted_ids.add(lid)
        src = canonical_source(src_name)
        prod = prod_name or "Unmapped"
        src_leads.setdefault(src, set()).add(lid)
        prod_leads.setdefault(prod, set()).add(lid)
        if key:
            src_progress.setdefault(src, {k: 0 for k in progress_keys})[key] += 1
            prod_progress.setdefault(prod, {k: 0 for k in progress_keys})[key] += 1
        if cat:
            category_leads[cat].add(lid)

    pending_ids = {lid for lid, st in current_status.items() if st == STATUS_ASSIGNED}
    for lid, st in current_status.items():
        if st == STATUS_CONVERTED:
            converted_ids.add(lid)

    total_lead_value = sum(lead_values.values())
    total_quotation_value = sum(float(v or 0) for v in lead_quotes.values())
    total_cars = sum(lead_cars.values())
    converted_rows = [(lid, lead_values.get(lid), lead_quotes.get(lid)) for lid in converted_ids]
    converted_lead_value = sum(_converted_amounts(db, converted_rows).values())

    def _rows_and_totals(ordered, label_key, lead_sets, progress_maps, value_fn):
        rows = []
        totals = {**_empty_progress_counts(), "lead_value": 0}
        names = list(ordered) + sorted(k for k in lead_sets if k not in ordered)
        for name in names:
            leads = lead_sets.get(name, set())
            prog = progress_maps.get(name, {})
            row = {
                label_key: name,
                **{k: int(prog.get(k, 0) or 0) for k in progress_keys},
                "total": len(leads),
                "lead_value": value_fn(leads),
            }
            rows.append(row)
            for k in totals:
                totals[k] += row[k]
        return rows, totals

    source_rows, source_totals = _rows_and_totals(
        CANONICAL_SOURCES, "source", src_leads, src_progress,
        lambda leads: sum(lead_values.get(lid, 0) for lid in leads),
    )
    product_rows, product_totals = _rows_and_totals(
        CANONICAL_PRODUCTS, "product", prod_leads, prod_progress,
        lambda leads: sum(lead_values.get(lid, 0) for lid in leads),
    )

    cat_names = list(CUSTOMER_REVIEW_ORDER)
    if category_leads.get("Uncategorized"):
        cat_names.append("Uncategorized")
    cat_names += sorted(k for k in category_leads if k not in cat_names)
    cat_rows = []
    cat_totals = {**_empty_progress_counts(), "lead_value": 0}
    for cat in cat_names:
        leads = category_leads.get(cat, set())
        row = {
            "category": cat,
            "total": len(leads),
            **{k: int(category_progress[cat].get(k, 0) or 0) for k in progress_keys},
            "lead_value": sum(lead_values.get(lid, 0) for lid in leads),
        }
        cat_rows.append(row)
        for k in cat_totals:
            cat_totals[k] += row[k]

    # Compatibility aliases: both sides of the merge's tile expressions are
    # kept; these point the incoming expressions at the same populations as
    # the rewritten activity-based implementation.
    rows_q = list(lead_ids)
    assigned_count = len(pending_ids)

    return {
        "mode": mode,
        "effective_from": start.isoformat() if start else None,
        "effective_to": end.isoformat() if end else None,
        "tiles": {
            "total_leads": len(lead_ids),
            "pending": len(pending_ids),
            "in_followup": progress_tiles["in_followup"],
            "meeting": progress_tiles["meeting"],
            "site_visit": progress_tiles["site_visit"],
            "quote_sent": progress_tiles["quote_sent"],
            "total_leads": len(rows_q),
            "pending": assigned_count,
            "in_followup": int(progress_tiles["in_followup"]),
            "meeting": int(progress_tiles["meeting"]),
            "site_visit": int(progress_tiles["site_visit"]),
            "quote_sent": quote_history_count,
            "converted": len(converted_ids),
            "not_interested": progress_tiles["not_interested"],
            "total_cars": int(round(total_cars)),
            "total_lead_value": round(total_lead_value),
            "total_quotation_value": round(total_quotation_value),
            "converted_lead_value": round(converted_lead_value),
        },
        "by_source": {"rows": source_rows, "totals": source_totals},
        "by_product": {"rows": product_rows, "totals": product_totals},
        "by_category": {"rows": cat_rows, "totals": cat_totals},
    }


def _kpis(db: Session, u: User | None = None):
    emp = _emp_clauses(u)
    is_emp = _is_employee(u)
    total = db.query(Lead).filter(Lead.is_active.is_(True), NOT_ADDED_PROJECT, *emp).count()
    by_status = dict(db.query(LeadStatus.name, func.count(Lead.id)).join(
        Lead, Lead.status_id == LeadStatus.id).filter(Lead.is_active.is_(True), NOT_ADDED_PROJECT, *emp).group_by(LeadStatus.name).all())
    new_lead = by_status.get(STATUS_NEW, 0)
    overdue = db.query(Lead).filter(Lead.sla_state == "OVERDUE", Lead.is_active.is_(True), NOT_ADDED_PROJECT, *emp).count()
    needs_first_contact = db.query(Lead).filter(
        Lead.is_active.is_(True), NOT_ADDED_PROJECT,
        Lead.first_contact_at.is_(None),
        Lead.primary_employee_id.isnot(None),
        *emp,
    ).count()
    contacted = db.query(Lead).filter(
        Lead.is_active.is_(True), NOT_ADDED_PROJECT, Lead.first_contact_at.isnot(None), *emp
    ).count()
    unassigned = 0 if is_emp else db.query(Lead).filter(Lead.primary_employee_id.is_(None), Lead.is_active.is_(True), NOT_ADDED_PROJECT).count()
    mapped = sum(by_status.get(s, 0) for s in DASHBOARD_MAPPED)
    latest_assignments = (
        db.query(LeadAssignment)
        .join(Lead, Lead.id == LeadAssignment.lead_id)
        .filter(LeadAssignment.is_current.is_(True), Lead.is_active.is_(True), NOT_ADDED_PROJECT, *emp)
        .order_by(LeadAssignment.assigned_at.desc())
        .limit(5)
        .all()
    )
    latest_ids = [a.lead_id for a in latest_assignments]
    latest_leads = {x.id: x for x in db.query(Lead).filter(Lead.id.in_(latest_ids)).all()} if latest_ids else {}
    emp_ids = {x.primary_employee_id for x in latest_leads.values() if x.primary_employee_id}
    emp_map = {u.id: u.name for u in db.query(User).filter(User.id.in_(emp_ids)).all()} if emp_ids else {}
    latest_assigned = []
    for a in latest_assignments:
        lead = latest_leads.get(a.lead_id)
        if not lead:
            continue
        latest_assigned.append({
            "lead_id": str(lead.id),
            "enquiry_number": lead.enquiry_number,
            "customer_name": lead.customer_name or "—",
            "contact_number": lead.contact_number or "—",
            "email": lead.email or "",
            "quantity_raw": lead.quantity_raw or "",
            "employee": emp_map.get(lead.primary_employee_id, "—") if lead.primary_employee_id else "—",
            "assigned_date": a.assigned_at.strftime("%d-%b-%Y") if a.assigned_at else "—",
        })
    quoted_customers = []
    if not is_emp:
        for lead, employee_name in (
            db.query(Lead, User.name)
            .outerjoin(User, User.id == Lead.primary_employee_id)
            .filter(Lead.is_active.is_(True), NOT_ADDED_PROJECT, Lead.quotation_value.isnot(None))
            .order_by(Lead.updated_at.desc()).all()
        ):
            quoted_customers.append({
                "lead_id": str(lead.id), "enquiry_number": lead.enquiry_number,
                "customer_name": lead.customer_name or "—", "employee": employee_name,
                "quotation_value": str(int(round(float(lead.quotation_value)))),
            })
    lead_value = _lead_value_analytics(db, u)
    # Total quotation value is the live value for leads currently in
    # "Quotation sent" status. Converted / otherwise progressed leads are
    # intentionally excluded so this box tracks the current funnel state.
    total_quotation_value = _as_rupee(
        db.query(func.coalesce(func.sum(Lead.quotation_value), 0))
        .join(LeadStatus, Lead.status_id == LeadStatus.id)
        .filter(Lead.is_active.is_(True), NOT_ADDED_PROJECT, LeadStatus.name == STATUS_QUOTE, *emp)
        .scalar()
        or 0
    )
    # Converted value: the quotation value only when a quotation existed before
    # conversion; a direct conversion keeps the lead value even if a quotation
    # form is saved on the converted lead later.
    converted_rows = (
        db.query(Lead.id, Lead.lead_value, Lead.quotation_value)
        .join(LeadStatus, Lead.status_id == LeadStatus.id)
        .filter(Lead.is_active.is_(True), NOT_ADDED_PROJECT, LeadStatus.name == STATUS_CONVERTED, *emp)
        .all()
    )
    total_converted_lead_value = sum(_converted_amounts(db, converted_rows).values())
    # Pending box tracks the same population as the Pending tile (status Assigned).
    pending_lead_value = _as_rupee(
        db.query(func.coalesce(func.sum(Lead.lead_value), 0))
        .join(LeadStatus, Lead.status_id == LeadStatus.id)
        .filter(Lead.is_active.is_(True), NOT_ADDED_PROJECT, LeadStatus.name == STATUS_ASSIGNED, *emp)
        .scalar()
        or 0
    )
    # A lead leaves the current "Quotation sent" status after it converts, so
    # current-status counts cannot be used for conversion. Keep the live
    # quotation-sent population from its saved work-progress history instead.
    quotation_sent_rows = db.query(LeadActivity.lead_id).join(
        Lead, Lead.id == LeadActivity.lead_id
    ).filter(
        Lead.is_active.is_(True), NOT_ADDED_PROJECT,
        LeadActivity.activity_type == "Work Progress",
        LeadActivity.outcome == STATUS_QUOTE,
        *emp,
    ).all()
    quotation_sent_lead_ids = {lead_id for (lead_id,) in quotation_sent_rows}
    quotation_sent_history_count = len(quotation_sent_rows)
    converted_from_quotation = (
        db.query(func.count(func.distinct(LeadActivity.lead_id)))
        .join(Lead, Lead.id == LeadActivity.lead_id)
        .filter(
            Lead.is_active.is_(True), NOT_ADDED_PROJECT,
            LeadActivity.activity_type == "Work Progress",
            LeadActivity.outcome == STATUS_CONVERTED,
            LeadActivity.lead_id.in_(quotation_sent_lead_ids),
            *emp,
        ).scalar()
        if quotation_sent_lead_ids else 0
    )
    status_category = []
    for status_name, review, n in (
        db.query(LeadStatus.name, Lead.customer_review, func.count(Lead.id))
        .join(Lead, Lead.status_id == LeadStatus.id)
        .filter(Lead.is_active.is_(True), NOT_ADDED_PROJECT, *emp)
        .group_by(LeadStatus.name, Lead.customer_review)
        .all()
    ):
        label = (review or "").strip()
        label = CUSTOMER_REVIEW_ALIASES.get(label, label)
        status_category.append({
            "status": status_name,
            "category": label,
            "count": int(n or 0),
        })
    return {
        "quoted_customers": quoted_customers,
        "total": total,
        "lead_value": lead_value,
        "total_lead_value": lead_value["total_lead_value"],
        "pending_lead_value": pending_lead_value,
        "total_quotation_value": total_quotation_value,
        "total_converted_lead_value": total_converted_lead_value,
        "quotation_sent_history_count": quotation_sent_history_count,
        "converted_from_quotation": int(converted_from_quotation or 0),
        "by_status": by_status,
        "funnel": {
            "total": total,
            "in_followup": by_status.get(STATUS_FOLLOWUP, 0),
            "prospect": by_status.get(STATUS_PROSPECT, 0),
            "rnr": by_status.get(STATUS_RNR, 0),
            "pipeline": by_status.get(STATUS_PIPELINE, 0),
            "site_visit": by_status.get("Site Visit", 0),
            "meeting": by_status.get(STATUS_MEETING, 0),
            "quotation_sent": by_status.get("Quotation sent", 0),
            "not_interested": by_status.get("Not Interested", 0) + by_status.get("Not Interested/Spam", 0),
            "converted": by_status.get(STATUS_CONVERTED, 0),
            "new_lead": new_lead,
            "assigned": by_status.get(STATUS_ASSIGNED, 0),
            "other": max(0, total - mapped),
        },
        "new_lead_actual": new_lead,
        # Business rule: the New Lead tile always reads 5 (last assigned customers).
        "new_lead_display": 5,
        "latest_assigned": latest_assigned,
        "new_lead_capped": new_lead > 5,
        "sla_overdue": overdue,
        "needs_first_contact": needs_first_contact,
        "contacted": contacted,
        "unassigned": unassigned,
        "quotations": (
            db.query(Quotation).join(Lead, Quotation.lead_id == Lead.id)
            .filter(Lead.is_active.is_(True), NOT_ADDED_PROJECT, *emp).count()
            if is_emp else db.query(Quotation).count()
        ),
        "visits": (
            db.query(SiteVisit).join(Lead, SiteVisit.lead_id == Lead.id)
            .filter(Lead.is_active.is_(True), NOT_ADDED_PROJECT, *emp).count()
            if is_emp else db.query(SiteVisit).count()
        ),
        "status_category": status_category,
    }


@router.get("/dashboard")
def dashboard(db: Session = Depends(get_db), u: User = Depends(current_user)):
    cache_key = str(u.id)
    if _is_employee(u):
        cached = _EMPLOYEE_DASHBOARD_CACHE.get(cache_key)
        if cached is not None:
            return cached
    d = _kpis(db, u)
    if d["new_lead_capped"]:
        d["warning"] = "New leads exceeded the threshold."
    if _is_employee(u):
        _EMPLOYEE_DASHBOARD_CACHE.set(cache_key, d)
    return d


def _queue_item(lead: Lead) -> dict:
    return {
        "id": str(lead.id),
        "enquiry_number": lead.enquiry_number,
        "customer_name": lead.customer_name,
        "contact_number": lead.contact_number,
        "email": lead.email,
        "quantity_raw": lead.quantity_raw,
        "company_name": lead.company_name,
        "city": lead.city,
        "sla_state": lead.sla_state,
        "sla_deadline": lead.sla_deadline.isoformat() if lead.sla_deadline else None,
        "first_contact_at": lead.first_contact_at.isoformat() if lead.first_contact_at else None,
        "first_contact_method": lead.first_contact_method or "",
        "status_id": str(lead.status_id),
        "updated_at": lead.updated_at.isoformat() if lead.updated_at else None,
    }


@router.get("/dashboard/queue")
def dashboard_queue(
    db: Session = Depends(get_db),
    u: User = Depends(current_user),
    limit: int = Query(500, ge=1, le=1000),
):
    """To-do queue without pulling every assigned lead into the browser."""
    base = [Lead.is_active.is_(True), NOT_ADDED_PROJECT, *_emp_clauses(u)]
    pending_filter = [*base, Lead.first_contact_at.is_(None)]
    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    struck_filter = [
        *base,
        Lead.first_contact_at.isnot(None),
        Lead.first_contact_at >= cutoff,
    ]

    pending_count = db.query(func.count(Lead.id)).filter(*pending_filter).scalar() or 0
    struck_count = db.query(func.count(Lead.id)).filter(*struck_filter).scalar() or 0
    pending_rows = (
        db.query(Lead)
        .filter(*pending_filter)
        .order_by(Lead.sla_deadline.asc().nullslast(), Lead.updated_at.desc(), Lead.id.desc())
        .limit(limit)
        .all()
    )
    struck_rows = (
        db.query(Lead)
        .filter(*struck_filter)
        .order_by(Lead.first_contact_at.desc(), Lead.id.desc())
        .limit(limit)
        .all()
    )
    recent_rows = (
        db.query(Lead)
        .filter(*base)
        .order_by(Lead.updated_at.desc(), Lead.id.desc())
        .limit(5)
        .all()
    )
    items = [_queue_item(lead) for lead in pending_rows]
    items.extend(_queue_item(lead) for lead in struck_rows)
    return {
        "pending_count": pending_count,
        "struck_count": struck_count,
        "truncated": pending_count > limit or struck_count > limit,
        "items": items,
        "recent": [_queue_item(lead) for lead in recent_rows],
    }


PERIOD_PROGRESS = [
    "In Followup",
    "Meeting",
    "Site Visit",
    "Quotation sent",
    "Converted",
    "Not Interested",
]
_PROGRESS_ALIASES = {"Not Interested/Spam": "Not Interested"}


def _period_subject(db: Session, viewer: User, employee_id: UUID | None) -> User:
    """Employee sees only their own report. Admin may pick any employee."""
    role = viewer.role.name if viewer.role else ""
    if role == "ADMIN":
        if not employee_id:
            raise HTTPException(400, "Choose an employee")
        subject = db.get(User, employee_id)
        if not subject or not subject.is_active:
            raise HTTPException(404, "Employee not found")
        return subject
    if _is_employee(viewer):
        if employee_id and employee_id != viewer.id:
            raise HTTPException(403, "This report is for your own assigned work")
        return viewer
    raise HTTPException(403, "This report is for employees and admins")


def _employee_period_payload(
    db: Session,
    u: User,
    mode: str,
    month: str | None,
    week: str | None,
    from_date: str | None = None,
    to_date: str | None = None,
    employee_id: UUID | None = None,
) -> dict:
    subject = _period_subject(db, u, employee_id)
    if from_date or to_date:
        start = _parse_date(from_date, "from date")
        end = _parse_date(to_date, "to date")
        if not start or not end:
            raise HTTPException(400, "Choose a from date and a to date")
        if start > end:
            raise HTTPException(400, "From date must be on or before to date")
        resolved = "week"
    else:
        start, end, resolved = _resolve_range(mode, month, None, None, week)
    if not start or not end:
        raise HTTPException(400, "Choose a month or a week")
    local_day = func.date(func.timezone("Asia/Kolkata", LeadActivity.activity_at))
    rows = (
        db.query(LeadActivity.outcome, LeadActivity.customer_review, LeadActivity.lead_id)
        .filter(
            LeadActivity.employee_id == subject.id,
            LeadActivity.activity_type == "Work Progress",
            LeadActivity.activity_at.isnot(None),
            local_day >= start,
            local_day <= end,
        )
        .all()
    )
    progress = {name: 0 for name in PERIOD_PROGRESS}
    category_leads = {name: set() for name in CUSTOMER_REVIEW_ORDER}
    period_lead_ids: set = set()
    converted_lead_ids: set = set()
    for outcome, review, lead_id in rows:
        label = _PROGRESS_ALIASES.get((outcome or "").strip(), (outcome or "").strip())
        if label in progress:
            progress[label] += 1
        if lead_id:
            period_lead_ids.add(lead_id)
            if label == STATUS_CONVERTED:
                converted_lead_ids.add(lead_id)
        cat = (review or "").strip()
        cat = CUSTOMER_REVIEW_ALIASES.get(cat, cat)
        if cat in category_leads and lead_id:
            category_leads[cat].add(lead_id)
    total_lead_value = 0
    total_quotation_value = 0
    converted_rows = []
    category_values = {name: 0 for name in CUSTOMER_REVIEW_ORDER}
    if period_lead_ids:
        for lead in db.query(Lead).filter(Lead.id.in_(period_lead_ids)).all():
            total_lead_value += _as_rupee(lead.lead_value)
            total_quotation_value += _as_rupee(lead.quotation_value)
            for category, lead_ids in category_leads.items():
                if lead.id in lead_ids:
                    category_values[category] += _as_rupee(lead.lead_value)
            if lead.id in converted_lead_ids:
                converted_rows.append((lead.id, lead.lead_value, lead.quotation_value))
    converted_value = sum(_converted_amounts(db, converted_rows).values())
    return {
        "employee_id": str(subject.id),
        "employee": subject.name or "Employee",
        "mode": resolved,
        "from": start.isoformat(),
        "to": end.isoformat(),
        "progress": [{"label": name, "count": progress[name]} for name in PERIOD_PROGRESS],
        "category": [{"label": name, "count": len(category_leads[name]), "lead_value": category_values[name]} for name in CUSTOMER_REVIEW_ORDER],
        "total_lead_value": total_lead_value,
        "total_quotation_value": total_quotation_value,
        # Kept for API compatibility; now means quotation value or lead value.
        "converted_quotation_value": converted_value,
    }


@router.get("/dashboard/period-report")
def period_report(
    db: Session = Depends(get_db),
    u: User = Depends(current_user),
    mode: str = Query("month"),
    month: str | None = None,
    week: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    employee_id: UUID | None = None,
):
    """Work logged in a month or week: every progress and category.

    Employees see their own history. Admins pass employee_id.
    """
    return _employee_period_payload(db, u, mode, month, week, from_date, to_date, employee_id)


@router.get("/dashboard/period-report/pdf")
def period_report_pdf(
    db: Session = Depends(get_db),
    u: User = Depends(current_user),
    mode: str = Query("month"),
    month: str | None = None,
    week: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    employee_id: UUID | None = None,
):
    from app.services.report_pdf import build_employee_period_pdf

    payload = _employee_period_payload(db, u, mode, month, week, from_date, to_date, employee_id)
    content = build_employee_period_pdf(payload)
    stamp = payload["from"] if payload["mode"] == "week" else payload["from"][:7]
    who = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in (payload.get("employee") or "employee"))
    filename = f"report-{who}-{payload['mode']}-{stamp}.pdf"
    return StreamingResponse(
        BytesIO(content),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _as_rupee(v) -> int:
    try:
        return int(round(float(v or 0)))
    except (TypeError, ValueError):
        return 0


def _event_time_maps(db: Session, lead_ids: list) -> tuple[dict, dict]:
    """First conversion and first quotation time per lead.

    Both Work Progress activities and status history are checked so older or
    imported leads are still covered.
    """
    conversion_at: dict = {}
    quotation_at: dict = {}
    if not lead_ids:
        return conversion_at, quotation_at

    def earliest(current, candidate):
        return candidate if current is None or candidate < current else current

    for lid, activity_type, outcome, at in (
        db.query(
            LeadActivity.lead_id,
            LeadActivity.activity_type,
            LeadActivity.outcome,
            LeadActivity.activity_at,
        )
        .filter(LeadActivity.lead_id.in_(lead_ids))
        .all()
    ):
        if at is None:
            continue
        label = (outcome or "").strip()
        if activity_type == "Work Progress" and label == STATUS_CONVERTED:
            conversion_at[lid] = earliest(conversion_at.get(lid), at)
        if activity_type == "Quotation Form" or (
            activity_type == "Work Progress" and label == STATUS_QUOTE
        ):
            quotation_at[lid] = earliest(quotation_at.get(lid), at)

    for lid, status_name, at in (
        db.query(LeadStatusHistory.lead_id, LeadStatus.name, LeadStatusHistory.changed_at)
        .join(LeadStatus, LeadStatusHistory.new_status_id == LeadStatus.id)
        .filter(LeadStatusHistory.lead_id.in_(lead_ids))
        .all()
    ):
        if at is None:
            continue
        if status_name == STATUS_CONVERTED:
            conversion_at[lid] = earliest(conversion_at.get(lid), at)
        if status_name == STATUS_QUOTE:
            quotation_at[lid] = earliest(quotation_at.get(lid), at)

    return conversion_at, quotation_at


def _converted_amounts(db: Session, leads: list) -> dict:
    """Map each lead id to its converted value.

    A quotation counts only when it existed before the lead converted. When no
    conversion event exists (legacy/imported data), quotation presence is used
    as the fallback. A quotation of 0 is still a real quotation.
    """
    rows = [(lid, lead_value, quotation_value) for lid, lead_value, quotation_value in leads]
    if not rows:
        return {}
    conversion_at, quotation_at = _event_time_maps(db, [row[0] for row in rows])
    amounts: dict = {}
    for lid, lead_value, quotation_value in rows:
        converted_at = conversion_at.get(lid)
        quoted_at = quotation_at.get(lid)
        use_quote = quotation_value is not None and (
            converted_at is None or (quoted_at is not None and quoted_at <= converted_at)
        )
        amounts[lid] = _as_rupee(quotation_value if use_quote else lead_value)
    return amounts


def _lead_value_analytics(db: Session, u: User | None = None) -> dict:
    emp = _emp_clauses(u)
    total_leads = db.query(Lead).filter(Lead.is_active.is_(True), NOT_ADDED_PROJECT, *emp).count()
    total_value = _as_rupee(
        db.query(func.coalesce(func.sum(Lead.lead_value), 0))
        .filter(Lead.is_active.is_(True), NOT_ADDED_PROJECT, *emp).scalar() or 0
    )
    total_cars = int(round(float(
        db.query(func.coalesce(func.sum(Lead.quantity_num), 0))
        .filter(Lead.is_active.is_(True), NOT_ADDED_PROJECT, *emp).scalar() or 0
    )))
    valued = db.query(Lead).filter(
        Lead.is_active.is_(True), NOT_ADDED_PROJECT, Lead.lead_value.isnot(None), *emp,
    ).count()
    avg_value = _as_rupee(total_value / valued) if valued else 0

    rows = (
        db.query(Product.name, func.coalesce(func.sum(Lead.lead_value), 0), func.count(Lead.id))
        .select_from(Lead)
        .join(Product, Lead.product_id == Product.id)
        .filter(Lead.is_active.is_(True), NOT_ADDED_PROJECT, *emp)
        .group_by(Product.name)
        .all()
    )
    by_name = {name: {"product": name, "lead_value": _as_rupee(val), "leads": int(cnt or 0)} for name, val, cnt in rows}
    by_product = [
        by_name.get(name) or {"product": name, "lead_value": 0, "leads": 0}
        for name in CANONICAL_PRODUCTS
    ]

    status_rows = (
        db.query(LeadStatus.name, func.coalesce(func.sum(Lead.lead_value), 0), func.count(Lead.id))
        .join(Lead, Lead.status_id == LeadStatus.id)
        .filter(Lead.is_active.is_(True), NOT_ADDED_PROJECT, *emp)
        .group_by(LeadStatus.name)
        .all()
    )
    by_status = [
        {"status": st, "lead_value": _as_rupee(val), "leads": int(cnt or 0)}
        for st, val, cnt in status_rows
    ]
    return {
        "total_lead_value": total_value,
        "total_leads": total_leads,
        "total_cars": total_cars,
        "average_lead_value": avg_value,
        "by_product": by_product,
        "by_status": by_status,
    }


@router.get("/dashboard/lead-value")
def dashboard_lead_value(db: Session = Depends(get_db), u: User = Depends(current_user)):
    return _lead_value_analytics(db, u)


def _lead_value_for_range(db: Session, start: date | None, end: date | None, mode: str, u: User | None = None) -> dict:
    filters = _date_filter(start, end, u)
    total_leads = db.query(Lead).filter(filters).count()
    total_value = _as_rupee(
        db.query(func.coalesce(func.sum(Lead.lead_value), 0)).filter(filters).scalar() or 0
    )
    total_cars = int(round(float(
        db.query(func.coalesce(func.sum(Lead.quantity_num), 0)).filter(filters).scalar() or 0
    )))
    valued = db.query(Lead).filter(filters, Lead.lead_value.isnot(None)).count()
    avg_value = _as_rupee(total_value / valued) if valued else 0

    rows = (
        db.query(Product.name, func.coalesce(func.sum(Lead.lead_value), 0), func.count(Lead.id))
        .select_from(Lead)
        .join(Product, Lead.product_id == Product.id)
        .filter(filters)
        .group_by(Product.name)
        .all()
    )
    by_name = {
        name: {"product": name, "lead_value": _as_rupee(val), "leads": int(cnt or 0), "sources": "—"}
        for name, val, cnt in rows
    }

    # Distinct sources that contributed lead value for each product
    product_source_rows = (
        db.query(Product.name, LeadSource.name)
        .select_from(Lead)
        .join(Product, Lead.product_id == Product.id)
        .join(LeadSource, Lead.source_id == LeadSource.id)
        .filter(filters)
        .distinct()
        .all()
    )
    sources_by_product: dict[str, set[str]] = {}
    for product_name, source_name in product_source_rows:
        if not product_name or not source_name:
            continue
        sources_by_product.setdefault(product_name, set()).add(source_name)
    for product_name, sources in sources_by_product.items():
        if product_name in by_name:
            by_name[product_name]["sources"] = ", ".join(sorted(sources)) or "—"

    by_product = [
        by_name.get(name) or {"product": name, "lead_value": 0, "leads": 0, "sources": "—"}
        for name in CANONICAL_PRODUCTS
    ]

    source_rows = (
        db.query(LeadSource.name, func.coalesce(func.sum(Lead.lead_value), 0), func.count(Lead.id))
        .select_from(Lead)
        .join(LeadSource, Lead.source_id == LeadSource.id)
        .filter(filters)
        .group_by(LeadSource.name)
        .all()
    )
    by_source_name = {
        name: {"source": name, "lead_value": _as_rupee(val), "leads": int(cnt or 0)}
        for name, val, cnt in source_rows
    }
    by_source = [
        by_source_name.get(name) or {"source": name, "lead_value": 0, "leads": 0}
        for name in CANONICAL_SOURCES
    ]
    # Include any non-canonical sources that still have leads
    for name, row in sorted(by_source_name.items()):
        if name not in CANONICAL_SOURCES:
            by_source.append(row)

    # Period series: daily for week mode, weekly buckets otherwise
    period_rows = (
        db.query(Lead.enquiry_date, Lead.lead_value)
        .filter(filters, Lead.enquiry_date.isnot(None))
        .all()
    )
    buckets: dict[str, dict] = {}
    use_daily = mode == "week"

    def week_key(d: date) -> tuple[str, str]:
        monday = d - timedelta(days=d.weekday())
        sunday = monday + timedelta(days=6)
        key = monday.isoformat()
        label = f"{monday.strftime('%d %b')} – {sunday.strftime('%d %b %Y')}"
        return key, label

    for enq_date, val in period_rows:
        if not enq_date:
            continue
        d = enq_date if isinstance(enq_date, date) else enq_date.date()
        if use_daily:
            key = d.isoformat()
            label = d.strftime("%d %b %Y")
        else:
            key, label = week_key(d)
        b = buckets.setdefault(key, {"period": key, "label": label, "lead_value": 0, "leads": 0})
        b["lead_value"] += _as_rupee(val)
        b["leads"] += 1

    by_period = [
        {**buckets[k], "lead_value": _as_rupee(buckets[k]["lead_value"])}
        for k in sorted(buckets.keys())
    ]
    return {
        "mode": mode,
        "from_date": start.isoformat() if start else None,
        "to_date": end.isoformat() if end else None,
        "total_lead_value": total_value,
        "total_leads": total_leads,
        "total_cars": total_cars,
        "average_lead_value": avg_value,
        "by_product": by_product,
        "by_source": by_source,
        "by_period": by_period,
    }


@router.get("/reports/lead-value")
def reports_lead_value(
    db: Session = Depends(get_db),
    u: User = Depends(current_user),
    mode: str = Query("custom"),
    month: str | None = None,
    week: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
):
    _require_reports(u)
    start, end, resolved = _resolve_range(mode, month, from_date, to_date, week)
    return _lead_value_for_range(db, start, end, resolved, u)


def _lead_value_xlsx(
    payload: dict,
    start: date | None,
    end: date | None,
    resolved: str,
) -> BytesIO:
    """Styled Excel mirror of the Lead Value Report page.

    Same blocks in the same order as the webpage — brand header, the four
    KPI tiles, then Product / Source / Week-or-Day as tables (charts stay on
    screen). No TOTAL rows and no columns beyond what the page shows; the
    period heading stays and swaps its table for the page's empty-state note
    when there are no dated leads.
    """
    NAVY, GREEN, LIGHT, ZEBRA, GREY = "1E3A5F", "3F6212", "ECFDF3", "EDF4FA", "64748B"
    RUPEE = _RUPEE_FORMAT
    COUNT = "#,##0"
    thin = Side(style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    wb = Workbook()
    ws = wb.active
    ws.title = "Lead Value Report"
    ws.sheet_view.showGridLines = False
    for col, width in zip("ABCD", (34, 16, 26, 26)):
        ws.column_dimensions[col].width = width

    navy_bottom = Border(left=thin, right=thin, top=thin, bottom=Side(style="medium", color=NAVY))

    def merge_row(row: int, text: str, *, font: Font, fill: str | None = None, height: float = 18, bordered: bool = True) -> None:
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=4)
        cell = ws.cell(row=row, column=1, value=text)
        cell.font = font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        for c in range(1, 5):
            cc = ws.cell(row=row, column=c)
            if bordered:
                cc.border = border
            if fill:
                cc.fill = PatternFill("solid", fgColor=fill)
        ws.row_dimensions[row].height = height

    def section_heading(row: int, text: str) -> None:
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=4)
        cell = ws.cell(row=row, column=1, value=text)
        cell.font = Font(name="Calibri", size=12, bold=True, color=NAVY)
        cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[row].height = 20

    def note_row(row: int, text: str) -> None:
        merge_row(row, text, font=Font(name="Calibri", size=10, italic=True, color=GREY), height=16)

    def sheet_table(row: int, col_a: str, rows: list[tuple]) -> int:
        """Table with headers A · B · C:D merged, matching the page's 3-col tables."""
        a = ws.cell(row=row, column=1, value=col_a)
        b = ws.cell(row=row, column=2, value="Leads")
        ws.merge_cells(start_row=row, start_column=3, end_row=row, end_column=4)
        c = ws.cell(row=row, column=3, value="Lead Value (₹)")
        for cell in (a, b, c):
            cell.font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor=GREEN)
            cell.alignment = Alignment(horizontal="center", vertical="center")
        for col in range(1, 5):
            ws.cell(row=row, column=col).border = border
        ws.row_dimensions[row].height = 18
        r = row + 1
        for i, (label, count, value) in enumerate(rows):
            fill = ZEBRA if i % 2 else "FFFFFF"
            ws.merge_cells(start_row=r, start_column=3, end_row=r, end_column=4)
            ca = ws.cell(row=r, column=1, value=label)
            cb = ws.cell(row=r, column=2, value=int(count or 0))
            cc = ws.cell(row=r, column=3, value=float(value or 0))
            ca.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cb.alignment = Alignment(horizontal="center", vertical="center")
            cb.number_format = COUNT
            cc.alignment = Alignment(horizontal="right", vertical="center", indent=1)
            cc.number_format = RUPEE
            for col in range(1, 5):
                cell = ws.cell(row=r, column=col)
                cell.border = border
                cell.fill = PatternFill("solid", fgColor=fill)
                cell.font = Font(name="Calibri", size=10, color="1F2937")
            ws.row_dimensions[r].height = 16
            r += 1
        return r

    # Brand header — same information as the PDF page header + body heading
    merge_row(1, "ESTAR ENGINEERS PVT LTD", font=Font(name="Calibri", size=13, bold=True, color=NAVY), height=20, bordered=False)
    merge_row(2, "LEAD VALUE REPORT", font=Font(name="Calibri", size=20, bold=True, color=GREEN), height=30, bordered=False)
    rng = f"{start.isoformat() if start else 'All'} → {end.isoformat() if end else 'All'}  ·  Mode: {resolved}"
    merge_row(3, rng, font=Font(name="Calibri", size=10, italic=True, color=GREY), height=16, bordered=False)
    merge_row(4, f"Generated: {datetime.now().strftime('%d %b %Y')}", font=Font(name="Calibri", size=9, color=GREY), height=14, bordered=False)
    for c in range(1, 5):
        ws.cell(row=4, column=c).border = navy_bottom
    ws.row_dimensions[5].height = 8

    # KPI strip — green labels over light values, one tile per page tile
    kpi_headers = ["Total Lead Value", "Total Leads", "Total Cars", "Average Lead Value"]
    kpi_values = [
        float(payload.get("total_lead_value") or 0),
        int(payload.get("total_leads") or 0),
        int(payload.get("total_cars") or 0),
        float(payload.get("average_lead_value") or 0),
    ]
    for col, (label, value) in enumerate(zip(kpi_headers, kpi_values), start=1):
        hc = ws.cell(row=6, column=col, value=label)
        hc.font = Font(name="Calibri", size=9, bold=True, color="FFFFFF")
        hc.fill = PatternFill("solid", fgColor=GREEN)
        hc.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        hc.border = border
        vc = ws.cell(row=7, column=col, value=value)
        vc.font = Font(name="Calibri", size=13, bold=True, color=NAVY)
        vc.fill = PatternFill("solid", fgColor=LIGHT)
        vc.alignment = Alignment(horizontal="center", vertical="center")
        vc.border = border
        vc.number_format = COUNT if col in (2, 3) else RUPEE
    ws.row_dimensions[6].height = 26
    ws.row_dimensions[7].height = 24
    ws.row_dimensions[8].height = 8

    row = 9
    # 1. Lead value by product — page plots every canonical product, so the table lists them all
    section_heading(row, "Lead Value by Product")
    row += 1
    product_rows = [(r.get("product"), r.get("leads"), r.get("lead_value")) for r in payload.get("by_product") or []]
    if product_rows:
        row = sheet_table(row, "Product", product_rows)
    else:
        note_row(row, "No lead value in this range.")
        row += 1
    row += 1

    # 2. Lead value by source — chart then the same source table as the page
    section_heading(row, "Lead Value by Source")
    row += 1
    source_rows = [(r.get("source"), r.get("leads"), r.get("lead_value")) for r in payload.get("by_source") or []]
    if source_rows:
        row = sheet_table(row, "Source", source_rows)
    else:
        note_row(row, "No source lead value in this range.")
        row += 1
    row += 1

    # 3. Lead value by week / day — page always shows this heading
    section_heading(row, "Lead Value by Day" if resolved == "week" else "Lead Value by Week")
    row += 1
    period_rows = [(r.get("label") or r.get("period"), r.get("leads"), r.get("lead_value")) for r in payload.get("by_period") or []]
    if period_rows:
        row = sheet_table(row, "Period", period_rows)
    else:
        note_row(row, "No dated leads in this range.")
        row += 1

    # Print setup — landscape A4, fit to one page wide, brand footer like the PDF
    ws.freeze_panes = "A5"
    ws.print_title_rows = "1:4"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = 9  # A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = 0.4
    ws.page_margins.right = 0.4
    ws.page_margins.top = 0.5
    ws.page_margins.bottom = 0.5
    ws.page_margins.header = 0.3
    ws.page_margins.footer = 0.3
    ws.oddFooter.left.text = "&8&K64748BESTAR Engineers Pvt Ltd"
    ws.oddFooter.center.text = "&8&K64748BLead Value Report"
    ws.oddFooter.right.text = "&8&K64748BGenerated &D  ·  Page &P of &N"

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


@router.get("/reports/lead-value/export")
def reports_lead_value_export(
    db: Session = Depends(get_db),
    u: User = Depends(current_user),
    mode: str = Query("custom"),
    month: str | None = None,
    week: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
):
    """Styled Excel mirror of the Lead Value Report page: KPI tiles + the tables shown there."""
    _require_reports(u)
    start, end, resolved = _resolve_range(mode, month, from_date, to_date, week)
    payload = _lead_value_for_range(db, start, end, resolved, u)
    buf = _lead_value_xlsx(payload, start, end, resolved)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="lead-value-report.xlsx"'},
    )


def _as_rupee_int(v) -> int:
    try:
        return int(round(float(v or 0)))
    except Exception:
        return 0


def _as_unit_count(v):
    """Whole units/cars for the quotation report (avoids JSON ``2.0``)."""
    if v is None or v == "":
        return None
    try:
        return int(round(float(v)))
    except (TypeError, ValueError):
        return None


QUOTATION_SORTS = ("grand_total_asc", "grand_total_desc")


def _template_report_rows(db: Session, start: date | None, end: date | None) -> tuple[list[dict], int]:
    """Standalone template rows for the Quotation Report: one row per option.

    Only DOWNLOADED templates appear, using the snapshot taken at download
    time — saved-but-not-downloaded edits stay hidden until downloaded.
    Amounts are recomputed per option from that snapshot.
    Returns (rows, template_document_count_in_range).
    """
    import json

    from app.services.quotation_form import calc_form_totals

    rows: list[dict] = []
    documents = 0
    templates = db.query(QuotationTemplate).order_by(QuotationTemplate.seq.asc()).all()
    for record in templates:
        # Download-gated: no snapshot until the employee downloads this revision.
        if not (getattr(record, "downloaded_payload", "") or "").strip():
            continue
        dt = record.downloaded_date or record.quotation_date
        if start and (dt is None or dt < start):
            continue
        if end and (dt is None or dt > end):
            continue
        try:
            snapped = record.downloaded_payload
            payload = json.loads(snapped) if snapped and str(snapped).strip().startswith("{") else {}
        except Exception:
            payload = {}
        options = payload.get("options") if isinstance(payload, dict) else None
        if not isinstance(options, list) or not options:
            continue
        documents += 1
        customer = (str(payload.get("to_name") or record.to_name or "").splitlines() or [""])[0].strip()
        for index, opt in enumerate(options):
            if not isinstance(opt, dict):
                continue
            totals = calc_form_totals(
                float(opt.get("unit_cost") or 0),
                float(opt.get("units") or 0),
                opt.get("extra_lines") or [],
                gst_enabled=opt.get("gst_enabled") is not False,
            )
            heading = str(opt.get("heading") or f"Option {index + 1}").strip() or f"Option {index + 1}"
            rows.append({
                "ref": record.downloaded_ref or record.quotation_number or "",
                "date": dt.isoformat() if dt else None,
                "enquiry_number": "",
                "customer_name": customer,
                "company_name": "",
                "state": "",
                "parking_type": heading,
                "units": _as_unit_count(opt.get("units")),
                "order_value_excl_gst": _as_rupee_int(totals["amount_excl"]),
                "gst": _as_rupee_int(totals["gst"]),
                "grand_total": _as_rupee_int(totals["grand_total"]),
                "source": "template",
                "option_heading": heading,
                "_seq": record.seq if record.seq is not None else 10**9,
                "_date": dt.isoformat() if dt else "",
            })
    return rows, documents


def _quotation_report_payload(db: Session, start: date | None, end: date | None, mode: str, sort: str = "") -> dict:
    """Historical quotation report based on saved/issued quotation records.

    ``sort`` is "" (default REF/Q-sequence order), "grand_total_asc", or
    "grand_total_desc"; any other value falls back to the default order.
    """
    from app.services.pricing import GST_RATE
    from app.services.quotation_form import parse_quote_seq

    rows: list[dict] = []
    # Load active leads with their latest saved quotation.  Current lead status
    # is intentionally not used: a quotation remains historical data even if
    # the lead later becomes Converted or moves to another status.
    lead_q = (
        db.query(Lead, Product, LeadStatus)
        .outerjoin(Product, Lead.product_id == Product.id)
        .join(LeadStatus, Lead.status_id == LeadStatus.id)
        .filter(
            Lead.is_active.is_(True), NOT_ADDED_PROJECT,
        )
    )
    leads = lead_q.all()

    lead_ids = [lead.id for lead, _p, _s in leads]
    quote_by_lead: dict = {}
    if lead_ids:
        for quote in (
            db.query(Quotation)
            .filter(Quotation.lead_id.in_(lead_ids))
            .order_by(Quotation.quotation_date.desc().nullslast(), Quotation.revision.desc())
            .all()
        ):
            if quote.lead_id not in quote_by_lead:
                quote_by_lead[quote.lead_id] = quote

    for lead, product, _st in leads:
        quote = quote_by_lead.get(lead.id)
        excl = gst = grand = None
        units = lead.quantity_num
        dt = lead.enquiry_date
        ref = ""
        gst_enabled = True
        if quote is not None:
            # REF only after the form was saved (issued).
            notes_issued = False
            try:
                import json
                notes = json.loads(quote.notes) if quote.notes and str(quote.notes).strip().startswith("{") else {}
                notes_issued = bool(isinstance(notes, dict) and notes.get("issued"))
                if isinstance(notes, dict) and notes.get("gst_enabled") is False:
                    gst_enabled = False
            except Exception:
                notes_issued = False
            has_amount = False
            try:
                has_amount = (
                    (quote.amount_excl is not None and float(quote.amount_excl or 0) > 0)
                    or (quote.grand_total is not None and float(quote.grand_total or 0) > 0)
                )
            except (TypeError, ValueError):
                has_amount = False
            if notes_issued or has_amount:
                ref = (quote.quotation_number or "").strip()
            excl = quote.amount_excl
            gst = quote.gst
            grand = quote.grand_total
            if quote.units is not None:
                units = quote.units
            if quote.quotation_date is not None:
                dt = quote.quotation_date
        if excl is None and grand is None and lead.quotation_value is not None:
            # Stored quotation_value is grand total (incl. GST only when enabled).
            grand = float(lead.quotation_value or 0)
            if gst_enabled:
                excl = float(grand) / float(1 + GST_RATE) if grand else 0.0
                gst = float(grand) - float(excl)
            else:
                excl = float(grand)
                gst = 0.0
        elif excl is None and grand is not None:
            if gst_enabled:
                excl = float(grand) / float(1 + GST_RATE)
                gst = float(grand) - float(excl)
            else:
                excl = float(grand)
                gst = 0.0
        elif excl is not None and gst is None:
            gst = float(excl) * float(GST_RATE) if gst_enabled else 0.0
            if grand is None:
                grand = float(excl) + float(gst)
        # Count only after quotation form was saved (has REF) — open/preview alone does not count.
        if not ref:
            continue
        # Reports are based on when the quotation was issued, not when the lead
        # was created/enquired.  This keeps a 2026 quotation out of a 2025
        # report even when its lead was created in 2025.
        if start and (dt is None or dt < start):
            continue
        if end and (dt is None or dt > end):
            continue
        rows.append({
            "ref": ref,
            "date": dt.isoformat() if dt else None,
            "enquiry_number": lead.enquiry_number or "",
            "customer_name": lead.customer_name or "",
            "company_name": lead.company_name or "",
            "state": lead.city or "",
            "parking_type": (product.name if product else None) or lead.product_raw or "",
            "units": _as_unit_count(units),
            "order_value_excl_gst": _as_rupee_int(excl),
            "gst": _as_rupee_int(gst),
            "grand_total": _as_rupee_int(grand if grand is not None else (
                (float(excl or 0) + float(gst or 0)) if excl is not None else 0
            )),
            "source": "lead",
            "_seq": (lambda seq: seq if seq is not None else 10**9)(parse_quote_seq(ref)),
            "_date": dt.isoformat() if dt else "",
        })

    # Series order: Q1, Q2, … then undated/no-REF last.
    rows.sort(key=lambda r: (r["_seq"], r["_date"] or "9999", r["enquiry_number"] or ""))
    # Standalone template rows (one per option) follow the lead rows in the
    # default order; a Grand Total sort below reorders everything by amount.
    template_rows, template_documents = _template_report_rows(db, start, end)
    rows.extend(template_rows)
    if sort in QUOTATION_SORTS:
        # Stable sort by Grand Total: ties keep the REF-sequence order above.
        rows.sort(key=lambda r: r["grand_total"] or 0, reverse=(sort == "grand_total_desc"))
    for i, row in enumerate(rows, start=1):
        row["sno"] = i
        row.pop("_seq", None)
        row.pop("_date", None)

    totals = {
        "order_value_excl_gst": sum(r["order_value_excl_gst"] for r in rows),
        "gst": sum(r["gst"] for r in rows),
        "grand_total": sum(r["grand_total"] for r in rows),
        "count": len(rows),
        "template_count": template_documents,
        "template_options": len(template_rows),
    }
    return {
        "mode": mode,
        "sort": sort if sort in QUOTATION_SORTS else "",
        "effective_from": start.isoformat() if start else None,
        "effective_to": end.isoformat() if end else None,
        "rows": rows,
        "totals": totals,
    }


@router.get("/reports/quotations")
def reports_quotations(
    db: Session = Depends(get_db),
    u: User = Depends(current_user),
    mode: str = Query("custom"),
    month: str | None = None,
    week: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    year: str | None = None,
    sort: str = Query(""),
):
    _require_reports(u)
    start, end, resolved = _resolve_range(mode, month, from_date, to_date, week, year)
    return _quotation_report_payload(db, start, end, resolved, sort=sort)


@router.get("/reports/quotations/export")
def reports_quotations_export(
    db: Session = Depends(get_db),
    u: User = Depends(current_user),
    mode: str = Query("custom"),
    month: str | None = None,
    week: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    year: str | None = None,
    sort: str = Query(""),
):
    _require_reports(u)
    start, end, resolved = _resolve_range(mode, month, from_date, to_date, week, year)
    payload = _quotation_report_payload(db, start, end, resolved, sort=sort)
    headers = [
        "S.No", "REF", "Date", "Enquiry No", "Customer Name", "Company Name", "State", "Parking Type",
        "No. of Units/Cars", "Order Value (Excl GST)", "GST", "Grand Total",
    ]
    body = []
    for r in payload["rows"]:
        body.append([
            r.get("sno") or "", r.get("ref") or "", r["date"] or "", r["enquiry_number"], r["customer_name"], r.get("company_name") or "", r["state"],
            r["parking_type"], r["units"] if r["units"] is not None else "",
            r["order_value_excl_gst"], r["gst"], r["grand_total"],
        ])
    t = payload["totals"]
    body.append([
        "", "", "", "", "", "", "", "TOTAL", "",
        t["order_value_excl_gst"], t["gst"], t["grand_total"],
    ])
    label = f"{payload['effective_from'] or 'all'}_to_{payload['effective_to'] or 'all'}"
    return _xlsx_download(
        f"quotation-report-{label}.xlsx", headers, body, title="Quotation Report",
        column_formats={9: _RUPEE_FORMAT, 10: _RUPEE_FORMAT, 11: _RUPEE_FORMAT},
    )


def _by_source_matrix(db: Session, start: date | None = None, end: date | None = None, u: User | None = None) -> dict:
    # Single query from Lead: blank sources fold into "Others" via coalesce,
    # so each lead is counted exactly once.
    src_name = func.coalesce(LeadSource.name, "Others")
    rows = db.query(src_name, LeadStatus.name, func.count(Lead.id)).outerjoin(
        LeadSource, Lead.source_id == LeadSource.id
    ).outerjoin(LeadStatus, Lead.status_id == LeadStatus.id).filter(
        _date_filter(start, end, u)
    ).group_by(src_name, LeadStatus.name).all()
    out: dict = {name: {"total": 0} for name in CANONICAL_SOURCES}
    for src, st, c in rows:
        name = canonical_source(src)
        out.setdefault(name, {"total": 0})
        if st:
            out[name][st] = out[name].get(st, 0) + c
            out[name]["total"] += c
        elif c:
            out[name]["total"] += c
    value_rows = db.query(src_name, func.coalesce(func.sum(Lead.lead_value), 0)).outerjoin(
        LeadSource, Lead.source_id == LeadSource.id
    ).filter(_date_filter(start, end, u)).group_by(src_name).all()
    for src, value in value_rows:
        out.setdefault(canonical_source(src), {"total": 0})["lead_value"] = _as_rupee(value)
    return out


@router.get("/dashboard/by-source")
def by_source(db: Session = Depends(get_db), u: User = Depends(current_user)):
    return _by_source_matrix(db, u=u)


def _quote_sums_by_source(db: Session, start: date | None, end: date | None) -> dict[str, dict[str, float]]:
    """project_value = all quote totals; sales_amount = quotes on Converted leads."""
    q = (
        db.query(
            LeadSource.name,
            LeadStatus.name,
            func.coalesce(func.sum(Quotation.grand_total), 0),
        )
        .join(Lead, Quotation.lead_id == Lead.id)
        .outerjoin(LeadSource, Lead.source_id == LeadSource.id)
        .outerjoin(LeadStatus, Lead.status_id == LeadStatus.id)
        .filter(_date_filter(start, end))
        .group_by(LeadSource.name, LeadStatus.name)
        .all()
    )
    out: dict[str, dict[str, float]] = {}
    for src, st, amt in q:
        name = src or "Others"
        bucket = out.setdefault(name, {"project_value": 0.0, "sales_amount": 0.0})
        val = float(amt or 0)
        bucket["project_value"] += val
        if st == STATUS_CONVERTED:
            bucket["sales_amount"] += val
    return out


def _ordered_sources(matrix: dict) -> list[str]:
    seen = set()
    ordered = []
    for s in CANONICAL_SOURCES:
        if s in matrix:
            ordered.append(s)
            seen.add(s)
    for s in sorted(matrix.keys()):
        if s not in seen:
            ordered.append(s)
    return ordered


def _source_details_payload(db: Session, start: date | None, end: date | None, mode: str) -> dict:
    """Lead Source report: live current-status counts (same rules as dashboard by-source)."""
    matrix = _by_source_matrix(db, start, end)
    rows = []
    totals = {**_empty_progress_counts(), "lead_value": 0}
    for src in _ordered_sources(matrix):
        m = matrix[src]
        row = {
            "source": src,
            "total": int(m.get("total", 0)),
            "in_followup": int(m.get(STATUS_FOLLOWUP, 0)),
            "meeting": int(m.get(STATUS_MEETING, 0) or m.get("Meeting", 0)),
            "site_visit": int(m.get("Site Visit", 0)),
            "quote_sent": int(m.get(STATUS_QUOTE, 0)),
            "converted": int(m.get(STATUS_CONVERTED, 0)),
            "not_interested": int(sum(m.get(s, 0) for s in STATUS_NOT_INT)),
            "lead_value": _as_rupee(m.get("lead_value", 0)),
        }
        rows.append(row)
        for k in totals:
            totals[k] += row[k]
    return {
        "mode": mode,
        "effective_from": start.isoformat() if start else None,
        "effective_to": end.isoformat() if end else None,
        "rows": rows,
        "totals": totals,
    }


def _product_live_payload(db: Session, start: date | None, end: date | None, mode: str, u: User | None = None) -> dict:
    """Live product funnel: total + progress columns from each lead's *current* status only."""
    rows_by_product: dict[str, dict] = {name: _empty_progress_counts() for name in CANONICAL_PRODUCTS}
    query = (
        db.query(Product.name, LeadStatus.name, func.count(Lead.id))
        .select_from(Lead)
        .outerjoin(Product, Lead.product_id == Product.id)
        .outerjoin(LeadStatus, Lead.status_id == LeadStatus.id)
        .filter(_date_filter(start, end, u))
        .group_by(Product.name, LeadStatus.name)
        .all()
    )
    for product, status, count in query:
        name = product or "Unmapped"
        row = rows_by_product.setdefault(name, _empty_progress_counts())
        n = int(count or 0)
        row["total"] += n
        key = _norm_progress_bucket(status)
        if key:
            row[key] = int(row.get(key, 0)) + n
    value_rows = db.query(Product.name, func.coalesce(func.sum(Lead.lead_value), 0)).select_from(Lead).outerjoin(Product, Lead.product_id == Product.id).filter(_date_filter(start, end, u)).group_by(Product.name).all()
    for product, value in value_rows:
        rows_by_product.setdefault(product or "Unmapped", _empty_progress_counts())["lead_value"] = _as_rupee(value)

    ordered = list(CANONICAL_PRODUCTS) + sorted(p for p in rows_by_product if p not in CANONICAL_PRODUCTS)
    rows = []
    totals = {**_empty_progress_counts(), "lead_value": 0}
    for product in ordered:
        data = rows_by_product[product]
        row = {"product": product, **{k: int(data.get(k, 0)) for k in _empty_progress_counts()}, "lead_value": _as_rupee(data.get("lead_value", 0))}
        rows.append(row)
        for key in totals:
            totals[key] += row[key]
    return {
        "mode": mode,
        "effective_from": start.isoformat() if start else None,
        "effective_to": end.isoformat() if end else None,
        "rows": rows,
        "totals": totals,
    }


def _product_details_payload(db: Session, start: date | None, end: date | None, mode: str, u: User | None = None) -> dict:
    """Product report: same live current-status counts as the dashboard (no progress history)."""
    return _product_live_payload(db, start, end, mode, u)


def _normalize_customer_review(raw: str | None) -> str:
    """Map stored customer_review into A+ / A / B / C (or Unreviewed / Other)."""
    label = (raw or "").strip()
    if not label:
        return "Unreviewed"
    label = CUSTOMER_REVIEW_ALIASES.get(label, label)
    if label in CUSTOMER_REVIEW_ORDER:
        return label
    return "Other"


def _category_details_payload(db: Session, start: date | None, end: date | None, mode: str, u: User | None = None) -> dict:
    """Category funnel: A+ (Immediate), A (3-6 months), B (6-9 months), C (Planning Stage)."""
    rows_by_cat: dict[str, dict] = {name: {"total": 0} for name in CUSTOMER_REVIEW_ORDER}
    query = (
        db.query(Lead.customer_review, LeadStatus.name, func.count(Lead.id))
        .select_from(Lead)
        .outerjoin(LeadStatus, Lead.status_id == LeadStatus.id)
        .filter(_date_filter(start, end, u))
        .group_by(Lead.customer_review, LeadStatus.name)
        .all()
    )
    for review, status, count in query:
        name = _normalize_customer_review(review)
        row = rows_by_cat.setdefault(name, {"total": 0})
        if status:
            row[status] = int(row.get(status, 0)) + int(count)
        row["total"] = int(row.get("total", 0)) + int(count)
    value_rows = db.query(
        Lead.customer_review, Lead.lead_value, Lead.quantity_num,
        Lead.quantity_raw, Lead.price_per_car, Lead.product_raw, Product.name,
    ).outerjoin(
        Product, Lead.product_id == Product.id
    ).filter(_date_filter(start, end, u)).all()
    for review, value, quantity, quantity_raw, stored_price, product_raw, product_name in value_rows:
        category = _normalize_customer_review(review)
        bucket = rows_by_cat.setdefault(category, {"total": 0})
        calculated = value
        if _as_rupee(calculated) == 0:
            resolved_product = product_name or product_raw
            resolved_quantity = quantity if quantity is not None else quantity_raw
            resolved_price = stored_price if stored_price is not None else price_for_product(resolved_product)
            pricing = calc_lead_value(resolved_quantity, resolved_price, product_name=resolved_product)
            calculated = pricing.get("lead_value")
        bucket["lead_value"] = int(bucket.get("lead_value", 0)) + _as_rupee(calculated)
    extras = [name for name in ("Other", "Unreviewed") if name in rows_by_cat and rows_by_cat[name].get("total", 0)]
    ordered = list(CUSTOMER_REVIEW_ORDER) + extras
    rows = []
    totals = {"total": 0, "lead_value": 0, "in_followup": 0, "meeting": 0, "site_visit": 0, "quote_sent": 0, "converted": 0, "not_interested": 0}
    for category in ordered:
        data = rows_by_cat.get(category) or {"total": 0}
        row = {
            "category": category,
            "total": int(data.get("total", 0)),
            "in_followup": int(data.get(STATUS_FOLLOWUP, 0)),
            "meeting": int(data.get("Meeting", 0)),
            "site_visit": int(data.get("Site Visit", 0)),
            "quote_sent": int(data.get(STATUS_QUOTE, 0)),
            "converted": int(data.get(STATUS_CONVERTED, 0)),
            "not_interested": int(sum(data.get(s, 0) for s in STATUS_NOT_INT)),
            "lead_value": _as_rupee(data.get("lead_value", 0)),
        }
        rows.append(row)
        for key in totals:
            totals[key] += row[key]
    return {
        "mode": mode,
        "effective_from": start.isoformat() if start else None,
        "effective_to": end.isoformat() if end else None,
        "rows": rows,
        "totals": totals,
    }


@router.get("/dashboard/by-product")
def by_product(db: Session = Depends(get_db), u: User = Depends(current_user)):
    return _product_live_payload(db, None, None, "custom", u)


@router.get("/dashboard/by-category")
def by_category(db: Session = Depends(get_db), u: User = Depends(current_user)):
    return _category_details_payload(db, None, None, "custom", u)


@router.get("/reports/product-details")
def product_details(db: Session = Depends(get_db), u: User = Depends(current_user), mode: str = Query("custom"), month: str | None = None, week: str | None = None, from_date: str | None = None, to_date: str | None = None):
    _require_reports(u)
    start, end, resolved = _resolve_range(mode, month, from_date, to_date, week)
    return _product_details_payload(db, start, end, resolved)


@router.get("/reports/product-details/export")
def product_details_export(db: Session = Depends(get_db), u: User = Depends(current_user), mode: str = Query("custom"), month: str | None = None, week: str | None = None, from_date: str | None = None, to_date: str | None = None):
    _require_reports(u)
    start, end, resolved = _resolve_range(mode, month, from_date, to_date, week)
    payload = _product_details_payload(db, start, end, resolved)
    headers = ["Product", "Total Leads", "Total Lead Value", "In Followup", "Meeting", "Site Visit", "Quotation sent", "Converted", "Not Interested"]
    body = [[r["product"], r["total"], r["lead_value"], r["in_followup"], r["meeting"], r["site_visit"], r["quote_sent"], r.get("converted", 0), r["not_interested"]] for r in payload["rows"]]
    t = payload["totals"]
    body.append(["TOTAL", t["total"], t["lead_value"], t["in_followup"], t["meeting"], t["site_visit"], t["quote_sent"], t.get("converted", 0), t["not_interested"]])
    return _xlsx_download(
        "product-wise-details.xlsx", headers, body, title="Product-wise Leads",
        column_formats={3: _RUPEE_FORMAT},
    )


@router.get("/reports/dashboard-history")
def dashboard_history_report(
    db: Session = Depends(get_db),
    u: User = Depends(current_user),
    mode: str = Query("custom"),
    month: str | None = None,
    week: str | None = None,
    year: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
):
    """Dashboard layout with full progress/category history counts for the period."""
    _require_reports(u)
    start, end, resolved = _resolve_range(mode, month, from_date, to_date, week, year)
    return _dashboard_history_payload(db, start, end, resolved)


@router.get("/reports/dashboard-history/export")
def dashboard_history_export(
    db: Session = Depends(get_db),
    u: User = Depends(current_user),
    mode: str = Query("custom"),
    month: str | None = None,
    week: str | None = None,
    year: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
):
    _require_reports(u)
    start, end, resolved = _resolve_range(mode, month, from_date, to_date, week, year)
    payload = _dashboard_history_payload(db, start, end, resolved)
    t = payload["tiles"]
    headers = ["Section", "Label", "Total Leads", "In Followup", "Meeting", "Site Visit", "Quotation sent", "Converted", "Not Interested"]
    body: list[list] = [
        ["KPI", "Total Leads", t["total_leads"], "", "", "", "", "", ""],
        ["KPI", "Pending", t["pending"], "", "", "", "", "", ""],
        ["KPI", "In Followup (history)", t["in_followup"], "", "", "", "", "", ""],
        ["KPI", "Meeting (history)", t["meeting"], "", "", "", "", "", ""],
        ["KPI", "Site Visit (history)", t["site_visit"], "", "", "", "", "", ""],
        ["KPI", "Quotation sent (history)", t["quote_sent"], "", "", "", "", "", ""],
        ["KPI", "Converted", t["converted"], "", "", "", "", "", ""],
        ["KPI", "Not Interested (history)", t["not_interested"], "", "", "", "", "", ""],
        ["KPI", "No. of Cars", t["total_cars"], "", "", "", "", "", ""],
        ["KPI", "Total Lead Value", t["total_lead_value"], "", "", "", "", "", ""],
        ["KPI", "Total Quotation Value", t["total_quotation_value"], "", "", "", "", "", ""],
        ["KPI", "Total Converted Value", t["converted_lead_value"], "", "", "", "", "", ""],
    ]
    for r in payload["by_source"]["rows"]:
        body.append(["Source", r["source"], r["total"], r["in_followup"], r["meeting"], r["site_visit"], r["quote_sent"], r["converted"], r["not_interested"]])
    for r in payload["by_product"]["rows"]:
        body.append(["Product", r["product"], r["total"], r["in_followup"], r["meeting"], r["site_visit"], r["quote_sent"], r["converted"], r["not_interested"]])
    for r in payload["by_category"]["rows"]:
        body.append(["Category", r["category"], r["total"], r["in_followup"], r["meeting"], r["site_visit"], r["quote_sent"], r["converted"], r["not_interested"]])
    return _xlsx_download(
        f"dashboard-history-{payload['effective_from'] or 'all'}-to-{payload['effective_to'] or 'all'}.xlsx",
        headers,
        body,
        title="Dashboard History",
    )


@router.get("/reports/category-details")
def category_details(
    db: Session = Depends(get_db),
    u: User = Depends(current_user),
    mode: str = Query("custom"),
    month: str | None = None,
    week: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
):
    _require_reports(u)
    start, end, resolved = _resolve_range(mode, month, from_date, to_date, week)
    return _category_details_payload(db, start, end, resolved)


@router.get("/reports/category-details/export")
def category_details_export(
    db: Session = Depends(get_db),
    u: User = Depends(current_user),
    mode: str = Query("custom"),
    month: str | None = None,
    week: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
):
    _require_reports(u)
    start, end, resolved = _resolve_range(mode, month, from_date, to_date, week)
    payload = _category_details_payload(db, start, end, resolved)
    headers = ["Category", "Total Leads", "Total Lead Value", "In Followup", "Meeting", "Site Visit", "Quotation sent", "Converted", "Not Interested"]
    body = [
        [r["category"], r["total"], r["lead_value"], r["in_followup"], r["meeting"], r["site_visit"], r["quote_sent"], r.get("converted", 0), r["not_interested"]]
        for r in payload["rows"]
    ]
    t = payload["totals"]
    body.append(["TOTAL", t["total"], t["lead_value"], t["in_followup"], t["meeting"], t["site_visit"], t["quote_sent"], t.get("converted", 0), t["not_interested"]])
    return _xlsx_download(
        "category-wise-details.xlsx", headers, body, title="Category-wise Leads",
        column_formats={3: _RUPEE_FORMAT},
    )


@router.get("/reports/source-details")
def source_details(
    db: Session = Depends(get_db),
    u: User = Depends(current_user),
    mode: str = Query("custom"),
    month: str | None = None,
    week: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
):
    _require_reports(u)
    start, end, resolved = _resolve_range(mode, month, from_date, to_date, week)
    return _source_details_payload(db, start, end, resolved)


@router.get("/reports/source-details/export")
def source_details_export(
    db: Session = Depends(get_db),
    u: User = Depends(current_user),
    mode: str = Query("custom"),
    month: str | None = None,
    week: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
):
    _require_reports(u)
    start, end, resolved = _resolve_range(mode, month, from_date, to_date, week)
    payload = _source_details_payload(db, start, end, resolved)
    headers = ["Lead Source", "Total Leads", "Total Lead Value", "In Followup", "Meeting", "Site Visit", "Quotation sent", "Converted", "Not Interested"]
    body = []
    for r in payload["rows"]:
        body.append([
            r["source"], r["total"], r["lead_value"], r["in_followup"], r["meeting"], r["site_visit"], r["quote_sent"], r.get("converted", 0), r["not_interested"],
        ])
    t = payload["totals"]
    body.append([
        "TOTAL", t["total"], t["lead_value"], t["in_followup"], t["meeting"], t["site_visit"], t["quote_sent"], t.get("converted", 0), t["not_interested"],
    ])
    # Meta sheet row for range
    label = f"{payload['effective_from'] or 'all'}_to_{payload['effective_to'] or 'all'}"
    return _xlsx_download(
        f"leads-by-source-{label}.xlsx",
        headers,
        body,
        title="Leads by Source",
        column_formats={3: _RUPEE_FORMAT},
    )


REPORT_TYPES = (
    "source", "product", "category", "lead_value", "quotation",
    "monthly", "detailed", "dashboard_history",
)
REPORT_FILENAMES = {
    "source": "lead-source-report",
    "product": "product-wise-report",
    "category": "category-wise-report",
    "lead_value": "lead-value-report",
    "quotation": "quotation-report",
    "monthly": "monthly-lead-volume",
    "detailed": "detailed-lead-report",
    "dashboard_history": "dashboard-history-report",
}


def build_report_payload(db: Session, u: User, report_type: str, params: dict) -> dict:
    """Build the payload the PDF builder expects from stored string params.

    This is the single source of truth for report data: the /reports/pdf route
    and the background export worker both call it, so a queued PDF is always
    the same report that the on-screen table/Excel download shows.
    """
    if report_type == "monthly":
        from app.services.report_pdf import resolve_monthly_columns

        start, end = _resolve_month_span(params.get("from_month"), params.get("to_month"))
        return {
            "rows": _monthly_rows(db, u, start, end),
            "leads": _monthly_lead_rows(db, u, start, end),
            "columns": [key for key, _ in resolve_monthly_columns(params.get("columns"))],
            "from_month": params.get("from_month"),
            "to_month": params.get("to_month"),
        }
    if report_type == "detailed":
        start, end, resolved = _resolve_detailed_range(
            params.get("mode"), params.get("month"), params.get("week"),
            params.get("from_date"), params.get("to_date"),
            params.get("from_month"), params.get("to_month"), params.get("year"),
        )
        lead_filters = _detailed_lead_filters(
            search=params.get("search", ""),
            status=params.get("status", ""),
            source=params.get("source", ""),
            employee=params.get("employee", ""),
            customer_review=params.get("customer_review", ""),
            sla=params.get("sla", ""),
            starred=params.get("starred", ""),
            sort=params.get("sort", ""),
        )
        from app.services.report_pdf import resolve_detailed_columns

        payload = _detailed_leads_payload(
            db, start, end, params.get("from_month"), params.get("to_month"),
            resolved, lead_filters,
        )
        payload["columns"] = [key for key, _ in resolve_detailed_columns(params.get("columns"))]
        return payload
    start, end, resolved = _resolve_range(
        params.get("mode", "custom"), params.get("month"), params.get("from_date"),
        params.get("to_date"), params.get("week"), params.get("year"),
    )
    if report_type == "dashboard_history":
        return _dashboard_history_payload(db, start, end, resolved)
    if report_type == "lead_value":
        return _lead_value_for_range(db, start, end, resolved, u)
    if report_type == "quotation":
        return _quotation_report_payload(db, start, end, resolved, sort=params.get("sort", ""))
    return {
        "product": _product_details_payload,
        "category": _category_details_payload,
        "source": _source_details_payload,
    }[report_type](db, start, end, resolved)


@router.get("/reports/pdf", status_code=202)
def report_pdf(
    db: Session = Depends(get_db), u: User = Depends(current_user),
    report_type: str = Query(..., pattern="^(" + "|".join(REPORT_TYPES) + ")$"),
    mode: str = Query("custom"), month: str | None = None,
    week: str | None = None,
    year: str | None = None,
    from_date: str | None = None, to_date: str | None = None,
    from_month: str | None = None, to_month: str | None = None,
    sort: str = Query(""),
    columns: str | None = None,
    lead_filters: dict = Depends(_detailed_lead_filters),
):
    """Queue a PDF instead of rendering it inside the HTTP request.

    Rendering a 696-lead report takes ~30s; doing that synchronously makes the
    download fail on any deploy swap, cold start or proxy hiccup. Jobs run in
    the background and are polled/downloaded via /reports/exports/*.
    """
    _require_reports(u)
    from app.services import export_jobs

    params = {
        "report_type": report_type,
        "mode": mode or "",
        "month": month or "",
        "week": week or "",
        "year": year or "",
        "from_date": from_date or "",
        "to_date": to_date or "",
        "from_month": from_month or "",
        "to_month": to_month or "",
        "sort": sort or "",
    }
    if columns:
        params["columns"] = columns
    for key, value in lead_filters.items():
        if value is not None:
            params[key] = str(value)
    job = export_jobs.create_job(u.id, report_type, params)
    return JSONResponse(status_code=202, content={
        "job": job,
        "poll_url": f"/api/reports/exports/{job['id']}",
        "download_url": f"/api/reports/exports/{job['id']}/download",
        "message": "PDF queued — poll the job and download when ready.",
    })


def _product_wise_rows(db: Session, start: date | None = None, end: date | None = None):
    filters = [Lead.is_active.is_(True), NOT_ADDED_PROJECT]
    if start:
        filters.append(Lead.enquiry_date >= start)
    if end:
        filters.append(Lead.enquiry_date <= end)
    counts = dict(
        db.query(Product.name, func.count(Lead.id))
        .outerjoin(Lead, and_(Lead.product_id == Product.id, *filters))
        .group_by(Product.name)
        .all()
    )
    # Always include every canonical product (zeros for unused ones like Pit Stack).
    rows = [{"product": name, "leads": int(counts.get(name, 0) or 0)} for name in CANONICAL_PRODUCTS]
    unmapped = db.query(func.count(Lead.id)).filter(
        Lead.product_id.is_(None), *filters).scalar() or 0
    extras = [
        {"product": name, "leads": int(c or 0)}
        for name, c in counts.items()
        if name and name not in CANONICAL_PRODUCTS and int(c or 0) > 0
    ]
    if unmapped:
        extras.append({"product": "Unmapped", "leads": int(unmapped)})
    extras.sort(key=lambda r: r["leads"], reverse=True)
    return rows + extras


def _category_wise_rows(db: Session, start: date | None = None, end: date | None = None):
    filters = [Lead.is_active.is_(True), NOT_ADDED_PROJECT]
    if start:
        filters.append(Lead.enquiry_date >= start)
    if end:
        filters.append(Lead.enquiry_date <= end)
    raw = (
        db.query(Lead.customer_review, func.count(Lead.id))
        .filter(*filters)
        .group_by(Lead.customer_review)
        .all()
    )
    counts: dict[str, int] = {name: 0 for name in CUSTOMER_REVIEW_ORDER}
    for review, count in raw:
        name = _normalize_customer_review(review)
        counts[name] = int(counts.get(name, 0)) + int(count or 0)
    rows = [{"category": name, "leads": int(counts.get(name, 0) or 0)} for name in CUSTOMER_REVIEW_ORDER]
    for extra in ("Other", "Unreviewed"):
        if counts.get(extra):
            rows.append({"category": extra, "leads": int(counts[extra])})
    return rows


def _source_wise_rows(db: Session):
    matrix = _by_source_matrix(db)
    return [{"source": name, "leads": matrix[name]["total"]} for name in _ordered_sources(matrix)]


def _customer_review_rows(db: Session):
    rows = dict(
        db.query(Lead.customer_review, func.count(Lead.id))
        .filter(Lead.is_active.is_(True), NOT_ADDED_PROJECT)
        .group_by(Lead.customer_review)
        .all()
    )
    # Fold legacy labels into "C (Planning Stage)"
    for old, new in CUSTOMER_REVIEW_ALIASES.items():
        if old in rows:
            rows[new] = int(rows.get(new, 0) or 0) + int(rows.pop(old) or 0)
    allowed = set(CUSTOMER_REVIEW_ORDER)
    out = [{"customer_review": label, "leads": int(rows.get(label, 0) or 0)} for label in CUSTOMER_REVIEW_ORDER]
    other = sum(int(c or 0) for label, c in rows.items() if label and label not in allowed)
    blank = int(rows.get("", 0) or 0)
    if other:
        out.append({"customer_review": "Other", "leads": other})
    if blank:
        out.append({"customer_review": "Unreviewed", "leads": blank})
    return out


@router.get("/reports/product-wise")
def product_wise(
    db: Session = Depends(get_db), u: User = Depends(current_user),
    mode: str = Query("custom"), month: str | None = None,
    week: str | None = None,
    from_date: str | None = None, to_date: str | None = None,
):
    _require_reports(u)
    start, end, _ = _resolve_range(mode, month, from_date, to_date, week)
    return _product_wise_rows(db, start, end)


@router.get("/reports/product-wise/export")
def product_wise_export(
    db: Session = Depends(get_db), u: User = Depends(current_user),
    mode: str = Query("custom"), month: str | None = None,
    week: str | None = None,
    from_date: str | None = None, to_date: str | None = None,
):
    _require_reports(u)
    start, end, _ = _resolve_range(mode, month, from_date, to_date, week)
    rows = _product_wise_rows(db, start, end)
    return _xlsx_download(
        f"product-wise-report-{start or 'all'}-to-{end or 'all'}.xlsx",
        ["Product", "Leads"],
        [[r["product"], r["leads"]] for r in rows],
        title="Product-wise Leads",
    )


@router.get("/reports/category-wise")
def category_wise(
    db: Session = Depends(get_db), u: User = Depends(current_user),
    mode: str = Query("custom"), month: str | None = None,
    week: str | None = None,
    from_date: str | None = None, to_date: str | None = None,
):
    _require_reports(u)
    start, end, _ = _resolve_range(mode, month, from_date, to_date, week)
    return _category_wise_rows(db, start, end)


@router.get("/reports/category-wise/export")
def category_wise_export(
    db: Session = Depends(get_db), u: User = Depends(current_user),
    mode: str = Query("custom"), month: str | None = None,
    week: str | None = None,
    from_date: str | None = None, to_date: str | None = None,
):
    _require_reports(u)
    start, end, _ = _resolve_range(mode, month, from_date, to_date, week)
    rows = _category_wise_rows(db, start, end)
    return _xlsx_download(
        f"category-wise-report-{start or 'all'}-to-{end or 'all'}.xlsx",
        ["Category", "Leads"],
        [[r["category"], r["leads"]] for r in rows],
        title="Category-wise Leads",
    )


@router.get("/reports/source-wise")
def source_wise(db: Session = Depends(get_db), u: User = Depends(current_user)):
    _require_reports(u)
    return _source_wise_rows(db)


@router.get("/reports/source-wise/export")
def source_wise_export(db: Session = Depends(get_db), u: User = Depends(current_user)):
    _require_reports(u)
    rows = _source_wise_rows(db)
    return _xlsx_download(
        "source-wise-report.xlsx",
        ["Lead Source", "Leads"],
        [[r["source"], r["leads"]] for r in rows],
    )


@router.get("/reports/customer-review")
def customer_review_wise(db: Session = Depends(get_db), u: User = Depends(current_user)):
    _require_reports(u)
    return _customer_review_rows(db)


@router.get("/reports/customer-review/export")
def customer_review_wise_export(db: Session = Depends(get_db), u: User = Depends(current_user)):
    _require_reports(u)
    rows = _customer_review_rows(db)
    return _xlsx_download(
        "customer-review-report.xlsx",
        ["Customer Review", "Leads"],
        [[r["customer_review"], r["leads"]] for r in rows],
        title="Customer Review",
    )


@router.get("/reports/employee-wise")
def employee_wise(db: Session = Depends(get_db), u: User = Depends(current_user)):
    _require_reports(u)
    rows = db.query(User.name, func.count(Lead.id)).join(
        Lead, Lead.primary_employee_id == User.id, isouter=True).group_by(User.name).all()
    return [{"employee": n, "assigned": c} for n, c in rows]


def _parse_year_month(value: str | None, field: str) -> tuple[int, int] | None:
    if not value:
        return None
    try:
        y, m = map(int, value.split("-")[:2])
        if m < 1 or m > 12:
            raise ValueError
        return y, m
    except Exception as exc:
        raise HTTPException(400, f"Invalid {field}. Use YYYY-MM") from exc


def _resolve_month_span(from_month: str | None, to_month: str | None) -> tuple[date | None, date | None]:
    """Optional inclusive month range (YYYY-MM → YYYY-MM)."""
    start_ym = _parse_year_month(from_month, "from_month")
    end_ym = _parse_year_month(to_month, "to_month")
    if not start_ym and not end_ym:
        return None, None
    if start_ym and not end_ym:
        end_ym = start_ym
    if end_ym and not start_ym:
        start_ym = end_ym
    assert start_ym and end_ym
    if start_ym > end_ym:
        raise HTTPException(400, "from_month must be on or before to_month")
    start = date(start_ym[0], start_ym[1], 1)
    end = date(end_ym[0], end_ym[1], monthrange(end_ym[0], end_ym[1])[1])
    return start, end


def _monthly_rows(db: Session, u: User | None = None, start: date | None = None, end: date | None = None):
    filters = [Lead.is_active.is_(True), NOT_ADDED_PROJECT, Lead.enquiry_date.isnot(None), *_emp_clauses(u)]
    if start:
        filters.append(Lead.enquiry_date >= start)
    if end:
        filters.append(Lead.enquiry_date <= end)
    rows = (db.query(Lead, LeadStatus.name, LeadSource.name, Product.name)
            .outerjoin(LeadStatus, Lead.status_id == LeadStatus.id)
            .outerjoin(LeadSource, Lead.source_id == LeadSource.id)
            .outerjoin(Product, Lead.product_id == Product.id)
            .filter(*filters)
            .order_by(Lead.enquiry_date)
            .all())
    grouped = {}
    for lead, status_name, source_name, product_name in rows:
        dt = lead.enquiry_date
        # strftime('%b-%y') raises on Windows for years < 1900 (bad Excel dates
        # like 1899-12-30), so build the label without strftime.
        key = f"{dt.year:04d}-{dt.month:02d}"
        label = f"{month_abbr[dt.month]}-{dt.year % 100:02d}"
        item = grouped.setdefault(key, {
            "month_key": key, "month": label, "leads": 0,
            "lead_value": 0,
            "in_followup": 0, "meeting": 0, "site_visit": 0,
            "quotation_sent": 0, "not_interested": 0,
            "sources": set(), "products": set(),
        })
        item["leads"] += 1
        item["lead_value"] += _as_rupee(lead.lead_value)
        if source_name: item["sources"].add(source_name)
        if product_name: item["products"].add(product_name)
        if status_name == STATUS_FOLLOWUP: item["in_followup"] += 1
        elif status_name == "Meeting": item["meeting"] += 1
        elif status_name == "Site Visit": item["site_visit"] += 1
        elif status_name == STATUS_QUOTE: item["quotation_sent"] += 1
        elif status_name in STATUS_NOT_INT: item["not_interested"] += 1
    result = []
    for key in sorted(grouped):
        item = grouped[key]
        item["sources"] = ", ".join(sorted(item["sources"])) or "—"
        item["products"] = ", ".join(sorted(item["products"])) or "—"
        result.append(item)
    return result


def _monthly_lead_rows(db: Session, u: User | None = None, start: date | None = None, end: date | None = None):
    """One row per lead in the month range, for the Monthly Lead Volume table."""
    filters = [Lead.is_active.is_(True), NOT_ADDED_PROJECT, Lead.enquiry_date.isnot(None), *_emp_clauses(u)]
    if start:
        filters.append(Lead.enquiry_date >= start)
    if end:
        filters.append(Lead.enquiry_date <= end)
    rows = (db.query(Lead, LeadStatus.name, LeadSource.name, Product.name, User.name)
            .outerjoin(LeadStatus, Lead.status_id == LeadStatus.id)
            .outerjoin(LeadSource, Lead.source_id == LeadSource.id)
            .outerjoin(Product, Lead.product_id == Product.id)
            .outerjoin(User, Lead.primary_employee_id == User.id)
            .filter(*filters)
            .order_by(Lead.enquiry_date, Lead.enquiry_number)
            .all())
    result = []
    for lead, status_name, source_name, product_name, employee_name in rows:
        cars = (lead.quantity_raw or "").strip()
        if not cars and lead.quantity_num is not None:
            cars = str(int(lead.quantity_num))
        result.append({
            "enquiry": lead.enquiry_number or "—",
            "lead": lead.customer_name or "—",
            "company": lead.company_name or "—",
            "cars": cars or "—",
            "lead_value": _as_rupee(lead.lead_value),
            # Blank (not "—") when no quotation was sent, so the cell stays empty.
            "quotation_value": _as_rupee(lead.quotation_value) if lead.quotation_value else "",
            "assigned": employee_name or "Unassigned",
            "status": status_name or "—",
            "product": product_name or "—",
            "category": (lead.customer_review or "").strip() or "Uncategorised",
            "source": source_name or "—",
        })
    return result


@router.get("/reports/monthly")
def monthly(
    db: Session = Depends(get_db), u: User = Depends(current_user),
    from_month: str | None = None, to_month: str | None = None,
):
    _require_reports(u)
    start, end = _resolve_month_span(from_month, to_month)
    return {
        "months": _monthly_rows(db, u, start, end),
        "leads": _monthly_lead_rows(db, u, start, end),
    }


@router.get("/reports/monthly/export")
def monthly_export(
    db: Session = Depends(get_db), u: User = Depends(current_user),
    from_month: str | None = None, to_month: str | None = None,
    columns: str | None = None,
):
    from app.services.report_pdf import resolve_monthly_columns

    _require_reports(u)
    start, end = _resolve_month_span(from_month, to_month)
    cols = resolve_monthly_columns(columns)
    keys = [key for key, _ in cols]
    leads = _monthly_lead_rows(db, u, start, end)
    rows = [[r[key] for key in keys] for r in leads]
    total_row = [""] * len(keys)
    total_row[0] = f"TOTAL · {len(leads)} leads"
    column_formats = {}
    for money_key in ("lead_value", "quotation_value"):
        if money_key in keys:
            total_row[keys.index(money_key)] = sum(int(r[money_key] or 0) for r in leads)
            column_formats[keys.index(money_key) + 1] = _RUPEE_FORMAT
    rows.append(total_row)
    return _xlsx_download(
        "monthly-lead-volume.xlsx",
        [label for _, label in cols],
        rows,
        title="Monthly Volume",
        column_formats=column_formats,
    )


def _money_cell(n) -> str | None:
    if n is None or n == "":
        return None
    try:
        return str(int(round(float(n))))
    except (TypeError, ValueError):
        return None


def _money_number(n) -> int | str:
    """Numeric money cell for Excel (stays summable); "—" when absent."""
    try:
        return int(round(float(n)))
    except (TypeError, ValueError):
        return "—"


def _numbered_lines(values: list[str]) -> str:
    cleaned = [str(v).strip() for v in values if v is not None and str(v).strip()]
    if not cleaned:
        return "—"
    if len(cleaned) == 1:
        return cleaned[0]
    return "\n".join(f"{i}. {v}" for i, v in enumerate(cleaned, 1))


def _progress_ordinal(n: int) -> str:
    mod100 = n % 100
    suffix = "th" if 11 <= mod100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _labeled_progress(values: list[str]) -> list[str]:
    repeatable = {"In Followup", "Meeting", "Site Visit", "Quotation sent"}
    counts: dict[str, int] = defaultdict(int)
    labeled = []
    for value in values:
        action = str(value or "").strip()
        if action in repeatable:
            counts[action] += 1
            name = "Followup" if action == "In Followup" else action
            labeled.append(f"{_progress_ordinal(counts[action])} {name}")
        else:
            labeled.append(action)
    return labeled


def _resolve_detailed_range(
    mode: str | None,
    month: str | None,
    week: str | None,
    from_date: str | None,
    to_date: str | None,
    from_month: str | None,
    to_month: str | None,
    year: str | None = None,
) -> tuple[date | None, date | None, str]:
    """Weekly / monthly / custom for Detailed Lead Report (falls back to from_month–to_month)."""
    mode_l = (mode or "custom").lower().strip()
    if mode_l in ("week", "weekly", "week-wise"):
        return _resolve_range("week", None, from_date, to_date, week)
    if mode_l in ("month", "monthly", "month-wise"):
        return _resolve_range("month", month or from_month, None, None, None)
    if mode_l in ("year", "yearly", "year-wise"):
        return _resolve_range("year", year=year)
    if from_date or to_date:
        return _resolve_range("custom", None, from_date, to_date, None)
    if from_month or to_month:
        start, end = _resolve_month_span(from_month, to_month)
        return start, end, "month"
    return _resolve_range("custom", None, None, None, None)


def _detailed_leads_payload(
    db: Session,
    start: date | None,
    end: date | None,
    from_month: str | None = None,
    to_month: str | None = None,
    mode: str = "month",
    lead_filters: dict | None = None,
) -> dict:
    """Row-level lead details (same fields as the Leads page) for a date span.

    ``lead_filters`` mirrors the Leads page filters (search, status, source,
    category, lead status, starred, sort) so the table, Excel and PDF agree.
    """
    lf = lead_filters or {}
    search = str(lf.get("search") or "").strip()
    status_id = lf.get("status")
    source_id = lf.get("source")
    employee_id = lf.get("employee")
    customer_review = str(lf.get("customer_review") or "").strip()
    sla = str(lf.get("sla") or "").strip()
    starred = bool(lf.get("starred"))
    sort_key = str(lf.get("sort") or "").strip().lower()

    filters = [Lead.is_active.is_(True), NOT_ADDED_PROJECT]
    if start:
        filters.append(Lead.enquiry_date >= start)
    if end:
        filters.append(Lead.enquiry_date <= end)
    if search:
        like = f"%{_escape_like(search)}%"
        filters.append(or_(
            Lead.customer_name.ilike(like, escape="\\"),
            Lead.company_name.ilike(like, escape="\\"),
            Lead.contact_number.ilike(like, escape="\\"),
            Lead.enquiry_number.ilike(like, escape="\\"),
            Lead.email.ilike(like, escape="\\"),
            Lead.city.ilike(like, escape="\\"),
        ))
    if status_id:
        filters.append(Lead.status_id == status_id)
    if source_id:
        filters.append(Lead.source_id == source_id)
    if employee_id:
        filters.append(Lead.primary_employee_id == employee_id)
    if customer_review:
        filters.append(Lead.customer_review == customer_review)
    if sla == "NOT_INTERESTED":
        filters.append(Lead.status_id.in_(
            select(LeadStatus.id).where(LeadStatus.name.in_(STATUS_NOT_INT))
        ))
    elif sla:
        filters.append(Lead.sla_state == sla)
    if starred:
        filters.append(Lead.is_starred.is_(True))
    q = (
        db.query(
            Lead,
            LeadStatus.name,
            LeadSource.name,
            Product.name,
            User.name,
        )
        .outerjoin(LeadStatus, Lead.status_id == LeadStatus.id)
        .outerjoin(LeadSource, Lead.source_id == LeadSource.id)
        .outerjoin(Product, Lead.product_id == Product.id)
        .outerjoin(User, Lead.primary_employee_id == User.id)
        .filter(*filters)
    )
    if sort_key in ("lead_value", "lead_value_asc"):
        q = q.order_by(Lead.lead_value.asc().nullslast(), Lead.updated_at.desc(), Lead.id.desc())
    elif sort_key in ("lead_value_desc", "-lead_value"):
        q = q.order_by(Lead.lead_value.desc().nullslast(), Lead.updated_at.desc(), Lead.id.desc())
    else:
        q = q.order_by(Lead.enquiry_date.desc(), Lead.enquiry_number)
    leads = q.all()
    lead_ids = [lead.id for lead, *_ in leads]
    history_by_lead: dict = defaultdict(list)
    if lead_ids:
        activities = (
            db.query(LeadActivity)
            .filter(
                LeadActivity.lead_id.in_(lead_ids),
                LeadActivity.activity_type == "Work Progress",
            )
            .order_by(LeadActivity.activity_at.asc())
            .all()
        )
        for a in activities:
            history_by_lead[a.lead_id].append({
                "id": str(a.id),
                "remarks": (a.notes or "").strip(),
                "category": (a.customer_review or "").strip(),
                "progress": (a.outcome or "").strip(),
                "quotation_value": _money_cell(a.quotation_value),
                "reminder_date": a.reminder_date.isoformat() if a.reminder_date else None,
                "reminder_done": bool(getattr(a, "reminder_done", False)),
                "at": a.activity_at.isoformat() if a.activity_at else None,
            })

    rows = []
    for lead, status_name, source_name, product_name, employee_name in leads:
        status = status_name or "—"
        if status == STATUS_NEW and lead.primary_employee_id:
            status = STATUS_ASSIGNED
        history = history_by_lead.get(lead.id) or []
        if history:
            categories = [h["category"] for h in history]
            remarks = [h["remarks"] for h in history]
            progress = _labeled_progress([h["progress"] for h in history])
            # Prefer latest quotation from history when present
            quote_vals = [h["quotation_value"] for h in history if h.get("quotation_value")]
            quotation_value = quote_vals[-1] if quote_vals else _money_cell(lead.quotation_value)
        else:
            categories = [lead.customer_review or ""]
            remarks = [(lead.employee_remarks or "").strip()]
            progress = [status if status != "—" else ""]
            quotation_value = _money_cell(lead.quotation_value)
        rows.append({
            "enquiry_number": lead.enquiry_number or "—",
            "enquiry_date": lead.enquiry_date.isoformat() if lead.enquiry_date else "—",
            "customer_name": lead.customer_name or "—",
            "company_name": lead.company_name or "—",
            "city": lead.city or "—",
            "contact_number": lead.contact_number or "—",
            "email": lead.email or "—",
            "cars": lead.quantity_raw or ("—" if lead.quantity_num is None else str(int(lead.quantity_num))),
            "product": product_name or lead.product_raw or "—",
            "source": source_name or "—",
            "status": status,
            "category": _numbered_lines(categories),
            "remarks": _numbered_lines(remarks),
            "progress": _numbered_lines(progress),
            "work_history": history,
            "employee": employee_name or "Unassigned",
            "lead_value": _money_cell(lead.lead_value),
            "quotation_value": quotation_value,
        })
    return {
        "mode": mode,
        "from_month": from_month,
        "to_month": to_month,
        "effective_from": start.isoformat() if start else None,
        "effective_to": end.isoformat() if end else None,
        "filters": _detailed_filter_labels(db, lf),
        "count": len(rows),
        "rows": rows,
    }


def _detailed_filter_labels(db: Session, lf: dict) -> dict:
    """Human readable summary of the applied lead filters (for UI + PDF)."""
    labels: dict = {}
    search = str(lf.get("search") or "").strip()
    if search:
        labels["search"] = search
    status_id = lf.get("status")
    if status_id:
        row = db.query(LeadStatus.name).filter(LeadStatus.id == status_id).first()
        labels["status"] = row[0] if row else str(status_id)
    source_id = lf.get("source")
    if source_id:
        row = db.query(LeadSource.name).filter(LeadSource.id == source_id).first()
        labels["source"] = row[0] if row else str(source_id)
    employee_id = lf.get("employee")
    if employee_id:
        row = db.query(User.name).filter(User.id == employee_id).first()
        labels["employee"] = row[0] if row else str(employee_id)
    if lf.get("customer_review"):
        labels["category"] = lf["customer_review"]
    sla = str(lf.get("sla") or "").strip()
    if sla:
        labels["lead_status"] = {"PENDING": "Pending", "COMPLETED": "Completed", "NOT_INTERESTED": "Not Interested"}.get(sla, sla)
    if lf.get("starred"):
        labels["starred"] = "Starred only"
    sort_key = str(lf.get("sort") or "").strip().lower()
    if sort_key:
        labels["sort"] = {"lead_value": "Lead value: low to high", "lead_value_asc": "Lead value: low to high",
                          "lead_value_desc": "Lead value: high to low", "-lead_value": "Lead value: high to low"}.get(sort_key, sort_key)
    return labels


@router.get("/reports/detailed-leads")
def detailed_leads(
    db: Session = Depends(get_db), u: User = Depends(current_user),
    mode: str = Query("custom"),
    month: str | None = None,
    week: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    from_month: str | None = None,
    to_month: str | None = None,
    year: str | None = None,
    lead_filters: dict = Depends(_detailed_lead_filters),
):
    _require_reports(u)
    start, end, resolved = _resolve_detailed_range(mode, month, week, from_date, to_date, from_month, to_month, year)
    return _detailed_leads_payload(db, start, end, from_month, to_month, resolved, lead_filters)


@router.get("/reports/detailed-leads/export")
def detailed_leads_export(
    db: Session = Depends(get_db), u: User = Depends(current_user),
    mode: str = Query("custom"),
    month: str | None = None,
    week: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    from_month: str | None = None,
    to_month: str | None = None,
    year: str | None = None,
    columns: str | None = None,
    lead_filters: dict = Depends(_detailed_lead_filters),
):
    from app.services.report_pdf import DETAILED_MONEY_KEYS, resolve_detailed_columns

    _require_reports(u)
    start, end, resolved = _resolve_detailed_range(mode, month, week, from_date, to_date, from_month, to_month, year)
    payload = _detailed_leads_payload(db, start, end, from_month, to_month, resolved, lead_filters)
    cols = resolve_detailed_columns(columns)
    keys = [key for key, _ in cols]
    headers = [label for _, label in cols]
    body = [[
        _money_number(r[key]) if key in DETAILED_MONEY_KEYS else r[key]
        for key in keys
    ] for r in payload["rows"]]
    column_formats = {
        keys.index(money_key) + 1: _RUPEE_FORMAT
        for money_key in DETAILED_MONEY_KEYS if money_key in keys
    }
    return _xlsx_download(
        "detailed-lead-report.xlsx", headers, body, title="Detailed Lead Report",
        column_formats=column_formats,
    )


COMPARISON_CATEGORIES = ["A+ (Immediate)", "A (3-6 months)", "B (6-9 months)", "C (plan stage)"]
COMPARISON_ACTIONS = [
    "New Lead", "Assigned", "In Followup", "Meeting", "Site Visit", "Quotation sent", "Converted", "Not Interested",
]
_SLICE_STATUSES = (
    "New Lead", "Assigned", "In Followup", "Meeting", "Site Visit", "Quotation sent", "Converted", "Not Interested",
)


def _shift_months(d: date, months: int) -> date:
    month = d.month - months
    year = d.year
    while month <= 0:
        month += 12
        year -= 1
    last = monthrange(year, month)[1]
    return date(year, month, min(d.day, last))


def _comparison_windows(year: int | None, months: int | None) -> tuple[date, date, date, date, str, str]:
    today = date.today()
    if months:
        months = max(1, min(int(months), 24))
        current_end = today
        anchor = _shift_months(today, months - 1)
        current_start = date(anchor.year, anchor.month, 1)
        previous_end = current_start - timedelta(days=1)
        prev_anchor = _shift_months(previous_end, months - 1)
        previous_start = date(prev_anchor.year, prev_anchor.month, 1)
        return current_start, current_end, previous_start, previous_end, f"Last {months} months", f"Previous {months} months"
    chosen = year or today.year
    current_start, current_end = date(chosen, 1, 1), date(chosen, 12, 31)
    if chosen == today.year:
        current_end = today
    previous_start, previous_end = date(chosen - 1, 1, 1), date(chosen - 1, 12, 31)
    return current_start, current_end, previous_start, previous_end, str(chosen), str(chosen - 1)


def _lead_status_label(status_name: str | None, employee_id) -> str:
    status = status_name or ""
    if status == STATUS_NEW and employee_id:
        return STATUS_ASSIGNED
    if status in STATUS_NOT_INT:
        return "Not Interested"
    return status or "—"


def _status_bucket() -> dict:
    return {"total": 0, **{name: 0 for name in _SLICE_STATUSES}}


def _comparison_slice(db: Session, start: date, end: date, category: str | None, work_action: str | None) -> dict:
    rows = (
        db.query(Lead, LeadStatus.name, LeadSource.name, Product.name)
        .outerjoin(LeadStatus, Lead.status_id == LeadStatus.id)
        .outerjoin(LeadSource, Lead.source_id == LeadSource.id)
        .outerjoin(Product, Lead.product_id == Product.id)
        .filter(Lead.is_active.is_(True), NOT_ADDED_PROJECT, Lead.enquiry_date >= start, Lead.enquiry_date <= end)
        .all()
    )
    by_category = {name: {"leads": 0, "lead_value": 0, "quotation_sent": 0, "quotation_value": 0} for name in COMPARISON_CATEGORIES}
    by_action = {name: {"leads": 0, "lead_value": 0, "quotation_sent": 0, "quotation_value": 0} for name in COMPARISON_ACTIONS}
    by_source = {name: _status_bucket() for name in CANONICAL_SOURCES}
    by_product = {name: _status_bucket() for name in CANONICAL_PRODUCTS}
    leads = lead_value = quotation_value = quotation_sent = 0
    for lead, status_name, source_name, product_name in rows:
        status = _lead_status_label(status_name, lead.primary_employee_id)
        cat = (lead.customer_review or "").strip()
        if category and cat != category:
            continue
        if work_action and status != work_action:
            continue
        value = int(round(float(lead.lead_value or 0)))
        quote = int(round(float(lead.quotation_value or 0)))
        sent = 1 if status == STATUS_QUOTE else 0
        leads += 1
        lead_value += value
        quotation_value += quote
        quotation_sent += sent
        if cat in by_category:
            by_category[cat]["leads"] += 1
            by_category[cat]["lead_value"] += value
            by_category[cat]["quotation_sent"] += sent
            by_category[cat]["quotation_value"] += quote
        if status in by_action:
            by_action[status]["leads"] += 1
            by_action[status]["lead_value"] += value
            by_action[status]["quotation_sent"] += sent
            by_action[status]["quotation_value"] += quote
        source = canonical_source(source_name or "")
        product = product_name or "Unmapped"
        by_source.setdefault(source, _status_bucket())
        by_product.setdefault(product, _status_bucket())
        for bucket in (by_source[source], by_product[product]):
            bucket["total"] += 1
            if status in _SLICE_STATUSES:
                bucket[status] += 1
    source_order = list(CANONICAL_SOURCES) + sorted(name for name in by_source if name not in CANONICAL_SOURCES)
    product_order = list(CANONICAL_PRODUCTS) + sorted(name for name in by_product if name not in CANONICAL_PRODUCTS)
    return {
        "from": start.isoformat(),
        "to": end.isoformat(),
        "leads": leads,
        "lead_value": lead_value,
        "quotation_sent": quotation_sent,
        "quotation_value": quotation_value,
        "by_category": [{"name": name, **stats} for name, stats in by_category.items()],
        "by_action": [{"name": name, **stats} for name, stats in by_action.items()],
        "by_source": [{"name": name, **by_source[name]} for name in source_order],
        "by_product": [{"name": name, **by_product[name]} for name in product_order],
    }


@router.get("/dashboard/comparison")
def dashboard_comparison(
    db: Session = Depends(get_db), u: User = Depends(current_user),
    year: int | None = None,
    months: int | None = Query(None, ge=1, le=24),
    category: str | None = None,
    work_action: str | None = None,
):
    if not u.role or u.role.name != "ADMIN":
        raise HTTPException(403, "Comparison is available to admins")
    if category and category not in COMPARISON_CATEGORIES:
        raise HTTPException(400, "Unknown category")
    if work_action and work_action not in COMPARISON_ACTIONS:
        raise HTTPException(400, "Unknown work action")
    cur_start, cur_end, prev_start, prev_end, cur_label, prev_label = _comparison_windows(year, months)
    years = [
        int(y) for (y,) in db.query(func.extract("year", Lead.enquiry_date))
        .filter(Lead.enquiry_date.isnot(None))
        .distinct()
        .all()
        if y is not None
    ]
    this_year = date.today().year
    if this_year not in years:
        years.append(this_year)
    return {
        "current_label": cur_label,
        "previous_label": prev_label,
        "years": sorted(set(years), reverse=True),
        "categories": COMPARISON_CATEGORIES,
        "work_actions": COMPARISON_ACTIONS,
        "current": _comparison_slice(db, cur_start, cur_end, category, work_action),
        "previous": _comparison_slice(db, prev_start, prev_end, category, work_action),
    }


@router.get("/masters")
def masters(db: Session = Depends(get_db), u: User = Depends(current_user)):
    from sqlalchemy.orm import joinedload
    from app.models import Role
    staff = (
        db.query(User)
        .join(Role, User.role_id == Role.id)
        .filter(User.is_active.is_(True), Role.name == "EMPLOYEE")
        .options(joinedload(User.role))
        .order_by(User.name)
        .all()
    )
    products = (
        db.query(Product)
        .filter_by(is_active=True)
        .order_by(Product.name)
        .all()
    )
    # Keep canonical order for the 7 parking products
    order = {n: i for i, n in enumerate(CANONICAL_PRODUCTS)}
    products.sort(key=lambda p: order.get(p.name, 100 + hash(p.name) % 50))
    return {
        "sources": [{"id": str(s.id), "name": s.name} for s in db.query(LeadSource).filter_by(is_active=True).all()],
        "products": [
            {
                "id": str(p.id),
                "name": p.name,
                "price_per_car": int(round(float(p.price_per_car or PRODUCT_PRICES.get(p.name, 0) or 0))),
                "gst_percent": 18,
            }
            for p in products
            if p.name in PRODUCT_PRICES
        ],
        "statuses": [{"id": str(s.id), "name": s.name} for s in db.query(LeadStatus).order_by(LeadStatus.sort_order).all()],
        "customer_reviews": CUSTOMER_REVIEW_ORDER,
        "employees": [{"id": str(e.id), "name": e.name} for e in staff],
    }


@router.get("/dashboard/login-pulse")
def login_pulse(
    db: Session = Depends(get_db),
    u: User = Depends(current_user),
    limit: int = Query(8, ge=1, le=20),
):
    """Lightweight one-shot payload for the employee login popup.

    Single fast call replacing the old 2x GET /leads full-list fetch.
    Buckets (only the caller's own active leads, priority-deduped
    overdue > reminders > new):
    - overdue:   sla_state == OVERDUE
    - reminders: lead reminder_date <= today (IST) and not done, not COMPLETED
    - new:       PENDING SLA and never contacted (newly assigned)
    """
    empty = {
        "overdue": {"total": 0, "rows": []},
        "reminders": {"total": 0, "rows": []},
        "new": {"total": 0, "rows": []},
    }
    if not _is_employee(u):
        return empty
    try:
        from zoneinfo import ZoneInfo
        today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    except Exception:
        today = date.today()
    mine = [Lead.is_active.is_(True), NOT_ADDED_PROJECT, Lead.primary_employee_id == u.id]

    # 1. Overdue ids first (for priority dedup).
    overdue_ids = [
        r[0]
        for r in db.query(Lead.id)
        .filter(*mine, Lead.sla_state == "OVERDUE")
        .all()
    ]
    overdue_set = set(overdue_ids)

    # 2. Reminder ids (excluding overdue).
    rem_q = db.query(Lead.id).filter(
        *mine,
        Lead.sla_state != "COMPLETED",
        Lead.reminder_date.isnot(None),
        Lead.reminder_date <= today,
        Lead.reminder_done.is_(False),
    )
    if overdue_set:
        rem_q = rem_q.filter(~Lead.id.in_(overdue_set))
    reminder_ids = [r[0] for r in rem_q.all()]
    reminder_set = set(reminder_ids)

    # 3. New/pending ids (excluding overdue + reminders).
    excluded = overdue_set | reminder_set
    new_q = db.query(Lead.id).filter(
        *mine,
        Lead.sla_state == "PENDING",
        Lead.first_contact_at.is_(None),
    )
    if excluded:
        new_q = new_q.filter(~Lead.id.in_(excluded))
    new_ids = [r[0] for r in new_q.all()]
    # new_set not needed further (lowest priority)

    def _rows(ids: list, order_col, order_desc: bool = False):
        if not ids:
            return []
        q = db.query(Lead).filter(Lead.id.in_(ids))
        if order_desc:
            q = q.order_by(order_col.desc().nullslast(), Lead.updated_at.desc())
        else:
            q = q.order_by(order_col.asc().nullsfirst(), Lead.updated_at.desc())
        return q.limit(limit).all()

    overdue_rows = _rows(overdue_ids, Lead.sla_deadline)
    reminder_rows = _rows(reminder_ids, Lead.reminder_date)
    new_rows = _rows(new_ids, Lead.enquiry_date, order_desc=True)

    shown = overdue_rows + reminder_rows + new_rows
    shown_ids = [x.id for x in shown]
    # Latest Work Progress remark per lead (fallback: employee_remarks).
    remark_by_lead: dict = {}
    assign_by_lead: dict = {}
    if shown_ids:
        acts = (
            db.query(LeadActivity)
            .filter(
                LeadActivity.lead_id.in_(shown_ids),
                LeadActivity.activity_type == "Work Progress",
            )
            .order_by(LeadActivity.activity_at.asc())
            .all()
        )
        for a in acts:
            if (a.notes or "").strip():
                remark_by_lead[a.lead_id] = (a.notes or "").strip()
        assigns = (
            db.query(LeadAssignment)
            .filter(
                LeadAssignment.lead_id.in_(shown_ids),
                LeadAssignment.is_current.is_(True),
            )
            .all()
        )
        for a in assigns:
            assign_by_lead[a.lead_id] = a.assigned_at

    def _item(lead: Lead) -> dict:
        assigned_at = assign_by_lead.get(lead.id)
        return {
            "id": str(lead.id),
            "enquiry_number": lead.enquiry_number,
            "customer_name": lead.customer_name or "—",
            "remarks": remark_by_lead.get(lead.id, (lead.employee_remarks or "").strip()),
            "reminder_date": lead.reminder_date.isoformat() if lead.reminder_date else None,
            "sla_deadline": lead.sla_deadline.isoformat() if lead.sla_deadline else None,
            "enquiry_date": str(lead.enquiry_date) if lead.enquiry_date else None,
            "assigned_at": assigned_at.isoformat() if assigned_at else None,
        }

    return {
        "overdue": {"total": len(overdue_ids), "rows": [_item(x) for x in overdue_rows]},
        "reminders": {"total": len(reminder_ids), "rows": [_item(x) for x in reminder_rows]},
        "new": {"total": len(new_ids), "rows": [_item(x) for x in new_rows]},
    }


@router.get("/dashboard/reminder-pulse")
def reminder_pulse(
    db: Session = Depends(get_db),
    u: User = Depends(current_user),
    limit: int = Query(20, ge=1, le=50),
):
    """Hourly polling payload for the employee reminder popup.

    Today's remainder only: own active leads where
    reminder_date <= today (IST) and reminder_done is False.
    Returns reminder_date + lead name + enquiry no per row.
    Silent (empty) when nothing is due so the frontend stays quiet.
    """
    empty = {"total": 0, "rows": []}
    if not _is_employee(u):
        return empty
    try:
        from zoneinfo import ZoneInfo
        today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    except Exception:
        today = date.today()
    rows = (
        db.query(Lead)
        .filter(
            Lead.is_active.is_(True), NOT_ADDED_PROJECT,
            Lead.primary_employee_id == u.id,
            Lead.sla_state != "COMPLETED",
            Lead.reminder_date.isnot(None),
            Lead.reminder_date <= today,
            Lead.reminder_done.is_(False),
        )
        .order_by(Lead.reminder_date.asc().nullsfirst(), Lead.updated_at.desc())
        .limit(limit)
        .all()
    )
    total = (
        db.query(func.count(Lead.id))
        .filter(
            Lead.is_active.is_(True), NOT_ADDED_PROJECT,
            Lead.primary_employee_id == u.id,
            Lead.sla_state != "COMPLETED",
            Lead.reminder_date.isnot(None),
            Lead.reminder_date <= today,
            Lead.reminder_done.is_(False),
        )
        .scalar()
    ) or 0
    return {
        "total": int(total),
        "rows": [
            {
                "id": str(x.id),
                "enquiry_number": x.enquiry_number,
                "customer_name": x.customer_name or "—",
                "reminder_date": x.reminder_date.isoformat() if x.reminder_date else None,
            }
            for x in rows
        ],
    }


@router.get("/notifications")
def notifs(db: Session = Depends(get_db), u: User = Depends(current_user)):
    rows = db.query(Notification).filter(Notification.user_id == u.id).order_by(Notification.created_at.desc()).limit(50).all()
    return [{"id": str(n.id), "title": n.title, "body": n.body, "is_read": n.is_read,
             "kind": n.kind, "lead_id": str(n.lead_id) if n.lead_id else None,
             "created_at": n.created_at.isoformat() if n.created_at else None} for n in rows]


@router.post("/notifications/read-all")
def mark_all_read(db: Session = Depends(get_db), u: User = Depends(current_user)):
    db.query(Notification).filter(
        Notification.user_id == u.id, Notification.is_read.is_(False),
    ).update({"is_read": True}, synchronize_session=False)
    db.commit()
    return {"ok": True}


@router.post("/notifications/{nid}/read")
def mark_read(nid: UUID, db: Session = Depends(get_db), u: User = Depends(current_user)):
    n = db.get(Notification, nid)
    if not n or n.user_id != u.id:
        raise HTTPException(404, "Notification not found")
    n.is_read = True
    db.commit()
    return {"ok": True}


def _daily_today_ist() -> date:
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Asia/Kolkata")).date()
    except Exception:
        return date.today()


def _require_daily_owner(u: User) -> User:
    if not _is_employee(u):
        raise HTTPException(403, "This report is for employees")
    return u


def _daily_remark_row(r: DailyRemark) -> dict:
    return {
        "id": str(r.id),
        "day": r.day.isoformat() if r.day else None,
        "remarks": r.remarks or "",
        "tile": getattr(r, "tile_key", None) or None,
        "created_at": r.created_at.isoformat() if r.created_at else None,
        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
    }


def _validate_daily_tile(tile: str | None) -> str | None:
    if tile is None:
        return None
    key = tile.strip()
    if key and key not in set(DAILY_TILE_KEYS.values()):
        raise HTTPException(400, "Unknown tile")
    return key or None


DAILY_PROGRESS = ["In Followup", "Meeting", "Site Visit", "Quotation sent", "Converted", "Not Interested"]
_DAILY_ALIASES = {"Not Interested/Spam": "Not Interested"}
DAILY_TILE_KEYS = {
    "New leads": "new_leads",
    "In Followup": "followup",
    "Meeting": "meeting",
    "Site Visit": "site_visit",
    "Quotation sent": "quotation",
    "Converted": "converted",
}


@router.get("/dashboard/daily-report")
def daily_report(
    day: str | None = Query(default=None),
    db: Session = Depends(get_db),
    u: User = Depends(current_user),
):
    """Employee's single-day report: leads assigned that day + work logged that day.

    Employee-only: an employee sees only their own day.
    """
    me = _require_daily_owner(u)
    d = _parse_date(day, "date")
    if not d:
        raise HTTPException(400, "Choose a date")
    if d > _daily_today_ist():
        raise HTTPException(400, "Future dates are not allowed")
    assign_day = func.date(func.timezone("Asia/Kolkata", LeadAssignment.assigned_at))
    new_leads = (
        db.query(Lead)
        .join(LeadAssignment, LeadAssignment.lead_id == Lead.id)
        .filter(
            LeadAssignment.employee_id == me.id,
            Lead.is_active.is_(True), NOT_ADDED_PROJECT,
            assign_day == d,
        )
        .order_by(Lead.enquiry_number)
        .all()
    )
    local_day = func.date(func.timezone("Asia/Kolkata", LeadActivity.activity_at))
    outcomes = (
        db.query(LeadActivity.outcome)
        .filter(
            LeadActivity.employee_id == me.id,
            LeadActivity.activity_type == "Work Progress",
            LeadActivity.activity_at.isnot(None),
            local_day == d,
        )
        .all()
    )
    counts = {name: 0 for name in DAILY_PROGRESS}
    for (outcome,) in outcomes:
        label = _DAILY_ALIASES.get((outcome or "").strip(), (outcome or "").strip())
        if label in counts:
            counts[label] += 1
    overrides = {
        r.tile_key: int(r.count)
        for r in db.query(DailyTileOverride)
        .filter(DailyTileOverride.employee_id == me.id, DailyTileOverride.day == d)
        .all()
        if r.tile_key in set(DAILY_TILE_KEYS.values())
    }
    return {
        "day": d.isoformat(),
        "progress": [{"label": name, "count": counts[name]} for name in DAILY_PROGRESS],
        "overrides": overrides,
        "new_leads": [
            {
                "id": str(x.id),
                "enquiry_number": x.enquiry_number,
                "customer_name": x.customer_name or "—",
                "company_name": x.company_name or "",
                "city": x.city or "",
            }
            for x in new_leads
        ],
        "new_leads_count": len(new_leads),
    }


@router.get("/dashboard/daily-remarks")
def daily_remarks_list(
    day: str | None = Query(default=None),
    db: Session = Depends(get_db),
    u: User = Depends(current_user),
):
    """Employee's own diary entries for a day, newest first."""
    me = _require_daily_owner(u)
    d = _parse_date(day, "date")
    if not d:
        raise HTTPException(400, "Choose a date")
    rows = (
        db.query(DailyRemark)
        .filter(DailyRemark.employee_id == me.id, DailyRemark.day == d)
        .order_by(DailyRemark.created_at.desc())
        .all()
    )
    return {"day": d.isoformat(), "remarks": [_daily_remark_row(r) for r in rows]}


@router.post("/dashboard/daily-remarks")
def daily_remarks_create(
    body: DailyRemarkIn, db: Session = Depends(get_db), u: User = Depends(current_user),
):
    """Add one diary entry for a day. Employee-only."""
    me = _require_daily_owner(u)
    data = body
    if not data.day:
        raise HTTPException(400, "Choose a date")
    if data.day > _daily_today_ist():
        raise HTTPException(400, "Future dates are not allowed")
    text = (data.remarks or "").strip()
    if not text:
        raise HTTPException(400, "Remarks cannot be empty")
    row = DailyRemark(employee_id=me.id, day=data.day, remarks=text[:2000], tile_key=_validate_daily_tile(data.tile))
    db.add(row)
    db.commit()
    db.refresh(row)
    return _daily_remark_row(row)


@router.put("/dashboard/daily-remarks/{rid}")
def daily_remarks_update(
    rid: UUID, body: DailyRemarkUpdate, db: Session = Depends(get_db), u: User = Depends(current_user),
):
    """Edit one of your own diary entries."""
    me = _require_daily_owner(u)
    data = body
    row = db.get(DailyRemark, rid)
    if not row or row.employee_id != me.id:
        raise HTTPException(404, "Remark not found")
    text = (data.remarks or "").strip()
    if not text:
        raise HTTPException(400, "Remarks cannot be empty")
    row.remarks = text[:2000]
    db.commit()
    db.refresh(row)
    return _daily_remark_row(row)


@router.delete("/dashboard/daily-remarks/{rid}")
def daily_remarks_delete(rid: UUID, db: Session = Depends(get_db), u: User = Depends(current_user)):
    """Delete one of your own diary entries."""
    me = _require_daily_owner(u)
    row = db.get(DailyRemark, rid)
    if not row or row.employee_id != me.id:
        raise HTTPException(404, "Remark not found")
    db.delete(row)
    db.commit()
    return {"ok": True}


def _daily_effective_counts(db: Session, me: User, d: date, counts: dict, new_leads_count: int) -> tuple[dict, dict]:
    """Merge stored tile overrides over system counts. Returns (effective, overrides)."""
    overrides = {
        r.tile_key: int(r.count)
        for r in db.query(DailyTileOverride)
        .filter(DailyTileOverride.employee_id == me.id, DailyTileOverride.day == d)
        .all()
        if r.tile_key in set(DAILY_TILE_KEYS.values())
    }
    system = {"new_leads": int(new_leads_count)}
    for name in DAILY_PROGRESS:
        key = DAILY_TILE_KEYS.get(name)
        if key:
            system[key] = int(counts.get(name, 0))
    effective = {key: overrides.get(key, value) for key, value in system.items()}
    return effective, overrides


@router.put("/dashboard/daily-tiles")
def daily_tiles_upsert(
    body: DailyTileIn, db: Session = Depends(get_db), u: User = Depends(current_user),
):
    """Overwrite one tile's count for a day. Employee-only, own day."""
    me = _require_daily_owner(u)
    if not body.day:
        raise HTTPException(400, "Choose a date")
    if body.day > _daily_today_ist():
        raise HTTPException(400, "Future dates are not allowed")
    key = (body.tile or "").strip()
    if key not in set(DAILY_TILE_KEYS.values()):
        raise HTTPException(400, "Unknown tile")
    row = (
        db.query(DailyTileOverride)
        .filter(
            DailyTileOverride.employee_id == me.id,
            DailyTileOverride.day == body.day,
            DailyTileOverride.tile_key == key,
        )
        .first()
    )
    if row:
        row.count = int(body.count)
    else:
        row = DailyTileOverride(employee_id=me.id, day=body.day, tile_key=key, count=int(body.count))
        db.add(row)
    db.commit()
    db.refresh(row)
    return {"day": row.day.isoformat(), "tile": row.tile_key, "count": int(row.count)}


@router.delete("/dashboard/daily-tiles")
def daily_tiles_revert(
    day: str | None = Query(default=None),
    tile: str | None = Query(default=None),
    db: Session = Depends(get_db),
    u: User = Depends(current_user),
):
    """Revert one tile to its system count. Employee-only, own day."""
    me = _require_daily_owner(u)
    d = _parse_date(day, "date")
    if not d:
        raise HTTPException(400, "Choose a date")
    key = (tile or "").strip()
    if key not in set(DAILY_TILE_KEYS.values()):
        raise HTTPException(400, "Unknown tile")
    row = (
        db.query(DailyTileOverride)
        .filter(
            DailyTileOverride.employee_id == me.id,
            DailyTileOverride.day == d,
            DailyTileOverride.tile_key == key,
        )
        .first()
    )
    if row:
        db.delete(row)
        db.commit()
    return {"ok": True}


@router.get("/dashboard/daily-report/pdf")
def daily_report_pdf(
    day: str | None = Query(default=None),
    db: Session = Depends(get_db),
    u: User = Depends(current_user),
):
    """Employee's single-day report as PDF, using edited tile counts."""
    from app.services.report_pdf import build_employee_daily_pdf

    me = _require_daily_owner(u)
    d = _parse_date(day, "date")
    if not d:
        raise HTTPException(400, "Choose a date")
    if d > _daily_today_ist():
        raise HTTPException(400, "Future dates are not allowed")
    assign_day = func.date(func.timezone("Asia/Kolkata", LeadAssignment.assigned_at))
    new_leads = (
        db.query(Lead)
        .join(LeadAssignment, LeadAssignment.lead_id == Lead.id)
        .filter(
            LeadAssignment.employee_id == me.id,
            Lead.is_active.is_(True), NOT_ADDED_PROJECT,
            assign_day == d,
        )
        .order_by(Lead.enquiry_number)
        .all()
    )
    local_day = func.date(func.timezone("Asia/Kolkata", LeadActivity.activity_at))
    outcomes = (
        db.query(LeadActivity.outcome)
        .filter(
            LeadActivity.employee_id == me.id,
            LeadActivity.activity_type == "Work Progress",
            LeadActivity.activity_at.isnot(None),
            local_day == d,
        )
        .all()
    )
    counts = {name: 0 for name in DAILY_PROGRESS}
    for (outcome,) in outcomes:
        label = _DAILY_ALIASES.get((outcome or "").strip(), (outcome or "").strip())
        if label in counts:
            counts[label] += 1
    effective, overrides = _daily_effective_counts(db, me, d, counts, len(new_leads))
    remarks = (
        db.query(DailyRemark)
        .filter(DailyRemark.employee_id == me.id, DailyRemark.day == d)
        .order_by(DailyRemark.created_at.asc())
        .all()
    )
    tile_notes: dict[str, str] = {}
    for r in remarks:
        key = getattr(r, "tile_key", None)
        if key and key not in tile_notes:
            tile_notes[key] = r.remarks or ""
    payload = {
        "employee": me.name or "Employee",
        "day": d.isoformat(),
        "tiles": [
            {"label": "New leads", "count": effective["new_leads"], "edited": "new_leads" in overrides, "note": tile_notes.get("new_leads", "")},
            {"label": "In Followup", "count": effective["followup"], "edited": "followup" in overrides, "note": tile_notes.get("followup", "")},
            {"label": "Quotation sent", "count": effective["quotation"], "edited": "quotation" in overrides, "note": tile_notes.get("quotation", "")},
            {"label": "Meeting", "count": effective["meeting"], "edited": "meeting" in overrides, "note": tile_notes.get("meeting", "")},
            {"label": "Site Visit", "count": effective["site_visit"], "edited": "site_visit" in overrides, "note": tile_notes.get("site_visit", "")},
            {"label": "Converted", "count": effective["converted"], "edited": "converted" in overrides, "note": tile_notes.get("converted", "")},
        ],
        "new_leads": [
            {
                "enquiry_number": x.enquiry_number,
                "customer_name": x.customer_name or "—",
                "company_name": x.company_name or "",
                "city": x.city or "",
            }
            for x in new_leads
        ],
        "remarks": [_daily_remark_row(r)["remarks"] for r in remarks if not getattr(r, "tile_key", None)],
    }
    content = build_employee_daily_pdf(payload)
    who = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in (payload["employee"] or "employee"))
    return StreamingResponse(
        BytesIO(content),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="daily-report-{who}-{d.isoformat()}.pdf"'},
    )
