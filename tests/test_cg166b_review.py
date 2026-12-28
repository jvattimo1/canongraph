"""cg166b — review of cg166 (launch-time queueing). Invented data only ("Larch", "Birch").

1. Every file under the project's derived folder is walked for a removed document's words and
   name after a redaction AND after a purge (the saved last-good values of cg166 included).
2. A compute that read the log before another process's rewrite never saves its value for the
   next launch.
3. A start-up step queued before a close never opens a project when it runs."""
import os
import threading

from tests.test_cg161_briefing import S  # noqa: F401
from tests.test_cg166_startup import desk, _docid, _rewrite_elsewhere  # noqa: F401
from canongraph import derived, lastgood, startup

SAID = ("Birch Group", "birch-notes.md")


def _offenders(d):
    out = []
    for root, _dirs, files in os.walk(d):
        for name in files:
            p = os.path.join(root, name)
            try:
                with open(p, "rb") as fh:
                    blob = fh.read()
            except FileNotFoundError:
                # a writer's temporary file ("overview.json.<pid>...") renamed into place between the
                # listing and the open: it is not a saved value, and its final file is read in this walk
                # or the next (this failed one full run in six: the Overview's worker was mid-write)
                continue
            out += [(os.path.relpath(p, d), w) for w in SAID if w.encode() in blob]
    return out


def _fill(S):
    """The six persisted routes' saved values, as the desktop routes compute them."""
    from canongraph import changes
    S.ingest_document("birch-notes.md", "Birch Group has 12 employees.", source="birch-notes.md")
    for name, key, fn in (
            ("documents", "k", lambda: S.documents_page()),
            ("gaps", (), lambda: S.gaps()),
            ("contradictions", (), lambda: S.contradictions()),
            ("what-changed", ("0", 50), lambda: changes.what_changed(S, "0", None, 50, False)),
            ("what-changed-imports", 50, lambda: changes.list_imports(S, 50, False))):
        lastgood.route(S, name, key, fn, persist=True, building={})
    assert startup.join(30)
    d = derived._dir(S._store())
    assert any(p.startswith("lastgood") for p, _w in _offenders(d))   # the documents list names it
    return d


def test_a_redaction_leaves_no_saved_value_naming_the_document(desk):
    S = desk
    d = _fill(S)
    S.redact(_docid(S, "birch-notes.md"))
    assert startup.join(30)
    assert [o for o in _offenders(d) if o[0].startswith("lastgood")] == []


def test_a_purge_leaves_no_saved_value_naming_the_document(desk):
    S = desk
    d = _fill(S)
    did = _docid(S, "birch-notes.md")
    prov = next((ev["payload"] or {}).get("_prov") or {} for ev in S._store().read_events()
                if ev["kind"] == "document" and did in str(ev["payload"]))
    out = S.purge(**{k: v for k, v in prov.items()
                     if k in ("actor", "source_doc_id", "schema_version")}, confirm=True)
    assert out.get("purged_events", 0) >= 1, (prov, out)
    assert startup.join(30)
    assert [o for o in _offenders(d) if o[0].startswith("lastgood")] == []


def test_a_value_read_before_another_processes_rewrite_is_not_saved(desk):
    S = desk
    s = S._store()
    gate, started = threading.Event(), threading.Event()

    def compute():
        started.set()
        gate.wait(20)
        return {"documents": [{"source": "birch-notes.md"}]}
    body = lastgood.route(S, "birch-list", ("k",), compute, persist=True, building={})
    assert body.get("startup") == "building"
    assert started.wait(10)
    _rewrite_elsewhere(S)                 # another process redacts: its rewrite, its file sweep
    lastgood.forget_saved(s)
    gate.set()
    assert startup.join(20)
    assert not os.path.exists(lastgood._saved_path(s, "birch-list", ("k",)))


def test_a_queued_first_compute_never_opens_a_project_after_a_close(desk):
    S = desk
    gate = threading.Event()
    startup.enqueue("open_checks:birch-blocker", lambda: gate.wait(20))
    body = lastgood.route(S, "birch-late", ("k",), lambda: {"total": 1}, persist=True,
                          building={"total": 0})
    assert body.get("startup") == "building"
    for t in threading.enumerate():       # the open's own warm-up (not under review here)
        if t.name == "cg-warm":
            t.join(30)
    S._reset_backend()                    # the project is closed while its step waits
    gate.set()
    assert startup.join(20)
    assert S._BACKEND is None             # nothing opened a project behind the close


def test_queued_open_checks_never_reopen_a_closed_project(desk):
    """The start-up queue's `open_checks` step ran `_topo()` / `_job_store()` after a close: it
    reopened the project from the queue's thread, and with a close racing that reopen the thread
    deadlocked on `_BACKEND_INIT_LOCK` (seen in this review: every later `_store()` hung)."""
    S = desk
    for t in threading.enumerate():
        if t.name == "cg-warm":
            t.join(30)
    assert startup.join(20)
    gate = threading.Event()
    startup.enqueue("open_checks:birch-blocker", lambda: gate.wait(20))
    S._reset_backend()
    S._store()                            # an open: its checks wait behind the blocker
    assert any(n.startswith("open_checks:") and "blocker" not in n
               for n in list(startup._QUEUE))
    for t in threading.enumerate():
        if t.name == "cg-warm":
            t.join(30)
    S._reset_backend()                    # closed before its checks ran
    gate.set()
    assert startup.join(20)
    assert S._BACKEND is None             # the checks did not open it again


def test_read_connections_of_finished_threads_are_closed(tmp_path):
    """Every thread that reads the job store gets its own read connection; the start-up queue,
    the last-good refreshers and the briefing's list re-read each run on NEW threads, so the
    connections of finished threads must not pile up for the life of the project."""
    from canongraph.extraction_jobs import JobStore
    js = JobStore(str(tmp_path / "jobs.sqlite"))
    try:
        for _ in range(40):
            t = threading.Thread(target=js.counts)
            t.start()
            t.join()
        js.counts()
        assert len(js._read_conns) <= 2, len(js._read_conns)
    finally:
        js.close()
