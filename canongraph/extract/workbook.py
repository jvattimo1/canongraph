"""Read a real-world .xlsx/.xlsm workbook into plain cell grids — robustly (CG 3.0, cg30/sheets).

Real finance workbooks break naive loaders in a handful of recurring ways, each measured on a real
diligence folder before this module existed (most of its workbooks never reached the memory):

  * BROKEN DEFINED NAMES. openpyxl refuses the whole file ("could not assign names … invalid
    XML"). Defined names are workbook metadata — named ranges, print areas — that a reader of the
    VALUES does not need, so on that failure the `<definedNames>` block is stripped from
    xl/workbook.xml in memory and the load retried. The bytes on disk are never touched, and the
    repair is reported (`repairs`).
  * EXTERNAL LINKS. Never followed (`keep_links=False`); the cached values are what the sheet shows.
  * FORMULAS. Cached values only (`data_only=True`) — the number the author saw, never a recompute.
  * HUGE OR PHANTOM DIMENSIONS. A sheet whose <dimension> claims A1:XFD1048576 because of a stray
    format would be padded to 16,384 columns per row by openpyxl's read-only iterator. Rows are read
    straight from the sheet XML instead (only the cells that exist), and bounded by
    `CG_XLSX_MAX_ROWS` / `CG_XLSX_MAX_COLS` per sheet — reported, never silent.
  * MERGED CELLS. A merged range's value sits in its top-left cell; the rest are empty in the XML.
    The ranges are read from the sheet and the value is filled across them, so a phase label merged
    down ten rows labels all ten.
  * HIDDEN SHEETS. Read like any other, and flagged (`state`), because a hidden sheet in a model is
    often exactly where the assumptions live.
  * ONE BAD SHEET. A sheet that fails to parse records its error and the rest of the workbook is
    still read: a 60-tab workbook is never lost to one corrupt tab.

Every cell keeps its number format, which is how "12.5%" and "$1,200" stay a percentage and a
currency rather than 0.125 and 1200 with no unit.

Pure Python over openpyxl (already a dependency) — static imports only, so it freezes cleanly.
"""
from __future__ import annotations

import datetime as _dt
import bisect
import io
import os
import re
import warnings
import zipfile
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple

# openpyxl's built-in number formats live below this id; custom ones are numbered from it.
_BUILTIN_MAX = 164
_CURRENCY_SIGNS = (("$", "$"), ("£", "£"), ("€", "€"), ("¥", "¥"))
_CURRENCY_CODES = re.compile(r"\[\$(?:(?P<sym>[$£€¥])|(?P<code>[A-Z]{3}))[^\]]*\]")


def max_rows() -> int:
    try:
        return max(100, int(os.getenv("CG_XLSX_MAX_ROWS", "200000")))
    except ValueError:
        return 200000


def max_cols() -> int:
    try:
        return max(10, int(os.getenv("CG_XLSX_MAX_COLS", "1000")))
    except ValueError:
        return 1000


@dataclass
class Cell:
    value: Any                      # str | int | float | bool | datetime | date | time | None
    fmt: str = "General"            # the cell's number format code


@dataclass
class SheetGrid:
    """One worksheet as `rows[row number] -> {column number: Cell}` (1-based, only filled cells)."""
    title: str
    state: str = "visible"          # visible | hidden | veryHidden
    rows: Dict[int, Dict[int, Cell]] = field(default_factory=dict)
    max_row: int = 0
    max_col: int = 0
    merged: List[Tuple[int, int, int, int]] = field(default_factory=list)  # (r0, c0, r1, c1)
    error: Optional[str] = None     # why this sheet could not be (fully) read
    clipped_rows: int = 0           # rows beyond CG_XLSX_MAX_ROWS (not read)
    clipped_cols: int = 0           # columns beyond CG_XLSX_MAX_COLS (not read)
    error_cells: int = 0            # #REF!, #DIV/0! … (kept as empty, counted)
    kind: str = "worksheet"         # worksheet | chartsheet
    comments: List[Tuple[str, str, str]] = field(default_factory=list)   # (cell, author, text)
    comments_unread: bool = False
    unvalued: List[str] = field(default_factory=list)   # formula cells saved without their value


@dataclass
class Workbook:
    sheets: List[SheetGrid]
    repairs: List[str] = field(default_factory=list)
    parser_version: str = "?"


# ── loading, with repairs ────────────────────────────────────────────────────────────────────

_DEFINED_NAMES = re.compile(
    rb"<(?:\w+:)?definedNames\b[^>]*/>|<(?:\w+:)?definedNames\b.*?</(?:\w+:)?definedNames\s*>", re.S)


def strip_defined_names(data: bytes) -> bytes:
    """The same workbook with `<definedNames>` removed from xl/workbook.xml (in memory). Every other
    part is copied byte-for-byte."""
    zin = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as zout:
        for item in zin.infolist():
            body = zin.read(item.filename)
            if item.filename.lower() == "xl/workbook.xml":
                body = _DEFINED_NAMES.sub(b"", body)
            zout.writestr(item, body)
    return out.getvalue()


def _load(data: bytes):
    import openpyxl
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True,
                                      keep_links=False)


# A workbook carrying more defined names than this is stripped BEFORE the first load: openpyxl
# parses every one (a real management-accounts file had 315,784 — 12 s of parsing, then a failure
# on one malformed print-titles entry), and a reader of the values needs none of them.
MAX_DEFINED_NAMES = 5000


def _defined_name_count(data: bytes) -> int:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            name = next((n for n in z.namelist() if n.lower() == "xl/workbook.xml"), None)
            return z.read(name).count(b"<definedName ") if name else 0
    except Exception:                              # noqa: BLE001 — let the loader report it
        return 0


def open_workbook(data: bytes):
    """`(openpyxl read-only workbook, repairs)`. Raises only when no repair makes it readable."""
    repairs: List[str] = []
    from .archive import check_zip_limits
    check_zip_limits(data, "workbook")
    if _defined_name_count(data) > MAX_DEFINED_NAMES:
        try:
            return _load(strip_defined_names(data)), ["defined_names_removed"]
        except Exception:                          # noqa: BLE001 — fall through to the plain path
            pass
    try:
        return _load(data), repairs
    except Exception as first:                     # noqa: BLE001 — try the known repairs
        try:
            fixed = strip_defined_names(data)
        except Exception:                          # not even a zip: report the original failure
            raise first
        if fixed == data:
            raise
        try:
            wb = _load(fixed)
        except Exception:
            raise first
        repairs.append("defined_names_removed")
        return wb, repairs


# ── number formats ──────────────────────────────────────────────────────────────────────────

def _format_of(wb, style_id: int) -> str:
    from openpyxl.styles.numbers import BUILTIN_FORMATS
    try:
        st = wb._cell_styles[style_id]
        fid = st.numFmtId
        if fid < _BUILTIN_MAX:
            return BUILTIN_FORMATS.get(fid, "General")
        return wb._number_formats[fid - _BUILTIN_MAX]
    except Exception:                              # noqa: BLE001 — a bad style is just General
        return "General"


def format_unit(fmt: str) -> Optional[str]:
    """The unit a number format states: "%", a currency symbol, or a 3-letter currency code."""
    if not fmt or fmt == "General":
        return None
    f = re.sub(r'"[^"]*"', lambda m: m.group(0) if any(s in m.group(0) for s, _ in _CURRENCY_SIGNS)
               else "", fmt)
    # `_x` leaves a gap as wide as x and `*x` fills the cell with x: neither shows x as a unit, so
    # `#,##0.00\ _€` (a common accounting format) is a plain number, not euros.
    f = re.sub(r'("[^"]*")|\\.|_.|\*.', lambda m: m.group(1) or (m.group(0) if m.group(0)[0] == "\\" else ""), f)
    m = _CURRENCY_CODES.search(f)
    if m:
        return m.group("sym") or m.group("code")
    for sign, unit in _CURRENCY_SIGNS:
        if sign in f:
            return unit
    body = re.sub(r"\[[^\]]*\]", "", f)
    if "%" in body:
        return "%"
    return None


def _unit_or_none(fmt: str) -> Optional[str]:
    """None for an unformatted (General) cell — it says nothing — else the unit ("" for none)."""
    if not fmt or fmt == "General":
        return None
    return format_unit(fmt) or ""


def is_percent_format(fmt: str) -> bool:
    return format_unit(fmt) == "%"


_FMT_LITERAL = re.compile(r'"([^"]*)"|\\(.)|_.|\*.|\[[^\]]*\]')
_FMT_DIGITS = re.compile(r"[0#?][0#?,.]*")
_FMT_CONDITION = re.compile(r"\[\s*[<>=]")
_FMT_CONDITION_ALL = re.compile(r"\[\s*[<>=][^\]]*\]")
_FMT_CURRENCY = re.compile(r"(?i)\b(?:US|USD|EUR|GBP|CHF|CAD|AUD|NZD|SGD|HKD|JPY|CNY|RMB|INR|SEK|NOK|DKK|PLN|"
                           r"CZK|HUF|RON|TRY|ZAR|BRL|MXN|AED|SAR|ILS|KRW|TWD|THB|MYR|IDR|PHP)\b")


def format_scale(fmt: str, negative: bool = False) -> int:
    """What a number format divides the cell by before showing it: a comma after the last digit of
    `#,##0,` shows thousands, two show millions. 1 when it divides by nothing, when the format
    writes any word beside the number (`#,##0.0,,"m"`, `#,##0,"TEUR"`; a bare currency is no such
    word): that cell says what it is by itself, and its full value is the one that needs no heading
    to be read right. 1 also when the format divides large and small numbers differently."""
    if not fmt or "," not in fmt:
        return 1
    parts = re.split(r';(?=(?:[^"]*"[^"]*")*[^"]*$)', fmt)
    if _FMT_CONDITION.search(fmt):
        # sections picked by a condition: right only when every one that shows digits divides alike
        ks = {format_scale(_FMT_CONDITION_ALL.sub("", p) + ";" + _FMT_CONDITION_ALL.sub("", p))
              for p in parts if _FMT_DIGITS.search(_FMT_LITERAL.sub(" ", p))}
        return ks.pop() if len(ks) == 1 else 1
    sec = parts[1] if negative and len(parts) > 1 and _FMT_DIGITS.search(_FMT_LITERAL.sub(" ", parts[1])) \
        else parts[0]
    # every letter the format shows, quoted, escaped or bare; brackets hold colours and currencies
    said = _FMT_LITERAL.sub(lambda x: x.group(1) or x.group(2) or " ", sec)
    m = _FMT_DIGITS.search(_FMT_LITERAL.sub(" ", sec))
    words = _FMT_CURRENCY.sub(" ", said)
    if not m or re.search(r"[^\W\d_]", words) or "000" in "".join(
            x.group(1) or "" for x in _FMT_LITERAL.finditer(sec)):
        return 1
    whole, _dot, part = m.group(0).partition(".")
    n = sum(len(x) - len(x.rstrip(",")) for x in (whole, part))
    return 1000 ** min(n, 4)


@lru_cache(maxsize=4096)
def scale_of(fmt: str, negative: bool) -> int:
    """`format_scale`, remembered: a workbook has many cells and few formats."""
    return format_scale(fmt, negative)


_CODES = (r"(?:usd|eur|gbp|chf|cad|aud|nzd|sgd|hkd|jpy|cny|rmb|inr|sek|nok|dkk|pln|czk|huf|ron|try|zar|brl|mxn|"
          r"aed|sar|ils|krw|twd|thb|myr|idr|php)")
_SCALE_SAID = {1000: re.compile(
    r"(?i)(?<![\d.,'’`])(?<!\d )000(?![\d.,]\d|\d)|(?<!\d)['’`]000(?![\d.,]\d|\d)|(?<![\d.,'’`])000['’`]?s\b|"
    r"\bthousands?\b(?!\s+of\s+(?!us\b|u\.s|dollars?|euros?|pounds?|[$£€]|local|units?\b))|\btsd\b|\bthsd\b|\btausend\b|\bmilliers\b|\bmiles de\b|\bmigliaia\b|\btusen\b|"
    r"\btys\b|\btis\.|\bduizend\b|\b[tk]kr\b|\bthous\b|\b(?:en|em) mil(?:es|hares)\b|\bin 1[.,' ]?000\b|"
    rf"\b{_CODES}\s?1[.,' ]?000\b|"
    r"[$£€]\s?(?:k|ths?)\b|\b[kt]\s?[$£€]|\bin k\b|\(k\)|"
    rf"\b[kt]\s?{_CODES}\b|\b{_CODES}\s?(?:k|ths?)\b"),
    1_000_000: re.compile(
    r"(?i)\bmkr\b|\bmillions?\b(?!\s+of\s+(?!us\b|u\.s|dollars?|euros?|pounds?|[$£€]|local|units?\b))|\bmillion(?:en|i)\b|\bmillones\b|\bmilioni\b|\bmiljo(?:e)?n(?:er)?\b|\bmiljoen\b|"
    r"\b(?:mio|mln|mill|mn|mm)\b|[$£€]\s?mm?\b|\bmm?\s?[$£€]|\bin m\b|\(m\)|"
    rf"\bmm?\s?{_CODES}\b|\b{_CODES}\s?mm?\b"),
    1_000_000_000: re.compile(
    rf"(?i)\bbillions?\b|\bbn\b|\bmrd\b|\bmilliard(?:s|en)?\b|\b{_CODES}\s?bn?\b|[$£€]\s?bn?\b")}
_SAID_CHARS = 160                # a longer cell is prose, not a heading or a unit cell


def _says(text: Any, k: int) -> bool:
    return isinstance(text, str) and len(text) <= _SAID_CHARS and bool(_SCALE_SAID[k].search(text))


def _detect(g: "SheetGrid") -> List[Dict[str, Any]]:
    from openpyxl.utils import get_column_letter
    from ..tabular.extract import detect_grid_tables
    from .base import normalize_text
    return detect_grid_tables(
        normalize_text(g.title), {r: {c: cell.value for c, cell in cs.items()} for r, cs in g.rows.items()},
        get_column_letter, value_of=lambda r, c: cell_value(g.rows[r][c]),
        unit_of=lambda r, c: _unit_or_none(g.rows[r][c].fmt))


_BARE_CURRENCY = re.compile(rf"(?i)\b{_CODES}\b|\bUS\$|[$£€]")


_JUST_UNIT = re.compile(rf"(?i)(?:in\s+)?(?:{_CODES}|US\$|[$£€])(?:\W{{0,2}}(?:000s?|k|m|mm|mn|bn|thousands?|millions?))?")
_HIDES = re.compile(r"(?<=[0#?]),+(?![0#?])")          # the commas that divide what a format shows
_NO_VALUE = re.compile(r"(?i)n\.?/?a\.?|nil|none|tb[acd]|nm")


def _settle_scales(g: "SheetGrid") -> Dict[int, bool]:
    """Keep a dividing format only where the sheet states that scale, decided ONCE for a table's whole
    column, from the places the readers of a table look for it, so a stored number and the scale stated
    for it cannot disagree and one column never holds two scales:

    - its own heading, the table's caption or the sheet's name states it: it divides;
    - its own heading or the table's first names a currency with no scale ("Revenue (USD)"): the full value
      stands, unless this same table states a money scale;
    - otherwise anything on the sheet that states it (a title, a note, another heading) counts;
    - nothing on the sheet states it: the full value stands, and the format is taken not to divide.

    Returns {scale: divided anywhere?} for the note the sheet's text carries."""
    from openpyxl.utils.cell import column_index_from_string, range_boundaries

    def k_of(c: Cell) -> int:
        v = c.value
        if "," not in c.fmt or isinstance(v, bool) or not isinstance(v, (int, float)):
            return 1
        return scale_of(c.fmt, v < 0)

    cells = [(r, col, c, k_of(c)) for r, row in g.rows.items() for col, c in row.items()]
    # a format that hides digits and names its own scale ("#,##0,"k"") leaves the full value: said too
    out: Dict[int, bool] = {0: True} if any(k == 1 and _HIDES.search(c.fmt) and isinstance(c.value, (int, float))
                                            and not isinstance(c.value, bool) for _r, _x, c, k in cells) else {}
    cells = [x for x in cells if x[3] != 1]
    if not cells:
        return out
    try:
        tabs = _detect(g)
    except Exception:                              # noqa: BLE001 — render says why; here: no tables
        tabs = []
    boxes = [(range_boundaries(t["range"]), t) for t in tabs]

    def table_at(r: int, col: int) -> Optional[int]:
        return next((i for i, ((c0, r0, c1, r1), _t) in enumerate(boxes) if r0 <= r <= r1 and c0 <= col <= c1), None)

    ks = {x[3] for x in cells}
    texts = [(r, col, c.value) for r, row in g.rows.items() for col, c in row.items()
             if isinstance(c.value, str) and any(_says(c.value, k) for k in ks & set(_SCALE_SAID))]
    said: Dict[Tuple[int, int, int, int], bool] = {}
    # tables stacked without a gap are found as one: a row whose first cell is nothing but a unit, with a
    # heading (a word or a year) over EVERY column in question, starts another part ("USD" | 2024 | 2025).
    # In a list whose first column holds currencies (loans, cash) such a cell starts nothing.
    def heads_a_column(c: Optional[Cell]) -> bool:
        v = c.value if c is not None else None
        if isinstance(v, str):
            return bool(re.search(r"\w", v)) and not _NO_VALUE.fullmatch(v.strip())
        return isinstance(v, (int, float)) and not isinstance(v, bool) and 1900 <= v <= 2100

    def unit_first(r: int, c0: int) -> bool:
        c = g.rows.get(r, {}).get(c0)
        return c is not None and isinstance(c.value, str) and bool(_JUST_UNIT.fullmatch(c.value.strip()))

    starts: List[List[int]] = []
    for i, ((c0, r0, c1, r1), t) in enumerate(boxes):
        mine = [(r, col) for r, col, _c, _k in cells if r0 <= r <= r1 and c0 <= col <= c1]
        rows, cols = {r for r, _ in mine}, {col for _, col in mine}
        listed = any(unit_first(r, c0) for r in rows)
        starts.append([r0] + ([] if listed else [
            r for r in sorted(t["src_rows"]) if r not in rows and unit_first(r, c0)
            and all(heads_a_column(g.rows[r].get(x)) for x in cols)]))

    def divides(i: Optional[int], part: int, col: int, k: int) -> bool:
        if k not in _SCALE_SAID:
            return False
        anywhere = _says(g.title, k) or any(_says(t, k) for _r, _x, t in texts)
        if i is None:
            return anywhere
        (c0, r0, c1, r1), t = boxes[i]
        top = starts[i][part]                      # the row this part of the table starts with
        end = starts[i][part + 1] if part + 1 < len(starts[i]) else r1 + 1
        first_data = top + 1 if part else min(t["src_rows"], default=r1 + 1)
        head = [str(g.rows[r][col].value) for r in range(top, first_data) if col in g.rows.get(r, {})]
        corner = [str(g.rows[r][c0].value) for r in range(top, first_data) if c0 in g.rows.get(r, {})]
        cap = None
        if not part:
            cap = t.get("caption")
            head += [str(h) for x, h in zip(t["src_cols"], t["header"]) if x and h and column_index_from_string(x) == col]
        # (the readers of a table multiply by a scale in its caption or the sheet's name: so must this)
        if any(_says(x, k) for x in head) or _says(cap, k) or _says(g.title, k):
            return True
        # a currency named without a scale is a statement too, and what other tables or a title say does
        # not overrule it; a money scale stated in this same table does ("$" beside "%" under "$'000")
        if any(_BARE_CURRENCY.search(x) and not _says(x, k) for x in head + corner):
            return any(_says(x, k) and _BARE_CURRENCY.search(x)
                       for r, y, x in texts if top <= r < end and c0 <= y <= c1)
        return anywhere

    for r, col, c, k in cells:
        i = table_at(r, col)
        part = 0 if i is None else bisect.bisect_left(starts[i], r, 1) - 1
        key = (i if i is not None else -1, part, col, k)
        if key not in said:
            said[key] = divides(i, part, col, k)
        out[k] = out.get(k, False) or said[key]
        if not said[key]:
            c.fmt = _HIDES.sub("", c.fmt)
            out[0] = True
    return out


_SCALE_WORD = {1000: "thousands", 1_000_000: "millions", 1_000_000_000: "billions"}


def _scale_note(settled: Dict[int, bool]) -> str:
    """What a reader must know when the file hides digits: no list of unit words is complete, so the
    text says which way the figures are given. (No scale word beside full values: it would be read as
    their scale.)"""
    div = [_SCALE_WORD[k] for k in sorted(_SCALE_WORD) if settled.get(k)]
    out = []
    if div:
        out.append(f"figures the file shows in {' or '.join(div)} are given as shown")
    if settled.get(0):
        out.append(("other " if div else "") + "figures the file shows shortened are given in full")
    return f"[{'; '.join(out)}]\n" if out else ""


# ── reading sheets ──────────────────────────────────────────────────────────────────────────

def _read_sheet(wb, ws, rmax: int, cmax: int) -> SheetGrid:
    from openpyxl.worksheet._reader import WorkSheetParser
    from openpyxl.utils.cell import range_boundaries
    g = SheetGrid(title=str(ws.title), state=str(getattr(ws, "sheet_state", "visible") or "visible"))
    fmt_cache: Dict[int, str] = {}
    src = ws._get_source()
    try:
        parser = WorkSheetParser(src, ws._shared_strings, data_only=True, epoch=wb.epoch,
                                 date_formats=wb._date_formats,
                                 timedelta_formats=wb._timedelta_formats)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            try:
                for idx, row in parser.parse():
                    if idx > rmax:
                        if any(c.get("value") is not None for c in row):
                            g.clipped_rows += 1
                        continue
                    cells: Dict[int, Cell] = {}
                    for c in row:
                        v = c.get("value")
                        if v is None:
                            continue
                        col = int(c["column"])
                        if col > cmax:
                            g.clipped_cols = max(g.clipped_cols, col - cmax)
                            continue
                        if c.get("data_type") == "e":
                            g.error_cells += 1
                            continue
                        if isinstance(v, str) and not v.strip():
                            continue
                        sid = c.get("style_id") or 0
                        if sid not in fmt_cache:
                            fmt_cache[sid] = _format_of(wb, sid)
                        cells[col] = Cell(v, fmt_cache[sid])
                        if col > g.max_col:
                            g.max_col = col
                    if cells:
                        g.rows[int(idx)] = cells
                        g.max_row = max(g.max_row, int(idx))
            except Exception as e:                 # noqa: BLE001 — keep what was read
                g.error = f"{type(e).__name__}: {str(e)[:200]}"
        merged = getattr(parser, "merged_cells", None)
        for cr in (getattr(merged, "mergeCell", None) or []):
            try:
                c0, r0, c1, r1 = range_boundaries(cr.ref)
            except Exception:                      # noqa: BLE001
                continue
            if r0 is None or c0 is None:
                continue
            g.merged.append((r0, c0, min(r1, rmax), min(c1, cmax)))
    finally:
        src.close()
    _fill_merged(g)
    try:
        g.comments = _sheet_comments(wb, ws)
    except Exception:                              # noqa: BLE001
        g.comments_unread = True
    try:
        g.unvalued = _formulas_without_value(ws)
    except Exception:                              # noqa: BLE001 - the values were read; this is a note
        pass
    return g


_NO_SAVED_VALUE = re.compile(
    rb"<(?:\w+:)?c\b([^>]*?)>\s*<(?:\w+:)?f\b(?:[^>]*/>|[^>]*>[^<]*</(?:\w+:)?f>)\s*"
    rb"(?:<(?:\w+:)?v\s*/>|<(?:\w+:)?v>\s*</(?:\w+:)?v>)?\s*</(?:\w+:)?c>")
_CELL_END = re.compile(rb"</(?:\w+:)?c>")


def _formulas_without_value(ws) -> List[str]:
    """The cells that hold a formula and no result (a file written by a program, never opened in a
    spreadsheet). Read with `data_only`, they look empty; the sheet's XML says otherwise."""
    out: List[str] = []
    src = ws._get_source()
    try:
        buf = b""
        while True:
            block = src.read(1 << 20)
            buf += block
            cut = len(buf)
            if block:
                last = None
                for last in _CELL_END.finditer(buf, max(0, len(buf) - 65536)):
                    pass
                cut = last.end() if last else 0
            for m in _NO_SAVED_VALUE.finditer(buf, 0, cut):
                attrs = m.group(1)
                if b't="str"' in attrs:          # a formula whose result is an empty text
                    continue
                ref = re.search(rb'\br="([A-Z]+\d+)"', attrs)
                out.append(ref.group(1).decode() if ref else "?")
            buf = buf[cut:]
            if not block:
                return out
    finally:
        src.close()


def _sheet_comments(wb, ws) -> List[Tuple[str, str, str]]:
    """(cell, author, text) of the sheet's cell comments. openpyxl's read-only mode, which reads
    the cells, leaves them out, so their part is found through the sheet's relationships."""
    import posixpath
    from openpyxl.comments.comment_sheet import CommentSheet
    from openpyxl.xml.functions import fromstring
    path = getattr(ws, "_worksheet_path", "")
    folder, name = posixpath.split(path)
    rels = posixpath.join(folder, "_rels", name + ".rels")
    if not path or rels not in wb._archive.namelist():
        return []
    out = []
    for rel in fromstring(wb._archive.read(rels)):
        if not str(rel.get("Type")).endswith("/comments"):
            continue
        target = rel.get("Target") or ""
        target = target.lstrip("/") if target.startswith("/") else \
            posixpath.normpath(posixpath.join(folder, target))
        for ref, c in CommentSheet.from_tree(fromstring(wb._archive.read(target))).comments:
            text, author = str(c.text or ""), str(c.author or "")
            if author.startswith("tc="):           # a threaded comment's old-style copy: its
                author = ""                        # author is an id, and Excel puts a notice first
                text = text.split("Comment:", 1)[-1]
            text = " ".join(text.split())
            if text:
                out.append((ref, author, text))
    return out


def _fill_merged(g: SheetGrid, max_cells: int = 2000) -> None:
    """Copy each merged range's top-left value across the range (bounded per range)."""
    for r0, c0, r1, c1 in g.merged:
        top = g.rows.get(r0, {}).get(c0)
        if top is None or (r1 - r0 + 1) * (c1 - c0 + 1) > max_cells:
            continue
        for r in range(r0, r1 + 1):
            row = g.rows.setdefault(r, {})
            for c in range(c0, c1 + 1):
                if (r, c) != (r0, c0) and c not in row:
                    row[c] = Cell(top.value, top.fmt)
            g.max_row = max(g.max_row, r)
        g.max_col = max(g.max_col, c1)


def read_workbook(data: bytes) -> Workbook:
    """Every sheet of the workbook as a `SheetGrid`, in workbook order. A sheet that fails records
    `error` and the rest are still read. Raises only when the workbook itself cannot be opened."""
    import openpyxl
    wb, repairs = open_workbook(data)
    rmax, cmax = max_rows(), max_cols()
    sheets: List[SheetGrid] = []
    try:
        for ws in wb.worksheets:
            try:
                sheets.append(_read_sheet(wb, ws, rmax, cmax))
            except Exception as e:                 # noqa: BLE001 — one bad tab never sinks the file
                sheets.append(SheetGrid(title=str(getattr(ws, "title", "?")),
                                        state=str(getattr(ws, "sheet_state", "visible")),
                                        error=f"{type(e).__name__}: {str(e)[:200]}"))
        for cs in getattr(wb, "chartsheets", []) or []:
            sheets.append(SheetGrid(title=str(cs.title), state=str(getattr(cs, "sheet_state",
                                                                             "visible")),
                                    kind="chartsheet"))
    finally:
        try:
            wb.close()
        except Exception:                          # noqa: BLE001
            pass
    return Workbook(sheets=sheets, repairs=repairs,
                    parser_version=_versioned(getattr(openpyxl, "__version__", "?")))


# ── values as text ──────────────────────────────────────────────────────────────────────────

def cell_value(c: Cell) -> Any:
    """The cell's VALUE as a table stores it: a percentage-formatted 0.125 is 12.5 (unit "%" on
    the column) and a cell shown in thousands is stored in thousands (`format_scale`) — the
    number the reader sees — and dates are ISO strings."""
    v = c.value
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)) and is_percent_format(c.fmt):
        x = v * 100.0
        return round(x, 10)
    if isinstance(v, (int, float)):
        # a databook headed "USD'000" keeps full dollars in its cells and shows them in thousands:
        # under that heading the stored 6,181,285 reads a thousand times too large
        k = scale_of(c.fmt, v < 0)
        if k != 1:
            return round(v / k, 10)
    if isinstance(v, _dt.datetime):
        return v.date().isoformat() if v.time() == _dt.time(0, 0) else v.isoformat(sep=" ")
    if isinstance(v, (_dt.date, _dt.time)):
        return v.isoformat()
    if isinstance(v, _dt.timedelta):
        return str(v)
    return v


def cell_text(c: Cell) -> str:
    """How the cell READS: numbers rounded to what a person sees (a formula's 41207.123456789 is
    "41207.12"), percentages with their sign, currency with its symbol."""
    v = cell_value(c)
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, int):
        s = str(v)
    elif isinstance(v, float):
        if v != v or v in (float("inf"), float("-inf")):
            return ""
        if v.is_integer() and abs(v) < 1e15:
            s = str(int(v))
        elif abs(v) >= 1:
            s = f"{v:.2f}".rstrip("0").rstrip(".")
        else:
            s = f"{v:.4g}"
    else:
        return str(v).replace("\r\n", "\n").replace("\r", "\n")
    unit = format_unit(c.fmt)
    if unit == "%":
        return f"{s}%"
    if unit in ("$", "£", "€", "¥"):
        return f"-{unit}{s[1:]}" if s.startswith("-") else f"{unit}{s}"
    return s


# ── the workbook as an ExtractedDoc: tables as tables, text as one summary per region ─────────

def region_text_chars() -> int:
    """Characters of TEXT one table region gets (header line, the first rows, its totals). About
    one chunk: the table itself lives in SQL, so its text only has to make the region FINDABLE."""
    try:
        return max(200, int(os.getenv("CG_XLSX_REGION_CHARS", "1000")))
    except ValueError:
        return 1000


def workbook_text_chars() -> int:
    """A ceiling on the whole workbook's text; the per-region allowance shrinks to fit under it."""
    try:
        return max(20_000, int(os.getenv("CG_XLSX_TEXT_MAX_CHARS", "400000")))
    except ValueError:
        return 400_000


LOOSE_TEXT_CHARS = 1200      # a sheet's text outside every table (titles, notes, key/value cells)
MAX_TOTAL_LINES = 6          # total rows always shown in a region's text, after the first rows
SHEET_INVENTORY = "sheets"   # marks the inventory entry handed to tabular.model.build_payload


def _merge_followers(g: SheetGrid, max_cells: int = 2000) -> set:
    """(row, col) of every cell a merged range spans other than its top-left one. The merge fill
    copies the title into each of them; a merged title is written once in the sheet's text, but
    two real cells that happen to hold the same words stay two."""
    out = set()
    for r0, c0, r1, c1 in g.merged:
        if (r1 - r0 + 1) * (c1 - c0 + 1) > max_cells:
            continue
        for r in range(r0, r1 + 1):
            for c in range(c0, c1 + 1):
                if (r, c) != (r0, c0):
                    out.add((r, c))
    return out


def _split_ref(ref: str) -> Tuple[int, int]:
    """(column, row) of "B7"."""
    from openpyxl.utils.cell import column_index_from_string, coordinate_from_string
    try:
        col, row = coordinate_from_string(str(ref))
        return column_index_from_string(col), int(row)
    except ValueError:
        return 0, 0


def _versioned(version: str) -> str:
    from .office import versioned
    return versioned(version)


def extract(data: bytes, filename: str):
    """The xlsx/xlsm extractor (registered as `extract_xlsx` in office.py)."""
    wb = read_workbook(data)
    return render(wb, parser="openpyxl")


def render(wb: Workbook, parser: str, extra_meta: Optional[Dict[str, Any]] = None):
    """A `Workbook` of `SheetGrid`s -> the ExtractedDoc every workbook reader returns (tables as
    tables, one text region per table, the sheet inventory). cg33: shared by the xlsx reader and
    the legacy .xls / binary .xlsb readers (canongraph/extract/legacy.py, xlsb.py), so an old
    workbook gets exactly the same table treatment as a new one."""
    from openpyxl.utils.cell import column_index_from_string, range_boundaries
    from .base import ExtractedDoc, Section, normalize_text

    parts: List[str] = []
    length = 0

    def add(s: str) -> Tuple[int, int]:
        nonlocal length
        a = length
        parts.append(s)
        length += len(s)
        return a, length

    # 1. detect every sheet's tables first: the per-region text allowance depends on how many
    plans = []
    n_regions = 0
    for g in wb.sheets:
        settled = _settle_scales(g)
        tabs = []
        if g.rows:
            try:
                tabs = _detect(g)
            except Exception as e:                 # noqa: BLE001 — the sheet stays text
                g.error = g.error or f"table detection failed: {type(e).__name__}: {str(e)[:160]}"
                tabs = []
        plans.append((g, tabs, _scale_note(settled)))
        n_regions += len(tabs)
    per_region = max(200, min(region_text_chars(),
                              workbook_text_chars() // max(1, n_regions + len(wb.sheets))))

    sections: List[Section] = []
    tables: List[Dict[str, Any]] = []
    inventory: List[Dict[str, Any]] = []
    rows_out_of_text = 0
    for g, tabs, scale_note in plans:
        title = normalize_text(g.title)
        start = length
        note = "" if g.state == "visible" else f" ({'very ' if g.state == 'veryHidden' else ''}hidden sheet)"
        add(f"{title}{note}\n")
        if g.error:
            add(f"[this sheet could not be fully read: {g.error}]\n")
        if scale_note:
            add(scale_note)
        # loose text: cells outside every table region (titles, notes, key/value lines)
        covered: Dict[int, Tuple[int, int]] = {}
        for t in tabs:
            c0, r0, c1, r1 = range_boundaries(t["range"])
            for r in range(r0, r1 + 1):
                lo, hi = covered.get(r, (c0, c1))
                covered[r] = (min(lo, c0), max(hi, c1))
        loose_budget = LOOSE_TEXT_CHARS
        loose_cut = 0
        followers = _merge_followers(g)
        for r in sorted(g.rows):
            lo_hi = covered.get(r)
            vals = [cell_text(cell) for c, cell in sorted(g.rows[r].items())
                    if not (lo_hi and lo_hi[0] <= c <= lo_hi[1]) and (r, c) not in followers]
            vals = [normalize_text(v) for v in vals if v and v.strip()]
            if not vals:
                continue
            line = " | ".join(vals) + "\n"
            if len(line) > loose_budget:
                loose_cut += 1
                continue
            add(line)
            loose_budget -= len(line)
        if loose_cut:
            add(f"[{loose_cut} more line{'s' * (loose_cut != 1)} of text on this sheet are not "
                f"shown here]\n")
        for ref, author, said in g.comments:
            col, row = _split_ref(ref)
            cell = g.rows.get(row, {}).get(col)
            beside = f" ({' '.join(cell_text(cell).split())[:60]})" if cell is not None else ""
            add(f"[comment{f' by {author}' if author else ''}] {ref}{beside}: "
                f"{normalize_text(said)}\n")
        if g.unvalued:
            n = len(g.unvalued)
            more = f" and {n - 8} more" if n > 8 else ""
            add(f"[{n} formula cell{'s' * (n != 1)} on this sheet {'were' if n != 1 else 'was'} saved "
                f"without a value ({', '.join(g.unvalued[:8])}{more}), so "
                f"{'they are' if n != 1 else 'it is'} not read — open the file in Excel, save it and "
                f"import it again]\n")
        if g.comments_unread:
            add("[the comments on this sheet could not be read]\n")
        sections.append(Section(start=start, end=length, heading=title, level=1))
        # one region per table: a heading line, the header, the first rows, the totals
        for k, t in enumerate(tabs, start=1):
            rstart = length
            nrows, ncols = len(t["rows"]), len(t["header"])
            cap = f"{t['caption']} — " if t.get("caption") else ""
            add(f"Table {k} on sheet {title}{note}: {cap}{t['range']} — {nrows} row"
                f"{'s' * (nrows != 1)} × {ncols} column{'s' * (ncols != 1)}\n")
            add(" | ".join(normalize_text(h) for h in t["header"]) + "\n")
            budget = per_region - (length - rstart)
            cols = t["src_cols"]
            kinds = t.get("row_kinds") or [None] * nrows
            shown = set()
            spans_out = [[None] * ncols for _ in range(nrows)]

            def write_row(i: int) -> None:
                r = t["src_rows"][i]
                first = True
                for j, letter in enumerate(cols):
                    if j in (t.get("derived") or []) or not letter:
                        continue
                    cell = g.rows.get(r, {}).get(column_index_from_string(letter))
                    if cell is None:
                        continue
                    s = normalize_text(cell_text(cell))
                    if not s:
                        continue
                    if not first:
                        add(" | ")
                    spans_out[i][j] = list(add(s))
                    first = False
                if not first:
                    add("\n")
                shown.add(i)

            def row_len(i: int) -> int:
                return sum(len(cell_text(c)) + 3 for c in g.rows.get(t["src_rows"][i], {}).values())

            for i in range(nrows):
                if kinds[i] == "total":
                    continue
                if row_len(i) > budget:
                    break
                budget -= row_len(i)
                write_row(i)
            totals = [i for i in range(nrows) if kinds[i] == "total" and i not in shown]
            for i in totals[:MAX_TOTAL_LINES]:
                if row_len(i) > max(budget, 400):
                    continue
                budget -= row_len(i)
                write_row(i)
            missing = nrows - len(shown)
            if missing:
                rows_out_of_text += missing
                add(f"[{missing} more row{'s' * (missing != 1)} of this table are not shown in "
                    f"the text — read, filter or sum the whole table with the `tables` tool]\n")
            t["spans"] = spans_out
            t["text_span"] = [rstart, length]
            t["hidden"] = g.state != "visible"
            sections.append(Section(start=rstart, end=length,
                                    heading=(f"{t['range']} · {normalize_text(str(t['caption']))[:60]}"
                                             if t.get("caption") else t["range"]), level=2))
            tables.append(t)
        inventory.append({"name": title, "state": g.state, "kind": g.kind,
                          "rows": len(g.rows), "max_row": g.max_row, "max_col": g.max_col,
                          "tables": len(tabs),
                          **({"error": g.error} if g.error else {}),
                          **({"clipped_rows": g.clipped_rows} if g.clipped_rows else {}),
                          **({"clipped_cols": g.clipped_cols} if g.clipped_cols else {}),
                          **({"error_cells": g.error_cells} if g.error_cells else {})})
    text = "".join(parts)
    hidden = sum(1 for g in wb.sheets if g.state != "visible")
    errs = sum(1 for g in wb.sheets if g.error)
    meta: Dict[str, Any] = {"sheets": len(wb.sheets), "assets": 0, "assets_read": 0}
    meta.update(extra_meta or {})
    if tables:
        meta["tables_found"] = len(tables)
        meta["table_rows"] = sum(len(t["rows"]) for t in tables)
    if hidden:
        meta["hidden_sheets"] = hidden
    if errs:
        meta["sheet_errors"] = errs
    if wb.repairs:
        meta["repairs"] = list(wb.repairs)
    unread = [f"the comments on sheet {normalize_text(g.title)} could not be read"
              for g in wb.sheets if g.comments_unread]
    formulas = sum(len(g.unvalued) for g in wb.sheets)
    if formulas:
        meta["formulas_without_value"] = formulas
        unread.append(f"{formulas} formula cell{'s' * (formulas != 1)} saved without a value "
                      f"{'are' if formulas != 1 else 'is'} not read — open the file in Excel, save it "
                      f"and import it again")
    if unread:
        meta["warnings"] = unread[:10]
    scaled = sum(1 for g in wb.sheets for row in g.rows.values() for c in row.values()
                 if "," in c.fmt and isinstance(c.value, (int, float)) and not isinstance(c.value, bool)
                 and scale_of(c.fmt, c.value < 0) != 1)
    if scaled:
        meta["cells_shown_scaled"] = scaled
    if rows_out_of_text:
        meta["rows_in_tables_only"] = rows_out_of_text
    return ExtractedDoc(text=text, sections=[s for s in sections if s.start < len(text)],
                        parser=parser, parser_version=wb.parser_version, meta=meta,
                        tables=tables,
                        inventory={"inventory": SHEET_INVENTORY, "sheets": inventory,
                                   "repairs": list(wb.repairs)})
