"""RawTable -> the `table_extracted` event payload. Pure and deterministic.

Typing happens HERE, at append time, and the typed values are what the log stores: replay then
never re-parses a cell, so a later improvement to the parser can never silently change the answer
to a question a user already asked (the same rule the chunker follows — boundaries are computed
once and stored).

Payload shape (one event per document VERSION — it carries every table of that version, so a
re-ingest that no longer has a table REMOVES it rather than leaving a stale copy):

    {"doc_id", "document_version_id", "source",
     "tables": [{"table_id", "sql_name", "title", "sheet", "page", "header_row",
                 "columns": [{"name", "label", "type": INTEGER|REAL|DATE|TEXT, "unit"}],
                 "rows":  [[typed value, ...]],
                 "raw":   [[raw value as written, ...]],
                 "src_rows": [int], "src_cols": [str],
                 "spans": [[[char_start, char_end] | None]],
                 "row_count": int, "truncated": bool,
                 # CG 3.0 (all optional — older events lack them and still replay):
                 "range": "A3:M52", "caption": str | None, "header_rows": int,
                 "row_kinds": [None | "total" | "section"], "derived": [column index],
                 "text_span": [char_start, char_end], "hidden": bool,
                 # Graph 2.0 B1 (optional): the heading rows as written, their source row numbers,
                 # and "headerless" when the first row of the source is data
                 "header_cells": [[str]], "header_src_rows": [int], "headerless": bool}],
     "sheets": [{"name", "state", "kind", "rows", "max_row", "max_col", "tables",
                 "error"?, "clipped_rows"?, "clipped_cols"?, "error_cells"?}],   # CG 3.0
     "repairs": [str]}                                                            # CG 3.0

`raw` and `spans` are SPARSE since CG 3.0: a row whose raw values equal its typed values is stored
as null in `raw`, and a row with no cell in the document text is null in `spans` — a 2,000-row
cube used to carry every value twice and a list of nulls per row.
"""
from __future__ import annotations

import hashlib
import os
import re
import unicodedata
from typing import Any, Dict, List, Optional, Sequence, Tuple

EVENT_KIND = "table_extracted"

# SQL words that would need quoting as a bare column name. Suffixed with `_` instead, so the SQL a
# person (or a model) writes against the table works without remembering to quote.
_SQL_WORDS = frozenset("""
abort action add after all alter analyze and as asc attach autoincrement before begin between by
cascade case cast check collate column commit conflict constraint create cross current current_date
current_time current_timestamp database default deferrable deferred delete desc detach distinct do
drop each else end escape except exclusive exists explain fail filter following for foreign from
full glob group groups having if ignore immediate in index indexed initially inner insert instead
intersect into is isnull join key last left like limit match natural no not nothing notnull null
of offset on or order others outer over partition plan pragma preceding primary query raise range
recursive references regexp reindex release rename replace restrict right rollback row rows
savepoint select set table temp temporary then ties to transaction trigger unbounded union unique
update using vacuum values view virtual when where window with without
""".split())

_CURRENCY = "$€£¥"
_NUM_RE = re.compile(
    r"^(?P<neg>[-−–])?\s*(?P<cur>[$€£¥])?\s*(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)"
    r"\s*(?P<mult>k|m|mm|b|bn)?\s*(?P<pct>%)?$", re.IGNORECASE)
# a reference mark after a number: "6,136(1)", "(300)*"
_FOOTNOTE_RE = re.compile(r"^(?P<cell>.*\d[%)]?)\s*(?:\(\d{1,2}\)|\*{1,2}|†|‡)$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}(?:-\d{2})?(?:[ T]\d{2}:\d{2}(?::\d{2})?)?$")
_NULLISH = frozenset({"", "-", "—", "–", "n/a", "na", "null", "none", "nan", "#n/a",
                      # spreadsheet error values: not a number anyone wrote (CG 3.0)
                      "#ref!", "#div/0!", "#value!", "#name?", "#num!", "#null!", "#spill!",
                      "#calc!", "#getting_data"})
_MULT = {"k": 1e3, "m": 1e6, "mm": 1e6, "b": 1e9, "bn": 1e9}


def max_cells() -> int:
    """Cells per document version kept as SQL tables. CG 3.0 raised the default from 50,000: a
    real ARR cube is ~1M cells, and a TRUNCATED table answers "total ARR" with a wrong number (a
    truncated table says so — `truncated` — and every result over it carries that flag)."""
    try:
        return max(1000, int(os.getenv("CG_TABLE_MAX_CELLS", "1000000")))
    except ValueError:
        return 1000000


def slug(text: Any, fallback: str = "col") -> str:
    s = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9]+", "_", s.casefold()).strip("_")
    if not s:
        return fallback
    if s[0].isdigit():
        s = f"c_{s}"
    return s[:48].rstrip("_")


_EU_TOKEN = re.compile(r"\d[\d.,]*")
_EU_NUMBER = re.compile(r"^\d{1,3}(?:\.\d{3})+(?:,\d+)?$|^\d+,\d+$")   # 1.250,50  12.400  12,5 (never 12.5, 31.12.2024, 2.1.0)


def _eu_to_us(core: str) -> str:
    """"1.250,50" -> "1250.50": the dots of a plain number are thousands marks, its comma the decimal mark.
    Only a cell that is a plain number is re-read; a date (31.12.2024), a version (2.1.0), a reference or
    anything with letters is left exactly as it was."""
    if not _E_CORE.match(core):
        return core
    m = _EU_TOKEN.search(core)
    if not m or not _EU_NUMBER.match(m.group(0)):
        return core
    return core[:m.start()] + m.group(0).replace(".", "").replace(",", ".") + core[m.end():]


# s1a H2: evidence, per COLUMN, for the European way of writing numbers (dot = thousands, comma = decimal)
_E_CORE = re.compile(r"^[\s(\-−–$€£¥]*(?P<n>\d[\d.,]*)\s*(?:k|m|mm|b|bn)?\s*%?\)?$", re.IGNORECASE)
_E_DOT3 = re.compile(r"^\d{1,3}(?:\.\d{3})+$")             # 12.400, 1.250.300
_E_DOT_MANY = re.compile(r"^\d{1,3}(?:\.\d{3}){2,}(?:,\d+)?$")   # 1.250.300: a dot can only be thousands
_E_DOT_COMMA = re.compile(r"^\d{1,3}(?:\.\d{3})+,\d+$")    # 1.250,50
_E_DEC3 = re.compile(r"^\d+\.\d{3}$")
# any of these is US evidence and vetoes the European reading of the whole column
_E_US = (re.compile(r"^\d+\.\d{1,2}$"), re.compile(r"^\d+\.\d{4,}$"),            # 12.5  0.12345
         re.compile(r"^\d{1,3}(?:,\d{3})+(?:\.\d+)?$"),                           # 1,250  1,250.50
         re.compile(r"^0?\.\d"))                                                  # 0.125  .5
_E_CUE = re.compile(r"\bteur\b|\btchf\b|\btusd\b|\bt\s?(?:€|eur)\b|\btsd\b|\bmio\.?\s|\bin\s+t(?:eur|€)\b", re.IGNORECASE)


def european_column(head: Any, raws: Sequence[Any]) -> bool:
    """True only on POSITIVE evidence that a column writes numbers the European way (dot = thousands,
    comma = decimal): (a) a value with a decimal comma after dot groups ("1.250,50"); (b) a value with two or
    more dot groups ("1.250.300"); (c) a TEUR-style unit cue in the heading and a dot-three value ("12.400").
    Dot-three values ALONE are never evidence, however many: "1.234", "2.345", "12.345" is as often a
    statement in millions to three decimals as one in thousands (counted on real projects: the only columns
    that rule flipped were of that ambiguous kind). Any US evidence vetoes it: a comma-grouped value ("1,250", "1,250.50"), a value with
    one, two or four-plus decimals ("12.5"), a leading "0." or ".". A lone comma value ("1,2") is not evidence;
    one dot-three value ("12.400") with no cue keeps the reading it always had."""
    dot_comma = many = False
    dot3 = 0
    for raw in raws:
        if not isinstance(raw, str):
            continue
        m = _E_CORE.match(raw.strip())
        if not m:
            continue
        n = m.group("n")
        if any(p.match(n) for p in _E_US):
            return False
        if _E_DOT_COMMA.match(n):
            dot_comma = True
        elif _E_DOT_MANY.match(n):
            many = True
        elif _E_DOT3.match(n):
            dot3 += 1
    if dot_comma or many:
        return True
    if dot3 and _E_CUE.search(str(head or "")):
        return True
    return False


def parse_cell(v: Any, european: bool = False) -> Tuple[Any, str, Optional[str]]:
    """`(typed value, kind, unit)` — kind is int | real | date | text | empty.

    Numbers written the way spreadsheets and reports write them are numbers: "1,250", "$4.2M",
    "(300)" (accounting negative), "12.5%". A currency multiplier (k/M/B) is honoured ONLY with a
    currency sign — "12m" alone may be twelve months. A percentage keeps its written value (12.5,
    unit "%") rather than becoming 0.125: the question "which month had churn above 3" means 3%."""
    if v is None:
        return None, "empty", None
    if isinstance(v, bool):
        return ("TRUE" if v else "FALSE"), "text", None
    if isinstance(v, int):
        return v, "int", None
    if isinstance(v, float):
        return (int(v) if v.is_integer() and abs(v) < 2 ** 53 else v), \
            ("int" if v.is_integer() and abs(v) < 2 ** 53 else "real"), None
    s = str(v).strip()
    if s.casefold() in _NULLISH:
        return None, "empty", None
    if _DATE_RE.match(s):
        return s, "date", None
    note = _FOOTNOTE_RE.match(s)
    if note and _NUM_RE.match(note.group("cell").strip("() ")):
        s = note.group("cell")
    paren = s.startswith("(") and s.endswith(")")
    core = s[1:-1].strip() if paren else s
    m = _NUM_RE.match(_eu_to_us(core) if european else core)
    if not m:
        return s, "text", None
    num = float(m.group("num").replace(",", ""))
    unit = None
    if m.group("mult"):
        if not m.group("cur"):
            return s, "text", None
        num *= _MULT[m.group("mult").casefold()]
    if m.group("cur"):
        unit = m.group("cur")
    if m.group("pct"):
        unit = "%"
    if paren or m.group("neg"):
        num = -num
    if num.is_integer() and "." not in m.group("num") and not m.group("mult") and abs(num) < 2 ** 53:
        return int(num), "int", unit
    return num, "real", unit


_REF_NOT = re.compile(r"[%$€£¥(),\-−–]")               # a percent, a currency, a grouping, a sign or a bracket: a quantity
_REF_LOSS = re.compile(r"^0\d|\.\d*0$")                  # "01", "007", "1.10": a number would lose it
_COUNT_HEAD = re.compile(r"(?i)(?:^|\W)(?:no\.?|nr\.?|number|#)\s*of\b|^\s*anzahl\b|count|qty|quantity|\bfte|headcount")   # a count, never a reference


def _is_reference_column(head: Any, rows: Sequence[Sequence[Any]], i: int, parsed: Sequence[Sequence[Any]]) -> bool:
    """s1a H3: a column whose heading the request-list reader takes as a reference (Ref, No., #, Req ID, ...)
    and in which at least one cell would lose information as a number ("1.10" -> 1.1, "01" -> 1) is text: a
    reference is a name, not a quantity. A column with a percent sign, a currency or thousands grouping in
    any cell stays numeric whatever its heading."""
    if _COUNT_HEAD.search(str(head or "")):
        return False
    loses = False
    for r, p in zip(rows, parsed):
        raw = r[i] if i < len(r) else None
        if not isinstance(raw, str) or p[i][1] not in ("int", "real"):
            continue
        s = raw.strip()
        if not s:
            continue
        if _REF_NOT.search(s):
            return False
        if _REF_LOSS.search(s):
            loses = True
    if not loses:
        return False
    from ..overview import qa                     # the one list of reference headings (the request-list reader's)
    return qa._has([str(head or "")], qa._REF_HEADS)


def infer_columns(header: Sequence[str], rows: Sequence[Sequence[Any]],
                  col_units: Optional[Sequence[Optional[str]]] = None
                  ) -> Tuple[List[Dict[str, Any]], List[List[Any]]]:
    """Column specs and TYPED rows. A column is numeric only when EVERY non-empty cell parses as a
    number (a single stray word keeps it TEXT — silently NULLing a cell a person can see would be a
    wrong answer to "sum this column"); DATE when every non-empty cell is an ISO date."""
    width = len(header)
    parsed = [[parse_cell(r[i] if i < len(r) else None) for i in range(width)] for r in rows]
    for i in range(width):                       # s1a H2: a column, never a cell, is read the European way
        if european_column(header[i], [r[i] if i < len(r) else None for r in rows]):
            for p, r in zip(parsed, rows):
                p[i] = parse_cell(r[i] if i < len(r) else None, european=True)
    names: List[str] = []
    used = {"_row"}
    for h in header:
        n = slug(h)
        if n in _SQL_WORDS:
            n = f"{n}_"
        base, k = n, 2
        while n in used:
            n = f"{base}_{k}"
            k += 1
        used.add(n)
        names.append(n)
    cols: List[Dict[str, Any]] = []
    kinds_by_col = []
    for i in range(width):
        kinds = [p[i][1] for p in parsed if p[i][1] != "empty"]
        units = {p[i][2] for p in parsed if p[i][1] in ("int", "real")}
        if kinds and all(k in ("int", "real") for k in kinds) and not _is_reference_column(header[i], rows, i, parsed):
            ctype = "INTEGER" if all(k == "int" for k in kinds) else "REAL"
        elif kinds and all(k == "date" for k in kinds):
            ctype = "DATE"
        else:
            ctype = "TEXT"
        unit = next(iter(units)) if ctype in ("INTEGER", "REAL") and len(units) == 1 else None
        if ctype in ("INTEGER", "REAL") and unit is None and col_units and i < len(col_units) \
                and col_units[i]:
            unit = col_units[i]           # the cells' number format / a units row (CG 3.0)
        if ctype in ("INTEGER", "REAL") and unit is None:
            # The heading carries the unit when the cells do not ("Churn %", "Revenue ($)").
            h = str(header[i])
            unit = "%" if "%" in h else next((c for c in _CURRENCY if c in h), None)
        cols.append({"name": names[i], "label": str(header[i]), "type": ctype, "unit": unit})
        kinds_by_col.append(ctype)
    typed: List[List[Any]] = []
    for r, p in zip(rows, parsed):
        out = []
        for i in range(width):
            val, kind, _u = p[i]
            raw = r[i] if i < len(r) else None
            if kinds_by_col[i] == "TEXT":
                # "NA" is North America in a region column; nullish spellings only mean "no value"
                # in a NUMERIC or DATE column.
                s_raw = None if raw is None else str(raw).strip()
                out.append(s_raw or None)
            elif kind == "empty":
                out.append(None)
            elif kinds_by_col[i] in ("INTEGER", "REAL"):
                out.append(float(val) if kinds_by_col[i] == "REAL" else int(val))
            else:
                out.append(val)
        typed.append(out)
    return cols, typed


def _digest(*parts: Any) -> str:
    return hashlib.sha256("\x1f".join("" if p is None else str(p) for p in parts).encode()
                          ).hexdigest()


_TITLE_MAX = 60
_DANGLING = {"and", "or", "to", "of", "the", "a", "an", "for", "with", "in", "on", "by", "at",
             "from", "as", "is", "are", "-", "–", "—", "·", "&"}


def caption_title(caption: Any, limit: int = _TITLE_MAX) -> str:
    """A table caption as a title fragment: whitespace collapsed, and — when it is longer than
    `limit` — cut at a WORD, with a dangling bracket or connector ("... Scopes and", "(is dated")
    dropped and an ellipsis added. A hard `[:60]` produced titles that ended mid-word or inside a
    bracket, which read as garbage in a table list and in a citation."""
    text = " ".join(str(caption or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit + 1]
    if not cut[-1].isspace():
        cut = cut[:cut.rfind(" ")] if " " in cut else cut[:limit]
    cut = cut[:limit].rstrip(" ,;:-–—·")
    if cut.count("(") > cut.count(")"):
        cut = cut[:cut.rfind("(")].rstrip(" ,;:-–—·")
    words = cut.split(" ")
    while len(words) > 1 and words[-1].lower() in _DANGLING:
        words.pop()
    cut = " ".join(words).rstrip(" ,;:-–—·")
    return (cut + "…") if cut else text[:limit]


def table_title(source_name: str, t: Dict[str, Any]) -> str:
    stem = os.path.splitext(os.path.basename(source_name or t.get("name") or "table"))[0]
    if t.get("sheet"):
        return f"{stem} › {t['sheet']}"
    if t.get("page"):
        return f"{stem} › p.{t['page']}"
    return stem


def _water_fill(sizes: Sequence[int], budget: int) -> List[int]:
    """Per-table cell allowances summing to at most `budget`: every table that fits in an equal
    share keeps all of it; the others share what is left equally. Deterministic."""
    if sum(sizes) <= budget:
        return list(sizes)
    alloc = [0] * len(sizes)
    left = budget
    todo = sorted(range(len(sizes)), key=lambda i: (sizes[i], i))
    while todo:
        share = left // len(todo)
        i = todo[0]
        if sizes[i] <= share:
            alloc[i] = sizes[i]
            left -= sizes[i]
            todo.pop(0)
            continue
        for j in todo:
            alloc[j] = share
        break
    return alloc


def _sparse_raw(raw_rows: List[List[Any]], typed: List[List[Any]]) -> List[Optional[List[Any]]]:
    return [None if list(r) == list(t) else list(r) for r, t in zip(raw_rows, typed)]


def build_payload(doc_id: str, document_version_id: Optional[str], source: Optional[str],
                  raw_tables: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """The `table_extracted` payload for one document version. Deterministic: the same raw tables
    always produce byte-identical payloads (so the event's idem key is stable across re-drops).

    Ids are derived from (doc_id, sheet, page, index-within-that-sheet/page), NOT from the version,
    so a re-ingested workbook REPLACES its tables rather than accumulating copies of them.

    An entry `{"inventory": "sheets", "sheets": [...], "repairs": [...]}` in `raw_tables` (the
    workbook reader's sheet list, canongraph/extract/workbook.py) is not a table: it becomes the
    payload's `sheets` / `repairs`."""
    inventory: Optional[Dict[str, Any]] = next((t for t in raw_tables or []
                                                if t.get("inventory")), None)
    raws = [t for t in raw_tables or [] if not t.get("inventory")]
    # The cell budget is shared FAIRLY (CG 3.0): every table that fits in an equal share is kept
    # whole and the rest split what is left — so one 300-column cube is truncated (and says so)
    # instead of starving every table after it, which the old first-come budget did silently.
    sizes = [len(t.get("header") or []) * len(t.get("rows") or []) for t in raws]
    allow = _water_fill(sizes, max_cells())
    tables = []
    seen_per_loc: Dict[Tuple[Any, Any], int] = {}
    titles: Dict[str, int] = {}
    for t, cells_allowed in zip(raws, allow):
        loc = (t.get("sheet"), t.get("page"))
        idx = seen_per_loc.get(loc, 0)
        seen_per_loc[loc] = idx + 1
        header = list(t.get("header") or [])
        rows = [list(r) for r in t.get("rows") or []]
        if not header or not rows:
            continue
        width = len(header)
        room = max(0, cells_allowed // max(1, width))
        truncated = len(rows) > room
        if room == 0:
            continue
        rows = rows[:room]
        cols, typed = infer_columns(header, rows, t.get("col_units"))
        tid = _digest(doc_id, t.get("sheet"), t.get("page"), idx)[:16]
        title = table_title(source or doc_id, t)
        if t.get("caption"):
            title = f"{title} › {caption_title(t['caption'])}"
        titles[title] = titles.get(title, 0) + 1
        if titles[title] > 1:
            title = f"{title} ({titles[title]})"
        sql_name = f"xt_{slug(title, 'table')[:40].rstrip('_')}_{tid[:6]}"
        spans = [(list(sp)[:width] if sp and any(sp) else None)
                 for sp in (t.get("spans") or [])][:len(rows)]
        entry = {
            "table_id": tid, "sql_name": sql_name, "title": title,
            "sheet": t.get("sheet"), "page": t.get("page"),
            "header_row": t.get("header_row"),
            "columns": cols, "rows": typed, "raw": _sparse_raw(rows, typed),
            "src_rows": list(t.get("src_rows") or [])[:len(rows)],
            "src_cols": list(t.get("src_cols") or [])[:width],
            "spans": spans,
            "row_count": len(rows), "truncated": truncated}
        for k in ("range", "caption", "header_rows", "text_span", "header_src_rows"):
            if t.get(k) is not None:
                entry[k] = t[k]
        if t.get("header_cells"):             # B1: the heading rows as written (<= 6)
            entry["header_cells"] = [list(r)[:width] for r in t["header_cells"]][:6]
        if t.get("headerless"):
            entry["headerless"] = True
        if t.get("hidden"):
            entry["hidden"] = True
        if t.get("derived"):
            entry["derived"] = [int(i) for i in t["derived"] if 0 <= int(i) < width]
        kinds = list(t.get("row_kinds") or [])[:len(rows)]
        if any(kinds):
            entry["row_kinds"] = [k if k in ("total", "section") else None for k in kinds] + \
                [None] * (len(rows) - len(kinds))
        tables.append(entry)
    out = {"doc_id": doc_id, "document_version_id": document_version_id, "source": source,
           "tables": tables}
    if inventory is not None:
        out["sheets"] = [dict(x) for x in inventory.get("sheets") or []]
        if inventory.get("repairs"):
            out["repairs"] = list(inventory["repairs"])
    return out


def validate_payload(payload: Dict[str, Any]) -> None:
    """Structural validation for the event kind (called by the kind registry at append)."""
    if not isinstance(payload, dict):
        raise ValueError("table_extracted payload must be an object")
    if not isinstance(payload.get("doc_id"), str) or not payload["doc_id"]:
        raise ValueError("table_extracted requires payload.doc_id")
    tables = payload.get("tables")
    if not isinstance(tables, list):
        raise ValueError("table_extracted requires payload.tables (a list)")
    ident = re.compile(r"^xt_[a-z0-9_]{1,80}\Z")
    col = re.compile(r"^[a-z][a-z0-9_]{0,63}\Z")
    names = set()
    for t in tables:
        if not isinstance(t, dict):
            raise ValueError("table_extracted: each table must be an object")
        name = t.get("sql_name")
        # The table and column names are INTERPOLATED into DDL at materialization, so they are
        # validated here against a strict identifier grammar — never trusted because we wrote them.
        if not isinstance(name, str) or not ident.match(name):
            raise ValueError(f"table_extracted: invalid sql_name {name!r}")
        if name in names:
            raise ValueError(f"table_extracted: duplicate sql_name {name!r}")
        names.add(name)
        cols = t.get("columns")
        if not isinstance(cols, list) or not cols:
            raise ValueError("table_extracted: a table needs columns")
        cnames = set()
        for c in cols:
            if not isinstance(c, dict) or not isinstance(c.get("name"), str) \
                    or not col.match(c["name"]) or c["name"] in cnames or c["name"] == "_row":
                raise ValueError(f"table_extracted: invalid column {c!r}")
            if c.get("type") not in ("INTEGER", "REAL", "DATE", "TEXT"):
                raise ValueError(f"table_extracted: invalid column type {c.get('type')!r}")
            cnames.add(c["name"])
        rows = t.get("rows")
        if not isinstance(rows, list) or any(not isinstance(r, list) or len(r) != len(cols)
                                             for r in rows):
            raise ValueError("table_extracted: every row must have one value per column")
        kinds = t.get("row_kinds")
        if kinds is not None and (not isinstance(kinds, list) or len(kinds) != len(rows) or any(
                k not in (None, "total", "section") for k in kinds)):
            raise ValueError("table_extracted: row_kinds must give one kind per row")
    sheets = payload.get("sheets")
    if sheets is not None and not isinstance(sheets, list):
        raise ValueError("table_extracted: sheets must be a list")
