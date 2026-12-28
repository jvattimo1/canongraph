"""cg343 - the three leftovers of review cg342 (O1, O2, O3). Invented data only (plants and trees)."""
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


# ── O2: a queued compute that keeps raising is retried on a back-off, not on every poll ──────────

def test_a_compute_that_keeps_raising_is_retried_on_a_back_off(S, monkeypatch, clock):  # noqa: F811
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    from canongraph import startup
    startup.reset()
    calls = []
    fail = [True]

    def build():
        calls.append(1)
        if fail[0]:
            raise RuntimeError("plant")
        return {"rows": [1]}

    def poll():
        got = lastgood.route(S, "bo-plants", None, build, persist=True, building={"rows": []})
        assert startup.join(30)
        return got

    first = poll()
    assert first.get("startup") == "building" and len(calls) == 1      # nothing raises to the page
    for _ in range(6):                                                  # a page polling every 3 s
        assert poll().get("startup") == "building"
    assert len(calls) == 1
    for waited, want in ((5.1, 2), (14, 2), (1.1, 3), (59, 3), (1.1, 4), (299, 4), (1.1, 5), (299, 5)):
        clock[0] += waited
        poll()
        assert len(calls) == want, (waited, want, len(calls))
    clock[0] += 301
    fail[0] = False
    poll()
    got = lastgood.route(S, "bo-plants", None, build, persist=True, building={"rows": []})
    assert got == {"rows": [1]}                                         # a success ends the back-off
    e = lastgood._entry(S._store(), ("bo-plants", None))
    assert e.fails == 0


def test_a_change_of_the_log_ends_the_back_off(S, tmp_path, monkeypatch, clock):  # noqa: F811
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    from canongraph import startup
    startup.reset()
    calls = []

    def build():
        calls.append(1)
        raise RuntimeError("plant")

    for _ in range(3):
        lastgood.route(S, "bo-trees", None, build, persist=True, building={"rows": []})
        assert startup.join(30)
    assert len(calls) == 1
    S.ingest_file(_wb(tmp_path, "Elm trees.xlsx", {"Sheet1": OTHER}))
    lastgood.route(S, "bo-trees", None, build, persist=True, building={"rows": []})
    assert startup.join(30)
    assert len(calls) == 2


# ── O1: the Overview's quiet findings, while the Requests view is stale, are computed once ────────

def test_ten_quiet_findings_reads_compute_once_and_the_exact_read_computes_its_own(S, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    from canongraph import findings as FD, startup
    startup.reset()
    S.ingest_file(_wb(tmp_path, V1, {"Sheet1": [HEAD] + _OLD}))
    _cold(S)
    RL.for_page_state(S)
    assert startup.join(30)
    S.ingest_file(_wb(tmp_path, "Elm trees.xlsx", {"Sheet1": OTHER}))   # the log moves: the view is now stale
    # cg349: nothing behind may read the Findings between here and the spy. The queued work of the ingest (the
    # Overview's decoration reads `collect(quiet=True)`) is let finish, then what it kept is dropped, so the first
    # quiet read below is the first one and is not a hit on an entry made before the spy went in.
    assert startup.join(30)
    S._store().__dict__.pop("_findings_quiet", None)
    S._store().__dict__.pop("_findings_cache", None)
    seen = []
    real = FD._approvals
    monkeypatch.setattr(FD, "_approvals", lambda S_: seen.append(1) or real(S_))
    v, _p = RL.quiet(S)
    assert v is not None and v.get("updating")
    first = FD.collect(S, quiet=True)
    for _ in range(9):
        assert FD.collect(S, quiet=True) is first
    assert len(seen) == 1
    assert "_findings_cache" not in S._store().__dict__                  # the exact callers never get it
    exact = FD.collect(S)
    assert len(seen) == 2 and _outstanding(exact) == 2


# ── O3: the desktop's Requests tab settles with no other screen opened ────────────────────────────

def test_a_cold_desktop_with_one_request_list_settles_with_no_other_screen(S, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    from canongraph import startup
    startup.reset()
    S.ingest_file(_wb(tmp_path, V1, {"Sheet1": [HEAD] + _OLD}))
    store = _cold(S)
    assert getattr(store, "_docdates_cache", None) is None and getattr(store, "_families_cache", None) is None
    seen = []
    for n in range(1, 5):
        seen.append(RL.for_page_state(S))
        assert startup.join(30)
        v = RL.for_page(S)
        if v is not None and not v.get("updating"):
            break
    assert v is not None and not v.get("updating") and n <= 3
    assert [x["name"] for x in v["lists"]] == [V1] and v["counts"]["outstanding"] == 2
