"""The extractor side of tables: detect them and say where every cell sits.

A `RawTable` is a plain dict (it rides `ExtractedDoc.tables`, which must stay JSON-shaped because it
becomes an event payload):

    {"name": str,                 # the file stem, or "<stem> › <sheet>" style is built later
     "sheet": str | None,         # XLSX sheet title
     "page": int | None,          # PDF page (1-based)
     "header": [str, ...],        # as written
     "header_row": int,           # source row number of the header (1-based)
     "rows": [[value, ...], ...], # JSON-able raw values (str/int/float/bool/None; dates as ISO)
     "src_rows": [int, ...],      # source row number of each body row
     "src_cols": [str, ...],      # source column label per column ("A".."Z" for XLSX, "1".. else)
     "spans": [[[s, e] | None, ...], ...]}   # char span of each cell in the document text

Detection is deliberately CONSERVATIVE. A wrong table is worse than no table: its numbers get
summed and cited with the full authority of a cell reference. So a header must be a row of at
least two non-empty TEXT cells, a table needs at least one body row, and a blank row ends it.
"""
from __future__ import annotations

import datetime as _dt
from collections import Counter
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

MIN_COLUMNS = 2


def _jsonable(v: Any) -> Any:
    if v is None or isinstance(v, (bool, int, float, str)):
        if isinstance(v, float) and (v != v or v in (float("inf"), float("-inf"))):
            return None
        return v
    if isinstance(v, _dt.datetime):
        if v.time() == _dt.time(0, 0):
            return v.date().isoformat()
        return v.isoformat(sep=" ")
    if isinstance(v, (_dt.date, _dt.time)):
        return v.isoformat()
    return str(v)


def _blank(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def raw_table(name: str, header: Sequence[Any], body: Sequence[Sequence[Any]],
              spans: Sequence[Sequence[Optional[Tuple[int, int]]]], *,
              src_rows: Sequence[int], header_row: int,
              src_cols: Optional[Sequence[str]] = None, sheet: Optional[str] = None,
              page: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Normalise one detected table into a RawTable, or None when it is not a table worth keeping
    (fewer than two named columns, or no body rows with any value)."""
    width = max([len(header)] + [len(r) for r in body]) if body else len(header)
    hdr = [("" if h is None else str(h)).strip() for h in list(header) + [None] * (width - len(header))]
    # Positional names for cells wider than the header — the CSV extractor's `colN` rule, so the
    # text and the table agree about what a ragged cell is called.
    hdr = [h or f"col{i + 1}" for i, h in enumerate(hdr)]
    if sum(1 for i, h in enumerate(header) if h is not None and str(h).strip()) < MIN_COLUMNS:
        return None
    rows, rspans, rsrc = [], [], []
    for r, sp, sr in zip(body, spans, src_rows):
        vals = [_jsonable(v) for v in list(r) + [None] * (width - len(r))]
        if all(_blank(v) for v in vals):
            continue
        s = list(sp) + [None] * (width - len(sp))
        rows.append(vals)
        rspans.append([list(x) if x else None for x in s[:width]])
        rsrc.append(int(sr))
    if not rows:
        return None
    cols = list(src_cols) if src_cols else [str(i + 1) for i in range(width)]
    cols = cols + [str(i + 1) for i in range(len(cols), width)]
    return {"name": name, "sheet": sheet, "page": page, "header": hdr,
            "header_row": int(header_row), "rows": rows, "src_rows": rsrc,
            "src_cols": cols[:width], "spans": rspans}


def _is_header(vals: Sequence[Any]) -> bool:
    filled = [v for v in vals if not _blank(v)]
    return len(filled) >= MIN_COLUMNS and all(isinstance(v, str) for v in filled)


def detect_sheet_tables(sheet: str, grid: Sequence[Tuple[int, Sequence[Any], Sequence[Any]]],
                        col_letter: Callable[[int], str]) -> List[Dict[str, Any]]:
    """Tables in one worksheet. `grid` is `[(source row, values, spans)]` in row order.

    A header is a row of >= 2 non-empty text cells followed by at least one non-empty row; the
    table runs until a fully blank row. The column range is the header's filled span, so a note
    typed two columns to the right of a table does not become a third column of it."""
    out: List[Dict[str, Any]] = []
    i, n = 0, len(grid)
    while i < n:
        r_idx, vals, _sp = grid[i]
        if not _is_header(vals) or i + 1 >= n or all(_blank(v) for v in grid[i + 1][1]):
            i += 1
            continue
        filled = [j for j, v in enumerate(vals) if not _blank(v)]
        lo, hi = filled[0], filled[-1] + 1
        body, spans, src = [], [], []
        j = i + 1
        while j < n and not all(_blank(v) for v in grid[j][1][lo:hi]):
            _r, v2, s2 = grid[j]
            v2 = list(v2) + [None] * (hi - len(v2))
            s2 = list(s2) + [None] * (hi - len(s2))
            body.append(v2[lo:hi])
            spans.append(s2[lo:hi])
            src.append(_r)
            j += 1
        t = raw_table(sheet, list(vals[lo:hi]), body, spans, src_rows=src, header_row=r_idx,
                      src_cols=[col_letter(c + 1) for c in range(lo, hi)], sheet=sheet)
        if t is not None:
            out.append(t)
        i = j
    return out


# ── CG 3.0 (cg30/sheets): table REGIONS in a real worksheet ─────────────────────────────────
#
# `detect_sheet_tables` above reads the simple sheet: one text header row, a body, a blank row
# ends it. Real finance workbooks are not that sheet. Measured on a diligence folder: the header
# is often several rows (a fiscal year over months, a units row, period codes); the first column's
# heading is blank over row labels; periods are DATES, not text; blank spacer rows and section
# labels ("Phase 1") sit inside one table with subtotal rows after each section; two tables sit
# side by side; a trial balance repeats a block of numeric columns per entity behind spacer
# columns. `detect_grid_tables` reads those, still conservatively: a region becomes a table only
# with a header of >= 2 labels and at least one body row, and every cell keeps where it sits.
#
# Each table also says which rows are TOTALS or SECTION labels (`row_kinds`), so a sum over the
# table does not count its own subtotals twice — the classic wrong answer from a spreadsheet.

import re as _re

from .profile import is_month_axis, longest_month_run, period_of  # noqa: E402

TOTAL_RE = _re.compile(r"^\s*(grand\s+total|sub-?\s*total|total|totals)\b|\btotals?\s*:?\s*$",
                       _re.IGNORECASE)
_UNIT_CELL = _re.compile(
    r"^\(?\s*(?:in\s+)?(?:[$£€¥]|usd|gbp|eur|jpy|chf|aud|cad|nok|sek|dkk|sgd|%|"
    r"[$£€¥]?\s*'?0{3}'?s?|[$£€¥]\s*(?:k|m|mm|bn)|(?:usd|gbp|eur)\s*(?:in\s+)?'?0{3}'?s?|"
    r"(?:usd|gbp|eur)\s*(?:k|m|mm|bn)|thousands?|millions?)\s*\)?$", _re.IGNORECASE)
_CUR_CODE = _re.compile(r"\b(usd|gbp|eur|jpy|chf|aud|cad|nok|sek|dkk|sgd)\b|([$£€¥])", _re.IGNORECASE)
GAP_ROWS = 3            # blank rows a table may contain (spacer rows between sections)
MAX_HEADER_ROWS = 6
MAX_TABLES_PER_SHEET = 200


def _kind(v: Any) -> str:
    if v is None or (isinstance(v, str) and not v.strip()):
        return ""
    if isinstance(v, bool):
        return "T"
    if isinstance(v, (int, float)):
        return "N"
    if isinstance(v, (_dt.date, _dt.datetime, _dt.time)):
        return "D"
    return "T"


def _period_int(v: Any) -> bool:
    """An integer a heading row uses as a label: a month number, a year, a YYYYMM / YYYYMMDD code."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not float(v).is_integer():
        return False
    n = int(v)
    return 1 <= n <= 12 or 1900 <= n <= 2100 or _year_month(n) or \
        (19000101 <= n <= 21001231 and _year_month(n // 100) and 1 <= n % 100 <= 31)


def _year_month(n: int) -> bool:
    """202603. Not 200000 or 205000: a round amount has no month in it."""
    return 1900 <= n // 100 <= 2100 and 1 <= n % 100 <= 12


def _month_number_run(cs: Dict[int, Any]) -> bool:
    """A heading row of MONTH NUMBERS: whole numbers 1..12 on columns side by side, each the
    previous month plus one — a fiscal-year pivot's "Row Labels | 4 | 5 | ... | 12 | 1 | 2 | 3 |
    Grand Total". The run logic is profile's (one copy): at least three numbers and a time-axis
    cue; a plain row of values 1, 2, 3 or a 1..5 rating scale is data. A run of month numbers is
    a heading row, so it joins the heading stack instead of the body (B2b)."""
    items = [(c, int(v)) for c, v in sorted(cs.items())
             if isinstance(v, (int, float)) and not isinstance(v, bool) and float(v).is_integer()
             and 1 <= int(v) <= 12]
    best = longest_month_run(items)
    if best and len(best) < 0.6 * sum(1 for v in cs.values() if _kind(v) == "N"):
        return False
    cue = " ".join(v for v in cs.values() if isinstance(v, str))
    return is_month_axis(best, cue)


def _label_like(v: Any) -> bool:
    k = _kind(v)
    return k in ("T", "D") or (k == "N" and _period_int(v))


def _numeric_code(v: Any) -> bool:
    """A number in a heading row that is no period (a section code "1.3", a count): a label never
    comes from it, and it is not carried across the columns to its right."""
    return _kind(v) == "N" and not _period_int(v)


def _label_text(v: Any) -> str:
    if isinstance(v, _dt.datetime):
        return v.date().isoformat() if v.time() == _dt.time(0, 0) else v.isoformat(sep=" ")
    if isinstance(v, (_dt.date, _dt.time)):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return " ".join(str(v).split())


def _sig_kind(v: Any) -> str:
    k = _kind(v)
    if k == "N" and isinstance(v, (int, float)) and float(v).is_integer() and (
            1900 <= v <= 2100 or _year_month(int(v))):
        return "P"                      # a year / period code: how a heading row labels columns
    return k


def _sig(row: Dict[int, Any], lo: int, hi: int) -> frozenset:
    """A row's shape: which columns are filled, and with text, numbers, dates or period codes.
    Data rows repeat their shape; heading rows (dates or years over numbers) do not."""
    return frozenset((c, _sig_kind(v)) for c, v in row.items() if lo <= c <= hi and _kind(v))


def _similar(a: frozenset, b: frozenset) -> bool:
    if not a or not b:
        return False
    return len(a & b) / len(a | b) >= 0.6


def _is_unit_row(cells: List[Any]) -> bool:
    filled = [v for v in cells if _kind(v)]
    return bool(filled) and all(isinstance(v, str) and _UNIT_CELL.match(v.strip()) for v in filled)


_PERIODISH = _re.compile(r"^(actual|budget|forecast|plan|fcst|act|bud|ytd|ltm|\d{4}[-/]\d{1,2}([-/]\d{1,2})?|\d{1,2}/\d{1,2}/\d{2,4}.*|\d{2}q\d|q\d|\d{4,8}|\(.*\))$", _re.I)


def _col_runs(rows: Dict[int, Dict[int, Any]], rlist: List[int]) -> List[Tuple[int, int]]:
    """Column runs of a row block, split at fully empty columns — then a run with no TEXT column
    of its own (numbers/dates only) is joined back to the run on its left: a trial balance's
    per-entity blocks behind spacer columns are one table, labelled by the left run's accounts."""
    occ: Dict[int, List[str]] = {}
    for r in rlist:
        for c, v in rows[r].items():
            k = _kind(v)
            if k:
                occ.setdefault(c, []).append(k)
    if not occ:
        return []
    cols = sorted(occ)
    runs: List[List[int]] = [[cols[0], cols[0]]]
    for c in cols[1:]:
        if c == runs[-1][1] + 1:
            runs[-1][1] = c
        else:
            runs.append([c, c])

    def texty(run):
        # does the run hold a column that is mostly text in its body (a label column of its own)?
        for c in range(run[0], run[1] + 1):
            ks = occ.get(c, [])
            if len(ks) >= 3 and sum(1 for k in ks if k == "T") >= 0.6 * len(ks):
                return True
        return False

    def row_set(run):
        return {r for r in rlist
                if any(run[0] <= c <= run[1] and _kind(v) for c, v in rows[r].items())}

    def own_heading(left, run):
        # the right block heads itself when it starts on another row than the left block and has
        # text above its first row of plain figures that is no period / date / "Actual" label:
        # a caption or heading of its own. A heading that starts on the left's first row is the
        # one heading of one wide table.
        rr = sorted(row_set(run))
        if rr[0] == min(row_set(left)):
            return False
        caption = False
        for r in rr:
            vals = [v for c, v in rows[r].items() if run[0] <= c <= run[1] and _kind(v)]
            if any(_kind(v) == "N" and not _period_int(v) for v in vals):
                break
            # period labels in the heading (dates, "22Q4", "202302", a date range) make the block
            # the time axis of the left block's record, not a table of its own
            if any(_kind(v) == "D" or (_kind(v) == "N" and _period_int(v))
                   or (isinstance(v, str) and (period_of(v) or _PERIODISH.match(v.strip())
                                       or TOTAL_RE.search(v)))
                   for v in vals):
                return False
            caption = caption or any(isinstance(v, str) for v in vals)
        return caption

    def same_record(left, run):
        # a numbers-only block behind a spacer is the rest of the left block's record only when
        # it sits on the left's rows (80% shared in each direction), has no heading or caption of
        # its own, and the left block does not end in a total / summary column. Otherwise it is a table of its own (B2b fix round 1).
        rl_, rr_ = row_set(left), row_set(run)
        both = len(rl_ & rr_)
        # one record: the two blocks fill (nearly) the same rows — a few heading or footer rows
        # of one side excepted; a block that starts later, runs longer or is shorter is another
        # a run headed TOTAL is the left block's own summary column: it may cover fewer rows
        total_run = any(isinstance(v, str) and TOTAL_RE.search(v)
                        for r in sorted(rr_)[:3] for c, v in rows[r].items() if run[0] <= c <= run[1])
        if both < 0.8 * len(rr_) or (both < 0.8 * len(rl_) and not total_run) \
                or own_heading(left, run):
            return False
        last = rows[min(rl_)].get(left[1])
        return not (isinstance(last, str) and TOTAL_RE.search(last))

    merged: List[List[int]] = [runs[0]]
    for run in runs[1:]:
        if not texty(run) and same_record(merged[-1], run):
            merged[-1][1] = run[1]
        else:
            merged.append(run)
    merged = _join_aligned_runs(rows, rlist, merged)
    return [(a, b) for a, b in merged]


def _join_aligned_runs(rows: Dict[int, Dict[int, Any]], rlist: List[int],
                       runs: List[List[int]]) -> List[List[int]]:
    """Join a run to the one on its left when they are ONE record split by a spacer column: the
    same body rows are filled in both (a customer's name block, an empty column, then its type,
    start and amounts) and the right run does not start with a label column of its own — its first
    column repeats a few values (a "Standard" type) or is a number or date. Two independent
    tables side by side start each with unique labels and are left apart (B2b)."""
    def aligned(left: List[int], run: List[int]) -> bool:
        rl_ = {r for r in rlist if any(left[0] <= c <= left[1] and _kind(v) for c, v in rows[r].items())}
        rr_ = {r for r in rlist if any(run[0] <= c <= run[1] and _kind(v) for c, v in rows[r].items())}
        both, only = len(rl_ & rr_), len(rl_ ^ rr_)
        first = [rows[r].get(run[0]) for r in sorted(rr_) if _kind(rows[r].get(run[0]))]
        texts = [" ".join(str(v).split()).casefold() for v in first if _kind(v) == "T"]
        # a few repeated values (a "Standard" type) — or numbers / dates that REPEAT: a second
        # table's own key column (a date, an order number) is unique down its rows and starts
        # a table of its own, however few columns separate the two
        keys = [str(v) for v in first if _kind(v) != "T"]
        low_card = len(first) >= 8 and (
            (len(texts) >= 0.5 * len(first) and len(set(texts)) <= 0.2 * len(texts))
            or (len(texts) < 0.5 * len(first) and len(keys) >= 8
                and len(set(keys)) <= 0.5 * len(keys)))
        dense = len(first) >= 0.5 * both        # filled on most rows, unlike a pivot's year / group cell
        return both >= 8 and only <= max(MAX_HEADER_ROWS, 0.1 * both) and low_card and dense \
            and run[0] - left[1] <= 16

    out: List[List[int]] = [list(runs[0])]
    for run in runs[1:]:
        # the run to its left, or the one before that (a narrow stray column sits between)
        for k in (1, 2):
            if len(out) >= k and aligned(out[-k], run):
                out[-k][1] = run[1]
                del out[len(out) - k + 1:]
                break
        else:
            out.append(list(run))
    return out


def _blocks(rows: Dict[int, Dict[int, Any]]) -> List[List[int]]:
    """Row numbers grouped into blocks separated by more than GAP_ROWS blank rows."""
    out: List[List[int]] = []
    for r in sorted(rows):
        if not any(_kind(v) for v in rows[r].values()):
            continue
        if out and r - out[-1][-1] - 1 <= GAP_ROWS:
            out[-1].append(r)
        else:
            out.append([r])
    return out


def _legend_columns(label_rows: List[Dict[int, str]], cols: List[int]) -> set:
    """Columns whose heading cells are a legend, not a name: three or more cells down the stack,
    one of them repeated non-adjacently, none of them a period or a number ("ZQA / YES / ZQB / YES / S5" in the
    margin of a statement). Such a column has no name (B2b)."""
    out = set()
    for c in cols:
        cells = [lr[c] for lr in label_rows if c in lr]
        # runs of one value collapse (a merged title repeated down adjacent rows is a title);
        # a legend is a value that COMES BACK after another one ("YES ... ZQB ... YES")
        low = [x.casefold() for k, x in enumerate(cells) if k == 0 or x.casefold() != cells[k - 1].casefold()]
        if len(cells) < 3 or len(set(low)) == len(low):
            continue
        if any(period_of(x) or _re.fullmatch(r"[\d.,\s%$£€()-]+", x) for x in cells):
            continue
        out.add(c)
    return out


def _header_labels(hrows: List[Dict[int, Any]], cols: List[int]) -> Tuple[List[str], Dict[int, str]]:
    """Column labels from one or more heading rows, plus the units a units row states.

    The LAST heading row names each column; when its names repeat across columns ("Actual" under
    every month, "Q1" under three months), the rows above are prefixed — each forward-filled across
    the blank cells to its right, which is how a merged or centred "FY2025" over twelve months is
    written."""
    units: Dict[int, str] = {}
    label_rows: List[Dict[int, str]] = []
    for hr in hrows:
        cells = [hr.get(c) for c in cols]
        if _is_unit_row(cells):
            for c in cols:
                v = hr.get(c)
                if isinstance(v, str):
                    m = _CUR_CODE.search(v)
                    if m:
                        units[c] = (m.group(1) or m.group(2)).upper() if m.group(1) else m.group(2)
            continue
        label_rows.append({c: _label_text(hr[c]) for c in cols if c in hr and _kind(hr[c])
                           and (hr is hrows[-1] or not _numeric_code(hr[c]))})
    if not label_rows:
        return [""] * len(cols), units
    last = label_rows[-1]
    filled_last = [last[c] for c in cols if c in last]
    unique = len(set(x.casefold() for x in filled_last)) == len(filled_last)
    legend = _legend_columns(label_rows, cols) if len(label_rows) > 1 else set()
    if len(label_rows) == 1:
        return [("" if c in legend else last.get(c, "")) for c in cols], units
    if unique:
        return _with_basis(["" if c in legend else last.get(c, "") for c in cols],
                           label_rows[:-1], cols), units
    filled_rows = []
    for lr in label_rows[:-1]:
        ff: Dict[int, str] = {}
        cur = None
        sparse = len(lr) < len(last)
        # a title in the table's first column (not a period) heads the table, not the columns:
        # it is not carried across them
        title_col = cols[0] if cols[0] in lr and not period_of(lr[cols[0]]) else None
        for c in cols:
            if c in lr:
                cur = lr[c]
                ff[c] = cur
                if c == title_col:
                    cur = None
            elif sparse and cur is not None and c in last:
                ff[c] = cur
        filled_rows.append(ff)
    bottom = {c: next(lr[c] for lr in reversed(label_rows) if c in lr)
              for c in cols if any(c in lr for lr in label_rows)}
    last_n = Counter(x.casefold() for x in bottom.values())
    labels = []
    for c in cols:
        if c in legend:
            labels.append("")
            continue
        if c in bottom and last_n[bottom[c].casefold()] == 1:
            labels.append(bottom[c])    # its lowest heading cell names it and no other column has that: B2b
            continue
        parts: List[str] = []
        for ff in filled_rows + [last]:
            p = ff.get(c)
            if p and p.casefold() not in (x.casefold() for x in parts):
                parts.append(p)
        labels.append(" ".join(parts))
    return labels, units


_BASIS = _re.compile(r"(?i)\b(?:actuals?|budget(?:ed)?|forecast(?:ed)?|fcst|pro[- ]?forma|plan(?:ned)?|"
                     r"restated|reported|adjusted|estimate[sd]?|projected|projections?|outlook|target)\b")


def _with_basis(names: List[str], upper: List[Dict[int, str]], cols: List[int]) -> List[str]:
    """Names that do not repeat still need the heading above them when it says what kind of figure
    each column holds ("Actual" over FY23 and FY24, "Budget" over FY25): without it a budget reads as
    the real thing. Kept only when it tells the columns apart. A heading runs on over the blank columns
    right of it only when the row starts at the first period and its groups are of one length (the last
    may be a single column): one centred over its group does not say where the group ends (a merged
    range is filled in already)."""
    periods = [c for c, name in zip(cols, names) if period_of(name)]
    for lr in reversed(upper):
        said, cur = [], None
        at = [i for i, c in enumerate(periods) if c in lr] + [len(periods)]
        size = [b - a for a, b in zip(at, at[1:])]
        runs = at[0] == 0 and bool(size) and set(size[:-1]) <= {size[0]} and size[-1] in (size[0], 1)
        for c, name in zip(cols, names):
            v = lr.get(c)
            if v is not None:
                cur = v if len(v) <= 30 and _BASIS.search(v) else None
                said.append(cur)
            else:                      # a heading centred over several periods is written once
                said.append(cur if runs and period_of(name) else None)
        if len({(s or "").casefold() for s, n in zip(said, names) if n}) < 2:
            continue
        names = [f"{s} {n}" if s and n and s.casefold() not in n.casefold() else n
                 for s, n in zip(said, names)]
    return names


def detect_grid_tables(sheet: str, rows: Dict[int, Dict[int, Any]],
                       col_letter: Callable[[int], str], *,
                       spans: Optional[Dict[Tuple[int, int], Tuple[int, int]]] = None,
                       value_of: Optional[Callable[[int, int], Any]] = None,
                       unit_of: Optional[Callable[[int, int], Optional[str]]] = None
                       ) -> List[Dict[str, Any]]:
    """Table regions of one worksheet. `rows` is `{row number: {column number: value}}` (1-based,
    filled cells only; values as the table should store them). Returns RawTables with the CG 3.0
    extras: `range` ("A3:M52"), `caption` (the title lines above the header), `header_rows`,
    `row_kinds` (None | "total" | "section" per body row), `col_units`, `derived` (indices of
    columns computed by the reader — the Section column).

    `value_of(row, col)` is the value the TABLE stores for a cell (default: the cell as given) and
    `unit_of(row, col)` the unit its number format states ("%", "$", "GBP" …); the detection itself
    reads the raw values (a date is a date, not its ISO text)."""
    spans = spans or {}
    ctx = (value_of or (lambda r, c: rows[r].get(c)), unit_of or (lambda r, c: None))
    out: List[Dict[str, Any]] = []
    head: Optional[Tuple[int, int, List[int], int]] = None      # a heading that stands (nearly) alone: its columns, rows, table
    for block in _blocks(rows):
        for lo, hi in _col_runs(rows, block):
            rl = [r for r in block if any(lo <= c <= hi and _kind(v) for c, v in rows[r].items())]
            if head and head[0] <= lo and hi <= head[1] and _goes_on(rows, head, rl):
                lo, hi, above, at = head
                del out[at:]
                rl, head = above + rl, None
            elif len(rl) <= 3 and all(_label_like(v) for c, v in rows[rl[0]].items() if lo <= c <= hi and _kind(v)):
                head = (lo, hi, rl, len(out))
            else:
                head = None
            out.extend(_tables_in_rect(sheet, rows, rl, lo, hi, col_letter, spans, ctx))
            if len(out) >= MAX_TABLES_PER_SHEET:
                return out[:MAX_TABLES_PER_SHEET]
    return out


def _goes_on(rows, head, rl) -> bool:
    """The block `rl` is the body of the heading above it, some blank rows down: a list kept with its
    total and an empty stretch on top. Its first row is a record (a plain number, the shape of the
    next row, a heading over every cell); read alone, that record became the headings."""
    lo, hi, above, _at = head
    if len(rl) < 2:
        return False
    a, b = ({c: v for c, v in rows[r].items() if lo <= c <= hi and _kind(v)} for r in rl[:2])
    top = rows[above[0]]
    return (len(a) >= 3 and all(isinstance(top.get(c), str) for c in a)
            and any(_kind(v) == "N" and not _period_int(v) for v in a.values())
            and _similar(_sig(a, lo, hi), _sig(b, lo, hi)))


def _repeated_title(row: Dict[int, Any]) -> bool:
    """A row that is a merged TITLE or banner after the merge fill: its filled cells are all text and
    either one text repeated in two or more columns, or at most three long texts (>= 20 characters)
    each repeated across three or more columns. A caption, never a header."""
    if len(row) < 2 or not all(isinstance(v, str) for v in row.values()):
        return False
    counts: Dict[str, int] = {}
    for v in row.values():
        k = " ".join(v.split()).casefold()
        counts[k] = counts.get(k, 0) + 1
    if len(counts) == 1:
        return bool(next(iter(counts)))
    return len(counts) <= 3 and all(len(k) >= 20 and n >= 3 for k, n in counts.items())


def _data_like_row(row: Dict[int, Any], nxt: Dict[int, Any], lo: int, hi: int) -> bool:
    """A candidate heading row that is really data: at least half its cells are plain numbers
    (a small count is a number here, a year or period code is a label) AND the next row has the
    same shape. Headings over numbers differ in shape from the numbers under them."""
    n_num = sum(1 for v in row.values() if _sig_kind(v) == "N")
    return n_num >= 0.5 * len(row) and _similar(_sig(row, lo, hi), _sig(nxt, lo, hi))


def _drop_data_heading_rows(hidx, rl, cells, below):
    """Heading rows after the first that are really DATA. A stack of headings is labels and period
    codes; a row holding a plain number (not a year or a month number), or a year / month number
    over a column of text, is the first row of the body whose shape just differed from the next
    ("Harbor Co | 2024 | 1200" over "North Ltd | East | 830"). Dropped from the end while they are."""
    kinds: Dict[int, List[str]] = {}
    texts: Dict[int, set] = {}
    for r in below:
        for c, v in cells(r).items():
            kinds.setdefault(c, []).append(_kind(v))
            if isinstance(v, str):
                texts.setdefault(c, set()).add(" ".join(v.split()).casefold())

    def repeats_beneath(cs):
        # text cells that reappear further down their own column are values, not headings:
        # "Company | Freight | Vega Fleet" over a column that says Freight and Vega Fleet again
        t = [(c, " ".join(v.split()).casefold()) for c, v in cs.items() if isinstance(v, str)]
        return len(t) >= 3 and sum(1 for c, x in t if x in texts.get(c, ())) >= max(2, 0.5 * len(t))

    def over_text(c):
        ks = kinds.get(c, [])
        return len(ks) >= 2 and sum(1 for k in ks if k == "T") >= 0.7 * len(ks)

    while len(hidx) > 1:
        cs = cells(rl[hidx[-1]])
        # a stray 0 among 300 heading cells does not make a heading row data: a row is data when
        # a fifth of its cells (at least one) are plain numbers
        n_plain = sum(1 for v in cs.values() if _kind(v) == "N" and not _period_int(v))
        txt = [c for c, v in cs.items() if isinstance(v, str)]
        # ... or when it is a wide row of text sitting over columns of text with a number among
        # them: a register's first record (headings sit over figures or label themselves)
        text_row = n_plain >= 1 and len(txt) >= 6 and \
            sum(1 for c in txt if over_text(c)) >= 0.8 * len(txt)
        data = n_plain >= max(1, 0.2 * len(cs)) or text_row or \
            any(_kind(v) == "N" and _period_int(v) and over_text(c) for c, v in cs.items()) or \
            repeats_beneath(cs)
        if not data:
            break
        hidx.pop()
    return hidx


def _tables_in_rect(sheet, rows, rl, lo, hi, col_letter, spans, ctx) -> List[Dict[str, Any]]:
    tables: List[Dict[str, Any]] = []
    i = 0
    n = len(rl)
    captions: List[str] = []
    while i < n:
        r = rl[i]
        row = {c: v for c, v in rows[r].items() if lo <= c <= hi and _kind(v)}
        labels = [c for c, v in row.items() if _label_like(v)]
        if _repeated_title(row):
            # a title / subtitle written across merged cells: the merge fill repeats it in every
            # column of the row, which is a CAPTION, never a header (B1)
            captions.append(" ".join(str(next(iter(row.values()))).split())[:200])
            i += 1
            continue
        if len(row) < 2 or len(labels) < 2 or len(labels) < 0.5 * len(row):
            if len(row) == 1:
                v = next(iter(row.values()))
                if isinstance(v, str):
                    captions.append(" ".join(v.split())[:200])
            i += 1
            continue
        if i + 1 < n and _data_like_row(row, {c: v for c, v in rows[rl[i + 1]].items()
                                              if lo <= c <= hi and _kind(v)}, lo, hi):
            i += 1                       # numbers over numbers: a data row, not a heading (B1)
            continue
        t, consumed = _one_table(sheet, rows, rl, i, lo, hi, col_letter, spans, captions, ctx)
        captions = []
        if t is not None:
            tables.append(t)
        i += max(1, consumed)
    return tables


def _one_table(sheet, rows, rl, i, lo, hi, col_letter, spans, captions, ctx):
    """The table whose heading starts at rl[i]. Returns (RawTable | None, rows consumed)."""
    n = len(rl)

    def cells(r):
        return {c: v for c, v in rows[r].items() if lo <= c <= hi and _kind(v)}

    def is_section(r):
        cs = cells(r)
        if len(cs) != 1:
            return False
        c, v = next(iter(cs.items()))
        return isinstance(v, str) and c <= lo + 2

    # 1. where the body starts: the first row whose shape the next row repeats (data rows repeat,
    #    heading rows do not), skipping section labels; a table of all-text rows starts at once.
    def has_number(r):
        # a measure, not a heading's year or period code (a small integer IS a number here)
        return any(_sig_kind(v) == "N" for v in cells(r).values())

    def _text_data_row(j):
        # cg103: a text-only row that the rows below repeat in shape (item codes, descriptions,
        # "n/a" - the figures start further down) is the body already; counting it as a heading
        # row dropped it, and every text row after it up to the first figure, from the table.
        # Only the row right under the heading line can be that: a heading stack is followed by
        # figures, so its rows are not repeated by the next two.
        if j != i + 1:
            return False
        s0 = _sig(cells(rl[j]), lo, hi)
        nxt = [_sig(cells(rl[k]), lo, hi) for k in (j + 1, j + 2) if k < n]
        return len(nxt) >= 2 and len(s0) >= 3 and all(_similar(s0, x) for x in nxt)

    # when numbers follow, a row of labels only (a units row, "Actual | Budget") is still heading
    window = rl[i + 1: i + 1 + MAX_HEADER_ROWS + 3]
    numeric_below = any(has_number(r) for r in window)
    d = None
    for j in range(i + 1, min(n, i + 1 + MAX_HEADER_ROWS + 2)):
        if is_section(rl[j]):
            continue
        if numeric_below and not has_number(rl[j]) and not _text_data_row(j):
            continue
        if _month_number_run(cells(rl[j])):
            continue                     # month numbers across: a heading row, not a data row (B2b)
        if j + 1 < n and _similar(_sig(cells(rl[j]), lo, hi), _sig(cells(rl[j + 1]), lo, hi)):
            d = j
            break
        if j + 1 >= n:
            d = j
            break
    if d is None:
        d = i + 1
    if d >= n:
        return None, 1
    # heading rows: rl[i] .. before d, minus trailing section labels (they belong to the body)
    hidx = list(range(i, d))
    while len(hidx) > 1 and is_section(rl[hidx[-1]]):
        hidx.pop()
    hidx = hidx[:MAX_HEADER_ROWS]
    hidx = _drop_data_heading_rows(hidx, rl, cells, rl[d: d + 10])
    body_start = hidx[-1] + 1
    # 2. the body: until the end of the rectangle, or a new heading (after a blank or a caption)
    #    that labels columns this body holds numbers in.
    numeric_cols: Dict[int, int] = {}
    body: List[int] = []
    j = body_start
    while j < n:
        r = rl[j]
        cs = cells(r)
        gap = r - rl[j - 1] - 1 if j > 0 else 0
        if body and gap >= 1:
            lab = [c for c, v in cs.items() if isinstance(v, str)]
            if len(lab) >= 2 and sum(1 for c in lab if numeric_cols.get(c, 0) >= 2) >= 2 \
                    and not any(_kind(v) == "N" and not _period_int(v) for v in cs.values()):
                break
            # a lone caption line followed by a new heading: stop before the caption
            if is_section(r) and j + 1 < n:
                nxt = cells(rl[j + 1])
                lab2 = [c for c, v in nxt.items() if isinstance(v, str)]
                if len(lab2) >= 2 and sum(1 for c in lab2 if numeric_cols.get(c, 0) >= 2) >= 2:
                    break
        for c, v in cs.items():
            if _kind(v) == "N":
                numeric_cols[c] = numeric_cols.get(c, 0) + 1
        body.append(r)
        j += 1
    # trailing notes: lone text lines at the end of the body are not rows of it
    while body and is_section(body[-1]) and len(body) > 1:
        body.pop()
    consumed = j - i
    if not body:
        return None, consumed
    hrows = [cells(rl[k]) for k in hidx]
    used = sorted({c for r in body for c in cells(r)} | {c for h in hrows for c in h})
    if len(used) < 2:
        return None, consumed
    cmin, cmax = used[0], used[-1]
    cols = [c for c in range(cmin, cmax + 1) if c in set(used)]
    labels, units = _header_labels(hrows, cols)
    cap_unit = next((m.group(1).upper() if m.group(1) else m.group(2)
                     for cap in captions[-2:] if _UNIT_CELL.match(cap.strip())
                     for m in [_CUR_CODE.search(cap)] if m), None)
    if sum(1 for x in labels if x) < 2:
        return None, consumed
    # a blank heading over a column of row labels
    for k, c in enumerate(cols):
        if not labels[k]:
            labels[k] = f"Column {col_letter(c)}"
    # row kinds
    texty_first = [c for c in cols[:3]]
    kinds: List[Optional[str]] = []
    labelled = 0
    for r in body:
        cs = cells(r)
        if any(isinstance(cs.get(c), str) for c in texty_first):
            labelled += 1
    mostly_labelled = labelled >= 0.8 * len(body)
    section_vals: List[Optional[str]] = []
    cur_section: Optional[str] = None
    prev_r = None
    for idx, r in enumerate(body):
        cs = cells(r)
        lab = next((cs[c] for c in texty_first if isinstance(cs.get(c), str)), None)
        k = None
        if is_section(r):
            k = "section"
            cur_section = " ".join(str(lab).split())
        elif lab is not None and TOTAL_RE.search(str(lab)):
            k = "total"
        elif lab is None and mostly_labelled and any(_kind(v) == "N" for v in cs.values()):
            after_gap = prev_r is not None and r - prev_r > 1
            before_gap = idx + 1 >= len(body) or body[idx + 1] - r > 1
            if after_gap or before_gap:
                k = "total"
        kinds.append(k)
        section_vals.append(cur_section)
        prev_r = r
    header = list(labels)
    value_of, unit_of = ctx
    body_vals = [[value_of(r, c) if c in rows[r] else None for c in cols] for r in body]
    for k, c in enumerate(cols):
        if c in units:
            continue
        seen: Dict[str, int] = {}
        for r in body:
            if _kind(rows[r].get(c)) == "N":
                u = unit_of(r, c)
                if u is None:           # an unformatted cell says nothing about the unit
                    continue
                seen[u] = seen.get(u, 0) + 1
        if seen:
            u, cnt = max(seen.items(), key=lambda x: x[1])
            if u and cnt >= 0.8 * sum(seen.values()):
                units[c] = u
        if c not in units and cap_unit and any(_kind(rows[r].get(c)) == "N" for r in body):
            units[c] = cap_unit
    body_spans = [[spans.get((r, c)) for c in cols] for r in body]
    src_cols = [col_letter(c) for c in cols]
    derived: List[int] = []
    if any(k == "section" for k in kinds) and not any(h.casefold() == "section" for h in header):
        header.append("Section")
        for bv, sp, sv in zip(body_vals, body_spans, section_vals):
            bv.append(sv)
            sp.append(None)
        src_cols.append("")
        derived.append(len(header) - 1)
    t = raw_table(sheet, header, body_vals, body_spans, src_rows=body,
                  header_row=rl[hidx[-1]], src_cols=src_cols, sheet=sheet)
    if t is None:
        return None, consumed
    # raw_table drops all-blank rows; keep `row_kinds` aligned with the rows it kept
    keep = set(t["src_rows"])
    t["row_kinds"] = [k for r, k in zip(body, kinds) if r in keep]
    t["range"] = f"{col_letter(cmin)}{rl[hidx[0]]}:{col_letter(cmax)}{body[-1]}"
    t["caption"] = " · ".join(captions[-2:])[:200] or None
    t["header_rows"] = len(hidx)
    # the individual heading rows (<= MAX_HEADER_ROWS) as written, one label per column: the
    # profile (tabular/profile.py) reads a pivot's period rows and units row from these
    t["header_cells"] = [[_label_text(hr[c]) if c in hr and _kind(hr[c]) else "" for c in cols]
                         + [""] * len(derived) for hr in hrows]
    t["header_src_rows"] = [rl[k] for k in hidx]
    t["col_units"] = [units.get(c) for c in cols] + [None] * len(derived)
    t["derived"] = derived
    return t, consumed
