"""Standalone quotation template (employee menu, not tied to a lead).

Saved templates live in ``employee_quotation_templates`` with their own REF series
``EEPL{DDMM}Q{seq}R{rev}`` (seq starts at 0, no "CP"), separate from the
lead quotation ``EEPLCP…`` series. First save allocates the next seq at
R0; editing and saving again bumps the revision (R1, R2, …) like the lead
form. The admin Quotation Report expands each downloaded template into one
row per option, from the snapshot taken when its PDF was downloaded.
"""
import json
from datetime import date, datetime, timezone
from io import BytesIO
from urllib.parse import quote as url_quote
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.deps import current_user
from app.db.session import get_db
from app.models import QuotationTemplate, User
from app.schemas import QuoteTemplateIn, QuoteTemplateSaveIn
from app.services.quotation_form import (
    build_quotation_form_pdf,
    build_template_ref,
    bump_revision,
    clean_extra_lines,
    enquiry_ddmm,
    first_to_line,
    next_template_seq,
    quotation_pdf_filename,
)

router = APIRouter(prefix="/api/quotation-template", tags=["quotation-template"])


def _snapshot(body: QuoteTemplateSaveIn) -> dict:
    """Normalized payload stored on the record (comparison detects edits)."""
    data = body.model_dump(mode="json")
    data.pop("quotation_number", None)
    data.pop("template_id", None)
    for key in ("to_name", "to_address", "subject", "introduction", "general_terms", "payment_terms", "delivery_period", "post_warranty"):
        data[key] = str(data.get(key) or "").strip()
    for opt in data.get("options") or []:
        opt["heading"] = str(opt.get("heading") or "").strip()
        opt["product_description"] = str(opt.get("product_description") or "").strip()
        opt["unit_cost"] = int(round(float(opt.get("unit_cost") or 0)))
        opt["units"] = float(opt.get("units") or 0)
        opt["extra_lines"] = clean_extra_lines(opt.get("extra_lines") or [])
        opt["gst_enabled"] = opt.get("gst_enabled") is not False
    return data


def _load_payload(record: QuotationTemplate) -> dict:
    try:
        data = json.loads(record.payload) if record.payload and str(record.payload).strip().startswith("{") else {}
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _template_dict(record: QuotationTemplate) -> dict:
    payload = _load_payload(record)
    return {
        "template_id": str(record.id),
        "quotation_number": record.quotation_number,
        "revision": record.revision or "R0",
        "seq": record.seq,
        "quotation_date": record.quotation_date.isoformat() if record.quotation_date else None,
        "to_name": str(payload.get("to_name") or record.to_name or ""),
        "to_address": str(payload.get("to_address") or ""),
        "subject": str(payload.get("subject") or ""),
        "introduction": str(payload.get("introduction") or ""),
        "general_terms": str(payload.get("general_terms") or ""),
        "payment_terms": str(payload.get("payment_terms") or ""),
        "delivery_period": str(payload.get("delivery_period") or ""),
        "post_warranty": str(payload.get("post_warranty") or ""),
        "options": payload.get("options") or [],
    }


def _owned_template(db: Session, tid: UUID, u: User) -> QuotationTemplate:
    record = db.get(QuotationTemplate, tid)
    if record is None or record.employee_id != u.id:
        raise HTTPException(404, "Template not found")
    return record


def _pdf_response(content: bytes, filename: str) -> StreamingResponse:
    disposition = f'attachment; filename="{filename}"'
    if not filename.isascii():
        fallback = filename.encode("ascii", "ignore").decode()
        disposition = f'attachment; filename="{fallback}"; filename*=UTF-8\'\'{url_quote(filename)}'
    return StreamingResponse(
        BytesIO(content),
        media_type="application/pdf",
        headers={"Content-Disposition": disposition},
    )


@router.get("/state")
def template_state(db: Session = Depends(get_db), u: User = Depends(current_user)):
    """Current user's latest saved template (if any) + next free seq preview."""
    record = (
        db.query(QuotationTemplate)
        .filter_by(employee_id=u.id)
        .order_by(QuotationTemplate.updated_at.desc().nullslast(), QuotationTemplate.seq.desc())
        .first()
    )
    return {
        "template": _template_dict(record) if record else None,
        "next_seq": next_template_seq(db),
    }


@router.put("")
def save_template(body: QuoteTemplateSaveIn, db: Session = Depends(get_db), u: User = Depends(current_user)):
    """Save a template. No template_id allocates the next Q at R0; with an id,
    an unchanged save keeps the revision and a changed save bumps Rn."""
    snap = _snapshot(body)
    qdate = body.quotation_date or date.today()

    if body.template_id:
        record = _owned_template(db, body.template_id, u)
        changed = _load_payload(record) != snap
        new_revision = bump_revision(record.revision) if changed else (record.revision or "R0")
        new_ref = build_template_ref(enquiry_ddmm(None, qdate), record.seq, new_revision)
        taken = (
            db.query(QuotationTemplate)
            .filter(QuotationTemplate.quotation_number == new_ref, QuotationTemplate.id != record.id)
            .first()
        )
        if taken:
            raise HTTPException(409, "That quotation reference is already used. Saving again should resolve it.")
        record.revision = new_revision
        record.quotation_number = new_ref
        record.quotation_date = qdate
        record.to_name = snap.get("to_name") or ""
        record.payload = json.dumps(snap)
        db.commit()
        db.refresh(record)
        return _template_dict(record)

    # First save for this document — allocate the next global template seq (starts at 0).
    for _attempt in range(5):
        seq = next_template_seq(db)
        ref = build_template_ref(enquiry_ddmm(None, qdate), seq, "R0")
        record = QuotationTemplate(
            quotation_number=ref,
            seq=seq,
            revision="R0",
            quotation_date=qdate,
            employee_id=u.id,
            to_name=snap.get("to_name") or "",
            payload=json.dumps(snap),
        )
        db.add(record)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            continue
        db.refresh(record)
        return _template_dict(record)
    raise HTTPException(409, "Could not allocate a quotation number right now. Please save again.")


@router.get("/{tid}/pdf")
def download_saved_template_pdf(tid: UUID, db: Session = Depends(get_db), u: User = Depends(current_user)):
    """PDF of the saved template revision (save first, like the lead form)."""
    record = _owned_template(db, tid, u)
    data = _template_dict(record)
    content = build_quotation_form_pdf(data)
    # Snapshot this exact revision as the downloaded one for the admin
    # Quotation Report (best-effort: never block the PDF on a commit hiccup).
    try:
        record.downloaded_at = datetime.now(timezone.utc)
        record.downloaded_ref = record.quotation_number
        record.downloaded_payload = record.payload
        record.downloaded_date = record.quotation_date
        db.commit()
    except Exception:
        db.rollback()
    filename = quotation_pdf_filename(
        data["quotation_number"],
        first_to_line(data.get("to_name")) or first_to_line(record.to_name),
    )
    return _pdf_response(content, filename)


@router.post("/pdf")
def download_quotation_template_pdf(body: QuoteTemplateIn, u: User = Depends(current_user)):
    """Stateless render of a submitted payload (kept for compatibility)."""
    payload = body.model_dump(mode="json")
    content = build_quotation_form_pdf(payload)
    number = (body.quotation_number or "").strip() or "quotation-template"
    filename = quotation_pdf_filename(number, first_to_line(body.to_name))
    return _pdf_response(content, filename)
