# Job Scout

A scheduled job hunter for **SDE-1 mobile roles** (Flutter, Android/Kotlin, iOS/Swift, native) in **Bangalore or remote-India**, aimed at ~1.5 years of experience and **15 LPA+**.

It searches twice a day, keeps only jobs it can **confirm on the company's own careers system**, ranks them, and keeps everything in a Google Sheet that doubles as an application tracker. Optional Telegram alerts ping you when a strong match appears.

## How it works

```
collect → filter → dedupe → verify → score → write sheet → alert → health check
```

1. **Collect**
   - Public job feeds (Greenhouse, Lever, Ashby, Workday) for a curated list of Bangalore product companies — [`config/companies.yaml`](config/companies.yaml).
   - Google Jobs search via SerpAPI (once a day, ≤ 6 queries), which surfaces listings from many sites without scraping them.
2. **Filter** — Bangalore/Bengaluru or remote-India only; mobile titles only; drops Senior/Staff/Lead/SDE-2+/level-marked titles; drops listed pay whose top is below 15 LPA.
3. **Verify** — a job counts as *verified* only if it is live on the company's own feed or careers page. Job boards (LinkedIn, Naukri, Instahyre, Indeed, …) never count. Redirects, look-alike domains and other companies' boards are rejected. Anything unconfirmed goes to an **Unverified** tab instead of being dropped.
4. **Experience check** — on the verified posting: 3+ years → Unverified, 4+ years → dropped.
5. **Score (0–100)**

   | Factor | Points |
   |---|---|
   | Pay likelihood (listed pay, or company pay tier A/B/C) | 30 |
   | Experience fit | 25 |
   | Tech stack match | 20 |
   | Freshness | 15 |
   | Company type (product vs service) | 10 |

6. **Sheet** — updates rows in place. Your **Status** and **Notes** columns are never overwritten, deleted rows never come back, and sorting/filtering/extra columns are safe.
7. **Alerts** — one Telegram message per new verified job scoring ≥ 70 (once per job, ever); a single summary on the first run; a health message if a source breaks or the run crashes.

## Google Sheet layout

| Tab | What's in it |
|---|---|
| **Jobs** | Verified jobs, sorted by score, with a Status dropdown (New / Applied / Interviewing / Rejected / Ignored / Closed) and Notes |
| **Unverified** | Matches it found but could not confirm on the company's site, with the reason |
| **Runs** | One row per run: jobs per source, new, verified, alerted, problems |
| State, Sources | Hidden — the tool's memory. Don't edit. |

## Quick start

Requires Python 3.13.

```bash
python3.13 -m venv .venv
.venv/bin/pip install -e ".[dev]"
cp .env.example .env        # then fill it in — see docs/SETUP.md
.venv/bin/python -m jobscout run --search
```

Full click-by-click setup (Google service account, sheet sharing, SerpAPI, optional Telegram, GitHub secrets): **[docs/SETUP.md](docs/SETUP.md)**.

### Commands

| Command | What it does |
|---|---|
| `python -m jobscout run` | Company feeds only |
| `python -m jobscout run --search` | Feeds + Google Jobs search |
| `python -m jobscout run --dry-run` | Reads the sheet, prints what it would write; changes nothing |
| `python -m jobscout check-companies` | Checks every company feed and prints a health table |

### Environment variables

| Variable | Required |
|---|---|
| `GOOGLE_SERVICE_ACCOUNT_JSON` | Yes — the service-account key JSON |
| `SHEET_ID` | Yes — from the sheet URL |
| `SERPAPI_KEY` | For `--search` (without it, search is skipped and reported) |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Optional — set both for alerts |

Locally these live in `.env` (git-ignored). On GitHub they are repository secrets.

## Schedule

[`.github/workflows/scout.yml`](.github/workflows/scout.yml) runs on GitHub Actions:

- **09:00 IST** — feeds + search
- **18:00 IST** — feeds only

Trigger it manually from **Actions → Job Scout → Run workflow**.

## Configuration

- [`config/settings.yaml`](config/settings.yaml) — search queries, keywords, seniority blocklist, score weights, alert threshold, job-board and ATS domain lists.
- [`config/companies.yaml`](config/companies.yaml) — the company list: ATS type and id, pay tier, product/service, careers URL and domains. Adding a company with its real domains lets its jobs be verified.

## Known limits

- Posts that exist only on job boards (Naukri, LinkedIn, …) can be found through search but never verified — they land in **Unverified**.
- Careers pages that need JavaScript to show the job stay unverified (no headless browser).
- Most companies in the list use custom careers sites without a public feed; their jobs only arrive through the daily search.
- Salary is usually estimated from the company's pay tier, since most Indian posts don't list it.
- SerpAPI's free plan is small — check your current limit.

## Project layout

```
jobscout/
  sources/      greenhouse, lever, ashby, workday, google_jobs fetchers
  extract.py    experience / pay parsing, keys, city normalisation
  filters.py    location, role, seniority, pay, experience buckets
  verify.py     company-site verification and re-checks
  score.py      0–100 scoring
  sheet.py      owner-safe Google Sheet store
  alerts.py     Telegram notifier
  pipeline.py   one full run
  __main__.py   CLI
config/         settings.yaml, companies.yaml
docs/           SETUP.md, design.md, implementation-plan.md
tests/          offline test suite (pytest + respx)
```

Run the tests with `.venv/bin/pytest -q`.
