"""Fixed rules over the visible rows. Every result carries the numbers it is based on."""

import re
from collections import defaultdict

from .metrics import change, group, percent, summary

MIN_WINS_BEFORE = 3
SAME_EDITION = 270  # days: a start this much later is a newer edition


def steady_rate(wins, entries):
    """Win rate that trusts small numbers less, for ordering only: 30 of 32 ranks above 3 of 3."""
    return (wins + 1) / (entries + 2)


def competition_types(rows, rules):
    """Field and scope pairs, best record first."""
    found = []
    for (field, scope), s in group(rows, lambda r: (r.field or "Not stated", r.scope or "Not stated")).items():
        if s["entries"] >= rules.min_type_entries:
            found.append({"field": field, "scope": scope, **s})
    return sorted(found, key=lambda x: -steady_rate(x["wins"], x["entries"]))


def low_return_events(rows, rules):
    found = [
        {"name": name, **s}
        for name, s in group(rows, "competition").items()
        if s["entries"] >= rules.low_return_entries and s["rate"] < rules.low_return_rate
    ]
    return sorted(found, key=lambda x: -x["entries"])


def _students(rows):
    by_student = defaultdict(list)
    for r in rows:
        by_student[r.nim].append(r)
    for nim, mine in by_student.items():
        fields = defaultdict(int)
        for r in mine:
            fields[r.field or "Not stated"] += 1
        yield {
            "nim": nim,
            "name": mine[-1].name,
            "program": mine[-1].program,
            "entries": len(mine),
            "wins": sum(r.win for r in mine),
            "finals": sum(r.rank == "F" for r in mine),
            "field": max(fields, key=fields.get),
            "last": max((r.end for r in mine if r.end), default=None),
        }


def strong_students(rows, rules):
    found = [s for s in _students(rows) if s["wins"] >= rules.strong_student_wins]
    return sorted(found, key=lambda s: (-s["wins"], s["entries"], s["name"]))


def students_to_coach(rows, rules):
    found = [s for s in _students(rows) if s["entries"] >= rules.coach_student_entries and not s["wins"]]
    return sorted(found, key=lambda s: (-s["finals"], -s["entries"], s["name"]))


def prodi_attention(rows, before_rows, rules):
    now, before = group(rows, "program"), group(before_rows or [], "program")
    found = []
    for code in sorted(set(now) | set(before)):
        a, b = now.get(code) or summary([]), before.get(code) or summary([])
        drop = change(a["wins"], b["wins"])
        reasons = []
        if b["wins"] >= MIN_WINS_BEFORE and drop <= -rules.prodi_drop:
            reasons.append(f"Wins went from {b['wins']} to {a['wins']}")
        if a["entries"] >= rules.prodi_no_win_entries and not a["wins"]:
            reasons.append(f"No win from {a['entries']} entries")
        if reasons:
            found.append({"code": code, "reasons": reasons, "now": a, "before": b, "drop": drop})
    return sorted(found, key=lambda x: x["now"]["wins"] - x["before"]["wins"])


def supervisor_matches(rows, current_rows, administrative, rules, top=3):
    """Per field: supervisors with a record there, best record first, with their load this year."""
    teams = defaultdict(dict)
    for r in rows:
        for name in r.supervisors:
            if name not in administrative:
                teams[r.field or "Not stated", name][r.proposal_no] = r.win
    load = defaultdict(set)
    for r in current_rows:
        for name in r.supervisors:
            load[name].add(r.proposal_no)
    fields = defaultdict(list)
    for (field, name), results in teams.items():
        if len(results) >= rules.supervisor_teams and any(results.values()):
            wins = sum(results.values())
            fields[field].append(
                {"name": name, "teams": len(results), "wins": wins, "rate": percent(wins, len(results)),
                 "load": len(load[name])}
            )  # fmt: skip
    return [
        (field, sorted(people, key=lambda p: -steady_rate(p["wins"], p["teams"]))[:top]) for field, people in sorted(fields.items())
    ]


_PART = re.compile(r"[\s\-–:,(]*\b(?:kategori|cabang|divisi|bidang)\b.*$", re.IGNORECASE)
_EDITION = re.compile(r"\b(?:19|20)\d\d\b|\bvol(?:ume)?\b\.?\s*[\divxl.]+", re.IGNORECASE)


def event_key(name):
    """Same event whatever its category, year or volume: 'Lomba X 2026 Kategori Poster' -> 'lomba x'."""
    short = _EDITION.sub(" ", _PART.sub("", name))
    return re.sub(r"\W+", " ", short).strip().casefold() or name.casefold()


def add_months(date, months):
    month = date.month - 1 + months
    year, month = date.year + month // 12, month % 12 + 1
    last = [31, 29 if year % 4 == 0 and (year % 100 or year % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1]
    return date.replace(year=year, month=month, day=min(date.day, last))


def to_prepare(rows, today, rules):
    """Competitions held a year ago that should come back soon, in steps of one month: [(until, high win rate, others)]."""
    events = defaultdict(list)
    for r in rows:
        if r.start and r.competition:
            events[event_key(r.competition)].append(r)
    limits = [add_months(today, n) for n in range(1, rules.prepare_months + 1)]
    steps = [[] for _ in limits]
    for mine in events.values():
        newest = max(r.start for r in mine)
        due = [r for r in mine if today <= add_months(r.start, 12) <= limits[-1] and (newest - r.start).days < SAME_EDITION]
        if not due:
            continue
        first = min(r.start for r in due)
        expected = add_months(first, 12)
        names = sorted({r.competition for r in due})
        step = next(i for i, limit in enumerate(limits) if expected <= limit)
        steps[step].append({
            "name": names[0] if len(names) == 1 else (_PART.sub("", names[0]).strip() or names[0]), "names": names,
            "expected": expected, "days": (expected - today).days, "last": first,
            "fields": sorted({r.field or "Not stated" for r in due}), "scopes": sorted({r.scope for r in due}),
            "programs": sorted({r.program for r in due}), "supervisors": sorted({s for r in due for s in r.supervisors}),
            **summary(due),
        })  # fmt: skip
    result = []
    for limit, found in zip(limits, steps):
        found.sort(key=lambda e: (-steady_rate(e["wins"], e["entries"]), e["expected"], e["name"]))
        high = [e for e in found if e["wins"] and e["rate"] >= rules.prepare_rate]
        result.append((limit, high, [e for e in found if e not in high]))
    return result
