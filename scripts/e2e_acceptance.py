"""The END-TO-END ACCEPTANCE run (cg35, Stage C item 4): one command, the whole pipeline, the
plan's scorecard.

    python scripts/e2e_acceptance.py --fast                       # the fictional room (minutes)
    python scripts/e2e_acceptance.py                              # fictional + wow (nightly/manual)
    python scripts/e2e_acceptance.py --folder PATH [--qa FILE]    # + a COPY of a real folder
    python scripts/e2e_acceptance.py --bin .../engine/cg-sidecar  # the FROZEN engine (default:
                                                                  # the dev engine, process mode)

THE PIPELINE, per data room, against an engine started the way the app starts it (desktop/sidecar.py
or the frozen `cg-sidecar`; cwd `/`; a minimal environment with a throwaway HOME and
CANONGRAPH_HOME; `CG_SPOTTER=on`; worker processes — `CG_EXTRACTION_MODE=process`):

  1. import     the room's files through the import queue (`POST /v1/imports`), timed until every
                file is searchable (or failed, with its reason)
  2. extract    background extraction until settled: the queue idle AND the batch-end passes run
                (the worker's `batch_pending` emptied, no task waiting)
  3. curate     (default on) the agent reviewer over MCP — `review_batch` → the DETERMINISTIC
                stand-in reviewer (scripts/eval/review_eval.py `standin`) → `review_decide`;
                `--reviewer none` skips it
  4. queues     Needs you and open conflicts, before and after curation (`review_batch` remaining)
  5. Q&A        the room's question set through the MCP tools, as an agent would (`tables` list →
                read/aggregate; `search`), scored for the right value AND a citation of the right
                document (and, for sheets, the cited cells re-read from the workbook)
  6. graph      lone-node share overall and by type (datasets excluded), edges/node, the largest
                component, property fill (scripts/eval/graph_quality.py `report_conn`, read-only
                on the memory's log); `GET /v1/graph/health` too when the engine has it
  7. database   the memory's files on disk after the engine stopped, and MB per MB of input
  8. queue      import rows per path, failures by reason (the 32k-row retry storm, if it returns)
  9. latency    the app's key routes polled DURING import + extraction: p50 / p95 per route; and a
                handful of accept/reject decisions timed afterwards
 10. re-import  the same folder again: every file unchanged → fast
 11. health     the engine's own monitor (`GET /v1/health`) when it has one

Every measure is judged against the plan's scorecard (docs/cg2/ACCEPTANCE_BASELINE.md lists them)
as PASS / WARN / FAIL (MANUAL where only a person can judge). Output: `scorecard.json` and
`scorecard.md` in `--out` (default `release-report/acceptance-<ts>/`, gitignored), and the
markdown on stdout. Exit 1 when any row FAILs (`--no-fail` to always exit 0).

PRIVACY. `--folder` is ALWAYS copied to a scratch directory first and the copy is what the engine
reads; the originals are never opened for writing. A report about a real folder holds counts and
question ids only — never file names, entity names or text. `--qa` (the real folder's questions
and gold) must live OUTSIDE the repository.

LOAD. The engine runs under `nice` with `CG_ONNX_THREADS` (default 4); nothing here writes under
~/.canongraph (refused).
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import glob
import json
import os
import re
import shutil
import sqlite3
import statistics
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "scripts"))
sys.path.insert(0, os.path.join(REPO, "scripts", "eval"))

from scripts.gate import common as C  # noqa: E402

WOW_CORPUS = os.path.join(REPO, "tests", "eval", "wow_corpus")
WOW_GOLD = os.path.join(REPO, "tests", "eval", "wow_corpus_gold.json")
GOLD_DIR = os.path.join(REPO, "tests", "eval", "graph_gold")       # cg40/A1: the tracked fictional golds
WOW_GRAPH_GOLD = os.path.join(GOLD_DIR, "wow")
GOLD_BASELINE = os.path.join(GOLD_DIR, "baseline.json")           # fictional headline numbers, counts only
GOLD_TOLERANCE = 0.02                                             # the plan: no headline metric may lose > 2 points
OWNER_HOME = os.path.realpath(os.path.expanduser("~/.canongraph"))

# ── the scorecard (docs/cg2/ACCEPTANCE_BASELINE.md; the plan's "Scorecard") ────────────────────
# (pass if <= / >=, warn line, fail beyond). Direction: "le" lower is better, "ge" higher is better.
PER_FILE_SEARCHABLE_S = 120.0 / 330      # the plan: ~330 files searchable in < 2 min
SCORECARD = {
    "searchable_s":        ("le", None, None, "Whole folder searchable after import "
                                              "(< 2 min for ~330 files, scaled per file)"),
    "reimport_s":          ("le", 5.0, 15.0, "Re-import with no changes (< 5 s)"),
    "needs_you":           ("le", 50, 150, "Needs you after curation (<= ~50)"),
    "open_conflicts":      ("manual", None, None, "Open conflicts after curation (only genuine "
                                                  "disagreements, hand-judged precision >= 80%)"),
    "fact_precision":      ("ge", 0.95, 0.85, "Fact precision (>= 95%; the wow gold's relation "
                                              "precision where a gold exists, else hand-judged)"),
    "lone_share":          ("le", 0.10, 0.20, "Lone-node share excluding datasets (< 10%)"),
    "qa_score":            ("ge", 0.90, 0.75, "Diligence Q&A correct with correct citations "
                                              "(>= 90%)"),
    "route_p95_s":         ("le", 1.0, 3.0, "Every screen p95 during import (< 1 s)"),
    "decision_p95_s":      ("le", 0.30, 1.0, "Accept/reject decisions p95 (< 300 ms)"),
    "db_mb_per_input_mb":  ("le", 15.0, 40.0, "Database size proportional to content "
                                              "(MB on disk per MB of input, >= 1 MB)"),
    "rows_per_path_max":   ("le", 1, 3, "Import queue: one row per file (no retry storm)"),
    "unexpected_failures": ("le", 0, 0, "Import failures beyond the known-bad files"),
    "extraction_settled":  ("ge", 1, 1, "Extraction and the batch-end passes settled"),
    "health_problems":     ("le", 0, 2, "The engine's health monitor raises no problem"),
}

# Rows that are the plan's TARGETS rather than regression guards: FAIL on the scorecard, a WARN in
# the release gate's checks (`--result`) until the product meets them.
GATE_TARGETS = {"lone_share", "fact_precision", "needs_you"}

ROUTES = [  # what the app polls (desktop/app/src/lib/api.ts) — GET path, or ("POST", path, body)
    ("status", "GET", "/api/v1/memory_status", None),
    ("imports", "GET", "/api/v1/imports", None),
    ("extraction", "GET", "/api/v1/extraction/status", None),
    ("documents", "GET", "/api/v1/documents?limit=200", None),
    ("graph", "GET", "/api/v1/viewdata?limit=400", None),
    ("needs_you", "GET", "/api/v1/proposals?status=pending&limit=50", None),
    ("needs_you_facets", "GET", "/api/v1/proposals?status=pending&facets=1&limit=50", None),
    ("conflicts", "GET", "/api/v1/conflicts?limit=200&collapse=1&questions=1", None),
    ("activity", "GET", "/api/v1/activity?limit=20", None),
    ("schema", "GET", "/api/v1/schema", None),
    ("search", "POST", "/api/v1/search", {"query": "annual recurring revenue by product",
                                          "top_k": 5}),
]


def judge(key: str, value: Any, *, budget: Optional[float] = None) -> str:
    if value is None:
        return "N/A"
    direction, ok, warn, _label = SCORECARD[key]
    if direction == "manual":
        return "MANUAL"
    if budget is not None:
        ok, warn = budget, budget * 2
    if direction == "le":
        return "PASS" if value <= ok else ("WARN" if value <= warn else "FAIL")
    return "PASS" if value >= ok else ("WARN" if value >= warn else "FAIL")


# ── the engine, started like the app starts it ───────────────────────────────────────────────

class AppEngine(C.Engine):
    """`scripts/gate/common.Engine` (throwaway HOME + CANONGRAPH_HOME, generated token, minimal
    env, own process group) with what the APP does on top: cwd `/`, worker processes, and the
    harness's load limits (nice, ONNX threads)."""

    def __init__(self, *, threads: int, nice: int, **kw):
        extra = kw.pop("extra_env", {}) or {}
        extra.setdefault("CG_EXTRACTION_MODE", "process")
        extra.setdefault("CG_ONNX_THREADS", str(threads))
        extra.setdefault("OMP_NUM_THREADS", str(threads))
        extra.setdefault("CG_HEALTH_INTERVAL", "15")
        wrap = ["/usr/bin/nice", "-n", str(nice)] if nice else []
        super().__init__(extra_env=extra, wrap=wrap, **kw)
        if os.path.realpath(self.cg_home).startswith(OWNER_HOME):
            raise SystemExit("refusing to run an acceptance memory inside ~/.canongraph")

    def start(self, timeout: float = 240) -> "AppEngine":
        if self.binary:
            cmd = [self.binary, "--port", str(self.port)]
        else:
            cmd = [self.python or sys.executable, os.path.join(REPO, "desktop", "sidecar.py"),
                   "--port", str(self.port)]
        t0 = time.monotonic()
        self.proc = C.spawn(self.wrap + cmd, env=self.env, cwd="/", log_path=self.log_path)
        while time.monotonic() - t0 < timeout:
            if self.proc.poll() is not None:
                raise C.GateError(f"engine exited early ({self.proc.returncode}):\n"
                                  f"{C.tail(self.log_path, 25)}")
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{self.port}/ready", timeout=2)
                self.ready_ms = round((time.monotonic() - t0) * 1000)
                return self
            except (urllib.error.URLError, OSError):
                time.sleep(0.25)
        raise C.GateError(f"engine not ready after {timeout}s:\n{C.tail(self.log_path, 25)}")

    def raw(self, method: str, path: str, body: Any = None, timeout: float = 60
            ) -> Tuple[int, Any, float]:
        """(status, json, seconds) — never raises on an HTTP status."""
        url = f"http://127.0.0.1:{self.port}{path}"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}", "content-type": "application/json"})
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw, code = r.read(), r.status
        except urllib.error.HTTPError as e:
            raw, code = e.read(), e.code
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            return 0, {"error": f"{type(e).__name__}"}, time.perf_counter() - t0
        secs = time.perf_counter() - t0
        try:
            return code, (json.loads(raw) if raw else {}), secs
        except ValueError:
            return code, {}, secs


# ── MCP: the agent's door (streamable HTTP on the same engine, the same token) ────────────────

class MCPAgent:
    """A synchronous MCP client (a background event loop) — what sheets_eval's question plans call
    as `a.tables(...)` / `a.search(...)`. Every call is a real MCP `tools/call`."""

    def __init__(self, eng: AppEngine, call_timeout: float = 900):
        self.call_timeout = call_timeout
        self.url = f"http://127.0.0.1:{eng.port}/mcp"
        self.headers = {"Authorization": f"Bearer {eng.token}"}
        self.calls: List[Tuple[str, Dict]] = []
        self.loop = asyncio.new_event_loop()
        self._t = threading.Thread(target=self.loop.run_forever, name="mcp-client", daemon=True)
        self._t.start()
        self._session = None
        self._stack = None
        self._run(self._open())

    def _run(self, coro, timeout: float = 600):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    async def _open(self):
        from contextlib import AsyncExitStack
        from mcp import ClientSession
        from mcp.client.streamable_http import streamablehttp_client
        self._stack = AsyncExitStack()
        read, write, _sid = await self._stack.enter_async_context(
            streamablehttp_client(self.url, headers=self.headers, timeout=120,
                                  sse_read_timeout=600))
        self._session = await self._stack.enter_async_context(ClientSession(read, write))
        await self._session.initialize()
        tools = await self._session.list_tools()
        self.tools = sorted(t.name for t in tools.tools)

    async def _call(self, name: str, args: Dict) -> Any:
        res = await self._session.call_tool(name, args)
        if getattr(res, "structuredContent", None):
            sc = res.structuredContent
            return sc.get("result", sc) if isinstance(sc, dict) and set(sc) == {"result"} else sc
        for c in res.content or []:
            txt = getattr(c, "text", None)
            if txt:
                try:
                    return json.loads(txt)
                except ValueError:
                    return {"error": txt[:300]} if res.isError else {"text": txt}
        return {}

    def call(self, name: str, **args) -> Any:
        args = {k: v for k, v in args.items() if v is not None}
        self.calls.append((name, args))
        t0 = time.monotonic()
        try:
            return self._run(self._call(name, args), timeout=self.call_timeout)
        finally:
            self.slowest = max(getattr(self, "slowest", (0.0, "")),
                               (round(time.monotonic() - t0, 1), name))

    # the sheets_eval Agent surface
    def tables(self, **kw) -> Dict:
        """`tables` as a tool when the server lists it (CG_MCP_TOOLS=full), otherwise — the default
        lean surface, what ships — `cg.tables(...)` inside run_script, returning only what the
        harness reads (a read is paged so each page fits run_script's result cap)."""
        if "tables" in (self.tools or []) or "run_script" not in (self.tools or []):
            return self.call("tables", **kw)
        kw = {k: v for k, v in kw.items() if v is not None}
        if kw.get("op") != "read":
            return self._script_tables(kw, "return await cg.tables(%s)")
        want = int(kw.get("limit") or 400)
        offset, page = int(kw.get("offset") or 0), 100
        out: Dict[str, Any] = {"columns": [], "rows": []}
        while len(out["rows"]) < want:
            spec = dict(kw, offset=offset, limit=min(page, want - len(out["rows"])))
            r = self._script_tables(
                spec, "const r = await cg.tables(%s); return {columns: r.columns || [], "
                      "rows: (r.rows || []).map(x => ({values: x.values, "
                      "cited: !!(x.cells || x.citations)}))}")
            if r.get("truncated") and page > 5:
                page //= 2                   # the page did not fit the result cap: smaller pages
                continue
            if "error" in r or not isinstance(r.get("rows"), list):
                return r if not out["rows"] else out
            out["columns"] = r.get("columns") or out["columns"]
            for row in r["rows"]:
                out["rows"].append({"values": row.get("values"),
                                    **({"citations": True} if row.get("cited") else {})})
            if len(r["rows"]) < spec["limit"]:
                break
            offset += len(r["rows"])
        return out

    def _script_tables(self, spec: Dict, template: str) -> Dict:
        res = self.call("run_script", code=template % json.dumps(spec))
        if not isinstance(res, dict):
            return {"error": f"run_script returned {type(res).__name__}"}
        if res.get("error"):
            return {"error": res["error"]}
        if res.get("truncated"):
            return {"truncated": True}
        return res.get("result") if isinstance(res.get("result"), dict) else {}

    def search(self, q: str, k: int = 5) -> Dict:
        return self.call("search", query=q, top_k=k)

    def top(self, question: str) -> Optional[Dict]:
        hits = self.tables(op="list", query=question, limit=5).get("tables") or []
        return hits[0] if hits else None

    def close(self):
        async def _close():
            if self._stack is not None:
                await self._stack.aclose()
        try:
            self._run(_close(), timeout=30)
        except Exception:  # noqa: BLE001
            pass
        self.loop.call_soon_threadsafe(self.loop.stop)


# ── value matching for prose / real-folder questions ─────────────────────────────────────────

_NUM = re.compile(r"(?<![\w.])[-+]?\$?\s?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?\s?(bn|billion|m|mn|"
                  r"million|k|thousand)?(?![\w])", re.I)
_SCALE = {"k": 1e3, "thousand": 1e3, "m": 1e6, "mn": 1e6, "million": 1e6, "bn": 1e9,
          "billion": 1e9}


def numbers_in(text: str) -> List[float]:
    out = []
    for m in _NUM.finditer(text or ""):
        whole, frac, suf = m.group(1).replace(",", ""), m.group(2), (m.group(3) or "").lower()
        v = float(f"{whole}.{frac}" if frac else whole)
        out.append(v * _SCALE.get(suf, 1.0))
    return out


def number_matches(gold: float, found: List[float]) -> bool:
    """A stated number equals the gold within rounding — `$55.6m` matches 55,600,000 and 55.6;
    `180,609` matches 180609; an unscaled table cell of 4,512,000 matches a gold of 4.5e6 to 2 sf
    only when the gold itself was given that coarsely (relative tolerance 1%)."""
    for v in found:
        for scale in (1.0, 1e3, 1e6, 1e-3, 1e-6):
            x = v * scale
            if gold and abs(x - gold) <= max(0.5, abs(gold) * 0.01):
                return True
    return False


def text_matches(item: Dict, text: str) -> bool:
    low = " ".join((text or "").split()).casefold()
    if any(" ".join(t.split()).casefold() not in low for t in item.get("text") or []):
        return False
    golds = item.get("numbers") or []
    if golds:
        found = numbers_in(text)
        if item.get("all_numbers"):
            return all(number_matches(float(g), found) for g in golds)
        return any(number_matches(float(g), found) for g in golds)
    return True


def _doc_ok(item: Dict, doc_id: Optional[str], source: Optional[str] = None) -> bool:
    pats = item.get("docs") or []
    if not pats:
        return bool(doc_id)
    hay = f"{doc_id or ''} {source or ''}".casefold()
    return any(p.casefold() in hay for p in pats)


def lookup(a: MCPAgent, item: Dict, k: int = 8) -> Dict[str, Any]:
    """An agent answering one factual question with the MCP tools: search first (the top passages);
    then the tables the question ranks highest (read their rows). Correct = a passage or a table
    row states the gold; cited = that passage/row cites a document (one of `docs` when given)."""
    rec: Dict[str, Any] = {"id": item["id"], "correct": False, "cited": False}
    r = a.search(item["q"], k)
    for i, p in enumerate(r.get("passages") or []):
        if text_matches(item, p.get("text") or ""):
            rec.update(correct=True, via="search", rank=i + 1,
                       cited=bool(p.get("chunk_id")) and _doc_ok(item, p.get("doc_id"),
                                                                 p.get("source")))
            if rec["cited"]:
                return rec
    if item.get("search_only"):
        return rec
    hits = (a.tables(op="list", query=item["q"], limit=3) or {}).get("tables") or []
    for t in hits[:3]:
        rd = a.tables(op="read", table=t["table"], limit=400) or {}
        cols = rd.get("columns") or []
        for row in rd.get("rows") or []:
            text = " | ".join(f"{c}: {v}" for c, v in zip(cols, row.get("values") or []))
            if text_matches(item, text):
                cited = bool(row.get("cells") or row.get("citations")) and \
                    _doc_ok(item, t.get("doc_id"), t.get("source"))
                rec.update(correct=True, via="tables", cited=cited)
                if cited:
                    return rec
    return rec


# ── the run, one data room ────────────────────────────────────────────────────────────────────

class Room:
    def __init__(self, name: str, docs: str, *, truth: Optional[Dict] = None, kind: str = "",
                 qa: Optional[List[Dict]] = None, private: bool = False,
                 gold: Optional[str] = None):
        self.name, self.docs, self.truth, self.kind = name, docs, truth, kind
        self.qa, self.private = qa, private
        self.gold = gold        # a graph_gold directory: the memory is scored against it after extraction


def _files(folder: str) -> List[str]:
    out = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for f in sorted(files):
            if not f.startswith(".") and not f.startswith("~$"):
                out.append(os.path.join(root, f))
    return out


class Sampler(threading.Thread):
    """Polls the app's key routes, one at a time, round-robin, while the import runs."""

    def __init__(self, eng: AppEngine, gap: float = 0.4):
        super().__init__(name="latency-sampler", daemon=True)
        self.eng, self.gap = eng, gap
        self.stop_ev = threading.Event()
        self.samples: Dict[str, List[float]] = {r[0]: [] for r in ROUTES}
        self.codes: Dict[str, Dict[int, int]] = {r[0]: {} for r in ROUTES}

    def run(self):
        i = 0
        while not self.stop_ev.is_set():
            name, method, path, body = ROUTES[i % len(ROUTES)]
            code, _out, secs = self.eng.raw(method, path, body, timeout=60)
            self.samples[name].append(secs)
            self.codes[name][code] = self.codes[name].get(code, 0) + 1
            i += 1
            self.stop_ev.wait(self.gap)

    def report(self) -> Dict[str, Any]:
        out = {}
        for k, v in self.samples.items():
            if not v:
                continue
            s = sorted(v)
            out[k] = {"n": len(s), "p50": round(statistics.median(s), 3),
                      "p95": round(s[min(len(s) - 1, int(round(0.95 * (len(s) - 1))))], 3),
                      "max": round(s[-1], 3),
                      "non_200": sum(n for c, n in self.codes[k].items() if c != 200)}
        return out


def _job_db(eng: AppEngine) -> Optional[str]:
    c = glob.glob(os.path.join(eng.cg_home, "*", "extraction_jobs.sqlite"))
    return c[0] if c else None


def _memory_dir(eng: AppEngine) -> Optional[str]:
    c = glob.glob(os.path.join(eng.cg_home, "*", "log.sqlite"))
    return os.path.dirname(c[0]) if c else None


def _batch_state(eng: AppEngine) -> Dict[str, Any]:
    p = _job_db(eng)
    if not p:
        return {"batch_pending": 0, "tasks": 0}
    try:
        con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
        r = con.execute("SELECT value FROM control WHERE key='batch_pending'").fetchone()
        pend = len(json.loads(r[0]) or []) if r and r[0] else 0
        tasks = con.execute("SELECT COUNT(*) FROM task WHERE state IN ('queued','running')"
                            ).fetchone()[0]
        con.close()
        return {"batch_pending": pend, "tasks": tasks}
    except (sqlite3.Error, ValueError, TypeError):
        return {"batch_pending": -1, "tasks": -1}


def import_and_wait(eng: AppEngine, paths: List[str], timeout: float) -> Dict[str, Any]:
    t0 = time.monotonic()
    code, out, _s = eng.raw("POST", "/api/v1/imports", {"paths": paths}, timeout=120)
    if code != 200:
        raise C.GateError(f"POST /v1/imports -> {code}: {json.dumps(out)[:300]}")
    ids = out.get("ids") or []
    snap: Dict[str, Any] = {}
    while time.monotonic() - t0 < timeout:
        q = ",".join(map(str, ids))
        code, snap, _s = eng.raw("GET", f"/api/v1/imports?ids={q}", timeout=60)
        if code == 200:
            states = [it["state"] for it in snap.get("items") or []]
            if states and all(s not in ("queued", "reading") for s in states):
                break
        time.sleep(0.5)
    else:
        raise C.GateError(f"import did not finish in {timeout}s")
    return {"seconds": round(time.monotonic() - t0, 1), "enqueue": out, "snapshot": snap}


def wait_settled(eng: AppEngine, timeout: float) -> Dict[str, Any]:
    t0 = time.monotonic()
    calm = 0
    st: Dict[str, Any] = {}
    while time.monotonic() - t0 < timeout:
        code, st, _s = eng.raw("GET", "/api/v1/extraction/status", timeout=60)
        bs = _batch_state(eng)
        if code == 200 and st.get("idle") and bs["batch_pending"] == 0 and bs["tasks"] == 0:
            calm += 1
            if calm >= 3:          # three calm polls (> CG_BATCH_SETTLE) — the passes ran
                return {"settled": True, "seconds": round(time.monotonic() - t0, 1),
                        "counts": st.get("counts")}
        else:
            calm = 0
        time.sleep(2.0)
    return {"settled": False, "seconds": round(time.monotonic() - t0, 1),
            "counts": st.get("counts"), "batch": _batch_state(eng)}


def queue_counts(a: MCPAgent, eng: AppEngine) -> Dict[str, Any]:
    """What a PERSON is left with: every pending finding (an agent's `unsure` stays pending for
    the person — `include_reviewed`), and the open conflict QUESTIONS the Conflicts screen asks
    (one per entity and measure)."""
    p = a.call("review_batch", item="proposals", size=1, include_reviewed=True)
    code, cf, _s = eng.raw("GET", "/api/v1/conflicts?limit=1&questions=1", timeout=300)
    return {"needs_you": p.get("remaining"),
            "open_conflicts": cf.get("question_total") if code == 200 else None,
            "open_conflict_pairs": cf.get("total") if code == 200 else None}


def curate(a: MCPAgent, budget_s: float = 1800, budget_calls: int = 60) -> Dict[str, Any]:
    """The deterministic stand-in reviewer over MCP: the same loop the /canongraph:review skill
    runs, with rules instead of a model (scripts/eval/review_eval.py `standin`)."""
    from review_eval import standin
    tot: Dict[str, Any] = {"batches": 0, "decided": 0, "applied": 0, "held": 0, "unsure": 0,
                           "failed": 0, "batch_call_s": [], "decide_call_s": [],
                           "budget_exhausted": False}
    seen: set = set()
    t_start = time.monotonic()
    for item in ("proposals", "conflicts"):
        run_id = None
        for _ in range(budget_calls):
            if time.monotonic() - t_start > budget_s:
                tot["budget_exhausted"] = True
                break
            t0 = time.monotonic()
            b = a.call("review_batch", item=item, size=50)
            tot["batch_call_s"].append(round(time.monotonic() - t0, 1))
            items = [it for g in b.get("groups") or [] for it in g.get("items") or []
                     if it.get("id") not in seen]
            if b.get("error") or not items:
                break
            run_id = run_id or b.get("run_id")
            seen.update(it["id"] for it in items)
            # a grouped conflict (one per entity + measure) is decided like one conflict
            dec = standin([{**it, "item": "conflict"} if it.get("item") == "conflict_group"
                           else it for it in items])
            t0 = time.monotonic()
            r = a.call("review_decide", decisions=dec, run_id=run_id, model="standin")
            tot["decide_call_s"].append(round(time.monotonic() - t0, 1))
            tot["batches"] += 1
            tot["decided"] += len(dec)
            for k in ("applied", "held", "unsure", "failed"):
                tot[k] += int(r.get(k) or 0)
    return tot


def run_qa(a: MCPAgent, room: Room) -> Dict[str, Any]:
    results = []
    if room.kind == "fictional":
        from tests.eval import sheets_eval as SE  # its question plans, its scoring
        truth, docs = room.truth, room.docs
        for item in SE.QUESTIONS:
            rec: Dict[str, Any] = {"id": item["id"]}
            try:
                if item.get("prose"):
                    got, res = item["plan"](a, None)
                    p = (res.get("passages") or [{}])[0]
                    rec.update(correct=bool(got), cited=bool(p.get("chunk_id")) and
                               p.get("doc_id") == truth["files"][item["file"]])
                else:
                    t = a.top(item["q"])
                    fname = truth["files"][item["file"]]
                    copies = (truth.get("copies") or {}).get(fname) or []
                    qtruth = truth
                    if t and t.get("doc_id") in copies:
                        # a byte-identical copy (a "- Copy" export) states the same cells: its
                        # citation is a correct one — counted apart, it is what Stage B folds
                        fname = t["doc_id"]
                        qtruth = {**truth, "files": {**truth["files"], item["file"]: fname}}
                        rec["from_copy"] = True
                    alt = item.get("alt")
                    if alt and t and t["doc_id"] == fname and t.get("sheet") == alt["sheet"]:
                        item = {**item, **alt}
                    found = bool(t and t["doc_id"] == fname and
                                 (not item.get("sheet") or t.get("sheet") == item["sheet"]))
                    if not found:
                        rec.update(correct=False, cited=False, why="wrong top table")
                    else:
                        got, res = item["plan"](a, t)
                        if res.get("error"):
                            rec.update(correct=False, cited=False, why=str(res["error"])[:200])
                        else:
                            rec["correct"] = SE._matches(got, item["gold"](truth))
                            ok, why = SE._check_citations(res, item, qtruth, docs)
                            rec["cited"] = ok
                            if not ok:
                                rec["why"] = why
            except Exception as e:  # noqa: BLE001 — a crash is a failed question
                rec.update(correct=False, cited=False, why=f"{type(e).__name__}: {e}"[:200])
            results.append(rec)
        for item in truth.get("prose_qa") or []:
            try:
                results.append(lookup(a, {**item, "search_only": True}))
            except Exception as e:  # noqa: BLE001
                results.append({"id": item["id"], "correct": False, "cited": False,
                                "why": f"{type(e).__name__}"})
    elif room.qa:
        for item in room.qa:
            try:
                results.append(lookup(a, item))
            except Exception as e:  # noqa: BLE001
                results.append({"id": item["id"], "correct": False, "cited": False,
                                "why": f"{type(e).__name__}"})
    if not results:
        return {"questions": 0, "score": None, "results": []}
    for r in results:
        r["passed"] = bool(r.get("correct") and r.get("cited"))
        if room.private:
            r.pop("why", None)     # a private room's report holds ids and booleans only
    n = len(results)
    return {"questions": n, "passed": sum(r["passed"] for r in results),
            "answered_from_copy": sum(bool(r.get("from_copy")) for r in results),
            "correct": sum(bool(r.get("correct")) for r in results),
            "cited": sum(bool(r.get("cited")) for r in results),
            "score": round(sum(r["passed"] for r in results) / n, 3), "results": results}


DATASET_TYPES = {"dataset", "table", "spreadsheet", "sheet", "document"}


def graph_health(eng: AppEngine, room: Room) -> Dict[str, Any]:
    from graph_quality import report_conn, wow_score_rows, _props
    md = _memory_dir(eng)
    if not md:
        return {"error": "no memory"}
    con = sqlite3.connect(f"file:{os.path.join(md, 'log.sqlite')}?mode=ro", uri=True, timeout=30)
    try:
        rep = report_conn(con)
        by = rep.get("by_type") or {}
        n = sum(v["nodes"] for t, v in by.items() if t not in DATASET_TYPES)
        iso = sum(v["isolated"] for t, v in by.items() if t not in DATASET_TYPES)
        out = {"nodes": rep["nodes"], "edges": rep["edges"],
               "lone_share": round(iso / n, 3) if n else None,
               "lone_share_all": rep.get("isolated_share"),
               "lone_by_type": {t: {"nodes": v["nodes"], "lone": v["isolated"]}
                                for t, v in by.items()},
               "edges_per_node": rep.get("edges_per_node"),
               "largest_component_share": rep.get("largest_component_share"),
               "components": rep.get("components"),
               "property_fill": rep.get("property_fill"),
               "pending_by_kind": rep.get("pending_proposals"),
               "documents": rep.get("documents")}
        if room.kind == "wow":
            gold = json.load(open(WOW_GOLD, encoding="utf-8"))
            ents = [{"entity_id": r[0], "entity_type": r[1],
                     "name": _props(r[3]).get("name") or r[2], "properties": _props(r[3]),
                     "demoted": bool(r[4])} for r in con.execute(
                "SELECT entity_id, entity_type, natural_key, properties, demoted FROM entity")]
            rels = [{"rel_key": r[0], "from_entity_id": r[1], "to_entity_id": r[2],
                     "demoted": bool(r[3])} for r in con.execute(
                "SELECT rel_key, from_entity_id, to_entity_id, demoted FROM relationship")]
            w = wow_score_rows(ents, rels, gold)
            w["relations"].pop("wrong_list", None)
            out["wow"] = w
    finally:
        con.close()
    # cg34/curate's graph-health report, when this engine has it: carried alongside, not merged
    code, eng_rep, _s = eng.raw("GET", "/api/v1/graph/health", timeout=120)
    if code == 200:
        out["engine_report"] = eng_rep
    return out


# headline metrics of the gold table: (key, label, higher_is_better, getter over graph_gold's summary)
def _ratio(a, b):
    return round(a / b, 3) if b else None


def _table_entity_precision(t: Dict[str, Any]) -> Optional[float]:
    good = t.get("entity_gold", 0) + t.get("entity_acceptable", 0)
    return _ratio(good, good + t.get("entity_junk", 0) + t.get("entity_other", 0))


HEADLINES = [
    ("entity_p", "entity precision", True, lambda s: s["entity"]["precision"]),
    ("entity_r", "entity recall", True, lambda s: s["entity"]["recall"]),
    ("type_acc", "entity type accuracy", True, lambda s: s["entity"]["type_accuracy"]),
    ("relation_p", "relation precision", True, lambda s: s["relation"]["precision"]),
    ("relation_r", "relation recall", True, lambda s: s["relation"]["recall"]),
    ("metric_strict_r", "metric recall, strict", True, lambda s: s["metric"]["recall_strict"]),
    ("metric_loose_r", "metric recall, loose", True, lambda s: s["metric"]["recall_loose"]),
    ("header_acc", "table header accuracy", True, lambda s: s["table"]["header_accuracy"]),
    ("table_entity_p", "table entity precision", True, lambda s: _table_entity_precision(s["table"])),
    ("lone_share", "lone-node share", False, lambda s: s["lone_share"]),
    ("duplicates", "duplicate gold nodes", False, lambda s: s["entity"]["duplicate_nodes"]),
    ("pending", "pending findings", False, lambda s: s["findings"].get("pending", 0)),
]


def headline(summary: Dict[str, Any]) -> Dict[str, Any]:
    out = {}
    for key, _label, _hi, get in HEADLINES:
        try:
            out[key] = get(summary)
        except (KeyError, TypeError):
            out[key] = None
    return out


def gold_score(eng: AppEngine, room: Room) -> Dict[str, Any]:
    """Score the memory the room just built against its gold (scripts/eval/graph_gold.py). Counts
    only — never a name — so a real folder's scorecard stays shareable."""
    import graph_gold as GG
    md = _memory_dir(eng)
    if not md:
        return {"error": "no memory"}
    res = GG.score(GG.dump(md), GG.load_gold(room.gold), folder=room.docs, names=False)
    summary = res["summary"]
    per_path = summary.pop("per_path", [])
    return {"summary": summary, "headline": headline(summary), "per_path": per_path}


def gold_regressions(room_name: str, gold: Dict[str, Any]) -> List[Tuple[str, str, Any, Any]]:
    """Headline metrics that lost more than GOLD_TOLERANCE against tests/eval/graph_gold/baseline.json
    (fictional rooms only; a missing baseline or metric judges nothing)."""
    try:
        base = json.load(open(GOLD_BASELINE, encoding="utf-8")).get(room_name) or {}
    except (OSError, ValueError):
        return []
    now = gold.get("headline") or {}
    bad = []
    for key, label, higher, _get in HEADLINES:
        b, v = base.get(key), now.get(key)
        if b is None or v is None:
            continue
        slack = GOLD_TOLERANCE if key not in ("duplicates", "pending") else 0
        if (higher and v < b - slack) or (not higher and v > b + slack):
            bad.append((key, label, b, v))
    return bad


def queue_health(snap: Dict[str, Any], expected_fail: List[str], private: bool
                 ) -> Dict[str, Any]:
    items = snap.get("items") or []
    per_path: Dict[str, int] = {}
    reasons: Dict[str, int] = {}
    failed_names = []
    attempts = 0
    for it in items:
        per_path[it["path"]] = per_path.get(it["path"], 0) + 1
        attempts = max(attempts, int(it.get("attempts") or 0))
        if it["state"] == "failed":
            reasons[it.get("reason_code") or "unknown"] = \
                reasons.get(it.get("reason_code") or "unknown", 0) + 1
            failed_names.append(os.path.basename(it["path"]))
    unexpected = sorted(set(failed_names) - set(expected_fail))
    missing = sorted(set(expected_fail) - set(failed_names))
    out = {"rows": len(items), "paths": len(per_path),
           "rows_per_path_max": max(per_path.values()) if per_path else 0,
           "attempts_max": attempts, "failed": len(failed_names), "failures_by_reason": reasons,
           "states": snap.get("counts"), "unexpected_failures": len(unexpected),
           "expected_failures_missing": len(missing)}
    if not private:
        out["unexpected_failed_files"] = unexpected
        out["expected_but_imported"] = missing
    return out


def decisions_latency(eng: AppEngine, n: int = 6) -> Dict[str, Any]:
    code, body, _s = eng.raw("GET", "/api/v1/proposals?status=pending&limit=40", timeout=120)
    rows = (body.get("proposals") or []) if code == 200 else []
    times = []
    for i, r in enumerate(rows[:n]):
        route = "/api/v1/proposals/accept" if i % 2 == 0 else "/api/v1/proposals/reject"
        c, _o, secs = eng.raw("POST", route, {"proposal_id": r["proposal_id"]}, timeout=60)
        if c == 200:
            times.append(secs)
    if not times:
        return {"n": 0}
    s = sorted(times)
    return {"n": len(s), "p50": round(statistics.median(s), 3),
            "p95": round(s[min(len(s) - 1, int(round(0.95 * (len(s) - 1))))], 3)}


def _checkpoint(md: str) -> None:
    """The engine was stopped by signal: fold each WAL back into its database (scratch copies
    only) so the sizes measured are the memory's, not an un-checkpointed journal's."""
    for p in glob.glob(os.path.join(md, "*.sqlite")):
        try:
            con = sqlite3.connect(p, timeout=30)
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            con.close()
        except sqlite3.Error:
            pass


def health_snapshot(eng: AppEngine) -> Optional[Dict[str, Any]]:
    """The engine's own monitor (cg35), when it has one: status + problem keys/levels only."""
    code, h, _s = eng.raw("GET", "/api/v1/health", timeout=30)
    if code != 200:
        return None
    for _ in range(30):                     # the monitor's first tick
        if h.get("status") != "starting":
            break
        time.sleep(1)
        code, h, _s = eng.raw("GET", "/api/v1/health", timeout=30)
    return {"status": h.get("status"),
            "problems": [{"key": p["key"], "level": p["level"]} for p in h.get("problems") or []]}


def disk(md: Optional[str]) -> Dict[str, Any]:
    if not md or not os.path.isdir(md):
        return {}
    if os.path.realpath(md).startswith(OWNER_HOME):
        raise SystemExit("refusing to touch a memory under ~/.canongraph")
    before = sum(os.path.getsize(os.path.join(md, f)) for f in os.listdir(md)
                 if os.path.isfile(os.path.join(md, f)))
    _checkpoint(md)
    files = {}
    for f in sorted(os.listdir(md)):
        p = os.path.join(md, f)
        if os.path.isfile(p):
            files[f] = os.path.getsize(p)
    return {"files": files, "total_bytes": sum(files.values()), "as_left_bytes": before,
            "log_bytes": files.get("log.sqlite", 0) + files.get("log.sqlite-wal", 0)}


def run_room(room: Room, args, out_dir: str) -> Dict[str, Any]:
    paths = _files(room.docs)
    input_bytes = sum(os.path.getsize(p) for p in paths)
    rep: Dict[str, Any] = {"room": room.name, "files": len(paths),
                           "input_mb": round(input_bytes / 1e6, 2)}
    log = os.path.join(out_dir, f"engine-{room.name}.log")
    import ocr_helper     # scripts/eval: the source engine finds cg-ocr only via env/PATH
    ocr_path, ocr_how = ocr_helper.find_helper()
    extra_env = {"HF_HOME": args.hf_home} if args.hf_home else {}
    if ocr_path:
        extra_env["CG_OCR_HELPER"] = ocr_path
    elif not args.bin:                      # the frozen engine has its own sibling helper
        extra_env["CG_OCR_HELPER"] = "off"
    rep["ocr_helper"] = ocr_path or f"OFF: {ocr_how}"
    print(f"[{room.name}] OCR helper: {rep['ocr_helper']}" + ("" if ocr_path else "  !! scans skipped"),
          file=sys.stderr)
    eng = AppEngine(binary=args.bin, python=args.python, ingest_roots=[room.docs],
                    log_path=log, threads=args.threads, nice=args.nice, extra_env=extra_env)
    rep["engine"] = "frozen" if args.bin else "source (process mode)"
    agent = None
    try:
        eng.start()
        rep["cold_start_ms"] = eng.ready_ms
        sampler = Sampler(eng)
        sampler.start()
        print(f"[{room.name}] importing {len(paths)} files ...", flush=True)
        imp = import_and_wait(eng, paths, args.import_timeout)
        rep["import"] = {"searchable_s": imp["seconds"], "enqueue": {
            k: v for k, v in imp["enqueue"].items() if k != "ids"}}
        print(f"[{room.name}] searchable in {imp['seconds']} s; extracting ...", flush=True)
        st = wait_settled(eng, args.extract_timeout)
        rep["extraction"] = st
        sampler.stop_ev.set()
        sampler.join(timeout=90)
        rep["latency"] = sampler.report()
        print(f"[{room.name}] extraction settled={st['settled']} in {st['seconds']} s",
              flush=True)
        rep["phase_errors"] = {}

        def phase(name, fn):
            """One step after extraction. A failure (a timeout of one MCP call) is recorded
            against that step and the run goes on — one slow call must not blank the scorecard."""
            t0 = time.monotonic()
            try:
                return fn()
            except Exception as e:  # noqa: BLE001
                rep["phase_errors"][name] = {"error": f"{type(e).__name__}: {e}"[:300],
                                             "after_s": round(time.monotonic() - t0, 1)}
                print(f"[{room.name}] {name} failed: {type(e).__name__}", flush=True)
                return None

        rep["health_after_extraction"] = phase("health", lambda: health_snapshot(eng))
        agent = MCPAgent(eng, call_timeout=args.call_timeout)
        rep["mcp_tools"] = len(agent.tools)
        rep["queues_before"] = phase("queues_before", lambda: queue_counts(agent, eng))
        # a person's decisions, timed on the queue as extraction left it (a handful; the stand-in
        # reviewer then sees the rest)
        rep["decisions"] = phase("decisions", lambda: decisions_latency(eng))
        if args.reviewer == "standin":
            t0 = time.monotonic()
            print(f"[{room.name}] curating ...", flush=True)
            rep["curation"] = phase("curation", lambda: curate(agent, args.curation_budget_s))
            if rep["curation"] is not None:
                rep["curation"]["seconds"] = round(time.monotonic() - t0, 1)
            rep["queues_after"] = phase("queues_after", lambda: queue_counts(agent, eng))
        else:
            rep["queues_after"] = rep["queues_before"]
        code, cf, _s = eng.raw("GET", "/api/v1/conflicts?limit=1&questions=1", timeout=300)
        if code == 200:
            rep["conflicts"] = {"open_pairs": cf.get("total"),
                                "questions": cf.get("question_total"),
                                "by_verdict": cf.get("by_verdict")}
        print(f"[{room.name}] Q&A ...", flush=True)
        rep["qa"] = phase("qa", lambda: run_qa(agent, room))
        rep["graph"] = phase("graph", lambda: graph_health(eng, room))
        if room.gold:
            rep["gold"] = phase("gold", lambda: gold_score(eng, room))
        rep["queue"] = phase("queue", lambda: queue_health(imp["snapshot"], (
            room.truth or {}).get("expected_failures") or [], room.private))

        def reimport():
            t0 = time.monotonic()
            re_imp = import_and_wait(eng, paths, 600)
            return {"seconds": round(time.monotonic() - t0, 1),
                    "skipped_unchanged": re_imp["enqueue"].get("skipped_unchanged"),
                    "skipped_failed": re_imp["enqueue"].get("skipped_failed"),
                    "queued": re_imp["enqueue"].get("queued")}
        rep["reimport"] = phase("reimport", reimport)
        rep["health"] = phase("health_end", lambda: health_snapshot(eng))
        rep["mcp_slowest_call"] = getattr(agent, "slowest", None)
        rep["rss_mb"] = eng.rss_mb()
    except Exception as e:  # noqa: BLE001 — reported as a failed room, never a crash of the run
        rep["error"] = f"{type(e).__name__}: {e}"
        rep["traceback"] = traceback.format_exc()[-3000:]
        if room.private:
            rep.pop("traceback")
    finally:
        if agent is not None:
            agent.close()
        md = _memory_dir(eng)
        eng.stop()
    rep["disk"] = disk(md)
    if input_bytes:
        # per MB of input, with a 1 MB floor: an empty memory's fixed cost (schemas, the topology,
        # the caches' headers) is not "growth" and would dominate a tiny room
        rep["db_mb_per_input_mb"] = round(rep["disk"].get("total_bytes", 0) /
                                          max(input_bytes, 1e6), 2)
    rep["scorecard"] = score(rep, room)
    return rep


def per_path_report(report: Dict[str, Any]) -> Dict[str, Any]:
    """per_path.json: precision per extractor x fact kind x node type | relation key, per gold room."""
    return {r["room"]: r["gold"]["per_path"] for r in report["rooms"]
            if isinstance(r.get("gold"), dict) and "per_path" in r["gold"]}


def score(rep: Dict[str, Any], room: Room) -> List[Dict[str, Any]]:
    rows = []

    def add(key, value, detail="", budget=None):
        rows.append({"key": key, "measure": SCORECARD[key][3], "value": value,
                     "status": judge(key, value, budget=budget), "detail": detail})
    n = rep.get("files") or 0
    budget = max(30.0, PER_FILE_SEARCHABLE_S * n)
    add("searchable_s", (rep.get("import") or {}).get("searchable_s"),
        f"{n} files; budget {budget:.0f} s", budget=budget)
    add("reimport_s", (rep.get("reimport") or {}).get("seconds"),
        f"{(rep.get('reimport') or {}).get('skipped_unchanged')} unchanged")
    qa = rep.get("queues_after") or {}
    add("needs_you", qa.get("needs_you"),
        f"before curation {(rep.get('queues_before') or {}).get('needs_you')}")
    cf = rep.get("conflicts") or {}
    add("open_conflicts", qa.get("open_conflicts"),
        f"questions (one per entity + measure); {qa.get('open_conflict_pairs')} open pairs; "
        f"before curation {(rep.get('queues_before') or {}).get('open_conflicts')}")
    wow = (rep.get("graph") or {}).get("wow")
    add("fact_precision", (wow or {}).get("relations", {}).get("precision") if wow else None,
        "wow gold, relations" if wow else "hand-judged sample (not automated)")
    g = rep.get("graph") or {}
    add("lone_share", g.get("lone_share"),
        f"all types {g.get('lone_share_all')}; edges/node {g.get('edges_per_node')}; "
        f"largest component {g.get('largest_component_share')}")
    q = rep.get("qa") or {}
    add("qa_score", q.get("score"),
        f"{q.get('passed')}/{q.get('questions')} (correct {q.get('correct')}, cited "
        f"{q.get('cited')})" if q.get("questions") else "no question set for this room")
    lat = rep.get("latency") or {}
    worst = max(lat.items(), key=lambda kv: kv[1]["p95"]) if lat else None
    add("route_p95_s", worst[1]["p95"] if worst else None,
        f"slowest: {worst[0]} (p50 {worst[1]['p50']} s, n {worst[1]['n']}); non-200: "
        f"{sum(v['non_200'] for v in lat.values())}" if worst else "")
    d = rep.get("decisions") or {}
    add("decision_p95_s", d.get("p95"), f"n {d.get('n')}")
    add("db_mb_per_input_mb", rep.get("db_mb_per_input_mb"),
        f"{(rep.get('disk') or {}).get('total_bytes', 0) / 1e6:.1f} MB on disk for "
        f"{rep.get('input_mb')} MB of input")
    qh = rep.get("queue") or {}
    add("rows_per_path_max", qh.get("rows_per_path_max"),
        f"{qh.get('rows')} rows; attempts max {qh.get('attempts_max')}")
    unexpected = qh.get("unexpected_failures")
    add("unexpected_failures", unexpected,
        f"failed {qh.get('failed')} by reason {qh.get('failures_by_reason')}")
    if room.kind not in ("fictional",) and unexpected is not None and unexpected > 0:
        rows[-1]["status"] = "WARN"       # a real folder: no known-bad list — reported, not judged
    ex = rep.get("extraction") or {}
    add("extraction_settled", 1 if ex.get("settled") else (0 if ex else None),
        f"{ex.get('seconds')} s")
    h = rep.get("health") or rep.get("health_after_extraction")
    add("health_problems", len(h["problems"]) if h else None,
        (h["status"] + ": " + ", ".join(f"{p['key']}={p['level']}" for p in h["problems"]))
        if h else "this engine has no health monitor")
    for name, err in (rep.get("phase_errors") or {}).items():
        rows.append({"key": f"phase:{name}", "measure": f"Step '{name}' completed",
                     "value": None, "status": "FAIL",
                     "detail": f"{err['error']} after {err['after_s']} s"})
    if rep.get("error"):
        rows.append({"key": "run", "measure": "The pipeline ran to the end", "value": None,
                     "status": "FAIL", "detail": rep["error"][:300]})
    return rows


# ── report ───────────────────────────────────────────────────────────────────────────────────

def markdown(report: Dict[str, Any]) -> str:
    lines = [f"# Acceptance scorecard — {report['started']}", "",
             f"engine: {report['engine']} · mode: {report['mode']} · head: {report.get('head')}",
             ""]
    for r in report["rooms"]:
        lines += [f"## {r['room']} — {r['files']} files, {r['input_mb']} MB", "",
                  "| Measure | Value | Status | Detail |", "|---|---|---|---|"]
        for row in r["scorecard"]:
            v = row["value"]
            v = f"{v:g}" if isinstance(v, float) else ("—" if v is None else v)
            lines.append(f"| {row['measure']} | {v} | {row['status']} | "
                         f"{str(row['detail']).replace('|', '/')} |")
        lines.append("")
        g = r.get("gold")
        if isinstance(g, dict) and g.get("headline"):
            s = g["summary"]
            lines += [f"### {r['room']} — gold table ({s['files']} gold files, counts only)", "",
                      "| Gold metric | Value |", "|---|---|"]
            for key, label, _hi, _get in HEADLINES:
                v = g["headline"].get(key)
                lines.append(f"| {label} | {'—' if v is None else v} |")
            lines.append("")
    lines.append(f"**Verdict: {report['verdict']}**")
    return "\n".join(lines) + "\n"


def verdict(rooms: List[Dict[str, Any]]) -> str:
    sts = [row["status"] for r in rooms for row in r["scorecard"]]
    return "FAIL" if "FAIL" in sts else ("WARN" if "WARN" in sts else "PASS")


_SAMPLE_GROUPS = {"pdf": "pdf", "docx": "docx", "doc": "docx", "xlsx": "xlsx", "xls": "xlsx",
                  "xlsm": "xlsx", "csv": "xlsx", "pptx": "pptx", "ppt": "pptx",
                  "png": "image", "jpg": "image", "jpeg": "image", "gif": "image",
                  "tif": "image", "tiff": "image"}


def sample_folder(root: str, n: int, seed: int, qa: Optional[List[Dict]] = None
                  ) -> Tuple[int, int]:
    """Prune the scratch COPY at `root` to a stratified sample of about `n` files: each type
    group (pdf, docx, xlsx, pptx, image, other) keeps its share of `n` (at least 2 when it has
    that many; images — few and cheap — up to 4), chosen with `random.Random(seed)`; any file
    whose path matches a Q&A `docs` pattern is always kept. Returns (kept, total). Only ever
    called on the copy."""
    import random
    files = sorted(os.path.relpath(os.path.join(dp, f), root)
                   for dp, _d, fs in os.walk(root) for f in fs)
    groups: Dict[str, List[str]] = {}
    for rel in files:
        groups.setdefault(_SAMPLE_GROUPS.get(rel.rsplit(".", 1)[-1].lower(), "other"),
                          []).append(rel)
    pats = [p.casefold() for q in (qa or []) for p in (q.get("docs") or [])]
    keep = {rel for rel in files if any(p in rel.casefold() for p in pats)}
    rng = random.Random(seed)
    total = len(files)
    for g, members in sorted(groups.items()):
        want = max(min(len(members), 2), round(n * len(members) / max(1, total)))
        if g == "image":
            want = min(len(members), 4)
        pool = [m for m in members if m not in keep]
        rng.shuffle(pool)
        have = sum(1 for m in members if m in keep)
        keep.update(pool[:max(0, want - have)])
    for rel in files:
        if rel not in keep:
            os.remove(os.path.join(root, rel))
    return len(keep), total


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fast", action="store_true", help="the fictional room only")
    ap.add_argument("--rooms", default=None, help="comma list: fictional,wow (default: both; "
                                                  "--fast: fictional)")
    ap.add_argument("--folder", help="a real folder — COPIED to scratch first, never modified")
    ap.add_argument("--sample", type=int, default=0, metavar="N",
                    help="with --folder: keep a stratified sample of ~N files (by type) in the "
                         "scratch COPY and run on those; the report says it is a sample")
    ap.add_argument("--seed", type=int, default=1, help="the sample's seed (default 1)")
    ap.add_argument("--gold", help="a graph_gold directory (labelled YAML + manifest.tsv, OUTSIDE the "
                                   "repository for a real folder): with --folder, the memory is scored "
                                   "against it after extraction (counts only); per_path.json is written")
    ap.add_argument("--qa", help="the real folder's question set (JSON, OUTSIDE the repo)")
    ap.add_argument("--bin", help="the frozen cg-sidecar (default: desktop/sidecar.py from source)")
    ap.add_argument("--python", help="the python for the source engine (default: this one)")
    ap.add_argument("--hf-home", help="HF_HOME for the engine (default: the bundle's / dev cache)")
    ap.add_argument("--reviewer", choices=("standin", "none"), default="standin")
    ap.add_argument("--curation-budget-s", type=float, default=1800,
                    help="wall-clock budget for the stand-in curation")
    ap.add_argument("--call-timeout", type=float, default=900,
                    help="one MCP call's timeout (a slower call is a finding, recorded)")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--nice", type=int, default=10)
    ap.add_argument("--import-timeout", type=float, default=None)
    ap.add_argument("--extract-timeout", type=float, default=None)
    ap.add_argument("--out", help="report dir (default: release-report/acceptance-<ts>)")
    ap.add_argument("--scratch", help="where rooms + copies are staged (default: a temp dir)")
    ap.add_argument("--keep", action="store_true", help="keep the scratch (memories, copies)")
    ap.add_argument("--no-fail", action="store_true", help="exit 0 whatever the verdict")
    ap.add_argument("--result", help="also write the gate's checks JSON here")
    args = ap.parse_args(argv)
    big = bool(args.folder)
    args.import_timeout = args.import_timeout or (3600 if big else 900)
    args.extract_timeout = args.extract_timeout or (6 * 3600 if big else 3600)
    rooms_wanted = (args.rooms.split(",") if args.rooms else
                    (["fictional"] if args.fast else ["fictional", "wow"]))
    if args.folder and args.rooms is None and args.fast:
        rooms_wanted = []
    if args.gold and os.path.realpath(args.gold).startswith(os.path.realpath(REPO) + os.sep) \
            and not os.path.realpath(args.gold).startswith(os.path.realpath(GOLD_DIR) + os.sep):
        raise SystemExit("--gold must live OUTSIDE the repository (it names client entities)")
    if args.gold and not args.folder:
        raise SystemExit("--gold scores the --folder room (the fictional rooms use the tracked golds)")
    if args.qa and os.path.realpath(args.qa).startswith(os.path.realpath(REPO) + os.sep):
        raise SystemExit("--qa must live OUTSIDE the repository (it holds private gold)")
    ts = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = os.path.abspath(args.out or os.path.join(REPO, "release-report",
                                                       f"acceptance-{ts}"))
    os.makedirs(out_dir, exist_ok=True)
    scratch = args.scratch or tempfile.mkdtemp(prefix="cg-acceptance-")
    os.makedirs(scratch, exist_ok=True)
    if os.path.realpath(scratch).startswith(OWNER_HOME):
        raise SystemExit("refusing to stage under ~/.canongraph")
    C.install_handlers()
    rooms: List[Room] = []
    if "fictional" in rooms_wanted:
        import acceptance_room
        d = os.path.join(scratch, "fictional")
        truth = acceptance_room.build(d)
        rooms.append(Room("fictional", d, truth=truth, kind="fictional"))
    if "wow" in rooms_wanted:
        d = os.path.join(scratch, "wow")
        shutil.copytree(WOW_CORPUS, d)
        rooms.append(Room("wow", d, kind="wow", gold=WOW_GRAPH_GOLD))
    if "dataroom" in rooms_wanted:
        # the fictional cg30 data room and its gold, both generated from the room's own truth
        from tests.eval.graph_gold import dataroom_gold
        d = os.path.join(scratch, "dataroom")
        dataroom_gold.main(d)
        rooms.append(Room("dataroom", os.path.join(d, "files"), kind="dataroom",
                          gold=os.path.join(d, "gold")))
    if args.folder:
        src = os.path.realpath(args.folder)
        d = os.path.join(scratch, "folder")
        print("copying the folder to scratch ...", flush=True)
        shutil.copytree(src, d, symlinks=False,
                        ignore=shutil.ignore_patterns(".*", "~$*"))
        qa = json.load(open(args.qa, encoding="utf-8")) if args.qa else None
        if args.sample:
            kept, total = sample_folder(d, args.sample, args.seed, qa)
            print(f"sample: kept {kept} of {total} files (seed {args.seed})", flush=True)
        rooms.append(Room("folder", d, kind="folder", qa=qa, private=True, gold=args.gold))
    head = os.popen(f"git -C {REPO} log -1 --format=%h 2>/dev/null").read().strip()
    report = {"started": dt.datetime.now().isoformat(timespec="seconds"),
              "engine": f"frozen ({os.path.basename(os.path.dirname(os.path.dirname(args.bin)))})"
              if args.bin else "source", "mode": ("fast" if args.fast else "full")
              + (f" · SAMPLE of ~{args.sample} files (seed {args.seed})"
                 if args.folder and args.sample else ""),
              "head": head, "rooms": []}
    try:
        for room in rooms:
            report["rooms"].append(run_room(room, args, out_dir))
            with open(os.path.join(out_dir, "scorecard.json"), "w") as fh:
                json.dump(report, fh, indent=1, default=str)
    finally:
        C.kill_all()
        if not args.keep and not args.scratch:
            shutil.rmtree(scratch, ignore_errors=True)
    report["verdict"] = verdict(report["rooms"])
    md = markdown(report)
    with open(os.path.join(out_dir, "scorecard.json"), "w") as fh:
        json.dump(report, fh, indent=1, default=str)
    with open(os.path.join(out_dir, "scorecard.md"), "w") as fh:
        fh.write(md)
    pp = per_path_report(report)
    if pp:
        with open(os.path.join(out_dir, "per_path.json"), "w") as fh:
            json.dump(pp, fh, indent=1)
    if args.result:
        checks = C.Checks()
        for r in report["rooms"]:
            for row in r["scorecard"]:
                st = {"PASS": "pass", "WARN": "warn", "FAIL": "fail"}.get(row["status"], "skip")
                detail = f"{row['value']} — {row['detail']}"
                if st == "fail" and row["key"] in GATE_TARGETS:
                    # the plan's TARGET, not met yet on main (docs/cg2/ACCEPTANCE_BASELINE.md):
                    # the scorecard says FAIL; the release gate warns, so it stays a gate on
                    # regressions rather than red until Stage B/D land
                    st, detail = "warn", "plan target not yet met — " + detail
                checks.add(f"{r['room']}: {row['measure']}", st, detail)
            g = r.get("gold")
            if isinstance(g, dict) and g.get("headline"):
                head = ", ".join(f"{k} {v}" for k, v in g["headline"].items() if v is not None)
                checks.add(f"{r['room']}: graph gold table", "pass", head)
                for key, label, b, v in gold_regressions(r["room"], g):
                    checks.add(f"{r['room']}: gold {label} regressed", "fail",
                               f"{v} vs baseline {b} (tolerance {GOLD_TOLERANCE})")
        checks.metrics["scorecard"] = os.path.join(out_dir, "scorecard.md")
        if pp:
            checks.metrics["per_path"] = os.path.join(out_dir, "per_path.json")
        checks.write(args.result)
        gate_failed = checks.failed
    print(md)
    print(f"scorecard: {os.path.join(out_dir, 'scorecard.md')}")
    if args.no_fail:
        return 0
    if args.result:
        return 1 if gate_failed else 0     # the gate's view (targets warn, guards fail)
    return 0 if report["verdict"] != "FAIL" else 1


if __name__ == "__main__":
    sys.exit(main())
