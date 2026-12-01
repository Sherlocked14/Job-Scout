from datetime import date, datetime
from typing import Any

import httpx

from jobscout.models import PayRange, SourceError

TIMEOUT = 20.0


def get_json(client: httpx.Client, url: str, source: str) -> Any:
    try:
        resp = client.get(url, timeout=TIMEOUT)
        resp.raise_for_status()
        return resp.json()
    except httpx.HTTPError as e:
        raise SourceError(f"{source}: request failed for {url}: {e}") from e
    except ValueError as e:
        raise SourceError(f"{source}: invalid JSON from {url}: {e}") from e


def post_json(client: httpx.Client, url: str, payload: Any, source: str) -> Any:
    try:
        resp = client.post(url, json=payload, timeout=TIMEOUT)
        resp.raise_for_status()
        return resp.json()
    except httpx.HTTPError as e:
        raise SourceError(f"{source}: request failed for {url}: {e}") from e
    except ValueError as e:
        raise SourceError(f"{source}: invalid JSON from {url}: {e}") from e


def parse_iso_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value).date()
    except ValueError:
        return None


def to_pay(lo: float, hi: float, currency: str, per_month: bool, fx_to_inr: dict[str, float]) -> PayRange | None:
    """Convert absolute amounts to lakhs per year; None if the currency has no FX rate."""
    rate = 1.0 if currency == "INR" else fx_to_inr.get(currency)
    if rate is None:
        return None
    factor = rate * (12 if per_month else 1) / 100_000
    return PayRange(min_lpa=round(lo * factor, 2), max_lpa=round(hi * factor, 2))
