"""cg355 - usage numbers on the project map: when a project was last asked something (file times of its
question log, nothing opened) and how many questions crossed each link in the last 30 days (a small
app-wide counter: a pair and a day, never a question or a document name)."""
from __future__ import annotations

import json
import os
import stat
import time
from datetime import datetime, timedelta, timezone

import pytest

from canongraph import cards as C, linkuse as LU, projectmap as PM, session_log
from canongraph import profile as P

NAMES = ("Larch", "Alder", "Sorrel", "Linden")


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_SUPPORT_DIR", str(tmp_path / "support"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY", "CG_TOKENS", "CG_AUTH_TOKEN"):
        monkeypatch.delenv(v, raising=False)
    C._CACHE.clear()
    LU.reset_for_tests()
    for n in NAMES:
        P.create_profile(n, topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("Larch")
    import canongraph.server as Srv
    Srv._reset_backend()
    yield tmp_path
    Srv._reset_backend()
    C._CACHE.clear()
    LU.reset_for_tests()


def _day(now, back):
    # the same arithmetic the tests record with: whole days of seconds (a calendar-day subtraction is one
    # day off for an hour each night when a clock change lies in between)
    return datetime.fromtimestamp(now - back * 86400).date().isoformat()


# ── the counter ─────────────────────────────────────────────────────────────────────────────────

def test_a_count_is_a_pair_and_a_day_and_the_file_is_private(home):
    LU.record("Larch", "Alder")
    LU.record("Larch", "Alder")
    LU.record("Alder", "Larch")
    LU.flush()
    p = LU.path()
    assert stat.S_IMODE(p.stat().st_mode) == 0o600
    raw = p.read_text(encoding="utf-8")
    data = json.loads(raw)
    assert set(data) == {"v", "days"} and len(data["days"]) == 1
    (pairs,) = data["days"].values()
    assert pairs == {"Larch\u0000Alder": 2, "Alder\u0000Larch": 1}
    assert not list(p.parent.glob("*.tmp"))                          # written atomically, temp file gone


def test_counts_cover_30_days_and_what_is_still_in_memory(home):
    now = time.time()
    LU.record("Larch", "Alder", now=now - 40 * 86400)
    LU.record("Larch", "Alder", now=now - 5 * 86400)
    LU.flush(now)
    LU.record("Larch", "Alder", now=now)                              # not yet on disk
    n, since = LU.counts(30, now=now)
    assert n == {("Larch", "Alder"): 2} and since == _day(now, 40)


def test_days_older_than_90_are_dropped_when_the_file_is_written(home):
    now = time.time()
    LU.record("Larch", "Alder", now=now - 120 * 86400)
    LU.record("Larch", "Alder", now=now - 89 * 86400)
    LU.flush(now)
    assert list(json.loads(LU.path().read_text())["days"]) == [_day(now, 89)]


def test_nonsense_never_raises_and_is_not_counted(home):
    LU.record("", "Alder")
    LU.record("Larch", "Larch")
    LU.record("La\u0000rch", "Alder")
    LU.record(None, "Alder")                                          # type: ignore[arg-type]
    LU.flush()
    assert LU.counts()[0] == {} and not LU.path().exists()
    LU.path().parent.mkdir(parents=True)
    LU.path().write_text("{not json", encoding="utf-8")
    assert LU.counts() == ({}, None)                                  # a damaged file reads as no counts


def test_a_failed_write_keeps_the_counts_for_the_next_try(home, monkeypatch):
    LU._LAST_FLUSH[0] = time.time()                                   # not due: stays in memory
    LU.record("Larch", "Alder")
    real = LU._write
    monkeypatch.setattr(LU, "_write", lambda d: (_ for _ in ()).throw(OSError("disk full")))
    LU.flush()
    monkeypatch.setattr(LU, "_write", real)
    assert LU.counts()[0] == {("Larch", "Alder"): 1}


# ── where it is counted: a question answered with another project's passage ─────────────────────

class _S:
    def _active_name(self):
        return "Larch"

    def _embedder(self):
        return None

    def _question_vec(self, q):
        return None

    def __init__(self, got):
        self.got = got

    def _search_keyword_cross(self, q, k, names, vec=None):
        return {"passages": self.got.get(names[0], [])}


def test_notes_counts_each_project_that_actually_gave_something(home, monkeypatch):
    card = {"kind": "Internal", "summary": "A playbook."}
    monkeypatch.setattr(C, "related", lambda *a, **k: [("Alder", card, "linked"), ("Sorrel", card, "linked")])
    out = C.notes(_S({"Alder": [{"text": "Invented passage about the exit checklist.", "source": "a.md"}]}), "what is the checklist")
    assert len(out) == 2                                              # both heads are shown
    n, _ = LU.counts()
    assert n == {("Larch", "Alder"): 1, ("Larch", "Sorrel"): 1}       # the pair, once each, nothing else
    assert "checklist" not in json.dumps(LU._PENDING)                 # no question text, no passage text


def test_a_question_that_opens_nothing_counts_nothing(home, monkeypatch):
    monkeypatch.setattr(C, "related", lambda *a, **k: [])
    assert C.notes(_S({}), "anything") == []
    assert LU.counts() == ({}, None)


def test_a_counter_that_breaks_never_changes_the_answer(home, monkeypatch):
    monkeypatch.setattr(C, "related", lambda *a, **k: [("Alder", {"summary": "x"}, "linked")])
    monkeypatch.setattr(LU, "record", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    assert len(C.notes(_S({}), "q")) == 1


# ── the map read ────────────────────────────────────────────────────────────────────────────────

def test_last_used_is_the_file_time_of_the_question_log_and_opens_nothing(home, monkeypatch):
    log = os.path.join(P.profile_dir("Alder"), session_log.FILENAME)
    open(log, "wb").close()
    when = time.time() - 3 * 86400
    os.utime(log, (when, when))
    opened = []
    real_open = __import__("sqlite3").connect
    monkeypatch.setattr("sqlite3.connect", lambda *a, **k: (opened.append(a), real_open(*a, **k))[1])
    by = {r["name"]: r for r in PM.read("Larch")["projects"]}
    assert opened == []                                               # no store, no log opened
    got = datetime.fromisoformat(by["Alder"]["last_used"])
    assert got.tzinfo is not None and abs(got.timestamp() - when) < 2
    assert by["Larch"]["last_used"] is None and by["Sorrel"]["last_used"] is None


def test_a_newer_write_ahead_file_counts(home):
    base = os.path.join(P.profile_dir("Alder"), session_log.FILENAME)
    open(base, "wb").close()
    os.utime(base, (1_700_000_000, 1_700_000_000))
    open(base + "-wal", "wb").close()
    by = {r["name"]: r for r in PM.read("Larch")["projects"]}
    assert datetime.fromisoformat(by["Alder"]["last_used"]).timestamp() > 1_700_000_000 + 1000


def test_link_use_for_two_way_and_one_way_links(home):
    C.link("Larch", "Alder")                                          # two-way
    C.link_one_way("Linden", "Larch")                                 # Linden reads Larch
    LU.record("Larch", "Alder")
    LU.record("Alder", "Larch")
    LU.record("Alder", "Larch")
    LU.record("Linden", "Larch")
    LU.record("Larch", "Linden")                                      # Larch never reads Linden: not this link
    m = PM.read("Larch")
    by = {(u["a"], u["b"]): u["uses_30d"] for u in m["link_use"]}
    assert by == {("Alder", "Larch"): 3, ("Linden", "Larch"): 1}      # two-way sums both ways (a < b); one-way is reader -> source
    assert m["link_use_since"] == datetime.fromtimestamp(time.time()).date().isoformat()


def test_with_nothing_counted_the_read_says_so(home):
    C.link("Larch", "Alder")
    m = PM.read("Larch")
    assert m["link_use"] == [] and m["link_use_since"] is None


def test_the_read_writes_nothing_and_the_route_serves_the_numbers(home):
    from starlette.testclient import TestClient
    import canongraph.server as Srv
    C.link("Larch", "Alder")
    LU._LAST_FLUSH[0] = time.time()
    LU.record("Larch", "Alder")
    before = {n: C.path_for(n).read_bytes() for n in P.list_profiles() if C.path_for(n).exists()}
    c = TestClient(Srv.build_rest_app())
    r = c.get("/v1/projects/map")
    assert r.status_code == 200 and r.json()["link_use"][0]["uses_30d"] == 1 and "last_used" in r.json()["projects"][0]
    assert {n: C.path_for(n).read_bytes() for n in before} == before
    assert not LU.path().exists()                                     # the read does not flush the counter
