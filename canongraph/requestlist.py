"""cg320 - the REQUESTS of a project: a request list (the sheet a person keeps in diligence: reference,
category, request, response, status) kept live.

No model is used and nothing leaves the Mac. What is read:

  * the request lists themselves (the tables `overview/qa.py` already recognises as request lists),
    the NEWEST version of each list (the engine's families say which version is newer), row by row;
  * the NAMES of the project's other documents (and the folder they sit in when the project has it),
    never their text.

HOW A REQUEST'S STATUS IS DECIDED (`decide`). The list's own words first, then the response:

  response (no status column)        answered         a response with content
                                     pointed          the response only points elsewhere ("see attached", "uploaded")
                                     outstanding      no response, or "pending" / "to follow"
                                     not_applicable   the response says so
  the status column is explicit      closed / provided / complete ...   -> pointed when there is no content (the
                                     row says "marked closed, no response written"); a response with content stays
                                     answered (the two agree)
                                     open / pending / outstanding / to follow ...  -> outstanding, whatever the
                                     response says (the row says "marked open, but a response is written")
                                     not applicable / withdrawn ...     -> not_applicable
  a column text that is not one of these (a priority, "High") is not explicit and is ignored.

  A linked document (below) on a request with no written response makes it `received` ("Document received"),
  unless the list marks it not applicable; a list that says "open" while a document has arrived says so.

HOW A DOCUMENT IS LINKED TO A REQUEST (`link`), each link carrying its reason:

  * its file name starts with the request's reference followed by a separator (space, "_", "-", ":", ")") or is
    the reference itself ("1.1_network.pdf", "A-12 policy.docx"); "1.1.2_x" is not a document for "1.1";
  * or it sits in a folder named so (the file's own folder, or the folder it was watched from);
  * or the response text names the file (its name without extension, case folded, at least 8 characters);
  * a reference that is a bare small integer ("2") links by file name only when ALL the list's references are
    of that form and at least three documents of the project are named that way ("2 pager.pdf" is not an answer).
  An older version of a document is never linked (the newest is); a request list is never a document that answers.

THE VIEW is cached by the project's content fingerprint (`lastgood`, saved beside the project in
`derived/lastgood/` where a redaction, a purge and a restore remove it) and recomputed when a document is added,
changed or removed. It holds request and response text of the project's own documents.
"""
from __future__ import annotations

import os
import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Tuple

NAME = "requests"
STATUSES = ("answered", "received", "outstanding", "pointed", "not_applicable")
LABEL = {"answered": "Answered", "received": "Document received", "outstanding": "Outstanding",
         "pointed": "Points elsewhere", "not_applicable": "Not applicable"}
ROW_CAP = 2000             # rows of one list (the reader's own limit)
LINKS_SHOWN = 8            # documents shown on a row; the rest are counted
CHANGE_ROWS = 300          # rows of changes kept
REQUEST_CHARS = 600
RESPONSE_CHARS = 900
SEP = "_ -–—:)"
_NAMED_MIN = 8
_BARE = re.compile(r"^\d{1,3}$")
_GENERIC_SHEET = re.compile(r"(?i)^(?:sheet|tabelle|feuil(?:le)?|blad)\s*\d*$")

# the list's own status words
_OPEN = re.compile(
    r"(?<![\w])(?:(?:not|never|nicht)\s+(?:yet\s+)?(?:provided|received|complete|completed|closed|answered|done|"
    r"available|uploaded|sent|delivered|supplied)|incomplete|partial(?:ly)?(?:\s+\w+)?|in\s+progress|awaiting|"
    r"waiting|pending|open|outstanding|to\s+follow|to\s+be\s+provided|chased|not\s+started|overdue|requested|new|"
    r"wip|queried|offen|ausstehend|ouvert|en\s+cours|a\s+suivre)(?![\w])")
_NA = re.compile(r"(?i)^\W*(?:n/?a|n\.a\.|not\s+applicable|not\s+relevant|withdrawn|cancel+ed|dropped|not\s+required|"
                 r"no\s+longer\s+(?:required|needed|relevant)|superseded|nicht\s+zutreffend|entf(?:a|ä)llt|sans\s+objet)\W*$")
_CLOSED = re.compile(
    r"(?<![\w])(?:provided|closed|complete|completed|done|received|answered|resolved|delivered|uploaded|fulfilled|"
    r"satisfied|supplied|shared|sent|erledigt|geschlossen|fourni|clos|ferme)(?![\w])")
_STATUS_HEADS = ("status", "state", "request status", "response status", "current status", "item status",
                 "open closed", "zustand", "statut", "bearbeitungsstatus")


def _fold(s: Any) -> str:
    t = unicodedata.normalize("NFKD", str(s or "").casefold())
    return "".join(c for c in t if not unicodedata.combining(c))


def _squash(s: Any) -> str:
    return " ".join(str(s or "").split())


def _clip(s: str, n: int) -> str:
    s = _squash(s)
    return s if len(s) <= n else s[:n - 1].rstrip() + "…"


def _ref_text(v: Any, cite: Any, row: Any) -> str:
    """s1a: a reference is read from the cell as written ("1.10") when the typed value is a number and the
    cell's own citation carries its raw text; else as `_cell` reads it."""
    if isinstance(v, (int, float)) and not isinstance(v, bool) and isinstance(cite, dict) and cite.get("row") == row:
        raw = cite.get("raw")
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    return _cell(v)


def _cell(v: Any) -> str:
    """A cell as text; an Excel number 1.0 is "1", not "1.0"."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


# ── status ────────────────────────────────────────────────────────────────────────────────────

def status_word(text: Any) -> Optional[str]:
    """What the list's own status cell says: 'closed' | 'open' | 'na' | None (nothing explicit)."""
    t = _squash(_fold(text))
    if not t:
        return None
    if _NA.match(t):
        return "na"
    if _OPEN.search(t):
        return "open"
    if _CLOSED.search(t):
        return "closed"
    return None


# cg322: what the shared reader (`qa.skip_reason`) files under "not applicable" but a request list means otherwise:
# "TBC" / "TBD" promise an answer, a lone dash or dots is an empty cell
_PROMISE = re.compile(r"(?i)^\W*(?:tbd|tbc|to\s+be\s+(?:determined|confirmed))\W*$")
_EMPTY = re.compile(r"^[\W_]*$")
# a response that is only a link (or links), perhaps after "see" / "link:": it points elsewhere.
# `++`: a link is taken whole or not at all. Without it, text like "www.!www.!www.…" can be split into links in
# twice as many ways per repeat, and one line of a document could hold the reader for hours.
_LINK_ONLY = re.compile(r"(?i)^\W*(?:(?:please\s+)?(?:see|link|links|refer\s+to|available\s+at|uploaded\s+to|at)\s*:?\s*)?"
                        r"(?:<?(?:https?://|www\.)[^\s<>]++>?[\s,;]*)+$")


def _why(response: Any) -> Optional[str]:
    """`qa.skip_reason` with the request list's readings: 'blank' | 'not applicable' | 'see attached' | 'pending' |
    None (a response with content)."""
    from .overview import qa
    r = _squash(response)
    if r and _EMPTY.match(r):
        return "blank"
    if _PROMISE.match(r):
        return "pending"
    if _LINK_ONLY.match(r):
        return "see attached"
    return qa.skip_reason(response)


def decide(response: Any, status_text: Any = None) -> Tuple[str, str]:
    """(status, note) of one request from its response and the list's own status cell."""
    why = _why(response)
    st = status_word(status_text)
    if why is None:
        base = "answered"
    elif why == "not applicable":
        base = "not_applicable"
    elif why == "see attached":
        base = "pointed"
    else:
        base = "outstanding"                     # blank, pending / to follow
    if st is None:
        return base, ""
    if st == "closed":
        if base in ("answered", "pointed", "not_applicable"):
            return base, ""
        return "pointed", "Marked closed in the list, no response written"
    if st == "open":
        if base == "outstanding":
            return "outstanding", ""
        if base == "answered":
            return "outstanding", "Marked open in the list, but a response is written"
        if base == "pointed":
            return "outstanding", "Marked open in the list; the response only points elsewhere"
        return "outstanding", "Marked open in the list; the response says not applicable"
    # the list says not applicable
    if base == "answered":
        return "not_applicable", "Marked not applicable in the list, but a response is written"
    return "not_applicable", ""


def has_content(response: str) -> bool:
    """A written response with content (what `received` needs to be absent)."""
    return _why(response) is None


# ── reading a list ────────────────────────────────────────────────────────────────────────────

def _status_column(table: Dict[str, Any], used: Iterable[Optional[str]]) -> Optional[str]:
    from .overview import qa
    used = {u for u in used if u}
    for c in table.get("columns") or []:
        if c.get("name") in ("_row", "_kind") or c.get("name") in used:
            continue
        for a in qa._alts(c.get("label") or c.get("name")):
            if a in _STATUS_HEADS:
                return c["name"]
    return None


_DECK = (".pptx", ".ppt", ".pptm", ".key", ".odp")


def is_deck(name: Any) -> bool:
    """A slide deck is a report, not a list somebody maintains: its "key questions" tables read like a
    request list (a question, an answer) and are not one. Seen on a real project: two versions of one
    report deck were listed as request lists beside the real one."""
    return str(name or "").strip().casefold().endswith(_DECK)


_QUALIFIES: Dict[Any, Optional[Dict[str, Any]]] = {}
_MISS = object()


def _qualifies(store, t: Dict[str, Any], doc_name: str) -> Optional[Dict[str, Any]]:
    """The reader's spec of a table that is a request list (header evidence only), else None."""
    from .overview import qa
    if t.get("hidden") or int(t.get("row_count") or 0) < 3:
        return None
    # cg341: the answer is a function of the headers and the names alone, so it is remembered by them: a
    # project's many tables with the same headers, and every later compute, read it once
    key = (str(doc_name), t.get("sheet"), t.get("title"), t.get("caption"),
           tuple((c.get("name"), c.get("label")) for c in (t.get("columns") or [])))
    try:
        hit = _QUALIFIES.get(key, _MISS)
    except TypeError:                                   # an unhashable header: not remembered
        key, hit = None, _MISS
    if hit is not _MISS:
        return dict(hit) if hit is not None else None
    spec = qa.classify(t, doc_name)
    if spec is not None:
        spec = dict(spec)
        spec["status_col"] = _status_column(t, (spec["request"], spec["response"], spec.get("ref"), spec.get("category")))
    if key is not None:
        if len(_QUALIFIES) > 20000:
            _QUALIFIES.clear()
        _QUALIFIES[key] = spec
    return dict(spec) if spec is not None else None


def read_table(store, t: Dict[str, Any], spec: Dict[str, Any], cite: bool) -> Optional[List[Dict[str, Any]]]:
    """Every request row of one table ({row, ref, category, request, response, status_text, char_start, char_end}),
    or None when it is not a request list after all (too few requests, numbers for responses, codes for requests)."""
    from .overview import qa
    cols = [spec["request"], spec["response"]] + [c for c in (spec.get("ref"), spec.get("category"), spec.get("status_col")) if c]
    raw = qa._table_rows(store, t, cols, cite)
    labels = {c.get("name"): _squash(_fold(c.get("label") or c.get("name"))) for c in (t.get("columns") or [])}
    rows: List[Dict[str, Any]] = []
    for r in raw:
        v = r["values"]
        req = _cell(v.get(spec["request"]))
        if req and _squash(_fold(req)) == labels.get(spec["request"]) \
                and _squash(_fold(_cell(v.get(spec["response"])))) in ("", labels.get(spec["response"])):
            continue                                              # cg322: the header row again (a printed page two)
        if not req:
            more = _cell(v.get(spec["response"]))
            ref_ = _cell(v.get(spec["ref"])) if spec.get("ref") else ""
            if rows and more and not ref_ and r["row"] == rows[-1]["_last"] + 1 and not qa.skip_reason(more) and not r.get("kind"):
                rows[-1]["response"] += "\n" + more               # the response runs on into the next row
                rows[-1]["_last"] = r["row"]
            continue
        if r.get("kind"):
            continue                                              # a total or a section row
        cit = r["cites"].get(spec["request"]) or {}
        rows.append({"row": r["row"], "_last": r["row"], "ref": _ref_text(v.get(spec["ref"]), r["cites"].get(spec["ref"]), r["row"]) if spec.get("ref") else "",
                     "category": _cell(v.get(spec["category"])) if spec.get("category") else "",
                     "request": req, "response": _cell(v.get(spec["response"])),
                     "status_text": _cell(v.get(spec["status_col"])) if spec.get("status_col") else "",
                     "sheet": t.get("sheet") or "", "table": t["sql_name"],
                     "char_start": cit.get("char_start"), "char_end": cit.get("char_end")})
        if len(rows) >= ROW_CAP:
            break
    if len(rows) < 3:
        return None
    filled = [x["response"] for x in rows if x["response"]]
    if filled and sum(1 for x in filled if qa._wordy(x)) < qa.RESPONSE_TEXT_SHARE * len(filled):
        return None
    lens = sorted(len(x["request"]) for x in rows)
    if lens[len(lens) // 2] < qa.MIN_REQUEST_CHARS:
        return None
    for x in rows:
        x.pop("_last", None)
    return rows


def read_list(store, doc_id: str, tables: List[Dict[str, Any]], doc_name: str, cite: bool) -> Optional[List[Dict[str, Any]]]:
    """The request rows of one document (every qualifying table), statuses decided by the list alone; None when
    the document is no request list."""
    specs = [(t, _qualifies(store, t, doc_name)) for t in tables]
    specs = [(t, s) for t, s in specs if s is not None]
    out: List[Dict[str, Any]] = []
    sheets = 0
    for t, s in specs:
        try:
            got = read_table(store, t, s, cite)
        except Exception:  # noqa: BLE001 - a table that cannot be read gives no evidence
            continue
        if got is None:
            continue
        sheets += 1
        out.extend(got)
    if not out:
        return None
    for x in out:
        if not x["category"] and sheets > 1 and x["sheet"] and not _GENERIC_SHEET.match(x["sheet"]):
            x["category"] = x["sheet"]
        x["base"], x["note"] = decide(x["response"], x["status_text"])
    return out


# ── documents that answer a request ──────────────────────────────────────────────────────────

def _stem(source: str) -> str:
    base = os.path.basename(str(source or "").replace("\\", "/"))
    stem, ext = os.path.splitext(base)
    return stem if ext and len(ext) <= 6 else base


# cg322: a name that starts with a date ("2026-11-03 notes", "20261103_minutes", "03.11.2026 call") starts with no
# reference; a reference with no digit ("A", "General") is a word, and a file name starting with it answers nothing
_DATE_START = re.compile(r"^(?:(?:19|20)\d{2}(?:[-_.]\d{1,2}){1,2}|(?:19|20)\d{6}|\d{1,2}[-.]\d{1,2}[-.](?:19|20)?\d{2})(?!\d)")
_DIGIT = re.compile(r"\d")


def _prefixes(text: str) -> List[str]:
    """The text up to each separator, and all of it (case folded): the references a name could start with."""
    t = _fold(text).strip()
    if _DATE_START.match(t):
        return []
    out = [t] if t else []
    for i, ch in enumerate(t):
        if ch in SEP and i > 0:
            p = t[:i].strip()
            if p:
                out.append(p)
    return out


def _folders(source: str, stored: Optional[str]) -> List[str]:
    parts: List[str] = []
    s = str(source or "").replace("\\", "/")
    parts += [p for p in s.split("/")[:-1] if p]
    if stored:
        st = str(stored).replace("\\", "/")
        parts += [p for p in st.split("/")[:-1] if p][-4:]
    seen, out = set(), []
    for p in parts:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


def _stored_paths(store) -> Dict[str, str]:
    """{doc_id: the path the file was watched from}, read straight from the machine-local source table (never
    saved into the view: only the folder's NAME is shown)."""
    try:
        p = getattr(store, "db_path", None)
        if not p or str(p) == ":memory:":
            return {}
        f = os.path.join(os.path.dirname(os.path.abspath(p)), "document_sources.sqlite")
        if not os.path.exists(f):
            return {}
        import sqlite3
        conn = sqlite3.connect(f"file:{f}?mode=ro", uri=True, timeout=5)
        try:
            return {str(d): str(pa) for d, pa in conn.execute("SELECT doc_id, path FROM document_source")}
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        return {}


def link(lists: List[Dict[str, Any]], docs: Dict[str, Dict[str, Any]], skip: Iterable[str]) -> None:
    """Fill `docs` (a list of {doc_id, name, why}) on every row of `lists` (each {rows: [...]}) from the project's
    document names. `docs` = {doc_id: {name, source, stored}}; `skip` = documents that never answer (request
    lists, older versions)."""
    skip = set(skip)
    cand = {d: v for d, v in docs.items() if d not in skip}
    # bare small integers: only when every reference of the list is one and the pattern is common in the project
    lead = re.compile(r"^(\d{1,3})(?:[" + re.escape(SEP) + r"]|$)")
    n_lead = sum(1 for v in cand.values() if lead.match(_fold(_stem(v["source"]))))
    names = {d: _prefixes(_stem(v["source"])) for d, v in cand.items()}
    folders = {d: [(f, _prefixes(f)) for f in _folders(v["source"], v.get("stored"))] for d, v in cand.items()}
    for ls in lists:
        rows = ls["rows"]
        refs = [_squash(_fold(r["ref"])) for r in rows if r["ref"]]
        # a bare small integer links only when ALL the list's references are such and the pattern is common
        bare_ok = bool(refs) and all(_BARE.match(x) for x in refs) and n_lead >= 3
        by_ref: Dict[str, List[Dict[str, Any]]] = {}
        for r in rows:
            if r["ref"]:
                k = _squash(_fold(r["ref"]))
                if (_BARE.match(k) and not bare_ok) or not _DIGIT.search(k):
                    continue
                by_ref.setdefault(k, []).append(r)
        for d, v in (cand.items() if by_ref else ()):
            found: Dict[int, Tuple[Dict[str, Any], str]] = {}
            for pre in names[d]:
                for r in by_ref.get(_squash(pre), ()):
                    found.setdefault(id(r), (r, f"file name starts with {r['ref']}"))
            for folder, pres in folders[d]:
                for pre in pres:
                    for r in by_ref.get(_squash(pre), ()):
                        found.setdefault(id(r), (r, f"sits in folder {folder}"))
            for r, why in found.values():
                r["docs"].append({"doc_id": d, "name": v["name"], "why": why})
        # the response names the file
        big = "\x00".join(r["_var"] for r in rows)
        for d, v in cand.items():
            stem = _squash(re.sub(r"[_\-.]+", " ", _fold(_stem(v["source"]))))
            if len(stem) < _NAMED_MIN or stem not in big:
                continue
            whole = re.compile(r"(?<!\w)" + re.escape(stem) + r"(?!\w)")     # cg322: "plan 1" is not "plan 12"
            for r in rows:
                if whole.search(r["_var"]) and not any(x["doc_id"] == d for x in r["docs"]):
                    r["docs"].append({"doc_id": d, "name": v["name"], "why": "the response names this file"})


def _prepare(rows: List[Dict[str, Any]]) -> None:
    for r in rows:
        r["docs"] = []
        r["_var"] = _squash(re.sub(r"[_\-.]+", " ", _fold(r["response"]))) if len(r["response"]) >= _NAMED_MIN else ""


# ── versions of a list ────────────────────────────────────────────────────────────────────────

def _key(r: Dict[str, Any], by_category: bool = False) -> str:
    if not r["ref"]:
        return "t:" + _squash(_fold(r["request"]))
    cat = _squash(_fold(r.get("category"))) + "|" if by_category else ""
    return "r:" + cat + _squash(_fold(r["ref"]))


def _repeats(rows: List[Dict[str, Any]]) -> bool:
    refs = [_squash(_fold(r["ref"])) for r in rows if r["ref"]]
    return len(refs) != len(set(refs))


def changes(new: List[Dict[str, Any]], old: List[Dict[str, Any]]) -> Dict[str, Any]:
    """What changed between two versions of one list: {counts, rows}. Statuses compared are the list's own
    (`base`), never the document links. cg322: when a reference repeats in either version (two tabs numbered
    alike) a request is its category and reference, else the second tab's rows were never compared."""
    cat = _repeats(new) or _repeats(old)
    o = {}
    for r in old:
        o.setdefault(_key(r, cat), r)
    n = {}
    for r in new:
        n.setdefault(_key(r, cat), r)
    counts = {"added": 0, "removed": 0, "newly_answered": 0, "response_changed": 0, "status_changed": 0}
    rows: List[Dict[str, Any]] = []

    def put(kind, r, before=None, after=None):
        counts[kind] += 1
        if len(rows) < CHANGE_ROWS:
            rows.append({"kind": kind, "ref": r["ref"], "request": _clip(r["request"], REQUEST_CHARS),
                         "before": before, "after": after, "id": r.get("id")})

    for k, r in n.items():
        p = o.get(k)
        if p is None:
            put("added", r)
            continue
        if p["base"] != "answered" and r["base"] == "answered":
            put("newly_answered", r, LABEL[p["base"]], _clip(r["response"], 160))
        elif _squash(_fold(p["response"])) != _squash(_fold(r["response"])) and p["response"] and r["response"]:
            put("response_changed", r, _clip(p["response"], 160), _clip(r["response"], 160))
        elif p["base"] != r["base"]:
            put("status_changed", r, LABEL[p["base"]], LABEL[r["base"]])
    for k, r in o.items():
        if k not in n:
            put("removed", r)
    return {"counts": counts, "rows": rows}


# ── the view ──────────────────────────────────────────────────────────────────────────────────

def _empty() -> Dict[str, Any]:
    return {"v": 1, "lists": [], "rows": [], "counts": {s: 0 for s in STATUSES} | {"total": 0}, "as_of": None,
            "categories": [], "changes": []}


def _date_of(store, doc_id: str, dates: Optional[Dict[str, Any]] = None) -> Tuple[Optional[str], Any]:
    try:
        from .docdates import fold as DF
        d = (dates if dates is not None else DF.dates(store)).get(doc_id)
        if d:
            return (d.get("display") or d.get("label") or None), DF.sort_key(d)
    except Exception:  # noqa: BLE001
        pass
    return None, None


def _families_now(store, rebuild: bool) -> Tuple[Dict[str, Any], bool]:
    """(families, provisional). `rebuild` False: only a families answer already in memory (any age), none at
    all is {} - the view is then provisional."""
    from .families import fold as FF
    if rebuild:
        fam = FF.families(store) or {}
        # cg322: on the desktop `families` answers its last value while a refresh runs. A view made from it
        # (a new version of a list counted as a second list) must not be kept as the answer for this log.
        hit = getattr(store, "_families_cache", None)
        return fam, not (hit is not None and hit[1] is fam and hit[0] == FF._sig(store))
    hit = getattr(store, "_families_cache", None)
    if hit is None:
        return {}, True
    return hit[1] or {}, hit[0] != FF._sig(store)


def compute(store, rebuild: bool = True) -> Dict[str, Any]:
    """The requests of the project, from stored tables and document names only. JSON-safe.

    cg341: the work is bounded by what the project holds of request lists. Candidates first (a table whose
    headers read as a request list; one catalog query, no fold); a project with none returns at once. The
    document types are never asked for. The families fold is read only when it can matter (two lists that
    may be versions of one, or a document linked to a request that may be an older version), and only for
    those documents. `rebuild` False (the desktop engine, an AI app's process): a fold that is not already in
    memory is not built here; the view says `updating` and is made again once it is."""
    from .tabular import service as TS
    out = _empty()
    try:
        if not TS.supports_tables(store):
            return out
        live = {str(r["doc_id"]): str(r["source"] or r["doc_id"]) for r in store.query("SELECT doc_id, source FROM document")}
        tables = [t for t in TS.list_tables(store) if t["doc_id"] in live]
    except Exception:  # noqa: BLE001
        return out
    by_doc: Dict[str, List[Dict[str, Any]]] = {}
    for t in tables:
        by_doc.setdefault(t["doc_id"], []).append(t)
    # cheap first: only documents with a table whose headers read as a request list are read at all
    cands = [d for d, ts in by_doc.items() if not is_deck(live[d])
             and any(_qualifies(store, t, live[d]) is not None for t in ts)]
    if not cands:
        return out
    read: Dict[str, List[Dict[str, Any]]] = {}
    for d in sorted(cands):
        got = read_list(store, d, by_doc[d], live[d], cite=False)
        if got:
            read[d] = got
    if not read:
        return out
    provisional = False
    fam: Dict[str, Any] = {}
    have_fam = False

    def families() -> Dict[str, Any]:
        nonlocal fam, have_fam, provisional
        if not have_fam:
            have_fam = True
            try:
                fam, prov = _families_now(store, rebuild)
                provisional = provisional or prov
            except Exception:  # noqa: BLE001
                fam = {}
        return fam
    of, rank = {}, {}
    if len(read) > 1:                       # versions of one list can only be told among several
        f = families()
        of, rank = f.get("of") or {}, f.get("rank") or {}
    groups: Dict[Any, List[str]] = {}
    for d in read:
        groups.setdefault(of.get(d) or ("solo", d), []).append(d)
    newest: List[Tuple[str, Optional[str]]] = []          # (newest list doc, its previous version's doc)
    for members in groups.values():
        members.sort(key=lambda d: (rank.get(d, 0), d))
        newest.append((members[-1], members[-2] if len(members) > 1 else None))
    newest.sort(key=lambda x: (live[x[0]].casefold(), x[0]))
    lists: List[Dict[str, Any]] = []
    for d, prev in newest:                                  # the newest versions read once more, with places
        rows = read_list(store, d, by_doc[d], live[d], cite=True) or read[d]
        _prepare(rows)
        lists.append({"doc_id": d, "name": os.path.basename(live[d]), "rows": rows, "prev": prev})
    # which documents answer: every live document but the lists (all versions) and older versions of documents.
    # Linked first without the older versions; the families are asked only about the documents that got linked
    # (or, for a list numbered with bare small integers, whose links depend on how many names look alike, the
    # documents named so)
    stored = _stored_paths(store)
    docs = {d: {"name": os.path.basename(s.replace("\\", "/")) or d, "source": s, "stored": stored.get(d)}
            for d, s in live.items()}
    skip = set(read)
    link(lists, docs, skip)
    linked = {x["doc_id"] for ls in lists for r in ls["rows"] for x in r["docs"]}
    bare = False
    for ls in lists:
        refs = [_squash(_fold(r["ref"])) for r in ls["rows"] if r["ref"]]
        bare = bare or (bool(refs) and all(_BARE.match(x) for x in refs))
    if linked or bare:
        f = families()
        ask = set(docs) if bare else linked
        try:
            from .overview import keydocs
            older = keydocs.older_among(f, ask)
        except Exception:  # noqa: BLE001
            older = set()
        if older:
            for ls in lists:
                for r in ls["rows"]:
                    r["docs"] = []
            link(lists, docs, skip | older)
    # assemble
    dates = None
    if not rebuild:
        from .docdates import fold as DF
        dates, cur = DF.cached_dates(store)
        dates = dates if dates is not None else {}        # none in memory: no "as of" yet, and the view says so
        provisional = provisional or not cur
    as_of, as_key = None, None
    rows_out: List[Dict[str, Any]] = []
    counts = {s: 0 for s in STATUSES}
    cats: List[str] = []
    chg: List[Dict[str, Any]] = []
    for ls in lists:
        label, key = _date_of(store, ls["doc_id"], dates)
        if key is not None and (as_key is None or key > as_key):
            as_of, as_key = label, key
        elif as_of is None and label:
            as_of = label
        for r in ls["rows"]:
            status, note = r["base"], r["note"]
            if r["docs"] and status != "not_applicable" and not has_content(r["response"]):
                note = ("Marked open in the list; a document has arrived"
                        if status_word(r["status_text"]) == "open" else "")
                status = "received"
            r["id"] = f"{ls['doc_id']}|{r['table']}|{r['row']}"
            ds = r["docs"]
            row = {"id": r["id"], "ref": r["ref"], "category": r["category"], "request": _clip(r["request"], REQUEST_CHARS),
                   "response": _clip(r["response"], RESPONSE_CHARS), "status": status, "list_status": r["status_text"],
                   "note": note, "list": ls["name"], "doc_id": ls["doc_id"], "sheet": r["sheet"], "row": r["row"],
                   "char_start": r["char_start"], "char_end": r["char_end"],
                   "docs": ds[:LINKS_SHOWN], "docs_more": max(0, len(ds) - LINKS_SHOWN)}
            rows_out.append(row)
            counts[status] += 1
            if r["category"] and r["category"] not in cats:
                cats.append(r["category"])
        if ls["prev"]:
            old = read_list(store, ls["prev"], by_doc[ls["prev"]], live[ls["prev"]], cite=False) or []
            c = changes(ls["rows"], old)
            chg.append({"list": ls["name"], "doc_id": ls["doc_id"], "previous": os.path.basename(live[ls["prev"]]),
                        "previous_id": ls["prev"], **c})
    counts["total"] = len(rows_out)
    out.update(lists=[{"doc_id": ls["doc_id"], "name": ls["name"], "n": len(ls["rows"]),
                       "previous": os.path.basename(live[ls["prev"]]) if ls["prev"] else None} for ls in lists],
               rows=rows_out, counts=counts, as_of=as_of, categories=cats, changes=chg)
    if provisional:
        out["updating"] = True
    return out


def view(S, fresh: bool = False, persist: bool = False) -> Dict[str, Any]:
    """The cached view of the project S is bound to (last-good with a background refresh on the desktop,
    exact everywhere else). `persist`: on the desktop the value is also saved beside the project
    (`derived/lastgood/`) so the first read after a launch is served from it."""
    from . import lastgood
    store = S._store()
    _no_provisional_saved(store)
    # cg342: the exact readers (an agent's answer, the REST route, the findings for manage/session-start) build
    # the folds they need, as before cg341; only `quiet` (a page decoration) reads without them
    if persist and not fresh:
        body = lastgood.route(S, NAME, None, lambda: compute(store), persist=True, keep=_keep)
        if isinstance(body, dict) and "rows" in body:
            return body
    value, stale = lastgood.serve(store, NAME, None, lambda: compute(store), fresh=fresh, keep=_keep)
    return lastgood.mark_updating(value, stale)


def _no_provisional_saved(store) -> None:
    """cg342: a view made without the folds (`updating`) is never saved beside the project: the next launch, or
    another process, would load it at the log's own signature and never make it again."""
    from . import lastgood
    lastgood._entry(store, (NAME, None)).save_ok = _keep


def _keep(v: Any) -> bool:
    """cg322: a view made from families still being rebuilt is provisional: computed anew on the next read."""
    return not (isinstance(v, dict) and v.get("updating"))


def build(S) -> Dict[str, Any]:
    """The same, for `lastgood.route` (the REST route saves it beside the project)."""
    store = S._store()
    return compute(store)


def present(v: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The page's copy of the view: None when the project has no request list (no tab)."""
    return v if v and v.get("lists") else None


# ── reads ─────────────────────────────────────────────────────────────────────────────────────

_ALIASES = {"answered": "answered", "answer": "answered", "received": "received", "document received": "received",
            "document_received": "received", "doc received": "received", "outstanding": "outstanding",
            "open": "outstanding", "pending": "outstanding", "pointed": "pointed", "points elsewhere": "pointed",
            "see attached": "pointed", "not applicable": "not_applicable", "not_applicable": "not_applicable",
            "n/a": "not_applicable", "na": "not_applicable"}


def select(v: Dict[str, Any], status: Optional[str] = None, category: Optional[str] = None) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """(rows, error): the view's rows narrowed by status and category. A status that is not one is an error text."""
    rows = list(v.get("rows") or [])
    if status not in (None, ""):
        key = _ALIASES.get(_squash(_fold(status)).replace("-", " "))
        if key is None:
            return [], f"status must be one of: {', '.join(STATUSES)}"
        rows = [r for r in rows if r["status"] == key]
    if category not in (None, ""):
        c = _squash(_fold(category))
        rows = [r for r in rows if _squash(_fold(r["category"])) == c]
    return rows, None


def read_for_ai(S, status: Optional[str] = None, category: Optional[str] = None, limit: int = 200,
                fresh: bool = False) -> Dict[str, Any]:
    """What `manage(action="requests")` (fresh: an agent answer is exact) and `GET /api/v1/requests` (last-good on
    the desktop, `updating` when served stale) return."""
    v = view(S, fresh=fresh, persist=True)
    rows, err = select(v, status, category)
    if err:
        return {"error": err, "code": "bad_args"}
    try:
        n = max(1, min(int(limit or 200), ROW_CAP))
    except (TypeError, ValueError):
        n = 200
    out = {"lists": v.get("lists") or [], "as_of": v.get("as_of"), "counts": v.get("counts"),
           "categories": v.get("categories") or [], "total": len(rows), "returned": min(len(rows), n),
           "rows": rows[:n], "changes": v.get("changes") or []}
    if v.get("updating"):
        out["updating"] = True
    return out


def text_section(v: Optional[Dict[str, Any]], cap: int = 40) -> str:
    """The short "Requests" section of the text an AI app reads: the counts and the outstanding references."""
    if not v or not v.get("lists"):
        return ""
    c = v["counts"]
    names = ", ".join(x["name"] for x in v["lists"][:3])
    head = f"Requests ({names}" + (f", as of {v['as_of']}" if v.get("as_of") else "") + f"): {c['total']} requests, " \
           f"{c['answered']} answered, {c['received']} document received, {c['outstanding']} outstanding, " \
           f"{c['not_applicable']} not applicable" + (f", {c['pointed']} point elsewhere" if c.get("pointed") else "") + "."
    out = [r for r in v["rows"] if r["status"] == "outstanding"]
    if not out:
        return head
    refs = [r["ref"] or _clip(r["request"], 40) for r in out]
    more = f" and {len(refs) - cap} more" if len(refs) > cap else ""
    return head + " Outstanding: " + ", ".join(refs[:cap]) + more + ". manage(action=\"requests\") lists them."


# ── the Overview page ─────────────────────────────────────────────────────────────────────────

TAB_ID = "requests"


def _folds_ready(store) -> bool:
    """Are the two whole-project folds a view reads (families, document dates) in memory for the log as it is?"""
    try:
        from .docdates import fold as DF
        from .families import fold as FF
        hit = getattr(store, "_families_cache", None)
        _d, cur = DF.cached_dates(store)
        return hit is not None and hit[0] == FF._sig(store) and cur
    except Exception:  # noqa: BLE001
        return False


def _quiet_desktop(S, store) -> Tuple[Optional[Dict[str, Any]], bool]:
    """The desktop engine: what `lastgood` holds (this process's value, else the one saved beside the project),
    served at once, `updating` when older than the log. With none, the first compute is queued on the start-up
    queue (`lastgood.route(building=...)`) and the page has no tab yet. Never computes on the request."""
    from . import lastgood
    _no_provisional_saved(store)
    e = lastgood._reg(store).get((NAME, None))
    # cg342: a provisional value loaded from a file (an older build saved them) is made again too
    if e is not None and e.has and not e.running and _provisional(e.value) and _folds_ready(store):
        e.has = e.from_saved = False     # made while a fold was missing, and it is there now: made again behind
    body = lastgood.route(S, NAME, None, lambda: _desktop_compute(store), persist=True, building=_empty())
    if isinstance(body, dict) and body.get("startup") == "building":
        return None, True
    return (body if isinstance(body, dict) and "rows" in body else None), False


def _desktop_compute(store) -> Dict[str, Any]:
    """cg343: the desktop's queued compute (start-up queue or a refresher, never the page read). It reads with the
    folds in memory when it can; when one is missing (nothing on the desktop need have built it: the Overview build
    and the start-up queue build neither the document dates nor, always, the families) it builds what it needs
    itself, here, behind, so the tab settles with no other screen opened."""
    v = compute(store, False)
    if _provisional(v):
        v = compute(store, True)
    return v


def _provisional(v: Any) -> bool:
    return isinstance(v, dict) and bool(v.get("updating")) and not _keep(v)


def _quiet_behind(store) -> Tuple[Optional[Dict[str, Any]], bool]:
    """An AI app's own MCP process: the newest value in memory or saved beside the project, whatever its age;
    while it is older than the log, ONE background refresh (`lastgood.refresh_behind`) makes it again."""
    from . import lastgood
    cur = lastgood._sig(store)
    e = lastgood._entry(store, (NAME, None))
    if e.persist is None:
        e.persist = (NAME, None)
    e.save_ok = _keep
    value, current = None, False
    if e.has and isinstance(e.value, dict):
        value, current = e.value, e.sig == cur and cur is not None
    elif cur is not None:
        got = lastgood._load(store, NAME, None)
        if got is not None and lastgood._rewrites_ok(store, got[0], cur):
            value, current = got[1], tuple(got[0]) == tuple(cur)
    current = current and not _provisional(value)
    if not current:
        # cg342: the refresh runs BEHIND, on its own thread, so it may build the folds: made with only what is in
        # memory (none, in a process that answers an AI app) it was provisional at the log's own signature, never
        # made again, and saved so for the desktop's next launch
        def refresh():
            lastgood.serve(store, NAME, None, lambda: compute(store, True), fresh=True)

        def still_stale():
            return not (e.has and e.sig == lastgood._sig(store) and not _provisional(e.value))
        lastgood.refresh_behind(store, NAME, refresh, still_stale)
    if isinstance(value, dict) and "rows" in value:
        return (value if current else lastgood.mark_updating(value, True)), False
    return None, not current


def quiet(S) -> Tuple[Optional[Dict[str, Any]], bool]:
    """cg341: (view, pending) for a DECORATION of a page or a list: it never waits for `compute`.
      desktop engine   the last-good or saved view; none yet -> (None, True) and the compute is queued behind
      MCP process      the saved view; older than the log -> one background refresh behind
      anything else    exact (a script, a test): computed here, as before
    `pending` is True only when there is nothing to show yet and a view is on its way."""
    from . import derived, lastgood
    store = S._store()
    if lastgood.stale_allowed():
        return _quiet_desktop(S, store)
    if derived.background_ok():
        return _quiet_behind(store)
    return view(S), False


def for_page(S) -> Optional[Dict[str, Any]]:
    """The view for the Overview page, or None (no request list, it is still being made, or it cannot be read:
    the page has no tab). Never waits for the compute (cg341)."""
    return for_page_state(S)[0]


def for_page_state(S) -> Tuple[Optional[Dict[str, Any]], bool]:
    """(`for_page`, pending): pending says the tab may appear when the view in the making lands."""
    try:
        v, pending = quiet(S)
        return present(v), pending
    except Exception:  # noqa: BLE001 - a decoration never breaks the page
        return None, False


def add_tab(default: List[Dict[str, Any]], rq: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The app's default tabs with the Requests tab last, drawn only when the project has a request list. The
    block holds no data of its own: the page reads `requests` of the Overview."""
    if not rq:
        return default
    return default + [{"id": TAB_ID, "title": "Requests",
                       "blocks": [{"id": "b:requests", "kind": "builtin", "key": "requests", "title": "Requests",
                                   "width": "full", "data": None, "mark": "documents"}]}]
