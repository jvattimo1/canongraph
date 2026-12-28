#!/usr/bin/env python3
"""cg218 - what the engine ANSWERS on a project, as stable JSON, to compare two builds of the code
(run it from each tree on the same copy of the project and diff the files).

    python scripts/eval/memory/dump_answers.py --home DIR --out answers.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

ROUTES = ["/v1/documents", "/v1/families", "/v1/calls", "/v1/schema", "/v1/gaps",
          "/v1/contradictions", "/v1/conflicts", "/v1/conflicts/issues", "/v1/what-changed",
          "/v1/activity", "/v1/graph2", "/v1/viewdata", "/v1/memory_status", "/v1/subject"]


def _scrub(o):
    """Drop what changes between runs of the same code (clocks, durations, ids of this run)."""
    if isinstance(o, dict):
        return {k: _scrub(v) for k, v in o.items()
                if k not in ("ts", "as_of_now", "seconds", "elapsed", "generated_at", "updated_at",
                             "now", "started_at", "age_s", "retry_after", "built_at", "at")}
    if isinstance(o, list):
        return [_scrub(v) for v in o]
    return o


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    import profile_open as po
    po._env(a.home)
    from canongraph import server as S, profile as P, bgworker, startup
    bgworker.ensure = lambda *x, **k: None
    bgworker.watch = lambda *x, **k: None
    P.set_active_profile("synth")
    st = S._store()
    po.settle()
    from canongraph import spine
    from canongraph.families import fold as FF
    from canongraph.docdates import fold as DF
    out = {}
    adm = spine.compute(st)
    out["spine_doors"] = dict(sorted(adm.doors.items()))
    out["spine_mentions"] = sorted(adm.mentions)
    fam = FF.families(st)
    out["families"] = _scrub(fam)
    out["dates"] = {k: v for k, v in sorted(DF.dates(st).items())}
    from starlette.testclient import TestClient
    cl = TestClient(S.build_rest_app(), raise_server_exceptions=False)
    for r in ROUTES:
        body = None
        for _ in range(3):
            resp = cl.get(r)
            po.settle()
            try:
                body = resp.json()
            except Exception:  # noqa: BLE001
                body = resp.text
            if not (isinstance(body, dict) and body.get("startup") == "building"):
                break
        out[r] = _scrub(body)
    # cg241: the routes that read figures (observations), on subjects that have some; and the
    # whole-log reads that used to hold the figures decoded
    subs = [r["subject_id"] for r in st.query(
        "SELECT subject_id, COUNT(*) n FROM observation GROUP BY subject_id ORDER BY n DESC, "
        "subject_id LIMIT 4")]
    for sid in subs:
        for q in (f"/v1/observations?subject={sid}&limit=50",
                  f"/v1/observations?subject={sid}&history=1&limit=50"):
            resp = cl.get(q)
            try:
                out[q] = _scrub(resp.json())
            except Exception:  # noqa: BLE001
                out[q] = resp.text
    from canongraph.autonomy import logfold
    fo = logfold.cached(st)
    out["logfold_counts"] = {k: len(v) for k, v in sorted(vars(fo).items())
                             if isinstance(v, (dict, list, set))}
    out["lean_kinds"] = sorted({(e["kind"]) for e in st.read_events(light=True)})
    out["full_log_digest"] = hashlib.sha256(json.dumps(
        [(e["event_id"], e["kind"], e["payload"]) for e in st.read_events()],
        sort_keys=True, default=str).encode()).hexdigest()
    blob = json.dumps(out, sort_keys=True, default=str)
    with open(a.out, "w") as fh:
        fh.write(blob)
    print(f"{len(blob)} bytes, sha {hashlib.sha256(blob.encode()).hexdigest()[:16]}",
          {k: (len(v) if hasattr(v, '__len__') else v) for k, v in out.items()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
