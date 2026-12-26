"""Leads page downloads: the grid built by the browser is written as-is."""
from io import BytesIO
from types import SimpleNamespace

import openpyxl
import pytest
from fastapi.testclient import TestClient

from app.api.leads_export import LeadGridExport, _checked, _safe_cell, _workbook
from app.core.deps import current_user
from app.main import app
from app.services.report_pdf import build_lead_grid_pdf

HEADERS = ["Enquiry Number", "Customer details", "Remarks", "Lead Value (₹)"]
ROWS = [
    ["★ ENQ-0000713", "Yogesh\nSIVA AUTO CARE\nChennai", "1. Interested", "1,20,000"],
    ["☆ ENQ-0000712", "DHAYALA\nDHAYALA\nChennai", "—", "—"],
]


def test_excel_keeps_the_exact_grid():
    buf = _workbook(HEADERS, ROWS)
    ws = openpyxl.load_workbook(BytesIO(buf.getvalue())).active
    rows = list(ws.iter_rows(values_only=True))
    assert rows[0] == tuple(HEADERS)
    assert rows[1][0] == "★ ENQ-0000713"
    assert rows[1][1] == "Yogesh\nSIVA AUTO CARE\nChennai"
    assert ws.freeze_panes == "A2"
    assert ws.auto_filter.ref == "A1:D3"


def test_cells_are_kept_literal_and_row_counts_are_checked():
    assert _safe_cell("=SUM(A1:A9)").startswith("'")
    assert _safe_cell("+cmd").startswith("'")
    assert _safe_cell("-500") == "-500"
    with pytest.raises(Exception):
        _checked(LeadGridExport(format="excel", headers=HEADERS, rows=[["only one cell"]]))
    with pytest.raises(Exception):
        _checked(LeadGridExport(format="csv", headers=HEADERS, rows=ROWS))


def test_pdf_renders_a_landscape_grid():
    pdf = build_lead_grid_pdf(HEADERS, ROWS, ["Search: Yogesh"])
    assert pdf[:4] == b"%PDF"


def test_detailed_report_pdf_header_says_no_of_cars():
    fitz = pytest.importorskip("fitz")
    from app.services.report_pdf import build_detailed_leads_pdf

    payload = {
        "title": "Detailed Lead Report", "count": 1,
        "rows": [{
            "enquiry_number": "ENQ-1", "enquiry_date": "2026-12-01",
            "customer_name": "Test", "company_name": "Co", "city": "Chennai",
            "contact_number": "9876543210", "email": "a@b.com", "cars": "10",
            "product": "Bike Parking", "source": "Google Ads", "status": "New",
            "progress": "Followup", "category": "A", "remarks": "ok",
            "employee": "arun", "lead_value": 250000, "quotation_value": 118000,
        }],
    }
    doc = fitz.open(stream=build_detailed_leads_pdf(payload), filetype="pdf")
    text = doc[0].get_text()
    assert "No. of Cars" in text
    assert "Vehicles" not in text


@pytest.fixture(params=["ADMIN", "EMPLOYEE"])
def client(request):
    """Both roles can use the same Leads page download buttons."""
    user = SimpleNamespace(id="user-1", role=SimpleNamespace(name=request.param))
    app.dependency_overrides[current_user] = lambda: user
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_export_endpoint_returns_excel(client):
    res = client.post("/api/leads/export", json={
        "format": "excel", "headers": HEADERS, "rows": ROWS,
        "filename": "Leads_2026-11-30",
    })
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert 'filename="Leads_2026-11-30.xlsx"' in res.headers["content-disposition"]
    ws = openpyxl.load_workbook(BytesIO(res.content)).active
    assert list(ws.iter_rows(values_only=True))[0] == tuple(HEADERS)


def test_export_endpoint_returns_pdf(client):
    res = client.post("/api/leads/export", json={
        "format": "pdf", "headers": HEADERS, "rows": ROWS,
        "filters": ["Category: A+ (Immediate)"], "filename": "Leads_2026-11-30",
    })
    assert res.status_code == 200
    assert res.headers["content-type"] == "application/pdf"
    assert res.content[:4] == b"%PDF"
    assert 'filename="Leads_2026-11-30.pdf"' in res.headers["content-disposition"]
