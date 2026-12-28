"""cg316 - the search check: "can the app find what is in its own documents?"

After a project is imported the person gets ONE honest number: of the facts the check looked for in
the project's own tables and headings, how many did the SAME search the AI apps' `search` tool runs
bring back. A weak import is then seen before an AI app relies on it. No model is used and nothing
leaves the Mac.

WHAT THE NUMBER IS AND IS NOT. It checks facts in tables and headings, with questions made from
their own labels. It does not measure answers to free questions. (`NOTE`, shown beside the number.)

PROBES. Chosen deterministically (seeded by the project name and the index fingerprint), spread over
the documents (at most `PER_DOC` a document, `TARGET` in all, fewer for a small project, none for an
empty one):
  * a TABLE CELL: a cell with a value, its row label and its column header. The query is the row
    label plus the column header (plus the table's title, else its sheet, when there is one), never
    the value. FOUND when the top `TOP_K` results of the search (its passages after the duplicate
    collapse, `slim._one_per_text`) hold a passage of that document that contains the value (numbers
    compare without thousands separators) or when the table-row lines the search prints beside the
    passages (`tabular/rowindex.py`) name that very row.
  * a HEADING: a section heading of at least three words. The query is the heading. FOUND when the
    document is among the top `TOP_K` results.
  Not judged, so not asked: a row label that is a bare number or boilerplate, a label that appears
  twice in the document, a value too short to tell apart (under three digits), a heading that is
  boilerplate or appears twice in its document.

THE STORED RESULT (`<project>/derived/recall_check.json`, next to the other derived files, written
with `derived.save`: an atomic file replace, no event, no write gate) holds counts, the fingerprint,
the documents and WHERE a miss was (a sheet and row, a page or a section number). It holds no query
text and no cell value.

WHEN IT RUNS. In the desktop engine a scheduler looks every `POLL_S`: once the log has been quiet for
`QUIET_S`, no call is being recorded or transcribed, memory pressure is ok and the stored fingerprint
no longer matches the documents. One project at a time; at most `BUDGET_S` seconds (what was done is
stored, marked `partial`); also on demand (REST `POST /v1/recall_check`, `manage` action
`recall_check` with args={run: true}, the Documents screen's "Check again"). It reads the store (the
search, the table catalog); the only write is the one file.
"""
from __future__ import annotations

import hashlib
import logging
import os
import random
import re
import threading
import time
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

_log = logging.getLogger("canongraph")

NAME = "recall_check"
TARGET = 60                 # probes in all
PER_DOC = 3                 # probes from one document, at most
TOP_K = 8                   # the results of the search a probe is judged on
BUDGET_S = 90.0             # a run stops here and stores what it did, marked partial
QUIET_S = 300.0             # the log quiet this long before an automatic run
POLL_S = 60.0
WARN_BELOW = 80.0           # under this share the line is a warning
MAX_DOCS_LOOKED_AT = 400    # a project with thousands of documents is not read end to end
MAX_ROWS_READ = 300         # data rows of one table a probe is drawn from
MAX_LABEL_ROWS = 20000
CELLS_PER_TABLE = 4
CANDIDATES_PER_DOC = 12     # cells, and again headings, gathered before the choice of three

NOTE = ("This checks facts in tables and headings, with questions made from their own labels. "
        "It does not measure answers to free questions.")
WARNING = ("Some documents may be hard to find. Re-importing them, or importing the original files, "
           "usually helps.")

_BOILERPLATE = ("table of contents", "contents", "disclaimer", "important notice", "legal notice",
                "confidential", "confidentiality", "copyright", "all rights reserved",
                "about this document", "document history", "version history", "revision history",
                "page intentionally left blank", "this page intentionally left blank", "glossary",
                "references", "bibliography", "index", "notes", "table of figures")
_BARE_NUMBER = re.compile(r"^[\d\s.,%$€£¥()+\-−–/:]*$")


# ── the choice of probes ─────────────────────────────────────────────────────────────────────

def _boilerplate(text: str) -> bool:
    t = " ".join(text.casefold().split()).strip(" .:-–—")
    if t.startswith("appendix") or t.startswith("annex") or t.startswith("schedule of "):
        return True
    return t in _BOILERPLATE or any(t.startswith(b + " ") and len(t.split()) <= 4 for b in _BOILERPLATE)


def _clean(text: Any) -> str:
    return " ".join(str(text if text is not None else "").split())


def _digits(s: str) -> int:
    return sum(ch.isdigit() for ch in s)


def _num_forms(raw: Any, typed: Any) -> List[str]:
    """The ways a number may be written in a passage, without thousands separators."""
    out: List[str] = []

    def add(s: str) -> None:
        s = s.strip()
        if s and s not in out:
            out.append(s)
    if raw is not None:
        r = re.sub(r"(?<=\d),(?=\d{3}\b)", "", _clean(raw))
        r = r.lstrip("$€£¥").strip().rstrip("%").strip()
        if re.fullmatch(r"-?\d+(\.\d+)?", r or "x"):
            add(r)
            if "." in r:
                add(r.rstrip("0").rstrip("."))
    if isinstance(typed, (int, float)) and not isinstance(typed, bool):
        f = float(typed)
        if f == int(f) and abs(f) < 1e15:
            add(str(int(f)))
        else:
            s = repr(f)
            add(s)
            add(f"{f:.2f}".rstrip("0").rstrip("."))
    return out


def _value_forms(col_type: str, raw: Any, typed: Any) -> Optional[List[str]]:
    """The strings a passage could hold for this cell, or None when the cell cannot be judged."""
    if typed is None:
        return None
    if col_type in ("INTEGER", "REAL"):
        forms = [f for f in _num_forms(raw, typed) if _digits(f) >= 3]
        return forms or None
    if col_type == "TEXT":
        t = _clean(raw if raw is not None else typed).casefold()
        if len(t) < 4 or len(t) > 80 or _BARE_NUMBER.match(t):
            return None
        return [t]
    return None                       # a date: written in too many ways to judge


def _normal(text: str) -> str:
    return re.sub(r"(?<=\d),(?=\d{3}\b)", "", text or "")


def _holds(text: str, forms: List[str], numeric: bool) -> bool:
    if numeric:
        t = _normal(text)
        return any(re.search(r"(?<![\d.])" + re.escape(f) + r"(?![\d]|\.\d)", t) for f in forms)
    low = " ".join((text or "").casefold().split())
    return any(f in low for f in forms)


def _doc_name(doc: Dict[str, Any]) -> str:
    src = str(doc.get("source") or "")
    return os.path.basename(src.replace("\\", "/")) or str(doc.get("doc_id") or "")


def _skip_doc(doc: Dict[str, Any]) -> bool:
    src = str(doc.get("source") or "")
    return src.startswith("session:") or str(doc.get("doc_id") or "").startswith("notes/")


def fingerprint(store) -> str:
    """`fingerprint_uncached`, kept on the store for the log state it was computed at (s6a F8): GET
    /recall_check and the 60 s scheduler asked for it again, over every document, when nothing had
    moved. The key is the whole log signature (head, count, rewrites, watermarks) and the index version; a store with
    no signature computes each time."""
    try:
        from . import chunkctx
        key = (tuple(store.log_signature()), chunkctx.INDEX_VERSION)
    except Exception:  # noqa: BLE001
        return fingerprint_uncached(store)
    hit = store.__dict__.get("_recall_fp")
    if hit is not None and hit[0] == key:
        return hit[1]
    fp = fingerprint_uncached(store)
    try:
        store.__dict__["_recall_fp"] = (key, fp)
    except Exception:  # noqa: BLE001
        pass
    return fp


def fingerprint_uncached(store) -> str:
    """What the search index was built from: the current documents (their version's content hash),
    the table catalog and the index version. Cheap: two small reads."""
    h = hashlib.sha256()
    try:
        from . import chunkctx
        h.update(f"v{chunkctx.INDEX_VERSION}".encode())
    except Exception:  # noqa: BLE001
        pass
    try:
        rows = store.query(
            "SELECT d.doc_id AS doc_id, COALESCE((SELECT v.content_sha256 FROM document_version v "
            "WHERE v.doc_id = d.doc_id ORDER BY v.ordinal DESC LIMIT 1), length(d.text)) AS k "
            "FROM document d ORDER BY d.doc_id")
    except Exception:  # noqa: BLE001 - a store without version rows
        rows = store.query("SELECT doc_id, length(text) AS k FROM document ORDER BY doc_id")
    for r in rows:
        h.update(f"|{r['doc_id']}:{r['k']}".encode())
    try:
        from .tabular import service as _ts
        for t in _ts.list_tables(store):
            h.update(f"|t:{t['sql_name']}:{t.get('table_id')}:{t.get('row_count')}".encode())
    except Exception:  # noqa: BLE001
        pass
    return h.hexdigest()[:16]


def _seed(name: str, fp: str) -> int:
    return int(hashlib.sha256(f"{name}\0{fp}".encode()).hexdigest()[:16], 16)


def _label_ok(label: str) -> bool:
    return 2 <= len(label) <= 80 and not _BARE_NUMBER.match(label) and not _boilerplate(label)


def _cell_candidates(store, doc_id: str, tables: List[Dict[str, Any]], rng: random.Random
                     ) -> List[Dict[str, Any]]:
    from .tabular import project as _project
    from .tabular import service as _ts
    out: List[Dict[str, Any]] = []
    usable = [t for t in tables if not t.get("hidden") and t.get("columns")]
    if not usable:
        return out
    try:
        with _ts.read_conn(store) as conn:
            labels: Dict[str, int] = {}
            plans = []
            for t in usable:
                cols = t["columns"]
                li = next((i for i, c in enumerate(cols) if c.get("type") == "TEXT"), None)
                if li is None:
                    continue
                q = (f'SELECT "{cols[li]["name"]}" FROM "{t["sql_name"]}" '
                     f'WHERE "_kind" IS NULL LIMIT {MAX_LABEL_ROWS}')
                for (v,) in conn.execute(q).fetchall():
                    k = _clean(v).casefold()
                    if k:
                        labels[k] = labels.get(k, 0) + 1
                plans.append((t, li))
            rng.shuffle(plans)
            for t, li in plans:
                cols = t["columns"]
                names = ", ".join(f'"{c["name"]}"' for c in cols)
                rows = conn.execute(f'SELECT "_row", {names} FROM "{t["sql_name"]}" '
                                    f'WHERE "_kind" IS NULL ORDER BY "_row" LIMIT {MAX_ROWS_READ}'
                                    ).fetchall()
                eligible = [r for r in rows if _label_ok(_clean(r[1 + li]))
                            and labels.get(_clean(r[1 + li]).casefold(), 0) == 1]
                rng.shuffle(eligible)
                try:
                    src_rows = _project.source_rows(conn, t["sql_name"])
                except Exception:  # noqa: BLE001
                    src_rows = {}
                taken = 0
                for r in eligible:
                    if taken >= CELLS_PER_TABLE:
                        break
                    row = int(r[0])
                    try:
                        raws = _project._cellx(conn, t["sql_name"], [row]).get(row, ({}, {}))[0]
                    except Exception:  # noqa: BLE001
                        raws = {}
                    options = []
                    for j, c in enumerate(cols):
                        if j == li:
                            continue
                        header = _clean(c.get("label") or c.get("name"))
                        if not header or _clean(r[1 + li]).casefold() == header.casefold():
                            continue
                        forms = _value_forms(c.get("type") or "", raws.get(str(j)), r[1 + j])
                        if forms:
                            options.append((j, header, forms, c.get("type")))
                    if not options:
                        continue
                    j, header, forms, ctype = options[rng.randrange(len(options))]
                    label = _clean(r[1 + li])
                    where = _clean(t.get("title") or t.get("sheet"))[:80]
                    query = " ".join(x for x in (label, header, where) if x)
                    src = src_rows.get(row) or row
                    if t.get("sheet"):
                        loc = f"{_clean(t['sheet'])[:40]} row {src}"
                    elif t.get("page"):
                        loc = f"p.{t['page']} table row {row}"
                    else:
                        loc = f"table row {row}"
                    out.append({"kind": "cell", "doc_id": doc_id, "query": query, "forms": forms,
                                "numeric": ctype in ("INTEGER", "REAL"), "table": t["sql_name"],
                                "row": row, "locator": loc})
                    taken += 1
    except Exception:  # noqa: BLE001 - a document whose tables cannot be read gives no cell probes
        _log.debug("recall check: tables of a document not read", exc_info=True)
    return out


def _heading_candidates(store, doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    from . import locators
    src = str(doc.get("source") or doc.get("doc_id") or "")
    ext = os.path.splitext(src.lower())[1]
    if ext in getattr(locators, "_SHEET_EXT", ()):
        return []
    try:
        rows = store.query(
            "SELECT page, heading_path FROM document_chunk WHERE doc_id = ? AND document_version_id = "
            "(SELECT document_version_id FROM document_version WHERE doc_id = ? "
            "ORDER BY ordinal DESC LIMIT 1) ORDER BY chunk_index", (doc["doc_id"], doc["doc_id"]))
    except Exception:  # noqa: BLE001
        return []
    seen: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    for r in rows:
        hp = _clean(r.get("heading_path"))
        if not hp or locators._CALL_PLACE.match(hp):
            continue
        text = _clean(hp.split(locators._SEP)[-1])
        key = text.casefold()
        if key in seen:
            seen[key]["dup"] = True
            continue
        seen[key] = {"text": text, "page": r.get("page"), "dup": False}
        order.append(key)
    out = []
    for n, key in enumerate(order, 1):
        h = seen[key]
        text = h["text"]
        if h["dup"] or len(text.split()) < 3 or len(text) > 150 or _BARE_NUMBER.match(text) \
                or _boilerplate(text):
            continue
        loc = f"p.{h['page']}" if h["page"] is not None else f"section {n}"
        out.append({"kind": "heading", "doc_id": doc["doc_id"], "query": text, "locator": loc})
    return out


def choose(store, name: str, fp: str) -> List[Dict[str, Any]]:
    """The probes, in a fixed order for a given project and fingerprint. Each carries its query and
    what finds it (kept in memory for the run; never stored)."""
    rng = random.Random(_seed(name, fp))
    docs = [d for d in store.query("SELECT doc_id, source FROM document ORDER BY doc_id")
            if not _skip_doc(d)]
    if not docs:
        return []
    from .tabular import service as _ts
    by_doc: Dict[str, List[Dict[str, Any]]] = {}
    for t in _ts.list_tables(store):
        by_doc.setdefault(t["doc_id"], []).append(t)
    rng.shuffle(docs)
    picks: List[List[Dict[str, Any]]] = []
    for d in docs[:MAX_DOCS_LOOKED_AT]:
        cands = _cell_candidates(store, d["doc_id"], by_doc.get(d["doc_id"], []), rng)[:CANDIDATES_PER_DOC]
        heads = _heading_candidates(store, d)
        rng.shuffle(heads)
        cands += heads[:CANDIDATES_PER_DOC]
        rng.shuffle(cands)
        if cands:
            for c in cands:
                c["name"] = _doc_name(d)
            picks.append(cands[:PER_DOC])
        if len(picks) >= TARGET and PER_DOC == 1:
            break
        if sum(1 for _ in picks) >= TARGET:
            break
    # round robin: one from each document first, then a second, then a third: spread over documents
    out: List[Dict[str, Any]] = []
    for rnd in range(PER_DOC):
        for p in picks:
            if rnd < len(p) and len(out) < TARGET:
                out.append(p[rnd])
    return out


# ── judging ──────────────────────────────────────────────────────────────────────────────────

def _default_search(S) -> Callable[[str], Tuple[List[Dict[str, Any]], List[Dict[str, Any]], set]]:
    """The search an AI app's `search` tool runs (slim.py `_search_text`): the hybrid search for twice
    the results plus two, identical passages collapsed to one hit, the first `TOP_K` kept, and the
    table-row lines printed beside them. Returns (passages, rows, documents also holding a hit)."""
    from . import slim
    from .tabular import rowindex
    store = S._store()

    def run(q: str):
        saved = dict(getattr(S, "_TOKEN_SAVINGS_SESSION", {}) or {})
        try:
            out = S.search(q, top_k=min(2 * TOP_K + 2, 40))
        finally:
            try:                          # a check is not a recall the person's apps made
                S._TOKEN_SAVINGS_SESSION.clear()
                S._TOKEN_SAVINGS_SESSION.update(saved)
            except Exception:  # noqa: BLE001
                pass
        ps, also = slim._one_per_text(list(out.get("passages") or []))
        ps = ps[:TOP_K]
        extra = set()
        for p in ps:
            for d in also.get(slim.handle_of(p.get("chunk_id"))) or []:
                extra.add(d)
        try:
            rows = rowindex.search(store, q)
        except Exception:  # noqa: BLE001
            rows = []
        return ps, rows, extra
    return run


def _found(probe: Dict[str, Any], ps: List[Dict[str, Any]], rows: List[Dict[str, Any]],
           extra: set) -> bool:
    doc = probe["doc_id"]
    if probe["kind"] == "heading":
        return any(p.get("doc_id") == doc for p in ps[:TOP_K]) or doc in extra
    for p in ps[:TOP_K]:
        if p.get("doc_id") == doc and _holds(str(p.get("text") or ""), probe["forms"], probe["numeric"]):
            return True
    return any(r.get("doc_id") == doc and r.get("table") == probe["table"]
               and int(r.get("row") or -1) == int(probe["row"]) for r in rows)


def summarize(judged: List[Tuple[Dict[str, Any], bool]], fp: str, partial: bool,
              at: Optional[str] = None) -> Dict[str, Any]:
    """The stored result from judged probes. Carries no query text and no cell value."""
    by_kind = {"cell": {"probes": 0, "found": 0}, "heading": {"probes": 0, "found": 0}}
    docs: Dict[str, Dict[str, Any]] = {}
    missed = []
    for p, ok in judged:
        k = by_kind[p["kind"]]
        k["probes"] += 1
        k["found"] += int(ok)
        d = docs.setdefault(p["doc_id"], {"doc_id": p["doc_id"], "name": p.get("name") or p["doc_id"],
                                          "probes": 0, "found": 0})
        d["probes"] += 1
        d["found"] += int(ok)
        if not ok:
            missed.append({"doc_id": p["doc_id"], "name": p.get("name") or p["doc_id"],
                           "kind": p["kind"], "locator": p["locator"]})
    n = len(judged)
    f = sum(1 for _p, ok in judged if ok)
    return {"at": at or datetime.now().astimezone().isoformat(timespec="seconds"),
            "fingerprint": fp, "probes": n, "found": f,
            "pct": round(100.0 * f / n, 1) if n else None, "partial": bool(partial),
            "by_kind": by_kind,
            "by_document": sorted(docs.values(), key=lambda d: (d["name"].casefold(), d["doc_id"])),
            "missed": missed}


def check(S, search: Optional[Callable] = None, budget_s: float = BUDGET_S,
          clock: Callable[[], float] = time.monotonic) -> Dict[str, Any]:
    """Choose, ask, judge. Returns the result; stores nothing (`run` does)."""
    store = S._store()
    fp = fingerprint(store)
    name = S._active_name()
    probes = choose(store, name, fp)
    ask = search or _default_search(S)
    end = clock() + budget_s
    judged: List[Tuple[Dict[str, Any], bool]] = []
    partial = False
    for p in probes:
        if clock() >= end:
            partial = True
            break
        try:
            ps, rows, extra = ask(p["query"])
            judged.append((p, _found(p, ps, rows, extra)))
        except Exception:  # noqa: BLE001 - a search that fails is a probe not judged, never a "missed"
            _log.debug("recall check: a probe could not be asked", exc_info=True)
    return summarize(judged, fp, partial)


# ── storing, reading, running ───────────────────────────────────────────────────────────────────

_STATE: Dict[str, Any] = {"running": False, "lock": threading.Lock()}


def stored(S) -> Optional[Dict[str, Any]]:
    from . import derived
    got = derived.load_any(S._store(), NAME)
    if not got or not isinstance(got[1], dict) or "fingerprint" not in got[1]:
        return None
    return got[1]


def _store_result(S, result: Dict[str, Any]) -> bool:
    from . import derived
    return derived.save(S._store(), NAME, (0,), result)


def running() -> bool:
    return bool(_STATE["running"])


def run(S, search: Optional[Callable] = None, budget_s: float = BUDGET_S) -> Dict[str, Any]:
    """Run the check now, store the result, return it. One at a time (a second call while one runs
    returns {"running": True}). Never takes the store's write gate beyond the one file."""
    if not _STATE["lock"].acquire(blocking=False):
        return {"running": True}
    _STATE["running"] = True
    try:
        from . import bgpriority
        bgpriority.mark()
        result = check(S, search=search, budget_s=budget_s)
        _store_result(S, result)
        return result
    finally:
        _STATE["running"] = False
        _STATE["lock"].release()


def start_now(S) -> Dict[str, Any]:
    """The person's "Check again": a thread of its own. {started, running?}."""
    if running():
        return {"started": False, "running": True}
    try:
        ctx = S._resolved()
    except Exception:  # noqa: BLE001
        return {"started": False, "running": False}

    def go():
        try:
            from . import idle
            with idle.turn("recallcheck", S, click=True), S._bind_profile(ctx.name):
                run(S)
        except Exception:  # noqa: BLE001
            _log.warning("search check failed", exc_info=True)
    t = threading.Thread(target=go, name="cg-recall-check-now", daemon=True)
    _WATCH["now"] = t
    t.start()
    return {"started": True}


# ── what a person and an AI app read ────────────────────────────────────────────────────────────

def line(r: Optional[Dict[str, Any]]) -> Optional[str]:
    """One plain sentence for the Documents header and the AI apps' session start."""
    if not r:
        return None
    n, f = int(r.get("probes") or 0), int(r.get("found") or 0)
    if not n:
        return "Search check: no facts in tables or headings to look for yet."
    pct = int(round(100.0 * f / n))
    return f"Search check: found {f} of {n} facts it looked for ({pct}%)" + \
        (" - partial, it ran out of time" if r.get("partial") else "")


def is_warning(r: Optional[Dict[str, Any]]) -> bool:
    return bool(r and int(r.get("probes") or 0) and 100.0 * int(r["found"]) / int(r["probes"]) < WARN_BELOW)


def worst_documents(r: Dict[str, Any], limit: int = 3) -> List[str]:
    docs = [d for d in r.get("by_document") or [] if int(d["probes"]) > int(d["found"])]
    docs.sort(key=lambda d: (-(int(d["probes"]) - int(d["found"])), str(d["name"]).casefold()))
    return [str(d["name"]) for d in docs[:limit]]


def session_line(S) -> Optional[str]:
    """One line for the text an AI app reads at the start of a session: the number and, under 80%,
    the documents with the most misses (names only). None until a check has run."""
    try:
        r = stored(S)
    except Exception:  # noqa: BLE001
        return None
    text = line(r)
    if not text or not r.get("probes"):
        return None
    if is_warning(r):
        names = worst_documents(r)
        text += ". Some documents may be hard to find with search" + \
            (": " + ", ".join(names) + ". Check them with read before relying on search alone" if names else "")
    return text + "."


def status(S) -> Dict[str, Any]:
    """What the app shows: {result, line, warning, stale, running, note, advice}."""
    r = stored(S)
    stale = False
    if r is not None:
        try:
            stale = r.get("fingerprint") != fingerprint(S._store())
        except Exception:  # noqa: BLE001
            stale = False
    return {"result": r, "line": line(r), "warning": is_warning(r), "stale": stale,
            "running": running(), "note": NOTE, "advice": WARNING}


def recall_check(run_now: bool = False) -> Dict[str, Any]:
    """The search check of this project: the stored result (documents found or missed by their own
    labels, never the questions), or `run_now=true` to run it now (up to 90 seconds)."""
    from . import server as S
    if run_now:
        if S._read_only():
            return {"error": "read-only mode (CG_READ_ONLY=1): the check is not run"}
        run(S)
    return status(S)


# ── the scheduler ──────────────────────────────────────────────────────────────────────────────

_WATCH: Dict[str, Any] = {}


def _busy() -> Optional[str]:
    try:
        from . import idle
        return idle.busy_reason()          # recording, a call importing or being transcribed, memory
    except Exception:  # noqa: BLE001 - an unreadable state never starts a check
        return "unknown"


def due(S, now: Optional[float] = None) -> bool:
    """Is a check due: the log quiet for QUIET_S, nothing recorded or imported, memory ok, and the
    stored fingerprint no longer the documents'."""
    now = time.time() if now is None else now
    if running():
        return False
    from .glossary import _sig
    store = S._store()
    sig = (id(store), _sig(store))
    if _WATCH.get("sig") != sig:
        _WATCH.update(sig=sig, since=now)
        return False
    if now - _WATCH.get("since", now) < QUIET_S:
        return False
    if _busy():
        return False                       # looked at again at the next poll: stays due
    r = stored(S)
    return r is None or r.get("fingerprint") != fingerprint(store)


def watch(S) -> None:
    """The desktop engine's scheduler: one thread, a look every POLL_S at the active project."""
    if _WATCH.get("thread"):
        return
    stop = threading.Event()

    def loop():
        from . import bgpriority
        bgpriority.mark()
        bgpriority.never_create()
        while not stop.wait(POLL_S):
            try:
                ctx = S._resolved()
                with S._bind_profile(ctx.name):
                    if due(S):
                        from . import idle            # cg325: one self-started pass at a time
                        tk = idle.turn("recallcheck", S)
                        if tk is not None:            # refused: still due at the next poll
                            with tk:
                                run(S)
            except Exception:  # noqa: BLE001 - try again next time
                _log.debug("search check scheduler", exc_info=True)
    _WATCH["stop"] = stop
    _WATCH["thread"] = threading.Thread(target=loop, name="cg-recall-check", daemon=True)
    _WATCH["thread"].start()


def stop_watch(wait: float = 5.0) -> None:
    t, ev = _WATCH.pop("thread", None), _WATCH.pop("stop", None)
    if ev is not None:
        ev.set()
    if t is not None and t.is_alive() and t is not threading.current_thread():
        t.join(wait)
    now = _WATCH.pop("now", None)                 # a "Check again" still running is waited for too
    if now is not None and now.is_alive() and now is not threading.current_thread():
        now.join(max(wait, 30.0))


# ── REST ─────────────────────────────────────────────────────────────────────────────────────

def routes():
    from starlette.requests import Request
    from starlette.responses import JSONResponse
    from starlette.routing import Route
    from . import server as S
    if S._process_mode():
        watch(S)

    async def rest_get(request: Request):
        from .lanes import light
        return JSONResponse(await light(status, S))

    async def rest_run(request: Request):
        if S._read_only():
            raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
        S._require_write_role()
        await S._rest_body(request)
        return JSONResponse(start_now(S))

    return [Route("/v1/recall_check", rest_get, methods=["GET"]),
            Route("/v1/recall_check", rest_run, methods=["POST"])]
