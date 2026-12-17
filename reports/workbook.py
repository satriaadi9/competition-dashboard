"""The RAKER workbook: recap, ALL, PRESTASI and one sheet per prodi, in the usual 25 columns."""

import io
import re
from collections import defaultdict

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.properties import PageSetupProperties

from analytics.filters import year_label
from analytics.incentive import KINDS, LEVELS, per_program
from analytics.metrics import group, summary
from imports.mapping import FIELDS
from results.access import load_rows

BOLD = Font(bold=True)
HEAD_FILL = PatternFill("solid", fgColor="E8EDF3")
WIDTHS = {"proposal_no": 18, "nim": 16, "name": 30, "faculty": 34, "competition": 44, "organizer": 30, "status": 26,
          "supervisor1": 34, "supervisor2": 34}  # fmt: skip


def _cell(ws, value, font=None, fill=None):
    cell = WriteOnlyCell(ws, value=value)
    if isinstance(value, str):
        cell.data_type = "s"  # text from the data must never run as a formula
    if font:
        cell.font = font
    if fill:
        cell.fill = fill
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    return cell


def _values(entry):
    p = entry.proposal
    date = lambda d: f"{d:%d-%m-%Y}" if d else ""  # noqa: E731
    special = {
        "proposal_no": p.proposal_no, "nim": entry.student.nim, "name": entry.student.name,
        "program": entry.program.code, "faculty": entry.program.faculty.name, "competition": p.competition.name,
        "start_date": date(p.start_date), "end_date": date(p.end_date), "credit": p.credit,
        "supervisor1": p.supervisor1.name if p.supervisor1 else "",
        "supervisor2": p.supervisor2.name if p.supervisor2 else "",
    }  # fmt: skip
    return [special[f] if f in special else getattr(p, f) for f in FIELDS]


def _sheet(book, title, entries, extras=()):
    ws = book.create_sheet(re.sub(r"[\[\]:*?/\\]", "-", title)[:31] or "Sheet")
    ws.freeze_panes = "D2"
    for i, name in enumerate(FIELDS, start=1):
        ws.column_dimensions[get_column_letter(i)].width = WIDTHS.get(name, 16)
    headers = [label for label, _ in FIELDS.values()] + list(extras)
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{len(entries) + 1}"
    ws.append([_cell(ws, h, BOLD, HEAD_FILL) for h in headers])
    for e in entries:
        ws.append([_cell(ws, v) for v in [*_values(e), *(e.extra.get(x) for x in extras)]])


def _recap(book, rows, title):
    ws = book.create_sheet("RECAP")
    ws.column_dimensions["A"].width = 46
    for letter in "BCDEFGHI":
        ws.column_dimensions[letter].width = 14
    ws.append([_cell(ws, title, BOLD)])
    ws.append([_cell(ws, "One proposal is one entry. A team from several prodi counts once for each prodi, "
                         "so prodi rows add up to more than the total.")])  # fmt: skip
    head = ["Entries", "Wins", "Win rate", "Juara 1", "Juara 2", "Juara 3", "Students", "Winning students"]

    def line(name, mine, font=None):
        s = summary(mine)
        ranks = [len({r.proposal_no for r in mine if r.rank == k}) for k in "123"]
        rate = round(s["rate"] / 100, 4) if s["rate"] is not None else None
        cells = [_cell(ws, v, font) for v in (name, s["entries"], s["wins"], rate, *ranks, s["students"], s["win_students"])]
        cells[3].number_format = "0%"
        ws.append(cells)

    for label, key in (("Prodi", "program"), ("Faculty", "faculty"), ("Student batch", "batch"), ("Scope", "scope"), ("Cabang", "field"),
                       ("Kategori Simkatmawa", "simkatmawa")):  # fmt: skip
        ws.append([])
        ws.append([_cell(ws, v, BOLD, HEAD_FILL) for v in (label, *head)])
        order = group(rows, key)
        for value in sorted(order, key=lambda v: (-order[v]["wins"], -order[v]["entries"], v)):
            line(value or "Not stated", [r for r in rows if getattr(r, key) == value])
        line("Total", rows, BOLD)


def _save(book):
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def raker_workbook(user, entries, filters, title):
    """entries must come from results.access, which limits them to what the user may see."""
    entries = list(entries)
    book = Workbook(write_only=True)
    _recap(book, load_rows(user, filters), title)
    _sheet(book, "ALL", entries)
    wins = [e for e in entries if e.proposal.is_win]
    _sheet(book, "PRESTASI", wins)
    by_program = defaultdict(list)
    for e in wins:
        by_program[e.program.code].append(e)
    for code in sorted(by_program):
        _sheet(book, code, by_program[code])
    return _save(book)


def data_workbook(entries):
    """The rows of the Data page with every extra column."""
    entries = list(entries)
    book = Workbook(write_only=True)
    _sheet(book, "Data", entries, sorted({k for e in entries for k in e.extra}))
    return _save(book)


def incentive_workbook(wins):
    """Totals per prodi, and one row per winning student with the part of the prize."""
    book = Workbook(write_only=True)

    def sheet(title, widths, head, rows, money):
        ws = book.create_sheet(title)
        ws.freeze_panes = "A2"
        for i, width in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(i)].width = width
        ws.append([_cell(ws, h, BOLD, HEAD_FILL) for h in head])
        for values, font in rows:
            cells = [_cell(ws, v, font) for v in values]
            for i in money:
                cells[i].number_format = "#,##0"
            ws.append(cells)

    table = per_program(wins)
    keys = ("individual", "team", "odd", "even", "total")
    rows = [([t["code"], t["faculty"], t["wins"], *(round(t[k]) for k in keys)], None) for t in table]
    rows.append((["Total", "", sum(w.amount > 0 and bool(w.payees) for w in wins), *(round(sum(t[k] for t in table)) for k in keys)], BOLD))
    sheet("Per prodi", (12, 44, 10, 16, 16, 18, 18, 16),
          ["Prodi", "Faculty", "Wins", "Individual", "Team", "Semester Gasal", "Semester Genap", "Total"], rows, range(3, 8))  # fmt: skip
    kinds, levels = dict(KINDS), dict(LEVELS)
    rows = [
        ([w.proposal_no, m.nim, m.name, m.program, m.faculty, w.name, f"{w.end:%d-%m-%Y}",
          "Gasal" if w.semester == "odd" else "Genap", f"Juara {w.rank}", kinds[w.kind], levels[w.level], w.size, w.amount, round(w.each)], None)
        for w in wins if w.amount for m in w.payees
    ]  # fmt: skip
    sheet("Per student", (18, 16, 30, 10, 36, 44, 12, 10, 10, 12, 14, 10, 16, 16),
          ["Proposal No", "NIM", "Name", "Prodi", "Faculty", "Competition", "End date", "Semester", "Result", "Type", "Level",
           "Team size", "Prize", "Part of this student"], rows, (12, 13))  # fmt: skip
    return _save(book)


def budget_workbook(b, reserve):
    """Incentive budget of next year, one row per prodi."""
    book = Workbook(write_only=True)
    ws = book.create_sheet("Budget")
    ws.freeze_panes = "B2"
    columns = [("Prodi", 12, "code"), ("Faculty", 44, "faculty")]
    if b.last:
        columns.append((f"Incentive {year_label(b.last)}", 20, "last"))
    if b.current:
        columns += [(f"{year_label(b.current)} so far", 20, "now"), (f"{year_label(b.current)} expected", 20, "current")]
    columns += [("Gasal", 16, "odd"), ("Genap", 16, "even"), (f"Forecast {year_label(b.year)}", 20, "expected"), ("Low (80%)", 16, "low"),
                ("High (80%)", 16, "high"), (f"Budget with {reserve}% reserve", 26, "budget"), ("Paid wins it rests on", 22, "wins")]  # fmt: skip
    for i, (_, width, _) in enumerate(columns, start=1):
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.append([_cell(ws, label, BOLD, HEAD_FILL) for label, *_ in columns])
    for p in [*b.prodi, b.total]:
        font = BOLD if p is b.total else None
        cells = [_cell(ws, p.get(key, "") if key in ("code", "faculty") else round(p[key]), font) for *_, key in columns]
        for cell in cells[2:]:
            cell.number_format = "#,##0"
        ws.append(cells)
    return _save(book)


def receipt_workbook(document):
    """The receipt of one prodi and semester, laid out for signing."""
    book = Workbook()
    ws = book.active
    ws.title = "Tanda Terima"
    thin = Side(style="thin")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    middle = Alignment(vertical="center", wrap_text=True)
    centre = Alignment(horizontal="center", vertical="center", wrap_text=True)

    def put(row, column, value, alignment=middle, font=None, border=None, fmt=None):
        cell = ws.cell(row, column, value)
        if isinstance(value, str):
            cell.data_type = "s"  # text must never run as a formula
            cell.number_format = "@"
        cell.alignment = alignment
        if font:
            cell.font = font
        if border:
            cell.border = border
        if fmt:
            cell.number_format = fmt

    head = ["No", "NIM", "Nama Mahasiswa", "Competition Name", "Level", "Participation", "Status", "# of Team Members", "Max. Rp / team",
            "Received Total", "Bank Name", "Account No.", "Account Holder Name", "Nomor WA", *(["Transferred"] if document["dates"] else [])]  # fmt: skip
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(head))
    put(1, 1, "\n".join(document["title"]), centre, Font(bold=True, size=13))
    ws.row_dimensions[1].height = 78
    for i, (label, width) in enumerate(zip(head, (5, 16, 26, 36, 14, 13, 16, 10, 14, 14, 12, 17, 26, 18, 13)), start=1):
        put(3, i, label, centre, BOLD, box)
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.row_dimensions[3].height = 32
    at = 3
    for r in document["rows"]:
        at += 1
        x, a = r["line"], r["account"]
        values = [r["no"], x.member.nim, x.member.name, x.win.name, x.member.scope, dict(KINDS)[x.win.kind], f"Juara {x.win.rank}", x.win.size,
                  x.win.amount, x.amount, a["bank"], a["number"], a["holder"], a["whatsapp"], f"{x.payout.on:%d-%m-%Y}" if x.payout else ""]  # fmt: skip
        for i, value in enumerate(values[: len(head)], start=1):
            put(at, i, value, centre if i in (1, 2, 5, 6, 7, 8, 11, 15) else middle, None, box, '"Rp"#,##0' if i in (9, 10) else None)
        ws.row_dimensions[at].height = 32
    at += 1
    put(at, 9, "Total", middle, BOLD, box)
    put(at, 10, document["total"], middle, BOLD, box, '"Rp"#,##0')
    texts = [(2, 2, 4, document["place"]), (4, 2, 4, "Dibuat oleh,"), (4, 6, 14, "Disetujui oleh,")]
    for (first, last), (name, position) in zip(((2, 4), (6, 10), (11, 14)), document["signatures"]):
        texts += [(9, first, last, name or "(" + "." * 40 + ")"), (10, first, last, position)]
    for down, first, last, text in texts:
        ws.merge_cells(start_row=at + down, start_column=first, end_row=at + down, end_column=last)
        put(at + down, first, text, centre, BOLD if down == 9 else None)
    ws.freeze_panes = "D4"
    ws.page_setup.orientation, ws.page_setup.paperSize = "landscape", ws.PAPERSIZE_A4
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.print_title_rows = "3:3"
    _emails(book, document["rows"])
    return _save(book)


def _emails(book, rows):
    """Second sheet: one cell with every address, ready to paste in the To field, and who has none."""
    ws = book.create_sheet("Emails")
    ws.column_dimensions["A"].width, ws.column_dimensions["B"].width, ws.column_dimensions["C"].width = 18, 32, 44
    people = {r["line"].member.nim: (r["line"].member.name, r["account"]["email"]) for r in rows}
    cells = [("Copy this cell", BOLD), (", ".join(dict.fromkeys(e for _, e in people.values() if e)), None)]
    for i, (value, font) in enumerate(cells, start=1):
        ws.merge_cells(start_row=i, start_column=1, end_row=i, end_column=3)
        cell = ws.cell(i, 1, value)
        cell.data_type, cell.alignment = "s", Alignment(wrap_text=True, vertical="top")
        if font:
            cell.font = font
    ws.row_dimensions[2].height = 120
    for i, values in enumerate([("NIM", "Name", "Email"), *((nim, name, email or "no email") for nim, (name, email) in people.items())], start=4):
        for c, value in enumerate(values, start=1):
            cell = ws.cell(i, c, value)
            cell.data_type, cell.number_format = "s", "@"
            if i == 4:
                cell.font = BOLD


def accounts_workbook(people, headers):
    """One row per student to fill in. Every cell is text, so Excel keeps the zero in front of numbers."""
    book = Workbook()
    ws = book.active
    ws.title = "Accounts"
    for i, (label, width) in enumerate(zip(headers, (16, 32, 10, 36, 14, 20, 32, 18)), start=1):
        letter = get_column_letter(i)
        ws.column_dimensions[letter].width = width
        ws.column_dimensions[letter].number_format = "@"
        cell = ws.cell(1, i, label)
        cell.font, cell.fill = BOLD, HEAD_FILL
    for at, values in enumerate(people, start=2):
        for i, value in enumerate(values, start=1):
            cell = ws.cell(at, i, value or None)
            cell.number_format = "@"
            if value:
                cell.data_type = "s"
    ws.freeze_panes = "D2"
    return _save(book)
