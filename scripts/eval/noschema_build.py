"""cg80 — build one measurement memory from a folder the way the app does, timed.

    python scripts/eval/noschema_build.py --home H --name fund --src CORPUS_DIR
                                          [--seed-cache extract_cache.sqlite] [--json out.json]
                                          [--batch base,update --manifest M]

Product defaults (template `universal`, spotter on, conductor off, background extraction, the
end-of-batch passes). Files are copied into a stage folder under the home (relative paths kept),
ingested in one tight loop (one import), then the extraction lanes are drained. `--seed-cache`
copies an existing GLiNER2 answer cache into the new memory first: answers are keyed by model +
schema + threshold + text, so a schema change simply misses (never a wrong answer) — it only
saves time where the question asked is unchanged. Never touches ~/.canongraph.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)


def files_of(src: str):
    out = []
    for root, dirs, files in os.walk(src):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for f in sorted(files):
            if f.startswith("."):
                continue
            out.append(os.path.relpath(os.path.join(root, f), src))
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--src", required=True)
    ap.add_argument("--seed-cache")
    ap.add_argument("--json")
    ap.add_argument("--timeout", type=float, default=86400.0)
    a = ap.parse_args(argv)
    home = os.path.realpath(a.home)
    if home.startswith(os.path.realpath(os.path.expanduser("~/.canongraph"))):
        raise SystemExit("refusing to build inside ~/.canongraph")
    os.makedirs(home, exist_ok=True)
    stage = os.path.join(home, "_stage", a.name)
    os.makedirs(stage, exist_ok=True)
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_AUTO_ACCEPT_MIN", "CG_AUTONOMY_POOL"):
        os.environ.pop(v, None)
    os.environ.update({"CANONGRAPH_HOME": home, "CG_SPOTTER": "on",
                       "CG_INGEST_ROOTS": os.path.realpath(stage),
                       "CG_DEFAULT_TEMPLATE": "universal", "CG_CONDUCTOR": "off",
                       "CG_EXTRACTION_MODE": "background"})
    from canongraph import llm as _llm, profile as P
    import canongraph.server as S
    _llm.clear_endpoint()
    P.create_profile(a.name, topology_src=os.path.join(REPO, "topologies", "universal.yaml"))
    P.set_active_profile(a.name)
    S._reset_backend()
    if a.seed_cache and os.path.exists(a.seed_cache):
        dd = S._resolved().data_dir
        shutil.copy2(a.seed_cache, os.path.join(dd, "extract_cache.sqlite"))
    rels = files_of(a.src)
    t0 = time.monotonic()
    failed, not_added = 0, {}
    for rel in rels:
        dst = os.path.join(stage, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(os.path.join(a.src, rel), dst)
        try:
            r = S.ingest_file(dst)
            if isinstance(r, dict) and r.get("reason_code") and not r.get("extracted"):
                not_added[r["reason_code"]] = not_added.get(r["reason_code"], 0) + 1
        except Exception as exc:  # noqa: BLE001 - counted, never named
            failed += 1
            print(f"ingest failed ({type(exc).__name__})", file=sys.stderr)
    t_ingest = time.monotonic() - t0
    S.wait_for_extraction(a.timeout)
    out = {"files": len(rels), "failed": failed, "not_added": not_added,
           "ingest_seconds": round(t_ingest, 1),
           "total_seconds": round(time.monotonic() - t0, 1)}
    print("BUILT", json.dumps(out), flush=True)
    if a.json:
        with open(a.json, "w") as fh:
            json.dump(out, fh, indent=1)
    os._exit(0)


if __name__ == "__main__":
    main()
