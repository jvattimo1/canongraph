"""Stage 9 (optional, --llm) — the local model tier against the frozen engine.

    python scripts/gate/llm.py --bin <frozen cg-sidecar> --llama-dir <.../llama> [--result out.json]

Starts llama-server exactly as desktop/src-tauri/src/llm_server.rs does (same argv; the API key
in LLAMA_API_KEY, never on the argv), registers it with the engine through /api/v1/llm/endpoint
(what the Rust shell does), ingests the e2e corpus and measures:
  * answer latency + grounding: /api/v1/answer on five questions (every written sentence must
    carry a citation; an answer marked insufficient is reported, not failed)
  * the conductor: extraction settles with the model filling relations/properties; a schema
    `design` job runs to completion and files proposals.
llama-server runs in its own process group and is ALWAYS stopped (finally + the atexit reaper).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from scripts.gate.common import (REPO, Checks, Engine, GateError, free_port, mktemp, need,  # noqa: E402
                                 spawn, stage_main, stop, tail)

MODEL_ID = "qwen3.5-4b-q4km"
MODEL = os.path.expanduser(f"~/Library/Application Support/com.canongraph.desktop/models/{MODEL_ID}.gguf")
QUESTIONS = ["Who is the CEO of Harbor Analytics?", "What is Harbor Analytics' ARR?",
             "Where is the platform team based?", "How big is the fleet routing software market?",
             "What did the board decide in Q2 2026?"]


def start_llama(llama_dir: str, model: str, log_path: str):
    port, key = free_port(), os.urandom(24).hex()
    argv = [os.path.join(llama_dir, "llama-server"), "--model", model, "--host", "127.0.0.1",
            "--port", str(port), "--alias", MODEL_ID, "--ctx-size", "8192", "--n-gpu-layers",
            "999", "--parallel", "1", "--reasoning", "off", "--no-webui"]
    env = {"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", "/tmp"), "LLAMA_API_KEY": key}
    p = spawn(argv, env=env, cwd=llama_dir, log_path=log_path)
    t0 = time.monotonic()
    while time.monotonic() - t0 < 300:
        if p.poll() is not None:
            raise GateError(f"llama-server exited {p.returncode}:\n{tail(log_path, 20)}")
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2)
            return p, port, key, time.monotonic() - t0
        except OSError:
            time.sleep(0.5)
    stop(p)
    raise GateError("llama-server not healthy after 300s")


def llm(checks: Checks, args) -> None:
    need(os.path.exists(os.path.join(args.llama_dir, "llama-server")), f"no llama-server in {args.llama_dir}")
    need(os.path.exists(args.model), f"no model at {args.model}")
    work = mktemp("cg-gate-llm-")
    log = args.log or os.path.join(work, "llama.log")
    p, port, key, took = start_llama(args.llama_dir, args.model, log)
    try:
        checks.ok("llama-server healthy", f"{took:.1f}s ({MODEL_ID})", llama_ready_s=round(took, 1))
        corpus = os.path.join(REPO, "desktop", "app", "e2e", "corpus")
        docs = []
        for f in sorted(os.listdir(corpus)):
            if not f.startswith("."):
                shutil.copy(os.path.join(corpus, f), os.path.join(work, f))
                docs.append(os.path.join(work, f))
        eng = Engine(binary=args.bin, python=args.python, ingest_roots=[work],
                     extra_env={"HF_HOME": args.hf_home} if args.hf_home else {},
                     log_path=args.engine_log)
        eng.start()
        try:
            ep = eng.post("/api/v1/llm/endpoint", {"url": f"http://127.0.0.1:{port}", "key": key,
                                                  "model_id": MODEL_ID})
            checks.expect("engine registered the local model", bool(ep.get("configured")),
                          json.dumps(ep)[:200])
            t0 = time.monotonic()
            for d in docs:
                eng.post("/api/v1/ingest_file", {"path": d}, timeout=900)
            with checks.step("extraction + conductor fill settle with the model on") as box:
                # (also: does the model's work SHOW? see "model-filed proposals" below)
                eng.wait_extraction_idle(timeout=2400)
                # `idle` covers the spotter; the model's fill runs AFTER it inside each document's
                # job (`conductor.state`), so wait for that too.
                deadline = time.monotonic() + 2400
                rows = []
                while time.monotonic() < deadline:
                    rows = eng.get("/api/v1/extraction/status").get("documents") or []
                    states = [((r.get("conductor") or {}).get("state")) for r in rows]
                    if all(x not in ("queued", "running", "pending") for x in states):
                        break
                    time.sleep(2)
                cstates = {}
                for r in rows:
                    k = (r.get("conductor") or {}).get("state")
                    cstates[k] = cstates.get(k, 0) + 1
                bad = [r["doc_id"] for r in rows if (r.get("conductor") or {}).get("state") == "failed"]
                need(not bad, f"conductor fill failed on {bad}")
                need(cstates.get("done"), f"the model filled nothing: conductor states {cstates}")
                props = eng.get("/api/v1/proposals?limit=1000").get("proposals") or []
                origins = {}
                for x in props:
                    origins[x.get("origin")] = origins.get(x.get("origin"), 0) + 1
                calls = (eng.get("/api/v1/models/status").get("llm") or {}).get("calls")
                box["detail"] = (f"{time.monotonic() - t0:.0f}s; conductor {cstates}; "
                                 f"{calls} model calls; proposals by origin {origins}")
                box["metrics"] = {"graph_ready_llm_s": round(time.monotonic() - t0, 1)}
            by_model = [x for x in props if x.get("origin") == "model" or x.get("model")
                        or str(x.get("basis") or "").startswith("model_")]
            checks.expect("the model's fill filed findings (model_extracted)", bool(by_model),
                          f"{len(by_model)} of {len(props)} proposals come from the model"
                          + ("" if by_model else f" after {calls} model calls — the fill ran but "
                             "nothing it produced reached the queue"))
            lat, ungrounded, insufficient, empty, n_sent, n_grounded = [], [], 0, [], 0, 0
            for q in QUESTIONS:
                t = time.monotonic()
                a = eng.post("/api/v1/answer", {"query": q}, timeout=600)
                lat.append(time.monotonic() - t)
                ans = a.get("answer") or {}
                if not ans:
                    empty.append(f"{q!r}: {a.get('reason')}")
                    continue
                sents = ans.get("sentences") or []
                if ans.get("insufficient"):
                    # its one sentence says what is MISSING — nothing to cite
                    insufficient += 1
                    continue
                n_sent += len(sents)
                n_grounded += ans.get("grounded_sentences") or 0
                if not any(s.get("citations") for s in sents):
                    empty.append(f"{q!r}: no cited sentence")
                for s in sents:
                    if not s.get("citations"):
                        ungrounded.append(f"{q!r}: {s.get('text', '')[:100]}")
            checks.metrics["answer_latency_s"] = {"p50": round(statistics.median(lat), 2),
                                                 "max": round(max(lat), 2)}
            checks.expect(f"answer: {len(QUESTIONS)} questions answered with citations", not empty,
                          f"p50 {statistics.median(lat):.1f}s, max {max(lat):.1f}s; {insufficient} "
                          f"insufficient; {n_grounded}/{n_sent} sentences pass the grounding check"
                          + (f"; FAILED: {empty}" if empty else ""),
                          answer_p50_s=round(statistics.median(lat), 2))
            checks.expect("answer: every written sentence carries a citation", not ungrounded,
                          "; ".join(ungrounded[:3]) or f"{n_sent} sentences", warn_only=True)
            checks.expect("answer latency (p50 ≤ 20 s; fail > 60 s)", statistics.median(lat) <= 60,
                          f"{statistics.median(lat):.1f}s",
                          warn_only=statistics.median(lat) <= 60 and statistics.median(lat) > 20)
            with checks.step("conductor: a schema design job runs and files proposals") as box:
                sub = eng.post("/api/v1/conductor/schema", {"mode": "design", "max_types": 8},
                               ok_codes=(200, 202))
                jid = sub.get("job_id") or (sub.get("job") or {}).get("job_id")
                need(jid, f"no job id: {sub}")
                deadline = time.monotonic() + 1200
                job = {}
                while time.monotonic() < deadline:
                    job = eng.get(f"/api/v1/conductor/jobs?job_id={jid}").get("job") or {}
                    if job.get("state") in ("done", "failed", "skipped"):
                        break
                    time.sleep(2)
                need(job.get("state") == "done", f"job ended {job.get('state')}: {json.dumps(job)[:300]}")
                box["detail"] = json.dumps(job.get("result") or job.get("report") or {})[:200]
        finally:
            eng.stop()
    finally:
        stop(p)
        checks.ok("llama-server stopped")


def _parser():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--bin")
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--llama-dir", required=True)
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--hf-home")
    ap.add_argument("--log")
    ap.add_argument("--engine-log")
    return ap


if __name__ == "__main__":
    stage_main(llm, _parser)
