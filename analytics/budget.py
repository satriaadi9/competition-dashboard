"""What the incentive may cost next academic year, per prodi.

Every imported year gives one estimate, and the budget is their average:
- a finished year counts as it is;
- the running year is completed first. Late results raise the reported months by as much as last year's grew,
  and the months still to come follow last year's pattern at this year's level (measured over all prodi,
  because one prodi has too few wins).
All wins are valued with the amounts and exclusions that apply next year, not those of their own year.
"""

import datetime as dt
from collections import defaultdict
from dataclasses import dataclass, field, replace
from math import ceil, sqrt

from results.access import EVERYONE, load_rows, team_sizes, visible_programs

from .compare import compare
from .filters import Filters, month_end, month_list
from .forecast import MIN_WINS, Z80
from .incentive import split_category, winners

FEW_WINS = 5  # a prodi with fewer paid wins in all years together is marked
ROUND_TO = 100_000


@dataclass
class _Part:
    """Wins of one prodi that count with the same weight."""

    odd: float = 0
    even: float = 0
    squares: float = 0  # for the range: few large prizes are less certain than many small ones

    @property
    def total(self):
        return self.odd + self.even


@dataclass
class Budget:
    year: int
    last: int | None = None  # finished year
    current: int | None = None  # running year, completed
    prodi: list = field(default_factory=list)
    total: dict = field(default_factory=dict)
    late: float = 1
    level: float = 1
    known_on: object = None
    unused: int | None = None  # running year that could not be completed
    missing: list = field(default_factory=list)  # months of the finished year without a file


def _by_prodi(wins):
    parts, faculties, counts = defaultdict(_Part), {}, defaultdict(int)
    for w in wins:
        mine = defaultdict(int)
        for m in w.payees:
            mine[m.program] += 1
            faculties[m.program] = m.faculty
        for code, people in mine.items():
            share, part = float(w.each * people), parts[code]
            setattr(part, w.semester, getattr(part, w.semester) + share)
            part.squares += share**2
            counts[code] += 1
    return parts, faculties, counts


def _only(wins, codes):
    """The same wins with the members of these prodi only. The prize is still divided over the whole team."""
    found = [replace(w, members=[m for m in w.members if m.program in codes]) for w in wins]
    return [w for w in found if w.payees]


def _money(wins):
    return float(sum(w.share for w in wins))


def budget(user, coverage, category, reserve=0):
    """None without a year to start from.

    The factors are measured over all prodi; the amounts are only of the prodi the user may see."""
    mine = set(visible_programs(user).values_list("code", flat=True))
    if not coverage.years():
        return None
    newest = coverage.years()[0]
    result = Budget(newest + 1)

    def whole(year):
        return Filters(year=year, start=dt.date(year, 8, 1), end=dt.date(year + 1, 7, 31))

    def paid(year):
        rows = load_rows(EVERYONE, whole(year))
        found = winners(rows, team_sizes({r.proposal_no for r in rows if r.win}), rules_year=result.year)
        return [w for w in split_category(found, category)[0] if w.amount and w.payees]

    finished = coverage.as_of >= dt.date(newest + 1, 5, 31)
    result.last = newest if finished else newest - 1 if newest - 1 in coverage.years() else None
    before = paid(result.last) if result.last else []
    running = [] if finished else paid(newest)
    later = []
    if not finished:
        result.unused = newest
        comparison = compare(EVERYONE, whole(newest), coverage)
        if result.last and comparison and comparison.known_on:
            end = comparison.end
            known = {r.proposal_no for r in comparison.rows if r.win}
            same = [w for w in before if w.end <= end]
            then = [w for w in same if w.proposal_no in known]
            if min(len(then), len(running)) >= MIN_WINS:
                later = [w for w in before if w.end > end]
                result.late, result.level = _money(same) / _money(then), _money(running) / _money(then)
                result.current, result.unused, result.known_on = newest, None, comparison.known_on
    before, running, later = (_only(wins, mine) for wins in (before, running, later))
    years = [y for y in (result.last, result.current) if y]
    if not years or not (before or running):
        return None
    if result.last:
        months = month_list(dt.date(result.last, 8, 1), dt.date(result.last + 1, 7, 31))
        result.missing = [m for m in months if not coverage.overlaps(m, month_end(m))]

    past, names, past_wins = _by_prodi(before)
    now, names_now, now_wins = _by_prodi(running)
    rest, *_ = _by_prodi(later)
    names |= names_now

    def line(code, past, now, rest, wins):
        estimates = []  # (odd, even, spread of one year, uncertainty of this estimate)
        if result.last:
            estimates.append((past.odd, past.even, past.squares, past.squares))
        if result.current:
            a, b = result.late, result.level
            estimates.append((now.odd * a + rest.odd * b, now.even * a + rest.even * b,
                              now.squares * a + rest.squares * b, now.squares * a**2 + rest.squares * b**2))  # fmt: skip
        n = len(estimates)
        odd, even, spread = (sum(e[i] for e in estimates) / n for i in range(3))
        margin = Z80 * sqrt(spread + sum(e[3] for e in estimates) / n**2)
        expected = odd + even
        return {
            "code": code, "last": past.total, "now": now.total, "current": sum(estimates[-1][:2]) if result.current else None,
            "odd": odd, "even": even, "expected": expected, "low": max(0, expected - margin), "high": expected + margin,
            "wins": wins, "few": wins < FEW_WINS,
        }  # fmt: skip

    for code in sorted(names):
        item = line(code, past[code], now[code], rest[code], past_wins[code] + now_wins[code])
        item["faculty"] = names[code]
        item["budget"] = ceil(round(item["expected"] * (100 + reserve) / 100) / ROUND_TO) * ROUND_TO
        result.prodi.append(item)
    result.prodi.sort(key=lambda p: (-p["budget"], p["code"]))

    def everyone(parts):
        return _Part(sum(p.odd for p in parts.values()), sum(p.even for p in parts.values()))

    def total_part(parts, wins):
        part = everyone(parts)
        part.squares = sum(float(w.share) ** 2 for w in wins)  # a team from several prodi is one win
        return part

    result.total = line("Total", total_part(past, before), total_part(now, running), total_part(rest, later), len(before) + len(running))
    result.total["budget"] = sum(p["budget"] for p in result.prodi)
    return result
