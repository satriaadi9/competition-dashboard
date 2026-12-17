import datetime as dt

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class RuleSettings(models.Model):
    """Thresholds behind the Recommendations page. There is one row."""

    min_type_entries = models.PositiveIntegerField("Minimum entries to judge a field and scope", default=5)
    low_return_entries = models.PositiveIntegerField("Low return: at least this many entries", default=10)
    low_return_rate = models.PositiveIntegerField(
        "Low return: win rate under (%)", default=5, validators=[MaxValueValidator(100)]
    )
    strong_student_wins = models.PositiveIntegerField("Strong student: at least this many wins", default=2)
    coach_student_entries = models.PositiveIntegerField(
        "Needs coaching: at least this many entries without a win", default=3
    )
    prodi_drop = models.PositiveIntegerField(
        "Prodi: wins down by at least (%)", default=30, validators=[MinValueValidator(1), MaxValueValidator(100)]
    )
    prodi_no_win_entries = models.PositiveIntegerField("Prodi: no win from at least this many entries", default=5)
    supervisor_teams = models.PositiveIntegerField("Supervisor: at least this many teams in a field", default=3)
    prepare_months = models.PositiveIntegerField(
        "Competitions to prepare for: months ahead", default=2, validators=[MinValueValidator(1), MaxValueValidator(6)]
    )
    prepare_rate = models.PositiveIntegerField(
        "Competitions to prepare for: win rate last time of at least (%)", default=50, validators=[MaxValueValidator(100)]
    )

    @classmethod
    def load(cls):
        return cls.objects.get_or_create(pk=1)[0]


class SemesterDates(models.Model):
    """Semester dates of one academic year. Years without a row use the usual dates."""

    year = models.PositiveIntegerField(unique=True)
    odd_start = models.DateField("Odd semester starts")
    odd_end = models.DateField("Odd semester ends")
    even_start = models.DateField("Even semester starts")
    even_end = models.DateField("Even semester ends")

    @classmethod
    def usual(cls, year):
        return cls(year=year, odd_start=dt.date(year, 8, 1), odd_end=dt.date(year + 1, 1, 31),
                   even_start=dt.date(year + 1, 2, 1), even_end=dt.date(year + 1, 5, 31))  # fmt: skip

    @classmethod
    def for_year(cls, year):
        return cls.objects.filter(year=year).first() or cls.usual(year)

    def clean(self):
        dates = [self.odd_start, self.odd_end, self.even_start, self.even_end]
        if not all(dates):
            return
        if not dates[0] < dates[1] < dates[2] < dates[3]:
            raise ValidationError("The dates must follow each other: odd start, odd end, even start, even end.")
        if dates[0] < dt.date(self.year, 8, 1) or dates[3] > dt.date(self.year + 1, 7, 31):
            raise ValidationError(f"Use dates from 1 Aug {self.year} to 31 Jul {self.year + 1}, the academic year of the reports.")


# Rupiah per win. Keys: individual or team, level, Juara.
DEFAULT_AMOUNTS = {
    f"{kind}-{level}-{rank}": amount
    for kind, levels in {
        "individual": {"dikti": (2_500_000, 2_000_000, 1_500_000), "international": (1_750_000, 1_500_000, 1_250_000),
                       "national": (1_500_000, 1_250_000, 1_000_000), "regional": (0, 0, 0)},
        "team": {"dikti": (4_000_000, 3_500_000, 3_000_000), "international": (3_500_000, 3_000_000, 2_500_000),
                 "national": (3_000_000, 2_500_000, 2_000_000), "regional": (0, 0, 0)},
    }.items()
    for level, amounts in levels.items()
    for rank, amount in zip("123", amounts)
}  # fmt: skip
DEFAULT_DIKTI = "Puspresnas\nPusat Prestasi Nasional\nBalai Pengembangan Talenta Indonesia\nBelmawa\nDitjen Dikti\nKemdiktisaintek\nKemendikbud\nKemdikbud"


def usual_excluded():
    return ["Individu (Eksternal)"]


class IncentiveRules(models.Model):
    """Amounts from one academic year on, until a later year has its own."""

    year = models.PositiveIntegerField(unique=True)
    amounts = models.JSONField(default=dict)
    dikti = models.TextField(blank=True)
    excluded = models.JSONField(default=usual_excluded, blank=True)  # values of Represent that get nothing

    @classmethod
    def usual(cls, year):
        return cls(year=year, amounts=dict(DEFAULT_AMOUNTS), dikti=DEFAULT_DIKTI)

    @classmethod
    def for_year(cls, year):
        return cls.objects.filter(year__lte=year).order_by("-year").first() or cls.usual(year)

    def amount(self, kind, level, rank):
        return int(self.amounts.get(f"{kind}-{level}-{rank}", 0))


class BankAccount(models.Model):
    """Where a student receives money. Keyed by NIM, because student rows are rebuilt on every import."""

    nim = models.CharField(max_length=40, unique=True)
    bank = models.CharField(max_length=60, blank=True)
    number = models.CharField(max_length=30, blank=True)
    holder = models.CharField(max_length=200, blank=True)
    whatsapp = models.CharField(max_length=20, blank=True)
    email = models.CharField(max_length=254, blank=True)


class Payout(models.Model):
    """One transfer to one student for one win. Keeps the amount and place in the books of that moment."""

    proposal_no = models.CharField(max_length=100)
    nim = models.CharField(max_length=40)
    amount = models.PositiveBigIntegerField()
    on = models.DateField()
    program = models.CharField(max_length=60)
    year = models.PositiveIntegerField()
    semester = models.CharField(max_length=4)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["proposal_no", "nim"], name="paid_once")]


class IncentiveSkip(models.Model):
    """A student the coordinator left out of the incentive for one win."""

    proposal_no = models.CharField(max_length=100)
    nim = models.CharField(max_length=40)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["proposal_no", "nim"], name="skipped_once")]


class ReceiptSettings(models.Model):
    """The signature that is the same for every prodi. There is one row."""

    city = models.CharField("City", max_length=60, default="Surabaya")
    affairs_name = models.CharField("Student Affairs: name", max_length=200, blank=True)
    affairs_title = models.CharField("Student Affairs: position", max_length=200, default="Head, Student Affairs")

    @classmethod
    def load(cls):
        return cls.objects.get_or_create(pk=1)[0]


class ReceiptSigners(models.Model):
    """The signatures of one prodi."""

    program = models.OneToOneField("catalog.Program", on_delete=models.CASCADE)
    maker_name = models.CharField("Made by: name", max_length=200, blank=True)
    maker_title = models.CharField("Made by: position", max_length=200, blank=True)
    head_name = models.CharField("Head of prodi: name", max_length=200, blank=True)
    head_title = models.CharField("Head of prodi: position", max_length=200, blank=True)

    @classmethod
    def of(cls, program):
        return cls.objects.filter(program=program).first() or cls(
            program=program, maker_title=f"Koordinator Prestasi {program.code}", head_title=f"Head, {program.code}"
        )
