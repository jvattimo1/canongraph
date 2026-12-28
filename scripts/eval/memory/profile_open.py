#!/usr/bin/env python3
"""cg218 - what the main engine holds, step by step, when a large project is opened.

A FRESH process opens the project made by `make_project.py` the way the desktop engine does
(CG_EXTRACTION_MODE=process: stale reads and background warm-ups on) and runs, one after another
and each to the end of its background work, the first reads the page makes: the open itself, the
status route that starts the engine's warm-up thread (spine admission, graph view base, whole-log
decode, review context, health), subject, documents, what changed, activity, gaps, contradictions,
schema, families, calls, conflicts, graph, briefing, then an idle spell.

After EACH step it prints the process FOOTPRINT (`sysmem.footprint_mb`: counts what macOS
compressed or swapped), the delta, the peak seen while the step ran (sampled every 0.2 s), the
seconds, and with --trace the top allocation sites by `tracemalloc` (file:line, MB, live at the end
of the step; --trace slows the run 2-4x and adds its own memory, so use it on a scale <= 0.3, and
read footprints from a run without it).

    python scripts/eval/memory/profile_open.py --home DIR [--trace] [--idle 20]

Workers (the extract / ingest processes) are not started: this measures the MAIN engine only.
"""
from __future__ import annotations

import argparse
import gc
import json
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, ROOT)

STEPS = [
    ("status", "/v1/memory_status"),
    ("subject", "/v1/subject"),
    ("documents", "/v1/documents"),
    ("what-changed", "/v1/what-changed"),
    ("what-changed-imports", "/v1/what-changed/imports"),
    ("activity", "/v1/activity"),
    ("gaps", "/v1/gaps"),
    ("contradictions", "/v1/contradictions"),
    ("schema", "/v1/schema"),
    ("families", "/v1/families"),
    ("calls", "/v1/calls"),
    ("conflicts-list", "/v1/conflicts"),
    ("conflicts-issues", "/v1/conflicts/issues"),
    ("graph2", "/v1/graph2"),
    ("viewdata", "/v1/viewdata"),
    ("briefing", "/v1/briefing"),
]
BACKGROUND = ("cg-warm", "cg-derived-build", "cg-lastgood", "cg-behind", "cg-viewdata-refresh",
              "cg-graph2", "cg-briefing", "cg-conflicts-rebuild", "cg-trust-refresh",
              "cg-ctx-refresh", "cg-health", "cg-subject-status", "cg-derived-save")


def _env(home: str) -> None:
    home = os.path.abspath(home)
    os.environ["CANONGRAPH_HOME"] = os.path.join(home, "home")
    os.environ["CG_LOG_DIR"] = os.path.join(home, "logs")
    os.environ["CG_SUPPORT_DIR"] = os.path.join(home, "support")
    os.environ["CG_EXTRACTION_MODE"] = "process"          # the desktop engine
    os.environ["CG_SPOTTER"] = "off"
    os.environ["CG_INBOX_DRAIN_INTERVAL"] = "0"
    os.environ["CG_MCP_TOOLS"] = "lean"
    os.environ["CG_JUDGE_DAILY_CALLS"] = "0"
    os.environ["CG_HOOKS_NO_APP_LAUNCHER"] = "1"


class Sampler(threading.Thread):
    def __init__(self, fp):
        super().__init__(daemon=True, name="prof-sampler")
        self.fp, self.peak, self.stop = fp, 0.0, False

    def run(self):
        while not self.stop:
            v = self.fp() or 0.0
            self.peak = max(self.peak, v)
            time.sleep(0.2)


def settle(timeout: float = 3600.0) -> None:
    """Until the start-up queue is idle and no background build thread is alive."""
    from canongraph import startup
    end = time.time() + timeout
    quiet = 0
    while time.time() < end:
        busy = not startup.join(0.5) or any(
            t.is_alive() and t.name.startswith(BACKGROUND) for t in threading.enumerate())
        quiet = 0 if busy else quiet + 1
        if quiet >= 3:
            return
        time.sleep(0.5)


def _short(fn, root=ROOT):
    if fn.startswith(root):
        return fn[len(root) + 1:]
    i = fn.find("site-packages/")
    return fn[i + 14:] if i >= 0 else os.path.basename(fn)


def top_sites(snapshot, n=15, frames=1):
    """[(file:line, MB, blocks)]; with frames > 1 the site is followed by its callers (inner to
    outer), so a holder inside a library or a helper names who asked for it."""
    key = "lineno" if frames <= 1 else "traceback"
    out = []
    for s in snapshot.statistics(key)[:n]:
        tb = list(s.traceback)
        if frames > 1:
            tb = tb[:frames]
        site = " < ".join(f"{_short(f.filename)}:{f.lineno}" for f in (tb if frames > 1 else tb[:1]))
        out.append((site, round(s.size / 1048576, 1), s.count))
    return out


class PeakSnapshots(threading.Thread):
    """cg263: while a step runs, take a `tracemalloc` snapshot whenever the traced size reaches a
    new high (by at least `min_step` bytes over the last snapshot), keeping only the highest. The
    last one kept is the allocation picture nearest the peak: who held what at that moment."""

    def __init__(self, tracemalloc, min_step=1 << 20, every=0.02):
        super().__init__(daemon=True, name="prof-peak-snapshots")
        self.tm, self.min_step, self.every = tracemalloc, min_step, every
        self.stop, self.high, self.snap, self.taken = False, 0, None, 0

    def run(self):
        while not self.stop:
            cur = self.tm.get_traced_memory()[0]
            if cur >= self.high + self.min_step:
                snap = self.tm.take_snapshot()
                self.snap, self.high, self.taken = snap, cur, self.taken + 1
            time.sleep(self.every)


def print_peak_sites(ps, n=25, frames=4):
    if ps.snap is None:
        print("# peak sites: no snapshot taken")
        return
    print(f"# peak sites: {ps.taken} snapshots at new highs; the highest held "
          f"{ps.high / 1048576:.1f} MB traced")
    import tracemalloc as _tm
    snap = ps.snap.filter_traces([_tm.Filter(False, "*tracemalloc.py", all_frames=True),
                                  _tm.Filter(False, "*profile_open.py", all_frames=True)])
    for site, mb, cnt in top_sites(snap, n, frames):
        print(f"      {mb:8.1f} MB {cnt:9d}  {site}")


def print_engine_steps(logdir: str) -> None:
    """cg241: the steps the engine log names (`startup_step`: open_checks, documents, ...;
    `recompute`: docdates, doctypes, families, spine_warm, ...) with seconds and the footprint at
    the end of each, in log order. Several run at once, so a delta is what was added by then."""
    import re
    path = os.path.join(logdir, "engine.log")
    if not os.path.exists(path):
        return
    print("# engine log steps (name, seconds, footprint MB at the end, delta since the line before)")
    prev = None
    for line in open(path, errors="replace"):
        m = re.search(r" (startup_step|recompute) name=(\S+) seconds=([\d.]+).*?mem_mb=(-?\d+)", line)
        if not m:
            continue
        mb = int(m.group(4))
        name = m.group(2).split(":")[0]
        d = "" if prev is None else f"{mb - prev:+d}"
        print(f"#   {m.group(1):12s} {name:28s} {float(m.group(3)):7.2f}s {mb:7d} MB {d:>7s}")
        prev = mb


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", required=True, help="the directory make_project.py built")
    ap.add_argument("--trace", action="store_true")
    ap.add_argument("--frames", type=int, default=1, help="tracemalloc frames kept (callers shown)")
    ap.add_argument("--peak-sites", action="store_true",
                    help="cg263: during the open, snapshot allocations at each new high of the "
                         "traced size and print the top sites of the highest (implies --trace)")
    ap.add_argument("--stop-after", default="", help="stop after this step (e.g. open)")
    ap.add_argument("--idle", type=float, default=20.0)
    ap.add_argument("--json", help="also write the rows as JSON here")
    a = ap.parse_args(argv)
    _env(a.home)
    import tracemalloc
    if a.peak_sites:
        a.trace = True
        a.frames = max(a.frames, 4)
    if a.trace:
        tracemalloc.start(max(1, a.frames))
    from canongraph import sysmem, enginelog
    enginelog.init("engine")                 # the engine's own recompute / startup_step lines
    fp = sysmem.footprint_mb
    rows = []
    last = [fp() or 0.0]
    print(f"# profile_open home={a.home} trace={a.trace} pid={os.getpid()}")
    print(f"{'step':26s} {'MB':>8s} {'delta':>8s} {'peak':>8s} {'sec':>7s}"
          + (f" {'traced':>8s}" if a.trace else ""))

    def report(name, secs, peak):
        gc.collect()
        now = fp() or 0.0
        row = {"step": name, "mb": now, "delta": round(now - last[0], 1),
               "peak": round(max(peak, now), 1), "seconds": round(secs, 1)}
        extra = ""
        if a.trace:
            cur, pk = tracemalloc.get_traced_memory()
            row["traced_mb"], row["traced_peak_mb"] = round(cur / 1048576, 1), round(pk / 1048576, 1)
            row["top"] = top_sites(tracemalloc.take_snapshot(), 15, a.frames)
            tracemalloc.reset_peak()
            extra = f" {row['traced_mb']:8.1f} (peak {row['traced_peak_mb']:.1f})"
        last[0] = now
        rows.append(row)
        print(f"{name:26s} {now:8.1f} {row['delta']:8.1f} {row['peak']:8.1f} {secs:7.1f}{extra}",
              flush=True)
        if a.trace:
            for site, mb, cnt in row["top"]:
                print(f"      {mb:8.1f} MB {cnt:9d}  {site}")

    def step(name, fn):
        s = Sampler(fp)
        s.start()
        t0 = time.time()
        try:
            fn()
            settle()
        finally:
            s.stop = True
        report(name, time.time() - t0, s.peak)

    report("baseline", 0.0, fp() or 0.0)
    from canongraph import server as S
    from canongraph import profile as P
    from canongraph import bgworker
    bgworker.ensure = lambda *x, **k: None          # no worker processes: main engine only
    bgworker.watch = lambda *x, **k: None
    step("imports", lambda: None)
    P.set_active_profile("synth")
    pk = None
    if a.peak_sites:
        pk = PeakSnapshots(tracemalloc)
        pk.start()
    step("open", lambda: S._store())
    if pk is not None:
        pk.stop = True
        pk.join()
        print_peak_sites(pk, 25, a.frames)
    if a.stop_after == "open":
        print("# stopped after open")
        if a.json:
            with open(a.json, "w") as fh:
                json.dump(rows, fh, indent=1)
        return 0
    from starlette.testclient import TestClient
    client = TestClient(S.build_rest_app(), raise_server_exceptions=False)
    codes = {}

    def get(path):
        def go():
            r = client.get(path)
            codes[path] = r.status_code
            if r.status_code == 200 and isinstance(r.json(), dict) and \
                    r.json().get("startup") == "building":
                time.sleep(1.0)
        return go
    for name, path in STEPS:
        step(name, get(path))
        # a route that answered "building" asks again once its first compute is queued and run
        step(name + " (again)", get(path))
    t0 = time.time()
    time.sleep(a.idle)
    report("idle", time.time() - t0, fp() or 0.0)
    print("# status codes:", json.dumps(codes))
    print_engine_steps(os.path.join(os.path.abspath(a.home), "logs"))
    tot = rows[-1]["mb"]
    print(f"# TOTAL footprint after the last step: {tot:.0f} MB; peak {max(r['peak'] for r in rows):.0f} MB")
    if a.json:
        with open(a.json, "w") as fh:
            json.dump(rows, fh, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
