from django import forms
from django.contrib import messages
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.middleware import superadmin_required
from accounts.models import audit
from catalog.models import Program
from imports import services
from imports.mapping import LABELS, PROPOSAL_FIELDS
from imports.merge import Merger, as_text, clean_value, is_blank, proposal_values
from imports.models import FieldOverride, ImportBatch, SourceRow
from imports.rebuild import rebuild

from .access import team_sizes, visible_entries
from .models import Proposal, Student

LONG = ("link", "certificate", "assignment", "documentation", "competition", "organizer")


def record(request, proposal_no):
    entries = list(visible_entries(request.viewer).filter(proposal__proposal_no=proposal_no).order_by("student__name"))
    if not entries:
        raise Http404
    proposal = entries[0].proposal
    sources = overrides = None
    if request.viewer.is_superadmin:
        overrides = FieldOverride.objects.filter(
            Q(proposal_no=proposal_no) | Q(proposal_no="", nim__in=[e.student.nim for e in entries])
        ).select_related("by")
        for o in overrides:
            o.label = LABELS[o.field]
        key = {"cells__contains": {"Proposal No": proposal_no}}
        sources = SourceRow.objects.filter(**key).select_related("sheet__batch").order_by("-sheet__batch__data_as_of")[:60]
    return render(
        request, "results/record.html",
        {"proposal": proposal, "entries": entries, "sources": sources, "overrides": overrides,
         "hidden": team_sizes([proposal_no]).get(proposal_no, 0) - len(entries)},
    )  # fmt: skip


def check(name, value):
    """Validate one typed value with the same cleaning the import uses."""
    if is_blank(value):
        return
    _, problem = clean_value(name, value, Merger().aliases)
    if problem:
        raise forms.ValidationError(problem + ("" if name == "credit" else ". Use DD-MM-YYYY."))


class ProposalForm(forms.Form):
    def __init__(self, *args, required=(), choices=None, **kwargs):
        super().__init__(*args, **kwargs)
        for name in PROPOSAL_FIELDS:
            attrs = {"class": "wide"} if name in LONG else {}
            if choices and choices.get(name):
                attrs["list"] = f"list-{name}"
            hint = "DD-MM-YYYY" if name.endswith("_date") else ""
            self.fields[name] = forms.CharField(
                label=LABELS[name], required=name in required, help_text=hint, max_length=2000,
                widget=forms.TextInput(attrs=attrs),
            )  # fmt: skip

    def clean(self):
        data = super().clean()
        for name in ("start_date", "end_date", "credit"):
            try:
                check(name, data.get(name))
            except forms.ValidationError as error:
                self.add_error(name, error)
        return data


CHOICE_FIELDS = ("periode", "scope", "participant", "represent", "category", "form", "field", "simkatmawa", "status")


def known_values():
    """Values already used, offered as suggestions so spelling stays the same."""
    return {
        name: list(Proposal.objects.exclude(**{name: ""}).order_by(name).values_list(name, flat=True).distinct())
        for name in CHOICE_FIELDS
    }


def _imported(proposal_no):
    """Values from the files alone, without manual corrections: proposal, members, newest student names."""
    state = Merger().replay(ImportBatch.objects.filter(status="committed"))
    records = {key[1]: r for key, r in state.items() if key[0] == proposal_no}
    names = {
        key[1]: r.values["name"]
        for key, r in sorted(state.items(), key=lambda i: i[1].order)
        if key[1] in records and "name" in r.values
    }
    return proposal_values(records.values()), records, names


def _save_override(user, proposal_no, nim, name, value, imported):
    if value == imported:
        FieldOverride.objects.filter(proposal_no=proposal_no, nim=nim, field=name).delete()
    else:
        FieldOverride.objects.update_or_create(
            proposal_no=proposal_no, nim=nim, field=name,
            defaults={"value": value, "import_value": imported, "file_disagrees": False, "by": user},
        )  # fmt: skip


@superadmin_required
def record_edit(request, proposal_no):
    entries = list(visible_entries(request.viewer).filter(proposal__proposal_no=proposal_no).order_by("student__name"))
    if not entries:
        raise Http404
    p = entries[0].proposal
    current = {
        name: as_text(getattr(p, name)) if name not in ("competition", "supervisor1", "supervisor2")
        else str(getattr(p, name) or "")
        for name in PROPOSAL_FIELDS
    }  # fmt: skip
    choices = known_values()
    form = ProposalForm(request.POST or None, initial=current, required=("competition", "end_date", "status"), choices=choices)
    programs = list(Program.objects.all())
    if request.method == "POST" and form.is_valid():
        values, records, names = _imported(proposal_no)
        changed = []
        with transaction.atomic():
            for name in PROPOSAL_FIELDS:
                typed = form.cleaned_data[name].strip()
                if typed != current[name]:
                    _save_override(request.user, proposal_no, "", name, typed, as_text(values.get(name)))
                    changed.append(LABELS[name])
            for e in entries:
                nim = e.student.nim
                name = request.POST.get(f"name-{nim}", "").strip()[:300]
                if name and name != e.student.name:
                    _save_override(request.user, "", nim, "name", name, names.get(nim, ""))
                    changed.append(f"{LABELS['name']} of {nim}")
                code = request.POST.get(f"program-{nim}", "")
                if code in {p.code for p in programs} and code != e.program.code:
                    source = as_text(records[nim].values.get("program")) if nim in records else ""
                    _save_override(request.user, proposal_no, nim, "program", code, source)
                    changed.append(f"{LABELS['program']} of {nim}")
            if changed:
                rebuild()
                audit(request.user, "edit record", proposal_no, ", ".join(changed))
        messages.success(request, f"Saved: {', '.join(changed)}." if changed else "Nothing was changed.")
        return redirect("record", proposal_no=proposal_no)
    return render(
        request, "results/record_form.html",
        {"form": form, "proposal": p, "entries": entries, "programs": programs, "choices": choices},
    )  # fmt: skip


@require_POST
@superadmin_required
def override_remove(request, pk):
    override = get_object_or_404(FieldOverride, pk=pk)
    with transaction.atomic():
        override.delete()
        rebuild()
        audit(request.user, "remove correction", override.proposal_no or override.nim, LABELS[override.field])
    messages.success(request, f"{LABELS[override.field]} now follows the files again.")
    if override.proposal_no:
        return redirect("record", proposal_no=override.proposal_no)
    return redirect("student", nim=override.nim)


class MemberForm(forms.Form):
    nim = forms.CharField(label="NIM", required=False, max_length=40)
    name = forms.CharField(label="Name", required=False, max_length=300)
    program = forms.ModelChoiceField(Program.objects.all(), label="Prodi", required=False, to_field_name="code")

    def clean_nim(self):
        nim = self.cleaned_data["nim"].strip().replace(" ", "")
        if nim and not (nim.isdecimal() and len(nim) == 13):
            raise forms.ValidationError("A NIM has 13 digits.")
        return nim

    def clean(self):
        data = super().clean()
        nim = data.get("nim")
        if not nim:
            if data.get("name") and "nim" not in self.errors:
                self.add_error("nim", "Fill in the NIM.")
            return data
        known = Student.objects.filter(nim=nim).first()
        if not data.get("name"):
            if known:
                data["name"] = known.name
            else:
                self.add_error("name", "New student: fill in the name.")
        if not data.get("program"):
            last = known and known.entries.order_by("-proposal__end_date").first()
            if last:
                data["program"] = last.program
            else:
                self.add_error("program", "New student: choose the prodi.")
        return data


MemberFormSet = forms.formset_factory(MemberForm, extra=8)


@superadmin_required
def record_new(request):
    choices = known_values()
    form = ProposalForm(request.POST or None, required=("competition", "end_date", "status", "scope"), choices=choices)
    members = MemberFormSet(request.POST or None, prefix="m")
    number = request.POST.get("proposal_no", "").strip()
    error = ""
    if request.method == "POST":
        valid = form.is_valid() and members.is_valid()
        filled = [m.cleaned_data for m in members if valid and m.cleaned_data.get("nim")]
        if valid and not filled:
            error = "Add at least one student."
        elif valid and Proposal.objects.filter(proposal_no=number).exists() and number:
            error = f"{number} already exists. Open that record to correct it."
        elif valid:
            if not number:
                number = f"MANUAL-{ImportBatch.objects.order_by('-pk').values_list('pk', flat=True).first() or 0:05d}"
            proposal = {"proposal_no": number, **form.cleaned_data}
            rows = [
                {"nim": m["nim"], "name": m["name"], "program": m["program"].code, "faculty": m["program"].faculty.name}
                for m in filled
            ]
            services.add_manual(proposal, rows, request.user)
            messages.success(request, f"{number} added.")
            return redirect("record", proposal_no=number)
    return render(
        request, "results/record_new.html",
        {"form": form, "members": members, "number": number, "error": error, "choices": choices},
    )  # fmt: skip


