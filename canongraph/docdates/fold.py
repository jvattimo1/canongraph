"""The date in force for every document, folded from the log.

Per document, in log order:
  * a resolver event (one per ingested version) sets the AUTOMATIC date — and ends any earlier
    person's correction: a correction is about the version the person was looking at, and a new
    version of the file is a new document state to date afresh;
  * a re-dating event (`redate: true`, docdates.redate) replaces the AUTOMATIC date only and
    leaves a person's correction standing;
  * a person's event sets the CORRECTED date (it wins over the automatic one);
  * a person's `revert` drops the correction.

A document with no `document_dated` event at all (ingested before 2.6, or written by a bare
`document` event) is dated by the same resolver over what the log holds for it — its text and
its source name (metadata was never recorded, so it cannot be used) — flagged `computed: true`.
Deterministic either way, so replay reproduces every date.

THE FISCAL-YEAR START (cg27, `fiscal`): the memory's setting is folded here too — a person's
`fiscal_year_set` events, else the starts the current documents state (recorded on their
resolver event as `fiscal_year`; inferred from the text for a document dated before cg27), else
January. An AUTOMATIC date that came from a fiscal label (`fiscal_src`) is re-mapped under it
(`resolve.refiscal`), so changing the setting re-dates those documents and everything reading
dates (badges, conflicts, ranking) follows. A person's correction is never re-mapped (it was
read under the setting the person saw); a stored date without `fiscal_src` keeps its interval.

Cached per store on the log's (head event_id, event count) — the setting is a fold of the same
log, so the signature covers it; the cache entry records the start it was computed under.
"""
from __future__ import annotations

import json
import threading
from typing import Any, Dict, Optional, Tuple

from . import fiscal as FY, resolve as R
from .events import FISCAL_KIND, KIND

_LOCK = threading.Lock()


def _sig(store) -> Tuple[int, int]:
    try:
        fast = getattr(store, "log_signature", None)
        if fast is not None:
            return fast()
        rows = store.query("SELECT COALESCE(MAX(event_id), 0) AS h, COUNT(*) AS n FROM event_log")
        return int(rows[0]["h"]), int(rows[0]["n"])
    except Exception:  # noqa: BLE001
        return (-1, -1)


def _events(store):
    rows = store.query("SELECT event_id, ts, payload FROM event_log WHERE kind = %s "
                       "ORDER BY event_id", (KIND,))
    for r in rows:
        p = r["payload"]
        if isinstance(p, str):
            p = json.loads(p)
        yield r["event_id"], {**p, "_read_on": str(r["ts"])[:10]}


def fold_events(events) -> Dict[str, Dict[str, Any]]:
    """{doc_id: {"auto": date|None, "auto_seen": bool, "user": date|None, "user_event": id,
    "meta": {...}}} — a pure fold over (event_id, payload) pairs."""
    st: Dict[str, Dict[str, Any]] = {}
    for eid, p in events:
        doc = p.get("doc_id")
        if not doc:
            continue
        s = st.setdefault(doc, {"auto": None, "auto_seen": False, "user": None})
        if p.get("actor") == "resolver" and p.get("redate"):
            # a re-dating (docdates.redate): the CURRENT resolver over the stored text. It replaces
            # the automatic date only — a person's correction, the version and the recorded file
            # metadata are untouched (it is not a new document state).
            s["auto"] = p.get("date")
            s["auto_seen"] = True
        elif p.get("actor") == "resolver":
            s["auto"] = p.get("date")
            s["auto_seen"] = True
            s["user"] = None                      # a new version ends an older correction
            s["version"] = p.get("document_version_id")
            s["meta"] = p.get("meta") or None
            s["event_id"] = eid
            s["read_on"] = p.get("_read_on")
            if "fiscal_year" in p:                # cg27: what this version states (or null)
                s["fiscal"] = p.get("fiscal_year")
            else:
                s.pop("fiscal", None)
        elif p.get("revert"):
            s["user"] = None
        else:
            s["user"] = {**(p.get("date") or {}), "basis": "user", "by": p.get("actor"),
                         "at": p.get("at"), "event_id": eid} if p.get("date") else None
    return st


def _read_on(state: Dict):
    """The last day this version can be dated (its import, and a day for the time zone)."""
    from .redate import _day
    return _day(state.get("read_on"))


def _auto(state: Dict, start: int, doc: Dict) -> Optional[Dict]:
    """The resolver's date under the memory's fiscal-year start. Recorded under the calendar
    reading; under another start a date that weighed a fiscal label is re-resolved from the
    document's text, name and RECORDED metadata (deterministic — replay reproduces it), or, with
    no text at hand, its recorded label is re-mapped (`resolve.refiscal`)."""
    a = state.get("auto")
    if not a or start == 1 or not (a.get("fiscal_labels") or a.get("fiscal_src")):
        return dict(a) if a else None
    text = doc.get("text") or ""
    if text:
        got = R.resolve(text, doc.get("source") or doc.get("doc_id"), state.get("meta"),
                        fy_start=start, today=_read_on(state))
        if got is not None:
            return got
    return dict(R.refiscal(a, state.get("meta"), start))


def _current(state: Optional[Dict], doc: Dict, start: int = 1) -> Optional[Dict]:
    if state and state.get("user"):
        out = dict(state["user"])
        auto = _auto(state, start, doc)
        if auto:
            out["automatic"] = {k: auto.get(k) for k in
                                ("label", "display", "precision", "basis")}
        return out
    if state and state.get("auto_seen"):
        return _auto(state, start, doc)
    got = R.resolve(doc.get("text") or "", doc.get("source") or doc.get("doc_id"),
                    fy_start=start)
    if got:
        got["computed"] = True
    return got


def _fiscal_events(store):
    rows = store.query("SELECT event_id, payload FROM event_log WHERE kind = %s "
                       "ORDER BY event_id", (FISCAL_KIND,))
    for r in rows:
        p = r["payload"]
        yield json.loads(p) if isinstance(p, str) else p


MEMO_REV = 2        # bump when what a remembered per-document value holds changes
_MEMO_LOCK = threading.Lock()
_TRUST = threading.local()
_IDENT_KINDS = ("document", "document_version_created", "chunk_set_created")


def memo_consts() -> Tuple:
    """What the remembered per-document values depend on besides the text: this module's revision,
    the date resolver's revision and the fiscal-label rules."""
    return (MEMO_REV, R.RESOLVER, tuple(rx.pattern for rx, _w in FY._RULES))


class trusted_projection:
    """s6c: for the WRITER of a batch or a replay, around the code that runs at its end, inside its
    own write transaction. `bound` is the highest event id the batch has materialized into the
    document rows (the highest it applied, read in the same view as the events it applied): a
    document whose latest events are all at or below it is described by those events. Nothing
    else grants trust (not `families.fold.fresh`, not any reader): a log event past the bound, or
    past the projection watermark when no bound is set, is not trusted to describe the row."""

    def __init__(self, bound: Optional[int] = None, store: Any = None):
        self.bound, self.key = bound, id(store)

    def __enter__(self):
        # per STORE, not only per thread: a compute for another project's store inside this
        # writer's batch is not vouched for by this batch (s6c review 2)
        bounds = getattr(_TRUST, "bounds", None)
        if bounds is None:
            bounds = _TRUST.bounds = {}
        self._had = self.key in bounds
        self._prev = bounds.get(self.key)
        bounds[self.key] = self.bound if self._prev is None else max(self.bound or 0, self._prev)

    def __exit__(self, *a):
        bounds = _TRUST.bounds
        if self._had:
            bounds[self.key] = self._prev
        else:
            bounds.pop(self.key, None)


def _writer_bound(store) -> int:
    return (getattr(_TRUST, "bounds", None) or {}).get(id(store)) or 0


def text_identities(store) -> Optional[Tuple[Dict[str, Tuple[int, int, int]], int]]:
    """s6c: `({doc_id: (latest `document` event, latest version event, latest chunk-set event)},
    n_untrusted)`: what a document row's text and its stored chunks are a pure function of (they
    only ever change by a newer event; event ids are never reused). Only the documents whose three
    ids are all at or below the writer's bound (`trusted_projection`) or the projection watermark
    (read BEFORE the ids, so a stale watermark only distrusts more) are in the dict; the others
    (`n_untrusted` of them: their event is in the log and not yet in the rows) are left to the
    caller, who reads their text and keys on its hash. Read from the log's (kind, doc_id) index
    alone (a covering read: no table row is fetched, so no payload and no text). None when the
    store cannot say."""
    try:
        m = store.query("SELECT COALESCE((SELECT last_materialized_event_id FROM projection_state "
                        "WHERE id = 1), 0) AS m")
        rows = store.query(
            "SELECT kind AS k, json_extract(payload, '$.doc_id') AS d, event_id AS e FROM event_log "
            "WHERE kind IN (?, ?, ?)", _IDENT_KINDS)
    except Exception:  # noqa: BLE001
        return None
    limit = max(int(m[0]["m"]) if m else 0, _writer_bound(store))
    out: Dict[str, list] = {}
    for r in rows:
        d = r["d"]
        if d is None:
            continue
        v = out.setdefault(d, [0, 0, 0])
        i = _IDENT_KINDS.index(r["k"])
        if r["e"] > v[i]:
            v[i] = int(r["e"])
    ok = {d: tuple(v) for d, v in out.items() if v[0] and max(v) <= limit}
    return ok, sum(1 for v in out.values() if v[0]) - len(ok)


def _file_id(store) -> Tuple:
    """Which database file the store has open: (device, inode, creation time) - a restored or
    replaced file is another one."""
    import os
    try:
        st = os.stat(str(getattr(store, "db_path", "") or ""))
        return (st.st_dev, st.st_ino, getattr(st, "st_birthtime", 0))
    except (OSError, ValueError):
        return ()


class DocMemo:
    """s6c: the store's per-document memo `attr` (a plain dict on the store, in memory only: a
    restart reads every text once), emptied when what it was filled under moved: the log's
    in-place rewrite count (a redaction, a purge, a restore), the database file, the head going
    down, or `memo_consts`. `rows` is None when the store cannot say (no memo then); `idents` is
    the trusted part of `text_identities` and `untrusted` how many documents are not in it."""

    def __init__(self, store, attr: str, consts):
        self.store, self.attr, self.rows, self.idents, self.stamp = store, attr, None, None, None
        self.untrusted, self.gen0 = 0, {}
        d = getattr(store, "__dict__", None)
        if d is None:
            return
        try:
            sig = store.log_signature()
            if len(sig) < 3:
                return
            stamp = (int(sig[2]), _file_id(store), consts)
            head = int(sig[0])
        except Exception:  # noqa: BLE001
            return
        with _MEMO_LOCK:
            rows = d.get(attr)
            if not isinstance(rows, dict):
                rows = d[attr] = {}
            if d.get(attr + "_stamp") != stamp or head < d.get(attr + "_head", 0):
                rows.clear()
                d[attr + "_stamp"] = stamp
            d[attr + "_head"] = head
            self.gen0 = dict(d.get(attr + "_gen") or {})
        self.rows, self.stamp = rows, stamp
        got = text_identities(store)
        if got is not None:
            self.idents, self.untrusted = got

    def put(self, key, value, doc_id) -> None:
        """Remember `value` unless the memo was emptied for another reason since this compute began
        (its stamp moved) or `doc_id` was forgotten meanwhile (a redaction while it ran)."""
        if self.rows is None:
            return
        with _MEMO_LOCK:
            d = self.store.__dict__
            if d.get(self.attr + "_stamp") != self.stamp:
                return
            if (d.get(self.attr + "_gen") or {}).get(doc_id, 0) != self.gen0.get(doc_id, 0):
                return
            if len(self.rows) > 20000:
                self.rows.clear()
            self.rows[key] = value

    def prune(self, keep) -> None:
        """Drop the entries `keep(key)` refuses (superseded or removed documents)."""
        if self.rows is not None:
            with _MEMO_LOCK:
                for k in [k for k in self.rows if not keep(k)]:
                    self.rows.pop(k, None)


def forget_all(store) -> None:
    """s6d review F3: a rolled-back transaction gives its event ids back (SQLite reuses them), so a
    memo entry learned inside it could be served for a later, different text under the same ids.
    Every per-document memo is emptied, and a compute still running does not put anything back
    (the stamp is cleared; the next `DocMemo` sets it again)."""
    d = getattr(store, "__dict__", None)
    if d is None:
        return
    with _MEMO_LOCK:
        for attr in ("_docdates_doc_memo", "_families_doc_memo", "_autonomy_sha_memo"):
            m = d.get(attr)
            if isinstance(m, dict):
                m.clear()
            d[attr + "_stamp"] = None


def forget_doc(store, doc_id: str) -> None:
    """s6c: a redacted or deleted document leaves the memo now (what it remembers is derived from
    the text: dates with their evidence, names and numbers), and a compute already running does
    not put it back (a per-document generation, checked by `DocMemo.put`)."""
    d = getattr(store, "__dict__", None)
    if d is None:
        return
    with _MEMO_LOCK:
        for attr, at in (("_docdates_doc_memo", 1), ("_families_doc_memo", 0),
                         ("_autonomy_sha_memo", 0)):
            gens = d.setdefault(attr + "_gen", {})
            gens[doc_id] = gens.get(doc_id, 0) + 1
            m = d.get(attr)
            if isinstance(m, dict):
                for k in [k for k in m if len(k) > at and k[at] == doc_id]:
                    m.pop(k, None)


class _Doc(dict):
    """A document row; its text is read from the store when first asked (then held for this
    compute), or was read up front (`_docs`: a document keyed on its text's hash is read once, for the key and the value)."""

    def __init__(self, store, row, text=None):
        super().__init__(row)
        self._store, self._held = store, text

    def _text(self) -> str:
        if self._held is not None:
            return self._held
        got = self._store.query("SELECT text FROM document WHERE doc_id = ?", (self["doc_id"],))
        # kept for the rest of this compute (the list of documents is dropped at its end): a memo
        # miss asks for the text more than once, and each ask was a statement (s6c review 2, M2)
        self._held = (got[0]["text"] if got else None) or ""
        return self._held

    def get(self, k, default=None):
        return self._text() if k == "text" else super().get(k, default)

    def __getitem__(self, k):
        return self._text() if k == "text" else super().__getitem__(k)


def _docs(store, memo=None):
    """The current documents for the dates compute: id and source; the text read when asked. A
    document with no trusted identity (its text is its key) has its text read here, once, in one
    statement for all of them - the same reads as before s6c, and the key and the value then come
    from one read."""
    try:
        rows = store.query("SELECT doc_id, source FROM document ORDER BY doc_id")
    except Exception:  # noqa: BLE001 - a store without the SQL surface
        return list(store.current_documents())
    ids = memo.idents if memo is not None and memo.rows is not None else None
    held: Dict[str, str] = {}
    need = [r["doc_id"] for r in rows if ids is None or r["doc_id"] not in ids]
    for i in range(0, len(need), 500):
        part = need[i:i + 500]
        for r in store.query(f"SELECT doc_id, text FROM document WHERE doc_id IN "
                             f"({','.join('?' * len(part))})", tuple(part)):
            held[r["doc_id"]] = r["text"] or ""
    return [_Doc(store, r, held.get(r["doc_id"])) for r in rows]


def _memo(memo: Optional[DocMemo], tag: str, doc: Dict, extra, fn):
    """cg150 / s6c: a per-document result remembered against the document's text identity (its
    latest log events: the text is not read to find out) or, without a trusted one, its text hash
    (the text was read once, with the document: the key and the value come from that read)."""
    try:
        if memo is None or memo.rows is None:
            return fn()
        ident = (memo.idents or {}).get(doc["doc_id"])
        k = (tag, doc["doc_id"], ("e", ident) if ident else ("h", hash(doc.get("text") or "")),
             doc.get("source"), extra)
        if k in memo.rows:
            return memo.rows[k]
        v = fn()
        memo.put(k, v, doc["doc_id"])
        return v
    except Exception:  # noqa: BLE001 - never worse than computing
        return fn()


def _setting(store, folded, docs, memo=None) -> Dict[str, Any]:
    try:
        user = list(_fiscal_events(store))
    except Exception:  # noqa: BLE001
        user = []
    stated = []
    for d in docs:
        st = folded.get(d["doc_id"]) or {}
        got = st["fiscal"] if "fiscal" in st else _memo(memo, "fy", d, 0, lambda d=d: FY.infer(d.get("text") or ""))
        stated.append((st.get("event_id") or float("inf"), d["doc_id"],
                       d.get("source") or d["doc_id"], got))
    stated.sort(key=lambda x: (x[0], x[1]))              # log order; pre-cg27 documents last
    return FY.resolve_setting(user, [(i, n, g) for _e, i, n, g in stated])


_DATE_KINDS = ("document", "document_version_created", KIND, FISCAL_KIND)


def _dates_sig(store) -> Tuple:
    """cg38: what the dates fold actually depends on — the document, resolver and fiscal events (and
    the in-place rewrites counter: a redaction or a purge) — NOT the whole log's head. Every
    curator decision and every extracted finding moves the log signature, and with it rebuilt all
    dates (1.5 s on 320 documents) and the staleness badges built on them (another 1.2 s) on the
    next dossier or library read, although none of them can change a document's date."""
    base = _sig(store)
    if base == (-1, -1):
        return base
    memo = getattr(store, "_docdates_sig_memo", None)
    if memo is not None and memo[0] == base:
        return memo[1]
    try:
        marks = ",".join("?" for _ in _DATE_KINDS)
        # cg48 fix round (C1): the dates are read off the DOCUMENT projection too, so the key says
        # whether that projection has caught up with the newest dated event - in the same
        # statement. A build between a document's log append and its materialization is then
        # keyed apart from the finished state instead of being served as it.
        try:
            rows = store.query(
                f"SELECT COUNT(*) AS n, COALESCE(MAX(event_id), 0) AS h, "
                f"COALESCE((SELECT last_materialized_event_id FROM projection_state WHERE id = 1), "
                f"0) AS m FROM event_log WHERE kind IN ({marks})".replace("?", "%s"),
                tuple(_DATE_KINDS))
            caught_up = int(rows[0]["m"]) >= int(rows[0]["h"])
        except Exception:  # noqa: BLE001 - a store without the projection watermark
            rows = store.query(
                f"SELECT COUNT(*) AS n, COALESCE(MAX(event_id), 0) AS h FROM event_log "
                f"WHERE kind IN ({marks})".replace("?", "%s"), tuple(_DATE_KINDS))
            caught_up = True
        got = ("dates", int(rows[0]["n"]), int(rows[0]["h"]), base[2] if len(base) > 2 else 0,
               caught_up)
    except Exception:  # noqa: BLE001
        return base
    try:
        store._docdates_sig_memo = (base, got)
    except Exception:  # noqa: BLE001
        pass
    return got


def _bundle(store) -> Tuple[Dict[str, Optional[Dict[str, Any]]], Dict[str, Any]]:
    sig = _dates_sig(store)
    with _LOCK:
        hit = getattr(store, "_docdates_cache", None)
        if hit is not None and hit[0] == sig and sig != (-1, -1):
            return hit[2], hit[3]
    if sig == (-1, -1):
        return _build(store)
    # cg156: one compute at a time; callers that missed together share it
    from .. import lastgood
    return lastgood.flight(store, "docdates", lambda: _build(store))


def _compute(store, docs, memo) -> Tuple[Dict[str, Optional[Dict[str, Any]]], Dict[str, Any]]:
    try:
        folded = fold_events(_events(store))
    except Exception:  # noqa: BLE001 - a store without the log table simply has no events
        folded = {}
    setting = _setting(store, folded, docs, memo)
    start = int(setting.get("start_month") or 1)
    out: Dict[str, Optional[Dict[str, Any]]] = {}
    for d in docs:
        st = folded.get(d["doc_id"])
        if st and (st.get("user") or st.get("auto_seen")):
            out[d["doc_id"]] = _current(st, d, start)
        else:   # resolved from the text: remembered per document version
            import copy
            out[d["doc_id"]] = copy.deepcopy(_memo(memo, "cur", d, start,
                                                   lambda d=d: _current(None, d, start)))
    if memo is not None and memo.rows is not None and memo.idents is not None \
            and not memo.untrusted:
        # superseded or removed documents, and the other fiscal starts, leave the memo (not while
        # a document's newer event is waiting for its rows: its entry is the one still current)
        ids = memo.idents
        memo.prune(lambda k: k[2][0] == "h" or (k[1] in ids and k[2][1] == ids[k[1]]
                                                and (k[0] != "cur" or k[4] == start)))
    return out, setting


def _build_uncached(store) -> Tuple[Dict[str, Optional[Dict[str, Any]]], Dict[str, Any]]:
    """The full compute (every text read, nothing remembered): what `_build` must equal."""
    return _compute(store, list(store.current_documents()), None)


def _build(store) -> Tuple[Dict[str, Optional[Dict[str, Any]]], Dict[str, Any]]:
    sig = _dates_sig(store)
    with _LOCK:
        hit = getattr(store, "_docdates_cache", None)
        if hit is not None and hit[0] == sig and sig != (-1, -1):
            return hit[2], hit[3]
    import time as _t
    _t0 = _t.monotonic()
    # s6c: the documents' ids and sources only; a text is read for a version not remembered
    memo = DocMemo(store, "_docdates_doc_memo", memo_consts())
    out, setting = _compute(store, _docs(store, memo), memo)
    start = int(setting.get("start_month") or 1)
    try:
        from .. import enginelog
        enginelog.recompute("docdates", _t.monotonic() - _t0, "log_moved")
    except Exception:  # noqa: BLE001
        pass
    with _LOCK:
        try:
            store._docdates_cache = (sig, start, out, setting)
        except Exception:  # noqa: BLE001
            pass
    return out, setting


def dates(store) -> Dict[str, Optional[Dict[str, Any]]]:
    """{doc_id: date-in-force | None} for every CURRENT document (a redacted one is absent)."""
    got = _bundle(store)[0]
    earned = getattr(store, "_earned_periods", None)
    if not earned:
        return got
    out = got
    for did, d in earned.items():             # cg332: a period re-reading earned dates a document with no date of its own
        if did in got and not got[did]:
            if out is got:
                out = dict(got)
            out[did] = d
    return out


def cached_dates(store) -> Tuple[Optional[Dict[str, Optional[Dict[str, Any]]]], bool]:
    """cg341: (dates, current) from what is ALREADY in memory, never built here: `dates` is None when
    this process has not folded them yet; `current` says the cache is for the log as it is now. The
    shape of `dates` (earned periods laid over) is the one `dates()` returns."""
    with _LOCK:
        hit = getattr(store, "_docdates_cache", None)
    if hit is None:
        return None, False
    got = hit[2]
    try:
        current = hit[0] == _dates_sig(store) and hit[0] != (-1, -1)
    except Exception:  # noqa: BLE001
        current = False
    earned = getattr(store, "_earned_periods", None)
    if earned:
        out = got
        for did, d in earned.items():
            if did in got and not got[did]:
                if out is got:
                    out = dict(got)
                out[did] = d
        got = out
    return got, current


def fiscal_setting(store) -> Dict[str, Any]:
    """The memory's fiscal-year start in force (`fiscal.resolve_setting`'s shape)."""
    return _bundle(store)[1]


def date_of(store, doc_id: str) -> Optional[Dict[str, Any]]:
    return dates(store).get(doc_id)


def interval(store, doc_id: str) -> Optional[Tuple[int, int]]:
    """(from_month, to_month) — the shape `autonomy.timescope.document_date` returns."""
    d = date_of(store, doc_id)
    return (int(d["from_month"]), int(d["to_month"])) if d else None


def sort_key(d: Optional[Dict]) -> Optional[Tuple[int, int, str]]:
    """Newer sorts HIGHER: (to_month, from_month, day)."""
    if not d:
        return None
    return (int(d["to_month"]), int(d["from_month"]), d.get("day") or "")
