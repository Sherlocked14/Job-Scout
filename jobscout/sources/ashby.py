import httpx

from jobscout.extract import make_key, parse_pay
from jobscout.models import Company, Job, PayRange, SourceError
from jobscout.sources._http import get_json, parse_iso_date, to_pay

URL = "https://api.ashbyhq.com/posting-api/job-board/{ats_id}?includeCompensation=true"


def fetch(client: httpx.Client, company: Company, fx_to_inr: dict[str, float] | None = None) -> list[Job]:
    data = get_json(client, URL.format(ats_id=company.ats_id), "ashby")
    try:
        return [_to_job(company, p, fx_to_inr or {}) for p in data["jobs"]]
    except (KeyError, TypeError, AttributeError) as e:
        raise SourceError(f"ashby: unexpected response shape: {e!r}") from e


def _pay(comp: dict | None, description: str, fx_to_inr: dict[str, float]) -> PayRange | None:
    if comp:
        for c in comp.get("summaryComponents") or []:
            interval = str(c.get("interval") or "").upper()
            if c.get("compensationType") == "Salary" and c.get("minValue") is not None \
                    and c.get("maxValue") is not None and interval in ("1 YEAR", "1 MONTH"):
                pay = to_pay(c["minValue"], c["maxValue"], c.get("currencyCode") or "",
                             interval == "1 MONTH", fx_to_inr)
                if pay:
                    return pay
        summary = comp.get("compensationTierSummary")
        if isinstance(summary, str) and (pay := parse_pay(summary, fx_to_inr)):
            return pay
    return parse_pay(description, fx_to_inr)


def _to_job(company: Company, p: dict, fx_to_inr: dict[str, float]) -> Job:
    ats_id = p["id"]
    location = p.get("location") or ""
    url = p["jobUrl"]
    description = p.get("descriptionPlain") or ""
    return Job(
        key=make_key(company.name, p["title"], location, "ashby", ats_id),
        company=company.name,
        title=p["title"],
        location=location,
        description=description,
        url=url,
        source="ashby",
        ats_id=ats_id,
        posted_at=parse_iso_date(p.get("publishedAt")),
        is_remote=bool(p.get("isRemote")),
        pay=_pay(p.get("compensation"), description, fx_to_inr),
        verified=True,
        verified_url=url,
    )
