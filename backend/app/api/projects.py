"""Project List: converted leads presented as projects (admin sidebar).

A project is a lead whose *current* status is "Converted" (and is_active).
Each project carries a progress ``project_status`` of ONGOING/COMPLETED/ON_HOLD and a
separate AMC status (UNDER_AMC/NOT_UNDER_AMC with an expiry date; completing
a project starts a 1-year Under AMC term counted from Date Received) that only an admin may change, plus
image/audio files (stored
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
from io import BytesIO
from pathlib import Path
from urllib.parse import quote
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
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
from app.services.lead_service import parse_enquiry_suffix, stop_followup_sla
from app.services.normalize import is_valid_phone, norm_phone
from app.services.pricing import apply_pricing_to_lead, round_money
from app.services.project_export import build_project_excel, build_project_pdf
from app.services.project_location import fill_lead_location
from app.utils.storage import get_storage

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/projects", tags=["projects"])

STATUS_CONVERTED = "Converted"
# Progress is kept separate from AMC: a project is OnGoing, Completed or
# On Hold, and (once Completed) separately Under AMC or Not under AMC.
PROJECT_STATUSES = ("ONGOING", "COMPLETED", "ON_HOLD")
PROJECT_STATUS_LABELS = {
    "ONGOING": "OnGoing",
    "COMPLETED": "Completed",
    "ON_HOLD": "On Hold",
}
PROJECT_STATUS_ERROR = "Project status must be one of: " + ", ".join(PROJECT_STATUSES)
AMC_STATUSES = ("UNDER_AMC", "NOT_UNDER_AMC")
AMC_STATUS_LABELS = {
    "UNDER_AMC": "Under AMC",
    "NOT_UNDER_AMC": "Not under AMC",
}
AMC_STATUS_ERROR = "AMC status must be one of: " + ", ".join(AMC_STATUSES)
PROJECT_DOC_TYPE = "ProjectMedia"
PROJECT_LOGO_DOC_TYPE = "CompanyLogo"
PROJECT_CERTIFICATE_DOC_TYPE = "CompletionCertificate"
LOGO_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
# Completion certificates are a single small document per project card.
CERTIFICATE_MAX_BYTES = 2 * 1024 * 1024
CERTIFICATE_EXTS = {".pdf", ".jpg", ".jpeg", ".png", ".webp"}

_MEDIA_OVERRIDES = {
    ".m4a": "audio/mp4", ".aac": "audio/aac", ".flac": "audio/flac",
    ".ogg": "audio/ogg", ".oga": "audio/ogg", ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
}


def _today() -> date:
    return datetime.now(ZoneInfo("Asia/Kolkata")).date()


def _plus_one_year(d: date) -> date:
    try:
        return d.replace(year=d.year + 1)
    except ValueError:  # 29 Feb -> 28 Feb next year
        return d.replace(year=d.year + 1, day=28)


def _coerce_date(value) -> date | None:
    """Coerce a date/datetime/ISO-string value to a plain date, else None."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _default_amc_end_date(received=None, fallback=None) -> date:
    """Automatic 1-year AMC expiry: Date Received + 1 year.

    Falls back to ``fallback`` (the completion date, or today when not
    given) when no Date Received is recorded.
    """
    base = _coerce_date(received) or _coerce_date(fallback) or _today()
    return _plus_one_year(base)


def _amc_end_for_lead(lead, fallback=None) -> date:
    return _default_amc_end_date(getattr(lead, "enquiry_date", None), fallback)


def _progress_of(raw) -> str:
    """Progress value for display/storage checks (legacy AMC values are Completed)."""
    value = str(raw or "ONGOING").strip().upper()
    if value in AMC_STATUSES:
        return "COMPLETED"
    return value if value in PROJECT_STATUSES else "ONGOING"


def _effective_amc_status(amc_status, amc_end_date, project_status=None) -> str:
    """AMC status after expiry: an Under AMC term past its end date reads Not."""
    stored = str(amc_status or "").strip().upper()
    if stored not in AMC_STATUSES:
        # Legacy rows (pre-migration payloads) carried AMC in project_status.
        legacy = str(project_status or "").strip().upper()
        stored = legacy if legacy in AMC_STATUSES else "NOT_UNDER_AMC"
    if stored != "UNDER_AMC":
        return "NOT_UNDER_AMC"
    end = amc_end_date
    if isinstance(end, str):
        try:
            end = date.fromisoformat(end[:10])
        except ValueError:
            end = None
    if end is not None and end < _today():
        return "NOT_UNDER_AMC"
    return "UNDER_AMC"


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


def _fill_missing_locations(db: Session, q) -> None:
    """Persist inferred state/district/area so cards, filters and search agree.

    Converted CRM leads often only have city/location, and uploaded projects
    may have a street address whose locality was never copied into area.
    """
    changed = False
    for lead in q.all():
        if fill_lead_location(lead):
            changed = True
    if changed:
        db.commit()


@router.get("/filters")
def get_project_filters(
    db: Session = Depends(get_db), u: User = Depends(current_user),
    state: str = "", district: str = "",
):
    """Distinct filter options for the Advanced Filters panel.

    States/districts/areas/products/configurations are taken from current
    projects only. Districts can be scoped to one state and areas to one
    state/district; configurations are the individual saved configuration
    strings (parsed out of the JSON lists).
    """
    if _role_name(u) not in ("ADMIN", "EMPLOYEE"):
        raise HTTPException(403, "Not allowed")
    converted_id = _converted_status_id(db)
    base_q = _base_query(db, u, converted_id)
    _fill_missing_locations(db, base_q)

    states = [r[0] for r in base_q.with_entities(Lead.state)
              .filter(Lead.state != "")
              .distinct().order_by(Lead.state).all()]

    district_q = base_q.with_entities(Lead.district).filter(Lead.district != "")
    if (state or "").strip():
        district_q = district_q.filter(Lead.state == state.strip())
    districts = [r[0] for r in district_q.distinct().order_by(Lead.district).all()]

    area_q = base_q.with_entities(Lead.area).filter(Lead.area != "")
    if (state or "").strip():
        area_q = area_q.filter(Lead.state == state.strip())
    if (district or "").strip():
        area_q = area_q.filter(Lead.district == district.strip())
    areas = [r[0] for r in area_q.distinct().order_by(Lead.area).all()]

    prod_ids = [r[0] for r in base_q.with_entities(Lead.product_id)
                .filter(Lead.product_id.is_not(None)).distinct().all()]
    products = []
    if prod_ids:
        products = [
            {"id": str(p.id), "name": p.name}
            for p in db.query(Product).filter(Product.id.in_(prod_ids))
            .order_by(Product.name).all()
        ]

    config_values = set()
    for (raw,) in base_q.with_entities(Lead.configurations).filter(
            Lead.configurations.is_not(None), Lead.configurations != "").all():
        config_values.update(_parse_configurations(raw))

    return {
        "states": states,
        "districts": districts,
        "areas": areas,
        "products": products,
        "configurations": sorted(config_values),
    }


@router.get("")
def list_projects(
    db: Session = Depends(get_db), u: User = Depends(current_user),
    search: str = "", project_status: str = "", amc_status: str = "",
    state: str = "", district: str = "", area: str = "", configuration: str = "",
    product: str = "", cars_min: str = "", cars_max: str = "",
    page: int = 1, size: int = 20,
):
    if _role_name(u) not in ("ADMIN", "EMPLOYEE"):
        raise HTTPException(403, "Not allowed")
    page = max(1, page)
    size = min(max(1, size), 100)
    status_filter = (project_status or "").strip().upper()
    if status_filter and status_filter not in PROJECT_STATUSES:
        raise HTTPException(400, "Invalid project_status filter")
    amc_filter = (amc_status or "").strip().upper()
    if amc_filter and amc_filter not in AMC_STATUSES:
        raise HTTPException(400, "Invalid amc_status filter")
    state_filter = (state or "").strip()
    district_filter = (district or "").strip()
    area_filter = (area or "").strip()
    config_filter = (configuration or "").strip()
    product_filter = (product or "").strip()
    product_id_filter = None
    if product_filter:
        try:
            product_id_filter = UUID(product_filter)
        except ValueError:
            product_id_filter = None  # unparseable id matches nothing (handled below)
    cars_min_filter = None
    cars_max_filter = None
    if (cars_min or "").strip():
        try:
            cars_min_filter = float(cars_min.strip())
        except ValueError:
            raise HTTPException(400, "cars_min must be a number")
    if (cars_max or "").strip():
        try:
            cars_max_filter = float(cars_max.strip())
        except ValueError:
            raise HTTPException(400, "cars_max must be a number")
    converted_id = _converted_status_id(db)
    _fill_missing_locations(db, _base_query(db, u, converted_id))
    today = _today()

    def _amc_filter_q(q):
        """Effective AMC filter: only Completed projects carry AMC, and an
        Under AMC term past its end date counts as Not under AMC."""
        q = q.filter(Lead.project_status == "COMPLETED")
        if amc_filter == "UNDER_AMC":
            q = q.filter(
                Lead.amc_status == "UNDER_AMC",
                or_(Lead.amc_end_date.is_(None), Lead.amc_end_date >= today),
            )
        elif amc_filter == "NOT_UNDER_AMC":
            q = q.filter(or_(
                Lead.amc_status != "UNDER_AMC",
                Lead.amc_end_date < today,
            ))
        return q

    def scoped(apply_search: bool, apply_status: bool, apply_amc: bool = False,
               apply_advanced: bool = False):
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
                Lead.address.ilike(like, escape="\\"),
                Lead.state.ilike(like, escape="\\"),
                Lead.district.ilike(like, escape="\\"),
                Lead.area.ilike(like, escape="\\"),
                Lead.contact_person.ilike(like, escape="\\"),
                Lead.configurations.ilike(like, escape="\\"),
            ))
        if apply_status and status_filter:
            q = q.filter(Lead.project_status == status_filter)
        if apply_amc and amc_filter:
            q = _amc_filter_q(q)
        if apply_advanced:
            if state_filter:
                q = q.filter(Lead.state == state_filter)
            if district_filter:
                q = q.filter(Lead.district == district_filter)
            if area_filter:
                q = q.filter(Lead.area == area_filter)
            if config_filter:
                like_cfg = f"%{_escape_like(config_filter)}%"
                q = q.filter(Lead.configurations.ilike(like_cfg, escape="\\"))
            if product_filter:
                # Parse once above; an unparseable id can match no project.
                q = q.filter(Lead.product_id == product_id_filter) \
                    if product_id_filter is not None else q.filter(Lead.id.is_(None))
            if cars_min_filter is not None:
                q = q.filter(Lead.quantity_num.is_not(None),
                             Lead.quantity_num >= cars_min_filter)
            if cars_max_filter is not None:
                q = q.filter(Lead.quantity_num.is_not(None),
                             Lead.quantity_num <= cars_max_filter)
        return q

    # Summary respects search but neither filter, so the OnGoing / Completed
    # and Under / Not under AMC counts stay meaningful while a filter is on.
    summary_q = scoped(apply_search=True, apply_status=False)
    summary = {
        "total": 0, "ongoing": 0, "completed": 0, "on_hold": 0,
        "under_amc": 0, "not_under_amc": 0,
        "total_value": 0, "ongoing_value": 0, "completed_value": 0,
        "on_hold_value": 0,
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
        key = _progress_of(st)
        if key == "COMPLETED":
            summary["completed"] += count
            summary["completed_value"] += amount
        elif key == "ON_HOLD":
            summary["on_hold"] += count
            summary["on_hold_value"] += amount
        else:
            summary["ongoing"] += count
            summary["ongoing_value"] += amount

    # AMC counts cover Completed projects only, using the effective status
    # (an expired Under AMC term counts as Not under AMC).
    under_q = scoped(apply_search=True, apply_status=False).filter(
        Lead.project_status == "COMPLETED",
        Lead.amc_status == "UNDER_AMC",
        or_(Lead.amc_end_date.is_(None), Lead.amc_end_date >= today),
    )
    under_row = under_q.with_entities(
        func.count(), func.coalesce(func.sum(Lead.quotation_value), 0),
    ).one()
    summary["under_amc"] = int(under_row[0] or 0)
    summary["under_amc_value"] = int(round(float(under_row[1] or 0)))
    summary["not_under_amc"] = summary["completed"] - summary["under_amc"]
    summary["not_under_amc_value"] = (
        summary["completed_value"] - summary["under_amc_value"]
    )

    q = scoped(apply_search=True, apply_status=True, apply_amc=True,
               apply_advanced=True)
    total = q.count()
    # Newest enquiry date first; projects with no enquiry date come last.
    rows = (
        q.order_by(Lead.enquiry_date.desc().nullslast(), Lead.id.desc())
        .offset((page - 1) * size)
        .limit(size)
        .all()
    )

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
    certs_by_lead: dict = {}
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
        cert_docs = (
            db.query(LeadDocument)
            .filter(LeadDocument.lead_id.in_(lead_ids),
                    LeadDocument.document_type == PROJECT_CERTIFICATE_DOC_TYPE)
            .order_by(LeadDocument.uploaded_at.desc(), LeadDocument.id.desc())
            .all()
        )
        for d in cert_docs:
            certs_by_lead.setdefault(d.lead_id, _doc_dict(d))

    items = [
        _project_dict(
            r, products, sources, employees,
            converted_at.get(r.id) or r.updated_at, files_by_lead.get(r.id, []),
            logos_by_lead.get(r.id), certs_by_lead.get(r.id),
        )
        for r in rows
    ]
    return {"total": total, "summary": summary, "items": items}


@router.get("/export")
def export_projects(
    format: str = "excel", search: str = "", project_status: str = "",
    amc_status: str = "", state: str = "", district: str = "", area: str = "",
    configuration: str = "", product: str = "", cars_min: str = "",
    cars_max: str = "",
    db: Session = Depends(get_db), u: User = Depends(current_user),
):
    """Download ALL projects matching the current filters (same set as the list).

    Available to admins and employees (same visibility as the Project List).
    The workbook/PDF carries the E-Star logo and the active filter line.
    """
    if _role_name(u) not in ("ADMIN", "EMPLOYEE"):
        raise HTTPException(403, "Not allowed")
    fmt = (format or "").strip().lower()
    if fmt not in ("excel", "pdf"):
        raise HTTPException(400, "format must be 'excel' or 'pdf'")

    items: list[dict] = []
    page = 1
    while True:
        result = list_projects(
            db=db, u=u, search=search, project_status=project_status,
            amc_status=amc_status, state=state, district=district, area=area,
            configuration=configuration, product=product,
            cars_min=cars_min, cars_max=cars_max, page=page, size=100,
        )
        batch = result["items"]
        items.extend(batch)
        if not batch or len(items) >= int(result["total"] or 0):
            break
        page += 1

    filters: list[str] = []
    if (search or "").strip():
        filters.append(f"Search: {search.strip()}")
    status_filter = (project_status or "").strip().upper()
    if status_filter in PROJECT_STATUS_LABELS:
        filters.append(f"Progress: {PROJECT_STATUS_LABELS[status_filter]}")
    amc_filter = (amc_status or "").strip().upper()
    if amc_filter in AMC_STATUS_LABELS:
        filters.append(f"AMC: {AMC_STATUS_LABELS[amc_filter]}")
    if (state or "").strip():
        filters.append(f"State: {state.strip()}")
    if (district or "").strip():
        filters.append(f"District: {district.strip()}")
    if (area or "").strip():
        filters.append(f"Area: {area.strip()}")
    if (configuration or "").strip():
        filters.append(f"Configuration: {configuration.strip()}")
    if (product or "").strip():
        prod_name = ""
        try:
            prod = db.query(Product).filter(Product.id == UUID(product.strip())).first()
            prod_name = prod.name if prod else ""
        except ValueError:
            prod_name = ""
        filters.append(f"Product: {prod_name or product.strip()}")
    cars_min_val = (cars_min or "").strip()
    cars_max_val = (cars_max or "").strip()
    if cars_min_val and cars_max_val:
        filters.append(f"Cars: {cars_min_val}–{cars_max_val}")
    elif cars_min_val:
        filters.append(f"Cars: ≥ {cars_min_val}")
    elif cars_max_val:
        filters.append(f"Cars: ≤ {cars_max_val}")

    filename = f"Project_List_{date.today().isoformat()}.{'xlsx' if fmt == 'excel' else 'pdf'}"
    if fmt == "excel":
        content = build_project_excel(items, filters)
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        content = BytesIO(build_project_pdf(items, filters))
        media_type = "application/pdf"
    return StreamingResponse(
        content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _project_dict(r: Lead, products: dict, sources: dict, employees: dict, converted_at=None, files=None, logo=None, certificate=None):
    files = files or []
    at = converted_at or r.updated_at
    return {
        "id": str(r.id),
        "enquiry_number": r.enquiry_number or "",
        "enquiry_date": str(r.enquiry_date) if r.enquiry_date else None,
        "customer_name": r.customer_name,
        "company_name": r.company_name,
        "location": r.location or "",
        "city": r.city or "",
        "address": getattr(r, "address", "") or "",
        "state": getattr(r, "state", "") or "",
        "district": getattr(r, "district", "") or "",
        "area": getattr(r, "area", "") or "",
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
        "project_status": _progress_of(getattr(r, "project_status", None)),
        "amc_status": _effective_amc_status(
            getattr(r, "amc_status", None), getattr(r, "amc_end_date", None),
            getattr(r, "project_status", None),
        ),
        "amc_end_date": (
            str(getattr(r, "amc_end_date", None))[:10]
            if getattr(r, "amc_end_date", None) else None
        ),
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
        "certificate": certificate,
    }


class ProjectCreate(BaseModel):
    """Admin-only converted project creation (Add Project dialog fields)."""
    enquiry_number: str = ""
    enquiry_date: date | None = None
    customer_name: str = ""
    company_name: str = ""
    contact_number: str = ""
    city: str = ""
    address: str = ""
    state: str = ""
    district: str = ""
    area: str = ""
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
    (and kept unique); when blank none is stored (NULL) or shown.
    """
    _require_admin(u)
    converted_id = _converted_status_id(db)
    if converted_id is None:
        raise HTTPException(400, "Converted status missing — run seed")

    phone = (body.contact_number or "").strip()
    custom_enquiry = (body.enquiry_number or "").strip()
    address = (body.address or "").strip()
    loc_state = (body.state or "").strip()
    loc_district = (body.district or "").strip()
    loc_area = (body.area or "").strip()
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

    if loc_district and not loc_state:
        errors.append("District can only be selected with a State — pick a State first")
    if loc_area and not loc_district:
        errors.append("Area can only be selected with a District — pick a District first")
    if len(loc_area) > 200:
        errors.append("You have entered wrong Area — too long (max 200 characters)")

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
        enquiry_number = None

    # Creating directly as Completed starts a 1-year Under AMC term
    # counted from Date Received (creation date when none is recorded).
    amc_status = "UNDER_AMC" if project_status == "COMPLETED" else "NOT_UNDER_AMC"
    amc_end_date = _default_amc_end_date(body.enquiry_date, _today()) if project_status == "COMPLETED" else None

    lead = Lead(
        enquiry_number=enquiry_number,
        legacy_enquiry_no=None,
        enquiry_date=body.enquiry_date or date.today(),
        customer_name=(body.customer_name or "").strip(),
        company_name=(body.company_name or "").strip(),
        contact_number=phone,
        contact_number_norm=phone_n,
        city=(body.city or "").strip(),
        address=address,
        state=loc_state,
        district=loc_district,
        area=loc_area,
        product_raw=prod.name if prod else product_name,
        quantity_raw=str(cars) if cars is not None else "",
        quantity_num=cars,
        quotation_value=quotation_value,
        product_id=prod.id if prod else None,
        status_id=converted_id,
        project_status=project_status,
        amc_status=amc_status,
        amc_end_date=amc_end_date,
        is_added_project=True,
        contact_person=contact_person,
        configurations=_serialize_configurations(configs),
        created_by=u.id,
    )
    stop_followup_sla(lead)
    apply_pricing_to_lead(lead, product=prod)
    db.add(lead)
    try:
        db.flush()
        db.add(LeadStatusHistory(
            lead_id=lead.id, old_status_id=None, new_status_id=converted_id,
            changed_by=u.id, reason="admin add converted project",
        ))
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(400, "You have entered wrong Enquiry no — already exists")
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
    """Set progress (OnGoing/Completed/On Hold) and its automatic AMC effect.

    Completing a project starts a 1-year Under AMC term counted from its
    Date Received (completion date when none is recorded); moving it back
    to OnGoing or On Hold clears AMC. Re-saving Completed keeps the current AMC.
    """
    _require_admin(u)
    value = (body.project_status or "").strip().upper()
    if value not in PROJECT_STATUSES:
        raise HTTPException(400, PROJECT_STATUS_ERROR)
    lead = _project_for_user(db, lid, u)
    previous = _progress_of(lead.project_status)
    lead.project_status = value
    if value == "COMPLETED" and previous != "COMPLETED":
        lead.amc_status = "UNDER_AMC"
        lead.amc_end_date = _amc_end_for_lead(lead, _today())
    elif value in ("ONGOING", "ON_HOLD"):
        lead.amc_status = "NOT_UNDER_AMC"
        lead.amc_end_date = None
    db.commit()
    return {
        "id": str(lead.id),
        "project_status": lead.project_status,
        "amc_status": _effective_amc_status(lead.amc_status, lead.amc_end_date, value),
        "amc_end_date": str(lead.amc_end_date) if lead.amc_end_date else None,
    }


class ProjectAmcIn(BaseModel):
    amc_status: str
    amc_end_date: date | None = None


@router.patch("/{lid}/amc")
def set_project_amc(
    lid: UUID, body: ProjectAmcIn,
    db: Session = Depends(get_db), u: User = Depends(admin_only),
):
    """Manually set a Completed project's AMC (admin only).

    Under AMC needs an expiry date: the admin-picked date, or the automatic
    term (Date Received + 1 year, completion date when none recorded) when
    blank. Past dates are rejected with nothing saved. Not under AMC
    clears the expiry date.
    """
    _require_admin(u)
    value = (body.amc_status or "").strip().upper()
    if value not in AMC_STATUSES:
        raise HTTPException(400, AMC_STATUS_ERROR)
    lead = _project_for_user(db, lid, u)
    if value == "UNDER_AMC" and _progress_of(lead.project_status) != "COMPLETED":
        raise HTTPException(400, "AMC starts after the project is Completed")
    if value == "UNDER_AMC":
        if body.amc_end_date:
            end = body.amc_end_date
            if end < _today():
                raise HTTPException(400, "You have entered wrong AMC expiry — past dates are not allowed")
        else:
            end = _amc_end_for_lead(lead, _today())
            if end < _today():
                raise HTTPException(
                    400,
                    "Date Received + 1 year is already past — pick a future AMC expiry date",
                )
        lead.amc_status = "UNDER_AMC"
        lead.amc_end_date = end
    else:
        lead.amc_status = "NOT_UNDER_AMC"
        lead.amc_end_date = None
    db.commit()
    return {
        "id": str(lead.id),
        "amc_status": _effective_amc_status(lead.amc_status, lead.amc_end_date, lead.project_status),
        "amc_end_date": str(lead.amc_end_date) if lead.amc_end_date else None,
    }


class ProjectLocationIn(BaseModel):
    address: str = ""
    state: str = ""
    district: str = ""
    area: str = ""


@router.patch("/{lid}/location")
def set_project_location(
    lid: UUID, body: ProjectLocationIn,
    db: Session = Depends(get_db), u: User = Depends(admin_only),
):
    """Replace a project's Address/State/District/Area (admin only).

    A district without a state or an area without a district is rejected (400)
    with nothing saved. Blank values clear the fields.
    """
    _require_admin(u)
    address = (body.address or "").strip()
    state = (body.state or "").strip()
    district = (body.district or "").strip()
    area = (body.area or "").strip()
    if district and not state:
        raise HTTPException(400, "District can only be selected with a State — pick a State first")
    if area and not district:
        raise HTTPException(400, "Area can only be selected with a District — pick a District first")
    if len(area) > 200:
        raise HTTPException(400, "You have entered wrong Area — too long (max 200 characters)")
    if len(address) > 500:
        raise HTTPException(400, "You have entered wrong Address — too long (max 500 characters)")
    lead = _project_for_user(db, lid, u)
    lead.address = address
    lead.state = state
    lead.district = district
    lead.area = area
    # Keep the legacy lead fields in sync so an explicit clear sticks: the
    # list backfills blank state/district/area from city/location/address.
    lead.city = district
    lead.location = address
    db.commit()
    return {
        "id": str(lead.id),
        "address": lead.address or "",
        "state": lead.state or "",
        "district": lead.district or "",
        "area": lead.area or "",
        "city": lead.city or "",
        "location": lead.location or "",
    }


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
            LeadDocument.document_type.in_((
                PROJECT_DOC_TYPE, PROJECT_LOGO_DOC_TYPE, PROJECT_CERTIFICATE_DOC_TYPE,
            )),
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


@router.post("/{lid}/completion-certificate")
async def upload_completion_certificate(
    lid: UUID, file: UploadFile = File(...),
    db: Session = Depends(get_db), u: User = Depends(admin_only),
):
    """Upload or replace the project's Completion Certificate (admin only).

    One certificate per project; re-uploading replaces the previous file.
    The 2 MB cap is enforced while streaming to disk so an oversized upload
    is rejected (HTTP 413) without being fully buffered.
    """
    _require_admin(u)
    lead = _project_for_user(db, lid, u)
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in CERTIFICATE_EXTS:
        raise HTTPException(400, "Completion certificate must be a PDF or image (JPG, PNG, WEBP)")
    try:
        path, size = await get_storage().save_stream(
            str(lid), file.filename, file, CERTIFICATE_MAX_BYTES,
        )
    except ValueError as exc:
        msg = str(exc)
        raise HTTPException(413 if "too large" in msg.lower() else 400, msg)

    previous = (
        db.query(LeadDocument)
        .filter_by(lead_id=lead.id, document_type=PROJECT_CERTIFICATE_DOC_TYPE)
        .all()
    )
    for old in previous:
        old_path = old.stored_path
        db.delete(old)
        _delete_stored_path(old_path)
    doc = LeadDocument(
        lead_id=lead.id, file_name=file.filename or "completion-certificate",
        stored_path=path, content_type=file.content_type or "", size_bytes=size,
        document_type=PROJECT_CERTIFICATE_DOC_TYPE, uploaded_by=u.id,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return _doc_dict(doc)


@router.delete("/{lid}/completion-certificate")
def delete_completion_certificate(
    lid: UUID,
    db: Session = Depends(get_db), u: User = Depends(admin_only),
):
    """Remove the project's Completion Certificate (admin only)."""
    _require_admin(u)
    lead = _project_for_user(db, lid, u)
    docs = (
        db.query(LeadDocument)
        .filter_by(lead_id=lead.id, document_type=PROJECT_CERTIFICATE_DOC_TYPE)
        .all()
    )
    if not docs:
        raise HTTPException(404, "Completion certificate not found")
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
    if not doc or doc.lead_id != lead.id or doc.document_type not in (
        PROJECT_DOC_TYPE, PROJECT_LOGO_DOC_TYPE, PROJECT_CERTIFICATE_DOC_TYPE,
    ):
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
