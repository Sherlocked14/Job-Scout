"""Telegram notifier: per-job alerts, first-run summary, health warnings."""

import logging
from html import escape

import httpx

from jobscout.models import Company, Job

log = logging.getLogger(__name__)

MAX_LEN = 4096
TRUNC_AT = 4000
HEALTH_MAX_PROBLEMS = 15
# 15 problems at this length (plus bullets and header) fit one message unescaped.
HEALTH_PROBLEM_CHARS = 250


def _num(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else f"{x:.1f}"


def _exp_text(job: Job) -> str:
    exp = job.exp
    if exp is None:
        return "not stated"
    if exp.max is None:
        return f"{_num(exp.min)}+ yrs"
    return f"{_num(exp.min)}–{_num(exp.max)} yrs"


def _pay_text(job: Job, company: Company | None) -> str:
    pay = job.pay
    if pay is not None:
        if pay.min_lpa == pay.max_lpa:
            return f"{_num(pay.min_lpa)} LPA"
        return f"{_num(pay.min_lpa)}–{_num(pay.max_lpa)} LPA"
    if company is not None:
        return f"est. tier {company.pay_tier}"
    return "unknown"


def _clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n - 1] + "…"


def _link(job: Job) -> str:
    return job.verified_url or job.url


def format_job(job: Job, company: Company | None) -> str:
    return (
        f"🔥 {job.score}/100 · {escape(job.title)}\n"
        f"{escape(job.company)} · {escape(job.location)}\n"
        f"Exp: {escape(_exp_text(job))} · Pay: {escape(_pay_text(job, company))}\n"
        f"{escape(_link(job))}"
    )


class TelegramNotifier:
    def __init__(self, token: str, chat_id: str, client: httpx.Client):
        self._token = token
        self._chat_id = chat_id
        self._client = client

    def send(self, text: str) -> None:
        if len(text) > MAX_LEN:
            cut = text[:TRUNC_AT]
            amp = cut.rfind("&")
            if amp != -1 and ";" not in cut[amp:]:  # don't leave half an HTML entity
                cut = cut[:amp]
            text = cut + "\n…"
        url = f"https://api.telegram.org/bot{self._token}/sendMessage"
        payload = {
            "chat_id": self._chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        try:
            resp = self._client.post(url, json=payload)
        except httpx.HTTPError as e:
            # Log only the exception type: messages may embed the token-bearing URL.
            log.warning("Telegram send failed: %s", type(e).__name__)
            return
        if not resp.is_success:
            log.warning("Telegram send failed: HTTP %s", resp.status_code)

    def send_job(self, job: Job, company: Company | None) -> None:
        self.send(format_job(job, company))

    def send_summary(self, jobs: list[Job], total: int) -> None:
        top = sorted(jobs, key=lambda j: j.score, reverse=True)[:10]
        lines = [f"📋 Job Scout is live: {total} verified jobs found. Top {len(top)}:"]
        for i, j in enumerate(top, 1):
            lines.append(f"{i}. {j.score} · {escape(j.title)} — {escape(j.company)}")
            lines.append(f"   {escape(_link(j))}")
        self.send("\n".join(lines))

    def send_health(self, problems: list[str]) -> None:
        text = "⚠️ Job Scout health"
        shown = 0
        budget = TRUNC_AT - len("\n… +999 more")
        for p in problems[:HEALTH_MAX_PROBLEMS]:
            line = f"\n• {escape(_clip(p, HEALTH_PROBLEM_CHARS))}"
            if len(text) + len(line) > budget:
                break
            text += line
            shown += 1
        if rest := len(problems) - shown:
            text += f"\n… +{rest} more"
        self.send(text)


class NullNotifier:
    """No-op notifier for --dry-run."""

    def send(self, text: str) -> None:
        pass

    def send_job(self, job: Job, company: Company | None) -> None:
        pass

    def send_summary(self, jobs: list[Job], total: int) -> None:
        pass

    def send_health(self, problems: list[str]) -> None:
        pass
