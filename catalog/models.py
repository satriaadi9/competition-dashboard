from django.db import models

NOT_STATED = "Not stated"

FACULTY_CODES = {
    "fakultas bisnis dan manajemen": "SBM",
    "fakultas industri kreatif": "SCI",
    "fakultas teknologi informasi": "SIFT",
    "fakultas kuliner, teknologi pangan, dan pariwisata": "SCFT",
    "fakultas ilmu komunikasi dan bisnis media": "SOC",
    "fakultas kedokteran": "SOM",
    "fakultas kedokteran gigi": "SOM",
    "fakultas psikologi": "SOP",
}


class Faculty(models.Model):
    name = models.CharField(max_length=200, unique=True)
    code = models.CharField(max_length=20, blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "faculties"

    def __str__(self):
        return self.name


class Program(models.Model):
    code = models.CharField(max_length=40, unique=True)
    faculty = models.ForeignKey(Faculty, on_delete=models.PROTECT, related_name="programs")

    class Meta:
        ordering = ["code"]

    def __str__(self):
        return self.code


class ActiveStudents(models.Model):
    """Optional headcount, needed to work out a participation rate."""

    program = models.ForeignKey(Program, on_delete=models.CASCADE, related_name="headcounts")
    year = models.PositiveIntegerField(help_text="Academic year start, e.g. 2026 for 2026/27")
    count = models.PositiveIntegerField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["program", "year"], name="one_headcount_per_year")]


class Alias(models.Model):
    """Different spellings in the files that mean the same thing."""

    class Kind(models.TextChoices):
        PROGRAM = "program", "Prodi"
        FACULTY = "faculty", "Faculty"
        RANK = "rank", "Status / rank"
        PERIODE = "periode", "Periode"
        EVENT = "event", "Competition name"
        SUPERVISOR = "supervisor", "Supervisor"

    kind = models.CharField(max_length=20, choices=Kind.choices)
    source = models.CharField("Written in the file", max_length=500)
    target = models.CharField("Counts as", max_length=500)

    class Meta:
        ordering = ["kind", "source"]
        constraints = [models.UniqueConstraint(fields=["kind", "source"], name="one_alias_per_spelling")]


class Supervisor(models.Model):
    key = models.CharField(max_length=300, unique=True)
    name = models.CharField(max_length=300)
    is_administrative = models.BooleanField(default=False)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name
