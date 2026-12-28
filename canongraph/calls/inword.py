"""cg291 — "It is a call: import it anyway": a file the reader refused as an agenda (its speakers
are times of day, or most turns open with one) that the person says IS a call.

    mark(data)        this exact file is a call, whatever the check says. Remembered, by hash, in the
                      open project's own folder (like `notcall`): the same file dropped again there
                      is read as a call again; another project is unaffected.
    is_marked(data)   read by the extractor in any process.

Only the person's own click on the page reaches `mark` (`POST /v1/calls/import-anyway`). An AI app's
`call_import` has no such switch: it is told to ask the person to import the file in the app.
"""
from __future__ import annotations

import hashlib
import json
import threading
from typing import List

from ..private_fs import private_dir, write_private
from . import notcall

_LOCK = threading.Lock()


def _list_path():
    p = notcall._list_path()
    return p.with_name("call-by-word.json")


def _hashes() -> List[str]:
    try:
        v = json.loads(_list_path().read_text(encoding="utf-8"))
        return [h for h in v if isinstance(h, str)] if isinstance(v, list) else []
    except (OSError, ValueError):
        return []


def is_marked(data: bytes) -> bool:
    hs = _hashes()
    return bool(hs) and hashlib.sha256(data).hexdigest() in hs


def mark(data: bytes) -> None:
    h = hashlib.sha256(data).hexdigest()
    with _LOCK:
        hs = [x for x in _hashes() if x != h]
        hs.append(h)
        private_dir(_list_path().parent)
        write_private(_list_path(), json.dumps(hs[-2000:]))


def unmark(data: bytes) -> None:
    h = hashlib.sha256(data).hexdigest()
    with _LOCK:
        hs = [x for x in _hashes() if x != h]
        private_dir(_list_path().parent)
        write_private(_list_path(), json.dumps(hs[-2000:]))


def _same_bytes(S, doc_id: str, data: bytes) -> bool:
    """Is the stored document `doc_id` an ordinary one made from exactly these bytes?"""
    from . import service
    store = S._store()
    ems = next((d for d in store.current_documents() if d["doc_id"] == doc_id), None)
    if ems is None or service.is_call(ems):
        return False
    vs = store.document_versions(doc_id)
    aid = vs[-1].get("asset_id") if vs else None
    assets = S._asset_store()
    if not aid or assets is None or not assets.exists(aid):
        return False
    with open(assets.path_for(aid), "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest() == hashlib.sha256(data).hexdigest()


def import_anyway(S, path: str, doc_id=None, project=None):
    """The person's own word that this file is a call: read it again as one, with the "speakers
    are times of day" check off for this one file. Never raises for a refusal: `{"error", "code"}`."""
    import os
    try:
        with S._bind_profile(project):
            resolved = S._confine_ingest_path(path)
        with open(resolved, "rb") as fh:
            data = fh.read()
    except OSError:
        return {"error": "The file is not there any more: it may have been moved or deleted.",
                "code": "not_found"}
    except Exception as e:  # noqa: BLE001 - the engine's own refusal sentence (outside the allowed folders, hidden)
        return {"error": str(e)[:300], "code": "refused"}
    # cg292: only a file the reader refuses as an agenda; any other file (a document, a call already)
    # is left as it is: nothing forgotten, re-read or marked
    from . import parsers
    from ..extract.registry import _effective_ext
    try:
        ext = _effective_ext(os.path.splitext(resolved)[1].lower(), data)     # as the reader takes it
    except Exception:  # noqa: BLE001 - not a type the reader takes: it was never refused as an agenda
        ext = None
    if ext is None or not parsers.detect_ex(data, os.path.basename(resolved), ext)[1]:
        return {"error": "This file was not refused as an agenda, so there is nothing to import anyway.",
                "code": "not_refused"}
    did = doc_id or os.path.basename(resolved)
    with S._bind_profile(project):
        mark(data)
        if _same_bytes(S, did, data):
            S.forget_document(did, cascade=True)       # the same bytes would read as "unchanged"
    out = S.ingest_file(resolved, doc_id if doc_id else None, profile=project)
    if not isinstance(out, dict) or not out.get("extracted") or not isinstance(out.get("call"), dict):
        with S._bind_profile(project):
            unmark(data)
        why = (out or {}).get("reason") if isinstance(out, dict) else None
        return {"error": why or "CanonGraph could not read this file as a call.", "code": "not_readable"}
    return {"doc_id": out.get("doc_id") or did, "call": out["call"], "at_your_word": True}
