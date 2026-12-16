# UC Competition BI dashboard

Django 5.2 + PostgreSQL 17 in Docker. Imports messy Excel files of student competitions, shows analysis per prodi/faculty, exports the RAKER workbook. Owner: competition coordinator at Universitas Ciputra (superadmin).

`docs/` stays on the laptop (not in git, the GitHub repo is public). Read only when needed: [docs/PROGRESS.md](docs/PROGRESS.md) (what is done, what is next: read first when continuing work), [docs/PLAN.md](docs/PLAN.md) (approved plan, data findings, thresholds). Do not re-profile the Excel files; the findings are in PLAN.md.

## Commands
- Dev: `docker compose -f compose.yml -f compose.dev.yml up -d` (code is mounted, auto-reload)
- Normal: `docker compose up -d --build`
- Server: `~/competition-app`, public at https://competition.sift-uc.id; see README "Server"
- Tests (about 30 s, uses a separate test database): `docker compose -f compose.yml -f compose.dev.yml run --rm web python manage.py test`
- Sign in without Google: `docker compose exec web python manage.py login_link`

## Rules that must hold
- Student data is read only through `results/access.py`. Never query `Entry` or `SnapshotEntry` in a view or export.
- Use `request.viewer` (respects "View as"), not `request.user`, for access decisions.
- `SourceRow` is never edited. Clean tables (`Proposal`, `Entry`, `Student`, `SnapshotEntry`) are always rebuilt by `imports/rebuild.py`; manual corrections go in `FieldOverride`.
- Record identity = `Proposal No + NIM`. One proposal = one win (Juara 1-3); winning students are shown beside it.
- Reporting period = End Date, academic year Aug-Jul. Not the `Periode` column.
- Compare years at the same stage (snapshots), because results arrive months late.
- Prodi are judged (Recommendations) only on a semester that has ended and is fully imported. Semester dates are set per year in Settings (`SemesterDates`; default odd Aug-Jan, even Feb-May). Never on a running semester.
- Login is Google only, for emails already added. No registration.
- Recommendations are fixed rules with evidence, never generated text.
- Look: plain tables and charts, one accent colour, no gradients, emoji, pie charts or filler text. Charts are vendored ECharts, each with a table view.
- Never commit or print `.env`, Excel files, `docs/` or `backups/`. No real names or NIM in code or tests.

## Layout
`accounts` users, scopes, login · `catalog` prodi, faculty, aliases · `imports` reader, mapping, merge, rebuild · `results` clean models, access · `analytics` metrics, comparison, recommendations, pages · `reports` workbook, print

After finishing a piece of work, update docs/PROGRESS.md (short, replace old lines rather than adding a diary).
