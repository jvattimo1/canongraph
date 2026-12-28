"""cg188 — the project's timeline is the PERSON'S. Dates found in the documents are only suggestions.

What the person does is stored as `overview_fact` events (events.py), read at GET time (no rebuild):

    date_add     {id, date, label, note, by: "you", doc_ids: []}      a date the person typed
    date_accept  {id, sid, date, label, note, by: "accepted", doc_ids: []}   a suggestion they took
    date_edit    {id, date?, label?, note?, doc_ids: []}              only the fields that changed
    date_remove  {id, doc_ids: []}
    date_dismiss {sid, doc_ids: []}                                   a suggestion they do not want
    date_source  {id, source: {doc_id, where?} | null, doc_ids: [doc_id]}   the one event that
                 names a document

A date's words are the person's and carry no document, so a redaction or purge of its source leaves
the date and its label (the owner's decision) and removes only `date_source`, the pointer: that
event alone lists the document in `doc_ids` and never holds a quote. A source changed or cleared is
written after a `null` pointer in one write, so redacting the new source does not bring the
replaced one back (the way `pnl_source` does it).

A `date` is `YYYY-MM-DD`, `YYYY-MM` or `YYYY`. A month sorts at its first day, a year at 1 January,
and `precision` says so. Nothing here calls Claude.
"""
from __future__ import annotations

import calendar
import hashlib
import os
import re
import secrets
from datetime import date as _date, datetime
from typing import Any, Dict, List, Optional, Tuple

from . import factsheet as F, timeline as T
from .events import KIND

LABEL_MAX = 120
NOTE_MAX = 500
WHERE_MAX = 120
MAX_DATES = 200
TEXT_DATES = 8                     # what an AI app is told

_DATE = re.compile(r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$")
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")

BAD_DATE = ("A date must be a day (2027-03-31), a month (2027-03) or a year (2027). "
            "Write it that way; a quarter or free text cannot go on the timeline.")
NO_DOC = "That document is not one of this project's documents."


class UnknownId(LookupError):
    """The id (a date's, or a suggestion's) is not on the timeline: the route answers 409."""


# ── the words ────────────────────────────────────────────────────────────────────────────

def today() -> _date:
    return datetime.now().date()


def parse(text: Any) -> Tuple[str, str]:
    """(the date as stored, its precision "day" | "month" | "year"). Raises ValueError with a
    sentence a person can read."""
    if not isinstance(text, str):
        raise ValueError(BAD_DATE)
    m = _DATE.match(text.strip())
    if not m:
        raise ValueError(BAD_DATE)
    y, mo, d = int(m.group(1)), m.group(2), m.group(3)
    if y < 1000:
        raise ValueError(BAD_DATE)
    try:
        if d is not None:
            _date(y, int(mo), int(d))
            return f"{y:04d}-{int(mo):02d}-{int(d):02d}", "day"
        if mo is not None:
            _date(y, int(mo), 1)
            return f"{y:04d}-{int(mo):02d}", "month"
    except ValueError:
        raise ValueError(f"{text.strip()} is not a real date. " + BAD_DATE)
    return f"{y:04d}", "year"


def _span(stored: str) -> Tuple[_date, _date]:
    """First and last day a stored date covers."""
    parts = [int(x) for x in stored.split("-")]
    if len(parts) == 3:
        d = _date(*parts)
        return d, d
    if len(parts) == 2:
        return _date(parts[0], parts[1], 1), _date(parts[0], parts[1], calendar.monthrange(*parts)[1])
    return _date(parts[0], 1, 1), _date(parts[0], 12, 31)


def sort_key(stored: str) -> str:
    return _span(stored)[0].isoformat()


def clean_label(v: Any) -> str:
    if not isinstance(v, str):
        raise ValueError("A date needs a label: say in a few words what happens that day.")
    t = " ".join(_CTRL.sub(" ", v).split())
    if not t:
        raise ValueError("A date needs a label: say in a few words what happens that day.")
    if len(t) > LABEL_MAX:
        raise ValueError(f"A label can be at most {LABEL_MAX} characters; this one has {len(t):,}. Shorten it.")
    return t


def clean_note(v: Any) -> Optional[str]:
    if v is None:
        return None
    if not isinstance(v, str):
        raise ValueError("A note must be text.")
    t = _CTRL.sub(" ", v.replace("\r\n", "\n").replace("\r", "\n")).strip()
    if len(t) > NOTE_MAX:
        raise ValueError(f"A note can be at most {NOTE_MAX} characters; this one has {len(t):,}. Shorten it.")
    return t or None


def clean_source(store, v: Any) -> Optional[Dict[str, Any]]:
    """{doc_id, where?} of one of the project's CURRENT documents (never free text), or None."""
    if v is None:
        return None
    if not isinstance(v, dict) or not isinstance(v.get("doc_id"), str) or not v["doc_id"] \
            or not (v.get("where") is None or isinstance(v.get("where"), str)):
        raise ValueError("A source is one of this project's documents, with a place in it if you like.")
    if v["doc_id"] not in F._live(store):
        raise ValueError(NO_DOC)
    where = " ".join(_CTRL.sub(" ", v.get("where") or "").split())[:WHERE_MAX]
    return {"doc_id": v["doc_id"], **({"where": where} if where else {})}


# ── what is stored ───────────────────────────────────────────────────────────────────────

class _State:
    def __init__(self):
        self.dates: Dict[str, Dict[str, Any]] = {}      # id -> record, in the order added
        self.accepted: Dict[str, str] = {}              # sid -> the date's id
        self.dismissed: set = set()


def fold(store) -> _State:
    """The timeline as the events leave it, oldest event first."""
    st = _State()
    src: Dict[str, Optional[Dict[str, Any]]] = {}
    for p in F.payloads(store, ("date_add", "date_accept", "date_edit", "date_remove",
                                "date_dismiss", "date_source")):
        a, i = p.get("action"), p.get("id")
        if a in ("date_add", "date_accept"):
            if i and i not in st.dates and isinstance(p.get("date"), str) and isinstance(p.get("label"), str):
                st.dates[i] = {"id": i, "date": p["date"], "label": p["label"], "note": p.get("note"),
                               "by": "accepted" if a == "date_accept" else "you", "sid": p.get("sid")}
                if a == "date_accept" and p.get("sid"):
                    st.accepted[p["sid"]] = i
        elif a == "date_edit" and i in st.dates:
            for k in ("date", "label", "note"):
                if k in p:
                    st.dates[i][k] = p[k]
        elif a == "date_remove":
            st.dates.pop(i, None)
            src.pop(i, None)
        elif a == "date_dismiss" and p.get("sid"):
            st.dismissed.add(p["sid"])
        elif a == "date_source" and i:
            s = p.get("source")
            src[i] = s if isinstance(s, dict) and s.get("doc_id") else None
    for i, rec in st.dates.items():
        rec["source"] = src.get(i)
    return st


def _write(S, store, events: List[Dict[str, Any]]) -> None:
    at = F._iso()
    evs = [{"kind": KIND, "actor": "person", "payload": {**e, "at": at}} for e in events]
    if not F.write(S, store, evs, {}):
        raise ValueError("The project changed while this was saved. Open it again and retry.")


def _source_events(did: str, source: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    # the null pointer first, naming no document: a redaction of the new source then leaves
    # "no source", never the one it replaced
    out = [{"action": "date_source", "id": did, "source": None, "doc_ids": []}]
    if source:
        out.append({"action": "date_source", "id": did, "source": source, "doc_ids": [source["doc_id"]]})
    return out


def _new_id() -> str:
    return "dt" + secrets.token_hex(5)


# ── the person's changes ─────────────────────────────────────────────────────────────────

def add_events(store, date: Any, label: Any, note: Any = None, source: Any = None,
               pending: int = 0) -> Tuple[str, List[Dict[str, Any]]]:
    """(id, the events `add` writes), written by nobody here. `pending`: dates about to be added in the
    same write (cg311: an approved proposal writes all of its ops at once)."""
    stored, _p = parse(date)
    label, note, src = clean_label(label), clean_note(note), clean_source(store, source)
    if len(fold(store).dates) + pending >= MAX_DATES:
        raise ValueError(f"A timeline can hold at most {MAX_DATES} dates. Remove one first.")
    did = _new_id()
    ev = [{"action": "date_add", "id": did, "date": stored, "label": label, "note": note, "by": "you",
           "doc_ids": []}]
    if src:
        ev += _source_events(did, src)[1:]
    return did, ev


def add(S, date: Any, label: Any, note: Any = None, source: Any = None) -> str:
    store = F.store_of(S)
    did, ev = add_events(store, date, label, note, source)
    _write(S, store, ev)
    return did


def edit(S, did: Any, changes: Dict[str, Any]) -> str:
    store = F.store_of(S)
    st = fold(store)
    if not isinstance(did, str) or did not in st.dates:
        raise UnknownId("There is no such date on the timeline.")
    p: Dict[str, Any] = {}
    if "date" in changes:
        p["date"] = parse(changes["date"])[0]
    if "label" in changes:
        p["label"] = clean_label(changes["label"])
    if "note" in changes:
        p["note"] = clean_note(changes["note"])
    ev: List[Dict[str, Any]] = []
    if p:
        ev.append({"action": "date_edit", "id": did, **p, "doc_ids": []})
    if "source" in changes:
        ev += _source_events(did, clean_source(store, changes["source"]))
    if not ev:
        raise ValueError("Nothing to change: give a date, a label, a note or a source.")
    _write(S, store, ev)
    return did


def remove(S, did: Any) -> str:
    store = F.store_of(S)
    if not isinstance(did, str) or did not in fold(store).dates:
        raise UnknownId("There is no such date on the timeline.")
    _write(S, store, [{"action": "date_remove", "id": did, "doc_ids": []}])
    return did


def accept(S, base: Optional[Dict[str, Any]], sid: Any, date: Any = None, label: Any = None) -> str:
    """Take a suggestion onto the timeline (its date and label may be adjusted as it goes). It keeps
    its source and is marked `by: "accepted"`."""
    store = F.store_of(S)
    cands = {c["sid"]: c for c in _candidates(base)}
    if not isinstance(sid, str) or sid not in cands:
        raise UnknownId("That date is no longer among those found in the documents.")
    st = fold(store)
    c = cands[sid]
    if _taken(st, c):
        return _taken(st, c)
    if date is None and not c["iso"]:
        raise ValueError("The documents state this date in words the timeline cannot hold "
                         f"({c['date']}). Give it as a day, a month or a year.")
    stored, _p = parse(date if date is not None else c["iso"])
    label = clean_label(label if label is not None else c["label"])
    src = None
    if c.get("doc_id") and c["doc_id"] in F._live(store):
        src = {"doc_id": c["doc_id"], **({"where": c["where"][:WHERE_MAX]} if c.get("where") else {})}
    if len(st.dates) >= MAX_DATES:
        raise ValueError(f"A timeline can hold at most {MAX_DATES} dates. Remove one first.")
    did = _new_id()
    ev = [{"action": "date_accept", "id": did, "sid": sid, "date": stored, "label": label, "note": None,
           "by": "accepted", "doc_ids": []}]
    if src:
        ev += _source_events(did, src)[1:]
    _write(S, store, ev)
    return did


def dismiss(S, base: Optional[Dict[str, Any]], sid: Any) -> str:
    store = F.store_of(S)
    cands = {c["sid"]: c for c in _candidates(base)}
    if not isinstance(sid, str) or sid not in cands:
        raise UnknownId("That date is no longer among those found in the documents.")
    if not _ids(cands[sid]) & fold(store).dismissed:
        _write(S, store, [{"action": "date_dismiss", "sid": sid, "doc_ids": []}])
    return sid


# ── what the page is served ──────────────────────────────────────────────────────────────

def _item_sid(it: Dict[str, Any]) -> str:
    raw = "|".join(str(it.get(k) or "") for k in ("doc_id", "date", "what", "where"))
    return "s_" + hashlib.sha1(raw.encode()).hexdigest()[:10]


def _sid(it: Dict[str, Any]) -> str:
    if it.get("fid"):
        return str(it["fid"])
    # a project built before cg188 has no fact id on its timeline items: a stable one from the item
    return _item_sid(it)


def _ids(c: Dict[str, Any]) -> set:
    """Every id a candidate was or is offered under: its fact id and the item's own (cg195: a choice
    made on a base built before cg188 names the item's id; the next build gives the fact id)."""
    return {c["sid"], _item_sid(c["item"])}


def _taken(st: "_State", c: Dict[str, Any]) -> Optional[str]:
    """The id of the person's date this candidate became, if it was accepted and is still there."""
    for k in _ids(c):
        if k in st.accepted and st.accepted[k] in st.dates:
            return st.accepted[k]
    return None


def _candidates(base: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Every date the documents state (the saved base's timeline), accepted or not."""
    out, seen = [], set()
    for it in (base or {}).get("timeline") or []:
        sid = _sid(it)
        if sid in seen or not it.get("date"):
            continue
        seen.add(sid)
        d, prec = T.parse_precise(it["date"])
        iso = (d.isoformat() if prec == "day" else d.strftime("%Y-%m")) if d else None
        out.append({"sid": sid, "date": str(it["date"]), "iso": iso, "label": str(it.get("what") or ""),
                    "doc_id": it.get("doc_id"), "document": it.get("document"), "where": it.get("where"),
                    "item": it})
    return out


def suggestions(base: Optional[Dict[str, Any]], store, live: Optional[Dict[str, Any]] = None
                ) -> List[Dict[str, Any]]:
    """The dates the documents state that the person has neither accepted nor dismissed, in the
    order the documents give them. Never part of `key_dates`."""
    from .page import source as _source
    st = fold(store)
    ids = set(live) if live is not None else set(F._live(store))
    out = []
    for c in _candidates(base):
        if _ids(c) & (set(st.accepted) | st.dismissed):
            continue
        if c.get("doc_id") and c["doc_id"] not in ids:
            continue
        out.append({"sid": c["sid"], "date": c["iso"] or c["date"], "label": c["label"],
                    "source": _source(c["item"])})
    return out


def serve(store, live: Optional[Dict[str, Any]] = None, now: Optional[_date] = None) -> List[Dict[str, Any]]:
    """The person's dates, sorted, each with its state against `now` (default: today)."""
    now = now or today()
    ids = set(live) if live is not None else set(F._live(store))
    rows = []
    for n, rec in enumerate(fold(store).dates.values()):
        try:
            _p = parse(rec["date"])
            first, last = _span(_p[0])
        except (ValueError, TypeError):
            continue
        row: Dict[str, Any] = {"id": rec["id"], "date": _p[0], "precision": _p[1], "label": rec["label"],
                               "note": rec.get("note") or "", "by": rec["by"]}
        if first == last:
            row["state"] = "past" if first < now else "today" if first == now else "upcoming"
            if first > now:
                row["in_days"] = (first - now).days
        else:                           # a month or a year: over when its last day is
            row["state"] = "past" if last < now else "upcoming"
            if first > now:
                row["in_days"] = (first - now).days
        s = rec.get("source")
        if s and s.get("doc_id") in ids:      # a pointer to a document that is gone is never served
            nm = os.path.basename(str((live or {}).get(s["doc_id"]) or s["doc_id"]))
            row["source"] = {"document": nm, "doc_id": s["doc_id"], "where": s.get("where"), "quote": "",
                             "char_start": None, "char_end": None}
        rows.append((first.isoformat(), n, row))
    rows.sort(key=lambda r: (r[0], r[1]))
    return [r[2] for r in rows]
