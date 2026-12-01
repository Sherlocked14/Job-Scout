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
# Durations next to these words are not experience asks ("6 months probation").
_NOT_EXP = re.compile(r"\b(?:probation|notice|contract|bond|internship|intern|warranty|tenure)\b", re.I)
_NOT_EXP_WINDOW = 25
_EXP_CUE = re.compile(r"\b(?:experience|exp|minimum|at least)\b|\bmin\.", re.I)
_EXP_CUE_WINDOW = 40
_SENTENCE_END = re.compile(r"[.;!?](?:\s|$)|\n")

_LPA = re.compile(
    rf"(?P<a>{_NUM})\s*(?:{_SEP}\s*(?P<b>{_NUM}))?\s*(?:lpa|lakhs?|lacs?)\b", re.I
)
_MAG = r"(?:cr(?:ores?)?|l(?:akhs?|acs?)?|k|mn?|million|bn?|billion)"
_AMOUNT = re.compile(
    r"(?<![A-Za-z])(?P<cur>₹|rs\.?|inr|\$|usd)\s*(?P<a>\d[\d,]*(?:\.\d+)?)(?:\s*(?P<ma>" + _MAG + r")\b)?"
    r"(?:\s*(?:-|–|—|to)\s*(?:₹|rs\.?|inr|\$|usd)?\s*(?P<b>\d[\d,]*(?:\.\d+)?)"
    r"(?:\s*(?P<mb>" + _MAG + r")\b)?)?",
    re.I,
)
_MULT = {"cr": 1e7, "l": 1e5, "k": 1e3, "m": 1e6, "b": 1e9}
# Large-number suffixes that only mean salary when a pay period follows ("$50M funding" is not pay).
_NON_SALARY_MAG = {"k", "m", "b"}
_PERIOD = re.compile(
    r"per\s*(?:month|annum|year)|/\s*(?:month|year)|monthly|yearly|annually|a\s+(?:month|year)", re.I
)
_MIN_LPA = 1.0
_MONTHLY = re.compile(r"per\s*month|/\s*month|monthly|a\s+month", re.I)
_CURRENCY = {"₹": "INR", "rs": "INR", "rs.": "INR", "inr": "INR", "$": "USD", "usd": "USD"}

_COMPANY_NOISE = {"pvt", "ltd", "private", "limited", "inc", "technologies", "india"}

_CITY_SPLIT = re.compile(r"[,\-/(|)]|\bor\b", re.I)
_BENGALURU = re.compile(r"\b(?:bengaluru|bangalore)\b", re.I)
_REMOTEISH = re.compile(r"\b(?:remote|anywhere|work from home)\b", re.I)


def html_to_text(html_str: str) -> str:
    return _WS.sub(" ", html.unescape(_TAG.sub(" ", html_str))).strip()


def _near(text: str, m: re.Match, pattern: re.Pattern, width: int) -> bool:
    """pattern within `width` chars of the match, without crossing a sentence end."""
    before = _SENTENCE_END.split(text[max(0, m.start() - width):m.start()])[-1]
    after = _SENTENCE_END.split(text[m.end():m.end() + width])[0]
    return bool(pattern.search(before) or pattern.search(after))


def parse_experience(text: str) -> ExpRange | None:
    preferred: list[ExpRange] = []
    others: list[ExpRange] = []
    for m in _EXP.finditer(text):
        lo = float(m["a"])
        hi = float(m["b"]) if m["b"] else None
        if m["unit"].lower().startswith("month"):
            lo, hi = lo / 12, hi / 12 if hi is not None else None
        if lo >= _MAX_PLAUSIBLE_YEARS or _near(text, m, _NOT_EXP, _NOT_EXP_WINDOW):
            continue
        exp = ExpRange(min=lo, max=hi)
        (preferred if _near(text, m, _EXP_CUE, _EXP_CUE_WINDOW) else others).append(exp)
    # The largest ask wins: understating a senior role is the costly mistake.
    pool = preferred or others
    if pool:
        return max(pool, key=lambda e: e.min)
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
        mag = (m["ma"] or m["mb"] or "").lower()
        key = "cr" if mag.startswith("cr") else mag[:1]
        tail = text[m.end():m.end() + 25]
        if key in _NON_SALARY_MAG and not _PERIOD.search(tail):
            continue
        mult = _MULT.get(key, 1)
        lo = float(m["a"].replace(",", "")) * mult
        hi = float(m["b"].replace(",", "")) * mult if m["b"] else lo
        if _MONTHLY.search(tail):
            lo, hi = lo * 12, hi * 12
        pay = PayRange(min_lpa=_lakhs(lo * rate), max_lpa=_lakhs(hi * rate))
        if pay.max_lpa < _MIN_LPA:
            continue
        return pay
    return None


def normalize_title(t: str) -> str:
    return _WS.sub(" ", _PUNCT.sub("", t.lower())).strip()


def normalize_company(name: str) -> str:
    words = _PUNCT.sub("", name.lower()).split()
    return " ".join(w for w in words if w not in _COMPANY_NOISE)


def normalize_city(location: str) -> str:
    """One spelling per place: 'Bangalore - Hybrid', 'IND - Bangalore' -> 'bengaluru'."""
    tokens = [t.strip() for t in _CITY_SPLIT.split(location.lower()) if t.strip()]
    if any(_BENGALURU.search(t) for t in tokens):
        return "bengaluru"
    if _REMOTEISH.search(location):
        return "remote"
    return tokens[0] if tokens else ""


def make_key(
    company: str,
    title: str,
    city: str,
    source: str | None = None,
    ats_id: str | None = None,
) -> str:
    if ats_id and source:
        return f"{source}:{normalize_company(company)}:{ats_id}"
    return f"{normalize_company(company)}|{normalize_title(title)}|{normalize_city(city)}"
