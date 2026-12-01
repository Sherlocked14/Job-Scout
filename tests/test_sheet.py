from datetime import date

from jobscout.models import ExpRange, Job, PayRange
from jobscout.sheet import (
    JOBS_COLUMNS,
    UNVERIFIED_COLUMNS,
    GSheetStore,
    StateRow,
    job_to_row,
    plan_update,
)

TODAY = date(2026, 12, 2)
EARLIER = date(2026, 11, 20)


def job(key="k1", score=80, **kw) -> Job:
    base = dict(
        key=key, company="Acme", title="Flutter Developer", location="Bengaluru",
        description="Build apps with Dart and Kotlin", url="https://acme.com/j/1",
        source="greenhouse", posted_at=date(2026, 12, 1), score=score,
    )
    base.update(kw)
    return Job(**base)


def st(key="k1", tab="jobs", alerted=False, hidden=False, first_seen=EARLIER) -> StateRow:
    return StateRow(key=key, first_seen=first_seen, alerted=alerted, hidden=hidden, tab=tab)


# ---- job_to_row ----

def test_job_to_row_full():
    j = job(
        exp=ExpRange(min=1, max=3), pay=PayRange(min_lpa=12, max_lpa=18),
        verified=True, verified_url="https://acme.com/careers/1",
    )
    row = job_to_row(j, TODAY)
    assert row == {
        "Score": 80, "Company": "Acme", "Title": "Flutter Developer", "Location": "Bengaluru",
        "Exp required": "1–3 yrs", "Pay": "12–18 LPA", "Stack": "flutter, dart, kotlin",
        "Posted": "2026-12-01", "First seen": "2026-12-02",
        "Verified URL": "https://acme.com/careers/1", "Source": "greenhouse", "Key": "k1",
    }


def test_job_to_row_fallbacks():
    j = job(exp=ExpRange(min=2), description="nothing", title="Mobile Engineer", posted_at=None)
    row = job_to_row(j, TODAY, pay_tier={"k1": "B"})
    assert row["Exp required"] == "2+ yrs"
    assert row["Pay"] == "est. tier B"
    assert row["Stack"] == ""
    assert row["Posted"] == ""
    assert row["Verified URL"] == "https://acme.com/j/1"
    row = job_to_row(job(), TODAY)
    assert row["Exp required"] == "not stated"
    assert row["Pay"] == "unknown"


def test_job_to_row_multiword_stack():
    row = job_to_row(job(title="React Native dev", description="iOS and Android"), TODAY)
    assert row["Stack"] == "android, ios, react native"


# ---- plan_update ----

def test_new_job_appended_and_reported():
    up = plan_update([], {}, [job(key="k1")], [], set(), TODAY)
    assert [j.key for j in up.new_main] == ["k1"]
    assert len(up.jobs_appends) == 1
    app = up.jobs_appends[0]
    assert app["Status"] == "New" and app["Key"] == "k1" and app["First seen"] == "2026-12-02"
    assert set(JOBS_COLUMNS) >= set(app)
    assert up.state["k1"] == StateRow("k1", TODAY, False, False, "jobs")
    assert up.jobs_updates == {}


def test_status_notes_preserved():
    rows = [{"Key": "k1", "Status": "Applied", "Notes": "call Fri", "Score": "70"}]
    up = plan_update(rows, {"k1": st("k1")}, [job(key="k1", score=90)], [], set(), TODAY)
    assert "Status" not in up.jobs_updates["k1"] and "Notes" not in up.jobs_updates["k1"]
    assert "First seen" not in up.jobs_updates["k1"]
    assert up.jobs_updates["k1"]["Score"] == 90
    assert not up.jobs_appends and not up.new_main


def test_deleted_row_becomes_hidden():
    up = plan_update([], {"k1": st("k1", tab="jobs")}, [job(key="k1")], [], set(), TODAY)
    assert up.state["k1"].hidden and not up.jobs_appends and not up.new_main
    assert up.jobs_updates == {}


def test_hidden_never_returns_anywhere():
    state = {"k1": st("k1", hidden=True), "k2": st("k2", tab="unverified", hidden=True)}
    up = plan_update([], state, [job(key="k1")], [job(key="k2")], {"k1"}, TODAY)
    assert not up.jobs_appends and not up.new_main and not up.jobs_updates
    assert up.unverified_rows == []


def test_input_state_not_mutated():
    state = {"k1": st("k1")}
    plan_update([], state, [], [], set(), TODAY)
    assert not state["k1"].hidden


def test_closed_sets_status_only_when_new():
    rows = [
        {"Key": "k1", "Status": "New", "Notes": ""},
        {"Key": "k2", "Status": "Applied", "Notes": "x"},
    ]
    state = {"k1": st("k1"), "k2": st("k2")}
    up = plan_update(rows, state, [job(key="k1"), job(key="k2")], [], {"k1", "k2"}, TODAY)
    assert up.jobs_updates["k1"]["Status"] == "Closed"
    assert up.jobs_updates["k1"]["Closed on site"] == "2026-12-02"
    assert "Status" not in up.jobs_updates["k2"]
    assert up.jobs_updates["k2"]["Closed on site"] == "2026-12-02"


def test_closed_key_not_in_main_still_marked():
    rows = [{"Key": "k1", "Status": "New", "Notes": ""}]
    up = plan_update(rows, {"k1": st("k1")}, [], [], {"k1"}, TODAY)
    assert up.jobs_updates["k1"] == {"Closed on site": "2026-12-02", "Status": "Closed"}


def test_unverified_promoted_to_jobs():
    state = {"k1": st("k1", tab="unverified", alerted=False)}
    up = plan_update([], state, [job(key="k1")], [], set(), TODAY)
    assert [j.key for j in up.new_main] == ["k1"]
    assert up.jobs_appends[0]["Key"] == "k1" and up.jobs_appends[0]["Status"] == "New"
    assert up.jobs_appends[0]["First seen"] == "2026-11-20"
    assert up.state["k1"].tab == "jobs" and up.state["k1"].alerted is False
    assert up.state["k1"].first_seen == EARLIER


def test_promoted_already_alerted_state_untouched():
    state = {"k1": st("k1", tab="unverified", alerted=True)}
    up = plan_update([], state, [job(key="k1")], [], set(), TODAY)
    assert up.state["k1"].alerted is True and up.state["k1"].tab == "jobs"


def test_unverified_recorded_in_state_and_rows():
    up = plan_update([], {}, [], [job(key="u1", reason="no ATS match")], set(), TODAY)
    assert up.state["u1"] == StateRow("u1", TODAY, False, False, "unverified")
    assert len(up.unverified_rows) == 1
    r = up.unverified_rows[0]
    assert set(r) == set(UNVERIFIED_COLUMNS)
    assert r["Reason"] == "no ATS match" and r["URL"] == "https://acme.com/j/1" and r["Key"] == "u1"
    assert not up.jobs_appends and not up.new_main


def test_unverified_excludes_jobs_and_hidden():
    rows = [{"Key": "k1", "Status": "New", "Notes": ""}]
    state = {"k1": st("k1"), "h1": st("h1", tab="unverified", hidden=True)}
    unv = [job(key="k1"), job(key="h1"), job(key="m1"), job(key="u1")]
    up = plan_update(rows, state, [job(key="m1")], unv, set(), TODAY)
    assert [r["Key"] for r in up.unverified_rows] == ["u1"]


def test_row_present_but_state_missing_is_recorded_alerted():
    rows = [{"Key": "k1", "Status": "New", "Notes": ""}]
    up = plan_update(rows, {}, [job(key="k1")], [], set(), TODAY)
    assert up.state["k1"].tab == "jobs" and up.state["k1"].alerted is True
    assert not up.new_main and not up.jobs_appends


# ---- adapter against a fake worksheet ----

class FakeWS:
    def __init__(self, values, row_count=1000, fail_update=False):
        self.values = values
        self.calls = []
        self.row_count = row_count
        self.fail_update = fail_update

    def resize(self, rows=None, cols=None):
        self.calls.append(("resize", rows))
        self.row_count = rows

    def add_rows(self, n):
        self.calls.append(("add_rows", n))
        self.row_count += n

    def batch_clear(self, ranges):
        self.calls.append(("batch_clear", ranges))

    def get_all_values(self):
        return self.values

    def batch_update(self, data, **kw):
        self.calls.append(("batch_update", data, kw))

    def append_rows(self, rows, **kw):
        self.calls.append(("append_rows", rows))

    def sort(self, *specs, range=None):
        self.calls.append(("sort", specs, range))

    def clear(self):
        self.calls.append(("clear",))

    def update(self, values, range_name=None, **kw):
        if self.fail_update:
            raise RuntimeError("boom")
        self.calls.append(("update", values, range_name, kw))


def make_store(jobs_ws, **others):
    store = GSheetStore.__new__(GSheetStore)
    store._ws = {"Jobs": jobs_ws, **others}
    return store


def test_apply_batches_updates_by_header_and_keeps_owner_columns():
    # owner inserted an extra column and reordered
    headers = ["Notes", "Key", "Mine", "Score", "Status", "Closed on site", "Title"]
    ws = FakeWS([headers, ["n", "k1", "x", "70", "Applied", "", "old"]])
    store = make_store(ws, State=FakeWS([]), Unverified=FakeWS([]))
    up = plan_update(
        [dict(zip(headers, ws.values[1]))], {"k1": st("k1")},
        [job(key="k1", score=90), job(key="k9", score=50)], [], set(), TODAY,
    )
    store.apply(up)
    kinds = [c[0] for c in ws.calls]
    assert kinds == ["batch_update", "update", "sort"]
    assert ws.calls[0][2] == {"value_input_option": "RAW"}
    assert ws.calls[1][2] == "A3" and ws.calls[1][3] == {"value_input_option": "RAW"}
    updates = {u["range"]: u["values"] for u in ws.calls[0][1]}
    assert updates["D2"] == [[90]]  # Score column
    assert updates["G2"] == [["Flutter Developer"]]
    assert set(updates) == {"D2", "G2"}  # Notes/Status/Closed/Key/owner columns untouched
    appended = ws.calls[1][1][0]
    assert appended[headers.index("Key")] == "k9"
    assert appended[headers.index("Status")] == "New"
    assert appended[headers.index("Mine")] == ""
    assert len(appended) == len(headers)
    assert ws.calls[2][1] == ((4, "des"),)
    assert ws.calls[2][2] == "A2:G3"


def test_apply_rewrites_unverified_and_state():
    jobs = FakeWS([JOBS_COLUMNS])
    unv, state = FakeWS([]), FakeWS([])
    store = make_store(jobs, Unverified=unv, State=state)
    up = plan_update([], {}, [], [job(key="u1", reason="r")], set(), TODAY)
    store.apply(up)
    assert [c[0] for c in unv.calls] == ["update", "batch_clear"]
    assert unv.calls[0][1][0] == UNVERIFIED_COLUMNS
    assert unv.calls[0][1][1][-1] == "u1"
    assert unv.calls[1][1] == ["A3:L"]
    assert [c[0] for c in state.calls] == ["update", "batch_clear"]
    assert state.calls[0][1][1] == ["u1", "2026-12-02", "FALSE", "FALSE", "unverified"]
    assert state.calls[1][1] == ["A3:E"]


def test_failed_state_write_never_clears():
    state = FakeWS([], fail_update=True)
    store = make_store(FakeWS([JOBS_COLUMNS]), State=state)
    try:
        store.save_state({"k1": st("k1", hidden=True)})
    except RuntimeError:
        pass
    else:
        raise AssertionError("expected failure")
    assert state.calls == []  # no clear/batch_clear before or after the failed write


def test_small_grids_are_resized_before_write():
    state = FakeWS([], row_count=2)
    store = make_store(FakeWS([JOBS_COLUMNS]), State=state)
    store.save_state({f"k{i}": st(f"k{i}") for i in range(5)})
    assert state.calls[0] == ("resize", 6)
    assert state.calls[1][0] == "update"


def test_jobs_grid_grows_for_appends():
    headers = ["Key", "Score", "Status"]
    ws = FakeWS([headers, ["k1", "70", "New"]], row_count=2)
    store = make_store(ws, State=FakeWS([]), Unverified=FakeWS([]))
    up = plan_update([dict(zip(headers, ws.values[1]))], {"k1": st("k1")},
                     [job(key="k1"), job(key="k2"), job(key="k3")], [], set(), TODAY)
    store.apply(up)
    kinds = [c[0] for c in ws.calls]
    assert ("add_rows", 2) in ws.calls
    assert kinds.index("add_rows") < kinds.index("update")


def test_appends_go_below_last_row_never_into_a_blank_row():
    headers = ["Key", "Score", "Status"]
    ws = FakeWS([headers, ["k1", "70", "Applied"], ["", "", ""], ["k2", "60", "New"]])
    store = make_store(ws, State=FakeWS([]), Unverified=FakeWS([]))
    rows = [dict(zip(headers, r)) for r in ws.values[1:] if r[0]]
    up = plan_update(rows, {"k1": st("k1"), "k2": st("k2")},
                     [job(key="k3", title="=IMPORTXML(\"x\")")], [], set(), TODAY)
    store.apply(up)
    writes = [c for c in ws.calls if c[0] == "update"]
    assert len(writes) == 1
    values, rng, kw = writes[0][1], writes[0][2], writes[0][3]
    assert rng == "A5" and kw == {"value_input_option": "RAW"}
    assert values[0][headers.index("Key")] == "k3"
    assert not any(c[0] == "append_rows" for c in ws.calls)


def test_status_validation_range_is_unbounded_and_fits_grid():
    class Sheet:
        def __init__(self):
            self.requests = []
            self.created = []

        def add_worksheet(self, title, rows, cols):
            self.created.append((title, rows))
            return type("W", (), {"id": len(self.created), "update": lambda s, *a, **k: None})()

        def batch_update(self, body):
            self.requests += body["requests"]

    store = GSheetStore.__new__(GSheetStore)
    store._sh, store._ws = Sheet(), {}
    store.ensure_tabs()
    dv = [r["setDataValidation"] for r in store._sh.requests if "setDataValidation" in r][0]
    assert "endRowIndex" not in dv["range"] and dv["range"]["startRowIndex"] == 1
    assert dv["rule"]["condition"]["type"] == "ONE_OF_LIST"
    hidden = [r for r in store._sh.requests if "updateSheetProperties" in r]
    assert len(hidden) == 2


def test_load_parses_state_and_sources():
    jobs = FakeWS([["Key", "Status"], ["k1", "New"]])
    state = FakeWS([["key", "first_seen", "alerted", "hidden", "tab"],
                    ["k1", "2026-11-20", "TRUE", "FALSE", "jobs"]])
    sources = FakeWS([["source", "last_count", "last_run"], ["greenhouse", "12", "2026-12-01"]])
    store = make_store(jobs, State=state, Sources=sources)
    rows, sstate, counts = store.load()
    assert rows == [{"Key": "k1", "Status": "New"}]
    assert sstate["k1"] == StateRow("k1", EARLIER, True, False, "jobs")
    assert counts == {"greenhouse": 12}
