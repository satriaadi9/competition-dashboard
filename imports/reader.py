"""Read an .xlsx into plain rows, whatever its sheets and headers look like."""

import datetime as dt
import re
import zipfile
from dataclasses import dataclass, field

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from .mapping import map_columns

HEADER_SEARCH_ROWS = 15
MIN_KNOWN_HEADERS = 3
MAX_UNPACKED_MB = 100
MAX_CELLS = 3_000_000


class TooLarge(Exception):
    pass


def check_size(path):
    """An .xlsx is a zip: a small file can unpack to gigabytes and take the server down."""
    with zipfile.ZipFile(path) as archive:
        if sum(i.file_size for i in archive.infolist()) > MAX_UNPACKED_MB * 1024 * 1024:
            raise TooLarge(f"unpacks to more than {MAX_UNPACKED_MB} MB")

MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "mei": 5, "jun": 6, "jul": 7, "aug": 8, "agu": 8,
    "agt": 8, "ags": 8, "sep": 9, "oct": 10, "okt": 10, "nov": 11, "dec": 12, "des": 12,
}  # fmt: skip


@dataclass
class Sheet:
    name: str
    header_row: int | None = None
    columns: list = field(default_factory=list)
    preamble: list = field(default_factory=list)
    rows: list = field(default_factory=list)  # (row number, {column: value})
    note: str = ""


def _plain(value):
    if isinstance(value, (dt.datetime, dt.date)):
        return value.isoformat()
    if isinstance(value, (dt.time, dt.timedelta)):
        return str(value)
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        return value.replace("\x00", "")
    return value


def _empty(value):
    return value is None or (isinstance(value, str) and not value.strip())


def _find_header(rows, mapping):
    best, best_score = None, 0
    for index, row in enumerate(rows[:HEADER_SEARCH_ROWS]):
        found = set(map_columns([str(v) for v in row if not _empty(v)], mapping).values())
        score = len(found) + (100 if {"proposal_no", "nim"} <= found else 0)
        if score > best_score:
            best, best_score = index, score
    return best if best_score >= MIN_KNOWN_HEADERS else None


def _column_names(header, width):
    names, seen = [], {}
    for i in range(width):
        value = header[i] if i < len(header) else None
        name = re.sub(r"\s+", " ", str(value)).strip() if not _empty(value) else f"Column {get_column_letter(i + 1)}"
        seen[name] = seen.get(name, 0) + 1
        names.append(name if seen[name] == 1 else f"{name} ({seen[name]})")
    return names


def read_workbook(path, mapping):
    check_size(path)
    values = load_workbook(path, data_only=True)
    for ws in values.worksheets:
        if ws.max_row * ws.max_column > MAX_CELLS:
            raise TooLarge(f"sheet {ws.title} reaches cell {get_column_letter(ws.max_column)}{ws.max_row}. "
                           "Delete the empty rows and columns in Excel")  # fmt: skip
    formulas = load_workbook(path, data_only=False)
    sheets = []
    for ws in values.worksheets:
        sheet = Sheet(name=ws.title)
        sheets.append(sheet)
        rows = [[_plain(v) for v in r] for r in ws.iter_rows(values_only=True)]
        if not any(not _empty(v) for r in rows for v in r):
            sheet.note = "Empty sheet"
            continue
        header_index = _find_header(rows, mapping)
        if header_index is None:
            sheet.note = "No header row recognised; kept as plain rows"
            sheet.columns = _column_names([], max(len(r) for r in rows))
            body_start = 0
        else:
            sheet.header_row = header_index + 1
            sheet.columns = _column_names(rows[header_index], len(rows[header_index]))
            sheet.preamble = [[v for v in r if not _empty(v)] for r in rows[:header_index]]
            body_start = header_index + 1
        used = set()
        for offset, row in enumerate(rows[body_start:], start=body_start + 1):
            cells = {sheet.columns[i]: v for i, v in enumerate(row) if not _empty(v)}
            if cells:
                sheet.rows.append((offset, cells))
                used.update(cells)
        # Drop unnamed columns that hold nothing.
        sheet.columns = [c for c in sheet.columns if c in used or not re.fullmatch(r"Column [A-Z]+( \(\d+\))?", c)]

        # A formula may rightly give an empty result, so only warn when most of them do.
        cells = [c for row in formulas[ws.title].iter_rows() for c in row if c.data_type == "f"]
        empty = sum(ws.cell(c.row, c.column).value is None for c in cells)
        if empty > len(cells) / 2:
            sheet.note = f"{empty} formula cells have no saved result. Open and save the file in Excel, then upload again."
    return sheets


_DATE = re.compile(r"(\d{1,2})\s*[-/ ]?\s*([A-Za-z]{3,9})\.?\s*[-/ ]?\s*(\d{4})?(?!\d)")


def period_from_filename(name):
    """'Competition 1 Aug - 30 Nov 2026 .xlsx' -> (2026-08-01, 2026-11-30)"""
    found = []
    for day, month, year in _DATE.findall(name):
        number = MONTHS.get(month.lower()[:3])
        if number:
            found.append((int(day), number, int(year) if year else None))
    if not found or found[-1][2] is None:
        return None, None
    try:
        end = dt.date(found[-1][2], found[-1][1], found[-1][0])
        if len(found) == 1:
            return None, end
        day, month, year = found[-2]
        start = dt.date(year or end.year, month, day)
        if start > end and not year:
            start = start.replace(year=end.year - 1)
        return (start, end) if start <= end else (None, end)
    except ValueError:
        return None, None
