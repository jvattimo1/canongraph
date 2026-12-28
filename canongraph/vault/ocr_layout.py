"""OCR geometry, kept beside a document's bytes: which box on which page each recognised line
came from, so a citation can later be highlighted ON the scan rather than only named by page.

WHY NOT IN THE LOG. `extraction_meta` is capped at 4 KB (it is a claim about the extraction, not
a place for content), and a scanned page has dozens of boxes. The geometry is also DERIVED — a
pure function of the bytes plus the OCR engine — so it belongs with the other rebuildable things,
not in the source of truth. It is keyed by the same content hash the asset vault uses, which means
a re-drop of the same scan reuses it, and a document forgotten along with its bytes leaves at most
an orphan JSON file that `prune` can sweep.

Layout: <data_dir>/ocr_layout/<sha256[:2]>/<sha256>.json →
    {"asset_id": "...", "engine": "apple-vision", "lines": [{page, start, end, bbox, conf}, ...]}
`start`/`end` are character offsets into the document version's text; `bbox` is [x, y, w, h]
normalised to the page with a top-left origin.
"""
from __future__ import annotations

import json
import os
import tempfile
from typing import Dict, List, Optional

from .assets import _sha256_from_asset_id


def _path(data_dir: str, asset_id: str) -> str:
    sha = _sha256_from_asset_id(asset_id)          # validates: never a path out of the vault
    return os.path.join(data_dir, "ocr_layout", sha[:2], sha + ".json")


def save(data_dir: str, asset_id: str, lines: List[Dict], engine: Optional[str] = None) -> str:
    """Atomically write the layout for `asset_id`. Returns the path written."""
    path = _path(data_dir, asset_id)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    body = json.dumps({"asset_id": asset_id, "engine": engine, "lines": lines},
                      separators=(",", ":"))
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(body)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


def load(data_dir: str, asset_id: str) -> Optional[Dict]:
    try:
        with open(_path(data_dir, asset_id), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None
