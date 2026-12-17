"""Receipts for the incentive: bank accounts, transfers and signatures. Superadmin only."""

import datetime as dt
import re
from dataclasses import replace

from django import forms
from django.contrib import messages
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from accounts.middleware import superadmin_required
from accounts.models import audit
from analytics.filters import FilterBar, year_label
from analytics.incentive import lines, winners
from analytics.models import BankAccount, Payout, ReceiptSettings, ReceiptSigners, SemesterDates
from results.access import load_rows, team_sizes

from .views import download
from .workbook import receipt_workbook

SEMESTERS = [("odd", "Gasal"), ("even", "Genap")]
MONTHS = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober", "November", "Desember"]
FIELDS = ("bank", "number", "holder", "whatsapp")


class Sheet:
    """One semester, and one prodi when it is chosen."""

    def __init__(self, request):
        bar = self.bar = FilterBar(request)
        self.program = next((p for p in bar.programs if p.pk == bar.filters.program), None)
        self.year = bar.filters.year or (bar.years[0] if bar.years else None)
        self.semester = request.GET.get("semester")
        if not self.year:
            self.wins = []
            return
        if self.semester not in dict(SEMESTERS):
            # The semester that last had results.
            started = bar.coverage.as_of > SemesterDates.for_year(self.year).odd_end
            self.semester = "even" if started else "odd"
        whole = replace(bar.filters.all_time(), year=self.year, start=dt.date(self.year, 8, 1), end=dt.date(self.year + 1, 7, 31),
                        rank="", scope="", field="", form="", represent="", category="", periode="")  # fmt: skip
        rows = load_rows(request.viewer, whole)
        found = winners(rows, team_sizes({r.proposal_no for r in rows if r.win}))
        self.wins = [w for w in found if w.semester == self.semester]

    @property
    def name(self):
        return f"Semester {dict(SEMESTERS)[self.semester]} {self.year}/{self.year + 1}"

    def query(self, program=None):
        return f"?year={self.year}&semester={self.semester}" + (f"&unit=p-{program.pk}" if program else "")

    def orphans(self, shown):
        """Transfers made for a win that the results no longer show."""
        keys = {x.key for x in shown}
        sent = Payout.objects.filter(program=self.program.code, year=self.year, semester=self.semester)
        return [p for p in sent if f"{p.proposal_no}|{p.nim}" not in keys]


def clean_account(typed):
    """Tidy what people paste ("'0857 9122", "+62 812-...") and say what is wrong."""
    value = {k: " ".join(typed.get(k, "").replace("\x00", "").split()).lstrip("'") for k in FIELDS}
    value["number"] = re.sub(r"[\s.\-]", "", value["number"])
    value["whatsapp"] = re.sub(r"[\s.\-()]", "", value["whatsapp"])
    wrong = []
    if value["number"] and not re.fullmatch(r"[0-9]{5,30}", value["number"]):
        wrong.append("the account number may only have digits (5 or more)")
    if value["whatsapp"] and not re.fullmatch(r"\+?[0-9]{8,15}", value["whatsapp"]):
        wrong.append("the WA number must have 8 to 15 digits")
    if len(value["bank"]) > 60 or len(value["holder"]) > 200:
        wrong.append("the bank or holder name is too long")
    return value, wrong


class SignerForm(forms.ModelForm):
    class Meta:
        model = ReceiptSigners
        fields = ["maker_name", "maker_title", "head_name", "head_title"]


class SharedForm(forms.ModelForm):
    class Meta:
        model = ReceiptSettings
        fields = ["affairs_name", "affairs_title", "city"]


def _rows(shown, typed=None):
    """Lines with the account of the student. It is typed once, at the first line of that student."""
    accounts = {a.nim: a for a in BankAccount.objects.filter(nim__in={x.member.nim for x in shown})}
    first, rows = {}, []
    for number, x in enumerate(shown, start=1):
        nim = x.member.nim
        saved = accounts.get(nim)
        value = (typed or {}).get(nim) or {k: getattr(saved, k, "") for k in FIELDS}
        rows.append({"no": number, "line": x, "account": value, "same_as": first.get(nim)})
        first.setdefault(nim, number)
    return rows


def _save_lines(request, sheet, shown):
    """Returns (typed values, problems). Saves nothing when something is wrong."""
    sent = set(request.POST.getlist("line"))  # lines that were on the screen
    ticked = set(request.POST.getlist("paid"))
    shown = [x for x in shown if x.key in sent]
    names = {x.member.nim: x.member.name for x in shown}
    typed, problems = {}, []
    for nim, name in names.items():
        typed[nim], wrong = clean_account({k: request.POST.get(f"{k}-{nim}", "") for k in FIELDS})
        problems += [f"{name}: {w}" for w in wrong]
    try:
        on = dt.date.fromisoformat(request.POST.get("on", ""))
    except ValueError:
        on = timezone.localdate()
        if any(x.key in ticked and not x.payout for x in shown):
            problems.append("Fill in the transfer date")
    if problems:
        return typed, problems
    with transaction.atomic():
        saved = {a.nim: a for a in BankAccount.objects.filter(nim__in=names)}
        changed = 0
        for nim, value in typed.items():
            if value == {k: getattr(saved.get(nim), k, "") for k in FIELDS}:
                continue
            BankAccount.objects.update_or_create(nim=nim, defaults=value)
            changed += 1
        new = [x for x in shown if x.key in ticked and not x.payout]
        undone = [x for x in shown if x.key not in ticked and x.payout]
        for x in new:
            Payout.objects.get_or_create(
                proposal_no=x.win.proposal_no, nim=x.member.nim,
                defaults={"amount": x.amount, "on": on, "program": x.member.program, "year": x.win.year, "semester": x.win.semester},
            )  # fmt: skip
        Payout.objects.filter(pk__in=[x.payout.pk for x in undone]).delete()
        # Never write bank details to the log.
        where = f"{sheet.program.code}, {sheet.name}"
        if changed:
            audit(request.user, "bank accounts", where, f"{changed} changed")
        if new:
            audit(request.user, "mark transferred", where, "; ".join(f"{x.win.proposal_no} {x.member.nim} Rp {x.amount}" for x in new))
        if undone:
            audit(request.user, "undo transferred", where, "; ".join(f"{x.win.proposal_no} {x.member.nim} Rp {x.payout.amount}" for x in undone))
    messages.success(request, f"Saved: {changed} bank accounts, {len(new)} marked as transferred, {len(undone)} unmarked.")
    return typed, []


@superadmin_required
def receipts(request):
    sheet = Sheet(request)
    context = {"sheet": sheet, "bar": sheet.bar, "semesters": SEMESTERS, "years": [(y, year_label(y)) for y in sheet.bar.years]}
    if not sheet.program:
        table = []
        everything = lines(sheet.wins)
        known = set(BankAccount.objects.exclude(number="").values_list("nim", flat=True))
        for p in sheet.bar.programs:
            mine = [x for x in everything if x.member.program == p.code]
            if mine:
                table.append({
                    "program": p, "query": sheet.query(p), "lines": len(mine), "total": sum(x.amount for x in mine),
                    "sent": sum(x.payout.amount for x in mine if x.payout), "open": sum(not x.payout for x in mine),
                    "no_account": len({x.member.nim for x in mine} - known),
                })  # fmt: skip
        return render(request, "reports/receipts.html", {**context, "table": table})

    shown = [x for x in lines(sheet.wins) if x.member.program == sheet.program.code]
    here = reverse("receipts") + sheet.query(sheet.program)
    signers, shared, typed, problems = ReceiptSigners.of(sheet.program), ReceiptSettings.load(), None, []
    part = request.POST.get("part")
    mine = SignerForm(request.POST if part == "signers" else None, instance=signers)
    common = SharedForm(request.POST if part == "signers" else None, instance=shared)
    if request.method == "POST":
        if part == "signers" and mine.is_valid() and common.is_valid():
            mine.save()
            common.save()
            audit(request.user, "receipt signatures", sheet.program.code)
            messages.success(request, f"Signatures of {sheet.program.code} saved.")
            return redirect(here)
        if part == "lines":
            typed, problems = _save_lines(request, sheet, shown)
            if not problems:
                return redirect(here)
    rows = _rows(shown, typed)
    ticked = set(request.POST.getlist("paid")) if problems else {x.key for x in shown if x.payout}
    for r in rows:
        r["ticked"] = r["line"].key in ticked
    return render(
        request, "reports/receipt_edit.html",
        {**context, "rows": rows, "problems": problems, "query": sheet.query(sheet.program), "back": sheet.query(),
         "mine": mine, "common": common, "today": timezone.localdate(), "orphans": sheet.orphans(shown),
         "total": sum(x.amount for x in shown), "sent": sum(x.payout.amount for x in shown if x.payout)},
    )  # fmt: skip


def _document(request):
    sheet = Sheet(request)
    if not sheet.program or not sheet.year:
        raise Http404
    try:
        date = dt.date.fromisoformat(request.GET.get("date", ""))
    except ValueError:
        date = timezone.localdate()
    shown = [x for x in lines(sheet.wins) if x.member.program == sheet.program.code]
    only = request.GET.get("only")
    if only in ("sent", "open"):
        shown = [x for x in shown if bool(x.payout) == (only == "sent")]
    signers, shared = ReceiptSigners.of(sheet.program), ReceiptSettings.load()
    return {
        "sheet": sheet, "rows": _rows(shown), "total": sum(x.amount for x in shown),
        "title": ["TANDA TERIMA DANA APRESIASI", "PEMENANG LOMBA / KOMPETISI", f"PRODI {sheet.program.code}", sheet.name.upper()],
        "place": f"{shared.city}, {date.day} {MONTHS[date.month - 1]} {date.year}",
        "signatures": [("Dibuat oleh,", signers.maker_name, signers.maker_title), ("Disetujui oleh,", signers.head_name, signers.head_title),
                       ("", shared.affairs_name, shared.affairs_title)],
    }  # fmt: skip


@superadmin_required
def receipt_print(request):
    document = _document(request)
    return render(request, "reports/receipt_print.html", {**document, "back": document["sheet"].query(document["sheet"].program)})


@superadmin_required
def receipt_export(request):
    document = _document(request)
    sheet = document["sheet"]
    audit(request.user, "export receipt", f"{sheet.program.code}, {sheet.name}")
    return download(receipt_workbook(document), f"Tanda Terima {sheet.program.code} {sheet.name}")
