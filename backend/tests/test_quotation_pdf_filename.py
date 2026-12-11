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
from app.services.quotation_form import quotation_pdf_filename

NUMBER = "EEPLCP1106Q12R0"


@pytest.mark.parametrize(
    "customer, company, expected",
    [
        ("John Doe", "Acme Industries", f"{NUMBER} - John Doe.pdf"),
        ("", "Acme Industries", f"{NUMBER} - Acme Industries.pdf"),
        ("   ", "Acme Industries", f"{NUMBER} - Acme Industries.pdf"),
        (None, "Acme Industries", f"{NUMBER} - Acme Industries.pdf"),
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


def test_pdf_endpoint_non_ascii_name(pdf_client, monkeypatch):
    lead = SimpleNamespace(customer_name="José ₹", company_name="")
    monkeypatch.setattr(leads_api, "_owned_lead", lambda db, lid, u: lead)

    res = pdf_client.get(f"/api/leads/{uuid4()}/quotation-form/pdf")
    assert res.status_code == 200
    disposition = res.headers["content-disposition"]
    assert "filename*=UTF-8''" in disposition
    assert "Jos%C3%A9" in disposition
