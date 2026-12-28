"""Reading: split the cards of a big memory into several link calls, related documents together.

A link or a conflict can only be found between two cards that are in the SAME call, so the split
is not arbitrary: documents that are about the same things go in the same batch. "About the same
things" comes from what is already on disk (the mean of each document's stored chunk vectors in
chunk_vec.sqlite, read-only); nothing is embedded and no model is called. When the vectors cannot
be used for any reason, the batches are cut in a deterministic order (by doc id) and the stage
still completes.

`plan` is pure (cards + a neighbour lookup in, batches out) so it can be tested without a store.
"""
from __future__ import annotations

import os
import sqlite3
from typing import Any, Callable, Dict, List, Optional, Sequence

NEIGHBOURS = 3          # how many nearest documents per document the bridge pass tries to reunite


def card_tokens(c: Dict[str, Any]) -> int:
    """Tokens one card costs inside a link prompt (same chars/4 estimate as the documents')."""
    n = len(c["doc_id"]) + len(c.get("summary") or "") + sum(len(f) + 3 for f in c.get("facts") or [])
    return n // 4 + 2


def plan(cards: Sequence[Dict[str, Any]], limit: int,
         near: Optional[Callable[[str], List[str]]] = None, k: int = NEIGHBOURS) -> List[List[Dict[str, Any]]]:
    """Batches of cards, each within `limit` tokens (a card bigger than `limit` goes alone), every
    card in at least one batch. `near(doc_id)` lists other doc ids nearest first, or None.

    Pass 1 (grouping): take the first unassigned card (by doc id) and fill its batch with its
    nearest unassigned neighbours until the limit; then the next, and so on.
    Pass 2 (bridges): a pair of similar documents that pass 1 split can never be compared, so for
    each document its top `k` nearest neighbours that sit in a different batch are collected as
    pairs (closest rank first) and packed into extra batches. The bridge pass is bounded: it adds
    at most as many calls as pass 1 made, weakest pairs dropped first. With no `near` there is no
    bridge pass."""
    by_id = {c["doc_id"]: c for c in cards}
    order = sorted(by_id)
    cost = {i: card_tokens(by_id[i]) for i in order}
    if sum(cost.values()) <= limit:
        return [[by_id[i] for i in order]] if order else []
    free = set(order)
    groups: List[List[str]] = []
    for first in order:
        if first not in free:
            continue
        free.discard(first)
        grp, used = [first], cost[first]
        cands = [i for i in (near(first) if near else []) if i in by_id] + order
        for i in cands:
            if i in free and used + cost[i] <= limit:
                grp.append(i)
                free.discard(i)
                used += cost[i]
        groups.append(grp)
    out = [[by_id[i] for i in g] for g in groups]
    if near is None or len(groups) < 2:
        return out
    where = {i: n for n, g in enumerate(groups) for i in g}
    pairs: Dict[tuple, int] = {}
    for a in order:
        rank = 0
        for b in near(a):
            if b not in where or where[b] == where[a]:
                continue
            pairs.setdefault(tuple(sorted((a, b))), rank)
            rank += 1
            if rank >= k:
                break
    ranked = sorted(pairs, key=lambda p: (pairs[p], p))
    bridges: List[List[str]] = []
    cur: List[str] = []
    used = 0
    for a, b in ranked:
        add = [i for i in (a, b) if i not in cur]
        extra = sum(cost[i] for i in add)
        if cur and used + extra > limit:
            bridges.append(cur)
            cur, used, add = [], 0, [a, b]
            extra = cost[a] + cost[b]
            if len(bridges) >= len(groups):
                break
        cur += add
        used += extra
    if cur and len(bridges) < len(groups):
        bridges.append(cur)
    return out + [[by_id[i] for i in g] for g in bridges]


def neighbours(data_dir: Optional[str], ids: Sequence[str]) -> Optional[Callable[[str], List[str]]]:
    """A `near` lookup from the memory's stored chunk vectors (mean per document, read-only), or
    None when they cannot be used: no file, no vectors for most of the documents, any error."""
    try:
        if not data_dir:
            return None
        path = os.path.join(data_dir, "chunk_vec.sqlite")
        if not os.path.exists(path):
            return None
        import numpy as np
        import sqlite_vec
        want = set(ids)
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2.0)
        try:
            conn.enable_load_extension(True)
            sqlite_vec.load(conn)
            conn.enable_load_extension(False)
            rows = conn.execute("SELECT m.doc_id, v.embedding FROM chunk_vec v "
                                "JOIN chunk_meta m ON m.chunk_id = v.chunk_id").fetchall()
        finally:
            conn.close()
        sums: Dict[str, Any] = {}
        n: Dict[str, int] = {}
        for doc, blob in rows:
            if doc in want:
                v = np.frombuffer(blob, dtype=np.float32)
                sums[doc] = sums[doc] + v if doc in sums else v.astype(np.float64)
                n[doc] = n.get(doc, 0) + 1
        if len(sums) < max(2, len(want) // 2):
            return None
        keys = sorted(sums)
        m = np.stack([sums[d] / n[d] for d in keys])
        m = m / np.maximum(np.linalg.norm(m, axis=1, keepdims=True), 1e-12)
        sim = m @ m.T
        np.fill_diagonal(sim, -2.0)
        ranked = np.argsort(-sim, axis=1, kind="stable")
        index = {d: i for i, d in enumerate(keys)}

        def near(doc_id: str) -> List[str]:
            i = index.get(doc_id)
            return [] if i is None else [keys[j] for j in ranked[i] if j != i]
        return near
    except Exception:  # noqa: BLE001 - no usable vectors means the deterministic order, never an error
        return None
