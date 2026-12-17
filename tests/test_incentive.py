"""Incentive amounts, and competitions that should come back soon."""

import datetime as dt
import tempfile

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from analytics.incentive import per_program, winners
from analytics.models import DEFAULT_AMOUNTS, IncentiveRules, RuleSettings
from analytics.recommend import add_months, event_key, to_prepare
from results.access import Row

from .base import import_file, row, simple, superadmin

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
        return [[e["name"] for e in events] for _, events in to_prepare(rows, self.today, RuleSettings())]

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

    def test_end_of_february(self):
        self.assertEqual(add_months(dt.date(2028, 2, 29), 12), dt.date(2029, 2, 28))
        self.assertEqual(add_months(dt.date(2026, 12, 31), 2), dt.date(2027, 2, 28))
