"""How fast is a review DECISION on a real-sized memory? (cg34)

    python scripts/bench_decisions.py --home DIR --profile NAME [--n 30] [--batch 50] [--json out]

`DIR` is a CANONGRAPH_HOME holding a COPY of a memory (never the live one: copy every *.sqlite with
the SQLite backup API, `sqlite3.Connection.backup`). The engine runs as the desktop engine does
(CG_EXTRACTION_MODE=process; the extract worker is simulated by `--worker`: another connection
appending to the log between decisions). It times the REST calls the Needs you screen makes:

    accept one · reject one · accept a batch ("Accept these 50") · and the reads the app fires
    after (the next page of the queue, its facets, the status line)

and prints p50/p95/max per call. Target: p95 < 0.3 s per decision, a batch of 50 < 2 s.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)


def pct(v, p):
    v = sorted(v)
    return v[min(len(v) - 1, int(round(p * (len(v) - 1))))] if v else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", required=True)
    ap.add_argument("--profile", required=True)
    ap.add_argument("--n", type=int, default=30)
    ap.add_argument("--batch", type=int, default=50)
    ap.add_argument("--batches", type=int, default=3)
    ap.add_argument("--worker", action="store_true", help="append worker-style events between calls")
    ap.add_argument("--followups", choices=("none", "each", "once"), default="none",
                    help="the reads the app fires after decisions (what the stores listening for "
                         "proposals/graph changes refetch), concurrently: `each` = after every "
                         "decision (the app before cg34), `once` = once, after the burst (lib/"
                         "quiet.ts); the next decision is --think seconds after the last")
    ap.add_argument("--think", type=float, default=0.4)
    ap.add_argument("--json")
    a = ap.parse_args()
    os.environ["CANONGRAPH_HOME"] = a.home
    os.environ["CANONGRAPH_PROFILE"] = a.profile
    os.environ["CG_EXTRACTION_MODE"] = "process"
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CG_READ_ONLY", "CG_TOKENS",
              "CG_AUTH_TOKEN"):
        os.environ.pop(v, None)
    from starlette.testclient import TestClient
    import canongraph.server as S
    from canongraph import derived
    derived.request = lambda *x, **k: None            # the bench has no worker to ask
    cl = TestClient(S.build_rest_app())
    res = {}

    def t(name, method, path, body=None):
        t0 = time.perf_counter()
        r = cl.request(method, path, json=body)
        res.setdefault(name, []).append(time.perf_counter() - t0)
        assert r.status_code == 200, (name, r.status_code, r.text[:300])
        return r.json()

    def worker_write(i):
        if not a.worker:
            return
        from canongraph.viewer import _open_log_store
        log = _open_log_store(S._resolved())
        try:
            log.append_events([{"kind": "entity", "entity_type": "topic", "entity_key": f"Bench worker {i}",
                                "payload": {"properties": {"name": f"Bench worker {i}"}}}])
        finally:
            log.close()

    import threading
    fu = []
    app = cl.app

    def follow(accepted: bool):
        """What the app refetches after a decision (stores/*.svelte.ts bus handlers)."""
        paths = ["/v1/proposals?status=pending&limit=1", "/v1/documents?limit=200",
                 "/v1/proposals?status=all&limit=1&facets=true", "/v1/subject"]
        if accepted:
            paths += ["/v1/viewdata?limit=400", "/v1/profiles", "/v1/memory_status"]

        def one(path, delay=0.0):
            time.sleep(delay)
            c2 = TestClient(app)
            t0 = time.perf_counter()
            c2.get(path)
            res.setdefault("bg " + path.split("?")[0], []).append(time.perf_counter() - t0)
        ths = [threading.Thread(target=one, args=(p_,)) for p_ in paths]
        ths.append(threading.Thread(target=one, args=("/v1/conflicts?limit=500", 0.6)))
        for th in ths:
            th.start()
        fu.extend(ths)

    def decide(name, path, body, accepted=True):
        r = t(name, "POST", path, body)
        if a.followups == "each":
            follow(accepted)
        if a.followups != "none":
            time.sleep(a.think)
        return r

    t("first_queue_read", "GET", "/v1/proposals?status=pending&facets=1&limit=50")
    page = t("queue_page", "GET", "/v1/proposals?status=pending&limit=%d" % max(a.n * 2 + a.batch * a.batches, 50))
    rows = page.get("proposals") or page.get("rows") or []
    ids = [p["proposal_id"] for p in rows]
    print(f"{len(ids)} pending rows fetched", file=sys.stderr)
    need = a.n * 2 + a.batch * a.batches
    if len(ids) < need:
        sys.exit(f"only {len(ids)} pending rows; need {need}")
    it = iter(ids)
    for i in range(a.n):
        worker_write(i)
        decide("accept_one", "/v1/proposals/accept", {"proposal_id": next(it)})
        if a.followups == "none":
            t("after_accept_queue", "GET", "/v1/proposals?status=pending&limit=50")
    for i in range(a.n):
        worker_write(i)
        decide("reject_one", "/v1/proposals/reject", {"proposal_id": next(it)}, accepted=False)
    for i in range(a.batches):
        worker_write(i)
        chunk = [next(it) for _ in range(a.batch)]
        decide("accept_batch", "/v1/proposals/accept", {"ids": chunk})
        t("after_batch_queue", "GET", "/v1/proposals?status=pending&facets=1&limit=50")
    if a.followups == "once":
        follow(True)
    for th in fu:
        th.join(1200)
    out = {k: {"n": len(v), "p50": round(statistics.median(v), 3), "p95": round(pct(v, .95), 3),
               "max": round(max(v), 3)} for k, v in res.items()}
    for k, v in out.items():
        print(f"{k:22s} n={v['n']:3d}  p50={v['p50']:7.3f}s  p95={v['p95']:7.3f}s  max={v['max']:7.3f}s")
    if a.json:
        json.dump(out, open(a.json, "w"), indent=1)


if __name__ == "__main__":
    main()
