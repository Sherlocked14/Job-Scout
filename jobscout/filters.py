import re
from typing import Literal

from jobscout.extract import parse_experience
from jobscout.models import Job, Settings

Bucket = Literal["main", "unverified", "drop"]

MIN_TOP_LPA = 15

# Level markers the word blocklist can't express: "Engineer II", "SDE2", "(L4)".
_LEVEL = re.compile(
    r"\b(?:engineer|developer|sde)[\s-]*(?:ii|iii|iv|2|3|4)\b|\bsde ?[2-4]\b|\bl[4-7]\b",
    re.IGNORECASE,
)


def _has_keyword(text: str, keywords: list[str]) -> bool:
    """Case-insensitive whole-word match; 'sr.'/'sr ' mean the word 'sr' + optional period."""
    for kw in keywords:
        kw = kw.strip().lower()
        if not kw:
            continue
        if kw in ("sr", "sr."):
            pattern = r"(?<!\w)sr(?!\w)"
        else:
            pattern = rf"(?<!\w){re.escape(kw)}(?!\w)"
        if re.search(pattern, text, re.IGNORECASE):
            return True
    return False


def has_seniority(title: str, s: Settings) -> bool:
    return _has_keyword(title, s.seniority_blocklist) or bool(_LEVEL.search(title))


def seniority_terms(title: str, s: Settings) -> set[str]:
    """The seniority words and level markers in a title, spelled one way ('SDE-2' -> 'sde2')."""
    terms = {re.sub(r"[^a-z0-9]", "", kw.lower()) for kw in s.seniority_blocklist
             if _has_keyword(title, [kw])}
    terms |= {re.sub(r"[^a-z0-9]", "", m.group().lower()) for m in _LEVEL.finditer(title)}
    return terms


def _location_ok(job: Job, s: Settings) -> bool:
    loc = job.location
    if _has_keyword(loc, s.city_keywords):
        return True
    remote = (
        job.is_remote
        or _has_keyword(loc, s.remote_keywords)
        or _has_keyword(job.title, s.remote_keywords)
    )
    if not remote:
        return False
    return not loc.strip() or _has_keyword(loc, ["india", "anywhere"])


def prefilter(job: Job, s: Settings) -> str | None:
    """Return a drop reason, or None to keep."""
    if not _location_ok(job, s):
        return "location"
    if not _has_keyword(job.title, s.role_keywords):
        return "role"
    if has_seniority(job.title, s):
        return "seniority"
    if job.pay is not None and job.pay.max_lpa < MIN_TOP_LPA:
        return "pay"
    return None


def experience_bucket(job: Job, s: Settings) -> tuple[Bucket, str | None]:
    """Bucket a verified job by the experience in its description; sets job.exp."""
    job.exp = parse_experience(job.description)
    exp = job.exp
    if exp is None:
        if _has_keyword(job.title, s.junior_title_markers) or not _has_keyword(
            job.title, s.seniority_blocklist
        ):
            return "main", None
        return "unverified", "no experience stated"
    if exp.min >= 4:
        return "drop", "asks 4+ yrs"
    if exp.min >= 3:
        return "unverified", "asks 3+ yrs"
    return "main", None
