from datetime import date

from jobscout.filters import _has_keyword
from jobscout.models import Company, Job, Settings

DEFAULT_MAX = {"pay": 30, "exp": 25, "stack": 20, "fresh": 15, "company": 10}
_UNLISTED_PAY = {"A": 30, "B": 20, "C": 10}


def pay_points(job: Job, company: Company | None, s: Settings) -> float:
    if job.pay is not None:
        return 30 if job.pay.mid_lpa >= 15 else 18
    return _UNLISTED_PAY[company.pay_tier] if company else 8


def exp_points(job: Job, s: Settings) -> float:
    exp = job.exp
    if exp is None:
        return 25 if _has_keyword(job.title, s.junior_title_markers) else 12
    if exp.max is not None and exp.max <= 2 and exp.min < 1:
        return 18
    if exp.min >= 2 and (exp.max or exp.min) > 3:
        return 15
    return 25


def stack_points(job: Job, s: Settings) -> float:
    if _has_keyword(job.title, s.title_stack_keywords):
        return 20
    if _has_keyword(job.description, s.desc_stack_keywords):
        return 12
    if _has_keyword(f"{job.title} {job.description}", ["react native"]):
        return 8
    return 0


def fresh_points(job: Job, today: date) -> float:
    if job.posted_at is None:
        return 7
    days = max((today - job.posted_at).days, 0)
    if days <= 3:
        return 15
    if days >= 30:
        return 0
    return 15 * (30 - days) / 27


def company_points(company: Company | None) -> float:
    if company is None:
        return 5
    return 10 if company.type == "product" else 3


def score(job: Job, company: Company | None, s: Settings, today: date) -> int:
    raw = {
        "pay": pay_points(job, company, s),
        "exp": exp_points(job, s),
        "stack": stack_points(job, s),
        "fresh": fresh_points(job, today),
        "company": company_points(company),
    }
    return round(sum(raw[f] * s.weights[f] / DEFAULT_MAX[f] for f in raw))
