"""How many wins the next End RAKER file will probably show.

Two things are learned from last year, month by month:
1. how much a month grew between last year's file at this stage and last year's final file (late results);
2. for months still to come, how last year's months compare with this year's level so far.
With one previous year this is a projection with a range, not a trained model.
"""

from dataclasses import dataclass
from math import exp, sqrt

from imports.rebuild import academic_year
from results.access import load_snapshot_rows

from .compare import compare
from .filters import month_end, month_list, shift_year
from .metrics import count_by_month, group

MIN_WINS = 10  # fewer than this in either year is too little to project from
Z80 = 1.2816  # 80% range


@dataclass
class Forecast:
    horizon: object  # date of the file being predicted
    known_on: object  # date of last year's file at this stage
    days_ahead: int  # how much later in the year last year's file was made
    months: list  # (month, reported so far or None, expected, last year final)
    now: int
    expected: int
    low: int
    high: int
    last_year: int
    prodi: list

    def spread(self):
        return self.high / self.expected


def _project(now, before, final):
    """(expected per month, expected total, range factor). Lists hold one number per month; now is None if not reported."""
    reported = [i for i, n in enumerate(now) if n is not None]
    n, b, f = (sum(x[i] for i in reported) for x in (now, before, final))
    if n < MIN_WINS or b < MIN_WINS or f < b:
        return None
    level, months = n / b, []
    for i, value in enumerate(final):
        if now[i] is None:
            months.append(value * level)
        elif before[i] and final[i] >= before[i]:
            months.append(now[i] * final[i] / before[i])
        else:
            months.append(now[i] * f / b)
    late = max(sum(final) - b, 1)
    # Wins are counts, so each of the three counts adds its own share of chance.
    return months, sum(months), exp(Z80 * sqrt(1 / n + 1 / b + 1 / late))


def forecast(user, year_filters, coverage, rows):
    """None when this year is finished, or last year has no file at this stage plus a later one."""
    comparison = compare(user, year_filters, coverage)
    if not comparison or not comparison.known_on:
        return None
    year = year_filters.year
    later = [b for b in coverage.batches if academic_year(b.data_as_of) == year - 1 and b.data_as_of > comparison.known_on]
    if not later:
        return None
    final_batch = later[-1]
    horizon = shift_year(final_batch.data_as_of, 1)
    if horizon <= coverage.as_of:
        return None
    last_months = month_list(shift_year(year_filters.start, -1), final_batch.data_as_of)
    months = month_list(year_filters.start, horizon)
    final_rows = load_snapshot_rows(
        user, final_batch, year_filters.between(shift_year(year_filters.start, -1), final_batch.data_as_of)
    )
    reported = [m <= coverage.as_of and coverage.overlaps(m, month_end(m)) for m in months]

    def project(mine, before, final):
        now = [v if known else None for v, known in zip(count_by_month(mine, months), reported)]
        b, f = count_by_month(before, last_months), count_by_month(final, last_months)
        return now, f, _project(now, b, f)

    now, final, result = project(rows, comparison.rows, final_rows)
    if not result:
        return None
    expected, total, factor = result
    prodi = []
    totals, finals = group(rows, "program"), group(final_rows, "program")
    for code in sorted(set(totals) | set(finals)):
        pick = lambda source: [r for r in source if r.program == code]  # noqa: B023, E731
        _, last, own = project(pick(rows), pick(comparison.rows), pick(final_rows))
        item = {"code": code, "now": totals[code]["wins"] if code in totals else 0, "last_year": sum(last)}
        if own:
            item |= {"expected": round(own[1]), "low": round(own[1] / own[2]), "high": round(own[1] * own[2])}
        prodi.append(item)
    prodi.sort(key=lambda p: (-p.get("expected", 0), -p["now"], p["code"]))
    target = shift_year(coverage.as_of, -1)
    return Forecast(
        horizon=horizon, known_on=comparison.known_on, days_ahead=(comparison.known_on - target).days,
        months=list(zip(months, now, expected, final)), now=sum(v or 0 for v in now), expected=round(total),
        low=round(total / factor), high=round(total * factor), last_year=sum(final), prodi=prodi,
    )  # fmt: skip
