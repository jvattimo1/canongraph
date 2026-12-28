"""Stage 1b — dependency audit: known vulnerabilities in what the app is built from.

    python scripts/gate/audit.py [--ci] [--offline] [--allowlist FILE] [--result out.json]

  * pip-audit   the hashed engine lock (requirements-engine.lock) — the exact set the frozen engine
                is installed from — plus the CI lock (requirements-lock.txt)
  * cargo audit desktop/src-tauri/Cargo.lock
  * npm audit   --omit=dev in desktop/app (what the webview ships)

SEVERITY. High and Critical FAIL the stage; Moderate/Low/Info are reported (WARN) and never fail.
pip-audit's database records carry NO severity, so a Python advisory is `unknown`, and unknown is
treated as High: it fails until the advisory is rated in the allow-list or fixed. cargo-audit gives
a CVSS vector (scored here); a cargo-audit WARNING (unmaintained, unsound, yanked) is reported only.

ALLOW-LIST (scripts/gate/audit-allowlist.json): an advisory the owner has looked at and accepts.
Every entry needs an id, a reason and an expiry date (YYYY-MM-DD, at most MAX_ALLOW_DAYS out). An
entry without a reason or date, or past its date, is itself a FAILURE: an accepted risk is
re-decided on a date, it is never forgotten. An entry may also set `package`, and `severity`
(the rating to use for an unrated advisory).

TOOLS. If a tool is not installed the stage says so and FAILS (a release must not pass an audit
that did not run). pip-audit may come from `uvx`. `--ci` / `--offline` skip the whole stage, like
the other stages that need the network: these tools send package NAMES AND VERSIONS to public
vulnerability databases (osv.dev / pypi.org, rustsec.org, registry.npmjs.org) — build machine only,
never the shipped app (legal/NETWORK_INVENTORY.md, section C).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import re
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from scripts.gate.common import REPO, Checks, stage_main  # noqa: E402

DEFAULT_ALLOWLIST = os.path.join(REPO, "scripts", "gate", "audit-allowlist.json")
MAX_ALLOW_DAYS = 180          # an acceptance never lasts longer than half a year without a re-decision
ORDER = ["unknown", "info", "low", "moderate", "high", "critical"]
BLOCKING = {"unknown", "high", "critical"}
PYTHON_LOCKS = ("requirements-engine.lock", "requirements-lock.txt")
TOOL_TIMEOUT = 600


# ── severity ──────────────────────────────────────────────────────────────────────────────────
def norm_severity(s: Optional[str]) -> str:
    s = {"medium": "moderate", "important": "high", "none": "info", "informational": "info"}.get(
        (s or "").strip().lower(), (s or "").strip().lower())
    return s if s in ORDER else "unknown"


def cvss3_score(vector: str) -> Optional[float]:
    """CVSS v3.x base score from a vector string, or None when it is not a v3 vector."""
    m = dict(p.split(":", 1) for p in (vector or "").split("/") if ":" in p)
    if not (m.get("CVSS", "").startswith("3")):
        return None
    try:
        av = {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2}[m["AV"]]
        ac = {"L": 0.77, "H": 0.44}[m["AC"]]
        changed = m["S"] == "C"
        pr = {"N": 0.85, "L": 0.68 if changed else 0.62, "H": 0.5 if changed else 0.27}[m["PR"]]
        ui = {"N": 0.85, "R": 0.62}[m["UI"]]
        cia = {"H": 0.56, "L": 0.22, "N": 0.0}
        iss = 1 - (1 - cia[m["C"]]) * (1 - cia[m["I"]]) * (1 - cia[m["A"]])
    except KeyError:
        return None
    impact = 7.52 * (iss - 0.029) - 3.25 * (iss - 0.02) ** 15 if changed else 6.42 * iss
    if impact <= 0:
        return 0.0
    expl = 8.22 * av * ac * pr * ui
    raw = min(1.08 * (impact + expl), 10) if changed else min(impact + expl, 10)
    return math.ceil(raw * 10 - 1e-9) / 10


def severity_from_score(score: Optional[float]) -> str:
    if score is None:
        return "unknown"
    return "critical" if score >= 9 else "high" if score >= 7 else "moderate" if score >= 4 else \
        "low" if score > 0 else "info"


# ── parsers: tool JSON -> findings (pure) ─────────────────────────────────────────────────────
def finding(tool: str, fid: str, package: str, version: str, severity: str, fix: str = "",
            aliases: Optional[List[str]] = None, title: str = "", blocking: Optional[bool] = None) -> Dict[str, Any]:
    return {"tool": tool, "id": fid, "package": package, "version": version, "severity": severity,
            "fix": fix, "aliases": aliases or [], "title": title,
            "blocking": severity in BLOCKING if blocking is None else blocking}


def parse_pip_audit(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    out, seen = [], set()
    for dep in data.get("dependencies", []):
        for v in dep.get("vulns", []):
            key = (dep["name"], dep.get("version"), v["id"])
            if key in seen:
                continue
            seen.add(key)
            out.append(finding("pip-audit", v["id"], dep["name"], dep.get("version", ""), "unknown",
                               ", ".join(v.get("fix_versions") or []), v.get("aliases") or [],
                               (v.get("description") or "")[:100]))
    return out


def parse_cargo_audit(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for item in (data.get("vulnerabilities") or {}).get("list", []):
        adv, pkg = item.get("advisory", {}), item.get("package", {})
        sev = norm_severity(adv.get("severity")) if adv.get("severity") else \
            severity_from_score(cvss3_score(adv.get("cvss") or ""))
        out.append(finding("cargo-audit", adv.get("id", "?"), pkg.get("name", "?"), pkg.get("version", ""), sev,
                           ", ".join((item.get("versions") or {}).get("patched") or []),
                           adv.get("aliases") or [], adv.get("title", "")))
    for kind, items in (data.get("warnings") or {}).items():     # unmaintained / unsound / yanked
        for item in items or []:
            adv, pkg = item.get("advisory") or {}, item.get("package", {})
            out.append(finding("cargo-audit", adv.get("id") or f"{kind}:{pkg.get('name', '?')}",
                               pkg.get("name", "?"), pkg.get("version", ""), "low", "",
                               adv.get("aliases") or [], f"{kind}: {adv.get('title', '')}", blocking=False))
    return out


def parse_npm_audit(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for name, v in (data.get("vulnerabilities") or {}).items():
        advs = [x for x in v.get("via", []) if isinstance(x, dict)]
        fix = v.get("fixAvailable")
        fixs = (f"{fix.get('name')}@{fix.get('version')}" if isinstance(fix, dict) else "yes" if fix else "")
        if not advs:        # only a dependent of a vulnerable package: the root cause carries the advisory
            continue
        for a in advs:
            gh = re.search(r"(GHSA-[\w-]+)", a.get("url") or "")
            out.append(finding("npm-audit", gh.group(1) if gh else str(a.get("source", name)), a.get("name", name),
                               "", norm_severity(a.get("severity") or v.get("severity")), fixs, [],
                               a.get("title", "")))
    return out


# ── allow-list ────────────────────────────────────────────────────────────────────────────────
def load_allowlist(path: str, today: dt.date) -> Tuple[List[Dict[str, Any]], List[str]]:
    """(active entries, problems). A malformed or expired entry never suppresses anything and is a
    problem the stage fails on."""
    if not os.path.isfile(path):
        return [], []
    try:
        raw = json.load(open(path))
    except (OSError, ValueError) as exc:
        return [], [f"allow-list unreadable: {exc}"]
    entries = raw.get("allow", raw) if isinstance(raw, dict) else raw
    active, problems = [], []
    for i, e in enumerate(entries if isinstance(entries, list) else []):
        label = (e or {}).get("id") or f"entry #{i + 1}"
        if not isinstance(e, dict) or not e.get("id"):
            problems.append(f"allow-list {label}: no id")
            continue
        if not str(e.get("reason", "")).strip():
            problems.append(f"allow-list {label}: a reason is required")
            continue
        try:
            exp = dt.date.fromisoformat(str(e.get("expires", "")))
        except ValueError:
            problems.append(f"allow-list {label}: expires must be a date (YYYY-MM-DD)")
            continue
        if exp < today:
            problems.append(f"allow-list {label}: EXPIRED on {exp} — re-decide it or fix the dependency")
            continue
        if (exp - today).days > MAX_ALLOW_DAYS:
            problems.append(f"allow-list {label}: expires {exp}, more than {MAX_ALLOW_DAYS} days out")
            continue
        active.append(e)
    return active, problems


def allowed(f: Dict[str, Any], active: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    ids = {f["id"], *f["aliases"]}
    for e in active:
        if e["id"] in ids and (not e.get("package") or e["package"].lower() == f["package"].lower()):
            return e
    return None


def apply_allowlist(findings: List[Dict[str, Any]], active: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Each finding with `allowed_by` (the entry's reason) set when accepted; an entry's `severity`
    rates an unrated advisory (so accepting it as Moderate stops it counting as unknown-High)."""
    out = []
    for f in findings:
        e = allowed(f, active)
        g = dict(f, allowed_by=None)
        if e:
            g["allowed_by"] = e["reason"]
            if e.get("severity") and f["severity"] == "unknown":
                g["severity"] = norm_severity(e["severity"])
        out.append(g)
    return out


def judge(findings: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """(blocking, reported, accepted). A rated entry in the allow-list that is still High+ is
    accepted, not blocking: that is what the allow-list is for."""
    blocking = [f for f in findings if f["blocking"] and not f.get("allowed_by")]
    accepted = [f for f in findings if f.get("allowed_by")]
    reported = [f for f in findings if not f["blocking"] and not f.get("allowed_by")]
    return blocking, reported, accepted


# ── running the tools ─────────────────────────────────────────────────────────────────────────
def find_tool(name: str) -> Optional[List[str]]:
    """argv prefix for a tool, or None when it is not installed. pip-audit may run through uvx."""
    home = os.path.expanduser(f"~/.cargo/bin/{name}")
    p = shutil.which(name) or (home if os.access(home, os.X_OK) else None)
    if p:
        return [p]
    if name == "pip-audit" and shutil.which("uvx"):
        return [shutil.which("uvx"), "pip-audit"]
    return None


def run_json(argv: List[str], cwd: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """Run a tool, parse its stdout as JSON. These tools exit 1 WHEN THEY FIND ADVISORIES, so the
    exit code is not a failure; unparseable output is."""
    try:
        r = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=TOOL_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"{type(exc).__name__}: {exc}"
    try:
        return json.loads(r.stdout), ""
    except ValueError:
        return None, ((r.stderr or r.stdout).strip()[-300:] or f"exit {r.returncode}, no output")


def audit(checks: Checks, args, today: Optional[dt.date] = None, runner=run_json, finder=find_tool) -> None:
    if args.ci or args.offline:
        checks.skip("dependency audit", "--ci/--offline: the audit tools query public vulnerability "
                    "databases; a release run does it")
        return
    today = today or dt.date.today()
    active, problems = load_allowlist(args.allowlist, today)
    for p in problems:
        checks.fail("allow-list", p)
    if not problems:
        checks.ok("allow-list", f"{len(active)} active entr{'y' if len(active) == 1 else 'ies'}, none expired")

    jobs = []   # (label, tool, argv-tail builder, parser, cwd)
    for lock in PYTHON_LOCKS:
        jobs.append((f"pip-audit {lock}", "pip-audit",
                     ["-r", os.path.join(REPO, lock), "--require-hashes", "--disable-pip", "-f", "json"],
                     parse_pip_audit, REPO))
    jobs.append(("cargo audit Cargo.lock", "cargo-audit", None, parse_cargo_audit,
                 os.path.join(REPO, "desktop", "src-tauri")))
    jobs.append(("npm audit --omit=dev", "npm", ["audit", "--omit=dev", "--json"], parse_npm_audit,
                 os.path.join(REPO, "desktop", "app")))
    all_findings: List[Dict[str, Any]] = []
    for label, tool, tail, parser, cwd in jobs:
        prefix = finder(tool)
        if prefix is None:
            hint = {"pip-audit": "install: uv tool install pip-audit (or have uvx on PATH)",
                    "cargo-audit": "install: cargo install cargo-audit --locked",
                    "npm": "install npm"}[tool]
            checks.fail(label, f"{tool} is NOT INSTALLED, so this was NOT audited — {hint}")
            continue
        if tool == "cargo-audit":
            argv = prefix + ["audit", "--json"]      # the binary is `cargo-audit audit`
        else:
            argv = prefix + tail
        data, err = runner(argv, cwd)
        if data is None:
            checks.fail(label, f"the audit did not produce a report: {err}")
            continue
        fs = parser(data)
        for f in fs:
            f["source"] = label
        all_findings += fs
        blocking, reported, accepted = judge(apply_allowlist(fs, active))
        detail = f"{len(fs)} advisor{'y' if len(fs) == 1 else 'ies'}" if fs else "no known advisories"
        if blocking:
            checks.fail(label, f"{detail}: " + "; ".join(_fmt(f) for f in blocking[:12]) +
                        (f" … +{len(blocking) - 12} more" if len(blocking) > 12 else ""))
        elif reported:
            checks.warn(label, f"{detail}, none High/Critical: " + "; ".join(_fmt(f) for f in reported[:8]))
        else:
            checks.ok(label, detail + (f" ({len(accepted)} accepted in the allow-list)" if accepted else ""))
    checks.metrics["advisories"] = [{k: f[k] for k in ("tool", "id", "package", "version", "severity", "fix")}
                                    for f in all_findings]


def _fmt(f: Dict[str, Any]) -> str:
    return f"{f['id']} {f['package']}{' ' + f['version'] if f['version'] else ''} [{f['severity']}]" + \
        (f" fix {f['fix']}" if f["fix"] else "")


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--ci", action="store_true", help="skip: needs the network (the release run does it)")
    ap.add_argument("--offline", action="store_true", help="skip: needs the network")
    ap.add_argument("--allowlist", default=DEFAULT_ALLOWLIST)
    return ap


if __name__ == "__main__":
    stage_main(audit, _parser)
