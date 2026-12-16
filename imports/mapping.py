"""Which column means what. Unknown columns are kept as extras, never dropped."""

import re

# field: (label used in exports, other names accepted in files)
FIELDS = {
    "proposal_no": ("Proposal No", ["no proposal", "proposal number", "nomor proposal", "proposal id"]),
    "nim": ("NIM", ["nim mahasiswa", "student id", "student number", "nomor induk mahasiswa"]),
    "name": ("Nama Mahasiswa", ["nama", "student name", "name", "nama lengkap"]),
    "program": ("Major", ["prodi", "program studi", "study program", "jurusan", "program"]),
    "faculty": ("Faculty", ["fakultas", "school"]),
    "competition": ("Competition Name", ["nama lomba", "nama kompetisi", "competition", "event name"]),
    "organizer": ("Competition Organizer", ["organizer", "penyelenggara", "organiser"]),
    "link": ("Competition Link", ["link lomba", "link kompetisi", "competition url"]),
    "start_date": ("Start Date", ["tanggal mulai", "start"]),
    "end_date": ("End Date", ["tanggal selesai", "tanggal berakhir", "end"]),
    "periode": ("Periode", ["period", "semester"]),
    "scope": ("Scope", ["tingkat", "level", "skala"]),
    "participant": ("Participant", ["jenis peserta", "participant type"]),
    "represent": ("Represent", ["representing", "mewakili"]),
    "category": ("Category", ["kategori"]),
    "form": ("Bentuk", ["bentuk lomba", "format", "mode"]),
    "field": ("Cabang", ["cabang lomba", "bidang", "bidang lomba"]),
    "simkatmawa": ("Kategori Simkatmawa", ["simkatmawa", "simkatmawa category"]),
    "supervisor1": ("Supervisor 1", ["supervisor", "pembimbing", "pembimbing 1", "dosen pembimbing", "dosen pembimbing 1"]),
    "supervisor2": ("Supervisor 2", ["pembimbing 2", "dosen pembimbing 2"]),
    "status": ("Status", ["prestasi", "achievement", "rank", "peringkat", "hasil"]),
    "credit": ("Credit Point", ["credit", "credit points", "poin", "point"]),
    "certificate": ("Certificate", ["sertifikat", "certificate link"]),
    "assignment": ("Assignment Letter", ["surat tugas", "assignment"]),
    "documentation": ("Documentation", ["dokumentasi", "foto"]),
}
LABELS = {field: label for field, (label, _) in FIELDS.items()}
ENTRY_FIELDS = ("name", "program", "faculty")
PROPOSAL_FIELDS = tuple(f for f in FIELDS if f not in ENTRY_FIELDS + ("proposal_no", "nim"))


def norm_header(text):
    text = re.sub(r"[^a-z0-9]+", " ", str(text).lower())
    return re.sub(r"\s+", " ", text).strip()


BUILTIN = {}
for _field, (_label, _others) in FIELDS.items():
    for _name in [_label, *_others]:
        BUILTIN[norm_header(_name)] = _field


def load_mapping():
    """Built-in names plus what the superadmin has decided."""
    from .models import ColumnMapping

    return BUILTIN | {m.header: m.field for m in ColumnMapping.objects.all()}


def map_columns(columns, mapping):
    """Return {column name: field}. The first column wins if two claim one field."""
    result, taken = {}, set()
    for column in columns:
        field = mapping.get(norm_header(column), "")
        if field and field not in taken:
            result[column] = field
            taken.add(field)
    return result
