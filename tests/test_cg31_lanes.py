"""cg31 — a slow route never starves the others (canongraph/lanes.py), on a real server.

The review queue is made deliberately slow (5 s per computation, in its worker thread, as a real
one is on a large memory) and the app's behaviour is reproduced: dozens of review-queue requests
at once, some identical. The light routes — extraction status, the document list, "pause
extraction" — must still answer in under a second, and identical requests must share one
computation.

Deliberate breaks (applied, seen to fail, reverted):
  * build_rest_app without the LanesMiddleware -> the light routes waited behind the executor
    (test_light_routes_answer_while_heavy_ones_pile_up: a light route took 4.1 s);
  * LanesMiddleware._key including a random nonce (no coalescing) ->
    test_identical_heavy_requests_share_one_computation fails (12 computations, not 1).
"""
import json
import socket
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import pytest


@pytest.fixture()
def served(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_EXTRACTION_MODE"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_HEAVY_WAIT", "30")
    from canongraph import profile as P
    import canongraph.server as S
    P.create_profile("lanes", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("lanes")
    S._reset_backend()
    S.ingest_document("a.md", "Brindle Analytics reported revenue of $4M.", source="a.md")
    calls = []
    active = []                     # computations started and not yet finished (server threads)
    real = S.list_proposals

    def slow(*a, **k):
        calls.append(1)
        active.append(1)
        try:
            time.sleep(5)
            return real(*a, **k)
        finally:
            active.pop()
    monkeypatch.setattr(S, "list_proposals", slow)
    import uvicorn
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = uvicorn.Server(uvicorn.Config(S.build_rest_app(), host="127.0.0.1", port=port,
                                           log_level="warning"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    deadline = time.time() + 20
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}", calls
    server.should_exit = True
    th.join(10)
    # The pile-up's computations keep running in the server's worker threads after their clients
    # have gone; each ends in the REAL list_proposals, which opens whatever memory is current. Let
    # them finish here, in this test's memory, not in a later test's (or the process sentinel's).
    end = time.time() + 90
    while active and time.time() < end:
        time.sleep(0.1)
    S._reset_backend()


def _get(base, path, timeout=60, method="GET", body=None):
    req = urllib.request.Request(base + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    t = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            r.read()
            code = r.status
    except urllib.error.HTTPError as e:
        code = e.code
    return time.monotonic() - t, code


def test_light_routes_answer_while_heavy_ones_pile_up(served):
    base, calls = served
    pool = ThreadPoolExecutor(max_workers=40)
    heavy = [pool.submit(_get, base, f"/v1/proposals?status=pending&limit={10 + i}")
             for i in range(36)]
    time.sleep(1.0)                                  # the pile-up is in place
    for name, path, method, body in (
            ("status", "/v1/extraction/status", "GET", None),
            ("documents", "/v1/documents?limit=200", "GET", None),
            ("pause", "/v1/extraction/pause", "POST", {"paused": True}),
            ("imports", "/v1/imports", "GET", None)):
        dt, code = _get(base, path, 10, method, body)
        assert code == 200, (name, code)
        assert dt < 1.0, f"{name} took {dt:.1f} s behind the heavy reads"
    codes = [f.result()[1] for f in heavy]
    pool.shutdown()
    assert set(codes) <= {200, 503}, codes
    assert codes.count(200) >= 3


def test_identical_heavy_requests_share_one_computation(served):
    base, calls = served
    with ThreadPoolExecutor(max_workers=12) as pool:
        got = list(pool.map(lambda _: _get(base, "/v1/proposals?status=pending&limit=50"),
                            range(12)))
    assert all(code == 200 for _dt, code in got), got
    assert len(calls) == 1, f"{len(calls)} computations for one request asked 12 times"


def test_a_heavy_request_waits_no_longer_than_its_bound(served, monkeypatch):
    base, calls = served
    monkeypatch.setenv("CG_HEAVY_WAIT", "1")
    with ThreadPoolExecutor(max_workers=10) as pool:
        got = list(pool.map(lambda i: _get(base, f"/v1/proposals?status=pending&limit={i + 1}"),
                            range(8)))
    codes = [c for _d, c in got]
    assert 503 in codes and codes.count(200) >= 3, codes
    assert max(d for d, c in got if c == 503) < 4.0
