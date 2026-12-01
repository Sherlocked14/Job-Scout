import html
import re

from jobscout.models import ExpRange, PayRange

_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")
_PUNCT = re.compile(r"[^\w\s]")
_NUM = r"\d+(?:\.\d+)?"
_SEP = r"(?:-|–|—|to)"
_EXP = re.compile(
    rf"(?P<a>{_NUM})\s*(?:{_SEP}\s*(?P<b>{_NUM}))?\s*(?P<plus>\+)?\s*(?P<unit>years?|yrs?|months?)\b",
    re.I,
)
# Experience figures at or above this are company-age boasts ("15+ years in business").
_MAX_PLAUSIBLE_YEARS = 15

_LPA = re.compile(
    rf"(?P<a>{_NUM})\s*(?:{_SEP}\s*(?P<b>{_NUM}))?\s*(?:lpa|lakhs?|lacs?)\b", re.I
)
_AMOUNT = re.compile(
    r"(?<![A-Za-z])(?P<cur>₹|rs\.?|inr|\$|usd)\s*(?P<a>\d[\d,]*(?:\.\d+)?)"
    r"(?:\s*(?:-|–|—|to)\s*(?:₹|rs\.?|inr|\$|usd)?\s*(?P<b>\d[\d,]*(?:\.\d+)?))?",
    re.I,
)
_MONTHLY = re.compile(r"per\s*month|/\s*month|monthly|a\s+month", re.I)
_CURRENCY = {"₹": "INR", "rs": "INR", "rs.": "INR", "inr": "INR", "$": "USD", "usd": "USD"}

_COMPANY_NOISE = {"pvt", "ltd", "private", "limited", "inc", "technologies", "india"}


def html_to_text(html_str: str) -> str:
    return _WS.sub(" ", html.unescape(_TAG.sub(" ", html_str))).strip()


def parse_experience(text: str) -> ExpRange | None:
    for m in _EXP.finditer(text):
        lo = float(m["a"])
        hi = float(m["b"]) if m["b"] else None
        if m["unit"].lower().startswith("month"):
            lo, hi = lo / 12, hi / 12 if hi is not None else None
        if lo >= _MAX_PLAUSIBLE_YEARS:
            continue
        return ExpRange(min=lo, max=hi)
    if re.search(r"\bfreshers?\b", text, re.I):
        return ExpRange(min=0, max=1)
    return None


def _lakhs(rupees: float) -> float:
    return round(rupees / 100_000, 2)


def parse_pay(text: str, fx_to_inr: dict[str, float]) -> PayRange | None:
    m = _LPA.search(text)
    if m:
        lo = float(m["a"])
        hi = float(m["b"]) if m["b"] else lo
        return PayRange(min_lpa=round(lo, 2), max_lpa=round(hi, 2))
    for m in _AMOUNT.finditer(text):
        rate = 1.0
        currency = _CURRENCY[m["cur"].lower()]
        if currency != "INR":
            if currency not in fx_to_inr:
                continue
            rate = fx_to_inr[currency]
        lo = float(m["a"].replace(",", ""))
        hi = float(m["b"].replace(",", "")) if m["b"] else lo
        if _MONTHLY.search(text[m.end():m.end() + 25]):
            lo, hi = lo * 12, hi * 12
        return PayRange(min_lpa=_lakhs(lo * rate), max_lpa=_lakhs(hi * rate))
    return None


def normalize_title(t: str) -> str:
    return _WS.sub(" ", _PUNCT.sub("", t.lower())).strip()


def normalize_company(name: str) -> str:
    words = _PUNCT.sub("", name.lower()).split()
    return " ".join(w for w in words if w not in _COMPANY_NOISE)


def make_key(
    company: str,
    title: str,
    city: str,
    source: str | None = None,
    ats_id: str | None = None,
) -> str:
    if ats_id and source:
        return f"{source}:{normalize_company(company)}:{ats_id}"
    return f"{normalize_company(company)}|{normalize_title(title)}|{city.lower()}"
