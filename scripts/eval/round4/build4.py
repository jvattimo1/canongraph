"""Build a Round 4 run directory.

    python scripts/eval/round4/build4.py corpora  --run RUN        # RUN/corpora/{deal_a,deal_b} + manifest + mirrors
    python scripts/eval/round4/build4.py memories --run RUN --variant messy   # RUN/homes_messy/{base,full} from
                                                                    # RUN/corpora_messy (rawfolder.py messy first)
    python scripts/eval/round4/build4.py memories --run RUN        # RUN/homes/base (base batch) and RUN/homes/full
                                                                    # (base + update, cloned from base then ingested)

The two deal rooms are the Round 3 fictional worlds (dataroom.py), so nothing here is real data. Memories use
the product defaults (template universal, spotter on, conductor off, as Round 3's B). Never touches
~/.canongraph. Heavy: run under `nice -n 20 taskpolicy -b`, threads capped at 2 (CG_ONNX_THREADS).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from typing import Any, Dict, List

import common  # noqa: F401
import dataroom as DR         # noqa: E402
import mirror as MI           # noqa: E402
import workspace as WS        # noqa: E402

HERE, REPO = common.HERE, common.REPO


def layout_corpora(run: str) -> Dict[str, Any]:
    common.refuse_owner(run)
    root = os.path.join(run, "corpora")
    os.makedirs(root, exist_ok=True)
    docs = DR.plan(DR.load())
    DR.write_docs(docs, root)
    man = DR.manifest(docs)
    with open(os.path.join(run, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(man, f, indent=0)
    meta: Dict[str, Any] = {"worlds_sha256": DR.sha256_file(DR.WORLDS_JSON)}
    for c in common.DEALS:
        meta[f"mirror_{c}"] = MI.write_mirror(os.path.join(root, c))
    with open(os.path.join(run, "corpora_meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=1)
    return meta


def _helper(home: str, profile: str, files: List[str], create: bool, stage: str) -> Dict[str, Any]:
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", "/tmp"),
           "PYTHONPATH": REPO, "CANONGRAPH_HOME": os.path.realpath(home), "CG_SPOTTER": "on",
           "CG_INGEST_ROOTS": os.path.realpath(stage), "CG_DEFAULT_TEMPLATE": "universal",
           "CG_CONDUCTOR": "off", "CG_EXTRACTION_MODE": "background", "CG_ONNX_THREADS": "2",
           "OMP_NUM_THREADS": "2"}
    # OCR as the shipped app has it: an explicit CG_OCR_HELPER, else the installed app's bundled cg-ocr
    ocr = os.environ.get("CG_OCR_HELPER") or os.path.expanduser(
        "~/Applications/CanonGraph.app/Contents/Resources/engine/cg-ocr")
    if os.path.exists(ocr):
        env["CG_OCR_HELPER"] = ocr
    cmd = [sys.executable, os.path.join(HERE, "ingest_helper.py"), "--profile", profile] + \
          (["--create"] if create else []) + files
    r = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=REPO)
    if r.returncode != 0:
        raise SystemExit("build failed: " + (r.stderr or r.stdout)[-600:])
    return json.loads(r.stdout.strip().splitlines()[-1])


def build_memories(run: str, variant: str = "clean") -> Dict[str, Any]:
    common.refuse_owner(run)
    man = WS.load_manifest(run)
    stage = os.path.join(run, "stage")
    meta: Dict[str, Any] = {}
    corpora = "corpora_messy" if variant == "messy" else "corpora"
    homes = "homes_messy" if variant == "messy" else "homes"
    if not os.path.isdir(os.path.join(run, corpora)):
        raise SystemExit(f"{corpora} missing: python scripts/eval/round4/rawfolder.py messy --run {run}")
    base = os.path.join(run, homes, "base")
    full = os.path.join(run, homes, "full")
    os.makedirs(base, exist_ok=True)
    t0 = time.monotonic()
    for deal in common.DEALS:
        files = []
        for rel in WS.batch_files(man, deal, "base"):
            dst = os.path.join(stage, deal, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(os.path.join(run, corpora, deal, rel), dst)
            files.append(dst)
        meta[f"base_{deal}"] = _helper(base, deal, files, True, stage)
    meta["base_seconds"] = round(time.monotonic() - t0, 1)
    shutil.rmtree(full, ignore_errors=True)
    WS.clone_tree(base, full)
    time.sleep(float(os.environ.get("R4_BUILD_GAP_S", "70")))      # the update batch is a separate import
    t1 = time.monotonic()
    for deal in common.DEALS:
        files = []
        for rel in WS.batch_files(man, deal, "update"):
            dst = os.path.join(stage, deal, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(os.path.join(run, corpora, deal, rel), dst)
            files.append(dst)
        meta[f"update_{deal}"] = _helper(full, deal, files, False, stage)
    meta["update_seconds"] = round(time.monotonic() - t1, 1)
    shutil.rmtree(stage, ignore_errors=True)
    with open(os.path.join(run, "build_meta.json" if variant == "clean" else "build_meta_messy.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=1)
    return meta


def main(argv=None) -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["corpora", "memories"])
    ap.add_argument("--run", required=True)
    ap.add_argument("--variant", choices=["clean", "messy"], default="clean")
    a = ap.parse_args(argv)
    print(json.dumps(layout_corpora(a.run) if a.cmd == "corpora" else build_memories(a.run, a.variant), indent=1))


if __name__ == "__main__":
    main()
