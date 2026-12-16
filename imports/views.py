from django import forms
from django.contrib import messages
from django.http import FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from django.conf import settings

from accounts.middleware import superadmin_required
from accounts.models import audit

from .backup import BackupError, make_backup
from .mapping import LABELS, load_mapping
from .models import ColumnMapping, ImportBatch
from .rebuild import rebuild
from .services import ImportProblem, commit, extra_columns, preview, stage_file, undo


class BatchForm(forms.ModelForm):
    class Meta:
        model = ImportBatch
        fields = ["data_as_of", "period_start", "period_end"]
        labels = {"data_as_of": "Data as of", "period_start": "Covers from", "period_end": "Covers to"}
        widgets = {f: forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d") for f in fields}

    def clean(self):
        data = super().clean()
        if data.get("period_start") and data.get("period_end") and data["period_start"] > data["period_end"]:
            raise forms.ValidationError("“Covers from” is after “Covers to”.")
        return data


@superadmin_required
def import_list(request):
    if request.method == "POST":
        staged = []
        for upload in request.FILES.getlist("files"):
            if not upload.name.lower().endswith((".xlsx", ".xlsm")):
                messages.error(request, f"{upload.name}: save it as .xlsx first.")
            elif upload.size > settings.MAX_UPLOAD_MB * 1024 * 1024:
                messages.error(request, f"{upload.name}: larger than {settings.MAX_UPLOAD_MB} MB.")
            else:
                try:
                    staged.append(stage_file(upload, request.user))
                except ImportProblem as problem:
                    messages.error(request, str(problem))
        if len(staged) == 1:
            return redirect("import_detail", pk=staged[0].pk)
        return redirect("import_list")
    batches = ImportBatch.objects.select_related("uploaded_by")
    return render(request, "imports/list.html", {"batches": batches, "max_mb": settings.MAX_UPLOAD_MB})


@superadmin_required
def import_detail(request, pk):
    batch = get_object_or_404(ImportBatch, pk=pk)
    draft = batch.status == ImportBatch.Status.DRAFT
    form = BatchForm(request.POST or None, instance=batch) if draft else None
    if request.method == "POST" and draft:
        if form.is_valid():
            form.save()
            return redirect("import_detail", pk=pk)
        batch.refresh_from_db()
    return render(
        request, "imports/detail.html",
        {"batch": batch, "draft": draft, "form": form, "report": preview(batch) if draft else batch.report,
         "sheets": batch.sheets.all(), "extras": extra_columns(batch, load_mapping()),
         "fields": [(k, v) for k, v in LABELS.items()]},
    )  # fmt: skip


@require_POST
@superadmin_required
def import_commit(request, pk):
    batch = get_object_or_404(ImportBatch, pk=pk)
    try:
        make_backup()
        batch = commit(batch, request.user)
    except BackupError as error:
        messages.error(request, f"Nothing was imported, because the backup before it failed: {error}")
    except ImportProblem as problem:
        messages.error(request, str(problem))
    else:
        messages.success(request, f"Imported: {batch.report['new']} new, {batch.report['changed']} changed.")
    return redirect("import_detail", pk=pk)


@require_POST
@superadmin_required
def import_undo(request, pk):
    batch = get_object_or_404(ImportBatch, pk=pk)
    if batch.status == ImportBatch.Status.COMMITTED:
        undo(batch, request.user)
        messages.success(request, f"{batch.filename} was undone. The dashboard is back to how it was without it.")
        return redirect("import_list")
    name = batch.filename
    if batch.file:
        batch.file.delete(save=False)
    batch.delete()
    audit(request.user, "delete draft", name)
    messages.success(request, f"{name} removed.")
    return redirect("import_list")


@superadmin_required
def import_file(request, pk):
    batch = get_object_or_404(ImportBatch.objects.exclude(file=""), pk=pk)
    return FileResponse(batch.file.open("rb"), as_attachment=True, filename=batch.filename)


@require_POST
@superadmin_required
def column_map(request):
    """Decide what an unknown column means. An empty choice keeps it as an extra column."""
    header, field = request.POST.get("header", "").strip()[:200], request.POST.get("field", "")
    if header and (field in LABELS or field == ""):
        ColumnMapping.objects.update_or_create(header=header, defaults={"field": field})
        rebuild()
        audit(request.user, "map column", header, LABELS.get(field, "keep as extra"))
        messages.success(request, f"Column “{header}” saved.")
    batch = request.POST.get("batch", "")
    return redirect("import_detail", pk=batch) if batch.isdecimal() else redirect("mappings")
