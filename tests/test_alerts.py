import json
import logging

import httpx
import respx

from jobscout.alerts import NullNotifier, TelegramNotifier, format_job
from jobscout.models import Company, ExpRange, Job, PayRange


def make_job(**kw) -> Job:
    base = dict(
        key="k", company="Acme", title="Flutter Dev", location="Bangalore",
        description="d", url="https://x.example/job", source="greenhouse",
        verified=True, verified_url="https://acme.example/careers/1", score=82,
    )
    base.update(kw)
    return Job(**base)


def make_company(tier="A") -> Company:
    return Company(name="Acme", ats="none", pay_tier=tier, type="product")


def test_format_job_escapes_html():
    out = format_job(make_job(title="Flutter <SDE-1> & co"), make_company())
    assert "Flutter &lt;SDE-1&gt; &amp; co" in out
    assert out.startswith("🔥 82/100 · ")
    assert out.splitlines()[-1] == "https://acme.example/careers/1"


def test_format_job_pay_variants():
    exp = ExpRange(min=1, max=3)
    listed = format_job(make_job(pay=PayRange(min_lpa=12, max_lpa=18), exp=exp), make_company())
    assert "Exp: 1–3 yrs · Pay: 12–18 LPA" in listed
    same = format_job(make_job(pay=PayRange(min_lpa=15, max_lpa=15)), make_company())
    assert "Pay: 15 LPA" in same
    est = format_job(make_job(exp=ExpRange(min=1.5)), make_company("A"))
    assert "Exp: 1.5+ yrs · Pay: est. tier A" in est
    unknown = format_job(make_job(), None)
    assert "Exp: not stated · Pay: unknown" in unknown
    fallback = format_job(make_job(verified_url=None), None)
    assert fallback.splitlines()[-1] == "https://x.example/job"


def _notifier(client):
    return TelegramNotifier("TOKEN123", "42", client)


@respx.mock
def test_summary_top10_sorted_by_score():
    route = respx.post("https://api.telegram.org/botTOKEN123/sendMessage").respond(200)
    jobs = [make_job(key=str(i), title=f"T{i}", score=i) for i in range(15)]
    with httpx.Client() as c:
        _notifier(c).send_summary(jobs, 15)
    body = json.loads(route.calls.last.request.content)
    assert body["chat_id"] == "42"
    assert body["parse_mode"] == "HTML"
    assert body["disable_web_page_preview"] is True
    text = body["text"]
    assert text.startswith("📋 Job Scout is live: 15 verified jobs found. Top 10:")
    assert "1. 14 · T14 — Acme\n   https://acme.example/careers/1" in text
    assert "10. 5 · T5 — Acme" in text
    assert "T4 " not in text and "11." not in text


@respx.mock
def test_send_health_and_job():
    route = respx.post("https://api.telegram.org/botTOKEN123/sendMessage").respond(200)
    with httpx.Client() as c:
        n = _notifier(c)
        n.send_health(["a <b>", "c"])
        n.send_job(make_job(), make_company())
    assert json.loads(route.calls[0].request.content)["text"] == (
        "⚠️ Job Scout health\n• a &lt;b&gt;\n• c"
    )
    assert json.loads(route.calls[1].request.content)["text"].startswith("🔥 82/100")


@respx.mock
def test_send_failure_does_not_raise(caplog):
    respx.post("https://api.telegram.org/botTOKEN123/sendMessage").respond(500)
    with caplog.at_level(logging.WARNING), httpx.Client() as c:
        _notifier(c).send("hi")
    assert caplog.records
    assert "TOKEN123" not in caplog.text


@respx.mock
def test_send_network_error_does_not_raise(caplog):
    respx.post("https://api.telegram.org/botTOKEN123/sendMessage").mock(
        side_effect=httpx.ConnectError("boom")
    )
    with caplog.at_level(logging.WARNING), httpx.Client() as c:
        _notifier(c).send("hi")
    assert "TOKEN123" not in caplog.text


@respx.mock
def test_send_truncates_long_text():
    route = respx.post("https://api.telegram.org/botTOKEN123/sendMessage").respond(200)
    with httpx.Client() as c:
        _notifier(c).send("x" * 5000)
    text = json.loads(route.calls.last.request.content)["text"]
    assert text == "x" * 4000 + "\n…"


def test_null_notifier_noops():
    n = NullNotifier()
    n.send("a")
    n.send_job(make_job(), None)
    n.send_summary([], 0)
    n.send_health(["p"])


@respx.mock
def test_long_health_capped_and_fits_one_message():
    route = respx.post("https://api.telegram.org/botTOKEN123/sendMessage").respond(200)
    problems = [f"source {i} failed: " + "x" * 600 for i in range(40)]
    with httpx.Client() as c:
        _notifier(c).send_health(problems)
    assert route.call_count == 1
    text = json.loads(route.calls.last.request.content)["text"]
    assert len(text) < 4096
    assert text.endswith("+25 more")
    assert text.count("\n• ") == 15
    assert "source 14 failed" in text and "source 15 failed" not in text


@respx.mock
def test_escape_heavy_health_still_fits_and_counts_the_rest():
    route = respx.post("https://api.telegram.org/botTOKEN123/sendMessage").respond(200)
    problems = [f"source {i} failed: " + "<&>" * 300 for i in range(40)]
    with httpx.Client() as c:
        _notifier(c).send_health(problems)
    text = json.loads(route.calls.last.request.content)["text"]
    assert len(text) < 4096 and not text.endswith("\n…")  # fitted, not cut by send()
    shown = text.count("\n• ")
    assert 0 < shown <= 15
    assert text.endswith(f"+{40 - shown} more")


@respx.mock
def test_send_truncation_never_splits_an_entity():
    route = respx.post("https://api.telegram.org/botTOKEN123/sendMessage").respond(200)
    with httpx.Client() as c:
        _notifier(c).send("x" * 3998 + "&amp;" * 300)
    text = json.loads(route.calls.last.request.content)["text"]
    body = text.removesuffix("\n…")
    assert body.endswith("x") or body.endswith("&amp;")
    assert len(text) <= 4096
