"""cg150 - an import storm: documents are written continuously while the handlers behind the five
desktop routes are called. Invented data only."""
import threading
import time

import pytest


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")        # the desktop engine: stale reads on
    monkeypatch.setenv("CG_LASTGOOD_MIN_INTERVAL_S", "0.5")
    monkeypatch.setenv("CG_LASTGOOD_OWN_FLOOR_S", "0.5")
    monkeypatch.setenv("CG_LASTGOOD_OWN_WAIT_S", "0")          # the writer here is this process
    import canongraph.server as srv
    from canongraph import profile as P
    P.create_profile("storm")
    P.set_active_profile("storm")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


def _handlers(S, counts):
    from canongraph import changes, lastgood
    from canongraph.autonomy.activity import feed
    from canongraph.docdates.fiscal import setting

    def wrap(name, fn):
        def run():
            counts[name] = counts.get(name, 0)

            def build():
                counts[name] += 1
                return fn()
            return lastgood.route(S, name, (), build)
        return run
    return {
        "documents": wrap("documents", lambda: S.documents_page(None, None, 500, None)),
        "activity": wrap("activity", lambda: feed(S, None, 50)),
        "imports": wrap("imports", lambda: changes.list_imports(S, 10, False)),
        "fiscal": wrap("fiscal", lambda: setting(S._store())),
    }


def test_storm(S):
    counts = {}
    hs = _handlers(S, counts)
    S.ingest_document(doc_id="seed", text="Kestrel Marine quarterly note " * 6, source="seed.md")
    first = {k: h() for k, h in hs.items()}                  # the first values: callers may wait
    assert {d["doc_id"] for d in first["documents"]["documents"]} == {"seed"}
    stop = threading.Event()
    n = [0]

    def writer():
        while not stop.is_set():
            n[0] += 1
            S.ingest_document(doc_id=f"d{n[0]}", text=f"Brindle Works memo number {n[0]} " * 8,
                              source=f"memo{n[0]}.md")
            time.sleep(0.01)
    t = threading.Thread(target=writer)
    t.start()
    worst = 0.0
    stale_seen = [0]
    redacted = None
    t_end = time.monotonic() + 4.0
    try:
        while time.monotonic() < t_end:
            for k, h in hs.items():
                t0 = time.monotonic()
                if h().get("updating"):
                    stale_seen[0] += 1
                worst = max(worst, time.monotonic() - t0)
            if redacted is None and n[0] >= 5:
                redacted = "d3"
                S.redact(redacted)
            if redacted:
                # (d) the redacted document never appears again, not even in a stale value
                ids = {d["doc_id"] for d in hs["documents"]()["documents"]}
                assert redacted not in ids
    finally:
        stop.set()
        t.join()
    assert n[0] > 20
    assert stale_seen[0] > 0                                  # the stale path really ran
    assert worst < 1.0, worst                                 # (a) never waits on a recompute
    writes = n[0]
    # (b) bounded: a few per second per route, nowhere near one per write
    for name in ("documents", "activity", "imports", "fiscal"):
        assert counts[name] <= 40 and counts[name] < writes / 2, (name, counts[name], writes)
    # (c) writes stopped: the value converges on its own to the exact result
    want = {r["doc_id"] for r in S.list_documents(limit=1000)["documents"]}
    deadline = time.monotonic() + 15
    got = None
    while time.monotonic() < deadline:
        body = hs["documents"]()
        got = {d["doc_id"] for d in body["documents"]}
        if not body.get("updating") and got == want:
            break
        time.sleep(0.1)
    assert got == want and redacted not in got
    for k in ("activity", "imports", "fiscal"):
        end = time.monotonic() + 15
        while hs[k]().get("updating") and time.monotonic() < end:
            time.sleep(0.1)
        assert hs[k]().get("updating") is None, k
    # an exact read of the documents agrees with what the stale-tolerant route converged to
    from canongraph import lastgood
    exact = lastgood.route(S, "documents", "x", lambda: S.documents_page(None, None, 500, None),
                           fresh=True)
    assert {d["doc_id"] for d in exact["documents"]} == want
