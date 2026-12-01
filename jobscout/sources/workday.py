import re
from datetime import date, timedelta

import httpx

from jobscout.extract import html_to_text, make_key, parse_pay
from jobscout.models import Company, Job, SourceError
from jobscout.sources._http import get_json, parse_iso_date, post_json

SEARCH_TEXTS = ["Flutter", "Android", "iOS", "Mobile"]
PAGE_SIZE = 20
MAX_PAGES = 50  # safety bound per search text
# Keep in sync with role_keywords in settings.yaml (fetch() does not receive Settings).
ROLE_KEYWORDS = ["flutter", "android", "ios", "mobile", "kotlin", "swift", "react native"]
_ROLE_RE = re.compile(r"\b(?:" + "|".join(re.escape(k) for k in ROLE_KEYWORDS) + r")\b", re.IGNORECASE)
_DAYS_RE = re.compile(r"(\d+)\+?\s*days?\s*ago", re.IGNORECASE)


def parse_posted_on(text: str | None) -> date | None:
    """Convert Workday's relative 'Posted 3 Days Ago' text to a date; None if unparseable."""
    if not text:
        return None
    low = text.lower()
    today = date.today()
    if "today" in low:
        return today
    if "yesterday" in low:
        return today - timedelta(days=1)
    m = _DAYS_RE.search(text)
    return today - timedelta(days=int(m.group(1))) if m else None


def fetch(client: httpx.Client, company: Company, fx_to_inr: dict[str, float] | None = None) -> list[Job]:
    if not company.workday_wd or not company.workday_site:
        raise SourceError(f"workday: {company.name} missing workday_wd/workday_site")
    tenant, site = company.ats_id, company.workday_site
    base = f"https://{tenant}.wd{company.workday_wd}.myworkdayjobs.com"
    api = f"{base}/wday/cxs/{tenant}/{site}"
    try:
        postings: dict[str, dict] = {}  # externalPath -> posting, deduped across search texts
        for text in SEARCH_TEXTS:
            offset = 0
            total = 0  # Workday reports the real total only on the first page
            for page_no in range(MAX_PAGES):
                data = post_json(
                    client,
                    f"{api}/jobs",
                    {"appliedFacets": {}, "limit": PAGE_SIZE, "offset": offset, "searchText": text},
                    "workday",
                )
                if page_no == 0:
                    total = data.get("total", 0)
                page = data.get("jobPostings") or []
                for p in page:
                    if _ROLE_RE.search(p["title"]):
                        postings.setdefault(p["externalPath"], p)
                offset += PAGE_SIZE
                if not page or offset >= total:
                    break
        jobs: dict[str, Job] = {}
        for path, p in postings.items():
            detail = get_json(client, f"{api}{path}", "workday")
            job = _to_job(company, p, detail["jobPostingInfo"], f"{base}/{site}{path}", fx_to_inr or {})
            jobs.setdefault(job.ats_id, job)
        return list(jobs.values())
    except (KeyError, TypeError, AttributeError, ValueError) as e:
        raise SourceError(f"workday: unexpected response shape: {e!r}") from e


def _to_job(company: Company, p: dict, info: dict, fallback_url: str, fx_to_inr: dict[str, float]) -> Job:
    req_id = info["jobReqId"]
    title = info.get("title") or p["title"]
    location = info.get("location") or p.get("locationsText") or ""
    url = info.get("externalUrl") or fallback_url
    description = html_to_text(info.get("jobDescription") or "")
    return Job(
        key=make_key(company.name, title, location, "workday", req_id),
        company=company.name,
        title=title,
        location=location,
        description=description,
        url=url,
        source="workday",
        ats_id=req_id,
        posted_at=parse_iso_date(info.get("startDate")) or parse_posted_on(p.get("postedOn")),
        is_remote=bool(info.get("remote")) or "remote" in location.lower(),
        pay=parse_pay(description, fx_to_inr),
        verified=True,
        verified_url=url,
    )
