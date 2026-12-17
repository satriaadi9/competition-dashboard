import re

from django.http import Http404, HttpResponse
from django.shortcuts import render

from accounts.middleware import superadmin_required
from accounts.models import audit
from analytics.compare import compare
from analytics.filters import FilterBar, year_label
from analytics.metrics import group, summary
from analytics.incentive import CATEGORIES
from analytics.views import incentive_budget, incentive_wins, monthly_chart, rank_by_scope, rate_chart, search_entries, tiles
from results.access import filtered_entries, load_rows

from .workbook import budget_workbook, incentive_workbook, data_workbook, raker_workbook

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def download(content, name):
    safe = re.sub(r"[^A-Za-z0-9 ().-]+", " ", name).strip()
    return HttpResponse(content, XLSX, headers={"Content-Disposition": f'attachment; filename="{safe}.xlsx"'})


def report(request):
    """A page made for printing or saving as PDF."""
    bar = FilterBar(request)
    f = bar.filters
    rows = load_rows(request.viewer, f)
    comparison = compare(request.viewer, f, bar.coverage)
    winners = {}
    entries = filtered_entries(request.viewer, f).filter(proposal__rank__in=("1", "2", "3"))
    for e in entries.order_by("proposal__rank", "-proposal__end_date", "student__name", "proposal__proposal_no", "student__nim"):
        winners.setdefault(e.proposal.proposal_no, {"proposal": e.proposal, "entries": []})["entries"].append(e)
    by_prodi = sorted(group(rows, "program").items(), key=lambda i: (-i[1]["wins"], -i[1]["entries"], i[0]))
    now = summary(rows)
    return render(
        request, "reports/report.html",
        {"bar": bar, "qs": bar.query(), "now": now, "tiles": tiles(now, comparison), "comparison": comparison,
         "monthly": monthly_chart(bar, rows, comparison), "ranks": rank_by_scope(rows),
         "by_field": rate_chart("Win rate by cabang", rows, "field") if rows else None,
         "by_prodi": by_prodi if len(by_prodi) > 1 else None, "winners": list(winners.values())},
    )  # fmt: skip


def raker_export(request):
    bar = FilterBar(request)
    entries = filtered_entries(request.viewer, bar.filters).select_related("proposal__supervisor1", "proposal__supervisor2")
    title = f"Competition {bar.unit_title()}, {bar.title()}"
    content = raker_workbook(request.viewer, entries.order_by("proposal__proposal_no", "student__nim"), bar.filters, title)
    audit(request.user, "export RAKER workbook", title)
    return download(content, title)


def incentive_export(request):
    bar, wins, _, _, category = incentive_wins(request)
    kind = "" if category == "academic" else f", {dict(CATEGORIES)[category].lower()}"
    audit(request.user, "export incentive", bar.title())
    return download(incentive_workbook(wins), f"Incentive {bar.unit_title()}, {bar.title()}{kind}")


@superadmin_required
def budget_export(request):
    bar, category, reserve, b = incentive_budget(request)
    if not b:
        raise Http404
    title = f"Incentive budget {year_label(b.year)}, {dict(CATEGORIES)[category].lower()}"
    audit(request.user, "export incentive budget", title)
    return download(budget_workbook(b, reserve), title)


def data_export(request):
    bar = FilterBar(request, with_rank=True)
    entries, _ = search_entries(request, bar.filters)
    audit(request.user, "export data", bar.title())
    return download(data_workbook(entries), f"Competition data, {bar.title()}")
