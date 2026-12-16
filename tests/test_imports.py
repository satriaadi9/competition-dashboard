import datetime as dt
import tempfile
from itertools import permutations
from unittest import skipUnless

from django.db.models import Q
from django.test import TestCase, override_settings

from catalog.models import Alias, Program, Supervisor
from imports import services
from imports.merge import clean_periode, clean_status, rank_of, supervisor_key
from imports.models import ColumnMapping, FieldOverride, ImportBatch, SourceRow
from imports.reader import period_from_filename
from imports.rebuild import rebuild
from results.models import WINS, Entry, Proposal, SnapshotEntry, Student

from .base import (END_2026, HAVE_REAL_FILES, HEADERS, MID_2025, MID_2026, REAL_FILES, import_file, real, row, simple,
                   superadmin, workbook)  # fmt: skip

N1, N2, N3 = "0306012410001", "0306012410002", "0106012410003"
media = override_settings(MEDIA_ROOT=tempfile.mkdtemp())


def state():
    """Everything on the dashboard, in a form that can be compared."""
    proposals = Proposal.objects.order_by("proposal_no").values_list(
        "proposal_no", "competition__name", "end_date", "status", "rank", "supervisor1__name", "certificate", "credit"
    )
    entries = Entry.objects.order_by("proposal__proposal_no", "student__nim").values_list(
        "proposal__proposal_no", "student__nim", "student__name", "program__code", "extra"
    )
    return list(proposals), list(entries)


@media
@skipUnless(HAVE_REAL_FILES, "example files not present")
class RealFilesTest(TestCase):
    def check_totals(self):
        wins = Q(proposal__rank__in=WINS)
        self.assertEqual(Entry.objects.count(), 1448)
        self.assertEqual(Proposal.objects.count(), 902)
        self.assertEqual(Proposal.objects.filter(rank__in=WINS).count(), 284)
        self.assertEqual(Entry.objects.filter(wins).count(), 567)
        self.assertEqual(Student.objects.count(), 1022)
        self.assertFalse(Entry.objects.filter(program__code__in=["IBM", "BMI"]).exists())

        def snapshot_wins(name, year):
            return (
                SnapshotEntry.objects.filter(
                    batch__filename=name, rank__in=WINS, end_date__range=(dt.date(year, 8, 1), dt.date(year, 11, 30))
                )
                .values("proposal_no")
                .distinct()
                .count()
            )

        self.assertEqual(snapshot_wins(MID_2025, 2025), 76)
        self.assertEqual(snapshot_wins(END_2026, 2025), 126)
        self.assertEqual(snapshot_wins(MID_2026, 2026), 65)

    def test_every_order_gives_the_same_result(self):
        results = []
        for order in permutations(REAL_FILES):
            ImportBatch.objects.all().delete()
            rebuild()
            for name in order:
                import_file(real(name))
            self.check_totals()
            results.append(state())
        for other in results[1:]:
            self.assertEqual(results[0], other)

    def test_undo_restores_exactly_and_same_file_is_refused(self):
        import_file(real(MID_2025))
        before = state()
        batch = import_file(real(END_2026))
        self.assertNotEqual(before, state())
        with self.assertRaises(services.ImportProblem):
            services.stage_file(real(END_2026), superadmin())
        services.undo(batch, superadmin())
        self.assertEqual(before, state())

    def test_every_cell_and_extra_column_is_kept(self):
        batch = import_file(real(MID_2026))
        entry = Entry.objects.filter(extra__contains={"School Recap": "SBM"}).first()
        self.assertIsNotNone(entry)
        self.assertNotIn("Pengecekan Beasiswa", entry.extra)
        self.assertTrue(any("#REF!" in p["message"] for p in batch.report["problems"]))
        self.assertTrue(SourceRow.objects.filter(cells__has_key="Pengecekan Beasiswa").exists())


@media
class ImportRulesTest(TestCase):
    def test_header_found_on_any_row_with_shuffled_columns(self):
        rows = [row("P1", N1), row("P1", N2)]
        import_file(workbook(("Data", list(reversed(HEADERS)), rows, "Competition | export")))
        self.assertEqual(Entry.objects.count(), 2)
        self.assertEqual(Proposal.objects.get().rank, "1")

    def test_new_column_is_kept_and_can_be_mapped(self):
        headers = [*HEADERS, "Hadiah", "Tempat Lomba"]
        import_file(simple([row("P1", N1, **{"Hadiah": "Rp 5 juta", "Tempat Lomba": "Luring"})], headers))
        self.assertEqual(Entry.objects.get().extra, {"Hadiah": "Rp 5 juta", "Tempat Lomba": "Luring"})
        ColumnMapping.objects.create(header="tempat lomba", field="form")
        rebuild()
        self.assertEqual(Entry.objects.get().extra, {"Hadiah": "Rp 5 juta"})
        self.assertEqual(Proposal.objects.get().form, "Luring")

    def test_renamed_key_column_can_be_mapped_afterwards(self):
        headers = ["Kode Pengajuan" if h == "Proposal No" else h for h in HEADERS]
        batch = import_file(simple([{**row("", N1), "Kode Pengajuan": "P1"}], headers))
        self.assertEqual(Entry.objects.count(), 0)
        self.assertEqual(batch.report["problems"][0]["level"], "error")
        ColumnMapping.objects.create(header="kode pengajuan", field="proposal_no")
        rebuild()
        self.assertEqual(Entry.objects.get().proposal.proposal_no, "P1")

    def test_newest_data_wins_even_when_uploaded_first(self):
        new = simple([row("P1", N1, Status="Juara 1 Lomba/Kompetisi")], name="1 Aug - 30 Nov 2026.xlsx")
        old = simple([row("P1", N1, Status="Peserta Lomba/Kompetisi")], name="1 Aug - 30 Sep 2026.xlsx")
        import_file(new)
        import_file(old)
        self.assertEqual(Proposal.objects.get().rank, "1")

    def test_blank_or_missing_column_never_erases(self):
        import_file(simple([row("P1", N1)], name="1 Aug - 30 Sep 2026.xlsx"))
        short = [h for h in HEADERS if h != "Cabang"]
        import_file(simple([row("P1", N1, Scope=None)], short, name="1 Aug - 30 Nov 2026.xlsx"))
        p = Proposal.objects.get()
        self.assertEqual((p.field, p.scope), ("Seni", "External National"))

    def test_row_without_nim_is_stored_but_not_counted(self):
        batch = import_file(simple([row("P1", N1), {**row("P2", N2), "NIM": None}]))
        self.assertEqual((SourceRow.objects.count(), Entry.objects.count()), (2, 1))
        self.assertEqual(batch.report["problems"][0]["level"], "error")

    def test_number_nim_gets_its_leading_zero_back(self):
        import_file(simple([row("P1", N1, NIM=int(N1))]))
        self.assertEqual(Student.objects.get().nim, N1)

    def test_manual_correction_survives_import_and_is_flagged(self):
        import_file(simple([row("P1", N1)], name="1 Aug - 30 Sep 2026.xlsx"))
        FieldOverride.objects.create(
            proposal_no="P1", field="status", value="Juara 2 Lomba/Kompetisi", import_value="Juara 1 Lomba/Kompetisi"
        )
        rebuild()
        self.assertEqual(Proposal.objects.get().rank, "2")
        self.assertFalse(FieldOverride.objects.get().file_disagrees)
        import_file(simple([row("P1", N1, Status="Juara 3 Lomba/Kompetisi")], name="1 Aug - 30 Nov 2026.xlsx"))
        self.assertEqual(Proposal.objects.get().rank, "2")
        self.assertTrue(FieldOverride.objects.get().file_disagrees)

    def test_record_missing_from_newer_file_is_flagged_not_deleted(self):
        import_file(simple([row("P1", N1), row("P2", N2)], name="1 Aug - 30 Sep 2026.xlsx"))
        later = import_file(simple([row("P1", N1)], name="1 Aug - 30 Nov 2026.xlsx"))
        self.assertEqual(Entry.objects.get(proposal__proposal_no="P2").missing_in, later)
        self.assertIsNone(Entry.objects.get(proposal__proposal_no="P1").missing_in)

    def test_alias_merges_prodi(self):
        import_file(simple([row("P1", N3, Major="IBM", Faculty="Fakultas Bisnis dan Manajemen")]))
        self.assertEqual(Entry.objects.get().program.code, "IBM-RC")
        Alias.objects.filter(source="IBM").delete()
        rebuild()
        self.assertEqual(Entry.objects.get().program.code, "IBM")
        self.assertTrue(Program.objects.filter(code="IBM-RC").exists())  # kept, viewers may point to it

    def test_moving_a_student_does_not_move_the_prodi(self):
        import_file(simple([row("P1", N1), row("P2", "0206012410002", Major="VCD", Faculty="Fakultas Industri Kreatif")]))
        FieldOverride.objects.create(proposal_no="P1", nim=N1, field="program", value="VCD", import_value="PSY")
        rebuild()
        self.assertEqual(Entry.objects.get(student__nim=N1).program.code, "VCD")
        self.assertEqual(Program.objects.get(code="VCD").faculty.name, "Fakultas Industri Kreatif")

    def test_supervisor_titles_are_one_person(self):
        import_file(simple([row("P1", N1)]))
        self.assertEqual(Supervisor.objects.count(), 1)
        self.assertEqual(supervisor_key("Dr. Tri Noviyanto P. Utomo S.T., M.A."), supervisor_key("Tri Noviyanto P. Utomo"))
        self.assertEqual(supervisor_key("Dr. Budi Santoso S.E., M.M., CPS®, CPM"), supervisor_key("Budi Santoso S.E., S.S.I."))

    def test_unreadable_file(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        with self.assertRaises(services.ImportProblem):
            services.stage_file(SimpleUploadedFile("x.xlsx", b"not excel"), superadmin())


class CleaningTest(TestCase):
    def test_period_from_filename(self):
        d = dt.date
        self.assertEqual(period_from_filename(MID_2025), (d(2025, 8, 1), d(2025, 12, 31)))
        self.assertEqual(period_from_filename(END_2026), (d(2025, 8, 1), d(2026, 5, 31)))
        self.assertEqual(period_from_filename(MID_2026), (d(2026, 8, 1), d(2026, 11, 30)))
        self.assertEqual(period_from_filename("1 Nov - 31 Jan 2027.xlsx"), (d(2026, 11, 1), d(2027, 1, 31)))
        self.assertEqual(period_from_filename("export.xlsx"), (None, None))

    def test_rank_and_periode(self):
        self.assertEqual(clean_status("Juara I Lomba/Kompetisi"), "Juara 1 Lomba/Kompetisi")
        self.assertEqual([rank_of(s) for s in ("Juara III", "Finalis Lomba", "Peserta", "Juara Harapan 1", "")], list("3FPOO"))
        self.assertEqual(clean_periode("2025-2 (Even)"), "2025-2026 Even")
        self.assertEqual(clean_periode("2025-2026 Odd"), "2025-2026 Odd")
