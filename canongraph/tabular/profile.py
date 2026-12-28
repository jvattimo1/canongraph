"""Table profile + header signature (Graph Build 2.0, B1). Pure and deterministic.

A PROFILE is the small, JSON-able description of one table that everything after extraction reads
instead of the table itself: up to six header rows as written, the first ten body rows, the shape,
a kind per column, which columns are PERIOD columns (a pivot / cube / bookings matrix labels its
columns with months, quarters or years), and whether the "header" is really the first row of data
(a headerless CSV, a numbers-over-numbers block).

It is built from either shape a table has in this codebase: a RawTable straight from an extractor
(`header`, `rows`, ...) or a stored `table_extracted` payload table (`columns`, typed `rows`). The
header SIGNATURE (`header_signature`) is a hash of the sheet name, the header labels and the column
count with every run of period labels collapsed to one token — so the same sheet exported for a new
month, or a v2 of a workbook, keeps its signature and reuses its mapping (tabular/mapspec.py; the
model mapper of B2 caches one mapping per signature).

The measured bug this fixes: on a cube sheet (five stacked header rows, a label column, 290 month
columns) the dataset's `columns` property was filled with period-label rows ("2023 Q4 2 202302,
22Q4") because every column label was taken as a column NAME. A column is now either a LABEL
(its heading names something) or a PERIOD column (its heading is a period), and only labels are
ever column names.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

MAX_HEADER_ROWS = 6
BODY_SAMPLE = 10
CELL_CHARS = 80
PROMPT_COLS = 40              # header cells per header row kept in a profile (head + tail)
SAMPLE_ROWS = 500             # body rows read for column kinds / entity checks
PERIOD_KINDS = ("day", "month", "quarter", "half", "year")
MIN_PERIOD_COLUMNS = 3        # a run of fewer period labels is not a time axis

_PLACEHOLDER = re.compile(r"^(col\d+|column [a-z]{1,3})$", re.IGNORECASE)
_YYYYMM = re.compile(r"^((?:19|20)\d{2})(0[1-9]|1[0-2])$")
_YYQ = re.compile(r"^(\d{2})\s*q\s*([1-4])$", re.IGNORECASE)
_QYY = re.compile(r"^([1-4])\s*q\s*(\d{2})$", re.IGNORECASE)


def _cell_text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return " ".join(str(v).split())


def is_placeholder(label: Any) -> bool:
    """A label the extractor invented for a blank heading ("Column G", "col3")."""
    return bool(_PLACEHOLDER.match(_cell_text(label)))


def period_of(label: Any) -> Optional[str]:
    """The canonical period a header cell names, or None. Only calendar-shaped periods count
    (day / month / quarter / half / year): "LTM", "Total" and "Actual" are not time axes."""
    s = _cell_text(label)
    if not s or len(s) > 40:
        return None
    m = _YYYYMM.match(s)
    if m:                                   # 201504: a YYYYMM period code
        s = f"{m.group(1)}-{m.group(2)}"
    else:
        m = _YYQ.match(s)                   # 15Q1
        if m:
            s = f"Q{m.group(2)} 20{m.group(1)}"
        else:
            m = _QYY.match(s)
            if m:
                s = f"Q{m.group(1)} 20{m.group(2)}"
    if not re.search(r"\d", s):
        return None
    if re.fullmatch(r"\d{1,3}", s):
        return None                         # a count, not a period
    from ..observations.periods import normalise_period
    p = normalise_period(s)
    if p.resolved and p.kind in PERIOD_KINDS:
        return p.period
    return None


_MONTHS = {m: i + 1 for i, m in enumerate(
    "jan feb mar apr may jun jul aug sep oct nov dec".split())}
_MONTH_NAME = re.compile(r"^(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?$", re.IGNORECASE)
_YEAR_CELL = re.compile(r"^(?:19|20)\d{2}$")


def month_name_period(hcells: Sequence[Sequence[str]], j: int) -> Optional[str]:
    """The period of column j when its lowest heading cell is a MONTH NAME ("Oct") and a year sits
    in a heading row to its left or above it: "Oct" under a "2024" that starts the band is 2024-10.
    The year is the nearest one at or left of the column in any heading row (a year written once
    over the first month of its run). None when the table states no year (B2b)."""
    low = next((r[j] for r in reversed(hcells) if j < len(r) and r[j]), "")
    m = _MONTH_NAME.match(low.strip())
    if not m:
        return None
    best = None
    for r in hcells:
        for c in range(min(j, len(r) - 1), -1, -1):
            if _YEAR_CELL.match(r[c].strip()):
                if best is None or c > best[0]:
                    best = (c, r[c].strip())
                break
    return f"{best[1]}-{_MONTHS[m.group(1).lower()]:02d}" if best else None


_TIME_CUE = re.compile(r"\b(month|months|mth|period|periods|fy\d*|fiscal|year|date)\b", re.IGNORECASE)


def longest_month_run(items: Sequence[Tuple[int, int]]) -> List[Tuple[int, int]]:
    """The longest run of (column, month number 1..12) pairs on side-by-side columns where each
    number is the previous month plus one (12 wraps to 1). The ONE copy of this logic: the table
    finder and the profile both use it (B2b)."""
    best: List[Tuple[int, int]] = []
    run: List[Tuple[int, int]] = []
    for c, n in items:
        if run and c == run[-1][0] + 1 and n == run[-1][1] % 12 + 1:
            run.append((c, n))
        else:
            run = [(c, n)]
        if len(run) > len(best):
            best = list(run)
    return best


def is_month_axis(run: Sequence[Tuple[int, int]], cue_text: str = "") -> bool:
    """Whether a run of month numbers is a time axis rather than a 1..5 rating scale or a count:
    at least 3 numbers (two only for a pivot that starts a fiscal year), and a time-axis cue — the run wraps 12 -> 1, runs a full year, reaches
    December (a fiscal year's tail), or the heading says month / period / year / FY (B2b)."""
    nums = [n for _c, n in run]
    if len(run) == 2:
        # a year IN PROGRESS: a pivot ("Row Labels" / "Column Labels") whose two month columns
        # start a fiscal year (April, July, October) — the only two-number case with a cue
        return nums[0] in (4, 7, 10) and bool(re.search(r"row labels|column labels", cue_text or "", re.I))
    if len(run) < 3:
        return False
    wrap = any(a == 12 and b == 1 for a, b in zip(nums, nums[1:]))
    return wrap or len(run) >= 12 or nums[-1] == 12 or bool(_TIME_CUE.search(cue_text or ""))


def month_number_columns(hcells: Sequence[Sequence[str]], kinds: Sequence[str]) -> List[int]:
    """Columns headed by MONTH NUMBERS (1..12) in a cyclic run over number columns: a pivot's
    "4 5 6 ... 12 1 2 3" fiscal-year axis. The year is not in the heading, so they are not
    periods (no canonical period exists), but they ARE a time axis the mapper must be told of."""
    if not hcells:
        return []
    low = [next((r[j] for r in reversed(hcells) if j < len(r) and r[j]), "") for j in range(len(hcells[0]))]
    items = [(j, int(x)) for j, x in enumerate(low)
             if re.fullmatch(r"\d{1,2}", x.strip() or "x") and 1 <= int(x) <= 12
             and kinds[j] in ("N", ".", "M")]
    best = longest_month_run(items)
    cue = " ".join(c for r in hcells for c in r)
    return [j for j, _n in best] if is_month_axis(best, cue) else []


def _norm(s: Any) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w%$£€#&/ ]+", " ", _cell_text(s).casefold())).strip()


# ── column kinds ─────────────────────────────────────────────────────────────────────────────

def _col_kind(values: Sequence[Any]) -> str:
    """T text, N number, D date, '.' empty, M mixed — over the non-empty sampled cells."""
    from .model import parse_cell
    kinds: Dict[str, int] = {}
    for v in values:
        _val, k, _u = parse_cell(v)
        if k == "empty":
            continue
        k = "N" if k in ("int", "real") else "D" if k == "date" else "T"
        kinds[k] = kinds.get(k, 0) + 1
    if not kinds:
        return "."
    top, n = max(kinds.items(), key=lambda x: x[1])
    return top if n >= 0.8 * sum(kinds.values()) else "M"


def _period_like_int(h: str) -> bool:
    return bool(re.fullmatch(r"\d{1,2}|(19|20)\d{2}|(19|20)\d{2}(0[1-9]|1[0-2])", h.strip()))


_LIST_MARK = re.compile(r"^[\(\[]?(\d{1,3}|[a-z]|[ivx]{1,4})[\.\)\]]+$", re.IGNORECASE)


def _is_prose(label: str) -> bool:
    return len(label.split()) >= 9 or len(label) > 90


_GENERIC_HEAD_WORDS = frozenset("""
name names id ids no number code type kind category status stage date dates time period year
month quarter amount amt value values total count qty quantity price cost revenue sales arr mrr
currency region country city state address phone email url title role description notes note
comment comments owner account customer client company vendor supplier segment product service
industry sector team department division unit units rate score rank source target flag
""".split())
_CORP_SUFFIX = re.compile(r"\b(inc|ltd|llc|plc|gmbh|corp|co|ag|sa|bv|limited|group|holdings)\b\.?\s*$",
                          re.IGNORECASE)


def _header_vocab(h: str) -> bool:
    """Does the cell read as a column NAME — a heading the lexicon knows, or made of the plain
    words headings are made of (name, type, date, amount, owner ...)?"""
    from . import mapper as M
    n = M.norm_header(h)
    if not n:
        return False
    if M._lookup(n, M.ENTITY_HEADERS) is not None or M._lookup(n, M.ROW_TYPES) is not None:
        return True
    if n in M._TIME_FIRST or n in M._INDEX_HEADERS or n in M._NAME_HEADERS or n in M._STAGE_HEADERS:
        return True
    return any(w in _GENERIC_HEAD_WORDS for w in n.split())


def _shape(s: str) -> str:
    """Token count and capitalisation of a text cell: "Jane Roe" -> "CC", "Berlin" -> "C"."""
    out = []
    for w in s.split()[:4]:
        out.append("d" if any(ch.isdigit() for ch in w) else "U" if len(w) > 1 and w.isupper()
                   else "C" if w[:1].isupper() else "l")
    return "".join(out) + ("+" if len(s.split()) > 4 else "")


def _text_mirror(cells: Sequence[Tuple[int, str]], body: Sequence[Sequence[Any]]) -> int:
    """How many TEXT cells of a candidate heading row are values of the column beneath: the same
    word again further down ("Berlin" over a column that repeats Berlin), a company name, or the
    same shape as most cells below ("Jane Roe" over two-word names) — and not a word headings are
    made of. A real heading ("Owner" over "Jane Roe") differs from its column in at least one of
    these; a first row of data matches on all of them."""
    from .model import parse_cell
    n = 0
    for i, h in cells:
        _v, k, _u = parse_cell(h)
        if k in ("int", "real", "date") or _header_vocab(h) or period_of(h):
            continue
        col = [_cell_text(r[i]) for r in body if i < len(r) and _cell_text(r[i])]
        if len(col) < 2 or _col_kind(col) != "T":
            continue
        low = h.casefold()
        if any(low == v.casefold() for v in col):
            n += 1
        elif _CORP_SUFFIX.search(h):
            n += 1
        else:
            shapes = [_shape(v) for v in col]
            if shapes.count(_shape(h)) >= 0.6 * len(shapes):
                n += 1
    return n


def header_looks_like_data(header: Sequence[Any], body: Sequence[Sequence[Any]],
                           stacked: bool = False) -> Optional[str]:
    """Why the header row is really a data row, or None. The row is data when some of its cells
    parse as a NUMBER or a full DATE that is not a period label and sit over a column of the same
    kind — "Acme Corp, Jane Roe, 2024-01-05, 1200" over rows of the same shape. A heading that is
    a year or a quarter ("2024") over numbers is a real heading, as is a run of period labels.
    `stacked`: the row is one of several heading rows, where a row of month numbers (1..12) or
    years over numbers is the time axis, not data."""
    from .model import parse_cell
    cells = [(i, _cell_text(h)) for i, h in enumerate(header) if _cell_text(h)]
    body = [r for r in body[:BODY_SAMPLE * 3] if any(_cell_text(v) for v in r)]
    if len(cells) < 2 or len(body) < 2:
        return None
    n_periods = sum(1 for _i, h in cells if period_of(h))
    if n_periods >= MIN_PERIOD_COLUMNS:
        return None
    # a sentence or a list marker is never a column name: a notes block ("1.) | text ...")
    prose = sum(1 for _i, h in cells if _is_prose(h) or _LIST_MARK.match(h))
    if prose >= 1 and prose >= 0.25 * len(cells):
        return f"{prose} header cell(s) are sentences or list markers, not column names"
    mirror = 0
    for i, h in cells:
        _v, k, _u = parse_cell(h)
        if k not in ("int", "real", "date"):
            continue
        per = period_of(h)
        if per and k != "date" and not (stacked and _period_like_int(h)):
            continue                        # a bare year / "Q1 2024" heading
        if stacked and k != "date" and _period_like_int(h):
            # a month number / year in a stack of period rows — unless it sits over a column of
            # TEXT: a period heading labels numbers, so this is a cell of a data row
            if _col_kind([r[i] for r in body if i < len(r)]) == "T":
                mirror += 1
            continue
        want = "D" if k == "date" else "N"
        col = [r[i] for r in body if i < len(r)]
        if _col_kind(col) == want:
            mirror += 1
    if mirror >= 1 and mirror >= 0.25 * len(cells):
        return f"{mirror} header cell(s) are values of the same kind as the column beneath"
    # all-text rows: every cell of a headerless file is a name, a place, a person. The row is data
    # when (nearly) all its cells repeat their column's values or shape and none is a heading word.
    text_cells = [(i, h) for i, h in cells if parse_cell(h)[1] not in ("int", "real", "date")]
    if len(text_cells) >= 2 and not any(_header_vocab(h) for _i, h in text_cells):
        tm = _text_mirror(text_cells, body)
        if tm >= 2 and tm >= 0.8 * len(text_cells):
            return f"{tm} header cell(s) look like values of the column beneath (names, not headings)"
    return None


# ── the profile ──────────────────────────────────────────────────────────────────────────────

def _labels(t: Dict[str, Any]) -> List[str]:
    if t.get("header"):
        return [str(h) for h in t["header"]]
    return [str(c.get("label") or c.get("name") or "") for c in t.get("columns") or []]


def _trim_row(cells: Sequence[str]) -> List[str]:
    cells = [c[:CELL_CHARS] for c in cells]
    if len(cells) <= PROMPT_COLS:
        return list(cells)
    return list(cells[:PROMPT_COLS - 8]) + ["…"] + list(cells[-7:])


def profile_table(t: Dict[str, Any]) -> Dict[str, Any]:
    """The profile of one table (a RawTable or a `table_extracted` payload table)."""
    header = _labels(t)
    width = len(header)
    rows = [list(r) + [None] * (width - len(r)) for r in (t.get("rows") or [])]
    derived = {int(i) for i in t.get("derived") or []}
    hcells = [list(map(_cell_text, r)) for r in (t.get("header_cells") or [header])][:MAX_HEADER_ROWS]
    hcells = [r + [""] * (width - len(r)) for r in hcells]
    hsrc = list(t.get("header_src_rows") or ([t["header_row"]] if t.get("header_row") else []))
    headerless = bool(t.get("headerless"))
    why = None
    if not headerless:
        # every candidate heading row is checked against the body, not just a lone one: a data
        # row taken as the second row of a stacked heading would otherwise reach the labels
        for k, hr in enumerate(hcells if len(hcells) > 1 else [header]):
            why = header_looks_like_data(hr, rows, stacked=len(hcells) > 1)
            if why:
                headerless = True
                if k:
                    why = f"heading row {k + 1} is a row of data: {why}"
                break
    elif headerless:
        why = "the first row of the file is data (no header row)"
    sample = rows[:SAMPLE_ROWS]
    kinds = [_col_kind([r[j] for r in sample]) for j in range(width)]

    # period columns: the bottom-most heading cell that parses as a period, over a column whose
    # body is numbers (or empty). A single distinct period over everything is the TABLE's period.
    per: List[Optional[Tuple[str, int]]] = [None] * width
    if not headerless:
        for j in range(width):
            if j in derived or kinds[j] not in ("N", ".", "M"):
                continue
            for ri in range(len(hcells) - 1, -1, -1):
                p = period_of(hcells[ri][j])
                if p:
                    per[j] = (p, ri)
                    break
    if not headerless:
        # "Oct", "Nov" ... under a year that is written once over the first month of its run
        for j in range(width):
            if j not in derived and kinds[j] in ("N", ".", "M"):
                mp = month_name_period(hcells, j)
                if mp:
                    per[j] = (mp, len(hcells) - 1)
    distinct = {p for p, _ in (x for x in per if x)}
    n_per = sum(1 for x in per if x)
    if n_per < MIN_PERIOD_COLUMNS or len(distinct) < MIN_PERIOD_COLUMNS:
        table_period = next(iter(distinct)) if len(distinct) == 1 else None
        per = [None] * width
        n_per = 0
    else:
        table_period = None
    month_cols = month_number_columns(hcells, kinds) if not headerless and not any(per) else []
    period_cols = [j for j, x in enumerate(per) if x]
    period_row_ix = None
    if period_cols:
        rows_used = [per[j][1] for j in period_cols]
        period_row_ix = max(set(rows_used), key=rows_used.count)

    cols = []
    for j in range(width):
        cols.append({"i": j, "label": header[j][:CELL_CHARS], "kind": kinds[j],
                     "period": per[j][0] if per[j] else None,
                     "derived": j in derived, "placeholder": is_placeholder(header[j])})
    out = {
        "sheet": t.get("sheet"), "page": t.get("page"), "caption": t.get("caption"),
        "range": t.get("range"),
        "shape": {"rows": len(rows) if not t.get("row_count") else int(t["row_count"]), "cols": width},
        "header_rows": [_trim_row(r) for r in hcells],
        "header_src_rows": hsrc,
        "body_start": (t.get("src_rows") or [None])[0],
        "body": [[_cell_text(v)[:CELL_CHARS] for v in _trim_row_vals(r)] for r in rows[:BODY_SAMPLE]],
        "col_kinds": "".join(kinds),
        "cols": cols,
        "headerless": headerless, "headerless_reason": why,
        "periods": ({"first_col": period_cols[0], "last_col": period_cols[-1], "count": n_per,
                     "first": per[period_cols[0]][0], "last": per[period_cols[-1]][0],
                     "header_src_row": (hsrc[period_row_ix] if period_row_ix is not None
                                        and period_row_ix < len(hsrc) else None)}
                    if period_cols else None),
        "month_numbers": ({"first_col": month_cols[0], "last_col": month_cols[-1],
                           "count": len(month_cols), "first": int(hcells[-1][month_cols[0]] or 0) or None,
                           "last": int(hcells[-1][month_cols[-1]] or 0) or None,
                           "header_src_row": hsrc[-1] if hsrc else None} if month_cols else None),
        "table_period": table_period,
        "col_units": list(t.get("col_units") or []),
        "row_kinds": list(t.get("row_kinds") or []),
        "header_labels": header,                    # every label in full (analysis; not for prompts)
        "header_cells": hcells,                     # every heading cell in full (label lookup; not for prompts)
    }
    return out


def _trim_row_vals(r: Sequence[Any]) -> List[Any]:
    r = list(r)
    if len(r) <= PROMPT_COLS:
        return r
    return r[:PROMPT_COLS - 8] + ["…"] + r[-7:]


def mapped_labels(profile: Dict[str, Any], cap: int = 60) -> List[str]:
    """The header labels a dataset may list as its `columns`: real labels only — never a period
    label, a derived column, an invented placeholder, or (headerless) anything at all."""
    if profile.get("headerless"):
        return []
    out: List[str] = []
    seen = set()
    mn = profile.get("month_numbers") or {}
    for c in profile["cols"]:
        lab = " ".join(c["label"].split())
        if not lab or c["period"] or c["derived"] or c["placeholder"] or _is_prose(lab):
            continue
        # a lone number is a stray cell ("1", "1.3"), not a name — unless it is one of a run of
        # month numbers heading a pivot, which are columns of that table
        # (a column really named "Q1" or "FY24" is a column: when it IS a period axis it is
        # already `period`; a four-digit year is kept for the same reason)
        if re.fullmatch(r"[\d.,]+", lab) and not re.fullmatch(r"(19|20)\d\d", lab) \
                and not (
                mn and mn["first_col"] <= c["i"] <= mn["last_col"]):
            continue
        if lab.casefold() in seen:
            continue
        seen.add(lab.casefold())
        out.append(lab)
        if len(out) >= cap:
            break
    return out


def _granularity(period: str) -> str:
    """month / quarter / half / year / day of a canonical period ("2024-01", "FY24-Q1", "FY24")."""
    if "-Q" in period:
        return "quarter"
    if "-H" in period:
        return "half"
    if re.fullmatch(r"\d{4}-\d{2}", period):
        return "month"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", period):
        return "day"
    return "year"


def _unit_tokens(profile: Dict[str, Any]) -> List[str]:
    """The text of the heading rows that only state units ("USD 000s" under a column's name)."""
    from .extract import _is_unit_row
    out: List[str] = []
    for r in profile.get("header_rows") or []:
        if _is_unit_row(list(r)):
            out.extend(_norm(x) for x in r if _norm(x))
    return out


def header_signature(profile: Dict[str, Any]) -> str:
    """hash(sheet name normalised, header labels normalised, column count, unit rows) — with each
    run of period labels collapsed to one `<period:granularity>` token (and the column count
    counting that run once), so a cube exported for another month keeps its signature while a
    monthly layout and a yearly one do not share it.

    Decided on purpose:
      * the CAPTION is not hashed — a retitled export ("Prepared for ...") keeps its mapping;
      * the number of heading rows is not hashed (it follows from the body sample and flips on a
        tiny export);
      * UNIT rows ARE hashed — "USD 000s" vs "EUR millions" change what a number means;
      * one or two period labels are not a time axis (see MIN_PERIOD_COLUMNS) and hash as plain
        labels, so a third period changes the signature. B2 caches one mapping per signature, so
        that costs one extra model call, never a wrong mapping."""
    parts: List[str] = []
    ncols = 0
    in_run = None
    for c in profile["cols"]:
        if c["derived"]:
            continue
        if c["period"]:
            g = _granularity(c["period"])
            if in_run != g:
                parts.append(f"<period:{g}>")
                ncols += 1
            in_run = g
            continue
        in_run = None
        parts.append(_norm(c["label"]))
        ncols += 1
    blob = "\x1f".join([_norm(profile.get("sheet")), *parts, str(ncols),
                        "headerless" if profile.get("headerless") else "",
                        "units:" + "|".join(_unit_tokens(profile))])
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]
