"""cg147 - light routes (project list / switch / create, a setting, the import poll) stay light
while a big import is queued. Each test pins one cause found on a measured run.

Deliberate breaks (applied, seen to fail, reverted):
  * `_profile_counts` back to decoding `current_documents()` -> test_project_list_does_not_read_document_text;
  * `add_imports` holding `self._lock` for the whole batch -> test_enqueue_does_not_hold_the_job_store_for_the_batch;
  * `snapshot` back to `js.all()` -> test_import_poll_reads_only_its_own_jobs.
"""
import os
import threading
import time

import pytest


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_EXTRACTION_MODE"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    import canongraph.server as S
    P.create_profile("busy", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("busy")
    S._reset_backend()
    yield S
    S._reset_backend()


def test_project_counts_match_the_old_decoded_counts(home):
    S = home
    S.ingest_document("a.md", "Brindle Analytics reported revenue of $4M.", source="a.md")
    S.ingest_document("b.md", "Corvane Holdings hired Ana Ruiz.", source="b.md")
    got = S._profile_counts("busy")
    st = S._store()
    assert got == {"entities": len(st.current_entities()),
                   "relationships": len(st.current_relationships()),
                   "documents": len(st.current_documents()) }
    assert got["documents"] == 2


def test_project_list_does_not_read_document_text(home, monkeypatch):
    S = home
    S.ingest_document("a.md", "Brindle Analytics reported revenue of $4M.", source="a.md")
    from canongraph.backends.sqlite_log_store import SqliteLogStore

    def boom(self):
        raise AssertionError("the project list decoded every document")
    monkeypatch.setattr(SqliteLogStore, "current_documents", boom)
    out = S.list_profiles()
    assert out["profiles"][0]["counts"]["documents"] == 1


def test_project_list_answers_while_the_memory_is_write_locked(home):
    """A writer holding the memory's write transaction (an import) must not delay the list."""
    S = home
    S.ingest_document("a.md", "Brindle Analytics reported revenue of $4M.", source="a.md")
    st = S._store()
    held, release = threading.Event(), threading.Event()

    def writer():
        with st.exclusive():
            held.set()
            release.wait(10)
    t = threading.Thread(target=writer, daemon=True)
    t.start()
    assert held.wait(5)
    try:
        a = time.monotonic()
        out = S.list_profiles()
        assert time.monotonic() - a < 1.5
        assert out["profiles"][0]["counts"]["documents"] == 1
    finally:
        release.set()
        t.join(5)


def test_topology_name_is_not_reparsed_every_call(home, monkeypatch):
    S = home
    S._profile_topology_name("busy")
    import canongraph.server as mod
    monkeypatch.setattr(mod, "load_topology", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("re-parsed")))
    assert S._profile_topology_name("busy")


def _store(tmp_path):
    from canongraph.extraction_jobs import JobStore
    return JobStore(str(tmp_path / "jobs.sqlite"))


def test_enqueue_does_not_hold_the_job_store_for_the_batch(tmp_path):
    js = _store(tmp_path)
    paths = [f"/x/f{i}.md" for i in range(150)]
    js.add_imports(paths)
    for r in js.imports():
        js._conn.execute("UPDATE import_item SET state='searchable', doc_id='d', size=1, mtime_ns=1 WHERE import_id=?", (r["import_id"],))
    class SlowFps(dict):
        def get(self, k, d=None):        # looked up once per path, inside the per-path lock
            time.sleep(0.02)
            return super().get(k, d)
    fps = SlowFps({p: None for p in paths})
    waits, stop = [], threading.Event()

    def poller():
        while not stop.is_set():
            a = time.monotonic()
            js.import_counts()
            waits.append(time.monotonic() - a)
            time.sleep(0.01)
    t = threading.Thread(target=poller, daemon=True)
    t.start()

    js.add_imports(paths, fingerprints=fps)   # ~3 s in all
    stop.set()
    t.join(2)
    assert len(waits) > 20
    assert max(waits) < 0.5, f"the poll waited {max(waits):.2f}s behind one enqueue"


def test_import_poll_reads_only_its_own_jobs(tmp_path):
    js = _store(tmp_path)
    for i in range(50):
        js._conn.execute("INSERT INTO extraction_job (doc_id, state, requested_at) VALUES (?,?,?)",
                         (f"d{i}", "done", "2026-01-01"))
    got = js.jobs_for(["d3", "d7", "nope", None])
    assert sorted(j["doc_id"] for j in got) == ["d3", "d7"]


def test_import_snapshot_never_calls_all(home, monkeypatch):
    S = home
    from canongraph import import_queue as Q
    js = S._job_store()
    monkeypatch.setattr(type(js), "all", lambda self: (_ for _ in ()).throw(AssertionError("read every job")))
    out = Q.snapshot(S, 0, None)
    assert "stages" in out


def test_workers_run_below_the_api_process_priority():
    from canongraph import bgworker
    src = open(bgworker.__file__).read()
    assert "os.nice(" in src and "CG_WORKER_NICE" in src


def test_library_list_reads_no_document_text(home, monkeypatch):
    S = home
    S.ingest_document("a.md", "Brindle Analytics reported revenue of $4M.", source="a.md")
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    monkeypatch.setattr(SqliteLogStore, "current_documents",
                        lambda self: (_ for _ in ()).throw(AssertionError("loaded every body")))
    out = S.documents_page(None, None, 50, None)
    rows = out.get("documents") or out.get("items") or []
    assert rows and rows[0]["byte_size"] == len("Brindle Analytics reported revenue of $4M.".encode())


def test_switching_to_the_open_project_does_not_reopen_it(home):
    S = home
    S.ingest_document("a.md", "Brindle Analytics reported revenue of $4M.", source="a.md")
    backend = S._backend()
    out = S.use_profile("busy")
    assert out["active"] == "busy" and out["counts"]["documents"] == 1
    assert S._backend() is backend, "the open project was closed and reopened"
    from canongraph import profile as P
    P.create_profile("other", topology_src="canongraph/topologies/universal.yaml")
    S.use_profile("other")
    assert S._backend() is not backend
