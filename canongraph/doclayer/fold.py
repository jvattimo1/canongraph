"""The document layer, folded from what the memory already holds (see the package docstring).

    layer(store) -> {"nodes": {doc_id: node}, "edges": [edge], "series": [...], "stats": {...}}

node   {doc_id, source, name, type, type_label, type_basis,
        as_of: {display, day, month, precision, basis, from_month, to_month} | None,
        period: {label, start, end, from, to, kind, basis} | None,
        family_id, family_kind, version_rank (0 = oldest), version_count, latest,
        supersedes: [older doc_id], superseded_by: doc_id | None,
        series_id, series_rank, series_count, series_latest,
        pages, sheets, cites: {observations, records, subjects}}
edge   {kind: "supersedes", from: newer, to: older, family_id}
       {kind: "covers", from: doc_id, to: entity_id, basis: link|title|subject|figures|dominant,
        passages: n}

INPUTS (all derived, none new): docdates (as-of, the fiscal-year start), doctypes (type), families
(grouping, version order), the `mention` table (what a document is about), the `observation` and
`table_record` tables (what it cites), `document_version.page_count`, `table_sheets`.

INCREMENTAL. The layer is cached per store with the state it was built from (per document: the
inputs its node was built on, its cover candidates, its parsed name). A change rebuilds only the
documents whose inputs changed: the dirty set is read from the events appended since the last build
(document / version / date / family / type / observation / table kinds name their documents), from
the rows added to `mention` / `observation` / `table_record` since (a rowid watermark), and from
comparing each document's dates / type / family against the state (so a neighbour's new version
reaches the whole family). A merge, alias, retraction or subject confirmation re-reads covers for
every document; a log rewrite (a redaction) or a fiscal-year change rebuilds everything. The
result is the same as a full build (a test compares them), so replay == incremental by
construction.

REQUEST PATH. `layer(store)` is for callers that need the current layer (the register, a dossier,
the graph view): it builds under a per-store single-flight lock, so concurrent callers wait for ONE
computation. `cached(store)` is for search: it returns the cached layer, stale or not, and asks for
a background refresh; it never builds in the caller (a cold cache waits a bounded time for the
background build, then goes without the layer). `WORK` counts what was done, for tests.
"""
from __future__ import annotations

import collections
import hashlib
import json
import logging
import os
import re
import threading
from typing import Any, Dict, List, Optional, Set, Tuple

from .. import bgpriority as _bgp
from . import period as PER

log = logging.getLogger(__name__)
_LOCK = threading.Lock()
WORK: "collections.Counter" = collections.Counter()   # runs, full, docs_built, docs_read, covers_docs

# the entity types a document can COVER besides the memory's subject (matched against the types the
# memory has; a topology that names its business units or products differently simply has none)
COVER_TYPES = frozenset({"product", "business_unit", "segment", "division", "service",
                         "product_line", "brand", "subsidiary", "platform", "solution",
                         "offering"})
TITLE_CHARS = 400          # the opening of a document that counts as its title region
DOMINANT_PASSAGES = 3      # a dominant topic is named in at least this many passages ...
DOMINANT_SHARE = 0.4       # ... and in at least this share of the document's passages
FIGURE_SHARE = 0.5         # a table subject carries at least this share of the document's figures
COVERS_MAX = 6             # covers edges kept per document
SPREAD_MAX = 0.12          # a non-subject entity "covering" more than this share of the documents
SPREAD_MIN_DOCS = 5        # (and at least this many: an absolute floor, so a small memory is covered too) is a generic word, not a topic: dropped
_BASIS_ORDER = {"link": 0, "title": 1, "subject": 1, "figures": 2, "dominant": 3}
EMPTY = {"nodes": {}, "edges": [], "series": [], "stats": {}}


def enabled() -> bool:
    return (os.getenv("CG_DOCLAYER") or "on").strip().lower() not in ("0", "off", "false", "no")


_MARKED = ("mention", "observation", "table_record")


def _marks(store) -> Tuple[int, ...]:
    """The highest rowid of the projections the log signature does not see mid-batch (O(1) each)."""
    out = []
    for t in _MARKED:
        try:
            out.append(int(store.query(f"SELECT COALESCE(MAX(rowid), 0) AS n FROM {t}")[0]["n"]))
        except Exception:  # noqa: BLE001 - a store (or an older memory) without the table
            out.append(-1)
    return tuple(out)


def _sig(store) -> Tuple:
    try:
        fast = getattr(store, "log_signature", None)
        base = tuple(fast()) if fast is not None else (-1,)
    except Exception:  # noqa: BLE001
        return (-1,)
    return base + _marks(store)


def _rows(store, sql: str, params: tuple = ()) -> List[Dict[str, Any]]:
    try:
        return store.query(sql, params)
    except Exception:  # noqa: BLE001 - the projection is not there (yet)
        return []


def _month_text(ordinal: int) -> str:
    from ..docdates import parse as DP
    y, m = DP.ym(int(ordinal))
    return f"{y:04d}-{m:02d}"


def _as_of(date: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not date or date.get("to_month") is None:
        return None
    return {"display": date.get("display") or date.get("label"), "day": date.get("day"),
            "month": _month_text(date["to_month"]), "precision": date.get("precision"),
            "basis": date.get("basis"), "from_month": int(date["from_month"]),
            "to_month": int(date["to_month"])}




def _batches(ids: List[str], n: int = 400):
    for i in range(0, len(ids), n):
        yield ids[i:i + n]


# ── series: one kind of document issued again for a new period ──────────────────────────────

_ISSUE = re.compile(r"issue (\d+)")


def _series_key(node: Dict[str, Any], labels: Tuple[str, ...], date_key: Optional[Tuple],
                doc_id: str) -> Tuple:
    """Oldest first: the issue number the name states, else the end of the period covered, else the
    as-of date (documents issued together carry one date, so it cannot order them alone)."""
    issue = max((int(m[1]) for lab in labels for m in [_ISSUE.match(lab)] if m), default=-1)
    p = node.get("period")
    end = int(p["end"]) if p else (date_key[0] if date_key else -1)
    return (issue, end, date_key or (-1, -1, ""), doc_id)


def _parse_name(source: Optional[str], doc_id: str) -> Optional[Dict[str, Any]]:
    """The name's core / format / period labels when it can belong to a series, else None."""
    from ..families import names as N
    p = N.parse(source or doc_id)
    if not p["core"] or not p["periods"] or not N.specific(p):
        return None
    return {"core": p["core"], "fmt": p["fmt"], "periods": tuple(p["periods"])}


def _series(nodes: Dict[str, Dict[str, Any]], fam: Dict[str, Any],
            date_keys: Dict[str, Optional[Tuple]],
            parsed: Dict[str, Optional[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Board packs by quarter, accounts by year, release notes by issue: documents whose core
    title matches but whose PERIOD labels differ (families never group these). Ordered by the
    document's as-of date. A non-latest family member shares its family's place in the series
    (and is never its latest)."""
    by_fam = {f["family_id"]: f for f in fam.get("families") or []}
    reps: Dict[Tuple[str, str], List[str]] = collections.defaultdict(list)
    periods: Dict[str, Tuple] = {}
    for d, n in nodes.items():
        f = by_fam.get(n.get("family_id") or "")
        if f is not None and f["latest"] != d:
            continue                                   # a stand-in: its family's latest speaks
        p = parsed.get(d)
        if not p:
            continue
        reps[(p["core"], p["fmt"])].append(d)
        periods[d] = p["periods"]
    out = []
    for (core, fmt), ds in sorted(reps.items()):
        if len({periods[d] for d in ds}) < 2:
            continue
        ds = sorted(ds, key=lambda d: _series_key(nodes[d], periods[d], date_keys.get(d), d))
        sid = "ser:" + hashlib.sha256(f"{core}|{fmt}".encode()).hexdigest()[:12]
        out.append({"series_id": sid, "core": core, "members": ds, "latest": ds[-1]})
        for i, d in enumerate(ds):
            nodes[d].update(series_id=sid, series_rank=i, series_count=len(ds),
                            series_latest=(i == len(ds) - 1))
            f = by_fam.get(nodes[d].get("family_id") or "")
            if f is not None:
                for m in f["members"]:
                    if m != d and m in nodes:
                        nodes[m].update(series_id=sid, series_rank=i, series_count=len(ds),
                                        series_latest=False)
    return out


# ── covers: what a document is about ────────────────────────────────────────────────────────

def _subject(store) -> Optional[Dict[str, Any]]:
    """The confirmed subject {id, forms} or None (no confirmation: nothing is guessed)."""
    try:
        from .. import subject_links as SL
        conf = SL.confirmation(store)
        if not conf:
            return None
        sid = store.find_endpoint_id(conf.get("entity_type") or "organization", conf["subject"])
        if not sid:
            return None
        forms = list(dict.fromkeys([conf["subject"], *(conf.get("forms") or [])]))
        return {"id": sid, "forms": forms}
    except Exception:  # noqa: BLE001
        log.debug("doclayer: no subject", exc_info=True)
        return None


Found = Dict[str, Dict[str, Dict[str, Any]]]       # doc -> entity -> {basis, passages}


def _cover_found(store, docs: List[str], leads: Dict[str, Tuple[str, str]],
                 subj: Optional[Dict[str, Any]]) -> Found:
    """The cover candidates of `docs` (every one of them), before the memory-wide generic filter."""
    found: Found = {}
    if not docs:
        return found
    types = {r["entity_type"] for r in _rows(store, "SELECT DISTINCT entity_type FROM entity")}
    want = sorted(t for t in types if t in COVER_TYPES)

    def note(doc, ent, basis, n=0):
        slot = found.setdefault(doc, {})
        cur = slot.get(ent)
        if cur is None or _BASIS_ORDER[basis] < _BASIS_ORDER[cur["basis"]]:
            slot[ent] = {"basis": basis, "passages": max(n, (cur or {}).get("passages", 0))}
        elif n > cur["passages"]:
            cur["passages"] = n

    cond = []
    params: List[Any] = []
    if want:
        cond.append("e.entity_type IN (%s)" % ",".join("%s" for _ in want))
        params += want
    if subj:
        cond.append("e.entity_id = %s")
        params.append(subj["id"])
    if cond:
        ent_cond = " OR ".join(cond)
        for part in _batches(docs):
            marks = ",".join("%s" for _ in part)
            chunks = collections.Counter()
            for r in _rows(store,
                           "SELECT c.doc_id AS doc_id, COUNT(*) AS n FROM document_chunk c "
                           f"WHERE c.doc_id IN ({marks}) AND c.document_version_id = (SELECT "
                           "v.document_version_id FROM document_version v WHERE v.doc_id = c.doc_id "
                           "ORDER BY v.ordinal DESC LIMIT 1) GROUP BY c.doc_id", tuple(part)):
                chunks[r["doc_id"]] = int(r["n"])
            rows = _rows(
                store,
                "SELECT m.doc_id AS doc_id, m.entity_id AS entity_id, "
                "COUNT(DISTINCT m.chunk_id) AS n, "
                "MAX(CASE WHEN m.source = 'link' THEN 1 ELSE 0 END) AS linked, "
                "MAX(CASE WHEN c.chunk_index = 0 AND COALESCE(m.char_start, 0) < %s THEN 1 ELSE 0 "
                "END) AS title FROM mention m JOIN entity e ON e.entity_id = m.entity_id "
                "LEFT JOIN document_chunk c ON c.chunk_id = m.chunk_id "
                f"WHERE m.doc_id IN ({marks}) AND ({ent_cond}) GROUP BY m.doc_id, m.entity_id",
                (TITLE_CHARS, *part, *params))
            for r in rows:
                n, total = int(r["n"]), chunks.get(r["doc_id"], 0)
                if r["linked"]:
                    note(r["doc_id"], r["entity_id"], "link", n)
                elif r["title"]:
                    note(r["doc_id"], r["entity_id"], "title", n)
                elif n >= DOMINANT_PASSAGES and total and n / total >= DOMINANT_SHARE:
                    note(r["doc_id"], r["entity_id"], "dominant", n)
            # a table's subjects: the entities that carry most of its figures
            fig = _rows(
                store,
                "SELECT o.doc_id AS doc_id, o.subject_id AS entity_id, COUNT(*) AS n FROM "
                "observation o JOIN entity e ON e.entity_id = o.subject_id "
                f"WHERE o.doc_id IN ({marks}) AND o.superseded_by IS NULL AND ({ent_cond}) "
                "GROUP BY o.doc_id, o.subject_id", (*part, *params))
            if fig:
                tot = {r["doc_id"]: int(r["n"]) for r in _rows(
                    store, "SELECT doc_id, COUNT(*) AS n FROM observation WHERE superseded_by IS "
                           f"NULL AND doc_id IN ({marks}) GROUP BY doc_id", tuple(part))}
                for r in fig:
                    n = int(r["n"])
                    if n >= 2 and n / max(tot.get(r["doc_id"], n), 1) >= FIGURE_SHARE:
                        note(r["doc_id"], r["entity_id"], "figures", n)
    if subj:
        try:
            from .. import subject_links as SL
            for doc in docs:
                source, lead = leads.get(doc, (doc, ""))
                if SL.title_anchor(source, lead, subj["forms"]):
                    note(doc, subj["id"], "subject")
        except Exception:  # noqa: BLE001
            log.debug("doclayer: subject anchoring failed", exc_info=True)
    return found


def _cover_edges(found: Found, n_docs: int, subj: Optional[Dict[str, Any]],
                 live: Set[str]) -> List[Dict[str, Any]]:
    """The kept covers edges: pure over the per-document candidates (the generic-word filter looks
    across the memory, so it is applied here, never cached)."""
    spread = collections.Counter(ent for d, slot in found.items() if d in live
                                 for ent, v in slot.items() if v["basis"] != "link")
    n_docs = max(n_docs, 1)
    generic = {ent for ent, k in spread.items() if k >= SPREAD_MIN_DOCS and k / n_docs > SPREAD_MAX
               and not (subj and ent == subj["id"])}
    edges = []
    for doc in sorted(d for d in found if d in live):
        cand = [(_BASIS_ORDER[v["basis"]], -v["passages"], ent, v) for ent, v in found[doc].items()
                if not (ent in generic and v["basis"] != "link")]
        for _o, _n, ent, v in sorted(cand, key=lambda t: t[:3])[:COVERS_MAX]:
            edges.append({"kind": "covers", "from": doc, "to": ent, "basis": v["basis"],
                          "passages": v["passages"]})
    return edges


# ── the fold ────────────────────────────────────────────────────────────────────────────────

# kinds that can change what many documents cover without naming a document
_COVERS_ALL_KINDS = frozenset({"merge", "alias", "retraction", "redaction", "topology_set"})


def _doc_ids_of(payload: Any) -> Set[str]:
    out: Set[str] = set()
    if not isinstance(payload, dict):
        return out
    for k in ("doc_id", "document_id"):
        if isinstance(payload.get(k), str):
            out.add(payload[k])
    for v in payload.get("doc_ids") or ():
        if isinstance(v, str):
            out.add(v)
    src = payload.get("source")
    if isinstance(src, dict) and isinstance(src.get("doc_id"), str):
        out.add(src["doc_id"])
    return out


def _hints(store, prev: Dict[str, Any]) -> Tuple[Set[str], bool]:
    """(documents the changes since the last build name, whether covers must be re-read for all).
    Entity / relationship events name no document (their mentions arrive as rows, below)."""
    docs: Set[str] = set()
    covers_all = False
    since = int(prev["sig"][0])
    try:
        rows = store.query("SELECT kind, payload FROM event_log WHERE event_id > %s AND kind NOT "
                           "IN ('entity', 'relationship') ORDER BY event_id", (since,))
    except Exception:  # noqa: BLE001
        return docs, True
    for r in rows:
        k = r["kind"]
        if k in _COVERS_ALL_KINDS or "subject" in k:
            covers_all = True
        p = r["payload"]
        if isinstance(p, str):
            try:
                p = json.loads(p)
            except ValueError:
                p = None
        docs |= _doc_ids_of(p)
    for t, mark in zip(_MARKED, prev["marks"]):
        try:
            docs |= {r["doc_id"] for r in store.query(
                f"SELECT DISTINCT doc_id FROM {t} WHERE rowid > %s", (int(mark),))}
        except Exception:  # noqa: BLE001
            pass
    return docs, covers_all


def _fresh_state() -> Dict[str, Any]:
    return {"sig": None, "marks": (), "fy": None, "src": {}, "lead": {}, "inputs": {}, "nodes": {},
            "found": {}, "parsed": {}, "date_keys": {}, "subj": None}


def _build(store, prev: Optional[Dict[str, Any]], sig: Tuple) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """(layer, state): the document layer, built from `prev` for only the documents that changed
    (everything when there is no usable `prev`)."""
    from ..docdates import fold as DF
    from ..doctypes import fold as TF
    from ..families import fold as FF
    try:
        fy = int(DF.fiscal_setting(store).get("start_month") or 1)
    except Exception:  # noqa: BLE001
        fy = 1
    # the marks are the LAST len(_MARKED) entries (the log signature before them grew to five in
    # the cg48 fix round: it carries the projection watermarks)
    marks = tuple(sig[-len(_MARKED):]) if len(sig) >= 3 + len(_MARKED) else _marks(store)
    hint: Set[str] = set()
    covers_all = False
    full = (prev is None or prev.get("sig") is None or prev.get("fy") != fy
            or len(sig) < 3 or len(prev["sig"]) < 3
            or sig[2] != prev["sig"][2] or sig[0] < prev["sig"][0])
    if not full:
        hint, covers_all = _hints(store, prev)
    st = _fresh_state() if full else prev
    new = {k: (dict(v) if isinstance(v, dict) else v) for k, v in st.items()}   # never mutate prev
    WORK["full" if full else "incremental"] += 1

    docs = _rows(store, "SELECT doc_id, source FROM document ORDER BY doc_id")
    live = {d["doc_id"] for d in docs}
    for gone in [d for d in new["inputs"] if d not in live]:
        for k in ("src", "lead", "inputs", "nodes", "found", "parsed", "date_keys"):
            new[k].pop(gone, None)

    dates = DF.dates(store)
    types = TF.types(store)
    fam = FF.families(store)
    of, rank = fam.get("of") or {}, fam.get("rank") or {}
    by_fam = {f["family_id"]: f for f in fam.get("families") or []}

    def inputs_of(did, source):
        fid = of.get(did)
        f = by_fam.get(fid) if fid else None
        return (source, dates.get(did), types.get(did) or {}, fid,
                (f["kind"], f["latest"] == did, len(f["members"]), rank.get(did, 0)) if f else None)

    dirty: Set[str] = set()
    for d in docs:
        did = d["doc_id"]
        want = inputs_of(did, d.get("source"))
        if did in hint or did not in new["inputs"] or new["inputs"][did] != want:
            dirty.add(did)
        new["inputs"][did] = want
        new["src"][did] = d.get("source")
    ds = sorted(dirty)

    # the text-side reads, for the dirty documents only
    pages: Dict[str, Any] = {}
    sheets: Dict[str, int] = {}
    obs: Dict[str, Tuple[int, int]] = {}
    recs: Dict[str, int] = {}
    for part in _batches(ds):
        msql = ",".join("%s" for _ in part)
        tp = tuple(part)
        for r in _rows(store, f"SELECT doc_id, SUBSTR(text, 1, 600) AS lead FROM document "
                              f"WHERE doc_id IN ({msql})", tp):
            new["lead"][r["doc_id"]] = r.get("lead") or ""
        WORK["docs_read"] += len(part)
        pages.update({r["doc_id"]: r["page_count"] for r in _rows(
            store, "SELECT v.doc_id AS doc_id, v.page_count AS page_count FROM document_version v "
                   "WHERE v.ordinal = (SELECT MAX(w.ordinal) FROM document_version w WHERE "
                   f"w.doc_id = v.doc_id) AND v.doc_id IN ({msql})", tp)})
        sheets.update({r["doc_id"]: int(r["n"]) for r in _rows(
            store, f"SELECT doc_id, COUNT(*) AS n FROM table_sheets WHERE doc_id IN ({msql}) "
                   "GROUP BY doc_id", tp)})
        obs.update({r["doc_id"]: (int(r["n"]), int(r["s"])) for r in _rows(
            store, "SELECT doc_id, COUNT(*) AS n, COUNT(DISTINCT subject_id) AS s FROM observation "
                   f"WHERE superseded_by IS NULL AND doc_id IN ({msql}) GROUP BY doc_id", tp)})
        recs.update({r["doc_id"]: int(r["n"]) for r in _rows(
            store, f"SELECT doc_id, COUNT(*) AS n FROM table_record WHERE doc_id IN ({msql}) "
                   "GROUP BY doc_id", tp)})

    nodes: Dict[str, Dict[str, Any]] = {}
    for d in docs:
        did = d["doc_id"]
        if did not in dirty:
            n = dict(new["nodes"][did])
            n["cites"] = dict(n["cites"])
            n.update(supersedes=[], superseded_by=None, series_id=None, series_rank=None,
                     series_count=None, series_latest=None)
            nodes[did] = n
            continue
        WORK["docs_built"] += 1
        date = dates.get(did)
        t = types.get(did) or {}
        fid = of.get(did)
        f = by_fam.get(fid) if fid else None
        lead = new["lead"].get(did, "")
        new["date_keys"][did] = DF.sort_key(date)
        new["parsed"][did] = _parse_name(d.get("source"), did)
        o = obs.get(did, (0, 0))
        nodes[did] = {
            "doc_id": did, "source": d.get("source"),
            "name": os.path.basename(str(d.get("source") or did).replace("\\", "/")),
            "type": t.get("type"), "type_label": t.get("label"), "type_basis": t.get("basis"),
            "as_of": _as_of(date),
            "period": PER.derive(date, d.get("source"), lead, fy),
            "family_id": fid, "family_kind": f["kind"] if f else None,
            "version_rank": rank.get(did, 0) if f else 0,
            "version_count": len(f["members"]) if f else 1,
            "latest": (f["latest"] == did) if f else True,
            "supersedes": [], "superseded_by": None,
            "series_id": None, "series_rank": None, "series_count": None, "series_latest": None,
            "pages": pages.get(did), "sheets": sheets.get(did) or None,
            "cites": {"observations": o[0], "subjects": o[1], "records": recs.get(did, 0)},
        }
    # what the state keeps of a node is its build, before the cross-document fields below
    new["nodes"] = {d: dict(n) for d, n in nodes.items()}
    edges: List[Dict[str, Any]] = []
    for f in fam.get("families") or []:
        if f["kind"] != "versions":
            continue
        m = [x for x in f["members"] if x in nodes]
        for i in range(1, len(m)):
            edges.append({"kind": "supersedes", "from": m[i], "to": m[i - 1],
                          "family_id": f["family_id"]})
            nodes[m[i]]["supersedes"] = [m[i - 1]]
            nodes[m[i - 1]]["superseded_by"] = m[i]
    series = _series(nodes, fam, new["date_keys"], new["parsed"])

    # covers: the dirty documents' candidates, or every document's when what documents are about
    # changed memory-wide
    subj = _subject(store)
    if subj != new["subj"]:
        covers_all = True
    new["subj"] = subj
    redo = sorted(live) if (full or covers_all) else ds
    WORK["covers_docs"] += len(redo)
    leads = {d: (new["src"].get(d) or d, new["lead"].get(d, "")) for d in redo}
    for d in redo:
        new["found"].pop(d, None)
    new["found"].update(_cover_found(store, redo, leads, subj))
    edges += [e for e in _cover_edges(new["found"], len(nodes), subj, live) if e["from"] in nodes]
    cov = collections.Counter(e["from"] for e in edges if e["kind"] == "covers")
    for did, n in nodes.items():
        n["covers"] = cov.get(did, 0)
    stats = {
        "documents": len(nodes),
        "typed": sum(1 for n in nodes.values() if n["type"] and n["type"] != "other"),
        "dated": sum(1 for n in nodes.values() if n["as_of"]),
        "with_period": sum(1 for n in nodes.values() if n["period"]),
        "in_families": sum(1 for n in nodes.values() if n["family_id"]),
        "families": len([f for f in fam.get("families") or []]),
        "supersedes": sum(1 for e in edges if e["kind"] == "supersedes"),
        "series": len(series), "in_series": sum(1 for n in nodes.values() if n["series_id"]),
        "covers": sum(1 for e in edges if e["kind"] == "covers"),
        "with_covers": sum(1 for n in nodes.values() if n["covers"]),
        "with_edges": len({e["from"] for e in edges} | {e["to"] for e in edges
                                                        if e["kind"] == "supersedes"}),
    }
    new.update(sig=sig, marks=tuple(marks), fy=fy)
    return {"nodes": nodes, "edges": edges, "series": series, "stats": stats}, new


def compute(store) -> Dict[str, Any]:
    """The layer built from scratch (no state)."""
    if not enabled():
        return _empty()
    return _build(store, None, _sig(store))[0]


def _empty() -> Dict[str, Any]:
    return dict(EMPTY, nodes={}, edges=[], series=[], stats={})


def _flight(store):
    with _LOCK:
        fl = getattr(store, "_doclayer_flight", None)
        if fl is None:
            fl = _bgp.Turn(threading.RLock())
            try:
                store._doclayer_flight = fl
            except Exception:  # noqa: BLE001
                pass
        return fl


def _hit(store, sig):
    hit = getattr(store, "_doclayer_cache", None)
    if hit is not None and hit[0] == sig and sig[0] != -1:
        return hit[1]
    return None


def layer(store) -> Dict[str, Any]:
    """The current document layer for `store`: built incrementally from the cached state, under a
    per-store single-flight lock (concurrent callers wait for one computation). A failure yields an
    empty layer. For the request path of a search use `cached`."""
    if not enabled():
        return _empty()
    got = _hit(store, _sig(store))
    if got is not None:
        return got
    with _flight(store):
        sig = _sig(store)
        got = _hit(store, sig)
        if got is not None:
            return got
        WORK["runs"] += 1
        try:
            got, state = _build(store, getattr(store, "_doclayer_state", None), sig)
        except Exception:  # noqa: BLE001 - the layer decorates; a failure shows nothing
            log.warning("document layer failed", exc_info=True)
            got, state = _empty(), None
        try:
            store._doclayer_state = state
            store._doclayer_cache = (sig, got)
        except Exception:  # noqa: BLE001
            pass
        return got


def _spawn(store) -> None:
    """Ask for a background refresh (one at a time per store)."""
    with _LOCK:
        th = getattr(store, "_doclayer_thread", None)
        if th is not None and th.is_alive():
            return
        th = threading.Thread(target=layer, args=(store,), name="doclayer-refresh", daemon=True)
        try:
            store._doclayer_thread = th
        except Exception:  # noqa: BLE001
            pass
    th.start()


def cached(store) -> Dict[str, Any]:
    """The layer for the request path (search): never built in the caller. A current cache is
    returned as is; a stale one is returned stale while a background refresh is asked for; a cold
    one waits a bounded time (CG_DOCLAYER_COLD_WAIT seconds, default 2) for the background build and
    otherwise goes without the layer."""
    if not enabled():
        return _empty()
    hit = getattr(store, "_doclayer_cache", None)
    sig = _sig(store)
    if hit is not None and hit[0] == sig:
        return hit[1]
    _spawn(store)
    if hit is not None:
        return hit[1]
    try:
        wait = float(os.getenv("CG_DOCLAYER_COLD_WAIT") or 2.0)
    except ValueError:
        wait = 2.0
    th = getattr(store, "_doclayer_thread", None)
    if wait > 0 and th is not None:
        with _bgp.waiting_on(_flight(store).shared):
            th.join(wait)
    hit = getattr(store, "_doclayer_cache", None)
    return hit[1] if hit is not None else _empty()


def fresh(store) -> Dict[str, Any]:
    """The layer recomputed now from the finished projection, caches below it dropped (for a
    caller inside a batch end or a replay, like `families.fresh`)."""
    for attr in ("_doclayer_cache", "_doclayer_state", "_families_cache", "_autonomy_sources",
                 "_docdates_cache", "_docdates_sig_memo", "_doctypes_cache"):
        try:
            setattr(store, attr, None)
        except Exception:  # noqa: BLE001
            pass
    return layer(store)
