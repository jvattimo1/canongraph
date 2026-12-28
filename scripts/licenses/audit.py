#!/usr/bin/env python3
"""License audit for the CanonGraph desktop app — what ships, under which terms, and what blocks.

    python scripts/licenses/audit.py [--json out.json] [--verify-remote] [--quiet]

Enumerates EVERY third-party component that ends up in CanonGraph.app or that the app downloads:

  python   the distributions whose files PyInstaller actually froze into the engine — read from the
           PyInstaller TOCs in the build scratch dir and mapped to their owning distribution via
           importlib.metadata RECORDs of the build venv (read-only). Falls back to every
           distribution in the build venv, with a warning, when no PyInstaller build exists yet.
  rust     `cargo metadata --offline --locked --filter-platform aarch64-apple-darwin`, walking only
           NORMAL dependency edges from canongraph-desktop and stopping at proc-macros (build-time
           code that never reaches the binary).
  npm      the non-dev closure of desktop/app/package-lock.json, each package's own package.json
           and licence files from node_modules.
  curated  legal/components.yaml — models, prebuilt binaries, the Python runtime, fonts, and the
           runtimes/models the app downloads on request.

Each license expression is classified (permissive / permissive-with-exception / weak-copyleft /
strong-copyleft / model-terms / first-party / unknown) and judged against ONE question: may this be
redistributed, free of charge, inside an MIT-licensed app that ships as a signed binary? The audit FAILS (exit 1) on:

  * strong copyleft without a linking/bootloader exception (GPL, AGPL, SSPL, …)
  * LGPL (needs a relink analysis — a frozen, signed bundle is not trivially relinkable)
  * model-specific or use-restricted terms (Qwen Community, Llama, OpenRAIL/RAIL, CC-BY-NC, …)
  * any license it cannot identify

… unless legal/components.yaml records a waiver for it. Items that are allowed but carry an
obligation or a question for counsel (MPL source pointers, a modified Apache work, a model trained
on a non-commercial dataset) are reported as REVIEW and do not fail the run.

This is an engineering aid, not legal advice. Its output is an input to counsel's review.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.request
from dataclasses import dataclass, field, asdict
from typing import Dict, Iterable, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
LEGAL = os.path.join(REPO, "legal")
TEXTS = os.path.join(LEGAL, "license-texts")
MANIFEST = os.path.join(LEGAL, "components.yaml")
SCRATCH = os.environ.get("CG_BUILD_SCRATCH") or os.path.expanduser("~/Library/Caches/CanonGraph/build")
TARGET = "aarch64-apple-darwin"
CARGO = os.environ.get("CARGO") or os.path.expanduser("~/.cargo/bin/cargo")

LICENSE_FILE_RE = re.compile(r"^(licen[cs]e|copying|notice|copyright|unlicense|patents|authors|"
                             r"third[_-]?party[_-]?notices)([._-].*)?$", re.I)
NOTICE_FILE_RE = re.compile(r"^(notice|third[_-]?party[_-]?notices)([._-].*)?$", re.I)

# ── classification ────────────────────────────────────────────────────────────────────────────────

PERMISSIVE = {
    "MIT", "MIT-0", "MIT-CMU", "X11", "ISC", "0BSD", "BSD-1-Clause", "BSD-2-Clause", "BSD-3-Clause",
    "BSD-2-Clause-Patent", "BSD-3-Clause-Clear", "Apache-2.0", "Zlib", "zlib-acknowledgement",
    "BSL-1.0", "Unlicense", "CC0-1.0", "PSF-2.0", "Python-2.0", "Unicode-3.0", "Unicode-DFS-2016",
    "CDLA-Permissive-2.0", "OFL-1.1", "blessing", "libpng-2.0", "IJG", "FTL", "HPND", "NCSA",
    "OpenSSL", "bzip2-1.0.6", "curl", "WTFPL", "CC-BY-4.0", "CC-BY-3.0", "BlueOak-1.0.0", "Artistic-2.0",
}
EXCEPTIONS_OK = {"LLVM-exception", "Bootloader-exception", "GCC-exception-3.1", "Classpath-exception-2.0",
                 "Autoconf-exception-3.0", "Bison-exception-2.2", "Font-exception-2.0"}
WEAK_COPYLEFT_OK = {"MPL-2.0", "MPL-1.1", "EPL-2.0", "EPL-1.0", "CDDL-1.0", "CDDL-1.1"}
WEAK_COPYLEFT_REVIEW = re.compile(r"^LGPL-", re.I)
STRONG_COPYLEFT = re.compile(r"^(A?GPL-|SSPL|OSL-|EUPL-|RPL-|CC-BY-SA|CPAL)", re.I)
MODEL_TERMS = re.compile(r"(Qwen|Llama|Gemma|OpenRAIL|RAIL|BigScience|CC-BY-NC|CC-BY-ND|NC-|"
                         r"Research|NonCommercial|Community)", re.I)

# severity: lower is better. OR picks the minimum, AND the maximum.
SEV = {"first-party": 0, "permissive": 0, "permissive-with-exception": 1, "weak-copyleft": 2,
       "weak-copyleft-review": 5, "model-terms": 6, "strong-copyleft": 7, "unknown": 8}
BLOCKING = {"weak-copyleft-review", "model-terms", "strong-copyleft", "unknown"}

# free-form strings seen in the wild -> SPDX
ALIASES = {
    "mit license": "MIT", "mit": "MIT", "the mit license": "MIT", "expat": "MIT",
    "apache 2.0": "Apache-2.0", "apache-2": "Apache-2.0", "apache license 2.0": "Apache-2.0",
    "apache software license": "Apache-2.0", "apache license, version 2.0": "Apache-2.0",
    "apache 2": "Apache-2.0", "asl 2.0": "Apache-2.0",
    "bsd": "LicenseRef-BSD-unspecified", "bsd license": "LicenseRef-BSD-unspecified",
    "new bsd": "BSD-3-Clause", "new bsd license": "BSD-3-Clause", "3-clause bsd": "BSD-3-Clause",
    "bsd-3": "BSD-3-Clause", "bsd 3-clause": "BSD-3-Clause", "2-clause bsd": "BSD-2-Clause",
    "isc license": "ISC", "psf": "PSF-2.0", "psfl": "PSF-2.0", "python software foundation license": "PSF-2.0",
    "mozilla public license 2.0 (mpl 2.0)": "MPL-2.0", "mpl 2.0": "MPL-2.0", "mpl-2.0": "MPL-2.0",
    "public domain": "LicenseRef-Public-Domain", "zlib": "Zlib", "unlicense": "Unlicense",
}
CLASSIFIER_MAP = {
    "MIT License": "MIT", "Apache Software License": "Apache-2.0", "BSD License": "LicenseRef-BSD-unspecified",
    "ISC License (ISCL)": "ISC", "Mozilla Public License 2.0 (MPL 2.0)": "MPL-2.0",
    "Python Software Foundation License": "PSF-2.0", "The Unlicense (Unlicense)": "Unlicense",
    "GNU General Public License v2 (GPLv2)": "GPL-2.0-only", "GNU General Public License v3 (GPLv3)": "GPL-3.0-only",
    "GNU Lesser General Public License v3 (LGPLv3)": "LGPL-3.0-only",
    "GNU Lesser General Public License v2 or later (LGPLv2+)": "LGPL-2.1-or-later",
    "GNU Affero General Public License v3": "AGPL-3.0-only", "zlib/libpng License": "Zlib",
    "Public Domain": "LicenseRef-Public-Domain",
}


def classify_id(lic: str) -> str:
    """Classify ONE license id (no operators). `X WITH Y` arrives here whole."""
    lic = lic.strip()
    if " WITH " in lic:
        base, exc = [p.strip() for p in lic.split(" WITH ", 1)]
        if exc in EXCEPTIONS_OK:
            b = classify_id(base)
            if b in ("permissive",):
                return "permissive"
            if b in ("strong-copyleft", "weak-copyleft-review", "weak-copyleft"):
                return "permissive-with-exception"
            return b
        return classify_id(base)
    if lic in PERMISSIVE or lic in ("LicenseRef-BSD-unspecified", "LicenseRef-Public-Domain"):
        return "permissive"
    if lic in WEAK_COPYLEFT_OK:
        return "weak-copyleft"
    if WEAK_COPYLEFT_REVIEW.match(lic):
        return "weak-copyleft-review"
    if STRONG_COPYLEFT.match(lic):
        return "strong-copyleft"
    if lic.startswith("LicenseRef-") and MODEL_TERMS.search(lic):
        return "model-terms"
    if MODEL_TERMS.search(lic) and not lic.startswith("LicenseRef-"):
        return "model-terms"
    return "unknown"


_TOKEN = re.compile(r"\(|\)|\bAND\b|\bOR\b|[^\s()]+(?:\s+WITH\s+[^\s()]+)?", re.I)


def classify(expr: str) -> str:
    """Classify an SPDX expression. OR = the licensee may pick the best option; AND = all apply."""
    if not expr or not expr.strip():
        return "unknown"
    s = expr.replace("/", " OR ")
    toks = [t for t in _TOKEN.findall(s)]
    pos = 0

    def parse_or():
        nonlocal pos
        v = parse_and()
        while pos < len(toks) and toks[pos].upper() == "OR":
            pos += 1
            r = parse_and()
            v = v if SEV[v] <= SEV[r] else r
        return v

    def parse_and():
        nonlocal pos
        v = atom()
        while pos < len(toks) and toks[pos].upper() == "AND":
            pos += 1
            r = atom()
            v = v if SEV[v] >= SEV[r] else r
        return v

    def atom():
        nonlocal pos
        if pos >= len(toks):
            return "unknown"
        t = toks[pos]
        pos += 1
        if t == "(":
            v = parse_or()
            if pos < len(toks) and toks[pos] == ")":
                pos += 1
            return v
        t = re.sub(r"\s+WITH\s+", " WITH ", t, flags=re.I)
        if t.endswith("+"):                      # old-style "GPL-2.0+"
            t = t[:-1] + "-or-later"
        return classify_id(t)
    try:
        return parse_or()
    except Exception:  # noqa: BLE001 - an unparseable expression is exactly "unknown"
        return "unknown"


def normalize(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    r = raw.strip()
    if "\n" in r or len(r) > 120:      # a whole licence text pasted into the License field
        head = r.lower()[:400]
        if "mit license" in head or "permission is hereby granted, free of charge" in head:
            return "MIT"
        if "apache license" in head:
            return "Apache-2.0"
        if "redistribution and use in source and binary forms" in head:
            return "LicenseRef-BSD-unspecified"
        return None
    return ALIASES.get(r.lower(), r)


# ── data model ────────────────────────────────────────────────────────────────────────────────────

@dataclass
class Component:
    ecosystem: str                     # python | rust | npm | curated
    name: str
    version: str = ""
    license: str = ""                  # SPDX expression as used for the verdict
    license_declared: str = ""         # what upstream metadata said, verbatim
    license_source: str = ""           # where `license` came from
    category: str = "unknown"
    distribution: str = "bundled"      # bundled | downloaded
    source: str = ""
    copyright: str = ""
    revision: str = ""
    sha256: str = ""
    notes: List[str] = field(default_factory=list)
    review: List[str] = field(default_factory=list)
    blocking: bool = False
    waived: str = ""
    first_party: bool = False
    # (filename, text) pairs — license and NOTICE files reproduced in THIRD_PARTY_NOTICES
    texts: List[Tuple[str, str]] = field(default_factory=list)
    notices: List[Tuple[str, str]] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{self.ecosystem}:{self.name}"


def _read(path: str) -> str:
    with open(path, "rb") as fh:
        return fh.read().decode("utf-8", "replace")


def load_manifest() -> dict:
    try:
        import yaml  # noqa: PLC0415
    except ImportError:  # the build venv always has PyYAML (a canongraph dependency)
        sys.exit("audit.py needs PyYAML — run it with the build venv or dev venv python")
    with open(MANIFEST, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def canonical_text(spdx_id: str) -> Optional[Tuple[str, str]]:
    p = os.path.join(TEXTS, "spdx", f"{spdx_id}.txt")
    return (f"{spdx_id} (canonical text)", _read(p)) if os.path.exists(p) else None


def spdx_ids(expr: str) -> List[str]:
    return [t for t in re.findall(r"[A-Za-z0-9.+-]+(?:-exception[A-Za-z0-9.-]*)?", expr.replace("/", " "))
            if t.upper() not in ("AND", "OR", "WITH") and not t.endswith("exception") and "exception" not in t]


# ── python ────────────────────────────────────────────────────────────────────────────────────────

def _site_packages(venv: str) -> Optional[str]:
    lib = os.path.join(venv, "lib")
    if not os.path.isdir(lib):
        return None
    for d in sorted(os.listdir(lib)):
        sp = os.path.join(lib, d, "site-packages")
        if d.startswith("python") and os.path.isdir(sp):
            return sp
    return None


def _toc_sources(builddir: str) -> List[str]:
    out = []
    for fn in ("PYZ-00.toc", "COLLECT-00.toc", "EXE-00.toc", "PKG-00.toc"):
        p = os.path.join(builddir, fn)
        if not os.path.exists(p):
            continue
        tree = ast.literal_eval(_read(p))

        def walk(x):
            if isinstance(x, tuple) and len(x) == 3 and all(isinstance(i, str) for i in x):
                yield x
            elif isinstance(x, (list, tuple)):
                for i in x:
                    yield from walk(i)
        out += [e[1] for e in walk(tree)]
    return out


def collect_python(manifest: dict, warnings: List[str]) -> List[Component]:
    from importlib import metadata as md  # noqa: PLC0415
    venv = os.path.join(SCRATCH, "buildvenv")
    sp = _site_packages(venv)
    if not sp:
        warnings.append(f"python: no build venv at {venv} — Python distributions NOT audited "
                        "(run desktop/build.sh once)")
        return []
    dists = {d.metadata["Name"]: d for d in md.distributions(path=[sp])}
    builddir = os.path.join(SCRATCH, "builddir", "cg-sidecar")
    sources = _toc_sources(builddir)
    used: Dict[str, int] = {}
    if sources:
        owner = {}
        for d in dists.values():
            for f in d.files or []:
                owner[os.path.normpath(os.path.join(sp, str(f)))] = d.metadata["Name"]
        for s in sources:
            if s.startswith(sp):
                n = owner.get(os.path.normpath(s))
                if n:
                    used[n] = used.get(n, 0) + 1
    else:
        warnings.append("python: no PyInstaller TOCs in the build dir — auditing EVERY distribution "
                        "in the build venv (over-inclusive: torch & co. may be listed although the "
                        "spec excludes them)")
        used = {n: 1 for n in dists}
    overrides = manifest.get("overrides") or {}
    comps = []
    for name in sorted(used, key=str.lower):
        d = dists[name]
        m = d.metadata
        declared = m.get("License-Expression") or m.get("License") or ""
        classifiers = [c.split(" :: ")[-1] for c in (m.get_all("Classifier") or []) if c.startswith("License ::")]
        lic, src = None, ""
        if m.get("License-Expression"):
            lic, src = m["License-Expression"], "License-Expression"
        if not lic:
            lic = normalize(m.get("License"))
            src = "License field" if lic else ""
        if not lic and classifiers:
            mapped = [CLASSIFIER_MAP.get(c) for c in classifiers if CLASSIFIER_MAP.get(c)]
            if mapped:
                lic, src = " OR ".join(dict.fromkeys(mapped)), "trove classifiers"
        c = Component("python", name, d.version, license=lic or "", license_source=src,
                      license_declared=(declared.splitlines()[0][:120] if declared else
                                        "; ".join(classifiers)),
                      source=f"https://pypi.org/project/{name}/{d.version}/")
        ov = overrides.get(f"python:{name}")
        if ov:
            c.license, c.license_source = ov["license"], "legal/components.yaml override"
            c.first_party = bool(ov.get("first_party"))
            if ov.get("note"):
                c.notes.append(ov["note"])
        # licence + NOTICE files shipped inside the wheel
        for f in d.files or []:
            fs = str(f)
            base = os.path.basename(fs)
            if ".dist-info/" in fs and (fs.split(".dist-info/", 1)[1].startswith("licenses/")
                                        or LICENSE_FILE_RE.match(base)):
                p = os.path.join(sp, fs)
                if os.path.isfile(p) and os.path.getsize(p) < 2_000_000:
                    pair = (os.path.relpath(p, sp).split(".dist-info/", 1)[1], _read(p))
                    (c.notices if NOTICE_FILE_RE.match(base) else c.texts).append(pair)
            # some wheels (onnxruntime) keep LICENSE / ThirdPartyNotices in the package root instead
            elif fs.count("/") == 1 and LICENSE_FILE_RE.match(base) and not base.endswith((".py", ".pyc")):
                p = os.path.join(sp, fs)
                if os.path.isfile(p) and os.path.getsize(p) < 2_000_000:
                    (c.notices if NOTICE_FILE_RE.match(base) else c.texts).append((fs, _read(p)))
        # a licence TEXT pasted into METADATA's License field (model2vec) is the package's own text
        if not c.texts and m.get("License") and "\n" in m.get("License", "").strip():
            c.texts.append(("METADATA License field", m["License"]))
        comps.append(c)
    return comps


# ── rust ──────────────────────────────────────────────────────────────────────────────────────────

def collect_rust(manifest: dict, warnings: List[str]) -> List[Component]:
    tauri = os.path.join(REPO, "desktop", "src-tauri")
    if not os.path.exists(CARGO):
        warnings.append(f"rust: cargo not found at {CARGO} — crates NOT audited")
        return []
    r = subprocess.run([CARGO, "metadata", "--format-version", "1", "--locked", "--offline",
                        "--filter-platform", TARGET], cwd=tauri, capture_output=True, text=True)
    if r.returncode != 0:
        warnings.append(f"rust: cargo metadata failed — crates NOT audited: {r.stderr.strip()[-400:]}")
        return []
    meta = json.loads(r.stdout)
    pkgs = {p["id"]: p for p in meta["packages"]}
    nodes = {n["id"]: n for n in meta["resolve"]["nodes"]}
    root = meta["resolve"]["root"]
    shipped, seen, stack = set(), set(), [root]
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        p = pkgs[pid]
        if any("proc-macro" in t["kind"] for t in p["targets"]) and pid != root:
            continue                                   # compile-time only
        shipped.add(pid)
        for dep in nodes[pid]["deps"]:
            if any(k["kind"] is None for k in dep["dep_kinds"]):   # normal edges only
                stack.append(dep["pkg"])
    overrides = manifest.get("overrides") or {}
    comps = []
    for pid in sorted(shipped, key=lambda i: (pkgs[i]["name"], pkgs[i]["version"])):
        p = pkgs[pid]
        c = Component("rust", p["name"], p["version"], license=(p.get("license") or "").replace("/", " OR "),
                      license_declared=p.get("license") or (f"license-file: {p.get('license_file')}" if p.get("license_file") else ""),
                      license_source="Cargo.toml `license`" if p.get("license") else "",
                      source=p.get("repository") or f"https://crates.io/crates/{p['name']}/{p['version']}")
        if p.get("authors"):
            c.copyright = "Authors: " + ", ".join(p["authors"])
        ov = overrides.get(f"rust:{p['name']}")
        if ov:
            c.license, c.license_source = ov["license"], "legal/components.yaml override"
            c.first_party = bool(ov.get("first_party"))
            if ov.get("note"):
                c.notes.append(ov["note"])
        mdir = os.path.dirname(p["manifest_path"])
        if not c.first_party and os.path.isdir(mdir):
            for fn in sorted(os.listdir(mdir)):
                fp = os.path.join(mdir, fn)
                if os.path.isfile(fp) and LICENSE_FILE_RE.match(fn) and os.path.getsize(fp) < 500_000:
                    (c.notices if NOTICE_FILE_RE.match(fn) else c.texts).append((fn, _read(fp)))
            if p.get("license_file") and not any(t[0] == os.path.basename(p["license_file"]) for t in c.texts):
                lf = os.path.join(mdir, p["license_file"])
                if os.path.isfile(lf):
                    c.texts.append((p["license_file"], _read(lf)))
        comps.append(c)
    return comps


# ── npm ───────────────────────────────────────────────────────────────────────────────────────────

def collect_npm(manifest: dict, warnings: List[str]) -> List[Component]:
    app = os.path.join(REPO, "desktop", "app")
    lock = json.loads(_read(os.path.join(app, "package-lock.json")))
    nm_ok = os.path.isdir(os.path.join(app, "node_modules"))
    if not nm_ok:
        warnings.append("npm: desktop/app/node_modules missing — using package-lock `license` fields "
                        "only, and canonical texts instead of each package's own LICENSE (run npm ci)")
    overrides = manifest.get("overrides") or {}
    comps = []
    for path, info in sorted(lock["packages"].items()):
        if not path or info.get("dev") or info.get("devOptional"):
            continue
        name = path.split("node_modules/")[-1]
        pdir = os.path.join(app, path)
        pj = {}
        if nm_ok and os.path.exists(os.path.join(pdir, "package.json")):
            pj = json.loads(_read(os.path.join(pdir, "package.json")))
        lic = pj.get("license") or info.get("license") or ""
        if isinstance(lic, dict):
            lic = lic.get("type", "")
        repo = pj.get("repository")
        if isinstance(repo, dict):
            repo = repo.get("url")
        c = Component("npm", name, info.get("version", ""), license=lic, license_declared=lic,
                      license_source="package.json `license`" if lic else "",
                      source=(repo or f"https://www.npmjs.com/package/{name}/v/{info.get('version', '')}"))
        au = pj.get("author")
        if au:
            c.copyright = "Author: " + (au if isinstance(au, str) else au.get("name", ""))
        ov = overrides.get(f"npm:{name}")
        if ov:
            c.license, c.license_source = ov["license"], "legal/components.yaml override"
            if ov.get("note"):
                c.notes.append(ov["note"])
        if nm_ok and os.path.isdir(pdir):
            for fn in sorted(os.listdir(pdir)):
                fp = os.path.join(pdir, fn)
                if os.path.isfile(fp) and LICENSE_FILE_RE.match(fn) and not fn.lower().endswith((".js", ".ts")):
                    (c.notices if NOTICE_FILE_RE.match(fn) else c.texts).append((fn, _read(fp)))
        comps.append(c)
    return comps


# ── curated ───────────────────────────────────────────────────────────────────────────────────────

def collect_curated(manifest: dict, warnings: List[str]) -> List[Component]:
    comps = []
    for e in manifest.get("components") or []:
        c = Component("curated", e["id"], str(e.get("version") or e.get("revision", "")[:12] or ""),
                      license=e["license"], license_declared=e["license"],
                      license_source="legal/components.yaml (verified " + str(manifest.get("verified")) + ")",
                      distribution=e.get("distribution", "bundled"), source=e.get("source", ""),
                      copyright=e.get("copyright", ""), revision=e.get("revision", ""),
                      sha256=e.get("sha256", ""))
        c.notes.append(e["name"])
        c.first_party = e.get("kind") == "first-party"
        if e.get("derived_from"):
            c.notes.append("Derived from: " + "; ".join(e["derived_from"]))
        if e.get("modified"):
            c.review.append("MODIFIED by CanonGraph — Apache-2.0 §4(b) requires a prominent statement of "
                            "the change (carried in these notices and in gliner_onnx.json).")
        if e.get("notes"):
            c.notes.append(" ".join(str(e["notes"]).split()))
        if e.get("review"):
            c.review.append(" ".join(str(e["review"]).split()))
        for t in e.get("license_texts") or []:
            p = os.path.join(TEXTS, t)
            if not os.path.exists(p):
                warnings.append(f"curated:{e['id']}: licence text {t} missing under legal/license-texts/")
                continue
            c.texts.append((os.path.basename(t), _read(p)))
        comps.append(c)
    return comps


# ── verdict ───────────────────────────────────────────────────────────────────────────────────────

def judge(comps: List[Component], manifest: dict) -> None:
    waivers = {w["match"]: w for w in (manifest.get("waivers") or [])}
    for c in comps:
        if c.first_party:
            c.category = "first-party"
            continue
        c.category = classify(c.license)
        if c.category == "weak-copyleft":
            c.review.append(f"{c.license}: file-level copyleft — ship unmodified, keep the licence "
                            "text, and point to where the covered source is available (the notices "
                            "carry the upstream source URL).")
        if c.category == "permissive-with-exception":
            c.review.append(f"{c.license}: copyleft licence with an exception that permits this use — "
                            "confirm the shipped part is the part the exception covers.")
        if "LicenseRef-BSD-unspecified" in c.license:
            c.notes.append("BSD variant not declared in metadata; the full text below is authoritative.")
        if c.category in BLOCKING:
            w = waivers.get(c.key)
            if w:
                c.waived = w.get("decision", "waived")
            else:
                c.blocking = True
        # a component must have SOME licence text for the notices
        if not c.texts and not c.first_party:
            for sid in spdx_ids(c.license):
                t = canonical_text(sid)
                if t:
                    c.texts.append(t)
            if c.texts:
                c.notes.append("No licence file shipped upstream; the canonical licence text is reproduced.")


def options_for(c: Component) -> List[str]:
    if c.category == "model-terms":
        return ["remove it from the in-app catalog (desktop/src-tauri/src/model_catalog.json) for public releases",
                "keep it downloadable ONLY from its own repo with the user accepting the upstream terms in-app first",
                "obtain counsel's written view that CanonGraph falls outside the restricted uses, then add a waiver",
                "ask the rights holder for a separate licence"]
    if c.category == "strong-copyleft":
        return ["replace it with a permissively licensed alternative",
                "move it out of the bundle so the user installs it separately",
                "obtain a commercial licence from the copyright holder"]
    if c.category == "weak-copyleft-review":
        return ["confirm it is dynamically linked and user-replaceable (LGPL §6) and ship its source/offer",
                "replace it with a permissively licensed alternative"]
    return ["identify the licence from the package's own files and add an override to legal/components.yaml",
            "if it truly has no licence: do not ship it (all rights reserved by default)"]


def verify_remote(manifest: dict) -> List[str]:
    """Re-check every curated model against the Hugging Face hub and every GitHub-hosted binary's
    licence. Network; only on request."""
    problems = []
    for e in manifest.get("components") or []:
        try:
            if e.get("hf_repo"):
                with urllib.request.urlopen(f"https://huggingface.co/api/models/{e['hf_repo']}/revision/"
                                            f"{e['revision']}", timeout=30) as r:
                    d = json.load(r)
                tags = [t.split(":", 1)[1] for t in d.get("tags", []) if t.startswith("license:")]
                want = e["license"].lower()
                ok = any(t == want or (t == "other" and "licenseref" in want) for t in tags)
                if d.get("sha") != e["revision"]:
                    problems.append(f"{e['id']}: hub resolved {d.get('sha')} != pinned {e['revision']}")
                if not ok:
                    problems.append(f"{e['id']}: hub licence tags {tags} != manifest {e['license']}")
            if e.get("github_repo"):
                with urllib.request.urlopen(f"https://api.github.com/repos/{e['github_repo']}/license",
                                            timeout=30) as r:
                    spdx = (json.load(r).get("license") or {}).get("spdx_id")
                if spdx != e["license"]:
                    problems.append(f"{e['id']}: GitHub licence {spdx} != manifest {e['license']}")
        except Exception as exc:  # noqa: BLE001
            problems.append(f"{e['id']}: could not verify ({type(exc).__name__}: {exc})")
    return problems


def inventory(verify: bool = False) -> Tuple[List[Component], List[str], dict]:
    manifest = load_manifest()
    warnings: List[str] = []
    comps = (collect_python(manifest, warnings) + collect_rust(manifest, warnings)
             + collect_npm(manifest, warnings) + collect_curated(manifest, warnings))
    judge(comps, manifest)
    if verify:
        warnings += [f"verify-remote: {p}" for p in verify_remote(manifest)]
    return comps, warnings, manifest


def fingerprint(comps: Iterable[Component]) -> str:
    """Stable hash of WHAT ships under WHICH terms — the staleness key stamped into the notices."""
    h = hashlib.sha256()
    for c in sorted(comps, key=lambda c: (c.ecosystem, c.name.lower(), c.version)):
        h.update(f"{c.ecosystem}\0{c.name}\0{c.version}\0{c.license}\0{c.distribution}\n".encode())
        if c.first_party:           # our own LICENSE/NOTICE are not third-party notices
            continue
        for _, t in c.texts + c.notices:
            h.update(hashlib.sha256(t.encode()).digest())
    return h.hexdigest()


def report(comps: List[Component], warnings: List[str], quiet: bool = False) -> int:
    by_eco: Dict[str, Dict[str, int]] = {}
    for c in comps:
        by_eco.setdefault(c.ecosystem, {}).setdefault(c.category, 0)
        by_eco[c.ecosystem][c.category] += 1
    print(f"CanonGraph license audit — {len(comps)} components, fingerprint {fingerprint(comps)[:16]}")
    for eco, cats in by_eco.items():
        print(f"  {eco:8s} " + ", ".join(f"{k} {v}" for k, v in sorted(cats.items(), key=lambda kv: SEV[kv[0]])))
    for w in warnings:
        print(f"  ! {w}")
    reviews = [c for c in comps if c.review and not c.blocking]
    if reviews and not quiet:
        print("\nREVIEW (allowed, but carries an obligation or a question for counsel):")
        for c in reviews:
            for r in c.review:
                print(f"  - {c.key} {c.version} [{c.license}] — {r}")
    waived = [c for c in comps if c.waived]
    for c in waived:
        print(f"  ~ WAIVED {c.key}: {c.waived}")
    blockers = [c for c in comps if c.blocking]
    if blockers:
        print(f"\nBLOCKING ({len(blockers)}) — not cleared for redistribution inside the MIT-licensed app:")
        for c in blockers:
            print(f"  ✗ {c.key} {c.version} — {c.license or '(no licence metadata)'} → {c.category} "
                  f"[{c.distribution}]" + (f"; declared: {c.license_declared!r}" if c.license_declared and c.license_declared != c.license else ""))
            for n in c.notes[:3]:
                print(f"      {n[:300]}")
            for o in options_for(c):
                print(f"      option: {o}")
        return 1
    print("\n✓ no blocking licences")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", help="write the full inventory (without licence texts) here")
    ap.add_argument("--verify-remote", action="store_true",
                    help="re-verify curated models/binaries against Hugging Face / GitHub (network)")
    ap.add_argument("--quiet", action="store_true", help="omit the REVIEW list")
    a = ap.parse_args(argv)
    comps, warnings, _ = inventory(verify=a.verify_remote)
    if a.json:
        rows = []
        for c in comps:
            d = asdict(c)
            d["texts"] = [n for n, _ in c.texts]
            d["notices"] = [n for n, _ in c.notices]
            rows.append(d)
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump({"fingerprint": fingerprint(comps), "warnings": warnings, "components": rows}, fh, indent=1)
    return report(comps, warnings, a.quiet)


if __name__ == "__main__":
    sys.exit(main())
