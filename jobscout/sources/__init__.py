import httpx

from jobscout.models import Company, Job
from jobscout.sources import ashby, greenhouse, lever, workday

_FETCHERS = {
    "greenhouse": greenhouse.fetch,
    "lever": lever.fetch,
    "ashby": ashby.fetch,
    "workday": workday.fetch,
}


def fetch_company(client: httpx.Client, company: Company, fx_to_inr: dict[str, float]) -> list[Job]:
    fetcher = _FETCHERS.get(company.ats)
    return fetcher(client, company, fx_to_inr) if fetcher else []
