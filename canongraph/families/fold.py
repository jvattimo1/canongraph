"""The families in force for the memory's CURRENT documents, folded from the log.

Inputs, all from the log or its projections: each document's source name, its versions' content
hashes, its chunk texts (hashed), its tables' sheets and headers, its authoritative date
(docdates.fold), the MinHash Jaccard the corroboration rules already compute
(autonomy/independence.cached_sources), and the person's `family_override` events (split / join /
undo, in log order). Cached per store on the log signature, like docdates.fold.

`CG_FAMILIES=off` turns families off (no grouping; every hook behaves as before cg36).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from typing import Any, Dict, List, Optional, Set, Tuple

from .. import bgpriority as _bgp
from . import detect as D
from .events import KIND

_LOCK = threading.Lock()
EMPTY = {"families": [], "of": {}, "rank": {}}


def enabled() -> bool:
    return (os.getenv("CG_FAMILIES") or "on").strip().lower() not in ("0", "off", "false", "no")


def _sig(store) -> Tuple[int, int]:
    try:
        fast = getattr(store, "log_signature", None)
        if fast is not None:
            return fast()
        rows = store.query("SELECT COALESCE(MAX(event_id), 0) AS h, COUNT(*) AS n FROM event_log")
        return int(rows[0]["h"]), int(rows[0]["n"])
    except Exception:  # noqa: BLE001
        return (-1, -1)


def override_events(store) -> List[Tuple[int, Dict[str, Any]]]:
    try:
        rows = store.query("SELECT event_id, payload FROM event_log WHERE kind = %s "
                           "ORDER BY event_id", (KIND,))
    except Exception:  # noqa: BLE001
        rows = [{"event_id": e.get("event_id"), "payload": e.get("payload")}
                for e in store.read_events() if e.get("kind") == KIND]
    out = []
    for r in rows:
        p = r["payload"]
        out.append((int(r["event_id"]), json.loads(p) if isinstance(p, str) else p))
    return out


def overrides(events) -> Tuple[Set[Tuple[str, str]], Set[Tuple[str, str]], List[Dict]]:
    """(cannot, must, active) — the pairs in force after undos; the latest word on a pair wins."""
    undone = {p.get("undo_of") for _e, p in events if p.get("op") == "undo"}
    word: Dict[Tuple[str, str], str] = {}
    active = []
    for eid, p in events:
        if p.get("op") not in ("split", "join") or eid in undone:
            continue
        ids = sorted(set(p.get("doc_ids") or []))
        active.append({"event_id": eid, "op": p["op"], "doc_ids": ids, "actor": p.get("actor"),
                       "at": p.get("at")})
        for i in range(len(ids)):
            for j in range(i + 1, len(ids)):
                word[(ids[i], ids[j])] = p["op"]
    cannot = {k for k, v in word.items() if v == "split"}
    must = {k for k, v in word.items() if v == "join"}
    return cannot, must, active


_MARK = re.compile(r"\b[A-Z][\w'’\-]+|\d[\d,.]*\d|\d")   # names and numbers: what tells two look-alikes apart


def _norm_chunk(t: str) -> str:
    return hashlib.sha1(" ".join(re.findall(r"\w+", (t or "").casefold())).encode()).hexdigest()


MEMO_REV = 2        # bump when what a remembered per-document input holds changes (with `_MARK`)
_MIN_CHUNK = 40     # a chunk shorter than this (stripped) is not a fingerprint


def forget_doc(store, doc_id: str) -> None:
    """A redacted or deleted document leaves both per-document memos now (what they remember is
    derived from its text)."""
    DF = _docdates()
    DF.forget_doc(store, doc_id)


def _docdates():
    from ..docdates import fold as DF
    return DF


def _mark_digest(words) -> bytes:
    """The names and numbers of a document as one 16-byte digest. `detect` only asks whether two
    documents have EQUAL mark sets, so the digest stands in for the set (the memo holds 16 bytes
    a document, not every distinct name and number: 2 times the text on number-dense documents)."""
    return hashlib.blake2b("\0".join(sorted(words)).encode("utf-8", "replace"),
                           digest_size=16).digest()


def inputs(store, _memo: bool = True) -> List[Dict[str, Any]]:
    """The per-document inputs `detect` reads."""
    from ..docdates import fold as DF
    # cg218: the documents without their text and the chunks one document at a time. The whole
    # bodies of every document and every chunk were read into lists here (600 MB each on a
    # 1,500-document project) to take a hash of each text and the chunks of those 40 characters
    # or more. Same ids, same order, same hashes.
    lean = hasattr(store, "query")
    try:
        docs = store.query("SELECT doc_id, source FROM document ORDER BY doc_id") if lean else None
    except Exception:  # noqa: BLE001 - a store without the SQL surface
        lean, docs = False, None
    if docs is None:
        docs = list(store.current_documents())
    cur = {d["doc_id"] for d in docs}
    shas: Dict[str, Set[str]] = {d: set() for d in cur}
    try:
        for v in store.document_versions_all():
            if v.get("doc_id") in shas and v.get("content_sha256"):
                shas[v["doc_id"]].add(v["content_sha256"])
    except Exception:  # noqa: BLE001
        pass
    chunks: Dict[str, Set[str]] = {d: set() for d in cur}
    marks: Dict[str, Set[str]] = {d: set() for d in cur}
    # cg150: the regex work per document is remembered against (doc id, version, text hash): a
    # document that did not change since the last compute costs one dictionary lookup, not a
    # re-read of every chunk with `\w+` / casefold / sha1.
    # s6c: kept per document VERSION. The key is the document's text identity (its latest log
    # events, read from an index without the text), so a document already seen costs no read of
    # its text or chunks. Without an identity (a store with no SQL surface, or a log ahead of the
    # projection) the key is the text's hash, which reads it, as before. `_memo=False` is the
    # full compute.
    dm = DF.DocMemo(store, "_families_doc_memo", (MEMO_REV, _MARK.pattern, _MIN_CHUNK)) \
        if (lean and _memo) else None
    if dm is not None:
        memo = dm.rows
    elif _memo and hasattr(store, "__dict__"):
        memo = store.__dict__.setdefault("_families_doc_memo", {})
    else:
        memo = None
    idents = (dm.idents or {}) if dm is not None else {}
    keys = {}
    for d in docs:
        did = d["doc_id"]
        if memo is not None and did in idents:
            keys[did] = (did, "e", idents[did])
        elif lean:
            got = store.query("SELECT text FROM document WHERE doc_id = ?", (did,))
            keys[did] = (did, "h", hash((got[0]["text"] if got else None) or ""))
        else:
            keys[did] = (did, "h", hash(d.get("text") or ""))

    def _put(mk, val):
        if dm is not None:
            dm.put(mk, val, mk[0])
        elif memo is not None:
            memo[mk] = val

    def _chunk_texts(want):
        """(doc id, [texts of 40+ characters]) in the order `document_chunks_all` gives them."""
        if not lean:
            per: Dict[str, List[str]] = {}
            for c in store.document_chunks_all():
                did = c.get("doc_id")
                if did in chunks and len((c.get("text") or "").strip()) >= _MIN_CHUNK:
                    per.setdefault(did, []).append(c.get("text") or "")
            yield from per.items()
            return
        for did in sorted(want):
            rows = store.query("SELECT text FROM document_chunk WHERE doc_id = ? "
                               "ORDER BY document_version_id, chunk_index", (did,))
            yield did, [r["text"] or "" for r in rows if len((r["text"] or "").strip()) >= _MIN_CHUNK]
    try:
        todo = set(cur)
        if memo is not None:
            for did in sorted(cur):
                hit = memo.get(keys[did]) if keys[did][1] == "e" else None
                if hit is not None:
                    chunks[did], marks[did] = set(hit[2]), hit[3]
                    todo.discard(did)
        for did, texts in _chunk_texts(todo):
            mk = keys.get(did)
            hit = memo.get(mk) if memo is not None else None
            if hit is not None and hit[0] == len(texts) and hit[1] == hash(tuple(texts)):
                chunks[did], marks[did] = set(hit[2]), hit[3]
                continue
            words: Set[str] = set()
            for t in texts:
                chunks[did].add(_norm_chunk(t))
                words.update(_MARK.findall(t))
            marks[did] = _mark_digest(words)
            if mk is not None and (texts or mk[1] == "e"):
                _put(mk, (len(texts), hash(tuple(texts)) if mk[1] == "h" else None,
                          frozenset(chunks[did]), marks[did]))
        if memo is not None:               # superseded or removed documents
            if dm is not None:
                dm.prune(lambda k: keys.get(k[0]) == k)
            else:
                for mk in [k for k in memo if keys.get(k[0]) != k]:
                    memo.pop(mk, None)
    except Exception:  # noqa: BLE001
        pass
    for did, mset in list(marks.items()):          # a document with no 40-character chunk
        if isinstance(mset, set):
            marks[did] = _mark_digest(mset)
    sheets: Dict[str, Tuple[frozenset, frozenset]] = {}
    try:
        from ..tabular import service as _ts
        acc: Dict[str, Tuple[set, set]] = {}
        for t in _ts.list_tables(store):
            n, h = acc.setdefault(t.get("doc_id"), (set(), set()))
            if t.get("sheet"):
                n.add(str(t["sheet"]).strip().casefold())
            for c in t.get("columns") or []:
                lab = (c.get("label") or c.get("name")) if isinstance(c, dict) else c
                lab = " ".join(re.findall(r"\w+", str(lab or "").casefold()))
                if lab and not re.fullmatch(r"(?:col(?:umn)?_?\d+|\d+)", lab):
                    h.add(lab)
        sheets = {k: (frozenset(v[0]), frozenset(v[1])) for k, v in acc.items()}
    except Exception:  # noqa: BLE001
        pass
    try:
        dates = DF.dates(store)
    except Exception:  # noqa: BLE001
        dates = {}
    try:
        seqs = {doc: st.get("event_id") or 0 for doc, st in DF.fold_events(DF._events(store)).items()}
    except Exception:  # noqa: BLE001
        seqs = {}
    out = []
    for d in docs:
        did = d["doc_id"]
        out.append({"doc_id": did, "source": d.get("source") or did, "shas": shas.get(did) or set(),
                    "chunks": chunks.get(did) or set(), "marks": marks.get(did),
                    "sheets": sheets.get(did),
                    "date_key": DF.sort_key(dates.get(did)), "seq": int(seqs.get(did) or 0)})
    return out


def _jaccard_fn(store):
    try:
        from ..autonomy.independence import cached_sources
        pj = cached_sources(store).pair_jaccard
    except Exception:  # noqa: BLE001
        pj = {}

    def j(a, b):
        return pj.get((a, b)) if (a, b) in pj else pj.get((b, a), 0.0)
    return j


def compute(store, _uncached: bool = False) -> Dict[str, Any]:
    if not enabled():
        return dict(EMPTY)
    cannot, must, active = overrides(override_events(store))
    got = D.detect(inputs(store, _memo=not _uncached), _jaccard_fn(store), cannot=cannot, must=must)
    got["overrides"] = active
    return got


def families(store) -> Dict[str, Any]:
    """{"families": [...], "of": {doc_id: family_id}, "rank": {doc_id: i}, "overrides": [...]}."""
    sig = _sig(store)
    with _LOCK:
        hit = getattr(store, "_families_cache", None)
        if hit is not None and hit[0] == sig and sig != (-1, -1):
            return hit[1]
    # cg48 - ONE computation at a time. With the log moving (an import), the Library, the health
    # report, the graph snapshot and the conflicts index each missed this cache at once and ran
    # the whole detection side by side (chunks of every document + every table + the log), pinning
    # the interpreter for seconds. The desktop engine serves the previous answer while one refresh
    # runs; everywhere else the others wait for that one result.
    flight = getattr(store, "_families_flight", None)
    if flight is None:
        with _LOCK:
            flight = getattr(store, "_families_flight", None)
            if flight is None:
                flight = store._families_flight = _bgp.Turn()
    if hit is not None and flight.locked() and _stale_ok():
        return hit[1]
    with flight:
        sig = _sig(store)
        with _LOCK:
            hit2 = getattr(store, "_families_cache", None)
            if hit2 is not None and hit2[0] == sig and sig != (-1, -1):
                return hit2[1]
        import time as _t
        _t0 = _t.monotonic()
        try:
            got = compute(store)
        except Exception:  # noqa: BLE001 - families decorate; a failure groups nothing
            import logging
            logging.getLogger(__name__).warning("family detection failed", exc_info=True)
            got = dict(EMPTY)
        try:
            from .. import enginelog
            enginelog.recompute("families", _t.monotonic() - _t0, "log_moved")
        except Exception:  # noqa: BLE001
            pass
        with _LOCK:
            try:
                store._families_cache = (sig, got)
            except Exception:  # noqa: BLE001
                pass
        return got


def _stale_ok() -> bool:
    try:
        from .. import derived
        return derived.stale_reads_ok()
    except Exception:  # noqa: BLE001
        return False


def fresh(store) -> Dict[str, Any]:
    """A families snapshot computed NOW from the whole projection, bypassing and not writing the
    signature cache. For a caller that runs while a projection is being built (the end of a
    batch or a replay): the cache keys on the LOG's signature, which says nothing of how far the
    projection has been built, so a result cached mid-build is stale for everyone after it. The
    stale entries (this one, the autonomy `Sources` it reads, and the document dates both rank
    by — the dates cache reads the projection but keys on the log too) are dropped first and the
    families entry again after, so the next reader recomputes from the finished projection."""
    for attr in ("_families_cache", "_autonomy_sources", "_docdates_cache", "_docdates_sig_memo"):
        try:
            setattr(store, attr, None)
        except Exception:  # noqa: BLE001
            pass
    try:
        got = compute(store)    # no trust of its own: only a writer's bound (docdates.trusted_projection) grants it
    except Exception:  # noqa: BLE001 - families decorate; a failure groups nothing
        import logging
        logging.getLogger(__name__).warning("family detection failed", exc_info=True)
        got = dict(EMPTY)
    try:
        store._families_cache = None
    except Exception:  # noqa: BLE001
        pass
    return got
