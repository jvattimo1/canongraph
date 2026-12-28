"""What changed — the per-import digest (cg49, docs/cg2/DIGEST_R1.md).

When documents land, say what is NEW, what CHANGED against what the memory already held and what
now CONFLICTS, every figure cited. A read: nothing here writes, and no new event kind exists.

THE UNIT. An ARRIVAL is the first event of a document version (`document_version_created`, else
`document` for a store that records no versions). Arrivals whose log timestamps are at most
`IMPORT_GAP_S` apart are one IMPORT (a folder drop, a watch sweep); its id is `imp:<first event
id>`. The BASELINE of an import is every document whose (first) arrival precedes the import's
first arrival event. Arrival ORDER — never when extraction happened to finish — decides "before",
so the change set of an import is a function of the log: it is the same after a rebuild.

THE CHANGE SET (all from projections of the log, model-free):
  documents     new, or a new version of one the memory held (same document, or its family)
  changed       a figure the baseline held that the import restates differently: an
                observation row of the baseline retired by one of the import (`superseded_by`),
                or a conflicts-index finding whose newer side is the import's (`change_over_time`)
  conflicts     conflicts-index findings with a side in the import and the other in the import
                or the baseline, verdict `conflict`, not resolved — its class (K1) in words
  new figures   observation rows of the import in slots the baseline never held
  new things    graph nodes whose earliest evidence is the import's
  agree         findings that restate a baseline value (a count)

RANKING (one score over every line): an open conflict 3 + materiality; a changed figure 2 + the
relative change (capped); an explained disagreement 1.5 + materiality; a new figure 1; a new
thing 0.5. WORDING: plain sentences, every figure with `(document, date, locator)`; no pipeline
words (`_JARGON` is the test's list).
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

IMPORT_GAP_S = 600
ARRIVAL_KINDS = ("document_version_created", "document")
MAX_LINES = 25
NEW_FIGURE_LINES = 4      # new figures shown as lines; the rest are counted

# words a person should never read in a digest line (tests/test_cg49_what_changed.py)
_JARGON = ("observation", "slot", "claim", "spine", "k1", "event", "projection", "extractor",
           "chunk", "verdict", "doc_id", "entity_id", "aspect")


# ── arrivals and imports ─────────────────────────────────────────────────────────────────────

def _payload(p) -> Dict[str, Any]:
    if isinstance(p, dict):
        return p
    try:
        return json.loads(p or "{}")
    except ValueError:
        return {}


def _ts(s: Optional[str]) -> Optional[float]:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _iso(ts: Optional[str]) -> Optional[str]:
    """The log's "YYYY-MM-DD HH:MM:SS" (UTC) as ISO 8601 with its zone (every browser parses it)."""
    if not ts:
        return ts
    t = str(ts).strip().replace(" ", "T")
    return t if t.endswith("Z") or "+" in t[10:] else t + "Z"


def arrivals(store) -> List[Dict[str, Any]]:
    """Every document version's arrival, in log order: `{event_id, ts, doc_id, version_id,
    ordinal, source}`. A store that records versions gives one per version; otherwise one per
    `document` event whose text changed (a re-ingest of the same text is not an arrival).

    cg163: this read the payload of EVERY `document` event - each carries the document's whole
    text - and every current document's text, on each recompute of What changed (270 s during an
    800-document import). The versions are read first; a `document` event's text is read only
    for a document that has no version rows (an older store), and liveness is the id column."""
    rows = store.query("SELECT event_id, ts, kind, payload FROM event_log WHERE "
                       "kind = 'document_version_created' ORDER BY event_id")
    versioned: Set[str] = set()
    out: List[Dict[str, Any]] = []
    seen_v: Set[Tuple[str, str]] = set()
    for r in rows:
        p = _payload(r["payload"])
        did, vid = p.get("doc_id"), p.get("document_version_id")
        if not did or (did, vid) in seen_v:
            continue
        seen_v.add((did, vid))
        versioned.add(did)
        out.append({"event_id": r["event_id"], "ts": r["ts"], "doc_id": did, "version_id": vid,
                    "ordinal": p.get("ordinal"), "source": p.get("source") or did})
    try:
        live = {r["doc_id"] for r in store.query("SELECT doc_id FROM document")}
    except Exception:  # noqa: BLE001
        live = None
    # cg263: a `document` event matters only for a LIVE document that has no version rows (an
    # older store): the arrivals of any other document are dropped below (not live) or never read
    # (versioned). `json_extract(payload, '$.doc_id')` makes SQLite parse every document event,
    # each carrying the document's whole text, to find which those are: when every live document
    # is versioned there are none, so the scan is skipped (identical result).
    if live is not None and live <= versioned:
        need: List[int] = []
    else:
        heads = store.query("SELECT event_id, json_extract(payload, '$.doc_id') AS did FROM "
                            "event_log WHERE kind = 'document' ORDER BY event_id")
        need = [r["event_id"] for r in heads if r["did"] and r["did"] not in versioned]
    last_text: Dict[str, str] = {}
    counts: Dict[str, int] = {}
    for a in out:
        counts[a["doc_id"]] = counts.get(a["doc_id"], 0) + 1
    for i in range(0, len(need), 500):
        part = need[i:i + 500]
        got = store.query("SELECT event_id, ts, payload FROM event_log WHERE event_id IN (%s) "
                          "ORDER BY event_id" % ",".join("?" for _ in part), tuple(part))
        for r in got:
            p = _payload(r["payload"])
            did = p.get("doc_id")
            if not did or did in versioned:
                continue
            text = p.get("text") or ""
            if last_text.get(did) == text:
                continue
            counts[did] = counts.get(did, 0) + 1
            last_text[did] = text
            out.append({"event_id": r["event_id"], "ts": r["ts"], "doc_id": did,
                        "version_id": None, "ordinal": counts[did],
                        "source": p.get("source") or did})
    out.sort(key=lambda a: a["event_id"])
    if live is not None:
        out = [a for a in out if a["doc_id"] in live]
    return out


def imports(arr: Sequence[Dict[str, Any]], gap_s: Optional[float] = None) -> List[Dict[str, Any]]:
    """Arrivals grouped into imports (oldest first): `{id, first_event_id, last_event_id, at,
    arrivals}`. A new import starts when the next arrival is more than `gap_s` after the last."""
    gap = IMPORT_GAP_S if gap_s is None else gap_s
    out: List[Dict[str, Any]] = []
    for a in arr:
        t = _ts(a["ts"])
        cur = out[-1] if out else None
        lt = _ts(cur["arrivals"][-1]["ts"]) if cur else None
        if cur is None or t is None or lt is None or t - lt > gap:
            cur = {"id": f"imp:{a['event_id']}", "first_event_id": a["event_id"],
                   "arrivals": [], "at": _iso(a["ts"])}
            out.append(cur)
        cur["arrivals"].append(a)
        cur["last_event_id"] = a["event_id"]
    return out


# ── the context a change set reads ───────────────────────────────────────────────────────────

class _Ctx:
    """Everything one digest reads, gathered once: documents (names, dates, text for locators),
    chunks for locators, the first arrival of every document."""

    def __init__(self, S, store, arr: Sequence[Dict[str, Any]]):
        self.S, self.s = S, store
        self.first: Dict[str, int] = {}
        for a in arr:
            self.first.setdefault(a["doc_id"], a["event_id"])
        self.docs: Dict[str, Dict[str, Any]] = {}
        try:
            # cg163: names and metadata only, not every document's text: the text a line
            # locator needs is read per quote (`locator`), a call's text per call (`full_text`)
            from canongraph.backends.sqlite_log_store import _decode_extraction_meta
            for d in store.query("SELECT doc_id, source, extraction_meta FROM document"):
                d["extraction_meta"] = _decode_extraction_meta(d.get("extraction_meta"))
                self.docs[d["doc_id"]] = d
        except Exception:  # noqa: BLE001
            pass
        self._text: Dict[Any, Any] = {}
        try:
            from canongraph.docdates import fold as _df
            self.dates = _df.dates(store)
        except Exception:  # noqa: BLE001
            self.dates = {}
        self._chunks: Dict[str, List[Dict[str, Any]]] = {}
        self._names: Dict[str, str] = {}

    # documents
    def full_text(self, doc_id: str) -> str:
        """One document's whole text (a keyed read)."""
        try:
            rows = self.s.query("SELECT text FROM document WHERE doc_id = ?", (doc_id,))
        except Exception:  # noqa: BLE001
            return ""
        return (rows[0]["text"] or "") if rows else ""

    def doc_name(self, doc_id: Optional[str]) -> str:
        d = self.docs.get(doc_id or "") or {}
        src = os.path.basename(str(d.get("source") or doc_id or ""))
        stem, ext = os.path.splitext(src)
        return stem if ext and len(ext) <= 6 else src

    def doc_date(self, doc_id: Optional[str], version_id: Optional[str] = None) -> Optional[str]:
        if version_id:
            got = self.version_dates().get((doc_id, version_id))
            if got:
                return got
        d = self.dates.get(doc_id or "")
        return d.get("display") if isinstance(d, dict) else None

    def version_dates(self) -> Dict[Tuple[str, str], str]:
        """{(doc_id, version id): date display} as the resolver dated each VERSION when it
        arrived — an older version's figure is cited with its own date."""
        if "_vdates" not in self.__dict__:
            out: Dict[Tuple[str, str], str] = {}
            try:
                for r in self.s.query("SELECT payload FROM event_log WHERE kind='document_dated' "
                                      "ORDER BY event_id"):
                    p = _payload(r["payload"])
                    d = p.get("date") if isinstance(p.get("date"), dict) else None
                    if p.get("document_version_id") and d and d.get("display"):
                        out[(p.get("doc_id"), p["document_version_id"])] = d["display"]
            except Exception:  # noqa: BLE001
                pass
            self._vdates = out
        return self._vdates

    def chunks(self, doc_id: str) -> List[Dict[str, Any]]:
        if doc_id not in self._chunks:
            try:
                rows = self.s.query("SELECT chunk_id, char_start, char_end, page, heading_path "
                                    "FROM document_chunk WHERE doc_id=? ORDER BY char_start",
                                    (doc_id,))
            except Exception:  # noqa: BLE001
                rows = []
            self._chunks[doc_id] = [dict(r) for r in rows]
        return self._chunks[doc_id]

    def locator(self, doc_id: str, chunk_id: Optional[str] = None, char_start=None,
                cell: Optional[str] = None) -> Optional[str]:
        got = self._locator(doc_id, chunk_id, char_start, cell)
        # the place, not the heading trail: "p.38", not "p.38 · Section > Subsection > …"
        return got.split(" · ", 1)[0] if got else got

    def _locator(self, doc_id: str, chunk_id: Optional[str] = None, char_start=None,
                 cell: Optional[str] = None) -> Optional[str]:
        if cell and not str(cell).strip().isdigit():
            return str(cell)
        rows = self.chunks(doc_id)
        row = None
        if chunk_id:
            row = next((r for r in rows if r["chunk_id"] == chunk_id), None)
        if row is None and isinstance(char_start, int):
            row = next((r for r in rows if isinstance(r.get("char_start"), int)
                        and isinstance(r.get("char_end"), int)
                        and r["char_start"] <= char_start < r["char_end"]), None)
        if row is None:
            return None
        from canongraph.locators import locator, needs_text, text_upto
        d = self.docs.get(doc_id) or {}
        # a page / slide / sheet comes from the passage; a line or paragraph from the figure's
        # own position when it is known
        at = char_start if isinstance(char_start, int) else row.get("char_start")
        try:
            src = d.get("source") or doc_id
            text = None
            if d and needs_text(src, page=row.get("page"), heading_path=row.get("heading_path")):
                text = text_upto(self.s, doc_id, at, self._text)
            return locator(src, page=row.get("page"),
                           heading_path=row.get("heading_path"), text=text,
                           char_start=at)
        except Exception:  # noqa: BLE001
            return None

    def cite(self, doc_id: str, *, chunk_id=None, char_start=None, char_end=None, cell=None,
             quote: Optional[str] = None, version_id: Optional[str] = None) -> Dict[str, Any]:
        c = {"doc_id": doc_id, "document": self.doc_name(doc_id),
             "date": self.doc_date(doc_id, version_id),
             "locator": self.locator(doc_id, chunk_id, char_start, cell)}
        for k, v in (("chunk_id", chunk_id), ("char_start", char_start), ("char_end", char_end),
                     ("cell", cell)):
            if v is not None:
                c[k] = v
        if quote:
            c["quote"] = " ".join(str(quote).split())[:280]
        return c

    def obs(self, obs_id: Optional[str]) -> Optional[Dict[str, Any]]:
        if not obs_id:
            return None
        try:
            rows = self.s.query("SELECT * FROM observation WHERE obs_id=?", (obs_id,))
        except Exception:  # noqa: BLE001
            return None
        return dict(rows[0]) if rows else None

    # entities
    def name(self, eid: Optional[str]) -> str:
        if not eid:
            return ""
        if eid not in self._names:
            n = None
            try:
                rows = self.s.query("SELECT natural_key, properties FROM entity WHERE entity_id=?",
                                    (eid,))
                if rows:
                    n = (_payload(rows[0]["properties"]) or {}).get("name") or rows[0]["natural_key"]
            except Exception:  # noqa: BLE001
                n = None
            self._names[eid] = str(n or eid.split(":", 1)[-1])
        return self._names[eid]


def possessive(name: str) -> str:
    name = str(name or "").strip()
    if not name:
        return ""
    return name + ("’" if name.endswith("s") else "’s")


def cite_text(c: Optional[Dict[str, Any]]) -> str:
    """"(IT cost plan v2, 12 Mar 2026, p.4)" — the parts that are known."""
    if not c:
        return ""
    parts = [p for p in (c.get("document"), c.get("date"), c.get("locator")) if p]
    return f"({', '.join(parts)})" if parts else ""


# ── measures and values in words ─────────────────────────────────────────────────────────────

_ACRONYMS = {"it", "arr", "mrr", "ebitda", "tsa", "fte", "ftes", "nwc", "capex", "opex", "ltm",
             "ttm", "nrr", "ndr", "arpu", "dso", "tam", "kpi", "r&d", "hc", "qoe", "ev"}


def measure_label(key: Optional[str], given: Optional[str] = None) -> str:
    """The source's own label when there is one, else the dictionary's first phrasing, else the
    key in words ("it_run_rate_cost" -> "IT run-rate cost")."""
    if given and given.strip():
        return " ".join(given.split())
    k = str(key or "").replace("prop:", "")
    base = k.split(":", 1)[0]
    try:
        from canongraph.observations import measures as OM
        for mid, _u, _c, syns in OM._SEED:
            if mid == base and syns:
                first = next((s for s in syns if not s.startswith("=")), None)
                if first and len(first) > 3:
                    k = first + (" (" + k.split(":", 1)[1].replace("_", " ") + ")"
                                 if ":" in k else "")
                    break
    except Exception:  # noqa: BLE001
        pass
    words = re.sub(r"[_:]+", " ", k).split()
    out = [w.upper() if w.lower() in _ACRONYMS else w for w in words]
    text = " ".join(out)
    for a, b in (("run rate", "run-rate"), ("one time", "one-time"), ("one off", "one-off")):
        text = re.sub(rf"\b{a}\b", b, text, flags=re.IGNORECASE)
    return text


def _num(text: Any) -> Optional[float]:
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return float(text)
    try:
        from canongraph.conflicts.normalize import parse_number
        got = parse_number(str(text or ""))
        return float(got["value"]) if got else None
    except Exception:  # noqa: BLE001
        return None


def _money(text: Any) -> bool:
    try:
        from canongraph.conflicts.normalize import parse_number
        got = parse_number(str(text or ""))
        return bool(got and got.get("currency"))
    except Exception:  # noqa: BLE001
        return False


def _direction(old: Optional[float], new: Optional[float]) -> str:
    if old is None or new is None or old == new:
        return "changed from"
    return "up from" if new > old else "down from"


def _rel_change(old: Optional[float], new: Optional[float]) -> float:
    if old is None or new is None:
        return 0.0
    den = max(abs(old), abs(new))
    return abs(new - old) / den if den else 0.0


_SCALE = {"thousand": 1e3, "thousands": 1e3, "k": 1e3, "000": 1e3, "000s": 1e3,
          "million": 1e6, "millions": 1e6, "m": 1e6, "mn": 1e6, "mm": 1e6,
          "billion": 1e9, "bn": 1e9, "b": 1e9}
_CUR = {"USD": "$", "GBP": "£", "EUR": "€"}


def obs_value_text(r: Dict[str, Any]) -> str:
    """An observation's value as a person reads it: "$6.9M", "14", "22%"."""
    v = r.get("value")
    if v is None:
        return ""
    sc = r.get("scale")
    mult = _SCALE.get(str(sc).strip().lower(), None) if isinstance(sc, str) else (
        float(sc) if isinstance(sc, (int, float)) and sc else None)
    full = float(v) * (mult or 1.0)
    unit = (r.get("unit") or "").lower()
    if unit in ("percent", "%", "pct"):
        return f"{float(v):g}%"
    cur = _CUR.get(str(r.get("currency") or "").upper(), "")
    if cur or unit == "currency":
        a = abs(full)
        if a >= 1e9:
            s = f"{full / 1e9:.2f}".rstrip("0").rstrip(".") + "B"
        elif a >= 1e6:
            s = f"{full / 1e6:.2f}".rstrip("0").rstrip(".") + "M"
        elif a >= 1e3:
            s = f"{full / 1e3:.1f}".rstrip("0").rstrip(".") + "k"
        else:
            s = f"{full:,.2f}".rstrip("0").rstrip(".")
        return f"{cur or (str(r.get('currency') or '') + ' ')}{s}".strip()
    return f"{full:,.4f}".rstrip("0").rstrip(".")


_NOT_PERIODS = {"current", "now", "to date", "latest", "n/a", "total"}
_PERIODISH = re.compile(r"^(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[\s'_-]?\d{2,4}|"
                        r"fy\s?\d{2,4}|q[1-4][\s_-]?\d{2,4}|h[12][\s_-]?\d{2,4}|\d{4})$",
                        re.IGNORECASE)


def _period_words(period: Optional[str], label: Optional[str]) -> str:
    p = " ".join(str(label or "").split()) or str(period or "")
    if not p or "@" in p or p.lower() in _NOT_PERIODS:
        return ""
    return p


def _period_named_measure(label: str) -> bool:
    """A "measure" that is a period ("Dec23", "FY25") — a column heading read as a measure."""
    return bool(_PERIODISH.match(str(label or "").strip()))


# ── the change set ───────────────────────────────────────────────────────────────────────────

# cg263: the columns `change_set` reads of an observation row (the table has 29; the other ten -
# trust, seq, supersedes, extractor, doc_as_of, basis_label, measure_raw, period_raw, period_rel,
# part - were built into a dict for every figure of the import and never looked at)
_OBS_COLS = ("obs_id, subject_id, measure, period, basis, value, unit, scale, currency, doc_id, "
             "document_version_id, chunk_id, cell, char_start, char_end, quote, superseded_by, "
             "measure_label, period_label")


def _obs_query(store, where: str, params: tuple) -> List[Dict[str, Any]]:
    """The observation rows `where` selects, with the columns `change_set` reads; a store whose
    table lacks one of them (an older memory) answers the old `SELECT *`."""
    try:
        return store.query(f"SELECT {_OBS_COLS} FROM observation WHERE {where}", params)
    except Exception:  # noqa: BLE001
        return store.query(f"SELECT * FROM observation WHERE {where}", params)


def _obs_rows(store, doc_ids: Iterable[str]) -> List[Dict[str, Any]]:
    ids = sorted(set(doc_ids))
    out: List[Dict[str, Any]] = []
    for i in range(0, len(ids), 400):
        chunk = ids[i:i + 400]
        try:
            rows = _obs_query(store, f"doc_id IN ({','.join('?' * len(chunk))})", tuple(chunk))
        except Exception:  # noqa: BLE001 - a memory with no figures yet
            return []
        out += rows                       # cg263: `query` already returns fresh dicts
    return out


def _slot_rows(store, slots: Iterable[Tuple[str, str, str, str]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for sid, m, p, b in sorted(set(slots)):
        try:
            rows = _obs_query(store, "subject_id=? AND measure=? AND period=? AND basis=?",
                              (sid, m, p, b))
        except Exception:  # noqa: BLE001
            return []
        out += rows
    return out


def _version_ok(r: Dict[str, Any], versions: Dict[str, Set[Optional[str]]],
                base_docs: Set[str]) -> bool:
    """Is this row read from one of the import's document VERSIONS? A row that names no version
    belongs to the import only when the document is new with it (an earlier version cannot be
    told apart)."""
    vs = versions.get(r["doc_id"])
    if vs is None:
        return False
    v = r.get("document_version_id")
    if v is None or None in vs:
        return r["doc_id"] not in base_docs
    return v in vs


def change_set(S, store, imp: Dict[str, Any], arr: Sequence[Dict[str, Any]],
               idx: Optional[Dict[str, Any]] = None, ctx: Optional[_Ctx] = None,
               limit: int = MAX_LINES) -> Dict[str, Any]:
    """The change set of one import (see the module doc)."""
    ctx = ctx or _Ctx(S, store, arr)
    first = imp["first_event_id"]
    mine = imp["arrivals"]
    in_doc: Set[str] = {a["doc_id"] for a in mine}
    versions: Dict[str, Set[Optional[str]]] = {}
    for a in mine:
        versions.setdefault(a["doc_id"], set()).add(a["version_id"])
    base_docs: Set[str] = {d for d, e in ctx.first.items() if e < first} - set()
    # a document whose earlier version is in the baseline is both: its new version is the import
    lines: List[Dict[str, Any]] = []
    counts = {"documents": 0, "changed": 0, "conflicts": 0, "explained": 0, "new_figures": 0,
              "new_things": 0, "agree": 0, "different_scope": 0}

    # 1. documents
    fam = None
    try:
        from canongraph.families import service as FS
        fam = FS
    except Exception:  # noqa: BLE001
        fam = None
    for a in mine:
        name = ctx.doc_name(a["doc_id"])
        date = ctx.doc_date(a["doc_id"])
        older = None
        if a["doc_id"] in base_docs:
            older = a["doc_id"]
        elif fam is not None:
            try:
                f = fam.family_of(store, a["doc_id"])
                members = [m for m in ((f or {}).get("members") or []) if m in base_docs]
                if members:
                    older = max(members, key=lambda m: ctx.first.get(m, 0))
            except Exception:  # noqa: BLE001
                older = None
        if older == a["doc_id"]:
            text = f"New version of {name}" + (f" ({date})" if date else "") + "."
            kind = "updated_document"
        elif older:
            text = (f"{name}" + (f" ({date})" if date else "") +
                    f" is a newer version of {ctx.doc_name(older)}" +
                    (f" ({ctx.doc_date(older)})" if ctx.doc_date(older) else "") + ".")
            kind = "updated_document"
        else:
            text = f"New document: {name}" + (f" ({date})" if date else "") + "."
            kind = "new_document"
        counts["documents"] += 1
        lines.append({"kind": kind, "score": 0.4, "text": text, "doc_id": a["doc_id"],
                      **({"replaces": older} if older and older != a["doc_id"] else {})})

    # 1b. calls (cg50): what was said, decided and promised, and where it differs from documents
    call_cards: List[Dict[str, Any]] = []
    try:
        from canongraph.calls import changes_card as _call_card
        for a in mine:
            got = _call_card.card(S, ctx, a["doc_id"], counts, lines)
            if got:
                call_cards.append(got)
    except Exception:  # noqa: BLE001 - a call digest never fails the import's digest
        call_cards = call_cards or []

    # 2. figures from tables (observation rows)
    seen_changes: Set[Tuple] = set()
    mine_rows = [r for r in _obs_rows(store, in_doc) if _version_ok(r, versions, base_docs)]
    slots = {(r["subject_id"], r["measure"], r["period"], r["basis"]) for r in mine_rows}
    mine_ids = {r["obs_id"] for r in mine_rows}
    # the baseline's rows in those slots: other documents that arrived before, and the earlier
    # versions of a document the import brings a new version of
    others = [r for r in _slot_rows(store, slots) if r["obs_id"] not in mine_ids
              and r["doc_id"] in base_docs]
    by_slot: Dict[Tuple, List[Dict[str, Any]]] = {}
    for r in others:
        by_slot.setdefault((r["subject_id"], r["measure"], r["period"], r["basis"]), []).append(r)
    new_fig: List[Dict[str, Any]] = []
    for r in mine_rows:
        if r.get("superseded_by") and r["superseded_by"] in mine_ids:
            continue                       # a re-reading of this import replaced it
        key = (r["subject_id"], r["measure"], r["period"], r["basis"])
        prior = by_slot.get(key) or []
        retired = [p for p in prior if p.get("superseded_by") == r["obs_id"]]
        if not prior:
            if not r.get("superseded_by"):
                new_fig.append(r)
            continue
        if retired:
            old = max(retired, key=lambda p: ctx.first.get(p["doc_id"], 0))
            ov, nv = float(old["value"]), float(r["value"])
            if ov == nv:
                counts["agree"] += 1
                continue
            label = measure_label(r["measure"], r.get("measure_label"))
            per = _period_words(r.get("period"), r.get("period_label"))
            ent = ctx.name(r["subject_id"])
            new_c = ctx.cite(r["doc_id"], chunk_id=r.get("chunk_id"), char_start=r.get("char_start"),
                             char_end=r.get("char_end"), cell=r.get("cell"), quote=r.get("quote"),
                             version_id=r.get("document_version_id"))
            old_c = ctx.cite(old["doc_id"], chunk_id=old.get("chunk_id"),
                             char_start=old.get("char_start"), char_end=old.get("char_end"),
                             cell=old.get("cell"), quote=old.get("quote"),
                             version_id=old.get("document_version_id"))
            nt, ot = obs_value_text(r), obs_value_text(old)
            text = (f"{possessive(ent)} {label}" + (f" for {per}" if per else "") +
                    f" is now {nt} {cite_text(new_c)}, {_direction(ov, nv)} {ot} "
                    f"{cite_text(old_c)}.")
            seen_changes.add((r["subject_id"], round(ov, 6), round(nv, 6)))
            counts["changed"] += 1
            lines.append({"kind": "changed", "score": 2 + min(1.0, _rel_change(ov, nv) / 0.25),
                          "text": text, "entity_id": r["subject_id"], "measure": r["measure"],
                          "period": r.get("period"), "old": ov, "new": nv,
                          "citations": [new_c, old_c], "doc_id": r["doc_id"]})
        else:
            if any(float(p["value"]) == float(r["value"]) for p in prior):
                counts["agree"] += 1
            # two live, differing values: the conflicts index reports it (records detector)
    # new figures: grouped per subject and measure, the largest first within the cap
    for r in new_fig:
        counts["new_figures"] += 1
    shown_new: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for r in new_fig:
        shown_new.setdefault((r["subject_id"], r["measure"]), []).append(r)
    ranked_new = sorted(shown_new.items(), key=lambda kv: (
        0 if kv[1][0].get("currency") else 1, -len(kv[1]), kv[0]))
    shown_n = 0
    for (sid, m), rs in ranked_new:
        rs = sorted(rs, key=lambda r: (str(r.get("period") or ""), r["obs_id"]))
        r = rs[-1]
        label = measure_label(m, r.get("measure_label"))
        if _period_named_measure(label) or _period_named_measure(m):
            continue
        if shown_n >= NEW_FIGURE_LINES:
            break
        shown_n += 1
        per = _period_words(r.get("period"), r.get("period_label"))
        c = ctx.cite(r["doc_id"], chunk_id=r.get("chunk_id"), char_start=r.get("char_start"),
                     char_end=r.get("char_end"), cell=r.get("cell"), quote=r.get("quote"))
        more = f" (and {len(rs) - 1} more period{'s' if len(rs) > 2 else ''})" if len(rs) > 1 else ""
        text = (f"New figure: {possessive(ctx.name(sid))} {label}" + (f" for {per}" if per else "") +
                f" is {obs_value_text(r)} {cite_text(c)}{more}.")
        lines.append({"kind": "new_figure", "score": 1.0 + (0.1 if r.get("currency") else 0.0),
                      "text": text, "entity_id": sid, "measure": m, "citations": [c],
                      "doc_id": r["doc_id"]})

    # 3. findings: changes over time (prose), conflicts, agreement
    replaced = _replaced(store)
    if idx is not None:
        for f in idx.get("conflicts") or []:
            sides = f.get("sides") or []
            sdocs = [sd.get("doc_id") for sd in sides]
            if not sdocs or not any(d in in_doc for d in sdocs):
                continue
            if not all(d in in_doc or d in base_docs for d in sdocs):
                continue
            if f.get("verdict") == "conflict" and any(d in replaced for d in sdocs):
                continue                   # a value a newer version already replaced
            line = _finding_line(f, ctx, in_doc, counts, seen_changes)
            if line is not None:
                lines.append(line)

    # 4. new things (graph nodes first evidenced by this import)
    things = _new_things(store, ctx, in_doc, base_docs)
    counts["new_things"] = len(things)
    if things:
        names = [t["name"] for t in things[:8]]
        more = f" and {len(things) - 8} more" if len(things) > 8 else ""
        lines.append({"kind": "new_things", "score": 0.5,
                      "text": "New in the memory: " + ", ".join(names) + more + ".",
                      "things": things[:50]})

    if counts["agree"]:
        n = counts["agree"]
        lines.append({"kind": "agree", "score": 0.3,
                      "text": f"{n} figure{'s' if n != 1 else ''} agree{'s' if n == 1 else ''} "
                              "with what the memory already held."})
    lines.sort(key=lambda l: (-l["score"], l["text"]))
    total = len(lines)
    from canongraph.changes import _cut          # 24 Dec: which lines a short list keeps changed on purpose
    lines = _cut(lines, max(1, int(limit)))
    return {"import_id": imp["id"], "at": imp.get("at"), "first_event_id": first,
            "last_event_id": imp.get("last_event_id"),
            "documents": [{"doc_id": a["doc_id"], "name": ctx.doc_name(a["doc_id"]),
                           "date": ctx.doc_date(a["doc_id"]), "version": a.get("ordinal")}
                          for a in mine],
            "counts": counts, "lines": lines, "more": max(0, total - len(lines)),
            **({"calls": call_cards} if call_cards else {}),
            "conflicts_checked": idx is not None}


_CLASS_WORDS = {
    "different_view": "two views, not an error",
    "different_basis": "the basis differs",
    "different_period": "different periods",
    "authority": "the higher-authority source is used",
    "restated": "restated",
    "superseded": "superseded by the newer source",
}


def _side_value(sd: Dict[str, Any], ctx: Optional["_Ctx"] = None) -> str:
    if sd.get("source_kind") == "record" and ctx is not None:
        r = ctx.obs(sd.get("claim_id"))
        if r is not None:
            return obs_value_text(r)
    return str(sd.get("display") or sd.get("value") or "")


def _side_cell(sd: Dict[str, Any]) -> Optional[str]:
    c = sd.get("cell")
    if isinstance(c, dict):
        return c.get("where") or c.get("ref") or c.get("cell")
    return c if isinstance(c, str) else None


def _who(sd: Dict[str, Any], ctx: _Ctx) -> str:
    lab = sd.get("authority_label")
    return str(lab) if lab else ctx.doc_name(sd.get("doc_id"))


def _finding_line(f: Dict[str, Any], ctx: _Ctx, in_doc: Set[str], counts: Dict[str, int],
                  seen_changes: Set[Tuple]) -> Optional[Dict[str, Any]]:
    verdict = f.get("verdict")
    sides = f.get("sides") or []
    if len(sides) != 2:
        return None
    label = measure_label(f.get("aspect"))
    ent = f.get("entity") or ctx.name(f.get("entity_id"))
    subj = f"{possessive(ent)} {label}" if ent else label
    cites = [ctx.cite(sd.get("doc_id"), chunk_id=sd.get("chunk_id"),
                      char_start=sd.get("char_start"), char_end=sd.get("char_end"),
                      cell=_side_cell(sd), quote=sd.get("quote")) for sd in sides]
    if verdict in ("same_value", "rounding"):
        counts["agree"] += 1
        return None
    if verdict == "different_scope":
        counts["different_scope"] += 1
        return None
    if f.get("status") == "resolved":
        return None
    if verdict == "change_over_time":
        cur = f.get("current")
        order = f.get("order")
        if cur in (0, 1):
            new_i = cur
        elif order == "a_then_b":
            new_i = 1
        elif order == "b_then_a":
            new_i = 0
        else:
            new_i = 0 if sides[0].get("doc_id") in in_doc else 1
        if sides[new_i].get("doc_id") not in in_doc:
            return None                    # the import holds only the OLDER value
        unnamed = all(sd.get("entity_basis") in ("document_subject", "graph") for sd in sides)
        if unnamed and not any(_money(sd.get("value")) for sd in sides):
            # a count neither source names the owner of ("headcount 1" on a slide) is too weak
            # to announce as a change
            counts["different_scope"] += 1
            return None
        old_i = 1 - new_i
        nv, ov = _num(sides[new_i].get("value")), _num(sides[old_i].get("value"))
        key = (f.get("entity_id"), round(ov, 6) if ov is not None else None,
               round(nv, 6) if nv is not None else None)
        if key in seen_changes:
            return None
        seen_changes.add(key)
        counts["changed"] += 1
        text = (f"{subj} is now {_side_value(sides[new_i], ctx)} {cite_text(cites[new_i])}, "
                f"{_direction(ov, nv)} {_side_value(sides[old_i], ctx)} {cite_text(cites[old_i])}.")
        return {"kind": "changed", "score": 2 + min(1.0, _rel_change(ov, nv) / 0.25),
                "text": text, "entity_id": f.get("entity_id"), "measure": f.get("aspect"),
                "old": ov, "new": nv, "citations": [cites[new_i], cites[old_i]],
                "finding_id": f.get("id"), "doc_id": sides[new_i].get("doc_id")}
    if verdict != "conflict":
        return None
    klass = f.get("klass") or "genuine"
    auto = f.get("status") == "auto" or (f.get("auto") and f.get("status") != "open")
    a_i = 0 if sides[0].get("doc_id") in in_doc else 1
    b_i = 1 - a_i
    va, vb = _side_value(sides[a_i], ctx), _side_value(sides[b_i], ctx)
    same_doc = sides[0].get("doc_id") == sides[1].get("doc_id")
    if same_doc:
        text = (f"{ctx.doc_name(sides[0].get('doc_id'))} states {subj} two ways: {va} "
                f"{cite_text(cites[a_i])} and {vb} {cite_text(cites[b_i])}.")
    elif not auto:
        text = (f"{subj}: {va} {cite_text(cites[a_i])} conflicts with {vb} "
                f"{cite_text(cites[b_i])}.")
    else:
        why = _CLASS_WORDS.get(klass) or (f.get("klass_reason") or "explained")
        text = (f"{subj}: {_who(sides[a_i], ctx)} says {va} {cite_text(cites[a_i])}, "
                f"{_who(sides[b_i], ctx)} says {vb} {cite_text(cites[b_i])} — {why}.")
    mat = float(f.get("materiality") or 0.0)
    if auto:
        counts["explained"] += 1
    else:
        counts["conflicts"] += 1
    return {"kind": "conflict" if not auto else "explained", "class": klass,
            "score": (1.5 + 0.4 * mat) if auto else (3.0 + mat), "text": text,
            "entity_id": f.get("entity_id"), "measure": f.get("aspect"),
            "citations": [cites[a_i], cites[b_i]], "finding_id": f.get("id"),
            "doc_id": sides[a_i].get("doc_id")}


def _replaced(store) -> Set[str]:
    """Documents a newer member of their family replaces (versions, copies)."""
    try:
        from canongraph.families import service as FS
        fams = FS.families(store).get("families") or []
    except Exception:  # noqa: BLE001
        return set()
    return {m for f in fams for m in (f.get("members") or []) if m != f.get("latest")}


def _new_things(store, ctx: _Ctx, in_doc: Set[str], base_docs: Set[str]) -> List[Dict[str, Any]]:
    """Graph nodes (spine-admitted, live) whose evidence documents all arrived with this import or
    later — i.e. the earliest is the import's."""
    ids = sorted(in_doc)
    if not ids:
        return []
    try:
        rows = store.query(f"SELECT DISTINCT entity_id, doc_id FROM assertion_evidence WHERE "
                           f"entity_id IS NOT NULL AND doc_id IN ({','.join('?' * len(ids))})",
                           tuple(ids))
    except Exception:  # noqa: BLE001
        return []
    cand = sorted({r["entity_id"] for r in rows})
    if not cand:
        return []
    earlier: Set[str] = set()
    for i in range(0, len(cand), 400):
        chunk = cand[i:i + 400]
        for r in store.query(f"SELECT entity_id, doc_id FROM assertion_evidence WHERE entity_id "
                             f"IN ({','.join('?' * len(chunk))})", tuple(chunk)):
            if r["doc_id"] in base_docs:
                earlier.add(r["entity_id"])
    cand = [e for e in cand if e not in earlier]
    try:
        from canongraph import spine
        A = spine.admission(store)
        if A.active:
            cand = [e for e in cand if e in A.admitted]
    except Exception:  # noqa: BLE001
        pass
    out = []
    for i in range(0, len(cand), 400):
        chunk = cand[i:i + 400]
        for r in store.query(f"SELECT entity_id, entity_type, natural_key, properties, demoted "
                             f"FROM entity WHERE entity_id IN ({','.join('?' * len(chunk))})",
                             tuple(chunk)):
            if r["demoted"]:
                continue
            nm = (_payload(r["properties"]) or {}).get("name") or r["natural_key"]
            out.append({"entity_id": r["entity_id"], "type": r["entity_type"], "name": str(nm)})
    out.sort(key=lambda t: (t["type"], t["name"].casefold()))
    return out


# ── the reads ────────────────────────────────────────────────────────────────────────────────

def _index(S, build: bool) -> Optional[Dict[str, Any]]:
    try:
        from canongraph.conflicts import service as CS
        return CS.index(S, allow_stale=not build)
    except Exception:  # noqa: BLE001 - conflicts decorate the digest; never block it
        import logging
        logging.getLogger(__name__).warning("what changed: the conflicts index failed",
                                            exc_info=True)
        return None


def _since_event(store, since: Any) -> Optional[int]:
    """`since`: an event id, an ISO date/time (the last event at or before it), or None."""
    if since is None or since == "":
        return None
    if isinstance(since, int) or (isinstance(since, str) and since.strip().isdigit()):
        return int(since)
    t = _ts(str(since))
    if t is None:
        try:
            t = datetime.fromisoformat(str(since)).timestamp()
        except ValueError:
            raise ValueError("since must be an event id or an ISO date")
    iso = datetime.utcfromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S")
    rows = store.query("SELECT COALESCE(MAX(event_id), 0) AS e FROM event_log WHERE ts <= ?",
                       (iso,))
    return int(rows[0]["e"]) if rows else 0


def _head(store) -> int:
    rows = store.query("SELECT COALESCE(MAX(event_id), 0) AS h FROM event_log")
    return int(rows[0]["h"]) if rows else 0


def list_imports(S, limit: int = 10, build_index: bool = False,
                 gap_s: Optional[float] = None) -> Dict[str, Any]:
    """The newest imports with their change sets (the Activity cards)."""
    store = S._store()
    arr = arrivals(store)
    imps = imports(arr, gap_s)
    ctx = _Ctx(S, store, arr)
    idx = _index(S, build_index) if imps else None
    out = [change_set(S, store, imp, arr, idx, ctx, limit=12)
           for imp in reversed(imps[-max(1, int(limit)):])]
    return {"imports": out, "head_event_id": _head(store), "conflicts_checked": idx is not None}


def what_changed(S, since: Any = None, import_id: Optional[str] = None,
                 limit: int = MAX_LINES, build_index: bool = True,
                 gap_s: Optional[float] = None) -> Dict[str, Any]:
    """One digest: of the import `import_id`, or of everything that arrived after `since` (an
    event id or an ISO date) taken as one import, or — neither given — of the latest import."""
    store = S._store()
    arr = arrivals(store)
    imps = imports(arr, gap_s)
    head = _head(store)
    if import_id:
        imp = next((i for i in imps if i["id"] == import_id), None)
        if imp is None:
            return {"error": f"no import {import_id!r}", "code": "not_found"}
    elif since is not None and since != "":
        ev = _since_event(store, since)
        mine = [a for a in arr if a["event_id"] > (ev or 0)]
        if not mine:
            return {"head_event_id": head, "since_event_id": ev, "lines": [], "documents": [],
                    "counts": {}, "more": 0, "nothing_new": True,
                    "text": "Nothing new since then."}
        imp = {"id": f"since:{ev}", "first_event_id": mine[0]["event_id"],
               "last_event_id": mine[-1]["event_id"], "at": _iso(mine[0]["ts"]), "arrivals": mine}
    else:
        if not imps:
            return {"head_event_id": head, "lines": [], "documents": [], "counts": {},
                    "more": 0, "nothing_new": True, "text": "No documents yet."}
        imp = imps[-1]
    ctx = _Ctx(S, store, arr)
    out = change_set(S, store, imp, arr, _index(S, build_index), ctx, limit=limit)
    out["head_event_id"] = head
    if since is not None and since != "":
        out["since_event_id"] = _since_event(store, since)
    out["text"] = render(out)
    return out


def render(cs: Dict[str, Any]) -> str:
    """The change set as plain text (MCP, the CLI): one line per change, most material first."""
    docs = cs.get("documents") or []
    head = (f"What changed with {len(docs)} document{'s' if len(docs) != 1 else ''}"
            + (f" ({', '.join(d['name'] for d in docs[:3])}"
               + (f" and {len(docs) - 3} more" if len(docs) > 3 else "") + ")" if docs else "")
            + ":")
    body = [f"- {l['text']}" for l in cs.get("lines") or [] if l["kind"] not in
            ("new_document", "updated_document")]
    if not body:
        body = ["- Nothing changed in what the memory already held."]
    if cs.get("more"):
        body.append(f"- …and {cs['more']} more.")
    if not cs.get("conflicts_checked"):
        body.append("- Still checking these documents for conflicts.")
    return "\n".join([head] + body)
