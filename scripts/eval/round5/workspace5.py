"""Per-TRACK state for each arm (a track = projects run in order; see items5.py).

  A   a working folder <ws>/cwd with ./projects/<folder>/ (+ its _text mirror) and ./notes/. Each quarterly
      pack is copied in when its session starts, with its release-date mtimes; ./notes/ persists for the
      whole track (the files arm keeps its own notes across projects).
  B2  a fresh memory home <ws>/home with one memory ("work"); each pack is ingested through the product's
      own ingest when its session starts, like a watched folder. Notes saved with `remember` persist for
      the whole track.

Document files of A are fingerprinted; a session that changed, moved or deleted any is voided.
Never touches ~/.canongraph.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Dict, List, Optional

import common5 as C
import mirror as MI           # noqa: E402

INGEST_HELPER = os.path.join(C.R4, "ingest_helper.py")


def load_manifest(run: str) -> List[Dict[str, Any]]:
    with open(os.path.join(run, "manifest.json"), encoding="utf-8") as f:
        return json.load(f)


def batch_files(manifest, folder: str, batch: str) -> List[str]:
    return [m["path"] for m in manifest if m["project"] == folder and m["batch"] == batch]


def fingerprint(folder: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for dp, _, fns in os.walk(folder):
        for fn in fns:
            p = os.path.join(dp, fn)
            out[os.path.relpath(p, folder)] = hashlib.sha256(open(p, "rb").read()).hexdigest()
    return out


class TrackWorkspace:
    def __init__(self, run: str, track: str, arm_kind: str, scratch: str, manifest: Optional[List[Dict[str, Any]]] = None):
        C.refuse_owner(run)
        self.run, self.track, self.kind = run, track, arm_kind
        self.manifest = manifest if manifest is not None else load_manifest(run)
        os.makedirs(scratch, exist_ok=True)
        self.root = tempfile.mkdtemp(prefix=f"r5{'A' if arm_kind == 'files' else 'B'}-{track}-", dir=scratch)
        self.cwd = os.path.join(self.root, "cwd")
        os.makedirs(self.cwd)
        self.home: Optional[str] = None
        self.created = False
        self.expected: Dict[str, str] = {}
        if arm_kind == "files":
            os.makedirs(os.path.join(self.cwd, "projects"))
            os.makedirs(os.path.join(self.cwd, "notes"))
        else:
            self.home = os.path.join(self.root, "home")
            os.makedirs(self.home)
        self.landed: List[str] = []

    def land(self, folder: str, batch: str) -> List[str]:
        rels = batch_files(self.manifest, folder, batch)
        src = os.path.join(self.run, "corpora", folder)
        if self.kind == "files":
            dst = os.path.join(self.cwd, "projects", folder)
            for rel in rels:
                for s, d in ((os.path.join(src, rel), os.path.join(dst, rel)),
                             (os.path.join(src, MI.MIRROR_DIR, rel + ".txt"), os.path.join(dst, MI.MIRROR_DIR, rel + ".txt"))):
                    if os.path.exists(s):
                        os.makedirs(os.path.dirname(d), exist_ok=True)
                        shutil.copy2(s, d)
            self.expected = fingerprint(os.path.join(self.cwd, "projects"))
        else:
            self.ingest(folder, rels)
        self.landed += [f"{folder}/{r}" for r in rels]
        return rels

    def ingest(self, folder: str, rels: List[str], timeout: float = 3600.0) -> Dict[str, Any]:
        assert self.home is not None
        stage = os.path.join(self.root, "stage")
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", "/tmp"),
               "PYTHONPATH": C.REPO, "CANONGRAPH_HOME": os.path.realpath(self.home), "CG_SPOTTER": "on",
               "CG_INGEST_ROOTS": os.path.realpath(stage), "CG_DEFAULT_TEMPLATE": "universal",
               "CG_CONDUCTOR": "off", "CG_EXTRACTION_MODE": "background", "CG_ONNX_THREADS": "2",
               "OMP_NUM_THREADS": "2"}
        paths = []
        for rel in rels:                                   # the file keeps its release-date mtime
            dst = os.path.join(stage, folder, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(os.path.join(self.run, "corpora", folder, rel), dst)
            paths.append(dst)
        cmd = [sys.executable, INGEST_HELPER, "--profile", C.PROFILE] + ([] if self.created else ["--create"]) + paths
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env, cwd=C.REPO)
        if r.returncode != 0:
            raise RuntimeError("ingest failed: " + (r.stderr or r.stdout)[-400:])
        self.created = True
        shutil.rmtree(stage, ignore_errors=True)
        return json.loads(r.stdout.strip().splitlines()[-1])

    def tampered(self) -> List[str]:
        if self.kind != "files":
            return []
        now = fingerprint(os.path.join(self.cwd, "projects"))
        e = self.expected
        return sorted((set(e) ^ set(now)) | {k for k in e if k in now and now[k] != e[k]})

    def notes(self) -> Dict[str, int]:
        d = os.path.join(self.cwd, "notes")
        out: Dict[str, int] = {}
        for dp, _, fns in os.walk(d):
            for fn in fns:
                out[os.path.relpath(os.path.join(dp, fn), d)] = os.path.getsize(os.path.join(dp, fn))
        return out

    def close(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)
