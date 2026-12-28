"""Stage 0 — preflight: the machine, the tree, the pinned inputs, the versions, and what must not ship.

    python scripts/gate/preflight.py [--ci] [--llm] [--result out.json]

  * tool versions (python/uv/node/npm/cargo/rustc/swiftc, playwright's chromium)
  * git tree clean (a WARNING — the gate still runs), disk space
  * pinned model files present: GLiNER2 ONNX, bge-small ONNX, the ONNX reranker, potion-base-8M,
    the pinned llama-server tarball (sha256 as in desktop/build.sh), the cg-ocr compiler; the Qwen
    GGUF only with --llm
  * versions consistent: pyproject.toml vs tauri.conf.json vs Cargo.toml vs app package.json vs
    the CHANGELOG's top released entry
  * licenses: no blocking licence among the bundled / downloadable components, notices current
    (scripts/licenses/gate.py)
  * nothing private in TRACKED files (outside tests/fixtures): credentials/tokens, tracked .env
    files, the owner's home path and username, e-mail addresses, and a DENYLIST built from the
    NAMES of the owner's memories under ~/.canongraph (e.g. a memory named after a client) plus
    an optional owner-kept list ($CG_GATE_DENYLIST, default ~/.config/canongraph/release-denylist.txt,
    one term per line). Reported, never auto-fixed; denylist terms are MASKED in the output.

Reads memory NAMES only (directory names) — never a memory's contents.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from scripts.gate.common import REPO, Checks, stage_main  # noqa: E402

# Third-party licence texts carry their authors' e-mail addresses by necessity (attribution).
THIRD_PARTY_TEXTS = ("legal/THIRD_PARTY_NOTICES", "legal/license-texts/")
GENERIC_MEMORY_NAMES = {"default", "demo", "personal", "test", "tests", "work", "main", "memory",
                        "notes", "bin", "scratch", "backup", "models", "logs", "tmp", "temp", "sandbox", "example", "universal",
                        "templates",  # the app's template store (cg68), a folder, not a memory
                        "readgate",   # the machine-wide read limit's state (cg169), not a memory
                        "tech-diligence", "buyout-pe"}
# Folders under the CanonGraph home that are not memories: backup copies ("Name.pre-<sha>-<date>",
# "Name.backup", "Name.bak", "Name.old").
_NOT_A_MEMORY = re.compile(r"\.(?:backup|bak|old)$|\.pre-", re.I)
PLACEHOLDER_USERS = {"demo", "dev", "you", "me", "user", "username", "name", "runner", "alice",
                     "bob", "alex", "alexa", "x", "j", "joel", "someone", "example", "shared", "USER",
                     "<you>", "jane"}
EMAIL_ALLOW = re.compile(r"(@example\.(com|org|net)|@users\.noreply\.github\.com|"
                         r"noreply@anthropic\.com|@evil\.example|@x\.(test|io)|@acme\.(com|io)|"
                         r"@2x\.png|@[0-9.]+$|@localhost)", re.I)
SECRET_PATTERNS = [
    ("aws access key", r"\bAKIA[0-9A-Z]{16}\b"),
    ("github token", r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"),
    ("slack token", r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    ("anthropic key", r"\bsk-ant-[A-Za-z0-9_-]{20,}"),
    ("openai key", r"\bsk-(?:proj-)?[A-Za-z0-9]{32,}\b"),
    ("huggingface token", r"\bhf_[A-Za-z0-9]{30,}\b"),
    ("google api key", r"\bAIza[0-9A-Za-z_-]{35}\b"),
    ("private key", r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    ("bearer literal", r"(?i)authorization['\"]?\s*[:=]\s*['\"]Bearer [A-Za-z0-9._-]{24,}['\"]"),
]


def _v(cmd):
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        return (out.stdout or out.stderr).strip().splitlines()[0] if out.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, IndexError):
        return None


def tools(checks: Checks, args) -> None:
    rows = {
        "python (gate)": [args.python, "--version"],
        "uv": ["uv", "--version"],
        "node": ["node", "--version"],
        "npm": ["npm", "--version"],
        "cargo": [os.path.expanduser("~/.cargo/bin/cargo"), "--version"],
        "rustc": [os.path.expanduser("~/.cargo/bin/rustc"), "--version"],
        "cargo-tauri": [os.path.expanduser("~/.cargo/bin/cargo"), "tauri", "--version"],
        "swiftc": ["swiftc", "--version"],
    }
    found = {}
    for name, cmd in rows.items():
        if not shutil.which(cmd[0]) and not os.path.exists(cmd[0]):
            found[name] = None
        else:
            found[name] = _v(cmd)
    needed = ["python (gate)", "uv", "node", "npm"] + ([] if args.ci else ["cargo", "cargo-tauri", "swiftc"])
    missing = [n for n in needed if not found.get(n)]
    checks.metrics["tool_versions"] = found
    checks.expect("tool versions", not missing,
                  ("MISSING: " + ", ".join(missing) + " · " if missing else "") +
                  " · ".join(f"{k} {v}" for k, v in found.items() if v))
    pw = glob.glob(os.path.expanduser("~/Library/Caches/ms-playwright/chromium*"))
    checks.expect("playwright chromium (for the app e2e)", bool(pw) or args.ci,
                  ", ".join(os.path.basename(p) for p in pw) or "not installed — "
                  "`npx playwright install chromium` in desktop/app", warn_only=True)


def git_state(checks: Checks, args) -> None:
    st = subprocess.run(["git", "status", "--porcelain"], cwd=REPO, capture_output=True,
                        text=True).stdout.splitlines()
    head = subprocess.run(["git", "log", "-1", "--format=%h %s"], cwd=REPO, capture_output=True,
                          text=True).stdout.strip()
    br = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=REPO,
                        capture_output=True, text=True).stdout.strip()
    checks.metrics["git"] = {"branch": br, "head": head, "dirty": len(st)}
    checks.expect("git tree clean", not st, f"{br} @ {head}" + (
        f" — {len(st)} uncommitted: {', '.join(x[3:] for x in st[:6])}" if st else ""),
        warn_only=True)


def disk(checks: Checks, args) -> None:
    free = shutil.disk_usage(REPO).free / 1e9
    checks.metrics["disk_free_gb"] = round(free, 1)
    status = "pass" if free > 20 else ("warn" if free > 6 else "fail")
    checks.add("disk space", status, f"{free:.0f} GB free (a build moves ~6 GB)")


def models(checks: Checks, args) -> None:
    """Each pinned model resolved the way desktop/cg-sidecar.spec resolves it — offline."""
    probe = r"""
import json, os, sys, tempfile
sys.path.insert(0, os.environ["CG_REPO"])
out = {}
def t(name, fn):
    try:
        r = fn(); out[name] = {"ok": True, "detail": r}
    except Exception as e:
        out[name] = {"ok": False, "detail": f"{type(e).__name__}: {e}"}
def gliner():
    import canongraph.gliner_onnx as g
    m = g.bundle_manifest(); return f"{len(m)} files in {os.path.dirname(m[0][0])}"
def bge():
    import canongraph.onnx_embed as e
    m = e.bundle_manifest(tempfile.mkdtemp()); return f"{len(m)} files ({e.DEFAULT_MODEL})"
def rerank():
    import canongraph.onnx_rerank as r
    m = r.bundle_manifest(tempfile.mkdtemp()); return f"{len(m)} files"
def potion():
    p = os.path.expanduser("~/.cache/huggingface/hub/models--minishlab--potion-base-8M")
    if not os.path.isdir(os.path.join(p, "snapshots")): raise FileNotFoundError(p)
    return p
t("GLiNER2 ONNX (extraction)", gliner); t("bge-small-en-v1.5 ONNX (embedder)", bge)
t("ONNX reranker", rerank); t("potion-base-8M (legacy embedder)", potion)
print(json.dumps(out))
"""
    env = {**os.environ, "HF_HUB_OFFLINE": "1", "CG_REPO": REPO, "PYTHONPATH": REPO}
    r = subprocess.run([args.python, "-c", probe], capture_output=True, text=True, env=env,
                       timeout=300)
    try:
        res = json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        checks.fail("pinned models", f"probe crashed: {r.stderr[-600:]}")
        return
    for name, row in res.items():
        checks.add(f"model: {name}", "pass" if row["ok"] else ("warn" if args.ci else "fail"),
                   row["detail"] if row["ok"] else row["detail"][:300])
    # llama-server — the pin lives in desktop/build.sh
    bs = open(os.path.join(REPO, "desktop", "build.sh")).read()
    tag = re.search(r'LLAMA_TAG="([^"]+)"', bs).group(1)
    sha = re.search(r'LLAMA_SHA256="([^"]+)"', bs).group(1)
    tarball = os.path.expanduser(f"~/Library/Caches/CanonGraph/llama/llama-{tag}-bin-macos-arm64.tar.gz")
    staged = os.path.join(REPO, "desktop", "src-tauri", "llama", "llama-server")
    if os.path.exists(tarball):
        got = subprocess.run(["shasum", "-a", "256", tarball], capture_output=True,
                             text=True).stdout.split()[0]
        checks.expect("model: llama-server (pinned tarball)", got == sha,
                      f"{tag}, sha256 {'matches the pin' if got == sha else 'MISMATCH ' + got}")
    else:
        checks.add("model: llama-server (pinned tarball)", "warn",
                   f"{tag} not cached — build.sh will download and verify it (network)")
    if os.path.exists(staged):
        out = subprocess.run([staged, "--version"], capture_output=True, text=True, timeout=60)
        ver = next((ln.strip() for ln in (out.stdout + out.stderr).splitlines()
                    if ln.startswith("version")), "present")
        checks.expect("llama-server staged (desktop/src-tauri/llama)", tag.lstrip("b") in ver, ver)
    ocr = glob.glob(os.path.expanduser("~/Library/Caches/CanonGraph/build*/ocr/*/cg-ocr"))
    swift = shutil.which("swiftc")
    checks.add("cg-ocr (Vision OCR helper)", "pass" if (swift or ocr) else
               ("warn" if args.ci else "fail"),
               ("swiftc present — build.sh compiles desktop/ocr/cg-ocr.swift" if swift else
                "no swiftc") + (f"; {len(ocr)} cached build(s)" if ocr else ""))
    qwen = os.path.expanduser("~/Library/Application Support/com.canongraph.desktop/models/"
                              "qwen3.5-4b-q4km.gguf")
    if args.llm:
        checks.expect("model: Qwen3.5 4B GGUF (--llm)", os.path.exists(qwen),
                      f"{os.path.getsize(qwen) / 1e9:.1f} GB" if os.path.exists(qwen) else qwen)
    else:
        checks.skip("model: Qwen3.5 4B GGUF", "only needed with --llm" +
                    (" (installed)" if os.path.exists(qwen) else " (not installed)"))


def versions(checks: Checks, args) -> None:
    import tomllib
    vs = {}
    vs["pyproject.toml"] = tomllib.load(open(os.path.join(REPO, "pyproject.toml"), "rb"))["project"]["version"]
    vs["tauri.conf.json"] = json.load(open(os.path.join(REPO, "desktop", "src-tauri", "tauri.conf.json")))["version"]
    vs["Cargo.toml"] = tomllib.load(open(os.path.join(REPO, "desktop", "src-tauri", "Cargo.toml"), "rb"))["package"]["version"]
    vs["desktop/app/package.json"] = json.load(open(os.path.join(REPO, "desktop", "app", "package.json")))["version"]
    ch = open(os.path.join(REPO, "CHANGELOG.md")).read()
    heads = re.findall(r"^## \[([^\]]+)\]", ch, re.M)
    released = [h for h in heads if h.lower() != "unreleased"]
    vs["CHANGELOG (top release)"] = released[0] if released else None
    checks.metrics["versions"] = vs
    distinct = sorted({v for v in vs.values() if v})
    checks.expect("versions consistent", len(distinct) == 1,
                  " · ".join(f"{k} {v}" for k, v in vs.items()) +
                  ("" if len(distinct) == 1 else f" — {len(distinct)} different versions"))
    if heads and heads[0].lower() == "unreleased":
        body = ch.split("## [Unreleased]", 1)[1].split("\n## [", 1)[0]
        n = len([ln for ln in body.splitlines() if ln.strip().startswith(("-", "*"))])
        checks.expect("CHANGELOG has no unreleased entries", n == 0,
                      f"[Unreleased] holds {n} entries — assign them a version before publishing",
                      warn_only=True)


def denylist_terms() -> list:
    """(term, why) from the owner's memory NAMES and an optional owner-kept list."""
    terms = []
    home = os.environ.get("CG_GATE_CANONGRAPH_HOME") or os.path.expanduser("~/.canongraph")
    if os.path.isdir(home):
        for name in sorted(os.listdir(home)):
            p = os.path.join(home, name)
            if not os.path.isdir(p) or name.lower() in GENERIC_MEMORY_NAMES or len(name) < 4:
                continue
            if name.startswith((".", "_")) or _NOT_A_MEMORY.search(name):
                continue                      # a hidden folder or a backup copy, not a memory
            variants = {name, re.sub(r"[-_]+", " ", name)}
            m = re.match(r"^([A-Z]{4,})[a-z]", name)   # "ACMEco" -> "ACME" (an acronym + suffix)
            if m:
                variants.add(m.group(1))
            for v in variants:
                terms.append((v, "memory name"))
    path = os.environ.get("CG_GATE_DENYLIST") or os.path.expanduser(
        "~/.config/canongraph/release-denylist.txt")
    if os.path.exists(path):
        for ln in open(path, encoding="utf-8"):
            ln = ln.strip()
            if ln and not ln.startswith("#") and len(ln) >= 3:
                terms.append((ln, "owner denylist"))
    user = os.environ.get("USER") or ""
    if len(user) >= 4 and user.lower() not in PLACEHOLDER_USERS:
        terms.append((user, "OS username"))
    return terms


def mask(term: str) -> str:
    return term[0] + "•" * max(1, len(term) - 2) + term[-1] if len(term) > 2 else "••"


def scan(checks: Checks, args) -> None:
    # Tracked AND new-but-not-ignored files: a file about to be committed is about to ship.
    files = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                           cwd=REPO, capture_output=True, text=True).stdout.split("\0")
    files = [f for f in files if f and not f.startswith("tests/fixtures/")]
    tracked_env = [f for f in files if re.search(r"(^|/)\.env(\.|$)", f) and not f.endswith(".example")]
    checks.expect("no tracked .env files", not tracked_env, ", ".join(tracked_env) or "none")
    secret_re = [(k, re.compile(p)) for k, p in SECRET_PATTERNS]
    terms = denylist_terms()
    term_re = [(t, why, re.compile(r"(?<![A-Za-z0-9])" + re.escape(t) + r"(?![A-Za-z0-9])", re.I))
               for t, why in terms]
    user = os.environ.get("USER") or "\0"
    path_re = re.compile(r"/Users/([A-Za-z0-9._-]+)")
    mail_re = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
    secrets, deny, paths_owner, paths_other, mails = [], {}, [], [], []
    for f in files:
        p = os.path.join(REPO, f)
        try:
            if os.path.getsize(p) > 3_000_000:
                continue
            raw = open(p, "rb").read()
        except OSError:
            continue
        if b"\0" in raw[:8000]:
            continue
        text = raw.decode("utf-8", "replace")
        for i, line in enumerate(text.splitlines(), 1):
            loc = f"{f}:{i}"
            for k, rx in secret_re:
                if rx.search(line):
                    secrets.append(f"{loc} ({k})")
            for t, why, rx in term_re:
                if rx.search(line):
                    deny.setdefault((mask(t), why), []).append(loc)
            for m in path_re.finditer(line):
                u = m.group(1)
                if u == user:
                    paths_owner.append(loc)
                elif u not in PLACEHOLDER_USERS and u.lower() not in PLACEHOLDER_USERS:
                    paths_other.append(f"{loc} (/Users/{u})")
            for m in (() if f.startswith(THIRD_PARTY_TEXTS) else mail_re.finditer(line)):
                if not EMAIL_ALLOW.search(m.group(0)):
                    mails.append(f"{loc} ({m.group(0)})")
    checks.expect("no credentials or tokens in tracked files", not secrets,
                  "; ".join(secrets[:20]) or f"{len(files)} files scanned")
    if not terms:
        checks.skip("no owner-private names in tracked files", "no ~/.canongraph memories to "
                    "derive a denylist from")
    else:
        detail = []
        for (t, why), locs in sorted(deny.items(), key=lambda kv: -len(kv[1])):
            fs = sorted({x.rsplit(":", 1)[0] for x in locs})
            detail.append(f"'{t}' ({why}): {len(locs)} lines in {len(fs)} files — "
                          + ", ".join(locs[:8]) + (" …" if len(locs) > 8 else ""))
        checks.metrics["denylist_hits"] = {f"{t} ({why})": len(v) for (t, why), v in deny.items()}
        checks.expect("no owner-private names in tracked files", not deny,
                      "\n".join(detail) or f"{len(terms)} terms from memory names, none found")
    checks.expect("no owner home path in tracked files", not paths_owner,
                  f"{len(paths_owner)}: " + ", ".join(paths_owner[:12]) if paths_owner else "none")
    checks.expect("no other personal /Users/<name> paths", not paths_other,
                  ", ".join(paths_other[:12]) or "none", warn_only=True)
    checks.expect("no personal e-mail addresses", not mails, ", ".join(mails[:12]) or "none",
                  warn_only=True)


def licenses(checks: Checks, args) -> None:
    """Blocking licences in the bundle / its downloads, and stale notices (scripts/licenses/gate.py)."""
    sys.path.insert(0, os.path.join(REPO, "scripts", "licenses"))
    import gate as license_gate  # noqa: PLC0415
    license_gate.preflight_checks(checks)


def preflight(checks: Checks, args) -> None:
    for fn in (tools, git_state, disk, models, versions, scan, licenses):
        try:
            fn(checks, args)
        except Exception as exc:  # noqa: BLE001
            checks.fail(f"preflight: {fn.__name__}", f"{type(exc).__name__}: {exc}")


def _parser():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--ci", action="store_true", help="no model weights / no build tools expected")
    ap.add_argument("--llm", action="store_true")
    return ap


if __name__ == "__main__":
    stage_main(preflight, _parser)
