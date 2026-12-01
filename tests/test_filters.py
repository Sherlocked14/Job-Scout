import pytest

from jobscout.config import load_settings
from jobscout.filters import experience_bucket, prefilter
from jobscout.models import ExpRange, Job, PayRange


@pytest.fixture
def settings():
    return load_settings()


def job(**overrides) -> Job:
    base = dict(
        key="k", company="Acme", title="Flutter Developer",
        location="Bengaluru, Karnataka", description="", url="https://x.test/1",
        source="test",
    )
    base.update(overrides)
    return Job(**base)


@pytest.mark.parametrize("loc,remote,keep", [
    ("Bengaluru, Karnataka", False, True), ("Bangalore", False, True),
    ("Pune", False, False), ("Remote - India", True, True), ("Remote - US", True, False),
    ("", True, True), ("Anywhere", True, True), ("Remote - Europe", False, False), ("Remote, India", False, True),
    ("Bangalore", True, True),
])
def test_location(loc, remote, keep, settings):
    result = prefilter(job(location=loc, is_remote=remote), settings)
    assert (result is None) == keep
    if not keep:
        assert result == "location"


def test_remote_keyword_in_title_counts(settings):
    j = job(title="Flutter Developer (Remote)", location="India")
    assert prefilter(j, settings) is None


def test_senior_title_dropped(settings):
    assert prefilter(job(title="Senior Flutter Engineer"), settings) == "seniority"


def test_sde2_dropped(settings):
    assert prefilter(job(title="SDE II - Android"), settings) == "seniority"


def test_sr_prefix_dropped(settings):
    assert prefilter(job(title="Sr. Android Developer"), settings) == "seniority"
    assert prefilter(job(title="Sr Android Developer"), settings) == "seniority"


def test_non_mobile_dropped(settings):
    assert prefilter(job(title="Backend Engineer"), settings) == "role"


def test_word_boundaries(settings):
    assert prefilter(job(title="BIOS Engineer"), settings) == "role"
    assert prefilter(job(title="Android Developer, Leading Fintech"), settings) is None


def test_reason_order_location_first(settings):
    j = job(title="Backend Engineer", location="Pune")
    assert prefilter(j, settings) == "location"


def test_pay_top_below_15_dropped(settings):
    assert prefilter(job(pay=PayRange(min_lpa=8, max_lpa=12)), settings) == "pay"


def test_pay_crossing_15_kept(settings):
    assert prefilter(job(pay=PayRange(min_lpa=10, max_lpa=18)), settings) is None


@pytest.mark.parametrize("desc,bucket,reason", [
    ("1-3 years", "main", None), ("0-2 years", "main", None),
    ("2-4 years", "main", None),
    ("3-5 years", "unverified", "asks 3+ yrs"), ("4+ years", "drop", "asks 4+ yrs"),
    ("", "main", None),
])
def test_experience_bucket(desc, bucket, reason, settings):
    assert experience_bucket(job(description=desc), settings) == (bucket, reason)


def test_experience_bucket_sets_exp(settings):
    j = job(description="1-3 years")
    experience_bucket(j, settings)
    assert j.exp == ExpRange(min=1, max=3)


def test_no_exp_with_seniority_title_unverified(settings):
    j = job(title="Lead Flutter Developer", description="We ship fast.")
    assert experience_bucket(j, settings) == ("unverified", "no experience stated")


def test_no_exp_junior_marker_main(settings):
    j = job(title="Junior Lead Flutter Developer", description="")
    assert experience_bucket(j, settings) == ("main", None)


# ---------------------------------------------------------------- final review: I3

@pytest.mark.parametrize("title", [
    "Software Engineer II, Android", "Android Engineer III", "SDE2 - Android", "Mobile Engineer 2",
    "iOS Engineer (L4)", "Head of Mobile", "Android Developer Intern", "Flutter Developer Internship",
    "Director, Mobile Engineering", "VP Mobile", "Vice President - iOS", "Principal Android Engineer",
])
def test_level_markers_dropped(title, settings):
    assert prefilter(job(title=title), settings) == "seniority"


@pytest.mark.parametrize("title", [
    "SDE-1 Android", "SDE I - Flutter", "Software Engineer I, Android", "Flutter Developer",
    "iOS Engineer", "Android Developer (2023 batch)",
])
def test_entry_level_titles_kept(title, settings):
    assert prefilter(job(title=title), settings) is None
