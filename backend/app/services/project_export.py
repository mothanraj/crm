"""Project List downloads: Excel workbook / landscape PDF with E-Star logo.

Both builders take the serialized project dicts from the Project List API
(``_project_dict``) and render the same table the user sees on screen.
"""
import re
from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.drawing.image import Image as XlImage
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.services.report_pdf import (
    SLATE,
    _brand_logo,
    _data_table_style,
    _inr_group,
    _page_header_fn,
    _pdf_text,
)

LOGO_PATH = Path(__file__).resolve().parents[1] / "assets" / "company-logo.jpg"
TITLE = "Project List"

HEADERS = [
    "Enquiry No",
    "Date Received",
    "Customer Name",
    "Company",
    "Contact No",
    "Email",
    "Location",
    "Product",
    "No. of Cars",
    "Project Value (₹)",
    "Progress",
    "AMC",
    "Contact Person",
    "Configurations",
    "Files",
]

PROJECT_STATUS_LABELS = {
    "ONGOING": "OnGoing",
    "COMPLETED": "Completed",
}
AMC_STATUS_LABELS = {
    "UNDER_AMC": "Under AMC",
    "NOT_UNDER_AMC": "Not under AMC",
}

_ILLEGAL_XLSX_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_THIN = Side(style="thin", color="D9DEE5")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_HEADER_FILL = PatternFill("solid", fgColor="1E3A5F")
_ZEBRA_FILL = PatternFill("solid", fgColor="EDF4FA")


def _safe_cell(value):
    """Text-safe cell value: no illegal chars, never a formula."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return value
    text = _ILLEGAL_XLSX_CHARS.sub("", str(value))
    if text[:1] in ("=", "+", "@") or (
        text[:1] == "-" and (not text[1:2] or text[1] not in "0123456789")
    ):
        text = "'" + text
    return text


def _fmt_date(value) -> str:
    """ISO date (yyyy-mm-dd) -> dd-mm-yyyy; anything else passed through."""
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        return date.fromisoformat(text[:10]).strftime("%d-%m-%Y")
    except ValueError:
        return text


def _money_int(value):
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


def _cars_value(project: dict):
    num = project.get("quantity_num")
    if num is not None:
        try:
            f = float(num)
            return int(f) if f.is_integer() else f
        except (TypeError, ValueError):
            pass
    raw = str(project.get("quantity_raw") or "").strip()
    if raw.isdigit():
        return int(raw)
    return raw


def _progress_value(project: dict) -> str:
    raw = str(project.get("project_status") or "ONGOING").strip().upper()
    if raw in AMC_STATUS_LABELS:  # legacy payloads carried AMC here
        return PROJECT_STATUS_LABELS["COMPLETED"]
    return PROJECT_STATUS_LABELS.get(raw, str(project.get("project_status") or ""))


def _amc_value(project: dict) -> str:
    raw = str(project.get("amc_status") or "").strip().upper()
    if raw not in AMC_STATUS_LABELS:
        legacy = str(project.get("project_status") or "").strip().upper()
        raw = legacy if legacy in AMC_STATUS_LABELS else "NOT_UNDER_AMC"
    end_raw = str(project.get("amc_end_date") or "").strip()
    if raw == "UNDER_AMC" and end_raw:
        try:
            if date.fromisoformat(end_raw[:10]) < date.today():
                return AMC_STATUS_LABELS["NOT_UNDER_AMC"]
        except ValueError:
            pass
        return f"Under AMC (until {_fmt_date(end_raw)})"
    return AMC_STATUS_LABELS.get(raw, raw)


def _location_value(project: dict) -> str:
    # New Project List pickers first: Address · District · State.
    parts: list[str] = []
    for key in ("address", "district", "state"):
        part = str(project.get(key) or "").strip()
        if part and part not in parts:
            parts.append(part)
    if parts:
        return " · ".join(parts)
    # Projects created before the pickers keep their legacy city/location.
    city = str(project.get("city") or "").strip()
    location = str(project.get("location") or "").strip()
    if city and location and city != location:
        return f"{city} · {location}"
    return city or location


def project_rows(projects: list[dict]) -> list[list]:
    """Typed cell rows shared by both formats (money/cars stay numeric)."""
    rows = []
    for p in projects:
        configs = p.get("configurations") or []
        rows.append([
            str(p.get("enquiry_number") or ""),
            _fmt_date(p.get("enquiry_date")),
            str(p.get("customer_name") or ""),
            str(p.get("company_name") or ""),
            str(p.get("contact_number") or ""),
            str(p.get("email") or ""),
            _location_value(p),
            str(p.get("product_name") or ""),
            _cars_value(p),
            _money_int(p.get("quotation_value")),
            _progress_value(p),
            _amc_value(p),
            str(p.get("contact_person") or ""),
            "\n".join(str(c) for c in configs),
            int(p.get("files_count") or 0),
        ])
    return rows


def _meta_line(filters: list[str] | None, count: int) -> str:
    parts = [str(f) for f in (filters or []) if f]
    parts.append(f"Total projects: {count}")
    return "  ·  ".join(parts)


def build_project_excel(projects: list[dict], filters: list[str] | None = None) -> BytesIO:
    """Workbook: E-Star logo, title/meta lines, then the formatted table."""
    rows = project_rows(projects)
    generated = datetime.now().strftime("%d %b %Y")
    wb = Workbook()
    ws = wb.active
    ws.title = TITLE
    last_col = get_column_letter(len(HEADERS))

    # Logo (top-left, above the title rows).
    if LOGO_PATH.exists():
        try:
            logo = XlImage(str(LOGO_PATH))
            scale = min(180 / float(logo.width or 180), 56 / float(logo.height or 56))
            logo.width = int(logo.width * scale)
            logo.height = int(logo.height * scale)
            ws.add_image(logo, "A1")
        except Exception:
            pass
    ws.row_dimensions[1].height = 62

    ws.merge_cells(f"A2:{last_col}2")
    title_cell = ws["A2"]
    title_cell.value = TITLE
    title_cell.font = Font(bold=True, size=16, color="1E3A5F")

    ws.merge_cells(f"A3:{last_col}3")
    meta_cell = ws["A3"]
    meta_cell.value = f"Generated: {generated}  ·  {_meta_line(filters, len(rows))}"
    meta_cell.font = Font(italic=True, size=10, color="5C5C5C")
    ws.row_dimensions[4].height = 6

    header_row = 5
    for col, header in enumerate(HEADERS, start=1):
        cell = ws.cell(row=header_row, column=col, value=_safe_cell(header))
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = _HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = _BORDER
    ws.row_dimensions[header_row].height = 30

    center_cols = {2, 9, 11, 15}
    for r_idx, row in enumerate(rows, start=header_row + 1):
        zebra = r_idx % 2 == 0
        for c_idx, value in enumerate(row, start=1):
            cell = ws.cell(row=r_idx, column=c_idx, value=_safe_cell(value))
            cell.border = _BORDER
            if zebra:
                cell.fill = _ZEBRA_FILL
            if c_idx == 10:
                cell.alignment = Alignment(horizontal="right", vertical="top")
                cell.number_format = '"₹"#,##0'
            elif c_idx in center_cols:
                cell.alignment = Alignment(horizontal="center", vertical="top", wrap_text=True)
            else:
                cell.alignment = Alignment(vertical="top", wrap_text=True)

    widths = [14, 14, 22, 22, 14, 24, 20, 24, 11, 16, 14, 24, 26, 24, 10]
    for idx, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width

    first_data = header_row + 1
    last_data = header_row + len(rows)
    ws.freeze_panes = f"A{first_data}"
    if rows:
        ws.auto_filter.ref = f"A{header_row}:{last_col}{last_data}"
    ws.print_title_rows = f"{header_row}:{header_row}"
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.print_options.horizontalCentered = True

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def build_project_pdf(projects: list[dict], filters: list[str] | None = None) -> bytes:
    """Landscape A4 PDF with the E-Star report header and a wrapped table."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table

    rows = project_rows(projects)
    buffer = BytesIO()
    width, height = landscape(A4)
    doc = SimpleDocTemplate(
        buffer, pagesize=(width, height), leftMargin=14, rightMargin=14,
        topMargin=110, bottomMargin=36, title=TITLE,
        author="ESTAR Engineers Pvt Ltd",
    )
    generated = datetime.now().strftime("%d %b %Y")
    logo = _brand_logo()
    logo_iw, logo_ih = logo.getSize()
    page_header = _page_header_fn(logo, logo_iw, logo_ih, TITLE, generated, width, height, doc)

    cell_style = ParagraphStyle(
        "project_cell", fontName="Helvetica", fontSize=6, leading=7.5,
        alignment=0, splitLongWords=1, wordWrap=None,
    )
    header_style = ParagraphStyle(
        "project_header", parent=cell_style, fontName="Helvetica-Bold",
        textColor=colors.white, alignment=1,
    )
    meta_style = ParagraphStyle(
        "project_meta", fontName="Helvetica", fontSize=9, leading=12,
        alignment=1, textColor=colors.HexColor("#334155"),
    )

    def pdf_safe(value) -> str:
        # Helvetica is WinAnsi: the rupee sign is not representable.
        return str(value if value is not None else "").replace("₹", "Rs.")

    def cell_text(value, col_idx: int) -> str:
        if col_idx == 9:  # Project Value
            grouped = _inr_group(value)
            return "—" if grouped == "—" else f"Rs. {grouped}"
        text = _pdf_text(pdf_safe(value))
        if len(text) > 4000:
            text = text[:4000] + "... (truncated)"
        return "<br/>".join(escape(part) for part in text.split("\n"))

    story = [
        Paragraph(escape(_pdf_text(pdf_safe(_meta_line(filters, len(rows))))), meta_style),
        Spacer(1, 6),
    ]
    table_rows = [[Paragraph(escape(h), header_style) for h in HEADERS]]
    for row in rows:
        table_rows.append([
            Paragraph(cell_text(value, idx), cell_style)
            for idx, value in enumerate(row)
        ])

    weights = [0.9, 0.9, 1.5, 1.4, 1.0, 1.4, 1.2, 1.5, 0.7, 1.1, 1.0, 1.6, 1.4, 0.7]
    scale = (width - 28) / sum(weights)
    table = Table(
        table_rows, colWidths=[w * scale for w in weights],
        repeatRows=1, splitInRow=1, hAlign="CENTER",
    )
    style = _data_table_style(SLATE)
    style.add("FONTSIZE", (0, 1), (-1, -1), 6)
    style.add("VALIGN", (0, 1), (-1, -1), "TOP")
    table.setStyle(style)
    story.append(table)

    doc.build(story, onFirstPage=page_header, onLaterPages=page_header)
    return buffer.getvalue()
