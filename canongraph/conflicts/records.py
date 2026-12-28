"""Graph 2.0 K1 — record-level figure disagreements (the `observation` slots) as conflicts.

A SLOT is (subject, measure, period, basis) — observations/store.py. Two LIVE rows of one slot
with different values used to be flagged `conflict` by the query tool and nowhere else; now each
such slot is CLASSIFIED (conflicts/classify.classify_slot) and becomes one finding of the
conflicts index (detector `record`): auto-resolved with its reason unless it is genuine.

Work is proportional to the slots that changed: a slot's classification is memoised on the store
by (its live rows, the facts of their documents, the authority setting); a rebuild re-classifies
only slots whose key moved (`stats` counts them — a test reads it). Every input is a function of
the log, so a replay and an incremental apply give the same findings.
"""
from __future__ import annotations

import hashlib
import json
import threading
from typing import Any, Dict, List, Optional, Tuple

from . import authority as AU
from . import classify as K

stats = {"classified": 0, "reused": 0}
_LOCK = threading.Lock()

_SQL = ("SELECT o.* FROM observation o JOIN (SELECT subject_id, measure, period, basis FROM "
        "observation WHERE superseded_by IS NULL GROUP BY subject_id, measure, period, basis "
        "HAVING COUNT(DISTINCT value) > 1) c ON o.subject_id = c.subject_id AND "
        "o.measure = c.measure AND o.period = c.period AND o.basis = c.basis "
        "WHERE o.superseded_by IS NULL ORDER BY o.subject_id, o.measure, o.period, o.basis, "
        "o.seq, o.obs_id")


def slot_id(slot: Tuple[str, str, str, str]) -> str:
    return "cf:" + hashlib.sha256(("record|" + "|".join(slot)).encode()).hexdigest()[:16]


def conflicting_rows(store) -> Dict[Tuple[str, str, str, str], List[Dict[str, Any]]]:
    """{slot: live rows} for every slot holding two or more different live values."""
    try:
        rows = store.query(_SQL)
    except Exception:  # noqa: BLE001 - no observation table: no record conflicts
        return {}
    out: Dict[Tuple[str, str, str, str], List[Dict[str, Any]]] = {}
    for r in rows:
        out.setdefault((r["subject_id"], r["measure"], r["period"], r["basis"]), []).append(dict(r))
    # the sibling lines of one source (`part`s: a schedule naming one service twice) are ONE
    # reading of the slot, never a conflict among themselves (observations/store.readings)
    from ..observations.store import reading_values
    return {k: v for k, v in out.items() if len(reading_values(v)) > 1}


def span_of(period: str, fy: int) -> Optional[Tuple[int, int]]:
    try:
        from ..observations import periods as PD
        p = PD.normalise_period(period, fy)
    except Exception:  # noqa: BLE001
        return None
    if p is None or not p.resolved or p.start is None:
        return None
    return int(p.start), int(p.end)


def _doc_key(info: Dict[str, Any]) -> tuple:
    return (info.get("cls"), info.get("as_of"), json.dumps(info.get("covers"), sort_keys=True),
            info.get("core"), info.get("periods"), info.get("series_id"), info.get("series_rank"),
            info.get("name"))


def classify_all(store, info: "AU.DocInfo", st: Dict[str, Any], fy: int = 1
                 ) -> Dict[Tuple[str, str, str, str], Tuple[List[Dict[str, Any]], Dict[str, Any]]]:
    """{slot: (rows, classification)} — memoised per slot (see the module docstring)."""
    slots = conflicting_rows(store)
    with _LOCK:
        memo = getattr(store, "_k1_slot_memo", None)
        if memo is None:
            memo = {}
            try:
                store._k1_slot_memo = memo
            except Exception:  # noqa: BLE001
                pass
    st_key = (tuple(st.get("order") or ()), st.get("material_gap"), fy)
    out = {}
    fresh = {}
    for slot, rows in slots.items():
        key = (st_key, tuple((r["obs_id"], r["value"], r.get("cell"), r.get("period_rel"),
                              r.get("seq"), r.get("measure_raw"), r.get("unit"),
                              r.get("scale")) for r in rows),
               tuple(_doc_key(info.get(d)) for d in sorted({r["doc_id"] for r in rows})))
        hit = memo.get(slot)
        if hit is not None and hit[0] == key:
            stats["reused"] += 1
            k = hit[1]
        else:
            stats["classified"] += 1
            k = K.classify_slot(rows, info, st, span_of(slot[2], fy))
        fresh[slot] = (key, k)
        out[slot] = (rows, k)
    with _LOCK:
        memo.clear()                      # slots that left drop out; the rest carry forward
        memo.update(fresh)
    return out


def findings(S, store, corpus, reliability, info: "AU.DocInfo", st: Dict[str, Any]
             ) -> List[Dict[str, Any]]:
    from .detect import materiality, shown
    fy = getattr(corpus, "fy_start", 1) or 1
    got = classify_all(store, info, st, fy)
    out = []
    for slot, (rows, k) in sorted(got.items()):
        by = {r["obs_id"]: r for r in rows}
        cur, vs = by[k["current_obs"]], by[k["versus_obs"]]
        sides = [_side(cur, corpus, reliability, info, slot), _side(vs, corpus, reliability, info,
                                                                     slot)]
        ca, cb = _claim(cur, slot, corpus), _claim(vs, slot, corpus)
        gap = K._rel_gap(float(cur["value"]), float(vs["value"]))
        mat = materiality(ca, cb, {"gap": gap}, corpus, reliability)
        name = corpus.names.get(slot[0], slot[0])
        f = {"id": slot_id(slot), "detector": "record", "entity_id": slot[0], "entity": name,
             "aspect": slot[1], "verdict": "conflict",
             "compares": f"{name} · {slot[1]} · {slot[2]} · {slot[3]}",
             "reason": (f"{len({r['value'] for r in rows})} different values for {slot[1]} "
                        f"{slot[2]} ({slot[3]}) — " + "; ".join(
                            f"{shown(_val(r), {})} in {sides_doc(r, corpus)}" for r in rows[:6])),
             "materiality": mat["score"], "materiality_parts": mat["parts"], "vtype": "number",
             "slot": {"subject_id": slot[0], "measure": slot[1], "period": slot[2],
                      "basis": slot[3]},
             "values": [{"obs_id": r["obs_id"], "value": r["value"], "doc_id": r["doc_id"],
                         "document": sides_doc(r, corpus), "cell": r.get("cell"),
                         **({"klass": k["rows"][r["obs_id"]]["klass"],
                             "klass_reason": k["rows"][r["obs_id"]]["klass_reason"]}
                            if r["obs_id"] in k["rows"] else {"stands": True})}
                        for r in rows],
             "klass": k["klass"], "klass_reason": k["klass_reason"], "auto": k["auto"],
             "material_gap": float(st.get("material_gap", AU.MATERIAL_GAP)),
             "sides": sides}
        if k.get("klass_code"):
            f["klass_code"] = k["klass_code"]
        if k["auto"]:
            f["current"] = 0
        out.append(f)
    return out


def _val(r: Dict[str, Any]) -> str:
    v = float(r["value"])
    return str(int(v)) if v.is_integer() else f"{v:.6g}"


def sides_doc(r: Dict[str, Any], corpus) -> str:
    return (corpus.docs.get(r["doc_id"]) or {}).get("source") or r["doc_id"]


def _claim(r: Dict[str, Any], slot, corpus) -> Dict[str, Any]:
    doc = corpus.docs.get(r["doc_id"]) or {}
    return {"entity_id": slot[0], "doc_id": r["doc_id"], "vtype": "number",
            "source_kind": "table", "doc_date": doc.get("date"), "trust": None}


def _side(r: Dict[str, Any], corpus, reliability, info: "AU.DocInfo", slot) -> Dict[str, Any]:
    from ..autonomy.timescope import _label
    from .display import format_value
    doc = corpus.docs.get(r["doc_id"]) or {}
    d = doc.get("date")
    i = info.get(r["doc_id"])
    val = _val(r)
    claim = {"unit": r.get("unit"), "currency": r.get("currency")}
    return {"claim_id": r["obs_id"], "value": val, "display": format_value(val, claim),
            "quote": r.get("quote") or (f"{r.get('cell')}" if r.get("cell") else None),
            "doc_id": r["doc_id"], "document": doc.get("source") or r["doc_id"],
            "document_date": _label(*d) if d else None,
            "document_date_display": doc.get("date_display"), "chunk_id": r.get("chunk_id"),
            "char_start": r.get("char_start"), "char_end": r.get("char_end"),
            "source_kind": "record", "trust": None,
            "scope": {"period": slot[2], "basis": slot[3]},
            "reliability": reliability.of(r["doc_id"]),
            **({"cell": {"where": r["cell"]}} if r.get("cell") else {}),
            "period": slot[2], "period_basis": "relative" if r.get("period_rel") else "stated",
            "as_of": i.get("as_of_display"), "authority": i.get("cls"),
            "authority_label": AU.LABELS.get(i.get("cls") or "")}


# ── a person's decision covers the values it was made on ────────────────────────────────────

def decided_values(c: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
    """The snapshot a decision on this finding records: every live value of a record slot (not
    just the two sides shown). None for any other kind of finding."""
    if c.get("detector") != "record":
        return None
    return [{"obs_id": v["obs_id"], "value": v["value"], "doc_id": v.get("doc_id"),
             "document": v.get("document")} for v in c.get("values") or ()]


def new_values(decision: Dict[str, Any], values: List[Dict[str, Any]], material_gap: float
               ) -> List[Dict[str, Any]]:
    """The live `values` of a slot (rows with obs_id / value / document) that a person's
    decision did not cover: not in its snapshot AND materially different (more than the
    memory's material gap) from every value decided. A new row with a decided value, or an
    immaterial one, stays covered. A decision recorded before snapshots existed knows only its
    two sides' ids and values."""
    snap = decision.get("decided_values")
    if snap is None:
        snap = [{"obs_id": sd.get("claim_id"), "value": sd.get("value")}
                for sd in decision.get("sides") or ()]
    seen = {x.get("obs_id") for x in snap}
    decided = []
    for x in snap:
        try:
            decided.append(float(x.get("value")))
        except (TypeError, ValueError):
            pass
    out = []
    for v in values:
        if v.get("obs_id") in seen:
            continue
        try:
            x = float(v["value"])
        except (TypeError, ValueError):
            continue
        if all(K._rel_gap(x, d) > material_gap for d in decided):
            out.append(v)
    return out
