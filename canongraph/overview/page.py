"""cg170 — the answered facts as the page's blocks.

Pure functions from what the fact sheet found (scalar facts and table rows, each with its quote and
place) to the shapes the page branch proposed (`desktop/app/src/lib/overview.ts`): a `Fact` is
{id, slot, value (digits as written), unit?, period?, basis?, source{document, doc_id, where, quote,
char_start, char_end}, also?, corrected?}. A table with no rows gives no block (the page says "not
stated"). Coordinates come from the offline gazetteer (`geo`); a site with no certain match has
lat and lon null and still lists.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from . import factsheet as F, geo, layout as L, names as NM, numwords as NW, pnl as PNL, timeline as T

_CUR = re.compile(r"(?i)\b(EUR|USD|GBP|CHF|SEK|NOK|DKK|PLN|JPY|CAD|AUD)\b|[€$£]")
_SYM = {"€": "EUR", "$": "USD", "£": "GBP"}
_SCALE_MARK = {"bn": "B", "m": "M", "k": "K"}
_SCALE = (("bn", ("bn", "billion", "b")), ("m", ("m", "mn", "million")), ("k", ("k", "thousand")))


def source(f: Dict[str, Any]) -> Dict[str, Any]:
    return {"document": f.get("document") or "", "doc_id": f.get("doc_id") or "",
            "where": f.get("where"), "quote": f.get("quote") or "",
            "char_start": f.get("start"), "char_end": f.get("end")}


def split_value(value: Any, unit: Any = None) -> Tuple[str, Optional[str]]:
    """("41.2", "EUR m") from "EUR 41.2m"; the number as written (digits and its separators)."""
    t = str(value or "").strip()
    m = re.search(r"\d[\d.,]*", t)
    if not m:
        return t, (str(unit).strip() or None) if unit else None
    num = m.group(0).rstrip(".,")
    rest = (t[:m.start()] + " " + t[m.end():]).strip()
    cur = _CUR.search(t)
    c = (cur.group(1) or _SYM.get(cur.group(0), "")).upper() if cur else ""
    scale = ""
    tail = t[m.end():].strip().casefold()
    for k, words in _SCALE:
        if any(tail == w or tail.startswith(w + " ") or tail.startswith(w + ")") for w in words):
            scale = k
            break
    if tail.startswith("%") or "%" in t:
        u = "%"
        scale = ""
    else:
        u = " ".join(x for x in (c, scale) if x) or None
    given = str(unit).strip() if unit and str(unit).strip() else ""
    if given:
        u = given
    # cg201: a scale the document writes ("3.5K", "EUR 41.2m", "2 thousand") is never dropped
    # because a unit was supplied. Money keeps it in its unit ("EUR m"); a count keeps it on the
    # number ("3.5K"), so "3.5K employees" is never read as 3.5 employees.
    if scale and u != "%":
        money = bool(c) or bool(_CUR.search(given))
        words = {w for _k, ws in _SCALE for w in ws if _k == scale}
        have = {x for x in re.split(r"[^\w]+", given.casefold()) if x}
        if money or (given and given.casefold().split()[:1] and _CUR.match(given)):
            if not (have & words):
                u = (given + " " + scale).strip() if given else u
        else:
            num = num + _SCALE_MARK[scale]
            u = given or None
    return num, u


def fact(f: Dict[str, Any], slot: str, *, value: Any = None, unit: Any = None,
         period: Any = None, part: str = "") -> Dict[str, Any]:
    num, u = split_value(f.get("value") if value is None else value,
                         f.get("unit") if unit is None else unit)
    out: Dict[str, Any] = {"id": (f.get("fid") or f.get("id")) + (("#" + part) if part else ""),
                           "slot": slot, "value": num, "source": source(f)}
    if u:
        out["unit"] = u
    p = f.get("period") if period is None else period
    if p:
        out["period"] = p
    if f.get("basis"):
        out["basis"] = f["basis"]
    also = []
    for a in f.get("also") or []:
        v = (a.get("fields") or {}).get("value") if a.get("fields") else a.get("value")
        if v and a.get("document") != f.get("document"):
            n2, u2 = split_value(v, a.get("unit"))
            also.append({"value": n2, **({"unit": u2} if u2 else {}), "source": source(a)})
    for a in f.get("values") or []:
        n2, u2 = split_value(a.get("value"), a.get("unit"))          # cg213: a second value carries its unit and scale
        also.append({"value": n2, **({"unit": u2} if u2 else {}), "source": source(a)})
    if also:
        out["also"] = also
    cb = [{"value": split_value(a.get("value"), a.get("unit"))[0], **({"unit": split_value(a.get("value"), a.get("unit"))[1]} if split_value(a.get("value"), a.get("unit"))[1] else {}),
           "by": a.get("by") or "", "source": source(a)} for a in f.get("corrected_by") or []]
    if cb:
        out["corrected_by"] = cb          # cg238: the figure a correction replaced, still reachable
    return out


def _text_fact(f: Dict[str, Any], slot: str) -> Dict[str, Any]:
    out = {"id": f.get("fid") or f.get("id"), "slot": slot, "value": str(f.get("value") or ""),
           "source": source(f)}
    if f.get("period"):
        out["period"] = f["period"]
    return out


# ── tiles and the one line ───────────────────────────────────────────────────────────────

TILES = (("revenue", "Revenue"), ("ebitda", "EBITDA"), ("growth", "Growth"), ("employees", "Employees"))


def _tile_fact(f: Dict[str, Any], qid: str) -> Dict[str, Any]:
    """cg242: a number tile shows a number. An answer stated in WORDS ("nine ... employees and seven ...
    contracted programmers") is read as the count it states (the count of what the tile is about; contractors are
    never added to employees) and the sentence stays as a small `note`; when no count can be read the tile shows
    "Stated in words" (`words` true) with the sentence as the note, never a sentence in headline type."""
    out = fact(f, qid)
    if f.get("kind") == "number" or qid in ("revenue", "ebitda", "growth", "employees"):
        w = NW.tile(f.get("value"), qid)
        if w is not None:
            out["value"] = w["value"]
            out["note"] = w["note"]
            if w["words"]:
                out["words"] = True
                out.pop("unit", None)
            elif w.get("unit"):
                out["unit"] = w["unit"]
            else:
                out.pop("unit", None)
        for a in out.get("also") or []:                 # a second document's answer in words is a count (or "Stated in words") too
            wa = NW.tile(a.get("value"), qid)
            if wa is not None:
                a["value"], a["note"] = wa["value"], wa["note"]
                if wa["words"]:
                    a["words"] = True
                a.pop("unit", None)
    return out


def _entries(f: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The answers of one number question: the lead answer and the values from other documents, no group figure."""
    if not f:
        return []
    return [a for a in [f] + list(f.get("values") or []) + list(f.get("also") or [])
            if a.get("value") and str(a.get("scope") or "").casefold() != "group" and (a.get("fid") or a.get("id"))]


_AHEAD_BASIS = ("forecast", "budget", "plan", "projected", "estimate", "estimated")


def headline_period(pnl: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """cg294: the ONE period of the headline's financial tiles, from the statement (a table's or a summary
    table's): the latest ACTUAL year in which revenue is stated; only when no actual year states revenue, the
    latest forecast year (`forecast` true). {period (a pnl period), forecast, revenue, ebitda: (line id, cell | None)}."""
    if not pnl or not pnl.get("periods"):
        return None
    lines = {ln["id"]: ln for ln in pnl.get("lines") or []}
    rev = lines.get("net_sales")
    if not rev:
        return None
    best: Dict[bool, Optional[Dict[str, Any]]] = {False: None, True: None}
    for p in pnl["periods"]:
        c = (rev["cells"] or {}).get(p["id"])
        if not c or c.get("not_stated") or p.get("part") not in ("FY", "LTM", None) or not p.get("year") \
                or str(c.get("scope") or "").casefold() == "group":          # cg295: a group figure is not the company's
            continue
        fc = str(p.get("basis") or "").casefold() in _AHEAD_BASIS or str(c.get("basis") or "").casefold() in _AHEAD_BASIS \
            or bool(c.get("forecast"))
        # a year in which the operating line is stated too comes first: revenue of an extension year whose
        # EBITDA is "to be determined", beside "not stated", tells less than the last complete year
        both = any(((lines[x]["cells"] or {}).get(p["id"]) or {}).get("value") is not None
                   and not ((lines[x]["cells"] or {}).get(p["id"]) or {}).get("not_stated")
                   for x in ("ebitda", "ebit") if x in lines)
        key = (both, p["year"], p.get("part") == "FY")
        cur = best[fc]
        if cur is None or key > cur["key"]:
            best[fc] = {"key": key, "period": p, "cell": c}
    pick = best[False] or best[True]
    if pick is None:
        return None
    fc = pick is best[True] and best[False] is None
    pid = pick["period"]["id"]
    eb: Tuple[str, Optional[Dict[str, Any]]] = ("ebitda", None)
    for lid in ("ebitda", "ebit"):            # cg295: the line that states that year (the one `both` counted), EBITDA first
        if lid in lines:
            c = (lines[lid]["cells"] or {}).get(pid)
            if eb[1] is None or eb[1].get("not_stated"):
                if lid == "ebitda" or (c is not None and c.get("value") is not None and not c.get("not_stated")):
                    eb = (lid, c)
    return {"period": pick["period"], "forecast": fc, "revenue": ("net_sales", pick["cell"]), "ebitda": eb,
            "doc": (pnl.get("spine") or {})}


def _headline_tiles(h: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """{"revenue": fact, "ebitda": fact} of the headline period: the EBITDA cell of that same year with its sign,
    or "not stated" for that year."""
    pid = h["period"]["id"]
    out: Dict[str, Dict[str, Any]] = {}
    for qid, (lid, cell) in (("revenue", h["revenue"]), ("ebitda", h["ebitda"])):
        if cell is not None and not cell.get("not_stated"):
            f = _pnl_fact(lid, cell, pid)
        else:
            sp = h.get("doc") or {}
            f = {"id": f"pnl:{lid}:{pid}", "slot": f"pnl|{lid}|{pid}", "value": NOT_STATED, "period": pid, "not_stated": True,
                 "source": {"document": sp.get("document") or "", "doc_id": sp.get("doc_id") or "", "where": None,
                            "quote": f"{PNL.LINE_INFO.get(lid, (qid.title(),))[0]}: not stated for {pid}",
                            "char_start": None, "char_end": None}}
        if h["forecast"]:
            f["forecast"] = True
            f["basis"] = "forecast"
            f["note"] = "forecast"
        f["slot"] = qid          # cg295: the tile's own slot, so the person's correction of the tile survives the rebuild
        out[qid] = f
    return out


def _headline_from_facts(facts: Dict[str, Dict[str, Any]]) -> Optional[Dict[str, Dict[str, Any]]]:
    """cg294: with no statement, the same rule over the quoted answers: revenue of the latest actual year (else the
    latest forecast year); EBITDA of the same year and kind, or "not stated" (an EBITDA with no year is left as it is)."""
    f_rev = facts.get("revenue")
    cands = [(F._year(a.get("period")), F.is_forecast(a), a) for a in _entries(f_rev)]
    cands = [c for c in cands if c[0]]
    if not cands:
        return None
    for fc in (False, True):
        pool = [c for c in cands if c[1] == fc]
        if pool:
            y, _fc, rev = max(pool, key=lambda c: c[0])
            break
    out: Dict[str, Dict[str, Any]] = {"revenue": rev}
    f_eb = facts.get("ebitda")
    ents = _entries(f_eb)
    if ents:
        same = [a for a in ents if F._year(a.get("period")) == y and F.is_forecast(a) == fc]
        yearless = [a for a in ents if not F._year(a.get("period"))]
        if same:
            out["ebitda"] = same[0]
        elif yearless and len(ents) == len(yearless):
            out["ebitda"] = ents[0]
        else:
            lead = ents[0]
            out["ebitda"] = {**{k: lead.get(k) for k in ("fid", "id", "document", "doc_id", "where")},
                             "value": NOT_STATED, "period": rev.get("period"), "not_stated": True,
                             "quote": f"EBITDA: not stated for {rev.get('period')}", "kind": "number"}
    return out


def _grouped(v: Any) -> Any:
    """cg295: a statement's plain number in the headline is written with thousands separators, as a quoted one is."""
    m = re.fullmatch(r"(-?)(\d+)(\.\d+)?", str(v or ""))
    if not m:
        return v
    return f"{m.group(1)}{int(m.group(2)):,}{m.group(3) or ''}"


def headline_facts(facts: Dict[str, Dict[str, Any]], pnl: Optional[Dict[str, Any]] = None
                   ) -> Dict[str, Dict[str, Any]]:
    """cg294: the headline's revenue and EBITDA as fact dicts of ONE period (see `headline_period`); {} when no period
    can be told (the quoted answers then stand as they are). Used for the tiles and for the one-line description."""
    h = headline_period(pnl)
    if h is not None:
        t = _headline_tiles(h)
        y = h["period"].get("year")
        pid = h["period"]["id"]
        out = {}
        # the quoted answers of that same year and kind keep their own unit and scale, but only when EVERY stated
        # tile has one: one tile quoted ("746,095", "2024") beside one from the statement ("-159833", "FY2024")
        # showed two formats and two period labels for one year (cg295). Both tiles carry the statement's period.
        quoted = {}
        for qid, f in t.items():
            if not f.get("not_stated"):
                same = [a for a in _entries(facts.get(qid)) if F._year(a.get("period")) == y and F.is_forecast(a) == h["forecast"]]
                if same:
                    quoted[qid] = same[0]
        use_quoted = all(qid in quoted for qid, f in t.items() if not f.get("not_stated"))
        for qid, f in t.items():
            if use_quoted and qid in quoted:
                out[qid] = {**quoted[qid], "period": pid}
                continue
            if not f.get("not_stated"):
                f["value"] = _grouped(f["value"])
            val = f["value"]
            out[qid] = {"fid": f["id"], "id": f["id"], "label": "Revenue" if qid == "revenue" else "EBITDA", "kind": "number",
                        "value": val, "unit": f.get("unit"), "period": f["period"], "quote": f["source"]["quote"],
                        "doc_id": f["source"]["doc_id"], "document": f["source"]["document"],
                        "where": f["source"].get("where"), "start": f["source"].get("char_start"),
                        "end": f["source"].get("char_end"), "basis": "forecast" if h["forecast"] else (f.get("basis") or "actual"),
                        "not_stated": bool(f.get("not_stated")), "_tile": f}
        return out
    return _headline_from_facts(facts) or {}


def tiles(facts: Dict[str, Dict[str, Any]], tables: Dict[str, List[Dict[str, Any]]],
          reading_on: bool, found: Optional[Dict[str, Any]] = None,
          pnl: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """`found`: what the tables name (`sites.find`); the Sites tile counts the SAME merged sites the
    Locations tab lists (cg186), and is served also when Reading is off."""
    merged = locations(tables.get("t_sites") or [], found)
    more = location_more(merged, found)
    st = site_tile(merged, more)
    if not reading_on:
        return [st] if st else []
    out = []
    head = headline_facts(facts, pnl)                    # cg294: revenue and EBITDA of ONE year
    for qid, label in TILES:
        f = facts.get(qid)
        if qid in head:
            out.append({"key": qid, "label": label, "fact": _headline_tile(head[qid], qid), "pending": False})
            continue
        out.append({"key": qid, "label": label, "fact": _tile_fact(f, qid) if f else None,
                    "pending": False})
    if st:
        out.append(st)
    sysrows = [r for r in NM.drop_rows(tables.get("t_systems") or [], "name") if r["fields"].get("category") in ("erp", "crm")]
    if sysrows:
        out.append({"key": "systems", "label": "Core systems", "fact": None,
                    "detail": ", ".join(r["fields"]["name"] for r in sysrows[:4])})
    return [t for t in out if t["fact"] or t.get("detail") or t.get("value")]


def _headline_tile(h: Dict[str, Any], qid: str) -> Dict[str, Any]:
    if "_tile" in h:                                   # from a statement
        return dict(h["_tile"])
    if h.get("not_stated"):
        out = fact(h, qid)
        out.update(value=NOT_STATED, not_stated=True)
        out.pop("unit", None)
        return out
    out = _tile_fact(h, qid)
    raw = re.sub(r"^[^\d\-\u2212(]*", "", str(h.get("value") or "").strip())
    if raw[:1] in ("-", "\u2212", "(") and not str(out.get("value") or "").startswith("-") and qid in ("revenue", "ebitda") \
            and not out.get("words"):
        out["value"] = "-" + str(out["value"])                     # a loss stays negative
    if F.is_forecast(h):
        out["forecast"] = True
    return out


def one_line(summ: Dict[str, Any], index: Dict[str, Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    s = (summ.get("sentences") or [None])[0]
    if not s:
        return None
    ids = [i for i in s["facts"] if i in index]
    if not ids or len(s["facts"]) != len(ids):
        return None                        # not traceable to facts that still exist
    return {"id": "line", "value": s["text"], "facts": ids, "source": index[ids[0]]["source"]}


# ── tables ───────────────────────────────────────────────────────────────────────────────

PASSAGES_LABEL = "From quoted passages"
PASSAGES_NOTE = ("No statement table of the company's own was found, so these figures are only those its documents "
                 "quote in a sentence, each cited.")


def financials(rows: List[Dict[str, Any]], pnl: Optional[Dict[str, Any]] = None,
               facts: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """The Financials tab. With a P&L read from the tables (`pnl.pnl`, cg185) it is that P&L, and the
    fact sheet's `t_financials` metrics fill only the lines the tables did not give (marked
    `from: "passage"`) and only from the statement's own document or where they tie to it (cg242: one
    statement, one source). With none it is a small statement built ONLY from the company's quoted figures
    (the `t_financials` rows, else the revenue and result the tiles quote), labelled "From quoted passages"
    with one sentence saying so; never another document's table."""
    legacy = _passage_financials(rows)
    if not pnl:
        legacy = legacy or _tile_financials(facts or {})
        if legacy:
            legacy["passages"] = {"label": PASSAGES_LABEL, "note": PASSAGES_NOTE}
        return legacy
    return _pnl_financials(pnl, legacy)


def _amount(value: Any, unit: Any) -> Optional[float]:
    """The number in its base scale (EUR k -> x1000), None when the scale is unknown."""
    try:
        v = float(str(value).replace(",", "").replace("\u00a0", "").replace(" ", ""))
    except ValueError:
        return None
    sc = PNL._scale_of(unit if unit else None)
    if sc is None and unit and PNL._currency_of(unit) and len(str(unit).split()) == 1:
        sc = 1.0                                  # whole units of a currency ("USD")
    return v * sc if sc else None


def passage_ok(cell: Dict[str, Any], statement_doc: str, anchor: Optional[Dict[str, Any]],
               currency: Optional[str] = None) -> bool:
    """cg242: may a figure quoted from a passage stand in the statement's table? Only when it is from the
    SAME document as the statement, or it TIES to the statement's own cell for that line and year (equal
    within rounding in the same unit after scaling). A different currency never stands."""
    cur = PNL._currency_of(cell.get("unit")) if cell.get("unit") else None
    if currency and cur and cur != currency:
        return False
    if (cell.get("source") or {}).get("doc_id") == statement_doc:
        return True
    if anchor is None:
        return False
    a = _amount(cell.get("value"), cell.get("unit"))
    b = _amount(anchor.get("value_num"), anchor.get("unit"))
    return a is not None and b is not None and abs(a - b) <= PNL.TOL_ANCHOR * max(abs(a), abs(b), 1e-9)


def _rescale(value: Any, unit: Any, to: Any) -> Optional[str]:
    """`value` in `unit` written in the unit `to` (same currency, both scales known), or None."""
    if PNL._currency_of(unit or None) != PNL._currency_of(to or None):
        return None
    a = _amount(value, unit)
    sc = PNL._scale_of(to or None) or (1.0 if PNL._currency_of(to or None) else None)
    if a is None or sc is None:
        return None
    v = a / sc
    if abs(v - round(v)) < 1e-6:
        return f"{int(round(v)):,}"
    return f"{v:,.3f}".rstrip("0").rstrip(".")


def one_unit(m: Dict[str, Any], prefer: Any = None) -> Dict[str, Any]:
    """cg245: ONE unit per line of a statement built from quoted figures. The line's unit is the one most of its cells
    are written in; a cell of the same currency in another scale is written in it (`scaled_from` keeps what the
    passage said); a cell of another currency or an unknown scale is left out of the line (never dollars beside
    thousands, never euros beside dollars)."""
    cells = [c for c in m["cells"].values() if c]
    units = [c.get("unit") for c in cells if c.get("unit")]
    if not units:
        return m
    # the most cells' unit; on a tie the lead figure's (`prefer`), then the unit whose currency most cells share
    curs = [PNL._currency_of(u) for u in units]
    lead = max(units, key=lambda u: (units.count(u), u == prefer, curs.count(PNL._currency_of(u)), -units.index(u)))
    for p, c in list(m["cells"].items()):
        if not c or c.get("unit") == lead:
            continue
        v = _rescale(c.get("value"), c.get("unit"), lead)
        if v is None:
            m["cells"][p] = None
            m.setdefault("left_out", []).append({"period": p, "unit": c.get("unit"), "why": "another unit"})
            continue
        m["cells"][p] = {**c, "value": v, "unit": lead, "scaled_from": c.get("unit")}
    m["unit"] = lead
    return m


def _tile_financials(facts: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A small statement from the revenue and result lines the key documents QUOTE (the tiles' own facts),
    one cell per year, each cited. A group figure, a forecast and a year-less figure are not used."""
    periods: Dict[int, str] = {}
    metrics: List[Dict[str, Any]] = []
    for qid, label in (("revenue", "Net sales"), ("ebitda", "EBITDA")):
        f = facts.get(qid)
        if not f:
            continue
        # cg245: one basis per line: an adjusted and a reported figure are two lines, never two years of one
        by_basis: Dict[str, Dict[int, Dict[str, Any]]] = {}
        for a in [f] + list(f.get("values") or []) + list(f.get("also") or []):
            if str(a.get("scope") or "").casefold() == "group" or not a.get("value") or F.is_forecast(a):
                continue
            y = F._year(a.get("period"))
            b = str(a.get("basis") or "").casefold()
            if not y or y in by_basis.get(b, {}):
                continue
            by_basis.setdefault(b, {})[y] = a
        many = len(by_basis) > 1
        for b, cells in by_basis.items():
            tag = b if many and b else ""
            m = _tile_line(qid, f"{label} ({b})" if tag else label, f, cells, periods, tag)
            lead = next((c for c in m["cells"].values() if c and c.get("slot", "").startswith(f"q|{qid}|{F._year(f.get('period'))}")), None)
            metrics.append(one_unit(m, (lead or {}).get("unit")))
    if not metrics:
        return None
    order = [periods[y] for y in sorted(periods)]
    for m in metrics:
        for p in order:
            m["cells"].setdefault(p, None)
    return {"periods": order, "metrics": metrics}


def _tile_line(qid: str, label: str, f: Dict[str, Any], cells: Dict[int, Dict[str, Any]], periods: Dict[int, str],
               tag: str = "") -> Dict[str, Any]:
    """One line of the quoted-passages statement: one cell per year, each cited to its own passage."""
    sfx = f"|{tag}" if tag else ""
    m: Dict[str, Any] = {"id": "m:q:" + qid + (":" + tag if tag else ""), "label": label, "unit": None, "cells": {}}
    for y, a in sorted(cells.items()):
        periods.setdefault(y, f"FY{y}")
        src = dict(a)
        if a is not f:                       # a second document's figure is cited to ITS passage, never the lead's
            src.setdefault("document", a.get("document"))
        else:
            for k in ("document", "doc_id", "where", "quote", "start", "end"):
                src.setdefault(k, f.get(k))
        ft = fact({**src, "fid": f"{f.get('fid') or qid}#y{y}{sfx}"}, f"q|{qid}|{y}{sfx}", period=f"FY{y}")
        if a.get("basis"):
            ft["basis"] = a["basis"]
        if ft.get("unit") and not m["unit"]:
            m["unit"] = ft["unit"]
        m["cells"][f"FY{y}"] = ft
    return m


NOT_STATED = "not stated"          # cg282: a cell the document writes as TBD is not a zero


def _pnl_fact(line_id: str, c: Dict[str, Any], period: str, prefix: str = "pnl") -> Dict[str, Any]:
    if c.get("computed"):
        cells = ", ".join(c.get("computed_cells") or [])
        where = "Worked out: net sales minus gross profit" + (f" ({cells})" if cells else "")
    else:
        where = c.get("cell") or (f"p.{c['page']}" if c.get("page") else c.get("sheet"))
    raw = c.get("raw")
    out: Dict[str, Any] = {
        "id": f"{prefix}:{line_id}:{period}", "slot": f"{prefix}|{line_id}|{period}",
        "value": NOT_STATED if c.get("not_stated") else PNL.fmt(c["value"]),
        "period": period,
        "source": {"document": c.get("document") or "", "doc_id": c.get("doc_id") or "", "where": where,
                   "quote": c.get("quote") or (f"{c.get('label') or ''}: {raw if raw is not None else PNL.fmt(c['value'])}"),
                   "char_start": c.get("char_start"), "char_end": c.get("char_end")}}
    for k in ("not_stated", "forecast", "starred"):                 # cg282: a summary table's own marks
        if c.get(k):
            out[k] = True
    if c.get("note"):
        out["note"] = c["note"]
    if c.get("computed"):
        out["computed"] = True
        out["computed_from"] = list(c.get("computed_from") or [])
    if c.get("fill"):
        out["fill"] = c["fill"]
    if c.get("unit"):
        out["unit"] = c["unit"]
    if c.get("basis"):
        out["basis"] = c["basis"]
    if c.get("scope"):
        out["scope"] = c["scope"]
    if c.get("filled_from_other_table"):
        out["filled_from_other_table"] = True
    also = []
    for a in c.get("also") or []:
        w = a.get("cell") or (f"p.{a['page']}" if a.get("page") else a.get("sheet"))
        al: Dict[str, Any] = {"value": PNL.fmt(a["value"]),
                              "source": {"document": a.get("document") or "", "doc_id": a.get("doc_id") or "",
                                         "where": w, "quote": f"{a.get('label') or ''}: {a.get('raw') or PNL.fmt(a['value'])}",
                                         "char_start": a.get("char_start"), "char_end": a.get("char_end")}}
        for k in ("unit", "basis", "scope"):
            if a.get(k):
                al[k] = a[k]
        also.append(al)
    if also:
        out["also"] = also
    if c.get("corrected_by"):                                   # cg238: the cell a later document corrected
        out["corrected_by"] = [{"value": PNL.fmt(o["value"]), **({"unit": o["unit"]} if o.get("unit") else {}), "by": o.get("by") or "",
                                "source": {"document": o.get("document") or "", "doc_id": o.get("doc_id") or "",
                                           "where": o.get("cell") or o.get("sheet"),
                                           "quote": f"{o.get('label') or ''}: {o.get('raw') or PNL.fmt(o['value'])}",
                                           "char_start": o.get("char_start"), "char_end": o.get("char_end")}}
                               for o in c["corrected_by"]]
    return out


def _pnl_financials(pnl: Dict[str, Any], legacy: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    ids = [p["id"] for p in pnl["periods"]]
    metrics: List[Dict[str, Any]] = []
    given = set()
    for ln in pnl["lines"]:
        cells = {pid: (_pnl_fact(ln["id"], ln["cells"][pid], pid) if ln["cells"].get(pid) else None) for pid in ids}
        units = sorted((f.get("unit") or "" for f in cells.values() if f))
        unit = max(set(units), key=lambda u: (units.count(u), u)) or None if units else None
        given.add(ln["id"])
        metrics.append({"id": "m:pnl:" + ln["id"], "label": ln["label"], "unit": unit, "cells": cells,
                        "group": ln["group"], "line": ln["id"], "from": "table",
                        "yoy": {pid: ln["yoy"].get(pid) for pid in ids}, "yoy_computed": True,
                        **({"yoy_basis": dict(ln["yoy_basis"])} if ln.get("yoy_basis") else {})})
    sp_doc = (pnl.get("spine") or {}).get("doc_id")
    anchors = {(ln["id"], pid): c for ln in pnl["lines"] for pid, c in ln["cells"].items() if c}
    cur = next((PNL._currency_of(c.get("unit")) for c in anchors.values() if PNL._currency_of(c.get("unit"))), None)
    for m in (legacy or {}).get("metrics") or []:
        line = PNL.line_of_label(m["label"])
        if line in given:
            continue
        cells = {pid: m["cells"].get(pid) for pid in ids}
        for pid, c in list(cells.items()):          # cg242: one statement, one source
            if c:
                a = anchors.get((line, pid)) if line else None
                if not passage_ok(c, sp_doc, ({"value_num": a["value"], "unit": a.get("unit")} if a else None), cur):
                    cells[pid] = None
        if not any(cells.values()):
            continue
        metrics.append({"id": m["id"], "label": m["label"], "unit": m["unit"], "cells": cells,
                        "group": PNL.LINE_INFO[line][1] if line else "other", "line": line, "from": "passage"})
    tabs = [t for t in pnl["tables"] if t.get("role") != "other_costs"]
    other = []
    for ln in pnl.get("other_costs") or []:
        cells = {pid: (_pnl_fact(ln["id"], ln["cells"][pid], pid, "pnlx") if ln["cells"].get(pid) else None) for pid in ids}
        units = sorted((f.get("unit") or "" for f in cells.values() if f))
        unit = (max(set(units), key=lambda u: (units.count(u), u)) or None) if units else None
        other.append({"id": "m:pnlx:" + ln["id"], "label": ln["label"], "unit": unit, "cells": cells,
                      "group": ln["group"], "line": ln["id"], "from": "table",
                      "yoy": {pid: ln["yoy"].get(pid) for pid in ids}, "yoy_computed": True,
                      "source": dict(ln["source"]),
                      **({"yoy_basis": dict(ln["yoy_basis"])} if ln.get("yoy_basis") else {})})
    return {"periods": ids,
            **({"other_costs": {"metrics": other}} if other else {}),
            "columns": [{k: p.get(k) for k in ("id", "label", "year", "part", "basis", "unit")} for p in pnl["periods"]],
            "metrics": metrics,
            "pnl": {"tables": [{"document": t["document"], "doc_id": t["doc_id"], "sheet": t.get("sheet"),
                                "matched": t["matched"], "unmatched": t["unmatched"],
                                "role": t.get("role")} for t in tabs],
                    "unmapped_rows": pnl["left_out"]["unmapped_rows"],
                    "partial_periods": pnl["left_out"]["partial_periods"],
                    "other_perimeters": pnl["left_out"].get("other_perimeters", 0),
                    "other_company_tables": pnl["left_out"].get("other_company_tables", 0),
                    "common_size_tables": pnl["left_out"].get("common_size_tables", 0),
                    "spine": dict(pnl["spine"]),
                    "statements": [dict(x) for x in pnl.get("statements") or []]}}


def drop_stale_yoy(fin: Optional[Dict[str, Any]]) -> None:
    """A person's correction of a P&L cell: the change on the year that uses it (its own and the next
    year's) is dropped, never worked out from the value the documents had."""
    if not fin:
        return
    ids = fin.get("periods") or []
    for m in fin.get("metrics") or []:
        if not m.get("yoy"):
            continue
        for i, pid in enumerate(ids):
            if (m["cells"].get(pid) or {}).get("corrected"):
                m["yoy"][pid] = None
                m.get("yoy_basis", {}).pop(pid, None)
                for nxt in ids[i + 1:i + 2]:
                    m["yoy"][nxt] = None
                    m.get("yoy_basis", {}).pop(nxt, None)


def _passage_financials(rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not rows:
        return None
    periods: Dict[int, str] = {}
    metrics: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        fl = r["fields"]
        y = F._year(fl.get("period")) or 0
        label = periods.setdefault(y, f"FY{y}" if y else str(fl.get("period")))
        mk = F.metric_key(fl.get("metric"))
        m = metrics.setdefault(mk, {"id": "m:" + mk, "label": str(fl.get("metric")), "unit": None,
                                    "cells": {}})
        f = fact(r, f"t_financials|{mk}|{y}|{fl.get('basis') or ''}", value=fl.get("value"),
                 unit=fl.get("unit"), period=label)
        if fl.get("basis"):
            f["basis"] = fl["basis"]
        if f.get("unit") and not m["unit"]:
            m["unit"] = f["unit"]
        m["cells"][label] = f
    order = [periods[y] for y in sorted(periods)]
    for m in metrics.values():
        for p in order:
            m["cells"].setdefault(p, None)
        one_unit(m)                                     # cg245: one unit per line
    return {"periods": order, "metrics": list(metrics.values())}


def technology(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for r in NM.drop_rows(rows, "name"):
        t = {"id": r["fid"], "category": r["fields"].get("category") or "other",
             "name": r["fields"]["name"], "hosting": r["fields"].get("hosting"),
             "vendor": r["fields"].get("vendor"), "notes": r["fields"].get("vendor"),
             "source": source(r), **({"heard_only": True} if r.get("heard_only") else {})}
        if r.get("also_written"):                       # cg228: the shorter names this system is also written as
            t["also_written"] = list(r["also_written"])
            t["sources"] = [{"document": x.get("document") or "", "doc_id": x.get("doc_id") or "",
                             "where": x.get("where"), "quote": x.get("quote") or "",
                             "char_start": None, "char_end": None} for x in r.get("sources") or []]
        out.append(t)
    return out


def _site_key(g: Optional[Dict[str, Any]]) -> Optional[Tuple[str, str]]:
    return (g["iso"], f'{g["lat"]:.3f},{g["lon"]:.3f}') if g else None


def _cell_source(c: Dict[str, Any]) -> Dict[str, Any]:
    where = " \u00b7 ".join(x for x in (c.get("sheet"), c.get("cell")) if x) or None
    return {"document": c.get("document") or "", "doc_id": c.get("doc_id") or "", "where": where,
            "quote": c.get("value") or "", "char_start": None, "char_end": None}


def _excl(c: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Which table column a citation is from (what "not one of our locations" is said about)."""
    return {"doc_id": c.get("doc_id") or "", "sheet": c.get("sheet") or "", "column": c["column"]} if c.get("column") else None


def _what(t: Dict[str, Any]) -> str:
    first = (t.get("sources") or [{}])[0]
    where = " \u00b7 ".join(x for x in (first.get("document"), first.get("sheet")) if x)
    what = f"Named in {t['rows']} row{'s' if t['rows'] != 1 else ''} of {where}"
    if t.get("tables", 1) > 1:
        what += f" and {t['tables'] - 1} other table{'s' if t['tables'] > 2 else ''}"
    return what.strip()


def _city_site(sites: List[Dict[str, Any]], t: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """cg213: the placed site (same country) whose city is a whole-word run of the named site's name,
    the longest city first; None when the name carries no such city or its country is not known."""
    iso = (t.get("iso") or "").lower()
    if not iso:
        return None
    words = geo.fold(t["name"]).split()
    best, best_len = None, 0
    for s in sites:
        if s.get("named") or not s.get("country") or (geo.country_code(s["country"]) or "").lower() != iso:
            continue
        cw = geo.fold(s["name"]).split()
        n = len(cw)
        if n and n <= len(words) and any(words[i:i + n] == cw for i in range(len(words) - n + 1)) and n > best_len:
            best, best_len = s, n
    return best


def locations(rows: List[Dict[str, Any]], found: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """The sites: the `t_sites` rows (the key documents' words) and the places the tables name
    (cg186, `sites.find`). The same city in the same country is ONE site that carries both."""
    out: List[Dict[str, Any]] = []
    index: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for r in rows:
        fl = r["fields"]
        g = geo.locate(fl.get("city"), fl.get("country"))
        site: Dict[str, Any] = {
            "id": r["fid"], "name": fl["city"], "country": fl.get("country") or "",
            "lat": g["lat"] if g else None, "lon": g["lon"] if g else None,
            "kind": {"head office": "office", "plant": "plant", "office": "office"}.get(
                fl.get("kind") or "", "other"),
            "site_kind": fl.get("kind"), "what": fl.get("what") or fl.get("kind") or "",
            "headcount": None, "source": source(r), "rows": 0, "tables": 0, "sources": []}
        if fl.get("headcount"):
            site["headcount"] = fact(r, f"t_sites|{F._norm(fl['city']).casefold()}|headcount",
                                     value=fl["headcount"], unit="FTE", part="headcount")
        out.append(site)
        k = _site_key(g)
        if k and k not in index:
            index[k] = site
    for t in (found or {}).get("sites") or []:
        srcs = [_cell_source(c) for c in t.get("sources") or []]
        k = (t["iso"], f'{t["lat"]:.3f},{t["lon"]:.3f}')
        site = index.get(k)
        if site is None:
            what = _what(t)
            site = {"id": f"ts:{t['iso']}:{geo.fold(t['city']).replace(' ', '-')}", "name": t["city"],
                    "country": t.get("country") or "", "lat": t["lat"], "lon": t["lon"],
                    "kind": "other", "site_kind": None, "what": what.strip(), "headcount": None,
                    "source": srcs[0] if srcs else {"document": "", "doc_id": "", "where": None,
                                                     "quote": "", "char_start": None, "char_end": None}}
            out.append(site)
            index[k] = site
        site["rows"], site["tables"], site["sources"] = t["rows"], t["tables"], srcs
        site["exclude"] = [e for e in map(_excl, t.get("sources") or []) if e]
    per_city: Dict[int, int] = {}
    for t in (found or {}).get("named") or []:
        h = _city_site(out, t)
        if h is not None:
            per_city[id(h)] = per_city.get(id(h), 0) + 1
    for t in (found or {}).get("named") or []:        # cg186b: the company's own site names
        srcs = [_cell_source(c) for c in t.get("sources") or []]
        host = _city_site(out, t)
        if host is not None and per_city.get(id(host), 0) >= 2:
            # cg217: two or more named sites in one city: the city stays ONE dot, each named site is
            # listed under it (and counted); only a city's single named site is folded into it
            host.setdefault("children", []).append("tn:" + geo.fold(t["name"]).replace(" ", "-"))
            under, under_id = True, host["id"]
            host = None
        else:
            under, under_id = False, None
        if host is not None:
            # cg213: a name that contains a city already placed in the SAME country is THAT site:
            # one entry (the name kept as its label), the rows added
            host.setdefault("labels", [])
            if t["name"] not in host["labels"]:
                host["labels"].append(t["name"])
            host["label"] = host["labels"][0]
            host["rows"] = int(host.get("rows") or 0) + int(t["rows"] or 0)
            host["tables"] = max(int(host.get("tables") or 0), int(t["tables"] or 0))
            host["sources"] = (host.get("sources") or []) + [x for x in srcs if x not in (host.get("sources") or [])]
            host["exclude"] = (host.get("exclude") or []) + [e for e in map(_excl, t.get("sources") or []) if e]
            continue
        first = srcs[0] if srcs else {"document": "", "doc_id": "", "where": None, "quote": "",
                                      "char_start": None, "char_end": None}
        out.append({"id": "tn:" + geo.fold(t["name"]).replace(" ", "-"), "name": t["name"],
                    "country": t.get("country") or "", "lat": None if under else t.get("lat"),
                    "lon": None if under else t.get("lon"), **({"under": under_id} if under else {}),
                    "kind": "other", "site_kind": None, "what": _what(t), "headcount": None,
                    "source": first, "rows": t["rows"], "tables": t["tables"], "sources": srcs,
                    "named": True, "placed_by": t.get("placed_by"),
                    # a name several tables use, or one a city was found in, is a site; a name in
                    # ONE table may be any category that column holds: listed apart, not counted
                    "support": "several" if int(t["tables"] or 0) >= 2 or t.get("lat") is not None or under
                    else "one",
                    "exclude": [e for e in map(_excl, t.get("sources") or []) if e]})
    # cg213: one country, one name ("Czechia" and "Czech Republic" are the code CZ): the first
    # spelling a site gives (the documents' own words before the gazetteer's) is used for all
    names: Dict[str, str] = {}
    for s in out:
        iso = geo.country_code(s["country"]) if s.get("country") else None
        if iso:
            names.setdefault(iso, s["country"])
    for s in out:
        iso = geo.country_code(s["country"]) if s.get("country") else None
        if iso:
            s["country"] = names[iso]
    return out


def technology_closed(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """cg228: systems a document says are not in use today (retired, planned, a pilot), with the
    state as written. Never counted."""
    return [{"id": r["fid"], "category": r["fields"].get("category") or "other", "name": r["fields"]["name"],
             "vendor": r["fields"].get("vendor"), "state": r.get("state_text") or "",
             "state_class": r.get("state_class") or "retired", "source": source(r)} for r in NM.drop_rows(rows, "name")]


def closed_sites(found: Optional[Dict[str, Any]], rows: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """cg228: "Closed or planned": the table rows whose own status or dates say so, and the rows the
    model read with a state; each with its state as written and its cell cited. Never counted."""
    out: List[Dict[str, Any]] = []
    for c in (found or {}).get("closed") or []:
        out.append({"id": "cl:" + geo.fold(f"{c['name']} {c['country']} {c['state']}").replace(" ", "-"),
                    "name": c["name"], "country": c.get("country") or "", "state": c["state"],
                    "state_class": c["class"], "sources": [_cell_source(x) for x in c.get("sources") or []]})
    for r in rows or []:
        fl = r["fields"]
        out.append({"id": "cl:" + r["fid"], "name": fl["city"], "country": fl.get("country") or "",
                    "state": r.get("state_text") or "", "state_class": r.get("state_class") or "closed",
                    "sources": [source(r)]})
    return out


def location_more(sites: List[Dict[str, Any]], found: Optional[Dict[str, Any]],
                  closed_rows: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Countries named WITHOUT a city on the map, the values that could not be placed, and how
    many columns were read. A country that has a site is not repeated."""
    have = {geo.country_code(s["country"]) for s in sites if s.get("country")}
    f = found or {}
    cs = [{"country": c["country"], "iso": c["iso"], "rows": c["rows"], "tables": c["tables"],
           "sources": [_cell_source(x) for x in c.get("sources") or []],
           "exclude": [e for e in map(_excl, c.get("sources") or []) if e]}
          for c in f.get("countries") or [] if c["iso"] not in have]
    un = [{"value": u["value"], "rows": u["rows"],
           "source": _cell_source(u["source"]) if u.get("source") else None,
           "exclude": _excl(u["source"]) if u.get("source") else None}
          for u in f.get("unplaced") or []]
    lo = f.get("left_out") or {}
    return {"countries": cs, "unplaced": un, "unplaced_more": int(f.get("unplaced_more") or 0),
            "columns": int(f.get("columns") or 0), "closed": closed_sites(found, closed_rows),
            "left_out": {"other_parties": int(lo.get("other_parties") or 0),
                         "other_company_tables": int(lo.get("other_company_tables") or 0),
                         "excluded": [dict(e) for e in lo.get("excluded") or []]}}


def site_tile(sites: List[Dict[str, Any]], more: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not sites and not more["countries"]:
        return None
    weak = [s for s in sites if s.get("support") == "one"]     # named in one table only: not counted
    sites = [s for s in sites if s.get("support") != "one" and not s.get("children")]   # cg217: a city with named sites counts them
    isos = {geo.country_code(s["country"]) or s["country"] for s in sites if s.get("country")}
    isos |= {c["iso"] for c in more["countries"]}
    kinds: Dict[str, int] = {}
    for s in sites:
        k = s.get("site_kind") or "site"
        kinds[k] = kinds.get(k, 0) + 1
    parts = [f"{n} {k}{'s' if n != 1 else ''}" for k, n in kinds.items()] if sites else []
    if isos:
        parts.append(f"in {len(isos)} countr{'ies' if len(isos) != 1 else 'y'}")
    if weak:
        parts.append(f"{len(weak)} more named in one table")
    return {"key": "sites", "label": "Sites", "fact": None, "value": str(len(sites)) if sites else "0",
            "detail": ", ".join(parts) or None, "goto": "locations"}


def customers(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for r in NM.drop_rows(rows, "name"):
        fl = r["fields"]
        share = fact(r, f"t_customers|{F._norm(fl['name']).casefold()}|share", value=fl["share"],
                     unit="%", part="share") if fl.get("share") else None
        row = {"id": r["fid"], "name": fl["name"], "what": fl.get("what"), "basis": fl.get("basis"),
               "share": share, "source": source(r), **({"heard_only": True} if r.get("heard_only") else {})}
        if fl.get("contract"):                                  # cg238: the contract of a register row (type, renewal)
            row["contract"] = str(fl["contract"])
            ren = (r.get("cells") or {}).get("renewal")
            if ren:
                row["contract_source"] = source(ren)
        out.append(row)
    return out


def customer_segments(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """cg213: answers that name a segment or end market, not a customer: shown as plain text under
    the customers table, never counted as customers."""
    out, seen = [], set()
    for r in rows:
        nm = F._norm((r.get("fields") or {}).get("name"))
        if nm and nm.casefold() not in seen:
            seen.add(nm.casefold())
            out.append({"id": r["fid"], "name": nm, "source": source(r)})
    return out


def products(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows = NM.drop_rows(rows, "name")
    if not rows:
        return []
    items = []
    for r in rows:
        fl = r["fields"]
        it = {"id": r["fid"], "name": fl["name"], "detail": fl.get("detail"), "source": source(r),
              "share": None, **({"heard_only": True} if r.get("heard_only") else {})}
        if fl.get("share"):
            it["share"] = fact(r, f"t_products|{F._norm(fl['name']).casefold()}|share",
                               value=fl["share"], unit="%", part="share")
            it["detail"] = it["detail"] or f"{it['share']['value']}% of revenue"
        items.append(it)
    return [{"id": "products", "label": "Products and services", "items": items}]


def headcount(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for r in NM.drop_rows(rows, "label"):
        fl = r["fields"]
        out.append({"id": r["fid"], "label": fl["label"], "kind": fl.get("kind"),
                    "count": fact(r, f"t_team|{F._norm(fl['label']).casefold()}", value=fl["count"],
                                  unit="FTE", period=fl.get("period")), **({"heard_only": True} if r.get("heard_only") else {})})
    return out


def vendors(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for r in NM.drop_rows(rows, "name"):
        fl = r["fields"]
        key = F._norm(fl["name"]).casefold()
        cells = r.get("cells") or {}                # cg213: a contract list's cells are cited one by one
        cost = fact(r, f"t_vendors|{key}|cost", value=fl["annual_cost"], part="cost") if fl.get("annual_cost") else None
        if cost and cells.get("annual_cost"):
            cost["source"] = cells["annual_cost"]
        out.append({"id": r["fid"], "name": fl["name"], "purpose": fl.get("purpose") or "",
                    "annual_cost": cost,
                    "renewal": {"id": r["fid"] + "#renewal", "slot": f"t_vendors|{key}|renewal",
                                "value": fl["renewal"], "source": cells.get("renewal") or source(r)} if fl.get("renewal") else None,
                    "source": source(r), **({"heard_only": True} if r.get("heard_only") else {})})
    return out


def people_rows(people: List[Dict[str, Any]], prefix: str = "p") -> List[Dict[str, Any]]:
    out = []
    for i, p in enumerate(people):
        appears = []
        for pl in p.get("places") or []:
            if pl.get("call"):
                appears.append({"label": f"call {pl.get('date') or pl['call']}", "kind": "call",
                                "source": None})
            else:
                appears.append({"label": f"{pl.get('document')}" + (f", {pl['where']}" if pl.get("where") else ""),
                                "kind": "document",
                                "source": {"document": pl.get("document") or "", "doc_id": pl.get("doc_id") or "",
                                           "where": pl.get("where"), "quote": pl.get("quote") or ""}})
        out.append({"id": f"{prefix}{i}", "name": p["name"], "role": p.get("role") or "",
                    "organisation": p.get("org") or "", "appears": appears,
                    "also_written": p.get("also_written") or [],
                    **({"also_roles": list(p["also_roles"])} if p.get("also_roles") else {})})
    return out


def hide_measures(km: Optional[Dict[str, Any]], hidden: Dict[str, str]) -> Optional[Dict[str, Any]]:
    """cg227: the key measures without the rows the person called "not a key measure" (`hidden`: {row id:
    label}), which stay hidden across rebuilds; `hidden` lists the ones that are still in the documents so
    the person can bring them back. None when nothing is left to say."""
    if not km:
        return None
    rows = [r for r in km.get("rows") or [] if r["id"] not in hidden]
    back = [{"id": r["id"], "label": r["label"]} for r in km.get("rows") or [] if r["id"] in hidden]
    out = {k: v for k, v in km.items() if k not in ("rows", "key")}
    out["rows"] = [{k: v for k, v in r.items() if k not in ("key", "from")} for r in rows]
    if back:
        out["hidden"] = back
    if not out["rows"] and not back:
        return None
    return out


# ── the default page ─────────────────────────────────────────────────────────────────────

def _blk(key: str, title: str, data: Any, width: str = "full", mark: str = "documents") -> Dict[str, Any]:
    return {"id": "b:" + key, "kind": "builtin", "key": key, "title": title, "width": width,
            "data": data, "mark": mark}


def default_tabs(sec: Dict[str, Any], *, reading_off: bool = False, ai_button: bool = False,
                 decisions: Optional[List[Dict[str, Any]]] = None,
                 financials_note: Optional[str] = None) -> List[Dict[str, Any]]:
    """The app's tabs, each a list of ordinary blocks; a block with nothing stated is not on it.
    cg174: the three blocks the page draws itself are part of the default page, so the engine and
    the page agree on it: `reading` (Reading is off), `newsince` (the Briefing's new lines, filled
    by the page; it draws nothing when there are none) and `ai` (the button for AI opportunities
    and risks, when there is something to base them on)."""
    def tab(tid, title, blocks):
        return {"id": tid, "title": title, "blocks": [b for b in blocks if b]}
    glance = [
        _blk("reading", "Reading is off", None) if reading_off else None,
        _blk("tiles", "Headline numbers", sec["tiles"]) if sec["tiles"] else None,
        _blk("keydocs", "Key documents", sec["key_documents"], "half") if sec["key_documents"] else None,
        _blk("keydates", "Timeline", sec["key_dates"], "half", mark="yours"),
        _blk("newsince", "New since you last looked", None),
        _blk("decisions", "Your decisions", decisions, mark="yours") if decisions else None,
        _blk("ai", "AI opportunities and risks", None) if ai_button else None,
    ]
    tabs = [tab("glance", "At a glance", glance),
            tab("financials", "Financials", [_blk("financials", "Financials", sec["financials"])
                                             if sec["financials"] or sec.get("key_measures") or financials_note else None]),   # cg286: the sentence
            tab("technology", "Technology", [_blk("technology", "Technology", sec["technology"])
                                             if sec["technology"] else None]),
            tab("locations", "Locations", [_blk("locations", "Locations", sec["locations"])
                                           if sec["locations"] else None]),
            tab("customers", "Customers and products",
                [_blk("customers", "Key customers", sec["customers"]) if sec["customers"] else None,
                 _blk("customer_types", "Customer types", sec["customer_segments"]) if sec.get("customer_segments") else None,
                 _blk("products", "Products and services", sec["products"]) if sec["products"] else None]),
            tab("people", "People and team",
                [_blk("people", "Key people", sec["people"]) if sec["people"] else None,
                 _blk("headcount", "Team", sec["headcount"]) if sec["headcount"] else None]),
            tab("vendors", "Vendors and contracts", [_blk("vendors", "Vendors and contracts", sec["vendors"])
                                                     if sec["vendors"] else None])]
    # "At a glance" is always there; a topic tab with nothing stated is not drawn
    return [t for t in tabs if t["blocks"] or t["id"] == "glance"]


def index_facts(facts: Dict[str, Dict[str, Any]], tables: Dict[str, List[Dict[str, Any]]]
                ) -> Dict[str, Dict[str, Any]]:
    """{fact id: {slot, value, source, doc_id}} for every fact and cell the page can show: what a
    correction is made against, and what the line and an analysis may cite."""
    out: Dict[str, Dict[str, Any]] = {}
    for qid, f in facts.items():
        rows = f["items"] if "items" in f else [f]
        for r in rows:
            val = r.get("value")
            out[r.get("fid") or f["fid"]] = {"slot": f"{qid}|{F._norm(val).casefold()}" if "items" in f else qid,
                                             "value": val, "label": f.get("label"), "source": source(r),
                                             "doc_id": r.get("doc_id"), "period": r.get("period")}
    for tid, rows in tables.items():
        for r in rows:
            fl = r["fields"]
            out[r["fid"]] = {"slot": tid + "|" + "|".join(F._row_keys(tid, fl)) + "|row",
                             "value": ", ".join(str(v) for v in fl.values()), "label": tid,
                             "source": source(r), "doc_id": r.get("doc_id"), "period": fl.get("period")}
    return out


def apply_corrections(sections: Dict[str, Any], corrections: Dict[str, Dict[str, Any]]) -> None:
    """Replace a fact's value by the person's correction (kept as `corrected`, with the original
    and, when the documents now say something else than the original, `newer`)."""
    if not corrections:
        return

    def walk(o):
        if isinstance(o, dict):
            if "slot" in o and "value" in o and "source" in o and o["slot"] in corrections:
                c = corrections[o["slot"]]
                cur = o["value"]
                orig = c.get("original") or {}
                o["corrected"] = {"original": {"value": orig.get("value"), "source": orig.get("source") or o["source"]},
                                  "at": c.get("at"), "note": c.get("note")}
                if re.sub(r"[,\s]", "", str(orig.get("value") or "")) != re.sub(r"[,\s]", "", str(cur)):   # cg295: "746,095" is 746095
                    o["corrected"]["newer"] = {"value": cur, "source": o["source"]}
                o["value"] = c["value"]
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(sections)


def cell_index(sec: Any) -> Dict[str, Dict[str, Any]]:
    """{fact id: {slot, value, source, doc_id}} for every Fact the page shows (what a correction is
    made against), found by walking the sections. cg374: a cell of an account table row also carries `row`, the
    identity (table, folded name, folded organisation or company) that row had, so a correction can follow it."""
    out: Dict[str, Dict[str, Any]] = {}
    rows: Dict[str, Any] = {}

    def walk(o):
        if isinstance(o, dict):
            if "slot" in o and "source" in o and "value" in o and o.get("id"):
                out[o["id"]] = {"slot": o["slot"], "value": o["value"], "source": o["source"],
                                "doc_id": (o["source"] or {}).get("doc_id")}
                filed = (o.get("corrected") or {}).get("filed") if isinstance(o.get("corrected"), dict) else None
                if filed:                        # cg374: the slot its live correction is filed under (see account.py)
                    out[o["id"]]["filed"] = filed
            if isinstance(o.get("ident"), dict) and isinstance(o.get("cells"), dict):
                for c in o["cells"].values():
                    if isinstance(c, dict) and c.get("id"):
                        rows[c["id"]] = o["ident"]
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(sec)
    for fid, ident in rows.items():
        if fid in out:
            out[fid]["row"] = dict(ident)
    return out
