"""The `observation` table: a projection of `observation` events, indexed by slot.

A SLOT is (subject_id, measure, period, basis). Rules, all functions of the log in event order
(so a replay and an incremental apply agree):
  * the same observation twice (same text as given, value and source span) is one row;
  * supersession is a function of the SET of rows in a slot, never of arrival order. A row is
    retired by another row of its slot when that row is (a) a LATER READING of the same document
    version by the same extractor (re-extraction replaces, never self-conflicts), (b) from a NEWER
    version of the same document (`document_version.ordinal`, else `doc_as_of`), (c) from a NEWER
    member of the same document family (A2 `families`), or (d) from a document it lists in
    `supersedes` (the writer's declaration; family order wins over it). Retired rows are kept:
    `superseded_by` names the row that replaced them (history). Document order comes from an
    injectable RESOLVER (`resolver_for`): `family(doc_id) -> (family_id, rank) | None` and
    `version(doc_id, version_id) -> sortable | None`; tests set `store._obs_resolver`;
  * applying an observation only RECORDS it and marks its slot dirty. Dirty slots are resolved
    ONCE at the end of each incremental batch (and every slot at the end of a replay) by
    `finish_batch`, from a FRESH families snapshot taken after the whole batch is loaded: family
    order is a derived fact, and deriving it mid-batch would see a projection missing the
    batch's later documents. Replay is therefore a pure function of the log. `observation_order`
    remembers the (family, rank) each document had when its slots were last resolved, so a batch
    that changes family membership or rank (a join, a split, re-dating, a bridging document)
    re-resolves the slots of the documents that moved;
  * `extractor` is a stable PATH name (`table`, `prose`, `gliner`); a trailing version
    (`gliner@2`, `gliner:2`) is ignored, so an extractor upgrade re-reads and never self-conflicts;
  * a subject recorded against an ALIAS key's minted id is re-pointed only by a full replay (the
    incremental path follows merges, not aliases): writers resolve through the engine first;
  * two LIVE rows in one slot with different values are a conflict (read side, see service) —
    except PARTS: rows of one document version and extractor that carry different `part`s (the
    lines of a schedule that name one subject twice) are SIBLINGS: neither retires the other, and
    they are one READING of the slot (`readings`), never a conflict among themselves;
  * different periods are a time series, never a conflict;
  * the SLOT is DERIVED (A5, `slot.py`): the event carries the measure / period as the source
    said them (kept in `measure_raw` / `period_raw`) and the projection normalises them under
    the fiscal-year start in force and the document's as-of date. `observation_state` records
    the signature (fiscal start + normaliser version) the rows were derived under; a batch that
    moves it (a `fiscal_year_set`, a document stating its fiscal year, a new dictionary)
    re-derives every row at its end and resolves the slots rows left and joined, so a setting
    changed after ingest re-slots what was already stored, and replay == incremental.
Created lazily (CREATE TABLE IF NOT EXISTS), like the table projections: no migration number.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from typing import Any, Dict, List, Optional

log = logging.getLogger(__name__)

DDL = (
    "CREATE TABLE IF NOT EXISTS observation ("
    " obs_id TEXT PRIMARY KEY, subject_id TEXT NOT NULL, measure TEXT NOT NULL,"
    " period TEXT NOT NULL, basis TEXT NOT NULL, value REAL NOT NULL, unit TEXT, scale TEXT,"
    " currency TEXT, doc_id TEXT NOT NULL, document_version_id TEXT, chunk_id TEXT, cell TEXT,"
    " char_start INTEGER, char_end INTEGER, quote TEXT, doc_as_of TEXT, extractor TEXT,"
    " trust REAL, seq INTEGER NOT NULL DEFAULT 0, superseded_by TEXT, supersedes TEXT,"
    " measure_label TEXT, period_label TEXT, basis_label TEXT, measure_raw TEXT,"
    " period_raw TEXT, period_rel TEXT)")
ORDER_DDL = ("CREATE TABLE IF NOT EXISTS observation_order ("
             " doc_id TEXT PRIMARY KEY, family_id TEXT, rank INTEGER)")
STATE_DDL = "CREATE TABLE IF NOT EXISTS observation_state (key TEXT PRIMARY KEY, value TEXT)"
EXTRA_COLUMNS = ("supersedes", "measure_label", "period_label", "basis_label", "measure_raw",
                 "period_raw", "period_rel", "part")
INDEXES = (
    "CREATE INDEX IF NOT EXISTS observation_slot ON observation (subject_id, measure, period, basis)",
    "CREATE INDEX IF NOT EXISTS observation_doc ON observation (doc_id)")


def ensure_schema(conn) -> None:
    conn.execute(DDL)
    conn.execute(ORDER_DDL)
    conn.execute(STATE_DDL)
    have = {r[1] for r in conn.execute("PRAGMA table_info(observation)")}
    added = False
    for col in EXTRA_COLUMNS:           # a table created before these columns existed
        if col not in have:
            conn.execute(f"ALTER TABLE observation ADD COLUMN {col} TEXT")
            added = True
    if added and "measure_raw" not in have:
        # rows materialized before slots were derived hold the text as given: that IS the raw
        # text; forgetting the signature re-derives them at the next batch end
        conn.execute("UPDATE observation SET measure_raw=measure, period_raw=period "
                     "WHERE measure_raw IS NULL")
        conn.execute("DELETE FROM observation_state")
    for ddl in INDEXES:
        conn.execute(ddl)


def reset(conn) -> None:
    """Empty the projection (start of a full replay, and a test reset)."""
    ensure_schema(conn)
    conn.execute("DELETE FROM observation")
    conn.execute("DELETE FROM observation_order")
    conn.execute("DELETE FROM observation_state")


def state(conn) -> Optional[str]:
    """The signature the stored rows were derived under (None: unknown)."""
    try:
        r = conn.execute("SELECT value FROM observation_state WHERE key='derived'").fetchone()
    except Exception:  # noqa: BLE001 - a read-only handle on a memory without the table
        return None
    return r[0] if r else None


def state_fy(conn) -> Optional[int]:
    s = state(conn)
    m = re.match(r"fy=(\d+);", s or "")
    return int(m.group(1)) if m else None


def _save_state(conn, sig: Optional[str]) -> None:
    if sig is None:
        conn.execute("DELETE FROM observation_state WHERE key='derived'")
    else:
        conn.execute("INSERT INTO observation_state (key, value) VALUES ('derived', ?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (sig,))


def settings(store, fresh: bool):
    """(fiscal-year start, {doc_id: as-of}) in force: what a slot is derived under. `fresh`:
    from the finished projection (the document-dates caches key on the log, so one filled
    mid-build is stale: dropped first, as `families.fresh` does). Otherwise the cache, which is
    current whenever the batch holds no document / date / fiscal event (its signature counts
    only those, and the last batch that did re-read it fresh). A failure is logged and reads as
    a January year with no dates."""
    if fresh:
        for attr in ("_docdates_cache", "_docdates_sig_memo"):
            try:
                setattr(store, attr, None)
            except Exception:  # noqa: BLE001
                pass
    from .slot import as_of_text
    try:
        from ..docdates import fold as _fold
        fy = int(_fold.fiscal_setting(store).get("start_month") or 1)
    except Exception:  # noqa: BLE001 - deriving must never block a batch; but never silently
        log.warning("observations: could not read the fiscal-year setting; periods are read "
                    "with a January year until it can be read", exc_info=True)
        return 1, {}
    try:
        dates = {d: a for d, a in ((d, as_of_text(v)) for d, v in _fold.dates(store).items()) if a}
    except Exception:  # noqa: BLE001
        log.warning("observations: could not read the document dates; relative periods use the "
                    "writer's doc_as_of", exc_info=True)
        dates = {}
    return fy, dates


def fresh_fy(store) -> int:
    return settings(store, True)[0]


# rows examined by `rederive` (a test reads it to prove a batch touched only what it must)
stats = {"rederived": 0}

# event kinds that can change ONE document's date (the documents they name are re-derived);
# `fiscal_year_set` re-derives every row
_DATED_KINDS = frozenset({"document", "document_version_created", "chunk_set_created",
                          "document_dated", "table_extracted"})


def touched(events):
    """(doc ids a batch's events could re-date, whether it holds a fiscal setting)."""
    docs, fiscal = set(), False
    for ev in events:
        kind = ev.get("kind")
        if kind == "fiscal_year_set":
            fiscal = True
        elif kind in _DATED_KINDS:
            p = ev.get("payload")
            if isinstance(p, str):
                try:
                    p = json.loads(p)
                except ValueError:
                    p = None
            if isinstance(p, dict) and p.get("doc_id"):
                docs.add(p["doc_id"])
    return docs, fiscal


def rederive(conn, fy: int, dates=None, obs_ids=None, doc_ids=None) -> set:
    """Re-derive the slots of every row (or of `obs_ids` and the rows of `doc_ids`) under `fy`
    and the document dates. Returns the slots rows left and joined."""
    from .slot import Deriver
    d = Deriver(fy, dates)
    moved: set = set()
    sql = ("SELECT obs_id, subject_id, measure, period, basis, period_rel, measure_raw,"
           " period_raw, basis_label, doc_as_of, doc_id FROM observation")
    if obs_ids is not None or doc_ids is not None:
        ids = set(obs_ids or ())
        docs = sorted(doc_ids or ())
        for i in range(0, len(docs), 500):
            chunk = docs[i:i + 500]
            ids.update(r[0] for r in conn.execute(
                f"SELECT obs_id FROM observation WHERE doc_id IN ({','.join('?' * len(chunk))})",
                chunk))
        ids = sorted(ids)
        if not ids:
            return moved
        rows = []
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            rows += conn.execute(sql + f" WHERE obs_id IN ({','.join('?' * len(chunk))})",
                                 chunk).fetchall()
    else:
        rows = conn.execute(sql).fetchall()
    stats["rederived"] += len(rows)
    for oid, sid, m, p, b, rel, mraw, praw, blab, as_of, doc in rows:
        nm, np_, nrel = d(mraw if mraw is not None else m, praw if praw is not None else p, b,
                          blab, as_of, doc)
        if (nm, np_, nrel) != (m, p, rel):
            conn.execute("UPDATE observation SET measure=?, period=?, period_rel=? WHERE obs_id=?",
                         (nm, np_, nrel, oid))
            moved.add((sid, m, p, b))
            moved.add((sid, nm, np_, b))
    return moved


def obs_id(p: Dict[str, Any]) -> str:
    """Content address of one observation: its subject, measure / period text AS GIVEN, basis,
    value and exact source span — never the derived slot, so a setting change keeps every id."""
    s = p["source"]
    key = [p["subject_id"], p["measure"], p["period"], p["basis"], float(p["value"]), p.get("unit"),
           s["doc_id"], s.get("document_version_id"), s.get("chunk_id"), s.get("cell"),
           s.get("char_start"), s.get("char_end")]
    if p.get("part"):                   # only when present: every id written before it is unchanged
        key.append(["part", p["part"]])
    return "ob_" + hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()[:20]


def follow_merged(conn, subject_id: str) -> str:
    seen = set()
    while subject_id not in seen:
        seen.add(subject_id)
        row = conn.execute("SELECT entity_id FROM entity_identifier WHERE source='merged_into' "
                           "AND source_id=?", (subject_id,)).fetchone()
        if not row:
            break
        subject_id = row[0]
    return subject_id


def _subject(store, conn, subject_id: str, ctx) -> str:
    """The surviving id of a subject merged away BEFORE this event (later merges are folded by
    `rewire_subject` / the end-of-replay pass)."""
    if ctx.get("mode") == "replay":
        return store._follow(subject_id, ctx.get("redirect") or {})
    return follow_merged(conn, subject_id)


class Resolver:
    """Document order, from the store: family rank (A2) and the version ordinal. The families
    snapshot is taken lazily, once per resolver (= once per batch), from the finished projection."""

    def __init__(self, store, conn):
        self.store, self.conn = store, conn
        self._snap = None
        self.snapshots = 0

    def family(self, doc_id):
        try:
            if self._snap is None:
                from ..families import fold as FF
                self._snap = FF.fresh(self.store)
                self.snapshots += 1
            fid = (self._snap.get("of") or {}).get(doc_id)
            return (fid, (self._snap.get("rank") or {}).get(doc_id, 0)) if fid else None
        except Exception:  # noqa: BLE001 - families decorate; no family means no family order
            return None

    def version(self, doc_id, version_id):
        try:
            r = self.conn.execute("SELECT ordinal FROM document_version WHERE document_version_id=?",
                                  (version_id,)).fetchone()
            return r[0] if r else None
        except Exception:  # noqa: BLE001
            return None


def resolver_for(store, conn):
    return getattr(store, "_obs_resolver", None) or Resolver(store, conn)


def extractor_path(extractor) -> str:
    """`gliner@2` / `Gliner:2` -> `gliner`: the extraction path, without its version."""
    return re.split(r"[@:]", str(extractor or ""), maxsplit=1)[0].strip().casefold()


def _newer(resolver, a, b) -> bool:
    """Is row `b` from a strictly newer version of the same document than row `a`?"""
    va = resolver.version(a["doc_id"], a["document_version_id"])
    vb = resolver.version(b["doc_id"], b["document_version_id"])
    if va is not None and vb is not None and va != vb:
        return vb > va
    if a["doc_as_of"] and b["doc_as_of"] and a["doc_as_of"] != b["doc_as_of"]:
        return b["doc_as_of"] > a["doc_as_of"]
    return False


def siblings(a, b) -> bool:
    """Are rows `a` and `b` two LINES of one source (different `part`s of one document version, read
    by one extractor)? Siblings never retire each other."""
    return bool(a.get("part")) and bool(b.get("part")) and a["part"] != b["part"] \
        and a["doc_id"] == b["doc_id"] and a["document_version_id"] == b["document_version_id"] \
        and extractor_path(a["extractor"]) == extractor_path(b["extractor"])


def _dominates(resolver, fam, b, a) -> bool:
    """Does row `b` retire row `a` (same slot)?"""
    if a["doc_id"] == b["doc_id"]:
        if a["document_version_id"] == b["document_version_id"]:
            if siblings(a, b):
                return False
            return extractor_path(a["extractor"]) == extractor_path(b["extractor"]) and (b["seq"], b["obs_id"]) > (a["seq"], a["obs_id"])
        return a["document_version_id"] is not None and b["document_version_id"] is not None \
            and _newer(resolver, a, b)
    fa, fb = fam(a["doc_id"]), fam(b["doc_id"])
    if fa and fb and fa[0] == fb[0]:
        return fb[1] > fa[1]
    sup_b = json.loads(b["supersedes"]) if b["supersedes"] else []
    sup_a = json.loads(a["supersedes"]) if a["supersedes"] else []
    return a["doc_id"] in sup_b and b["doc_id"] not in sup_a


def resolve_slot(conn, resolver, subject_id, measure, period, basis, cache=None) -> None:
    """Recompute `superseded_by` for one slot from its rows alone."""
    cur = conn.execute(
        "SELECT obs_id, doc_id, document_version_id, extractor, seq, doc_as_of, supersedes,"
        " superseded_by, part FROM observation WHERE subject_id=? AND measure=? AND period=? AND basis=?"
        " ORDER BY seq, obs_id", (subject_id, measure, period, basis))
    names = [c[0] for c in cur.description]
    rs = [dict(zip(names, r)) for r in cur.fetchall()]
    if len(rs) < 2:
        for r in rs:
            if r["superseded_by"]:
                conn.execute("UPDATE observation SET superseded_by=NULL WHERE obs_id=?", (r["obs_id"],))
        return
    cache = {} if cache is None else cache

    def fam(d):
        if d not in cache:
            cache[d] = resolver.family(d)
        return cache[d]
    doms = {a["obs_id"]: [b for b in rs if b is not a and _dominates(resolver, fam, b, a)] for a in rs}
    live = {a["obs_id"] for a in rs if not doms[a["obs_id"]]}
    if not live:                    # a cycle of declarations: the latest row stands
        live = {rs[-1]["obs_id"]}
    for a in rs:
        want = None
        if a["obs_id"] not in live:
            ds = doms[a["obs_id"]]
            want = min(ds, key=lambda b: (b["seq"], b["obs_id"]))["obs_id"] if ds else rs[-1]["obs_id"]
        if want != a["superseded_by"]:
            conn.execute("UPDATE observation SET superseded_by=? WHERE obs_id=?", (want, a["obs_id"]))


_DOC_KINDS = frozenset({"document", "document_version_created", "chunk_set_created",
                        "family_override", "document_dated", "fiscal_year_set", "table_extracted"})


def moves_documents(kinds) -> bool:
    """Can a batch of these event kinds change a document's family or rank?"""
    return bool(_DOC_KINDS.intersection(kinds))


def finish_batch(conn, store, dirty=(), check_order: bool = False, full: bool = False,
                 new=None, touched=None) -> None:
    """Resolve, once, the slots a batch touched: `dirty` (slots that received or lost a row), and
    when `check_order` (the batch holds a document / family / date event) or `full` (a replay) the
    slots of every document whose family or rank moved since its slots were last resolved. All
    from one families snapshot, taken here, after the batch is completely loaded.

    First, the slots themselves: when the derivation signature (fiscal start in force +
    normaliser version) differs from the one the rows were derived under — always on a replay,
    and whenever a batch could move the fiscal start (`check_order`) — every row is re-derived
    and the slots rows left or joined are resolved too.

    WHICH ROWS: every row on a replay, an unknown signature, a new normaliser VERSION, or a
    fiscal start that moved (a `fiscal_year_set`, or a document that states one); otherwise a
    batch that could re-date documents (`check_order`; `touched` = the doc ids its events
    name) re-derives the rows of those documents against their current dates, and every batch
    the rows it inserted (`new`: their `apply` was provisional). A re-dated document can move
    only its own rows; a fiscal change re-dates documents, and moves everything."""
    if not full and not dirty and not check_order:
        return
    ensure_schema(conn)
    if conn.execute("SELECT 1 FROM observation LIMIT 1").fetchone() is None:
        if check_order or full:
            _save_state(conn, None)     # the setting may have moved: read it when rows arrive
        return
    from .slot import signature
    stored = state(conn)
    new = set(new or ())
    moved: set = set()
    from .slot import VERSION
    docs, fiscal = touched if touched is not None else (None, False)
    everything = full or stored is None or not stored.endswith(f";v={VERSION}") or fiscal \
        or (check_order and docs is None)
    if everything:
        fy, dates = settings(store, True)
        moved = rederive(conn, fy, dates)
    elif check_order:
        fy, dates = settings(store, True)
        if fy != state_fy(conn):
            moved = rederive(conn, fy, dates)
        elif docs or new:
            moved = rederive(conn, fy, dates, new, docs)
    elif new:
        fy, dates = settings(store, False)
        moved = rederive(conn, fy, dates, new)
    else:
        fy = state_fy(conn) or 1
    _save_state(conn, signature(fy))
    resolver = resolver_for(store, conn)
    cache: Dict[str, Any] = {}

    def fam(d):
        if d not in cache:
            cache[d] = resolver.family(d)
        return cache[d]
    slots = set(tuple(x) for x in dirty) | moved
    if full:
        slots = {tuple(r) for r in conn.execute(
            "SELECT DISTINCT subject_id, measure, period, basis FROM observation")}
    if check_order and not full:
        old = {r[0]: (r[1], r[2]) for r in conn.execute(
            "SELECT doc_id, family_id, rank FROM observation_order")}
        for (d,) in conn.execute("SELECT DISTINCT doc_id FROM observation").fetchall():
            f = fam(d)
            if old.get(d, "unseen") != ((f[0], f[1]) if f else (None, None)):
                slots.update(tuple(r) for r in conn.execute(
                    "SELECT DISTINCT subject_id, measure, period, basis FROM observation "
                    "WHERE doc_id=?", (d,)))
    for slot in sorted(slots):
        resolve_slot(conn, resolver, *slot, cache=cache)
    for d, f in cache.items():          # remember the order the slots were resolved under
        conn.execute("INSERT INTO observation_order (doc_id, family_id, rank) VALUES (?,?,?) "
                     "ON CONFLICT(doc_id) DO UPDATE SET family_id=excluded.family_id, "
                     "rank=excluded.rank", (d, f[0] if f else None, f[1] if f else None))
    conn.execute("DELETE FROM observation_order WHERE doc_id NOT IN "
                 "(SELECT doc_id FROM observation)")


def resolve_all(conn, store) -> None:
    """Re-resolve every slot (end of a full replay)."""
    finish_batch(conn, store, full=True)


def apply(store, conn, ev, ctx) -> None:
    """Materialize one `observation` event."""
    p = ev["payload"]
    ensure_schema(conn)
    oid = obs_id(p)
    if "obs_derive" not in ctx:         # provisional: the signature in force before this batch;
        from .slot import Deriver       # `finish_batch` re-derives every row if it moved
        ctx["obs_derive"] = Deriver(state_fy(conn) or 1)
    s = p["source"]
    subject = _subject(store, conn, p["subject_id"], ctx)
    seq = int(ev.get("event_id") or 0)
    sup = json.dumps(sorted(set(p["supersedes"]))) if p.get("supersedes") else None
    have = conn.execute("SELECT subject_id, seq, extractor, supersedes, measure, period, basis "
                        "FROM observation WHERE obs_id=?", (oid,)).fetchone()
    if have:
        # The same observation again: a re-run that reads the same value. It is the LATEST reading
        # of its extractor (so it replaces a different value read in between), and a new
        # `supersedes` declaration is kept.
        if extractor_path(have[2]) == extractor_path(p.get("extractor")) and seq > have[1]:
            conn.execute("UPDATE observation SET seq=? WHERE obs_id=?", (seq, oid))
        if sup and sup != have[3]:
            merged = sorted(set(json.loads(have[3] or "[]")) | set(json.loads(sup)))
            conn.execute("UPDATE observation SET supersedes=? WHERE obs_id=?", (json.dumps(merged), oid))
        subject, slot = have[0], (have[0], have[4], have[5], have[6])
    else:
        scale = p.get("scale")
        m, per, rel = ctx["obs_derive"](p["measure"], p["period"], p["basis"], p.get("basis_label"),
                                        p.get("doc_as_of"), s["doc_id"])
        conn.execute(
            "INSERT INTO observation (obs_id, subject_id, measure, period, basis, value, unit, scale,"
            " currency, doc_id, document_version_id, chunk_id, cell, char_start, char_end, quote,"
            " doc_as_of, extractor, trust, seq, supersedes, measure_label, period_label, basis_label,"
            " measure_raw, period_raw, period_rel, part)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (oid, subject, m, per, p["basis"], float(p["value"]), p.get("unit"),
             None if scale is None else str(scale), p.get("currency"), s["doc_id"],
             s.get("document_version_id"), s.get("chunk_id"), s.get("cell"), s.get("char_start"),
             s.get("char_end"), s.get("quote"), p.get("doc_as_of"), p.get("extractor"),
             p.get("trust"), seq, sup, p.get("measure_label") or p["measure"],
             p.get("period_label") or p["period"], p.get("basis_label") or p["basis"],
             p["measure"], p["period"], rel, p.get("part")))
        slot = (subject, m, per, p["basis"])
        if ctx.get("obs_new") is not None:
            ctx["obs_new"].add(oid)
    dirty = ctx.get("obs_dirty")            # resolved once, at the end of the batch (`finish_batch`)
    if dirty is not None:
        dirty.add(slot)


def rewire_subject(conn, loser: str, winner: str, store=None, dirty=None) -> None:
    """A merge folded `loser` into `winner`: its observations now describe the winner, and the
    slots they join are resolved again (twins that held v1 and v2 of one document)."""
    ensure_schema(conn)
    slots = conn.execute("SELECT DISTINCT measure, period, basis FROM observation WHERE subject_id=?",
                         (loser,)).fetchall()
    if not slots:
        return
    conn.execute("UPDATE observation SET subject_id=? WHERE subject_id=?", (winner, loser))
    if dirty is not None:               # resolved at the end of the batch
        dirty.update((winner, m, per, b) for m, per, b in slots)
        return
    finish_batch(conn, store, {(winner, m, per, b) for m, per, b in slots})


def rewire_all(conn, fix) -> None:
    """End of a full replay: re-point every subject through `fix` (alias + merge, final state).
    The caller then runs `resolve_all`."""
    ensure_schema(conn)
    for (sid,) in conn.execute("SELECT DISTINCT subject_id FROM observation").fetchall():
        new = fix(sid)
        if new != sid:
            conn.execute("UPDATE observation SET subject_id=? WHERE subject_id=?", (new, sid))


def rows(conn, subject_id: str, measure: Optional[str] = None, period: Optional[str] = None,
         basis: Optional[str] = None, include_superseded: bool = False,
         limit: int = 500, period_rel: Optional[str] = None) -> List[Dict[str, Any]]:
    """`period_rel`: also match every row whose period was read from that relative phrase
    ("LTM": each anchored LTM window and each document's unanchored one)."""
    # no ensure_schema: readers hold a read-only handle; a missing table is "no observations"
    where, args = ["subject_id=?"], [subject_id]
    for col, v in (("measure", measure), ("period", period), ("basis", basis)):
        vs = sorted({x for x in v if x}) if isinstance(v, (list, tuple, set, frozenset)) \
            else ([v] if v else [])                       # a normalised form AND its raw spelling
        if not vs:
            continue
        cond = f"{col} IN ({','.join('?' * len(vs))})"
        if col == "period" and period_rel:
            cond = f"({cond} OR period_rel=?)"
            vs = vs + [period_rel]
        where.append(cond)
        args.extend(vs)
    if not include_superseded:
        where.append("superseded_by IS NULL")
    cur = conn.execute(
        "SELECT * FROM observation WHERE " + " AND ".join(where) +
        " ORDER BY measure, period, basis, seq, obs_id LIMIT ?", (*args, int(limit)))
    names = [c[0] for c in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def _additive(measure: Optional[str]) -> bool:
    """Do the lines of one source ADD UP to the subject's figure for this measure? Money and counts
    do (two fee lines of one service are its fee); a duration, a rate or a ratio does not."""
    from . import measures as MS
    h = MS.hints(measure or "")
    return bool(h.get("currency")) or h.get("unit") == "count"


def readings(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The live rows of ONE slot as READINGS: every row on its own, except that the sibling PARTS
    of one document version and extractor (`siblings`) are one reading. A reading's `value` is the
    row's value; for parts, their sum when the measure is additive, the common value when they all
    agree, else None (several lines that are each true — no single figure to compare). Two
    readings with different non-None values are what a conflict is; parts never conflict among
    themselves. Each reading: {value, rows, parts}."""
    out: List[Dict[str, Any]] = []
    groups: Dict[tuple, Dict[str, Any]] = {}
    for r in rows:
        if r.get("part"):
            k = (r.get("doc_id"), r.get("document_version_id"), extractor_path(r.get("extractor")))
            g = groups.get(k)
            if g is None:
                g = groups[k] = {"value": None, "rows": [], "parts": True}
                out.append(g)
            g["rows"].append(r)
        else:
            out.append({"value": r.get("value"), "rows": [r], "parts": False})
    for g in groups.values():
        vals = [float(x["value"]) for x in g["rows"] if x.get("value") is not None]
        if len(g["rows"]) == 1:
            g["value"] = vals[0] if vals else None
            g["parts"] = False
        elif vals and _additive(g["rows"][0].get("measure")):
            g["value"] = round(sum(vals), 9)
        elif vals and len(set(vals)) == 1:
            g["value"] = vals[0]
    return out


def reading_values(rows: List[Dict[str, Any]]) -> set:
    """The distinct comparable values of a slot's live rows (`readings`): more than one is a
    conflict."""
    return {g["value"] for g in readings(rows) if g["value"] is not None}


def dump(conn) -> List[tuple]:
    """Every row in a canonical order — what the replay/incremental equivalence test compares."""
    ensure_schema(conn)
    return [tuple(r) for r in conn.execute("SELECT * FROM observation ORDER BY obs_id")]
