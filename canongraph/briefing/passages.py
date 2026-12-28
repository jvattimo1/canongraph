"""cg164 — what the Briefing judge is shown of one side of a candidate.

A TABLE CELL. "The cited words +- 500 characters" of a spreadsheet's text is the neighbouring
cells, not what the number IS: on a real project 28 of 30 candidates came back "can't tell". So a
side located in a table is described from the table's structure instead:

    Sheet: Plan
    Table: Larch plan.xlsx › Plan (title as the catalog keeps it)
    Above the table: USD thousands            (the caption: the units / period line, if any)
    Column headings (top to bottom): FY2025 / Budget     (every heading row, merged ones filled)
    Row: Revenue                              (the row's label cells)
    Cell C17: 1,200                           (address and value as written)
    Same row: B17 (FY2024 / Actual): 1,100; D17 (FY2026 / Budget): 1,350
    Same column: C16 (Cost of sales): 400; C18 (Gross profit): 800

The cell is found from (in order) the conflicts index's cell reference (table, row, column), a
"Sheet!C17" address, or the cited characters falling inside a cell's span in the document text.
Only when none of those finds a cell is the character window used.

PROSE. The window is kept but starts and ends at sentence or paragraph boundaries, and the nearest
heading (the chunk's heading path, else the last heading line above) is put first.

BOUND. PASSAGE_MAX = 2000 characters per side. A cell passage is about 300-900 characters (at most
NEIGHBOURS cells each way in its row and column, each value cut to VALUE_MAX); a prose window is at
most 2 x WINDOW + the quote. 2000 keeps both whole with room for a long heading, while two sides
stay near 1,000 tokens a call: the cap only cuts a pathological passage (a 400-character header).

Every passage is DATA: the judge's prompt fences it with a nonce (judge.prompt).
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

VERSION = 2                    # the passage builder; part of every evidence version (judge.py)
WINDOW = 500
PASSAGE_MAX = 2000
NEIGHBOURS = 3                 # cells each way in the same row and the same column
VALUE_MAX = 60
LABEL_MAX = 80

SHEET_EXT = {"xlsx", "xlsm", "xls", "xlsb", "csv", "tsv", "ods", "numbers"}
_KIND_OF_EXT = {"pdf": "pdf", "pptx": "slides", "ppt": "slides", "key": "slides", "eml": "email",
                "msg": "email", "vtt": "call", "srt": "call", "docx": "doc", "doc": "doc",
                "md": "text", "txt": "text"}


def file_kind(name: Any) -> str:
    """"sheet" | "pdf" | "slides" | "email" | "call" | "doc" | "text" | "other" by extension."""
    n = str(name or "").lower()
    ext = n.rsplit(".", 1)[-1] if "." in n else ""
    if ext in SHEET_EXT:
        return "sheet"
    return _KIND_OF_EXT.get(ext, "other")


def _norm(t: Any) -> str:
    return re.sub(r"\s+", " ", str(t or "")).strip()


def _cut(t: Any, n: int) -> str:
    t = _norm(t)
    return t if len(t) <= n else t[:n - 1].rstrip() + "…"


# ── locating a cell ─────────────────────────────────────────────────────────────────────────

_ADDR = re.compile(r"^(?P<sheet>.*)!\$?(?P<col>[A-Z]{1,3})\$?(?P<row>\d+)$")


def _conn_call(store, fn):
    lock = getattr(store, "_lock", None)
    conn = getattr(store, "_conn", None)
    if conn is None:
        return None
    if lock is None:
        return fn(conn)
    with lock:
        return fn(conn)


def _tables_of(conn, doc_id: str) -> List[Tuple[str, Any, List[Any], List[Any]]]:
    try:
        rows = conn.execute("SELECT sql_name, sheet, src_rows, src_cols FROM table_prov "
                            "WHERE doc_id = ?", (doc_id,)).fetchall()
    except Exception:  # noqa: BLE001 — a memory without tables
        return []
    return [(r[0], r[1], json.loads(r[2] or "[]"), json.loads(r[3] or "[]")) for r in rows]


def locate_cell(store, side: Dict[str, Any]) -> Optional[Tuple[str, int, str]]:
    """(table sql name, body row, column name) of the side's cell, or None."""
    cell = side.get("cell") if isinstance(side.get("cell"), dict) else {}
    did = str(side.get("doc_id") or "")

    def find(conn):
        from ..tabular import project as TP
        if cell.get("table") and cell.get("row") is not None and cell.get("column"):
            m = TP._meta(conn, cell["table"])
            if m is not None and cell["column"] in m.names:
                return cell["table"], int(cell["row"]), cell["column"]
        addr = cell.get("where") or side.get("where")
        mm = _ADDR.match(str(addr or "").strip())
        if mm and did:
            col, row = mm.group("col"), int(mm.group("row"))
            for name, sheet, srows, scols in _tables_of(conn, did):
                if str(sheet or "") != mm.group("sheet").strip("'") or col not in scols \
                        or row not in srows:
                    continue
                m = TP._meta(conn, name)
                if m is None:
                    continue
                j = scols.index(col)
                if j < len(m.names):
                    return name, srows.index(row) + 1, m.names[j]
        cs, ce = side.get("char_start"), side.get("char_end")
        if did and isinstance(cs, int):
            ce = ce if isinstance(ce, int) and ce > cs else cs + 1
            for name, _sheet, _r, _c in _tables_of(conn, did):
                for (ri, cn), (a, b) in TP.text_spans(conn, name).items():
                    if a <= cs < b or (cs <= a and b <= ce):
                        return name, ri, cn
        return None
    try:
        return _conn_call(store, find)
    except Exception:  # noqa: BLE001 — no structure known: the character window
        return None


# ── a cell's passage ────────────────────────────────────────────────────────────────────────

def _header_cells(conn, doc_id: str, sql_name: str) -> List[List[str]]:
    """The table's heading rows as written (the table_extracted event keeps them)."""
    try:
        r = conn.execute(
            "SELECT json_extract(j.value, '$.header_cells') FROM event_log e, "
            "json_each(e.payload, '$.tables') j WHERE e.kind = 'table_extracted' "
            "AND json_extract(e.payload, '$.doc_id') = ? "
            "AND json_extract(j.value, '$.sql_name') = ? ORDER BY e.event_id DESC LIMIT 1",
            (doc_id, sql_name)).fetchone()
    except Exception:  # noqa: BLE001
        return []
    if not r or not r[0]:
        return []
    try:
        rows = json.loads(r[0])
    except ValueError:
        return []
    return [[_norm(x) for x in row] for row in rows if isinstance(row, list)]


def _headings(hcells: List[List[str]], labels: List[str], j: int) -> str:
    """Every heading row over column j, top to bottom; a merged (blank) heading cell takes the
    nearest heading to its left in that row (how a merged "FY2025" over its months is stored)."""
    parts: List[str] = []
    for k, row in enumerate(hcells):
        v = row[j] if j < len(row) else ""
        if not v and k < len(hcells) - 1:
            v = next((row[i] for i in range(min(j, len(row) - 1), -1, -1) if row[i]), "")
        if v and (not parts or parts[-1] != v):
            parts.append(v)
    if not parts:
        return _cut(labels[j] if j < len(labels) else "", LABEL_MAX)
    return _cut(" / ".join(parts), LABEL_MAX * 2)


def cell_passage(store, where: Tuple[str, int, str]) -> Optional[str]:
    sql_name, row_idx, col_name = where

    def build(conn):
        from ..tabular import project as TP
        m = TP._meta(conn, sql_name)
        cat = conn.execute("SELECT title, sheet, columns, extra, doc_id FROM table_catalog "
                           "WHERE sql_name = ?", (sql_name,)).fetchone()
        if m is None or cat is None or col_name not in m.names:
            return None
        cols = json.loads(cat[2] or "[]")
        extra = json.loads(cat[3] or "{}") if cat[3] else {}
        labels = [str(c.get("label") or c.get("name") or "") for c in cols]
        units = [c.get("unit") for c in cols]
        types = [c.get("type") for c in cols]
        j = m.names.index(col_name)
        hcells = _header_cells(conn, cat[4], sql_name)
        lo, hi = max(1, row_idx - NEIGHBOURS), row_idx + NEIGHBOURS
        raws: Dict[Tuple[int, int], str] = {}
        for p in TP.provenance(conn, sql_name, range(lo, hi + 1), None, limit=5000):
            raws[(int(p["row"]), m.names.index(p["column"]))] = str(p.get("raw") or "")

        def addr(ri: int, jj: int) -> str:
            c, r = m.src_col(jj), m.src_row(ri)
            return f"{c}{r}" if c and r else f"row {ri}, column {jj + 1}"

        def row_label(ri: int) -> str:
            lab = [raws[(ri, k)] for k in range(len(m.names))
                   if k != j and types[k] == "TEXT" and raws.get((ri, k))
                   and (k < j or k < 3)][:3]
            return _cut(" · ".join(lab), LABEL_MAX) if lab else ""

        def head(jj: int) -> str:
            h = _headings(hcells, labels, jj)
            u = units[jj] if jj < len(units) else None
            return f"{h} ({u})" if u and u not in h else h

        if (row_idx, j) not in raws:
            return None
        out = []
        if cat[1]:
            out.append(f"Sheet: {_cut(cat[1], LABEL_MAX)}")
        if cat[0]:
            out.append(f"Table: {_cut(cat[0], LABEL_MAX * 2)}")
        if extra.get("caption"):
            out.append(f"Above the table: {_cut(extra['caption'], LABEL_MAX * 2)}")
        out.append(f"Column headings (top to bottom): {head(j)}")
        rl = row_label(row_idx)
        out.append(f"Row: {rl or '(no label)'}")
        out.append(f"Cell {addr(row_idx, j)}: {_cut(raws[(row_idx, j)], VALUE_MAX)}")
        same_row = []
        for jj in list(range(max(0, j - NEIGHBOURS), j)) + list(range(j + 1, j + 1 + NEIGHBOURS)):
            v = raws.get((row_idx, jj))
            if v and types[jj] != "TEXT" and jj < len(m.names):
                same_row.append(f"{addr(row_idx, jj)} ({head(jj)}): {_cut(v, VALUE_MAX)}")
        if same_row:
            out.append("Same row: " + "; ".join(same_row))
        same_col = []
        for ri in list(range(lo, row_idx)) + list(range(row_idx + 1, hi + 1)):
            v = raws.get((ri, j))
            if v:
                same_col.append(f"{addr(ri, j)} ({row_label(ri) or 'no label'}): "
                                f"{_cut(v, VALUE_MAX)}")
        if same_col:
            out.append("Same column: " + "; ".join(same_col))
        return "\n".join(out)
    try:
        got = _conn_call(store, build)
    except Exception:  # noqa: BLE001
        return None
    return got[:PASSAGE_MAX] if got else None


# ── a prose passage ─────────────────────────────────────────────────────────────────────────

_SENT_END = re.compile(r"[.!?][\"')\]]?\s+|\n\s*\n|\n")
_HEADING = re.compile(r"^\s{0,3}(#{1,6}\s+.+|[A-Z0-9][^\n]{0,80})$")


def _heading(store, doc_id: str, at: int, text: str) -> str:
    try:
        rows = store.query("SELECT heading_path FROM document_chunk WHERE doc_id = ? AND "
                           "char_start IS NOT NULL AND char_start <= ? ORDER BY char_start DESC "
                           "LIMIT 1", (doc_id, at))
        hp = _norm(rows[0]["heading_path"]) if rows else ""
    except Exception:  # noqa: BLE001
        hp = ""
    if hp:
        return _cut(hp, 160)
    for ln in reversed(text[:at].splitlines()[-200:]):
        s = ln.strip()
        if s.startswith("#"):
            return _cut(s.lstrip("#").strip(), 160)
    return ""


def prose_passage(text: str, span: Tuple[int, int], heading: str = "") -> str:
    s, e = span
    a, b = max(0, s - WINDOW), min(len(text), e + WINDOW)
    if a > 0:
        ends = [m.end() for m in _SENT_END.finditer(text, a, s)]
        if ends:
            a = ends[0]
        else:
            while a < s and not text[a - 1].isspace():
                a += 1
    if b < len(text):
        ends = [m.start() + 1 for m in _SENT_END.finditer(text, e, b)]
        if ends:
            b = ends[-1]
        else:
            while b > e and not text[b].isspace():
                b -= 1
    body = text[a:b].strip()
    out = (f"Heading: {heading}\n" if heading else "") + body
    if len(out) > PASSAGE_MAX:                       # keep the cited words inside the cap
        room = PASSAGE_MAX - (len(out) - len(body))
        k = max(0, (s - a) - room // 3)
        out = (f"Heading: {heading}\n" if heading else "") + body[k:k + room]
    return out


def passage(store, side: Dict[str, Any], text: str) -> Tuple[str, str]:
    """(passage, how): how = "cell" | "prose" | "quote"."""
    from .. import reading
    if store is not None:
        where = locate_cell(store, side)
        if where is not None:
            got = cell_passage(store, where)
            if got:
                return got, "cell"
    quote = str(side.get("quote") or "")
    cs, ce = side.get("char_start"), side.get("char_end")
    span = None
    if text and isinstance(cs, int) and isinstance(ce, int) and 0 <= cs < ce <= len(text) and \
            (not quote or _norm(text[cs:ce]) == _norm(quote) or
             _norm(quote)[:40] in _norm(text[cs:ce + 400])):
        span = (cs, ce)
    if span is None and text and quote:
        span = reading._locate(text, quote)
    if span is None:
        return _norm(quote)[:PASSAGE_MAX], "quote"
    hd = _heading(store, str(side.get("doc_id") or ""), span[0], text) if store is not None else ""
    return prose_passage(text, span, hd), "prose"
