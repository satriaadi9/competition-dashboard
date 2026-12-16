"""Clean tables. They are rebuilt from imports.SourceRow, so never edit them directly."""

from django.db import models


class Rank(models.TextChoices):
    FIRST = "1", "Juara 1"
    SECOND = "2", "Juara 2"
    THIRD = "3", "Juara 3"
    FINALIST = "F", "Finalis"
    PARTICIPANT = "P", "Peserta"
    OTHER = "O", "Other"


WINS = ("1", "2", "3")


class Competition(models.Model):
    key = models.CharField(max_length=500, unique=True)
    name = models.CharField(max_length=500)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Student(models.Model):
    nim = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=300)

    class Meta:
        ordering = ["name"]

    @property
    def intake(self):
        """Intake year, from digits 7-8 of a 13-digit NIM."""
        if len(self.nim) == 13 and self.nim.isdigit():
            return 2000 + int(self.nim[6:8])
        return None


class Proposal(models.Model):
    proposal_no = models.CharField(max_length=100, unique=True)
    competition = models.ForeignKey(Competition, on_delete=models.PROTECT, related_name="proposals")
    organizer = models.CharField(max_length=500, blank=True)
    link = models.TextField(blank=True)
    start_date = models.DateField(null=True)
    end_date = models.DateField(null=True, db_index=True)
    periode = models.CharField(max_length=60, blank=True)
    scope = models.CharField(max_length=60, blank=True)
    participant = models.CharField(max_length=60, blank=True)
    represent = models.CharField(max_length=100, blank=True)
    category = models.CharField(max_length=60, blank=True)
    form = models.CharField(max_length=60, blank=True)
    field = models.CharField(max_length=100, blank=True)
    simkatmawa = models.CharField(max_length=100, blank=True)
    supervisor1 = models.ForeignKey("catalog.Supervisor", models.PROTECT, null=True, related_name="+")
    supervisor2 = models.ForeignKey("catalog.Supervisor", models.PROTECT, null=True, related_name="+")
    status = models.CharField(max_length=100, blank=True)
    rank = models.CharField(max_length=1, choices=Rank.choices, default=Rank.OTHER)
    credit = models.IntegerField(null=True)
    certificate = models.TextField(blank=True)
    assignment = models.TextField(blank=True)
    documentation = models.TextField(blank=True)

    @property
    def is_win(self):
        return self.rank in WINS


class Entry(models.Model):
    """One student in one proposal."""

    proposal = models.ForeignKey(Proposal, on_delete=models.CASCADE, related_name="entries")
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="entries")
    program = models.ForeignKey("catalog.Program", on_delete=models.PROTECT, related_name="entries")
    extra = models.JSONField(default=dict, blank=True)
    last_batch = models.ForeignKey("imports.ImportBatch", models.SET_NULL, null=True, related_name="+")
    missing_in = models.ForeignKey("imports.ImportBatch", models.SET_NULL, null=True, related_name="+")

    class Meta:
        verbose_name_plural = "entries"
        constraints = [models.UniqueConstraint(fields=["proposal", "student"], name="student_once_per_proposal")]


class SnapshotEntry(models.Model):
    """What was known right after each file, so two years can be compared at the same stage."""

    batch = models.ForeignKey("imports.ImportBatch", on_delete=models.CASCADE, related_name="snapshot")
    proposal_no = models.CharField(max_length=100)
    nim = models.CharField(max_length=40)
    program = models.ForeignKey("catalog.Program", on_delete=models.CASCADE, related_name="+")
    end_date = models.DateField(db_index=True)
    rank = models.CharField(max_length=1)
    scope = models.CharField(max_length=60, blank=True)
    represent = models.CharField(max_length=100, blank=True)
    category = models.CharField(max_length=60, blank=True)
    form = models.CharField(max_length=60, blank=True)
    field = models.CharField(max_length=100, blank=True)
    periode = models.CharField(max_length=60, blank=True)
