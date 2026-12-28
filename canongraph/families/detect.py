"""Pure family detection: documents in, families out. No store, no clock.

A PAIR of documents is linked (one family) by the first rule that holds:

  copy       the same bytes (any version's content hash) — whatever the names
  near       the same text with bytes that differ (re-saved, a stray character) — whatever the
             names: NEAR_COPY of the chunks both ways AND the very same names and numbers. Two
             contracts from one template are 98% alike and are not copies; the parties differ
  name       the same CORE title (names.parse) and the same PERIOD labels, and either the core is
             specific (two or more words, not generic) with the same format or some shared
             content, or a generic core with shared content (CONTENT_NAMED)
  renamed    cores that share most words (word Jaccard >= RENAMED_WORDS, at most one word
             different on each side) and the same periods, with near-identical content BOTH ways
             (CONTENT_RENAMED: shared chunks over the larger document, or MinHash)
  workbook   two workbooks with the same sheet names and mostly the same column headers, cores
             sharing a word, the same periods

Never linked: different PERIOD labels (a series — Q3 vs Q4 board packs, FY24 vs FY25 accounts,
Issue 9 vs Issue 10), or a pair a person said are not versions (`cannot`). A person's "these are
versions" (`must`) links a pair outright.

Families are the connected components (union-find; a cannot-link between two components blocks
their union). Members are ordered oldest → newest by `names.order_key`; the last is the LATEST.
"""
from __future__ import annotations

import functools
import hashlib
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from . import names as N

CONTENT_NAMED = 0.3
CONTENT_RENAMED = 0.8
NEAR_COPY = 0.9
SHARED_CHUNK_DOCS = 12          # a chunk in more documents than this is boilerplate
RENAMED_WORDS = 0.5
SHEET_HEADERS = 0.6
WORKBOOK_WORDS = 0.34


def family_id(members: Iterable[str]) -> str:
    return "fam:" + hashlib.sha256("|".join(sorted(members)).encode()).hexdigest()[:12]


def containment(a: Set[str], b: Set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def overlap(a: Set[str], b: Set[str]) -> float:
    """Shared chunks over the LARGER document's chunks: high only when neither is a small extract
    of the other."""
    if not a or not b:
        return 0.0
    return len(a & b) / max(len(a), len(b))


def _sheets_match(sa, sb) -> bool:
    if not sa or not sb:
        return False
    names_a, heads_a = sa
    names_b, heads_b = sb
    if not names_a or names_a != names_b:
        return False
    if not heads_a and not heads_b:
        return True
    inter = len(heads_a & heads_b)
    union = len(heads_a | heads_b) or 1
    return inter / union >= SHEET_HEADERS


def link(a: Dict[str, Any], b: Dict[str, Any], jaccard: float) -> Optional[str]:
    """The rule linking two documents (see the module docstring), or None."""
    if a.get("shas") and b.get("shas") and set(a["shas"]) & set(b["shas"]):
        return "copy"
    pa, pb = a["parsed"], b["parsed"]
    if pa["periods"] != pb["periods"]:
        return None
    if a.get("marks") is not None and a.get("marks") == b.get("marks") and \
            overlap(a.get("chunks") or set(), b.get("chunks") or set()) >= NEAR_COPY:
        return "near"
    content = max(jaccard, containment(a.get("chunks") or set(), b.get("chunks") or set()))
    if pa["core"] and pa["core"] == pb["core"]:
        if N.specific(pa) and (pa["fmt"] == pb["fmt"] or content >= CONTENT_NAMED):
            return "name"
        if content >= CONTENT_NAMED or _sheets_match(a.get("sheets"), b.get("sheets")):
            return "name"
        return None
    wj = N.word_jaccard(pa, pb)
    # renamed: near-identical content BOTH ways (one is not an extract of the other) and names
    # that differ by at most one word on each side — "Salary letter - <person A>" / "<person B>"
    # differ by a name, and are two letters, not two versions
    both = max(jaccard, overlap(a.get("chunks") or set(), b.get("chunks") or set()))
    wa, wb = set(pa["words"]), set(pb["words"])
    if wj >= RENAMED_WORDS and both >= CONTENT_RENAMED and len(wa - wb) <= 1 and \
            len(wb - wa) <= 1:
        return "renamed"
    if wj >= WORKBOOK_WORDS and _sheets_match(a.get("sheets"), b.get("sheets")):
        return "workbook"
    return None


def _candidates(docs: List[Dict[str, Any]]) -> Iterable[Tuple[int, int]]:
    """Index pairs worth testing: same content hash, same core, sharing a non-generic core word,
    or sharing a chunk few documents have (every rule needs one of those). Keeps detection
    near-linear on large folders."""
    by_key: Dict[Tuple[str, str], List[int]] = {}
    for i, d in enumerate(docs):
        for sha in d.get("shas") or ():
            by_key.setdefault(("sha", sha), []).append(i)
        for c in d.get("chunks") or ():
            by_key.setdefault(("chunk", c), []).append(i)
        p = d["parsed"]
        if p["core"]:
            by_key.setdefault(("core", p["core"]), []).append(i)
        for w in set(p["words"]):
            if w not in N.GENERIC and not w.isdigit() and len(w) > 2:
                by_key.setdefault(("w", w), []).append(i)
    seen: Set[Tuple[int, int]] = set()
    for (kind, _k), idx in sorted(by_key.items()):
        if kind == "w" and len(idx) > 200:
            continue                              # a word in hundreds of names says nothing
        if kind == "chunk" and len(idx) > SHARED_CHUNK_DOCS:
            continue
        for x in range(len(idx)):
            for y in range(x + 1, len(idx)):
                pr = (idx[x], idx[y])
                if pr not in seen:
                    seen.add(pr)
                    yield pr


def detect(docs: List[Dict[str, Any]], jaccard: Callable[[str, str], float],
           cannot: Iterable[Tuple[str, str]] = (), must: Iterable[Tuple[str, str]] = ()
           ) -> Dict[str, Any]:
    """`docs`: [{doc_id, source, shas, chunks (normalised chunk-text hashes), sheets
    ((sheet names), (headers)) | None, date_key (docdates sort_key) | None, seq}].

    Returns {"families": [{family_id, members (oldest → newest), latest, kind, links:
    [[a, b, rule]]}], "of": {doc_id: family_id}, "rank": {doc_id: 0..n-1}}."""
    docs = sorted(docs, key=lambda d: d["doc_id"])
    for d in docs:
        d.setdefault("parsed", N.parse(d.get("source") or d["doc_id"]))
    ids = [d["doc_id"] for d in docs]
    pos = {d: i for i, d in enumerate(ids)}
    no = {tuple(sorted(p)) for p in cannot if p[0] in pos and p[1] in pos}
    parent = list(range(len(docs)))
    members: Dict[int, Set[int]] = {i: {i} for i in range(len(docs))}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def blocked(ra, rb) -> bool:
        if not no:
            return False
        for i in members[ra]:
            for j in members[rb]:
                if tuple(sorted((ids[i], ids[j]))) in no:
                    return True
        return False

    def union(i, j) -> bool:
        ra, rb = find(i), find(j)
        if ra == rb or blocked(ra, rb):
            return False
        lo, hi = min(ra, rb), max(ra, rb)
        parent[hi] = lo
        members[lo] |= members.pop(hi)
        return True

    links: List[Tuple[str, str, str]] = []
    strength = {"must": 0, "copy": 1, "near": 2, "name": 3, "renamed": 4, "workbook": 5}
    found = []
    for a, b in must:
        if a in pos and b in pos and tuple(sorted((a, b))) not in no:
            found.append(("must", pos[a], pos[b]))
    for i, j in _candidates(docs):
        if tuple(sorted((ids[i], ids[j]))) in no:
            continue
        rule = link(docs[i], docs[j], jaccard(ids[i], ids[j]))
        if rule:
            found.append((rule, i, j))
    for rule, i, j in sorted(found, key=lambda x: (strength[x[0]], ids[x[1]], ids[x[2]])):
        if union(i, j):
            links.append((ids[i], ids[j], rule))
    groups: Dict[int, List[int]] = {}
    for i in range(len(docs)):
        groups.setdefault(find(i), []).append(i)
    fams, of, rank = [], {}, {}
    for root, idx in sorted(groups.items()):
        if len(idx) < 2:
            continue
        # a TOTAL order per family (so "latest" never depends on input order). When EVERY member
        # carries an explicit version, the version leads ("v3", undated, is newer than a dated
        # "v2"); in a mixed family the dates lead, so an unversioned, later-dated "UPDATED" export
        # is not ranked below an old "v2"
        all_versioned = all(docs[i]["parsed"].get("version") for i in idx)

        def _key(i):
            ver = tuple(docs[i]["parsed"].get("version") or ()) if all_versioned else ()
            return (ver, N.order_key(docs[i]["parsed"], docs[i].get("date_key"),
                                     docs[i].get("seq", 0)), ids[i])
        mem = sorted(idx, key=_key)
        mids = [ids[i] for i in mem]
        fid = family_id(mids)
        fl = [list(x) for x in links if x[0] in mids]
        rules = {x[2] for x in fl}
        kind = "copies" if rules <= {"copy", "near"} else "versions"
        fams.append({"family_id": fid, "members": mids, "latest": mids[-1], "kind": kind,
                     "links": fl})
        for r, d in enumerate(mids):
            of[d] = fid
            rank[d] = r
    fams.sort(key=lambda f: f["family_id"])
    return {"families": fams, "of": of, "rank": rank}
