"""Nobody may see a student outside their prodi or faculty, on any page or in any export."""

import io
import tempfile
import zipfile
from types import SimpleNamespace
from unittest import skipUnless

from allauth.core.exceptions import ImmediateHttpResponse
from allauth.socialaccount.models import SocialAccount, SocialLogin
from django.contrib.auth.models import AnonymousUser
from django.contrib.messages.storage.fallback import FallbackStorage
from django.contrib.sessions.backends.db import SessionStore
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse
from openpyxl import load_workbook

from accounts.adapter import AllowlistAdapter
from accounts.models import Scope, User
from accounts.views import UserForm, make_login_token
from catalog.models import Faculty, Program
from imports.models import ImportBatch
from imports.services import ImportProblem, stage_file
from results.models import Entry, Proposal, Student

from .base import HAVE_REAL_FILES, REAL_FILES, import_file, real, row, simple, superadmin

BACKEND = "allauth.account.auth_backends.AuthenticationBackend"
PAGES = ["overview", "prodi", "competitions", "students", "supervisors", "simkatmawa", "incentive", "forecast", "recommendations", "data", "report"]
EXPORTS = ["data_export", "raker_export", "incentive_export"]
ADMIN_PAGES = ["import_list", "mappings", "user_list", "user_new", "settings", "audit_log", "record_new", "receipts"]


def viewer(email, program=None, faculty=None):
    user = User.objects.create_user(email)
    Scope.objects.create(
        user=user,
        program=Program.objects.get(code=program) if program else None,
        faculty=Faculty.objects.get(name=faculty) if faculty else None,
    )
    return user


def sheet_text(content):
    book = load_workbook(io.BytesIO(content))
    return "\n".join(str(v) for ws in book for r in ws.iter_rows(values_only=True) for v in r if v is not None)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
@skipUnless(HAVE_REAL_FILES, "example files not present")
class NoLeakTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        for name in REAL_FILES:
            import_file(real(name))

    def crawl(self, user):
        """Everything a viewer can open, including all pages of every list."""
        self.client.force_login(user, BACKEND)
        for name in PAGES:
            for query in ("", "?year=all", "?year=2025&span=mid", "?year=2025&unit=p-1", "?year=all&q=a"):
                number = 1
                while True:
                    url = reverse(name) + query + (f"{'&' if query else '?'}page={number}" if number > 1 else "")
                    response = self.client.get(url)
                    self.assertEqual(response.status_code, 200, url)
                    text = response.content.decode()
                    yield url, text
                    if f"page={number + 1}" not in text:
                        break
                    number += 1
        for name in EXPORTS:
            response = self.client.get(reverse(name) + "?year=all")
            self.assertEqual(response.status_code, 200)
            yield name, sheet_text(response.content)

    def check(self, user, allowed):
        inside = set(allowed.values_list("student__nim", flat=True))
        outside = list(Student.objects.exclude(nim__in=inside))
        inside_names = set(Student.objects.filter(nim__in=inside).values_list("name", flat=True))
        outside_names = {s.name for s in outside if len(s.name) > 8 and not any(s.name in n for n in inside_names)}
        staff = "\n".join(str(p.supervisor1) + str(p.supervisor2) for p in Proposal.objects.all())
        outside_names = {n for n in outside_names if n not in staff}
        self.assertGreater(len(outside), 500)
        seen = ""
        for url, text in self.crawl(user):
            for s in outside:
                self.assertNotIn(s.nim, text, f"{s.nim} leaked on {url}")
            for name in outside_names:
                self.assertNotIn(name, text, f"a name leaked on {url}")
            seen += text
        self.assertTrue(all(nim in seen for nim in inside), "a viewer must see all of their own students")

    def test_prodi_viewer(self):
        self.check(viewer("psy@example.test", program="PSY"), Entry.objects.filter(program__code="PSY"))

    def test_faculty_viewer(self):
        name = "Fakultas Teknologi Informasi"
        self.check(viewer("sift@example.test", faculty=name), Entry.objects.filter(program__faculty__name=name))

    def test_records_and_students_outside_scope_are_not_found(self):
        self.client.force_login(viewer("psy@example.test", program="PSY"), BACKEND)
        other = Proposal.objects.exclude(entries__program__code="PSY").first()
        self.assertEqual(self.client.get(reverse("record", args=[other.proposal_no])).status_code, 404)
        stranger = Student.objects.exclude(entries__program__code="PSY").first()
        self.assertEqual(self.client.get(reverse("student", args=[stranger.nim])).status_code, 404)

    def test_mixed_team_hides_the_other_students(self):
        self.client.force_login(viewer("psy@example.test", program="PSY"), BACKEND)
        mixed = Proposal.objects.filter(entries__program__code="PSY").filter(entries__program__code="IBM-RC").first()
        text = self.client.get(reverse("record", args=[mixed.proposal_no])).content.decode()
        for e in mixed.entries.all():
            (self.assertIn if e.program.code == "PSY" else self.assertNotIn)(e.student.nim, text)
        self.assertIn("from other prodi", text)

    def test_other_prodi_are_not_named_for_a_prodi_viewer(self):
        self.client.force_login(viewer("psy@example.test", program="PSY"), BACKEND)
        for name in PAGES:
            text = self.client.get(reverse(name)).content.decode()
            for code in ("IBM-RC", "IBM-IC", "HTEB"):
                self.assertNotIn(f">{code}<", text, name)

    def test_headline_numbers(self):
        self.client.force_login(superadmin(), BACKEND)
        page = self.client.get(reverse("overview"))
        tiles = {t["label"]: (t["value"], t["before"]) for t in page.context["tiles"]}
        self.assertEqual(tiles["Wins"], (65, 76))
        self.assertTrue(page.context["comparison"].same_stage)
        self.assertEqual(page.context["late"], {"known": 76, "final": 126})
        everything = self.client.get(reverse("overview") + "?year=all")
        self.assertEqual((everything.context["now"]["wins"], everything.context["now"]["entries"]), (284, 902))

    def test_forecast(self):
        self.client.force_login(superadmin(), BACKEND)
        f = self.client.get(reverse("forecast")).context["f"]
        self.assertEqual((f.now, f.last_year, str(f.horizon)), (65, 219, "2027-05-31"))
        # 65 * 219 / 76 = 187 is the same idea without months, so the result must be close to it.
        self.assertAlmostEqual(f.expected, 187, delta=8)
        self.assertTrue(f.now < f.low < f.expected < f.high)
        self.assertNotIn("expected", next(p for p in f.prodi if p["code"] == "ARS"))  # no wins yet: no projection
        small = self.client.get(reverse("forecast") + "?field=Agama")
        self.assertIsNone(small.context["f"])

    def test_batches_come_from_the_nim(self):
        self.client.force_login(superadmin(), BACKEND)
        batches = dict(self.client.get(reverse("prodi") + "?year=all").context["batches"])
        self.assertEqual(sum(b["students"] for b in batches.values()), 1022)
        self.assertEqual(batches["2023"]["students"], Student.objects.filter(nim__regex="^.{6}23").count())

    def test_recommendation_counts(self):
        self.client.force_login(superadmin(), BACKEND)
        page = self.client.get(reverse("recommendations")).context
        self.assertEqual((len(page["strong"]), len(page["coach"])), (94, 14))
        # The 2026/27 odd semester is still running, so nobody is judged on it.
        self.assertEqual(str(page["running"]), "odd semester 2026/27")
        self.assertEqual(str(page["finished"]), "even semester 2025/26")
        self.assertFalse(any("went from" in r for a in page["attention"] for r in a["reasons"]))
        self.assertIn(135, [e["entries"] for e in page["low_events"]])

    def test_incentive_adds_up(self):
        self.client.force_login(superadmin(), BACKEND)
        page = self.client.get(reverse("incentive") + "?year=all&type=all").context
        self.assertEqual((page["wins"], page["paid"], page["excluded"], page["unpaid"]), (284, 146, 108, 30))  # external, regional
        self.assertEqual(sum(r["total"] for r in page["rules"]), page["total"]["total"])
        self.assertEqual(sum(r["wins"] * r["amount"] for r in page["rules"]), page["total"]["total"])
        years = [self.client.get(reverse("incentive") + f"?year={y}&type=all").context["total"]["total"] for y in (2025, 2026)]
        self.assertEqual(sum(years), page["total"]["total"])
        one = Program.objects.get(code="PSY")
        alone = self.client.get(reverse("incentive") + f"?year=all&type=all&unit=p-{one.pk}").context["total"]["total"]
        self.assertEqual(alone, next(p["total"] for p in page["prodi"] if p["code"] == "PSY"))

    def test_raker_workbook(self):
        self.client.force_login(superadmin(), BACKEND)
        book = load_workbook(io.BytesIO(self.client.get(reverse("raker_export") + "?year=2025").content))
        self.assertEqual(book.sheetnames[:3], ["RECAP", "ALL", "PRESTASI"])
        self.assertEqual((book["ALL"].max_row - 1, book["PRESTASI"].max_row - 1), (1146, 445))
        self.assertEqual(book["ALL"].max_column, 25)
        self.assertEqual(sum(book[n].max_row - 1 for n in book.sheetnames[3:]), 445)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class RolesTest(TestCase):
    def setUp(self):
        import_file(simple([row("P1", "0306012410001"), row("P2", "0206012410002", Major="VCD", Faculty="Fakultas Industri Kreatif")]))
        self.viewer = viewer("psy@example.test", program="PSY")

    def test_prodi_is_judged_only_after_the_semester(self):
        def rows(year, wins):
            return [row(f"Y{year}-{i}", "0306012410001", **{"Start Date": f"01-09-{year}", "End Date": f"10-09-{year}",
                    "Status": "Juara 1 Lomba/Kompetisi" if i < wins else "Peserta Lomba/Kompetisi"}) for i in range(5)]  # fmt: skip

        self.client.force_login(superadmin(), BACKEND)
        import_file(simple(rows(2025, 4), name="1 Aug 2025 - 31 Jan 2026.xlsx"))
        import_file(simple(rows(2026, 1), name="1 Aug - 31 Dec 2026.xlsx"))
        self.assertEqual(self.client.get(reverse("recommendations")).context["attention"], [])
        last = row("Z", "0306012410001", **{"End Date": "20-01-2027", "Status": "Peserta Lomba/Kompetisi"})
        import_file(simple([*rows(2026, 1), last], name="1 Aug 2026 - 31 Jan 2027.xlsx"))
        page = self.client.get(reverse("recommendations")).context
        self.assertIsNone(page["running"])
        psy = next(a for a in page["attention"] if a["code"] == "PSY")
        self.assertEqual(psy["reasons"], ["Wins went from 4 to 2"])

    def test_semester_dates_can_be_set(self):
        self.client.force_login(superadmin(), BACKEND)
        import_file(simple([row("Y", "0306012410001")], name="1 Aug 2025 - 31 May 2026.xlsx"))
        url = reverse("settings") + "?year=2025"
        form = {"part": "semesters", "odd_start": "2025-08-01", "odd_end": "2026-01-31", "even_start": "2026-02-01"}
        self.assertEqual(self.client.post(url, {**form, "even_end": "2026-01-01"}).status_code, 200)  # wrong order
        self.assertEqual(self.client.post(url, {**form, "even_end": "2026-07-15"}).status_code, 302)
        page = self.client.get(reverse("recommendations")).context
        self.assertEqual((str(page["finished"]), str(page["incomplete"])), ("odd semester 2025/26", "even semester 2025/26"))
        self.assertEqual([m.month for m in page["missing"]], [6, 7])
        filters = self.client.get(reverse("overview") + "?year=2025&span=even").context["bar"].filters
        self.assertEqual((str(filters.start), str(filters.end)), ("2026-02-01", "2026-07-15"))
        self.assertEqual(self.client.post(url, {"part": "semesters", "reset": "1"}).status_code, 302)
        self.assertEqual(str(self.client.get(reverse("recommendations")).context["finished"]), "even semester 2025/26")

    def test_every_page_needs_a_login(self):
        for name in PAGES + EXPORTS + ADMIN_PAGES:
            response = self.client.get(reverse(name))
            self.assertRedirects(response, f"{reverse('account_login')}?next={reverse(name)}", fetch_redirect_response=False)

    def test_login_page_opens(self):
        self.assertEqual(self.client.get(reverse("account_login")).status_code, 200)

    def test_viewer_cannot_manage(self):
        self.client.force_login(self.viewer, BACKEND)
        for name in ADMIN_PAGES:
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)
        batch = ImportBatch.objects.get().pk
        for url in (reverse("import_detail", args=[batch]), reverse("import_file", args=[batch]), reverse("record_edit", args=["P1"])):
            self.assertEqual(self.client.get(url).status_code, 403, url)
        for url in (reverse("import_commit", args=[batch]), reverse("import_undo", args=[batch]), reverse("column_map"),
                    reverse("alias_delete", args=[1]), reverse("supervisor_toggle"), reverse("override_remove", args=[1]),
                    reverse("user_delete", args=[1]), reverse("view_as", args=[1])):  # fmt: skip
            self.assertEqual(self.client.post(url).status_code, 403, url)
        self.assertEqual(Entry.objects.count(), 2)

    def test_every_admin_page_opens(self):
        self.client.force_login(superadmin(), BACKEND)
        for name in ADMIN_PAGES:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        for name, arg in (("import_detail", ImportBatch.objects.get().pk), ("record_edit", "P1"), ("record", "P1"),
                          ("user_edit", self.viewer.pk), ("import_file", ImportBatch.objects.get().pk)):  # fmt: skip
            self.assertEqual(self.client.get(reverse(name, args=[arg])).status_code, 200, name)

    def test_view_as_applies_the_other_persons_access(self):
        self.client.force_login(superadmin(), BACKEND)
        self.client.post(reverse("view_as", args=[self.viewer.pk]))
        self.assertNotIn("0206012410002", self.client.get(reverse("data")).content.decode())
        self.assertEqual(self.client.get(reverse("user_list")).status_code, 403)
        self.client.post(reverse("stop_view_as"))
        self.assertIn("0206012410002", self.client.get(reverse("data")).content.decode())

    def test_deactivated_user_loses_the_session(self):
        self.client.force_login(self.viewer, BACKEND)
        self.assertEqual(self.client.get(reverse("overview")).status_code, 200)
        User.objects.filter(pk=self.viewer.pk).update(is_active=False)
        self.assertEqual(self.client.get(reverse("overview")).status_code, 302)

    def test_last_superadmin_is_protected(self):
        admin = superadmin()
        form = UserForm({"email": admin.email, "role": "viewer", "is_active": "on", "programs": [Program.objects.first().pk]}, instance=admin)
        self.assertFalse(form.is_valid())

    def test_login_link_works_once(self):
        with override_settings(LOCAL_LOGIN_LINKS=True):
            url = reverse("local_login", args=[make_login_token(self.viewer)])
            self.assertEqual(self.client.get(url).status_code, 302)
            self.client.logout()
            self.assertEqual(self.client.get(url).status_code, 404)
        with override_settings(LOCAL_LOGIN_LINKS=False):
            self.viewer.refresh_from_db()
            self.assertEqual(self.client.get(reverse("local_login", args=[make_login_token(self.viewer)])).status_code, 404)

    def test_no_registration(self):
        response = self.client.post("/accounts/signup/", {"email": "new@example.test"})
        self.assertFalse(User.objects.filter(email="new@example.test").exists())
        self.assertIn(response.status_code, (200, 302, 403, 404))

    def test_manual_result_and_correction(self):
        self.client.force_login(superadmin(), BACKEND)
        form = {"competition": "Debate Cup", "end_date": "01-10-2026", "status": "Juara 2 Lomba/Kompetisi",
                "scope": "External National", "m-TOTAL_FORMS": 8, "m-INITIAL_FORMS": 0, "m-0-nim": "0306012410001"}  # fmt: skip
        response = self.client.post(reverse("record_new"), form)
        self.assertEqual(response.status_code, 302, response.context and response.context.get("error"))
        added = Proposal.objects.get(competition__name="Debate Cup")
        self.assertEqual((added.rank, added.entries.get().program.code), ("2", "PSY"))

        edit = self.client.get(reverse("record_edit", args=["P1"])).context["form"].initial
        self.client.post(reverse("record_edit", args=["P1"]), {**edit, "status": "Juara 3 Lomba/Kompetisi", "name-0306012410001": "New Name"})
        p = Proposal.objects.get(proposal_no="P1")
        self.assertEqual((p.rank, p.entries.get().student.name), ("3", "New Name"))
        bad = self.client.post(reverse("record_edit", args=["P1"]), {**edit, "end_date": "soon"})
        self.assertEqual(bad.status_code, 200)
        self.assertIn("end_date", bad.context["form"].errors)

    def test_formula_text_is_exported_as_text(self):
        import_file(simple([row("P9", "0306012410009", **{"Nama Mahasiswa": "'=1+1", "Competition Name": "'=HYPERLINK(1)"})], name="1 Aug - 30 Dec 2026.xlsx"))
        Student.objects.filter(nim="0306012410009").update(name="=1+1")
        self.client.force_login(superadmin(), BACKEND)
        book = load_workbook(io.BytesIO(self.client.get(reverse("data_export") + "?year=all").content))
        cells = [c for r in book["Data"].iter_rows() for c in r if c.value == "=1+1"]
        self.assertTrue(cells and all(c.data_type == "s" for c in cells))


class GoogleLoginTest(TestCase):
    def attempt(self, email, verified=True, uid="g-1", existing=None, signed_in=None):
        request = RequestFactory().get("/")
        request.session = SessionStore()
        request.user = signed_in or AnonymousUser()
        request._messages = FallbackStorage(request)
        request.resolver_match = SimpleNamespace(url_name="x")
        account = existing or SocialAccount(provider="google", uid=uid)
        account.extra_data = {"email": email, "email_verified": verified, "name": "Someone"}
        login = SocialLogin(user=existing.user if existing else User(email=email), account=account)
        AllowlistAdapter(request).pre_social_login(request, login)
        return login

    def test_listed_email_gets_in(self):
        user = User.objects.create_user("ok@example.test")
        login = self.attempt("OK@example.test")
        self.assertEqual(login.user, user)
        self.assertEqual(SocialAccount.objects.get().user, user)

    def test_others_are_refused_and_not_created(self):
        User.objects.create_user("off@example.test", is_active=False)
        User.objects.create_user("ok@example.test")
        for email, verified in (("stranger@example.test", True), ("off@example.test", True), ("ok@example.test", False), ("", True)):
            with self.assertRaises(ImmediateHttpResponse) as refused:
                self.attempt(email, verified)
            self.assertEqual(refused.exception.response.status_code, 403)
        self.assertEqual((User.objects.count(), SocialAccount.objects.count()), (2, 0))

    def test_google_account_must_match_the_listed_email(self):
        a, b = User.objects.create_user("a@example.test"), User.objects.create_user("b@example.test")
        account = SocialAccount.objects.create(provider="google", uid="g-a", user=a)
        with self.assertRaises(ImmediateHttpResponse):
            self.attempt("b@example.test", existing=account)
        with self.assertRaises(ImmediateHttpResponse):
            self.attempt("b@example.test", uid="g-b", signed_in=a)
        self.assertFalse(b.socialaccount_set.exists())


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class SecurityTest(TestCase):
    ATTACKS = ["' OR 1=1--", "'; DROP TABLE results_entry;--", "<script>alert(1)</script>", '"><img src=x onerror=alert(1)>',
               "\x00", "../../etc/passwd", "9" * 40, "-1", "%", "\u00b2"]  # fmt: skip

    @classmethod
    def setUpTestData(cls):
        bad = {"Nama Mahasiswa": "<script>alert(1)</script>", "Competition Name": '"><img src=x onerror=alert(1)>',
               "Sertifikat": "javascript:alert(1)"}  # fmt: skip
        import_file(simple([row("P1", "0306012410001", **bad), row("P2", "0206012410002", Major="VCD", Faculty="Fakultas Industri Kreatif")]))
        cls.viewer = viewer("psy@example.test", program="PSY")

    def safe(self, response, url):
        self.assertLess(response.status_code, 500, url)
        text = response.content.decode(errors="ignore")
        for bad in ("<script>alert", "<img src=x", 'href="javascript:'):
            self.assertNotIn(bad, text, url)

    def test_attacks_in_the_address_do_nothing(self):
        for user in (self.viewer, superadmin()):
            self.client.force_login(user, BACKEND)
            self.assertEqual(self.client.get(reverse("data")).status_code, 200)  # really signed in
            for name in PAGES + ADMIN_PAGES:
                for key in ("q", "year", "span", "unit", "scope", "field", "rank", "sort", "page"):
                    for attack in self.ATTACKS:
                        self.safe(self.client.get(reverse(name), {key: attack}), (name, key, attack))
            for name in ("student", "record", "record_edit"):
                for attack in self.ATTACKS:
                    self.safe(self.client.get(reverse(name, args=[attack])), (name, attack))
        self.client.post(reverse("supervisor_toggle"), {"supervisor": "abc"})
        self.assertEqual(Entry.objects.count(), 2)

    def test_attacks_stored_in_a_file_are_shown_as_text(self):
        self.client.force_login(superadmin(), BACKEND)
        for name, args in [(n, []) for n in PAGES + ADMIN_PAGES] + [("record", ["P1"]), ("record_edit", ["P1"]), ("student", ["0306012410001"])]:
            response = self.client.get(reverse(name, args=args))
            self.assertEqual(response.status_code, 200, name)
            self.safe(response, name)

    def test_headers(self):
        self.client.force_login(self.viewer, BACKEND)
        response = self.client.get(reverse("data"))
        self.assertIn("no-store", response["Cache-Control"])
        self.assertIn("script-src 'self';", response["Content-Security-Policy"])
        self.assertEqual((response["X-Frame-Options"], response["X-Content-Type-Options"]), ("DENY", "nosniff"))
        self.assertTrue(self.client.cookies["sessionid"]["httponly"])
        self.assertEqual(self.client.cookies["sessionid"]["samesite"], "Lax")

    def test_changes_need_the_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(superadmin(), BACKEND)
        for url in (reverse("user_new"), reverse("account_logout"), reverse("user_delete", args=[self.viewer.pk])):
            self.assertEqual(client.post(url).status_code, 403, url)
        self.assertEqual(client.get(reverse("user_delete", args=[self.viewer.pk])).status_code, 405)

    def test_sign_out_asks_first(self):
        self.client.force_login(self.viewer, BACKEND)
        self.assertContains(self.client.get(reverse("account_logout")), "Sign out?")
        self.assertEqual(self.client.get(reverse("overview")).status_code, 200)
        self.assertContains(self.client.post(reverse("account_logout"), follow=True), "You are signed out.")
        self.assertEqual(self.client.get(reverse("overview")).status_code, 302)

    def two_devices(self):
        other = Client()
        for c in (self.client, other):
            c.force_login(self.viewer, BACKEND)
            self.viewer.refresh_from_db()
        return other

    def test_sign_out_on_all_devices(self):
        other = self.two_devices()
        self.client.post(reverse("account_logout"))
        self.assertEqual(other.get(reverse("overview")).status_code, 200)
        self.client.force_login(self.viewer, BACKEND)
        self.client.post(reverse("account_logout"), {"everywhere": "1"})
        self.assertEqual(other.get(reverse("overview")).status_code, 302)

    def test_new_email_ends_the_old_persons_session(self):
        other = self.two_devices()
        form = UserForm({"email": "new@example.test", "role": "viewer", "is_active": "on",
                         "programs": [Program.objects.get(code="PSY").pk]}, instance=self.viewer)  # fmt: skip
        self.assertTrue(form.is_valid())
        form.save()
        self.assertEqual(other.get(reverse("overview")).status_code, 302)

    def test_session_ends_after_seven_days(self):
        self.client.force_login(self.viewer, BACKEND)
        session = self.client.session
        session["since"] -= 8 * 24 * 3600
        session.save()
        self.assertEqual(self.client.get(reverse("overview")).status_code, 302)

    def test_login_never_sends_people_to_another_site(self):
        for target, kept in (("https://evil.example", False), ("//evil.example", False), ("/data/", True)):
            client = Client()
            response = client.post(reverse("google_login") + "?next=" + target)
            self.assertTrue(response["Location"].startswith("https://accounts.google.com/"))
            self.assertEqual(target in str(dict(client.session.items())), kept, target)

    def test_file_that_unpacks_too_large_is_refused(self):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("xl/workbook.xml", b"0" * (101 * 1024 * 1024))
        self.assertLess(len(out.getvalue()), 1024 * 1024)
        with self.assertRaisesMessage(ImportProblem, "too large"):
            stage_file(SimpleUploadedFile("bomb.xlsx", out.getvalue()), superadmin())
