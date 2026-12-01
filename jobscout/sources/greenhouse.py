import html

import httpx

from jobscout.extract import html_to_text, make_key, parse_pay
from jobscout.models import Company, Job, SourceError
from jobscout.sources._http import get_json, parse_iso_date

URL = "https://boards-api.greenhouse.io/v1/boards/{ats_id}/jobs?content=true"


def fetch(client: httpx.Client, company: Company, fx_to_inr: dict[str, float] | None = None) -> list[Job]:
    data = get_json(client, URL.format(ats_id=company.ats_id), "greenhouse")
    try:
        return [_to_job(company, p, fx_to_inr or {}) for p in data["jobs"]]
    except (KeyError, TypeError, AttributeError) as e:
        raise SourceError(f"greenhouse: unexpected response shape: {e!r}") from e


def _to_job(company: Company, p: dict, fx_to_inr: dict[str, float]) -> Job:
    ats_id = str(p["id"])
    location = (p.get("location") or {}).get("name") or ""
    url = p["absolute_url"]
    description = html_to_text(html.unescape(p.get("content") or ""))
    return Job(
        key=make_key(company.name, p["title"], location, "greenhouse", ats_id),
        company=company.name,
        title=p["title"],
        location=location,
        description=description,
        url=url,
        source="greenhouse",
        ats_id=ats_id,
        posted_at=parse_iso_date(p.get("first_published") or p.get("updated_at")),
        is_remote="remote" in location.lower(),
        pay=parse_pay(description, fx_to_inr),
        verified=True,
        verified_url=url,
    )
