import copy
import json
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
import respx

from jobscout.config import load_settings
from jobscout.models import Company
from jobscout.pipeline import RunReport, run
from jobscout.sheet import StateRow

TODAY = date.today()
SEARCH = "https://serpapi.com/search.json"
ACCOUNT = "https://serpapi.com/account.json"
LEVER_ACME = "https://api.lever.co/v0/postings/acme?mode=json"
GH = "https://boards-api.greenhouse.io/v1/boards/{}/jobs?content=true"

COMPANIES = [
    Company(name="Acme", ats="lever", ats_id="acme", pay_tier="A", type="product", domains=["acme.com"]),
    Company(name="Beta", ats="greenhouse", ats_id="beta", pay_tier="C", type="service"),
    Company(name="Gamma", ats="greenhouse", ats_id="gamma", pay_tier="B", type="product"),
]


# ---------------------------------------------------------------- fakes

class FakeStore:
    def __init__(self, jobs_rows=None, state=None, counts=None):
        self.jobs_rows: list[dict] = jobs_rows or []
        self.state: dict[str, StateRow] = state or {}
        self.counts: dict[str, int] = counts or {}
        self.unverified_rows: list[dict] = []
        self.runs: list[dict] = []
        self.calls: list[str] = []

    def load(self):
        self.calls.append("load")
        return copy.deepcopy(self.jobs_rows), copy.deepcopy(self.state), dict(self.counts)

    def apply(self, update):
        self.calls.append("apply")
        by_key = {r["Key"]: r for r in self.jobs_rows}
        for key, changes in update.jobs_updates.items():
            if key in by_key:
                by_key[key].update(changes)
        self.jobs_rows.extend(copy.deepcopy(update.jobs_appends))
        self.unverified_rows = copy.deepcopy(update.unverified_rows)
        self.state = copy.deepcopy(update.state)

    def save_state(self, state):
        self.calls.append("save_state")
        self.state = copy.deepcopy(state)

    def save_sources(self, counts):
        self.calls.append("save_sources")
        self.counts = dict(counts)

    def append_run(self, row):
        self.calls.append("append_run")
        self.runs.append(row)

    def row(self, key):
        return next(r for r in self.jobs_rows if r["Key"] == key)


class FailingStore(FakeStore):
    def apply(self, update):
        raise RuntimeError("sheet write failed")


class FakeNotifier:
    def __init__(self):
        self.jobs: list = []
        self.summaries: list = []
        self.health: list[list[str]] = []

    def send_job(self, job, company):
        self.jobs.append((job, company))

    def send_summary(self, jobs, total):
        self.summaries.append((jobs, total))

    def send_health(self, problems):
        self.health.append(list(problems))

    @property
    def total(self):
        return len(self.jobs) + len(self.summaries) + len(self.health)


# ---------------------------------------------------------------- source payloads

def _ms(d: date) -> int:
    return int(datetime(d.year, d.month, d.day, 12, tzinfo=UTC).timestamp() * 1000)


def lever_post(id_, title, desc="Build apps in Flutter and Dart. 1-3 years experience.", posted=TODAY,
               salary=True):
    p = {"id": id_, "text": title, "categories": {"location": "Bengaluru"},
         "hostedUrl": f"https://jobs.lever.co/acme/{id_}", "descriptionPlain": desc,
         "createdAt": _ms(posted)}
    if salary:
        p["salaryRange"] = {"min": 2_000_000, "max": 3_000_000, "currency": "INR",
                            "interval": "per-year-salary"}
    return p


HIGH = lever_post("a1", "Flutter Developer SDE-1")
HIGH2 = lever_post("a2", "Android Developer SDE-1")
THREE_PLUS = lever_post("a3", "Flutter Developer", desc="Flutter apps. 3+ years experience.")


def gh_post(id_, title, posted=TODAY - timedelta(days=60)):
    return {"id": id_, "title": title, "location": {"name": "Bengaluru"},
            "absolute_url": f"https://boards.greenhouse.io/beta/jobs/{id_}",
            "content": "Work on our mobile app.", "first_published": posted.isoformat()}


LOW = gh_post(11, "Mobile Developer")  # tier C, service, old, no stack -> low score
LOW2 = gh_post(12, "Mobile Engineer")


def serp_job(company="Zeta Apps", title="Flutter Developer", link="https://www.linkedin.com/jobs/view/9",
             salary="20-30 LPA"):
    return {"company_name": company, "title": title, "location": "Bengaluru, Karnataka, India",
            "description": "Build mobile apps.", "apply_options": [{"link": link}],
            "detected_extensions": {"posted_at": "1 day ago", "salary": salary}}


def mock_sources(router, lever=(), beta=(), gamma=(), serp=None, quota=100):
    """Each feed arg is a list of postings or an int HTTP status to fail with."""
    def feed(url, payload, wrap):
        if isinstance(payload, int):
            router.get(url).respond(payload)
        else:
            router.get(url).respond(200, json=wrap(list(payload)))

    feed(LEVER_ACME, lever, lambda p: p)
    feed(GH.format("beta"), beta, lambda p: {"jobs": p})
    feed(GH.format("gamma"), gamma, lambda p: {"jobs": p})
    if serp is not None:
        if isinstance(serp, httpx.Response):
            router.get(SEARCH, name="search").mock(return_value=serp)
        else:
            router.get(SEARCH, name="search").respond(200, json=serp)
        router.get(ACCOUNT).respond(200, json={"total_searches_left": quota})


@pytest.fixture
def settings():
    return load_settings()


def do_run(settings, store, notifier, *, search=False, extra=None, **sources) -> RunReport:
    with respx.mock(assert_all_called=False) as router:
        mock_sources(router, **sources)
        if extra:
            extra(router)
        with httpx.Client() as client:
            return run(settings, COMPANIES, store, notifier, client, TODAY,
                       with_search=search, serpapi_key="k" if search else None)


# ---------------------------------------------------------------- tests

def test_first_run_sends_one_summary(settings):
    store, n = FakeStore(), FakeNotifier()
    rep = do_run(settings, store, n, lever=[HIGH], beta=[LOW])
    assert len(n.summaries) == 1 and n.jobs == [] and n.health == []
    jobs, total = n.summaries[0]
    assert total == 2 and [j.key for j in jobs] == ["lever:acme:a1", "greenhouse:beta:11"]
    assert all(s.alerted for s in store.state.values())
    assert rep.new == 2 and rep.verified == 2 and rep.alerted == 2 and rep.errors == []
    assert len(store.jobs_rows) == 2

    n2 = FakeNotifier()
    rep2 = do_run(settings, store, n2, lever=[HIGH], beta=[LOW])
    assert n2.total == 0
    assert rep2.new == 0 and rep2.alerted == 0
    assert len(store.jobs_rows) == 2


def test_new_high_score_alerts_once(settings):
    store = FakeStore()
    do_run(settings, store, FakeNotifier(), beta=[LOW])

    n2 = FakeNotifier()
    rep = do_run(settings, store, n2, beta=[LOW], lever=[HIGH])
    assert [j.key for j, _ in n2.jobs] == ["lever:acme:a1"]
    job, company = n2.jobs[0]
    assert job.score >= settings.alert_threshold and company.name == "Acme"
    assert n2.summaries == [] and rep.alerted == 1
    assert store.state["lever:acme:a1"].alerted is True
    assert store.runs[-1]["alerted"] == 1

    n3 = FakeNotifier()
    do_run(settings, store, n3, beta=[LOW], lever=[HIGH])
    assert n3.total == 0


def test_low_score_not_alerted(settings):
    store = FakeStore()
    do_run(settings, store, FakeNotifier(), beta=[LOW])
    n = FakeNotifier()
    rep = do_run(settings, store, n, beta=[LOW, LOW2])
    assert rep.new == 1 and n.jobs == []
    assert store.row("greenhouse:beta:12")["Score"] < settings.alert_threshold


def test_duplicate_across_sources_alerts_once(settings):
    store = FakeStore()
    do_run(settings, store, FakeNotifier(), beta=[LOW])
    n = FakeNotifier()
    dup = serp_job(company="Acme", title="Flutter Developer SDE-1",
                   link="https://www.linkedin.com/jobs/view/1")
    rep = do_run(settings, store, n, search=True, beta=[LOW], lever=[HIGH],
                 serp={"jobs_results": [dup]})
    acme_rows = [r for r in store.jobs_rows if r["Company"] == "Acme"]
    assert [r["Key"] for r in acme_rows] == ["lever:acme:a1"]
    assert [j.key for j, _ in n.jobs] == ["lever:acme:a1"]
    assert store.unverified_rows == []
    assert rep.new == 1 and rep.per_source["google_jobs"] == len(settings.queries)  # raw, pre-dedupe


def test_failing_source_does_not_stop_run(settings):
    store = FakeStore()
    n = FakeNotifier()
    rep = do_run(settings, store, n, search=True, lever=[HIGH], beta=[LOW], gamma=500,
                 serp=httpx.Response(429, json={"error": "rate limited"}))
    assert {r["Key"] for r in store.jobs_rows} == {"lever:acme:a1", "greenhouse:beta:11"}
    assert len(n.health) == 1
    problems = n.health[0]
    assert any("greenhouse" in p and "gamma" in p for p in problems)
    assert any("google_jobs" in p for p in problems)
    assert len(rep.errors) == 2
    assert store.runs[-1]["errors"] == "; ".join(rep.errors)
    assert "greenhouse:gamma" not in rep.per_source
    assert rep.per_source["lever:acme"] == 1 and rep.per_source["greenhouse:beta"] == 1


def test_search_error_stops_further_queries(settings):
    store, n = FakeStore(), FakeNotifier()
    calls = {}

    def extra(router):
        calls["search"] = router.routes["search"]

    rep = do_run(settings, store, n, search=True, serp=httpx.Response(401, json={"error": "bad key"}),
                 quota=5, extra=extra)
    assert calls["search"].call_count == 1
    assert any("SerpAPI searches left: 5" in e for e in rep.errors)
    assert len(n.health) == 1


def test_unverified_never_alerted(settings):
    store = FakeStore()
    do_run(settings, store, FakeNotifier(), beta=[LOW])
    n = FakeNotifier()
    rep = do_run(settings, store, n, search=True, beta=[LOW], lever=[THREE_PLUS],
                 serp={"jobs_results": [serp_job()]})
    assert n.jobs == [] and n.summaries == []
    reasons = {r["Key"]: r["Reason"] for r in store.unverified_rows}
    assert reasons == {"lever:acme:a3": "asks 3+ yrs",
                       "zeta apps|flutter developer|bengaluru": "not found on company site"}
    assert all(r["Score"] >= settings.alert_threshold for r in store.unverified_rows)
    assert rep.verified == 1


def test_feed_failure_does_not_close_jobs(settings):
    key = "greenhouse:gamma:9"
    store = FakeStore(
        jobs_rows=[{"Key": key, "Status": "New", "Closed on site": "", "Verified URL": "https://x/9",
                    "Company": "Gamma"}],
        state={key: StateRow(key, TODAY, True, False, "jobs")},
        counts={"greenhouse:gamma": 4},
    )
    n = FakeNotifier()
    do_run(settings, store, n, gamma=503)
    row = store.row(key)
    assert row["Status"] == "New" and row["Closed on site"] == ""
    assert len(n.health) == 1 and not any("returned 0 jobs" in p for p in n.health[0])
    assert store.counts["greenhouse:gamma"] == 4  # previous count kept while the feed is down


def test_closed_job_marked_and_unknown_left_open(settings):
    gone, flaky, owner = "lever:acme:old", "foo|android developer|bengaluru", "lever:acme:rej"
    rows = [
        {"Key": gone, "Status": "New", "Closed on site": "", "Verified URL": "https://jobs.lever.co/acme/old"},
        {"Key": flaky, "Status": "Applied", "Closed on site": "", "Verified URL": "https://foo.com/jobs/1"},
        {"Key": owner, "Status": "Rejected", "Closed on site": "", "Verified URL": "https://x/rej"},
    ]
    state = {k: StateRow(k, TODAY, True, False, "jobs") for k in (gone, flaky, owner)}
    store = FakeStore(jobs_rows=rows, state=state)

    def extra(router):
        router.get("https://foo.com/jobs/1").respond(503)

    do_run(settings, store, FakeNotifier(), lever=[HIGH], extra=extra)
    assert store.row(gone)["Status"] == "Closed" and store.row(gone)["Closed on site"] == TODAY.isoformat()
    assert store.row(flaky)["Status"] == "Applied" and store.row(flaky)["Closed on site"] == ""
    assert store.row(owner)["Closed on site"] == ""


def test_feed_dropping_to_zero_is_reported(settings):
    store = FakeStore(counts={"lever:acme": 7})
    n = FakeNotifier()
    rep = do_run(settings, store, n, beta=[LOW])
    assert "lever:acme returned 0 jobs (had 7)" in rep.errors
    assert n.health == [rep.errors]


def test_empty_jobs_load_guard(settings):
    state = {f"k{i}": StateRow(f"k{i}", TODAY, True, False, "jobs") for i in range(3)}
    store = FakeStore(jobs_rows=[], state=state)
    n = FakeNotifier()
    rep = do_run(settings, store, n, lever=[HIGH], beta=[LOW])
    assert "apply" not in store.calls and "save_state" not in store.calls
    assert store.state == state  # nothing hidden
    assert n.jobs == [] and n.summaries == []
    assert len(n.health) == 1
    assert "Jobs tab loaded empty but 3 jobs were expected" in n.health[0][0]
    assert store.calls[-1] == "append_run" and store.runs[-1]["errors"] == rep.errors[0]


def test_empty_jobs_guard_ignores_hidden_and_unverified(settings):
    state = {
        "a": StateRow("a", TODAY, True, True, "jobs"),
        "b": StateRow("b", TODAY, True, True, "jobs"),
        "c": StateRow("c", TODAY, False, False, "unverified"),
        "d": StateRow("d", TODAY, True, False, "jobs"),
    }
    store = FakeStore(state=state)
    do_run(settings, store, FakeNotifier(), lever=[HIGH])
    assert "apply" in store.calls


def test_serpapi_no_results_is_not_an_error(settings):
    store, n = FakeStore(), FakeNotifier()
    holder = {}

    def extra(router):
        holder["route"] = router.routes["search"]

    rep = do_run(settings, store, n, search=True, beta=[LOW], extra=extra,
                 serp={"error": "Google hasn't returned any results for this query."})
    assert holder["route"].call_count == len(settings.queries)
    assert rep.errors == [] and n.health == []
    assert rep.per_source["google_jobs"] == 0


def test_apply_failure_propagates_without_alerts(settings):
    store, n = FailingStore(), FakeNotifier()
    with pytest.raises(RuntimeError):
        do_run(settings, store, n, lever=[HIGH])
    assert n.total == 0 and store.runs == []


def test_run_row_shape(settings):
    store = FakeStore()
    do_run(settings, store, FakeNotifier(), lever=[HIGH], beta=[LOW])
    row = store.runs[-1]
    assert set(row) == {"time", "per_source", "new", "verified", "alerted", "errors"}
    datetime.fromisoformat(row["time"])
    assert json.loads(row["per_source"]) == {"lever:acme": 1, "greenhouse:beta": 1, "greenhouse:gamma": 0}
    assert row["errors"] == ""


# ---------------------------------------------------------------- review fix round 1

def test_feed_outage_does_not_realert_via_search(settings):
    store = FakeStore()
    do_run(settings, store, FakeNotifier(), lever=[HIGH])  # first run: summary, alerted
    assert store.state["lever:acme:a1"].alerted

    def extra(router):
        router.get("https://jobs.lever.co/acme/a1").respond(
            200, html="<html><title>Flutter Developer SDE-1</title><body>Apply now</body></html>")

    n = FakeNotifier()
    dup = serp_job(company="Acme", title="Flutter Developer SDE-1", link="https://jobs.lever.co/acme/a1")
    rep = do_run(settings, store, n, search=True, lever=500, serp={"jobs_results": [dup]}, extra=extra)
    assert n.jobs == [] and n.summaries == []
    assert [r["Key"] for r in store.jobs_rows] == ["lever:acme:a1"]
    assert store.row("lever:acme:a1")["Closed on site"] == ""
    assert [r["Reason"] for r in store.unverified_rows] == ["company feed unavailable this run"]
    assert rep.new == 0


def test_search_copy_of_prefiltered_ats_job_is_dropped(settings):
    low_pay = lever_post("a9", "Flutter Developer SDE-1")
    low_pay["salaryRange"] = {"min": 500_000, "max": 800_000, "currency": "INR",
                              "interval": "per-year-salary"}  # prefilter drops: pay
    store = FakeStore()
    do_run(settings, store, FakeNotifier(), beta=[LOW])
    n = FakeNotifier()
    dup = serp_job(company="Acme", title="Flutter Developer SDE-1",
                   link="https://www.linkedin.com/jobs/view/1", salary=None)
    rep = do_run(settings, store, n, search=True, beta=[LOW], lever=[low_pay],
                 serp={"jobs_results": [dup]})
    assert store.unverified_rows == [] and rep.new == 0 and n.jobs == []
    assert [r["Key"] for r in store.jobs_rows] == ["greenhouse:beta:11"]


def test_empty_feed_does_not_close_jobs(settings):
    key = "lever:acme:a1"
    store = FakeStore(
        jobs_rows=[{"Key": key, "Status": "New", "Closed on site": "", "Verified URL": "https://x"}],
        state={key: StateRow(key, TODAY, True, False, "jobs")},
        counts={"lever:acme": 3},
    )
    n = FakeNotifier()
    rep = do_run(settings, store, n, lever=[])
    assert store.row(key)["Status"] == "New" and store.row(key)["Closed on site"] == ""
    assert "lever:acme returned 0 jobs (had 3)" in rep.errors and len(n.health) == 1


def test_lost_state_with_jobs_rows_is_not_first_run(settings):
    key = "lever:acme:a1"
    store = FakeStore(jobs_rows=[{"Key": key, "Status": "Applied", "Closed on site": "",
                                  "Verified URL": "https://jobs.lever.co/acme/a1"}])
    n = FakeNotifier()
    do_run(settings, store, n, lever=[HIGH, HIGH2])
    assert n.summaries == []
    assert [j.key for j, _ in n.jobs] == ["lever:acme:a2"]  # only the genuinely new one
    assert store.state[key].alerted is True


def test_unexpected_fetcher_exception_does_not_stop_run(settings, monkeypatch):
    import jobscout.pipeline as pipeline

    real = pipeline.fetch_company

    def flaky(client, company, fx):
        if company.name == "Beta":
            raise KeyError("jobs")
        return real(client, company, fx)

    def bad_search(*a, **k):
        raise TypeError("bad shape")

    monkeypatch.setattr(pipeline, "fetch_company", flaky)
    monkeypatch.setattr(pipeline.google_jobs, "search", bad_search)
    store, n = FakeStore(), FakeNotifier()
    rep = do_run(settings, store, n, search=True, lever=[HIGH], serp={"jobs_results": []})
    assert [r["Key"] for r in store.jobs_rows] == ["lever:acme:a1"]
    assert len(n.health) == 1
    assert any("greenhouse:beta" in p and "KeyError" in p for p in n.health[0])
    assert any("google_jobs" in p and "TypeError" in p for p in n.health[0])
    assert "greenhouse:beta" not in rep.per_source and "google_jobs" not in rep.per_source


# ---------------------------------------------------------------- review fix round 2

def test_empty_feed_two_runs_does_not_close_jobs(settings):
    key = "lever:acme:a1"
    store = FakeStore(
        jobs_rows=[{"Key": key, "Status": "New", "Closed on site": "", "Verified URL": "https://x"}],
        state={key: StateRow(key, TODAY, True, False, "jobs")},
        counts={"lever:acme": 3},
    )
    for _ in range(2):
        n = FakeNotifier()
        rep = do_run(settings, store, n, lever=[])
        assert store.row(key)["Status"] == "New" and store.row(key)["Closed on site"] == ""
        assert "lever:acme returned 0 jobs (had 3)" in rep.errors and len(n.health) == 1
        assert store.counts["lever:acme"] == 3 and rep.per_source["lever:acme"] == 0

    do_run(settings, store, FakeNotifier(), lever=[HIGH2])  # feed back: count resets
    assert store.counts["lever:acme"] == 1
    assert store.row(key)["Status"] == "Closed"  # now a healthy feed really lacks it


def test_empty_feed_search_copy_not_realerted(settings):
    store = FakeStore()
    do_run(settings, store, FakeNotifier(), lever=[HIGH])  # first run: alerted, last_count 1

    def extra(router):
        router.get("https://jobs.lever.co/acme/a1").respond(
            200, html="<html><title>Flutter Developer SDE-1</title><body>Apply now</body></html>")

    n = FakeNotifier()
    dup = serp_job(company="Acme", title="Flutter Developer SDE-1", link="https://jobs.lever.co/acme/a1")
    rep = do_run(settings, store, n, search=True, lever=[], serp={"jobs_results": [dup]}, extra=extra)
    assert n.jobs == [] and rep.new == 0
    assert [r["Key"] for r in store.jobs_rows] == ["lever:acme:a1"]
    assert store.row("lever:acme:a1")["Closed on site"] == ""
    assert [r["Reason"] for r in store.unverified_rows] == ["company feed unavailable this run"]


# ---------------------------------------------------------------- final review

def test_search_copy_of_ats_job_with_city_and_title_drift_alerts_once(settings):
    store = FakeStore()
    do_run(settings, store, FakeNotifier(), beta=[LOW])  # past the first-run summary

    ats = {"id": 31, "title": "Flutter Developer SDE-1", "location": {"name": "Bangalore - Hybrid"},
           "absolute_url": "https://boards.greenhouse.io/gamma/jobs/31",
           "content": "Flutter and Dart apps. 1-3 years experience. CTC 20-30 LPA",
           "first_published": TODAY.isoformat()}
    link = "https://boards.greenhouse.io/gamma/jobs/31"
    title = "Flutter Developer (SDE 1), Consumer App"

    def extra(router):
        router.get(link).respond(200, html=f"<html><h1>{title}</h1><body>Apply now</body></html>")

    n = FakeNotifier()
    dup = serp_job(company="Gamma", title=title, link=link)
    do_run(settings, store, n, search=True, beta=[LOW], gamma=[ats],
           serp={"jobs_results": [dup]}, extra=extra)
    gamma_rows = [r["Key"] for r in store.jobs_rows if r["Company"] == "Gamma"]
    assert gamma_rows == ["greenhouse:gamma:31"]
    assert [j.key for j, _ in n.jobs] == ["greenhouse:gamma:31"]


def test_search_without_key_reports_error_and_runs_ats(settings):
    store, n = FakeStore(), FakeNotifier()
    with respx.mock(assert_all_called=False) as router:
        mock_sources(router, lever=[HIGH])
        with httpx.Client() as client:
            rep = run(settings, COMPANIES, store, n, client, TODAY, with_search=True, serpapi_key=None)
    assert [r["Key"] for r in store.jobs_rows] == ["lever:acme:a1"]
    assert "SERPAPI_KEY not set — search skipped" in rep.errors
    assert n.health and "SERPAPI_KEY not set — search skipped" in n.health[0]


def test_first_run_with_only_unverified_keeps_summary_for_first_main_jobs(settings):
    store = FakeStore()
    n1 = FakeNotifier()
    do_run(settings, store, n1, lever=[THREE_PLUS])
    assert store.jobs_rows == [] and len(store.unverified_rows) == 1
    assert n1.total == 0

    n2 = FakeNotifier()
    rep = do_run(settings, store, n2, lever=[THREE_PLUS, HIGH], beta=[LOW])
    assert n2.jobs == [] and len(n2.summaries) == 1
    assert n2.summaries[0][1] == 2 and rep.alerted == 2
