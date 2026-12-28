"""The templates store: ``<CanonGraph home>/templates/{index.json, files/<name><ext>}``.

It lives OUTSIDE every memory (templates are "how we work", not facts). Files are copied in;
`index.json` carries the metadata. Writes are atomic (temp file + rename)."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import time
from typing import Any, Dict, List, Optional

KINDS = {".pptx": "pptx", ".potx": "pptx", ".docx": "docx", ".dotx": "docx",
         ".xlsx": "xlsx", ".xltx": "xlsx",
         # macro-enabled workbooks (a financial model is often one): read and filled like any
         # workbook; their macros are carried into the output untouched and never run here
         ".xlsm": "xlsx", ".xltm": "xlsx",
         ".txt": "text", ".md": "text", ".text": "text", ".html": "text", ".htm": "text"}
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
MAX_BYTES = 50 * 1024 * 1024


class TemplateError(ValueError):
    """A refusal the caller can read (bad name, unknown template, unreadable file)."""


def root() -> str:
    from ..profile import canongraph_home
    return os.path.join(canongraph_home(), "templates")


def _index_path() -> str:
    return os.path.join(root(), "index.json")


def _files_dir() -> str:
    return os.path.join(root(), "files")


def slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9._-]+", "-", str(text or "").strip().lower()).strip("-._")
    return s[:64] or ""


def _load() -> Dict[str, Dict[str, Any]]:
    try:
        with open(_index_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(index: Dict[str, Dict[str, Any]]) -> None:
    os.makedirs(root(), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=root(), prefix=".index-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(index, f, indent=1, sort_keys=True)
        os.replace(tmp, _index_path())
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def kind_of(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext not in KINDS:
        raise TemplateError(f"unsupported template type {ext or '(none)'}; use "
                            + ", ".join(sorted(KINDS)))
    return KINDS[ext]


def add(path: str, name: Optional[str] = None, description: str = "",
        tags: Optional[List[str]] = None, replace: bool = False) -> Dict[str, Any]:
    return add_with_structure(path, name, description, tags, replace)[0]


def add_with_structure(path: str, name: Optional[str] = None, description: str = "",
                       tags: Optional[List[str]] = None, replace: bool = False):
    """`add`, also returning the structure it read to check the file (cg156: the caller read the
    whole file a second time to list its fields)."""
    path = os.path.abspath(os.path.expanduser(str(path or "")))
    if not os.path.isfile(path):
        raise TemplateError(f"no such file: {path}")
    if os.path.getsize(path) > MAX_BYTES:
        raise TemplateError("template is larger than 50 MB")
    kind = kind_of(path)
    ext = os.path.splitext(path)[1].lower()
    nm = slug(name or os.path.splitext(os.path.basename(path))[0])
    if not NAME_RE.match(nm):
        raise TemplateError("template name must be letters, digits, '.', '_' or '-'")
    index = _load()
    if nm in index and not replace:
        raise TemplateError(f'template "{nm}" already exists (pass replace=true to overwrite)')
    with open(path, "rb") as f:
        blob = f.read()
    from ..extract.archive import check_zip_limits
    from ..extract.base import NotReadable
    try:                                       # s5: before any parser opens a part
        check_zip_limits(blob, "template")
    except NotReadable as e:
        raise TemplateError(str(e)) from None
    # a template must read: fail now, not at fill time
    from . import structure
    stored = nm + ext
    os.makedirs(_files_dir(), exist_ok=True)
    dest = os.path.join(_files_dir(), stored)
    probe = os.path.join(_files_dir(), ".incoming-" + stored)
    with open(probe, "wb") as f:
        f.write(blob)
    try:
        st = structure.read_structure(probe, kind)
    except Exception as e:  # noqa: BLE001
        os.unlink(probe)
        raise TemplateError(f"cannot read this {kind} file: {type(e).__name__}: {str(e)[:160]}")
    old = index.get(nm)
    os.replace(probe, dest)
    if old and old.get("file") != stored:
        try:
            os.unlink(os.path.join(_files_dir(), old["file"]))
        except OSError:
            pass
    meta = {"name": nm, "kind": kind, "file": stored, "ext": ext,
            "description": str(description or "").strip()[:500],
            "tags": sorted({slug(t) for t in (tags or []) if slug(t)}),
            "sha256": hashlib.sha256(blob).hexdigest(), "bytes": len(blob),
            "added_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    index[nm] = meta
    _save(index)
    return dict(meta), st


def listing() -> List[Dict[str, Any]]:
    return [dict(v) for _k, v in sorted(_load().items())]


def get(name: str) -> Dict[str, Any]:
    nm = slug(name)
    index = _load()
    if nm not in index:
        near = [k for k in index if nm and nm in k]
        raise TemplateError(f'no template "{name}"' + (f" (did you mean {', '.join(near[:4])}?)"
                            if near else "") + ". template_list shows what is stored.")
    return dict(index[nm])


def path_of(meta: Dict[str, Any]) -> str:
    return os.path.join(_files_dir(), meta["file"])


def remove(name: str) -> Dict[str, Any]:
    meta = get(name)
    index = _load()
    index.pop(meta["name"], None)
    _save(index)
    try:
        os.unlink(path_of(meta))
    except OSError:
        pass
    return meta


def update_meta(name: str, **fields: Any) -> Dict[str, Any]:
    meta = get(name)
    index = _load()
    for k in ("description", "tags"):
        if k in fields and fields[k] is not None:
            meta[k] = fields[k]
    index[meta["name"]] = meta
    _save(index)
    return meta
