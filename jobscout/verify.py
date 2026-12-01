from urllib.parse import urlparse

import httpx
from rapidfuzz import fuzz

from jobscout.extract import html_to_text, normalize_company, normalize_title
from jobscout.models import Company, Job, Settings

_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
_ATS_PREFIXES = ("greenhouse:", "lever:", "ashby:", "workday:")
_MIN_NAME_LEN = 3


def build_ats_index(jobs: list[Job]) -> dict[str, list[Job]]:
    index: dict[str, list[Job]] = {}
    for j in jobs:
        index.setdefault(normalize_company(j.company), []).append(j)
    return index


def _host(url: str) -> str | None:
    try:
        return urlparse(url).hostname
    except ValueError:
        return None


def _host_matches(host: str, domains: list[str]) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def _fetch_live_text(client: httpx.Client, url: str, title: str, s: Settings) -> str | None:
    """Page text if the URL is a live, specific page matching the title; else None."""
    try:
        resp = client.get(
            url, follow_redirects=True, timeout=15, headers={"User-Agent": _UA}
        )
        if resp.status_code != 200:
            return None
        if str(resp.url) != url:
            segments = [p for p in resp.url.path.split("/") if p]
            if len(segments) < 2:
                return None
        text = html_to_text(resp.text)
    except Exception:
        return None
    if fuzz.partial_ratio(normalize_title(title), normalize_title(text)) < 90:
        return None
    lowered = text.lower()
    if any(p.lower() in lowered for p in s.closed_phrases):
        return None
    return text


def check_page(client: httpx.Client, url: str, title: str, s: Settings) -> bool:
    return _fetch_live_text(client, url, title, s) is not None


def is_allowed_link(
    url: str, company: str, companies: dict[str, Company], s: Settings
) -> bool:
    host = _host(url)
    if not host:
        return False
    host = host.lower()
    if _host_matches(host, s.job_board_domains):
        return False
    if _host_matches(host, s.ats_host_domains):
        return True
    name = normalize_company(company)
    known = companies.get(name)
    if known is not None:
        return _host_matches(host, [d.lower() for d in known.domains])
    squashed = name.replace(" ", "")
    if len(squashed) < _MIN_NAME_LEN:
        return False
    return any(squashed in label for label in host.split("."))


def _city(location: str) -> str:
    city = location.split(",")[0].strip().lower()
    return "bengaluru" if city == "bangalore" else city


def _same_place(a: Job, b: Job) -> bool:
    return (a.is_remote and b.is_remote) or _city(a.location) == _city(b.location)


def verify_aggregated(
    job: Job,
    index: dict[str, list[Job]],
    companies: dict[str, Company],
    client: httpx.Client,
    s: Settings,
) -> Job:
    # Path 1: the same posting exists in a company ATS feed.
    for cand in index.get(normalize_company(job.company), []):
        if fuzz.token_set_ratio(job.title, cand.title) >= 85 and _same_place(job, cand):
            return cand.model_copy(update={"verified": True})
    # Path 2: an apply link on the company's own (or hosted-ATS) site shows the job live.
    for link in job.apply_links:
        if not is_allowed_link(link, job.company, companies, s):
            continue
        text = _fetch_live_text(client, link, job.title, s)
        if text is not None:
            return job.model_copy(
                update={"verified": True, "verified_url": link, "description": text}
            )
    return job.model_copy(update={"verified": False, "reason": "not found on company site"})


def is_still_open(
    key: str,
    verified_url: str,
    ats_keys_seen: set[str],
    ats_sources_ok: set[str],
    client: httpx.Client,
    s: Settings,
) -> bool | None:
    if key.startswith(_ATS_PREFIXES):
        source, company, _ = key.split(":", 2)
        if f"{source}:{company}" not in ats_sources_ok:
            return None
        return key in ats_keys_seen
    parts = key.split("|")
    title = parts[1] if len(parts) > 1 else ""
    return check_page(client, verified_url, title, s)
