import io
from itertools import count
from pathlib import Path

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from openpyxl import Workbook

from accounts.models import User
from imports import services

EXAMPLES = Path(settings.BASE_DIR) / "uploaded_data_example"
MID_2025 = "[Mid Raker-UCS for Prodi] Competition 1 Aug-31 Des 2025.xlsx"
END_2026 = "[End Raker-UCS for Prodi] Competition 1 Aug 2025- 31 May 2026.xlsx"
MID_2026 = "[MID RAKER- For Prodi] Competition 1 Aug - 30 Nov 2026 .xlsx"
REAL_FILES = (MID_2025, END_2026, MID_2026)
HAVE_REAL_FILES = all((EXAMPLES / f).exists() for f in REAL_FILES)

_numbers = count(1)

HEADERS = ["Proposal No", "NIM", "Nama Mahasiswa", "Major", "Faculty", "Competition Name", "Start Date", "End Date",
           "Scope", "Status", "Credit Point", "Cabang", "Supervisor 1", "Supervisor 2"]  # fmt: skip


def row(no, nim, **changes):
    values = {
        "Proposal No": no, "NIM": nim, "Nama Mahasiswa": f"Student {nim[-4:]}", "Major": "PSY",
        "Faculty": "Fakultas Psikologi", "Competition Name": "Essay Cup", "Start Date": "01-09-2026",
        "End Date": "10-09-2026", "Scope": "External National", "Status": "Juara 1 Lomba/Kompetisi",
        "Credit Point": 30, "Cabang": "Seni", "Supervisor 1": "Dr. Ani Wijaya S.Psi.", "Supervisor 2": "Ani Wijaya",
    }  # fmt: skip
    return {**values, **changes}


def workbook(*sheets, name="Competition 1 Aug - 30 Nov 2026.xlsx"):
    """sheets: (title, headers, rows as dicts, title line or None)"""
    book = Workbook()
    book.remove(book.active)
    for title, headers, rows, top in sheets:
        ws = book.create_sheet(title)
        if top:
            ws.append([top])
        ws.append(headers)
        for r in rows:
            ws.append([r.get(h) for h in headers])
    out = io.BytesIO()
    book.save(out)
    return SimpleUploadedFile(name, out.getvalue())


def simple(rows, headers=HEADERS, **kwargs):
    return workbook(("ALL", headers, rows, None), **kwargs)


def superadmin():
    return User.objects.get_or_create(email="admin@example.test", defaults={"role": "superadmin"})[0]


def import_file(upload):
    admin = superadmin()
    return services.commit(services.stage_file(upload, admin), admin)


def real(name):
    return SimpleUploadedFile(name, (EXAMPLES / name).read_bytes())
