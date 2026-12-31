"""Excel output: styled, filtered, left to right."""
from __future__ import annotations

import datetime as dt
import re

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .extract import LABELS

WIDTHS = {
    "gallery": 44, "video": 44, "thumb": 16,
    "name": 40, "name_en": 30, "description": 50, "address": 38, "area": 18,
    "category": 20, "phone": 18, "rating": 10, "reviews": 12, "price": 12,
    "hours": 26, "website": 30, "lat": 11, "lon": 11,
}
URL_COLS = ("link", "image", "gallery", "video", "website", "source_page")
URL_WIDTH = 42
URL_TEXT_MAX = 40
WRAP_COLS = ("name", "name_en", "description", "address", "hours")

HEADER_FILL = PatternFill("solid", fgColor="0F172A")
HEADER_FONT = Font(color="FFFFFF", bold=True, size=11)
THIN = Side(style="thin", color="D6DBE5")
BORDER = Border(bottom=THIN)


def _label(col: str) -> str:
    return LABELS.get(col, col.replace("_", " ").strip().capitalize())


def short_url(url: str) -> str:
    """A readable label for a long URL; the full URL stays as the cell's link."""
    text = re.sub(r"^https?://(www\.)?", "", str(url)).rstrip("/")
    if len(text) <= URL_TEXT_MAX:
        return text
    head, _, tail = text.partition("/")
    room = URL_TEXT_MAX - len(head) - len(tail) - 2
    if room > 6:
        return f"{head}/{tail[:max(6, room)]}…"
    return text[: URL_TEXT_MAX - 1] + "…"


def _width(col: str, values: list[str], header: str) -> int:
    if col in URL_COLS:
        return URL_WIDTH
    if col in WIDTHS:
        return WIDTHS[col]
    longest = max([len(header)] + [len(v) for v in values[:200]] or [10])
    return max(10, min(50, longest + 2))


def _image_bytes(url: str, timeout: int = 6) -> bytes | None:
    try:
        import urllib.request
        req = urllib.request.Request(url, headers={"User-Agent": "Qataf/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read(4_000_000)
        return data or None
    except Exception:
        return None


def _thumbnails(ws, rows: list[dict], columns: list[str]) -> None:
    """Put the picture itself in the sheet, when he asks for it."""
    from io import BytesIO
    from openpyxl.drawing.image import Image as XLImage

    col = len(columns) + 1
    head = ws.cell(row=1, column=col, value="Thumb")
    head.fill = HEADER_FILL
    head.font = HEADER_FONT
    head.alignment = Alignment(horizontal="center", vertical="center")
    ws.column_dimensions[get_column_letter(col)].width = 16
    made = 0
    for i, row in enumerate(rows[:60], start=2):
        url = str(row.get("image") or "")
        if not url.startswith("http"):
            continue
        data = _image_bytes(url)
        if not data:
            ws.cell(row=i, column=col, value="could not fetch")
            continue
        try:
            img = XLImage(BytesIO(data))
            ratio = min(64 / max(1, img.width), 48 / max(1, img.height), 1)
            img.width, img.height = int(img.width * ratio), int(img.height * ratio)
            ws.add_image(img, f"{get_column_letter(col)}{i}")
            ws.row_dimensions[i].height = max(ws.row_dimensions[i].height or 15, 40)
            made += 1
        except Exception:
            ws.cell(row=i, column=col, value="could not fetch")
    ws.freeze_panes = "A2"


def build(rows: list[dict], columns: list[str], meta: dict, path: str) -> str:
    wb = Workbook()
    ws = wb.active
    ws.title = (meta.get("title") or "Data")[:28] or "Data"
    ws.sheet_view.rightToLeft = False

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
            is_url = isinstance(value, str) and value.startswith("http")
            shown = short_url(value) if (is_url and col in URL_COLS) else value
            cell = ws.cell(row=r_i, column=c_i, value=shown)
            wrap = col in WRAP_COLS and len(str(value)) > 45
            cell.alignment = Alignment(vertical="top", wrap_text=wrap)
            cell.border = BORDER
            if is_url:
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

    if meta.get("thumbnails") and rows:
        _thumbnails(ws, rows, columns)

    about = wb.create_sheet("About")
    about["A1"] = "Qataf"
    about["A1"].font = Font(bold=True, size=14)
    lines = [
        ("Query", meta.get("query", "")),
        ("Rows", len(rows)),
        ("Collected", meta.get("created_at", "")),
        ("Pages", len(meta.get("sources", []))),
    ]
    if meta.get("attribution"):
        lines.append(("Source", meta["attribution"]))
    for i, (k, v) in enumerate(lines, start=3):
        about.cell(row=i, column=1, value=k).font = Font(bold=True)
        about.cell(row=i, column=2, value=v)
    src_row = 9 + (1 if meta.get("attribution") else 0)
    about.cell(row=src_row, column=1, value="Sources").font = Font(bold=True)
    for i, src in enumerate(meta.get("sources", [])[:200], start=src_row + 1):
        cell = about.cell(row=i, column=2, value=short_url(src) if str(src).startswith("http") else src)
        if str(src).startswith("http"):
            cell.hyperlink = src
            cell.font = Font(color="1D4ED8", underline="single")
    about.column_dimensions["A"].width = 20
    about.column_dimensions["B"].width = 90

    wb.save(path)
    return path
