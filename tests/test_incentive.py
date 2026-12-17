"""Incentive amounts, and competitions that should come back soon."""

import datetime as dt
import io
import json
import tempfile

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from analytics.incentive import per_program, winners
from accounts.models import AuditLog, User
from accounts.views import UserForm
from analytics.models import DEFAULT_AMOUNTS, BankAccount, IncentiveRules, IncentiveSkip, Payout, ReceiptSettings, ReceiptSigners, RuleSettings
from analytics.recommend import add_months, event_key, to_prepare
from catalog.models import Program
from imports.rebuild import rebuild
from results.access import Row

from .base import HEADERS, import_file, row, simple, superadmin, workbook

BACKEND = "allauth.account.auth_backends.AuthenticationBackend"


def win(no="P1", nim="0306012410001", program="PSY", rank="1", scope="External National", end=dt.date(2026, 10, 1), **extra):
    return Row(no, nim, program, f"Faculty of {program}", end, rank, scope=scope, **{"competition": "Cup", **extra})


class IncentiveTest(TestCase):
    def amount(self, size=1, **changes):
        return winners([win(**changes)], {"P1": size})[0].amount

    def test_default_amounts(self):
        self.assertEqual(self.amount(), 1_500_000)
        self.assertEqual(self.amount(rank="3", scope="External International"), 1_250_000)
        self.assertEqual(self.amount(participant="Team", size=3), 3_000_000)
        self.assertEqual(self.amount(size=3), 3_000_000)  # not stated: more than one student is a team
        self.assertEqual(self.amount(scope="External Regional"), 0)
        self.assertEqual(self.amount(organizer="Puspresnas, Jakarta"), 2_500_000)
        self.assertEqual(self.amount(competition="Belmawa Cup", participant="Team", rank="2"), 3_500_000)
        self.assertEqual(self.amount(organizer="Himapuspresnasional"), 1_500_000)  # whole words only
        self.assertEqual(winners([win(rank="F")], {}), [])

    def test_external_individuals_get_nothing(self):
        self.assertEqual(self.amount(represent="Individu (Eksternal)"), 0)
        self.assertEqual(self.amount(represent="individu (eksternal)", organizer="Belmawa"), 0)
        self.assertEqual(self.amount(represent="UKM"), 1_500_000)
        IncentiveRules.objects.create(year=2026, amounts=DEFAULT_AMOUNTS, excluded=["UKM"])
        self.assertEqual((self.amount(represent="Individu (Eksternal)"), self.amount(represent="UKM")), (1_500_000, 0))

    def test_team_prize_is_shared_between_prodi(self):
        rows = [win(nim="a"), win(nim="b"), win(nim="c", program="VCD")]
        table = {p["code"]: p["total"] for p in per_program(winners(rows, {"P1": 3}))}
        self.assertEqual(table, {"PSY": 2_000_000, "VCD": 1_000_000})
        # A prodi viewer sees only their own student and gets the same part.
        self.assertEqual(winners([win(nim="c", program="VCD")], {"P1": 3})[0].share, 1_000_000)

    def test_semester_follows_the_end_date(self):
        found = [winners([win(end=d)], {})[0].semester for d in (dt.date(2026, 8, 1), dt.date(2027, 1, 31), dt.date(2027, 2, 1), dt.date(2027, 7, 31))]
        self.assertEqual(found, ["odd", "odd", "even", "even"])

    def test_amounts_hold_from_their_year_on(self):
        IncentiveRules.objects.create(year=2026, amounts={**DEFAULT_AMOUNTS, "individual-national-1": 9}, dikti="")
        self.assertEqual([self.amount(end=dt.date(y, 10, 1)) for y in (2025, 2026, 2027)], [1_500_000, 9, 9])


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class IncentivePagesTest(TestCase):
    def setUp(self):
        import_file(simple([row("P1", "0306012410001")]))
        self.client.force_login(superadmin(), BACKEND)

    def test_settings_change_the_page(self):
        url = reverse("settings") + "?year=2026"
        form = {"part": "incentive", "dikti": "Essay Cup", **{f"amount-{k}": str(v) for k, v in DEFAULT_AMOUNTS.items()}}
        self.client.post(url, {**form, "amount-individual-dikti-1": "Rp 2.750.000"})
        self.assertContains(self.client.get(reverse("incentive")), "Rp 2.750.000")
        self.assertContains(self.client.post(url, {**form, "amount-team-national-1": "-5"}, follow=True), "Not saved")
        self.assertEqual(IncentiveRules.objects.get().amount("individual", "dikti", "1"), 2_750_000)
        self.client.post(url, {"part": "incentive", "reset": "1"})
        self.assertContains(self.client.get(reverse("incentive")), "Rp 1.500.000")

    def test_team_filter(self):
        self.assertEqual(self.client.get(reverse("incentive") + "?kind=team").context["wins"], 0)
        self.assertEqual(self.client.get(reverse("incentive") + "?kind=individual").context["wins"], 1)

    def test_reminder_is_shown(self):
        start = add_months(timezone.localdate(), -12) + dt.timedelta(days=10)
        text = f"{start:%d-%m-%Y}"
        import_file(simple([row("P2", "0306012410001", **{"Competition Name": "Yearly Cup", "Start Date": text, "End Date": text})],
                           name="1 Aug 2025 - 31 Jul 2026.xlsx"))  # fmt: skip
        self.assertContains(self.client.get(reverse("recommendations")), "Yearly Cup")
        self.assertContains(self.client.get(reverse("overview")), "expected to start within 1 month")


class PrepareTest(TestCase):
    today = dt.date(2026, 12, 17)

    def names(self, *rows):
        return [[e["name"] for e in events] for _, events, _ in to_prepare(rows, self.today, RuleSettings())]

    def test_month_steps(self):
        rows = [win(str(i), competition=c, start=s) for i, (c, s) in enumerate([
            ("Today", dt.date(2025, 12, 17)), ("Month", dt.date(2026, 1, 17)), ("Two", dt.date(2026, 1, 18)),
            ("Last", dt.date(2026, 2, 17)), ("Later", dt.date(2026, 2, 18)), ("Past", dt.date(2025, 12, 16)),
            ("Older", dt.date(2025, 1, 5))])]  # fmt: skip
        self.assertEqual(self.names(*rows), [["Today", "Month"], ["Two", "Last"]])

    def test_categories_are_one_event_and_a_newer_edition_replaces_it(self):
        self.assertEqual(event_key("Lomba Seni 2026 Kategori Poster"), event_key("LOMBA SENI 2025 - Cabang Lomba Puisi"))
        self.assertEqual(event_key("Olimpiade Vol. 5"), event_key("Olimpiade Vol.6 2027"))
        day = dt.date(2026, 1, 10)
        self.assertEqual(self.names(win("1", competition="Seni Kategori A", start=day), win("2", competition="Seni Kategori B", start=day)), [["Seni"], []])
        self.assertEqual(self.names(win("1", competition="Cup 2026", start=day), win("2", competition="Cup 2027", start=dt.date(2026, 12, 1))), [[], []])

    def test_high_win_rate_only_best_record_first(self):
        day = dt.date(2026, 1, 5)
        results = {"Single": "1", "Triple": "111", "Half": "1P", "Low": "1PP", "None": "PP"}
        rows = [win(f"{c}{i}", competition=c, start=day, rank=r) for c, ranks in results.items() for i, r in enumerate(ranks)]
        _, high, others = to_prepare(rows, self.today, RuleSettings())[0]
        self.assertEqual([e["name"] for e in high], ["Triple", "Single", "Half"])
        self.assertEqual([e["name"] for e in others], ["Low", "None"])
        _, high, _ = to_prepare(rows, self.today, RuleSettings(prepare_rate=0))[0]
        self.assertNotIn("None", [e["name"] for e in high])  # never without a win

    def test_end_of_february(self):
        self.assertEqual(add_months(dt.date(2028, 2, 29), 12), dt.date(2029, 2, 28))
        self.assertEqual(add_months(dt.date(2026, 12, 31), 2), dt.date(2027, 2, 28))


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class BudgetTest(TestCase):
    """Every win is an individual national Juara 1: Rp 1.500.000."""

    VCD = {"Major": "VCD", "Faculty": "Fakultas Industri Kreatif"}

    def wins(self, prefix, number, end, nim="0306012410001", **extra):
        return [row(f"{prefix}{i}", nim, **{"Start Date": end, "End Date": end, **extra}) for i in range(number)]

    def setUp(self):
        self.client.force_login(superadmin(), BACKEND)
        early = self.wins("A", 10, "10-09-2025")
        self.last_year = [*early, *self.wins("L", 5, "11-09-2025"), *self.wins("V", 5, "10-03-2026", "0206012410003", **self.VCD)]
        import_file(simple(early, name="1 Aug - 31 Dec 2025.xlsx"))
        import_file(simple(self.last_year, name="1 Aug 2025 - 31 May 2026.xlsx"))

    def get(self, query=""):
        return self.client.get(reverse("budget") + query)

    def test_one_finished_year_is_repeated(self):
        b = self.get().context["b"]
        self.assertEqual((b.year, b.last, b.current, b.unused), (2026, 2025, None, None))
        self.assertEqual({p["code"]: p["budget"] for p in b.prodi}, {"PSY": 22_500_000, "VCD": 7_500_000})

    def test_running_year_is_completed_first(self):
        import_file(simple(self.wins("N", 20, "10-09-2026"), name="1 Aug - 30 Nov 2026.xlsx"))
        b = self.get().context["b"]
        # 15 wins now known against 10 then; 20 wins this year against 10 at this stage.
        self.assertEqual((b.year, b.last, b.current, b.late, b.level), (2027, 2025, 2026, 1.5, 2))
        prodi = {p["code"]: p for p in b.prodi}
        self.assertEqual((prodi["PSY"]["current"], prodi["PSY"]["expected"]), (45_000_000, 33_750_000))
        self.assertEqual((prodi["VCD"]["current"], prodi["VCD"]["even"], prodi["VCD"]["odd"]), (15_000_000, 11_250_000, 0))
        self.assertEqual(b.total["expected"], 45_000_000)
        self.assertTrue(all(p["low"] < p["expected"] < p["high"] for p in [*b.prodi, b.total]))
        # Reserve, rounded up to Rp 100.000 per prodi.
        b = self.get("?reserve=10").context["b"]
        self.assertEqual([p["budget"] for p in b.prodi], [37_200_000, 12_400_000])
        self.assertEqual(b.total["budget"], 49_600_000)
        for wrong in ("-5", "abc", "²", "99999999"):
            self.assertEqual(self.get(f"?reserve={wrong}").context["reserve"], 0)
        ws = load_workbook(io.BytesIO(self.client.get(reverse("budget_export") + "?reserve=10").content)).active
        self.assertEqual([ws.cell(r, 11).value for r in (2, 3, 4)], [37_200_000, 12_400_000, 49_600_000])

    def test_next_years_amounts_and_category(self):
        IncentiveRules.objects.create(year=2026, amounts={**DEFAULT_AMOUNTS, "individual-national-1": 2_000_000})
        self.assertEqual(self.get().context["b"].total["expected"], 40_000_000)
        self.assertEqual(self.client.get(reverse("incentive") + "?year=2025").context["total"]["total"], 30_000_000)
        self.assertIsNone(self.get("?type=non").context["b"])

    def test_too_few_wins_to_complete_the_running_year(self):
        import_file(simple(self.wins("N", 3, "10-09-2026"), name="1 Aug - 30 Nov 2026.xlsx"))
        b = self.get().context["b"]
        self.assertEqual((b.current, b.unused, b.total["expected"]), (None, 2026, 30_000_000))

    def test_not_for_viewers(self):
        viewer = User.objects.create_user("psy@example.test")
        viewer.scopes.create(program=Program.objects.get(code="PSY"))
        self.client.force_login(viewer, BACKEND)
        for name in ("budget", "budget_export"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403)
        self.assertNotContains(self.client.get(reverse("incentive")), reverse("budget"))

    def test_admin_gets_the_budget_of_own_prodi(self):
        import_file(simple(self.wins("N", 20, "10-09-2026"), name="1 Aug - 30 Nov 2026.xlsx"))
        everything = self.get().context["b"]
        admin = User.objects.create_user("vcd@example.test", role="admin")
        admin.scopes.create(program=Program.objects.get(code="VCD"))
        self.client.force_login(admin, BACKEND)
        page = self.get()
        b = page.context["b"]
        self.assertEqual((b.late, b.level), (everything.late, everything.level))  # measured over all prodi
        self.assertEqual([p for p in everything.prodi if p["code"] == "VCD"], b.prodi)
        self.assertEqual(b.total["budget"], b.prodi[0]["budget"])
        self.assertNotContains(page, "PSY")
        self.assertNotContains(page, reverse("settings"))
        ws = load_workbook(io.BytesIO(self.client.get(reverse("budget_export")).content)).active
        self.assertEqual([c.value for c in ws["A"]], ["Prodi", "VCD", "Total"])



@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class ReceiptTest(TestCase):
    A, B, C = "0306012410001", "0306012410002", "0206012410003"
    LINE = f"T1|{A}"

    def setUp(self):
        vcd = {"Major": "VCD", "Faculty": "Fakultas Industri Kreatif"}
        import_file(simple([row("T1", self.A), row("T1", self.B), row("T1", self.C, **vcd), row("T2", self.A)]))
        self.client.force_login(superadmin(), BACKEND)
        self.psy = Program.objects.get(code="PSY")
        self.query = f"?year=2026&semester=odd&unit=p-{self.psy.pk}"
        self.url = reverse("receipts") + self.query

    def save(self, paid=(), **account):
        typed = {"bank": "BCA", "number": "0011 122-233", "holder": "Parent Name", "whatsapp": "'0800 0001-111", **account}
        return self.client.post(self.url, {
            "part": "lines", "line": [f"T1|{self.A}", f"T1|{self.B}", f"T2|{self.A}"], "paid": list(paid), "on": "2026-12-01",
            **{f"{k}-{self.A}": v for k, v in typed.items()}})  # fmt: skip

    def test_lines_and_shares(self):
        rows = self.client.get(self.url).context["rows"]
        self.assertEqual([(r["line"].key, r["line"].amount, r["same_as"]) for r in rows],
                         [(f"T1|{self.A}", 1_000_000, None), (f"T2|{self.A}", 1_500_000, 1), (f"T1|{self.B}", 1_000_000, None)])  # fmt: skip
        table = self.client.get(reverse("receipts") + "?year=2026&semester=odd").context["table"]
        self.assertEqual({t["program"].code: t["total"] for t in table}, {"PSY": 3_500_000, "VCD": 1_000_000})
        self.assertEqual(self.client.get(reverse("receipts") + "?year=2026&semester=even").context["table"], [])

    def test_accounts_and_transfers_are_kept(self):
        self.assertEqual(self.save([self.LINE]).status_code, 302)
        rebuild()  # an import rebuilds the student tables
        account = BankAccount.objects.get()
        self.assertEqual((account.nim, account.number, account.whatsapp), (self.A, "0011122233", "08000001111"))
        paid = Payout.objects.get()
        self.assertEqual((paid.amount, str(paid.on)), (1_000_000, "2026-12-01"))
        self.assertEqual(self.client.get(reverse("incentive")).context["total"]["sent"], 1_000_000)
        self.save([self.LINE])  # saving again changes nothing
        self.assertEqual(Payout.objects.get().pk, paid.pk)
        self.save([])
        self.assertFalse(Payout.objects.exists())

    def test_bank_details_are_never_in_the_log(self):
        self.save([self.LINE])
        log = " ".join(f"{a.target} {a.detail}" for a in AuditLog.objects.all())
        self.assertIn("1 changed", log)
        for secret in ("0011122233", "Parent Name", "08000001111"):
            self.assertNotIn(secret, log)

    def test_wrong_input_saves_nothing_and_stays_on_screen(self):
        response = self.save([self.LINE], number="12AB5678")
        self.assertContains(response, "may only have digits")
        self.assertContains(response, "12AB5678")
        self.assertFalse(BankAccount.objects.exists() or Payout.objects.exists())

    def test_a_transfer_keeps_its_amount_when_rules_change(self):
        self.save([self.LINE])
        IncentiveRules.objects.create(year=2026, amounts={**DEFAULT_AMOUNTS, "team-national-1": 6_000_000})
        self.assertContains(self.client.get(self.url), "Rp 1.000.000 was sent")
        IncentiveRules.objects.update(amounts={})
        self.assertEqual(len(self.client.get(self.url).context["orphans"]), 1)

    def test_signatures_print_and_excel(self):
        self.save([self.LINE], holder="=1+1")
        self.client.post(self.url, {"part": "signers", "maker_name": "Maker One", "maker_title": "Koordinator", "head_name": "Head Two",
                                    "head_title": "Head", "affairs_name": "Affairs Three", "affairs_title": "Head, SA", "city": "Surabaya"})  # fmt: skip
        page = self.client.get(reverse("receipt_print") + self.query + "&date=2026-03-10")
        for text in ("SEMESTER GASAL 2026/2027", "PRODI PSY", "Surabaya, 10 Maret 2026", "Maker One", "Head Two", "Affairs Three", "0011122233"):
            self.assertContains(page, text)
        ws = load_workbook(io.BytesIO(self.client.get(reverse("receipt_export") + self.query).content)).active
        self.assertEqual([ws.cell(4, c).value for c in (2, 10, 12)], [self.A, 1_000_000, "0011122233"])
        self.assertEqual((ws["M4"].value, ws["M4"].data_type), ("=1+1", "s"))
        counts = [len(self.client.get(reverse("receipt_print") + self.query + f"&only={o}").context["rows"]) for o in ("", "sent", "open")]
        self.assertEqual(counts, [3, 1, 2])
        other = Program.objects.get(code="VCD")
        page = self.client.get(reverse("receipts") + f"?year=2026&semester=odd&unit=p-{other.pk}")
        self.assertNotContains(page, "Maker One")
        self.assertContains(page, "Affairs Three")

    def test_academic_by_default(self):
        self.save([f"T2|{self.A}"])
        import_file(simple([row("T1", self.A, Category="Akademik"), row("T2", self.A, Category="Non Akademik"), row("T3", self.A)],
                           [*HEADERS, "Category"], name="1 Aug - 31 Dec 2026.xlsx"))  # fmt: skip
        for choice, numbers in (("", ["T1", "T3"]), ("&type=academic", ["T1", "T3"]), ("&type=x", ["T1", "T3"]), ("&type=non", ["T2"]),
                                ("&type=all", ["T1", "T2", "T3"])):  # fmt: skip
            for name in ("receipts", "receipt_print"):
                rows = self.client.get(reverse(name) + self.query + choice).context["rows"]
                self.assertEqual(sorted({r["line"].win.proposal_no for r in rows}), numbers, (name, choice))
            ws = load_workbook(io.BytesIO(self.client.get(reverse("receipt_export") + self.query + choice).content)).active
            self.assertEqual(sum(str(ws.cell(r, 2).value or "").isdigit() for r in range(4, 12)), len(rows), choice)
        for choice, total, hidden in (("", 4_500_000, 1), ("&type=non", 1_500_000, 2), ("&type=all", 6_000_000, 0)):
            page = self.client.get(reverse("incentive") + "?year=2026" + choice).context
            self.assertEqual((page["total"]["total"], page["hidden"]), (total, hidden), choice)
        page = self.client.get(self.url)
        self.assertEqual((page.context["hidden"], page.context["orphans"]), (1, []))  # a transfer out of view is not an orphan
        self.save([])  # saving the academic list leaves the other transfer alone
        table = self.client.get(reverse("receipts") + "?year=2026&semester=odd&type=non").context["table"]
        self.assertEqual([(t["program"].code, t["lines"]) for t in table], [("PSY", 1)])

    def test_transfer_dates_are_printed_only_when_asked(self):
        self.save([self.LINE])
        for extra, shown in (("", False), ("&dates=1", True)):
            page = self.client.get(reverse("receipt_print") + self.query + extra).content.decode()
            self.assertEqual(("<th>Transferred</th>" in page, "01-12-2026" in page), (shown, shown))
            ws = load_workbook(io.BytesIO(self.client.get(reverse("receipt_export") + self.query + extra).content)).active
            self.assertEqual((ws["O3"].value, ws["O4"].value), ("Transferred", "01-12-2026") if shown else (None, None))
            self.assertEqual(ws["A1"].alignment.horizontal, "center")
            self.assertIn("A1:O1" if shown else "A1:N1", [str(r) for r in ws.merged_cells.ranges])

    def test_not_for_viewers(self):
        self.save([self.LINE])
        viewer = User.objects.create_user("psy@example.test")
        viewer.scopes.create(program=self.psy)
        self.client.post(reverse("view_as", args=[viewer.pk]))
        for step in ("viewing as", "signed in"):
            for name in ("receipts", "receipt_print", "receipt_export", "accounts_template"):
                self.assertEqual(self.client.get(reverse(name) + self.query).status_code, 403, step)
            self.assertEqual(self.save([]).status_code, 403)
            self.assertEqual(self.client.post(reverse("accounts_upload") + self.query).status_code, 403)
            self.assertNotContains(self.client.get(reverse("incentive")), "0011122233")
            self.client.force_login(viewer, BACKEND)
        self.assertEqual(Payout.objects.count(), 1)

    def test_admin_manages_own_prodi_only(self):
        admin = User.objects.create_user("admin.psy@example.test", role="admin")
        admin.scopes.create(program=self.psy)
        BankAccount.objects.create(nim=self.C, bank="BCA", number="99988877", holder="Other Prodi")
        vcd = Program.objects.get(code="VCD")
        shared = ReceiptSettings.load()
        self.client.force_login(admin, BACKEND)
        self.assertEqual(self.save([self.LINE]).status_code, 302)
        self.assertEqual((Payout.objects.get().nim, AuditLog.objects.filter(action="mark transferred").get().actor), (self.A, admin.email))
        for name in ("receipts", "receipt_print", "receipt_export", "accounts_template", "budget", "incentive"):
            self.assertEqual(self.client.get(reverse(name) + self.query).status_code, 200, name)
        # Another prodi is not shown, not even when asked for, and cannot be changed.
        other = f"?year=2026&semester=odd&unit=p-{vcd.pk}"
        page = self.client.get(reverse("receipts") + other)
        self.assertIsNone(page.context["sheet"].program)
        self.assertEqual([t["program"].code for t in page.context["table"]], ["PSY"])
        self.assertEqual(self.client.get(reverse("receipt_print") + other).status_code, 404)
        self.assertEqual(self.client.get(reverse("receipt_export") + other).status_code, 404)
        self.client.post(self.url, {"part": "lines", "line": [f"T1|{self.C}"], "paid": [f"T1|{self.C}"], "on": "2026-12-01", f"bank-{self.C}": "X"})
        values = json.dumps({self.C: {"bank": "Hacked"}})
        self.client.post(reverse("accounts_upload") + self.query, {"values": values})
        self.assertEqual((BankAccount.objects.get(nim=self.C).bank, Payout.objects.count()), ("BCA", 1))
        template = self.client.get(reverse("accounts_template") + "?year=2026&semester=odd").content
        self.assertNotIn(self.C, str([[c.value for c in r] for r in load_workbook(io.BytesIO(template)).active]))
        # Signatures of the prodi, but not the one shared by every prodi.
        self.client.post(self.url, {"part": "signers", "maker_name": "Maker", "affairs_name": "Changed", "affairs_title": "X", "city": "X"})
        self.assertEqual(ReceiptSigners.objects.get(program=self.psy).maker_name, "Maker")
        self.assertEqual((ReceiptSettings.load().affairs_name, ReceiptSettings.load().city), (shared.affairs_name, shared.city))
        # Nothing else of the superadmin.
        for name in ("settings", "user_list", "user_new", "import_list", "mappings", "audit_log", "record_new"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)
        self.assertEqual(self.client.post(reverse("settings"), {"part": "incentive"}).status_code, 403)
        page = self.client.get(reverse("incentive"))
        self.assertContains(page, reverse("receipts"))
        self.assertNotContains(page, reverse("settings"))

    def test_admin_needs_a_prodi(self):
        data = {"email": "new@example.test", "role": "admin", "is_active": "on"}
        self.assertFalse(UserForm(data).is_valid())
        form = UserForm({**data, "programs": [self.psy.pk]})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.save().scope_labels(), [str(self.psy)])

    # --- leaving out

    def leave_out(self, *keys, paid=()):
        return self.client.post(self.url, {"part": "lines", "line": [f"T1|{self.A}", f"T1|{self.B}", f"T2|{self.A}"],
                                           "skip": list(keys), "paid": list(paid), "on": "2026-12-01"})  # fmt: skip

    def test_left_out_lines_are_gone_everywhere(self):
        BankAccount.objects.create(nim=self.A, email="a@example.test")
        BankAccount.objects.create(nim=self.B, email="b@example.test")
        self.client.post(self.url, {"part": "lines", "line": [f"T1|{self.B}"], "skip": [f"T1|{self.B}"], "on": "2026-12-01",
                                    f"email-{self.B}": "b@example.test"})  # fmt: skip
        rebuild()
        page = self.client.get(self.url).context
        self.assertEqual((page["total"], page["skipped"], page["emails"][0]["text"]), (2_500_000, 1, "a@example.test"))
        self.assertEqual(self.client.get(reverse("incentive")).context["total"]["total"], 3_500_000)  # T1 still 1.000.000 each
        self.assertEqual(len(self.client.get(reverse("receipt_print") + self.query).context["rows"]), 2)
        for name in ("receipt_export", "incentive_export", "accounts_template"):
            book = load_workbook(io.BytesIO(self.client.get(reverse(name) + self.query).content))
            text = " ".join(str(v) for ws in book for r in ws.iter_rows(values_only=True) for v in r if v is not None)
            self.assertNotIn(self.B, text, name)
            self.assertNotIn("b@example.test", text, name)
        self.leave_out()
        self.assertFalse(IncentiveSkip.objects.exists())

    def test_cannot_be_transferred_and_left_out(self):
        self.assertContains(self.leave_out(self.LINE, paid=[self.LINE]), "transferred and left out")
        self.assertFalse(IncentiveSkip.objects.exists() or Payout.objects.exists())

    def test_emails_in_one_cell(self):
        for nim, email in ((self.A, "a@example.test"), (self.B, "b@example.test")):
            BankAccount.objects.create(nim=nim, email=email)
        ws = load_workbook(io.BytesIO(self.client.get(reverse("receipt_export") + self.query).content))["Emails"]
        self.assertEqual(ws["A2"].value, "a@example.test, b@example.test")  # A has two wins but is listed once

    # --- Excel with accounts

    def upload(self, rows, headers=("NIM", "Email", "Bank Name", "Account No.", "Account Holder Name", "Nomor WA"), top=None):
        sheet = workbook(("Any", list(headers), [dict(zip(headers, r)) for r in rows], top), name="accounts.xlsx")
        return self.client.post(reverse("accounts_upload") + self.query, {"file": sheet})

    def confirm(self, page):
        return self.client.post(reverse("accounts_upload") + self.query, {"values": page.context["values"]}, follow=True)

    def test_download_fill_in_and_upload(self):
        BankAccount.objects.create(nim=self.A, number="0011122233", bank="BCA")
        book = load_workbook(io.BytesIO(self.client.get(reverse("accounts_template") + self.query).content))
        ws = book.active
        self.assertEqual([c.value for c in ws["A"]], ["NIM", self.A, self.B])
        self.assertEqual(ws["F2"].value, "0011122233")
        for column, value in zip("DEFGH", ("B@Example.test", "BNI", "0099", "Student B", "0800 0001 112")):
            ws[f"{column}3"] = value
        ws["F3"] = "0099988877"
        out = io.BytesIO()
        book.save(out)
        from django.core.files.uploadedfile import SimpleUploadedFile

        page = self.client.post(reverse("accounts_upload") + self.query, {"file": SimpleUploadedFile("a.xlsx", out.getvalue())})
        self.assertEqual((len(page.context["changes"]), page.context["same"]), (1, 1))
        self.assertFalse(BankAccount.objects.filter(nim=self.B).exists())  # only checked so far
        self.confirm(page)
        b = BankAccount.objects.get(nim=self.B)
        self.assertEqual((b.email, b.number, b.whatsapp), ("b@example.test", "0099988877", "08000001112"))

    def test_upload_never_erases_and_shows_what_it_replaces(self):
        BankAccount.objects.create(nim=self.A, number="0011122233", bank="BCA", holder="Student A")
        page = self.upload([(self.A, None, None, "0011122299", None, None)], top="TANDA TERIMA")
        self.assertContains(page, "<del class=\"muted\">0011122233</del>")
        self.confirm(page)
        a = BankAccount.objects.get()
        self.assertEqual((a.number, a.bank, a.holder), ("0011122299", "BCA", "Student A"))

    def test_upload_reports_what_it_cannot_trust(self):
        page = self.upload([
            (self.A, None, "BCA", "0011122233", None, 8000001111),
            (self.A, None, "BCA", "0011122244", None, None),  # another number for the same student
            (self.B, "not an email", None, None, None, None),
            ("9999999999999", None, "BCA", "12345678", None, None),
        ])  # fmt: skip
        text = " ".join(page.context["problems"])
        for part in ("two different values for Account no.", "email address is not valid", "no student with this NIM"):
            self.assertIn(part, text)
        self.confirm(page)
        a = BankAccount.objects.get()
        self.assertEqual((a.nim, a.number, a.bank, a.whatsapp), (self.A, "", "BCA", "08000001111"))
        self.assertIn("zero in front may be lost", " ".join(self.upload([(self.B, None, None, 11122233, None, None)]).context["problems"]))

    def test_bad_uploads(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        url = reverse("accounts_upload") + self.query
        for data in ({}, {"file": SimpleUploadedFile("a.txt", b"x")}, {"file": SimpleUploadedFile("a.xlsx", b"not a zip")}):
            self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertContains(self.client.post(url, {"file": SimpleUploadedFile("a.xlsx", b"x")}, follow=True), "not a readable")
        self.assertEqual(self.client.post(url, {"values": "[1]"}).status_code, 404)
        self.assertEqual(self.client.get(url).status_code, 405)
