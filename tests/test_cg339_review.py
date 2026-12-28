"""cg339 - an independent review of cg338's "This week" read: one test per claim that was tried, failing
first for each one that broke. Invented data (plants and trees); no model, no network."""
import json
import os
from datetime import datetime, timedelta, timezone

import pytest

from canongraph import week
from tests.test_cg211_call_list import Sx  # noqa: F401
from tests.test_cg154_calls_to_sort import S  # noqa: F401
from tests.test_cg279_summaries_on import client  # noqa: F401
from tests.test_cg317_since_last import FILLER, HB, RF, call, write
from tests._calm_memory import calm_memory  # noqa: F401
from tests.test_cg338_week import NOW, _doc, _sec, _set_ts


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(week, "_saved_requests", lambda store: {"rows": [], "counts": {"outstanding": 0}})
    monkeypatch.setattr(week, "_ready_index", lambda S_: {"conflicts": []})


def _files(root):
    out = {}
    for dp, _dn, fn in os.walk(root):
        for f in fn:
            p = os.path.join(dp, f)
            try:
                st = os.stat(p)
            except OSError:
                continue
            out[p] = (st.st_size, st.st_mtime_ns)
    return out


# ── 1. read only: no file beside the project is written ─────────────────────────────────────

def test_the_read_writes_no_file_beside_the_project(Sx):
    _doc(Sx, "alder-sheet.txt", timedelta(hours=5))
    c = call(Sx, "Weekly sync", "2026-03-19", [HB, RF], FILLER)
    write(Sx, c, [("Water the ferns", HB, "00:05", None)])
    _set_ts(Sx, "json_extract(payload, '$.doc_id') = ?", (c,), NOW - timedelta(days=1))
    root = Sx._resolved().data_dir
    week.collect(Sx, 7, now=NOW)                      # a first read may warm in-memory caches only
    before = {p: v for p, v in _files(root).items() if not p.endswith(("-wal", "-shm", "-journal"))}
    v = week.read_for_ai(Sx, 7)
    week.collect(Sx, 7, now=NOW)
    after = {p: v for p, v in _files(root).items() if not p.endswith(("-wal", "-shm", "-journal"))}
    assert after == before and v["days"] == 7


# ── 2. a forgotten call leaves nothing on the week ──────────────────────────────────────────

def test_a_forgotten_calls_mark_does_not_name_it_or_link_to_it(Sx, monkeypatch):
    c = call(Sx, "Hawthorn pricing", "2026-03-18", [HB, RF], FILLER + [(RF, 20, "Fine.")])
    write(Sx, c, [("Send the hawthorn price list", HB, "00:05", None)])
    _set_ts(Sx, "json_extract(payload, '$.doc_id') = ?", (c,), NOW - timedelta(days=2))
    from canongraph.calls import followup, summary
    with monkeypatch.context() as m:
        m.setattr(followup.time, "time", lambda: NOW.timestamp() - 3600)
        followup.mark(Sx, c, summary.item_id("Send the hawthorn price list"), "done")
    assert _sec(week.collect(Sx, 7, now=NOW), "closed")          # shown while the call is there
    Sx.forget_document(c)
    v = week.collect(Sx, 7, now=NOW)
    blob = json.dumps(v)
    assert c not in blob and "hawthorn" not in blob.casefold()
    assert _sec(v, "closed") is None


# ── 3. the route: a bad or zero `days` is clamped exactly as manage clamps it ──────────────

def test_the_route_clamps_days_zero_and_negative_like_manage(Sx, client):
    Sx.ingest_document("sorrel-log.txt", "The log lists the sorrel stock.", source="sorrel-log.txt")
    assert client.get("/api/v1/week", params={"days": 0}).json()["days"] == 1
    assert json.loads(__import__("canongraph.slim", fromlist=["manage"]).manage("week", {"days": 0}))["days"] == 1
    assert client.get("/api/v1/week", params={"days": -3}).json()["days"] == 1
    assert client.get("/api/v1/week", params={"days": ""}).status_code in (200, 400)


def test_the_allow_list_entry_is_exact_and_only_get():
    root = __import__("pathlib").Path(__file__).resolve().parent.parent
    rows = [r.strip() for r in (root / "desktop" / "src-tauri" / "allowed_routes.txt").read_text().splitlines()]
    hits = [r for r in rows if "/api/v1/week" in r]
    assert hits == ["GET /api/v1/week"]


# ── 4. the window: an ISO stamp with a T is read as the log's own form ──────────────────────

def test_a_mark_stamped_with_a_t_inside_the_window_is_counted(Sx):
    from canongraph.overview import personal
    personal._write(Sx, {"action": "finding_mark", "fid": "oq-r-iso", "also": [], "state": "done", "doc_ids": []})
    st = Sx._store()
    with st._lock:
        st._conn.execute("UPDATE event_log SET ts=? WHERE json_extract(payload, '$.fid') = 'oq-r-iso'",
                         ((NOW - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),))
        st._conn.commit()
    s = _sec(week.collect(Sx, 7, now=NOW), "closed")
    assert s and s["lines"][0]["text"] == "A question was marked done."


def test_a_missing_or_malformed_timestamp_is_out_of_every_window(Sx):
    r = week._Read(Sx, NOW - timedelta(days=7), NOW)
    assert not r.inside(None) and not r.inside("") and not r.inside("garbage") and not r.inside("9999-99")
    assert not r.inside_epoch(None) and not r.inside_epoch("1") and not r.inside_epoch(True)
    assert r.inside(NOW.strftime("%Y-%m-%dT%H:%M:%SZ")) and r.inside(week._fmt(NOW - timedelta(days=7)))


def test_now_with_a_zone_is_read_as_that_moment_not_its_wall_clock():
    edt = timezone(timedelta(hours=-4))
    local = datetime(2026, 3, 20, 8, 0, 0, tzinfo=edt)            # 12:00 UTC
    assert week._utc(local) == NOW and week._utc("2026-03-20T08:00:00-04:00") == NOW


# ── 5. another project's documents and calls never appear ───────────────────────────────────

def test_another_projects_arrivals_never_appear(Sx):
    Sx.ingest_document("quince-ledger.txt", "Quince ledger for the other project.", source="quince-ledger.txt",
                       profile="tidewater")
    Sx.ingest_document("rowan-plan.txt", "Rowan plan for this project.", source="rowan-plan.txt")
    v = week.collect(Sx, 7)
    blob = json.dumps(v)
    assert "rowan-plan" in blob and "quince" not in blob.casefold() and "Tidewater" not in blob


# ── 7. the Copy text is in the order the page shows: lines, "and N more", then the note ─────

def test_the_text_puts_the_more_line_before_the_sections_note_as_the_page_does():
    v = {"from": "2026-03-13T12:00:00Z", "to": "2026-03-20T12:00:00Z", "days": 7, "skipped": [], "empty": False,
         "sections": [{"key": "closed", "title": "Closed or answered", "more": 2,
                       "lines": [{"text": "A question was marked done."},
                                 {"text": "3 requests are still outstanding.", "note": True}]}]}
    lines = week.text(v).splitlines()
    i_more = lines.index("- and 2 more")
    i_note = next(i for i, x in enumerate(lines) if "still outstanding" in x)
    assert i_more < i_note
