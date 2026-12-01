from datetime import UTC, datetime

import httpx

from jobscout.extract import html_to_text, make_key, parse_pay
from jobscout.models import Company, Job, PayRange, SourceError
from jobscout.sources._http import get_json, to_pay

URL = "https://api.lever.co/v0/postings/{ats_id}?mode=json"


def fetch(client: httpx.Client, company: Company, fx_to_inr: dict[str, float] | None = None) -> list[Job]:
    data = get_json(client, URL.format(ats_id=company.ats_id), "lever")
    try:
        return [_to_job(company, p, fx_to_inr or {}) for p in data]
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError, OSError) as e:
        raise SourceError(f"lever: unexpected response shape: {e!r}") from e


def _salary(sr: dict | None, fx_to_inr: dict[str, float]) -> PayRange | None:
    if not sr or sr.get("min") is None or sr.get("max") is None:
        return None
    interval = sr.get("interval") or ""
    if "month" not in interval and "year" not in interval:
        return None
    return to_pay(sr["min"], sr["max"], sr.get("currency") or "", "month" in interval, fx_to_inr)


def _to_job(company: Company, p: dict, fx_to_inr: dict[str, float]) -> Job:
    ats_id = p["id"]
    location = (p.get("categories") or {}).get("location") or ""
    url = p["hostedUrl"]
    parts = [p.get("descriptionPlain") or ""]
    for lst in p.get("lists") or []:
        parts.append(f"{lst.get('text') or ''} {html_to_text(lst.get('content') or '')}")
    parts.append(p.get("additionalPlain") or "")
    description = " ".join(s for s in parts if s).strip()
    created = p.get("createdAt")
    return Job(
        key=make_key(company.name, p["text"], location, "lever", ats_id),
        company=company.name,
        title=p["text"],
        location=location,
        description=description,
        url=url,
        source="lever",
        ats_id=ats_id,
        posted_at=datetime.fromtimestamp(created / 1000, UTC).date() if created else None,
        is_remote=p.get("workplaceType") == "remote",
        pay=_salary(p.get("salaryRange"), fx_to_inr) or parse_pay(description, fx_to_inr),
        verified=True,
        verified_url=url,
    )
