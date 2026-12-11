"""Monthly Lead Volume report: per-lead table with checked columns + totals."""
from io import BytesIO
from types import SimpleNamespace

import openpyxl
import pytest
from fastapi.testclient import TestClient

from app.api import dashboard as dashboard_api
from app.core.deps import current_user
from app.db.session import get_db
from app.main import app
from app.services.report_pdf import build_monthly_pdf, resolve_monthly_columns

LEADS = [
    {"enquiry": "ENQ-0000001", "lead": "John Doe", "company": "Acme", "cars": "10", "lead_value": 100000,
     "quotation_value": "",  # no quotation sent yet -> blank
     "assigned": "Priya", "status": "Meeting", "product": "Puzzle", "category": "A+ (Immediate)", "source": "Website"},
    {"enquiry": "ENQ-0000002", "lead": "Jane Roe", "company": "Beta Cars", "cars": "4", "lead_value": 250000,
     "quotation_value": 300000,
     "assigned": "Unassigned", "status": "Quotation sent", "product": "Tower", "category": "Uncategorised", "source": "Walk-in"},
]
MONTHS = [{"month": "Nov-26", "leads": 2, "lead_value": 350000, "in_followup": 0, "meeting": 1,
           "site_visit": 0, "quotation_sent": 1, "not_interested": 0, "sources": "Website", "products": "Puzzle"}]


def test_resolve_columns_defaults_and_subset():
    all_keys = ["enquiry", "lead", "company", "cars", "lead_value", "quotation_value",
                "assigned", "status", "product", "category", "source"]
    assert [k for k, _ in resolve_monthly_columns(None)] == all_keys
    assert [k for k, _ in resolve_monthly_columns("")] == all_keys
    assert [k for k, _ in resolve_monthly_columns("bogus")] == all_keys
    # canonical order regardless of request order, Enquiry No first
    assert [k for k, _ in resolve_monthly_columns("source,lead_value,lead")] == ["lead", "lead_value", "source"]
    assert [k for k, _ in resolve_monthly_columns("lead,enquiry")] == ["enquiry", "lead"]
    assert resolve_monthly_columns(["cars"]) == [("cars", "No. of Cars")]


@pytest.fixture
def client(monkeypatch):
    app.dependency_overrides[get_db] = lambda: object()
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(id="user-1")
    monkeypatch.setattr(dashboard_api, "_require_reports", lambda u: None)
    monkeypatch.setattr(dashboard_api, "_monthly_rows", lambda db, u, s, e: MONTHS)
    monkeypatch.setattr(dashboard_api, "_monthly_lead_rows", lambda db, u, s, e: LEADS)
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_monthly_endpoint_returns_months_and_leads(client):
    res = client.get("/api/reports/monthly", params={"from_month": "2026-11", "to_month": "2026-11"})
    assert res.status_code == 200
    data = res.json()
    assert data["months"] == MONTHS
    assert data["leads"] == LEADS


def test_monthly_export_follows_checked_columns(client):
    res = client.get("/api/reports/monthly/export", params={"columns": "enquiry,lead,lead_value,quotation_value,assigned"})
    assert res.status_code == 200
    ws = openpyxl.load_workbook(BytesIO(res.content)).active
    rows = list(ws.iter_rows(values_only=True))
    assert rows[0] == ("Enquiry No", "Lead Name", "Lead Value", "Quotation Value", "Assigned To")
    assert rows[1] == ("ENQ-0000001", "John Doe", 100000, None, "Priya")  # no quotation sent -> empty cell
    assert rows[2] == ("ENQ-0000002", "Jane Roe", 250000, 300000, "Unassigned")
    # TOTAL row: lead count in first cell, summed values numeric in their own columns
    assert rows[3] == ("TOTAL · 2 leads", None, 350000, 300000, None)


def test_monthly_export_defaults_to_all_columns(client):
    res = client.get("/api/reports/monthly/export")
    assert res.status_code == 200
    ws = openpyxl.load_workbook(BytesIO(res.content)).active
    rows = list(ws.iter_rows(values_only=True))
    assert rows[0] == ("Enquiry No", "Lead Name", "Company Name", "No. of Cars", "Lead Value",
                       "Quotation Value", "Assigned To", "Current Status", "Product", "Category", "Source")
    assert len(rows) == 4  # header + 2 leads + TOTAL
    assert rows[3][0] == "TOTAL · 2 leads"
    assert rows[3][4] == 350000  # Lead Value total
    assert rows[3][5] == 300000  # Quotation Value total


def test_monthly_pdf_renders_per_lead_subset():
    pdf = build_monthly_pdf({
        "rows": MONTHS, "leads": LEADS, "columns": ["enquiry", "lead", "lead_value", "quotation_value"],
        "from_month": "2026-11", "to_month": "2026-11",
    })
    assert pdf[:4] == b"%PDF"


def test_monthly_pdf_handles_empty_leads():
    pdf = build_monthly_pdf({"rows": [], "leads": [], "columns": None,
                             "from_month": None, "to_month": None})
    assert pdf[:4] == b"%PDF"
