"""Compare with last year at the same stage.

Results are reported months late: for Aug - Nov 2025 the December file had 76 wins and the May file 126.
So an unfinished year is compared with what was known at about the same date a year earlier.
"""

from dataclasses import dataclass

from imports.rebuild import academic_year
from results.access import load_rows, load_snapshot_rows

from .filters import shift_year, year_label

MAX_STAGE_GAP_DAYS = 45


@dataclass
class Comparison:
    rows: list
    start: object
    end: object
    same_stage: bool
    known_on: object
    year: int
    final_rows: list

    @property
    def label(self):
        return year_label(self.year)

    @property
    def basis(self):
        if self.known_on:
            return f"{self.label} as known on {self.known_on.day} {self.known_on:%b %Y}"
        if self.same_stage:
            return f"{self.label}, final results"
        return f"{self.label} with late results included, so a drop is overstated"


def compare(user, filters, coverage):
    """Last year's rows for the same months, or None when no file covers them."""
    if not filters.year or not coverage.as_of or coverage.as_of < filters.start:
        return None
    end = min(filters.end, coverage.as_of)
    start, end = shift_year(filters.start, -1), shift_year(end, -1)
    if not coverage.overlaps(start, end):
        return None
    last_year = filters.between(start, end)
    final_rows = load_rows(user, last_year)
    year = filters.year - 1

    still_open = academic_year(coverage.as_of) == filters.year
    if not still_open:
        return Comparison(final_rows, start, end, True, None, year, final_rows)
    target = shift_year(coverage.as_of, -1)
    candidates = [
        b
        for b in coverage.batches
        if academic_year(b.data_as_of) == year
        and b.data_as_of >= end  # it must know all the months being compared
        and abs((b.data_as_of - target).days) <= MAX_STAGE_GAP_DAYS
    ]
    if candidates:
        batch = min(candidates, key=lambda b: abs((b.data_as_of - target).days))
        rows = load_snapshot_rows(user, batch, last_year)
        return Comparison(rows, start, end, True, batch.data_as_of, year, final_rows)
    return Comparison(final_rows, start, end, False, None, year, final_rows)
