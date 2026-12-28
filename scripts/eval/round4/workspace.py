"""Per-episode state for the two arms.

  A  a working folder  <ws>/<deal>/ (+ _text mirror) holding the files of the episode's START state, plus an
     empty <ws>/notes/ the agent may write to. `add_batch` copies the update files (and their mirror text) in
     with their received-date mtimes, exactly as a user dropping new versions into the folder.
  B  a COPY of the base memory home (APFS clone) so one episode's notes never reach another; `add_batch`
     ingests the same update files through the product's own ingest, like a watched folder would.

Both are torn down after the episode. The document files of A are fingerprinted; a session that changed,
moved or deleted any of them is voided (the arm may write notes, not edit the evidence).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Dict, List, Optional, Set

import common  # noqa: F401
import mirror as MI           # noqa: E402

HERE = common.HERE
REPO = common.REPO


def load_manifest(run: str) -> List[Dict[str, Any]]:
    with open(os.path.join(run, "manifest.json"), encoding="utf-8") as f:
        return json.load(f)


def batch_files(manifest: List[Dict[str, Any]], deal: str, batch: str) -> List[str]:
    return [m["path"] for m in manifest if m["corpus"] == deal and m["batch"] == batch]


def _copy(src_root: str, dst_root: str, rel: str, mirror: bool = True) -> None:
    for sub in (("", MI.MIRROR_DIR) if mirror else ("",)):
        if sub:
            s = os.path.join(src_root, sub, rel + ".txt")
            d = os.path.join(dst_root, sub, rel + ".txt")
        else:
            s, d = os.path.join(src_root, rel), os.path.join(dst_root, rel)
        if os.path.exists(s):
            os.makedirs(os.path.dirname(d), exist_ok=True)
            shutil.copy2(s, d)


def fingerprint(folder: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for dp, dns, fns in os.walk(folder):
        for fn in fns:
            p = os.path.join(dp, fn)
            out[os.path.relpath(p, folder)] = hashlib.sha256(open(p, "rb").read()).hexdigest()
    return out


def clone_tree(src: str, dst: str) -> None:
    """APFS clone when available, else a plain copy."""
    r = subprocess.run(["cp", "-cR", src, dst], capture_output=True)
    if r.returncode != 0:
        shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(src, dst, copy_function=shutil.copy2)


class Workspace:
    """One episode, one arm."""

    def __init__(self, run: str, ep: Dict[str, Any], arm_kind: str, scratch: str,
                 manifest: Optional[List[Dict[str, Any]]] = None, arm_spec: Optional[Dict[str, Any]] = None):
        common.refuse_owner(run)
        spec = arm_spec or {}
        self.mirror = bool(spec.get("text_mirror", True))     # A0: the original files only
        self.messy = spec.get("variant") == "messy"           # A0m / B2m: RUN/corpora_messy, RUN/homes_messy
        self.run, self.ep, self.kind = run, ep, arm_kind
        self.deal = ep["deal"]
        self.manifest = manifest if manifest is not None else load_manifest(run)
        os.makedirs(scratch, exist_ok=True)
        self.root = tempfile.mkdtemp(prefix=f"r4{'A' if arm_kind == 'files' else 'B'}-", dir=scratch)
        self.cwd = os.path.join(self.root, "cwd")
        os.makedirs(self.cwd)
        self.src = os.path.join(run, "corpora_messy" if self.messy else "corpora", self.deal)
        self.home: Optional[str] = None
        self.expected: Dict[str, str] = {}
        batches = ["base"] if ep["start"] == "base" else ["base", "update"]
        files = [p for b in batches for p in batch_files(self.manifest, self.deal, b)]
        if arm_kind == "files":
            dst = os.path.join(self.cwd, self.deal)
            for rel in files:
                _copy(self.src, dst, rel, self.mirror)
            os.makedirs(os.path.join(self.cwd, "notes"), exist_ok=True)
            self.expected = fingerprint(dst)
        else:
            self.home = os.path.join(self.root, "home")
            # homes/base: the base batch only; homes/full: base + update (built once by build4.py)
            clone_tree(os.path.join(run, "homes_messy" if self.messy else "homes", "base" if ep["start"] == "base" else "full"), self.home)
        self.files = list(files)

    # ── folder gains new versions ──
    def apply_pre(self, ops: List[Dict[str, Any]]) -> List[str]:
        added: List[str] = []
        for op in ops:
            if op.get("op") != "add_batch":
                raise ValueError(f"unknown pre-op {op!r}")
            rels = batch_files(self.manifest, self.deal, op["batch"])
            if self.kind == "files":
                dst = os.path.join(self.cwd, self.deal)
                for rel in rels:
                    _copy(self.src, dst, rel, self.mirror)
                self.expected = fingerprint(dst)
            else:
                self.ingest(rels)
            added += rels
        self.files += added
        return added

    def ingest(self, rels: List[str], timeout: float = 1800.0) -> Dict[str, Any]:
        """Ingest files into this episode's memory copy via the product (subprocess, own CANONGRAPH_HOME)."""
        assert self.home is not None
        if not rels:
            return {"files": 0}
        stage = os.path.join(self.root, "stage")
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", "/tmp"),
               "PYTHONPATH": REPO, "CANONGRAPH_HOME": os.path.realpath(self.home), "CG_SPOTTER": "on",
               "CG_INGEST_ROOTS": os.path.realpath(stage), "CG_DEFAULT_TEMPLATE": "universal",
               "CG_CONDUCTOR": "off", "CG_EXTRACTION_MODE": "background", "CG_ONNX_THREADS": "2",
               "OMP_NUM_THREADS": "2"}
        paths = []
        for rel in rels:                               # the file keeps its received-date mtime
            dst = os.path.join(stage, self.deal, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(os.path.join(self.src, rel), dst)
            paths.append(dst)
        r = subprocess.run([sys.executable, os.path.join(HERE, "ingest_helper.py"), "--profile", self.deal,
                            *paths], capture_output=True, text=True, timeout=timeout, env=env, cwd=REPO)
        if r.returncode != 0:
            raise RuntimeError("ingest failed: " + (r.stderr or r.stdout)[-400:])
        shutil.rmtree(stage, ignore_errors=True)
        return json.loads(r.stdout.strip().splitlines()[-1])

    # ── integrity ──
    def tampered(self) -> List[str]:
        """Document files of arm A that differ from what the harness put there."""
        if self.kind != "files":
            return []
        now = fingerprint(os.path.join(self.cwd, self.deal))
        return sorted(set(self.expected) ^ set(now) | {k for k in self.expected if k in now and now[k] != self.expected[k]})

    def notes(self) -> Dict[str, int]:
        """Size of what the agent kept for later sessions (files: ./notes bytes; memory: n/a here)."""
        d = os.path.join(self.cwd, "notes")
        out: Dict[str, int] = {}
        for dp, _, fns in os.walk(d):
            for fn in fns:
                out[os.path.relpath(os.path.join(dp, fn), d)] = os.path.getsize(os.path.join(dp, fn))
        return out

    def close(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


def paths_in(workspace: Workspace) -> Set[str]:
    return set(workspace.files)
