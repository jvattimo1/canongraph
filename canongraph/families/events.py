"""`family_override` (cg36): a person's word on whether documents are versions of each other.

    {actor, op: "split" | "join" | "undo", doc_ids: [..2+], undo_of?: event_id, at, note?}

  split   "these are not versions": no two of `doc_ids` are grouped (cannot-link every pair)
  join    "these are versions": every pair is grouped (must-link)
  undo    withdraws the override `undo_of` (an earlier split/join), restoring detection

Detection itself is DERIVED (families/fold.py) from what the log holds — names, content hashes,
chunk texts, tables and document dates — so it replays without an event, like an undated
document's computed date. A person's override changes the grouping, so it is a first-class,
attributed, replayable, undoable event. materializes=False: the fold reads these by kind.
"""
from __future__ import annotations

from ..backends.kinds import KindHandler, register

KIND = "family_override"
OPS = ("split", "join", "undo")


def _validate(store, entity_type, entity_key, payload) -> None:
    if not isinstance(payload, dict):
        raise ValueError("family_override payload must be an object")
    a = payload.get("actor")
    if not isinstance(a, str) or not a.strip():
        raise ValueError("family_override event requires payload.actor (a non-empty string)")
    op = payload.get("op")
    if op not in OPS:
        raise ValueError(f"family_override payload.op must be one of {OPS}")
    if op == "undo":
        u = payload.get("undo_of")
        if not isinstance(u, int) or isinstance(u, bool) or u <= 0:
            raise ValueError("family_override undo requires payload.undo_of (an event id)")
        return
    ids = payload.get("doc_ids")
    if not isinstance(ids, list) or len(ids) < 2 or not all(
            isinstance(x, str) and x for x in ids) or len(set(ids)) != len(ids):
        raise ValueError("family_override payload.doc_ids must list two or more distinct "
                         "document ids")


register(KindHandler(KIND, _validate, is_marker=False, forces_full_replay=False,
                     materializes=False))
