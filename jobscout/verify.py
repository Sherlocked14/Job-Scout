import json
from html.parser import HTMLParser
from typing import Literal
from urllib.parse import urlparse

import httpx
from rapidfuzz import fuzz

from jobscout.extract import html_to_text, normalize_city, normalize_company, normalize_title
from jobscout.filters import seniority_terms
from jobscout.models import Company, Job, Settings

_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
_ATS_PREFIXES = ("greenhouse:", "lever:", "ashby:", "workday:")
_MIN_NAME_LEN = 3
PageStatus = Literal["open", "closed", "unknown"]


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


class _TitleParser(HTMLParser):
    """Collects title-bearing text: <title>, <h1>, og:title, JSON-LD JobPosting.title."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.titles: list[str] = []
        self._open: str | None = None
        self._buf: list[str] = []
        self._ld = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("title", "h1"):
            self._open, self._buf = tag, []
        elif tag == "meta" and (a.get("property") or a.get("name")) == "og:title":
            if a.get("content"):
                self.titles.append(a["content"])
        elif tag == "script" and "ld+json" in (a.get("type") or ""):
            self._ld, self._buf = True, []

    def handle_data(self, data):
        if self._open or self._ld:
            self._buf.append(data)

    def handle_endtag(self, tag):
        if tag == self._open:
            text = "".join(self._buf).strip()
            if text:
                self.titles.append(text)
            self._open = None
        elif tag == "script" and self._ld:
            self._ld = False
            try:
                self._collect_ld(json.loads("".join(self._buf)))
            except ValueError:
                pass

    def _collect_ld(self, node) -> None:
        if isinstance(node, list):
            for n in node:
                self._collect_ld(n)
        elif isinstance(node, dict):
            kind = node.get("@type")
            kinds = kind if isinstance(kind, list) else [kind]
            if "JobPosting" in kinds and isinstance(node.get("title"), str):
                self.titles.append(node["title"])
            self._collect_ld(node.get("@graph"))


def _title_matches(html_str: str, text: str, title: str, s: Settings) -> bool:
    parser = _TitleParser()
    try:
        parser.feed(html_str)
        parser.close()
    except Exception:
        pass
    want = normalize_title(title)
    # A page title adding seniority the wanted title lacks ("Senior ... Lead") is another job.
    wanted_terms = seniority_terms(title, s)
    titles = [c for c in parser.titles if not seniority_terms(c, s) - wanted_terms]
    if parser.titles and not titles:
        return False
    candidates = [normalize_title(c) for c in titles] or [normalize_title(text)]
    # The wanted title must stay the needle: a shorter candidate would be searched inside it.
    return any(
        len(c) >= len(want) and fuzz.partial_ratio(want, c) >= 90 for c in candidates if c
    )


def _evaluate(
    client: httpx.Client,
    url: str,
    title: str,
    s: Settings,
    company: str | None,
    companies: dict[str, Company] | None,
) -> tuple[PageStatus, str]:
    try:
        resp = client.get(
            url, follow_redirects=True, timeout=15, headers={"User-Agent": _UA}
        )
        code = resp.status_code
        if code in (404, 410):
            return "closed", ""
        if code != 200:
            return "unknown", ""  # 5xx, 403, 429...: transient or blocked, not proof of closure
        hops = [*resp.history, resp]
        for hop in hops:
            host = (hop.url.host or "").lower()
            if not host or _host_matches(host, s.job_board_domains):
                return "closed", ""
        if resp.history:
            final = str(resp.url)
            if len([p for p in resp.url.path.split("/") if p]) < 2:
                return "closed", ""
            if company is not None:
                if not is_allowed_link(final, company, companies or {}, s):
                    return "closed", ""
            elif (resp.url.host or "").lower() != (httpx.URL(url).host or "").lower():
                return "closed", ""
        raw = resp.text
        text = html_to_text(raw)
    except Exception:
        return "unknown", ""
    if not _title_matches(raw, text, title, s):
        return "closed", ""
    lowered = text.lower()
    if any(p.lower() in lowered for p in s.closed_phrases):
        return "closed", ""
    return "open", text


def page_status(
    client: httpx.Client,
    url: str,
    title: str,
    s: Settings,
    *,
    company: str | None = None,
    companies: dict[str, Company] | None = None,
) -> PageStatus:
    return _evaluate(client, url, title, s, company, companies)[0]


def check_page(
    client: httpx.Client,
    url: str,
    title: str,
    s: Settings,
    *,
    company: str | None = None,
    companies: dict[str, Company] | None = None,
) -> bool:
    return page_status(client, url, title, s, company=company, companies=companies) == "open"


def _label_matches(label: str, squashed: str) -> bool:
    return label == squashed or label.startswith(squashed + "-")


def is_allowed_link(
    url: str, company: str, companies: dict[str, Company], s: Settings
) -> bool:
    host = _host(url)
    if not host:
        return False
    host = host.lower()
    if _host_matches(host, s.job_board_domains):
        return False
    name = normalize_company(company)
    squashed = name.replace(" ", "")
    name_ok = len(squashed) >= _MIN_NAME_LEN
    if _host_matches(host, s.ats_host_domains):
        if not name_ok:
            return False
        first = next((p for p in urlparse(url).path.split("/") if p), "").lower()
        return any(_label_matches(l, squashed) for l in [*host.split("."), first] if l)
    known = companies.get(name)
    if known is not None:
        return _host_matches(host, [d.lower() for d in known.domains])
    if not name_ok:
        return False
    return any(_label_matches(label, squashed) for label in host.split("."))


def _city(location: str) -> str:
    return normalize_city(location)


def _same_place(a: Job, b: Job) -> bool:
    return (a.is_remote and b.is_remote) or _city(a.location) == _city(b.location)


def _feed_ok(company: Company | None, ats_sources_ok: set[str]) -> bool:
    if company is None or company.ats == "none":
        return False
    return f"{company.ats}:{normalize_company(company.name)}" in ats_sources_ok


def verify_aggregated(
    job: Job,
    index: dict[str, list[Job]],
    companies: dict[str, Company],
    client: httpx.Client,
    s: Settings,
    ats_sources_ok: set[str] | None = None,
) -> Job:
    # Path 1: the same posting exists in a company ATS feed (best title match wins).
    want = normalize_title(job.title)
    best, best_score = None, 0.0
    for cand in index.get(normalize_company(job.company), []):
        score = fuzz.token_sort_ratio(want, normalize_title(cand.title))
        if score >= 85 and score > best_score and _same_place(job, cand):
            best, best_score = cand, score
    if best is not None:
        return best.model_copy(update={"verified": True})
    # A healthy feed for this company is authoritative: a search copy it lacks must not be
    # verified under a second key (duplicate row, second alert).
    if _feed_ok(companies.get(normalize_company(job.company)), ats_sources_ok or set()):
        return job.model_copy(update={"verified": False, "reason": "not in company feed"})
    # Path 2: an apply link on the company's own (or hosted-ATS) site shows the job live.
    for link in job.apply_links:
        if not is_allowed_link(link, job.company, companies, s):
            continue
        status, text = _evaluate(client, link, job.title, s, job.company, companies)
        if status == "open":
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
    companies: dict[str, Company] | None = None,
) -> bool | None:
    if key.startswith(_ATS_PREFIXES):
        source, company, _ = key.split(":", 2)
        if f"{source}:{company}" not in ats_sources_ok:
            return None
        return key in ats_keys_seen
    if not verified_url:
        return None
    parts = key.split("|")
    status = page_status(
        client, verified_url, parts[1] if len(parts) > 1 else "", s,
        company=parts[0], companies=companies,
    )
    return None if status == "unknown" else status == "open"
