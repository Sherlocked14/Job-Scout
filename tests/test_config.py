import pytest
from pydantic import ValidationError

from jobscout.config import load_companies, load_settings
from jobscout.models import Settings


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


def test_weights_bad_key_rejected():
    s = load_settings().model_dump()
    s["weights"] = {"pay": 30, "exp": 25, "stack": 20, "fresh": 15, "bonus": 10}
    with pytest.raises(ValidationError, match="keys"):
        Settings(**s)


def test_weights_bad_sum_rejected():
    s = load_settings().model_dump()
    s["weights"] = {"pay": 30, "exp": 25, "stack": 20, "fresh": 15, "company": 5}
    with pytest.raises(ValidationError, match="sum to 100"):
        Settings(**s)
