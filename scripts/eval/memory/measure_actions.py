#!/usr/bin/env python3
"""cg230 - the engine's footprint after each ordinary action that used to read the WHOLE event log
(and have the store keep it), and a hash of what each action returned, to compare two trees.

    python scripts/eval/memory/measure_actions.py --home DIR --out table.json

Run it on a COPY of the synthetic project (`cp -c -R` on APFS): the undo step rewrites the log.
Actions, in order: review list by status, provenance footprint, schema drift proposals,
legacy-prose plan, auto-schema property plan, undo of one Activity entry, veto pass.
"""
from __future__ import annotations

import argparse
import gc
import hashlib
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _h(o) -> str:
    def scrub(x):
        if isinstance(x, dict):
            return {k: scrub(v) for k, v in x.items()
                    if k not in ("ts", "at", "seconds", "elapsed", "scanned_events", "now",
                                 "generated_at", "updated_at", "age_s")}
        if isinstance(x, (list, tuple)):
            return [scrub(v) for v in x]
        if isinstance(x, set):
            return sorted(map(str, x))
        if hasattr(x, "__dict__") and not isinstance(x, type):
            return scrub(vars(x))
        return x
    blob = json.dumps(scrub(o), sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    import profile_open as po
    po._env(a.home)
    from canongraph import server as S, profile as P, bgworker, sysmem
    bgworker.ensure = lambda *x, **k: None
    bgworker.watch = lambda *x, **k: None
    P.set_active_profile("synth")
    st = S._store()
    po.settle()
    rows = []

    def fp():
        gc.collect()
        return round(sysmem.footprint_mb() or 0.0, 1)

    def step(name, fn):
        t0 = time.time()
        res = fn()
        po.settle()
        row = {"step": name, "mb": fp(), "seconds": round(time.time() - t0, 2),
               "answer": _h(res)}
        rows.append(row)
        print(f"{name:34s} {row['mb']:9.1f} MB {row['seconds']:8.2f} s  {row['answer']}", flush=True)

    step("at rest", lambda: None)
    for status in ("accepted", "rejected", None):
        step(f"review list status={status}", lambda s=status: S.list_proposals(status=s, limit=200))
    from canongraph import provenance
    src = (st.query("SELECT source FROM event_log WHERE kind='entity' AND source IS NOT NULL "
                    "LIMIT 1") or [{"source": None}])[0]["source"]
    step("provenance footprint", lambda: provenance.origin_footprint(
        st, {"source_doc_id": src or "none"}))
    step("schema drift proposals", lambda: S.propose_drift(min_occurrences=1, limit=5))
    from canongraph.autonomy import legacy_prose, activity, engine
    step("legacy-prose plan", lambda: legacy_prose.plan(S))
    from canongraph import auto_schema
    step("auto-schema property plan",
         lambda: auto_schema.plan_property_promotions(st, S._topo()))

    def undo_one():
        fe = activity.feed(S, limit=200)
        ents = [e for e in fe.get("entries", []) if (e.get("undo") or {}).get("available")]
        if not ents:
            return {"undone": None, "entries": len(fe.get("entries", []))}
        g = ents[0]["group_id"]
        try:
            return activity.undo(S, g, "measure")
        except Exception as exc:  # noqa: BLE001
            return {"error": type(exc).__name__, "group": g}
    step("undo one activity entry", undo_one)
    step("veto pass", lambda: engine.apply_vetoes(S))
    step("activity feed after", lambda: activity.feed(S, limit=50))
    print(f"# max {max(r['mb'] for r in rows):.1f} MB, last {rows[-1]['mb']:.1f} MB, "
          f"rest {rows[0]['mb']:.1f} MB")
    with open(a.out, "w") as fh:
        json.dump(rows, fh, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
