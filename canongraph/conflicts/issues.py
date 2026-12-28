"""cg83 — the Conflicts page as a call-out list, not an approve flow.

`issues(S, status)` -> where genuine disagreements are, in plain words, most important first, so a
person can see them and go check the sources. One ISSUE per (entity, measure): every pair of
statements underneath is folded in, copies of one document counted once ("same disagreement in 4
documents"). Differences the classifier explains (period, basis, rounding, newer version, call vs
document) are never issues; they are only counted (`explained`).

  headline     "Meridian Freight FY25 revenue: $41.0M in Audited accounts (p.12) vs $39.5M in Board
               deck (slide 4) — differs by $1.5M (3.7%)"
  sides        one per distinct value: its documents, each with where (page / cell), the quote with
               its span (the app opens the document there), source authority, date
  rank         0..1 — the size of the difference (absolute and relative), the measure's weight
               (revenue / EBITDA / headcount / contract value above minor items), the source
               authority gap and recency
  checked      a person's optional answer ("A is right" / "B is right" / "both valid" / "not a
               conflict" + a note). Never required; it moves the item to Checked and the checked value
               is what answers prefer.

`check(...)` records that answer through the existing question resolution (one undoable batch).
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from . import questions as Q

_BIG = {"revenue", "arr", "recurring_revenue", "ebitda", "net_income", "net_loss", "valuation",
        "cash", "funding", "headcount", "contract_value", "acv", "tcv", "gross_margin",
        "ebitda_margin", "customers", "debt", "net_debt"}
_MID = {"cost", "costs", "price", "budget", "capex", "opex", "bookings", "backlog", "fleet",
        "employees", "deal_size", "enterprise_value", "purchase_price"}


def measure_label(aspect: str) -> str:
    return re.sub(r"^(prop:|rel:)", "", str(aspect or "")).replace("_", " ").strip()


def _weight(aspect: str) -> float:
    a = re.sub(r"^(prop:|rel:)", "", str(aspect or "")).lower()
    if a in _BIG or any(w in a for w in ("revenue", "ebitda", "arr", "headcount", "contract")):
        return 1.0
    if a in _MID or any(w in a for w in ("cost", "price", "margin", "value", "debt")):
        return 0.6
    return 0.3


def _num(text: Any) -> Optional[float]:
    from .normalize import parse_number
    try:
        p = parse_number(str(text or ""))
    except Exception:  # noqa: BLE001
        return None
    v = (p or {}).get("value")
    return float(v) if isinstance(v, (int, float)) and v == v and abs(v) != float("inf") else None


def _money(v: float, like: str) -> str:
    from .display import format_value
    s = like or ""
    sym = "$" if "$" in s else "£" if "£" in s else "€" if "€" in s else ""
    return format_value(f"{sym}{v:.6f}".rstrip("0").rstrip("."), None) if sym else \
        format_value(f"{v:.6f}".rstrip("0").rstrip("."), None)


def _difference(values: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    nums = [(i, _num(v.get("value"))) for i, v in enumerate(values)]
    nums = [(i, n) for i, n in nums if n is not None]
    if len(nums) < 2:
        return None
    lo = min(nums, key=lambda x: x[1])
    hi = max(nums, key=lambda x: x[1])
    gap = hi[1] - lo[1]
    if gap == 0:
        return None
    base = max(abs(hi[1]), abs(lo[1])) or 1.0
    pct = gap / base
    shown = values[hi[0]].get("display") or values[hi[0]].get("value") or ""
    return {"abs": gap, "pct": pct, "abs_display": _money(gap, str(shown)),
            "pct_display": f"{pct * 100:.1f}%".replace(".0%", "%"), "between": [lo[0], hi[0]]}


def _where(store, cache: Dict[str, Any], src: Dict[str, Any]) -> Optional[str]:
    """Where in the document a quote sits: a sheet cell, "p.12", "slide 4", "line 40".

    cg163: this ran for EVERY issue before the sort and the `limit` slice, and for each cited
    chunk read the cited document's WHOLE text. It now runs for the shown slice only, and the text
    is read only when the locator needs it (a line or paragraph count: no page, not a sheet, a
    slide or a call), and then only up to the quote (`locators.text_upto`)."""
    from .. import locators
    cell = src.get("cell")
    if isinstance(cell, dict):
        # cg164: a table claim's cell is {table, row, column, sheet, src_row, src_col} and a
        # figure's is {where}; `str()` of the dict was shown as the place before
        if cell.get("where"):
            return str(cell["where"])
        if cell.get("src_col") and cell.get("src_row"):
            return f"{cell['sheet']}!{cell['src_col']}{cell['src_row']}" if cell.get("sheet") \
                else f"{cell['src_col']}{cell['src_row']}"
    elif cell:
        return str(cell)
    cid = src.get("chunk_id")
    if not cid:
        return None
    try:
        if cid not in cache:
            # cg163: `page_end` is not a column of document_chunk (only the chunk payload
            # records it): asking for it raised, and since cg83 every quote's `where` was None
            rows = store.query("SELECT page, heading_path, char_start, doc_id FROM "
                               "document_chunk WHERE chunk_id = ?", (cid,))
            cache[cid] = rows[0] if rows else None
        c = cache[cid]
        if not c:
            return None
        doc = c["doc_id"]
        if ("source", doc) not in cache:
            d = store.query("SELECT source FROM document WHERE doc_id = ?", (doc,))
            cache[("source", doc)] = d[0]["source"] if d else None
        source = cache[("source", doc)]
        at = src.get("char_start") if src.get("char_start") is not None else c["char_start"]
        text = None
        if locators.needs_text(source, page=c["page"], heading_path=c["heading_path"]):
            text = locators.text_upto(store, doc, at, cache)
        page_end = _page_end(store, cache, cid, source, c["page"])
        return locators.locator(source, page=c["page"], page_end=page_end,
                                heading_path=c["heading_path"], text=text, char_start=at)
    except Exception:  # noqa: BLE001
        return None


def _page_end(store, cache: Dict[str, Any], cid: str, source, page) -> Optional[int]:
    """cg163c: the last page of a PDF chunk that crosses a page break. It lives only in the
    `chunk_set_created` payload (not a `document_chunk` column), so it is read from there - only
    for a PDF chunk with a page, only for the shown slice, and the chunk set is parsed by SQLite
    (`json_each`), never the document text in Python. None when the chunk stays on one page."""
    if page is None or not str(source or "").lower().endswith(".pdf"):
        return None
    key = ("page_end", cid)
    if key not in cache:
        pe = None
        try:
            rows = store.query(
                "SELECT json_extract(j.value, '$.page_end') AS pe FROM event_log e, "
                "json_each(e.payload, '$.chunks') j WHERE e.kind = 'chunk_set_created' "
                "AND instr(e.payload, ?) > 0 AND json_extract(j.value, '$.chunk_id') = ? "
                "ORDER BY e.event_id DESC LIMIT 1", (cid, cid))
            if rows and rows[0]["pe"] is not None:
                pe = int(rows[0]["pe"])
        except Exception:  # noqa: BLE001 - the first page still says where
            pe = None
        cache[key] = pe
    return cache[key]


def _headline(entity: str, measure: str, values: List[Dict[str, Any]],
              diff: Optional[Dict[str, Any]]) -> str:
    def one(v):
        s = v["sources"][0] if v["sources"] else {}
        where = f" ({s['where']})" if s.get("where") else ""
        extra = f" + {v['documents'] - 1} more" if v["documents"] > 1 else ""
        return f"{v.get('display') or v['value']} in {s.get('name') or 'a document'}{where}{extra}"
    if diff:
        lo, hi = diff["between"]
        a, b = (values[hi], values[lo]) if hi != lo else (values[0], values[1])
        tail = f" — differs by {diff['abs_display']} ({diff['pct_display']})"
    else:
        a, b = values[0], values[1]
        tail = ""
    more = f" and {len(values) - 2} other value{'s' if len(values) > 3 else ''}" \
        if len(values) > 2 else ""
    return f"{entity} {measure}: {one(a)} vs {one(b)}{more}{tail}"


def _authority(S, side_src: Dict[str, Any]):
    return side_src.get("authority_rank")


def _rank(S, q: Dict[str, Any], diff: Optional[Dict[str, Any]], gap_auth: float,
          newest: Optional[int]) -> Dict[str, float]:
    parts = {"measure": _weight(q["aspect"]),
             "size": min(1.0, (diff["pct"] / 0.5)) if diff else 0.35,
             "authority": gap_auth,
             "recency": 1.0 if newest else 0.5,
             "materiality": float(q.get("materiality") or 0)}
    score = (0.30 * parts["measure"] + 0.30 * parts["size"] + 0.15 * parts["authority"]
             + 0.10 * parts["recency"] + 0.15 * parts["materiality"])
    parts["score"] = round(score, 4)
    return parts


def issues(S, status: str = "open", limit: int = 60, entity: Optional[str] = None,
           idx: Optional[Dict[str, Any]] = None, keep_raw: bool = False) -> Dict[str, Any]:
    """The Conflicts page. status: "open" (worth checking) | "checked" (a person answered).
    `idx` (cg161, the briefing): an index the caller already has; none is built here then.

    cg163: ranked and sliced BEFORE the per-quote work - `where` (a locator that may read the
    document) and the headline built from it are computed for the shown `limit` only; the rank
    never read them. The verdict filter runs before the mention view. Same output as before.
    cg164: `keep_raw` (the briefing) keeps each source's index cell (`_cell`) and claim kind
    (`_kind`) so the judge can describe a table cell from its table."""
    from . import authority as AU, service as CS
    if status not in ("open", "checked"):
        raise ValueError("status must be open or checked")
    if idx is None:
        idx = CS._read_index(S)
    about = CS.about_mention(S)
    # cg168: the findings a person may look at, and how many a rule explained per entity; a split
    # base answers both without reading its second file
    open_rows, auto_by_entity = CS.conflict_view(idx)
    every = CS._mention_view(open_rows, about, False)
    explained = sum(n for eid, n in auto_by_entity.items() if not about({"entity_id": eid or None}))
    want = "open" if status == "open" else "resolved"
    rows = [c for c in every if c.get("status") == want]
    if entity:
        e = entity.casefold()
        rows = [c for c in rows if e in (str(c.get("entity") or "").casefold(), c["entity_id"])]
    qs = Q.build(rows)
    s = S._store()
    try:
        st = AU.setting(s, stale_ok=True)     # cg156: a display; never recomputed per request
    except Exception:  # noqa: BLE001
        st = None
    by_id = idx.by_id_view() if hasattr(idx, "by_id_view") else idx["by_id"]
    out = []
    for q in qs:
        cs = [by_id[i] for i in q["conflict_ids"] if i in by_id]
        sides_by_claim = {}
        for c in cs:
            for sd in c["sides"]:
                sides_by_claim[sd["claim_id"]] = sd
        values = []
        ranks = []
        newest = None
        for v in q["values"]:
            srcs = []
            for src in v["sources"]:
                raw = sides_by_claim.get(src.get("claim_id")) or {}
                cls = raw.get("authority")
                rk = AU.rank(st, cls) if st and cls else None
                if rk is not None:
                    ranks.append(rk)
                newest = newest or raw.get("document_date")
                srcs.append({k: src.get(k) for k in (
                    "doc_id", "name", "quote", "char_start", "char_end", "chunk_id",
                    "document_date", "document_date_display", "trust")}
                    | {"document": raw.get("document"),
                       "where": None,          # filled for the shown slice (below)
                       "authority": raw.get("authority_label"), "authority_rank": rk,
                       "_cell": raw.get("cell"), "_kind": raw.get("source_kind")})
            values.append({"value": v["value"], "display": v.get("display") or v["value"],
                           "forms": v.get("forms") or [], "documents": v["documents"],
                           "trust": v.get("trust"), "sources": srcs})
        diff = _difference(values)
        gap_auth = (max(ranks) - min(ranks)) / max(1, (len(st["order"]) - 1)) \
            if ranks and st else 0.0
        parts = _rank(S, q, diff, gap_auth, newest)
        ent = q.get("entity") or q["entity_id"]
        res = next((c.get("resolution") for c in cs if c.get("resolution")), None)
        checked = None
        if status == "checked" and res:
            kept = None
            if res.get("resolution") == "pick" and res.get("pick") in (0, 1):
                kept = cs[0]["sides"][res["pick"]].get("display")
            checked = {"answer": res.get("resolution"), "kept": kept, "note": res.get("note"),
                       "by": res.get("actor"), "at": res.get("at")}
        out.append({
            "id": q["id"], "entity_id": q["entity_id"], "entity": ent, "aspect": q["aspect"],
            "measure": measure_label(q["aspect"]), "headline": None,
            "values": values, "difference": diff,
            "documents": q["documents"],
            "same_in": q["documents"],
            "klass": "genuine", "rank": parts["score"], "rank_parts": parts,
            "conflict_ids": q["conflict_ids"], "checked": checked})
    out.sort(key=lambda x: (-x["rank"], x["entity"] or "", x["measure"]))
    shown = out[:max(1, int(limit))]
    cache: Dict[Any, Any] = {}
    for it in shown:
        for v in it["values"]:
            for src in v["sources"]:
                src["where"] = _where(s, cache, {**src, "cell": src.get("_cell")})
        it["headline"] = _headline(it["entity"], it["measure"], it["values"], it["difference"])
    for it in out if not keep_raw else ():
        for v in it["values"]:
            for src in v["sources"]:
                src.pop("_cell", None)
                src.pop("_kind", None)
    companies: Dict[str, Dict[str, Any]] = {}
    for it in shown:
        g = companies.setdefault(it["entity_id"], {"entity_id": it["entity_id"],
                                                    "entity": it["entity"], "issues": [],
                                                    "top": 0.0})
        g["issues"].append(it)
        g["top"] = max(g["top"], it["rank"])
    n_open = len(out) if status == "open" else None
    if status != "open":
        n_open = sum(1 for x in Q.build([c for c in every if c.get("status") == "open"]))
    return {"status": status, "count": len(out), "shown": len(shown),
            "open": n_open if n_open is not None else 0,
            "checked": len(out) if status == "checked" else sum(
                1 for _ in Q.build([c for c in every if c.get("status") == "resolved"])),
            "explained": explained,
            "headline": (f"{len(out)} disagreement{'s' if len(out) != 1 else ''} worth checking"
                         if status == "open" else
                         f"{len(out)} checked"),
            "companies": sorted(companies.values(), key=lambda g: -g["top"]),
            "issues": shown}


def check(S, entity_id: str, aspect: str, answer: str, actor: str,
          keep_value: Optional[str] = None, note: Optional[str] = None) -> Dict[str, Any]:
    """A person's optional answer: `a` / `b` (that value is right), `both` (both valid), `neither`
    (not a conflict). One undoable batch (`undo_batch`)."""
    from . import service as CS
    mapping = {"a": "pick", "b": "pick", "pick": "pick", "both": "both_valid",
               "both_valid": "both_valid", "neither": "not_a_conflict",
               "not_a_conflict": "not_a_conflict"}
    if answer not in mapping:
        raise ValueError("answer must be a, b, both or neither")
    res = mapping[answer]
    if res == "pick" and not keep_value:
        raise ValueError("'keep_value' names the value that is right")
    return CS.resolve_question(S, entity_id, aspect, res, actor, keep_value, note)
