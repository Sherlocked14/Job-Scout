import os
import subprocess
import sys
from datetime import date

from jobscout.models import Job
from jobscout.sheet import SheetUpdate, StateRow


def _bare_env() -> dict[str, str]:
    env = {"PATH": os.environ.get("PATH", "")}
    for k in ("SYSTEMROOT", "HOME"):  # what the interpreter may need, nothing else
        if k in os.environ:
            env[k] = os.environ[k]
    return env


def test_run_missing_env_exits_2(tmp_path):
    proc = subprocess.run(
        [sys.executable, "-m", "jobscout", "run"],
        cwd=tmp_path, env=_bare_env(), capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 2, proc.stderr
    for name in ("GOOGLE_SERVICE_ACCOUNT_JSON", "SHEET_ID"):
        assert name in proc.stderr
    assert "SERPAPI_KEY" not in proc.stderr
    assert "TELEGRAM" not in proc.stderr  # Telegram is optional


def test_half_configured_telegram_exits_2(tmp_path):
    env = _bare_env() | {"GOOGLE_SERVICE_ACCOUNT_JSON": "{}", "SHEET_ID": "s", "TELEGRAM_BOT_TOKEN": "t"}
    proc = subprocess.run(
        [sys.executable, "-m", "jobscout", "run"],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 2
    assert "TELEGRAM_CHAT_ID" in proc.stderr


def test_run_without_telegram_uses_null_notifier(monkeypatch, tmp_path):
    import jobscout.__main__ as cli
    import jobscout.pipeline as pipeline
    from jobscout.alerts import NullNotifier
    from jobscout.pipeline import RunReport

    class Store(FakeStore):
        def __init__(self, sheet_id, sa_json):
            super().__init__()

        def ensure_tabs(self):
            pass

    seen = {}

    def fake_run(settings, companies, store, notifier, client, today, with_search, serpapi_key):
        seen["notifier"] = notifier
        return RunReport()

    _patch_run_env(monkeypatch, tmp_path, cli, Store)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN")
    monkeypatch.delenv("TELEGRAM_CHAT_ID")
    monkeypatch.setattr(pipeline, "run", fake_run)
    assert cli.main(["run"]) == 0
    assert isinstance(seen["notifier"], NullNotifier)


def test_run_search_does_not_require_serpapi_key(tmp_path):
    proc = subprocess.run(
        [sys.executable, "-m", "jobscout", "run", "--search"],
        cwd=tmp_path, env=_bare_env(), capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 2  # still missing the run variables
    assert "SHEET_ID" in proc.stderr
    assert "SERPAPI_KEY" not in proc.stderr


def _patch_run_env(monkeypatch, tmp_path, cli, store_cls):
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    monkeypatch.setattr(cli, "SETTINGS_PATH", root / "config/settings.yaml")
    monkeypatch.setattr(cli, "COMPANIES_PATH", root / "config/companies.yaml")
    monkeypatch.chdir(tmp_path)  # no .env here
    for k in [*cli.RUN_ENV, *cli.TELEGRAM_ENV]:
        monkeypatch.setenv(k, "x")
    monkeypatch.delenv("SERPAPI_KEY", raising=False)
    monkeypatch.setattr("jobscout.sheet.GSheetStore", store_cls)


def test_search_run_without_serpapi_key_still_runs_ats(monkeypatch, tmp_path):
    import jobscout.__main__ as cli
    import jobscout.pipeline as pipeline
    from jobscout.pipeline import RunReport

    class Store(FakeStore):
        def __init__(self, sheet_id, sa_json):
            super().__init__()

        def ensure_tabs(self):
            pass

    seen = {}

    def fake_run(settings, companies, store, notifier, client, today, with_search, serpapi_key):
        seen.update(with_search=with_search, serpapi_key=serpapi_key)
        return RunReport()

    _patch_run_env(monkeypatch, tmp_path, cli, Store)
    monkeypatch.setattr(pipeline, "run", fake_run)
    assert cli.main(["run", "--search"]) == 0
    assert seen == {"with_search": True, "serpapi_key": None}


def test_missing_env_reads_dotenv_from_cwd(tmp_path):
    (tmp_path / ".env").write_text(
        "GOOGLE_SERVICE_ACCOUNT_JSON={}\nTELEGRAM_BOT_TOKEN=t\nTELEGRAM_CHAT_ID=1\n")
    proc = subprocess.run(
        [sys.executable, "-m", "jobscout", "run"],
        cwd=tmp_path, env=_bare_env(), capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 2
    assert "SHEET_ID" in proc.stderr
    assert "TELEGRAM_CHAT_ID" not in proc.stderr


class FakeStore:
    def __init__(self):
        self.calls: list[str] = []

    def load(self):
        self.calls.append("load")
        return [{"Key": "k1"}], {}, {"lever:cred": 4}

    def apply(self, update):
        self.calls.append("apply")

    def save_state(self, state):
        self.calls.append("save_state")

    def save_sources(self, counts):
        self.calls.append("save_sources")

    def append_run(self, row):
        self.calls.append("append_run")


def _job(key: str, title: str) -> Job:
    return Job(key=key, company="Acme", title=title, location="Bengaluru", description="",
               url="https://acme.com/j", source="lever", score=81)


def test_dry_run_store_delegates_load_and_never_writes(capsys):
    from jobscout.__main__ import DryRunStore

    inner = FakeStore()
    store = DryRunStore(inner)
    assert store.load() == ([{"Key": "k1"}], {}, {"lever:cred": 4})

    st = {"k2": StateRow("k2", date(2026, 12, 2), False, False, "jobs")}
    update = SheetUpdate(
        state=st,
        jobs_updates={"k1": {"Closed on site": "yes"}},
        jobs_appends=[{"Score": 81, "Company": "Acme", "Title": "Flutter Developer", "Key": "k2"}],
        unverified_rows=[{"Score": 40, "Company": "Beta", "Title": "iOS Dev", "Key": "u1"}],
        new_main=[_job("k2", "Flutter Developer")],
    )
    store.apply(update)
    store.save_state(st)
    store.save_sources({"lever:cred": 5})
    store.append_run({"new": 1, "errors": ""})

    assert inner.calls == ["load"]
    out = capsys.readouterr().out
    assert "DRY RUN" in out
    assert "Flutter Developer" in out and "Acme" in out
    assert "1 new" in out and "1 updated" in out and "1 unverified" in out
    assert "lever:cred" in out


def test_check_companies_table(monkeypatch, tmp_path, capsys):
    import jobscout.__main__ as cli
    from jobscout.models import Company, SourceError

    companies = [
        Company(name="Good", ats="lever", ats_id="good", pay_tier="A", type="product"),
        Company(name="Bad", ats="greenhouse", ats_id="bad", pay_tier="B", type="product"),
        Company(name="Custom", ats="none", pay_tier="B", type="product",
                careers_url="https://c.com/careers", domains=["c.com"]),
    ]

    def fake_fetch(client, company, fx):
        if company.name == "Bad":
            raise SourceError("greenhouse: 404")
        if company.name == "Boom":
            raise RuntimeError("boom")
        return [_job("a", "Android Engineer"), _job("b", "Backend Engineer"),
                _job("c", "Engineer, iOS")]

    monkeypatch.setattr(cli, "fetch_company", fake_fetch)
    code = cli.check_companies(cli.load_settings(cli.SETTINGS_PATH), companies, client=None)
    out = capsys.readouterr().out
    assert code == 1
    good = next(line for line in out.splitlines() if line.startswith("Good"))
    assert "ok" in good and "3" in good and "2" in good
    bad = next(line for line in out.splitlines() if line.startswith("Bad"))
    assert "ERROR" in bad
    custom = next(line for line in out.splitlines() if line.startswith("Custom"))
    assert "none" in custom

    companies.pop(1)
    companies.append(Company(name="Boom", ats="lever", ats_id="x", pay_tier="C", type="product"))
    assert cli.check_companies(cli.load_settings(cli.SETTINGS_PATH), companies, client=None) == 1
    companies.pop()
    assert cli.check_companies(cli.load_settings(cli.SETTINGS_PATH), companies, client=None) == 0


def test_dry_run_on_fresh_sheet_exits_with_hint(monkeypatch, capsys):
    import jobscout.__main__ as cli

    class Fresh:
        def __init__(self, sheet_id, sa_json):
            pass

        def missing_tabs(self):
            return ["Jobs", "State"]

        def load(self):
            raise AssertionError("must not load a sheet without tabs")

    monkeypatch.setattr("jobscout.sheet.GSheetStore", Fresh)
    for k in [*cli.RUN_ENV, *cli.TELEGRAM_ENV]:
        monkeypatch.setenv(k, "x")
    assert cli.main(["run", "--dry-run"]) == 1
    assert "no Job Scout tabs yet" in capsys.readouterr().err


def test_gsheetstore_missing_tabs():
    from jobscout.sheet import GSheetStore

    store = object.__new__(GSheetStore)
    store._ws = {"Jobs": object(), "Runs": object()}
    assert store.missing_tabs() == ["Unverified", "State", "Sources"]


def test_pipeline_crash_sends_redacted_health_then_raises(monkeypatch, tmp_path):
    import pytest

    import jobscout.__main__ as cli

    class Broken(FakeStore):
        def __init__(self, sheet_id, sa_json):
            super().__init__()

        def ensure_tabs(self):
            pass

        def load(self):
            raise RuntimeError("load failed: https://api.test/x?key=serp-secret-123 bot tok-secret-456")

    sent = []

    class Notifier:
        def __init__(self, token, chat_id, client):
            pass

        def send_health(self, problems):
            sent.append(list(problems))

    _patch_run_env(monkeypatch, tmp_path, cli, Broken)
    monkeypatch.setenv("SERPAPI_KEY", "serp-secret-123")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tok-secret-456")
    monkeypatch.setattr("jobscout.alerts.TelegramNotifier", Notifier)
    with pytest.raises(RuntimeError):
        cli.main(["run"])
    assert len(sent) == 1 and len(sent[0]) == 1
    msg = sent[0][0]
    assert msg.startswith("run crashed: RuntimeError: load failed")
    assert "serp-secret-123" not in msg and "tok-secret-456" not in msg
    assert "?key=" not in msg


def test_ensure_tabs_crash_also_alerts(monkeypatch, tmp_path):
    import pytest

    import jobscout.__main__ as cli

    class Broken(FakeStore):
        def __init__(self, sheet_id, sa_json):
            super().__init__()

        def ensure_tabs(self):
            raise PermissionError("no access")

    sent = []

    class Notifier:
        def __init__(self, token, chat_id, client):
            pass

        def send_health(self, problems):
            sent.append(list(problems))

    _patch_run_env(monkeypatch, tmp_path, cli, Broken)
    monkeypatch.setattr("jobscout.alerts.TelegramNotifier", Notifier)
    with pytest.raises(PermissionError):
        cli.main(["run"])
    assert sent == [["run crashed: PermissionError: no access"]]
