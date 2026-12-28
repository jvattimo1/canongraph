"""Compact citations harvested from binding results (cg54 Code Mode).

Every dict with a string `doc_id` anywhere in a binding's result is a citation candidate, and so is
the query tool's cite shape `{doc, where, quote}` (`cite` / `_cite` on records, relations and
documents rows); it is reduced to the keys that locate the evidence (never the quoted text — the
script's result is what the agent reads). `select` returns the ones the script's result references
— a whole document id or chunk id, never a substring of a longer one — or, when it references none
(e.g. a bare count), everything that was read, capped.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, Iterable, List, Tuple

KEEP = ("doc_id", "locator", "page", "sheet", "cell", "range", "table", "row", "column",
        "chunk_id", "char_start", "char_end", "ts")
CAP = 25


def _compact(d: Dict) -> Dict:
    out = {}
    for k in KEEP:
        v = d.get(k)
        if v is None or v == "" or isinstance(v, (dict, list)):
            continue
        out[k] = v
    return out


def _as_citation(d: Dict) -> Dict:
    """A dict's compact citation, or {} when it does not cite. `doc_id` dicts (passages, evidence,
    tables, observations) and the query tool's `{doc, where, quote}` cite objects."""
    if isinstance(d.get("doc_id"), str) and d["doc_id"]:
        return _compact(d)
    if isinstance(d.get("doc"), str) and d["doc"] and ("where" in d or "quote" in d):
        c = {"doc_id": d["doc"]}
        where = d.get("where")
        if isinstance(where, str) and where:
            c["locator"] = where
        return c
    return {}


def harvest(obj: Any, into: List[Dict], seen: set, limit: int = 5000) -> None:
    """Append every compact citation in `obj` (depth-first, first-seen order) to `into`."""
    stack = [obj]
    while stack and len(into) < limit:
        cur = stack.pop()
        if isinstance(cur, dict):
            c = _as_citation(cur)
            if c:
                key = tuple(sorted((k, str(v)) for k, v in c.items()))
                if key not in seen:
                    seen.add(key)
                    into.append(c)
            stack.extend(reversed([v for v in cur.values() if isinstance(v, (dict, list))]))
        elif isinstance(cur, list):
            stack.extend(reversed([v for v in cur if isinstance(v, (dict, list))]))


def _doc_level(cits: Iterable[Dict]) -> List[Dict]:
    out, seen = [], set()
    for c in cits:
        k = (c["doc_id"], c.get("locator"), c.get("page"))
        if k not in seen:
            seen.add(k)
            out.append({k2: v for k2, v in c.items() if k2 in ("doc_id", "locator", "page")})
    return out


def _strings(result_json: str) -> List[str]:
    """Every string (keys too) in the script's result, iteratively — a deep result cannot recurse."""
    try:
        root = json.loads(result_json or "null")
    except (ValueError, RecursionError):
        return [result_json or ""]
    out, stack = [], [root]
    while stack:
        cur = stack.pop()
        if isinstance(cur, str):
            out.append(cur)
        elif isinstance(cur, dict):
            out.extend(k for k in cur if isinstance(k, str))
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)
    return out


def _referenced(ident: str, strings: List[str], blob: str) -> bool:
    """`ident` is a whole value of the result, or a whole token inside one of its strings — never
    part of a longer name ("a.md" is not referenced by "data.md")."""
    if ident in strings:
        return True
    pat = r"(?<![\w.\-/])" + re.escape(ident) + r"(?![\w\-/]|\.\w)"
    return re.search(pat, blob) is not None


def select(cits: List[Dict], result_json: str) -> Tuple[List[Dict], str, int]:
    """(citations, scope, total): scope `used` = referenced by the result; `read` = all read."""
    if not cits:
        return [], "none", 0
    strings = _strings(result_json)
    blob = "\n".join(strings)
    as_set = set(strings)
    memo: Dict[str, bool] = {}

    def ref(ident: str) -> bool:
        if ident not in memo:
            memo[ident] = ident in blob and _referenced(ident, as_set, blob)
        return memo[ident]
    strong = [c for c in cits if c.get("chunk_id") and ref(str(c["chunk_id"]))]
    used_docs = {c["doc_id"] for c in cits if ref(c["doc_id"])}
    if strong or used_docs:
        picked: List[Dict] = list(strong)
        have = {c["doc_id"] for c in strong}
        for c in _doc_level(c for c in cits if c["doc_id"] in used_docs and c["doc_id"] not in have):
            picked.append(c)
        return picked[:CAP], "used", len(picked)
    flat = _doc_level(cits)
    return flat[:CAP], "read", len(flat)


def dumps(obj: Any) -> str:
    return json.dumps(obj, default=str, ensure_ascii=False, separators=(",", ":"))
