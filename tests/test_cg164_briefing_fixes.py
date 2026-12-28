"""cg164 — the working line counts files, not worker tasks or the same file twice. Invented
names only ("Larch Holdings")."""
from canongraph.briefing import build as B
from tests.test_cg162_judge import S  # noqa: F401


def test_coverage_counts_document_jobs_once_and_never_worker_tasks(S):
    S.ingest_document("a.md", "Larch Holdings has 214 employees.", source="a.md")
    js = S._job_store()
    js.enqueue("a.md", None)                      # its extraction job is queued: being read
    js.add_task("derive", {"name": "conflicts_index"})     # a worker task, not a file
    js.add_imports(["a.md"])                      # the import of that same file, still "reading"
    js.claim_import("test")
    cov, working = B.coverage(S, 1)
    assert cov == {"read": 0, "total": 1} and working == {"read": 0, "total": 1}   # one file
    js.add_imports(["b.md"])                      # a file not read yet: waiting
    cov, _ = B.coverage(S, 1)
    assert cov == {"read": 0, "total": 2}


def test_the_briefing_read_does_not_wait_on_the_job_store_lock(S):  # noqa: F811
    """cg164b: GET /v1/briefing took 11 s once, live, behind the job store's lock (the import
    screen's poll holds it while it decodes every job). The read gives the last counts instead."""
    import threading
    import time
    from canongraph.briefing import view as V
    from tests.test_cg162_judge import _docs
    _docs(S)
    V.build_now(S)
    first = V.read(S)                             # reads the counts once: the last known
    js = S._job_store()
    held, release = threading.Event(), threading.Event()

    def holder():
        with js._lock:
            held.set()
            release.wait(30)
    t = threading.Thread(target=holder, daemon=True)
    t.start()
    held.wait(5)
    try:
        t0 = time.monotonic()
        body = V.read(S)
        took = time.monotonic() - t0
    finally:
        release.set()
        t.join(5)
    assert took < 3, took
    assert body["header"]["coverage"] == first["header"]["coverage"]


def test_coverage_says_how_many_files_were_read_only_in_part(S):  # noqa: F811
    """cg165 closes a file that kept stopping the reader as "read in part". The briefing counts it
    as read but must say so, never claim it rests on all of it."""
    from canongraph import extraction_jobs as XJ
    S.ingest_document("a.md", "Larch Holdings has 214 employees.", source="a.md")
    S.ingest_document("b.md", "Alder Works has 90 employees.", source="b.md")
    js = S._job_store()
    for d in ("a.md", "b.md"):
        js.enqueue(d, None)
        js.claim(d, None, "test")
    js.finish("a.md", None, XJ.DONE, report={"ran": True})
    js.finish("b.md", None, XJ.DONE, report={"ran": True, "read_in_part": {"read": 3, "of": 9}})
    cov, working = B.coverage(S, 2)
    assert cov == {"read": 2, "total": 2, "partial": 1} and working is None
    js.enqueue("b.md", None)                                      # "Read it again"
    js.claim("b.md", None, "test")
    assert B.coverage(S, 2)[0] == {"read": 1, "total": 2}         # being read: not "in part"
    js.finish("b.md", None, XJ.DONE, report={"ran": True})        # read in full this time
    cov, _ = B.coverage(S, 2)
    assert cov == {"read": 2, "total": 2}


def test_only_the_desktop_engine_asks_a_worker_for_a_rebuild(S, monkeypatch):  # noqa: F811
    """A redaction, or a first Briefing read, in a process that is not the desktop engine (an AI
    app's own MCP server, the CLI) must not add a worker task or start a worker process."""
    from canongraph import bgworker, derived
    started = []
    monkeypatch.setattr(bgworker, "ensure", lambda *a, **k: started.append(a) or None)
    S.ingest_document("a.md", "Larch Holdings has 214 employees.", source="a.md")
    js = S._job_store()
    monkeypatch.delenv("CG_EXTRACTION_MODE", raising=False)
    derived.request(S, "conflicts_index")
    derived.request(S, "conflicts_index", force=True)
    assert started == [] and not js.task_pending("derive", {"name": "conflicts_index"})
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")          # the desktop engine
    derived.request(S, "conflicts_index", force=True)
    assert len(started) == 1 and js.task_pending("derive", {"name": "conflicts_index"})


def test_the_judge_makes_no_call_by_default_and_the_page_gets_no_progress_line(S, monkeypatch):  # noqa: F811
    """1 Dec 2026: calls on number-matching candidates are off unless switched on. What was already
    judged stays applied; nothing claims to be 'checking'."""
    from canongraph.briefing import judge as J, view as V
    from tests.test_cg162_judge import _docs, _on
    monkeypatch.delenv("CG_JUDGE_DAILY_CALLS", raising=False)
    assert J.daily_calls() == 0 and not J.calls_on()
    _on(S)                                         # Reading is switched on for the project
    _docs(S)
    calls = []
    v = V.build_now(S)
    rep = J.run(S, v or {"state": "ready"}, caller=lambda *a, **k: calls.append(a), background_ok=True)
    assert rep.get("calls") == 0 and calls == []     # cg168: no Reading finding waits, so no call
    monkeypatch.setenv("CG_JUDGE_READING_CALLS", "0")
    rep = J.run(S, v or {"state": "ready"}, caller=lambda *a, **k: calls.append(a), background_ok=True)
    assert rep == {"ran": False, "reason": "calls off", "calls": 0} and calls == []
    monkeypatch.delenv("CG_JUDGE_READING_CALLS")
    body = V.read(S)
    assert "judge" not in body["header"]
    monkeypatch.setenv("CG_JUDGE_DAILY_CALLS", "90")
    assert J.calls_on()
