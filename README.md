# UC competition dashboard

Imports the competition Excel files, shows results per prodi and faculty, and makes the RAKER workbook. Runs in Docker.

## Start

1. Open Docker Desktop.
2. In this folder: `docker compose up -d --build`
3. Open http://localhost:8000

Stop with `docker compose down`. The data stays. Never add `-v`: that deletes the database.

## Sign in before Google is set up

```
docker compose exec web python manage.py login_link
```

Open the printed link. It works once, for 10 minutes.

## Set up Google sign-in

1. Go to https://console.cloud.google.com with your ciputra.ac.id account and create a project.
2. Open **Google Auth Platform** and fill in the app name and your email. For audience choose **Internal** if it is offered. If only External is offered, choose that and publish the app.
3. Open **Clients**, create a client, type **Web application**.
4. Under **Authorized redirect URIs** add exactly: `http://localhost:8000/accounts/google/login/callback/`
5. Copy the client ID and secret into `.env` as `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`.
6. Run `docker compose up -d`. Use this command after every change to `.env`: a restart in Docker Desktop keeps the old values.

Only emails listed under **Users** can enter, whatever Google account they have.

| Role | Can do |
|---|---|
| Superadmin | Everything, for all prodi |
| Admin | Sees the results and manages the incentive (bank accounts, transfers, receipts, budget) of the prodi chosen for them. Cannot change the amounts in Settings. |
| Viewer | Sees the results of the prodi chosen for them |

## Monthly work

1. **Import**: upload the Excel file as you received it, check the changes, import.
   Keep dates in the file name, like `1 Aug - 30 Nov 2026`. The app reads the period from it, and you can correct it.
2. **Names**: if a prodi, supervisor or competition is spelled in two ways, join them here.
3. **Forecast**: expected wins by 31 May, with a range. It rests on one earlier year, so use it as a guide.
4. **RAKER workbook** (top right): recap, ALL, PRESTASI and one sheet per prodi, for the filters you chose.
   **Print report**: the same period as PDF.

A wrong import can be undone on its own page. A wrong value can be corrected from the record, and the correction stays when you import again.

## Incentive

**Incentive** shows what the winners should receive, per prodi, with all filters and an Excel download. It is calculated from the results, not from payments.

- Amounts are set per academic year in **Settings** and hold for later years until you save others.
- A team prize is divided equally over the members, so prodi totals add up to the university total.
- Wins as "Individu (Eksternal)" get nothing. Change this under "No incentive for" in **Settings**.
- Regional wins have no amount by default. Dikti wins are recognised by the words you list in Settings, because the files do not mark them.

**Receipts and transfers** (button on the Incentive page, for superadmins and admins): choose semester and prodi, fill in the bank account and WA number per student, tick what has been transferred, set the signatures per prodi, then print or download the Tanda Terima. "Budget for next year" forecasts the incentive per prodi for RAKER, with a range and an optional reserve. The Incentive page and the receipts show academic competitions by default; change Category to see the others. Tick "Leave out" to give a student no incentive for that win. Accounts and emails can be filled in with Excel: download the list, fill it in, upload it, check the changes, save. "Emails to copy" and the Emails sheet in the Excel give all addresses in one piece. Accounts are stored once per student. They are never written to the log, but backups do contain them.

## Reminders

**Overview** and **Recommendations** show competitions that started a year ago and should come back within the next 2 months (change the number in Settings). The date is an estimate: check the organizer.

## How numbers are counted

- One proposal is one entry, and one win if it is Juara 1, 2 or 3. Winning students are shown separately.
- The period uses the **End Date**. A year runs from August to July.
- An unfinished year is compared with last year as it was known at about the same date, because results arrive late.

## Backups

A backup is saved to `backups/` before every import, and the newest 30 are kept. Make one yourself with `scripts/backup.sh`. Put one back with `scripts/restore.sh backups/<file>.dump`.

Backups hold student data. Keep this folder private.

## Security

- Google login only, for people on the **Users** list. No passwords are stored and nobody can register.
- People are signed out after 2 hours without activity (with a warning), and after 7 days in any case. Changing someone's email or switching off "Can sign in" ends their sessions at once. Signing out can include all devices.
- **Log** shows every sign-in, sign-out, refused login, import, export and change.
- Excel files that unpack to more than 100 MB, or whose sheets reach far beyond the data, are refused.
- `SecurityTest` in `tests/test_access.py` tries SQL injection, script injection, forged requests and redirects on every page.

## Server

The live app is at https://competition.sift-uc.id. It runs in `~/competition-app` on the server, behind Nginx Proxy Manager. `compose.server.yml` joins the `proxy-network` Docker network under the name `competition-app` and opens no port on the host.

Proxy host settings: scheme `http`, forward hostname `competition-app`, port `8000`, Force SSL on.

**First install**

```
git clone https://github.com/satriaadi9/competition-dashboard.git ~/competition-app
cd ~/competition-app
```

Copy `.env` there (never through git) and change or add these lines:

```
SITE_URL=https://competition.sift-uc.id
LOCAL_LOGIN_LINKS=false
COMPOSE_FILE=compose.yml:compose.server.yml
```

Then run `docker compose up -d --build`. To bring data along, copy a backup into `backups/` and run `scripts/restore.sh backups/<file>.dump`. In Google, add the redirect URI `https://competition.sift-uc.id/accounts/google/login/callback/`.

**Update after a push**

```
cd ~/competition-app && git pull && docker compose up -d --build
```

The laptop and the server have separate databases. After the first copy, import files on the server only, or the two will differ.

## Development

```
docker compose -f compose.yml -f compose.dev.yml up -d
docker compose -f compose.yml -f compose.dev.yml run --rm web python manage.py test
```

Built with Django 5.2, PostgreSQL 17, HTMX and ECharts. The tests that use the real Excel files are skipped when those files are absent.

Excel files, `.env`, `docs/` and `backups/` are not in this repository, because they hold student data, secrets or internal results. Do not add them.
