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


class IncentiveRules(models.Model):
    """Amounts from one academic year on, until a later year has its own."""

    year = models.PositiveIntegerField(unique=True)
    amounts = models.JSONField(default=dict)
    dikti = models.TextField(blank=True)

    @classmethod
    def usual(cls, year):
        return cls(year=year, amounts=dict(DEFAULT_AMOUNTS), dikti=DEFAULT_DIKTI)

    @classmethod
    def for_year(cls, year):
        return cls.objects.filter(year__lte=year).order_by("-year").first() or cls.usual(year)

    def amount(self, kind, level, rank):
        return int(self.amounts.get(f"{kind}-{level}-{rank}", 0))
