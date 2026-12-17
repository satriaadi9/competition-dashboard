"""Reads bank accounts from an Excel file: the template of this app, or a Tanda Terima sheet that was filled in before."""

import re
import zipfile

from openpyxl import load_workbook

from imports.reader import TooLarge, check_size

HEADERS = ["NIM", "Nama Mahasiswa", "Prodi", "Email", "Bank Name", "Account No.", "Account Holder Name", "Nomor WA"]
NAMES = {
    "nim": ("nim",),
    "email": ("email", "emailaddress", "alamatemail", "emailmahasiswa"),
    "bank": ("bankname", "bank", "namabank"),
    "number": ("accountno", "accountnumber", "norekening", "nomorrekening", "norek"),
    "holder": ("accountholdername", "accountholder", "namapemilikrekening", "atasnama"),
    "whatsapp": ("nomorwa", "nowa", "wa", "whatsapp", "nomorwhatsapp", "nowhatsapp"),
}
KNOWN = {alias: field for field, aliases in NAMES.items() for alias in aliases}
MAX_ROWS = 20_000


class UnreadableFile(Exception):
    pass


def _header(row):
    found = {}
    for i, value in enumerate(row):
        field = KNOWN.get(re.sub(r"[^a-z]", "", str(value or "").lower()))
        if field and field not in found:
            found[field] = i
    return found if "nim" in found and len(found) > 1 else None


def _text(value):
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return "" if value is None else str(value).strip()


def read_accounts(upload):
    """({nim: {field: text}}, warnings). Empty cells are left out, so they never erase anything."""
    try:
        check_size(upload)
        upload.seek(0)
        book = load_workbook(upload, read_only=True, data_only=True)
    except TooLarge as error:
        raise UnreadableFile(f"The file {error}.") from error
    except (zipfile.BadZipFile, KeyError, ValueError, OSError) as error:
        raise UnreadableFile("This is not a readable .xlsx file.") from error
    found, warnings, clashes, seen_header = {}, [], set(), False
    for ws in book.worksheets:
        columns = None
        for at, row in enumerate(ws.iter_rows(values_only=True), start=1):
            if at > MAX_ROWS:
                raise UnreadableFile(f"Sheet {ws.title} has more than {MAX_ROWS} rows.")
            if columns is None:
                if at > 15:
                    break
                columns = _header(row)
                seen_header = seen_header or bool(columns)
                continue
            cell = lambda field: row[columns[field]] if field in columns and columns[field] < len(row) else None  # noqa: B023, E731
            nim = _text(cell("nim")).lstrip("'").replace(" ", "")
            if isinstance(cell("nim"), (int, float)):
                nim = nim.zfill(13)
            if not nim.isdecimal():
                continue
            values = {}
            for field in ("email", "bank", "number", "holder", "whatsapp"):
                raw = cell(field)
                text = _text(raw)
                if not text:
                    continue
                if field == "whatsapp" and isinstance(raw, (int, float)) and text.startswith("8"):
                    text = "0" + text  # Excel dropped the zero
                if field == "number" and isinstance(raw, (int, float)):
                    if len(text) > 15:
                        warnings.append(f"{nim}: Excel cannot hold an account number this long as a number. Type it as text. It was skipped.")
                        continue
                    warnings.append(f"{nim}: account number {text} is stored as a number, so a zero in front may be lost. Check it.")
                values[field] = text
            mine = found.setdefault(nim, {})
            for field, text in values.items():
                if mine.setdefault(field, text) != text:
                    clashes.add((nim, field))
    book.close()
    if not seen_header:
        raise UnreadableFile("No header row found. The file needs a NIM column and, for example, Bank Name and Account No.")
    for nim, field in sorted(clashes):
        found[nim].pop(field, None)
        warnings.append(f"{nim}: the file gives two different values for {LABELS[field]}. It was skipped.")
    return {nim: v for nim, v in found.items() if v}, list(dict.fromkeys(warnings))


LABELS = {"email": "Email", "bank": "Bank", "number": "Account no.", "holder": "Account holder", "whatsapp": "WA"}
