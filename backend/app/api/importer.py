"""Excel import: selected columns only + admin review of duplicate/invalid rows."""
import logging
import os
import re
import tempfile
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy.exc import IntegrityError

import openpyxl
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.deps import admin_only
from app.db.session import get_db
from app.models import (
    ImportBatch, ImportError, Lead, LeadAssignment, LeadSource, LeadStatus, LeadStatusHistory,
    Product, ProductAlias, User,
)
from app.services import email_service, live
from app.services.lead_service import auto_assign, next_enquiry_number
from app.services.pricing import apply_pricing_to_lead

log = logging.getLogger(__name__)
from app.services.normalize import (
    PRODUCT_ALIASES, SOURCE_ALIASES, canonical_source, is_valid_email, is_valid_phone,
    norm_key, norm_phone, normalize_car_count, parse_excel_date, parse_quantity,
)

router = APIRouter(prefix="/api/import", tags=["import"])
PENDING: dict[str, list[dict]] = {}

# Tracker sheet detection (order-free).
TRACKER_MARKERS = {"enq no", "date received", "lead name", "city", "lead source"}

# Excel Leads Tracker column indexes (0-based) — fallback when header lookup fails.
COL_ENQ, COL_DATE, COL_NAME, COL_COMPANY = 0, 1, 2, 3
COL_PHONE, COL_CITY, COL_CARS, COL_SOURCE, COL_PRODUCT = 4, 5, 6, 16, 19


def _resolve_cols(header: list[str]) -> dict[str, int]:
    """Map required fields to column indexes by header name, falling back to tracker defaults.

    Ensures the lead source (and other fields) are always taken from the
    uploaded Excel's own columns even if column order shifts.
    """
    lowered = [(h or "").strip().lower() for h in header]
    def find(keywords: list[str], fallback: int) -> int:
        for i, h in enumerate(lowered):
            if not h:
                continue
            for kw in keywords:
                if kw in h:
                    return i
        return fallback
    return {
        "enq": find(["enq"], COL_ENQ),
        "date": find(["date received", "received date", "date"], COL_DATE),
        "name": find(["lead name", "full name", "lead / full", "customer name", "name"], COL_NAME),
        "company": find(["company", "organisation", "organization"], COL_COMPANY),
        "phone": find(["contact no", "contact number", "phone", "mobile"], COL_PHONE),
        "requirement": find(["requirement"], 6),
        "quantity": find(["quantity"], 7),
        "remarks": find(["remarks", "remark"], 8),
        "priority": find(["priority"], 18),
        "email": find(["email id", "e-mail", "e mail", "email"], 29),
        "alternate_contact": find(["alternate", "alt contact"], 30),
        "city": find(["city"], COL_CITY),
        "cars": find(["no. of cars", "no of cars", "cars"], COL_CARS),
        "source": find(["lead source", "source"], COL_SOURCE),
        "product": find(["product", "type"], COL_PRODUCT),
    }


class ErrorUpdate(BaseModel):
    name: str | None = None
    city: str | None = None
    company: str | None = None
    phone: str | None = None
    cars: str | None = None
    requirement: str | None = None
    quantity: str | None = None
    remarks: str | None = None
    priority: str | None = None
    email: str | None = None
    alternate_contact: str | None = None
    source: str | None = None
    product: str | None = None
    enq: str | int | float | None = None
    date: str | None = None


class PromoteIn(BaseModel):
    force: bool = False


def parse_legacy_enq(raw) -> int | None:
    """Enquiry number from Excel or Google Sheets: 1, 1.0, '225', or 'ENQ-000225'."""
    if raw is None or raw == "":
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        number = int(float(text))
    except (ValueError, TypeError):
        digits = re.sub(r"\D", "", text)
        if not digits:
            return None
        number = int(digits)
    if number < 1:
        return None
    return number


def suggest_sheet(names: list[str]) -> str:
    for n in names:
        k = n.lower()
        if "tracker" in k or ("lead" in k and "dashboard" not in k and "meta" not in k):
            return n
    return names[0] if names else ""


def header_score(header: list[str]) -> int:
    normed = {re.sub(r"\s+", " ", (h or "").strip().lower()) for h in header}
    hits = 0
    for m in TRACKER_MARKERS:
        if any(m in h or h in m for h in normed if h):
            hits += 1
    return hits


def _default_status(db: Session) -> LeadStatus:
    st = db.query(LeadStatus).filter(LeadStatus.name == "New Lead").first()
    if not st:
        raise HTTPException(500, "New Lead status missing — run seed")
    return st


def _norm_source(db: Session, raw: str) -> LeadSource | None:
    canon = canonical_source(raw)
    src = db.query(LeadSource).filter(func.lower(LeadSource.name) == canon.lower()).first()
    if src:
        return src
    return db.query(LeadSource).filter(func.lower(LeadSource.name) == "others").first()


def _preload_product_indexes(db: Session):
    """Load product/alias lookups once per import instead of 3 queries per row."""
    products = db.query(Product).filter(Product.is_active.is_(True)).all()
    return (
        {p.name.lower(): p for p in products},
        {p.id: p for p in products},
        {a.alias.lower(): a for a in db.query(ProductAlias).all()},
    )


def _norm_product(db: Session, raw: str, *, index=None) -> Product | None:
    if not raw or not str(raw).strip():
        return None
    k = norm_key(str(raw))
    canon = PRODUCT_ALIASES.get(k, str(raw).strip())
    if index is None:
        p = db.query(Product).filter(
            func.lower(Product.name) == canon.lower(), Product.is_active.is_(True),
        ).first()
        if p:
            return p
        al = db.query(ProductAlias).filter(func.lower(ProductAlias.alias) == k).first()
        if not al:
            return None
        prod = db.get(Product, al.product_id)
        return prod if prod and prod.is_active else None
    by_name, by_id, by_alias = index
    p = by_name.get(canon.lower())
    if p:
        return p
    al = by_alias.get(k.lower())
    return by_id.get(al.product_id) if al else None


def _cell(r, idx):
    return r[idx] if len(r) > idx else None


def _json_safe_rec(rec: dict) -> dict:
    out = dict(rec)
    if "date" in out and out["date"] is not None and not isinstance(out["date"], (str, int, float, bool)):
        out["date"] = str(out["date"])
    out.pop("dup", None)
    return out


def _serialize_error(e: ImportError) -> dict:
    raw = e.raw or {}
    return {
        "id": str(e.id),
        "batch_id": str(e.batch_id),
        "row_number": e.row_number,
        "reason": e.reason,
        "error": e.error,
        "name": raw.get("name", ""),
        "city": raw.get("city", ""),
        "company": raw.get("company", ""),
        "phone": raw.get("phone", ""),
        "cars": raw.get("cars", ""),
        "requirement": raw.get("requirement", ""),
        "quantity": raw.get("quantity", ""),
        "remarks": raw.get("remarks", ""),
        "priority": raw.get("priority", ""),
        "email": raw.get("email", ""),
        "email_invalid": bool(raw.get("email_invalid", False)),
        "alternate_contact": raw.get("alternate_contact", ""),
        "source": raw.get("source", ""),
        "product": raw.get("product", ""),
        "enq": raw.get("legacy_enq", raw.get("enq")),
        "date": raw.get("date"),
        "raw": raw,
    }


def classify_intake_row(
    db: Session,
    *,
    name: str,
    phone: str,
    enq,
    email: str,
    seen_phones: set[str] | None = None,
    seen_enqs: set[int] | None = None,
    known_phones: set[str] | None = None,
) -> dict:
    """Shared Excel / Create Lead intake rules.

    A valid phone or a valid email is enough. Name, enquiry number, and the
    other columns may be blank. Excel enquiry numbers are ignored (system
    assigns the next number). A duplicate phone is rejected. When the phone
    is valid, an unusable email is stored and does not block the row.
    """
    seen_phones = seen_phones or set()
    phone_n = norm_phone(phone or "")
    legacy = parse_legacy_enq(enq)  # display only — never used as system enquiry no
    email_v = (email or "").strip()
    phone_present = bool(str(phone or "").strip())
    phone_ok = is_valid_phone(phone or "")
    email_ok = bool(email_v) and is_valid_email(email_v)
    email_bad = bool(email_v) and not email_ok
    errs: list[str] = []
    dups: list[str] = []
    if phone_present and not phone_ok:
        shown = phone_n or str(phone or "").strip()
        errs.append(f"missing/invalid phone ({shown})")
    elif phone_ok and (
        phone_n in seen_phones
        or (phone_n in known_phones if known_phones is not None
            else bool(db.query(Lead).filter_by(contact_number_norm=phone_n).first()))
    ):
        dups.append("duplicate phone")
    elif not phone_ok and not email_ok:
        if email_bad:
            errs.append("invalid email")
        else:
            errs.append("missing phone or email")
    return {
        "phone_norm": phone_n if phone_ok else "",
        "legacy_enq": legacy,
        "email_invalid": email_bad,
        "dups": dups,
        "errs": errs,
        "reason": "DUPLICATE" if dups else ("INVALID" if errs else "OK"),
        "messages": dups or errs,
    }


def _row_issue_messages(db: Session, raw: dict) -> list[str]:
    classified = classify_intake_row(
        db,
        name=str(raw.get("name") or ""),
        phone=str(raw.get("phone") or ""),
        enq=raw.get("enq") if raw.get("legacy_enq") is None else raw.get("legacy_enq"),
        email=str(raw.get("email") or ""),
    )
    return classified["messages"]


def _assigned_date_str(db: Session, lead: Lead) -> str:
    """Assigned date for emails: current assignment row, else lead creation."""
    try:
        assign = db.query(LeadAssignment).filter(
            LeadAssignment.lead_id == lead.id,
            LeadAssignment.is_current.is_(True),
        ).order_by(LeadAssignment.assigned_at.desc()).first()
        at = assign.assigned_at if assign else lead.created_at
        return at.strftime("%d-%b-%Y") if at else "—"
    except Exception:
        return "—"


def _lead_email_item_db(lead: Lead, src_map: dict, prod_map: dict, assign_map: dict) -> dict:
    """Bulk-prefetched variant of _lead_email_item (no per-lead queries)."""
    assign = assign_map.get(lead.id)
    at = assign.assigned_at if assign else lead.created_at
    deadline = lead.sla_deadline.strftime("%d-%b-%Y %H:%M") if lead.sla_deadline else "—"
    return {
        "lead_id": str(lead.id),
        "enquiry_number": lead.enquiry_number,
        "legacy_enq": lead.legacy_enquiry_no,
        "enquiry_date": str(lead.enquiry_date) if lead.enquiry_date else "—",
        "assigned_date_str": at.strftime("%d-%b-%Y") if at else "—",
        "customer_name": lead.customer_name or "",
        "contact_number": lead.contact_number or "",
        "alternate_contact": lead.alternate_contact or "",
        "email": lead.email or "",
        "company_name": lead.company_name or "",
        "city": lead.city or "",
        "source": src_map.get(lead.source_id, "—") if lead.source_id else "—",
        "product": (lead.product_raw or prod_map.get(lead.product_id) or "—"),
        "quantity_raw": lead.quantity_raw or "",
        "deadline_str": deadline,
        "lead_url": f"{settings.FRONTEND_URL.rstrip('/')}/leads/{lead.id}",
    }


def _lead_email_item(db: Session, lead: Lead) -> dict:
    """Full customer details payload for the batched assignment email."""
    src = db.get(LeadSource, lead.source_id) if lead.source_id else None
    prod = db.get(Product, lead.product_id) if lead.product_id else None
    deadline = lead.sla_deadline.strftime("%d-%b-%Y %H:%M") if lead.sla_deadline else "—"
    return {
        "lead_id": str(lead.id),
        "enquiry_number": lead.enquiry_number,
        "legacy_enq": lead.legacy_enquiry_no,
        "enquiry_date": str(lead.enquiry_date) if lead.enquiry_date else "—",
        "assigned_date_str": _assigned_date_str(db, lead),
        "customer_name": lead.customer_name or "",
        "contact_number": lead.contact_number or "",
        "alternate_contact": lead.alternate_contact or "",
        "email": lead.email or "",
        "company_name": lead.company_name or "",
        "city": lead.city or "",
        "source": src.name if src else "—",
        "product": (lead.product_raw or (prod.name if prod else "") or "—"),
        "quantity_raw": lead.quantity_raw or "",
        "deadline_str": deadline,
        "lead_url": f"{settings.FRONTEND_URL.rstrip('/')}/leads/{lead.id}",
    }


def _send_assignment_batches(db: Session, new_by_emp: dict) -> None:
    """Send one batched assignment email per employee. Fail-open (never raises).

    Each lead is mailed at most once. Already-sent rows are skipped. Large
    assignments are split into chunks so mail servers accept 100–1000 leads.
    """
    if not new_by_emp:
        return
    with email_service.assignment_mail_lock() as locked:
        if not locked:
            log.info("assignment email dispatch skipped; another sender owns the lock")
            return
        try:
            unique_by_emp: dict = {}
            for emp_id, lead_ids in (new_by_emp or {}).items():
                unique_by_emp[emp_id] = list(dict.fromkeys(lead_ids or []))
            all_ids = [lid for ids in unique_by_emp.values() for lid in ids]
            leads_by_id = {x.id: x for x in db.query(Lead).filter(Lead.id.in_(all_ids)).all()} if all_ids else {}
            src_map = {s.id: s.name for s in db.query(LeadSource).all()}
            prod_map = {p.id: p.name for p in db.query(Product).all()}
            assigns = db.query(LeadAssignment).filter(
                LeadAssignment.lead_id.in_(list(leads_by_id)),
                LeadAssignment.is_current.is_(True),
            ).all() if leads_by_id else []
            assign_map = {a.lead_id: a for a in assigns}
            with email_service.SMTPMailer() as mailer:
                for emp_id, lead_ids in unique_by_emp.items():
                    try:
                        emp = db.get(User, emp_id)
                        if not emp:
                            continue
                        leads = [
                            leads_by_id[lid] for lid in lead_ids
                            if lid in leads_by_id and leads_by_id[lid].assignment_email_sent_at is None
                        ]
                        if not leads:
                            continue
                        items = [_lead_email_item_db(x, src_map, prod_map, assign_map) for x in leads]
                        chunk_size = max(1, int(email_service.ASSIGNMENT_EMAIL_CHUNK))
                        for index in range(0, len(items), chunk_size):
                            chunk_items = items[index:index + chunk_size]
                            chunk_leads = leads[index:index + chunk_size]
                            batches = (len(items) + chunk_size - 1) // chunk_size
                            subject, html = email_service.build_assignment_email(
                                emp.name, chunk_items,
                                total=len(items), batch=(index // chunk_size) + 1, batches=batches,
                            )
                            if not email_service.send_email(
                                emp.email, emp.name, subject, html, mailer=mailer,
                            ):
                                break
                            sent_at = datetime.now(timezone.utc)
                            for x in chunk_leads:
                                x.assignment_email_sent_at = sent_at
                            db.commit()
                    except Exception as exc:
                        log.error("assignment email batch failed for %s: %s", emp_id, exc)
                        try:
                            db.rollback()
                        except Exception:
                            pass
        except Exception as exc:
            log.error("assignment email dispatch failed: %s", exc)


def _email_assignments_later(groups: dict[str, list[str]]) -> None:
    """Send assignment mail after the import response, on its own database session."""
    from app.db.session import SessionLocal
    db = SessionLocal()
    try:
        parsed = {UUID(emp_id): [UUID(lid) for lid in lids] for emp_id, lids in (groups or {}).items()}
        _send_assignment_batches(db, parsed)
    except Exception as exc:
        log.error("assignment email after import failed: %s", exc)
    finally:
        db.close()


def _create_lead_from_raw(db: Session, raw: dict, admin: User, *, force: bool = False) -> Lead:
    name = str(raw.get("name") or "").strip()
    phone = str(raw.get("phone") or "").strip()
    email_v = str(raw.get("email") or "").strip()
    phone_ok = is_valid_phone(phone)
    email_ok = bool(email_v) and is_valid_email(email_v)
    if phone and not phone_ok:
        raise HTTPException(400, "Phone must be a 10-digit Indian number")
    if not phone_ok and not email_ok:
        raise HTTPException(400, "A valid phone or email is required")
    phone_n = norm_phone(phone) if phone_ok else ""
    if phone_ok and db.query(Lead).filter_by(contact_number_norm=phone_n).first():
        raise HTTPException(400, "Phone already exists on another lead — correct the phone first")

    # Excel / form enquiry numbers are ignored — always auto-assign next system number.
    enquiry_number = next_enquiry_number(db)

    company = str(raw.get("company") or "").strip()
    city = str(raw.get("city") or "").strip()
    cars = str(raw.get("cars") or "").strip()
    src = _norm_source(db, str(raw.get("source") or ""))
    prod = _norm_product(db, str(raw.get("product") or ""))
    count, car_error = normalize_car_count(cars or str(raw.get("quantity") or ""), str(raw.get("product") or ""))
    if car_error:
        raise HTTPException(400, car_error)
    st = _default_status(db)

    try:
        with db.begin_nested():
            lead = Lead(
                enquiry_number=enquiry_number,
                legacy_enquiry_no=None,
                enquiry_date=parse_excel_date(raw.get("date")),
                customer_name=name,
                company_name=company,
                contact_number=phone,
                contact_number_norm=phone_n,
                alternate_contact=str(raw.get("alternate_contact") or "").strip(),
                email=str(raw.get("email") or "").strip(),
                city=city,
                product_raw=str(raw.get("product") or "").strip(),
                requirement=str(raw.get("requirement") or "").strip(),
                quantity_raw=str(count) if count is not None else "",
                quantity_num=count,
                priority=str(raw.get("priority") or "").strip(),
                first_contact_notes=str(raw.get("remarks") or "").strip(),
                source_id=src.id if src else None,
                product_id=prod.id if prod else None,
                status_id=st.id,
                sla_state="PENDING",
                created_by=admin.id,
            )
            apply_pricing_to_lead(lead, product=prod)
            db.add(lead)
            db.flush()
            db.add(LeadStatusHistory(
                lead_id=lead.id, old_status_id=None, new_status_id=st.id,
                changed_by=admin.id, reason="import review promote",
            ))
            auto_assign(db, lead, admin, ignore_limit=True)
    except IntegrityError:
        raise HTTPException(400, "Enquiry number already exists")
    return lead


@router.post("/excel")
async def upload_excel(file: UploadFile = File(...), sheet: str = Form(""),
                       db: Session = Depends(get_db), admin: User = Depends(admin_only)):
    if not file.filename or not file.filename.lower().endswith(".xlsx"):
        raise HTTPException(400, "Please upload an .xlsx file")
    from app.utils.uploads import read_bounded
    data = await read_bounded(file, settings.MAX_UPLOAD_MB * 1024 * 1024, "Workbook")
    if not data:
        raise HTTPException(400, "Uploaded file is empty")
    safe_name = re.sub(r"[^A-Za-z0-9_.-]", "_", os.path.basename(file.filename))
    tmp = tempfile.NamedTemporaryFile(prefix="crm_import_", suffix=".xlsx", delete=False)
    try:
        tmp.write(data)
        tmp.close()
        wb = openpyxl.load_workbook(tmp.name, data_only=True, read_only=True)
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass
    names = wb.sheetnames
    if sheet and sheet not in names:
        raise HTTPException(400, f"Sheet '{sheet}' not found. Available: {', '.join(names)}")
    if not sheet:
        return {"batch_id": None, "sheets": names, "suggested": suggest_sheet(names)}
    ws = wb[sheet]
    rows = list(ws.iter_rows(values_only=True))
    if not rows or not any(rows[0]):
        raise HTTPException(400, f"Sheet '{sheet}' is empty")
    header = [str(c or "").strip() for c in rows[0]]
    if header_score(header) < 3:
        raise HTTPException(
            400,
            f"Sheet '{sheet}' does not look like the Leads Tracker "
            f"(found headers: {', '.join(h for h in header if h)[:120]}). "
            "Please select the tracker sheet.")

    preview, duplicates, invalids = [], [], []
    seen_phones: set[str] = set()
    # Preload lookups: the previous per-row queries produced ~20k SQL calls
    # for a 5,000-row sheet and blocked the event loop on every row.
    product_index = _preload_product_indexes(db)
    known_phones = {
        value for (value,) in db.query(Lead.contact_number_norm)
        .filter(Lead.contact_number_norm.isnot(None), Lead.contact_number_norm != "").all()
    }
    cols = _resolve_cols(header)
    for i, r in enumerate(rows[1:], start=2):
        if not any(r):
            continue
        date_v = _cell(r, cols["date"])
        if date_v is not None and not isinstance(date_v, (str, int, float, bool)):
            date_v = str(date_v)
        rec = {
            "row": i,
            "enq": _cell(r, cols["enq"]),
            "date": date_v,
            "name": str(_cell(r, cols["name"]) or "").strip(),
            "company": str(_cell(r, cols["company"]) or "").strip(),
            "phone": str(_cell(r, cols["phone"]) or "").strip(),
            "city": str(_cell(r, cols["city"]) or "").strip(),
            "cars": str(_cell(r, cols["cars"]) or "").strip(),
            "requirement": str(_cell(r, cols["requirement"]) or "").strip(),
            "quantity": str(_cell(r, cols["quantity"]) or "").strip(),
            "remarks": str(_cell(r, cols["remarks"]) or "").strip(),
            "priority": str(_cell(r, cols["priority"]) or "").strip(),
            "email": str(_cell(r, cols["email"]) or "").strip(),
            "alternate_contact": str(_cell(r, cols["alternate_contact"]) or "").strip(),
            "source": str(_cell(r, cols["source"]) or "").strip(),
            "product": str(_cell(r, cols["product"]) or "").strip(),
        }
        rec["legacy_enq"] = None
        rec["phone_norm"] = ""
        rec["product_unmapped"] = bool((rec.get("product") or "").strip()) and _norm_product(db, rec["product"], index=product_index) is None
        classified = classify_intake_row(
            db, name=rec["name"], phone=rec["phone"], enq=rec["enq"], email=rec["email"],
            seen_phones=seen_phones, known_phones=known_phones,
        )
        rec["legacy_enq"] = classified["legacy_enq"]
        rec["phone_norm"] = classified["phone_norm"]
        rec["email_invalid"] = classified["email_invalid"]

        if classified["dups"]:
            rec["dup"] = True
            rec["errors"] = classified["dups"]
            duplicates.append(rec)
        elif classified["errs"]:
            rec["errors"] = classified["errs"]
            invalids.append(rec)
        else:
            count, car_error = normalize_car_count(rec["cars"] or rec["quantity"], rec["product"])
            if car_error:
                rec["errors"] = [car_error]
                invalids.append(rec)
            else:
                rec["cars"] = str(count) if count is not None else ""
                if classified["phone_norm"]:
                    seen_phones.add(classified["phone_norm"])
        preview.append(rec)

    safe_preview = [_json_safe_rec({**r, "dup": r.get("dup"), "errors": r.get("errors")}) for r in preview]
    # Keep classification flags that _json_safe_rec strips from error copies.
    for src, dst in zip(preview, safe_preview):
        if src.get("dup"):
            dst["dup"] = True
        if src.get("errors"):
            dst["errors"] = list(src["errors"])
        if src.get("email_invalid"):
            dst["email_invalid"] = True
        if src.get("product_unmapped"):
            dst["product_unmapped"] = True
    batch = ImportBatch(
        file_name=safe_name, sheet_name=ws.title, total_rows=len(preview),
        duplicates=len(duplicates), invalid=len(invalids), status="PREVIEW",
        preview_rows=safe_preview, created_by=admin.id,
    )
    db.add(batch)
    db.commit()
    PENDING[str(batch.id)] = preview
    valid = len(preview) - len(duplicates) - len(invalids)
    return {
        "batch_id": str(batch.id), "sheets": names, "sheet": ws.title,
        "total": len(preview), "duplicates": len(duplicates), "invalid": len(invalids),
        "valid": valid,
        "preview": [r for r in preview if not r.get("dup") and not r.get("errors")][:50],
        "duplicate_rows": duplicates,
        "invalid_rows": invalids,
        "fields": [
            "enquiry no", "received date", "name", "company/organisation (optional)",
            "contact no", "city", "no. of cars", "lead source", "product/type", "email",
        ],
        "note": "A valid phone or a valid email is enough. Other columns may be blank. A duplicate phone, or a duplicate enquiry number when one is filled in, is held for review. Unmapped product names still import as-is.",
    }


def _batch_rows(batch: ImportBatch, bid: UUID) -> list[dict]:
    """Preview rows from Postgres first, then the in-memory cache."""
    rows = batch.preview_rows if isinstance(batch.preview_rows, list) else None
    if rows:
        return rows
    return PENDING.get(str(bid), [])


def _run_import_job(bid: str, admin_id: str) -> None:
    """Import every preview row on a private DB session (survives HTTP timeouts)."""
    from app.db.session import SessionLocal
    db = SessionLocal()
    try:
        batch = db.get(ImportBatch, UUID(bid))
        admin = db.get(User, UUID(admin_id))
        if not batch or not admin:
            return
        rows = _batch_rows(batch, UUID(bid))
        if not rows:
            batch.status = "FAILED"
            batch.error_message = "Preview rows missing — re-upload the Excel file"
            db.commit()
            return
        st = _default_status(db)
        ok = assigned = pending = 0
        created_leads: list[dict] = []
        new_by_emp: dict = {}
        product_index = _preload_product_indexes(db)
        commit_every = 25
        for rec in rows:
            emp = None
            if rec.get("dup") or rec.get("errors"):
                db.add(ImportError(
                    batch_id=batch.id, row_number=int(rec.get("row") or 0), raw=_json_safe_rec(rec),
                    error=",".join(rec.get("errors") or ["duplicate"]),
                    reason="DUPLICATE" if rec.get("dup") else "INVALID",
                ))
                continue
            enquiry_number = next_enquiry_number(db)
            phone = str(rec.get("phone") or "")
            phone_n = rec.get("phone_norm") or norm_phone(phone)
            if phone_n and db.query(Lead).filter_by(contact_number_norm=phone_n).first():
                db.add(ImportError(
                    batch_id=batch.id, row_number=int(rec.get("row") or 0), raw=_json_safe_rec(rec),
                    error="duplicate phone", reason="DUPLICATE",
                ))
                batch.duplicates = (batch.duplicates or 0) + 1
                continue
            cars = str(rec.get("cars") or "")
            src = _norm_source(db, str(rec.get("source") or ""))
            prod = _norm_product(db, str(rec.get("product") or ""), index=product_index)
            count, car_error = normalize_car_count(cars or str(rec.get("quantity") or ""), str(rec.get("product") or ""))
            if car_error:
                db.add(ImportError(
                    batch_id=batch.id, row_number=int(rec.get("row") or 0), raw=_json_safe_rec(rec),
                    error=car_error, reason="INVALID",
                ))
                batch.invalid = (batch.invalid or 0) + 1
                continue
            try:
                with db.begin_nested():
                    lead = Lead(
                        enquiry_number=enquiry_number,
                        legacy_enquiry_no=None,
                        enquiry_date=parse_excel_date(rec.get("date")),
                        customer_name=str(rec.get("name") or ""),
                        company_name=str(rec.get("company") or ""),
                        contact_number=phone,
                        contact_number_norm=phone_n,
                        alternate_contact=str(rec.get("alternate_contact") or "").strip(),
                        email=str(rec.get("email") or "").strip(),
                        city=str(rec.get("city") or ""),
                        product_raw=str(rec.get("product") or "").strip(),
                        requirement=str(rec.get("requirement") or "").strip(),
                        quantity_raw=str(count) if count is not None else "",
                        quantity_num=count,
                        priority=str(rec.get("priority") or "").strip(),
                        first_contact_notes=str(rec.get("remarks") or "").strip(),
                        source_id=src.id if src else None,
                        product_id=prod.id if prod else None,
                        status_id=st.id,
                        sla_state="PENDING",
                        created_by=admin.id,
                    )
                    apply_pricing_to_lead(lead, product=prod)
                    db.add(lead)
                    db.flush()
                    db.add(LeadStatusHistory(
                        lead_id=lead.id, old_status_id=None, new_status_id=st.id,
                        changed_by=admin.id, reason="excel import",
                    ))
                    emp = auto_assign(db, lead, admin, ignore_limit=True)
                    if emp:
                        new_by_emp.setdefault(emp.id, []).append(lead.id)
            except IntegrityError:
                db.add(ImportError(
                    batch_id=batch.id, row_number=int(rec.get("row") or 0), raw=_json_safe_rec(rec),
                    error="duplicate enquiry no or phone", reason="DUPLICATE",
                ))
                batch.duplicates = (batch.duplicates or 0) + 1
                continue
            if emp:
                assigned += 1
            else:
                pending += 1
            ok += 1
            created_leads.append({
                "lead_id": str(lead.id),
                "enquiry_number": lead.enquiry_number,
                "customer_name": (lead.customer_name or "").strip() or "—",
            })
            if ok % commit_every == 0:
                batch.imported = ok
                batch.assigned_count = assigned
                batch.pending_count = pending
                batch.preview_rows = created_leads
                db.commit()
        batch.imported = ok
        batch.assigned_count = assigned
        batch.pending_count = pending
        batch.status = "DONE"
        # Keep assigned enquiry numbers + names so the Import page can show them.
        batch.preview_rows = created_leads
        batch.error_message = ""
        db.commit()
        PENDING.pop(bid, None)
        if ok:
            live.bump()
        if new_by_emp:
            _send_assignment_batches(db, new_by_emp)
    except Exception as exc:
        log.exception("background excel import failed for %s: %s", bid, exc)
        try:
            db.rollback()
            batch = db.get(ImportBatch, UUID(bid))
            if batch and batch.status != "DONE":
                batch.status = "FAILED"
                batch.error_message = str(exc)[:500]
                db.commit()
        except Exception:
            pass
    finally:
        db.close()


@router.post("/{bid}/confirm")
def confirm(bid: UUID, background: BackgroundTasks, db: Session = Depends(get_db), admin: User = Depends(admin_only)):
    batch = db.get(ImportBatch, bid)
    if not batch:
        raise HTTPException(404, "Batch not found — re-upload")
    if batch.status == "DONE":
        errors = db.query(ImportError).filter_by(batch_id=bid).order_by(ImportError.row_number).all()
        created = batch.preview_rows if isinstance(batch.preview_rows, list) else []
        return {
            "batch_id": str(bid),
            "status": "DONE",
            "total": batch.total_rows,
            "imported": batch.imported or 0,
            "assigned": batch.assigned_count or 0,
            "pending": batch.pending_count or 0,
            "duplicates": batch.duplicates,
            "invalid": batch.invalid,
            "skipped": len(errors),
            "errors": [_serialize_error(e) for e in errors],
            "created_leads": [
                r for r in created
                if isinstance(r, dict) and r.get("enquiry_number")
            ],
        }
    if batch.status == "IMPORTING":
        return {
            "batch_id": str(bid),
            "status": "IMPORTING",
            "total": batch.total_rows,
            "imported": batch.imported or 0,
            "assigned": batch.assigned_count or 0,
            "pending": batch.pending_count or 0,
            "duplicates": batch.duplicates,
            "invalid": batch.invalid,
            "message": "Import already running. Keep this page open — progress updates automatically.",
        }
    if batch.status == "FAILED":
        raise HTTPException(400, batch.error_message or "Previous import failed — re-upload the Excel file")
    rows = _batch_rows(batch, bid)
    if not rows:
        raise HTTPException(404, "Batch expired — re-upload the Excel file")
    # Persist preview if we only had the in-memory cache (older flow).
    if not batch.preview_rows:
        safe_preview = []
        for r in rows:
            item = _json_safe_rec({**r})
            if r.get("dup"):
                item["dup"] = True
            if r.get("errors"):
                item["errors"] = list(r["errors"])
            safe_preview.append(item)
        batch.preview_rows = safe_preview
    batch.status = "IMPORTING"
    batch.error_message = ""
    db.commit()
    background.add_task(_run_import_job, str(bid), str(admin.id))
    return {
        "batch_id": str(bid),
        "status": "IMPORTING",
        "total": batch.total_rows,
        "imported": 0,
        "assigned": 0,
        "pending": 0,
        "duplicates": batch.duplicates,
        "invalid": batch.invalid,
        "message": "Import started in the background. Large files can take a few minutes on Render.",
    }


@router.get("/{bid}/status")
def import_status(bid: UUID, db: Session = Depends(get_db), _: User = Depends(admin_only)):
    batch = db.get(ImportBatch, bid)
    if not batch:
        raise HTTPException(404, "Batch not found")
    errors = []
    if batch.status in {"DONE", "FAILED"}:
        errors = [
            _serialize_error(e)
            for e in db.query(ImportError).filter_by(batch_id=bid).order_by(ImportError.row_number).all()
        ]
    created = []
    if batch.status == "DONE" and isinstance(batch.preview_rows, list):
        created = [
            r for r in batch.preview_rows
            if isinstance(r, dict) and r.get("enquiry_number")
        ]
    return {
        "batch_id": str(bid),
        "status": batch.status,
        "total": batch.total_rows,
        "imported": batch.imported or 0,
        "assigned": batch.assigned_count or 0,
        "pending": batch.pending_count or 0,
        "duplicates": batch.duplicates,
        "invalid": batch.invalid,
        "skipped": len(errors),
        "error_message": batch.error_message or "",
        "errors": errors,
        "created_leads": created,
    }


@router.get("/batches")
def list_batches(db: Session = Depends(get_db), _: User = Depends(admin_only),
                 limit: int = Query(20, ge=1, le=200)):
    rows = (
        db.query(ImportBatch)
        .filter(ImportBatch.status != "SYNCED")
        .order_by(ImportBatch.created_at.desc())
        .limit(limit)
        .all()
    )
    return [{
        "id": str(b.id), "file_name": b.file_name, "sheet_name": b.sheet_name,
        "status": b.status, "total_rows": b.total_rows, "imported": b.imported,
        "duplicates": b.duplicates, "invalid": b.invalid,
        "source": "sheets" if (b.file_name or "").startswith("sheets:") else "excel",
        "created_at": b.created_at.isoformat() if b.created_at else None,
    } for b in rows]


@router.get("/{bid}/errors")
def list_errors(bid: UUID, reason: str = "", db: Session = Depends(get_db), _: User = Depends(admin_only),
                limit: int = Query(5000, ge=1, le=5000), offset: int = Query(0, ge=0)):
    q = db.query(ImportError).filter_by(batch_id=bid)
    if reason:
        q = q.filter(ImportError.reason == reason.upper())
    # Counts come from an aggregate query so pagination does not distort them.
    counts = dict(q.with_entities(ImportError.reason, func.count(ImportError.id))
                  .group_by(ImportError.reason).all())
    rows = q.order_by(ImportError.row_number).offset(offset).limit(limit).all()
    return {
        "batch_id": str(bid),
        "total": sum(counts.values()),
        "duplicates": counts.get("DUPLICATE", 0),
        "invalid": counts.get("INVALID", 0),
        "items": [_serialize_error(e) for e in rows],
    }


@router.patch("/errors/{eid}")
def update_error(eid: UUID, body: ErrorUpdate, db: Session = Depends(get_db), _: User = Depends(admin_only)):
    e = db.get(ImportError, eid)
    if not e:
        raise HTTPException(404, "Skipped row not found")
    raw = dict(e.raw or {})
    data = body.model_dump(exclude_unset=True)
    for key in ("name", "city", "company", "phone", "cars", "requirement", "quantity",
                "remarks", "priority", "email", "alternate_contact", "source", "product", "date"):
        if key in data and data[key] is not None:
            raw[key] = str(data[key]).strip() if key != "date" else data[key]
    if "phone" in data and data["phone"] is not None:
        raw["phone_norm"] = norm_phone(str(data["phone"]))
    if "email" in data and data["email"] is not None:
        email_v = str(data["email"]).strip()
        raw["email_invalid"] = bool(email_v) and not is_valid_email(email_v)
    if "enq" in data and data["enq"] is not None:
        raw["enq"] = data["enq"]
        raw["legacy_enq"] = parse_legacy_enq(data["enq"])
    e.raw = raw
    msgs = _row_issue_messages(db, raw)
    e.error = ", ".join(msgs) if msgs else "ready to add"
    if not msgs:
        e.reason = "READY"
    else:
        e.reason = "DUPLICATE" if any("duplicate" in m for m in msgs) else "INVALID"
    db.commit()
    db.refresh(e)
    return _serialize_error(e)


@router.post("/errors/{eid}/promote")
def promote_error(eid: UUID, body: PromoteIn | None = None, db: Session = Depends(get_db),
                  admin: User = Depends(admin_only)):
    e = db.get(ImportError, eid)
    if not e:
        raise HTTPException(404, "Skipped row not found")
    force = bool(body and body.force)
    lead = _create_lead_from_raw(db, e.raw or {}, admin, force=force)
    emp_id = lead.primary_employee_id
    lead_id = lead.id
    batch = db.get(ImportBatch, e.batch_id)
    if batch:
        batch.imported = (batch.imported or 0) + 1
        if e.reason == "DUPLICATE" and batch.duplicates:
            batch.duplicates = max(0, batch.duplicates - 1)
        if e.reason == "INVALID" and batch.invalid:
            batch.invalid = max(0, batch.invalid - 1)
    db.delete(e)
    db.commit()
    live.bump()
    if emp_id:
        _send_assignment_batches(db, {emp_id: [lead_id]})
    return {
        "ok": True,
        "lead_id": str(lead.id),
        "enquiry_number": lead.enquiry_number,
        "customer_name": (lead.customer_name or "").strip() or "—",
        "assigned": bool(lead.primary_employee_id),
    }


@router.delete("/errors/{eid}")
def dismiss_error(eid: UUID, db: Session = Depends(get_db), _: User = Depends(admin_only)):
    e = db.get(ImportError, eid)
    if not e:
        raise HTTPException(404, "Skipped row not found")
    db.delete(e)
    db.commit()
    return {"ok": True}
