import json
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest
import respx

from jobscout.models import SourceError
from jobscout.sources import google_jobs

FIX = Path(__file__).parent / "fixtures"
SEARCH = "https://serpapi.com/search.json"
ACCOUNT = "https://serpapi.com/account.json"
KEY = "sekrit-key-123"


def _search(client):
    return google_jobs.search(client, "android developer", KEY, "Bengaluru, India", {})


def test_search_maps_results():
    data = json.loads((FIX / "serpapi_jobs.json").read_text())
    with respx.mock:
        route = respx.get(SEARCH).respond(200, json=data)
        with httpx.Client() as c:
            jobs = _search(c)
    p = route.calls[0].request.url.params
    assert p["engine"] == "google_jobs" and p["q"] == "android developer"
    assert p["hl"] == "en" and p["gl"] == "in" and p["api_key"] == KEY
    assert len(jobs) == 2
    j = jobs[0]
    assert j.source == "google_jobs" and j.verified is False
    assert j.apply_links == ["https://in.linkedin.com/jobs/view/1", "https://www.naukri.com/job/2"]
    assert j.url == j.apply_links[0]
    assert j.posted_at == date.today() - timedelta(days=3)
    assert j.is_remote is True
    assert j.pay is not None
    assert j.ats_id is None
    assert j.key == google_jobs.make_key("Acme Labs", "Senior Android Engineer", "Bengaluru")
    j2 = jobs[1]
    assert j2.url == "https://www.google.com/search?q=jobs&htidocid=def456"
    assert j2.apply_links == []
    assert j2.posted_at == date.today() - timedelta(days=30)
    assert j2.is_remote is False


@pytest.mark.parametrize("text,delta", [("5 hours ago", 0), ("10 minutes ago", 0), ("1 day ago", 1), ("yesterday", None)])
def test_posted_at_variants(text, delta):
    got = google_jobs._posted_at(text)
    assert got == (None if delta is None else date.today() - timedelta(days=delta))


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(429, json={"error": "rate"}),
        httpx.Response(401, json={"error": "bad key"}),
        httpx.Response(200, json={"error": "Your account has run out of searches."}),
    ],
)
def test_quota_error_raises_source_error(response):
    with respx.mock:
        respx.get(SEARCH).mock(return_value=response)
        with httpx.Client() as c, pytest.raises(SourceError, match="google_jobs") as ei:
            _search(c)
    assert KEY not in str(ei.value)


def test_error_message_text_included():
    with respx.mock:
        respx.get(SEARCH).respond(200, json={"error": "Your account has run out of searches."})
        with httpx.Client() as c, pytest.raises(SourceError, match="run out of searches"):
            _search(c)


def test_quota_left_parses():
    with respx.mock:
        respx.get(ACCOUNT).respond(200, json={"total_searches_left": 87})
        with httpx.Client() as c:
            assert google_jobs.quota_left(c, KEY) == 87


@pytest.mark.parametrize("resp", [httpx.Response(500), httpx.Response(200, json={"x": 1}), httpx.Response(200, text="no")])
def test_quota_left_swallows_errors(resp):
    with respx.mock:
        respx.get(ACCOUNT).mock(return_value=resp)
        with httpx.Client() as c:
            assert google_jobs.quota_left(c, KEY) is None


def test_quota_left_swallows_network_error():
    with respx.mock:
        respx.get(ACCOUNT).mock(side_effect=httpx.ConnectError("boom"))
        with httpx.Client() as c:
            assert google_jobs.quota_left(c, KEY) is None


@pytest.mark.parametrize(
    "msg",
    ["Google hasn't returned any results for this query.", "GOOGLE HASN'T RETURNED ANY RESULTS for this query."],
)
def test_no_results_error_returns_empty(msg):
    with respx.mock:
        respx.get(SEARCH).respond(200, json={"error": msg})
        with httpx.Client() as c:
            assert _search(c) == []


def test_search_uses_long_timeout():
    import httpx
    import respx

    from jobscout.sources import google_jobs

    with respx.mock:
        route = respx.get("https://serpapi.com/search.json").respond(200, json={"jobs_results": []})
        google_jobs.search(httpx.Client(), "q", "k", "Bengaluru", {})
        assert route.calls.last.request.extensions["timeout"]["read"] == google_jobs.SEARCH_TIMEOUT == 75.0
