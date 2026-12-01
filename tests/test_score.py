from datetime import date, timedelta

import pytest

from jobscout.config import load_settings
from jobscout.models import Company, ExpRange, Job, PayRange
from jobscout.score import (
    company_points, exp_points, fresh_points, pay_points, score, stack_points,
)

TODAY = date(2026, 12, 2)


@pytest.fixture
def s():
    return load_settings()


def job(**overrides) -> Job:
    base = dict(
        key="k", company="Acme", title="Flutter Developer",
        location="Bengaluru, Karnataka", description="", url="https://x.test/1",
        source="test",
    )
    base.update(overrides)
    return Job(**base)


def company(tier="A", type="product") -> Company:
    return Company(name="Acme", ats="none", pay_tier=tier, type=type)


def test_ideal_job_scores_100(s):
    j = job(title="Flutter Developer (SDE-1)", exp=ExpRange(min=1, max=3), posted_at=TODAY)
    assert score(j, company(tier="A", type="product"), s, TODAY) == 100


def test_unknown_company_no_info(s):
    j = job(title="Mobile Developer", description="", exp=None, posted_at=None)
    assert score(j, None, s, TODAY) == 8 + 12 + 0 + 7 + 5   # 32


def test_pay_crossing_range_partial(s):
    j = job(pay=PayRange(min_lpa=10, max_lpa=18))          # mid 14
    assert pay_points(j, None, s) == 18


def test_pay_listed_high_and_tiers(s):
    assert pay_points(job(pay=PayRange(min_lpa=14, max_lpa=18)), None, s) == 30
    assert [pay_points(job(), company(tier=t), s) for t in "ABC"] == [30, 20, 10]


def test_freshness_decay():
    assert fresh_points(job(posted_at=TODAY - timedelta(days=16)), TODAY) == pytest.approx(7.78, abs=0.01)


def test_freshness_edges():
    assert fresh_points(job(posted_at=None), TODAY) == 7
    assert fresh_points(job(posted_at=TODAY - timedelta(days=3)), TODAY) == 15
    assert fresh_points(job(posted_at=TODAY + timedelta(days=5)), TODAY) == 15
    assert fresh_points(job(posted_at=TODAY - timedelta(days=30)), TODAY) == 0


@pytest.mark.parametrize("title,exp,expected", [
    ("Developer", None, 12),
    ("Junior Developer", None, 25),
    ("Developer", ExpRange(min=0, max=2), 18),
    ("Developer", ExpRange(min=2, max=5), 15),
    ("Developer", ExpRange(min=3), 25),
    ("Developer", ExpRange(min=4), 15),
    ("Developer", ExpRange(min=1, max=3), 25),
    ("Developer", ExpRange(min=2, max=3), 25),
])
def test_exp_points(title, exp, expected, s):
    assert exp_points(job(title=title, exp=exp), s) == expected


@pytest.mark.parametrize("title,desc,expected", [
    ("Flutter Developer", "", 20),
    ("Mobile Developer", "we use Kotlin", 12),
    ("Mobile Developer", "React Native app", 8),
    ("Mobile Developer", "nothing", 0),
    ("React Native Developer", "", 8),
    ("React Native Developer", "Kotlin", 12),
])
def test_stack_points(title, desc, expected, s):
    assert stack_points(job(title=title, description=desc), s) == expected


def test_company_points():
    assert company_points(company(type="product")) == 10
    assert company_points(company(type="service")) == 3
    assert company_points(None) == 5


def test_weights_scale_factors(s):
    s2 = s.model_copy(update={"weights": {"pay": 10, "exp": 25, "stack": 20, "fresh": 15, "company": 30}})
    j = job(title="Mobile Developer", exp=None, posted_at=None)
    # pay 8*10/30 + exp 12 + stack 0 + fresh 7 + company 5*30/10 = 2.667+12+7+15 = 36.67
    assert score(j, None, s2, TODAY) == 37
