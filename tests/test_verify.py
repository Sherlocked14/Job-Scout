import httpx
import pytest
import respx

from jobscout.config import load_settings
from jobscout.extract import normalize_company
from jobscout.models import Company, Job
from jobscout.verify import (
    build_ats_index,
    check_page,
    is_allowed_link,
    is_still_open,
    page_status,
    verify_aggregated,
)


@pytest.fixture
def settings():
    return load_settings()


@pytest.fixture
def client():
    with httpx.Client() as c:
        yield c


def job(**overrides) -> Job:
    base = dict(
        key="acme|flutter developer|bengaluru", company="Acme", title="Flutter Developer",
        location="Bengaluru, Karnataka", description="agg desc", url="https://google.test/1",
        source="google_jobs",
    )
    base.update(overrides)
    return Job(**base)


def ats_job(**overrides) -> Job:
    base = dict(
        key="greenhouse:acme:42", company="Acme", title="Flutter Developer",
        location="Bangalore", description="ats desc", url="https://boards.greenhouse.io/acme/jobs/42",
        source="greenhouse",
    )
    base.update(overrides)
    return Job(**base)


def page(title="Flutter Developer", extra=""):
    return f"<html><body><h1>{title}</h1><p>Build apps. {extra}</p></body></html>"


COMPANIES = {"acme": Company(name="Acme", ats="none", pay_tier="A", type="product", domains=["acme.com"])}


def test_build_ats_index_groups_by_normalized_company():
    a, b = ats_job(), ats_job(key="lever:acme:7", company="Acme Pvt Ltd")
    idx = build_ats_index([a, b, ats_job(key="x", company="Other")])
    assert set(idx) == {"acme", "other"}
    assert idx["acme"] == [a, b]


def test_path1_returns_ats_job_key(client, settings):
    ats = ats_job()
    agg = job(title="Flutter  Developer.")
    out = verify_aggregated(agg, build_ats_index([ats]), COMPANIES, client, settings)
    assert out.key == "greenhouse:acme:42"
    assert out.url == ats.url
    assert out.description == "ats desc"
    assert out.verified is True
    assert ats.verified is False  # input not mutated


def test_path1_requires_same_city(client, settings):
    ats = ats_job(location="Pune")
    out = verify_aggregated(job(), build_ats_index([ats]), COMPANIES, client, settings)
    assert out.verified is False
    assert out.reason == "not found on company site"
    assert out.key == "acme|flutter developer|bengaluru"


def test_path1_both_remote_matches(client, settings):
    ats = ats_job(location="Remote - India", is_remote=True)
    agg = job(location="Remote", is_remote=True)
    out = verify_aggregated(agg, build_ats_index([ats]), COMPANIES, client, settings)
    assert out.verified and out.key == ats.key


def test_path1_rejects_dissimilar_title(client, settings):
    ats = ats_job(title="Senior Backend Engineer")
    out = verify_aggregated(job(), build_ats_index([ats]), COMPANIES, client, settings)
    assert out.verified is False


@respx.mock
def test_job_board_link_never_verifies(client, settings):
    route = respx.get("https://www.linkedin.com/jobs/view/123").respond(200, html=page())
    agg = job(apply_links=["https://www.linkedin.com/jobs/view/123"])
    out = verify_aggregated(agg, {}, COMPANIES, client, settings)
    assert out.verified is False
    assert out.verified_url is None
    assert not route.called


@respx.mock
def test_company_domain_page_verifies(client, settings):
    url = "https://careers.acme.com/jobs/flutter-dev"
    respx.get(url).respond(200, html=page(extra="Apply now"))
    agg = job(apply_links=["https://www.linkedin.com/jobs/view/1", url])
    out = verify_aggregated(agg, {}, COMPANIES, client, settings)
    assert out.verified is True
    assert out.verified_url == url
    assert "Build apps." in out.description
    assert agg.verified is False and agg.description == "agg desc"


@respx.mock
def test_hosted_ats_domain_verifies(client, settings):
    url = "https://acme.darwinbox.in/ms/candidate/careers/a1b2"
    respx.get(url).respond(200, html=page())
    out = verify_aggregated(job(apply_links=[url]), {}, COMPANIES, client, settings)
    assert out.verified is True and out.verified_url == url


@respx.mock
def test_unknown_company_hostname_label_rule(client, settings):
    url = "https://jobs.zenlabs.io/openings/flutter"
    respx.get(url).respond(200, html=page())
    agg = job(company="Zenlabs Pvt Ltd", apply_links=[url])
    assert verify_aggregated(agg, {}, {}, client, settings).verified is True


@respx.mock
def test_check_page_closed_phrase_fails(client, settings):
    url = "https://careers.acme.com/jobs/1/flutter"
    respx.get(url).respond(200, html=page(extra="Sorry, this job is closed."))
    assert check_page(client, url, "Flutter Developer", settings) is False


@respx.mock
def test_check_page_ok_and_title_mismatch(client, settings):
    url = "https://careers.acme.com/jobs/1/flutter"
    respx.get(url).respond(200, html=page())
    assert check_page(client, url, "Flutter Developer", settings) is True
    assert check_page(client, url, "Quantum Plumbing Specialist", settings) is False


@respx.mock
def test_check_page_non_200_and_network_error(client, settings):
    respx.get("https://a.acme.com/jobs/1/x").respond(404, html=page())
    respx.get("https://b.acme.com/jobs/1/x").mock(side_effect=httpx.ConnectError("boom"))
    assert check_page(client, "https://a.acme.com/jobs/1/x", "Flutter Developer", settings) is False
    assert check_page(client, "https://b.acme.com/jobs/1/x", "Flutter Developer", settings) is False


@respx.mock
def test_redirect_to_generic_careers_fails(client, settings):
    start = "https://careers.acme.com/jobs/1/flutter"
    respx.get(start).respond(302, headers={"Location": "https://careers.acme.com/careers"})
    respx.get("https://careers.acme.com/careers").respond(200, html=page())
    assert check_page(client, start, "Flutter Developer", settings) is False


@respx.mock
def test_redirect_to_specific_page_ok(client, settings):
    start = "https://careers.acme.com/jobs/1"
    respx.get(start).respond(302, headers={"Location": "https://careers.acme.com/jobs/1/flutter"})
    respx.get("https://careers.acme.com/jobs/1/flutter").respond(200, html=page())
    assert check_page(client, start, "Flutter Developer", settings) is True


@pytest.mark.parametrize("url,expected", [
    ("https://www.linkedin.com/jobs/1", False),
    ("https://evil-linkedin.com.attacker.io/x", False),
    ("https://acme.com.attacker.io/x", False),
    ("https://notacme.com/x", False),
    ("https://careers.acme.com/x", True),
    ("https://acme.com/x", True),
    ("https://boards.greenhouse.io/other/1", False),
    ("https://boards.greenhouse.io/acme/jobs/1", True),
    ("https://jobs.lever.co/acme", True),
    ("https://acme.darwinbox.in/1", True),
    ("https://other.darwinbox.in/1", False),
    ("https://notgreenhouse.io/1", False),
    ("not a url", False),
])
def test_is_allowed_link_known_company(url, expected, settings):
    assert is_allowed_link(url, "Acme", COMPANIES, settings) is expected


def test_is_allowed_link_unknown_company(settings):
    assert is_allowed_link("https://careers.zenlabs.io/1", "Zenlabs Pvt Ltd", {}, settings)
    assert not is_allowed_link("https://careers.other.io/1", "Zenlabs", {}, settings)
    assert not is_allowed_link("https://ab.io/1", "AB", {}, settings)  # name too short
    assert not is_allowed_link("https://zenlabs.naukri.com/1", "Zenlabs", {}, settings)
    assert not is_allowed_link("https://x.io/zenlabs", "Zenlabs", {}, settings)  # path doesn't count


def test_is_still_open_ats_missing_means_closed(client, settings):
    key = f"greenhouse:{normalize_company('Acme')}:42"
    ok = {"greenhouse:acme"}
    assert is_still_open(key, key, {"greenhouse:acme:99"}, ok, client, settings) is False
    assert is_still_open(key, key, {key}, ok, client, settings) is True


def test_is_still_open_unknown_when_feed_failed(client, settings):
    assert is_still_open("lever:acme:7", "u", set(), set(), client, settings) is None
    assert is_still_open("lever:acme:7", "u", set(), {"greenhouse:acme"}, client, settings) is None


@respx.mock
def test_is_still_open_page_verified_rechecks_page(client, settings):
    url = "https://careers.acme.com/jobs/1/flutter"
    key = "acme|flutter developer|bengaluru"
    respx.get(url).respond(200, html=page())
    assert is_still_open(key, url, set(), set(), client, settings) is True
    respx.get(url).respond(200, html=page(extra="This job is closed"))
    assert is_still_open(key, url, set(), set(), client, settings) is False


@pytest.mark.parametrize("company,url", [
    ("Box", "https://www.dropbox.com/jobs/1"),
    ("Uber", "https://careers.uberconference.com/jobs/1"),
    ("Meta", "https://jobs.metamask.io/openings/1"),
])
def test_label_rule_rejects_substring_matches(company, url, settings):
    assert not is_allowed_link(url, company, {}, settings)


def test_label_rule_accepts_hyphen_prefix(settings):
    assert is_allowed_link("https://zenlabs-careers.io/1", "Zenlabs", {}, settings)
    assert is_allowed_link("https://zenlabs.io/1", "Zenlabs", {}, settings)


@respx.mock
def test_redirect_to_job_board_fails(client, settings):
    start = "https://careers.acme.com/jobs/1"
    respx.get(start).respond(302, headers={"Location": "https://www.linkedin.com/jobs/view/123"})
    respx.get("https://www.linkedin.com/jobs/view/123").respond(200, html=page())
    out = verify_aggregated(job(apply_links=[start]), {}, COMPANIES, client, settings)
    assert out.verified is False and out.verified_url is None
    assert page_status(client, start, "Flutter Developer", settings) == "closed"


@respx.mock
def test_redirect_via_job_board_hop_fails(client, settings):
    start = "https://careers.acme.com/jobs/1"
    respx.get(start).respond(302, headers={"Location": "https://www.naukri.com/x/y"})
    respx.get("https://www.naukri.com/x/y").respond(302, headers={"Location": "https://careers.acme.com/jobs/9/flutter"})
    respx.get("https://careers.acme.com/jobs/9/flutter").respond(200, html=page())
    assert page_status(client, start, "Flutter Developer", settings) == "closed"


@respx.mock
def test_redirect_to_other_company_domain_fails(client, settings):
    start = "https://careers.acme.com/jobs/1"
    respx.get(start).respond(302, headers={"Location": "https://careers.rival.com/jobs/1/flutter"})
    respx.get("https://careers.rival.com/jobs/1/flutter").respond(200, html=page())
    out = verify_aggregated(job(apply_links=[start]), {}, COMPANIES, client, settings)
    assert out.verified is False


@respx.mock
def test_redirect_within_company_domain_verifies(client, settings):
    start = "https://careers.acme.com/jobs/1"
    respx.get(start).respond(302, headers={"Location": "https://jobs.acme.com/jobs/1/flutter"})
    respx.get("https://jobs.acme.com/jobs/1/flutter").respond(200, html=page())
    out = verify_aggregated(job(apply_links=[start]), {}, COMPANIES, client, settings)
    assert out.verified is True


@respx.mock
def test_page_status_503_timeout_410(client, settings):
    respx.get("https://a.acme.com/jobs/1/x").respond(503)
    respx.get("https://b.acme.com/jobs/1/x").mock(side_effect=httpx.ReadTimeout("slow"))
    respx.get("https://c.acme.com/jobs/1/x").respond(410)
    t = "Flutter Developer"
    assert page_status(client, "https://a.acme.com/jobs/1/x", t, settings) == "unknown"
    assert page_status(client, "https://b.acme.com/jobs/1/x", t, settings) == "unknown"
    assert page_status(client, "https://c.acme.com/jobs/1/x", t, settings) == "closed"
    key = "acme|flutter developer|bengaluru"
    assert is_still_open(key, "https://a.acme.com/jobs/1/x", set(), set(), client, settings) is None
    assert is_still_open(key, "https://b.acme.com/jobs/1/x", set(), set(), client, settings) is None
    assert is_still_open(key, "https://c.acme.com/jobs/1/x", set(), set(), client, settings) is False


def test_is_still_open_empty_verified_url_is_unknown(client, settings):
    assert is_still_open("acme|flutter developer|bengaluru", "", set(), set(), client, settings) is None


@respx.mock
def test_title_only_in_similar_jobs_not_verified(client, settings):
    url = "https://careers.acme.com/jobs/5/backend"
    body = (
        "<html><head><title>Backend Engineer - Acme</title></head><body>"
        "<h1>Backend Engineer</h1><ul><li>Similar jobs</li><li>Flutter Developer</li></ul></body></html>"
    )
    respx.get(url).respond(200, html=body)
    assert check_page(client, url, "Flutter Developer", settings) is False
    assert verify_aggregated(job(apply_links=[url]), {}, COMPANIES, client, settings).verified is False


@respx.mock
def test_title_match_via_jsonld_and_og(client, settings):
    u1, u2 = "https://careers.acme.com/jobs/1/a", "https://careers.acme.com/jobs/2/b"
    respx.get(u1).respond(200, html=(
        '<html><head><script type="application/ld+json">'
        '{"@type": "JobPosting", "title": "Flutter Developer"}</script></head><body>Generic</body></html>'))
    respx.get(u2).respond(200, html=(
        '<html><head><meta property="og:title" content="Flutter Developer"></head><body>Generic</body></html>'))
    assert check_page(client, u1, "Flutter Developer", settings) is True
    assert check_page(client, u2, "Flutter Developer", settings) is True


def test_path1_short_title_does_not_match(client, settings):
    ats = ats_job(title="Senior Flutter Developer")
    out = verify_aggregated(job(title="Developer"), build_ats_index([ats]), COMPANIES, client, settings)
    assert out.verified is False


def test_path1_case_different_title_matches_and_best_wins(client, settings):
    weak = ats_job(key="greenhouse:acme:1", title="Flutter Developer II")
    exact = ats_job(key="greenhouse:acme:2", title="FLUTTER DEVELOPER")
    out = verify_aggregated(job(), build_ats_index([weak, exact]), COMPANIES, client, settings)
    assert out.key == "greenhouse:acme:2"


@respx.mock
def test_shorter_page_title_does_not_verify_longer_wanted_title(client, settings):
    url = "https://careers.acme.com/jobs/7/backend"
    respx.get(url).respond(200, html=(
        "<html><head><title>Backend Engineer</title></head><body><h1>Backend Engineer</h1></body></html>"))
    assert check_page(client, url, "Senior Backend Engineer", settings) is False


@respx.mock
def test_short_h1_only_does_not_verify(client, settings):
    url = "https://careers.acme.com/jobs/8/dev"
    respx.get(url).respond(200, html="<html><body><h1>Developer</h1><p>Flutter Developer</p></body></html>")
    assert check_page(client, url, "Flutter Developer", settings) is False


@respx.mock
def test_longer_decorated_title_verifies(client, settings):
    url = "https://careers.acme.com/jobs/9/flutter"
    respx.get(url).respond(200, html=(
        "<html><head><title>Flutter Developer | Acme Careers</title></head><body>Apply</body></html>"))
    assert check_page(client, url, "Flutter Developer", settings) is True


# ---------------------------------------------------------------- final review: C1

GH_ACME = {"acme": Company(name="Acme", ats="greenhouse", ats_id="acme", pay_tier="A",
                           type="product", domains=["acme.com"])}


@pytest.mark.parametrize("ats_loc", [
    "Bangalore - Hybrid", "Bengaluru (Hybrid)", "IND - Bangalore", "Hyderabad, Bangalore",
])
def test_path1_matches_city_spelling_variants(ats_loc, client, settings):
    ats = ats_job(location=ats_loc)
    agg = job(location="Bengaluru, Karnataka, India")
    out = verify_aggregated(agg, build_ats_index([ats]), COMPANIES, client, settings)
    assert out.verified and out.key == ats.key


@respx.mock
def test_healthy_feed_is_authoritative_no_path2(client, settings):
    url = "https://boards.greenhouse.io/acme/jobs/42"
    route = respx.get(url).respond(200, html=page("Flutter Developer Mobile Apps"))
    agg = job(title="Flutter Developer Mobile Apps", apply_links=[url])
    out = verify_aggregated(agg, build_ats_index([]), GH_ACME, client, settings,
                            ats_sources_ok={"greenhouse:acme"})
    assert out.verified is False
    assert out.reason == "not in company feed"
    assert not route.called


@respx.mock
def test_feed_not_ok_still_runs_path2(client, settings):
    url = "https://boards.greenhouse.io/acme/jobs/42"
    respx.get(url).respond(200, html=page())
    out = verify_aggregated(job(apply_links=[url]), {}, GH_ACME, client, settings,
                            ats_sources_ok=set())
    assert out.verified is True and out.verified_url == url


# ---------------------------------------------------------------- final review: I4

@respx.mock
def test_longer_title_with_extra_seniority_not_verified(client, settings):
    url = "https://careers.acme.com/jobs/10/flutter"
    respx.get(url).respond(200, html=page("Senior Flutter Developer Lead"))
    assert check_page(client, url, "Flutter Developer", settings) is False
    assert verify_aggregated(job(apply_links=[url]), {}, COMPANIES, client, settings).verified is False


@respx.mock
def test_longer_title_with_level_marker_not_verified(client, settings):
    url = "https://careers.acme.com/jobs/11/flutter"
    respx.get(url).respond(200, html=page("Flutter Developer II"))
    assert check_page(client, url, "Flutter Developer", settings) is False


@respx.mock
def test_seniority_in_both_titles_still_verifies(client, settings):
    url = "https://careers.acme.com/jobs/12/flutter"
    respx.get(url).respond(200, html=page("Senior Flutter Developer | Acme Careers"))
    assert check_page(client, url, "Senior Flutter Developer", settings) is True


# ---------------------------------------------------------------- final review: T7-M3

@pytest.mark.parametrize("url,company", [
    ("https://www.glassdoor.co.in/job-listing/x", "Glassdoor"),
    ("https://indeed.co.in/viewjob?jk=1", "Indeed"),
    ("https://www.monsterindia.com/job/1", "Monsterindia"),
    ("https://angel.co/company/acme/jobs/1", "Angel"),
    ("https://lnkd.in/abc123", "Lnkd"),
])
def test_more_job_boards_never_allowed(url, company, settings):
    # The label rule would accept these for a same-named company; a job board never counts.
    assert not is_allowed_link(url, company, {}, settings)
