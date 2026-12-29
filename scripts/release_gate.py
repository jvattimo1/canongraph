#!/usr/bin/env python3
"""CanonGraph RELEASE GATE — one command before publishing; proves the product works end to end.

    python scripts/release_gate.py                 # everything but the local model (~40-60 min)
    python scripts/release_gate.py --llm           # + the Qwen tier (llama-server, conductor)
    python scripts/release_gate.py --quick         # the fast subset (~10 min)
    make release-gate [ARGS="--llm"]

Stages (each skippable with --skip-<name>; --only <name,...> runs a subset):
    0 preflight   tools, tree, disk, pinned models, versions, private-data scan
    1 unit        pytest · app vitest + svelte-check · cargo test
    2 eval        retrieval/table/tokens-to-answer thresholds; autonomy/pairs/coref replays
    3 build       desktop/build.sh --no-install (isolated scratch) + package checks
    4 frozen      smoke_frozen.py on the BUILT engine + the same smoke with networking denied
    5 journey     app e2e (real.mjs) against the frozen engine + the engine-level journey
    6 agents      CLI from this tree into a temp uv tool dir; MCP stdio; read-only; connect
    7 clean-machine  the built app in a temp HOME, clean PATH, sandboxed offline: first memory,
                  corpus + scan, OCR/search/answers, Claude Desktop over the app's MCP launcher
    8 upgrade     v14 (Kùzu era) and v18 (2.0) memories open, migrate, answer; --owner-copies
    9 perf        cold start, ingest, search p50/p95, RSS — fails only on gross regressions
   10 llm         (--llm) e2e with the model + answer latency + conductor
   11 manual      the checklist for what automation cannot reach (in the report)

Report: release-report/<timestamp>/report.{md,html,json} + logs/ + screenshots/. Exit 1 on any
failure. Never touches ~/Applications, the owner's ~/.canongraph or ~/.local tool installs —
and CHECKS that at the end.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO)
from scripts.gate import common as C  # noqa: E402
from scripts.gate import report as R  # noqa: E402

STAGES = [("preflight", "Preflight"), ("unit", "Unit suites"), ("eval", "Eval gates"),
          ("build", "Build + package checks"), ("frozen", "Frozen smoke + offline proof"),
          ("journey", "Fresh-user journey (frozen engine)"), ("agents", "Agent front door"),
          ("clean-machine", "Clean-machine install (the built app, nothing else)"),
          ("upgrade", "Upgrade path"), ("perf", "Performance budgets"),
          ("acceptance", "End-to-end acceptance (fictional data room)"),
          ("audit", "Dependency audit (network)"), ("llm", "Local model (--llm)")]
APP_REL = "desktop/src-tauri/target/release/bundle/macos/CanonGraph.app"
DEFAULT_SCRATCH = os.path.expanduser("~/Library/Caches/CanonGraph/build")
GATE_SCRATCH = os.path.expanduser("~/Library/Caches/CanonGraph/build-release-gate")
# desktop/build.sh's release-only defaults (on for a Developer ID or DMG build), forced on for the
# gate's ad-hoc .app build. A new release-only switch in build.sh belongs here too.
RELEASE_SWITCHES = {"CG_BUNDLE_NOTICES": "1"}
SANDBOX_OFFLINE = ('(version 1)(allow default)(deny network-outbound)'
                   '(allow network-outbound (remote ip "localhost:*"))'
                   '(allow network-outbound (remote unix-socket))')


def dev_python() -> str:
    """The venv with the dev extras (pytest, mcp, openpyxl, kuzu for the v14 fixture): $CG_GATE_PYTHON,
    this tree's .venv, or — in a git worktree — the main checkout's .venv."""
    cands = [os.environ.get("CG_GATE_PYTHON"), os.path.join(REPO, ".venv", "bin", "python")]
    try:
        common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                cwd=REPO, capture_output=True, text=True).stdout.strip()
        if common:
            cands.append(os.path.join(os.path.dirname(common), ".venv", "bin", "python"))
    except OSError:
        pass
    for c in cands:
        if c and os.access(c, os.X_OK):
            return c
    return sys.executable


class Gate:
    def __init__(self, args):
        self.a = args
        self.t0 = time.monotonic()
        ts = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        self.out = os.path.abspath(args.out or os.path.join(REPO, "release-report", ts))
        self.logs = os.path.join(self.out, "logs")
        os.makedirs(self.logs, exist_ok=True)
        self.py = args.python or dev_python()
        self.app = os.path.join(REPO, APP_REL)
        self.stages = []
        self.engine_bin = None
        self.meta = self._meta(ts)

    # ── plumbing ──────────────────────────────────────────────────────────────────────────
    def _meta(self, ts):
        g = lambda *a: subprocess.run(["git", *a], cwd=REPO, capture_output=True, text=True).stdout.strip()  # noqa: E731
        mode = "quick" if self.a.quick else ("ci" if self.a.ci else "full")
        if self.a.llm:
            mode += " + llm"
        return {"started": dt.datetime.now().isoformat(timespec="seconds"), "timestamp": ts,
                "branch": g("rev-parse", "--abbrev-ref", "HEAD"), "head": g("log", "-1", "--format=%h %s"),
                "dirty": bool(g("status", "--porcelain")), "mode": mode,
                "command": "python scripts/release_gate.py " + " ".join(shlex.quote(x) for x in sys.argv[1:]),
                "python": self.py, "out": self.out}

    def env(self, **extra):
        # The gate's own children never see the owner's memory home: tests and harnesses that
        # forget to isolate would otherwise write into ~/.canongraph.
        # NO PYTHONPATH: a test that pip-installs a wheel into a venv sees the tree as "already
        # installed" through it (found by this gate: test_template_packaging_p0b failed only here).
        # Each stage script puts the tree on sys.path itself.
        e = {**{k: v for k, v in os.environ.items() if k != "PYTHONPATH"}, "PYTHONUNBUFFERED": "1",
             "CANONGRAPH_HOME": os.path.join(self.out, ".tmp-canongraph-home")}
        e.pop("CANONGRAPH_PROFILE", None)
        if self.a.ci:
            # CI has no model cache: let the source-engine stages fetch the pinned embedder.
            e["CG_GATE_HF_OFFLINE"] = "0"
        e.update({k: str(v) for k, v in extra.items()})
        return e

    def log_path(self, stage, name):
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60]
        return os.path.join(self.logs, f"{stage}--{slug}.log")

    def cmd(self, checks, name, cmd, *, stage, cwd=REPO, env=None, timeout=1800, parse=None,
            ok_rc=(0,)):
        """Run a command as ONE check: status from its exit code (and `parse`), log tail on fail."""
        log = self.log_path(stage, name)
        with open(log, "a") as fh:
            fh.write(f"$ (cd {cwd} && {' '.join(shlex.quote(c) for c in cmd)})\n")
        print(f"  … {name}", flush=True)
        r = C.run(cmd, env=env or self.env(), cwd=cwd, log_path=log, timeout=timeout)
        text = C.tail(log, 400)
        detail, status = (parse(text) if parse else ("", None)) or ("", None)
        if status is None:
            status = "pass" if r["rc"] in ok_rc else "fail"
        if r["timed_out"]:
            status, detail = "fail", f"TIMED OUT after {timeout}s. " + detail
        elif r["rc"] not in ok_rc and status == "pass":
            status, detail = "fail", f"exit {r['rc']}. " + detail
        row = checks.add(name, status, detail, seconds=r["seconds"])
        row["log"] = os.path.relpath(log, self.out)
        if status == "fail":
            row["tail"] = C.tail(log, 40)
        return row, text

    def script(self, checks, stage, script, *args, timeout=3600, env=None):
        """Run a scripts/gate/<script>.py stage and fold its JSON checks in."""
        res = os.path.join(self.logs, f"{stage}--{script}.json")
        log = self.log_path(stage, script)
        cmd = [self.py, os.path.join(HERE, "gate", f"{script}.py"), *args, "--result", res]
        with open(log, "a") as fh:
            fh.write(f"$ {' '.join(shlex.quote(c) for c in cmd)}\n")
        print(f"  … {script}.py", flush=True)
        r = C.run(cmd, env=env or self.env(), cwd=REPO, log_path=log, timeout=timeout)
        got = []
        if os.path.exists(res):
            got = json.load(open(res)).get("checks") or []
        for row in got:
            checks.items.append(row)
            mark = {"pass": "✓", "fail": "✗", "warn": "!", "skip": "·"}[row["status"]]
            print(f"    {mark} {row['name']}" + (f" — {R._one(row.get('detail'), 160)}" if row.get("detail") else ""))
            if row["status"] == "fail":
                row["log"] = os.path.relpath(log, self.out)
                row["tail"] = (row.get("detail") or "")[-3000:] if "Traceback" in (row.get("detail") or "") \
                    else C.tail(log, 30)
        if r["timed_out"] or (r["rc"] != 0 and not any(x["status"] == "fail" for x in got)):
            row = checks.fail(f"{script}.py", ("TIMED OUT" if r["timed_out"] else f"exit {r['rc']}")
                              + " with no failing check recorded")
            row["log"], row["tail"] = os.path.relpath(log, self.out), C.tail(log, 40)
        return got

    def run_stage(self, num, key, title, fn):
        a = self.a
        skip_reason = None
        if a.only and key not in a.only:
            skip_reason = "not selected (--only)"
        elif getattr(a, f"skip_{key.replace('-', '_')}", False):
            skip_reason = f"skipped (--skip-{key})"
        elif key == "llm" and not a.llm:
            skip_reason = "opt-in: --llm"
        st = {"num": num, "key": key, "title": title, "checks": [], "seconds": 0.0,
              "logs": [], "status": "skip", "reason": skip_reason}
        self.stages.append(st)
        if skip_reason:
            print(f"\n━━ {num} · {title} — {skip_reason}")
            self._write()
            return st
        print(f"\n━━ {num} · {title}", flush=True)
        checks = C.Checks()
        t0 = time.monotonic()
        try:
            fn(checks)
        except Exception as exc:  # noqa: BLE001
            row = checks.fail(f"{key}: the gate itself crashed", f"{type(exc).__name__}: {exc}")
            row["tail"] = traceback.format_exc()
        finally:
            C.kill_all()   # nothing a stage started survives it
        stray = os.path.join(self.out, ".tmp-canongraph-home")
        if os.path.isdir(stray):
            # Something in this stage opened a memory without its own CANONGRAPH_HOME: without the
            # gate's fallback it would have written into the OWNER's ~/.canongraph.
            checks.warn("every child isolated its memory home",
                        f"a child fell back to CANONGRAPH_HOME and created {sorted(os.listdir(stray))[:5]}"
                        " — without the gate's fallback that would be the owner's ~/.canongraph")
            shutil.rmtree(stray, ignore_errors=True)
        st["checks"] = checks.items
        st["seconds"] = round(time.monotonic() - t0, 1)
        st["status"] = R.stage_status(checks.items)
        st["reason"] = None
        st["logs"] = sorted(os.path.relpath(os.path.join(self.logs, f), self.out)
                            for f in os.listdir(self.logs) if f.startswith(key + "--"))
        print(f"   → {R.WORD[st['status']]} in {R._fmt_s(st['seconds'])}")
        self._write()
        return st

    def _write(self):
        self.meta["seconds"] = round(time.monotonic() - self.t0, 1)
        self.meta["engine"] = self.engine_bin
        R.write_all(self.out, self.meta, self.stages)

    # ── stages ────────────────────────────────────────────────────────────────────────────
    def s_preflight(self, ch):
        args = ["--python", self.py] + (["--ci"] if self.a.ci else []) + (["--llm"] if self.a.llm else [])
        # The licence audit inventories the GATE's build (the frozen engine it is about to test).
        self.script(ch, "preflight", "preflight", *args, timeout=600,
                    env=self.env(CG_BUILD_SCRATCH=GATE_SCRATCH))

    def s_audit(self, ch):
        """pip-audit (hashed locks) + cargo audit + npm audit. Network: skipped under --ci."""
        self.script(ch, "audit", "audit", *(["--ci"] if self.a.ci else []), timeout=900)

    def s_unit(self, ch):
        a = self.a

        def pytest_parse(text):
            m = re.findall(r"^=*\s*(.*\b(?:passed|failed|error)\b.*) in [\d.]+s.*$", text, re.M)
            line = m[-1].strip("= ") if m else ""
            bad = re.search(r"(\d+) (failed|error)", line)
            return (line or "no summary line", "fail" if bad or not line else "pass")
        tests = (["tests/test_mcp_write_gates.py", "tests/test_rest_write_gates.py",
                  "tests/test_server_tools_registered.py", "tests/test_sidecar_freeze.py",
                  "tests/test_tables.py", "tests/test_sources.py", "tests/test_migrations.py"]
                 if a.quick else [])
        n = max(1, a.repeat)
        failed_by_run = []
        for i in range(n):
            label = "python: pytest" + (" (quick subset)" if a.quick else "") + \
                (f" — run {i + 1}/{n}" if n > 1 else "")
            row, text = self.cmd(ch, label, [self.py, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                                             "-rfE", *tests], stage="unit",
                                 timeout=3600, parse=pytest_parse,
                                 env=self.env(TMPDIR=C.mktemp("cg-gate-pytest-")))
            names = sorted(set(re.findall(r"^(?:FAILED|ERROR) (\S+)", C.tail(
                os.path.join(self.out, row["log"]), 3000), re.M)))
            failed_by_run.append(names)
            if names:
                row["detail"] += " — " + ", ".join(names[:10])
        if n > 1:
            ever = sorted({x for r in failed_by_run for x in r})
            always = sorted(set.intersection(*[set(r) for r in failed_by_run])) if failed_by_run else []
            flaky = [x for x in ever if x not in always]
            ch.expect(f"python: no flaky tests over {n} runs", not flaky,
                      ("FLAKY (failed in some runs, passed in others): " + ", ".join(
                          f"{x} ({sum(x in r for r in failed_by_run)}/{n})" for x in flaky))
                      if flaky else f"{len(always)} consistent failure(s), 0 flaky")
        app = os.path.join(REPO, "desktop", "app")
        self.cmd(ch, "app: npm ci", ["npm", "ci", "--no-audit", "--no-fund"], stage="unit", cwd=app,
                 timeout=900)

        def vitest_parse(text):
            m = re.findall(r"Tests\s+(.*)$", text, re.M)
            line = re.sub(r"\x1b\[[0-9;]*m", "", m[-1]).strip() if m else "no summary"
            return (line, "fail" if "failed" in line else None)
        self.cmd(ch, "app: vitest", ["npm", "test"], stage="unit", cwd=app, timeout=900, parse=vitest_parse)

        def check_parse(text):
            # TTY: "svelte-check found 0 errors and 0 warnings"; piped: "COMPLETED 436 FILES 0
            # ERRORS 0 WARNINGS 0 FILES_WITH_PROBLEMS"
            m = re.findall(r"svelte-check found (.*)$", text, re.M) or [
                f"{a} files, {b} errors, {c} warnings" for a, b, c in
                re.findall(r"COMPLETED (\d+) FILES (\d+) ERRORS (\d+) WARNINGS", text)]
            line = m[-1] if m else ""
            if not line:
                return ("no summary line", "fail")
            errs = re.search(r"(\d+) errors?", line)
            warns = re.search(r"(\d+) warnings?", line)
            if errs and int(errs.group(1)):
                return (line, "fail")
            return (line or "no summary", "warn" if warns and int(warns.group(1)) else None)
        self.cmd(ch, "app: svelte-check", ["npm", "run", "check"], stage="unit", cwd=app,
                 timeout=900, parse=check_parse)
        tauri = os.path.join(REPO, "desktop", "src-tauri")
        placeholders = []
        for d in ("engine", "llama"):
            p = os.path.join(tauri, d)
            if not os.path.isdir(p):      # CI's trick: tauri-build needs the resource dirs to exist
                os.makedirs(p)
                open(os.path.join(p, ".keep"), "w").close()
                placeholders.append(d)

        def cargo_parse(text):
            rs = re.findall(r"test result: (\w+)\. (\d+) passed; (\d+) failed; (\d+) ignored", text)
            if not rs:
                return ("no test result line", "fail")
            p_ = sum(int(r[1]) for r in rs)
            f_ = sum(int(r[2]) for r in rs)
            i_ = sum(int(r[3]) for r in rs)
            return (f"{p_} passed, {f_} failed, {i_} ignored"
                    + (f" (placeholder {'/'.join(placeholders)} staged)" if placeholders else ""),
                    "fail" if f_ else None)
        dist = os.path.join(app, "dist", "index.html")
        if not os.path.exists(dist):   # generate_context! embeds frontendDist
            self.cmd(ch, "app: vite build (for cargo)", ["npm", "run", "build"], stage="unit",
                     cwd=app, timeout=600)
        self.cmd(ch, "rust: cargo test", [shutil.which("cargo") or os.path.expanduser("~/.cargo/bin/cargo"), "test", "--locked"],
                 stage="unit", cwd=tauri, timeout=3600, parse=cargo_parse)

    def s_eval(self, ch):
        args = ["--python", self.py, "--log", self.log_path("eval", "evals-detail")]
        if self.a.quick:
            args.append("--quick")
        if self.a.ci:
            args.append("--ci")
        self.script(ch, "eval", "evals", *args, timeout=3600,
                    env=self.env(HF_HUB_OFFLINE="0" if self.a.ci else "1"))

    def s_build(self, ch):
        a = self.a
        if a.quick and os.path.isdir(self.app):
            age = (time.time() - os.path.getmtime(os.path.join(self.app, "Contents", "Info.plist"))) / 3600
            ch.warn("build", f"--quick: reusing the existing bundle ({age:.1f} h old) — NOT rebuilt "
                             f"from this tree")
        else:
            if a.clean_build:
                scratch = C.mktemp("cg-gate-cleanbuild-")
                note = f"clean scratch {scratch}"
            else:
                scratch = GATE_SCRATCH
                if not os.path.isdir(scratch) and os.path.isdir(DEFAULT_SCRATCH):
                    # APFS clone (copy-on-write, seconds): the default scratch's venv + PyInstaller
                    # cache seed the gate's own, and the owner's build dir is never written.
                    subprocess.run(["cp", "-cR", DEFAULT_SCRATCH, scratch], check=False)
                note = f"reused scratch {scratch}"
            t_start = time.time()

            def build_parse(text):
                skips = re.findall(r"^\s+(?:.*)?SKIPPED.*$", text, re.M)
                done = re.findall(r"✓ done in (\d+)s", text)
                return (f"{note}; " + (f"done in {done[-1]}s" if done else "no 'done' line")
                        + (f"; {len(skips)} step(s) skipped (announced in the log)" if skips else ""),
                        None if done else "fail")
            self.cmd(ch, "desktop/build.sh --no-install", ["./desktop/build.sh", "--no-install"],
                     stage="build", timeout=7200, parse=build_parse,
                     # The gate tests what SHIPS: every switch a release build (Developer ID /
                     # DMG) turns on by default is on here too, explicitly — CG_BUNDLE_NOTICES=1
                     # (THIRD_PARTY_NOTICES regenerated from the audit and bundled). Only the signing identity and the DMG differ (ad-hoc, .app).
                     env=self.env(CG_BUILD_SCRATCH=scratch, **RELEASE_SWITCHES))
            # CG_BUNDLE_NOTICES=1 regenerated legal/THIRD_PARTY_NOTICES.* from THIS build's
            # inventory (notices.py). If that changed the committed files, what the repository
            # shows is not what ships: fail, and leave the regenerated files for review + commit.
            legal = ["legal/THIRD_PARTY_NOTICES.md", "legal/THIRD_PARTY_NOTICES.txt"]
            diff = subprocess.run(["git", "diff", "--stat", "--", *legal], cwd=REPO,
                                  capture_output=True, text=True).stdout.strip()
            chk = subprocess.run([self.py, os.path.join(REPO, "scripts", "licenses", "notices.py"),
                                  "--check"], cwd=REPO, capture_output=True, text=True,
                                 env=self.env(CG_BUILD_SCRATCH=scratch))
            ch.expect("committed THIRD_PARTY_NOTICES match the build (notices.py --check)",
                      not diff and chk.returncode == 0,
                      "current" if not diff and chk.returncode == 0 else
                      ((f"the build regenerated them — review and commit: {diff.splitlines()[-1]}"
                        if diff else "") + " " + (chk.stdout.strip().splitlines() or [""])[-1]).strip())
            plist = os.path.join(self.app, "Contents", "Info.plist")
            fresh = os.path.exists(plist) and os.path.getmtime(
                os.path.join(self.app, "Contents", "MacOS", "canongraph-desktop")) >= t_start - 5
            ch.expect("the bundle was (re)built by this run", fresh,
                      "bundle binary is newer than the build start" if fresh else
                      "the .app was NOT refreshed — build.sh pipes `cargo tauri build` through "
                      "`grep … || true`, so a cargo failure does not stop the script (see the build log)")
        self.script(ch, "build", "package", "--app", self.app, timeout=1800)

    def _engine(self):
        b = os.path.join(self.app, "Contents", "Resources", "engine", "cg-sidecar")
        return b if os.path.exists(b) else None

    def _need_engine(self, ch):
        if self.a.engine == "source":
            return None
        if not self.engine_bin:
            ch.fail("frozen engine present", f"no built engine at {self.app} — run the build stage "
                                             "(or pass --engine source)")
            return False
        return self.engine_bin

    def s_frozen(self, ch):
        b = self._need_engine(ch)
        if not b:
            if b is None:
                ch.skip("frozen smoke", "--engine source: no frozen binary under test")
            return
        smoke = os.path.join(REPO, "desktop", "smoke_frozen.py")

        def smoke_parse(text):
            ok = re.findall(r"✓ frozen smoke: (.*)$", text, re.M)
            return (ok[-1] if ok else "FROZEN SMOKE FAILED", None if ok else "fail")
        self.cmd(ch, "smoke_frozen.py on the built engine", [self.py, smoke, b], stage="frozen",
                 timeout=1800, parse=smoke_parse)
        if self.a.quick:
            ch.skip("offline proof", "--quick")
            return
        if sys.platform != "darwin" or not shutil.which("sandbox-exec"):
            ch.skip("offline proof", "sandbox-exec is macOS-only")
            return
        # positive control: the profile really blocks the network, and really allows loopback
        ctl = subprocess.run(["sandbox-exec", "-p", SANDBOX_OFFLINE, "/usr/bin/curl", "-sS", "-m", "8",
                              "-o", "/dev/null", "https://huggingface.co"], capture_output=True, text=True)
        port = C.free_port()
        srv = C.spawn([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1"],
                      cwd=C.mktemp("cg-gate-http-"))
        time.sleep(0.8)
        lo = subprocess.run(["sandbox-exec", "-p", SANDBOX_OFFLINE, "/usr/bin/curl", "-sS", "-m", "8",
                             "-o", "/dev/null", f"http://127.0.0.1:{port}/"], capture_output=True, text=True)
        C.stop(srv)
        ch.expect("offline sandbox: blocks the internet, allows loopback",
                  ctl.returncode != 0 and lo.returncode == 0,
                  f"huggingface.co → curl exit {ctl.returncode} ({ctl.stderr.strip()[:80]}); "
                  f"127.0.0.1 → exit {lo.returncode}")
        wrap = os.path.join(C.mktemp("cg-gate-offline-"), "cg-sidecar-offline")
        with open(wrap, "w") as fh:
            fh.write(f"#!/bin/sh\nexec /usr/bin/sandbox-exec -p {shlex.quote(SANDBOX_OFFLINE)} "
                     f"{shlex.quote(b)} \"$@\"\n")
        os.chmod(wrap, 0o755)
        self.cmd(ch, "smoke_frozen.py with ALL outbound network denied (sandbox-exec)",
                 [self.py, smoke, wrap], stage="frozen", timeout=1800, parse=smoke_parse)

    def s_journey(self, ch):
        b = self._need_engine(ch)
        if b is False:
            return
        app = os.path.join(REPO, "desktop", "app")
        if not os.path.exists(os.path.join(app, "dist", "index.html")) or self.a.skip_build or self.a.quick:
            self.cmd(ch, "app: vite build (for the e2e)", ["npm", "run", "build"], stage="journey",
                     cwd=app, timeout=600)
        if not self.a.quick:
            self._e2e(ch, b, llm=False)
        else:
            ch.skip("app e2e (real.mjs)", "--quick")
        jargs = ["--bin", b] if b else ["--source", "--python", self.py]
        if not b and self._ocr_helper():
            jargs += ["--ocr-helper", self._ocr_helper()]
        self.script(ch, "journey", "journey", *jargs,
                    "--engine-log", self.log_path("journey", "engine"), timeout=3600)

    def _ocr_helper(self):
        import glob
        c = glob.glob(os.path.expanduser("~/Library/Caches/CanonGraph/build*/ocr/*/cg-ocr"))
        return c[0] if c else None

    def _e2e(self, ch, b, llm):
        app = os.path.join(REPO, "desktop", "app")
        shots = os.path.join(self.out, "screenshots", "e2e-llm" if llm else "e2e")
        env = self.env(E2E_OUT=shots, CG_REPO=REPO,
                       CG_LLAMA_DIR=os.path.join(self.app, "Contents", "Resources", "llama")
                       if os.path.isdir(self.app) else os.path.join(REPO, "desktop", "src-tauri", "llama"))
        if b:
            env["CG_SIDECAR_BIN"] = b
            # The harness sets the engine's HF_HOME to the dev cache unless one is given: point it
            # at the BUNDLE's own models so the frozen engine is tested with what it ships.
            env["HF_HOME"] = os.path.join(os.path.dirname(b), "_internal", "hf")
        else:
            env["CG_PYTHON"] = self.py
        if llm:
            env["CG_E2E_LLM"] = "1"
        # The engine's own error lines (tracebacks, 5xx) in the log: a failed API response is
        # otherwise a status code with no cause — a 500/502 in one gate run of the tour's sample
        # memory flow could not be diagnosed from the report for exactly that reason.
        env["E2E_ENGINE_LOG"] = "1"

        def parse(text):
            m = re.findall(r"^(\d+) steps · (\d+) failed API responses · (\d+) problems$", text, re.M)
            if not m:
                return ("no summary line — the harness crashed", "fail")
            steps, api, probs = (int(x) for x in m[-1])
            errs = [ln.strip() for ln in text.splitlines() if ln.strip().startswith(("API ", "✗ "))]
            return (f"{steps} steps · {api} failed API responses · {probs} problems"
                    + (": " + " | ".join(errs[:6]) if errs else ""),
                    "fail" if api or probs else "pass")
        self.cmd(ch, "app e2e (real.mjs" + (", CG_E2E_LLM=1" if llm else "") + ") vs the "
                 + ("frozen" if b else "source") + " engine", ["node", "e2e/real.mjs"],
                 stage="llm" if llm else "journey", cwd=app, env=env,
                 timeout=5400 if llm else 2400, parse=parse)

    def s_agents(self, ch):
        b = self._need_engine(ch)
        if b is False:
            return
        args = ["--python", self.py, "--log", self.log_path("agents", "servers")]
        if b:
            args += ["--bin", b]
        self.script(ch, "agents", "agent_door", *args, timeout=2400)

    def s_clean_machine(self, ch):
        if sys.platform != "darwin":
            ch.skip("clean machine", "macOS only")
            return
        if not os.path.isdir(self.app):
            ch.fail("built app present", f"no app at {self.app} — run the build stage")
            return
        self.script(ch, "clean-machine", "clean_machine", "--app", self.app, timeout=2400)

    def s_upgrade(self, ch):
        b = self._need_engine(ch)
        if b is False:
            return
        args = ["--python", self.py, "--log", self.log_path("upgrade", "fixtures")]
        if b:
            args += ["--bin", b]
        if self.a.quick:
            args += ["--only", "v18"]
        if self.a.owner_copies:
            args.append("--owner-copies")
        self.script(ch, "upgrade", "upgrade", *args, timeout=3600)

    def s_perf(self, ch):
        b = self._need_engine(ch)
        if b is False:
            return
        args = ["--python", self.py, "--engine-log", self.log_path("perf", "engine")]
        if b:
            args += ["--bin", b]
        self.script(ch, "perf", "perf", *args, timeout=3600)

    def s_acceptance(self, ch):
        """cg35: the end-to-end acceptance harness in its FAST mode (the fictional data room,
        minutes): import → extraction → curation → Needs you / conflicts → the Q&A set over MCP →
        graph health → DB size → the import queue → latency → re-import, judged against the
        plan's scorecard (scripts/e2e_acceptance.py; the full mode runs nightly or by hand)."""
        if self.a.quick:
            ch.skip("acceptance (fast)", "--quick")
            return
        b = self._need_engine(ch)
        if b is False:
            return
        args = ["--out", os.path.join(self.out, "acceptance")]
        args += ["--bin", b] if b else ["--python", self.py]
        self.script(ch, "acceptance", "acceptance", *args, timeout=3600)

    def s_llm(self, ch):
        b = self._need_engine(ch)
        if b is False:
            return
        llama = os.path.join(self.app, "Contents", "Resources", "llama")
        if not os.path.isdir(llama):
            llama = os.path.join(REPO, "desktop", "src-tauri", "llama")
        self._e2e(ch, b, llm=True)
        args = ["--python", self.py, "--llama-dir", llama, "--log", self.log_path("llm", "llama-server"),
                "--engine-log", self.log_path("llm", "engine")]
        if b:
            args += ["--bin", b]
        self.script(ch, "llm", "llm", *args, timeout=5400)

    # ── owner-state hygiene ───────────────────────────────────────────────────────────────
    @staticmethod
    def owner_fingerprint():
        paths = ["~/Applications/CanonGraph.app/Contents/Info.plist",
                 "~/Applications/CanonGraph.app/Contents/MacOS/canongraph-desktop",
                 "/Applications/CanonGraph.app/Contents/Info.plist",
                 "~/.local/share/uv/tools/canongraph/uv-receipt.toml",
                 "~/.local/share/uv/tools/canongraph", "~/.local/bin/canongraph"]
        fp = {}
        for p in paths:
            p = os.path.expanduser(p)
            try:
                st = os.lstat(p)
                fp[p] = (st.st_mtime_ns, st.st_size, os.path.realpath(p))
            except OSError:
                fp[p] = None
        home = os.path.expanduser("~/.canongraph")
        memories = sorted(os.listdir(home)) if os.path.isdir(home) else []
        return fp, memories

    def hygiene(self, before):
        ch = C.Checks()
        fp0, mem0 = before
        fp1, mem1 = self.owner_fingerprint()
        changed = [p for p in fp0 if fp0[p] != fp1.get(p)]
        ch.expect("owner installs untouched (~/Applications, /Applications, ~/.local uv tool + bin)",
                  not changed, ", ".join(changed) or f"{sum(v is not None for v in fp0.values())} "
                                                  "paths identical")
        ch.expect("owner memories untouched (~/.canongraph entries)", mem0 == mem1,
                  "same entries" if mem0 == mem1 else
                  f"{len(mem0)} → {len(mem1)} entries (the owner's own app/agents may have "
                  "changed this concurrently — check)", warn_only=True)
        leftover = subprocess.run(["pgrep", "-fl", "cg-gate-"], capture_output=True, text=True).stdout.strip()
        ch.expect("no gate processes left running", not leftover, leftover[:300] or "none")
        stray = os.path.join(self.out, ".tmp-canongraph-home")
        if os.path.isdir(stray):
            ch.warn("child processes wrote to the fallback CANONGRAPH_HOME",
                    f"{os.listdir(stray)[:5]} (removed)")
            shutil.rmtree(stray, ignore_errors=True)
        return ch

    def main(self):
        before = self.owner_fingerprint()
        print(f"CanonGraph release gate → {self.out}\n  python: {self.py}\n  mode:   {self.meta['mode']}")
        fns = {k: getattr(self, f"s_{k.replace('-', '_')}") for k, _ in STAGES}
        try:
            for i, (key, title) in enumerate(STAGES):
                if key == "frozen":        # after the build stage, whether or not it ran
                    self.engine_bin = self._engine() if self.a.engine == "frozen" else None
                self.run_stage(i, key, title, fns[key])
        except KeyboardInterrupt:
            self.meta["interrupted"] = True
            print("\ninterrupted — writing the partial report")
        finally:
            C.kill_all()
            hy = self.hygiene(before)
            self.stages.append({"num": "✓", "key": "hygiene", "title": "Gate hygiene",
                                "checks": hy.items, "seconds": 0, "logs": [],
                                "status": R.stage_status(hy.items), "reason": None})
            self.stages.append({"num": len(STAGES), "key": "manual", "title": "Manual checklist (below)",
                                "checks": [], "seconds": 0, "logs": [], "status": "todo",
                                "reason": "a person, ~5 minutes — see the checklist"})
            self.meta["finished"] = dt.datetime.now().isoformat(timespec="seconds")
            self._write()
        verdict = R.overall([s for s in self.stages if s["status"] != "skip"])
        print(f"\n{'═' * 72}\n{R.WORD[verdict]} in {R._fmt_s(self.meta['seconds'])}")
        for s in self.stages:
            print(f"  {str(s['num']):>2} {R.WORD[s['status']]:<4} {R._fmt_s(s['seconds']):>7}  {s['title']}")
        print(f"\nreport: {os.path.join(self.out, 'report.html')}\n        "
              f"{os.path.join(self.out, 'report.md')}")
        return 1 if verdict == "fail" else 0


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog=__doc__.split("\n\n", 1)[1])
    ap.add_argument("--quick", action="store_true", help="the fast subset (~10 min)")
    ap.add_argument("--llm", action="store_true", help="also run the local-model stage")
    ap.add_argument("--ci", action="store_true", help="CI mode: no model weights / no build expected")
    ap.add_argument("--only", type=lambda s: set(s.split(",")), help="comma-separated stage names")
    for key, title in STAGES:
        ap.add_argument(f"--skip-{key}", action="store_true", help=f"skip: {title}")
    ap.add_argument("--repeat", type=int, default=1, metavar="N",
                    help="run the Python suite N times and name any test that fails only sometimes")
    ap.add_argument("--clean-build", action="store_true",
                    help="build in a FRESH temp scratch (slow: new venv + full freeze)")
    ap.add_argument("--engine", choices=("frozen", "source"), default="frozen",
                    help="what stages 4-9 test (default: the frozen engine in the built app)")
    ap.add_argument("--owner-copies", action="store_true",
                    help="stage 7 also opens COPIES of ~/.canongraph/* (counts only in the report)")
    ap.add_argument("--python", help="the dev python (default: $CG_GATE_PYTHON, .venv, the main "
                                     "checkout's .venv)")
    ap.add_argument("--out", help="report directory (default: release-report/<timestamp>)")
    ap.add_argument("--no-caffeinate", action="store_true")
    a = ap.parse_args(argv)
    if a.only:
        bad = a.only - {k for k, _ in STAGES}
        if bad:
            ap.error(f"unknown stage(s) {sorted(bad)}")
    return a


def main(argv=None):
    a = parse_args(argv)
    C.install_handlers()
    if sys.platform == "darwin" and not a.no_caffeinate and shutil.which("caffeinate"):
        # Keep the Mac awake for exactly as long as this process lives (-w: it exits with us).
        # NOT C.spawn: every stage reaps what C.spawn registered, and this must outlive them.
        subprocess.Popen(["caffeinate", "-dimsu", "-w", str(os.getpid())],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return Gate(a).main()


if __name__ == "__main__":
    sys.exit(main())
