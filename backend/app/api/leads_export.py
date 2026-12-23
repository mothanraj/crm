"""Export the Leads table as the user currently sees it.

The UI already owns every display helper (status labels, history formatting,
role-specific columns). It sends the finished grid here; this module only
encodes that grid into an Excel workbook or a landscape PDF. Keeping the
formatting in one place guarantees the download matches the on-screen table.
"""
import re
from io import BytesIO

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from pydantic import BaseModel, Field

from app.core.deps import current_user
from app.models import User
from app.services.report_pdf import build_lead_grid_pdf

router = APIRouter(prefix="/api/leads", tags=["leads"])

MAX_ROWS = 10000
MAX_COLS = 40
MAX_CELL = 12000
MAX_FILTERS = 20
_ILLEGAL_XLSX_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


class LeadGridExport(BaseModel):
    format: str
    headers: list[str] = Field(default_factory=list)
    rows: list[list[str]] = Field(default_factory=list)
    filters: list[str] = Field(default_factory=list)
    filename: str = "Leads"


def _safe_cell(value) -> str:
    """Keep pasted values literal (Excel would otherwise evaluate a formula)."""
    text = "" if value is None else str(value)
    # openpyxl refuses control characters; drop them instead of failing the export.
    text = _ILLEGAL_XLSX_CHARS.sub("", text)
    if len(text) > MAX_CELL:
        text = text[:MAX_CELL] + "... (truncated)"
    if text[:1] in ("=", "+", "@") or (text[:1] == "-" and (not text[1:2] or text[1] not in "0123456789")):
        text = "'" + text
    return text


def _checked(body: LeadGridExport) -> str:
    fmt = (body.format or "").strip().lower()
    if fmt not in ("excel", "pdf"):
        raise HTTPException(400, "format must be 'excel' or 'pdf'")
    if not body.headers or len(body.headers) > MAX_COLS:
        raise HTTPException(400, f"headers must contain 1 to {MAX_COLS} columns")
    width = len(body.headers)
    if len(body.rows) > MAX_ROWS:
        raise HTTPException(400, f"too many rows (maximum {MAX_ROWS})")
    if len(body.filters) > MAX_FILTERS:
        raise HTTPException(400, f"too many filters (maximum {MAX_FILTERS})")
    if any(len(row) != width for row in body.rows):
        raise HTTPException(400, "every row must have the same number of cells as headers")
    return fmt


def _stem(filename: str) -> str:
    cleaned = "".join(c for c in (filename or "") if c.isalnum() or c in ("-", "_"))
    return cleaned[:80] or "Leads"


def _workbook(headers: list[str], rows: list[list[str]]) -> BytesIO:
    safe_headers = [_safe_cell(h) for h in headers]
    wb = Workbook()
    ws = wb.active
    ws.title = "Leads"
    ws.append(safe_headers)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1E3A5F")
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    for row in rows:
        ws.append(row)
    ws.freeze_panes = "A2"
    last = get_column_letter(len(headers))
    ws.auto_filter.ref = f"A1:{last}{len(rows) + 1}"
    for index, header in enumerate(safe_headers):
        lengths = [len(str(header))] + [len(str(row[index])) for row in rows]
        widest = max(lengths)
        ws.column_dimensions[get_column_letter(index + 1)].width = min(max(12, widest + 2), 52)
    ws.row_dimensions[1].height = 30
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


@router.post("/export")
def export_leads_grid(
    body: LeadGridExport,
    u: User = Depends(current_user),
):
    """Write the current Leads view to Excel or PDF.

    Available to every authenticated role. Row-level scoping was already
    applied by GET /api/leads when the UI built the grid, so employees can
    only export leads they can see.
    """
    fmt = _checked(body)
    rows = [[_safe_cell(cell) for cell in row] for row in body.rows]
    filters = [_safe_cell(f) for f in body.filters]
    extension = "xlsx" if fmt == "excel" else "pdf"
    filename = f"{_stem(body.filename)}.{extension}"
    if fmt == "excel":
        content = _workbook(body.headers, rows)
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        content = BytesIO(build_lead_grid_pdf(body.headers, rows, filters))
        content.seek(0)
        media_type = "application/pdf"
    return StreamingResponse(
        content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
