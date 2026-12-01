import re
from datetime import date, timedelta

import httpx

from jobscout.extract import make_key, parse_pay
from jobscout.models import Job, SourceError
from jobscout.sources._http import get_json

SOURCE = "google_jobs"
SEARCH_TIMEOUT = 75.0
SEARCH_URL = "https://serpapi.com/search.json"
ACCOUNT_URL = "https://serpapi.com/account.json"

# SerpAPI reports a query with zero hits as an "error" on a 200 response.
_NO_RESULTS = "hasn't returned any results"

_RELATIVE = re.compile(r"^(\d+)(\+)?\s*(minute|hour|day)s?\s+ago$", re.IGNORECASE)


def _redact(text: str, api_key: str) -> str:
    return text.replace(api_key, "REDACTED") if api_key else text


def _get(client: httpx.Client, url: str, api_key: str, params: dict[str, str]) -> dict:
    try:
        # SerpAPI scrapes Google live; a search often takes 20-40 s, so allow longer than the feeds.
        data = get_json(client, url, SOURCE, params={**params, "api_key": api_key}, timeout=SEARCH_TIMEOUT)
    except SourceError as e:
        raise SourceError(_redact(str(e), api_key)) from None
    if not isinstance(data, dict):
        raise SourceError(f"{SOURCE}: unexpected response shape")
    if data.get("error"):
        if _NO_RESULTS in str(data["error"]).lower():
            return {}
        raise SourceError(_redact(f"{SOURCE}: {data['error']}", api_key))
    return data


def _posted_at(text: str | None) -> date | None:
    m = _RELATIVE.match((text or "").strip())
    if not m:
        return None
    n, unit = int(m.group(1)), m.group(3).lower()
    return date.today() - timedelta(days=n if unit == "day" else 0)


def _to_job(r: dict, fx_to_inr: dict[str, float]) -> Job:
    ext = r.get("detected_extensions") or {}
    company = r["company_name"]
    title = r["title"]
    location = r.get("location") or ""
    links = [o["link"] for o in r.get("apply_options") or [] if o.get("link")]
    url = links[0] if links else (r.get("share_link") or "")
    salary = ext.get("salary")
    return Job(
        key=make_key(company, title, location),
        company=company,
        title=title,
        location=location,
        description=r.get("description") or "",
        url=url,
        source=SOURCE,
        posted_at=_posted_at(ext.get("posted_at")),
        apply_links=links,
        is_remote=bool(ext.get("work_from_home")),
        pay=parse_pay(salary, fx_to_inr) if salary else None,
        verified=False,
    )


def search(client: httpx.Client, query: str, api_key: str, location: str, fx_to_inr: dict[str, float]) -> list[Job]:
    """First page only: one SerpAPI search credit per query."""
    data = _get(
        client, SEARCH_URL, api_key, {"engine": "google_jobs", "q": query, "location": location, "hl": "en", "gl": "in"}
    )
    try:
        return [_to_job(r, fx_to_inr) for r in data.get("jobs_results") or []]
    except (KeyError, TypeError, AttributeError, ValueError) as e:
        raise SourceError(f"{SOURCE}: unexpected response shape: {e!r}") from e


def quota_left(client: httpx.Client, api_key: str) -> int | None:
    try:
        left = _get(client, ACCOUNT_URL, api_key, {})["total_searches_left"]
        return int(left)
    except Exception:
        return None
