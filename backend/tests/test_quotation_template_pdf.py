"""Standalone quotation template (employee menu, not tied to a lead).

Options are independent: each has its own description/costs/totals and GST
toggle. Terms/payment sections appear once. The legacy single-table payload
(lead quotation form) is unchanged — no "Option N" heading.
"""
import base64
import re
import zlib
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api import quotation_template as template_api
from app.core.deps import current_user
from app.db.session import get_db
from app.main import app
from app.services.quotation_form import build_quotation_form_pdf


def _pdf_text(pdf: bytes) -> str:
    """Decode ReportLab content streams (ASCII85 + Flate) to plain text."""
    out = []
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", pdf, re.S):
        raw = m.group(1).strip()
        if raw.endswith(b"~>"):
            raw = raw[:-2]
        try:
            decoded = zlib.decompress(base64.a85decode(raw, adobe=False))
        except Exception:
            continue  # e.g. embedded image streams
        out.append(decoded.decode("latin-1", "replace"))
    return "\n".join(out)


def _template_pdf(**overrides):
    data = {
        "quotation_number": "",
        "to_name": "Acme Industries",
        "subject": "Offer for Parking System",
        "options": [
            {
                "heading": "Option 1",
                "product_description": "Stack Parking - 100 cars",
                "unit_cost": 100000,
                "units": 1,
                "extra_lines": [],
                "gst_enabled": True,
            },
            {
                "heading": "Option 2",
                "product_description": "Stack Parking - 150 cars",
                "unit_cost": 90000,
                "units": 2,
                "extra_lines": [{"description": "Transport", "unit_cost": 5000, "units": 1}],
                "gst_enabled": False,
            },
        ],
    }
    data.update(overrides)
    return build_quotation_form_pdf(data)


def test_template_options_are_independent():
    text = _pdf_text(_template_pdf())
    assert text.startswith("")  # decoded text found below
    o1 = text.find("Option 1")
    o2 = text.find("Option 2")
    assert -1 < o1 < o2
    # Option 1: 100000 + 18% GST = 1,18,000. Option 2: 180000 + 5000, no GST = 1,85,000.
    assert "1,18,000" in text
    assert "1,85,000" in text
    # GST row only for Option 1 (Option 2 has gst_enabled=False).
    assert text.count("GST 18%") == 1
    # Terms and payment sections appear exactly once, after the options.
    assert text.count("1. GST and Other Taxes as extra applicable.") == 1
    assert text.count("Payment Terms:") == 1
    assert text.find("General Terms") > o2


def test_template_blank_option_still_builds():
    pdf = _template_pdf(options=[{"heading": "Option 1", "product_description": "", "unit_cost": 0, "units": 0, "extra_lines": [], "gst_enabled": True}])
    assert pdf.startswith(b"%PDF")
    assert "Option 1" in _pdf_text(pdf)


def test_legacy_payload_has_no_option_heading():
    pdf = build_quotation_form_pdf({
        "quotation_number": "EEPLCP0101Q1R0",
        "unit_cost": 100000,
        "units": 1,
        "extra_lines": [],
        "table_copies": 1,
        "gst_enabled": True,
    })
    text = _pdf_text(pdf)
    assert "Option 1" not in text
    assert "1. GST and Other Taxes as extra applicable." in text


def test_custom_general_terms_appear_in_template_pdf():
    text = _pdf_text(_template_pdf(general_terms="1. Custom tax note.\n2. Custom validity."))
    assert "1. Custom tax note." in text
    assert "2. Custom validity." in text
    assert "This offer is valid for 15 days only." not in text


@pytest.fixture
def template_client(monkeypatch):
    captured = {}

    def fake_build(payload):
        captured["payload"] = payload
        return b"%PDF-fake"

    monkeypatch.setattr(template_api, "build_quotation_form_pdf", fake_build)
    app.dependency_overrides[get_db] = lambda: object()
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(id="user-1")
    yield TestClient(app), captured
    app.dependency_overrides.clear()


def _valid_body(**overrides):
    body = {
        "quotation_number": "",
        "to_name": "Acme Industries",
        "options": [
            {"heading": "Option 1", "product_description": "Stack Parking", "unit_cost": 100000, "units": 1, "extra_lines": [], "gst_enabled": True},
        ],
    }
    body.update(overrides)
    return body


def test_template_pdf_endpoint_returns_pdf(template_client):
    client, captured = template_client
    res = client.post("/api/quotation-template/pdf", json=_valid_body())
    assert res.status_code == 200
    assert res.content == b"%PDF-fake"
    assert "quotation-template - Acme Industries.pdf" in res.headers["content-disposition"]
    assert captured["payload"]["options"][0]["unit_cost"] == 100000


@pytest.mark.parametrize("options", [[], [{"unit_cost": 1, "units": 1}] * 11])
def test_template_pdf_endpoint_validates_option_count(template_client, options):
    client, _ = template_client
    res = client.post("/api/quotation-template/pdf", json=_valid_body(options=options))
    assert res.status_code == 422


def test_template_pdf_endpoint_accepts_many_options(template_client):
    client, captured = template_client
    options = [
        {"heading": f"Option {i}", "product_description": "Stack Parking", "unit_cost": 100000, "units": 1, "extra_lines": [], "gst_enabled": True}
        for i in range(1, 6)
    ]
    res = client.post("/api/quotation-template/pdf", json=_valid_body(options=options))
    assert res.status_code == 200
    assert [o["heading"] for o in captured["payload"]["options"]] == [f"Option {i}" for i in range(1, 6)]


# --- Server-saved templates: REF allocation, revisions, restore, report ---

def _template_db():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.db.base import Base
    from app.models import QuotationTemplate

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine, tables=[QuotationTemplate.__table__])
    db = sessionmaker(bind=engine)()
    return engine, db


@pytest.fixture
def template_db_client():
    from uuid import uuid4

    engine, db = _template_db()
    holder = {"user": SimpleNamespace(id=uuid4())}
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[current_user] = lambda: holder["user"]
    yield TestClient(app), holder, db
    app.dependency_overrides.clear()
    db.close()
    engine.dispose()


def _save_body(**overrides):
    body = _valid_body(quotation_date="2026-12-17")
    body.update(overrides)
    return body


def test_template_seq_starts_at_zero_and_ref_has_no_cp(template_db_client):
    from app.services.quotation_form import build_template_ref, next_template_seq

    _client, _holder, db = template_db_client
    assert next_template_seq(db) == 0
    assert build_template_ref("1712", 0, "R0") == "EEPL1712Q0R0"
    assert build_template_ref("1712", 3, "R2") == "EEPL1712Q3R2"


def test_save_allocates_q0_bumps_revision_then_next_new_q1(template_db_client):
    client, _holder, _db = template_db_client

    res = client.put("/api/quotation-template", json=_save_body())
    assert res.status_code == 200
    first = res.json()
    assert first["quotation_number"] == "EEPL1712Q0R0"
    assert first["revision"] == "R0" and first["seq"] == 0

    # Unchanged re-save keeps the revision.
    res = client.put("/api/quotation-template", json=_save_body(template_id=first["template_id"]))
    assert res.json()["quotation_number"] == "EEPL1712Q0R0"

    # Changed re-save bumps R0 -> R1, same Q0.
    res = client.put("/api/quotation-template", json=_save_body(template_id=first["template_id"], to_name="Changed Co"))
    changed = res.json()
    assert changed["quotation_number"] == "EEPL1712Q0R1"

    # A new blank template (no id) allocates the next global Q at R0.
    res = client.put("/api/quotation-template", json=_save_body(to_name="Second Co"))
    second = res.json()
    assert second["quotation_number"] == "EEPL1712Q1R0"
    assert second["template_id"] != first["template_id"]

    # State restores the latest saved template and previews the next seq.
    state = client.get("/api/quotation-template/state").json()
    assert state["next_seq"] == 2
    assert state["template"]["template_id"] == second["template_id"]


def test_other_employee_cannot_open_or_download_template(template_db_client):
    from uuid import uuid4

    client, holder, _db = template_db_client
    saved = client.put("/api/quotation-template", json=_save_body()).json()

    holder["user"] = SimpleNamespace(id=uuid4())
    assert client.put("/api/quotation-template", json=_save_body(template_id=saved["template_id"])).status_code == 404
    assert client.get(f"/api/quotation-template/{saved['template_id']}/pdf").status_code == 404
    state = client.get("/api/quotation-template/state").json()
    assert state["template"] is None
    assert state["next_seq"] == 1


def test_saved_template_pdf_contains_assigned_ref(template_db_client):
    client, _holder, _db = template_db_client
    # Multi-line To: the download filename uses only its first line.
    saved = client.put("/api/quotation-template", json=_save_body(to_name="Acme Industries\nMr Kumar, Director")).json()

    res = client.get(f"/api/quotation-template/{saved['template_id']}/pdf")
    assert res.status_code == 200
    assert res.content.startswith(b"%PDF")
    text = _pdf_text(res.content)
    assert "EEPL1712Q0R0" in text
    assert "Option 1" in text
    assert "EEPL1712Q0R0 - Acme Industries.pdf" in res.headers["content-disposition"]


def test_saved_template_pdf_filename_skips_blank_to_lines(template_db_client):
    client, _holder, _db = template_db_client
    saved = client.put("/api/quotation-template", json=_save_body(to_name="\n\nAcme Industries\nMr Kumar, Director")).json()

    res = client.get(f"/api/quotation-template/{saved['template_id']}/pdf")
    assert res.status_code == 200
    assert "EEPL1712Q0R0 - Acme Industries.pdf" in res.headers["content-disposition"]


def test_template_report_rows_expand_one_per_option(template_db_client):
    import json
    from datetime import date
    from uuid import uuid4

    from app.api.dashboard import _template_report_rows
    from app.models import QuotationTemplate

    _client, holder, db = template_db_client
    payload = {
        "to_name": "Acme Industries",
        "options": [
            {"heading": "Option 1", "product_description": "Stack Parking", "unit_cost": 100000, "units": 1, "extra_lines": [], "gst_enabled": True},
            {"heading": "Option 2", "product_description": "Stack Parking", "unit_cost": 90000, "units": 2, "extra_lines": [], "gst_enabled": False},
        ],
    }
    db.add(QuotationTemplate(
        quotation_number="EEPL1712Q0R0", seq=0, revision="R0", quotation_date=date(2026, 12, 17),
        employee_id=holder["user"].id, to_name="Acme Industries", payload=json.dumps(payload),
        downloaded_ref="EEPL1712Q0R0", downloaded_payload=json.dumps(payload), downloaded_date=date(2026, 12, 17),
    ))
    db.add(QuotationTemplate(
        quotation_number="EEPL0101Q1R0", seq=1, revision="R0", quotation_date=date(2026, 1, 1),
        employee_id=holder["user"].id, to_name="Old Co", payload=json.dumps(payload),
        downloaded_ref="EEPL0101Q1R0", downloaded_payload=json.dumps(payload), downloaded_date=date(2026, 1, 1),
    ))
    db.commit()

    rows, documents = _template_report_rows(db, date(2026, 12, 1), date(2026, 12, 31))
    assert documents == 1
    assert len(rows) == 2
    assert [r["parking_type"] for r in rows] == ["Option 1", "Option 2"]
    assert rows[0]["ref"] == "EEPL1712Q0R0" and rows[0]["source"] == "template"
    assert rows[0]["order_value_excl_gst"] == 100000 and rows[0]["grand_total"] == 118000
    assert rows[1]["order_value_excl_gst"] == 180000 and rows[1]["grand_total"] == 180000
    assert rows[0]["customer_name"] == "Acme Industries" and rows[0]["enquiry_number"] == ""


def test_report_reflects_only_downloaded_revision(template_db_client):
    """Save alone stays hidden; download publishes Q0R0; a further saved edit
    stays hidden until downloaded again, then the report updates to Q0R1."""
    from datetime import date

    from app.api.dashboard import _template_report_rows

    client, _holder, db = template_db_client
    rng = (date(2026, 12, 1), date(2026, 12, 31))

    saved = client.put("/api/quotation-template", json=_save_body()).json()
    assert saved["quotation_number"] == "EEPL1712Q0R0"
    rows, documents = _template_report_rows(db, *rng)
    assert documents == 0 and rows == []

    assert client.get(f"/api/quotation-template/{saved['template_id']}/pdf").status_code == 200
    rows, documents = _template_report_rows(db, *rng)
    assert documents == 1 and rows[0]["ref"] == "EEPL1712Q0R0"
    assert rows[0]["grand_total"] == 118000  # 100000 + 18% GST

    # Edit + save only (R1, double the cost) — report still shows downloaded R0.
    edited = client.put("/api/quotation-template", json=_save_body(
        template_id=saved["template_id"],
        options=[{"heading": "Option 1", "product_description": "Stack Parking", "unit_cost": 200000, "units": 1, "extra_lines": [], "gst_enabled": True}],
    )).json()
    assert edited["quotation_number"] == "EEPL1712Q0R1"
    rows, documents = _template_report_rows(db, *rng)
    assert documents == 1 and rows[0]["ref"] == "EEPL1712Q0R0" and rows[0]["grand_total"] == 118000

    # Download the R1 revision — report now updates to Q0R1.
    assert client.get(f"/api/quotation-template/{saved['template_id']}/pdf").status_code == 200
    rows, documents = _template_report_rows(db, *rng)
    assert documents == 1 and rows[0]["ref"] == "EEPL1712Q0R1" and rows[0]["grand_total"] == 236000


# --- Multi-option pagination: tables grouped, footer on every page ---

def _opt(heading, cost, units, extra=None, gst=True):
    return {
        "heading": heading,
        "product_description": f"Design, Manufacture, Supply and Erection of Parking System - {units} Cars",
        "unit_cost": cost, "units": units,
        "extra_lines": extra or [], "gst_enabled": gst,
    }


def _pages(pdf: bytes):
    fitz = pytest.importorskip("fitz")
    doc = fitz.open(stream=pdf, filetype="pdf")
    return [(page.get_text(), len(page.get_images(full=True))) for page in doc]


def test_two_option_pdf_is_two_pages_with_both_tables_on_page_1():
    transport = [{"description": "Transport", "unit_cost": 50000, "units": 1}]
    pdf = build_quotation_form_pdf({
        "to_name": "Acme Industries",
        "options": [_opt("Option 1", 100000, 100, transport), _opt("Option 2", 95000, 150, transport)],
    })
    pages = _pages(pdf)
    assert len(pages) == 2
    # Page 1: both tables, footer present, nothing else yet.
    assert "Option 1" in pages[0][0] and "Option 2" in pages[0][0]
    assert "Payment Terms" not in pages[0][0]
    # Page 2: ALL remaining content (terms/scope/payment/delivery/post/signature/banking).
    for needle in ("General Terms", "Customer Scope", "Payment Terms", "Delivery Period", "Post Warranty", "JAYARAMAN K", "BANKING DETAILS"):
        assert needle in pages[1][0]
    # Footer (logo + footer banner) on every page.
    assert all(images >= 2 for _text, images in pages)


def test_two_option_long_payment_text_flows_cleanly_to_page_3():
    long_payment = "\n".join(
        f"{i}. Payment term line number {i} with enough extra descriptive text to take more space on the page"
        for i in range(1, 16)
    )
    pdf = build_quotation_form_pdf({
        "to_name": "Acme Industries",
        "payment_terms": long_payment,
        "options": [_opt("Option 1", 100000, 100), _opt("Option 2", 95000, 150)],
    })
    pages = _pages(pdf)
    assert len(pages) == 3
    assert "JAYARAMAN K" in pages[-1][0] and "BANKING DETAILS" in pages[-1][0]
    assert all(images >= 2 for _text, images in pages)


def test_three_option_pdf_is_three_pages():
    pdf = build_quotation_form_pdf({
        "to_name": "Acme Industries",
        "options": [_opt("Option 1", 100000, 100), _opt("Option 2", 95000, 150), _opt("Option 3", 90000, 80)],
    })
    pages = _pages(pdf)
    assert len(pages) == 3
    assert "Option 1" in pages[0][0] and "Option 2" in pages[0][0] and "Option 3" not in pages[0][0]
    assert "Option 3" in pages[1][0] and "General Terms" in pages[1][0] and "Customer Scope" in pages[1][0]
    assert "Payment Terms" not in pages[1][0]
    assert "Payment Terms" in pages[2][0] and "JAYARAMAN K" in pages[2][0] and "BANKING DETAILS" in pages[2][0]
    assert all(images >= 2 for _text, images in pages)


def test_four_option_pdf_is_three_pages_with_paired_tables():
    pdf = build_quotation_form_pdf({
        "to_name": "Acme Industries",
        "options": [
            _opt("Option 1", 100000, 100), _opt("Option 2", 95000, 150),
            _opt("Option 3", 90000, 80), _opt("Option 4", 85000, 60),
        ],
    })
    pages = _pages(pdf)
    assert len(pages) == 3
    assert "Option 1" in pages[0][0] and "Option 2" in pages[0][0] and "Option 3" not in pages[0][0]
    # Page 2: Options 3+4 together, then General Terms under the last table.
    assert "Option 3" in pages[1][0] and "Option 4" in pages[1][0]
    assert "General Terms" in pages[1][0] and "Customer Scope" in pages[1][0]
    assert "Payment Terms" not in pages[1][0]
    assert "Payment Terms" in pages[2][0] and "JAYARAMAN K" in pages[2][0] and "BANKING DETAILS" in pages[2][0]
    assert "General Terms" not in pages[2][0] and "Option 1" not in pages[2][0]
    assert all(images >= 2 for _text, images in pages)


def test_six_option_pdf_is_four_pages_with_paired_tables():
    pdf = build_quotation_form_pdf({
        "to_name": "Acme Industries",
        "options": [_opt(f"Option {i}", 100000 - i * 5000, 50 + i * 10) for i in range(1, 7)],
    })
    pages = _pages(pdf)
    assert len(pages) == 4
    assert "Option 1" in pages[0][0] and "Option 2" in pages[0][0] and "Option 3" not in pages[0][0]
    assert "Option 3" in pages[1][0] and "Option 4" in pages[1][0] and "Option 5" not in pages[1][0]
    assert "General Terms" not in pages[1][0] and "Payment Terms" not in pages[1][0]
    assert "Option 5" in pages[2][0] and "Option 6" in pages[2][0]
    assert "General Terms" in pages[2][0] and "Customer Scope" in pages[2][0]
    assert "Payment Terms" not in pages[2][0]
    assert "Payment Terms" in pages[3][0] and "JAYARAMAN K" in pages[3][0] and "BANKING DETAILS" in pages[3][0]
    assert all(images >= 2 for _text, images in pages)


def test_five_option_pdf_paired_layout():
    pdf = build_quotation_form_pdf({
        "to_name": "Acme Industries",
        "options": [_opt(f"Option {i}", 100000 - i * 5000, 50 + i * 10) for i in range(1, 6)],
    })
    pages = _pages(pdf)
    assert len(pages) == 4
    assert "Option 1" in pages[0][0] and "Option 2" in pages[0][0] and "Option 3" not in pages[0][0]
    assert "Option 3" in pages[1][0] and "Option 4" in pages[1][0] and "Option 5" not in pages[1][0]
    assert "General Terms" not in pages[1][0]
    assert "Option 5" in pages[2][0] and "General Terms" in pages[2][0] and "Customer Scope" in pages[2][0]
    assert "Payment Terms" not in pages[2][0]
    assert "Payment Terms" in pages[3][0] and "JAYARAMAN K" in pages[3][0] and "BANKING DETAILS" in pages[3][0]
    assert all(images >= 2 for _text, images in pages)


def test_legacy_lead_pdf_pagination_unchanged():
    pdf = build_quotation_form_pdf({
        "quotation_number": "EEPLCP0101Q1R0", "unit_cost": 100000, "units": 1,
        "extra_lines": [], "table_copies": 1, "gst_enabled": True,
    })
    pages = _pages(pdf)
    assert len(pages) == 2
    assert "General Terms" in pages[0][0] and "Option 1" not in pages[0][0]
    assert "Payment Terms" in pages[1][0]
    assert all(images >= 2 for _text, images in pages)
