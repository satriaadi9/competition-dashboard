"""What the winners receive under the incentive rules. Calculated from results, not from payments."""

import re
from collections import defaultdict
from dataclasses import dataclass, field
from fractions import Fraction

from imports.rebuild import academic_year

from .models import IncentiveRules, IncentiveSkip, Payout, SemesterDates

KINDS = [("individual", "Individual"), ("team", "Team")]
# Prodi pay for academic competitions. A win without a category is listed there, so it is never overlooked.
CATEGORIES = [("academic", "Academic"), ("non", "Non-academic"), ("all", "All")]
LEVELS = [("dikti", "Dikti"), ("international", "International"), ("national", "National"), ("regional", "Regional")]


@dataclass
class Win:
    proposal_no: str
    name: str
    end: object
    rank: str
    kind: str
    level: str
    amount: int  # for the whole team
    size: int  # whole team, also members the viewer may not see
    members: list
    semester: str  # odd or even
    year: int
    excluded: bool = False  # this way of taking part gets no incentive
    skipped: set = field(default_factory=set)  # NIM left out by hand

    @property
    def each(self):
        return Fraction(self.amount, self.size)

    @property
    def share(self):
        """The part of the members in view. Leaving one out does not raise the part of the others."""
        return self.each * len(self.payees)

    @property
    def payees(self):
        return [m for m in self.members if m.nim not in self.skipped]

    @property
    def category(self):
        return "non" if (self.members[0].category or "").strip().lower().startswith("non") else "academic"

    @property
    def programs(self):
        return sorted({m.program for m in self.members})


def chosen_category(request):
    chosen = request.GET.get("type")
    return chosen if chosen in dict(CATEGORIES) else "academic"


def split_category(wins, category):
    """(wins in the chosen category, the others)"""
    chosen = [w for w in wins if category in ("all", w.category)]
    return chosen, [w for w in wins if category not in ("all", w.category)]


class _Year:
    def __init__(self, year, rules_year=None):
        self.rules = IncentiveRules.for_year(rules_year or year)
        self.dates = SemesterDates.for_year(year)
        words = [re.escape(w.strip()) for w in self.rules.dikti.splitlines() if w.strip()]
        self.excluded = {v.casefold() for v in self.rules.excluded}
        self.dikti = re.compile(rf"(?<!\w)(?:{'|'.join(words)})(?!\w)", re.IGNORECASE) if words else None

    def level(self, row):
        if self.dikti and (self.dikti.search(row.competition or "") or self.dikti.search(row.organizer or "")):
            return "dikti"
        scope = (row.scope or "").lower()
        return "international" if "international" in scope else "national" if "national" in scope else "regional"


def winners(rows, sizes, rules_year=None):
    """One Win per winning proposal, newest first. rows are limited to what the viewer may see.

    rules_year values every win with the rules of that year instead of its own."""
    teams, years, found = defaultdict(list), {}, []
    for r in rows:
        if r.win and r.end:
            teams[r.proposal_no].append(r)
    skips = defaultdict(set)
    for number, nim in IncentiveSkip.objects.filter(proposal_no__in=list(teams)).values_list("proposal_no", "nim"):
        skips[number].add(nim)
    for number, members in teams.items():
        r = members[0]
        year = academic_year(r.end)
        y = years.get(year) or years.setdefault(year, _Year(year, rules_year))
        size = max(sizes.get(number, 0), len(members))
        told = (r.participant or "").lower()
        kind = "team" if told.startswith("team") or (not told and size > 1) else "individual"
        level = y.level(r)
        excluded = (r.represent or "").strip().casefold() in y.excluded
        amount = 0 if excluded else y.rules.amount(kind, level, r.rank)
        found.append(Win(
            number, r.competition, r.end, r.rank, kind, level, amount, size, members,
            "odd" if y.dates.odd_start <= r.end <= y.dates.odd_end else "even", year, excluded, skips[number],
        ))  # fmt: skip
    return sorted(found, key=lambda w: (-w.end.toordinal(), w.proposal_no))


@dataclass
class Line:
    """One student in one paid win: one row of a receipt."""

    win: Win
    member: object
    payout: object = None
    skipped: bool = False

    @property
    def key(self):
        return f"{self.win.proposal_no}|{self.member.nim}"

    @property
    def amount(self):
        return round(self.win.each)

    @property
    def changed(self):
        return self.payout is not None and self.payout.amount != self.amount


def lines(wins):
    """Every student who should receive money, oldest competition first, with the transfer if there was one."""
    paid = [w for w in wins if w.amount]
    done = {(p.proposal_no, p.nim): p for p in Payout.objects.filter(proposal_no__in=[w.proposal_no for w in paid])}
    found = [Line(w, m, done.get((w.proposal_no, m.nim)), m.nim in w.skipped) for w in paid for m in w.members]
    return sorted(found, key=lambda x: (x.member.name.casefold(), x.member.nim, x.win.end, x.win.proposal_no))


def per_program(wins):
    """{prodi: totals}. A team prize is divided equally over its members, so the prodi add up to the total."""
    table = {}
    for w in wins:
        for code in w.programs:
            t = table.setdefault(code, {"code": code, "faculty": next(m.faculty for m in w.members if m.program == code),
                                        "wins": 0, "individual": 0, "team": 0, "odd": 0, "even": 0, "total": 0})  # fmt: skip
            count = sum(m.program == code for m in w.payees)
            part = w.each * count
            t["wins"] += w.amount > 0 and count > 0
            for key in (w.kind, w.semester, "total"):
                t[key] += part
    return sorted(table.values(), key=lambda t: (-t["total"], t["code"]))


def per_rule(wins):
    """How the total is built up: wins and money per type, level and Juara."""
    order = {(k, l, r): i for i, (k, l, r) in enumerate((k, l, r) for k, _ in KINDS for l, _ in LEVELS for r in "123")}
    cells = defaultdict(lambda: [0, 0])
    for w in wins:
        cell = cells[w.kind, w.level, w.rank, w.amount]
        cell[0] += 1
        cell[1] += w.share
    return [
        {"kind": dict(KINDS)[k], "level": dict(LEVELS)[l], "rank": r, "amount": a, "wins": n, "total": total}
        for (k, l, r, a), (n, total) in sorted(cells.items(), key=lambda i: (order[i[0][:3]], i[0][3]))
    ]
