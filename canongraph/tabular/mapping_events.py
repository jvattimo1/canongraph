"""The model table mapper's event kinds (Graph Build 2.0, B2) — registered at engine load.

    table_mapping         {signature, source: "model" | "person", spec, doc_ids, model?,
                           prompt_version?, prompt_sha?, at?, actor?}
    table_mapping_used    {signature, doc_id}
    table_mapping_failed  {signature, prompt_version, model, doc_id?, reason?, at?}

`table_mapping`: the model mapper (tabular/model_map.py) appends one per unseen header signature; a
person's edit is another with `source: "person"` and wins. Not a marker (it carries content), not
forces_full_replay and materializes nothing: the mapping of a signature is read by folding the log
(`model_map.mappings`), so replay is a no-op for it and never calls a model.

`doc_ids` names the documents whose tables PRODUCED the mapping, and a `table_mapping_used` marker
names each further document whose table of the same layout USED it. Its spec holds header labels,
and a header can be a name (a competitor across the top of a scorecard), so redaction treats it as
document content: `redact_document` drops the redacted document from both, and deletes every
mapping event of a signature no live document produces or uses any more (person edits included).

`table_mapping_failed`: the model answered for this layout and the answer was unusable, under this
prompt version and this model. The mapper does not ask again with the same pair (also after a
restart); a new prompt version or another model retries. A transient failure (offline, timeout) is
not recorded. Contentless (a signature hash, two version strings, a document id).

Kept apart from model_map so that registering the kinds imports nothing heavy.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

from ..backends.kinds import KindHandler, register

KIND = "table_mapping"
USED_KIND = "table_mapping_used"
FAILED_KIND = "table_mapping_failed"
SOURCES = ("model", "person")
SIG_RE = re.compile(r"^[0-9a-f]{16}$")


def _check_sig(payload: Any, kind: str) -> None:
    if not isinstance(payload, dict):
        raise ValueError(f"{kind} payload must be an object")
    sig = payload.get("signature")
    if not isinstance(sig, str) or not SIG_RE.match(sig):
        raise ValueError(f"{kind} requires payload.signature (16 hex characters)")


def _check_doc_ids(v: Any, kind: str) -> None:
    if not isinstance(v, list) or not all(isinstance(d, str) and d for d in v):
        raise ValueError(f"{kind} payload.doc_ids must be a list of document ids")


def validate_payload(payload: Any) -> None:
    _check_sig(payload, KIND)
    sig = payload["signature"]
    if payload.get("source") not in SOURCES:
        raise ValueError(f"table_mapping payload.source must be one of {SOURCES}")
    from .mapspec import validate_spec
    spec = payload.get("spec")
    errs = validate_spec(spec)
    if errs:
        raise ValueError("table_mapping spec is not valid: " + "; ".join(errs))
    if spec.get("signature") not in (None, sig):
        raise ValueError("table_mapping spec.signature must equal payload.signature")
    for f in ("model", "prompt_sha", "at", "actor"):
        if payload.get(f) is not None and not isinstance(payload[f], str):
            raise ValueError(f"table_mapping payload.{f} must be a string")
    if payload.get("prompt_version") is not None and (
            not isinstance(payload["prompt_version"], int) or isinstance(payload["prompt_version"], bool)):
        raise ValueError("table_mapping payload.prompt_version must be an integer")
    if "doc_ids" in payload:
        _check_doc_ids(payload["doc_ids"], KIND)


def validate_used(payload: Any) -> None:
    _check_sig(payload, USED_KIND)
    if not isinstance(payload.get("doc_id"), str) or not payload["doc_id"]:
        raise ValueError("table_mapping_used requires payload.doc_id")
    if set(payload) - {"signature", "doc_id", "at"}:
        raise ValueError("table_mapping_used holds only signature, doc_id and at")


def validate_failed(payload: Any) -> None:
    _check_sig(payload, FAILED_KIND)
    pv = payload.get("prompt_version")
    if not isinstance(pv, int) or isinstance(pv, bool):
        raise ValueError("table_mapping_failed requires payload.prompt_version (an integer)")
    if not isinstance(payload.get("model"), str) or not payload["model"]:
        raise ValueError("table_mapping_failed requires payload.model")
    for f in ("doc_id", "reason", "at"):
        if payload.get(f) is not None and not isinstance(payload[f], str):
            raise ValueError(f"table_mapping_failed payload.{f} must be a string")
    if set(payload) - {"signature", "prompt_version", "model", "doc_id", "reason", "at"}:
        raise ValueError("table_mapping_failed holds no content")


def plan_redaction(doc_id: str, rows: List[Tuple[Any, str, Dict[str, Any]]]
                   ) -> Tuple[List[Any], Dict[Any, Dict[str, Any]]]:
    """What redacting `doc_id` does to the mapper's events: `(event ids to delete, {event id: new
    payload})`. `rows` are `(event_id, kind, payload)` of every `table_mapping`,
    `table_mapping_used` and `table_mapping_failed` event. Shared by both backends so their
    dialects cannot disagree.

    The document leaves every `doc_ids` list, its use and failure markers go, and every mapping
    event (model or person) of a layout the document touched is deleted when no other document
    still produces or uses that layout's mapping. A layout the document never touched is left
    alone."""
    delete: List[Any] = []
    update: Dict[Any, Dict[str, Any]] = {}
    touched = set()
    live_refs: Dict[str, set] = {}
    mapping_ids: Dict[str, List[Any]] = {}
    for eid, kind, p in rows:
        if not isinstance(p, dict):
            continue
        sig = p.get("signature")
        if kind == KIND:
            mapping_ids.setdefault(sig, []).append(eid)
            ids = [d for d in p.get("doc_ids") or [] if isinstance(d, str)]
            if doc_id in ids:
                touched.add(sig)
                ids = [d for d in ids if d != doc_id]
                q = dict(p)
                q["doc_ids"] = ids
                update[eid] = q
            live_refs.setdefault(sig, set()).update(ids)
        elif kind == USED_KIND:
            if p.get("doc_id") == doc_id:
                touched.add(sig)
                delete.append(eid)
            else:
                live_refs.setdefault(sig, set()).add(p.get("doc_id"))
        elif kind == FAILED_KIND and p.get("doc_id") == doc_id:
            delete.append(eid)
    for sig in touched:
        if live_refs.get(sig):
            continue
        for eid in mapping_ids.get(sig, []):
            update.pop(eid, None)
            delete.append(eid)
    return delete, update


def _validate(store, entity_type, entity_key, payload) -> None:
    validate_payload(payload)


register(KindHandler(KIND, _validate, is_marker=False, forces_full_replay=False,
                     materializes=False, apply=None))
register(KindHandler(USED_KIND, lambda s, t, k, p: validate_used(p), is_marker=False,
                     forces_full_replay=False, materializes=False, apply=None))
register(KindHandler(FAILED_KIND, lambda s, t, k, p: validate_failed(p), is_marker=False,
                     forces_full_replay=False, materializes=False, apply=None))
