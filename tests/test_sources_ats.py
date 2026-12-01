import json
from pathlib import Path

import httpx
import pytest
import respx

from jobscout.models import Company, SourceError
from jobscout.sources import fetch_company

FIX = Path(__file__).parent / "fixtures"


def _co(ats: str) -> Company:
    return Company(name="Acme", ats=ats, ats_id="acme", pay_tier="A", type="product")


def _load(name: str):
    return json.loads((FIX / f"{name}.json").read_text())


@pytest.fixture
def gh_mock():
    with respx.mock:
        respx.get(url__startswith="https://boards-api.greenhouse.io/v1/boards/acme/jobs").respond(
            200, json=_load("greenhouse")
        )
        yield


@pytest.fixture
def lever_mock():
    with respx.mock:
        respx.get(url__startswith="https://api.lever.co/v0/postings/acme").respond(200, json=_load("lever"))
        yield


@pytest.fixture
def ashby_mock():
    with respx.mock:
        respx.get(url__startswith="https://api.ashbyhq.com/posting-api/job-board/acme").respond(
            200, json=_load("ashby")
        )
        yield


def test_greenhouse_maps_fields(gh_mock):
    jobs = fetch_company(httpx.Client(), _co("greenhouse"), {})
    assert len(jobs) == 2
    j = next(j for j in jobs if "Flutter" in j.title)
    assert j.key.startswith("greenhouse:acme:")
    assert j.ats_id == "4012345" and j.source == "greenhouse"
    assert j.verified and j.verified_url == j.url
    assert j.location == "Bengaluru, India"
    assert "<" not in j.description and "Build apps with Flutter" in j.description
    assert j.posted_at is not None and j.posted_at.isoformat() == "2026-11-20"
    assert j.pay is not None and (j.pay.min_lpa, j.pay.max_lpa) == (30, 45)
    other = next(j for j in jobs if "Backend" in j.title)
    assert other.posted_at.isoformat() == "2026-11-18"  # updated_at fallback
    assert other.pay is None


def test_lever_remote_and_salary(lever_mock):
    jobs = fetch_company(httpx.Client(), _co("lever"), {"EUR": 90.0})
    j = next(j for j in jobs if "Flutter" in j.title)
    assert j.key == "lever:acme:aaaa-1111"
    assert j.is_remote is True
    assert j.verified and j.verified_url == j.url == "https://jobs.lever.co/acme/aaaa-1111"
    assert (j.pay.min_lpa, j.pay.max_lpa) == (30, 45)
    assert "Build Flutter apps." in j.description and "3 years Dart" in j.description
    assert j.posted_at is not None
    other = next(j for j in jobs if j.title == "Data Analyst")
    assert other.is_remote is False
    # EUR per-month: 5000-6000 * 12 * 90 / 1e5
    assert (other.pay.min_lpa, other.pay.max_lpa) == (54, 64.8)


def test_lever_unknown_currency_without_fx_gives_no_pay(lever_mock):
    jobs = fetch_company(httpx.Client(), _co("lever"), {})
    assert next(j for j in jobs if j.title == "Data Analyst").pay is None


def test_ashby_maps_fields(ashby_mock):
    jobs = fetch_company(httpx.Client(), _co("ashby"), {})
    j = next(j for j in jobs if "Flutter" in j.title)
    assert j.key == "ashby:acme:c1c1-0001"
    assert j.is_remote is True
    assert j.verified and j.verified_url == j.url
    assert j.posted_at.isoformat() == "2026-11-22"
    assert (j.pay.min_lpa, j.pay.max_lpa) == (25, 40)
    other = next(j for j in jobs if j.title == "Account Executive")
    assert other.is_remote is False and other.pay is None


def test_ashby_falls_back_to_tier_summary():
    data = {"jobs": [{"id": "x", "title": "T", "location": "Bengaluru", "isRemote": False,
                      "jobUrl": "https://jobs.ashbyhq.com/acme/x", "publishedAt": "2026-11-22T08:00:00+00:00",
                      "descriptionPlain": "d", "compensation": {"compensationTierSummary": "INR 20 - 30 LPA"}}]}
    with respx.mock:
        respx.get(url__startswith="https://api.ashbyhq.com").respond(200, json=data)
        (j,) = fetch_company(httpx.Client(), _co("ashby"), {})
    assert (j.pay.min_lpa, j.pay.max_lpa) == (20, 30)


def test_none_ats_returns_empty():
    assert fetch_company(httpx.Client(), Company(name="X", ats="none", pay_tier="C", type="service"), {}) == []


@pytest.mark.parametrize("ats,host", [("greenhouse", "boards-api.greenhouse.io"),
                                      ("lever", "api.lever.co"), ("ashby", "api.ashbyhq.com")])
def test_http_error_raises_source_error(ats, host):
    with respx.mock:
        respx.get(url__startswith=f"https://{host}").respond(500)
        with pytest.raises(SourceError, match=ats):
            fetch_company(httpx.Client(), _co(ats), {})


def test_network_error_raises_source_error():
    with respx.mock:
        respx.get(url__startswith="https://api.lever.co").mock(side_effect=httpx.ConnectError("boom"))
        with pytest.raises(SourceError, match="lever"):
            fetch_company(httpx.Client(), _co("lever"), {})


@pytest.mark.parametrize("ats,host", [("greenhouse", "boards-api.greenhouse.io"),
                                      ("lever", "api.lever.co"), ("ashby", "api.ashbyhq.com")])
def test_malformed_json_raises_source_error(ats, host):
    with respx.mock:
        respx.get(url__startswith=f"https://{host}").respond(200, text="<html>")
        with pytest.raises(SourceError, match=ats):
            fetch_company(httpx.Client(), _co(ats), {})


def test_wrong_shape_raises_source_error():
    with respx.mock:
        respx.get(url__startswith="https://boards-api.greenhouse.io").respond(200, json={"nope": 1})
        with pytest.raises(SourceError, match="greenhouse"):
            fetch_company(httpx.Client(), _co("greenhouse"), {})
