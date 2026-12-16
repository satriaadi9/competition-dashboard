"""The shared filter bar: period and dimensions, read from the address."""

import calendar
import datetime as dt
from dataclasses import dataclass, replace
from urllib.parse import urlencode

from imports.models import ImportBatch
from imports.rebuild import academic_year
from results.access import visible_entries, visible_programs

from .models import SemesterDates

DIMENSIONS = {
    "scope": "Scope",
    "field": "Cabang",
    "form": "Online/offline",
    "represent": "Represent",
    "category": "Category",
    "periode": "Periode",
}
SPANS = [("full", "Full year (Aug - Jul)"), ("odd", "Odd semester"), ("even", "Even semester"), ("mid", "Mid RAKER (Aug - Dec)"), ("end", "End RAKER (Aug - May)")]


def year_label(year):
    return f"{year}/{(year + 1) % 100:02d}"


def shift_year(date, years):
    try:
        return date.replace(year=date.year + years)
    except ValueError:  # 29 Feb
        return date.replace(year=date.year + years, day=28)


def month_list(start, end):
    months, current = [], start.replace(day=1)
    while current <= end:
        months.append(current)
        current = (current + dt.timedelta(days=32)).replace(day=1)
    return months


def month_end(date):
    return date.replace(day=calendar.monthrange(date.year, date.month)[1])


class Coverage:
    """Which dates the imported files say something about."""

    def __init__(self):
        files = ImportBatch.objects.filter(status="committed", kind="file")
        self.batches = sorted(files, key=lambda b: (b.data_as_of, b.uploaded_at))
        self.ranges = [(b.period_start, b.period_end) for b in self.batches if b.period_start and b.period_end]
        self.as_of = self.batches[-1].data_as_of if self.batches else None

    def overlaps(self, start, end):
        return any(a <= end and b >= start for a, b in self.ranges)

    def years(self):
        found = set()
        for start, end in self.ranges:
            found.update(range(academic_year(start), academic_year(end) + 1))
        return sorted(found, reverse=True)

    def first(self):
        return min((a for a, _ in self.ranges), default=None)


@dataclass(frozen=True)
class Semester:
    year: int
    odd: bool
    start: dt.date
    end: dt.date

    def __str__(self):
        return f"{'odd' if self.odd else 'even'} semester {year_label(self.year)}"


def semester(year, odd):
    d = SemesterDates.for_year(year)
    return Semester(year, odd, *((d.odd_start, d.odd_end) if odd else (d.even_start, d.even_end)))


@dataclass(frozen=True)
class SemesterState:
    finished: Semester | None = None  # newest one that has ended and is imported in full
    running: Semester | None = None
    incomplete: Semester | None = None  # ended after the finished one, but months are missing
    missing: tuple = ()


def semesters(coverage):
    finished = running = incomplete = None
    missing = ()
    for year in coverage.years() if coverage.as_of else []:
        for s in (semester(year, False), semester(year, True)):
            if finished or s.start > coverage.as_of:
                continue
            if coverage.as_of < s.end:
                running = s
                continue
            gaps = tuple(m for m in month_list(s.start, s.end) if not coverage.overlaps(m, month_end(m)))
            if not gaps:
                finished = s
            elif incomplete is None:
                incomplete, missing = s, gaps
    return SemesterState(finished, running, incomplete, missing)


@dataclass(frozen=True)
class Filters:
    year: int | None = None  # None means all years
    span: str = "full"
    start: dt.date | None = None
    end: dt.date | None = None
    scope: str = ""
    field: str = ""
    form: str = ""
    represent: str = ""
    category: str = ""
    periode: str = ""
    rank: str = ""
    program: int | None = None
    faculty: int | None = None

    def without_unit(self):
        return replace(self, program=None, faculty=None)

    def all_time(self):
        return replace(self, year=None, start=None, end=None)

    def between(self, start, end):
        return replace(self, start=start, end=end)


def _date(text):
    try:
        return dt.date.fromisoformat(text or "")
    except ValueError:
        return None


class FilterBar:
    def __init__(self, request, default_all=False, with_rank=False):
        get = request.GET
        self.request = request
        self.coverage = Coverage()
        self.years = self.coverage.years()
        self.programs = list(visible_programs(request.viewer))
        self.with_rank = with_rank

        chosen = get.get("year", "all" if default_all else "")
        year = None
        if chosen != "all":
            year = int(chosen) if chosen.isdecimal() and int(chosen) in self.years else next(iter(self.years), None)
        span = get.get("span", "full")
        start = end = None
        if year:
            start, end = dt.date(year, 8, 1), dt.date(year + 1, 7, 31)
            if span == "mid":
                end = dt.date(year, 12, 31)
            elif span == "end":
                end = dt.date(year + 1, 5, 31)
            elif span in ("odd", "even"):
                chosen_semester = semester(year, span == "odd")
                start, end = chosen_semester.start, chosen_semester.end
            elif span == "custom":
                start, end = _date(get.get("from")) or start, _date(get.get("to")) or end
                if start > end:
                    start, end = end, start
            else:
                month = _date(f"{span}-01")
                if month and start <= month <= end:
                    start, end = month, month_end(month)
                else:
                    span = "full"
        unit = get.get("unit", "")
        kind, _, number = unit.partition("-")
        program = faculty = None
        if number.isdecimal():
            if kind == "p" and any(p.pk == int(number) for p in self.programs):
                program = int(number)
            if kind == "f" and any(p.faculty_id == int(number) for p in self.programs):
                faculty = int(number)
        self.unit = unit if program or faculty else ""
        rank = get.get("rank", "") if with_rank else ""
        self.filters = Filters(
            year=year, span=span, start=start, end=end, program=program, faculty=faculty,
            rank=rank if rank in ("win", "1", "2", "3", "F", "P", "O") else "",
            **{name: get.get(name, "") for name in DIMENSIONS},
        )  # fmt: skip

    # What the template needs
    @property
    def year_options(self):
        return [(y, year_label(y)) for y in self.years]

    @property
    def month_options(self):
        if not self.filters.year:
            return []
        year = self.filters.year
        return [(f"{m:%Y-%m}", f"{m:%B %Y}") for m in month_list(dt.date(year, 8, 1), dt.date(year + 1, 7, 31))]

    @property
    def dimension_options(self):
        result = []
        entries = visible_entries(self.request.viewer)
        for name, label in DIMENSIONS.items():
            values = entries.order_by().values_list(f"proposal__{name}", flat=True).distinct()
            result.append((name, label, sorted(v for v in values if v), getattr(self.filters, name)))
        return result

    @property
    def unit_options(self):
        if len(self.programs) < 2:
            return None
        faculties = {p.faculty_id: p.faculty.name for p in self.programs}
        return {
            "faculties": [(f"f-{k}", v) for k, v in sorted(faculties.items(), key=lambda i: i[1])],
            "programs": [(f"p-{p.pk}", p.code) for p in self.programs],
        }

    @property
    def spans(self):
        return SPANS

    @property
    def active_count(self):
        return sum(bool(getattr(self.filters, n)) for n in DIMENSIONS)

    def title(self):
        """The period in words, cut at the date the data goes up to."""
        f = self.filters
        if not f.year:
            first, last = self.coverage.first(), self.coverage.as_of
            return f"All results, {first.day} {first:%b %Y} to {last.day} {last:%b %Y}" if first and last else "All results"
        end = min(f.end, self.coverage.as_of) if self.coverage.as_of and self.coverage.as_of >= f.start else f.end
        return f"{f.start.day} {f.start:%b %Y} to {end.day} {end:%b %Y}"

    def unit_title(self):
        f = self.filters
        if f.program:
            return next(p.code for p in self.programs if p.pk == f.program)
        if f.faculty:
            return next(p.faculty.name for p in self.programs if p.faculty_id == f.faculty)
        if self.request.viewer.is_superadmin:
            return "Universitas Ciputra"
        return ", ".join(self.request.viewer.scope_labels())

    def query(self, **changes):
        params = {k: v for k, v in self.request.GET.items() if v and k not in ("page", "sort", "q")}
        params.update(changes)
        return urlencode({k: v for k, v in params.items() if v not in ("", None)})
