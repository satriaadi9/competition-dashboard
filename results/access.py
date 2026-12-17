"""The only door to student data. Every page and export gets its rows from here."""

from collections import Counter
from dataclasses import dataclass
from datetime import date

from django.db.models import Count, Q

from catalog.models import Program

from .models import WINS, Entry, SnapshotEntry


def _limit(qs, user):
    if not user.is_authenticated or not user.is_active:
        return qs.none()
    if user.is_superadmin:
        return qs
    scopes = list(user.scopes.all())
    return qs.filter(
        Q(program__in=[s.program_id for s in scopes if s.program_id])
        | Q(program__faculty__in=[s.faculty_id for s in scopes if s.faculty_id])
    )


class _Everyone:
    is_authenticated = is_active = is_superadmin = True


# For factors measured over all prodi, like how much results grow after a file. Never show rows read with it.
EVERYONE = _Everyone()


def visible_entries(user):
    return _limit(Entry.objects.select_related("proposal__competition", "student", "program__faculty"), user)


def visible_programs(user):
    qs = Program.objects.select_related("faculty")
    if not user.is_authenticated or not user.is_active:
        return qs.none()
    if user.is_superadmin:
        return qs
    scopes = list(user.scopes.all())
    return qs.filter(
        Q(pk__in=[s.program_id for s in scopes if s.program_id])
        | Q(faculty__in=[s.faculty_id for s in scopes if s.faculty_id])
    )


def team_sizes(proposal_nos):
    """How many students are in each team, including those outside the viewer's access. Counts only."""
    return dict(
        Entry.objects.filter(proposal__proposal_no__in=proposal_nos)
        .values_list("proposal__proposal_no")
        .annotate(n=Count("id"))
    )


@dataclass(slots=True)
class Row:
    """One student in one proposal, flat, for the analysis code."""

    proposal_no: str
    nim: str
    program: str
    faculty: str
    end: object
    rank: str
    scope: str = ""
    represent: str = ""
    category: str = ""
    form: str = ""
    field: str = ""
    periode: str = ""
    name: str = ""
    competition: str = ""
    simkatmawa: str = ""
    credit: int = 0
    sup1: str | None = None
    sup2: str | None = None
    participant: str = ""
    organizer: str = ""
    start: date | None = None
    supervisors: tuple = ()

    @property
    def win(self):
        return self.rank in WINS

    @property
    def batch(self):
        """Student batch from digits 7-8 of the NIM: 0306012310001 is batch 2023."""
        return f"20{self.nim[6:8]}" if len(self.nim) == 13 and self.nim.isdecimal() else "Unknown"


_SHARED = ("scope", "represent", "category", "form", "field", "periode")


def _criteria(filters, prefix):
    where = Q()
    start, end = filters.start, filters.end
    if start:
        where &= Q(**{f"{prefix}end_date__gte": start})
    if end:
        where &= Q(**{f"{prefix}end_date__lte": end})
    for name in ("scope", "represent", "form", "field", "category", "periode", "rank"):
        value = getattr(filters, name)
        if name == "rank" and value == "win":
            where &= Q(**{f"{prefix}rank__in": WINS})
        elif value:
            where &= Q(**{f"{prefix}{name}": value})
    if filters.program:
        where &= Q(program=filters.program)
    if filters.faculty:
        where &= Q(program__faculty=filters.faculty)
    return where


def filtered_entries(user, filters):
    return visible_entries(user).filter(_criteria(filters, "proposal__"))


def load_rows(user, filters):
    names = ["proposal__proposal_no", "student__nim", "program__code", "program__faculty__name", "proposal__end_date",
             "proposal__rank", *(f"proposal__{s}" for s in _SHARED), "student__name", "proposal__competition__name",
             "proposal__simkatmawa", "proposal__credit", "proposal__supervisor1__name",
             "proposal__supervisor2__name", "proposal__participant", "proposal__organizer", "proposal__start_date"]  # fmt: skip
    rows = []
    # Fixed order, so ties always show the same way.
    for values in filtered_entries(user, filters).order_by("proposal__proposal_no", "student__nim").values_list(*names):
        row = Row(*values)
        row.credit = row.credit or 0
        row.supervisors = tuple(dict.fromkeys(s for s in (row.sup1, row.sup2) if s))
        rows.append(row)
    return rows


def load_snapshot_rows(user, batch, filters):
    """Rows as they were known right after one file was exported."""
    qs = _limit(SnapshotEntry.objects.filter(batch=batch), user).filter(_criteria(filters, ""))
    names = ["proposal_no", "nim", "program__code", "program__faculty__name", "end_date", "rank", *_SHARED]
    return [Row(*values) for values in qs.order_by("proposal_no", "nim").values_list(*names)]


def uc_totals(filters):
    """University totals for the benchmark. Returns counts only: no names and no units."""
    whole = filters.without_unit()
    qs = Entry.objects.filter(_criteria(whole, "proposal__"))
    entries = qs.values("proposal").distinct().count()
    won = qs.filter(proposal__rank__in=WINS)
    wins = won.values("proposal").distinct().count()
    by_field = Counter()
    by_field_wins = Counter()
    triples = qs.order_by().values_list("proposal__field", "proposal__rank", "proposal").distinct()
    for name, rank, _ in triples:
        by_field[name] += 1
        by_field_wins[name] += rank in WINS
    return {
        "entries": entries,
        "wins": wins,
        "students": qs.values("student").distinct().count(),
        "win_students": won.values("student").distinct().count(),
        "rate": 100 * wins / entries if entries else None,
        "fields": {k: (by_field[k], by_field_wins[k]) for k in by_field},
    }
