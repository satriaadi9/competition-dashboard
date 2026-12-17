"""Receipts for the incentive: bank accounts, transfers and signatures. Superadmin only."""

import datetime as dt
import json
import re
from dataclasses import replace

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.middleware import superadmin_required
from accounts.models import audit
from analytics.filters import FilterBar, year_label
from analytics.incentive import lines, winners
from analytics.models import BankAccount, IncentiveSkip, Payout, ReceiptSettings, ReceiptSigners, SemesterDates
from results.access import load_rows, team_sizes, visible_entries

from .accounts_file import HEADERS, LABELS, UnreadableFile, read_accounts
from .views import download
from .workbook import accounts_workbook, receipt_workbook

SEMESTERS = [("odd", "Gasal"), ("even", "Genap")]
# Prodi pay for academic competitions. A win without a category is listed there, so it is never overlooked.
CATEGORIES = [("academic", "Academic"), ("non", "Non-academic"), ("all", "All")]
MONTHS = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober", "November", "Desember"]
FIELDS = ("email", "bank", "number", "holder", "whatsapp")


class Sheet:
    """One semester, and one prodi when it is chosen."""

    def __init__(self, request):
        bar = self.bar = FilterBar(request)
        self.program = next((p for p in bar.programs if p.pk == bar.filters.program), None)
        self.year = bar.filters.year or (bar.years[0] if bar.years else None)
        self.semester = request.GET.get("semester")
        self.category = request.GET.get("type")
        if self.category not in dict(CATEGORIES):
            self.category = "academic"
        self.wins, self.others = [], []
        if not self.year:
            return
        if self.semester not in dict(SEMESTERS):
            # The semester that last had results.
            started = bar.coverage.as_of > SemesterDates.for_year(self.year).odd_end
            self.semester = "even" if started else "odd"
        whole = replace(bar.filters.all_time(), year=self.year, start=dt.date(self.year, 8, 1), end=dt.date(self.year + 1, 7, 31),
                        rank="", scope="", field="", form="", represent="", category="", periode="")  # fmt: skip
        rows = load_rows(request.viewer, whole)
        found = winners(rows, team_sizes({r.proposal_no for r in rows if r.win}))
        for w in found:
            if w.semester == self.semester:
                (self.wins if self.category in ("all", self.category_of(w)) else self.others).append(w)

    @staticmethod
    def category_of(win):
        return "non" if (win.members[0].category or "").strip().lower().startswith("non") else "academic"

    @property
    def label(self):
        """For file names and the log."""
        return self.name + ("" if self.category == "academic" else f", {dict(CATEGORIES)[self.category].lower()}")

    @property
    def hidden(self):
        """Lines of this prodi that the choice of category leaves out of view."""
        return [x for x in _lines(self, self.others) if not x.skipped]

    @property
    def name(self):
        return f"Semester {dict(SEMESTERS)[self.semester]} {self.year}/{self.year + 1}"

    def query(self, program=None):
        return f"?year={self.year}&semester={self.semester}&type={self.category}" + (f"&unit=p-{program.pk}" if program else "")

    def orphans(self, shown):
        """Transfers made for a win that the results no longer show."""
        keys = {x.key for x in [*shown, *_lines(self, self.others)]}
        sent = Payout.objects.filter(program=self.program.code, year=self.year, semester=self.semester)
        return [p for p in sent if f"{p.proposal_no}|{p.nim}" not in keys]


def clean_account(typed):
    """Tidy what people paste ("'0857 9122", "+62 812-...") and say what is wrong."""
    value = {k: " ".join(typed.get(k, "").replace("\x00", "").split()).lstrip("'") for k in FIELDS}
    value["number"] = re.sub(r"[\s.\-]", "", value["number"])
    value["whatsapp"] = re.sub(r"[\s.\-()]", "", value["whatsapp"])
    value["email"] = value["email"].lower()
    wrong = []
    if value["email"]:
        try:
            validate_email(value["email"])
        except ValidationError:
            wrong.append("the email address is not valid")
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
    out = set(request.POST.getlist("skip"))
    shown = [x for x in shown if x.key in sent]
    names = {x.member.nim: x.member.name for x in shown}
    typed, problems = {}, []
    for nim, name in names.items():
        typed[nim], wrong = clean_account({k: request.POST.get(f"{k}-{nim}", "") for k in FIELDS})
        problems += [f"{name}: {w}" for w in wrong]
    problems += [f"{x.member.name}, {x.win.name}: transferred and left out at the same time" for x in shown if x.key in ticked & out]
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
        left = [x for x in shown if x.key in out and not x.skipped]
        back = [x for x in shown if x.key not in out and x.skipped]
        for x in left:
            IncentiveSkip.objects.get_or_create(proposal_no=x.win.proposal_no, nim=x.member.nim)
        for x in back:
            IncentiveSkip.objects.filter(proposal_no=x.win.proposal_no, nim=x.member.nim).delete()
        # Never write bank details to the log.
        where = f"{sheet.program.code}, {sheet.name}"
        if changed:
            audit(request.user, "bank accounts", where, f"{changed} changed")
        if new:
            audit(request.user, "mark transferred", where, "; ".join(f"{x.win.proposal_no} {x.member.nim} Rp {x.amount}" for x in new))
        if undone:
            audit(request.user, "undo transferred", where, "; ".join(f"{x.win.proposal_no} {x.member.nim} Rp {x.payout.amount}" for x in undone))
        for action, some in (("leave out of incentive", left), ("back in incentive", back)):
            if some:
                audit(request.user, action, where, "; ".join(f"{x.win.proposal_no} {x.member.nim}" for x in some))
    parts = [(changed, "accounts changed"), (len(new), "marked as transferred"), (len(undone), "no longer transferred"),
             (len(left), "left out"), (len(back), "back in")]  # fmt: skip
    messages.success(request, "Saved: " + (", ".join(f"{n} {what}" for n, what in parts if n) or "nothing was changed") + ".")
    return typed, []


def _people(shown):
    """[(member, account)] once per student."""
    members = {x.member.nim: x.member for x in shown}
    accounts = {a.nim: a for a in BankAccount.objects.filter(nim__in=members)}
    return [(m, accounts.get(nim)) for nim, m in members.items()]


def _emails(shown):
    """Addresses for copy and paste, per choice of lines, and who has none."""
    result = []
    for label, some in (("Everyone with an incentive", shown), ("Transferred", [x for x in shown if x.payout]),
                        ("Not transferred yet", [x for x in shown if not x.payout])):  # fmt: skip
        people = _people(some)
        if people:
            have = list(dict.fromkeys(a.email for _, a in people if a and a.email))
            result.append({"label": label, "count": len(have), "text": ", ".join(have),
                           "missing": [m.name for m, a in people if not (a and a.email)]})  # fmt: skip
    return result


def _lines(sheet, wins=None):
    found = lines(sheet.wins if wins is None else wins)
    return [x for x in found if x.member.program == sheet.program.code] if sheet.program else found


@superadmin_required
def accounts_template(request):
    """Excel with the students of this semester and what is known, to fill in and upload again."""
    sheet = Sheet(request)
    people = sorted(_people([x for x in _lines(sheet) if not x.skipped]), key=lambda p: (p[0].program, p[0].name))
    rows = [(m.nim, m.name, m.program, *(getattr(a, k, "") for k in FIELDS)) for m, a in people]
    where = f"{sheet.program.code if sheet.program else 'All prodi'}, {sheet.label if sheet.year else ''}"
    audit(request.user, "export bank accounts", where, f"{len(rows)} students")
    return download(accounts_workbook(rows, HEADERS), f"Bank accounts {where}")


def _compare(user, values):
    """Typed or uploaded values against what is saved: changes to show, and problems."""
    students = dict(visible_entries(user).filter(student__nim__in=values).order_by().values_list("student__nim", "student__name"))
    saved = {a.nim: a for a in BankAccount.objects.filter(nim__in=values)}
    changes, problems, same = [], [], 0
    for nim, new in values.items():
        if nim not in students:
            problems.append(f"{nim}: no student with this NIM in the results. It was skipped.")
            continue
        old = {k: getattr(saved.get(nim), k, "") for k in FIELDS}
        value, wrong = clean_account({**old, **new})
        if wrong:
            problems += [f"{nim} {students[nim]}: {w}. It was skipped." for w in wrong]
        elif value == old:
            same += 1
        else:
            cells = [{"label": LABELS[k], "old": old[k], "new": value[k], "changed": old[k] != value[k], "replaced": bool(old[k]) and old[k] != value[k]} for k in FIELDS]
            changes.append({"nim": nim, "name": students[nim], "cells": cells, "value": value})
    return changes, problems, same


@require_POST
@superadmin_required
def accounts_upload(request):
    """First shows what the file would change. Saves only after the second click."""
    sheet = Sheet(request)
    here = reverse("receipts") + (sheet.query(sheet.program) if sheet.year else "")
    if "values" in request.POST:
        try:
            values = json.loads(request.POST["values"])
            values = {str(nim): {k: str(v.get(k, "")) for k in FIELDS} for nim, v in values.items()}
        except (ValueError, AttributeError):
            raise Http404
        changes, problems, _ = _compare(request.viewer, values)
        with transaction.atomic():
            for c in changes:
                BankAccount.objects.update_or_create(nim=c["nim"], defaults=c["value"])
            audit(request.user, "bank accounts from Excel", sheet.name if sheet.year else "", f"{len(changes)} changed")
        messages.success(request, f"{len(changes)} accounts saved.")
        for p in problems:
            messages.error(request, p)
        return redirect(here)
    upload = request.FILES.get("file")
    try:
        if not upload or not upload.name.lower().endswith((".xlsx", ".xlsm")):
            raise UnreadableFile("Choose an .xlsx file.")
        if upload.size > settings.MAX_UPLOAD_MB * 1024 * 1024:
            raise UnreadableFile(f"The file is larger than {settings.MAX_UPLOAD_MB} MB.")
        values, warnings = read_accounts(upload)
    except UnreadableFile as error:
        messages.error(request, str(error))
        return redirect(here)
    changes, problems, same = _compare(request.viewer, values)
    return render(
        request, "reports/accounts_check.html",
        {"sheet": sheet, "changes": changes, "problems": warnings + problems, "same": same, "filename": upload.name, "back": here,
         "labels": [LABELS[k] for k in FIELDS], "values": json.dumps({c["nim"]: c["value"] for c in changes}),
         "query": sheet.query(sheet.program) if sheet.year else ""},
    )  # fmt: skip


@superadmin_required
def receipts(request):
    sheet = Sheet(request)
    hidden = sheet.hidden if sheet.year else []
    context = {"sheet": sheet, "hidden": len(hidden), "hidden_total": sum(x.amount for x in hidden), "bar": sheet.bar, "semesters": SEMESTERS, "categories": CATEGORIES, "years": [(y, year_label(y)) for y in sheet.bar.years]}
    if not sheet.program:
        table = []
        everything = lines(sheet.wins)
        known = set(BankAccount.objects.exclude(number="").values_list("nim", flat=True))
        for p in sheet.bar.programs:
            every = [x for x in everything if x.member.program == p.code]
            mine = [x for x in every if not x.skipped]
            if every:
                table.append({
                    "program": p, "query": sheet.query(p), "lines": len(mine), "skipped": len(every) - len(mine), "total": sum(x.amount for x in mine),
                    "sent": sum(x.payout.amount for x in mine if x.payout), "open": sum(not x.payout for x in mine),
                    "no_account": len({x.member.nim for x in mine} - known),
                })  # fmt: skip
        return render(request, "reports/receipts.html", {**context, "table": table, "query": sheet.query() if sheet.year else "",
                                                         "emails": _emails([x for x in everything if not x.skipped])})

    shown = _lines(sheet)
    given = [x for x in shown if not x.skipped]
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
    out = set(request.POST.getlist("skip")) if problems else {x.key for x in shown if x.skipped}
    for r in rows:
        r["ticked"], r["out"] = r["line"].key in ticked, r["line"].key in out
    return render(
        request, "reports/receipt_edit.html",
        {**context, "rows": rows, "problems": problems, "query": sheet.query(sheet.program), "back": sheet.query(),
         "mine": mine, "common": common, "today": timezone.localdate(), "orphans": sheet.orphans(shown),
         "emails": _emails(given), "skipped": len(shown) - len(given),
         "total": sum(x.amount for x in given), "sent": sum(x.payout.amount for x in shown if x.payout)},
    )  # fmt: skip


def _document(request):
    sheet = Sheet(request)
    if not sheet.program or not sheet.year:
        raise Http404
    try:
        date = dt.date.fromisoformat(request.GET.get("date", ""))
    except ValueError:
        date = timezone.localdate()
    shown = [x for x in _lines(sheet) if not x.skipped]
    only = request.GET.get("only")
    if only in ("sent", "open"):
        shown = [x for x in shown if bool(x.payout) == (only == "sent")]
    signers, shared = ReceiptSigners.of(sheet.program), ReceiptSettings.load()
    return {
        "sheet": sheet, "rows": _rows(shown), "dates": request.GET.get("dates") == "1", "total": sum(x.amount for x in shown),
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
    audit(request.user, "export receipt", f"{sheet.program.code}, {sheet.label}")
    return download(receipt_workbook(document), f"Tanda Terima {sheet.program.code} {sheet.label}")
