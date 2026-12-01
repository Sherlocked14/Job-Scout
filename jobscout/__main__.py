"""Command line: `python -m jobscout run [--search] [--dry-run]` and `check-companies`."""

import argparse
import logging
import os
import re
import sys
from datetime import date
from pathlib import Path

import httpx
from dotenv import load_dotenv

from jobscout.config import load_companies, load_settings
from jobscout.filters import _has_keyword
from jobscout.models import Company, Settings
from jobscout.sources import fetch_company

log = logging.getLogger("jobscout")

SETTINGS_PATH = Path("config/settings.yaml")
COMPANIES_PATH = Path("config/companies.yaml")
RUN_ENV = ["GOOGLE_SERVICE_ACCOUNT_JSON", "SHEET_ID"]
# Optional: set both to get Telegram alerts, or neither to run without them (alerts only go to the log).
TELEGRAM_ENV = ["TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"]
USER_AGENT = "Mozilla/5.0 (compatible; JobScout/1.0)"
_SECRET_ENV = ["SERPAPI_KEY", "TELEGRAM_BOT_TOKEN"]
_QUERY = re.compile(r"\?[^\s'\"<>]*")


class DryRunStore:
    """Reads the real sheet but prints what a run would write instead of writing it."""

    def __init__(self, inner):
        self._inner = inner

    def load(self):
        return self._inner.load()

    def apply(self, update) -> None:
        print(f"\n=== DRY RUN: Jobs tab — {len(update.jobs_appends)} new, "
              f"{len(update.jobs_updates)} updated; Unverified tab — "
              f"{len(update.unverified_rows)} unverified ===")
        for row in sorted(update.jobs_appends, key=lambda r: -int(r.get("Score") or 0)):
            print(f"  + [{row.get('Score')}] {row.get('Company')} — {row.get('Title')} "
                  f"({row.get('Location', '')}) {row.get('Verified URL', '')}")
        for key, changes in update.jobs_updates.items():
            print(f"  ~ {key}: {', '.join(f'{k}={v}' for k, v in changes.items())}")
        for row in update.unverified_rows:
            print(f"  ? [{row.get('Score')}] {row.get('Company')} — {row.get('Title')} "
                  f"({row.get('Reason', '')})")

    def save_state(self, state) -> None:
        print(f"=== DRY RUN: State tab would hold {len(state)} keys ===")

    def save_sources(self, counts) -> None:
        print("=== DRY RUN: Sources tab would hold ===")
        for src, n in sorted(counts.items()):
            print(f"  {src}: {n}")

    def append_run(self, row) -> None:
        print(f"=== DRY RUN: Runs tab would get {row} ===")


def _missing(names: list[str]) -> list[str]:
    return [n for n in names if not os.environ.get(n, "").strip()]


def _redact(text: str) -> str:
    for name in _SECRET_ENV:
        if value := os.environ.get(name, "").strip():
            text = text.replace(value, "REDACTED")
    return _QUERY.sub("?REDACTED", text)


def _client() -> httpx.Client:
    return httpx.Client(timeout=20, follow_redirects=False, headers={"User-Agent": USER_AGENT})


def check_companies(settings: Settings, companies: list[Company], client) -> int:
    """Fetch every company feed and print a health table; 1 if any feed errored."""
    rows: list[tuple[str, str, str, str, str, str]] = []
    errors = 0
    for c in companies:
        if c.ats == "none":
            rows.append((c.name, c.ats, "none", "-", "-", ""))
            continue
        try:
            jobs = fetch_company(client, c, settings.fx_to_inr)
        except Exception as e:  # report every kind of failure per company
            errors += 1
            rows.append((c.name, c.ats, "ERROR", "-", "-", f"{type(e).__name__}: {str(e)[:160]}"))
            continue
        mobile = sum(1 for j in jobs if _has_keyword(j.title, settings.role_keywords))
        rows.append((c.name, c.ats, "ok", str(len(jobs)), str(mobile), ""))

    header = ("name", "ats", "status", "total jobs", "mobile jobs", "detail")
    w_name = max([len(header[0])] + [len(r[0]) for r in rows])
    w_ats = max([len(header[1])] + [len(r[1]) for r in rows])
    fmt = f"{{:<{w_name}}} | {{:<{w_ats}}} | {{:<6}} | {{:>10}} | {{:>11}} | {{}}"
    print(fmt.format(*header).rstrip())
    for row in rows:
        print(fmt.format(*row).rstrip())
    ok = sum(1 for r in rows if r[2] == "ok")
    none = sum(1 for r in rows if r[2] == "none")
    print(f"\n{len(rows)} companies: {ok} ok, {errors} errors, {none} without a feed (ats: none)")
    return 1 if errors else 0


def _cmd_run(args) -> int:
    from jobscout import sheet
    from jobscout.alerts import NullNotifier, TelegramNotifier
    from jobscout.pipeline import run

    settings = load_settings(SETTINGS_PATH)
    companies = load_companies(COMPANIES_PATH)
    with _client() as client:
        if args.dry_run:
            notifier = NullNotifier()
        elif _missing(TELEGRAM_ENV):
            logging.getLogger("jobscout").warning(
                "Telegram not configured: alerts and health messages are only written to this log")
            notifier = NullNotifier()
        else:
            notifier = TelegramNotifier(os.environ["TELEGRAM_BOT_TOKEN"],
                                        os.environ["TELEGRAM_CHAT_ID"], client)
        try:
            real = sheet.GSheetStore(os.environ["SHEET_ID"], os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"])
            if args.dry_run:
                if missing := real.missing_tabs():
                    print(f"The sheet has no Job Scout tabs yet (missing: {', '.join(missing)}). "
                          "Run once without --dry-run to create them.", file=sys.stderr)
                    return 1
                store = DryRunStore(real)
            else:
                real.ensure_tabs()
                store = real
            report = run(settings, companies, store, notifier, client, date.today(),
                         with_search=args.search, serpapi_key=os.environ.get("SERPAPI_KEY") or None)
        except Exception as e:  # never fail silently: tell the owner, then exit non-zero
            notifier.send_health([f"run crashed: {type(e).__name__}: {_redact(str(e))}"])
            raise
    print("\n=== Run report ===")
    print("Jobs per source:")
    for src, n in sorted(report.per_source.items()):
        print(f"  {src}: {n}")
    print(f"New: {report.new}  Verified: {report.verified}  Alerted: {report.alerted}")
    if report.errors:
        print("Problems:")
        for e in report.errors:
            print(f"  - {e}")
    return 0


def _cmd_check(args) -> int:
    settings = load_settings(SETTINGS_PATH)
    companies = load_companies(COMPANIES_PATH)
    with _client() as client:
        return check_companies(settings, companies, client)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m jobscout", description="Job Scout")
    sub = parser.add_subparsers(dest="command", required=True)
    p_run = sub.add_parser("run", help="find, verify and record jobs, then alert")
    p_run.add_argument("--search", action="store_true", help="also run the SerpAPI Google Jobs search")
    p_run.add_argument("--dry-run", action="store_true",
                       help="read the sheet but print the planned update; no writes, no Telegram")
    sub.add_parser("check-companies", help="fetch every company feed and print a health table")
    args = parser.parse_args(argv)

    load_dotenv(Path.cwd() / ".env", override=False)
    # SERPAPI_KEY is optional even with --search: without it the run still does the ATS feeds
    # and reports the skipped search in the health message.
    required = RUN_ENV if args.command == "run" else []
    missing = _missing(required)
    if args.command == "run" and len(_missing(TELEGRAM_ENV)) == 1:  # half-configured Telegram is a mistake
        missing += _missing(TELEGRAM_ENV)
    if missing:
        print(f"Missing environment variables: {', '.join(missing)}\n"
              "Set them in .env (local) or as GitHub Actions secrets. See docs/SETUP.md.",
              file=sys.stderr)
        return 2

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # request lines would echo the bot token
    if args.command == "run":
        return _cmd_run(args)
    return _cmd_check(args)


if __name__ == "__main__":
    sys.exit(main())
