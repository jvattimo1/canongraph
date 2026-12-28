"""cg165b - review fixes on cg165 (invented data only).

1. A clean stop (the app quitting, a health-panel restart, the parent gone) hands the running job
   back WITHOUT counting the start, so ordinary quits never walk a healthy large document down the
   give-up ladder to "read in part". A start that ends otherwise (SIGKILL, crash) still counts.
2. `/v1/graph2`: right after the person's own write in this process, the decisions-at-risk count
   is exact even while the first count after a start is still being made (cg159 `own_exact`); the
   saved count from before the write is not served.
"""
from __future__ import annotations

import threading
import time

import pytest

from canongraph import extraction_jobs as XJ


def _store(tmp_path):
    return XJ.JobStore(str(tmp_path / "extraction_jobs.sqlite"))


def test_a_clean_hand_back_does_not_count_the_start(tmp_path):
    js = _store(tmp_path)
    owner = XJ.owner_id()
    js.enqueue("big-report.pdf", "v1")
    for _ in range(5):                      # five ordinary quits mid-document
        assert js.claim("big-report.pdf", "v1", owner)
        assert js.hand_back(owner) == 1
        assert js.get("big-report.pdf")["state"] == XJ.QUEUED
    assert js.claim("big-report.pdf", "v1", owner)
    assert js.get("big-report.pdf")["starts"] == 1     # still a first start: read normally
    js.close()


def test_a_start_that_ends_without_a_hand_back_still_counts(tmp_path):
    js = _store(tmp_path)
    js.enqueue("big-report.pdf", "v1")
    assert js.claim("big-report.pdf", "v1", "nohost-cg165b:1")   # a dead owner on this host?
    # simulate the OS killing the worker: the row stays running under a dead pid on THIS host
    import socket
    js._exec("UPDATE extraction_job SET owner=? WHERE doc_id='big-report.pdf'",
             (f"{socket.gethostname()}:999999",))
    js.recover()
    assert js.claim("big-report.pdf", "v1", XJ.owner_id())
    assert js.get("big-report.pdf")["starts"] == 2
    js.close()


def test_hand_back_touches_only_this_owners_running_rows(tmp_path):
    js = _store(tmp_path)
    js.enqueue("a.pdf", "v1")
    js.enqueue("b.pdf", "v1")
    assert js.claim("a.pdf", "v1", "host:1")
    assert js.claim("b.pdf", "v1", "host:2")
    assert js.hand_back("host:1") == 1
    assert js.get("a.pdf")["state"] == XJ.QUEUED and js.get("a.pdf")["starts"] == 0
    assert js.get("b.pdf")["state"] == XJ.RUNNING and js.get("b.pdf")["starts"] == 1
    js.close()


@pytest.mark.parametrize("why,handed", [("stop_message", True), ("api_process_gone", True),
                                        ("parent_gone", True), ("error_MemoryError", False)])
def test_the_worker_hands_back_on_every_clean_way_out(tmp_path, monkeypatch, why, handed):
    from canongraph import bgworker as B
    js = _store(tmp_path)
    owner = XJ.owner_id()
    js.enqueue("big-report.pdf", "v1")
    assert js.claim("big-report.pdf", "v1", owner)

    class _Exit(Exception):
        pass

    def fake_exit(code):
        raise _Exit(code)
    monkeypatch.setattr(B.os, "_exit", fake_exit)
    monkeypatch.setattr(B, "_bye", lambda why: None)
    monkeypatch.setattr(B, "_HAND_BACK", [js, owner])
    try:
        with pytest.raises(_Exit):
            B._exit_now(why)
    finally:
        B._STOP.clear()
        B._WAKE.clear()
    row = js.get("big-report.pdf")
    assert (row["state"] == XJ.QUEUED) is handed
    assert row["starts"] == (0 if handed else 1)
    js.close()


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    from canongraph import server as S
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_AUTO_ACCEPT_MIN", "CG_AUTH_TOKEN", "CG_TOKENS", "CG_EXTRACT_CACHE"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    from canongraph import profile as P
    P.create_profile("xj165b", topology_src="topologies/tech-diligence.yaml")
    P.set_active_profile("xj165b")
    S._reset_backend()
    yield S
    S._reset_backend()


def test_own_write_during_the_first_count_gets_an_exact_count(mem, monkeypatch):
    from canongraph import derived, graph2 as G, lastgood
    mem.ingest_document("a.md", "Harbor Analytics is a company.", source="a.md")
    s = mem._store()
    monkeypatch.setattr(derived, "stale_reads_ok", lambda: True)
    gate = threading.Event()
    values = iter([7, 8, 8, 8])

    def slow(S):
        gate.wait(20)
        return next(values)
    monkeypatch.setattr(G, "_decisions_at_risk", slow)
    # an earlier session saved 7
    assert G.decisions_at_risk(mem, allow_building=True) is None
    gate.set()
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and G.decisions_at_risk(mem, allow_building=True) is None:
        time.sleep(0.05)
    assert derived.load_any(s, G.DAR_NAME)[1]["n"] == 7
    # a restart (nothing counted in this process yet), then the person's own write here
    lastgood.drop(s)
    gate.clear()
    assert G.decisions_at_risk(mem, allow_building=True) == 7    # the saved count, at once
    mem.ingest_document("b.md", "Bluefin Labs is a supplier.", source="b.md")
    got = []
    t = threading.Thread(target=lambda: got.append(G.decisions_at_risk(mem, allow_building=True)))
    t.start()
    time.sleep(0.3)
    gate.set()
    t.join(20)
    assert got == [8]          # exact, not the saved 7 from before the write


def test_a_write_before_the_behind_count_starts_is_not_hidden(mem, monkeypatch):
    """cg223: the first count runs on a background thread, and its start used to re-mark "taken
    now" (`derived.mark` in `lastgood._run`). A write that fell between the request that started it
    and the thread's first instruction was thereby taken for "nothing written since", and the next
    request served the saved count from before the write (7, not 8). Forced here: the background
    thread is held back until after the write."""
    from canongraph import derived, graph2 as G, lastgood
    mem.ingest_document("a.md", "Harbor Analytics is a company.", source="a.md")
    s = mem._store()
    monkeypatch.setattr(derived, "stale_reads_ok", lambda: True)
    gate = threading.Event()
    values = iter([7, 8, 8, 8])

    def slow(S):
        gate.wait(20)
        return next(values)
    monkeypatch.setattr(G, "_decisions_at_risk", slow)
    assert G.decisions_at_risk(mem, allow_building=True) is None
    gate.set()
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and G.decisions_at_risk(mem, allow_building=True) is None:
        time.sleep(0.05)
    assert derived.load_any(s, G.DAR_NAME)[1]["n"] == 7
    lastgood.drop(s)                                   # a restart: nothing counted here yet
    gate.clear()
    held = []
    monkeypatch.setattr(lastgood, "refresh_behind", lambda st, name, refresh, still: held.append(refresh))
    assert G.decisions_at_risk(mem, allow_building=True) == 7     # the saved count, at once
    assert len(held) == 1                              # its background count has not started
    mem.ingest_document("b.md", "Bluefin Labs is a supplier.", source="b.md")
    bg = threading.Thread(target=held[0])              # the background count starts only now,
    bg.start()                                         # after the write, and marks "taken now"
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and not lastgood._entry(s, (G.DAR_NAME, tuple())).running:
        time.sleep(0.01)
    got = []
    t = threading.Thread(target=lambda: got.append(G.decisions_at_risk(mem, allow_building=True)))
    t.start()
    t.join(0.5)
    gate.set()
    t.join(20)
    bg.join(20)
    assert got == [8]          # exact, not the saved 7 from before the write


def test_read_again_route_requeues_a_file_read_in_part_as_a_first_start(mem, monkeypatch):
    from starlette.testclient import TestClient
    monkeypatch.setenv("CG_SPOTTER", "on")
    monkeypatch.setenv("CG_EXTRACTION_MODE", "worker")
    monkeypatch.setattr(mem, "_process_mode", lambda: False)
    mem.ingest_document("big-report.md", "Harbor Analytics reported a figure.", source="big-report.md")
    js = mem._job_store()
    ver = mem._current_version_id("big-report.md")
    js.enqueue("big-report.md", ver)
    js._exec("UPDATE extraction_job SET state='done', starts=4, reason='Read in part: 3 of 9 "
             "sections.' WHERE doc_id='big-report.md'")
    rest = TestClient(mem.build_rest_app())
    r = rest.post("/v1/documents/read_again", json={"doc_id": "big-report.md"})
    assert r.status_code == 200, r.text
    assert r.json()["extraction"]["status"] == "queued"
    row = js.get("big-report.md")
    assert row["state"] == XJ.QUEUED and row["starts"] == 0 and row["reason"] is None
    assert rest.post("/v1/documents/read_again", json={"doc_id": "nope.md"}).status_code == 404


def test_the_documents_list_says_read_in_part():
    from canongraph import server as S
    import json as _json
    assert S._read_in_part_of(None) is None
    assert S._read_in_part_of({"state": "done", "reason": None}) is None
    job = {"state": "done", "reason": S.read_in_part_note({"read": 3, "of": 9, "starts": 3}),
           "report": _json.dumps({"read_in_part": {"read": 3, "of": 9, "starts": 3}})}
    assert S._read_in_part_of(job) == {"read": 3, "of": 9}
    closed = {"state": "done", "reason": "Not read: this file stopped the background reader 6 "
              "times, so CanonGraph stopped trying.", "report": {"read_in_part": {"read": 0}}}
    assert S._read_in_part_of(closed) == {"read": 0, "of": 0}
