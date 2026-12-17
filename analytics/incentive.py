"""What the winners receive under the incentive rules. Calculated from results, not from payments."""

import re
from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction

from imports.rebuild import academic_year

from .models import IncentiveRules, SemesterDates

KINDS = [("individual", "Individual"), ("team", "Team")]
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

    @property
    def each(self):
        return Fraction(self.amount, self.size)

    @property
    def share(self):
        """The part of the members in view."""
        return self.each * len(self.members)

    @property
    def programs(self):
        return sorted({m.program for m in self.members})


class _Year:
    def __init__(self, year):
        self.rules = IncentiveRules.for_year(year)
        self.dates = SemesterDates.for_year(year)
        words = [re.escape(w.strip()) for w in self.rules.dikti.splitlines() if w.strip()]
        self.dikti = re.compile(rf"(?<!\w)(?:{'|'.join(words)})(?!\w)", re.IGNORECASE) if words else None

    def level(self, row):
        if self.dikti and (self.dikti.search(row.competition or "") or self.dikti.search(row.organizer or "")):
            return "dikti"
        scope = (row.scope or "").lower()
        return "international" if "international" in scope else "national" if "national" in scope else "regional"


def winners(rows, sizes):
    """One Win per winning proposal, newest first. rows are limited to what the viewer may see."""
    teams, years, found = defaultdict(list), {}, []
    for r in rows:
        if r.win and r.end:
            teams[r.proposal_no].append(r)
    for number, members in teams.items():
        r = members[0]
        year = academic_year(r.end)
        y = years.get(year) or years.setdefault(year, _Year(year))
        size = max(sizes.get(number, 0), len(members))
        told = (r.participant or "").lower()
        kind = "team" if told.startswith("team") or (not told and size > 1) else "individual"
        level = y.level(r)
        found.append(Win(
            number, r.competition, r.end, r.rank, kind, level, y.rules.amount(kind, level, r.rank), size, members,
            "odd" if y.dates.odd_start <= r.end <= y.dates.odd_end else "even",
        ))  # fmt: skip
    return sorted(found, key=lambda w: (-w.end.toordinal(), w.proposal_no))


def per_program(wins):
    """{prodi: totals}. A team prize is divided equally over its members, so the prodi add up to the total."""
    table = {}
    for w in wins:
        for code in w.programs:
            t = table.setdefault(code, {"code": code, "faculty": next(m.faculty for m in w.members if m.program == code),
                                        "wins": 0, "individual": 0, "team": 0, "odd": 0, "even": 0, "total": 0})  # fmt: skip
            part = w.each * sum(m.program == code for m in w.members)
            t["wins"] += w.amount > 0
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
