"""Build the Round 3 memories (B/C share one home; D has its own) and arm A's folder copy + mirror.

    python scripts/eval/round3/build.py corpora  --out RUN [--fund-corpus DIR]
    python scripts/eval/round3/build.py memories --run RUN --home-name main [--topologies DIR]
                                                 [--only fund,deal_a,deal_b] [--timeout S]

`corpora` lays out RUN/corpora/{fund,deal_a,deal_b} (the rendered deal rooms + a copy of the deal-flow
corpus), writes RUN/corpora/manifest.json (outside every corpus folder) and builds arm A's mirror,
timing it (setup cost). `memories` builds one eval home RUN/homes/<home-name> with one memory per
corpus, product defaults (template `universal`, spotter on, conductor off unless --llm (the product default is ON)), importing
each deal room's BASE batch, waiting for extraction, keeping >= IMPORT_GAP_S of log time between
the batches, then the UPDATE batch — so `what_changed` sees the update as the latest import.
Never touches ~/.canongraph.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
for p in (REPO, HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

import dataroom as DR          # noqa: E402
import mirror as MI            # noqa: E402

CORPORA = ("fund", "deal_a", "deal_b")
OWNER = os.path.realpath(os.path.expanduser("~/.canongraph"))
DEFAULT_FUND = os.path.expanduser("~/.local/share/canongraph-eval/realeval/dealflow/corpus")


def refuse_owner(path: str) -> None:
    if os.path.realpath(path).startswith(OWNER):
        raise SystemExit("refusing to use the owner's ~/.canongraph")


def layout_corpora(out: str, fund_corpus: str = DEFAULT_FUND) -> Dict[str, Any]:
    """RUN/corpora/{fund,deal_a,deal_b} + manifest + mirrors. Returns setup metadata."""
    refuse_owner(out)
    root = os.path.join(out, "corpora")
    os.makedirs(root, exist_ok=True)
    meta: Dict[str, Any] = {}
    W = DR.load()
    docs = DR.plan(W)
    DR.write_docs(docs, root)
    if os.path.isdir(fund_corpus):
        dst = os.path.join(root, "fund")
        if not os.path.exists(dst):
            shutil.copytree(fund_corpus, dst, copy_function=shutil.copy2)
    else:
        meta["fund_missing"] = fund_corpus
    with open(os.path.join(out, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(DR.manifest(docs), f, indent=0)
    for c in CORPORA:
        d = os.path.join(root, c)
        if os.path.isdir(d):
            meta[f"mirror_{c}"] = MI.write_mirror(d)
    meta["worlds_sha256"] = DR.sha256_file(DR.WORLDS_JSON)
    with open(os.path.join(out, "corpora_meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=1)
    return meta


def _batches(run: str, corpus: str) -> Dict[str, List[str]]:
    """Relative file paths of a corpus by batch (fund: everything is base)."""
    root = os.path.join(run, "corpora", corpus)
    files = MI.corpus_files(root)
    if corpus == "fund":
        return {"base": files, "update": []}
    with open(os.path.join(run, "manifest.json"), encoding="utf-8") as f:
        man = [m for m in json.load(f) if m["corpus"] == corpus]
    upd = {m["path"] for m in man if m["batch"] == "update"}
    return {"base": [p for p in files if p not in upd], "update": [p for p in files if p in upd]}


def build_memories(run: str, home_name: str, topologies: Optional[Dict[str, str]] = None,
                   only: Optional[List[str]] = None, timeout: float = 43200.0,
                   llm: Optional[tuple] = None, gap_s: float = 610.0) -> Dict[str, Any]:
    home = os.path.join(run, "homes", home_name)
    refuse_owner(home)
    os.makedirs(home, exist_ok=True)
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_AUTO_ACCEPT_MIN",
              "CG_AUTONOMY_POOL"):
        os.environ.pop(v, None)
    stage = tempfile.mkdtemp(prefix="cg-r3-stage-")
    os.environ.update({"CANONGRAPH_HOME": os.path.realpath(home), "CG_SPOTTER": "on",
                       "CG_INGEST_ROOTS": os.path.realpath(stage), "CG_DEFAULT_TEMPLATE": "universal",
                       "CG_CONDUCTOR": "on" if llm else "off", "CG_EXTRACTION_MODE": "background"})
    from canongraph import llm as _llm, profile as P
    import canongraph.server as S
    if llm:
        _llm.set_endpoint(*llm)
    else:
        _llm.clear_endpoint()
    meta: Dict[str, Any] = {"home": home, "conductor": bool(llm), "corpora": {}}
    for corpus in (only or list(CORPORA)):
        src_root = os.path.join(run, "corpora", corpus)
        if not os.path.isdir(src_root):
            meta["corpora"][corpus] = {"skipped": "no corpus folder"}
            continue
        topo = (topologies or {}).get(corpus) or os.path.join(REPO, "topologies", "universal.yaml")
        P.create_profile(corpus, topology_src=topo)
        P.set_active_profile(corpus)
        S._reset_backend()
        t0 = time.monotonic()
        res: Dict[str, Any] = {"topology": os.path.basename(topo)}
        last_arrival = None
        for batch, files in _batches(run, corpus).items():
            if not files:
                continue
            if last_arrival is not None:          # keep the batches separate imports in the log
                wait = gap_s - (time.monotonic() - last_arrival)
                if wait > 0:
                    time.sleep(wait)
            failed, not_added = 0, {}
            for rel in files:
                dst = os.path.join(stage, corpus, rel)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(os.path.join(src_root, rel), dst)
                try:
                    r = S.ingest_file(dst)
                    if isinstance(r, dict) and r.get("reason_code") and not r.get("extracted"):
                        not_added[r["reason_code"]] = not_added.get(r["reason_code"], 0) + 1
                except Exception as exc:  # noqa: BLE001 - counted, never named
                    failed += 1
                    print(f"ingest failed ({type(exc).__name__})", file=sys.stderr)
            last_arrival = time.monotonic()
            S.wait_for_extraction(timeout)
            res[batch] = {"files": len(files), "failed": failed, "not_added": not_added}
        res["seconds"] = round(time.monotonic() - t0, 1)
        meta["corpora"][corpus] = res
        print("BUILT", corpus, json.dumps(res), flush=True)
    with open(os.path.join(home, f"build_meta_{int(time.time())}.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=1)
    return meta


MODEL_ID = "qwen3.5-4b-q4km"
MODEL_PATH = os.path.expanduser(
    f"~/Library/Application Support/com.canongraph.desktop/models/{MODEL_ID}.gguf")
LLAMA_DIR = os.path.expanduser("~/Applications/CanonGraph.app/Contents/Resources/llama")


def start_llama(log_path: str):
    """The app's local conductor model, started with the argv desktop/src-tauri/src/llm_server.rs
    uses (scripts/gate/llm.py). Returns (process, (url, key, model_id))."""
    import socket
    import subprocess
    import urllib.request
    with socket.socket() as so:
        so.bind(("127.0.0.1", 0))
        port = so.getsockname()[1]
    key = os.urandom(24).hex()
    argv = [os.path.join(LLAMA_DIR, "llama-server"), "--model", MODEL_PATH, "--host", "127.0.0.1",
            "--port", str(port), "--alias", MODEL_ID, "--ctx-size", "8192", "--n-gpu-layers", "999",
            "--parallel", "1", "--reasoning", "off", "--no-webui"]
    env = {"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", "/tmp"), "LLAMA_API_KEY": key}
    log = open(log_path, "ab")
    p = subprocess.Popen(argv, env=env, cwd=LLAMA_DIR, stdout=log, stderr=log, start_new_session=True)
    t0 = time.monotonic()
    while time.monotonic() - t0 < 300:
        if p.poll() is not None:
            raise SystemExit(f"llama-server exited {p.returncode}; see {log_path}")
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2)
            return p, (f"http://127.0.0.1:{port}", key, MODEL_ID)
        except OSError:
            time.sleep(0.5)
    p.terminate()
    raise SystemExit("llama-server not healthy after 300s")


def main(argv: Optional[List[str]] = None) -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["corpora", "memories"])
    ap.add_argument("--out", "--run", dest="run", required=True)
    ap.add_argument("--fund-corpus", default=DEFAULT_FUND)
    ap.add_argument("--home-name", default="main")
    ap.add_argument("--topologies", default=None, help="dir with <corpus>.yaml (arm D)")
    ap.add_argument("--only", default=None)
    ap.add_argument("--timeout", type=float, default=43200.0)
    ap.add_argument("--gap", type=float, default=610.0)
    ap.add_argument("--llm", action="store_true",
                    help="conductor ON: start the app's local model (qwen3.5-4b) for the build")
    a = ap.parse_args(argv)
    if a.cmd == "corpora":
        print(json.dumps(layout_corpora(a.run, a.fund_corpus), indent=1))
    else:
        topo = None
        if a.topologies:
            topo = {c: os.path.join(a.topologies, f"{c}.yaml") for c in CORPORA
                    if os.path.exists(os.path.join(a.topologies, f"{c}.yaml"))}
        only = a.only.split(",") if a.only else None
        proc, ep = (None, None)
        if a.llm:
            proc, ep = start_llama(os.path.join(a.run, f"llama_{a.home_name}.log"))
        try:
            print(json.dumps(build_memories(a.run, a.home_name, topo, only, a.timeout, llm=ep,
                                            gap_s=a.gap), indent=1))
        finally:
            if proc is not None:
                import signal
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except OSError:
                    pass


if __name__ == "__main__":
    main()
