import difflib

from django import forms
from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.middleware import superadmin_required
from accounts.models import audit
from analytics.filters import Coverage, year_label
from analytics.incentive import KINDS, LEVELS
from analytics.models import DEFAULT_AMOUNTS, IncentiveRules, RuleSettings, SemesterDates
from imports.mapping import LABELS
from imports.models import ColumnMapping
from imports.rebuild import rebuild
from results.access import visible_entries

from .models import ActiveStudents, Alias, Program, Supervisor


class AliasForm(forms.ModelForm):
    class Meta:
        model = Alias
        fields = ["kind", "source", "target"]

    def clean(self):
        data = super().clean()
        if data.get("source") and data.get("source", "").lower() == data.get("target", "").lower():
            raise forms.ValidationError("Both sides are the same.")
        return data


def similar_supervisors():
    """Names that differ by a letter or two, for the superadmin to judge. Nothing is merged by itself."""
    people = list(Supervisor.objects.all())
    found = []
    for i, a in enumerate(people):
        for b in people[i + 1 :]:
            if abs(len(a.key) - len(b.key)) <= 3 and difflib.SequenceMatcher(None, a.key, b.key).ratio() >= 0.92:
                found.append((a, b))
    return found


@superadmin_required
def mappings(request):
    form = AliasForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            alias = form.save()
            rebuild()
            audit(request.user, "add alias", alias.source, f"counts as {alias.target}")
        messages.success(request, f"“{alias.source}” now counts as “{alias.target}”.")
        return redirect("mappings")
    columns = list(ColumnMapping.objects.all())
    for c in columns:
        c.label = LABELS.get(c.field, "Extra column")
    return render(
        request, "catalog/mappings.html",
        {"form": form, "aliases": Alias.objects.all(), "columns": columns, "similar": similar_supervisors(),
         "supervisors": Supervisor.objects.all()},
    )  # fmt: skip


@require_POST
@superadmin_required
def alias_delete(request, pk):
    alias = get_object_or_404(Alias, pk=pk)
    with transaction.atomic():
        alias.delete()
        rebuild()
        audit(request.user, "remove alias", alias.source)
    messages.success(request, f"“{alias.source}” is no longer an alias.")
    return redirect("mappings")


@require_POST
@superadmin_required
def column_delete(request, pk):
    column = get_object_or_404(ColumnMapping, pk=pk)
    with transaction.atomic():
        column.delete()
        rebuild()
        audit(request.user, "remove column mapping", column.header)
    return redirect("mappings")


@require_POST
@superadmin_required
def supervisor_toggle(request):
    supervisor = get_object_or_404(Supervisor, pk=number if (number := request.POST.get("supervisor", "")).isdecimal() else 0)
    supervisor.is_administrative = not supervisor.is_administrative
    supervisor.save(update_fields=["is_administrative"])
    audit(request.user, "administrative supervisor", supervisor.name, "on" if supervisor.is_administrative else "off")
    return redirect("mappings")


class RuleForm(forms.ModelForm):
    class Meta:
        model = RuleSettings
        exclude = []


class SemesterForm(forms.ModelForm):
    class Meta:
        model = SemesterDates
        fields = ["odd_start", "odd_end", "even_start", "even_end"]
        widgets = {f: forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d") for f in fields}


def read_amounts(post):
    """Typed rupiah per key; 'Rp 1.500.000' and '1500000' are the same. Returns (amounts, labels that are wrong)."""
    amounts, wrong = {}, []
    for key in DEFAULT_AMOUNTS:
        typed = post.get(f"amount-{key}", "").strip().lower().removeprefix("rp").replace(".", "").replace(",", "").replace(" ", "")
        if typed == "":
            typed = "0"
        if typed.isascii() and typed.isdecimal() and len(typed) <= 10:
            amounts[key] = int(typed)
        else:
            wrong.append("Juara {2}, {0}, {1}".format(*key.split("-")))
    return amounts, wrong


@superadmin_required
def settings_page(request):
    years = Coverage().years()
    chosen = request.GET.get("year", "")
    year = int(chosen) if chosen.isdecimal() and int(chosen) in years else next(iter(years), None)
    programs = list(Program.objects.select_related("faculty"))
    form = RuleForm(request.POST if request.POST.get("part") == "rules" else None, instance=RuleSettings.load())
    part = request.POST.get("part")
    dates = SemesterForm(request.POST if part == "semesters" else None, instance=SemesterDates.for_year(year)) if year else None
    if request.method == "POST":
        if part == "incentive" and year:
            if "reset" in request.POST:
                IncentiveRules.objects.filter(year=year).delete()
                wrong = []
            else:
                amounts, wrong = read_amounts(request.POST)
                if not wrong:
                    dikti = request.POST.get("dikti", "").strip()[:5000]
                    IncentiveRules.objects.update_or_create(year=year, defaults={"amounts": amounts, "dikti": dikti, "excluded": request.POST.getlist("excluded")[:50]})
            if wrong:
                messages.error(request, f"Not saved. Type a whole amount in rupiah for: {'; '.join(wrong)}.")
            else:
                audit(request.user, "incentive amounts", year_label(year), "reset" if "reset" in request.POST else str(amounts))
                messages.success(request, f"Incentive amounts for {year_label(year)} saved.")
            return redirect(f"{request.path}?year={year}#incentive")
        if part == "semesters" and year:
            if "reset" in request.POST:
                SemesterDates.objects.filter(year=year).delete()
            elif dates.is_valid():
                dates.save()
            if "reset" in request.POST or dates.is_valid():
                now = SemesterDates.for_year(year)
                audit(request.user, "semester dates", year_label(year),
                      f"odd {now.odd_start} to {now.odd_end}, even {now.even_start} to {now.even_end}")  # fmt: skip
                messages.success(request, f"Semester dates for {year_label(year)} saved.")
                return redirect(f"{request.path}?year={year}")
        if request.POST.get("part") == "rules" and form.is_valid():
            form.save()
            audit(request.user, "change rules")
            messages.success(request, "Rules saved.")
            return redirect("settings")
        if request.POST.get("part") == "students" and year:
            for p in programs:
                typed = request.POST.get(f"count-{p.pk}", "").strip()
                if typed.isdecimal() and int(typed) > 0:
                    ActiveStudents.objects.update_or_create(program=p, year=year, defaults={"count": int(typed)})
                else:
                    ActiveStudents.objects.filter(program=p, year=year).delete()
            audit(request.user, "active students", year_label(year))
            messages.success(request, f"Active students for {year_label(year)} saved.")
            return redirect(f"{request.path}?year={year}")
    incentive = IncentiveRules.for_year(year) if year else None
    used = visible_entries(request.viewer).order_by().values_list("proposal__represent", flat=True).distinct()
    represents = [(v, v in incentive.excluded) for v in sorted({v for v in used if v} | set(incentive.excluded))] if incentive else []
    grids = incentive and [
        (label, [(f"Juara {r}", [(f"{kind}-{level}-{r}", incentive.amount(kind, level, r), name) for level, name in LEVELS]) for r in "123"])
        for kind, label in KINDS
    ]
    counts = dict(ActiveStudents.objects.filter(year=year or 0).values_list("program", "count"))
    for p in programs:
        p.count = counts.get(p.pk, "")
    return render(
        request, "catalog/settings.html",
        {"form": form, "dates": dates, "programs": programs, "year": year,
         "incentive": incentive, "grids": grids, "represents": represents, "levels": [name for _, name in LEVELS], "years": [(y, year_label(y)) for y in years]},
    )  # fmt: skip
