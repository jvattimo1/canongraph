"""Locate (or build) the `cg-ocr` Apple Vision helper for evaluation runs.

The source engine finds the helper only through `CG_OCR_HELPER` or PATH, so an eval run that did
not set either silently skipped every scanned PDF. This finds it the way the app would:

  1. `CG_OCR_HELPER` if set (the value `off` is honoured: OCR stays OFF, loudly)
  2. the installed app: ~/Applications/CanonGraph.app/Contents/Resources/engine/cg-ocr, then
     /Applications/...
  3. the build cache: ~/Library/Caches/CanonGraph/build/ocr/<source-hash>/cg-ocr (the hash of the
     current desktop/ocr/cg-ocr.swift first, any other hash after it)
  4. compile desktop/ocr/cg-ocr.swift with swiftc into that same cache.

CLI:  python ocr_helper.py        prints the helper path on stdout ("off" when there is none);
                                  says which one (or that OCR is OFF) on stderr.
Library:  ensure_env() sets CG_OCR_HELPER in os.environ (unless already set) and returns
          (path_or_None, how); `how` is a one-line description for the run log.
"""
from __future__ import annotations

import glob
import hashlib
import os
import shutil
import subprocess
import sys
from typing import Optional, Tuple

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SWIFT_SRC = os.path.join(REPO, "desktop", "ocr", "cg-ocr.swift")
APP_REL = "CanonGraph.app/Contents/Resources/engine/cg-ocr"


def _cache_root() -> str:
    return os.path.expanduser("~/Library/Caches/CanonGraph/build/ocr")


def _ok(path: str) -> bool:
    return os.path.isfile(path) and os.access(path, os.X_OK)


def _source_hash() -> Optional[str]:
    try:
        with open(SWIFT_SRC, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def find_helper(compile_if_missing: bool = True) -> Tuple[Optional[str], str]:
    """(path, how). path is None when OCR is off or cannot be had; `how` says why/where."""
    explicit = os.environ.get("CG_OCR_HELPER")
    if explicit is not None:
        e = explicit.strip()
        if e.lower() in ("", "off", "0", "none"):
            return None, "CG_OCR_HELPER=off — OCR is OFF by request"
        if _ok(e):
            return e, "CG_OCR_HELPER"
        return None, f"CG_OCR_HELPER={e} is not an executable file — OCR is OFF"
    if sys.platform != "darwin":
        return None, "not macOS — OCR is OFF"
    for base in (os.path.expanduser("~/Applications"), "/Applications"):
        p = os.path.join(base, APP_REL)
        if _ok(p):
            return p, f"installed app ({base})"
    h = _source_hash()
    root = _cache_root()
    if h and _ok(os.path.join(root, h, "cg-ocr")):
        return os.path.join(root, h, "cg-ocr"), "build cache (current source hash)"
    others = sorted(glob.glob(os.path.join(root, "*", "cg-ocr")),
                    key=lambda q: os.path.getmtime(q), reverse=True)
    for p in others:
        if _ok(p):
            return p, "build cache (older source hash)"
    if compile_if_missing and h and shutil.which("swiftc"):
        out = os.path.join(root, h, "cg-ocr")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        tmp = out + ".tmp"
        try:
            subprocess.run(["swiftc", "-O", "-target", f"{os.uname().machine}-apple-macos12.0",
                            "-o", tmp, SWIFT_SRC], check=True, capture_output=True, timeout=600)
            os.replace(tmp, out)
            return out, "compiled with swiftc into the build cache"
        except (subprocess.SubprocessError, OSError) as e:
            return None, f"swiftc could not build cg-ocr ({type(e).__name__}) — OCR is OFF"
    return None, "no cg-ocr helper found (no app install, no build cache, no swiftc) — OCR is OFF"


def ensure_env() -> Tuple[Optional[str], str]:
    """Export the helper as CG_OCR_HELPER for this process and its children; log which one."""
    path, how = find_helper()
    if path:
        os.environ["CG_OCR_HELPER"] = path
        print(f"OCR helper: {path} ({how})", file=sys.stderr)
    else:
        os.environ.setdefault("CG_OCR_HELPER", "off")
        print(f"!! OCR is OFF: {how} — scanned PDFs and images will be SKIPPED", file=sys.stderr)
    return path, how


if __name__ == "__main__":
    p, _how = ensure_env()
    print(p or "off")
