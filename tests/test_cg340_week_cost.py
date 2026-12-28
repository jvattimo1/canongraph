"""cg340 - "This week": the in-memory memo, the Mac's local dates, and a forgotten call's follow-up marks.
Invented data (plants and trees); no model, no network."""
import json
import os
from datetime import datetime, timedelta, timezone

import pytest

from canongraph import week
from tests.test_cg211_call_list import Sx  # noqa: F401
from tests.test_cg154_calls_to_sort import S  # noqa: F401
from tests.test_cg317_since_last import FILLER, HB, RF, call, write
from tests._calm_memory import calm_memory  # noqa: F401


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(week, "_saved_requests", lambda store: {"rows": [], "counts": {"outstanding": 0}})
    monkeypatch.setattr(week, "_ready_index", lambda S_: {"conflicts": []})
    week.clear_cache()
    yield
    week.clear_cache()


@pytest.fixture
def computes(monkeypatch):
    box = {"n": 0}
    real = week._compute

    def spy(*a, **k):
        box["n"] += 1
        return real(*a, **k)

    monkeypatch.setattr(week, "_compute", spy)
    return box


def _queries(Sx, monkeypatch):
    st = Sx._store()
    box = {"n": 0}
    real = st.query

    def spy(*a, **k):
        box["n"] += 1
        return real(*a, **k)

    monkeypatch.setattr(st, "query", spy)
    return box


def _a_call(Sx, title, date, task):
    c = call(Sx, title, date, [HB, RF], FILLER + [(RF, 20, "Fine.")])
    write(Sx, c, [(task, HB, "00:05", None)])
    return c


# ── 1. the memo ──────────────────────────────────────────────────────────────────────────────

def test_a_second_read_with_nothing_changed_queries_nothing_and_is_equal(Sx, monkeypatch, computes):
    Sx.ingest_document("alder-list.txt", "The alder list.", source="alder-list.txt")
    a = week.collect(Sx, 7)
    assert a["sections"] and computes["n"] == 1
    q = _queries(Sx, monkeypatch)
    b = week.collect(Sx, 7)
    assert q["n"] == 0 and computes["n"] == 1
    assert b == a


def test_a_caller_changing_its_copy_does_not_change_the_memo(Sx, computes):
    Sx.ingest_document("alder-list.txt", "The alder list.", source="alder-list.txt")
    a = week.collect(Sx, 7)
    a["sections"].clear()
    a["text"] = "x"
    assert week.collect(Sx, 7)["sections"]


def test_a_new_event_gives_a_fresh_compute(Sx, computes):
    Sx.ingest_document("alder-list.txt", "The alder list.", source="alder-list.txt")
    week.collect(Sx, 7)
    Sx.ingest_document("birch-list.txt", "The birch list.", source="birch-list.txt")
    v = week.collect(Sx, 7)
    assert computes["n"] == 2
    assert len(week.collect(Sx, 7)["sections"][0]["lines"]) == len(v["sections"][0]["lines"]) == 2
    assert computes["n"] == 2


def test_a_changed_follow_up_marks_file_gives_a_fresh_compute(Sx, computes):
    from canongraph.calls import followup, summary
    c = _a_call(Sx, "Hawthorn pricing", "2026-03-18", "Send the hawthorn price list")
    week.collect(Sx, 7)
    week.collect(Sx, 7)
    assert computes["n"] == 1
    followup.mark(Sx, c, summary.item_id("Send the hawthorn price list"), "done")
    v = week.collect(Sx, 7)
    assert computes["n"] == 2
    assert any(s["key"] == "closed" for s in v["sections"])


def test_a_changed_titles_file_gives_a_fresh_compute(Sx, computes):
    from canongraph.calls import calllist
    _a_call(Sx, "Hawthorn pricing", "2026-03-18", "Send the hawthorn price list")
    week.collect(Sx, 7)
    p = calllist._titles_path(Sx._resolved().data_dir)
    p.write_text(json.dumps({"someone-else": "A title"}), encoding="utf-8")
    week.collect(Sx, 7)
    assert computes["n"] == 2


def test_a_different_days_gives_a_fresh_compute_and_both_are_kept(Sx, computes):
    Sx.ingest_document("alder-list.txt", "The alder list.", source="alder-list.txt")
    week.collect(Sx, 7)
    week.collect(Sx, 3)
    assert computes["n"] == 2
    week.collect(Sx, 7)
    week.collect(Sx, 3)
    assert computes["n"] == 2


def test_a_new_local_day_gives_a_fresh_compute(Sx, computes, monkeypatch):
    Sx.ingest_document("alder-list.txt", "The alder list.", source="alder-list.txt")
    day = {"d": "2026-03-20"}
    monkeypatch.setattr(week, "_local_day", lambda d: day["d"])
    week.collect(Sx, 7)
    week.collect(Sx, 7)
    assert computes["n"] == 1
    day["d"] = "2026-03-21"
    week.collect(Sx, 7)
    assert computes["n"] == 2


def test_an_explicit_now_bypasses_the_memo(Sx, computes):
    now = datetime(2026, 3, 20, 12, 0, 0, tzinfo=timezone.utc)
    week.collect(Sx, 7, now=now)
    week.collect(Sx, 7, now=now)
    assert computes["n"] == 2
    assert not week._CACHE


def test_only_a_few_views_are_kept(Sx, computes):
    for d in range(1, 12):
        week.collect(Sx, d)
    assert len(week._CACHE) == week.CACHE_MAX


def test_each_calls_summary_and_the_titles_file_are_read_once_in_one_compute(Sx, monkeypatch):
    from canongraph.calls import calllist, summary
    _a_call(Sx, "Hawthorn pricing", "2026-03-18", "Send the hawthorn price list")
    seen = {"summary": 0, "titles": 0}
    rs, rt = summary.stored, calllist.titles_of
    monkeypatch.setattr(summary, "stored", lambda *a, **k: (seen.__setitem__("summary", seen["summary"] + 1), rs(*a, **k))[1])
    monkeypatch.setattr(calllist, "titles_of", lambda *a, **k: (seen.__setitem__("titles", seen["titles"] + 1), rt(*a, **k))[1])
    v = week.collect(Sx, 7, now=datetime.now(timezone.utc))
    assert any(s["key"] == "calls" for s in v["sections"])
    assert seen["summary"] == 1 and seen["titles"] == 1


# ── 2. the Mac's dates ───────────────────────────────────────────────────────────────────────

def test_the_header_and_text_show_local_dates_not_utc(Sx, monkeypatch):
    monkeypatch.setattr(week, "_local_tz", lambda: timezone(timedelta(hours=-5)))
    now = datetime(2026, 3, 20, 2, 0, 0, tzinfo=timezone.utc)            # 9 pm on the 19th, UTC-5
    Sx.ingest_document("alder-list.txt", "The alder list.", source="alder-list.txt")
    v = week.collect(Sx, 7, now=now)
    assert v["to"].startswith("2026-03-20") and v["from"].startswith("2026-03-13")     # the window stays UTC
    assert (v["from_day"], v["to_day"]) == ("2026-03-12", "2026-03-19")
    assert week.text(v).splitlines()[0] == "This week: 2026-03-12 to 2026-03-19"


def test_the_text_of_an_older_view_without_local_days_uses_the_stamps():
    v = {"from": "2026-03-13T02:00:00Z", "to": "2026-03-20T02:00:00Z", "days": 7, "empty": True, "sections": [], "skipped": []}
    assert week.text(v).splitlines()[0] == "This week: 2026-03-13 to 2026-03-20"


# ── 3. forget removes the call's follow-up marks ─────────────────────────────────────────────

def test_forgetting_a_call_removes_its_marks_and_keeps_the_others(Sx):
    from canongraph.calls import followup, summary
    a = _a_call(Sx, "Hawthorn pricing", "2026-03-18", "Send the hawthorn price list")
    b = _a_call(Sx, "Sorrel planting", "2026-03-19", "Order the sorrel seed")
    followup.mark(Sx, a, summary.item_id("Send the hawthorn price list"), "done")
    followup.mark(Sx, b, summary.item_id("Order the sorrel seed"), "dropped")
    Sx.forget_document(a)
    marks = followup.read_marks(Sx)
    assert a not in marks and b in marks
    raw = (Sx._resolved().data_dir and open(followup._marks_path(followup._dir(Sx))).read())
    assert a not in raw and "hawthorn" not in raw.casefold()
    assert marks[b][summary.item_id("Order the sorrel seed")]["status"] == "dropped"


def test_a_failed_rewrite_does_not_stop_the_forget_or_leave_a_half_file(Sx, monkeypatch):
    from canongraph.calls import followup, summary
    a = _a_call(Sx, "Hawthorn pricing", "2026-03-18", "Send the hawthorn price list")
    followup.mark(Sx, a, summary.item_id("Send the hawthorn price list"), "done")
    path = followup._marks_path(followup._dir(Sx))
    before = path.read_text(encoding="utf-8")

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    Sx.forget_document(a)                                     # does not raise
    monkeypatch.undo()
    assert path.read_text(encoding="utf-8") == before         # the old file, whole
    assert not [f for f in os.listdir(path.parent) if f.startswith(".marks-")]
    assert Sx._store().query("SELECT 1 FROM document WHERE doc_id = ?", (a,)) == []
