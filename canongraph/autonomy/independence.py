"""Corroboration is not independence.

A CIM and a deck repeat the same number from one source; v1 and v2 of a document "agree" with
themselves; a teaser pastes a paragraph out of the management overview. Counting documents counts
all of those as two sources. This module counts INDEPENDENT sources of one claim:

  1. A source is a DOCUMENT (doc_id). Every version of one doc_id is the same source — a re-import
     never corroborates itself.
  2. Two doc_ids whose texts are byte-identical (any version's content hash) are one source — the
     same file saved twice under two names.
  3. Two doc_ids that are NEAR-DUPLICATE DOCUMENTS are one source: MinHash over word 5-shingles,
     estimated Jaccard >= DOC_NEAR_DUP (0.8). Catches "v2 (final).md" next to "v1.md" and an export
     of the same deck with a changed footer.
  4. Two mentions whose CITED CONTEXT is a copy are one source, even across otherwise-different
     documents: word 3-shingle Jaccard of the ±CONTEXT-char window around each span >=
     PASSAGE_COPY (0.5). This is the case (3) cannot see — a deck that pastes ONE paragraph from
     the overview is a different document overall (low document Jaccard) but the claim came from
     one place.

WHY BOTH, MEASURED (scripts/autonomy_eval.py, tests/test_autonomy_independence.py). On a
synthetic set built from the e2e management overview — a byte copy under a new name, a lightly
edited v2, a teaser deck that pastes ONE paragraph into new prose, and a genuine paraphrase — the
deck's whole-document Jaccard against the overview is 0.2, so document-level MinHash alone calls it
INDEPENDENT: exactly the CIM/deck failure. The passage rule catches it. Conversely a SHORT document
with two edits falls below the 0.8 document threshold and only the passage rule catches it. With
both: zero false independence on the three dependent cases, and the paraphrase still counts as a
second source. On the five-document e2e corpus (five genuinely different documents) every pairwise
document Jaccard is 0.0 and none of the 17 claims stated in two or more documents was merged.

WHY MINHASH RATHER THAN EXACT JACCARD. Exact Jaccard is O(pairs x shingles); the signature is 128
integers per document, computed once per content hash and cached, and comparing two is 128 integer
compares. At the ~50-document memories the product targets either is fast; MinHash keeps it fast
when a watched folder brings a few thousand.

EXTRACTOR AGREEMENT IS NOT A SOURCE. GLiNER2 and the local model reading the SAME span agree
because they read the same words; their errors correlate. `extractor_agreement` is reported as a
signal on a finding, never added to its independent-source count.
"""
from __future__ import annotations

import collections
import collections.abc
import functools
import hashlib
import os
import re
import sys
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

DOC_NEAR_DUP = 0.8
# cg159: `pair_jaccard` keeps only the pairs at or above this. Its readers compare it with
# DOC_NEAR_DUP (0.8) here and, in families/detect.py, take max(jaccard, x) against thresholds of
# at least CONTENT_NAMED (0.3): a pair below 0.3 reads exactly as an absent pair (0.0). Holding every
# pair was O(documents^2) - 80,000 entries for 400 documents, 2,000,000 for 2,000 - in a cache
# kept for the process's life.
PAIR_JACCARD_MIN = 0.3
PASSAGE_COPY = 0.5
CONTEXT = 160
NUM_PERM = 128
_DOC_SHINGLE = 5
_PASSAGE_SHINGLE = 3
_PRIME = (1 << 61) - 1
_WORD = re.compile(r"\w+", re.UNICODE)


def _words(text: str) -> List[str]:
    return [w.casefold() for w in _WORD.findall(text or "")]


def shingles(text: str, k: int) -> set:
    w = _words(text)
    if len(w) < k:
        return {" ".join(w)} if w else set()
    return {" ".join(w[i:i + k]) for i in range(len(w) - k + 1)}


_SHINGLE_MEMO: "Dict[Tuple[str, int], frozenset]" = {}
_SHINGLE_MEMO_MAX = 10_000     # ~5 KB each: a bounded ~50 MB


def _shingles_memo(text: str, k: int) -> frozenset:
    """`shingles(text, k)`, memoized (cg31). The same cited contexts are compared again for every
    claim and every finding a review read evaluates — a Needs-you page, a dossier or the activity
    feed re-shingled the same ~300 contexts hundreds of thousands of times (24 s of a 33 s dossier
    on a 5,000-entity memory). A frozenset, so a caller can never change the cached value."""
    key = (text, k)
    got = _SHINGLE_MEMO.get(key)
    if got is None:
        got = frozenset(shingles(text, k))
        if len(_SHINGLE_MEMO) >= _SHINGLE_MEMO_MAX:
            _SHINGLE_MEMO.clear()
        _SHINGLE_MEMO[key] = got
    return got


def jaccard(a: set, b: set) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _perms() -> List[Tuple[int, int]]:
    out = []
    for i in range(NUM_PERM):
        h = hashlib.sha256(f"canongraph-minhash-{i}".encode()).digest()
        a = int.from_bytes(h[:8], "big") % (_PRIME - 1) + 1
        b = int.from_bytes(h[8:16], "big") % _PRIME
        out.append((a, b))
    return out


_PERMS = _perms()


_MINHASH_MEMO: "Dict[str, Tuple[int, ...]]" = {}
_MINHASH_MEMO_MAX = 20_000


def minhash(text: str) -> Tuple[int, ...]:
    """A NUM_PERM-integer signature of the document's word 5-shingles. Deterministic (fixed
    permutations derived from a constant), so the same text always signs the same.

    cg29: memoized by the text's hash — `Sources` is rebuilt whenever a document is added, and
    re-signing every document of a 280-document memory cost ~24 s per extracted document."""
    memo_key = hashlib.sha256((text or "").encode("utf-8")).hexdigest()
    got = _MINHASH_MEMO.get(memo_key)
    if got is not None:
        return got
    got = _minhash(text)
    if len(_MINHASH_MEMO) >= _MINHASH_MEMO_MAX:
        _MINHASH_MEMO.clear()
    _MINHASH_MEMO[memo_key] = got
    return got


def _minhash(text: str) -> Tuple[int, ...]:
    hs = [int.from_bytes(hashlib.blake2b(s.encode("utf-8"), digest_size=8).digest(), "big")
          for s in shingles(text, _DOC_SHINGLE)]
    if not hs:
        return tuple([_PRIME] * NUM_PERM)
    try:
        return _minhash_vector(hs)
    except Exception:  # noqa: BLE001 — numpy is always there in the app; the exact loop is the spec
        return _minhash_reference(hs)


def _minhash_reference(hs: List[int]) -> Tuple[int, ...]:
    return tuple(min((a * h + b) % _PRIME for h in hs) for a, b in _PERMS)


def _minhash_vector(hs: List[int]) -> Tuple[int, ...]:
    """cg31: `_minhash_reference` EXACTLY, in numpy (25 s -> ~1 s for a 300-document memory's
    first signing). (a·h + b) mod p with p = 2^61 − 1 in 64-bit integers: h is reduced mod p
    first (the same residue), a·h is split into 32-bit halves, and 2^61 ≡ 1, 2^64 ≡ 8 (mod p)
    fold every partial product back below 2^61 with no overflow. Pinned against the reference on
    random inputs (tests/test_cg31_interactive.py)."""
    import numpy as np
    P = np.uint64(_PRIME)
    M32 = np.uint64(0xFFFFFFFF)
    M29 = np.uint64((1 << 29) - 1)
    x = np.array([h % _PRIME for h in hs], dtype=np.uint64)
    x_lo, x_hi = x & M32, x >> np.uint64(32)

    def red(v):
        v = (v & P) + (v >> np.uint64(61))
        return np.where(v >= P, v - P, v)

    out = []
    for a, b in _PERMS:
        a_lo, a_hi = np.uint64(a & 0xFFFFFFFF), np.uint64(a >> 32)
        lo = a_lo * x_lo                                   # < 2^64
        mid = a_lo * x_hi + a_hi * x_lo                    # < 2^62
        hi = a_hi * x_hi                                   # < 2^58
        s = (hi << np.uint64(3)) + (mid >> np.uint64(29)) + ((mid & M29) << np.uint64(32)) \
            + (lo & P) + (lo >> np.uint64(61))
        s = red(red(s))
        s = red(s + np.uint64(b))
        out.append(int(s.min()))
    return tuple(out)


def estimated_jaccard(sa: Sequence[int], sb: Sequence[int]) -> float:
    if not sa or not sb:
        return 0.0
    return sum(1 for x, y in zip(sa, sb) if x == y) / len(sa)


class Sources:
    """The documents of one memory, clustered into independent SOURCES.

    Built from `{doc_id: {"text": current text, "shas": {every version's content hash}}}` — the
    shape `from_store` reads. Union-find over the three document-level rules; passage copies are
    judged per claim in `independent_count`."""

    def __init__(self, docs: Dict[str, Dict], sigs: Optional[Dict[str, Tuple[int, ...]]] = None):
        """`sigs` (s6d): the documents' signatures when the caller already has them (known by the
        text's hash, so no text is read to find them). Without it every text is read and signed:
        the full-read build, kept for tests."""
        self.docs = docs
        self._sig = dict(sigs) if sigs is not None else {
            d: minhash(v.get("text") or "") for d, v in docs.items()}
        parent = {d: d for d in docs}

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[max(ra, rb)] = min(ra, rb)      # deterministic representative

        ids = sorted(docs)
        by_sha: Dict[str, str] = {}
        for d in ids:
            for sha in sorted(docs[d].get("shas") or ()):
                if sha in by_sha:
                    union(by_sha[sha], d)
                else:
                    by_sha[sha] = d
        self.pair_jaccard: Dict[Tuple[str, str], float] = _pair_jaccard(ids, self._sig)
        for (a, b), j in self.pair_jaccard.items():
            if j >= DOC_NEAR_DUP:
                union(a, b)
        self.cluster = {d: find(d) for d in ids}
        # cg44: independent_count per set of cited spans (see `independent_count`)
        self._count_memo: Dict[Tuple, Dict] = {}

    @classmethod
    def from_store(cls, store) -> "Sources":
        src = cls(document_texts(store, lazy=True))
        src._family_store = store
        return src

    def _families_of(self) -> Dict[str, str]:
        """{doc_id: family_id} for the store this was built from (cg36), {} without one."""
        st = getattr(self, "_family_store", None)
        if st is None:
            return {}
        try:
            from ..families import fold as _ff
            return _ff.families(st).get("of") or {}
        except Exception:  # noqa: BLE001 - families decorate; corroboration stands without them
            return {}

    def cluster_of(self, doc_id: str) -> str:
        return self.cluster.get(doc_id, doc_id)

    def context(self, doc_id: str, start: Optional[int], end: Optional[int]) -> str:
        doc = self.docs.get(doc_id) or {}
        if start is None or end is None:
            return ""
        a, b = max(0, start - CONTEXT), end + CONTEXT
        sl = getattr(doc, "slice", None)        # cg230: the passage alone, not a whole document
        if sl is not None:
            return sl(a, b)
        text = doc.get("text") or ""
        if not text:
            return ""
        return text[a:min(len(text), b)]

    def independent_count(self, mentions: Iterable[Dict]) -> Dict:
        """How many independent sources state one claim. `mentions` are evidence spans
        `{doc_id, char_start, char_end}` from every finding asserting the claim. Returns
        `{independent, documents, clusters: [[doc_id, ...], ...], copies: [(a, b)]}`.

        cg44 — SCALE. A claim stated across a whole data room (the target's name in 277 of 315
        documents) was judged pair by pair: 38,000 document pairs, each a passage comparison, and
        the SAME claim again for every finding that asserts it (201 times in one sweep) — ~0.6 s a
        time, 100+ s per extracted document from ~300 documents on, growing with the square of the
        memory. Now (same answer, pinned against the pair-by-pair reference on random inputs in
        tests/test_cg44_scale.py):
          * the answer is memoized per (set of cited spans, families of their documents) on this
            `Sources` — which is itself rebuilt whenever the documents change;
          * passage copies are found by a prefix-filtered similarity join (only context pairs
            sharing one of their rarest shingles can reach Jaccard 0.5) instead of comparing
            every pair of documents; and the groups are the connected components of the same
            three relations (same document cluster, same family, a copied passage)."""
        spans = [m for m in mentions if isinstance(m, dict) and m.get("doc_id")]
        try:
            span_key = frozenset((m["doc_id"], m.get("char_start"), m.get("char_end"))
                                 for m in spans)
        except TypeError:
            span_key = None
        docs = sorted({m["doc_id"] for m in spans}) if span_key is not None else None
        fam = self._families_of() if docs is not None and len(docs) > 1 else {}
        key = None
        if span_key is not None:
            key = (span_key, tuple(fam.get(d) for d in docs))
            hit = self._count_memo.get(key)
            if hit is not None:
                return _copy_count(hit)
        got = self._independent_count(spans, fam if docs is not None else None)
        if key is not None:
            if len(self._count_memo) >= _COUNT_MEMO_MAX:
                self._count_memo.clear()
            self._count_memo[key] = _copy_count(got)
        return got

    def _independent_count(self, spans: List[Dict], fam: Optional[Dict]) -> Dict:
        # one representative context per document (the widest span's window)
        per_doc: Dict[str, List[str]] = {}
        for m in spans:
            per_doc.setdefault(m["doc_id"], []).append(
                self.context(m["doc_id"], m.get("char_start"), m.get("char_end")))
        docs = sorted(per_doc)
        if fam is None:
            fam = self._families_of() if len(docs) > 1 else {}
        parent = {d: d for d in docs}

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[max(ra, rb)] = min(ra, rb)

        # cg36: two members of one document FAMILY (versions, copies, repeated exports —
        # canongraph/families) are one source, whatever their overlap; so are two documents of
        # one cluster (same bytes, near-duplicate text)
        first_of: Dict[Tuple, str] = {}
        for d in docs:
            for k in (("c", self.cluster_of(d)), ("f", fam.get(d))):
                if k[1] is None:
                    continue
                if k in first_of:
                    union(first_of[k], d)
                else:
                    first_of[k] = d
        copies = []
        for a, b in sorted(_copied_pairs(per_doc)):
            if self.cluster_of(a) == self.cluster_of(b) or (
                    fam.get(a) is not None and fam.get(a) == fam.get(b)):
                continue
            union(a, b)
            copies.append((a, b))
        groups: Dict[str, List[str]] = {}
        for d in docs:
            groups.setdefault(find(d), []).append(d)
        return {"independent": len(groups), "documents": len(docs),
                "clusters": sorted(groups.values()), "copies": copies}


_COUNT_MEMO_MAX = 50_000


def _copy_count(got: Dict) -> Dict:
    """A caller may add keys to (features adds `extractors`) or change the lists of a result: the
    memo hands out copies."""
    out = dict(got)
    out["clusters"] = [list(g) for g in got["clusters"]]
    out["copies"] = list(got["copies"])
    return out


def _pair_jaccard(ids: List[str], sig: Dict[str, Tuple[int, ...]]) -> Dict[Tuple[str, str], float]:
    """`{(a, b): estimated_jaccard(sig[a], sig[b])}` for every pair a < b of `ids` (sorted) whose
    value is at least PAIR_JACCARD_MIN (cg159; an absent pair reads as 0.0) —
    cg44: the matching-position count in numpy, one row against the rest (a 1,000-document
    memory is 500,000 pairs). The same float: matches / 128, as `estimated_jaccard`."""
    out: Dict[Tuple[str, str], float] = {}
    n = len(ids)
    if n < 2:
        return out
    try:
        import numpy as np
        lens = {len(sig[d]) for d in ids}
        if lens != {NUM_PERM}:
            raise ValueError("signature length")
        m = np.array([sig[d] for d in ids], dtype=np.uint64)
    except Exception:  # noqa: BLE001 — the reference loop is the spec
        for i, a in enumerate(ids):
            for b in ids[i + 1:]:
                j = estimated_jaccard(sig[a], sig[b])
                if j >= PAIR_JACCARD_MIN:
                    out[(a, b)] = j
        return out
    floor = PAIR_JACCARD_MIN * NUM_PERM
    for i in range(n - 1):
        eq = (m[i + 1:] == m[i]).sum(axis=1)
        a = ids[i]
        for k in np.nonzero(eq >= floor)[0].tolist():
            out[(a, ids[i + 1 + k])] = int(eq[k]) / NUM_PERM
    return out


def _copied_pairs(per_doc: Dict[str, List[str]]) -> set:
    """Every pair of documents `(a, b)`, a < b, with `passage_copied(per_doc[a], per_doc[b])` —
    a cited context of one whose word 3-shingles have Jaccard >= PASSAGE_COPY (0.5) with one of
    the other's (both at least 4 shingles).

    cg44: a prefix-filtered similarity join, EXACT. Jaccard(x, y) >= 1/2 needs
    |x ∩ y| >= max(|x|, |y|) / 2, so under any fixed order of shingles the first
    floor(|x|/2) + 1 shingles of x and the first floor(|y|/2) + 1 of y share one (the
    standard prefix-filter bound). Ordering the rarest shingles first keeps the claim's own
    words — in every context — out of the prefixes, so only contexts that could be copies are
    compared, and each candidate is verified with the same `jaccard`."""
    sets: List[Tuple[str, frozenset]] = []
    for d in sorted(per_doc):
        seen = set()
        for ctx in per_doc[d]:
            s = _shingles_memo(ctx, _PASSAGE_SHINGLE)
            if len(s) < 4 or s in seen:
                continue                    # too short to call anything a copy
            seen.add(s)
            sets.append((d, s))
    if len({d for d, _ in sets}) < 2:
        return set()
    freq: Dict[str, int] = {}
    for _, s in sets:
        for t in s:
            freq[t] = freq.get(t, 0) + 1
    index: Dict[str, List[int]] = {}
    out: set = set()
    for k, (d, s) in enumerate(sets):
        prefix = sorted(s, key=lambda t: (freq[t], t))[:len(s) // 2 + 1]
        tried = set()
        for t in prefix:
            bucket = index.setdefault(t, [])
            for o in bucket:
                if o in tried:
                    continue
                tried.add(o)
                od, os_ = sets[o]
                if od == d:
                    continue
                pair = (od, d) if od < d else (d, od)
                if pair in out:
                    continue
                if jaccard(s, os_) >= PASSAGE_COPY:
                    out.add(pair)
            bucket.append(k)
    return out


def passage_copied(ctx_a: Sequence[str], ctx_b: Sequence[str]) -> bool:
    """Is any cited context in one document a copy of one in the other? Memoized per pair of
    context lists (cg31) — the same two documents' contexts are compared for every claim they
    share, on every sweep."""
    try:
        return _passage_copied_memo(tuple(ctx_a), tuple(ctx_b))
    except TypeError:
        return _passage_copied(ctx_a, ctx_b)


@functools.lru_cache(maxsize=32_768)
def _passage_copied_memo(ctx_a: tuple, ctx_b: tuple) -> bool:
    return _passage_copied(ctx_a, ctx_b)


def _passage_copied(ctx_a: Sequence[str], ctx_b: Sequence[str]) -> bool:
    for a in ctx_a:
        sa = _shingles_memo(a, _PASSAGE_SHINGLE)
        if len(sa) < 4:
            continue                    # too short to call anything a copy
        for b in ctx_b:
            sb = _shingles_memo(b, _PASSAGE_SHINGLE)
            if len(sb) >= 4 and jaccard(sa, sb) >= PASSAGE_COPY:
                return True
    return False


def _text_cache_bytes() -> int:
    try:
        return max(1, int(float(os.environ.get("CG_SOURCE_TEXT_CACHE_MB") or 64) * 1048576))
    except ValueError:
        return 64 * 1048576


class _TextLoader:
    """cg218: the current text of a document, read from the store when asked and kept in a
    bounded cache. `Sources` used to hold the text of EVERY document for as long as the store
    lived (600 MB on a 1,500-document project, for the sake of slicing a few hundred characters
    around a cited span). The answers are the same: the text is the document's current text.

    cg230: the bound is BYTES (`CG_SOURCE_TEXT_CACHE_MB`, default 64 MB, counted as Python holds
    the string), not 12 documents: with 12 the passage around a quote re-read a whole document
    for each cited span outside them (140x slower than the in-memory slice; seconds on a sweep
    of 1,500 documents). A document bigger than a quarter of the cache is never kept: its slice
    is read in SQL (`substr` counts characters, as Python's offsets do) and nothing else of it."""

    def __init__(self, store, cap_bytes: Optional[int] = None):
        import collections as _c
        import threading as _t
        self._store = store
        self._cap = int(cap_bytes) if cap_bytes is not None else _text_cache_bytes()
        self._lru: "_c.OrderedDict[str, str]" = _c.OrderedDict()
        self._held = 0
        self._lock = _t.Lock()

    def held_bytes(self) -> int:
        return self._held

    def forget(self, doc_id: str) -> None:
        """cg233: drop a document's kept text now (its redaction), not when it is evicted."""
        with self._lock:
            old = self._lru.pop(doc_id, None)
            if old is not None:
                self._held -= sys.getsizeof(old)

    def _read(self, doc_id: str) -> str:
        try:
            rows = self._store.query("SELECT text FROM document WHERE doc_id = ?", (doc_id,))
        except Exception:  # noqa: BLE001 - a store without the SQL surface
            rows = [d for d in self._store.current_documents() if d.get("doc_id") == doc_id]
        return (rows[0].get("text") if rows else None) or ""

    def text(self, doc_id: str) -> str:
        with self._lock:
            got = self._lru.get(doc_id)
            if got is not None:
                self._lru.move_to_end(doc_id)
                return got
        text = self._read(doc_id)
        size = sys.getsizeof(text)
        if size > self._cap // 4:
            return text                       # too big to keep: the caller has it for now
        with self._lock:
            old = self._lru.pop(doc_id, None)
            if old is not None:
                self._held -= sys.getsizeof(old)
            self._lru[doc_id] = text
            self._held += size
            while self._held > self._cap and len(self._lru) > 1:
                _k, ev = self._lru.popitem(last=False)
                self._held -= sys.getsizeof(ev)
        return text

    def slice(self, doc_id: str, start: int, end: int) -> str:
        """`text(doc_id)[start:end]` for 0 <= start <= end; a document too big to keep is sliced
        in SQL, so only the passage leaves the database."""
        with self._lock:
            got = self._lru.get(doc_id)
            if got is not None:
                self._lru.move_to_end(doc_id)
                return got[start:end]
        try:
            rows = self._store.query(
                "SELECT length(text) AS n, instr(text, char(0)) AS z FROM document "
                "WHERE doc_id = ?", (doc_id,))
            if rows and rows[0]["n"] is not None and rows[0]["n"] > self._cap // 4 \
                    and not rows[0]["z"]:
                r = self._store.query(
                    "SELECT substr(text, ?, ?) AS s FROM document WHERE doc_id = ?",
                    (start + 1, max(0, end - start), doc_id))
                return (r[0]["s"] if r else None) or ""
        except Exception:  # noqa: BLE001 - the whole text below is always right
            pass
        return self.text(doc_id)[start:end]


class _LazyDoc(collections.abc.Mapping):
    """`{"text", "shas", "source"}` of one document, the text read on demand (`_TextLoader`)."""
    __slots__ = ("_id", "_loader", "_rest")

    def __init__(self, doc_id: str, loader: _TextLoader, shas: set, source: Any):
        self._id, self._loader = doc_id, loader
        self._rest = {"shas": shas, "source": source}

    def __getitem__(self, key):
        if key == "text":
            return self._loader.text(self._id)
        return self._rest[key]

    def slice(self, start: int, end: int) -> str:
        """`self["text"][start:end]` (0 <= start), without keeping a big document's text."""
        return self._loader.slice(self._id, start, end)

    def __iter__(self):
        yield "text"
        yield from self._rest

    def __len__(self):
        return 1 + len(self._rest)


def document_texts(store, lazy: bool = False, _fill_shas: bool = True) -> Dict[str, Dict]:
    """`{doc_id: {"text": current text, "shas": {every version's content_sha256}}}` for every
    document the memory holds. `lazy` (cg218): the text of each is read when asked (`_LazyDoc`),
    not held; the documents' ids, sources and hashes are the same."""
    out: Dict[str, Dict] = {}
    loader = _TextLoader(store) if lazy else None
    try:
        if lazy:
            for d in store.query("SELECT doc_id, source FROM document ORDER BY doc_id"):
                out[d["doc_id"]] = _LazyDoc(d["doc_id"], loader, set(), d.get("source"))
        else:
            for d in store.current_documents():
                out[d["doc_id"]] = {"text": d.get("text") or "", "shas": set(),
                                    "source": d.get("source")}
    except Exception:  # noqa: BLE001
        if lazy:
            return document_texts(store, lazy=False)
        return out
    try:
        for v in store.document_versions_all():
            if v.get("doc_id") in out and v.get("content_sha256"):
                out[v["doc_id"]]["shas"].add(v["content_sha256"])
    except Exception:  # noqa: BLE001 - a backend without versions still clusters by MinHash
        pass
    if _fill_shas:      # s6d: `_sources_now` fills these from its remembered hashes instead
        for d, v in out.items():
            if not v["shas"]:
                v["shas"].add(hashlib.sha256((v["text"] or "").encode("utf-8")).hexdigest())
    return out


_CACHE_ATTR = "_autonomy_sources"


_SHA_ATTR = "_autonomy_sha_memo"


def forget_text(store, doc_id: str, shas: Iterable[str] = ()) -> None:
    """cg233: a forgotten document's text leaves the quote check's cache at once (the store's
    cached `Sources`, and that `Sources` itself for whoever still holds it), and the cached
    `Sources` is dropped so the next one is built without the document.

    s6d: and what was derived from its text goes too: its remembered text hashes and, in this
    process and in `derived/minhash.json`, the signatures under them. `shas` are the hashes of
    the document's versions the caller read before they were deleted; the others are found in
    what this process remembers (the hash memo, the cached `Sources`)."""
    hit = getattr(store, _CACHE_ATTR, None)
    try:
        setattr(store, _CACHE_ATTR, None)
    except Exception:  # noqa: BLE001
        pass
    gone = {s for s in shas if s}
    d = getattr(store, "__dict__", None)
    memo = d.get(_SHA_ATTR) if d is not None else None
    if isinstance(memo, dict):
        # s6d review F2: under the memo lock, over a copy (a reader thread may be adding)
        from ..docdates import fold as _dfl
        with _dfl._MEMO_LOCK:
            for k in [k for k in list(memo) if k[0] == doc_id]:
                got = memo.pop(k, None)
                if got:
                    gone.add(got)
    if hit and len(hit) > 1:
        gone.update((getattr(hit[1], "_shas", None) or {}).get(doc_id) or ())
        try:
            gone.update(hit[1].docs[doc_id]["shas"])
        except Exception:  # noqa: BLE001
            pass
    if gone:
        for s in gone:
            _MINHASH_MEMO.pop(s, None)
        try:
            _drop_signatures(store, gone)
        except Exception:  # noqa: BLE001 - the loaders below still forget the text
            pass
    if not hit or len(hit) < 2:
        return
    seen = set()
    for d in (getattr(hit[1], "docs", None) or {}).values():
        ldr = getattr(d, "_loader", None)
        if ldr is not None and id(ldr) not in seen:
            seen.add(id(ldr))
            ldr.forget(doc_id)


def cached_sources(store) -> Sources:
    """`Sources` for the store, rebuilt only when the set of (doc_id, current hash) changes.

    cg31: the documents only change through the log, so while the log signature has not moved
    the cached `Sources` is returned without reading every document's text again (a review page
    asked 77 times, 0.6 s of text reads); and the documents' MinHash signatures persist beside the
    memory (`derived/minhash.json`, keyed by the text's hash), so a fresh process does not
    re-sign 300 documents (25 s) before its first dossier or review page."""
    sig = None
    fast = getattr(store, "log_signature", None)
    if fast is not None:
        try:
            sig = fast()
        except Exception:  # noqa: BLE001
            sig = None
    hit = getattr(store, _CACHE_ATTR, None)
    if hit is not None and sig is not None and len(hit) > 2 and hit[2] == sig:
        return hit[1]
    if sig is None:
        return _sources_now(store, None)
    # cg156: one rebuild at a time (it reads every document's text); callers that missed together
    # share it
    from .. import lastgood
    return lastgood.flight(store, "sources", lambda: _sources_now(store, store.log_signature()))


def _sources_now(store, sig) -> Sources:
    hit = getattr(store, _CACHE_ATTR, None)
    if hit is not None and sig is not None and len(hit) > 2 and hit[2] == sig:
        return hit[1]
    texts = document_texts(store, lazy=True, _fill_shas=False)
    book = _ShaBook(store)
    for d, v in texts.items():
        if not v["shas"]:           # no stored version: its text's hash (s6d: remembered, not re-read)
            v["shas"].add(book.sha(d, v))
    key = tuple(sorted((d, tuple(sorted(v["shas"]))) for d, v in texts.items()))
    if hit is not None and hit[0] == key:
        try:
            setattr(store, _CACHE_ATTR, (key, hit[1], sig))
        except Exception:  # noqa: BLE001
            pass
        return hit[1]
    _load_signatures(store)
    before = set(_MINHASH_MEMO)
    # s6d: a document whose text hash is remembered and whose signature is known is not read
    sigs = {d: book.sig(d, v) for d, v in texts.items()}
    src = Sources(texts, sigs=sigs)
    src._family_store = store
    src._shas = {d: {book.sha(d, v)} for d, v in texts.items()}
    book.prune(texts)
    if hit is not None:
        # a document the last `Sources` had and this one has not (another engine redacted or
        # deleted it): nothing derived from its text stays here, unless a remaining one has it
        keep = {s for ss in src._shas.values() for s in ss}
        for d, ss in (getattr(hit[1], "_shas", None) or {}).items():
            if d not in texts:
                for s in ss - keep:
                    _MINHASH_MEMO.pop(s, None)
    if set(_MINHASH_MEMO) != before:      # s6d review F4: a drop plus an add is a change too
        _save_signatures(store, [book.sha(d, v) for d, v in texts.items()])
    try:
        setattr(store, _CACHE_ATTR, (key, src, sig))
    except Exception:  # noqa: BLE001
        pass
    return src


def _sig_path(store):
    from .. import derived
    return derived._path(store, "minhash")


def _load_signatures(store) -> None:
    """Merge the memory's persisted MinHash signatures into the in-process memo (read once per
    file version). Data, not code: lists of integers keyed by a text's sha256."""
    import json
    import os
    path = _sig_path(store)
    if not path:
        return
    try:
        mtime = os.stat(path).st_mtime_ns
    except OSError:
        return
    if _SIG_FILE.get(path) == mtime:
        return
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        for k, v in (data.get("sigs") or {}).items():
            if isinstance(k, str) and isinstance(v, list) and len(v) == NUM_PERM and \
                    all(isinstance(x, int) for x in v):
                _MINHASH_MEMO.setdefault(k, tuple(v))
    except (OSError, ValueError, AttributeError):
        return
    _SIG_FILE[path] = mtime


class _ShaBook:
    """s6d: the sha256 of each current document's text, without reading the text when the store
    already says which text it is. Remembered per (doc_id, text identity), the s6c rule
    (`docdates.fold.DocMemo` / `text_identities`: the document's latest log events, trusted only
    up to the writer's bound or the projection watermark; a store with no identity, or a document
    past the bound, has its text read and hashed, once, and nothing remembered). The memo holds a
    64-character hash per document, never text."""

    def __init__(self, store):
        self.dm = None
        self.local: Dict[str, str] = {}
        try:
            from ..docdates import fold as _df
            dm = _df.DocMemo(store, _SHA_ATTR, (_df.MEMO_REV,))
            if dm.rows is not None:
                self.dm = dm
        except Exception:  # noqa: BLE001 - never worse than reading
            self.dm = None

    def sha(self, doc_id: str, doc) -> str:
        got = self.local.get(doc_id)
        if got is not None:
            return got
        ident = (self.dm.idents or {}).get(doc_id) if self.dm is not None else None
        key = (doc_id, ident) if ident else None
        got = self.dm.rows.get(key) if key is not None else None
        if got is None:
            got = hashlib.sha256((doc.get("text") or "").encode("utf-8")).hexdigest()
            if key is not None:
                self.dm.put(key, got, doc_id)
        self.local[doc_id] = got
        return got

    def sig(self, doc_id: str, doc) -> Tuple[int, ...]:
        got = _MINHASH_MEMO.get(self.sha(doc_id, doc))
        return got if got is not None else minhash(doc.get("text") or "")

    def prune(self, texts) -> None:
        """Drop what a removed document or a superseded version left (keep an untrusted
        document's older entry: it has not been replaced by a trusted one yet)."""
        if self.dm is None:
            return
        ids = self.dm.idents or {}
        self.dm.prune(lambda k: k[0] in texts and (k[0] not in ids or ids[k[0]] == k[1]))


def _write_signatures(path: str, out: Dict[str, Any]) -> None:
    import json
    import os
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        from ..private_fs import unique_tmp as _utmp
        tmp = _utmp(path)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"v": 1, "sigs": out}, fh, separators=(",", ":"))
        os.replace(tmp, path)
        _SIG_FILE[path] = os.stat(path).st_mtime_ns
    except OSError:
        pass


def _save_signatures(store, shas: Iterable[str]) -> None:
    """Persist the signatures of the memory's CURRENT documents (atomic replace); `shas` are
    their texts' hashes."""
    path = _sig_path(store)
    if not path:
        return
    out = {}
    for k in shas:
        got = _MINHASH_MEMO.get(k)
        if got is not None:
            out[k] = list(got)
    _write_signatures(path, out)


def _drop_signatures(store, shas) -> None:
    """s6d: take the signatures under `shas` out of the persisted file (a redaction); a file that
    cannot be read is removed (it is a cache). The other entries stay."""
    import json
    import os
    path = _sig_path(store)
    if not path or not os.path.exists(path):
        return
    try:
        with open(path, encoding="utf-8") as fh:
            sigs = (json.load(fh).get("sigs") or {})
        if not isinstance(sigs, dict):
            raise ValueError("sigs")
    except (OSError, ValueError, AttributeError):
        try:
            os.remove(path)
        except OSError:
            pass
        _SIG_FILE.pop(path, None)
        return
    kept = {k: v for k, v in sigs.items() if k not in shas}
    if len(kept) != len(sigs):
        _write_signatures(path, kept)


_SIG_FILE: Dict[str, int] = {}
