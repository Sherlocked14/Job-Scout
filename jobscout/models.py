from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class SourceError(Exception):
    """Raised by any fetcher on HTTP/parse failure; message names the source."""


class ExpRange(BaseModel):
    min: float
    max: float | None = None


class PayRange(BaseModel):
    min_lpa: float
    max_lpa: float

    @property
    def mid_lpa(self) -> float:
        return (self.min_lpa + self.max_lpa) / 2


class Company(BaseModel):
    name: str
    ats: Literal["greenhouse", "lever", "ashby", "workday", "none"]
    ats_id: str | None = None  # for Workday this is the tenant
    workday_wd: int | None = None
    workday_site: str | None = None
    pay_tier: Literal["A", "B", "C"]
    type: Literal["product", "service"]
    careers_url: str | None = None
    domains: list[str] = Field(default_factory=list)


class Job(BaseModel):
    key: str
    company: str
    title: str
    location: str
    description: str
    url: str
    source: str
    posted_at: date | None = None
    ats_id: str | None = None
    apply_links: list[str] = Field(default_factory=list)
    is_remote: bool = False
    pay: PayRange | None = None
    exp: ExpRange | None = None
    verified: bool = False
    verified_url: str | None = None
    reason: str | None = None
    score: int = 0


class Settings(BaseModel):
    queries: list[str]
    serpapi_location: str
    city_keywords: list[str]
    remote_keywords: list[str]
    role_keywords: list[str]
    seniority_blocklist: list[str]
    junior_title_markers: list[str]
    title_stack_keywords: list[str]
    desc_stack_keywords: list[str]
    weights: dict[str, int]
    alert_threshold: int
    fx_to_inr: dict[str, float]
    job_board_domains: list[str]
    ats_host_domains: list[str]
    closed_phrases: list[str]
    quota_warn_below: int

    @field_validator("weights")
    @classmethod
    def _check_weights(cls, v: dict[str, int]) -> dict[str, int]:
        expected = {"pay", "exp", "stack", "fresh", "company"}
        if set(v) != expected:
            raise ValueError(f"weights keys must be exactly {sorted(expected)}, got {sorted(v)}")
        if sum(v.values()) != 100:
            raise ValueError(f"weights must sum to 100, got {sum(v.values())}")
        return v
