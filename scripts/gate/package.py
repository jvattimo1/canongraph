"""Stage 3b — package checks on the built CanonGraph.app (what would ship).

    python scripts/gate/package.py --app <CanonGraph.app> [--result out.json]

  * size budget (warn > 1.6 GB)
  * `codesign --verify --deep --strict`
  * bundle contents: NO torch / transformers / kuzu / gliner2 / peft inside; the ONNX models
    (GLiNER2, bge-small, reranker), potion-base-8M, cg-ocr, llama-server + the dylibs it links
  * Info.plist sanity: identifier, version == tauri.conf.json, executable present, minimum OS
  * the engine binary and cg-ocr / llama-server actually execute
  * THIRD_PARTY_NOTICES.txt in Contents/Resources/, matching a fresh license audit
  * no build-machine home path baked into the bundle's text/bytecode (a privacy leak: PyInstaller
    can record source paths)
"""
from __future__ import annotations

import argparse
import json
import os
import plistlib
import re
import subprocess
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from scripts.gate.common import REPO, Checks, stage_main  # noqa: E402

SIZE_WARN_GB = 1.6
FORBIDDEN = ("torch", "transformers", "kuzu", "gliner2", "peft", "sentence_transformers")


def du_bytes(p: str) -> int:
    out = subprocess.run(["du", "-sk", p], capture_output=True, text=True).stdout.split()
    return int(out[0]) * 1024 if out else 0


def package(checks: Checks, args) -> None:
    app = args.app
    if not os.path.isdir(app):
        checks.fail("bundle exists", f"no app at {app} — did the build run?")
        return
    res = os.path.join(app, "Contents", "Resources")
    engine = os.path.join(res, "engine")
    size = du_bytes(app) / 1e9
    checks.metrics["app_size_gb"] = round(size, 2)
    checks.add("app size budget", "warn" if size > SIZE_WARN_GB else "pass",
               f"{size:.2f} GB (warn > {SIZE_WARN_GB} GB) — engine {du_bytes(engine) / 1e9:.2f} GB, "
               f"llama {du_bytes(os.path.join(res, 'llama')) / 1e6:.0f} MB")

    r = subprocess.run(["codesign", "--verify", "--deep", "--strict", "--verbose=2", app],
                       capture_output=True, text=True, timeout=900)
    detail = (r.stderr or r.stdout).strip().splitlines()
    checks.expect("codesign --verify --deep --strict", r.returncode == 0,
                  " | ".join(detail[-3:])[:400])
    sig = subprocess.run(["codesign", "-dv", app], capture_output=True, text=True).stderr
    auth = re.findall(r"Authority=(.+)", sig)
    checks.metrics["signature"] = auth or ("ad-hoc" if "adhoc" in sig else "unsigned")
    checks.add("signature identity", "warn" if not auth else "pass",
               "ad-hoc / no Developer ID — Gatekeeper will block a downloaded copy (notarization "
               "needed to distribute)" if not auth else ", ".join(auth))

    # contents
    names = []
    for dp, dn, fns in os.walk(app):
        for n in dn + fns:
            names.append(os.path.join(dp, n))
    rel = [os.path.relpath(n, app) for n in names]
    # TOP-LEVEL packages only: onnxruntime ships its own `onnxruntime/transformers` tooling
    # module, which is not HuggingFace transformers and pulls nothing in.
    bad = sorted({x for x in rel for f in FORBIDDEN
                  if re.search(rf"engine/_internal/{f}(/|$|-[0-9]|\.dist-info|\.cpython)", x)})
    checks.expect("no torch / transformers / kuzu / gliner2 / peft in the bundle", not bad,
                  ", ".join(bad[:8]) or f"{len(rel)} paths checked")
    want = {
        "GLiNER2 ONNX": r"hf/canongraph-onnx/gliner2-base-v1/.*\.onnx$",
        "bge-small-en-v1.5 ONNX": r"hf/hub/models--[^/]*bge-small-en-v1\.5/.*\.onnx$",
        "reranker ONNX": r"hf/hub/models--[^/]*(rerank|MiniLM|marco)[^/]*/.*\.onnx$",
        "potion-base-8M": r"hf/hub/models--minishlab--potion-base-8M/snapshots/.+",
        "cg-ocr": r"Resources/engine/cg-ocr$",
        "llama-server": r"Resources/llama/llama-server$",
        "engine binary": r"Resources/engine/cg-sidecar$",
        "the Claude Code integration (skills)": r"engine/_internal/claude-code/skills/recall/SKILL\.md$",
        "the Claude Code integration (hooks)": r"engine/_internal/claude-code/hooks/hooks\.json$",
    }
    for label, rx in want.items():
        hits = [x for x in rel if re.search(rx, x)]
        checks.expect(f"bundle carries {label}", bool(hits), hits[0] if hits else f"no match for {rx}")
    # every dylib llama-server links is present
    ls = os.path.join(res, "llama", "llama-server")
    if os.path.exists(ls):
        libs = re.findall(r"@rpath/(\S+)", subprocess.run(["otool", "-L", ls], capture_output=True,
                                                          text=True).stdout)
        missing = [lb for lb in libs if not os.path.exists(os.path.join(res, "llama", lb))]
        checks.expect("llama-server's linked dylibs are all bundled", not missing,
                      f"{len(libs)} linked" + (f"; MISSING {missing}" if missing else ""))
        v = subprocess.run([ls, "--version"], capture_output=True, text=True, timeout=60)
        checks.expect("bundled llama-server runs", "version" in (v.stdout + v.stderr),
                      next((ln for ln in (v.stdout + v.stderr).splitlines() if "version" in ln), "")[:120])
    ocr = os.path.join(engine, "cg-ocr")
    if os.path.exists(ocr):
        v = subprocess.run([ocr, "--version"], capture_output=True, text=True, timeout=60)
        checks.expect("bundled cg-ocr runs", '"ok":true' in v.stdout, v.stdout.strip()[:120])

    # Info.plist
    pl = plistlib.load(open(os.path.join(app, "Contents", "Info.plist"), "rb"))
    conf = json.load(open(os.path.join(REPO, "desktop", "src-tauri", "tauri.conf.json")))
    exe = os.path.join(app, "Contents", "MacOS", pl.get("CFBundleExecutable", "?"))
    problems = []
    if pl.get("CFBundleIdentifier") != conf.get("identifier"):
        problems.append(f"identifier {pl.get('CFBundleIdentifier')} != {conf.get('identifier')}")
    if pl.get("CFBundleShortVersionString") != conf.get("version"):
        problems.append(f"version {pl.get('CFBundleShortVersionString')} != {conf.get('version')}")
    if not os.access(exe, os.X_OK):
        problems.append(f"executable {exe} missing")
    if not pl.get("LSMinimumSystemVersion"):
        problems.append("no LSMinimumSystemVersion")
    checks.metrics["info_plist"] = {k: pl.get(k) for k in (
        "CFBundleIdentifier", "CFBundleShortVersionString", "CFBundleVersion",
        "LSMinimumSystemVersion", "CFBundleExecutable")}
    checks.expect("Info.plist sanity", not problems, "; ".join(problems) or
                  f"{pl.get('CFBundleIdentifier')} {pl.get('CFBundleShortVersionString')}, "
                  f"macOS ≥ {pl.get('LSMinimumSystemVersion')}")
    # every Mach-O we ship must run on the OS the plist promises
    def minos(path):
        out = subprocess.run(["otool", "-l", path], capture_output=True, text=True).stdout
        m = re.search(r"LC_BUILD_VERSION.*?minos (\S+)", out, re.S) or \
            re.search(r"LC_VERSION_MIN_MACOSX.*?version (\S+)", out, re.S)
        return m.group(1) if m else None
    vt = lambda v: tuple(int(x) for x in v.split("."))  # noqa: E731
    floor = pl.get("LSMinimumSystemVersion") or "0"
    bins = {"app": exe, "cg-sidecar": os.path.join(engine, "cg-sidecar"),
            "cg-ocr": os.path.join(engine, "cg-ocr"), "llama-server": ls}
    need_os = {k: minos(v) for k, v in bins.items() if os.path.exists(v)}
    above = {k: v for k, v in need_os.items() if v and vt(v) > vt(floor)}
    checks.metrics["minos"] = need_os
    checks.expect("binaries run on the plist's minimum macOS", not above,
                  f"LSMinimumSystemVersion {floor}, but " + ", ".join(f"{k} needs {v}" for k, v in
                                                                       above.items())
                  if above else f"all ≤ {floor}: {need_os}")
    usage = [k for k in pl if k.endswith("UsageDescription")]
    checks.add("Info.plist privacy usage strings", "pass" if usage else "warn",
               ", ".join(usage) or "none declared — a TCC-protected folder (Desktop/Documents/"
               "Downloads) will prompt with no explanation (check manually)")

    # the updater (desktop/src-tauri/src/updater.rs): a shipped build takes HTTPS FEEDS ONLY, and
    # verifies against a real public key. `dangerousInsecureTransportProtocol` is checked in the
    # source config the bundle was built from (the compiled config is Rust code, not JSON — its
    # bool cannot be read back reliably); the executable must carry that config's pubkey and an
    # https feed.
    up = (conf.get("plugins") or {}).get("updater") or {}
    probs = []
    if up.get("dangerousInsecureTransportProtocol") is True:
        probs.append("tauri.conf.json sets dangerousInsecureTransportProtocol: true")
    if not all(str(e).startswith("https://") for e in up.get("endpoints") or [""]):
        probs.append(f"non-https endpoint in {up.get('endpoints')}")
    if len(str(up.get("pubkey") or "")) < 40:
        probs.append("no updater pubkey")
    blob = b""
    try:
        blob = open(exe, "rb").read()
        if str(up.get("pubkey") or "").encode() not in blob:
            probs.append("the compiled app does not carry tauri.conf.json's updater pubkey")
    except OSError as e:
        probs.append(f"could not read {exe}: {e}")
    feed = re.search(rb"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/releases/latest/download/latest\.json",
                     blob)
    checks.metrics["update_feed"] = feed.group(0).decode() if feed else None
    if not feed:
        probs.append("no https releases feed compiled into the app")
    checks.expect("updater: https-only feed, signature key present, insecure transport off",
                  not probs, "; ".join(probs) or f"feed {checks.metrics['update_feed']}")

    # build-machine paths baked into the bundle: $HOME (and so this checkout, the cargo registry,
    # the build venv). build.sh remaps rustc's paths and drops the engine's direct_url.json.
    home = os.path.expanduser("~").encode()

    def holds_home(path: str) -> bool:
        with open(path, "rb") as fh:
            data = fh.read()
        if home + b"/" in data:
            return True
        if os.path.basename(path) != "cg-sidecar":
            return False
        for m in re.finditer(rb"x[\x01\x5e\x9c\xda]", data):     # the Python modules, compressed inside it
            try:
                if home + b"/" in zlib.decompressobj().decompress(data[m.start():m.start() + 16_000_000]):
                    return True
            except zlib.error:
                continue
        return False
    leaked = []
    for n in names:
        if not os.path.isfile(n) or os.path.islink(n) or os.path.getsize(n) > 150_000_000:
            continue
        if n.endswith((".safetensors", ".gguf")):
            continue
        try:
            if holds_home(n):
                leaked.append(os.path.relpath(n, app))
        except OSError:
            continue
    checks.metrics["home_path_files"] = len(leaked)
    checks.expect("no build-machine home path inside the bundle", not leaked,
                  f"{len(leaked)} files carry the build machine's home path: " + ", ".join(leaked[:8])
                  if leaked else "none (rustc paths remapped; direct_url.json dropped)")
    du = [x for x in rel if x.endswith("direct_url.json")]
    checks.expect("no PEP 610 direct_url.json in the engine", not du, ", ".join(du[:4]) or "none")

    # third-party notices present and matching what ships (scripts/licenses/gate.py)
    sys.path.insert(0, os.path.join(REPO, "scripts", "licenses"))
    import gate as license_gate  # noqa: PLC0415
    license_gate.bundle_checks(checks, app)


def _parser():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--app", required=True)
    return ap


if __name__ == "__main__":
    stage_main(package, _parser)
