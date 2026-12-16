"""Rebuild every clean table from the stored rows. Import, undo and alias changes all end here."""

from collections import Counter, defaultdict

from django.db import connection, transaction

from catalog.models import FACULTY_CODES, NOT_STATED, Faculty, Program, Supervisor
from results.models import Competition, Entry, Proposal, SnapshotEntry, Student

from .merge import Merger, competition_key, proposal_values, rank_of, supervisor_key
from .models import FieldOverride, ImportBatch

LOCK_ID = 727001
SNAPSHOT_FIELDS = ("scope", "represent", "category", "form", "field", "periode")


def academic_year(date):
    """2026 for anything from 1 Aug 2026 to 31 Jul 2027."""
    return date.year if date.month >= 8 else date.year - 1


class _Catalog:
    """Finds or creates prodi and faculties. Existing ones keep their id, so viewer access survives."""

    def __init__(self):
        self.faculties = {f.name.lower(): f for f in Faculty.objects.all()}
        self.programs = {p.code: p for p in Program.objects.select_related("faculty")}

    def faculty(self, name):
        name = name or NOT_STATED
        if name.lower() not in self.faculties:
            self.faculties[name.lower()] = Faculty.objects.create(name=name, code=FACULTY_CODES.get(name.lower(), ""))
        return self.faculties[name.lower()]

    def program(self, code, faculty_name):
        code = code or NOT_STATED
        program = self.programs.get(code)
        if program is None:
            program = Program.objects.create(code=code, faculty=self.faculty(faculty_name))
            self.programs[code] = program
        return program

    def settle_faculties(self, state):
        """A prodi belongs to the faculty that most of its rows in the newest file name.

        Must run before manual corrections: moving one student must not move a whole prodi.
        """
        votes = {}
        for record in state.values():
            code, faculty = record.values.get("program"), record.values.get("faculty")
            if code and faculty:
                votes.setdefault(code, {}).setdefault(record.order, Counter())[faculty] += 1
        for code, by_order in votes.items():
            name = by_order[max(by_order)].most_common(1)[0][0]
            program, faculty = self.program(code, name), self.faculty(name)
            if program.faculty_id != faculty.pk:
                program.faculty = faculty
                program.save(update_fields=["faculty"])


@transaction.atomic
def rebuild():
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [LOCK_ID])

    merger, catalog = Merger(), _Catalog()
    batches = list(ImportBatch.objects.filter(status=ImportBatch.Status.COMMITTED))
    snapshots = []

    def take_snapshot(batch, state):
        if batch.kind != ImportBatch.Kind.FILE:
            return
        year = academic_year(batch.data_as_of)
        for (proposal_no, nim), record in state.items():
            v = record.values
            if not v.get("end_date") or academic_year(v["end_date"]) != year:
                continue
            snapshots.append(
                SnapshotEntry(
                    batch=batch,
                    proposal_no=proposal_no,
                    nim=nim,
                    program=catalog.program(v.get("program"), v.get("faculty")),
                    end_date=v["end_date"],
                    rank=rank_of(v.get("status", "")),
                    **{f: v.get(f) or "" for f in SNAPSHOT_FIELDS},
                )
            )

    state = merger.replay(batches, after_each=take_snapshot)
    catalog.settle_faculties(state)
    moved = merger.apply_overrides(state)
    FieldOverride.objects.bulk_update(moved, ["file_disagrees"])

    SnapshotEntry.objects.all().delete()
    Proposal.objects.all().delete()
    Student.objects.all().delete()
    SnapshotEntry.objects.bulk_create(snapshots, batch_size=2000)

    members = defaultdict(list)
    for (proposal_no, nim), record in state.items():
        members[proposal_no].append((nim, record))

    proposals = {no: proposal_values([r for _, r in group]) for no, group in members.items()}
    supervisors = _supervisors(proposals)
    competitions = _competitions(proposals)

    rows = []
    for no, v in proposals.items():
        status = v.get("status") or ""
        rows.append(
            Proposal(
                proposal_no=no,
                competition=competitions[competition_key(v.get("competition") or NOT_STATED)],
                start_date=v.get("start_date"),
                end_date=v.get("end_date"),
                credit=v.get("credit"),
                rank=rank_of(status),
                status=status,
                supervisor1=supervisors.get(supervisor_key(v.get("supervisor1") or "")),
                supervisor2=supervisors.get(supervisor_key(v.get("supervisor2") or "")),
                **{
                    f: v.get(f) or ""
                    for f in (
                        "organizer", "link", "periode", "scope", "participant", "represent", "category",
                        "form", "field", "simkatmawa", "certificate", "assignment", "documentation",
                    )  # fmt: skip
                },
            )
        )
    saved = {p.proposal_no: p for p in Proposal.objects.bulk_create(rows, batch_size=1000)}

    names = {}
    for (_, nim), record in sorted(state.items(), key=lambda item: item[1].order):
        names[nim] = record.values.get("name") or names.get(nim) or NOT_STATED
    students = {s.nim: s for s in Student.objects.bulk_create([Student(nim=n, name=x) for n, x in names.items()])}

    Entry.objects.bulk_create(
        [
            Entry(
                proposal=saved[no],
                student=students[nim],
                program=catalog.program(record.values.get("program"), record.values.get("faculty")),
                extra=record.extra,
                last_batch_id=record.last_batch,
                missing_in_id=record.missing_in,
            )
            for (no, nim), record in state.items()
        ],
        batch_size=1000,
    )
    Competition.objects.filter(proposals__isnull=True).delete()
    used = {p.supervisor1_id for p in saved.values()} | {p.supervisor2_id for p in saved.values()}
    Supervisor.objects.filter(is_administrative=False).exclude(pk__in=used - {None}).delete()


def _supervisors(proposals):
    """One supervisor per person; the fullest spelling is shown."""
    names = {}
    for v in proposals.values():
        for name in (v.get("supervisor1"), v.get("supervisor2")):
            if name:
                key = supervisor_key(name)
                if len(name) > len(names.get(key, "")):
                    names[key] = name
    Supervisor.objects.bulk_create(
        [Supervisor(key=k, name=n) for k, n in names.items()],
        update_conflicts=True,
        unique_fields=["key"],
        update_fields=["name"],
    )
    return {s.key: s for s in Supervisor.objects.all()}


def _competitions(proposals):
    names = {}
    for v in proposals.values():
        name = v.get("competition") or NOT_STATED
        names.setdefault(competition_key(name), name)
    Competition.objects.bulk_create(
        [Competition(key=k, name=n) for k, n in names.items()],
        update_conflicts=True,
        unique_fields=["key"],
        update_fields=["name"],
    )
    return {c.key: c for c in Competition.objects.all()}
