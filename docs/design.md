# Job Scout — Design

Date: 2026-12-02
Status: Draft for approval

## 1. Intent and why

The owner is job hunting for their next role: **SDE-1 mobile developer** (Flutter, Android/Kotlin, or native iOS/Android), **~1.5 years of experience**, **15 LPA or more**, **in Bangalore** (or remote roles open to India).

Job boards are full of stale, reposted, and mislabelled listings. The owner wants a tool that runs by itself every day, finds matching jobs, **confirms each one on the company's own careers system**, ranks what survives, puts it all in a Google Sheet they work from, and pings them on their phone when a strong match shows up. The core value is **trust**: anything the tool calls "verified" must really be live, on the company's own site, at their level.

## 2. Goals

1. Find SDE-1 mobile jobs (Flutter / Android / Kotlin / iOS / native) in Bangalore or remote-India, every day, without manual effort.
2. Verify each job against the company's own job system (ATS feed or careers page): the job exists **and** asks for an experience level that fits ~1.5 years.
3. Rank verified jobs with a transparent, editable score (Section 6).
4. Keep a Google Sheet as the single working surface: ranked list + application tracker.
5. Send a Telegram alert for each new verified job scoring ≥ 70.
6. Re-check previously found jobs each run and mark them **Closed** when they vanish from the company's site.

## 3. Non-goals

- Auto-applying to jobs.
- Scraping LinkedIn, Naukri, or any site that forbids it, or logging in with the owner's accounts.
- Resume tailoring, cover letters, interview prep.
- A custom web/mobile UI. The Google Sheet + Telegram are the UI.
- Covering every possible job in India. Coverage is traded for reliability.

## 4. Anti-goals (failure even if it "works")

- Alerting on a job that is closed, fake, or senior-level. A wrong "verified" is worse than a missed job.
- Alerting about the same job twice.
- Overwriting anything the owner typed in the sheet (Status, Notes).
- Silently breaking. If a source errors or returns zero results unexpectedly, the owner must hear about it (Telegram "health" message).
- Getting the owner's accounts flagged or banned anywhere.

## 5. Constraints

- **Python 3.13** (installed on the owner's Mac). Project starts from an empty folder.
- **Runs on GitHub Actions** on a cron schedule in a **private** repo (free tier: 2,000 min/month, which is plenty). Must also run locally with one command for testing.
- **Stateless runs:** GitHub Actions keeps nothing between runs, so all state (seen jobs, statuses) lives in the Google Sheet.
- **Free tiers / low cost:** Google Jobs search APIs have small free quotas (on the order of 100–250 searches/month; check current limits). Budget: aggregator searches **once a day, ≤ 6 queries** (~180/month). ATS feeds are free and unlimited, so they run **twice a day**.
- Most Indian job posts don't list salary, so pay must often be estimated from the company (Section 6).
- Secrets (Google service account JSON, search-API key, Telegram bot token + chat id) live in GitHub Actions secrets and a local `.env`, never in the repo.

## 6. How it works (decided)

### 6.1 Pipeline per run

```
collect → normalize → filter → dedupe → verify → score → write sheet → alert → health report
```

### 6.2 Sources

**A. Company ATS feeds (primary, already "verified" by nature).** A curated `companies.yaml` of roughly 150 well-paying Bangalore product companies and funded startups. Each entry has a name, an ATS type, an ATS identifier, a pay tier, and a company type. Public endpoints:

| ATS | Endpoint |
|---|---|
| Greenhouse | `GET https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true` |
| Lever | `GET https://api.lever.co/v0/postings/{slug}?mode=json` |
| Ashby | `GET https://api.ashbyhq.com/posting-api/job-board/{name}?includeCompensation=true` |
| Workday | `POST https://{tenant}.wd{n}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs` (search body) |
| Other / custom | `careers_url` only (used for page-level verification, no listing) |

**B. Google Jobs aggregator (secondary, needs verification).** One search API (SerpAPI `google_jobs` or JSearch, the builder's choice by current free quota). Its results include LinkedIn/Naukri/Instahyre/company-site postings without scraping those sites. Default queries (editable in `settings.yaml`):

- `Flutter developer Bangalore`
- `Android developer Kotlin SDE 1 Bangalore`
- `Mobile developer SDE-1 Bangalore`
- `iOS developer Swift Bangalore`
- `Flutter developer remote India`
- `Android developer remote India`

### 6.3 Filter (drop before verifying)

- **Location:** Bangalore/Bengaluru, or remote with India eligible. Drop others.
- **Role:** title must match mobile keywords (Flutter, Android, iOS, Mobile, Kotlin, Swift, React Native counts as mobile but scores lower on stack).
- **Seniority:** drop titles containing Senior, Sr., Lead, Staff, Principal, Manager, Architect, SDE-2/II/3/III, and descriptions asking for a minimum of 4+ years.
- **Experience extraction:** parse "X–Y years", "X+ years", "minimum X years" from the description. Fit = ranges that include 1.5 years, or minimum ≤ 2 years.
- **Borderline experience (owner decided):**
  - Minimum of **3 years** (e.g. "3–5 yrs") → goes to **Unverified** with reason "asks 3+ yrs". Never on the main list, never alerted.
  - **No experience stated** → main list **only if** the title says SDE-1/SDE-I, Junior, Associate, or is a plain "Flutter/Android/iOS/Mobile Developer" with no seniority word. Otherwise Unverified. These can alert only if the total score still reaches the threshold.
- **Listed pay (owner decided):** keep the job if the **top of the range ≥ 15 LPA**; drop it if the top is below 15. Monthly figures are ×12; USD and other currencies are converted to INR at a fixed rate in `settings.yaml`.

### 6.4 Verify

- Jobs from **ATS feeds** are verified at collection (the feed *is* the company's system). Verified URL = the posting's own URL.
- Jobs from the **aggregator**:
  1. If the company is in `companies.yaml` with an ATS, look for a posting in that feed with a matching title (normalized, fuzzy match) and location. Found → verified, using that posting's URL and description.
  2. Otherwise, if the aggregator gives a direct apply link on the company's own domain **or on a hosted ATS domain** (Greenhouse, Lever, Ashby, Workday, SmartRecruiters, Darwinbox, Keka, Zoho Recruit, and similar, kept as an editable list), fetch it with a plain HTTP request; the page loads (200, no redirect to a generic careers/listing page), contains the job title, and contains no "no longer accepting / position filled / expired" phrase → verified. Job boards (LinkedIn, Naukri, Instahyre, Indeed, Glassdoor, etc.) never count. *(Builder's call: no headless browser in the first build. Pages that need JavaScript to show the job fall to Unverified. Revisit only if Unverified fills up with real jobs.)*
  3. Otherwise → **Unverified**. Kept in a separate tab, never alerted.
- The **experience fit is judged from the verified posting's description**, not the job board's copy.
- **Re-verification:** each run re-checks every open verified job against its source. For ATS-feed jobs, "gone" means the job id is missing from the feed. For page-verified jobs, it means a 404/410 response, a redirect to a generic page, or a closed-phrase match. Gone → Status set to `Closed` (only if the owner's status is still `New`; otherwise just flag a `Closed on site` column).

### 6.5 Score (0–100)

| Factor | Points | Rule |
|---|---|---|
| Pay likelihood | 30 | Listed: midpoint of range ≥ 15 LPA → 30; top ≥ 15 but midpoint < 15 → 18 (top < 15 already dropped). Not listed → by company pay tier: tier A 30, tier B 20, tier C 10, unknown company 8 |
| Experience fit | 25 | 1–3 yrs or explicit SDE-1/SDE-I → 25; 0–1 or 0–2 → 18; 2–4 → 15; no experience mentioned → 12 |
| Stack match | 20 | Flutter/Dart/Kotlin/Compose/Swift in title → 20; only in description → 12; React Native only → 8 |
| Freshness | 15 | Posted ≤ 3 days → 15, linear down to 0 at 30 days; unknown date → 7 |
| Company type | 10 | Product/startup → 10; service/consultancy → 3; unknown → 5 |

Weights, the alert threshold (default **70**), and the pay tiers all live in config files the owner can edit.

### 6.6 Dedupe

Job key = ATS job id when known, else `normalized(company) + normalized(title) + city`. The same job found by several sources merges into one row. Seen keys and alert history live in a hidden **State** tab (job key, first seen, alerted, hidden) that the owner doesn't edit, so the visible tabs can be freely sorted, filtered, or have rows deleted. *(Builder's call: **deleting a row in Jobs means "hide it forever"**. The tool marks it hidden in State and never re-adds or re-alerts it. The tool updates rows in place by job key rather than rewriting whole tabs, and ignores any extra columns the owner adds.)*

### 6.7 Google Sheet

One spreadsheet, accessed via a Google Cloud **service account** (sheet shared with the service-account email). Tabs:

- **Jobs:** verified jobs, sorted by score. Columns: Score, Company, Title, Location, Exp required, Pay (listed / est. tier), Stack, Posted, First seen, Verified URL, Source, Closed on site, **Status** (dropdown: New / Applied / Interviewing / Rejected / Ignored), **Notes**.
- **Unverified:** same columns minus Status, plus Reason.
- **Runs:** one row per run: time, jobs per source, new, verified, alerted, errors.

The tool owns every column except **Status** and **Notes**, which it never overwrites. It re-sorts by score while keeping each row's Status/Notes attached to its job key.

### 6.8 Alerts (Telegram)

- One message per **new** verified job with score ≥ 70: score, title, company, location, exp, pay estimate, verified link.
- An alert is sent once per job key ever (tracked in the State tab).
- **First run** *(builder's call)*: no per-job alerts. Send one summary message ("Found N verified jobs, top 10: …" with links). Every job found is marked as already alerted. Per-job alerts start from the second run.
- **Health message** when a source errors, an ATS feed that returned jobs before now returns 0, or the search API quota is nearly used up.

### 6.9 Schedule

GitHub Actions cron at **09:00 and 18:00 IST** (03:30 and 12:30 UTC). The aggregator runs only in the morning run; ATS feeds run in both. A manual "Run workflow" button is enabled too.

### 6.10 Configuration files

- `config/settings.yaml`: queries, locations, keywords, seniority blocklist, score weights, alert threshold.
- `config/companies.yaml`: the curated company list (name, ats, id, pay_tier A/B/C, type, careers_url).

## 7. Approaches considered

| Approach | Trade-off | Decision |
|---|---|---|
| **A. ATS feeds + Google Jobs API, scheduled on GitHub Actions** | Misses some Naukri-only posts; very stable, no account risk, ~free, runs with the Mac off | **Chosen.** Reliability is the whole point. |
| B. Browser automation on LinkedIn/Naukri (Playwright) | Most listings; frequent blocks, needs logins, account-ban risk, runs only when the Mac is awake | Rejected: breaks the trust and anti-ban goals. |
| C. No-code (n8n / Zapier / Make) | Fast to start; verification and scoring logic too custom, paid limits hit quickly | Dropped. |

## 8. Owner setup required (one-time)

1. A **GitHub** account and a private repo for this project.
2. A **Google Cloud** project with the Sheets API enabled, a service account, and its JSON key. Create the spreadsheet and share it with the service-account email as Editor.
3. A **search API** account (SerpAPI or JSearch/RapidAPI) and its key.
4. A **Telegram bot** via @BotFather (bot token), plus the owner's chat id.
5. Add the four secrets to the GitHub repo and to a local `.env`.

The builder should provide a step-by-step setup guide (`docs/SETUP.md`) for these.

## 9. Left to the builder

- Package layout, libraries (e.g. httpx, pydantic, gspread, PyYAML, rapidfuzz), and code structure.
- Exact regexes for experience/salary extraction and title normalization.
- Drafting the initial `companies.yaml` (~150 Bangalore companies with ATS identifiers and pay tiers). The owner reviews and edits it.
- Which search API to use, based on current free quotas.
- Testing approach (recorded fixture responses for each ATS and the search API; no live calls in tests).
- **Optional phase 2 (not in first build):** use a cheap LLM to extract experience and pay from descriptions when regex fails.
