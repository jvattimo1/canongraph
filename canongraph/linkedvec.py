"""The vector arm for passages borrowed from OTHER projects (cg109).

A question asked in one project can be answered in part by a linked project (a main deal and its
add-on). Until cg109 the search into the linked project used only the keyword arm, so a question
put in other words found the passage at home and missed it next door. This module reads the other
project's EXISTING chunk vectors, read-only, so the same two arms (keyword + vector, fused by
reciprocal rank) run there too.

What it never does: embed or index anything in the other project, write to it, or open it by a
rule other than the one that already chose it (cards.may_open). The question is embedded once, by
the caller, and the same vector is used everywhere. When the other project's index is missing,
empty, built by a different embedding model or dimension, or cannot be read, `search` returns None
and the caller keeps the keyword rows alone - silently, because the keyword arm still answers.

Switch: CG_LINKED_VECTOR=off turns it off (default on; see the measurement note below).
CG_LINKED_VECTOR_MAX caps how many projects per question get the vector arm (the rest stay
keyword-only); default 3, which is also the most projects a question ever opens (cards.MAX_MEMORIES).

Measured on invented projects, see tests/test_linkedvec.py and the cg109 commit message.
"""
from __future__ import annotations

import json
import os
import sqlite3
from typing import Any, Dict, List, Optional

VEC_FILE = "chunk_vec.sqlite"
# identity fields that decide whether two vectors live in the same space; `version` (the package
# version) is deliberately left out, as in server._reconcile_embedder
_SAME_SPACE = ("provider", "model", "dim", "normalize", "spec")


def enabled() -> bool:
    return (os.getenv("CG_LINKED_VECTOR") or "on").strip().lower() not in ("0", "off", "false", "no")


RERANK_POOL = 10


def rerank_enabled() -> bool:
    """The cross-encoder re-orders each linked project's top candidates, as it does at home.
    CG_LINKED_RERANK=off keeps the fused order."""
    return (os.getenv("CG_LINKED_RERANK") or "on").strip().lower() not in ("0", "off", "false", "no")


def max_projects() -> int:
    try:
        return max(0, int(os.getenv("CG_LINKED_VECTOR_MAX") or 3))
    except ValueError:
        return 3


def same_space(recorded: Optional[Dict[str, Any]], mine: Optional[Dict[str, Any]]) -> bool:
    """True only when the other project RECORDS the same embedding model/dimension as this one.
    An unrecorded embedder is not assumed to match."""
    if not recorded or not mine:
        return False
    return all(recorded.get(k) == mine.get(k) for k in _SAME_SPACE)


def search(data_dir: str, recorded: Optional[Dict[str, Any]], mine: Optional[Dict[str, Any]],
           vec: List[float], k: int) -> Optional[List[Dict[str, Any]]]:
    """[{chunk_id, distance}] nearest first from `data_dir`'s vector store, opened read-only, or
    None when the arm cannot be used safely (the caller then stays keyword-only)."""
    try:
        if not vec or not same_space(recorded, mine):
            return None
        path = os.path.join(data_dir, VEC_FILE)
        if not os.path.exists(path):
            return None
        import sqlite_vec
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2.0)
        try:
            conn.enable_load_extension(True)
            sqlite_vec.load(conn)
            conn.enable_load_extension(False)
            row = conn.execute("SELECT value FROM chunk_vec_meta WHERE key='dim'").fetchone()
            if not row or int(row[0]) != len(vec):
                return None
            rows = conn.execute(
                "SELECT chunk_id, distance FROM chunk_vec WHERE embedding MATCH ? AND k = ? "
                "ORDER BY distance", (json.dumps([float(x) for x in vec]), int(k))).fetchall()
        finally:
            conn.close()
        return [{"chunk_id": r[0], "distance": r[1]} for r in rows]
    except Exception:  # noqa: BLE001 - a missing/odd/locked index means keyword-only, never an error
        return None
