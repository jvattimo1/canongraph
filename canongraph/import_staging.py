"""cg48 fix round (M11) — staged copies of dropped files are scrubbed with the document.

A file dropped into the app as BYTES (an Outlook attachment, a browser download: no path on disk)
is written by the app into an import area (`CG_IMPORT_STAGING`, under the app's data folder) and
imported from there. That copy is plaintext outside the memory. The app removes it once its import
is done and sweeps anything older than a day; a REDACTION of the document must not leave it
behind either, so every path that forgets a document's bytes (`server._collect_asset_garbage`)
also removes any staged copy of them — matched by content hash (an asset id is the sha256 of the
file's bytes), never by name.

Only regular files exactly one folder below the import area are considered (the layout the app
writes: `<area>/<batch>/<name>`); symlinks are never followed or removed.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Iterable, Optional

ENV = "CG_IMPORT_STAGING"
_MAX_FILES = 2000


def root() -> Optional[Path]:
    raw = (os.environ.get(ENV) or "").strip()
    if not raw:
        return None
    p = Path(raw)
    return p if p.is_dir() and not p.is_symlink() else None


def _sha256(path: Path) -> Optional[str]:
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
    except OSError:
        return None
    return h.hexdigest()


def scrub(asset_ids: Iterable[str]) -> int:
    """Remove every staged copy whose bytes are one of `asset_ids` (`asset:sha256:<hex>`);
    returns how many files were removed. Best effort: never raises."""
    want = set()
    for aid in asset_ids or ():
        prefix, _, sha = str(aid).rpartition(":")
        if prefix == "asset:sha256" and len(sha) == 64:
            want.add(sha.lower())
    base = root()
    if not want or base is None:
        return 0
    removed = 0
    seen = 0
    try:
        batches = list(os.scandir(base))
    except OSError:
        return 0
    for batch in batches:
        try:
            if not batch.is_dir(follow_symlinks=False):
                continue
            entries = list(os.scandir(batch.path))
        except OSError:
            continue
        for e in entries:
            seen += 1
            if seen > _MAX_FILES:
                return removed
            try:
                if not e.is_file(follow_symlinks=False):
                    continue
                if _sha256(Path(e.path)) in want:
                    os.unlink(e.path)
                    removed += 1
            except OSError:
                continue
        try:
            if not any(os.scandir(batch.path)):
                os.rmdir(batch.path)
        except OSError:
            pass
    return removed
