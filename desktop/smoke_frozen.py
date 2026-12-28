"""Smoke-test the FROZEN sidecar — the binary the app ships, not the source tree.

    python desktop/smoke_frozen.py <path/to/cg-sidecar>

Six bugs in this project worked from source and silently degraded once frozen (a doubled snapshot
path, weights under a blob hash, a dev-only template resolver, stripped HF tree files, and the
spotter shipping gliner2 2.0 against a 1.3 test suite). None raised; each just made the app quietly
worse. The suite could not catch them because it never runs the frozen binary. This does.

It launches the binary in a throwaway CANONGRAPH_HOME, offline, with the same env the Tauri shell
sets, ingests one fixture document, and FAILS unless:
  - the document is chunked and indexed
  - the spotter ran (in the background — polled on /api/v1/extraction/status) and produced at
    least one proposal                                        (the extractor survived packaging)
  - search with rerank=true reports reranked=true            (the ONNX reranker survived packaging)
  - the first memory is the universal base ontology, and a CSV becomes a SQL table that the
    read-only query route sums with cell citations             (CG 2.1 zero-config + tables)
  - on macOS: an IMAGE-ONLY PDF (desktop/fixtures/scanned-2p.pdf) is read by OCR — the bundled
    `cg-ocr` helper was staged next to the engine and the frozen engine finds it. Skipped, loudly,
    elsewhere or with CG_SMOKE_SKIP_OCR=1.
  - cg54 Code Mode: `cg-sidecar jsbox` (the run_script worker) runs a script that makes a cg call,
    and on macOS reports the Seatbelt confinement in force          (quickjs + Seatbelt, frozen)

Standard library only, so it runs under any Python — it is a client of the binary, not an import of
the engine.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

FIXTURE = ("VELCO GmbH is a freight-routing company headquartered in Rotterdam. "
           "Maarten Op de Kamp is the CEO of VELCO GmbH.\n")
TABLE_FIXTURE = "Customer,Segment,ARR\nAcme,Enterprise,\"$1,200,000\"\nBolt,SMB,85000\n"
TOKEN = "smoke-token"
READY_TIMEOUT_S = 120
INGEST_TIMEOUT_S = 600   # first extraction loads ~800 MB of weights (in the background now)
SCAN_FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "scanned-2p.pdf")
# Lines on the fixture's two pages (tests/_scan_synth.py PAGE_ONE / PAGE_TWO): what OCR must find.
SCAN_EXPECT = ("Maria Jensen was appointed Chief Financial Officer",
               "Pieter de Vries leads the terminal modernisation project")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _post(port: int, path: str, body: dict, timeout: float) -> dict:
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": f"Bearer {TOKEN}", "content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def _get(port: int, path: str, timeout: float) -> dict:
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}",
                                 headers={"Authorization": f"Bearer {TOKEN}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def _wait_ready(port: int, proc: subprocess.Popen) -> None:
    deadline = time.monotonic() + READY_TIMEOUT_S
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise SystemExit(f"✗ sidecar exited early with code {proc.returncode}")
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/ready", timeout=2)
            return
        except (urllib.error.URLError, OSError):
            time.sleep(0.5)
    raise SystemExit(f"✗ sidecar not ready after {READY_TIMEOUT_S}s")


def _check_ocr(port: int, work: str, failures: list) -> str:
    """The scanned PDF must be ADDED (not refused as "no text"), and its words must be in it."""
    if sys.platform != "darwin" or os.environ.get("CG_SMOKE_SKIP_OCR") == "1":
        why = "not macOS" if sys.platform != "darwin" else "CG_SMOKE_SKIP_OCR=1"
        print(f"  · OCR check SKIPPED ({why}) — scans are UNVERIFIED in this build")
        return "OCR skipped"
    scan = os.path.join(work, "scanned-2p.pdf")
    shutil.copyfile(SCAN_FIXTURE, scan)
    out = _post(port, "/api/v1/ingest_file", {"path": scan}, INGEST_TIMEOUT_S)
    ocr = out.get("ocr") or {}
    if out.get("parser") != "pypdfium2":
        # Not an OCR failure, but found by this check: the frozen app reading PDFs with the
        # pypdf fallback means pypdfium2 was never bundled (it wasn't, until 2.1).
        failures.append(f"PDFs are read by {out.get('parser')!r}, not PDFium — pypdfium2 is not "
                        f"in the frozen engine")
    if not out.get("extracted") or ocr.get("status") != "ok":
        failures.append(f"the scanned PDF was not read by OCR — is cg-ocr staged next to the "
                        f"engine? {out}")
        return "OCR FAILED"
    doc = _get(port, "/api/v1/document/" + urllib.parse.quote(out["doc_id"], safe=""), 60)
    text = " ".join((doc.get("text") or "").split())
    missing = [s for s in SCAN_EXPECT if s not in text]
    if missing:
        failures.append(f"OCR text is missing {missing!r}: {text[:300]!r}")
        return "OCR FAILED"
    return f"OCR read {ocr.get('pages_ocr')} scanned pages"


def _check_import_queue(port: int, proc: subprocess.Popen, work: str, failures: list) -> None:
    second = os.path.join(work, "second.txt")
    with open(second, "w") as f:
        f.write("Harbor Analytics hired Maya Okonkwo as Chief Operating Officer in 2024. "
                "Harbor Analytics competes with Meridian Freight.")
    q = _post(port, "/api/v1/imports", {"paths": [second]}, 60)
    if q.get("queued") != 1:
        failures.append(f"the import queue did not take the file: {q}")
        return
    deadline = time.monotonic() + INGEST_TIMEOUT_S
    item, snap = {}, {}
    while time.monotonic() < deadline:
        snap = _get(port, "/api/v1/imports", 30)
        item = next((i for i in snap.get("items") or [] if i.get("name") == "second.txt"), {})
        if item.get("state") in ("done", "failed", "unchanged"):
            break
        time.sleep(1)
    if item.get("state") != "done" or (item.get("extraction") or {}).get("state") != "done":
        failures.append(f"the queued file was not read and extracted: {item}")
    workers = (snap.get("extraction") or {}).get("workers") or {}
    pids = {w.get("pid") for w in workers.values()}
    if not {"extract", "ingest"} <= set(workers) or proc.pid in pids:
        failures.append(f"extraction/import did not run in worker processes: {workers}")


def _check_jsbox(binary: str, failures: list) -> str:
    """Drive the frozen run_script worker over its JSON-lines protocol (the engine's side of it is
    canongraph/codemode/sandbox.py): one script, one `cg.*` round trip, the result, and Seatbelt."""
    job = {"op": "run", "code": "const r = await cg.echo({n: 41}); return {n: r.n + 1, today: TODAY}",
           "names": ["echo"], "now_ms": 1767225600000, "seed": 1, "allow_unconfined": False,
           "limits": {"cpu_s": 5, "wall_s": 30, "memory_mb": 64, "stack_kb": 1024,
                      "log_lines": 50, "log_chars": 4000, "max_calls": 10}}
    proc = subprocess.Popen([binary, "jsbox"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, cwd=tempfile.mkdtemp(prefix="cg-smoke-jsbox-"),
                            env={"PATH": "/usr/bin:/bin"})
    try:
        proc.stdin.write((json.dumps(job) + "\n").encode())
        proc.stdin.flush()
        msg = json.loads(proc.stdout.readline() or b"{}")
        if msg.get("op") == "calls":
            (cid, name, args), = msg["calls"]
            reply = [[cid, True, json.dumps({"n": json.loads(args)["n"]})]]
            proc.stdin.write((json.dumps({"op": "results", "results": reply}) + "\n").encode())
            proc.stdin.flush()
            msg = json.loads(proc.stdout.readline() or b"{}")
        if not msg.get("ok") or json.loads(msg.get("result") or "null") != {"n": 42,
                                                                             "today": "2026-01-01"}:
            failures.append(f"jsbox did not run the script: {msg}")
            return "jsbox FAILED"
        if sys.platform == "darwin" and msg.get("seatbelt") is not True:
            failures.append(f"jsbox ran without Seatbelt: {msg}")
            return "jsbox unconfined"
        return f"jsbox ok (seatbelt={msg.get('seatbelt')})"
    except Exception as exc:  # noqa: BLE001
        failures.append(f"jsbox: {type(exc).__name__}: {exc}; stderr: "
                        f"{(proc.stderr.read(2000) if proc.poll() is not None else b'').decode()}")
        return "jsbox FAILED"
    finally:
        proc.kill()
        proc.wait(timeout=10)


def main(binary: str) -> int:
    work = tempfile.mkdtemp(prefix="cg-smoke-")
    home, log_path = os.path.join(work, "home"), os.path.join(work, "sidecar.log")
    doc = os.path.join(work, "fixture.txt")
    with open(doc, "w") as f:
        f.write(FIXTURE)
    table_doc = os.path.join(work, "arr.csv")
    with open(table_doc, "w") as f:
        f.write(TABLE_FIXTURE)
    port = _free_port()
    env = {
        # Deliberately NOT the caller's environment: a dev shell's PYTHONPATH, HF_HOME or venv
        # would let the frozen binary borrow what it failed to bundle — the very thing under test.
        "PATH": "/usr/bin:/bin", "HOME": work, "CANONGRAPH_HOME": home,
        "CG_AUTH_TOKEN": TOKEN, "CG_SPOTTER": "on", "CG_INGEST_ROOTS": work,
        "HF_HUB_OFFLINE": "1", "PYTHONUNBUFFERED": "1", "CG_SPOTTER_BACKEND": "onnx",
    }
    failures = []
    ocr_note = "OCR not checked"
    jsbox_note = _check_jsbox(binary, failures)
    with open(log_path, "w") as log:
        proc = subprocess.Popen([binary, "--port", str(port)], env=env, stdout=log,
                                stderr=subprocess.STDOUT)
    try:
        _wait_ready(port, proc)
        t0 = time.monotonic()
        out = _post(port, "/api/v1/ingest_file", {"path": doc}, INGEST_TIMEOUT_S)
        took = time.monotonic() - t0
        print(f"  · ingest returned in {took:.1f}s (extraction {out.get('extraction')})")
        if not out.get("chunks_indexed"):
            failures.append(f"document was not indexed: {out}")
        # Extraction runs in the BACKGROUND now (Phase 3a): ingest returns `extraction: queued`
        # after parse/chunk/index/cite, and the spotter's result is read from the status route.
        # Polling it is also the packaging check: a model that fails to load in the frozen build
        # shows up as `skipped` with the load error as its reason, never as a silent empty queue.
        x = out.get("extraction") or {}
        sp = {}
        if x.get("status") not in ("queued", "running", "done"):
            failures.append(f"extraction was not queued: {x or out.get('spotted')}")
        else:
            deadline = time.monotonic() + INGEST_TIMEOUT_S
            row = {}
            while time.monotonic() < deadline:
                st = _get(port, "/api/v1/extraction/status", 30)
                row = next((d for d in st.get("documents") or [] if d.get("doc_id") == out.get("doc_id")), {})
                if row.get("state") in ("done", "failed", "skipped"):
                    break
                time.sleep(1)
            took = time.monotonic() - t0
            sp = {"proposals": row.get("proposals"), "auto_accepted": row.get("auto_accepted")}
            if row.get("state") != "done":
                failures.append(f"spotter did not run: state={row.get('state')!r} "
                                f"reason={row.get('reason')!r}")
            elif not row.get("proposals"):
                failures.append(f"spotter ran but proposed nothing: {row}")
        # The app's default embedder for NEW memories must be the one actually used — a silent
        # fallback to potion-base-8M would pass every other check here.
        want = os.environ.get("CG_SMOKE_EMBEDDER", "bge-small-en-v1.5")
        status = _get(port, "/api/v1/models/status", 30)
        got = ((status.get("embedder") or {}).get("identity") or {}).get("model") or ""
        if not got.endswith(want):
            failures.append(f"new memory did not use the default embedder {want}: "
                            f"{status.get('embedder')}")
        # CG 2.1 B1: zero-config default + tables that stay tables, through the frozen binary.
        topo = _get(port, "/api/v1/topology", 30)
        if (topo.get("vertical") or "") != "universal":
            failures.append(f"the first memory is not the universal ontology: "
                            f"{topo.get('vertical')!r}")
        tout = _post(port, "/api/v1/ingest_file", {"path": table_doc}, INGEST_TIMEOUT_S)
        created = ((tout.get("tables") or {}).get("created") or [])
        if not created:
            failures.append(f"the CSV did not become a table: {tout}")
        else:
            q = _post(port, "/api/v1/tables/query",
                      {"sql": f'SELECT SUM(arr) AS total FROM "{created[0]["sql_name"]}"'}, 30)
            row = (q.get("rows") or [{}])[0]
            if row.get("values") != [1285000] or not row.get("citations"):
                failures.append(f"table query wrong or uncited: {q}")
        # cg29: the app's import queue, read and extracted by WORKER PROCESSES of this same binary
        # (`cg-sidecar worker …`) — the frozen multi-process path, not a dev interpreter's.
        _check_import_queue(port, proc, work, failures)
        res = _post(port, "/api/v1/search", {"query": "who runs VELCO", "rerank": True}, 120)
        if not res.get("reranked"):
            failures.append(f"search did not rerank (reranked={res.get('reranked')!r})")
        if not res.get("passages"):
            failures.append("search returned no passages")
        ocr_note = _check_ocr(port, work, failures)
        # cg34: the health report, frozen
        hl = _get(port, "/api/v1/health", 60)
        if not isinstance(hl.get("nodes"), int) or "isolated_share" not in hl:
            failures.append(f"the health report is wrong: {hl}")
    except Exception as exc:  # noqa: BLE001
        failures.append(f"{type(exc).__name__}: {exc}")
        took = float("nan")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()

    if failures:
        print("  ✗ FROZEN SMOKE FAILED")
        for f in failures:
            print(f"    - {f}")
        print(f"    sidecar log: {log_path}")
        with open(log_path) as fh:
            tail = fh.read().splitlines()[-25:]
        print("    " + "\n    ".join(tail))
        return 1
    print(f"  ✓ frozen smoke: indexed, spotter proposed {sp['proposals']} "
          f"({sp.get('auto_accepted', 0)} auto-accepted), reranked — ingest {took:.1f}s; {ocr_note}; "
          f"{jsbox_note}")
    shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    sys.exit(main(sys.argv[1]))
