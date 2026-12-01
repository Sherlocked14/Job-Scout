import pytest

from jobscout.extract import (
    html_to_text,
    make_key,
    normalize_city,
    normalize_company,
    normalize_title,
    parse_experience,
    parse_pay,
)
from jobscout.models import ExpRange, PayRange


@pytest.mark.parametrize("text,expected", [
    ("1-3 years of experience", ExpRange(min=1, max=3)),
    ("2 to 4 years", ExpRange(min=2, max=4)),
    ("1.5+ yrs in Flutter", ExpRange(min=1.5, max=None)),
    ("minimum of 3 years", ExpRange(min=3, max=None)),
    ("12-18 months experience", ExpRange(min=1, max=1.5)),
    ("Freshers welcome", ExpRange(min=0, max=1)),
    ("0-2 years", ExpRange(min=0, max=2)),
    ("We ship fast.", None),
    ("15+ years in business. We want 2-4 years of Flutter", ExpRange(min=2, max=4)),
    ("6 months probation. You need 5+ years of experience", ExpRange(min=5, max=None)),
    ("3 months notice period. 1-3 years experience", ExpRange(min=1, max=3)),
    ("12 month bond. Minimum 2 years in Android", ExpRange(min=2, max=None)),
    ("2 years of experience. Help mentor 1 year juniors", ExpRange(min=2, max=None)),
])
def test_parse_experience(text, expected):
    assert parse_experience(text) == expected


@pytest.mark.parametrize("text,expected", [
    ("CTC: 12-18 LPA", PayRange(min_lpa=12, max_lpa=18)),
    ("₹15,00,000 - ₹22,00,000 per annum", PayRange(min_lpa=15, max_lpa=22)),
    ("₹1,20,000 per month", PayRange(min_lpa=14.4, max_lpa=14.4)),
    ("$30,000 - $40,000 a year", PayRange(min_lpa=25.5, max_lpa=34)),
    ("Competitive salary", None),
    ("₹18L - ₹25L", PayRange(min_lpa=18, max_lpa=25)),
    ("Backed by $50M funding. CTC 18-24 LPA", PayRange(min_lpa=18, max_lpa=24)),
    ("Rs. 500 fee", None),
])
def test_parse_pay(text, expected):
    assert parse_pay(text, {"USD": 85}) == expected


def test_parse_pay_unknown_currency_is_none():
    assert parse_pay("$30,000 a year", {}) is None


def test_make_key_prefers_ats_id():
    assert make_key("Razorpay Pvt Ltd", "x", "Bengaluru", "lever", "abc") == "lever:razorpay:abc"
    assert make_key("Razorpay", "Flutter Dev (SDE-1)", "Bengaluru") == "razorpay|flutter dev sde1|bengaluru"


def test_normalize_company():
    assert normalize_company("Acme Technologies India Pvt. Ltd.") == "acme"


def test_normalize_title():
    assert normalize_title("  Senior  Android/iOS Dev [Remote] ") == "senior androidios dev remote"


def test_html_to_text():
    assert html_to_text("<p>Hi&nbsp;&amp; <b>bye</b></p><p>2&lt;3</p>") == "Hi & bye 2<3"


@pytest.mark.parametrize("loc,expected", [
    ("Bengaluru", "bengaluru"),
    ("Bangalore", "bengaluru"),
    ("Bengaluru, Karnataka, India", "bengaluru"),
    ("Bangalore - Hybrid", "bengaluru"),
    ("Bengaluru (Hybrid)", "bengaluru"),
    ("IND - Bangalore", "bengaluru"),
    ("Hyderabad, Bangalore", "bengaluru"),
    ("Pune or Bangalore", "bengaluru"),
    ("Bangalore/Remote", "bengaluru"),
    ("Remote", "remote"),
    ("Remote - India", "remote"),
    ("Anywhere in India", "remote"),
    ("Work from home", "remote"),
    ("Pune, Maharashtra", "pune"),
    ("Mumbai | Hybrid", "mumbai"),
    ("", ""),
])
def test_normalize_city(loc, expected):
    assert normalize_city(loc) == expected


def test_search_key_ignores_city_spelling():
    keys = {make_key("Acme", "Flutter Developer", c)
            for c in ("Bengaluru", "Bangalore", "Bangalore - Hybrid", "Bengaluru, Karnataka, India")}
    assert keys == {"acme|flutter developer|bengaluru"}
