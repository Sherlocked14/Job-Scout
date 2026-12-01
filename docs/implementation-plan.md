# Job Scout Implementation Plan


**Goal:** A scheduled Python tool that finds SDE-1 mobile jobs in Bangalore / remote-India, verifies each on the company's own job system, scores them, keeps a Google Sheet as a ranked tracker, and sends Telegram alerts for strong matches.

**Architecture:** A single pipeline (`collect → normalize → filter → dedupe → verify → score → write sheet → alert → health`) built from small pure modules (extract, filters, verify, score, sheet planning) plus thin I/O adapters (ATS/SerpAPI fetchers over `httpx`, `gspread` sheet adapter, Telegram notifier). All state lives in the Google Sheet. Runs on GitHub Actions cron and locally via `python -m jobscout run`.

**Tech Stack:** Python 3.13, httpx, pydantic v2, PyYAML, rapidfuzz, gspread + google-auth, python-dotenv; tests with pytest + respx.

**Spec:** `docs/design.md`. Read it before starting any task.

## Global Constraints

- Python **3.13**; project root is `/Users/sherlock14/python-projects/hello-python` (delete the empty `app.py`).
- Locations accepted: **Bangalore / Bengaluru**, or remote with India eligible.
- Alert threshold default **70**; per-job alerts only for **verified** jobs on the main list, **once per job key ever**.
- Schedule: cron **`30 3 * * *`** (09:00 IST, ATS + search) and **`30 12 * * *`** (18:00 IST, ATS only).
- Search: SerpAPI `google_jobs`, **≤ 6 queries, morning run only**.
- Job boards (LinkedIn, Naukri, Instahyre, Indeed, Glassdoor, Foundit/Monster, Cutshort, Wellfound, Hirist, Shine, TimesJobs, Apna) **never** count as verification.
- The tool **never overwrites Status or Notes**, never deletes owner rows, ignores extra owner columns.
- No headless browser. Plain HTTP only.
- Secrets via env vars only: `GOOGLE_SERVICE_ACCOUNT_JSON` (full JSON text), `SHEET_ID`, `SERPAPI_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`. `.env` is git-ignored.
- One failing source must never fail the whole run; a run exits non-zero only if the sheet can't be written.

## Review Focus

1. **A source errors** (timeout, HTTP 500, malformed JSON) → that source is skipped, the run completes, and one Telegram health message names it. *(Task 11 test `test_failing_source_does_not_stop_run`)*
2. **Owner edits the sheet** (deletes a row, sorts, adds a column, sets Status) → no re-add, no re-alert, Status/Notes/extra columns preserved. *(Task 9 tests `test_deleted_row_becomes_hidden`, `test_status_notes_preserved`)*
3. **Same job from an ATS feed and Google Jobs** → one row, one alert. *(Task 11 test `test_duplicate_across_sources_alerts_once`)*
4. **Odd experience text** ("1.5+ yrs", "12-18 months", "fresher", "2 to 4 years", "minimum of 3 years") → parsed to the right range. *(Task 2 parametrized test)*
5. **SerpAPI quota exhausted / HTTP 429** → search skipped, health message, ATS results still processed. *(Task 5 test `test_quota_error_raises_source_error`, Task 11 failing-source test)*

---

## File Structure

```
pyproject.toml              deps, pytest config
.gitignore  .env.example
config/settings.yaml        queries, keywords, weights, threshold, fx, domain lists, closed phrases
config/companies.yaml       curated company list
jobscout/
  __init__.py
  __main__.py               CLI: run / check-companies
  models.py                 Job, Company, Settings, ExpRange, PayRange, SourceError
  config.py                 load_settings, load_companies
  extract.py                parse_experience, parse_pay, normalize_title, normalize_company, make_key, html_to_text
  sources/__init__.py       fetch_company(client, company) dispatcher
  sources/greenhouse.py  sources/lever.py  sources/ashby.py  sources/workday.py
  sources/google_jobs.py    search, quota_left
  filters.py                prefilter, experience_bucket
  verify.py                 build_ats_index, verify_aggregated, check_page, is_still_open
  score.py                  score
  sheet.py                  plan_update (pure) + GSheetStore adapter
  alerts.py                 TelegramNotifier, format_job
  pipeline.py               run
.github/workflows/scout.yml
docs/SETUP.md
tests/  (one test file per module, fixtures in tests/fixtures/)
```

---

### Task 1: Project scaffold, models, config

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `.env.example`, `jobscout/__init__.py`, `jobscout/models.py`, `jobscout/config.py`, `config/settings.yaml`, `config/companies.yaml` (3 sample entries only; full list is Task 12)
- Delete: `app.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Produces (`jobscout/models.py`, pydantic v2):
  - `ExpRange(min: float, max: float | None)`; `PayRange(min_lpa: float, max_lpa: float)` with property `mid_lpa`
  - `Company(name: str, ats: Literal["greenhouse","lever","ashby","workday","none"], ats_id: str | None = None, workday_wd: int | None = None, workday_site: str | None = None, pay_tier: Literal["A","B","C"], type: Literal["product","service"], careers_url: str | None = None, domains: list[str] = [])`. For Workday, `ats_id` is the tenant.
  - `Job(key: str, company: str, title: str, location: str, description: str, url: str, source: str, posted_at: date | None = None, ats_id: str | None = None, apply_links: list[str] = [], is_remote: bool = False, pay: PayRange | None = None, exp: ExpRange | None = None, verified: bool = False, verified_url: str | None = None, reason: str | None = None, score: int = 0)`
  - `Settings` with fields mirroring `settings.yaml` keys below.
  - `class SourceError(Exception)`: raised by any fetcher on HTTP/parse failure, message names the source.
- Produces (`jobscout/config.py`): `load_settings(path: Path = Path("config/settings.yaml")) -> Settings`, `load_companies(path: Path = Path("config/companies.yaml")) -> list[Company]`

`settings.yaml` keys and defaults: `queries` (the six from spec §6.2), `serpapi_location: "Bengaluru, Karnataka, India"`, `city_keywords: [bangalore, bengaluru]`, `remote_keywords: [remote, work from home, wfh, anywhere in india]`, `role_keywords: [flutter, android, ios, mobile, kotlin, swift, react native]`, `seniority_blocklist: [senior, "sr.", "sr ", lead, staff, principal, manager, architect, sde-2, sde ii, sde-ii, sde 2, sde-3, sde iii, sde 3]`, `junior_title_markers: [sde-1, sde 1, sde-i, sde i, junior, associate]`, `title_stack_keywords: [flutter, dart, kotlin, compose, swift, android, ios]`, `desc_stack_keywords: [flutter, dart, kotlin, jetpack compose, swift, swiftui]`, `weights: {pay: 30, exp: 25, stack: 20, fresh: 15, company: 10}`, `alert_threshold: 70`, `fx_to_inr: {USD: 85, EUR: 92, GBP: 108}`, `job_board_domains` (Global Constraints list as domains), `ats_host_domains: [greenhouse.io, lever.co, ashbyhq.com, myworkdayjobs.com, smartrecruiters.com, darwinbox.in, keka.com, zohorecruit.com, zohorecruit.in, freshteam.com, workable.com, recruitee.com]`, `closed_phrases: [no longer accepting, position has been filled, job has expired, no longer available, this job is closed, posting has closed]`, `quota_warn_below: 20`.

- [ ] **Step 1: Init git and scaffold.** `git init`, commit the existing `docs/` on `main` ("docs: job scout design and plan"), then `git checkout -b feat/job-scout`. Create `pyproject.toml` (deps from Tech Stack; dev extras `pytest`, `respx`; `[tool.pytest.ini_options] testpaths=["tests"]`), `.gitignore` (`.venv/`, `.env`, `__pycache__/`, `*.json` key files under `secrets/`), `.env.example` listing the five env vars. `python3.13 -m venv .venv && .venv/bin/pip install -e ".[dev]"`. Delete `app.py`.

- [ ] **Step 2: Write the failing test**

```python
def test_load_settings_defaults():
    s = load_settings()
    assert s.alert_threshold == 70
    assert len(s.queries) == 6
    assert sum(s.weights.values()) == 100
    assert "linkedin.com" in s.job_board_domains

def test_load_companies_validates():
    cs = load_companies()
    assert all(c.pay_tier in "ABC" for c in cs)

def test_bad_company_rejected(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("- {name: X, ats: taleo, pay_tier: A, type: product}")
    with pytest.raises(ValidationError):
        load_companies(p)
```

- [ ] **Step 3:** Run `.venv/bin/pytest tests/test_config.py -v`. Expected: FAIL (import error).
- [ ] **Step 4:** Implement `models.py`, `config.py`, both YAML files.
- [ ] **Step 5:** Run the tests again. Expected: 3 passed.
- [ ] **Step 6: Commit** `feat: scaffold project, models and config`

---

### Task 2: Text extraction

**Files:** Create `jobscout/extract.py`; Test `tests/test_extract.py`

**Interfaces:**
- Consumes: `ExpRange`, `PayRange` (Task 1)
- Produces:
  - `html_to_text(html: str) -> str` (unescape entities, strip tags, collapse whitespace)
  - `parse_experience(text: str) -> ExpRange | None`
  - `parse_pay(text: str, fx_to_inr: dict[str, float]) -> PayRange | None` (LPA ranges, "₹X - ₹Y per annum", monthly ×12, "$X–$Y/year" via fx; returns lakhs)
  - `normalize_title(t: str) -> str` (lowercase, strip punctuation/brackets, collapse spaces)
  - `normalize_company(name: str) -> str` (lowercase, drop "pvt", "ltd", "private", "limited", "inc", "technologies", "india", punctuation)
  - `make_key(company: str, title: str, city: str, source: str | None = None, ats_id: str | None = None) -> str`: `f"{source}:{normalize_company(company)}:{ats_id}"` when `ats_id` and `source` given, else `f"{normalize_company(company)}|{normalize_title(title)}|{city.lower()}"`

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("text,expected", [
    ("1-3 years of experience", ExpRange(min=1, max=3)),
    ("2 to 4 years", ExpRange(min=2, max=4)),
    ("1.5+ yrs in Flutter", ExpRange(min=1.5, max=None)),
    ("minimum of 3 years", ExpRange(min=3, max=None)),
    ("12-18 months experience", ExpRange(min=1, max=1.5)),
    ("Freshers welcome", ExpRange(min=0, max=1)),
    ("0-2 years", ExpRange(min=0, max=2)),
    ("We ship fast.", None),
])
def test_parse_experience(text, expected):
    assert parse_experience(text) == expected

@pytest.mark.parametrize("text,expected", [
    ("CTC: 12-18 LPA", PayRange(min_lpa=12, max_lpa=18)),
    ("₹15,00,000 - ₹22,00,000 per annum", PayRange(min_lpa=15, max_lpa=22)),
    ("₹1,20,000 per month", PayRange(min_lpa=14.4, max_lpa=14.4)),
    ("$30,000 - $40,000 a year", PayRange(min_lpa=25.5, max_lpa=34)),
    ("Competitive salary", None),
])
def test_parse_pay(text, expected):
    assert parse_pay(text, {"USD": 85}) == expected

def test_make_key_prefers_ats_id():
    assert make_key("Razorpay Pvt Ltd", "x", "Bengaluru", "lever", "abc") == "lever:razorpay:abc"
    assert make_key("Razorpay", "Flutter Dev (SDE-1)", "Bengaluru") == "razorpay|flutter dev sde1|bengaluru"
```

When multiple experience mentions exist, use the **first** one whose number is ≤ 15 (ignore "15+ years in business").

- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → all pass.
- [ ] **Step 5: Commit** `feat: experience, pay and key extraction`

---

### Task 3: Greenhouse, Lever, Ashby fetchers

**Files:** Create `jobscout/sources/__init__.py`, `greenhouse.py`, `lever.py`, `ashby.py`; Fixtures `tests/fixtures/{greenhouse,lever,ashby}.json` (2–3 trimmed real-shaped postings each, including one Bengaluru Flutter role and one non-Bangalore role); Test `tests/test_sources_ats.py`

**Interfaces:**
- Consumes: `Company`, `Job`, `SourceError`, `html_to_text`, `parse_pay`, `make_key`
- Produces: each module `fetch(client: httpx.Client, company: Company) -> list[Job]`; dispatcher `fetch_company(client, company, fx_to_inr) -> list[Job]` in `sources/__init__.py` (returns `[]` for `ats == "none"`). All produced jobs have `source` = ATS name, `ats_id` set, `verified=True`, `verified_url=url`, key via `make_key(..., source, ats_id)`, `pay` parsed from structured compensation if present else from description.

Endpoints and field mapping (spec §6.2):
- Greenhouse `GET https://boards-api.greenhouse.io/v1/boards/{ats_id}/jobs?content=true` → `jobs[]`: `id`, `title`, `location.name`, `absolute_url`, `first_published` (fallback `updated_at`), `content` (HTML-escaped HTML).
- Lever `GET https://api.lever.co/v0/postings/{ats_id}?mode=json` → list: `id`, `text`, `categories.location`, `workplaceType` ("remote" → `is_remote`), `hostedUrl`, `createdAt` (epoch ms), `descriptionPlain` + `additionalPlain` + list contents, `salaryRange{min,max,currency,interval}`.
- Ashby `GET https://api.ashbyhq.com/posting-api/job-board/{ats_id}?includeCompensation=true` → `jobs[]`: `id`, `title`, `location`, `isRemote`, `jobUrl`, `publishedAt`, `descriptionPlain`, `compensation.summaryComponents`.

- [ ] **Step 1: Write the failing tests** (use `respx` to serve fixtures)

```python
def test_greenhouse_maps_fields(gh_mock):
    jobs = fetch_company(httpx.Client(), Company(name="Acme", ats="greenhouse", ats_id="acme", pay_tier="A", type="product"), {})
    j = next(j for j in jobs if "Flutter" in j.title)
    assert j.key.startswith("greenhouse:acme:")
    assert j.verified and j.verified_url == j.url
    assert "<" not in j.description
    assert j.posted_at is not None

def test_lever_remote_and_salary(lever_mock): ...   # asserts is_remote True for workplaceType remote; pay from salaryRange
def test_ashby_maps_fields(ashby_mock): ...         # asserts key prefix "ashby:", is_remote from isRemote

def test_http_error_raises_source_error():
    with respx.mock: 
        respx.get(url__startswith="https://boards-api.greenhouse.io").respond(500)
        with pytest.raises(SourceError, match="greenhouse"):
            fetch_company(httpx.Client(), Company(name="Acme", ats="greenhouse", ats_id="acme", pay_tier="A", type="product"), {})

def test_malformed_json_raises_source_error(): ...  # respond(200, text="<html>") → SourceError
```

- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → pass.
- [ ] **Step 5: Commit** `feat: greenhouse, lever, ashby fetchers`

---

### Task 4: Workday fetcher

**Files:** Create `jobscout/sources/workday.py`; Fixtures `tests/fixtures/workday_list.json`, `workday_detail.json`; Test `tests/test_sources_workday.py`

**Interfaces:**
- Consumes/Produces: same `fetch(client, company) -> list[Job]` contract as Task 3; registered in the dispatcher.

Base = `https://{ats_id}.wd{workday_wd}.myworkdayjobs.com`. For each search text in `["Flutter", "Android", "iOS", "Mobile"]`: `POST {base}/wday/cxs/{ats_id}/{workday_site}/jobs` with `{"appliedFacets": {}, "limit": 20, "offset": n, "searchText": text}`, paginate while `offset < total`. Each `jobPostings[]` has `title`, `externalPath`, `locationsText`, `postedOn`. **Prefilter by title with `role_keywords` before fetching details** to limit requests. Detail: `GET {base}/wday/cxs/{ats_id}/{workday_site}{externalPath}` → `jobPostingInfo.jobDescription` (HTML), `jobReqId`, `externalUrl`, `startDate`. Dedupe across search texts by `jobReqId`.

- [ ] **Step 1: Write failing tests:** `test_workday_paginates_and_fetches_details` (asserts 2 POSTs for total=25, details fetched only for mobile titles, key `workday:<company>:<jobReqId>`), `test_workday_dedupes_across_search_texts`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → pass.
- [ ] **Step 5: Commit** `feat: workday fetcher`

---

### Task 5: Google Jobs search (SerpAPI)

**Files:** Create `jobscout/sources/google_jobs.py`; Fixture `tests/fixtures/serpapi_jobs.json`; Test `tests/test_sources_google.py`

**Interfaces:**
- Produces:
  - `search(client: httpx.Client, query: str, api_key: str, location: str, fx_to_inr: dict) -> list[Job]` — `GET https://serpapi.com/search.json?engine=google_jobs&q=…&location=…&hl=en&gl=in&api_key=…`, **first page only** (one search credit per query). Map `jobs_results[]`: `title`, `company_name`, `location`, `description`, `job_id`, `detected_extensions.posted_at` ("3 days ago" → date relative to today; "30+ days ago" → 30), `detected_extensions.work_from_home` → `is_remote`, `apply_options[].link` → `apply_links`, `detected_extensions.salary` → `parse_pay`. `source="google_jobs"`, `verified=False`, `url` = first apply link, key = `make_key(company, title, city)` (no ats_id).
  - `quota_left(client, api_key) -> int | None` — `GET https://serpapi.com/account.json?api_key=…` → `total_searches_left`; `None` on error.
- SerpAPI JSON with an `"error"` key, or HTTP 429/401, → `SourceError("google_jobs: <error>")`.

- [ ] **Step 1: Write failing tests:** `test_search_maps_results` (asserts apply_links populated, `verified is False`, posted_at = today − 3 for "3 days ago"), `test_quota_error_raises_source_error` (both 429 and `{"error": "Your account has run out of searches."}`), `test_quota_left_parses`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → pass.
- [ ] **Step 5: Commit** `feat: serpapi google jobs source`

---

### Task 6: Filters

**Files:** Create `jobscout/filters.py`; Test `tests/test_filters.py`

**Interfaces:**
- Consumes: `Job`, `Settings`, `parse_experience`
- Produces:
  - `prefilter(job: Job, s: Settings) -> str | None` — returns a drop reason or `None` to keep. Order: location (city keyword in location, or `is_remote`/remote keyword **and** location mentions India or is blank/"anywhere"), role (any `role_keywords` in title), seniority (any `seniority_blocklist` in title), pay (`job.pay` set and `max_lpa < 15` → drop).
  - `experience_bucket(job: Job, s: Settings) -> tuple[Literal["main","unverified","drop"], str | None]` — run **after** verification on the verified description; sets `job.exp`. Rules (spec §6.3): `exp.min >= 4` → drop "asks 4+ yrs"; `exp.min >= 3` → unverified "asks 3+ yrs"; fits (range contains 1.5, or `min <= 2`) → main; no exp stated → main if title contains a `junior_title_markers` entry **or** title has no seniority word (already guaranteed by prefilter) — else unverified "no experience stated".

Note: since prefilter already removes seniority titles, "no exp stated" jobs that survive are always main. Keep the explicit check anyway so the function is correct on its own.

- [ ] **Step 1: Write failing tests:**

```python
@pytest.mark.parametrize("loc,remote,keep", [
    ("Bengaluru, Karnataka", False, True), ("Bangalore", False, True),
    ("Pune", False, False), ("Remote - India", True, True), ("Remote - US", True, False),
])
def test_location(loc, remote, keep, settings): ...

def test_senior_title_dropped(settings): assert prefilter(job(title="Senior Flutter Engineer"), settings) == "seniority"
def test_sde2_dropped(settings): assert prefilter(job(title="SDE II - Android"), settings) == "seniority"
def test_non_mobile_dropped(settings): assert prefilter(job(title="Backend Engineer"), settings) == "role"
def test_pay_top_below_15_dropped(settings): assert prefilter(job(pay=PayRange(min_lpa=8, max_lpa=12)), settings) == "pay"
def test_pay_crossing_15_kept(settings): assert prefilter(job(pay=PayRange(min_lpa=10, max_lpa=18)), settings) is None

@pytest.mark.parametrize("desc,bucket", [
    ("1-3 years", "main"), ("0-2 years", "main"), ("2-4 years", "main"),
    ("3-5 years", "unverified"), ("4+ years", "drop"), ("", "main"),
])
def test_experience_bucket(desc, bucket, settings):
    assert experience_bucket(job(description=desc), settings)[0] == bucket
```

- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → pass.
- [ ] **Step 5: Commit** `feat: location, role, seniority, pay and experience filters`

---

### Task 7: Verification and re-check

**Files:** Create `jobscout/verify.py`; Test `tests/test_verify.py`

**Interfaces:**
- Consumes: `Job`, `Company`, `Settings`, `normalize_company`, `normalize_title`, `html_to_text`
- Produces:
  - `build_ats_index(jobs: list[Job]) -> dict[str, list[Job]]` keyed by `normalize_company(job.company)`.
  - `check_page(client: httpx.Client, url: str, title: str, s: Settings) -> bool` — GET with `follow_redirects=True`, timeout 15s, a normal desktop User-Agent. True only if: status 200; if redirected, final URL path has ≥ 2 segments (not a generic `/` or `/careers`); `rapidfuzz.fuzz.partial_ratio(normalize_title(title), normalize_title(page_text)) >= 90`; no `closed_phrases` in lowercased page text. Any network error → False.
  - `is_allowed_link(url: str, company: str, companies: dict[str, Company], s: Settings) -> bool` — False if host ends with any `job_board_domains`; True if host ends with any `ats_host_domains`, or with any of the known company's `domains`, or (unknown company) host's labels contain `normalize_company(company).replace(" ", "")`.
  - `verify_aggregated(job: Job, index: dict[str, list[Job]], companies: dict[str, Company], client, s) -> Job` — path 1: candidates from `index[normalize_company(job.company)]` with `fuzz.token_set_ratio(titles) >= 85` and same city or both remote → return **the ATS job** (it carries the canonical key, URL, and description) with `verified=True`. Path 2: first `apply_links` entry passing `is_allowed_link` and `check_page` → copy with `verified=True`, `verified_url=link`, description replaced by page text. Else copy with `verified=False`, `reason="not found on company site"`.
  - `is_still_open(key: str, verified_url: str, ats_keys_seen: set[str], ats_sources_ok: set[str], client, s) -> bool | None` — for ATS keys (`greenhouse:`/`lever:`/`ashby:`/`workday:` prefix): if that company's feed fetched OK this run, return `key in ats_keys_seen`; if the feed failed, return `None` (unknown, don't close). For page-verified keys: `check_page(...)`.

  `ats_sources_ok` holds `f"{source}:{normalize_company(name)}"` for every feed that fetched without `SourceError`.

- [ ] **Step 1: Write failing tests:** `test_path1_returns_ats_job_key`, `test_path1_requires_same_city`, `test_job_board_link_never_verifies` (linkedin.com apply link serving a page with the title → unverified), `test_company_domain_page_verifies`, `test_hosted_ats_domain_verifies` (darwinbox.in), `test_closed_phrase_fails_check`, `test_redirect_to_generic_careers_fails`, `test_is_still_open_ats_missing_means_closed`, `test_is_still_open_unknown_when_feed_failed`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → pass.
- [ ] **Step 5: Commit** `feat: job verification and re-check`

---

### Task 8: Scoring

**Files:** Create `jobscout/score.py`; Test `tests/test_score.py`

**Interfaces:**
- Consumes: `Job`, `Company | None`, `Settings`
- Produces: `score(job: Job, company: Company | None, s: Settings, today: date) -> int` (weights scale each factor: factor_points × weight / default_max, rounded at the end). Each factor's raw points per spec §6.5:
  - **Pay:** listed → `30` if `mid_lpa >= 15` else `18`; unlisted → tier A 30 / B 20 / C 10 / unknown company 8.
  - **Exp** (uses `job.exp`, set in Task 6): `None` → 25 if title has a `junior_title_markers` entry else 12; `max is not None and max <= 2 and min < 1` → 18; `min >= 2 and (max or min) > 3` → 15; otherwise 25.
  - **Stack:** any `title_stack_keywords` in title → 20; else any `desc_stack_keywords` in description → 12; else "react native" in title or description → 8; else 0.
  - **Fresh:** `posted_at` None → 7; days ≤ 3 → 15; ≥ 30 → 0; else `15 * (30 - d) / 27`.
  - **Company:** product 10, service 3, unknown 5.

- [ ] **Step 1: Write failing tests:**

```python
def test_ideal_job_scores_100(s):
    j = job(title="Flutter Developer (SDE-1)", exp=ExpRange(min=1, max=3), posted_at=TODAY)
    assert score(j, company(tier="A", type="product"), s, TODAY) == 100

def test_unknown_company_no_info(s):
    j = job(title="Mobile Developer", description="", exp=None, posted_at=None)
    assert score(j, None, s, TODAY) == 8 + 12 + 0 + 7 + 5   # 32

def test_pay_crossing_range_partial(s):
    j = job(pay=PayRange(min_lpa=10, max_lpa=18))          # mid 14
    assert pay_points(j, None, s) == 18

def test_freshness_decay(s):
    assert fresh_points(job(posted_at=TODAY - timedelta(days=16)), TODAY) == pytest.approx(7.78, abs=0.01)
```

(Expose `pay_points`, `exp_points`, `stack_points`, `fresh_points`, `company_points` as module-level helpers.)

- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → pass.
- [ ] **Step 5: Commit** `feat: job scoring`

---

### Task 9: Google Sheet store

**Files:** Create `jobscout/sheet.py`; Test `tests/test_sheet.py`

**Interfaces:**
- Constants: `JOBS_COLUMNS = ["Score","Company","Title","Location","Exp required","Pay","Stack","Posted","First seen","Verified URL","Source","Closed on site","Status","Notes","Key"]`; `UNVERIFIED_COLUMNS = ["Score","Company","Title","Location","Exp required","Pay","Posted","First seen","URL","Source","Reason","Key"]`; `STATE_COLUMNS = ["key","first_seen","alerted","hidden","tab"]`; `SOURCES_COLUMNS = ["source","last_count","last_run"]`; `RUNS_COLUMNS = ["time","per_source","new","verified","alerted","errors"]`; `OWNER_COLUMNS = {"Status","Notes"}`; `STATUSES = ["New","Applied","Interviewing","Rejected","Ignored","Closed"]`.
- `StateRow` (dataclass: key, first_seen: date, alerted: bool, hidden: bool, tab: Literal["jobs","unverified"])
- Pure: `plan_update(jobs_rows: list[dict], state: dict[str, StateRow], main: list[Job], unverified: list[Job], closed_keys: set[str], today: date) -> SheetUpdate` where `SheetUpdate(state: dict[str, StateRow], jobs_updates: dict[str, dict], jobs_appends: list[dict], unverified_rows: list[dict], new_main: list[Job])`. Rules:
  - A State key with `tab == "jobs"`, not hidden, missing from `jobs_rows` → set `hidden=True` (owner deleted it).
  - Hidden keys are skipped everywhere (no update, no append, not in `new_main`).
  - A main job whose key is in `jobs_rows` → `jobs_updates[key]` with tool-owned columns only (never Status/Notes).
  - A main job whose key is not in State → append with `Status="New"`, add to State, include in `new_main`.
  - A key in State but not in `jobs_rows` and not hidden (e.g. it was in unverified before) → append and move it to `tab="jobs"`.
  - For keys in `closed_keys`: set "Closed on site" = today; if the row's Status is `New`, include `Status: "Closed"` in the update (the only time the tool writes Status).
  - Unverified tab is fully rewritten each run (tool-owned), excluding hidden keys and keys already on Jobs.
- Adapter: `class GSheetStore(sheet_id: str, service_account_json: str)` with `load() -> tuple[list[dict], dict[str, StateRow], dict[str, int]]` (jobs rows by header name, state, source last counts), `apply(update: SheetUpdate) -> None` (update cells by locating each key's row via the Key column and each column by header name; append rows; `worksheet.sort((score_col, "des"))` on the data range so owner columns move with rows; rewrite Unverified; rewrite State and Sources), `save_sources(counts: dict[str,int])`, `save_state(state: dict[str, StateRow])` (rewrites the State tab only), `append_run(row: dict)`. `ensure_tabs()` creates missing tabs with headers, hides State and Sources, and adds a Status dropdown validation with `STATUSES`. Is the store empty? `load()` returning empty state ⇒ first run.

- [ ] **Step 1: Write failing tests** (pure `plan_update` only; the adapter is checked manually in Task 12):

```python
def test_new_job_appended_and_reported(): ...           # key in new_main, Status "New", State row added
def test_status_notes_preserved():
    rows = [{"Key": "k1", "Status": "Applied", "Notes": "call Fri", "Score": "70"}]
    up = plan_update(rows, {"k1": st("k1")}, [job(key="k1", score=90)], [], set(), TODAY)
    assert "Status" not in up.jobs_updates["k1"] and "Notes" not in up.jobs_updates["k1"]
    assert up.jobs_updates["k1"]["Score"] == 90
def test_deleted_row_becomes_hidden():
    up = plan_update([], {"k1": st("k1", tab="jobs")}, [job(key="k1")], [], set(), TODAY)
    assert up.state["k1"].hidden and not up.jobs_appends and not up.new_main
def test_closed_sets_status_only_when_new(): ...       # New → Closed; Applied stays untouched, Closed on site set
def test_unverified_promoted_to_jobs(): ...            # state tab=unverified, now main → appended, tab=jobs, in new_main only if not alerted
def test_unverified_excludes_jobs_and_hidden(): ...
```

- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → pass.
- [ ] **Step 5: Commit** `feat: google sheet store with owner-safe updates`

---

### Task 10: Telegram alerts

**Files:** Create `jobscout/alerts.py`; Test `tests/test_alerts.py`

**Interfaces:**
- Produces: `format_job(job: Job, company: Company | None) -> str`; `class TelegramNotifier(token: str, chat_id: str, client: httpx.Client)` with `send(text: str) -> None`, `send_job(job, company)`, `send_summary(jobs: list[Job], total: int)`, `send_health(problems: list[str])`. `send` = `POST https://api.telegram.org/bot{token}/sendMessage` JSON `{"chat_id", "text", "parse_mode": "HTML", "disable_web_page_preview": True}`; on failure log and continue (never raise). `class NullNotifier` with the same methods, for `--dry-run`.

Exact formats (all user values HTML-escaped):

```
🔥 {score}/100 · {title}
{company} · {location}
Exp: {exp or "not stated"} · Pay: {listed "12–18 LPA" | "est. tier A" | "unknown"}
{verified_url}
```
```
📋 Job Scout is live: {total} verified jobs found. Top {n}:
1. {score} · {title} — {company}
   {verified_url}
...
```
```
⚠️ Job Scout health
• {problem}
```

- [ ] **Step 1: Write failing tests:** `test_format_job_escapes_html` (title `"Flutter <SDE-1> & co"` → `&lt;SDE-1&gt; &amp;`), `test_format_job_pay_variants`, `test_summary_top10_sorted_by_score`, `test_send_failure_does_not_raise` (respx 500).
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → pass.
- [ ] **Step 5: Commit** `feat: telegram notifier`

---

### Task 11: Pipeline orchestration

**Files:** Create `jobscout/pipeline.py`; Test `tests/test_pipeline.py`

**Interfaces:**
- Consumes everything above.
- Produces: `RunReport` dataclass (`per_source: dict[str,int]`, `new: int`, `verified: int`, `alerted: int`, `errors: list[str]`) and
  `run(settings: Settings, companies: list[Company], store, notifier, client: httpx.Client, today: date, with_search: bool, serpapi_key: str | None) -> RunReport`.
  `store` is any object with `GSheetStore`'s `load/apply/save_sources/save_state/append_run` methods (tests pass a fake).

Order:
1. `store.load()`; `first_run = not state`.
2. ATS: `fetch_company` for each company with `ats != "none"`; catch `SourceError` → errors; record `ats_sources_ok`, `ats_keys_seen`, per-source counts.
3. Search (if `with_search` and key): each query via `search`; catch `SourceError` → errors and stop further queries. Then `quota_left`; below `quota_warn_below` → error line "SerpAPI searches left: N".
4. `prefilter` everything; drop rejects.
5. Dedupe ATS jobs by key. `index = build_ats_index(ats_jobs)`. Each aggregated job → `verify_aggregated`. Merge by key (an aggregated job that resolved to an ATS job collapses into it).
6. Unverified aggregated jobs → `unverified` with their reason. Verified → `experience_bucket`: main / unverified (reason) / drop.
7. `score` all main and unverified jobs.
8. Closed check: for each Jobs row whose Status is not Closed/Rejected/Ignored and whose key isn't in this run's main set → `is_still_open`; `False` → `closed_keys`.
9. Health: for each source with previous `last_count > 0` and now 0 (and no error) → "{source} returned 0 jobs (had N)".
10. `update = plan_update(...)`; `store.apply(update)`; `store.save_sources(counts)`.
11. Alerts: if `first_run` → `send_summary(sorted main, total)` and mark all as alerted; else `send_job` for each `new_main` job with `score >= alert_threshold` and not alerted, then set `update.state[key].alerted = True` for every job alerted (or, on first run, every main job) and call `store.save_state(update.state)`. Alerts go out only **after** `store.apply` succeeds, so a failed sheet write never produces alerts that weren't recorded.
12. If errors → `send_health(errors)`. `store.append_run(report)`. Return report.

- [ ] **Step 1: Write failing tests** with a `FakeStore` (in-memory dicts), `FakeNotifier` (records calls), and respx-mocked sources:
  - `test_first_run_sends_one_summary`: two runs back to back; first sends exactly one summary and no job alerts; second with no new jobs sends nothing.
  - `test_new_high_score_alerts_once`: a job at score ≥ 70 appears in run 2 → one `send_job`; run 3 → none.
  - `test_low_score_not_alerted`.
  - `test_duplicate_across_sources_alerts_once`: same Lever job also returned by SerpAPI → one row, one alert, key has `lever:` prefix.
  - `test_failing_source_does_not_stop_run`: one Greenhouse company returns 500, SerpAPI returns 429 → other jobs still written; one `send_health` call listing both.
  - `test_unverified_never_alerted`.
  - `test_feed_failure_does_not_close_jobs`: an existing Jobs row whose company feed errors stays open.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run the full suite `.venv/bin/pytest -v` → all pass.
- [ ] **Step 5: Commit** `feat: end-to-end pipeline`

---

### Task 12: CLI, company list, workflow, setup guide

**Files:** Create `jobscout/__main__.py`, `.github/workflows/scout.yml`, `docs/SETUP.md`; Modify `config/companies.yaml` (full list); Test `tests/test_cli.py`

**Interfaces:**
- CLI (argparse):
  - `python -m jobscout run [--search] [--dry-run]` — loads `.env` (python-dotenv), settings, companies; builds `GSheetStore` + `TelegramNotifier` (or `NullNotifier` with `--dry-run`, and with `--dry-run` prints the planned update instead of applying it); calls `run`; prints the `RunReport`. Missing env vars → exit 2 with a message naming them.
  - `python -m jobscout check-companies` — fetches every company feed, prints a table `name | ats | status (ok/ERROR) | total jobs | mobile jobs`, exits 1 if any errored.
- Workflow `scout.yml`: triggers `schedule` (`30 3 * * *`, `30 12 * * *`) + `workflow_dispatch` with boolean input `search`; job on `ubuntu-latest`, `actions/setup-python` 3.13, `pip install .`, run `python -m jobscout run` adding `--search` when `github.event.schedule == '30 3 * * *'` or `inputs.search`. Env from the five repo secrets. `timeout-minutes: 15`.

- [ ] **Step 1: Write failing test:** `test_run_missing_env_exits_2` (subprocess with empty env → return code 2, stderr names `SHEET_ID`).
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement CLI and workflow. **Step 4:** Run → pass.
- [ ] **Step 5: Company list.** Draft ~150 Bangalore-hiring product companies and funded startups in `config/companies.yaml` with ATS type/id, pay tier (A = known to pay 15+ LPA at SDE-1, B = often, C = sometimes), type, careers_url, domains. Find each ATS id from the company's careers page link (e.g. `jobs.lever.co/<id>`, `boards.greenhouse.io/<id>`, `jobs.ashbyhq.com/<id>`, `<tenant>.wd<n>.myworkdayjobs.com/<site>`). Companies with custom careers sites get `ats: none` + `careers_url` + `domains`.
- [ ] **Step 6:** Run `python -m jobscout check-companies`. Expected: every non-`none` row `ok`. Fix or set `ats: none` for any that error, then re-run until clean.
- [ ] **Step 7: Write `docs/SETUP.md`:** numbered, click-by-click steps for (1) a private GitHub repo + push, (2) Google Cloud project → enable Sheets API → service account → JSON key → create the spreadsheet → share with the service-account email as Editor → copy `SHEET_ID` from the URL, (3) SerpAPI sign-up + key, (4) Telegram @BotFather → `/newbot` → token; send the bot a message, open `https://api.telegram.org/bot<token>/getUpdates` to read `chat.id`, (5) fill `.env` locally and add the same five values as GitHub Actions secrets, (6) first local run `python -m jobscout run --search --dry-run`, then without `--dry-run`, (7) trigger the workflow manually once from the Actions tab, (8) how to edit `settings.yaml` weights/threshold and `companies.yaml`.
- [ ] **Step 8: Commit** `feat: cli, company list, workflow and setup guide`

---

### Task 13: Live smoke run (with the owner)

Requires the owner to have finished `docs/SETUP.md` steps 1–5.

- [ ] **Step 1:** `python -m jobscout run --search --dry-run`. Expected: report with > 0 jobs from ATS sources and from `google_jobs`, no errors, planned update printed.
- [ ] **Step 2:** `python -m jobscout run --search`. Expected: sheet has Jobs/Unverified/Runs tabs populated, State/Sources hidden, Status dropdown present; one Telegram summary received.
- [ ] **Step 3:** In the sheet: set one Status to Applied, add a note, delete one row, sort by Company. Run `python -m jobscout run` again. Expected: Status/note intact, deleted row not back, sheet re-sorted by Score, no job alerts for existing jobs.
- [ ] **Step 4:** Push the branch to the owner's private repo and trigger the workflow via `workflow_dispatch`. Expected: green run, a new row in Runs.
- [ ] **Step 5:** Spot-check 5 "verified" rows by opening their URLs: each is live, on the company's own system, and for ~1.5 yrs. Record any wrong ones as bugs before declaring done.
