"""cg236 — a value computed for "the active project now" never lands in engine-wide state after a
reset or a switch that ran while it was being computed.

cg234 stopped ONE thread (a pinned Overview worker) from resolving the profile. The class is wider:
every lazily filled global (`_RESOLVED`, `_TOPO`, `_PROJ`, `_EMBED`, `_CACHE`, a `_JOB_STORES`
entry, a schema adoption's `_BACKEND`) was computed outside any lock and then stored
unconditionally, by any thread: a background thread that is not pinned (a warm-up, the view-base
refresh's own `_resolved()`, reading, the conflicts rebuild...), a pinned worker, or a request
thread. Each test below forces the order with a barrier INSIDE the fill: the fill reads project A,
the person switches to B through the page's own route, the fill finishes, and then the person drops
a file, adds a note and corrects a fact through the routes the page calls. Everything must land in
B, and A's files must not change. `_reset_backend` and `_seed_process_target` now move a
generation; a fill stores only if the generation it read before computing is still current.
"""
import os
import sqlite3
import threading
import time

import pytest
from starlette.testclient import TestClient

TOKEN = "cg236-token"
BG = "cg236-background"          # the name of the thread whose fill is held at the barrier


@pytest.fixture()
def api(tmp_path, monkeypatch):
    docs = tmp_path / "docs"
    docs.mkdir()
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(docs))
    monkeypatch.setenv("CG_SPOTTER", "off")
    monkeypatch.setenv("CG_AUTH_TOKEN", TOKEN)
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_EXTRACTION_MODE"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("Larch")
    P.create_profile("Alder")
    P.set_active_profile("Larch")
    S._reset_backend()
    client = TestClient(S.build_http_app())
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    yield client, S, docs
    S._reset_backend()


class Gate:
    """Holds the fill on the `BG` thread after it computed, until the switch is done."""

    def __init__(self, any_thread=False):
        self.reached = threading.Event()
        self.go = threading.Event()
        self.any_thread = any_thread        # a request runs on the server's worker threads
        self._once = threading.Lock()

    def hold(self):
        me = threading.current_thread()
        mine = me.name == BG or (self.any_thread and me is not threading.main_thread())
        if mine and not self.reached.is_set() and self._once.acquire(blocking=False):
            self.reached.set()
            assert self.go.wait(30), "the test never released the fill"


def _run_bg(fn):
    out = {}

    def run():
        try:
            out["value"] = fn()
        except Exception as e:  # noqa: BLE001
            out["error"] = e
    t = threading.Thread(target=run, name=BG, daemon=True)
    t.start()
    return t, out


def _data_dir(name):
    from canongraph.profile import resolve_read_profile
    return resolve_read_profile(name).data_dir


def _fingerprint(name):
    """What A's files hold: the log's rows and the embedding cache's rows."""
    d = _data_dir(name)
    out = {}
    for f, tables in (("log.sqlite", ("event_log", "document", "entity")),
                      ("embed_cache.sqlite", None)):
        p = os.path.join(d, f)
        if not os.path.exists(p):
            out[f] = None
            continue
        con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        try:
            names = tables or [r[0] for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")]
            out[f] = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in names}
        finally:
            con.close()
    return out


def _switch(client, name):
    r = client.post("/api/v1/use_profile", json={"name": name})
    assert r.status_code == 200, r.text


def _drain(S, timeout=60.0):
    from canongraph import import_queue as Q
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        pending = 0
        for m in ("Larch", "Alder"):
            with S._bind_profile(m):
                pending += S._job_store().imports_pending()
        if not pending and not Q.readers_alive():
            return
        time.sleep(0.05)
    raise AssertionError("the import queues never drained")


def _the_person_works_in_alder(client, S, docs):
    """Drop a file, add a note, correct a fact: the page's own routes, with B on screen."""
    f = docs / "lease.md"
    f.write_text("# Lease\nThe Graz lease of Birchwood Ltd was approved in May.\n")
    r = client.post("/api/v1/imports", json={"paths": [str(f)], "memory": "Alder"})
    assert r.status_code == 200, r.text
    _drain(S)
    r = client.post("/api/v1/ingest_document",
                    json={"doc_id": "note-1", "text": "Note: Birchwood Ltd moved to Linz."})
    assert r.status_code == 200, r.text
    r = client.post("/api/v1/ingest", json={"events": [
        {"kind": "entity", "entity_type": "organization", "entity_key": "Birchwood Ltd",
         "payload": {"properties": {"name": "Birchwood Ltd", "city": "Linz"}}}]})
    assert r.status_code == 200, r.text


def _assert_everything_landed_in_alder(S, larch_before):
    alder = S._profile_counts("Alder")
    assert alder["documents"] == 2, alder                   # the dropped file and the note
    assert alder["entities"] >= 1, alder                    # the correction, projected in B
    assert S._profile_counts("Larch")["documents"] == 0
    assert _fingerprint("Larch") == larch_before, "project A's files changed after the switch"
    assert S._resolved().name == "Alder"
    alder_dir = os.path.realpath(_data_dir("Alder"))
    c = S._embed_cache()
    assert c is None or os.path.realpath(os.path.dirname(c.path)) == alder_dir
    assert S._projector().store is S._store()


# ── 1. an UNPINNED background thread resolving the profile ────────────────────────────────────

def test_an_unpinned_thread_resolving_across_a_switch_cannot_send_the_next_writes_to_A(api, monkeypatch):
    client, S, docs = api
    from canongraph import profile as P
    S._store()                                              # A is open
    S._reset_backend()                                      # any reset: the resolution is empty
    gate = Gate()
    real = P.resolve_profile

    def resolve(explicit=None, **kw):
        out = real(explicit=explicit, **kw)                 # read the pointer: Larch
        if explicit is None:
            gate.hold()
        return out
    monkeypatch.setattr(P, "resolve_profile", resolve)
    t, out = _run_bg(lambda: S._resolved().name)            # a warm-up, a reading pass, a refresh
    assert gate.reached.wait(10)
    _switch(client, "Alder")                                # the person switches meanwhile
    gate.go.set()
    t.join(10)
    assert not t.is_alive() and "error" not in out, out
    assert out["value"] == "Alder"                          # recomputed after the reset
    larch_before = _fingerprint("Larch")
    _the_person_works_in_alder(client, S, docs)
    _assert_everything_landed_in_alder(S, larch_before)


# ── 2. a PINNED worker filling the embedding cache / the projector ────────────────────────────

def _pinned(S, store, fn):
    def run():
        with S._pin_thread(store):
            return fn()
    return run


def test_a_pinned_worker_opening_the_embedding_cache_across_a_switch_stores_nothing(api, monkeypatch):
    client, S, docs = api
    import canongraph.embed_cache as EC
    s_larch = S._store()
    S._CACHE.close() if S._CACHE is not None else None
    S._CACHE = None                                         # the cache is not open yet
    gate = Gate()

    class Held(EC.EmbedCache):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)                      # opened at A's data_dir
            gate.hold()
    monkeypatch.setattr(EC, "EmbedCache", Held)
    t, out = _run_bg(_pinned(S, s_larch, S._embed_cache))
    assert gate.reached.wait(10)
    _switch(client, "Alder")
    gate.go.set()
    t.join(10)
    assert not t.is_alive()
    larch_before = _fingerprint("Larch")
    _the_person_works_in_alder(client, S, docs)
    _assert_everything_landed_in_alder(S, larch_before)
    assert isinstance(out.get("error"), S.ProjectGone), out   # the worker stopped, stored nothing


def test_a_pinned_worker_building_the_projector_across_a_switch_stores_nothing(api, monkeypatch):
    client, S, docs = api
    s_larch = S._store()
    S._PROJ = None                                          # the projector is not built yet
    gate = Gate()
    real = S.Projector

    def held(*a, **kw):
        p = real(*a, **kw)                                  # bound to A's store and graph
        gate.hold()
        return p
    monkeypatch.setattr(S, "Projector", held)
    t, out = _run_bg(_pinned(S, s_larch, S._projector))
    assert gate.reached.wait(10)
    _switch(client, "Alder")
    gate.go.set()
    t.join(10)
    assert not t.is_alive()
    larch_before = _fingerprint("Larch")
    _the_person_works_in_alder(client, S, docs)
    _assert_everything_landed_in_alder(S, larch_before)
    assert isinstance(out.get("error"), S.ProjectGone), out   # the worker stopped, stored nothing


# ── 3. a REQUEST thread racing the switch ─────────────────────────────────────────────────────

def test_a_request_resolving_while_the_person_switches_does_not_keep_A_open(api, monkeypatch):
    client, S, docs = api
    from canongraph import profile as P
    S._store()
    S._reset_backend()
    gate = Gate(any_thread=True)
    real = P.resolve_profile

    def resolve(explicit=None, **kw):
        out = real(explicit=explicit, **kw)
        # a resolution made while OPENING the project holds the engine's open lock, and a switch
        # waits for that open (cg200): that one cannot cross a switch. Hold the others.
        if explicit is None and not S._BACKEND_INIT_LOCK._is_owned():
            gate.hold()
        return out
    monkeypatch.setattr(P, "resolve_profile", resolve)
    # the page's status poll arrives just before the switch: it resolves "where writes go"
    t, out = _run_bg(lambda: client.get("/api/v1/memory_status").status_code)
    assert gate.reached.wait(10)
    _switch(client, "Alder")
    gate.go.set()
    t.join(20)
    assert not t.is_alive() and out.get("value") == 200, out
    larch_before = _fingerprint("Larch")
    _the_person_works_in_alder(client, S, docs)
    _assert_everything_landed_in_alder(S, larch_before)


# ── 4. the other fills, one by one ────────────────────────────────────────────────────────────

def _held_fill_then_reset(S, gate, fill):
    t, out = _run_bg(fill)
    assert gate.reached.wait(10)
    from canongraph import profile as P
    P.set_active_profile("Alder")
    S._reset_backend()                                      # what a switch does to these
    gate.go.set()
    t.join(10)
    assert not t.is_alive()
    return out


def test_a_topology_read_from_file_across_a_reset_is_not_kept(api, monkeypatch):
    client, S, docs = api
    S._reset_backend()
    monkeypatch.setattr(S, "_backend", lambda: (_ for _ in ()).throw(RuntimeError("held open")))
    gate = Gate()
    real = S.load_topology
    seen = []

    def load(path, *a, **kw):
        seen.append(path)
        t = real(path, *a, **kw)
        gate.hold()
        return t
    monkeypatch.setattr(S, "load_topology", load)
    out = _held_fill_then_reset(S, gate, S._topo)
    assert "error" not in out, out
    assert "Alder" in seen[-1], seen                       # read again for the open project
    assert S._TOPO is out["value"]


def test_an_embedder_chosen_across_a_reset_is_not_kept(api, monkeypatch):
    client, S, docs = api
    S._reset_backend()
    gate = Gate()
    real = S.make_embedder
    made = []

    def make(*a, **kw):
        e = real(*a, **kw)
        made.append(e)
        gate.hold()
        return e
    monkeypatch.setattr(S, "make_embedder", make)
    out = _held_fill_then_reset(S, gate, S._embedder)
    assert "error" not in out, out
    assert len(made) == 2 and out["value"] is made[1]      # built again for the open project
    assert S._EMBED is made[1]


def test_a_job_table_opened_across_a_reset_is_not_kept_for_the_closed_project(api, monkeypatch):
    client, S, docs = api
    S._reset_backend()
    S._resolved()                                           # Larch resolved; its table not open
    gate = Gate()

    # hold the fill between reading the resolution and opening the table
    real_resolved = S._resolved

    def resolved():
        r = real_resolved()
        gate.hold()
        return r
    monkeypatch.setattr(S, "_resolved", resolved)
    out = _held_fill_then_reset(S, gate, S._job_store)
    assert "error" not in out, out
    larch = os.path.realpath(_data_dir("Larch"))
    assert all(os.path.realpath(k) != larch for k in S._JOB_STORES), list(S._JOB_STORES)
    assert out["value"].path is None or "Alder" in out["value"].path


def test_a_schema_adoption_across_a_reset_does_not_reopen_the_closed_project(api, monkeypatch):
    client, S, docs = api
    s_larch = S._store()
    S._TOPO = None                                          # so the adoption has something to adopt
    S._SCHEMA_WATCH.update(checked=0.0, data_version=-1, head=-1)   # "another process changed it"
    gate = Gate()
    from canongraph import schema_log
    larch_topo = S.load_topology(S._resolved().topology_path)

    class _State:
        def topology(self):
            return larch_topo                               # what A's log says its schema is

    def state_of(s):
        gate.hold()                                         # the adoption is reading A's schema
        return _State()
    monkeypatch.setattr(schema_log, "state_of", state_of)
    from canongraph import schema_ops                       # A's schema differs from B's
    monkeypatch.setattr(schema_ops, "spec_hash", lambda t: id(t))
    t, out = _run_bg(S._adopt_external_schema)
    assert gate.reached.wait(10)
    _switch(client, "Alder")                                # the person switches meanwhile
    s_alder = S._store()                                    # ... and B is open
    gate.go.set()
    t.join(10)
    assert not t.is_alive() and "error" not in out, out
    assert S._store() is s_alder, "the adoption put the closed project back as the open one"
    assert S._store() is not s_larch
    larch_before = _fingerprint("Larch")
    _the_person_works_in_alder(client, S, docs)
    _assert_everything_landed_in_alder(S, larch_before)

