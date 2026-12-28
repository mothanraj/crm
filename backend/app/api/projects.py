"""Project List: converted leads presented as projects (admin sidebar).

A project is a lead whose *current* status is "Converted" (and is_active).
Each project carries a ``project_status`` of ONGOING/COMPLETED/UNDER_AMC/
NOT_UNDER_AMC that only an admin may change, plus image/audio files (stored
as LeadDocument rows with
document_type="ProjectMedia", streamed to disk under storage/projects/).

Employees see the same full project list as admins but are view-only:
every upload, delete, status change and contact-person edit is admin-only
and enforced here from the JWT role, not from anything the client sends.
"""
import json
import logging
import mimetypes
import os
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from urllib.parse import quote
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.api.importer import _norm_product
from app.api.leads import _validate_form_cars
from app.core.config import settings
from app.core.deps import admin_only, current_user
from app.db.session import get_db
from app.models import (
    EnquirySequence, Lead, LeadDocument, LeadSource, LeadStatus, LeadStatusHistory, Product, User,
)
from app.services import live
from app.services.lead_service import next_enquiry_number, parse_enquiry_suffix, stop_followup_sla
from app.services.normalize import is_valid_phone, norm_phone
from app.services.pricing import apply_pricing_to_lead, round_money
from app.utils.storage import get_storage

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/projects", tags=["projects"])

STATUS_CONVERTED = "Converted"
PROJECT_STATUSES = ("ONGOING", "COMPLETED", "UNDER_AMC", "NOT_UNDER_AMC")
PROJECT_STATUS_ERROR = "Project status must be one of: " + ", ".join(PROJECT_STATUSES)
PROJECT_DOC_TYPE = "ProjectMedia"
PROJECT_LOGO_DOC_TYPE = "CompanyLogo"
LOGO_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}

_MEDIA_OVERRIDES = {
    ".m4a": "audio/mp4", ".aac": "audio/aac", ".flac": "audio/flac",
    ".ogg": "audio/ogg", ".oga": "audio/ogg", ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
}


def _money_str(v) -> str | None:
    if v is None:
        return None
    try:
        return str(int(round(float(v))))
    except (TypeError, ValueError):
        return None


def _escape_like(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _parse_configurations(raw: str | None) -> list[str]:
    """Decode the JSON-array Text column into a list of config strings."""
    if not raw:
        return []
    try:
        val = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if isinstance(val, list):
        return [str(item) for item in val]
    return []


def _serialize_configurations(configs: list[str]) -> str:
    return json.dumps(configs)


def _role_name(u: User) -> str | None:
    return getattr(getattr(u, "role", None), "name", None)


def _require_admin(u: User) -> None:
    """Mutations are admin-only. Enforced in-body as well as via the
    admin_only dependency so the rule holds however the handler is reached."""
    if _role_name(u) != "ADMIN":
        raise HTTPException(403, "Admin only")


def _converted_status_id(db: Session):
    row = db.query(LeadStatus.id).filter(LeadStatus.name == STATUS_CONVERTED).first()
    return row[0] if row else None


def _project_for_user(db: Session, lid: UUID, u: User) -> Lead:
    """404 if missing/not a current converted lead; 403 if an employee asks
    for a project that is not assigned to them."""
    lead = db.get(Lead, lid)
    if not lead or not lead.is_active:
        raise HTTPException(404, "Project not found")
    role = _role_name(u)
    if role not in ("ADMIN", "EMPLOYEE"):
        raise HTTPException(403, "Not allowed")
    status = db.get(LeadStatus, lead.status_id) if lead.status_id else None
    if not status or status.name != STATUS_CONVERTED:
        raise HTTPException(404, "Project not found")
    return lead


def _file_kind(doc: LeadDocument) -> str:
    ext = os.path.splitext(doc.file_name or "")[1].lower()
    if ext in _MEDIA_OVERRIDES or (doc.content_type or "").startswith("audio/"):
        return "audio"
    if (doc.content_type or "").startswith("image/") or ext in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
        return "image"
    return "other"


def _media_type(doc: LeadDocument) -> str:
    ext = os.path.splitext(doc.file_name or "")[1].lower()
    if ext in _MEDIA_OVERRIDES:
        return _MEDIA_OVERRIDES[ext]
    guessed = mimetypes.guess_type(doc.file_name or "")[0]
    if guessed:
        return guessed
    if doc.content_type:
        return doc.content_type
    return "application/octet-stream"


def _doc_dict(doc: LeadDocument) -> dict:
    return {
        "id": str(doc.id),
        "name": doc.file_name,
        "content_type": doc.content_type or "",
        "media_type": _media_type(doc),
        "kind": _file_kind(doc),
        "size_bytes": int(doc.size_bytes or 0),
        "document_type": doc.document_type or "",
        "uploaded_by": str(doc.uploaded_by) if doc.uploaded_by else None,
        "uploaded_at": doc.uploaded_at.isoformat() if getattr(doc, "uploaded_at", None) else None,
    }


def _base_query(db: Session, u: User, converted_id):
    q = (
        db.query(Lead)
        .join(LeadStatus, Lead.status_id == LeadStatus.id)
        .filter(Lead.is_active.is_(True), LeadStatus.name == STATUS_CONVERTED)
    )
    if converted_id is None:  # status not seeded: no projects can exist
        q = q.filter(Lead.id.is_(None))
    # Employees see the same full project list as admins (view-only there);
    # mutations stay admin-only in the handlers below.
    return q


@router.get("")
def list_projects(
    db: Session = Depends(get_db), u: User = Depends(current_user),
    search: str = "", project_status: str = "", page: int = 1, size: int = 20,
):
    if _role_name(u) not in ("ADMIN", "EMPLOYEE"):
        raise HTTPException(403, "Not allowed")
    page = max(1, page)
    size = min(max(1, size), 100)
    status_filter = (project_status or "").strip().upper()
    if status_filter and status_filter not in PROJECT_STATUSES:
        raise HTTPException(400, "Invalid project_status filter")
    converted_id = _converted_status_id(db)

    def scoped(apply_search: bool, apply_status: bool):
        q = _base_query(db, u, converted_id)
        if apply_search and search:
            like = f"%{_escape_like(search.strip())}%"
            q = q.filter(or_(
                Lead.customer_name.ilike(like, escape="\\"),
                Lead.company_name.ilike(like, escape="\\"),
                Lead.contact_number.ilike(like, escape="\\"),
                Lead.enquiry_number.ilike(like, escape="\\"),
                Lead.email.ilike(like, escape="\\"),
                Lead.city.ilike(like, escape="\\"),
                Lead.location.ilike(like, escape="\\"),
                Lead.contact_person.ilike(like, escape="\\"),
                Lead.configurations.ilike(like, escape="\\"),
            ))
        if apply_status and status_filter:
            q = q.filter(Lead.project_status == status_filter)
        return q

    # Summary respects search but not the status filter, so the OnGoing /
    # Completed counts stay meaningful while a filter is selected.
    summary_q = scoped(apply_search=True, apply_status=False)
    summary = {
        "total": 0, "ongoing": 0, "completed": 0,
        "under_amc": 0, "not_under_amc": 0,
        "total_value": 0, "ongoing_value": 0, "completed_value": 0,
        "under_amc_value": 0, "not_under_amc_value": 0,
    }
    value_rows = (
        summary_q.with_entities(
            Lead.project_status, func.count(),
            func.coalesce(func.sum(Lead.quotation_value), 0),
        )
        .group_by(Lead.project_status)
        .all()
    )
    for st, n, val in value_rows:
        count = int(n or 0)
        amount = int(round(float(val or 0)))
        summary["total"] += count
        summary["total_value"] += amount
        key = (st or "ONGOING")
        if key == "COMPLETED":
            summary["completed"] += count
            summary["completed_value"] += amount
        elif key == "UNDER_AMC":
            summary["under_amc"] += count
            summary["under_amc_value"] += amount
        elif key == "NOT_UNDER_AMC":
            summary["not_under_amc"] += count
            summary["not_under_amc_value"] += amount
        else:
            summary["ongoing"] += count
            summary["ongoing_value"] += amount

    q = scoped(apply_search=True, apply_status=True)
    total = q.count()
    rows = q.order_by(Lead.updated_at.desc(), Lead.id.desc()).offset((page - 1) * size).limit(size).all()

    prod_ids = {r.product_id for r in rows if r.product_id}
    src_ids = {r.source_id for r in rows if r.source_id}
    emp_ids = {r.primary_employee_id for r in rows if r.primary_employee_id}
    products = {p.id: p.name for p in db.query(Product).filter(Product.id.in_(prod_ids)).all()} if prod_ids else {}
    sources = {s.id: s.name for s in db.query(LeadSource).filter(LeadSource.id.in_(src_ids)).all()} if src_ids else {}
    employees = {x.id: x.name for x in db.query(User).filter(User.id.in_(emp_ids)).all()} if emp_ids else {}

    lead_ids = [r.id for r in rows]
    converted_at: dict = {}
    files_by_lead: dict = {lid: [] for lid in lead_ids}
    logos_by_lead: dict = {}
    if lead_ids:
        if converted_id is not None:
            hist = (
                db.query(LeadStatusHistory.lead_id, LeadStatusHistory.changed_at)
                .filter(LeadStatusHistory.lead_id.in_(lead_ids),
                        LeadStatusHistory.new_status_id == converted_id)
                .order_by(LeadStatusHistory.changed_at.desc())
                .all()
            )
            for lid_, at in hist:
                converted_at.setdefault(lid_, at)
        docs = (
            db.query(LeadDocument)
            .filter(LeadDocument.lead_id.in_(lead_ids), LeadDocument.document_type == PROJECT_DOC_TYPE)
            .order_by(LeadDocument.uploaded_at.asc(), LeadDocument.id.asc())
            .all()
        )
        for d in docs:
            files_by_lead.setdefault(d.lead_id, []).append(_doc_dict(d))
        logo_docs = (
            db.query(LeadDocument)
            .filter(LeadDocument.lead_id.in_(lead_ids),
                    LeadDocument.document_type == PROJECT_LOGO_DOC_TYPE)
            .order_by(LeadDocument.uploaded_at.desc(), LeadDocument.id.desc())
            .all()
        )
        for d in logo_docs:
            logos_by_lead.setdefault(d.lead_id, _doc_dict(d))

    items = [
        _project_dict(
            r, products, sources, employees,
            converted_at.get(r.id) or r.updated_at, files_by_lead.get(r.id, []),
            logos_by_lead.get(r.id),
        )
        for r in rows
    ]
    return {"total": total, "summary": summary, "items": items}


def _project_dict(r: Lead, products: dict, sources: dict, employees: dict, converted_at=None, files=None, logo=None):
    files = files or []
    at = converted_at or r.updated_at
    return {
        "id": str(r.id),
        "enquiry_number": r.enquiry_number,
        "enquiry_date": str(r.enquiry_date) if r.enquiry_date else None,
        "customer_name": r.customer_name,
        "company_name": r.company_name,
        "location": r.location or "",
        "city": r.city or "",
        "contact_number": r.contact_number,
        "alternate_contact": r.alternate_contact or "",
        "email": r.email,
        "product_id": str(r.product_id) if r.product_id else None,
        "product_name": products.get(r.product_id, "") or r.product_raw or "",
        "product_raw": r.product_raw or "",
        "quantity_raw": r.quantity_raw,
        "quantity_num": float(r.quantity_num) if r.quantity_num is not None else None,
        "source_id": str(r.source_id) if r.source_id else None,
        "source_name": sources.get(r.source_id, ""),
        "lead_value": _money_str(r.lead_value),
        "quotation_value": _money_str(r.quotation_value),
        "status_id": str(r.status_id),
        "project_status": getattr(r, "project_status", None) or "ONGOING",
        "is_added_project": bool(getattr(r, "is_added_project", False)),
        "contact_person": getattr(r, "contact_person", "") or "",
        "configurations": _parse_configurations(getattr(r, "configurations", None)),
        "primary_employee_id": str(r.primary_employee_id) if r.primary_employee_id else None,
        "primary_employee_name": employees.get(r.primary_employee_id, ""),
        "converted_at": at.isoformat() if at else None,
        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
        "files": files,
        "files_count": len(files),
        "logo": logo,
    }


class ProjectCreate(BaseModel):
    """Admin-only converted project creation (Add Project dialog fields)."""
    enquiry_number: str = ""
    enquiry_date: date | None = None
    customer_name: str = ""
    company_name: str = ""
    contact_number: str = ""
    city: str = ""
    product_id: UUID | None = None
    product_name: str = ""
    quantity_raw: str = ""
    number_of_cars: str | None = None
    quotation_value: Decimal | None = None
    project_status: str = "ONGOING"
    contact_person: str = ""
    configurations: list[str] | None = None


@router.post("")
def create_project(
    body: ProjectCreate,
    db: Session = Depends(get_db), u: User = Depends(admin_only),
):
    """Create a lead directly in Converted status so it appears in Project List.

    Enquiry number is optional: when supplied by the admin it is used as typed
    (and kept unique); when blank the system allocates the next ENQ number.
    """
    _require_admin(u)
    converted_id = _converted_status_id(db)
    if converted_id is None:
        raise HTTPException(400, "Converted status missing — run seed")

    phone = (body.contact_number or "").strip()
    custom_enquiry = (body.enquiry_number or "").strip()
    product_name = (body.product_name or "").strip()
    cars_raw = body.number_of_cars if body.number_of_cars is not None else body.quantity_raw
    project_status = (body.project_status or "").strip().upper()

    errors: list[str] = []
    if not phone:
        errors.append("Enter a valid 10-digit Contact No.")
    elif not is_valid_phone(phone):
        errors.append("You have entered wrong Contact No. — 10-digit Indian mobile starting with 6–9")
    if body.enquiry_date and body.enquiry_date > datetime.now(ZoneInfo("Asia/Kolkata")).date():
        errors.append("You have entered wrong Date Received — future dates are not allowed")

    cars, car_err = _validate_form_cars(cars_raw, product_name)
    if car_err:
        errors.append(car_err)

    prod = None
    if body.product_id or product_name:
        prod = db.get(Product, body.product_id) if body.product_id else _norm_product(db, product_name)
        if not prod:
            errors.append("You have entered wrong Product / Type")

    phone_n = norm_phone(phone) if phone and is_valid_phone(phone) else ""
    if phone_n and db.query(Lead).filter_by(contact_number_norm=phone_n).first():
        errors.append("You have entered wrong Contact No. — duplicate phone already exists")

    if custom_enquiry:
        if len(custom_enquiry) > 64:
            errors.append("Enquiry number is too long (max 64 characters)")
        elif db.query(Lead.id).filter(func.lower(Lead.enquiry_number) == custom_enquiry.lower()).first():
            errors.append("You have entered wrong Enquiry no — already exists")

    if project_status not in PROJECT_STATUSES:
        errors.append(PROJECT_STATUS_ERROR)
    contact_person = (body.contact_person or "").strip()
    if len(contact_person) > 500:
        errors.append("Contact person text is too long (max 500 characters)")
    configs = list(body.configurations or [])
    for c in configs:
        if not isinstance(c, str) or not c.strip():
            errors.append("Each project configuration must be a non-empty string")
            break

    quotation_value = None
    if body.quotation_value is not None:
        quotation_value = round_money(body.quotation_value)
        if quotation_value is None or quotation_value < 0:
            errors.append("Project Value must be a whole number ₹0 or more (no decimals)")

    if errors:
        raise HTTPException(400, " · ".join(errors))

    if custom_enquiry:
        enquiry_number = custom_enquiry
        suffix = parse_enquiry_suffix(custom_enquiry)
        if suffix is not None and suffix > 0:
            seq = db.query(EnquirySequence).with_for_update().first()
            if not seq:
                seq = EnquirySequence(last_number=0)
                db.add(seq)
                db.flush()
            if suffix > int(seq.last_number or 0):
                seq.last_number = suffix
                db.flush()
    else:
        enquiry_number = next_enquiry_number(db)

    lead = Lead(
        enquiry_number=enquiry_number,
        legacy_enquiry_no=None,
        enquiry_date=body.enquiry_date or date.today(),
        customer_name=(body.customer_name or "").strip(),
        company_name=(body.company_name or "").strip(),
        contact_number=phone,
        contact_number_norm=phone_n,
        city=(body.city or "").strip(),
        product_raw=prod.name if prod else product_name,
        quantity_raw=str(cars) if cars is not None else "",
        quantity_num=cars,
        quotation_value=quotation_value,
        product_id=prod.id if prod else None,
        status_id=converted_id,
        project_status=project_status,
        is_added_project=True,
        contact_person=contact_person,
        configurations=_serialize_configurations(configs),
        created_by=u.id,
    )
    stop_followup_sla(lead)
    apply_pricing_to_lead(lead, product=prod)
    db.add(lead)
    db.flush()
    db.add(LeadStatusHistory(
        lead_id=lead.id, old_status_id=None, new_status_id=converted_id,
        changed_by=u.id, reason="admin add converted project",
    ))
    db.commit()
    live.bump()
    db.refresh(lead)
    return _project_dict(
        lead,
        {prod.id: prod.name} if prod else {},
        {},
        {},
    )


class ProjectStatusIn(BaseModel):
    project_status: str


@router.patch("/{lid}/project-status")
def set_project_status(
    lid: UUID, body: ProjectStatusIn,
    db: Session = Depends(get_db), u: User = Depends(admin_only),
):
    _require_admin(u)
    value = (body.project_status or "").strip().upper()
    if value not in PROJECT_STATUSES:
        raise HTTPException(400, PROJECT_STATUS_ERROR)
    lead = _project_for_user(db, lid, u)
    lead.project_status = value
    db.commit()
    return {"id": str(lead.id), "project_status": lead.project_status}


class ContactPersonIn(BaseModel):
    contact_person: str | None = None


@router.patch("/{lid}/contact-person")
def set_contact_person(
    lid: UUID, body: ContactPersonIn,
    db: Session = Depends(get_db), u: User = Depends(admin_only),
):
    """Replace the free-text Contact Person field (admin only).

    One text field: the admin may type any combination of name, phone
    and/or email (typically one per line). "" clears it; overlong input is
    rejected (400) with nothing saved, so the UI can restore the old value.
    """
    _require_admin(u)
    value = (body.contact_person or "").strip()
    if len(value) > 500:
        raise HTTPException(400, "Contact person text is too long (max 500 characters)")
    lead = _project_for_user(db, lid, u)
    lead.contact_person = value
    db.commit()
    return {"id": str(lead.id), "contact_person": lead.contact_person or ""}


class ProjectConfigurationIn(BaseModel):
    configuration: str


@router.post("/{lid}/configuration")
def add_project_configuration(
    lid: UUID, body: ProjectConfigurationIn,
    db: Session = Depends(get_db), u: User = Depends(admin_only),
):
    """Append a configuration string to a project's list (admin only).

    The frontend combines the selected matrix / ground-base / number toggles
    into a single string (e.g. "3x3 Ground -6,-5,-4,-3,-2,-1,+1,+2,+3")
    and posts it here; duplicates are ignored.
    """
    _require_admin(u)
    config = (body.configuration or "").strip()
    if not config:
        raise HTTPException(400, "Configuration must not be empty")
    lead = _project_for_user(db, lid, u)
    configs = _parse_configurations(getattr(lead, "configurations", None))
    if config not in configs:
        configs.append(config)
    lead.configurations = _serialize_configurations(configs)
    db.commit()
    db.refresh(lead)
    return {"id": str(lead.id), "configurations": _parse_configurations(lead.configurations)}


@router.delete("/{lid}/configuration")
def remove_project_configuration(
    lid: UUID, configuration: str = Query(...),
    db: Session = Depends(get_db), u: User = Depends(admin_only),
):
    """Remove a configuration string from a project's list (admin only)."""
    _require_admin(u)
    config = (configuration or "").strip()
    if not config:
        raise HTTPException(400, "Configuration must not be empty")
    lead = _project_for_user(db, lid, u)
    configs = _parse_configurations(getattr(lead, "configurations", None))
    if config not in configs:
        raise HTTPException(404, "Configuration not found")
    configs = [c for c in configs if c != config]
    lead.configurations = _serialize_configurations(configs)
    db.commit()
    return {"id": str(lead.id), "configurations": configs}


@router.delete("/{lid}")
def delete_added_project(
    lid: UUID,
    db: Session = Depends(get_db), u: User = Depends(admin_only),
):
    """Soft-delete a project created via Add Project (admin only).

    Only is_added_project=True rows may be removed here so CRM-converted
    leads stay intact. Associated media/logo files are deleted from storage
    and the database before the lead is deactivated.
    """
    _require_admin(u)
    lead = _project_for_user(db, lid, u)
    if not lead.is_added_project:
        raise HTTPException(404, "Added project not found")
    docs = (
        db.query(LeadDocument)
        .filter(
            LeadDocument.lead_id == lead.id,
            LeadDocument.document_type.in_((PROJECT_DOC_TYPE, PROJECT_LOGO_DOC_TYPE)),
        )
        .all()
    )
    for doc in docs:
        _delete_stored_path(doc.stored_path)
        db.delete(doc)
    lead.is_active = False
    db.commit()
    live.bump()
    return {"id": str(lid), "deleted": True}


@router.get("/{lid}/files")
def list_project_files(lid: UUID, db: Session = Depends(get_db), u: User = Depends(current_user)):
    lead = _project_for_user(db, lid, u)
    docs = (
        db.query(LeadDocument)
        .filter_by(lead_id=lead.id, document_type=PROJECT_DOC_TYPE)
        .order_by(LeadDocument.uploaded_at.asc(), LeadDocument.id.asc())
        .all()
    )
    return {"files": [_doc_dict(d) for d in docs]}


@router.post("/{lid}/files")
async def upload_project_file(
    lid: UUID, file: UploadFile = File(...),
    db: Session = Depends(get_db), u: User = Depends(admin_only),
):
    _require_admin(u)
    lead = _project_for_user(db, lid, u)
    max_bytes = max(1, settings.PROJECT_MAX_UPLOAD_MB) * 1024 * 1024
    try:
        path, size = await get_storage().save_stream(str(lid), file.filename, file, max_bytes)
    except ValueError as exc:
        msg = str(exc)
        raise HTTPException(413 if "too large" in msg.lower() else 400, msg)
    doc = LeadDocument(
        lead_id=lead.id, file_name=file.filename or "unnamed", stored_path=path,
        content_type=file.content_type or "", size_bytes=size,
        document_type=PROJECT_DOC_TYPE, uploaded_by=u.id,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return _doc_dict(doc)


def _delete_stored_path(stored_path: str | None) -> None:
    root = Path(settings.STORAGE_DIR).resolve()
    path = Path(stored_path or "").resolve()
    if path.is_relative_to(root):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            log.exception("Could not delete project file %s", stored_path)


def _logo_doc(db: Session, lead_id: UUID) -> LeadDocument | None:
    return (
        db.query(LeadDocument)
        .filter_by(lead_id=lead_id, document_type=PROJECT_LOGO_DOC_TYPE)
        .order_by(LeadDocument.uploaded_at.desc(), LeadDocument.id.desc())
        .first()
    )


@router.post("/{lid}/logo")
async def upload_company_logo(
    lid: UUID, file: UploadFile = File(...),
    db: Session = Depends(get_db), u: User = Depends(admin_only),
):
    """Upload or replace the company logo shown in the project card's circle."""
    _require_admin(u)
    lead = _project_for_user(db, lid, u)
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in LOGO_EXTS or (file.content_type and not (file.content_type or "").startswith("image/")):
        raise HTTPException(400, "Company logo must be a JPG, PNG, WEBP or GIF image")
    max_bytes = max(1, settings.PROJECT_MAX_UPLOAD_MB) * 1024 * 1024
    try:
        path, size = await get_storage().save_stream(str(lid), file.filename, file, max_bytes)
    except ValueError as exc:
        msg = str(exc)
        raise HTTPException(413 if "too large" in msg.lower() else 400, msg)

    previous = (
        db.query(LeadDocument)
        .filter_by(lead_id=lead.id, document_type=PROJECT_LOGO_DOC_TYPE)
        .all()
    )
    for old in previous:
        old_path = old.stored_path
        db.delete(old)
        _delete_stored_path(old_path)
    doc = LeadDocument(
        lead_id=lead.id, file_name=file.filename or "logo", stored_path=path,
        content_type=file.content_type or "", size_bytes=size,
        document_type=PROJECT_LOGO_DOC_TYPE, uploaded_by=u.id,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return _doc_dict(doc)


@router.delete("/{lid}/logo")
def delete_company_logo(
    lid: UUID,
    db: Session = Depends(get_db), u: User = Depends(admin_only),
):
    _require_admin(u)
    lead = _project_for_user(db, lid, u)
    docs = (
        db.query(LeadDocument)
        .filter_by(lead_id=lead.id, document_type=PROJECT_LOGO_DOC_TYPE)
        .all()
    )
    if not docs:
        raise HTTPException(404, "Company logo not found")
    for doc in docs:
        old_path = doc.stored_path
        db.delete(doc)
        _delete_stored_path(old_path)
    db.commit()
    return {"deleted": True}


def _stored_file(doc: LeadDocument) -> Path:
    root = Path(settings.STORAGE_DIR).resolve()
    path = Path(doc.stored_path or "").resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(404, "File not found")
    return path


def _doc_for_lead(db: Session, lid: UUID, doc_id: UUID, u: User) -> LeadDocument:
    lead = _project_for_user(db, lid, u)
    doc = db.get(LeadDocument, doc_id)
    if not doc or doc.lead_id != lead.id or doc.document_type not in (PROJECT_DOC_TYPE, PROJECT_LOGO_DOC_TYPE):
        raise HTTPException(404, "File not found")
    return doc


@router.get("/{lid}/files/{doc_id}/content")
def get_project_file_content(
    lid: UUID, doc_id: UUID, download: str = "",
    db: Session = Depends(get_db), u: User = Depends(current_user),
):
    doc = _doc_for_lead(db, lid, doc_id, u)
    path = _stored_file(doc)
    media_type = _media_type(doc)
    if download in ("1", "true", "yes"):
        return FileResponse(path, media_type=media_type, filename=doc.file_name)
    safe_name = quote(os.path.basename(doc.file_name or "file"))
    return FileResponse(
        path, media_type=media_type,
        headers={"Content-Disposition": f'inline; filename="{safe_name}"'},
    )


@router.delete("/{lid}/files/{doc_id}")
def delete_project_file(
    lid: UUID, doc_id: UUID,
    db: Session = Depends(get_db), u: User = Depends(admin_only),
):
    _require_admin(u)
    doc = _doc_for_lead(db, lid, doc_id, u)
    old_path = doc.stored_path
    db.delete(doc)
    db.commit()
    _delete_stored_path(old_path)
    return {"id": str(doc_id), "deleted": True}
