"""Steps of an import: stage, preview, commit, undo."""

import hashlib
import re
import zipfile

from django.db import transaction
from django.utils import timezone

from accounts.models import audit

from .mapping import LABELS, load_mapping, norm_header
from .merge import Merger, diff_states
from .models import ImportBatch, ImportSheet, SourceRow
from .reader import TooLarge, period_from_filename, read_workbook
from .rebuild import rebuild


class ImportProblem(Exception):
    pass


@transaction.atomic
def stage_file(upload, user):
    """Store the file and every row of it as a draft. Nothing shows on the dashboard yet."""
    digest = hashlib.sha256(b"".join(upload.chunks())).hexdigest()
    upload.seek(0)
    same = ImportBatch.objects.filter(sha256=digest, status=ImportBatch.Status.COMMITTED).first()
    if same:
        raise ImportProblem(f"{upload.name}: this exact file was already imported on {same.committed_at:%d %b %Y}.")
    ImportBatch.objects.filter(sha256=digest, status=ImportBatch.Status.DRAFT).delete()
    try:
        sheets = read_workbook(upload, load_mapping())
    except TooLarge as error:
        raise ImportProblem(f"{upload.name}: too large, {error}.") from error
    except (zipfile.BadZipFile, KeyError, ValueError, OSError) as error:
        raise ImportProblem(f"{upload.name}: not a readable .xlsx file.") from error
    if not any(s.rows for s in sheets):
        raise ImportProblem(f"{upload.name}: no rows found in any sheet.")
    start, end = period_from_filename(upload.name)
    upload.seek(0)
    batch = ImportBatch.objects.create(
        filename=upload.name,
        file=upload,
        sha256=digest,
        data_as_of=end or timezone.localdate(),
        period_start=start,
        period_end=end,
        uploaded_by=user,
    )
    for position, s in enumerate(sheets):
        sheet = ImportSheet.objects.create(
            batch=batch, position=position, name=s.name, header_row=s.header_row, columns=s.columns,
            preamble=s.preamble, row_count=len(s.rows), note=s.note,
        )  # fmt: skip
        SourceRow.objects.bulk_create(
            [SourceRow(sheet=sheet, row_no=n, cells=cells) for n, cells in s.rows], batch_size=1000
        )
    if not start:
        _guess_period(batch)
    return batch


def _guess_period(batch):
    """No dates in the filename: use the end dates inside the file."""
    merger = Merger()
    ends = [r["values"]["end_date"] for r in merger.batch(batch)[0].values() if r["values"].get("end_date")]
    if ends:
        batch.period_start = min(ends)
        batch.period_end = batch.period_end or max(ends)
        if not period_from_filename(batch.filename)[1]:
            batch.data_as_of = min(max(ends), timezone.localdate())
        batch.save()


def preview(batch):
    """Compare the dashboard with and without this file."""
    merger = Merger()
    others = list(ImportBatch.objects.filter(status=ImportBatch.Status.COMMITTED).exclude(pk=batch.pk))
    before = merger.replay(others)
    after = merger.replay([*others, batch])
    rows, problems = merger.batch(batch)
    new, changed, by_field = diff_states(before, after)
    missing = [k for k, r in after.items() if r.missing_in == batch.pk]
    in_file_new = [k for k in new if k in rows]
    changed_keys = {c[0] for c in changed}
    return {
        "records": len(rows),
        "new": len(in_file_new),
        "changed": len(changed),
        "unchanged": sum(1 for k in rows if k in before and k not in changed_keys),
        "missing": len(missing),
        "missing_examples": [list(k) for k in missing[:10]],
        "by_field": by_field.most_common(),
        "examples": [{"proposal": k[0], "nim": k[1], "name": name, "changes": c} for k, name, c in changed[:100]],
        "problems": problems.as_list(),
        "extra_columns": extra_columns(batch, merger.mapping),
    }


def extra_columns(batch, mapping):
    seen = {}
    for sheet in batch.sheets.all():
        for column in sheet.columns:
            if not mapping.get(norm_header(column)) and not re.fullmatch(r"Column [A-Z]+( \(\d+\))?", column):
                seen.setdefault(column, []).append(sheet.name)
    return [{"column": c, "header": norm_header(c), "sheets": s} for c, s in seen.items()]


@transaction.atomic
def commit(batch, user):
    batch = ImportBatch.objects.select_for_update().get(pk=batch.pk)
    if batch.status == ImportBatch.Status.COMMITTED:
        return batch
    if ImportBatch.objects.filter(sha256=batch.sha256, status="committed").exclude(sha256="").exists():
        raise ImportProblem("This exact file is already imported.")
    batch.report = preview(batch)
    batch.status = ImportBatch.Status.COMMITTED
    batch.committed_at = timezone.now()
    batch.save()
    rebuild()
    audit(user, "import", batch.filename, f"{batch.report['new']} new, {batch.report['changed']} changed")
    return batch


@transaction.atomic
def undo(batch, user):
    batch = ImportBatch.objects.select_for_update().get(pk=batch.pk)
    if batch.status != ImportBatch.Status.COMMITTED:
        raise ImportProblem("Only an imported file can be undone.")
    batch.status = ImportBatch.Status.UNDONE
    batch.save()
    rebuild()
    audit(user, "undo import", batch.filename)


@transaction.atomic
def add_manual(proposal, members, user):
    """Store typed-in results the same way as a file, so a later file can update them."""
    today = timezone.localdate()
    batch = ImportBatch.objects.create(
        kind=ImportBatch.Kind.MANUAL, filename=f"Typed in: {proposal['proposal_no']}", data_as_of=today, uploaded_by=user
    )
    columns = list(LABELS.values())
    sheet = ImportSheet.objects.create(
        batch=batch, position=0, name="Form", header_row=1, columns=columns, row_count=len(members)
    )
    for number, member in enumerate(members, start=1):
        cells = {LABELS[k]: v for k, v in {**proposal, **member}.items() if v not in ("", None)}
        SourceRow.objects.create(sheet=sheet, row_no=number, cells=cells)
    return commit(batch, user)


