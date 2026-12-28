"""cg156b - lock order between the single-flight locks (lastgood.flight / serve) and the store lock.

A compute behind a flight reads the store, and `read_events` takes the store lock, so a thread
computing holds the flight lock and waits for the store lock. A writer inside the store lock
(propose / _propose_batch -> autonomy sightings -> logfold.cached) that then waited for the flight
lock deadlocked with it. Invented data only."""
import threading
import time

import pytest


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES", "CG_TOKENS", "CG_AUTH_TOKEN"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "off")
    import canongraph.server as srv
    from canongraph import profile as P
    P.create_profile("lockorder", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("lockorder")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


class _Store:
    """A store with the real store's lock type and a signature that moves."""

    def __init__(self):
        self._lock = threading.RLock()
        self.n = 0

    def log_signature(self):
        return (self.n, self.n, 0)


def _wait_for(pred, t=5.0):
    end = time.monotonic() + t
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.005)
    return False


def _writer_meets_a_running_compute(store, started, call_under_lock):
    """W takes the store lock; C starts a compute that needs it (and so holds the flight lock
    while it waits); once C is inside, W calls the same flight while still holding the store
    lock. Returns (W finished, C finished) after a bounded wait."""
    w_has_lock = threading.Event()
    c_go = threading.Event()
    out = {}

    def writer():
        with store._lock:
            w_has_lock.set()
            c_go.set()
            assert _wait_for(started)
            out["w"] = call_under_lock()

    def computer(fn):
        c_go.wait(5)
        out["c"] = fn()
    return writer, computer, w_has_lock, out


def test_flight_writer_inside_the_store_lock_does_not_deadlock():
    from canongraph import lastgood
    s = _Store()

    def compute():
        with s._lock:                    # what read_events does
            return s.n
    writer, computer, _ready, out = _writer_meets_a_running_compute(
        s, lambda: lastgood.computes(s, "lo") >= 1, lambda: lastgood.flight(s, "lo", compute))
    c = threading.Thread(target=computer, args=(lambda: lastgood.flight(s, "lo", compute),),
                         daemon=True)
    w = threading.Thread(target=writer, daemon=True)
    c.start()
    w.start()
    w.join(10)
    c.join(10)
    assert not w.is_alive() and not c.is_alive(), "deadlock: flight lock vs store lock"
    assert out == {"w": 0, "c": 0}


def test_serve_writer_inside_the_store_lock_does_not_deadlock():
    from canongraph import lastgood
    s = _Store()

    def compute():
        with s._lock:
            return s.n
    call = lambda: lastgood.serve(s, "lo2", None, compute, stale_ok=False)   # noqa: E731
    writer, computer, _ready, out = _writer_meets_a_running_compute(
        s, lambda: lastgood.computes(s, "lo2") >= 1, call)
    c = threading.Thread(target=computer, args=(call,), daemon=True)
    w = threading.Thread(target=writer, daemon=True)
    c.start()
    w.start()
    w.join(10)
    c.join(10)
    assert not w.is_alive() and not c.is_alive(), "deadlock: serve's entry lock vs store lock"
    assert out == {"w": (0, False), "c": (0, False)}


def test_logfold_writer_inside_the_store_lock_does_not_deadlock(S, monkeypatch):
    """The path the review found: a request folds the log (logfold flight held, read_events waits
    for the store lock) while a proposal, inside the store lock, asks for the same fold."""
    from canongraph.autonomy import logfold
    S.ingest_document(doc_id="a.md", source="a.md", text="Larchmont Ltd memo. " * 5)
    s = S._store()
    S.ingest_document(doc_id="b.md", source="b.md", text="Pelham Oy memo. " * 5)   # cache misses
    inside, w_locked = threading.Event(), threading.Event()
    real_build = logfold._build

    def build(store):
        if threading.current_thread().name == "cg-test-reader":
            inside.set()                   # the flight lock is held from here on
            w_locked.wait(5)               # ... and the writer now holds the store lock
        return real_build(store)
    monkeypatch.setattr(logfold, "_build", build)
    out = {}

    def reader():
        out["c"] = logfold.cached(s)

    def writer():
        assert inside.wait(5)
        with s._lock:                      # a proposal's write transaction
            w_locked.set()
            out["w"] = logfold.cached(s)   # autonomy sightings inside it
    c = threading.Thread(target=reader, name="cg-test-reader", daemon=True)
    w = threading.Thread(target=writer, daemon=True)
    c.start()
    w.start()
    w.join(15)
    c.join(15)
    assert not w.is_alive() and not c.is_alive(), "deadlock: logfold flight vs store lock"
    assert out["w"] is not None and out["c"] is not None
