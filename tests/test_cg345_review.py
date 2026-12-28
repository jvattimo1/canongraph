"""cg345 - independent review of cg343 (back-off, quiet findings entry, the desktop's Requests compute).
Invented data only (plants and trees)."""
import os
import sqlite3
import threading

import pytest

from canongraph import lastgood, requestlist as RL
from tests.test_cg167_overview import S  # noqa: F401
from tests.test_cg320_requests import HEAD, _wb
from tests.test_cg342_review import _cold, _two, _outstanding, _OLD, V1

OTHER = [["Tree", "Height"], ["Alder", "12"]]


@pytest.fixture
def clock(monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(lastgood, "_now", lambda: t[0])
    return t


def _poll(S, name, build):  # noqa: F811
    from canongraph import startup
    got = lastgood.route(S, name, None, build, persist=True, building={"rows": []})
    assert startup.join(30)
    return got


# ── 1. back-off ──────────────────────────────────────────────────────────────────────────────

def test_a_store_busy_failure_is_retried_every_few_seconds_not_after_five_minutes(S, monkeypatch, clock):  # noqa: F811
    """A store held busy (an import's last phase, another process writing outside the log) is transient: it must
    not escalate to 300 s at an unmoved log, or the page shows "building" for 5 minutes after the cause is gone."""
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    from canongraph import startup
    startup.reset()
    calls = []

    def build():
        calls.append(1)
        raise sqlite3.OperationalError("database is locked")

    _poll(S, "busy-plants", build)
    for want in range(2, 7):
        clock[0] += 5.1
        _poll(S, "busy-plants", build)
        assert len(calls) == want, (want, len(calls))


def test_a_fresh_request_bypasses_the_back_off_and_ends_it(S, monkeypatch, clock):  # noqa: F811
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    from canongraph import startup
    startup.reset()
    fail = [True]

    def build():
        if fail[0]:
            raise RuntimeError("plant")
        return {"rows": [2]}

    for _ in range(2):
        _poll(S, "fresh-plants", build)
    fail[0] = False
    assert lastgood.route(S, "fresh-plants", None, build, fresh=True) == {"rows": [2]}
    assert _poll(S, "fresh-plants", build) == {"rows": [2]}
    assert lastgood._entry(S._store(), ("fresh-plants", None)).fails == 0


def test_the_back_off_is_per_project_and_dropped_with_the_store(clock):
    class _Store:
        def __init__(self):
            self.n = 1

        def log_signature(self):
            return (self.n, self.n, 0)
    a, b = _Store(), _Store()
    ea, eb = lastgood._entry(a, ("bo", None)), lastgood._entry(b, ("bo", None))
    lastgood._failed(a, ea)
    assert lastgood.backing_off(a, ea) and not lastgood.backing_off(b, eb)
    lastgood.drop(a)
    assert not lastgood.backing_off(a, lastgood._entry(a, ("bo", None)))


def test_a_failure_then_drop_computes_on_the_next_poll(S, monkeypatch, clock):  # noqa: F811
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    from canongraph import startup
    startup.reset()
    calls = []

    def build():
        calls.append(1)
        raise RuntimeError("plant")

    _poll(S, "drop-plants", build)
    _poll(S, "drop-plants", build)
    assert len(calls) == 1
    lastgood.drop(S._store())
    _poll(S, "drop-plants", build)
    assert len(calls) == 2


# ── 2. the quiet findings entry ──────────────────────────────────────────────────────────────

def _stale_requests(S, tmp_path):  # noqa: F811
    S.ingest_file(_wb(tmp_path, V1, {"Sheet1": [HEAD] + _OLD}))
    _cold(S)
    RL.for_page_state(S)
    from canongraph import startup
    assert startup.join(30)
    return S.ingest_file(_wb(tmp_path, "Elm trees.xlsx", {"Sheet1": OTHER}))["doc_id"]


def test_the_full_list_comes_on_the_next_read_once_the_requests_view_settles(S, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    from canongraph import findings as FD, startup
    startup.reset()
    _stale_requests(S, tmp_path)
    first = FD.collect(S, quiet=True)
    assert "_findings_quiet" in S._store().__dict__
    RL.view(S, fresh=True)                                  # the view settles at the log as it is
    v, _p = RL.quiet(S)
    assert v is not None and not v.get("updating")
    again = FD.collect(S, quiet=True)
    assert again is not first and _outstanding(again) == 2
    assert S._store().__dict__.get("_findings_cache", (None, None))[1] is again


def test_forget_drops_the_quiet_findings_entry(S, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    from canongraph import findings as FD, startup
    startup.reset()
    elm = _stale_requests(S, tmp_path)
    FD.collect(S, quiet=True)
    assert "_findings_quiet" in S._store().__dict__
    S.forget_document(elm, cascade=True)
    assert "_findings_quiet" not in S._store().__dict__


# ── 3. the desktop's Requests compute ────────────────────────────────────────────────────────

def test_a_view_still_provisional_after_the_rebuild_is_never_saved(S, tmp_path, monkeypatch):  # noqa: F811
    """The weakened cg342 test holds the compute to memory; with the real `_desktop_compute`, a view that stays
    provisional (families answered from an older value while their refresh runs) must still not be saved."""
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    from canongraph import startup
    startup.reset()
    monkeypatch.setattr(RL, "_families_now", lambda st, rebuild: ({}, True))
    _two(S, tmp_path)
    store = _cold(S)
    RL.for_page_state(S)
    assert startup.join(30)
    v = RL.for_page(S)
    assert v is not None and v.get("updating")
    path = lastgood._saved_path(store, RL.NAME, None)
    assert not (path and os.path.exists(path))


def test_after_a_rewrite_the_desktop_never_builds_the_requests_view_on_the_page_read(S, tmp_path, monkeypatch):  # noqa: F811
    """A rewrite (a redaction or purge, e.g. by another process) makes the in-memory value unservable. The page's
    quiet read then fell through to `serve`, which computed on the request thread - now the fold-building compute."""
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    from canongraph import startup
    startup.reset()
    S.ingest_file(_wb(tmp_path, V1, {"Sheet1": [HEAD] + _OLD}))
    store = _cold(S)
    for _ in range(3):
        RL.for_page_state(S)
        assert startup.join(30)
    e = lastgood._reg(store).get((RL.NAME, None))
    assert e is not None and e.has
    real = store.log_signature

    def bumped():
        s = tuple(real())
        return s[:2] + (s[2] + 1,) + s[3:]
    monkeypatch.setattr(store, "log_signature", bumped)
    me = threading.current_thread()
    on_request = []
    real_compute = RL.compute
    monkeypatch.setattr(RL, "compute", lambda st, rebuild=True: on_request.append(threading.current_thread() is me)
                        or real_compute(st, rebuild))
    RL.for_page_state(S)
    assert not any(on_request), "the page read computed the Requests view itself"
    assert startup.join(30)


# ── 4. MCP-process and plain mode ────────────────────────────────────────────────────────────

def test_plain_mode_has_no_back_off_and_no_quiet_entry(S, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.delenv("CG_EXTRACTION_MODE", raising=False)
    monkeypatch.delenv("CG_DERIVED_BACKGROUND", raising=False)
    from canongraph import findings as FD
    calls = []

    def build():
        calls.append(1)
        raise RuntimeError("plant")
    for _ in range(3):
        with pytest.raises(RuntimeError):
            lastgood.route(S, "plain-plants", None, build, persist=True, building={"rows": []})
    assert len(calls) == 3
    S.ingest_file(_wb(tmp_path, V1, {"Sheet1": [HEAD] + _OLD}))
    res = FD.collect(S, quiet=True)
    assert _outstanding(res) == 2
    assert "_findings_quiet" not in S._store().__dict__ and "_findings_cache" in S._store().__dict__
