import datetime as dt
from collections import Counter, defaultdict
from dataclasses import replace

from django.core.paginator import Paginator
from django.db.models import Q
from django.http import Http404
from django.shortcuts import render
from django.utils import timezone

from accounts.middleware import superadmin_required
from catalog.models import ActiveStudents, Supervisor
from results.access import filtered_entries, load_rows, team_sizes, uc_totals, visible_entries

from . import incentive as money
from . import recommend
from .budget import FEW_WINS, budget
from .compare import compare
from .forecast import MIN_WINS, forecast
from .filters import FilterBar, month_end, month_list, semesters, shift_year, year_label
from .metrics import RANKS, change, count_by_month, crosstab, group, percent, summary
from .models import IncentiveRules, RuleSettings


def short(text):
    return (text or "Not stated").removeprefix("External ")


def chart(title, note, spec, head=None, rows=None):
    """A chart and the same numbers as a table."""
    return {"title": title, "note": note, "spec": spec, "head": head, "rows": rows}


def tiles(now, comparison):
    before = summary(comparison.rows) if comparison else None
    items = []
    for key, label in (
        ("wins", "Wins"), ("win_students", "Winning students"), ("entries", "Entries"), ("rate", "Win rate"),
    ):  # fmt: skip
        tile = {"label": label, "value": now[key], "is_rate": key == "rate", "before": None}
        if before and before[key] is not None:
            tile["before"] = before[key]
            if key == "rate":
                tile["delta"] = now[key] - before[key] if now[key] is not None else None
            else:
                tile["delta"] = change(now[key], before[key])
        items.append(tile)
    return items


def monthly_chart(bar, rows, comparison, wins_only=True):
    f, coverage = bar.filters, bar.coverage
    if f.year:
        # Months that have not been reported yet say nothing, so the chart stops at the newest file.
        months = month_list(f.start, min(f.end, coverage.as_of) if coverage.as_of >= f.start else f.end)
    elif coverage.first() and coverage.as_of:
        months = month_list(coverage.first(), coverage.as_of)
    else:
        return None
    covered = [coverage.overlaps(m, month_end(m)) for m in months]
    now = [v if c else None for v, c in zip(count_by_month(rows, months, wins_only), covered)]
    series = [{"name": year_label(f.year) if f.year else ("Wins" if wins_only else "Entries"), "data": now}]
    note = (
        "Wins by the month the competition ended. One proposal is one win."
        if wins_only
        else "Teams or individuals that took part, by the month the competition ended."
    )
    if comparison:
        earlier = [shift_year(m, -1) for m in months]
        counts = count_by_month(comparison.rows, earlier, wins_only)
        shown = [
            v if m <= comparison.end and coverage.overlaps(m, month_end(m)) else None for v, m in zip(counts, earlier)
        ]
        series.insert(0, {"name": comparison.label, "data": shown, "muted": True})
        note += f" {comparison.basis}."
    labels = [f"{m:%b}" if f.year else f"{m:%b %Y}" for m in months]
    table = [
        [f"{m:%B %Y}", *("no data" if s["data"][i] is None else s["data"][i] for s in series)]
        for i, m in enumerate(months)
    ]
    return chart(
        "Wins per month" if wins_only else "Entries per month", note, {"type": "columns", "categories": labels, "series": series},
        ["Month", *(s["name"] for s in series)], table,
    )  # fmt: skip


FEW = 5  # a win rate from fewer entries than this is drawn in grey


def rate_chart(title, rows, key):
    average = summary(rows)["rate"]
    items = sorted(group(rows, key).items(), key=lambda i: (-(i[1]["rate"] or 0), -i[1]["entries"]))
    return chart(
        title,
        "Share of entries that won Juara 1-3, with the number of entries in brackets."
        + (f" Grey: fewer than {FEW} entries, too few to judge." if any(s["entries"] < FEW for _, s in items) else ""),
        {
            "type": "bars",
            "percent": True,
            "name": "Win rate",
            "line": {"value": round(average, 1), "name": f"All entries {average:.0f}%"},
            "faded": [s["entries"] < FEW for _, s in items],
            "categories": [f"{short(k)} ({s['entries']})" for k, s in items],
            "data": [round(s["rate"], 1) for _, s in items],
            "notes": [f"{s['wins']} wins from {s['entries']} entries" for _, s in items],
        },
        [title.split(" by ")[-1].capitalize(), "Entries", "Wins", "Win rate"],
        [[short(k), s["entries"], s["wins"], f"{s['rate']:.0f}%"] for k, s in items]
        + [["All entries", summary(rows)["entries"], summary(rows)["wins"], f"{average:.0f}%"]],
    )


def prodi_chart(rows):
    items = sorted(group(rows, "program").items(), key=lambda i: (-i[1]["wins"], -i[1]["entries"], i[0]))
    if len(items) < 2:
        return None
    return chart(
        "Wins per prodi", "A team from several prodi counts once for each of them.",
        {"type": "bars", "name": "Wins", "categories": [k for k, _ in items], "data": [s["wins"] for _, s in items],
         "notes": [f"{s['entries']} entries, win rate {s['rate']:.0f}%" for _, s in items]},
        ["Prodi", "Wins", "Entries", "Win rate"],
        [[k, s["wins"], s["entries"], f"{s['rate']:.0f}%"] for k, s in items],
    )  # fmt: skip


def batch_chart(rows):
    items = sorted(group(rows, "batch").items())
    if not items:
        return None
    return chart(
        "Students per batch", "Batch comes from digits 7-8 of the NIM. Each student counts once.",
        {"type": "columns", "labels": True, "categories": [k for k, _ in items],
         "series": [{"name": "Took part", "data": [s["students"] for _, s in items], "muted": True},
                    {"name": "Won", "data": [s["win_students"] for _, s in items]}]},
        ["Batch", "Took part", "Won"], [[k, s["students"], s["win_students"]] for k, s in items],
    )  # fmt: skip


def batch_by_prodi(rows):
    """Heatmap of winning students for every prodi and batch."""
    cells = {}
    for r in rows:
        took, won = cells.setdefault((r.program, r.batch), (set(), set()))
        took.add(r.nim)
        if r.win:
            won.add(r.nim)
    wins = {k: s["wins"] for k, s in group(rows, "program").items()}
    codes = sorted(wins, key=lambda c: (-wins[c], c))
    batches = sorted({b for _, b in cells})
    if len(codes) < 2:
        return None
    return chart(
        "Winning students per prodi and batch", "Empty means nobody from that batch took part. 0 means they took part but did not win.",
        {"type": "heatmap", "unit": "Winning students", "columns": batches, "rows": codes,
         "cells": [[x, y, len(cells[c, b][1]), f"{len(cells[c, b][1])} of {len(cells[c, b][0])} students who took part won"]
                   for y, c in enumerate(codes) for x, b in enumerate(batches) if (c, b) in cells]},
        ["Prodi", *batches],
        [[c, *(f"{len(cells[c, b][1])} of {len(cells[c, b][0])}" if (c, b) in cells else "" for b in batches)] for c in codes],
    )  # fmt: skip


def type_chart(types):
    """Win rate for every cabang and scope that has enough entries."""
    if not types:
        return None
    total = {}
    for t in types:
        won, entered = total.get(t["field"], (0, 0))
        total[t["field"]] = won + t["wins"], entered + t["entries"]
    fields = sorted(total, key=lambda f: -total[f][0] / total[f][1])
    scopes = sorted({t["scope"] for t in types})
    found = {(t["field"], t["scope"]): t for t in types}
    text = {k: f"{t['wins']} wins from {t['entries']} entries" for k, t in found.items()}
    return chart(
        "Where entries turn into wins", "Win rate per cabang and scope, best cabang first. Empty means too few entries to judge.",
        {"type": "heatmap", "percent": True, "unit": "Win rate", "columns": [short(s) for s in scopes], "rows": fields,
         "cells": [[x, y, round(found[f, s]["rate"]), text[f, s]]
                   for y, f in enumerate(fields) for x, s in enumerate(scopes) if (f, s) in found]},
        ["Cabang", *(short(s) for s in scopes)], [[f, *(text.get((f, s), "") for s in scopes)] for f in fields],
    )  # fmt: skip


def rank_by_scope(rows):
    cells = crosstab(rows, "rank", "scope")
    scopes = sorted({s for _, s in cells}, key=lambda s: (-sum(v for (_, x), v in cells.items() if x == s), s or ""))
    table = []
    for code, label in RANKS:
        values = [cells.get((code, s), 0) for s in scopes]
        if any(values):
            table.append((label, values, sum(values)))
    by_scope = group(rows, "scope")
    return {
        "scopes": [short(s) for s in scopes],
        "rows": table,
        "totals": [by_scope[s]["entries"] for s in scopes],
        "rates": [by_scope[s]["rate"] for s in scopes],
    }


def page(request, template, bar, **context):
    return render(request, template, {"bar": bar, "qs": bar.query(), **context})


def year_forecast(bar, viewer):
    """Forecast for the newest year with the chosen unit and dimensions, whatever period is chosen."""
    if not bar.years:
        return None
    year = bar.years[0]
    whole = replace(bar.filters, year=year, span="full", start=dt.date(year, 8, 1), end=dt.date(year + 1, 7, 31))
    return forecast(viewer, whole, bar.coverage, load_rows(viewer, whole))


def forecast_page(request):
    bar = FilterBar(request)
    f = year_forecast(bar, request.viewer)
    cumulative = monthly = None
    if f:
        this, last = year_label(bar.years[0]), year_label(bar.years[0] - 1)
        labels = [f"{m:%b}" for m, *_ in f.months]
        sums, now, expected, final = [], 0, 0, 0
        for _, n, e, l in f.months:
            now, expected, final = (now + n if n is not None and now is not None else None), expected + e, final + l
            sums.append((now, expected, final))
        spread = f.spread()
        cumulative = chart(
            "Wins added up over the year",
            f"Dashed: expected once late results are in. Shaded: 80% range. {last} is the file of "
            f"{shift_year(f.horizon, -1).day} {shift_year(f.horizon, -1):%b %Y}.",
            {"type": "lines", "categories": labels, "reported": [s[0] for s in sums],
             "expected": [round(s[1]) for s in sums], "low": [round(s[1] / spread) for s in sums],
             "high": [round(s[1] * spread) for s in sums], "last": [s[2] for s in sums],
             "names": {"reported": f"{this} reported so far", "expected": f"{this} expected", "last": last}},
            ["Month", "Reported so far", "Expected", "Low", "High", last],
            [[m, "no data" if s[0] is None else s[0], round(s[1]), round(s[1] / spread), round(s[1] * spread), s[2]]
             for m, s in zip(labels, sums)],
        )  # fmt: skip
        monthly = chart(
            "Expected wins per month",
            "Months already reported still grow, because results come in late. Later months follow last year's pattern.",
            {"type": "columns", "categories": labels,
             "series": [{"name": last, "data": [l for *_, l in f.months], "muted": True},
                        {"name": f"{this} expected", "data": [round(e) for _, _, e, _ in f.months]}]},
            ["Month", last, "Reported so far", "Expected"],
            [[f"{m:%B %Y}", l, "no data" if n is None else n, round(e)] for m, n, e, l in f.months],
        )  # fmt: skip
    return page(
        request, "analytics/forecast.html", bar, f=f, cumulative=cumulative, monthly=monthly, min_wins=MIN_WINS,
        latest=year_label(bar.years[0]) if bar.years else "", before=year_label(bar.years[0] - 1) if bar.years else "",
    )  # fmt: skip


def overview(request):
    bar = FilterBar(request)
    f = bar.filters
    rows = load_rows(request.viewer, f)
    comparison = compare(request.viewer, f, bar.coverage)
    now = summary(rows)
    late = None
    if comparison and comparison.known_on:
        final = summary(comparison.final_rows)["wins"]
        known = summary(comparison.rows)["wins"]
        if final > known:
            late = {"known": known, "final": final}
    prepare = recommend.to_prepare(load_rows(request.viewer, f.all_time()), timezone.localdate(), RuleSettings.load())
    faculties = sorted(group(rows, "faculty").items(), key=lambda i: (-i[1]["wins"], -i[1]["entries"]))
    benchmark = None
    if not request.viewer.is_superadmin or bar.unit:
        benchmark = {"uc": uc_totals(f), "mine": now}
    return page(
        request, "analytics/overview.html", bar, now=now, tiles=tiles(now, comparison), comparison=comparison,
        prepare=prepare if any(high for _, high, _ in prepare) else None,
        late=late, monthly=monthly_chart(bar, rows, comparison), ranks=rank_by_scope(rows), benchmark=benchmark,
        faculties=faculties if len(faculties) > 1 else None,
        forecast=year_forecast(bar, request.viewer) if bar.years and f.year == bar.years[0] and f.span == "full" else None,
        entries_monthly=monthly_chart(bar, rows, comparison, wins_only=False), by_prodi=prodi_chart(rows),
        by_batch=batch_chart(rows), by_field=rate_chart("Win rate by cabang", rows, "field") if rows else None,
        by_scope=rate_chart("Win rate by scope", rows, "scope") if rows else None,
    )  # fmt: skip


def prodi(request):
    bar = FilterBar(request)
    f = bar.filters
    rows = load_rows(request.viewer, f)
    comparison = compare(request.viewer, f, bar.coverage)
    now = group(rows, "program")
    before = group(comparison.rows, "program") if comparison else {}
    faculty = {p.code: p.faculty.name for p in bar.programs}
    heads = dict(ActiveStudents.objects.filter(year=f.year or 0).values_list("program__code", "count"))
    empty = summary([])
    table = []
    for code in set(now) | set(before):
        a, b = now.get(code, empty), before.get(code, empty)
        table.append(
            {"code": code, "faculty": faculty.get(code, ""), **a, "before": b["wins"], "diff": a["wins"] - b["wins"],
             "joined": percent(a["students"], heads.get(code))}
        )  # fmt: skip
    table.sort(key=lambda r: (-r["wins"], -r["entries"], r["code"]))

    growth = heat = fields = None
    if len(table) > 1:
        series_name = year_label(f.year) if f.year else "Wins"
        growth = chart(
            "Wins per prodi",
            "A team from several prodi counts once for each of them, so this adds up to more than the total."
            + (f" {comparison.basis}." if comparison else ""),
            {
                "type": "dumbbell" if comparison else "bars",
                "categories": [r["code"] for r in table],
                "data": [r["wins"] for r in table],
                "before": [r["before"] for r in table],
                "name": series_name,
                "before_name": comparison.label if comparison else "",
                "notes": [f"{r['wins']} wins from {r['entries']} entries" for r in table],
            },
        )
        cells = crosstab([r for r in rows if r.win], "program", "field")
        entered = crosstab(rows, "program", "field")
        totals = Counter()
        for (_, name), n in cells.items():
            totals[name] += n
        names = sorted({c for _, c in entered}, key=lambda n: (-totals[n], n or ""))
        codes = [r["code"] for r in table if r["entries"]]
        heat = chart(
            "Wins per prodi and cabang",
            "Empty means no entry. 0 means they entered but did not win.",
            {
                "type": "heatmap",
                "unit": "Wins",
                "columns": [short(n) for n in names],
                "rows": codes,
                "cells": [
                    [x, y, cells.get((c, n), 0), f"{cells.get((c, n), 0)} wins from {entered[c, n]} entries"]
                    for y, c in enumerate(codes)
                    for x, n in enumerate(names)
                    if (c, n) in entered
                ],
            },
            ["Prodi", *(short(n) for n in names)],
            [[c, *(f"{cells.get((c, n), 0)} of {entered[c, n]}" if (c, n) in entered else "" for n in names)]
             for c in codes],
        )  # fmt: skip
    else:
        uc = uc_totals(f)["fields"]
        mine = group(rows, "field")
        fields = [
            {"name": k, **s, "uc_rate": percent(uc[k][1], uc[k][0]) if k in uc else None}
            for k, s in sorted(mine.items(), key=lambda i: -i[1]["entries"])
        ]
    return page(
        request, "analytics/prodi.html", bar, table=table, comparison=comparison, growth=growth, heat=heat,
        fields=fields, has_heads=bool(heads), by_batch=batch_chart(rows), batch_heat=batch_by_prodi(rows),
        batches=sorted(group(rows, "batch").items(), reverse=True),
    )  # fmt: skip


EVENT_SORTS = {
    "entries": lambda e: (-e["entries"], e["name"]),
    "wins": lambda e: (-e["wins"], -e["rate"], e["name"]),
    "rate": lambda e: (-e["rate"], -e["entries"], e["name"]),
    "name": lambda e: e["name"].lower(),
}


def competitions(request):
    bar = FilterBar(request)
    rows = load_rows(request.viewer, bar.filters)
    scopes, fields = defaultdict(set), defaultdict(set)  # entries of one competition can disagree: show all
    for r in rows:
        scopes[r.competition].add(short(r.scope))
        fields[r.competition].add(r.field or "Not stated")
    events = [
        {"name": name, "scope": ", ".join(sorted(scopes[name])), "field": ", ".join(sorted(fields[name])), **s}
        for name, s in group(rows, "competition").items()
    ]
    search = request.GET.get("q", "").strip()
    if search:
        events = [e for e in events if search.lower() in e["name"].lower()]
    sort = request.GET.get("sort") if request.GET.get("sort") in EVENT_SORTS else "entries"
    events.sort(key=EVENT_SORTS[sort])
    others = [(label, sorted(group(rows, key).items(), key=lambda i: -i[1]["entries"]))
              for key, label in (("form", "Online or offline"), ("represent", "Represent"))]  # fmt: skip
    return page(
        request, "analytics/competitions.html", bar,
        by_field=rate_chart("Win rate by cabang", rows, "field") if rows else None,
        by_scope=rate_chart("Win rate by scope", rows, "scope") if rows else None,
        others=others, events=Paginator(events, 50).get_page(request.GET.get("page")), search=search, sort=sort,
    )  # fmt: skip


def students(request):
    bar = FilterBar(request)
    rows = load_rows(request.viewer, bar.filters)
    people = {}
    for r in rows:
        p = people.setdefault(
            r.nim, {"nim": r.nim, "name": r.name, "program": r.program, "entries": 0, "wins": 0, "first": 0, "credit": 0}
        )
        p["entries"] += 1
        p["wins"] += r.win
        p["first"] += r.rank == "1"
        p["credit"] += r.credit
    ranked = sorted(people.values(), key=lambda p: (-p["wins"], -p["first"], -p["credit"], p["name"]))
    for place, p in enumerate(ranked, start=1):
        p["place"] = place
    counts = Counter(min(p["entries"], 6) for p in people.values())
    labels = ["1", "2", "3", "4", "5", "6 or more"]
    spread = chart(
        "How often students take part", "Number of students by how many entries they have in this period.",
        {"type": "columns", "categories": labels,
         "series": [{"name": "Students", "data": [counts[i] for i in range(1, 7)]}], "labels": True},
        ["Entries per student", "Students"], [[label, counts[i]] for i, label in enumerate(labels, start=1)],
    ) if people else None  # fmt: skip
    search = request.GET.get("q", "").strip()
    if search:
        ranked = [p for p in ranked if search.lower() in p["name"].lower() or search in p["nim"]]
    return page(
        request, "analytics/students.html", bar, spread=spread, total=len(people), search=search,
        people=Paginator(ranked, 50).get_page(request.GET.get("page")),
    )  # fmt: skip


def student(request, nim):
    entries = list(visible_entries(request.viewer).filter(student__nim=nim).order_by("-proposal__end_date"))
    if not entries:
        raise Http404
    return render(
        request, "analytics/student.html",
        {"student": entries[0].student, "program": entries[0].program, "entries": entries,
         "wins": sum(e.proposal.is_win for e in entries), "credit": sum(e.proposal.credit or 0 for e in entries)},
    )  # fmt: skip


def supervisors(request):
    bar = FilterBar(request)
    rows = load_rows(request.viewer, bar.filters)
    administrative = set(Supervisor.objects.filter(is_administrative=True).values_list("name", flat=True))
    people = {}
    for r in rows:
        for name in r.supervisors:
            people.setdefault(name, []).append(r)
    table = []
    for name, mine in people.items():
        fields = group(mine, "field")
        table.append(
            {"name": name, "administrative": name in administrative, **summary(mine),
             "fields": ", ".join(short(f) for f in sorted(fields, key=lambda k: -fields[k]["entries"])[:3])}
        )  # fmt: skip
    table.sort(key=lambda s: (-s["entries"], s["name"]))
    top = [s for s in table if not s["administrative"]][:15]
    load = chart(
        "Busiest supervisors", "Entries supervised in this period, as supervisor 1 or 2. First 15 shown.",
        {"type": "bars", "name": "Entries", "categories": [s["name"] for s in top], "data": [s["entries"] for s in top],
         "notes": [f"{s['wins']} wins, win rate {s['rate']:.0f}%" for s in top]},
    ) if top else None  # fmt: skip
    search = request.GET.get("q", "").strip()
    if search:
        table = [s for s in table if search.lower() in s["name"].lower()]
    return page(
        request, "analytics/supervisors.html", bar, load=load, search=search, total=len(people),
        people=Paginator(table, 50).get_page(request.GET.get("page")),
    )  # fmt: skip


def simkatmawa(request):
    bar = FilterBar(request)
    rows = load_rows(request.viewer, bar.filters)
    scopes = sorted({r.scope for r in rows}, key=lambda s: (["International", "National", "Regional"].index(short(s))
                    if short(s) in ("International", "National", "Regional") else 9, s))  # fmt: skip
    ranks = [(c, label) for c, label in RANKS if c != "O" or any(r.rank == "O" for r in rows)]
    table = []
    for name in sorted({r.simkatmawa for r in rows}):
        mine = [r for r in rows if r.simkatmawa == name]
        cells = crosstab(mine, "scope", "rank")
        table.append((name or "Not stated in the file", [[cells.get((s, c), 0) for c, _ in ranks] for s in scopes], summary(mine)))
    cells = crosstab(rows, "scope", "rank")
    total = [[cells.get((s, c), 0) for c, _ in ranks] for s in scopes]
    return page(
        request, "analytics/simkatmawa.html", bar, scopes=[short(s) for s in scopes],
        ranks=ranks, table=table, total=total, all=summary(rows),
    )  # fmt: skip


def incentive_wins(request):
    """Filter bar and wins for the Incentive page and its export, so both always match."""
    bar = FilterBar(request, with_rank=True)
    rows = load_rows(request.viewer, replace(bar.filters, category=""))  # its own choice, below
    wins = money.winners(rows, team_sizes({r.proposal_no for r in rows if r.win}))
    kind = request.GET.get("kind", "")
    kind = kind if kind in dict(money.KINDS) else ""
    wins = [w for w in wins if not kind or w.kind == kind]
    category = money.chosen_category(request)
    return bar, *money.split_category(wins, category), kind, category


def incentive(request):
    bar, wins, others, kind, category = incentive_wins(request)
    hidden = [w for w in others if w.amount and w.payees]
    prodi = money.per_program(wins)
    paid = [w for w in wins if w.amount and w.payees]
    sent = defaultdict(int)
    for line in money.lines(wins):
        if line.payout:
            sent[line.member.program] += line.payout.amount
    for p in prodi:
        p["sent"] = sent[p["code"]]
    total = {k: sum(p[k] for p in prodi) for k in ("individual", "team", "odd", "even", "total", "sent")}
    million = lambda v: round(float(v) / 1_000_000, 1)  # noqa: E731
    shown = [p for p in prodi if p["total"]]
    by_prodi = by_month = None
    if len(shown) > 1:
        by_prodi = chart(
            "Incentive per prodi", "In million rupiah. A team prize is divided equally over its members.",
            {"type": "bars", "decimals": 1, "name": "Million rupiah", "categories": [p["code"] for p in shown],
             "data": [million(p["total"]) for p in shown], "notes": [f"{p['wins']} wins with an incentive" for p in shown]},
        )  # fmt: skip
    if paid:
        sums = defaultdict(int)
        for w in paid:
            sums[w.end.replace(day=1)] += w.share
        months = month_list(min(sums), max(sums))
        by_month = chart(
            "Incentive per month", "In million rupiah, by the month the competition ended.",
            {"type": "columns", "categories": [f"{m:%b}" if bar.filters.year else f"{m:%b %Y}" for m in months],
             "series": [{"name": "Million rupiah", "data": [million(sums[m]) for m in months]}]},
            ["Month", "Rupiah"], [[f"{m:%B %Y}", f"{round(sums[m]):,}".replace(",", ".")] for m in months],
        )  # fmt: skip
    return page(
        request, "analytics/incentive.html", bar, prodi=prodi, total=total, paid=len(paid), wins=len(wins),
        excluded=sum(w.excluded for w in wins), skipped=sum(len(w.members) - len(w.payees) for w in wins if w.amount), unpaid=sum(not w.amount and not w.excluded for w in wins), dikti=sum(w.level == "dikti" for w in wins), rules=money.per_rule(paid),
        by_prodi=by_prodi, by_month=by_month, ranks=RANKS[:3], kinds=money.KINDS, kind=kind,
        categories=money.CATEGORIES, category=category, hidden=len(hidden), hidden_total=round(sum(w.share for w in hidden)),
        levels=dict(money.LEVELS), mixed=any(w.size > len(w.members) for w in paid),
        page=Paginator(paid, 50).get_page(request.GET.get("page")),
    )  # fmt: skip


def incentive_budget(request):
    """Budget, filter bar and choices for the page and its export, so both always match. Superadmin only."""
    bar, category = FilterBar(request), money.chosen_category(request)
    text = request.GET.get("reserve", "")
    reserve = min(int(text), 100) if text.isascii() and text.isdecimal() and len(text) < 5 else 0
    return bar, category, reserve, budget(request.viewer, bar.coverage, category, reserve)


@superadmin_required
def budget_page(request):
    bar, category, reserve, b = incentive_budget(request)
    by_prodi = None
    if b:
        shown = [p for p in b.prodi if p["budget"]]
        million = lambda v: round(v / 1_000_000, 1)  # noqa: E731
        by_prodi = chart(
            f"Budget per prodi, {year_label(b.year)}", "In million rupiah.",
            {"type": "bars", "decimals": 1, "name": "Million rupiah", "categories": [p["code"] for p in shown],
             "data": [million(p["budget"]) for p in shown],
             "notes": [f"80% range {million(p['low'])} to {million(p['high'])}" for p in shown]},
        )  # fmt: skip
    label = lambda year: year_label(year) if year else ""  # noqa: E731
    return page(
        request, "analytics/budget.html", bar, b=b, by_prodi=by_prodi, category=category, categories=money.CATEGORIES, reserve=reserve,
        year=label(b and b.year), last=label(b and b.last), current=label(b and b.current), unused=label(b and b.unused),
        late=round((b.late - 1) * 100) if b else 0, level=round(b.level * 100) if b else 0, few=FEW_WINS, min_wins=MIN_WINS,
        excluded=IncentiveRules.for_year(b.year).excluded if b else [],
    )  # fmt: skip


def recommendations(request):
    bar = FilterBar(request, default_all=True)
    viewer, rules = request.viewer, RuleSettings.load()
    everything = bar.filters.all_time()
    rows = load_rows(viewer, everything)
    current = latest = comparison = None
    judged_rows = []
    state = semesters(bar.coverage)
    finished = state.finished
    if bar.years:
        year = bar.years[0]
        latest = year_label(year)
        this_year = replace(everything, year=year, start=dt.date(year, 8, 1), end=dt.date(year + 1, 7, 31))
        current = load_rows(viewer, this_year)
    if finished:
        # A prodi is only judged on a semester that has ended, against the same semester at the same stage.
        judged = replace(everything, year=finished.year, start=finished.start, end=finished.end)
        judged_rows = load_rows(viewer, judged)
        comparison = compare(viewer, judged, bar.coverage)
        if comparison and not comparison.same_stage:
            comparison = None
    administrative = set(Supervisor.objects.filter(is_administrative=True).values_list("name", flat=True))
    types = recommend.competition_types(rows, rules)
    strong, coach = recommend.strong_students(rows, rules), recommend.students_to_coach(rows, rules)
    low = recommend.low_return_events(rows, rules)
    attention = recommend.prodi_attention(judged_rows, comparison.rows if comparison else [], rules)
    matches = recommend.supervisor_matches(rows, current or [], administrative, rules)

    drop_chart = low_chart = student_chart = load_chart = None
    if attention and comparison:
        drop_chart = chart(
            "Wins then and now", "Only the prodi in the list.",
            {"type": "dumbbell", "categories": [a["code"] for a in attention], "name": year_label(finished.year),
             "before_name": comparison.label, "data": [a["now"]["wins"] for a in attention],
             "before": [a["before"]["wins"] for a in attention],
             "notes": [f"{a['now']['entries']} entries now, {a['before']['entries']} before" for a in attention]},
        )  # fmt: skip
    if low:
        low_chart = chart(
            "Entries spent on them", "Number of entries per competition.",
            {"type": "bars", "name": "Entries", "categories": [e["name"] for e in low], "data": [e["entries"] for e in low],
             "notes": [f"{e['wins']} wins" for e in low]},
        )  # fmt: skip
    a, b = Counter(s["program"] for s in strong), Counter(s["program"] for s in coach)
    codes = sorted(set(a) | set(b), key=lambda c: (-a[c], c))
    if len(codes) > 1:
        student_chart = chart(
            "Strong students and students to coach, per prodi", "Number of students who meet the two rules below.",
            {"type": "columns", "labels": True, "categories": codes,
             "series": [{"name": "Strong", "data": [a[c] for c in codes]},
                        {"name": "To coach", "data": [b[c] for c in codes], "second": True}]},
            ["Prodi", "Strong", "To coach"], [[c, a[c], b[c]] for c in codes],
        )  # fmt: skip
    load = {p["name"]: p["load"] for _, people in matches for p in people}
    names = sorted(load, key=lambda n: (-load[n], n))
    if names:
        load_chart = chart(
            "How busy they are now", f"Entries supervised in {latest}, in any cabang. Fewer means more room for a new team.",
            {"type": "bars", "name": "Entries", "categories": names, "data": [load[n] for n in names]},
        )  # fmt: skip
    return page(
        request, "analytics/recommendations.html", bar, rules=rules, latest=latest, comparison=comparison,
        best_types=types[:8], worst_types=types[:-6:-1] if len(types) >= 13 else [],
        low_events=low, strong=strong, coach=coach, attention=attention, supervisors=matches,
        drop_chart=drop_chart, low_chart=low_chart, student_chart=student_chart, load_chart=load_chart,
        type_heat=type_chart(types), finished=finished, running=state.running, incomplete=state.incomplete, missing=state.missing,
        min_wins_before=recommend.MIN_WINS_BEFORE, prepare=recommend.to_prepare(rows, timezone.localdate(), rules),
        low_names={e["name"] for e in low},
    )  # fmt: skip


DATA_SORTS = {
    "end": "-proposal__end_date", "name": "student__name", "prodi": "program__code",
    "competition": "proposal__competition__name", "rank": "proposal__rank",
}  # fmt: skip


def search_entries(request, filters):
    """Rows for the Data page and for its export, so both always match."""
    entries = filtered_entries(request.viewer, filters).select_related(
        "proposal__supervisor1", "proposal__supervisor2", "missing_in"
    )
    text = request.GET.get("q", "").strip()
    if text:
        entries = entries.filter(
            Q(student__name__icontains=text)
            | Q(student__nim__icontains=text)
            | Q(proposal__proposal_no__icontains=text)
            | Q(proposal__competition__name__icontains=text)
            | Q(proposal__organizer__icontains=text)
            | Q(proposal__supervisor1__name__icontains=text)
            | Q(proposal__supervisor2__name__icontains=text)
            | Q(extra__icontains=text)
        )
    if request.GET.get("missing"):
        entries = entries.filter(missing_in__isnull=False)
    order = DATA_SORTS.get(request.GET.get("sort"), DATA_SORTS["end"])
    return entries.order_by(order, "proposal__proposal_no", "student__nim"), text


def data(request):
    bar = FilterBar(request, with_rank=True)
    entries, text = search_entries(request, bar.filters)
    result = Paginator(entries, 50).get_page(request.GET.get("page"))
    sizes = team_sizes([e.proposal.proposal_no for e in result])
    extras = sorted({k for e in result for k in e.extra})
    return page(
        request, "analytics/data.html", bar, page=result, search=text, sizes=sizes, extras=extras, ranks=RANKS,
        sort=request.GET.get("sort", "end"), only_missing=bool(request.GET.get("missing")),
    )  # fmt: skip
