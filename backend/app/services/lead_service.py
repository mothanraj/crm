"""Round-robin with OPEN_LEAD_LIMIT open leads per employee; extras stay unassigned (pending)."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.core.config import settings
from app.models import (
    AssignmentState, EnquirySequence, Lead, LeadActivity, LeadAssignment,
    LeadReassignmentRequest, LeadSource, LeadStatus, LeadStatusHistory, Notification, Role, User,
)

DIRECT_CALL_SOURCE = "Direct Call"

# Admin-added projects live only in Project List; exclude them from every
# lead-based query (Leads, dashboards, reports, exports, SLA sweeps).
NOT_ADDED_PROJECT = Lead.is_added_project.is_(False)


def is_direct_call_name(name: str | None) -> bool:
    return (name or "").strip().lower() == DIRECT_CALL_SOURCE.lower()


def source_name_for_lead(db: Session, lead: Lead) -> str:
    if not getattr(lead, "source_id", None):
        return ""
    src = db.get(LeadSource, lead.source_id)
    return src.name if src else ""


def sla_hours_for_lead(db: Session, lead: Lead) -> int:
    """Direct Call must be updated within 24 hours. Every other source stays at 72 hours."""
    return 24 if is_direct_call_name(source_name_for_lead(db, lead)) else 72


FOLLOWUP_SLA_HOURS = 72  # After each progress update until Converted
SLA_STOP_STATUSES = frozenset({"Converted", "Not Interested", "Not Interested/Spam"})


def refresh_followup_sla(db: Session, lead: Lead, *, hours: int | None = None) -> None:
    """Start / restart the touch-due window. Clears prior overdue mail flag."""
    now = datetime.now(timezone.utc)
    lead.sla_deadline = now + timedelta(hours=hours if hours is not None else FOLLOWUP_SLA_HOURS)
    lead.sla_state = "PENDING"
    lead.overdue_digest_at = None


def reminder_eod_utc(reminder_date) -> datetime | None:
    """End of the reminder date in IST (23:59:59) expressed as UTC.

    The reminder picker is date-only, so the lead only becomes overdue after
    the picked day is over in Asia/Kolkata.
    """
    if reminder_date is None:
        return None
    try:
        y, m, d = int(reminder_date.year), int(reminder_date.month), int(reminder_date.day)
    except Exception:
        return None
    try:
        from zoneinfo import ZoneInfo
        eod_ist = datetime(y, m, d, 23, 59, 59, tzinfo=ZoneInfo("Asia/Kolkata"))
    except Exception:
        eod_ist = datetime(y, m, d, 23, 59, 59, tzinfo=timezone.utc)
    return eod_ist.astimezone(timezone.utc)


def set_followup_deadline(db: Session, lead: Lead, reminder_date=None) -> None:
    """Next overdue deadline after a follow-up save.

    - Reminder picked  -> sla_deadline = reminder date 23:59 IST (per-lead overdue).
    - No reminder      -> fallback to 24h Direct Call / 72h window.
    Always resets to PENDING and clears the once-per-window mail flag.
    """
    deadline = reminder_eod_utc(reminder_date) if reminder_date is not None else None
    if deadline is None:
        hours = sla_hours_for_lead(db, lead)
        deadline = datetime.now(timezone.utc) + timedelta(hours=hours)
    lead.sla_deadline = deadline
    lead.sla_state = "PENDING"
    lead.overdue_digest_at = None


def stop_followup_sla(lead: Lead) -> None:
    """Converted (and Not Interested) — no more overdue count or admin digests."""
    lead.sla_state = "COMPLETED"


def format_enquiry_number(number: int) -> str:
    """Sheet/Excel enquiry 1 becomes ENQ-000001. Wider numbers keep every digit."""
    return f"ENQ-{int(number):06d}"


def next_enquiry_number(db: Session) -> str:
    seq = db.query(EnquirySequence).with_for_update().first()
    if not seq:
        seq = EnquirySequence(last_number=0)
        db.add(seq)
        db.flush()
    seq.last_number += 1
    db.flush()
    return f"ENQ-{seq.last_number:06d}"


def parse_enquiry_suffix(value: str | None) -> int | None:
    """Numeric suffix of 'ENQ-000123' (or plain '123'). None when unparseable."""
    if value is None:
        return None
    text = str(value).strip().upper()
    if not text:
        return None
    if text.startswith("ENQ-"):
        text = text[4:]
    text = text.strip().lstrip("0") or "0"
    try:
        number = int(text)
    except ValueError:
        return None
    return number if number >= 0 else None


def enquiry_sequence_info(db: Session) -> dict:
    """Current counter + lead usage (for status display and reset safety checks)."""
    seq = db.query(EnquirySequence).first()
    last_number = int(seq.last_number) if seq else 0
    leads_count = db.query(Lead).count()
    max_number = 0
    max_enquiry: str | None = None
    for (enquiry_number,) in db.query(Lead.enquiry_number).all():
        number = parse_enquiry_suffix(enquiry_number)
        if number is not None and number > max_number:
            max_number = number
            max_enquiry = enquiry_number
    next_number = last_number + 1
    return {
        "last_number": last_number,
        "next_number": next_number,
        "next_enquiry": format_enquiry_number(next_number),
        "leads_count": leads_count,
        "max_number": max_number,
        "max_enquiry": max_enquiry,
    }


def reset_enquiry_sequence(db: Session, to_number: int = 0, *, force: bool = False) -> dict:
    """Reset the ENQ counter so the next lead is ENQ-{to_number+1:06d}.

    Collapses stray duplicate rows to a single row. Refuses to move the
    counter below the highest existing ENQ number unless force=True
    (which would re-issue duplicate enquiry_numbers via the UNIQUE constraint).
    """
    if int(to_number) < 0:
        raise ValueError("to_number must be >= 0")
    to_number = int(to_number)
    seqs = db.query(EnquirySequence).with_for_update().all()
    if not seqs:
        seq = EnquirySequence(last_number=0)
        db.add(seq)
        db.flush()
        seqs = [seq]
    seq = seqs[0]
    for extra in seqs[1:]:
        db.delete(extra)
    db.flush()
    info = enquiry_sequence_info(db)
    if not force and to_number < info["max_number"]:
        raise ValueError(
            f"Cannot reset counter to {to_number}: "
            f"existing max is {info['max_enquiry']} ({info['max_number']}). "
            "Use force=True to override (next numbers WILL collide)."
        )
    seq.last_number = to_number
    db.flush()
    return {
        "last_number": seq.last_number,
        "next_number": seq.last_number + 1,
        "next_enquiry": format_enquiry_number(seq.last_number + 1),
        "leads_count": info["leads_count"],
        "max_number": info["max_number"],
        "max_enquiry": info["max_enquiry"],
    }


def eligible_employees(db: Session) -> list[User]:
    return (
        db.query(User)
        .join(Role, User.role_id == Role.id)
        .filter(User.is_active.is_(True), Role.name == "EMPLOYEE")
        .options(joinedload(User.role))
        .order_by(User.name)
        .all()
    )


def _open_workload_map(db: Session) -> dict:
    """One GROUP BY query: open work per employee (assigned, needs first contact)."""
    rows = (
        db.query(Lead.primary_employee_id, func.count(Lead.id))
        .filter(
            Lead.is_active.is_(True), NOT_ADDED_PROJECT,
            Lead.first_contact_at.is_(None),
            Lead.primary_employee_id.isnot(None),
        )
        .group_by(Lead.primary_employee_id)
        .all()
    )
    return {uid: c for uid, c in rows}


def open_workload(db: Session, user_id) -> int:
    """Open work = assigned active leads that still need first contact."""
    return (
        db.query(Lead)
        .filter(
            Lead.primary_employee_id == user_id,
            Lead.is_active.is_(True), NOT_ADDED_PROJECT,
            Lead.first_contact_at.is_(None),
        )
        .count()
    )


def free_employees(db: Session) -> list[User]:
    limit = max(1, int(settings.OPEN_LEAD_LIMIT))
    loads = _open_workload_map(db)
    return [u for u in eligible_employees(db) if loads.get(u.id, 0) < limit]


def choose_next_employee(db: Session, *, ignore_limit: bool = False, state=None) -> User | None:
    """Next employee in the round-robin.

    By default only employees under the open-lead limit are eligible.
    Create Lead / import with no employee selected pass ignore_limit so the
    lead still gets an owner when everyone is already at that limit.
    """
    all_emps = eligible_employees(db)
    if not all_emps:
        return None
    free = all_emps if ignore_limit else free_employees(db)
    if not free:
        return None
    st = state if state is not None else db.query(AssignmentState).first()
    all_ids = [u.id for u in all_emps]
    free_ids = {u.id for u in free}
    last_id = st.last_employee_id if st else None
    try:
        start = all_ids.index(last_id) + 1 if last_id in all_ids else 0
    except ValueError:
        start = 0
    for i in range(len(all_ids)):
        cand_id = all_ids[(start + i) % len(all_ids)]
        if cand_id in free_ids:
            return next(u for u in free if u.id == cand_id)
    return None


def employee_by_name(db: Session, name: str) -> User | None:
    target = (name or "").strip().lower()
    if not target:
        return None
    for user in eligible_employees(db):
        if (user.name or "").strip().lower() == target:
            return user
    return None


def auto_assign(db: Session, lead: Lead, by: User | None = None, *, ignore_limit: bool = False) -> User | None:
    """Round-robin among employees. Leave pending only when no employee exists."""
    if lead.primary_employee_id:
        return None
    # Take the pointer lock *before* reading capacity so concurrent assignments
    # cannot pick the same employee and exceed OPEN_LEAD_LIMIT.
    st = db.query(AssignmentState).with_for_update().first()
    if not st:
        st = AssignmentState()
        db.add(st)
        db.flush()
    chosen = choose_next_employee(db, ignore_limit=ignore_limit, state=st)
    if not chosen:
        return None
    st.last_employee_id = chosen.id
    assign(db, lead, chosen, role="PRIMARY", by=by)
    return chosen


def remember_assignment(db: Session, emp: User) -> None:
    """Move the round-robin pointer to this employee after a named sheet assignment."""
    st = db.query(AssignmentState).with_for_update().first()
    if not st:
        st = AssignmentState()
        db.add(st)
        db.flush()
    st.last_employee_id = emp.id


def validate_assignee(emp: User | None) -> User:
    """PRIMARY/TECHNICAL/SECONDARY assignees must be active EMPLOYEE accounts."""
    if not emp:
        raise ValueError("Employee not found")
    if not emp.is_active:
        raise ValueError("Cannot assign leads to an inactive employee")
    if not emp.role or emp.role.name != "EMPLOYEE":
        raise ValueError("Leads can only be assigned to employees")
    return emp


def assign_pending_leads(db: Session, by: User | None = None) -> int:
    """After an employee frees up, assign oldest pending leads while capacity remains."""
    assigned = 0
    while True:
        if not free_employees(db):
            break
        pending = (
            db.query(Lead)
            .filter(
                Lead.is_active.is_(True), NOT_ADDED_PROJECT,
                Lead.primary_employee_id.is_(None),
            )
            .order_by(Lead.created_at.asc())
            .first()
        )
        if not pending:
            break
        if auto_assign(db, pending, by):
            assigned += 1
        else:
            break
    return assigned


def notify_admins(db: Session, *, lead_id, kind: str, title: str, body: str) -> None:
    admins = (
        db.query(User)
        .join(Role, User.role_id == Role.id)
        .filter(User.is_active.is_(True), Role.name == "ADMIN")
        .all()
    )
    for admin in admins:
        db.add(Notification(user_id=admin.id, lead_id=lead_id, kind=kind, title=title, body=body))


def open_reassignment_request(db: Session, lead_id) -> LeadReassignmentRequest | None:
    """Latest PENDING or ACCEPTED request for a lead (if any)."""
    return (
        db.query(LeadReassignmentRequest)
        .filter(
            LeadReassignmentRequest.lead_id == lead_id,
            LeadReassignmentRequest.status.in_(("PENDING", "ACCEPTED")),
        )
        .order_by(LeadReassignmentRequest.created_at.desc())
        .first()
    )


def fulfill_accepted_reassignment(db: Session, lead: Lead, by: User | None = None) -> None:
    """Mark ACCEPTED reassignment request as FULFILLED after admin manually assigns."""
    req = (
        db.query(LeadReassignmentRequest)
        .filter(
            LeadReassignmentRequest.lead_id == lead.id,
            LeadReassignmentRequest.status == "ACCEPTED",
        )
        .order_by(LeadReassignmentRequest.created_at.desc())
        .first()
    )
    if not req:
        return
    now = datetime.now(timezone.utc)
    req.status = "FULFILLED"
    req.reviewed_at = req.reviewed_at or now
    if by and not req.reviewed_by:
        req.reviewed_by = by.id
    if req.requested_by:
        db.add(Notification(
            user_id=req.requested_by, lead_id=lead.id, kind="REASSIGN_FULFILLED",
            title="Lead reassigned",
            body=f"{lead.enquiry_number} was reassigned by admin after your request.",
        ))


def assign(db: Session, lead: Lead, emp: User, role: str = "PRIMARY", by: User | None = None):
    import logging
    log = logging.getLogger(__name__)
    now = datetime.now(timezone.utc)
    hours = sla_hours_for_lead(db, lead) if role == "PRIMARY" else 72
    direct_call = hours == 24
    deadline = now + timedelta(hours=hours)
    db.query(LeadAssignment).filter(
        LeadAssignment.lead_id == lead.id, LeadAssignment.role == role,
        LeadAssignment.is_current.is_(True)).update({"is_current": False})
    db.add(LeadAssignment(
        lead_id=lead.id, employee_id=emp.id, role=role,
        assigned_by=by.id if by else None, assigned_at=now, sla_deadline=deadline, is_current=True,
    ))
    if role == "PRIMARY":
        prior_owner = lead.primary_employee_id
        lead.primary_employee_id = emp.id
        lead.sla_deadline = deadline
        lead.sla_state = "PENDING"
        # New assignment window: the overdue digest may fire again for the new due date.
        lead.overdue_digest_at = None
        # Reset first-contact SLA only when reassigning — never null out NOT NULL
        # string columns on a brand-new lead (that breaks Sheets/Excel intake).
        if prior_owner is not None or lead.first_contact_at is not None:
            lead.first_contact_at = None
            lead.first_contact_method = ""
            lead.first_contact_result = ""
            lead.first_contact_by = None
            lead.first_contact_notes = ""
            lead.assignment_email_sent_at = None
        # New Lead -> Assigned on (auto or manual) primary assignment.
        try:
            current = db.get(LeadStatus, lead.status_id) if lead.status_id else None
            if current is not None and current.name == "New Lead":
                assigned_st = db.query(LeadStatus).filter_by(name="Assigned").first()
                if assigned_st is not None and assigned_st.id != lead.status_id:
                    old = lead.status_id
                    lead.status_id = assigned_st.id
                    db.add(LeadStatusHistory(
                        lead_id=lead.id, old_status_id=old, new_status_id=assigned_st.id,
                        changed_by=by.id if by else None, reason="assigned to employee",
                    ))
        except Exception:
            log.exception("assign status flip failed for lead %s", lead.id)
        # Close approved reassignment workflow after manual assign.
        if prior_owner is not None and prior_owner != emp.id:
            fulfill_accepted_reassignment(db, lead, by)
        # Quotation REF (Q1, Q2, …) is allocated when the employee first opens the form.
    elif role == "TECHNICAL":
        lead.technical_employee_id = emp.id
    elif role == "SECONDARY":
        lead.secondary_support_employee_id = emp.id
    if direct_call:
        note_title = "URGENT Direct Call assigned"
        note_body = (
            f"{lead.enquiry_number} is a Direct Call. Update the process within 24 hours "
            f"(by {deadline:%d-%b-%Y %H:%M})."
        )
    else:
        note_title = "New lead assigned"
        note_body = (
            f"{lead.enquiry_number} assigned. Contact the customer within 3 days "
            f"(by {deadline:%d-%b-%Y %H:%M})."
        )
    db.add(Notification(
        user_id=emp.id, lead_id=lead.id, kind="ASSIGNMENT",
        title=note_title,
        body=note_body,
    ))
    db.flush()


def change_status(db: Session, lead: Lead, new_status_id, by: User | None, reason: str = ""):
    old = lead.status_id
    if old == new_status_id:
        return
    lead.status_id = new_status_id
    db.add(LeadStatusHistory(
        lead_id=lead.id, old_status_id=old, new_status_id=new_status_id,
        changed_by=by.id if by else None, reason=reason,
    ))
    db.flush()


def record_first_contact(db: Session, lead: Lead, by: User, method: str, result: str, notes: str = ""):
    now = datetime.now(timezone.utc)
    lead.first_contact_at = now
    lead.first_contact_method = method
    lead.first_contact_result = result
    lead.first_contact_by = by.id
    lead.first_contact_notes = notes
    # First touch clears assignment overdue and starts a fresh 3-day follow-up window.
    # Work completion is only via Done (stop_followup_sla), not first contact.
    refresh_followup_sla(db, lead, hours=FOLLOWUP_SLA_HOURS)
    db.add(LeadActivity(
        lead_id=lead.id, employee_id=by.id, activity_type="First Contact",
        activity_at=now, notes=notes or result, outcome=result,
    ))
    db.flush()
    # Employee is free for next pending lead
    assign_pending_leads(db, by)
