from django.conf import settings
from django.db import models


class ImportBatch(models.Model):
    class Kind(models.TextChoices):
        FILE = "file", "Excel file"
        MANUAL = "manual", "Typed in"

    class Status(models.TextChoices):
        DRAFT = "draft", "Waiting for review"
        COMMITTED = "committed", "Imported"
        UNDONE = "undone", "Undone"

    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.FILE)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    filename = models.CharField(max_length=300)
    file = models.FileField(upload_to="imports/%Y/", blank=True, max_length=400)
    sha256 = models.CharField(max_length=64, blank=True)
    data_as_of = models.DateField()
    period_start = models.DateField(null=True, blank=True)
    period_end = models.DateField(null=True, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    committed_at = models.DateTimeField(null=True, blank=True)
    report = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-uploaded_at"]

    def __str__(self):
        return self.filename


class ImportSheet(models.Model):
    batch = models.ForeignKey(ImportBatch, on_delete=models.CASCADE, related_name="sheets")
    position = models.PositiveIntegerField()
    name = models.CharField(max_length=200)
    header_row = models.PositiveIntegerField(null=True)
    columns = models.JSONField(default=list)
    preamble = models.JSONField(default=list)
    row_count = models.PositiveIntegerField(default=0)
    note = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["position"]


class SourceRow(models.Model):
    """A row exactly as it was in the file. Never edited."""

    sheet = models.ForeignKey(ImportSheet, on_delete=models.CASCADE, related_name="rows")
    row_no = models.PositiveIntegerField()
    cells = models.JSONField()

    class Meta:
        ordering = ["sheet__position", "row_no"]


class ColumnMapping(models.Model):
    """Remembers what a column name means. An empty field means: keep as an extra column."""

    header = models.CharField(max_length=200, unique=True)
    field = models.CharField(max_length=40, blank=True)

    class Meta:
        ordering = ["header"]


class FieldOverride(models.Model):
    """A manual correction. It wins over every import.

    Without a NIM it applies to the proposal; without a proposal it applies to the student everywhere.
    """

    proposal_no = models.CharField(max_length=100, blank=True)
    nim = models.CharField(max_length=40, blank=True)
    field = models.CharField(max_length=40)
    value = models.TextField(blank=True)
    import_value = models.TextField(blank=True)
    file_disagrees = models.BooleanField(default=False)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["proposal_no", "nim", "field"], name="one_override_per_field")
        ]
