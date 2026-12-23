"""Admin Quotation Report: Company Name column + Grand Total sorting.

Default order stays REF (Q-sequence). ``grand_total_asc`` / ``grand_total_desc``
reorder rows by Grand Total (ties keep REF order) and S.No is renumbered
after sorting, so screen / Excel / PDF exports all match.
"""
import json
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

from app.api.dashboard import _quotation_report_payload
from app.services.report_pdf import build_quotation_pdf

# (ref seq, grand total) — amount order differs from REF order on purpose.
_SPECS = [(1, 300_000), (2, 100_000), (3, 200_000)]


def _qobj(rows):
    m = Mock()
    m.outerjoin.return_value = m
    m.join.return_value = m
    m.filter.return_value = m
    m.order_by.return_value = m
    m.all.return_value = rows
    return m


def _db():
    lead_rows, quotes = [], []
    for seq, grand in _SPECS:
        lid = uuid4()
        lead_rows.append((SimpleNamespace(
            id=lid, quantity_num=1, enquiry_date=date(2026, 1, 1),
            quotation_value=grand, enquiry_number=f"ENQ{seq}",
            customer_name=f"Customer {seq}", company_name=f"Company {seq}",
            city="Chennai", product_raw="Parking",
        ), None, SimpleNamespace(id=uuid4())))
        quotes.append(SimpleNamespace(
            id=uuid4(), lead_id=lid,
            notes=json.dumps({"issued": True}),
            quotation_number=f"EEPLCP0101Q{seq}R0",
            amount_excl=grand, gst=0, grand_total=grand,
            units=1, quotation_date=date(2026, 1, 1),
        ))
    db = Mock()
    # Third query: standalone quotation templates (none in these fixtures).
    calls = iter([_qobj(lead_rows), _qobj(quotes), _qobj([])])
    db.query.side_effect = lambda *a, **k: next(calls)
    return db


def _payload(sort=""):
    return _quotation_report_payload(_db(), None, None, "custom", sort=sort)


def test_company_name_column_present_after_customer_name():
    rows = _payload()["rows"]
    assert [r["company_name"] for r in rows] == ["Company 1", "Company 2", "Company 3"]
    assert [r["customer_name"] for r in rows] == ["Customer 1", "Customer 2", "Customer 3"]


def test_default_order_is_ref_sequence():
    payload = _payload()
    assert payload["sort"] == ""
    assert [r["ref"] for r in payload["rows"]] == [
        "EEPLCP0101Q1R0", "EEPLCP0101Q2R0", "EEPLCP0101Q3R0",
    ]
    assert [r["sno"] for r in payload["rows"]] == [1, 2, 3]


def test_sort_grand_total_ascending():
    payload = _payload("grand_total_asc")
    assert payload["sort"] == "grand_total_asc"
    assert [r["grand_total"] for r in payload["rows"]] == [100_000, 200_000, 300_000]
    assert [r["sno"] for r in payload["rows"]] == [1, 2, 3]
    # Totals are unaffected by ordering.
    assert payload["totals"]["grand_total"] == 600_000


def test_sort_grand_total_descending():
    payload = _payload("grand_total_desc")
    assert [r["grand_total"] for r in payload["rows"]] == [300_000, 200_000, 100_000]


def test_invalid_sort_falls_back_to_default():
    payload = _payload("bogus")
    assert payload["sort"] == ""
    assert [r["grand_total"] for r in payload["rows"]] == [300_000, 100_000, 200_000]


def test_quotation_pdf_builds_with_company_column():
    pdf = build_quotation_pdf(_payload("grand_total_asc"))
    assert pdf.startswith(b"%PDF")


def test_quotation_report_units_are_integers():
    rows = _payload()["rows"]
    assert all(isinstance(r["units"], int) for r in rows)


def test_quotation_pdf_units_are_not_floats():
    import fitz

    payload = _payload()
    for row in payload["rows"]:
        row["units"] = float(row["units"])  # simulate float from older payloads
    text = fitz.open(stream=build_quotation_pdf(payload), filetype="pdf")[0].get_text()
    assert "1.0" not in text
    assert "2.0" not in text

