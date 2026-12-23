"""GST enable/disable toggle on the quotation form.

ON (default, incl. legacy quotations): GST 18% added, grand = excl + GST.
OFF: GST is 0, grand = excl, and the PDF omits the GST 18% row.
Either way, "GST and Other Taxes as extra applicable." is point 1 of the
General Terms & Conditions.
"""
import base64
import re
import zlib

from app.schemas import QuoteFormIn
from app.services.quotation_form import (
    build_quotation_form_pdf,
    calc_form_totals,
    calc_totals,
)


def test_calc_totals_gst_on_by_default():
    assert calc_totals(100000, 1) == {"amount_excl": 100000, "gst": 18000, "grand_total": 118000}
    assert calc_totals(100000, 1, gst_enabled=True)["grand_total"] == 118000


def test_calc_totals_gst_off():
    assert calc_totals(100000, 1, gst_enabled=False) == {
        "amount_excl": 100000, "gst": 0, "grand_total": 100000,
    }


def test_calc_form_totals_gst_off_includes_extra_lines_without_gst():
    lines = [{"description": "Transport", "unit_cost": 5000, "units": 1}]
    assert calc_form_totals(100000, 1, lines, gst_enabled=False) == {
        "amount_excl": 105000, "gst": 0, "grand_total": 105000,
    }
    assert calc_form_totals(100000, 1, lines) == {
        "amount_excl": 105000, "gst": 18900, "grand_total": 123900,
    }


def test_quote_form_in_gst_enabled_defaults_on():
    assert QuoteFormIn(unit_cost=1000, units=2).gst_enabled is True
    assert QuoteFormIn(unit_cost=1000, units=2, gst_enabled=False).gst_enabled is False


def _pdf(**overrides):
    data = {
        "quotation_number": "EEPLCP0101Q1R0",
        "unit_cost": 100000,
        "units": 1,
        "extra_lines": [],
        "table_copies": 1,
    }
    data.update(overrides)
    return build_quotation_form_pdf(data)


def test_quotation_pdf_builds_with_and_without_gst():
    for enabled in (True, False):
        pdf = _pdf(gst_enabled=enabled)
        assert pdf.startswith(b"%PDF")
    # Legacy payloads (no gst_enabled key) behave as GST ON.
    assert _pdf().startswith(b"%PDF")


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


def test_quotation_pdf_gst_term_is_always_point_1():
    for enabled in (True, False):
        text = _pdf_text(_pdf(gst_enabled=enabled))
        p1 = text.find("1. GST and Other Taxes as extra applicable.")
        p2 = text.find("2. This offer is valid for 15 days only.")
        p3 = text.find("3. One-year Warranty and Maintenance on the installed system.")
        assert -1 < p1 < p2 < p3
        # The toggle still controls the GST 18% row / totals only.
        assert ("GST 18%" in text) is enabled
