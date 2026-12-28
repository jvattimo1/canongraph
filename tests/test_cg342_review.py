"""cg342 - independent review of cg341 (the Requests view off the page read; the quiet week digest).
Each test failed before its fix. Invented data only (plants and trees)."""
import os
import time
from datetime import timedelta

import pytest

from canongraph import lastgood, requestlist as RL
from tests.test_cg167_overview import S  # noqa: F401
from tests.test_cg320_requests import HEAD, _wb

_OLD = [["1.1", "Provide the network diagram of the Alder site", "", ""],
        ["1.2", "List the hosting providers and the regions used", "Two providers.", ""],
        ["1.3", "Provide the disaster recovery plan for the sites", "", ""]]
V1, V2 = "Birch request list v1.xlsx", "Birch request list v2.xlsx"


def _two(S, tmp_path):  # noqa: F811
    """Two versions of one list: exact = ONE list of 3 rows (2 outstanding); without the families = two lists."""
    return [S.ingest_file(_wb(tmp_path, nm, {"Sheet1": [HEAD] + _OLD}))["doc_id"] for nm in (V1, V2)]


def _cold(S):  # noqa: F811
    st = S._store()
    st.__dict__.pop("_families_cache", None)
    st.__dict__.pop("_docdates_cache", None)
    st.__dict__.pop("_findings_cache", None)
    lastgood.drop(st)
    lastgood.forget_saved(st)
    return st


def _wait_behind(S):  # noqa: F811
    b = lastgood._reg(S._store()).get(("behind", RL.NAME))
    for _ in range(300):
        if b is None or b.thread is None or not b.thread.is_alive():
            return
        time.sleep(0.1)


def _outstanding(res):
    return len([i for i in res["items"] if i["kind"] == "request_outstanding"])


# ── F1: an AI app's process never converged: the view it made behind was provisional for ever ─────

def test_an_ai_apps_process_ends_on_the_exact_view_not_a_provisional_one(S, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CG_DERIVED_BACKGROUND", "1")
    monkeypatch.setenv("CG_LASTGOOD_MIN_INTERVAL_S", "0")
    _two(S, tmp_path)
    _cold(S)
    RL.for_page_state(S)
    _wait_behind(S)
    v, pending = RL.for_page_state(S)
    assert v is not None and not pending
    assert [x["name"] for x in v["lists"]] == [V2] and not v.get("updating")


# ── F2: the non-quiet readers in an AI app's process got the provisional view (two lists) ────────

def test_manage_findings_in_an_ai_apps_process_counts_one_list_once(S, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CG_DERIVED_BACKGROUND", "1")
    from canongraph import findings as FD
    _two(S, tmp_path)
    _cold(S)
    assert _outstanding(FD.collect(S)) == 2
    assert [x["name"] for x in RL.view(S)["lists"]] == [V2]


# ── F3: a quiet (provisional) findings list was cached and served to the exact callers ───────────

def test_the_quiet_findings_are_not_kept_for_the_exact_callers(S, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    from canongraph import findings as FD, startup
    startup.reset()
    _two(S, tmp_path)
    _cold(S)
    RL.for_page_state(S)
    assert startup.join(30)
    q = FD.collect(S, quiet=True)                   # served what is there: may be provisional
    assert _outstanding(q) in (2, 4)
    assert _outstanding(FD.collect(S)) == 2         # manage(action="findings"): exact


# ── F4: the desktop reloaded its own saved provisional view and never made it again ──────────────

def test_the_desktop_makes_the_view_again_once_the_folds_are_in_memory(S, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    from canongraph import startup
    from canongraph.docdates import fold as DF
    from canongraph.families import fold as FF
    startup.reset()
    # cg343: the desktop's queued compute now builds a missing fold itself; this test is about a provisional view
    # that does get made (an older build's), so the compute is held to what is in memory
    monkeypatch.setattr(RL, "_desktop_compute", lambda st: RL.compute(st, False))
    _two(S, tmp_path)
    store = _cold(S)
    RL.for_page_state(S)
    assert startup.join(30)
    v = RL.for_page(S)
    assert v is not None and v.get("updating")     # made without the folds: provisional, and says so
    path = lastgood._saved_path(store, RL.NAME, None)
    assert not (path and os.path.exists(path)), "a provisional view must not be saved for the next launch"
    FF.families(store)
    DF.dates(store)
    for _ in range(5):
        RL.for_page_state(S)
        assert startup.join(30)
    v = RL.for_page(S)
    assert v is not None and not v.get("updating") and [x["name"] for x in v["lists"]] == [V2]


# ── checked sound: forget clears what these paths saved; the header memo follows the headers ─────

def test_forget_leaves_no_saved_requests_view_naming_the_document(S, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    from canongraph import startup
    from canongraph.docdates import fold as DF
    from canongraph.families import fold as FF
    startup.reset()
    ids = _two(S, tmp_path)
    store = _cold(S)
    FF.families(store)
    DF.dates(store)
    RL.for_page_state(S)
    assert startup.join(30)
    d = lastgood._saved_dir(store)
    assert d and any("Birch request list" in open(os.path.join(d, f), encoding="utf-8").read()
                     for f in os.listdir(d))
    for did in ids:
        S.forget_document(did, cascade=True)
    for f in (os.listdir(d) if os.path.isdir(d) else []):
        assert "Birch request list" not in open(os.path.join(d, f), encoding="utf-8").read()


def test_the_header_memo_answers_from_the_headers_not_an_old_reading(S, tmp_path):  # noqa: F811
    t = {"row_count": 5, "sheet": "Sheet1", "columns": [{"name": "a", "label": "Ref"}, {"name": "b", "label": "Request"},
                                                       {"name": "c", "label": "Response"}]}
    assert RL._qualifies(None, t, "Alder.xlsx") is not None
    t2 = dict(t, columns=[{"name": "a", "label": "Tree"}, {"name": "b", "label": "Count"}])
    assert RL._qualifies(None, t2, "Alder.xlsx") is None
    got = RL._qualifies(None, t, "Alder.xlsx")
    got["request"] = "changed"
    assert RL._qualifies(None, t, "Alder.xlsx")["request"] == "b"


# ── F5: the quiet digest trusted a families answer made for an older log ─────────────────────────

from canongraph import week  # noqa: E402
from tests.test_cg211_call_list import Sx  # noqa: E402,F401
from tests.test_cg338_week import NOW, _doc, _sec  # noqa: E402


@pytest.fixture()
def quiet_week(monkeypatch):
    monkeypatch.setattr(week, "_saved_requests", lambda store: {"rows": [], "counts": {"outstanding": 0}})
    week.clear_cache()
    yield
    week.clear_cache()


def test_a_families_answer_for_an_older_log_is_not_used_to_set_conflicts_aside(Sx, monkeypatch, quiet_week):  # noqa: F811
    _doc(Sx, "larch-budget.txt", timedelta(days=1))
    conflict = {"verdict": "conflict", "sides": [{"doc_id": "larch-budget.txt"}, {"doc_id": "larch-budget.txt"}]}
    monkeypatch.setattr(week, "_ready_index", lambda S_: {"conflicts": [conflict]})
    # what this process folded before the newer version arrived: nothing replaced as far as it knows
    Sx._store().__dict__["_families_cache"] = ((0, 0), {"families": [], "of": {}})
    v = week.collect(Sx, 7, now=NOW)
    assert "disagreements" in v["skipped"] and _sec(v, "disagreements") is None
