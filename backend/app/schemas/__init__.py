from datetime import date, datetime
from typing import Optional
from uuid import UUID

from decimal import Decimal
from pydantic import BaseModel, Field


class ExportRequest(BaseModel):
    """Request a background PDF export for any supported report."""
    report_type: str = Field(
        default="detailed",
        pattern="^(source|product|category|lead_value|quotation|monthly|detailed|dashboard_history)$",
    )
    params: dict[str, str] = Field(default_factory=dict)


class LoginIn(BaseModel):
    email: str
    password: str


class EmployeeCreate(BaseModel):
    name: str
    email: str
    password: str
    phone: str = ""
    department: str = "Sales"
    role: str = "EMPLOYEE"


class EmployeeUpdate(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    department: Optional[str] = None
    role: Optional[str] = None
    is_active: Optional[bool] = None


class PasswordReset(BaseModel):
    password: str


class LeadCreate(BaseModel):
    customer_name: str = ""
    contact_number: str = ""
    alternate_contact: str = ""
    email: str = ""
    company_name: str = ""
    location: str = ""
    city: str = ""
    enquiry_number: str = ""
    enquiry_date: Optional[date] = None
    source_id: Optional[UUID] = None
    source_name: str = ""
    product_id: Optional[UUID] = None
    product_name: str = ""
    requirement: str = ""
    quantity_raw: str = ""
    number_of_cars: Optional[str] = None
    priority: str = ""
    status_name: str = "New Lead"
    primary_employee_id: Optional[UUID] = None
    employee_name: str = ""


class LeadUpdate(BaseModel):
    is_starred: Optional[bool] = None
    enquiry_number: Optional[str] = None
    enquiry_date: Optional[date] = None
    customer_name: Optional[str] = None
    contact_number: Optional[str] = None
    email: Optional[str] = None
    company_name: Optional[str] = None
    city: Optional[str] = None
    source_id: Optional[UUID] = None
    requirement: Optional[str] = None
    next_followup_at: Optional[datetime] = None
    reminder_date: Optional[date] = None
    reminder_done: Optional[bool] = None
    customer_review: Optional[str] = None
    product_id: Optional[UUID] = None
    quantity_raw: Optional[str] = None
    # lead_value / price_per_car / gst_amount are server-calculated — ignored if sent
    lead_value: Optional[Decimal] = None
    price_per_car: Optional[Decimal] = None
    gst_amount: Optional[Decimal] = None


class LeadValueCalcIn(BaseModel):
    product_id: Optional[UUID] = None
    number_of_cars: Optional[Decimal] = None
    quantity_raw: Optional[str] = None


class StatusChange(BaseModel):
    quotation_value: Optional[Decimal] = Field(default=None, ge=0, max_digits=16, decimal_places=0)
    new_status_id: UUID
    reason: str = ""  # remarks — required when employee updates work progress
    method: str = "Call"  # used if this is also the first contact
    customer_review: str = ""
    reminder_date: Optional[date] = None  # optional work-progress reminder (today or future)
    sla_state: Optional[str] = None


class AssignIn(BaseModel):
    employee_id: UUID
    role: str = "PRIMARY"
    # Admin leads page: pick any employee. Detail-page reassignment stays request-gated.
    manual: bool = False


class ReminderDoneIn(BaseModel):
    done: bool = False


class ReassignRequestIn(BaseModel):
    reason: str = Field(min_length=3, max_length=2000)


class ReassignDecisionIn(BaseModel):
    note: str = ""


class ContactIn(BaseModel):
    method: str
    result: str = ""
    notes: str = ""


class ActivityIn(BaseModel):
    activity_type: str = "Note"
    notes: str = ""
    outcome: str = ""
    next_followup_at: Optional[datetime] = None


class VisitIn(BaseModel):
    visit_date: Optional[datetime] = None
    site_location: str = ""
    visit_status: str = "Scheduled"
    customer_feedback: str = ""
    notes: str = ""


class QuoteIn(BaseModel):
    quotation_number: str
    quotation_date: Optional[date] = None
    revision: str = "R0"
    units: Optional[float] = None
    amount_excl: Optional[float] = None
    gst: Optional[float] = None
    grand_total: Optional[float] = None
    status: str = "Draft"
    notes: str = ""


class QuoteLineIn(BaseModel):
    description: str = ""
    unit_cost: float = 0
    units: float = 1


class DailyRemarkIn(BaseModel):
    day: date
    remarks: str = Field(min_length=1, max_length=2000)
    tile: Optional[str] = Field(default=None, max_length=40)


class DailyRemarkUpdate(BaseModel):
    remarks: str = Field(min_length=1, max_length=2000)


class DailyTileIn(BaseModel):
    day: date
    tile: str = Field(min_length=1, max_length=40)
    count: int = Field(ge=0, le=100000)


class QuoteFormIn(BaseModel):
    """Editable EEPL quotation form (unit cost × units → total + GST + grand)."""
    unit_cost: float = Field(ge=0)
    units: float = Field(gt=0)
    to_name: str = ""
    to_address: str = ""
    subject: str = ""
    product_description: str = "Design, Manufacture, Supply and Erection of Parking System"
    payment_terms: str = ""
    delivery_period: str = ""
    post_warranty: str = ""
    general_terms: str = ""
    introduction: str = ""
    quotation_date: Optional[date] = None
    extra_lines: list[QuoteLineIn] = []
    table_copies: int = Field(default=1, ge=1, le=10)
    gst_enabled: bool = True


class QuoteOptionIn(BaseModel):
    """One independently editable pricing option on the standalone template."""
    heading: str = ""
    product_description: str = ""
    unit_cost: float = Field(default=0, ge=0)
    units: float = Field(default=0, ge=0)
    extra_lines: list[QuoteLineIn] = Field(default_factory=list, max_length=20)
    gst_enabled: bool = True


class QuoteTemplateIn(BaseModel):
    """Standalone blank quotation template (not tied to a lead).

    On save the server assigns the REF (EEPL{DDMM}Q{seq}R{rev}); any
    client-sent ``quotation_number`` is ignored.
    """
    quotation_number: str = ""
    quotation_date: Optional[date] = None
    to_name: str = ""
    to_address: str = ""
    subject: str = ""
    introduction: str = ""
    general_terms: str = ""
    payment_terms: str = ""
    delivery_period: str = ""
    post_warranty: str = ""
    # Safety cap only (mirrors the frontend MAX_OPTIONS) — employees may add
    # as many option tables as needed via Duplicate (Option 4, 5, …).
    options: list[QuoteOptionIn] = Field(min_length=1, max_length=10)


class QuoteTemplateSaveIn(QuoteTemplateIn):
    """Save payload: ``template_id`` null = new template (allocates the next Q)."""
    template_id: Optional[UUID] = None
