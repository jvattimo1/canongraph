"""cg170 — what the PERSON did to the page, kept with the project as events (kind `overview_fact`):
layout ops (tabs and blocks added, renamed, hidden, moved; a note's words; a question's text;
"restore the default layout"), and corrections of facts.

A note's text and a correction are the person's content: they survive every rebuild and go with the
project (its log). A correction names its source document (`doc_ids`), so a redaction or purge of that
document removes it. Nothing here calls Claude.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from . import factsheet as F
from .events import KIND

NOTE_MAX = 4000


def _write(S, payload: Dict[str, Any]) -> bool:
    payload = {**payload, "at": F._iso()}
    return F.write(S, S._store(), [{"kind": KIND, "actor": "person", "payload": payload}], {})


def add_op(S, *ops: Dict[str, Any]) -> bool:
    """One layout event holding `ops` (see layout.py)."""
    return _write(S, {"action": "layout", "ops": list(ops), "doc_ids": []})


def restore_default(S) -> bool:
    return add_op(S, {"op": "restore_default"})


def without_undone(store, events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """cg373: `events` (payloads, oldest first) without the ones a "set up like your last project of this kind" wrote (`carried`: its
    id) that the person took back (`carry_undo`). Nothing else is touched: a setting the person made since
    stays as it is. No extra read when nothing in `events` was carried."""
    if not any(isinstance(p, dict) and p.get("carried") for p in events):
        return events
    undone = {p.get("cid") for p in F.payloads(store, "carry_undo")}
    return [p for p in events if not (p.get("carried") and p["carried"] in undone)] if undone else events


def layout_events(store) -> List[Dict[str, Any]]:
    return without_undone(store, F.payloads(store, "layout"))


# ── corrections ──────────────────────────────────────────────────────────────────────────

def correct(S, fact_id: str, value: str, note: Optional[str] = None,
            index: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Keep the person's value for a fact. The original (value and source) stays behind it. Raises
    KeyError when the page has no such fact. `index` is `page.index_facts(...)` (build supplies it)."""
    if index is None:
        from . import build as BD
        index = BD.fact_index(S)
    p = correction_payload(fact_id, value, note, index)
    ok = _write(S, p)
    return {"slot": p["slot"], "kept": ok}


def correction_payload(fact_id: str, value: Any, note: Any, index: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """The record `correct` writes (cg311: an approved proposal writes this same record, with its other
    ops, in one write). KeyError when the page has no such fact."""
    f = index.get(fact_id)
    if f is None:
        raise KeyError(fact_id)
    value = str(value or "").strip()[:200]
    if not value:
        raise ValueError("a correction needs a value")
    from . import account as _AC, questions as _Q
    if str(f["slot"]).endswith("|sentiment") and _AC.is_sentiment_slot(f["slot"]):     # cg374: one of the five
        value = value.casefold()
        if value not in _Q.SENTIMENTS:
            raise ValueError("a sentiment is one of: " + ", ".join(_Q.SENTIMENTS))
    if str(f["slot"]).startswith("acct_companies|") and str(f["slot"]).endswith("|working_with"):
        value = value.casefold()                                                    # cg374: one of the four
        if value not in _Q.WORKING_WITH:
            raise ValueError("working_with is one of: " + ", ".join(_Q.WORKING_WITH))
    out = {"action": "correction", "slot": f.get("filed") or f["slot"], "value": value,
           "note": (str(note)[:NOTE_MAX] if note else None),
           "original": {"value": f["value"], "source": f["source"]},
           "doc_ids": [f["doc_id"]] if f.get("doc_id") else []}
    if isinstance(f.get("row"), dict):          # cg374: what identified the row when this was made
        out["identity"] = {k: str(f["row"].get(k) or "") for k in ("t", "n", "s")}
    return out


def undo_correction(S, fact_id: str, index: Optional[Dict[str, Dict[str, Any]]] = None) -> bool:
    if index is None:
        from . import build as BD
        index = BD.fact_index(S)
    f = index.get(fact_id)
    if f is None:
        raise KeyError(fact_id)
    # cg173: a slot carries the document's words (a customer's name): the undo goes with it too
    return _write(S, {"action": "correction_undo", "slot": f.get("filed") or f["slot"],
                      "doc_ids": [f["doc_id"]] if f.get("doc_id") else []})


def corrections(store) -> Dict[str, Dict[str, Any]]:
    """{slot: the live correction}: the newest per slot unless an undo came after it."""
    out: Dict[str, Dict[str, Any]] = {}
    for p in F.payloads(store, ("correction", "correction_undo")):   # one read: their order matters
        if p.get("action") == "correction":
            out[p["slot"]] = p
        elif p.get("action") == "correction_undo":
            out.pop(p["slot"], None)
    return out


# ── pins (cg174) ─────────────────────────────────────────────────────────────────────────

def pin(S, doc_id: str, pinned: bool) -> bool:
    """Pin (always a key document) or unpin (never one) a document. The event names the document,
    so a redaction of it removes the pin."""
    doc_id = str(doc_id or "")[:200]
    if not doc_id:
        raise ValueError("a pin needs a document")
    return _write(S, {"action": "pin", "doc_id": doc_id, "pinned": bool(pinned), "doc_ids": [doc_id]})


def pins(store) -> Dict[str, List[str]]:
    """{"add": [...], "remove": [...]} for `keydocs.choose`: the newest word per document."""
    state: Dict[str, bool] = {}
    for p in F.payloads(store, "pin"):
        state[str(p.get("doc_id"))] = bool(p.get("pinned"))
    return {"add": [d for d, v in state.items() if v], "remove": [d for d, v in state.items() if not v]}


def sites_exclude(S, doc_id: str, sheet: str, column: str, excluded: bool) -> bool:
    """cg186b: "not one of our locations": a table column the person leaves out of the Locations
    (`excluded` False undoes it). The event names the document, so a redaction removes it."""
    doc_id, column = str(doc_id or "")[:200], str(column or "")[:200]
    if not doc_id or not column:
        raise ValueError("a column to leave out needs its document and its header")
    return _write(S, {"action": "sites_exclude", "doc_id": doc_id, "sheet": str(sheet or "")[:200],
                      "column": column, "excluded": bool(excluded), "doc_ids": [doc_id]})


def sites_excluded(store) -> List[tuple]:
    """[(doc_id, sheet, column)] the person leaves out: the newest word per column."""
    state: Dict[tuple, bool] = {}
    for p in F.payloads(store, "sites_exclude"):
        state[(str(p.get("doc_id")), str(p.get("sheet") or ""), str(p.get("column")))] = bool(p.get("excluded"))
    return sorted(k for k, v in state.items() if v)


def measure_hide(S, row_id: str, label: str, doc_ids, hidden: bool) -> bool:
    """cg227: "not a key measure": a row of the key measures the person leaves out (`hidden` False
    brings it back). cg237: the note keeps the row's id only (a hash of the measure's folded name: no
    word of a document) and names no document, so a redaction of one of the row's documents does not
    bring the row back from another, and nothing of the redacted document stays in the note.
    `label` and `doc_ids` are accepted for the callers and not stored."""
    row_id = str(row_id or "")[:120]
    if not row_id.startswith("km:"):
        raise ValueError("a key measure's id starts with km:")
    return _write(S, {"action": "measure_hide", "id": row_id, "hidden": bool(hidden), "doc_ids": []})


def measures_hidden(store) -> Dict[str, str]:
    """{row id: label} the person left out: the newest word per row."""
    state: Dict[str, Any] = {}
    for p in without_undone(store, F.payloads(store, "measure_hide")):
        if p.get("hidden"):
            state[str(p.get("id"))] = str(p.get("label") or "")
        else:
            state.pop(str(p.get("id")), None)
    return state


# ── which statement the P&L is read from (cg185b) ────────────────────────────────────────

def set_pnl_source(S, doc_id: Optional[str], sheet: Optional[str] = None) -> bool:
    """The person's choice of the statement the Financials P&L comes from: a document and its sheet;
    None goes back to automatic. A choice names its document, so a redaction of it removes it."""
    doc_id = str(doc_id or "")[:200] or None
    sheet = (str(sheet)[:200] if sheet else None) if doc_id else None
    auto = {"action": "pnl_source", "doc_id": None, "sheet": None, "doc_ids": [], "at": F._iso()}
    if not doc_id:
        return F.write(S, S._store(), [{"kind": KIND, "actor": "person", "payload": auto}], {})
    # cg187: a choice is written after an "automatic" that names no document, in one write: when the
    # chosen document is redacted (its event deleted), the person's earlier, replaced choice does not
    # come back; automatic does
    return F.write(S, S._store(), [{"kind": KIND, "actor": "person", "payload": auto},
                                   {"kind": KIND, "actor": "person",
                                    "payload": {"action": "pnl_source", "doc_id": doc_id, "sheet": sheet,
                                                "doc_ids": [doc_id], "at": F._iso()}}], {})


def pnl_source(store) -> Optional[Dict[str, Any]]:
    """{doc_id, sheet} the person chose, or None (automatic): the newest word."""
    got = None
    for p in F.payloads(store, "pnl_source"):
        got = {"doc_id": p["doc_id"], "sheet": p.get("sheet")} if p.get("doc_id") else None
    return got


# ── what an AI app proposed (cg174) ──────────────────────────────────────────────────────

def ops_of(p: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The ops of a stored proposal: its `ops` (cg309), or the single `op` an earlier version wrote."""
    ops = p.get("ops")
    return list(ops) if isinstance(ops, list) and ops else [p.get("op") or {}]


def propose(S, by: str, summary: str, op: Any, *, drafted: bool = False, held: Optional[List[str]] = None) -> str:
    """Record a change an AI app proposes to the page: one op or a list of ops (types: `agent.OP_TYPES`),
    approved or declined as a whole. It waits for the person; nothing changes until they approve. The
    checks an AI app's proposal goes through are `agent.propose`'s; this only records. `drafted`: the
    page's own "Change this page" box wrote it from the person's sentence."""
    import secrets
    from . import agent
    ops = list(op) if isinstance(op, (list, tuple)) else [op]
    if not ops or any(not isinstance(o, dict) or o.get("type") not in agent.OP_TYPES for o in ops):
        raise ValueError("a proposal is " + ", ".join(agent.OP_TYPES))
    pid = "pr" + secrets.token_hex(4)
    _write(S, {"action": "proposal", "pid": pid, "by": str(by or "an AI app")[:60],
               "summary": str(summary or "")[:300], "op": ops[0], "ops": ops,
               **({"drafted": True} if drafted else {}),
               **({"held": [" ".join(str(h).split())[:200] for h in held[:6]]} if held else {}), "doc_ids": []})
    return pid


def proposals(store) -> List[Dict[str, Any]]:
    """The proposals the person has not answered, oldest first."""
    pend: Dict[str, Dict[str, Any]] = {}
    for p in F.payloads(store, ("proposal", "proposal_answer")):
        if p.get("action") == "proposal":
            pend[p["pid"]] = p
        elif p.get("action") == "proposal_answer":
            pend.pop(p.get("pid"), None)
    return list(pend.values())


def answer_proposal(S, pid: str, approve: bool) -> bool:
    """Approve (apply it to the page) or decline. False when there is no such pending proposal. An
    approval of one whose target has gone raises `agent.Gone` (nothing changes; it can be declined)."""
    p = next((x for x in proposals(S._store()) if x["pid"] == pid), None)
    if p is None:
        return False
    answer = {"action": "proposal_answer", "pid": pid, "approved": bool(approve), "doc_ids": []}
    if approve:
        # cg311: every op and the answer in ONE write: nothing of it lands unless all of it does
        from . import agent, view
        agent.apply(S, pid, ops_of(p), view.read(S, build=False)["page"]["tabs"], also=[answer], by=p.get("by"))
        return True
    _write(S, answer)
    return True


# ── which company the project, and each document, is about (cg201) ────────────────────────

ABOUT_NAME_MAX = 120
ABOUT_ALIASES_MAX = 10


def set_subject(S, name: Optional[str], aliases: Optional[List[str]] = None) -> bool:
    """The person's word for the company the project is about; `name` None goes back to the
    documents' answer. Its text is the person's own and names no document."""
    name = " ".join(str(name or "").split())[:ABOUT_NAME_MAX]
    al = [" ".join(str(a or "").split())[:ABOUT_NAME_MAX] for a in (aliases or [])]
    al = [a for a in al if a][:ABOUT_ALIASES_MAX]
    return _write(S, {"action": "subject_set", "name": name or None, "aliases": al if name else [],
                      "doc_ids": []})


def subject_word(store) -> Optional[Dict[str, Any]]:
    """{name, aliases} the person set, or None (automatic): the newest word."""
    got = None
    for p in F.payloads(store, "subject_set"):
        got = {"name": p["name"], "aliases": list(p.get("aliases") or [])} if p.get("name") else None
    return got


def set_doc_about(S, doc_id: str, about: Optional[str], company: Optional[str] = None) -> bool:
    """The person's word for one document: "subject", "other" (with the company's name, at most 120
    characters) or None (automatic). The word names its document, so a redaction removes it; it is
    written after an automatic word that names none, in one write, so the redaction never brings an
    older word back."""
    doc_id = str(doc_id or "")[:200]
    if not doc_id:
        raise ValueError("a word about a document needs the document")
    if about not in (None, "subject", "other"):
        raise ValueError("about must be subject, other or null")
    company = " ".join(str(company or "").split())[:ABOUT_NAME_MAX] or None
    auto = {"action": "doc_about", "doc_id": doc_id, "about": None, "company": None, "doc_ids": [],
            "at": F._iso()}
    ev = [{"kind": KIND, "actor": "person", "payload": auto}]
    if about:
        ev.append({"kind": KIND, "actor": "person", "payload": {
            "action": "doc_about", "doc_id": doc_id, "about": about,
            "company": company if about == "other" else None, "doc_ids": [doc_id], "at": F._iso()}})
    return F.write(S, S._store(), ev, {})


def doc_about_words(store) -> Dict[str, Dict[str, Any]]:
    """{doc_id: {about, company}} the person said: the newest word per document."""
    out: Dict[str, Dict[str, Any]] = {}
    for p in F.payloads(store, "doc_about"):
        d = str(p.get("doc_id"))
        if p.get("about") in ("subject", "other"):
            out[d] = {"about": p["about"], "company": p.get("company")}
        else:
            out.pop(d, None)
    return out
