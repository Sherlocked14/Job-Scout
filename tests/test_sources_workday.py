import json
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest
import respx

from jobscout.models import Company, SourceError
from jobscout.sources import fetch_company
from jobscout.sources.workday import fetch, parse_posted_on

FIX = Path(__file__).parent / "fixtures"
BASE = "https://acme.wd5.myworkdayjobs.com"
LIST_URL = f"{BASE}/wday/cxs/acme/Careers/jobs"
DETAIL = f"{BASE}/wday/cxs/acme/Careers/job/Bengaluru"


def _co(**kw) -> Company:
    base = dict(name="Acme", ats="workday", ats_id="acme", workday_wd=5, workday_site="Careers", pay_tier="A", type="product")
    return Company(**{**base, **kw})


def _load(name: str):
    return json.loads((FIX / f"{name}.json").read_text())


def _mock_details(detail):
    routes = {}
    for req, body in detail.items():
        path = f"/wday/cxs/acme/Careers/job/Bengaluru/{'Android-Engineer' if req == 'R1' else 'iOS-Developer'}_{req}"
        routes[req] = respx.get(f"{BASE}{path}").respond(200, json=body)
    return routes


def test_workday_paginates_and_fetches_details():
    lst, detail = _load("workday_list"), _load("workday_detail")
    page2 = {"total": 0, "jobPostings": []}  # real Workday reports total only on page 1
    with respx.mock:
        # total=25, limit=20 -> offsets 0 and 20 for the first search text; others return empty
        def handler(request):
            body = json.loads(request.content)
            if body["searchText"] != "Flutter":
                return httpx.Response(200, json={"total": 0, "jobPostings": []})
            return httpx.Response(200, json=lst if body["offset"] == 0 else page2)

        post = respx.post(LIST_URL).mock(side_effect=handler)
        routes = _mock_details(detail)
        jobs = fetch(httpx.Client(), _co())
        flutter_calls = [c for c in post.calls if json.loads(c.request.content)["searchText"] == "Flutter"]
        assert [json.loads(c.request.content)["offset"] for c in flutter_calls] == [0, 20]
        assert json.loads(flutter_calls[0].request.content) == {
            "appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "Flutter"}
        assert all(r.call_count == 1 for r in routes.values())  # only mobile titles fetched, once
    assert {j.key for j in jobs} == {"workday:acme:R1", "workday:acme:R3"}
    r1 = next(j for j in jobs if j.ats_id == "R1")
    assert r1.source == "workday" and r1.verified and r1.verified_url == r1.url
    assert r1.url.endswith("/R1") and r1.posted_at == date(2026, 11, 20)
    assert "Kotlin" in r1.description and "<p>" not in r1.description


def test_workday_fallback_url_and_relative_date():
    lst, detail = _load("workday_list"), _load("workday_detail")
    with respx.mock:
        respx.post(LIST_URL).respond(200, json={"total": 4, "jobPostings": lst["jobPostings"]})
        _mock_details(detail)
        jobs = fetch(httpx.Client(), _co())
    r3 = next(j for j in jobs if j.ats_id == "R3")
    assert r3.url == f"{BASE}/Careers/job/Bengaluru/iOS-Developer_R3"
    assert r3.posted_at == date.today() - timedelta(days=3)


def test_workday_paginates_three_pages_when_later_totals_are_zero():
    lst = _load("workday_list")
    with respx.mock:
        def handler(request):
            body = json.loads(request.content)
            if body["searchText"] != "Flutter":
                return httpx.Response(200, json={"total": 0, "jobPostings": []})
            if body["offset"] == 0:
                return httpx.Response(200, json={**lst, "total": 45})
            return httpx.Response(200, json={"total": 0, "jobPostings": lst["jobPostings"]})

        post = respx.post(LIST_URL).mock(side_effect=handler)
        _mock_details(_load("workday_detail"))
        fetch(httpx.Client(), _co())
        offsets = [json.loads(c.request.content)["offset"] for c in post.calls if json.loads(c.request.content)["searchText"] == "Flutter"]
    assert offsets == [0, 20, 40]


def test_workday_dedupes_across_search_texts():
    lst, detail = _load("workday_list"), _load("workday_detail")
    with respx.mock:
        post = respx.post(LIST_URL).respond(200, json={"total": 4, "jobPostings": lst["jobPostings"]})
        routes = _mock_details(detail)
        jobs = fetch(httpx.Client(), _co())
    assert post.call_count == 4  # one per search text
    assert len(jobs) == 2
    assert all(r.call_count == 1 for r in routes.values())


@pytest.mark.parametrize("text,delta", [("Posted Today", 0), ("Posted Yesterday", 1), ("Posted 3 Days Ago", 3), ("Posted 30+ Days Ago", 30)])
def test_parse_posted_on(text, delta):
    assert parse_posted_on(text) == date.today() - timedelta(days=delta)


def test_parse_posted_on_unparseable():
    assert parse_posted_on("whenever") is None and parse_posted_on(None) is None


def test_workday_missing_fields_raises():
    with pytest.raises(SourceError, match="workday: Acme missing workday_wd/workday_site"):
        fetch(httpx.Client(), _co(workday_wd=None))


def test_workday_http_error_wrapped():
    with respx.mock:
        respx.post(LIST_URL).respond(500)
        with pytest.raises(SourceError, match="workday"):
            fetch(httpx.Client(), _co())


def test_workday_dispatch():
    with respx.mock:
        respx.post(LIST_URL).respond(200, json={"total": 0, "jobPostings": []})
        assert fetch_company(httpx.Client(), _co(), {}) == []
