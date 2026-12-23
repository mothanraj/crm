"""Quotation PDF download name: '{number} - {enquirer or company}.pdf'."""
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.api import leads as leads_api
from app.core.deps import current_user
from app.db.session import get_db
from app.main import app
from app.services import quotation_form
from app.services.quotation_form import first_to_line, quotation_pdf_filename

NUMBER = "EEPLCP1106Q12R0"


@pytest.mark.parametrize(
    "customer, company, expected",
    [
        ("John Doe", "Acme Industries", f"{NUMBER} - John Doe.pdf"),
        ("", "Acme Industries", f"{NUMBER} - Acme Industries.pdf"),
        ("   ", "Acme Industries", f"{NUMBER} - Acme Industries.pdf"),
        (None, "Acme Industries", f"{NUMBER} - Acme Industries.pdf"),
        ("—", "Acme Industries", f"{NUMBER} - Acme Industries.pdf"),
        ("", "", f"{NUMBER}.pdf"),
        ("  ", "  ", f"{NUMBER}.pdf"),
        (None, None, f"{NUMBER}.pdf"),
        # characters that are invalid in file names are dropped, whitespace collapsed
        ("A/B: C*D?", "X", f"{NUMBER} - A B C D.pdf"),
        ("John\nDoe\tSr.", "X", f"{NUMBER} - John Doe Sr.pdf"),
        ('Bad "Name" <test>', "X", f"{NUMBER} - Bad Name test.pdf"),
        ("///", "X", f"{NUMBER}.pdf"),
    ],
)
def test_filename_from_names(customer, company, expected):
    assert quotation_pdf_filename(NUMBER, customer, company) == expected


def test_first_to_line_skips_blank_lines_and_placeholder():
    assert first_to_line("\n\nAcme Industries\nMr Kumar") == "Acme Industries"
    assert first_to_line("  Acme Industries  \nAddr") == "Acme Industries"
    assert first_to_line("\n\n—") == ""
    assert first_to_line("") == ""
    assert first_to_line(None) == ""


def test_long_name_is_capped():
    name = "A" * 120
    assert quotation_pdf_filename(NUMBER, name, "") == f"{NUMBER} - {'A' * 80}.pdf"


class _Query:
    def filter_by(self, **kwargs):
        return self

    def order_by(self, *args):
        return self

    def first(self):
        return object()


class _DB:
    def query(self, *args):
        return _Query()


@pytest.fixture
def pdf_client(monkeypatch):
    app.dependency_overrides[get_db] = lambda: _DB()
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(id="user-1")
    monkeypatch.setattr(leads_api, "_quotation_is_issued", lambda quote: True)
    monkeypatch.setattr(
        leads_api, "_quotation_form_dict",
        lambda db, lead, quote: {"quotation_number": NUMBER},
    )
    monkeypatch.setattr(quotation_form, "build_quotation_form_pdf", lambda payload: b"%PDF-fake")
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "customer, company, expected_in_header",
    [
        ("John Doe", "Acme Industries", f'filename="{NUMBER} - John Doe.pdf"'),
        ("", "Acme Industries", f'filename="{NUMBER} - Acme Industries.pdf"'),
        ("", "", f'filename="{NUMBER}.pdf"'),
    ],
)
def test_pdf_endpoint_filename(pdf_client, monkeypatch, customer, company, expected_in_header):
    lead = SimpleNamespace(customer_name=customer, company_name=company)
    monkeypatch.setattr(leads_api, "_owned_lead", lambda db, lid, u: lead)

    res = pdf_client.get(f"/api/leads/{uuid4()}/quotation-form/pdf")
    assert res.status_code == 200
    assert res.content == b"%PDF-fake"
    assert expected_in_header in res.headers["content-disposition"]


def test_pdf_endpoint_prefers_printed_to_over_lead_names(pdf_client, monkeypatch):
    lead = SimpleNamespace(customer_name="John Doe", company_name="Acme Industries")
    monkeypatch.setattr(leads_api, "_owned_lead", lambda db, lid, u: lead)
    monkeypatch.setattr(
        leads_api, "_quotation_form_dict",
        lambda db, lead, quote: {"quotation_number": NUMBER, "to_name": "\nPrinted Co\nMr Kumar"},
    )
    res = pdf_client.get(f"/api/leads/{uuid4()}/quotation-form/pdf")
    assert res.status_code == 200
    assert f'filename="{NUMBER} - Printed Co.pdf"' in res.headers["content-disposition"]


def _fake_lead(product_name, quantity_num, price_per_car):
    return SimpleNamespace(
        product_id="prod-1", product_raw="", quantity_num=quantity_num,
        price_per_car=price_per_car, company_name="Acme Industries",
        customer_name="John Doe", location="", city="", enquiry_date=None,
        enquiry_number="E1", product_id_value=None,
    )


class _FakeDB:
    def __init__(self, product_name):
        self._product_name = product_name

    def get(self, model, _id):
        return SimpleNamespace(name=self._product_name)


def test_quotation_defaults_bike_and_others(monkeypatch):
    monkeypatch.setattr(quotation_form, "next_quote_seq", lambda db: 0)
    quote = SimpleNamespace(units=None, notes="{}", quotation_date=None,
                            revision="R0", status="Draft", amount_excl=None, id=None)

    # Bike: 10 vehicles -> 5 units (2 bikes each) at ₹50,000/unit.
    bike = leads_api._quotation_form_dict(
        _FakeDB("Bike Parking"), _fake_lead("Bike Parking", 10, 25000), quote)
    assert bike["units"] == 5 and bike["unit_cost"] == 50000
    assert bike["lead_units"] == 5 and bike["lead_unit_cost"] == 50000

    # Others: entered vehicles × ₹5,00,000 (7 vehicles -> 7 units).
    others = leads_api._quotation_form_dict(
        _FakeDB("Others"), _fake_lead("Others", 7, 500000), quote)
    assert others["units"] == 7 and others["unit_cost"] == 500000
    assert others["lead_units"] == 7 and others["lead_unit_cost"] == 500000

    # Regular product: defaults unchanged (quantity × per-car price).
    regular = leads_api._quotation_form_dict(
        _FakeDB("Puzzle Parking"), _fake_lead("Puzzle Parking", 6, 350000), quote)
    assert regular["units"] == 6 and regular["unit_cost"] == 350000


def test_pdf_endpoint_non_ascii_name(pdf_client, monkeypatch):
    lead = SimpleNamespace(customer_name="José ₹", company_name="")
    monkeypatch.setattr(leads_api, "_owned_lead", lambda db, lid, u: lead)

    res = pdf_client.get(f"/api/leads/{uuid4()}/quotation-form/pdf")
    assert res.status_code == 200
    disposition = res.headers["content-disposition"]
    assert "filename*=UTF-8''" in disposition
    assert "Jos%C3%A9" in disposition
