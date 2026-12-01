"""One end-to-end run: fetch, filter, verify, score, write the sheet, alert."""

import json
import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

import httpx

from jobscout.extract import normalize_company
from jobscout.filters import experience_bucket, prefilter
from jobscout.models import Company, Job, Settings, SourceError
from jobscout.score import score
from jobscout.sheet import plan_update
from jobscout.sources import fetch_company
from jobscout.sources import google_jobs
from jobscout.verify import build_ats_index, is_still_open, verify_aggregated

log = logging.getLogger(__name__)

SEARCH_SOURCE = "google_jobs"
_DONE_STATUSES = {"Closed", "Rejected", "Ignored"}
_EMPTY_LOAD_MIN = 3


@dataclass
class RunReport:
    per_source: dict[str, int] = field(default_factory=dict)
    new: int = 0
    verified: int = 0
    alerted: int = 0
    errors: list[str] = field(default_factory=list)


def _source_key(company: Company) -> str:
    return f"{company.ats}:{normalize_company(company.name)}"


def _expected_jobs_rows(state) -> int:
    return sum(1 for s in state.values() if s.tab == "jobs" and not s.hidden)


def _append_run(store, report: RunReport) -> None:
    store.append_run({
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
        "per_source": json.dumps(report.per_source),
        "new": report.new,
        "verified": report.verified,
        "alerted": report.alerted,
        "errors": "; ".join(report.errors),
    })


def run(
    settings: Settings,
    companies: list[Company],
    store,
    notifier,
    client: httpx.Client,
    today: date,
    with_search: bool,
    serpapi_key: str | None,
) -> RunReport:
    s = settings
    report = RunReport()
    errors = report.errors
    by_norm = {normalize_company(c.name): c for c in companies}

    # 1. Load the sheet.
    jobs_rows, state, prev_counts = store.load()
    # First run until a job has reached the Jobs tab: earlier unverified-only runs don't count,
    # and lost State with Jobs rows still present is not a first run (no repeat summary).
    first_run = not jobs_rows and not any(st.tab == "jobs" for st in state.values())
    log.info("loaded %d Jobs rows, %d state keys (first run: %s)", len(jobs_rows), len(state), first_run)

    expected = _expected_jobs_rows(state)
    if not jobs_rows and expected >= _EMPTY_LOAD_MIN:
        msg = (f"Jobs tab loaded empty but {expected} jobs were expected — skipped this run's sheet "
               "write; if you deleted every row on purpose, also clear the State tab")
        log.error(msg)
        errors.append(msg)
        notifier.send_health(errors)
        _append_run(store, report)
        return report

    # 2. ATS feeds.
    ats_jobs: list[Job] = []
    ats_sources_ok: set[str] = set()
    ats_keys_seen: set[str] = set()
    failed_sources: set[str] = set()
    for company in companies:
        if company.ats == "none":
            continue
        src = _source_key(company)
        try:
            fetched = fetch_company(client, company, s.fx_to_inr)
        except SourceError as e:
            log.warning("source failed: %s", e)
            errors.append(str(e))
            failed_sources.add(src)
            continue
        except Exception as e:  # a fetcher bug must not abort the run
            log.exception("source %s failed unexpectedly", src)
            errors.append(f"{src}: unexpected {type(e).__name__}: {e}")
            failed_sources.add(src)
            continue
        ats_keys_seen.update(j.key for j in fetched)
        report.per_source[src] = len(fetched)
        ats_jobs.extend(fetched)
        log.info("%s: %d jobs", src, len(fetched))
        if not fetched and prev_counts.get(src, 0) > 0:
            # A feed that suddenly went empty is suspect: treat it as failed for the rest of
            # the run (closure unknown, search copies not re-verified, last good count kept)
            # until it returns jobs again. per_source keeps the 0 for the health line.
            log.warning("%s returned 0 jobs (had %d); treating as failed", src, prev_counts[src])
            failed_sources.add(src)
            continue
        ats_sources_ok.add(src)

    # 3. Search.
    aggregated: list[Job] = []
    if with_search and not serpapi_key:
        log.warning("search requested but no SerpAPI key set; skipping search")
        errors.append("SERPAPI_KEY not set — search skipped")
    if with_search and serpapi_key:
        search_ok = True
        for query in s.queries:
            try:
                aggregated.extend(google_jobs.search(client, query, serpapi_key, s.serpapi_location, s.fx_to_inr))
            except SourceError as e:
                log.warning("search failed, skipping remaining queries: %s", e)
                errors.append(str(e))
                search_ok = False
                break
            except Exception as e:  # a parser bug must not abort the run
                log.exception("search failed unexpectedly, skipping remaining queries")
                msg = str(e).replace(serpapi_key, "REDACTED")
                errors.append(f"{SEARCH_SOURCE}: unexpected {type(e).__name__}: {msg}")
                search_ok = False
                break
        if search_ok:
            report.per_source[SEARCH_SOURCE] = len(aggregated)
        else:
            failed_sources.add(SEARCH_SOURCE)
        left = google_jobs.quota_left(client, serpapi_key)
        if left is not None and left < s.quota_warn_below:
            errors.append(f"SerpAPI searches left: {left}")
        log.info("google_jobs: %d results, quota left %s", len(aggregated), left)

    # Path 1 matches against every fetched ATS job, so a search copy of a job that
    # prefilter dropped is recognised and dropped too.
    index = build_ats_index(ats_jobs)

    # 4. Prefilter.
    ats_jobs = [j for j in ats_jobs if prefilter(j, s) is None]
    aggregated = [j for j in aggregated if prefilter(j, s) is None]

    # 5. Dedupe ATS, verify aggregated, merge by key.
    verified: dict[str, Job] = {}
    for j in ats_jobs:
        verified.setdefault(j.key, j)
    agg_by_key: dict[str, Job] = {}
    for j in aggregated:
        agg_by_key.setdefault(j.key, j)
    # With its feed down, a known company's search copy can't be tied to its ATS key;
    # verifying it under the aggregated key would duplicate an existing row and re-alert.
    feed_down = {normalize_company(c.name) for c in companies if _source_key(c) in failed_sources}
    unverified: list[Job] = []
    for j in agg_by_key.values():
        if normalize_company(j.company) in feed_down:
            unverified.append(j.model_copy(update={"reason": "company feed unavailable this run"}))
            continue
        v = verify_aggregated(j, index, by_norm, client, s, ats_sources_ok)
        if not v.verified:
            unverified.append(v)
        elif v.key in ats_keys_seen:
            # Path 1: collapses into the ATS entry, or is dropped with it by prefilter.
            continue
        else:
            verified.setdefault(v.key, v)

    # 6. Experience buckets.
    main: list[Job] = []
    for j in verified.values():
        bucket, reason = experience_bucket(j, s)
        if bucket == "main":
            main.append(j)
        elif bucket == "unverified":
            unverified.append(j.model_copy(update={"reason": reason}))

    # 7. Score.
    def company_of(job: Job) -> Company | None:
        return by_norm.get(normalize_company(job.company))

    for j in main + unverified:
        j.score = score(j, company_of(j), s, today)
    log.info("%d main, %d unverified", len(main), len(unverified))

    # 8. Closed check.
    main_keys = {j.key for j in main}
    closed_keys: set[str] = set()
    for row in jobs_rows:
        key = row.get("Key")
        if not key or key in main_keys or row.get("Status") in _DONE_STATUSES:
            continue
        st = state.get(key)
        if st is not None and st.hidden:
            continue
        if is_still_open(key, row.get("Verified URL") or "", ats_keys_seen, ats_sources_ok,
                         client, s, companies=by_norm) is False:
            closed_keys.add(key)
    log.info("%d jobs closed on site", len(closed_keys))

    # 9. Feed health.
    for src, n in report.per_source.items():
        had = prev_counts.get(src, 0)
        if n == 0 and had > 0:
            errors.append(f"{src} returned 0 jobs (had {had})")

    # 10. Sheet write (raises on failure: no alerts for unrecorded jobs).
    pay_tier = {j.key: c.pay_tier for j in main + unverified if (c := company_of(j)) is not None}
    update = plan_update(jobs_rows, state, main, unverified, closed_keys, today, pay_tier)
    store.apply(update)
    counts = dict(report.per_source)
    for src in failed_sources:  # keep the last good count while a source is down
        if src in prev_counts:
            counts[src] = prev_counts[src]
    if not (with_search and serpapi_key) and SEARCH_SOURCE in prev_counts:
        counts[SEARCH_SOURCE] = prev_counts[SEARCH_SOURCE]
    store.save_sources(counts)

    # 11. Alerts.
    alerted = 0
    if first_run:
        if main:
            ranked = sorted(main, key=lambda j: j.score, reverse=True)
            notifier.send_summary(ranked, len(main))
            for j in main:
                if j.key in update.state:
                    update.state[j.key].alerted = True
            alerted = len(main)
    else:
        for j in update.new_main:
            st = update.state.get(j.key)
            if j.score >= s.alert_threshold and st is not None and not st.alerted:
                notifier.send_job(j, company_of(j))
                st.alerted = True
                alerted += 1
    store.save_state(update.state)
    log.info("alerted %d", alerted)

    # 12. Health + run log.
    report.new = len(update.new_main)
    report.verified = len(main)
    report.alerted = alerted
    if errors:
        notifier.send_health(errors)
    _append_run(store, report)
    return report
