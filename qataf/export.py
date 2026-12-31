"""Excel output: styled, filtered, RTL when the data is Arabic."""
from __future__ import annotations

import datetime as dt
import re

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .extract import LABELS

WIDTHS = {
    "name": 46, "description": 50, "address": 40, "area": 18, "category": 18,
    "phone": 18, "rating": 10, "reviews": 12, "price": 12, "hours": 26,
    "link": 46, "image": 34, "source_page": 34,
}
WRAP_COLS = ("name", "description", "address", "hours", "link", "image", "source_page")

HEADER_FILL = PatternFill("solid", fgColor="0F172A")
HEADER_FONT = Font(color="FFFFFF", bold=True, size=11)
THIN = Side(style="thin", color="D6DBE5")
BORDER = Border(bottom=THIN)
ARABIC = re.compile(r"[\u0600-\u06FF]")


def _label(col: str) -> str:
    return LABELS.get(col, col.replace("_", " ").strip().capitalize())


def _width(col: str, values: list[str], header: str) -> int:
    if col in WIDTHS:
        return WIDTHS[col]
    longest = max([len(header)] + [len(v) for v in values[:200]] or [10])
    return max(10, min(50, longest + 2))


def build(rows: list[dict], columns: list[str], meta: dict, path: str) -> str:
    wb = Workbook()
    ws = wb.active
    ws.title = (meta.get("title") or "Data")[:28] or "Data"
    sample = " ".join(str(v) for row in rows[:20] for v in row.values())
    rtl = bool(ARABIC.search(sample))
    if rtl:
        ws.sheet_view.rightToLeft = True

    for i, col in enumerate(columns, start=1):
        cell = ws.cell(row=1, column=i, value=_label(col))
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.column_dimensions[get_column_letter(i)].width = _width(
            col, [str(r.get(col, "")) for r in rows], _label(col)
        )

    for r_i, row in enumerate(rows, start=2):
        for c_i, col in enumerate(columns, start=1):
            value = row.get(col, "")
            cell = ws.cell(row=r_i, column=c_i, value=value)
            wrap = col in WRAP_COLS and len(str(value)) > 45
            cell.alignment = Alignment(vertical="top", wrap_text=wrap)
            cell.border = BORDER
            if isinstance(value, str) and value.startswith("http"):
                cell.hyperlink = value
                cell.font = Font(color="1D4ED8", underline="single")

    # rows tall enough for the wrapped cells (openpyxl cannot auto-fit)
    for r_i, row in enumerate(rows, start=2):
        lines = 1
        for col in columns:
            if col in WRAP_COLS:
                w = WIDTHS.get(col, 40)
                lines = max(lines, -(-len(str(row.get(col, ""))) // max(10, w - 2)))
        if lines > 1:
            ws.row_dimensions[r_i].height = 15 * min(lines, 4)

    ws.freeze_panes = "A2"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    if rows:
        ws.auto_filter.ref = f"A1:{get_column_letter(max(1, len(columns)))}{len(rows) + 1}"
    ws.row_dimensions[1].height = 24

    about = wb.create_sheet("About")
    about["A1"] = "Qataf"
    about["A1"].font = Font(bold=True, size=14)
    lines = [
        ("ما طلبته", meta.get("query", "")),
        ("عدد الصفوف", len(rows)),
        ("اتجمع إمتى", meta.get("created_at", "")),
        ("الصفحات", len(meta.get("sources", []))),
    ]
    for i, (k, v) in enumerate(lines, start=3):
        about.cell(row=i, column=1, value=k).font = Font(bold=True)
        about.cell(row=i, column=2, value=v)
    about.cell(row=8, column=1, value="المصادر").font = Font(bold=True)
    for i, src in enumerate(meta.get("sources", [])[:200], start=9):
        cell = about.cell(row=i, column=2, value=src)
        if str(src).startswith("http"):
            cell.hyperlink = src
            cell.font = Font(color="1D4ED8", underline="single")
    about.column_dimensions["A"].width = 20
    about.column_dimensions["B"].width = 90

    wb.save(path)
    return path
