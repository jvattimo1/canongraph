"""Ingest files into the memory at $CANONGRAPH_HOME (an eval copy, never ~/.canongraph) through the
product's own ingest, wait for extraction, print one JSON line.  Used by workspace.Workspace.ingest and
build4.py.   python ingest_helper.py --profile deal_a FILE [FILE...]
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", required=True)
    ap.add_argument("--create", action="store_true", help="create the memory first (build only)")
    ap.add_argument("--timeout", type=float, default=43200.0)
    ap.add_argument("files", nargs="*")
    a = ap.parse_args(argv)
    home = os.environ.get("CANONGRAPH_HOME", "")
    if not home or os.path.realpath(home).startswith(os.path.realpath(os.path.expanduser("~/.canongraph"))):
        raise SystemExit("CANONGRAPH_HOME must be an eval copy, never ~/.canongraph")
    from canongraph import llm as _llm, profile as P
    import canongraph.server as S
    _llm.clear_endpoint()
    if a.create:
        P.create_profile(a.profile, topology_src=os.path.join(REPO, "topologies", "universal.yaml"))
    P.set_active_profile(a.profile)
    S._reset_backend()
    failed, not_added = 0, {}
    for p in a.files:                                    # a tight loop: one import
        try:
            r = S.ingest_file(p)
            if isinstance(r, dict) and r.get("reason_code") and not r.get("extracted"):
                not_added[r["reason_code"]] = not_added.get(r["reason_code"], 0) + 1
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"ingest failed ({type(exc).__name__})", file=sys.stderr)
    S.wait_for_extraction(a.timeout)
    print(json.dumps({"files": len(a.files), "failed": failed, "not_added": not_added}))


if __name__ == "__main__":
    main()
