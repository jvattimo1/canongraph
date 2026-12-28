"""Ended relationships: "Jane Doe, former CFO of Acme", "Jane left Acme in 2023", "worked at Acme
until 2023", "ex-Acme". An ended relation is HISTORY, not current. (cg36: so is a relation only
OLDER versions of a document state, when its latest version restates the document and no longer
names both ends — `families.service.older_only`, "only in an older version".)

Derived at READ time from what the log already holds — each accepted edge's evidence spans, the
sentence around them, and the authoritative document dates — so it is replay-deterministic by
construction and needs no new event. Per edge, the NEWEST source decides (by its document's "as
of" date; undated sources rank last): if it states the relation as over, the edge is `ended`;
if a newer source states it as current again, it is current. The edge is never removed — the
dossier shows it as "former" / "until 2023".

THE BINDING RULE (deliberately narrow, like timescope's): a past marker counts only when it sits
BETWEEN the two endpoint names ("Jane Doe, former CFO of Acme", "Jane left Acme"), or directly
before the first one ("Former Acme CFO Jane Doe"), or "until <date>" directly after the last one
("…at Acme until 2023") — and not inside a relative clause about someone else ("Anna, who
replaced the former CFO, works at Acme" ends nothing).
"""
from __future__ import annotations

import functools
import re
from typing import Any, Dict, List, Optional, Tuple

from . import fold as F

_PAST = re.compile(
    r"\b(?:former|formerly|previously|erstwhile|one-time|no\s+longer|used\s+to|"
    r"left|leaving|departed|quit|resigned(?:\s+from)?|stepped\s+down(?:\s+from)?|exited|"
    r"retired\s+from)\b|\bex-", re.IGNORECASE)
_CLAUSE = re.compile(r"\b(?:who|which|whom|whose|that)\b|,\s*and\b|;", re.IGNORECASE)
_UNTIL = re.compile(r"^\W{0,3}(?:until|till|through)\s+", re.IGNORECASE)


@functools.lru_cache(maxsize=1024)
def _lower(text: str) -> str:
    """cg29: `text.lower()` of a whole document, once per document — the graph snapshot asked
    for it twice per edge (3,500 edges: 5 s). Same string, same result."""
    return text.lower()


def _find(text: str, name: str, lo: int, hi: int) -> Optional[Tuple[int, int]]:
    if not name:
        return None
    i = _lower(text).find(str(name).lower(), lo, hi)
    return (i, i + len(name)) if i >= 0 else None


def _sentence(text: str, a: int, b: int, cap: int = 400) -> Tuple[int, int]:
    lo = max(text.rfind(". ", 0, a) + 2, text.rfind("\n", 0, a) + 1, 0, a - cap)
    m = re.compile(r"[.!?](?=\s|$)|\n").search(text, b)
    hi = min(m.end() if m else len(text), b + cap)
    return lo, hi


def ended_in(text: str, span: Tuple[int, int], from_name: str, to_name: str,
             doc_date: Optional[Tuple[int, int]] = None) -> Optional[Dict[str, Any]]:
    """{"text": "former" | "until 2023" | "left", "until"?: label} when the sentence holding
    `span` states the relation between the two names as over; None otherwise."""
    lo, hi = _sentence(text, span[0], span[1])
    fa = _find(text, from_name, lo, hi)
    ta = _find(text, to_name, lo, hi)
    if not fa or not ta:
        return None
    first, last = sorted([fa, ta])
    between = text[first[1]:last[0]]
    before = text[max(lo, first[0] - 24):first[0]]
    after = text[last[1]:min(hi, last[1] + 40)]
    marker = None
    m = _PAST.search(between)
    if m and not _CLAUSE.search(between[:m.start()]):
        marker = m.group(0)
    else:
        m = _PAST.search(before)
        if m and len(before[m.end():].split()) <= 3 and not _CLAUSE.search(before[m.end():]):
            marker = m.group(0)
    until = None
    u = _UNTIL.match(after)
    if u:
        from ..autonomy import timescope as T
        got = T.scope_in(after[:u.end() + 24], None, doc_date)
        if got and got.get("ended"):
            until = got.get("valid_until")
            marker = f"until {until}" if not marker else marker
    if not marker:
        return None
    out = {"text": " ".join(marker.lower().split())}
    if until:
        out["until"] = until
    return out


class _LazyTexts:
    """cg38: `{doc_id: text}` read one document at a time, on first use. `edge_status` only asks for
    the documents an edge cites, but `_texts` used to load EVERY document's body (`current_documents`)
    before the first neighbour — the largest single read on a dossier."""

    def __init__(self, store):
        self._store = store
        self._seen: Dict[str, str] = {}

    def get(self, doc_id, default=None):
        if doc_id is None:
            return default
        if doc_id not in self._seen:
            try:
                row = self._store.get_document(doc_id) or {}
            except Exception:  # noqa: BLE001
                row = {}
            self._seen[doc_id] = row.get("text") or ""
        return self._seen[doc_id] or default


def _texts(store) -> Dict[str, str]:
    if hasattr(store, "get_document"):
        return _LazyTexts(store)            # type: ignore[return-value]
    return {d["doc_id"]: d.get("text") or "" for d in store.current_documents()}


def edge_status(store, rel_key: str, frm: str, to: str, names: Dict[str, str],
                texts: Optional[Dict[str, str]] = None,
                dates: Optional[Dict[str, Optional[Dict]]] = None) -> Optional[Dict[str, Any]]:
    """The edge's `ended` block ({text, until?, as_of?}) when its newest source states it as over,
    else None."""
    from ..autonomy import trust as _t
    srcs = _t.index(store).rels.get((rel_key, frm, to)) or []
    if not srcs:
        return None
    texts = texts if texts is not None else _texts(store)
    dates = dates if dates is not None else F.dates(store)
    readings: List[Tuple[tuple, bool, Optional[Dict], Optional[str]]] = []
    for s in srcs:
        for sp in s.get("evidence") or []:
            if not isinstance(sp, dict):
                continue
            did = sp.get("doc_id")
            text = texts.get(did) or ""
            a, b = sp.get("char_start"), sp.get("char_end")
            if not isinstance(a, int) or not isinstance(b, int) or not 0 <= a <= b <= len(text):
                continue
            d = dates.get(did)
            dd = (int(d["from_month"]), int(d["to_month"])) if d else None
            got = ended_in(text, (a, b), names.get(frm, ""), names.get(to, ""), dd)
            readings.append((F.sort_key(d) or (-1, -1, ""), got is not None, got, did))
    if not readings:
        return None
    # cg36 (canongraph/families): stated ONLY by older versions of a document whose latest
    # version restates it in full and no longer names both ends — history as of that version
    try:
        from ..families import fold as _ff, service as _fs
        if _ff.enabled():
            fo = _fs.older_only(store, [r[3] for r in readings],
                                (names.get(frm, ""), names.get(to, "")), texts)
            if fo:
                d = dates.get(fo["older"])
                out = {"text": "only in an older version", "family": fo["family_id"],
                       "latest_doc_id": fo["latest"]}
                if d:
                    out["as_of"] = d.get("display")
                return out
    except Exception:  # noqa: BLE001 - families decorate; the edge stays current without them
        pass
    newest = max(r[0] for r in readings)
    top = [r for r in readings if r[0] == newest]
    if any(not r[1] for r in top):
        return None                        # the newest source states it as current
    got = dict(top[0][2])
    d = dates.get(top[0][3])
    if d:
        got["as_of"] = d.get("display")
    return got


def annotate_neighbors(store, out: Dict) -> None:
    """describe_entity: `ended` on each neighbour whose relationship is stated as over."""
    if not out.get("found") or not out.get("neighbors"):
        return
    eid = out.get("entity_id")
    names = {eid: out.get("name") or ""}
    for n in out["neighbors"]:
        names[n.get("entity_id")] = n.get("name") or ""
    texts = dates = None
    for n in out["neighbors"]:
        frm, to = (eid, n.get("entity_id")) if n.get("direction") == "out" else \
            (n.get("entity_id"), eid)
        if texts is None:
            texts, dates = _texts(store), F.dates(store)
        st = edge_status(store, n.get("rel_key"), frm, to, names, texts, dates)
        if st:
            n["ended"] = st


# ── ended relationships on passages, answers and context packs (CG 2.7) ─────────────────────

def _names_of(store, ids) -> Dict[str, str]:
    out: Dict[str, str] = {}
    try:
        for e in store.entities_by_ids(list(ids)):
            props = e.get("properties") or {}
            if isinstance(props, str):
                import json
                props = json.loads(props)
            out[e["entity_id"]] = props.get("name") or e.get("natural_key") or ""
    except Exception:  # noqa: BLE001
        pass
    return out


def ended_among(store, entity_ids) -> List[Dict[str, Any]]:
    """Every relationship between two of `entity_ids` whose newest source states it as over:
    [{rel_key, from_id, to_id, from, to, ended: {text, until?, as_of?}}]."""
    ids = {e for e in entity_ids if e}
    if len(ids) < 2:
        return []
    try:
        # only these entities' relationships (indexed), not every relationship of the project decoded
        # on every search; same order as the full read
        narrow = getattr(store, "relationships_with_endpoints", None)
        rows = narrow(sorted(ids)) if narrow is not None else store.current_relationships()
        rels = sorted((r for r in rows
                       if r.get("from_entity_id") in ids and r.get("to_entity_id") in ids),
                      key=lambda r: (str(r.get("rel_key")), str(r.get("from_entity_id"))))
    except Exception:  # noqa: BLE001
        return []
    if not rels:
        return []
    names = _names_of(store, ids)
    texts, dates = _texts(store), F.dates(store)
    out = []
    for r in rels:
        frm, to = r["from_entity_id"], r["to_entity_id"]
        st = edge_status(store, r["rel_key"], frm, to, names, texts, dates)
        if st:
            out.append({"rel_key": r["rel_key"], "from_id": frm, "to_id": to,
                        "from": names.get(frm, ""), "to": names.get(to, ""), "ended": st})
    return out


def annotate_passages(store, passages: List[Dict]) -> None:
    """`ended` on each passage that names both ends of a relationship a NEWER source states as
    over, when the passage itself does not say so ("Dana Reyes is CFO of Acme" in 2024, "Dana left
    Acme" in 2025): the answer must not state it as current. Information only; never hides."""
    ids = {m.get("id") for p in passages for m in (p.get("mentions") or []) if m.get("id")}
    for e in ended_among(store, ids):
        for p in passages:
            mine = {m.get("id") for m in (p.get("mentions") or [])}
            if e["from_id"] not in mine or e["to_id"] not in mine:
                continue
            text = p.get("text") or ""
            if ended_in(text, (0, len(text)), e["from"], e["to"]):
                continue                          # the passage itself says it is over
            p.setdefault("ended", []).append({
                "from": e["from"], "rel": e["rel_key"], "to": e["to"], **e["ended"]})


def ended_sentence(e: Dict[str, Any]) -> str:
    """"Dana Reyes works at Acme — ended (former · as of Mar 2026)"."""
    when = " · ".join(x for x in (e.get("text"), f"as of {e['as_of']}" if e.get("as_of")
                                  else None) if x)
    return (f"{e.get('from')} {str(e.get('rel') or e.get('rel_key') or '').replace('_', ' ')} "
            f"{e.get('to')} — ended ({when})")
