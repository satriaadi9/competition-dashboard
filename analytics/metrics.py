"""Counting. One proposal is one entry; a proposal with Juara 1-3 is one win."""

from collections import defaultdict

RANKS = [("1", "Juara 1"), ("2", "Juara 2"), ("3", "Juara 3"), ("F", "Finalis"), ("P", "Peserta"), ("O", "Other")]


def percent(part, whole):
    return 100 * part / whole if whole else None


def summary(rows):
    entries = {r.proposal_no for r in rows}
    wins = {r.proposal_no for r in rows if r.win}
    return {
        "entries": len(entries),
        "wins": len(wins),
        "students": len({r.nim for r in rows}),
        "win_students": len({r.nim for r in rows if r.win}),
        "rate": percent(len(wins), len(entries)),
    }


def group(rows, key):
    """{value: summary}. key is an attribute name or a function."""
    get = key if callable(key) else lambda r: getattr(r, key)
    buckets = defaultdict(list)
    for r in rows:
        buckets[get(r)].append(r)
    return {k: summary(v) for k, v in buckets.items()}


def change(now, before):
    """Change in %, or None when there is nothing to compare with."""
    return 100 * (now - before) / before if before else None


def count_by_month(rows, months, wins_only=True):
    found = defaultdict(set)
    for r in rows:
        if r.end and (r.win or not wins_only):
            found[r.end.replace(day=1)].add(r.proposal_no)
    return [len(found[m]) for m in months]


def crosstab(rows, row_key, column_key):
    """{(row, column): number of proposals}"""
    cells = defaultdict(set)
    for r in rows:
        cells[getattr(r, row_key), getattr(r, column_key)].add(r.proposal_no)
    return {k: len(v) for k, v in cells.items()}
