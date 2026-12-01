import json
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Literal

import gspread
from gspread.utils import rowcol_to_a1

from jobscout.models import Job

JOBS_COLUMNS = ["Score", "Company", "Title", "Location", "Exp required", "Pay", "Stack", "Posted",
                "First seen", "Verified URL", "Source", "Closed on site", "Status", "Notes", "Key"]
UNVERIFIED_COLUMNS = ["Score", "Company", "Title", "Location", "Exp required", "Pay", "Posted",
                      "First seen", "URL", "Source", "Reason", "Key"]
STATE_COLUMNS = ["key", "first_seen", "alerted", "hidden", "tab"]
SOURCES_COLUMNS = ["source", "last_count", "last_run"]
RUNS_COLUMNS = ["time", "per_source", "new", "verified", "alerted", "errors"]
OWNER_COLUMNS = {"Status", "Notes"}
STATUSES = ["New", "Applied", "Interviewing", "Rejected", "Ignored", "Closed"]

STACK_KEYWORDS = ["flutter", "dart", "kotlin", "compose", "swift", "android", "ios", "react native"]
# Columns never rewritten on an existing row (owner-owned, identity, or set once at creation).
_NO_UPDATE = OWNER_COLUMNS | {"Key", "First seen", "Closed on site"}

TABS = {
    "Jobs": JOBS_COLUMNS,
    "Unverified": UNVERIFIED_COLUMNS,
    "State": STATE_COLUMNS,
    "Sources": SOURCES_COLUMNS,
    "Runs": RUNS_COLUMNS,
}
HIDDEN_TABS = ("State", "Sources")


@dataclass
class StateRow:
    key: str
    first_seen: date
    alerted: bool
    hidden: bool
    tab: Literal["jobs", "unverified"]


@dataclass
class SheetUpdate:
    state: dict[str, StateRow]
    jobs_updates: dict[str, dict] = field(default_factory=dict)
    jobs_appends: list[dict] = field(default_factory=list)
    unverified_rows: list[dict] = field(default_factory=list)
    new_main: list[Job] = field(default_factory=list)


def _num(x: float) -> str:
    return f"{x:g}"


def _exp_text(job: Job) -> str:
    if job.exp is None:
        return "not stated"
    if job.exp.max is None:
        return f"{_num(job.exp.min)}+ yrs"
    return f"{_num(job.exp.min)}–{_num(job.exp.max)} yrs"


def _pay_text(job: Job, pay_tier: dict[str, str]) -> str:
    if job.pay is not None:
        return f"{_num(job.pay.min_lpa)}–{_num(job.pay.max_lpa)} LPA"
    if job.key in pay_tier:
        return f"est. tier {pay_tier[job.key]}"
    return "unknown"


def _stack_text(job: Job) -> str:
    text = f"{job.title} {job.description}".lower()
    return ", ".join(k for k in STACK_KEYWORDS if k in text)


def job_to_row(job: Job, today: date, pay_tier: dict[str, str] | None = None) -> dict:
    """Tool-owned Jobs columns for a job (no Status, Notes or Closed on site)."""
    return {
        "Score": job.score,
        "Company": job.company,
        "Title": job.title,
        "Location": job.location,
        "Exp required": _exp_text(job),
        "Pay": _pay_text(job, pay_tier or {}),
        "Stack": _stack_text(job),
        "Posted": job.posted_at.isoformat() if job.posted_at else "",
        "First seen": today.isoformat(),
        "Verified URL": job.verified_url or job.url,
        "Source": job.source,
        "Key": job.key,
    }


def _unverified_row(job: Job, first_seen: date, pay_tier: dict[str, str]) -> dict:
    r = job_to_row(job, first_seen, pay_tier)
    return {
        "Score": r["Score"], "Company": r["Company"], "Title": r["Title"],
        "Location": r["Location"], "Exp required": r["Exp required"], "Pay": r["Pay"],
        "Posted": r["Posted"], "First seen": r["First seen"], "URL": job.url,
        "Source": job.source, "Reason": job.reason or "", "Key": job.key,
    }


def plan_update(
    jobs_rows: list[dict],
    state: dict[str, StateRow],
    main: list[Job],
    unverified: list[Job],
    closed_keys: set[str],
    today: date,
    pay_tier: dict[str, str] | None = None,
) -> SheetUpdate:
    pay_tier = pay_tier or {}
    rows = {r["Key"]: r for r in jobs_rows if r.get("Key")}
    new_state = {k: replace(v) for k, v in state.items()}
    up = SheetUpdate(state=new_state)

    # Owner deleted the row: remember it so it never comes back.
    for s in new_state.values():
        if s.tab == "jobs" and not s.hidden and s.key not in rows:
            s.hidden = True

    for job in main:
        s = new_state.get(job.key)
        if s is not None and s.hidden:
            continue
        if job.key in rows:
            full = job_to_row(job, today, pay_tier)
            up.jobs_updates[job.key] = {c: v for c, v in full.items() if c not in _NO_UPDATE}
            if s is None:  # state lost; don't alert for a row the owner already has
                new_state[job.key] = StateRow(job.key, today, True, False, "jobs")
            continue
        first_seen = s.first_seen if s is not None else today
        up.jobs_appends.append(
            {**job_to_row(job, first_seen, pay_tier), "Closed on site": "", "Status": "New", "Notes": ""}
        )
        if s is None:
            new_state[job.key] = StateRow(job.key, today, False, False, "jobs")
        else:
            s.tab = "jobs"
        up.new_main.append(job)

    for key in closed_keys:
        s = new_state.get(key)
        if key not in rows or (s is not None and s.hidden):
            continue
        upd = up.jobs_updates.setdefault(key, {})
        upd["Closed on site"] = today.isoformat()
        if rows[key].get("Status") == "New":
            upd["Status"] = "Closed"

    on_jobs = set(rows) | {j.key for j in main}
    for job in unverified:
        s = new_state.get(job.key)
        if (s is not None and s.hidden) or job.key in on_jobs:
            continue
        if s is None:
            s = new_state[job.key] = StateRow(job.key, today, False, False, "unverified")
        up.unverified_rows.append(_unverified_row(job, s.first_seen, pay_tier))
    return up


# ---------------------------------------------------------------- adapter

def _row_values(row: dict, columns: list[str]) -> list:
    return [row.get(c, "") for c in columns]


def _state_values(state: dict[str, StateRow]) -> list[list]:
    return [STATE_COLUMNS] + [
        [s.key, s.first_seen.isoformat(), str(s.alerted).upper(), str(s.hidden).upper(), s.tab]
        for s in state.values()
    ]


def _rewrite(ws, values: list[list]) -> None:
    """Write first, then trim leftovers: a failed write never empties the tab."""
    n = len(values)
    width = max(len(r) for r in values)
    if ws.row_count < n:
        ws.resize(rows=n)
    ws.update(values, "A1")
    if ws.row_count >= n + 1:
        last_col = rowcol_to_a1(1, width).rstrip("0123456789")
        ws.batch_clear([f"A{n + 1}:{last_col}"])


def _truthy(v) -> bool:
    return str(v).strip().upper() == "TRUE"


class GSheetStore:
    def __init__(self, sheet_id: str, service_account_json: str):
        client = gspread.service_account_from_dict(json.loads(service_account_json))
        self._sh = client.open_by_key(sheet_id)
        self._ws = {ws.title: ws for ws in self._sh.worksheets()}

    def _tab(self, name: str):
        return self._ws[name]

    def missing_tabs(self) -> list[str]:
        return [name for name in TABS if name not in self._ws]

    def ensure_tabs(self) -> None:
        for name, headers in TABS.items():
            if name in self._ws:
                continue
            ws = self._sh.add_worksheet(title=name, rows=1000, cols=max(len(headers), 20))
            ws.update([headers], "A1")
            self._ws[name] = ws
            requests = []
            if name in HIDDEN_TABS:
                requests.append({"updateSheetProperties": {
                    "properties": {"sheetId": ws.id, "hidden": True}, "fields": "hidden"}})
            if name == "Jobs":
                col = JOBS_COLUMNS.index("Status")
                requests.append({"setDataValidation": {
                    "range": {"sheetId": ws.id, "startRowIndex": 1,
                              "startColumnIndex": col, "endColumnIndex": col + 1},
                    "rule": {"condition": {"type": "ONE_OF_LIST",
                                           "values": [{"userEnteredValue": s} for s in STATUSES]},
                             "showCustomUi": True, "strict": False}}})
            if requests:
                self._sh.batch_update({"requests": requests})

    def load(self) -> tuple[list[dict], dict[str, StateRow], dict[str, int]]:
        values = self._tab("Jobs").get_all_values()
        headers = values[0] if values else []
        jobs = [dict(zip(headers, r + [""] * (len(headers) - len(r)))) for r in values[1:]
                if any(c != "" for c in r)]
        state: dict[str, StateRow] = {}
        for r in self._records("State"):
            if not r.get("key"):
                continue
            state[r["key"]] = StateRow(
                r["key"], date.fromisoformat(r["first_seen"]), _truthy(r["alerted"]),
                _truthy(r["hidden"]), "unverified" if r["tab"] == "unverified" else "jobs")
        counts = {r["source"]: int(r["last_count"] or 0) for r in self._records("Sources")
                  if r.get("source")}
        return jobs, state, counts

    def _records(self, tab: str) -> list[dict]:
        values = self._tab(tab).get_all_values()
        if not values:
            return []
        headers = values[0]
        return [dict(zip(headers, r + [""] * (len(headers) - len(r)))) for r in values[1:]]

    def apply(self, update: SheetUpdate) -> None:
        ws = self._tab("Jobs")
        values = ws.get_all_values()
        headers = values[0] if values else JOBS_COLUMNS
        col = {h: i + 1 for i, h in enumerate(headers)}  # 1-based, owner columns ignored
        key_idx = col["Key"] - 1
        row_of = {r[key_idx]: i + 1 for i, r in enumerate(values) if i > 0 and len(r) > key_idx}

        cells = []
        for key, changes in update.jobs_updates.items():
            r = row_of.get(key)
            if r is None:
                continue
            for name, v in changes.items():
                if name in col:
                    cells.append({"range": rowcol_to_a1(r, col[name]), "values": [[v]]})
        if cells:
            ws.batch_update(cells, value_input_option="RAW")

        if update.jobs_appends:
            needed = len(values) + len(update.jobs_appends)
            if ws.row_count < needed:
                ws.add_rows(needed - ws.row_count)
            # Explicit range below the last raw row: append_rows would fill the first blank
            # row (an owner-cleared one) and overwrite rows under it. RAW: no formulas.
            ws.update([_row_values(r, headers) for r in update.jobs_appends],
                      f"A{len(values) + 1}", value_input_option="RAW")

        total = len(values) + len(update.jobs_appends)
        if "Score" in col and total > 2:
            ws.sort((col["Score"], "des"), range=f"A2:{rowcol_to_a1(total, len(headers))}")

        _rewrite(self._tab("Unverified"), [UNVERIFIED_COLUMNS] + [
            _row_values(r, UNVERIFIED_COLUMNS) for r in update.unverified_rows])
        self.save_state(update.state)

    def save_state(self, state: dict[str, StateRow]) -> None:
        _rewrite(self._tab("State"), _state_values(state))

    def save_sources(self, counts: dict[str, int]) -> None:
        today = date.today().isoformat()
        _rewrite(self._tab("Sources"),
                 [SOURCES_COLUMNS] + [[s, n, today] for s, n in counts.items()])

    def append_run(self, row: dict) -> None:
        self._tab("Runs").append_rows([_row_values(row, RUNS_COLUMNS)],
                                      value_input_option="USER_ENTERED")
