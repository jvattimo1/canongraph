"""The `document_typed` event (cg36): a document's type as a PERSON corrected it, or as the optional
local-model fallback read it.

    {doc_id, actor: <person> | "model:<name>", type: <doctypes.classify.TYPE_KEYS> | null,
     revert?: true, basis?: "user" | "model", note?, at}

WHY AN EVENT. The deterministic classifier reads only what the log holds (the file name, the text,
the tables), so its type is DERIVED (doctypes/fold.py), like an undated document's computed date:
replay reproduces it without an event. A person's correction is a first-class, attributed,
replayable fact that changes how the document is read for the graph (it re-extracts), so it is
an event; a model's reading is recorded because replay never calls a model.

materializes=False / apply=None (like `document_dated`): the fold reads these off the log by
kind. Not a marker. No full replay.
"""
from __future__ import annotations

from ..backends.kinds import KindHandler, register
from .classify import LABELS

KIND = "document_typed"


def _validate(store, entity_type, entity_key, payload) -> None:
    if not isinstance(payload, dict):
        raise ValueError("document_typed payload must be an object")
    for f in ("doc_id", "actor"):
        v = payload.get(f)
        if not isinstance(v, str) or not v.strip():
            raise ValueError(f"document_typed event requires payload.{f} (a non-empty string)")
    if payload.get("revert"):
        return
    t = payload.get("type")
    if t not in LABELS:
        raise ValueError(f"document_typed payload.type must be one of {sorted(LABELS)}")


register(KindHandler(KIND, _validate, is_marker=False, forces_full_replay=False,
                     materializes=False))
