"""cg226: review of the cg223 count fix - its sibling in the steady state (invented data only).

`lastgood._run` re-marked "taken now" when a compute STARTED, while the value it replaces stays
served until that compute ends. A request arriving during a compute that started after the
person's own write read "nothing written since" and was served the value from before the write.
With the Undo warning's count (`own_exact`), two requests right after the write (the status poll
and the confirmation) were enough: the second got 7, not 8."""
from __future__ import annotations

import threading
import time

from tests.test_cg165b_review import mem  # noqa: F401


def test_a_request_during_a_compute_started_after_the_write_is_exact(mem, monkeypatch):  # noqa: F811
    from canongraph import derived, graph2 as G, lastgood
    mem.ingest_document("a.md", "Harbor Analytics is a company.", source="a.md")
    s = mem._store()
    monkeypatch.setattr(derived, "stale_reads_ok", lambda: True)
    gate = threading.Event()
    gate.set()
    values = iter([7, 8, 8, 8])

    def slow(S):
        gate.wait(20)
        return next(values)
    monkeypatch.setattr(G, "_decisions_at_risk", slow)
    assert G.decisions_at_risk(mem) == 7                    # counted in this process
    e = lastgood._entry(s, (G.DAR_NAME, tuple()))
    assert e.has
    gate.clear()
    mem.ingest_document("b.md", "Bluefin Labs is a supplier.", source="b.md")   # the person's write
    first = []
    t0 = threading.Thread(target=lambda: first.append(G.decisions_at_risk(mem)))
    t0.start()                                              # one request starts the exact count
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and not e.running:
        time.sleep(0.01)
    assert e.running
    got = []
    t = threading.Thread(target=lambda: got.append(G.decisions_at_risk(mem)))
    t.start()                                               # a second one arrives meanwhile
    t.join(0.5)
    gate.set()
    t.join(20)
    t0.join(20)
    assert first == [8]
    assert got == [8]          # exact, not the 7 from before the write


def test_a_read_during_a_rebuild_started_after_the_write_is_not_the_old_one(monkeypatch):
    """The same pattern in `readcache` (the review queue, the schema, the topology): its background
    rebuild marked "taken now" when it STARTED. A read arriving while a rebuild that began after
    the person's own write (an accept) was running was served the response from before it."""
    from types import SimpleNamespace
    from canongraph import derived, readcache
    monkeypatch.setattr(derived, "stale_reads_ok", lambda: True)
    readcache.clear()
    conn = SimpleNamespace(total_changes=0)
    sig = [1]
    store = SimpleNamespace(_conn=conn, log_signature=lambda: sig[0])
    S = SimpleNamespace(_store=lambda: store,
                        _resolved=lambda: SimpleNamespace(data_dir="/invented/larch"))
    gate, entered = threading.Event(), threading.Event()
    gate.set()
    n = [0]

    def build():
        n[0] += 1
        entered.set()
        gate.wait(20)
        return {"queue": n[0], "taken_at_writes": conn.total_changes}
    assert readcache.cached(S, "proposals", "", build)["queue"] == 1
    sig[0] = 2                                   # another process wrote (the import workers)
    gate.clear()
    entered.clear()
    k = ("/invented/larch", "proposals", "")
    held = readcache._key_lock(k)
    held.acquire()                               # the background rebuild is not running yet
    assert readcache.cached(S, "proposals", "", build)["queue"] == 1    # served, rebuild queued
    conn.total_changes, sig[0] = 1, 3            # the person's own write (an accept)
    held.release()                               # the rebuild starts only now, after the write
    assert entered.wait(20)
    got = []
    t = threading.Thread(target=lambda: got.append(readcache.cached(S, "proposals", "", build)))
    t.start()
    t.join(0.5)
    gate.set()
    t.join(20)
    readcache.clear()
    assert got and got[0]["taken_at_writes"] == 1     # built after the write, not the old one
