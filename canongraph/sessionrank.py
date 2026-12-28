"""cg119 - captured session transcripts rank below source documents.

A "captured session transcript" is a document the capture hook saved from an AI chat (doc id
`session-<id>`, source `session:<id>`; `transcript.ingest_args`). It restates the project's source
documents in the assistant's words, so its passages crowd the real sources out of the top results.
They are ordered AFTER source passages of similar rank - never hidden: a question only a session
answers still gets it, because a demoted passage keeps its place behind the sources that match
less and the first reply is still `top_k` long.

THE MECHANISM IS THE ONE `_source_weights` ALREADY IS (server.py): a document weight below 1 is a
RANK demotion, position / weight - sign-safe for cross-encoder logits and a no-op at weight 1. This
module only says which documents get the weight; it adds no scoring of its own.

NOT demoted: a note written with `remember` (doc id `notes/...`, source `session notes`), a call
(recorded meeting transcript), anything else. `CG_SESSION_RANK=off` turns it off (default on).
"""
from __future__ import annotations

import os
from typing import Dict, Iterable, List, Optional, Set

WEIGHT = 0.1          # a session passage ranks as if it sat ten times as far down the list


def enabled() -> bool:
    return (os.getenv("CG_SESSION_RANK") or "on").strip().lower() not in ("0", "off", "false", "no")


def weight() -> float:
    try:
        return max(0.05, min(1.0, float(os.getenv("CG_SESSION_RANK_WEIGHT") or WEIGHT)))
    except ValueError:
        return WEIGHT


def is_session(doc_id: Optional[str], source: Optional[str]) -> bool:
    d, s = str(doc_id or ""), str(source or "")
    if d.startswith("notes/"):
        return False                                   # a `remember` note
    return d.startswith("session-") or s.startswith("session:")


def session_docs(store, doc_ids: Iterable[str]) -> Set[str]:
    """The subset of `doc_ids` that are captured session transcripts (one query over the
    candidates; a call is never one)."""
    ids = sorted({d for d in doc_ids if d})
    out: Set[str] = set()
    for i in range(0, len(ids), 400):
        part = ids[i:i + 400]
        marks = ",".join(["%s"] * len(part))
        rows = store.query(
            "SELECT doc_id, source, (extraction_meta LIKE '%\"call\": {%' OR extraction_meta LIKE "
            "'%\"call\":{%') AS is_call FROM document WHERE doc_id IN (" + marks + ")",
            tuple(part))
        out |= {r["doc_id"] for r in rows
                if not r.get("is_call") and is_session(r["doc_id"], r.get("source"))}
    return out


def weights(store, doc_ids: Iterable[str]) -> Dict[str, float]:
    """{doc_id: weight} for the session transcripts among `doc_ids`; {} when off or none."""
    if not enabled():
        return {}
    try:
        w = weight()
        return {d: w for d in session_docs(store, doc_ids)}
    except Exception:  # noqa: BLE001 - a ranking hint never breaks a read
        return {}


def reorder_passages(passages: List[Dict], rescore: bool = True, keep_within: Optional[int] = None,
                     flag=None) -> List[Dict]:
    """The same demotion for a list of passages or rows: position / weight, ties to the earlier.
    `flag(item)` says which are session transcripts (default: by `source` / `doc_id`). `rescore`
    re-deals the scores so a consumer that sorts by score cannot undo it (finished passages; rows
    still to be cut are ranked by position). NEVER HIDES: when the first `keep_within` places would
    hold no session passage although they did before, the best one takes the last of them - a
    question only a session answers still gets it in the first reply. Returns the SAME list when
    nothing moved."""
    if not enabled() or len(passages) < 2:
        return passages
    w = weight()
    isses = flag or (lambda p: is_session(p.get("doc_id"), p.get("source")))
    flags = [bool(isses(p)) for p in passages]
    if not any(flags) or all(flags):
        return passages
    order = sorted(range(len(passages)),
                   key=lambda i: ((i + 1) / (w if flags[i] else 1.0), i))
    if keep_within and 0 < keep_within <= len(order):
        was = any(flags[i] for i in range(keep_within))
        now = any(flags[i] for i in order[:keep_within])
        if was and not now:
            best = next(i for i in range(len(passages)) if flags[i])      # the best session passage
            order.remove(best)
            order.insert(keep_within - 1, best)
    if order == list(range(len(passages))):
        return passages
    if not rescore:
        return [passages[i] for i in order]
    slots = sorted((p.get("score") or 0.0 for p in passages), reverse=True)
    return [{**passages[i], "score": slots[pos]} for pos, i in enumerate(order)]
