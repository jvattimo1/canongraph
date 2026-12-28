"""Build a Round 5 run directory (fictional documents only; seconds).

    python scripts/eval/round5/build5.py --run RUN

RUN/corpora/<project folder>/... (the six projects, every quarter) with a `_text/` mirror per folder,
RUN/manifest.json (project, path, batch = the quarter it lands in) and RUN/corpora_meta.json. Memories are
NOT prebuilt: arm B2 ingests each quarterly pack into the track's own memory when its session starts
(run5.py), so the memory grows exactly as a watched folder would. Never touches ~/.canongraph.
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict

import common5 as C
import dataroom as DR         # noqa: E402
import mirror as MI           # noqa: E402
import render5 as RD
import world5 as W5


def layout(run: str) -> Dict[str, Any]:
    C.refuse_owner(run)
    root = os.path.join(run, "corpora")
    os.makedirs(root, exist_ok=True)
    docs = RD.plan(W5.load())
    RD.write(docs, root)
    with open(os.path.join(run, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(RD.manifest(docs), f, indent=0)
    meta: Dict[str, Any] = {"worlds_sha256": C.sha256_path(W5.WORLDS_JSON), "files": len(docs)}
    for w in W5.load()["projects"].values():
        meta["mirror_" + w["folder"]] = MI.write_mirror(os.path.join(root, w["folder"]))
    with open(os.path.join(run, "corpora_meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=1)
    return meta


def index(run: str):
    roots = {w["folder"]: os.path.join(run, "corpora", w["folder"]) for w in W5.load()["projects"].values()}
    return MI.CorpusIndex({k: v for k, v in roots.items() if os.path.isdir(v)})


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    print(json.dumps(layout(ap.parse_args().run), indent=1))
