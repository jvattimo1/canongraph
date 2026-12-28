"""cg282 item 3 - the company's own SMALL financial summary, read from running text. No model call.

Some memoranda give their numbers not as a spreadsheet table but as a few lines of text, years down the side and
measures across (a PDF's text keeps each row on one line), and a short summary document repeats them as sentences:

    THREE-YEAR FINANCIAL SUMMARY & 2027 FORECAST
    Year Revenue Gross Profit EBITDA (or Operating
    Income)
    2024 $ 412,300 $188,900 (-$61,500)
    2026* $601,400* $265,800* TBD
    2027 Forecast $ 2,150,000 $1,290,000 $ 410,000
    *Extension

    2024: Revenue $412,300; gross profit $188,900; EBITDA/operating income -$61,500.

`read()` returns a P&L in the shape `pnl.pnl` returns (so the page, the corrections and the citations work as they do
for a table), or None. Rules, in order:

  * a header line (`Year` or `Period` then at least two measures) whose measures are known lines (revenue, gross
    profit, EBITDA, operating income, net income ...); a header split over two lines (an open bracket) is one;
    the label is shown AS WRITTEN ("EBITDA (or Operating Income)");
  * a row is a year (a star after it, and a word: Forecast / Budget / Actual) and as many cells as measures; a cell
    is an amount WITH a currency symbol (so the unit comes from the symbol: "$" is USD), spaces allowed after it,
    brackets and a minus sign for a negative, a star kept (its footnote line is quoted), or "TBD" / "n/a" - shown
    as NOT STATED, never as zero;
  * a table with no currency symbol, or whose revenue is 100 in every row, is not read here (a share table is never
    a statement);
  * a row of sentences "2024: Revenue $x; gross profit $y; EBITDA/operating income -$z." is read the same way;
  * every cell is cited: the document, the place (the table's heading and the row, or the sentence), the quote (the
    line) and the character range of the amount itself;
  * the documents are the key documents first, then any other that feeds the statement; two documents stating the
    same figure agree silently; when they differ the first (the key document) wins and the other's figure is kept
    as `also` (the page says "another document says").
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from . import pnl as PNL

SYMBOL_UNIT = {"$": "USD", "€": "EUR", "£": "GBP"}
MAX_DOCS = 60
MAX_CHARS = 400_000
TOL = 0.005

_LABEL = re.compile(r"(?i)(?<![^\W_])(net\s+(?:sales|revenues?|income|profit)|total\s+(?:revenues?|sales)|revenues?|sales|turnover|"
                    r"gross\s+(?:profit|margin)|ebitda|ebit|operating\s+(?:income|profit)|cost\s+of\s+(?:goods\s+sold|sales|revenues?)|cogs)(?![^\W_])")
_NA = r"(?:TBD|TBC|n/?a|not\s+(?:yet\s+)?(?:stated|available|determined)|to\s+be\s+(?:determined|confirmed)|[—–])"
# cg283: a thousands comma is followed by exactly three digits ("€1,5m" is a decimal comma: never fifteen million)
_NUM = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![\d,]*\d)"
_MONEY = r"\(?\s*-?\s*[$€£]\s*-?\s*" + _NUM + r"\s*(?:[kKmM]\b|bn\b|million\b|thousand\b)?\s*\)?\*?"
_TOKEN = re.compile(rf"(?i)({_MONEY})|\b({_NA})(?![^\W_])\*?|({_NA})")
_HEAD = re.compile(r"(?i)^\s*(?:fiscal\s+)?(?:year|period|fy)\b[:\s]+(.+)$")
_ROW = re.compile(r"(?i)^\s*(?:FY\s?)?((?:19|20)\d{2})(\*+)?(?:\s*[\(\-]?\s*(forecast|budget|plan|projected|estimate[d]?|actual|extension)\s*\)?)?\s+(\S.*)$")
_SENT = re.compile(r"(?i)^\s*(?:FY\s?)?((?:19|20)\d{2})(\*+)?\s*(?:\(([^)]*)\))?\s*[:\-]\s*(.+)$")
_FORECAST = re.compile(r"(?i)\b(forecast|budget|plan|projected|projection|estimate[d]?)\b")
_SEG = re.compile(rf"(?i)^\s*(?P<label>[A-Za-z][A-Za-z /&()\-]*?)\s+(?P<val>{_MONEY}|{_NA})\s*\.?\s*$")
# cg283: a range ("$4m-$5m", "$4m–$5m"): never two amounts (the second was read as a negative)
_RANGE = re.compile(r"\d(?:\s*(?:[kKmM]|bn)\b)?(?:-|\s*[–—]\s*)\s*[$€£]?\s*\d")
_YEAR_IN = re.compile(r"(?<![\d,.$€£])(?:19|20)\d{2}(?![\d,])")
_SCALE = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "bn": 1e9}


# cg283: a table's title or header that states its scale ("$ in thousands", "$000", "USD '000", "$m", "in millions"):
# an amount without its own suffix is in that scale (a summary "in thousands" read as dollars was a thousand times small)
_IN_THOUSANDS = re.compile(r"(?i)(?:\bin\s+thousands\b|\bthousands\s+of\b|[$€£]\s*'?000s?(?!\d)|\(\s*'?000s?\s*\)|"
                           r"\b(?:USD|EUR|GBP)\s*'?000s?(?!\d)|\(\s*[$€£]?\s*k\s*\)|[$€£]\s*k\b|\b(?:USD|EUR|GBP)\s*k\b)")
_IN_MILLIONS = re.compile(r"(?i)(?:\bin\s+millions\b|\bmillions\s+of\b|[$€£]\s*mm?\b|[$€£]\s*mn\b|\(\s*[$€£]?\s*mm?\s*\)|"
                          r"\b(?:USD|EUR|GBP)\s*(?:mm?|mn)\b)")


def scale_of_text(text: str) -> Optional[float]:
    """1e3 / 1e6 when the words state one scale, 1.0 when none, None when they state both (not read)."""
    k, m = bool(_IN_THOUSANDS.search(text or "")), bool(_IN_MILLIONS.search(text or ""))
    if k and m:
        return None
    return 1e3 if k else (1e6 if m else 1.0)


def _unit_scale(tok: str) -> float:
    m = re.search(r"(?i)\d\s*(k|m|bn|million|thousand)\b", tok)
    return _SCALE.get(m.group(1).lower(), 1.0) if m else 1.0


def parse_amount(tok: str, scale: float = 1.0) -> Optional[Tuple[Optional[float], Optional[str], bool, bool]]:
    """(value or None for "not stated", unit, starred, written as not stated) of one cell token; None when it is neither.
    `scale`: the table's own scale (its title says "in thousands"), for an amount without its own suffix."""
    t = tok.strip()
    star = t.endswith("*")
    t = t.rstrip("*").strip()
    if re.fullmatch(_NA, t, re.I):
        return None, None, star, True
    sym = next((s for s in SYMBOL_UNIT if s in t), None)
    m = re.search(_NUM, t)
    if sym is None or not m:
        return None
    try:
        own = _unit_scale(t)
        v = round(float(m.group(0).replace(",", "")) * (own if own != 1.0 else scale), 6)
    except ValueError:
        return None
    neg = "-" in t or (t.startswith("(") and t.endswith(")"))
    return (-v if neg else v), SYMBOL_UNIT[sym], star, False


def _trimmed(text: str, s: int, e: int) -> Tuple[str, int, int]:
    """(token, start, end) without the spaces around it: the cited range is the amount itself (cg283)."""
    while s < e and text[s].isspace():
        s += 1
    while e > s and text[e - 1].isspace():
        e -= 1
    return text[s:e], s, e


def _depth_zero_labels(text: str) -> List[Tuple[int, int, str]]:
    """The known measure labels that start OUTSIDE brackets: (start, end, text)."""
    out = []
    for m in _LABEL.finditer(text):
        before = text[:m.start()]
        if before.count("(") > before.count(")"):
            continue
        out.append((m.start(), m.end(), m.group(0)))
    return out


def _line_of(label: str) -> Optional[str]:
    """The P&L line of a label as written: the whole label, else its first part ("EBITDA (or Operating Income)" and
    "EBITDA/operating income" are EBITDA; "Operating Income" alone is operating income)."""
    lab = re.sub(r"\s+", " ", label).strip()
    got = PNL.line_of_label(lab)
    if got:
        return got
    for part in re.split(r"\s*(?:/|\(\s*or\b|\bor\b)\s*", lab):
        part = part.strip(" ()")
        if part and PNL.line_of_label(part):
            return PNL.line_of_label(part)
    return None


def _measures(header: str) -> List[Tuple[str, str]]:
    """[(label as written, line id)] of a header's measures, left to right."""
    marks = _depth_zero_labels(header)
    out = []
    for i, (s, _e, _t) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < len(marks) else len(header)
        label = re.sub(r"\s+", " ", header[s:end]).strip(" ,;")
        # a bracket that never closes (the header ran on to the next line) is closed by the caller's join
        lid = _line_of(label)
        if lid:
            out.append((label, lid))
        else:
            out.append((label, ""))
    return out


class _Reading:
    def __init__(self, doc_id: str, name: str):
        self.doc_id, self.name = doc_id, name
        # {(line id, year): cell}; plus the label as written per line, forecast years, row quotes
        self.cells: Dict[Tuple[str, int], Dict[str, Any]] = {}
        self.labels: Dict[str, str] = {}
        self.forecast: set = set()
        self.rows = 0
        self.how = ""
        self.ambiguous = False
        self.tables: List[Tuple[frozenset, set]] = []        # cg286: (subject words of the heading, years) per table read


def _cell(rd: _Reading, label: str, lid: str, year: int, parsed, tok: str, abs_start: int, abs_end: int, line: str,
          where: str, forecast: bool, note: Optional[str]) -> Dict[str, Any]:
    v, unit, star, na = parsed
    c: Dict[str, Any] = {"value": v, "raw": tok.strip(), "document": rd.name, "doc_id": rd.doc_id, "table": None, "sheet": None,
                         "page": None, "cell": where, "char_start": abs_start, "char_end": abs_end, "unit": unit,
                         "basis": "forecast" if forecast else "actual", "scope": None, "label": label,
                         "period": f"FY{year}", "quote": line.strip(), "from_text": True}
    if na:
        c["not_stated"] = True
        c["unit"] = None
    if forecast:
        c["forecast"] = True
    if star:
        c["starred"] = True
    if note:
        c["note"] = note
    return c


def _footnotes(lines: Sequence[Tuple[int, str]], after: int) -> Dict[str, str]:
    """{"*": "Extension"} from the lines just after a table ("*Extension", "* Extension year")."""
    out: Dict[str, str] = {}
    for _o, ln in lines[after:after + 4]:
        m = re.match(r"^\s*(\*+)\s*(\S.*)$", ln)
        if m:
            out[m.group(1)] = m.group(2).strip()
    return out


_GENERIC = {"summary", "summaries", "financial", "financials", "finances", "table", "appendix", "again", "selected", "key", "figures",
            "historical", "results", "continued", "cont", "overview", "of", "the", "and", "for", "in", "a", "an", "usd", "eur", "gbp",
            "thousands", "millions", "annual", "performance", "data", "history", "forecast", "projected", "projections", "our", "its"}


def _subject_words(title: str) -> frozenset:
    """The words of a table heading that name its subject ("Summary of the acquirer, Spruce Holdings" -> acquirer, spruce,
    holdings); a heading of generic words only names none."""
    return frozenset(w for w in re.findall(r"[a-z][a-z'&-]+", (title or "").lower()) if w not in _GENERIC)


def _read_table(rd: _Reading, text: str) -> None:
    raw = []
    off = 0
    for ln in text.split("\n"):
        raw.append((off, ln))
        off += len(ln) + 1
    i = 0
    while i < len(raw):
        m = _HEAD.match(raw[i][1])
        if not m:
            i += 1
            continue
        head = m.group(1)
        j = i
        while head.count("(") > head.count(")") and j + 1 < min(len(raw), i + 3):      # a header split over two lines
            j += 1
            head += " " + raw[j][1].strip()
        meas = _measures(head)
        if len([x for x in meas if x[1]]) < 2 or not any(x[1] == "net_sales" for x in meas):
            i += 1
            continue
        title = next((raw[k][1].strip() for k in range(i - 1, max(-1, i - 3), -1) if raw[k][1].strip() and not _ROW.match(raw[k][1])), "")
        scale = scale_of_text(" \n ".join(raw[k][1] for k in range(max(0, i - 2), j + 1)))
        rows = []
        k = j + 1
        while k < len(raw):
            r = _ROW.match(raw[k][1])
            if not r:
                if raw[k][1].strip() == "" and not rows:
                    k += 1
                    continue
                # a PDF often leaves one empty line between two rows of the same table: the table goes on
                # when the very next line is a year row again (one empty line only, never text in between)
                if raw[k][1].strip() == "" and k + 1 < len(raw) and _ROW.match(raw[k + 1][1]):
                    k += 1
                    continue
                break
            rows.append(k)
            k += 1
        got = []
        for k in rows:
            o, ln = raw[k]
            r = _ROW.match(ln)
            rest = r.group(4)
            rest_off = o + r.start(4)
            toks = [_trimmed(rest, t.start(), t.end()) for t in _TOKEN.finditer(rest)]
            leftover = _TOKEN.sub("", rest).strip()
            if len(toks) != len(meas) or leftover or _RANGE.search(rest):
                continue
            parsed = [parse_amount(t[0], scale or 1.0) for t in toks]
            if scale is None or any(p is None for p in parsed):
                continue
            got.append((k, int(r.group(1)), r.group(2) or "", (r.group(3) or "").lower(), ln, o, rest_off, toks, parsed))
        if len(got) < 2:
            i = k if k > i else i + 1
            continue
        # revenue 100 in every row, or no currency symbol anywhere: a share table, not a statement
        ri = next(n for n, x in enumerate(meas) if x[1] == "net_sales")
        revs = [g[8][ri][0] for g in got if g[8][ri][0] is not None]
        if len(revs) >= 3 and all(abs(abs(v) - 100.0) < 1e-9 for v in revs):
            i = k
            continue
        # cg283: a second table in the same document that states other figures for the same year and measure (an
        # acquirer's, a comparable's) makes the document's summary ambiguous: nothing from it, never the last one read
        for (_k, year, _s, _w, _ln, _o, _ro, _t, parsed) in got:
            for (_label, lid), p in zip(meas, parsed):
                old = rd.cells.get((lid, year)) if lid else None
                if old is not None and (bool(old.get("not_stated")) != bool(p[3]) or
                                        (p[0] is not None and old["value"] is not None and _differs(old, {"value": p[0]}))):
                    rd.ambiguous = True
        # cg286: a second table with no year in common (another company's years) is read only when a heading names the
        # same subject as an earlier table's; the same table stated twice (common years agree) still reads
        subj = _subject_words(title)
        years = {g[1] for g in got}
        if rd.tables and not any(years & py for _ps, py in rd.tables) and not any(subj and subj == ps for ps, _py in rd.tables):
            rd.ambiguous = True
        if rd.ambiguous:
            return
        rd.tables.append((subj, years))
        notes = _footnotes(raw, k)
        rd.how = "summary table"
        for (_k, year, star, word, ln, o, rest_off, toks, parsed) in got:
            forecast = bool(word and re.fullmatch(r"(?i)forecast|budget|plan|projected|estimate[d]?", word))
            if forecast:
                rd.forecast.add(year)
            rd.rows += 1
            for (label, lid), (tok, ts, te), p in zip(meas, toks, parsed):
                if not lid:
                    continue
                star_c = p[2] or bool(star)
                p2 = (p[0], p[1], star_c, p[3])
                note = notes.get("*") if star_c else None
                where = f"{title or 'summary table'} - {year}{' ' + word.title() if word else ''} row"
                rd.labels.setdefault(lid, label)
                rd.cells[(lid, year)] = _cell(rd, label, lid, year, p2, tok, rest_off + ts, rest_off + te, ln, where, forecast, note)
        i = k


def _read_sentences(rd: _Reading, text: str) -> None:
    off = 0
    prev = ""
    for ln in text.split("\n"):
        o = off
        off += len(ln) + 1
        m = _SENT.match(ln)
        if not m and ln.strip():
            prev = ln                                                   # the heading over a run of sentences
        above = prev
        if not m:
            continue
        year, star, tag, rest = int(m.group(1)), m.group(2) or "", m.group(3) or "", m.group(4)
        scale = scale_of_text(above + " \n " + ln[:m.start(4)])         # cg283: "(USD '000)" in the tag or the line above
        if scale is None:
            continue
        segs = [s for s in rest.split(";") if s.strip()]
        if len(segs) < 2:
            continue
        found = []
        pos = m.start(4)
        for s in rest.split(";"):
            sm = _SEG.match(s)
            lid = _line_of(sm.group("label")) if sm else None
            if sm and lid:
                p = parse_amount(sm.group("val"), scale) if not re.fullmatch(_NA, sm.group("val").strip(), re.I) else (None, None, False, True)
                if p is not None:
                    tok, vs, ve = _trimmed(s, sm.start("val"), sm.end("val"))
                    found.append((sm.group("label").strip(), lid, p, tok, pos + vs, pos + ve))
            pos += len(s) + 1
        if len(found) < 2 or not any(f[1] == "net_sales" for f in found):
            continue
        # cg283: a sentence that names another year ("...; for 2025, revenue $x; gross profit $y") or states a measure
        # twice gives no figure: its later figures belong to that other year, not to the one it opens with
        if _YEAR_IN.search(rest) or len({f[1] for f in found}) != len(found):
            continue
        # cg283: two sentences for the same year with other figures (another company's) make the document unread
        for _label, lid, p, _tok, _s, _e in found:
            old = rd.cells.get((lid, year))
            if old is not None and (bool(old.get("not_stated")) != bool(p[3]) or
                                    (p[0] is not None and old["value"] is not None and _differs(old, {"value": p[0]}))):
                rd.ambiguous = True
                return
        forecast = bool(_FORECAST.search(tag))
        note = tag.strip() if tag and not forecast else None
        rd.how = rd.how or "sentences"
        rd.rows += 1
        if forecast:
            rd.forecast.add(year)
        for label, lid, p, tok, s, e in found:
            p2 = (p[0], p[1], p[2] or bool(star), p[3])
            rd.labels.setdefault(lid, label)
            rd.cells[(lid, year)] = _cell(rd, label, lid, year, p2, tok, o + s, o + e, ln, f"sentence for {year}", forecast, note)


def read_text(doc_id: str, name: str, text: str) -> Optional[_Reading]:
    rd = _Reading(doc_id, name)
    _read_table(rd, text)
    if rd.ambiguous:
        return None
    if not rd.cells:
        _read_sentences(rd, text)
    if rd.ambiguous or not rd.cells:
        return None
    revs = [c["value"] for (lid, _y), c in rd.cells.items() if lid == "net_sales" and c["value"] is not None]
    if len(revs) >= 3 and all(abs(abs(v) - 100.0) < 1e-9 for v in revs):
        return None
    return rd


def _differs(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    if a.get("value") is None or b.get("value") is None:
        return False
    return abs(a["value"] - b["value"]) > TOL * max(abs(a["value"]), abs(b["value"]), 1e-9)


def _candidates(store, excluded: Iterable[str], older: Iterable[str], first: Sequence[str] = ()) -> List[Tuple[str, str, str]]:
    """[(doc_id, name, text)] of the documents that could hold such a summary: they name revenue or sales and a profit
    or EBITDA line. The key documents (`first`) first, then by id; at most MAX_DOCS, and (cg283) only their texts
    are fetched, one at a time: on a project of 1,500 documents the key document was cut off by the cap taken in id
    order, and every matching document's text (up to 400,000 characters each) was held at once."""
    skip = set(excluded) | set(older)
    try:
        rows = store.query(
            "SELECT doc_id, source FROM document "
            "WHERE (text LIKE '%evenue%' OR text LIKE '%ales%' OR text LIKE '%urnover%') "
            "AND (text LIKE '%ross profit%' OR text LIKE '%BITDA%' OR text LIKE '%perating income%' OR text LIKE '%et income%') "
            "ORDER BY doc_id")
    except Exception:  # noqa: BLE001
        return []
    order = {d: n for n, d in enumerate(first)}
    picked = []
    for r in rows:
        did = r["doc_id"]
        src = str(r.get("source") or did)
        if did in skip or src.startswith("session:") or str(did).startswith("notes/"):
            continue
        picked.append((did, src))
    picked.sort(key=lambda x: (0 if x[0] in order else 1, order.get(x[0], 0)))      # stable: by id after the keys
    out = []
    for did, src in picked[:MAX_DOCS]:
        try:
            got = store.query("SELECT doc_id, substr(text, 1, ?) AS text FROM document WHERE doc_id = ?", (MAX_CHARS, did))
        except Exception:  # noqa: BLE001
            continue
        row = next((x for x in got if x["doc_id"] == did), None)
        if row is None:
            continue
        out.append((did, src.replace("\\", "/").rsplit("/", 1)[-1], str(row.get("text") or "")))
    return out


def read(store, keys: Sequence[Dict[str, Any]] = (), *, excluded_docs: Iterable[str] = (), older_docs: Iterable[str] = ()
         ) -> Optional[Dict[str, Any]]:
    """The company's own summary as a P&L (the shape of `pnl.pnl`), or None."""
    order = {k["doc_id"]: n for n, k in enumerate(keys or []) if k.get("doc_id")}
    cands = sorted(_candidates(store, excluded_docs, older_docs, [k["doc_id"] for k in keys or [] if k.get("doc_id")]), key=lambda c: (0 if c[0] in order else 1, order.get(c[0], 0), c[1].casefold()))
    reads: List[_Reading] = []
    for did, name, text in cands:
        rd = read_text(did, name, text)
        if rd is not None:
            reads.append(rd)
    if not reads:
        return None
    first = reads[0]
    years = sorted({y for rd in reads for (_l, y) in rd.cells})
    forecast_years = set().union(*[rd.forecast for rd in reads])
    cells: Dict[Tuple[str, int], Dict[str, Any]] = {}
    for rd in reads:
        for key, c in rd.cells.items():
            if key not in cells:
                cells[key] = dict(c)
            elif _differs(cells[key], c):
                cells[key].setdefault("also", []).append(PNL._alt(c))
    labels: Dict[str, str] = {}
    for rd in reads:
        for lid, lab in rd.labels.items():
            labels.setdefault(lid, lab)
    periods = []
    for y in years:
        fc = y in forecast_years
        periods.append({"id": f"FY{y}", "label": f"FY{y}", "year": y, "part": "FY", "basis": "forecast" if fc else "actual", "unit": None})
    lines_out = []
    for lid, _lab, grp in PNL.LINES:
        if not any(k[0] == lid for k in cells):
            continue
        cs = {f"FY{y}": cells.get((lid, y)) for y in years}
        yoy, yb = PNL._yoy([(f"FY{y}", (y, "FY"), "forecast" if y in forecast_years else "actual",
                             (None if (cells.get((lid, y)) or {}).get("not_stated") else cells.get((lid, y)))) for y in years],
                           magnitude=lid in PNL.COST_LINES)
        ln = {"id": lid, "label": labels.get(lid) or PNL.LINE_INFO[lid][0], "group": grp, "cells": cs, "yoy": yoy, "yoy_computed": True}
        if yb:
            ln["yoy_basis"] = yb
        lines_out.append(ln)
    for p in periods:
        us = {(ln["cells"].get(p["id"]) or {}).get("unit") for ln in lines_out if ln["cells"].get(p["id"])} - {None}
        p["unit"] = next(iter(us)) if len(us) == 1 else None
    tabs = [{"sql_name": None, "document": rd.name, "doc_id": rd.doc_id, "sheet": None, "matched": len(lines_out), "unmatched": 0,
             "role": "spine" if rd is first else ("alternative" if any(
                 c.get("also") and any(a.get("doc_id") == rd.doc_id for a in c["also"]) for c in cells.values()) else "agrees")}
            for rd in reads]
    return {"periods": periods, "lines": lines_out, "tables": tabs,
            "spine": {"table": None, "document": first.name, "doc_id": first.doc_id, "sheet": None, "statement": True,
                      "how": "summary_table", "candidates": max(0, len(reads) - 1)},
            "statements": [{"doc_id": rd.doc_id, "document": rd.name, "sheet": None, "lines": len(rd.labels),
                            "years": len({y for (_l, y) in rd.cells}), "chosen": rd is first} for rd in reads],
            "other_costs": [],
            "left_out": {"other_company_tables": 0, "common_size_tables": 0, "partial_periods": 0, "unmapped_rows": 0,
                         "forecast_elsewhere": None, "forecast_from": None, "other_perimeters": 0, "filled_cells": 0,
                         "unconfirmed_lines": []},
            "stats": {"with_periods": 0, "qualifying": len(reads), "statements": len(reads), "groups": [len(reads)],
                      "ref_year": None, "how": "summary_table", "used": len(reads), "filled_tables": 0},
            "from_text": True}
