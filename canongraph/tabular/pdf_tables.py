"""Best-effort tables from a PDF's glyph positions — ONLY when the table is clean.

PDFium hands back a table row as one line of text with a single space wherever the glyphs were far
apart ("MV Aurora Star 12,400 13,100"). The space character's BOX, though, spans the whole gap, so
a space much wider than a word space is a column boundary. A line split that way is a list of
cells with x positions; a TABLE is then a header line of text cells followed by at least two rows
with the SAME number of cells, each aligned under the header's columns, with at least one column
that is entirely numeric.

Reports rarely set a table that plainly, so `detect` also accepts the forms they use: no heading
over the labels, bare years as headers, a currency sign in its own column, section titles and
wrapped labels between rows, a table running onto the next page under the same header, and two
tables side by side. Every kept row still lines up with the header's columns.

Anything short of that is left as text. A ragged or merged-cell table is not guessed at: summing a column that was mis-split would be a precise-looking wrong number with a
citation attached, which is worse than no table (the text is still searchable). Docling-class
layout analysis is the optional heavier path (it needs torch) and is not attempted here.
"""
from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Sequence, Tuple

MIN_BODY_ROWS = 2
ALIGN_TOL = 8.0          # points
LABEL_COLUMN = "Item"    # names a label column the page left without a heading
MAX_SOFT_CHARS = 45      # a section title or wrapped label inside a table
MAX_SOFT_RUN = 3         # of those in a row
MAX_PAGE_GAP = 4         # lines between a table's last row and its header on the next page
MAX_CAPTION_CHARS = 120
BASELINE_TOL = 2.0       # points

_CURRENCY = frozenset("$\u20ac\u00a3\u00a5")
# two of these side by side are two columns however tight the gap: "1,623 1,789", "FY2023 FY2024"
_COLUMN_WORD = re.compile(r"^\(?[$\u20ac\u00a3\u00a5]?\d[\d,]*(?:\.\d+)?%?\)?$|^FY\s?'?\d{2,4}[A-Z]?$|^(?:19|20)\d{2}[A-Z]?$")
_SPANNER = re.compile(r"\b(?:ended|ending|as of|as at)\b.*,?$|,$", re.IGNORECASE)
# a note on the whole page, not another table's title
_PAGE_NOTE = re.compile(r"^\s*(?:notes?\b|all (?:figures|amounts)|figures|amounts)|unless (?:otherwise )?(?:stated|noted)",
                        re.IGNORECASE)
_YEAR = re.compile(r"^(?:19|20)\d{2}$")
_SCALE_NOTE = re.compile(r"\b(?:thousands?|millions?|billions?)\b|\$\s?000s?|\$m\b", re.IGNORECASE)


def _word_before(piece: str, i: int) -> str:
    return piece[:i].rsplit(" ", 1)[-1]


def _word_after(piece: str, i: int) -> str:
    return piece[i + 1:].split(" ", 1)[0]


def line_cells(textpage, first_index: int, piece: str, size: float
               ) -> Optional[List[Tuple[int, int, float, float]]]:
    """Split one PDFium line into cells at WIDE spaces. Returns `[(start, end, x0, x1)]` with
    offsets relative to `piece`, or None when the line has fewer than two cells."""
    gap_min = max(6.0, 0.9 * (size or 10.0))
    cuts = []
    for i, ch in enumerate(piece):
        # The gap is measured between the GLYPHS either side of the space: PDFium synthesises a
        # zero-width space where the PDF had only a jump in position, so the space's own box says
        # nothing about the distance.
        if ch == " " and 0 < i < len(piece) - 1 and piece[i - 1] != " " and piece[i + 1] != " ":
            try:
                left = textpage.get_charbox(first_index + i - 1)[2]
                right = textpage.get_charbox(first_index + i + 1)[0]
            except Exception:  # noqa: BLE001
                return None
            if right - left > gap_min or (_COLUMN_WORD.match(_word_before(piece, i))
                                          and _COLUMN_WORD.match(_word_after(piece, i))):
                cuts.append(i)
    if not cuts:
        return None
    bounds, start = [], 0
    for c in cuts + [len(piece)]:
        seg = piece[start:c]
        lead = len(seg) - len(seg.lstrip())
        s0, s1 = start + lead, start + len(seg.rstrip())
        if s1 > s0:
            bounds.append((s0, s1))
        start = c + 1
    if len(bounds) < 2:
        return None
    out = []
    for s0, s1 in bounds:
        try:
            x0 = textpage.get_charbox(first_index + s0)[0]
            x1 = textpage.get_charbox(first_index + s1 - 1)[2]
        except Exception:  # noqa: BLE001
            return None
        out.append((s0, s1, float(x0), float(x1)))
    return out


def _aligned(header: Sequence[Tuple[float, float]], row: Sequence[Tuple[float, float]]) -> bool:
    """Each row cell sits under its header column: left edges line up (left-aligned text) or the
    cell lies inside the header column's band (right-aligned numbers)."""
    for j, ((hx0, _hx1), (rx0, rx1)) in enumerate(zip(header, row)):
        nxt = header[j + 1][0] if j + 1 < len(header) else float("inf")
        prev_end = header[j - 1][1] if j > 0 else float("-inf")
        if abs(rx0 - hx0) <= ALIGN_TOL:
            continue
        if rx0 > prev_end and rx1 < nxt and (rx0 + rx1) / 2 >= hx0 - ALIGN_TOL:
            continue
        return False
    return True


def column_figures(text: str, cells: Optional[Sequence[Tuple[int, int, float, float]]]) -> int:
    """How many of a line's cells are figures or period labels."""
    return sum(1 for s, e, _a, _b in cells or [] if _COLUMN_WORD.match(text[s:e]))


def _kind(text: str) -> str:
    from .model import parse_cell
    return parse_cell(text)[1]


def _join_currency(ln: Any) -> Any:
    """A currency sign set in its own column joins the number to its right. The cell keeps the
    NUMBER's x position, which is what lines up with the header."""
    cells = list(getattr(ln, "cells", None) or [])
    out = []
    i = 0
    while i < len(cells):
        s0, s1, x0, x1 = cells[i]
        if ln.text[s0:s1] in _CURRENCY and i + 1 < len(cells):
            _s, e1, a, b = cells[i + 1]
            out.append((s0, e1, a, b))
            i += 2
            continue
        out.append(cells[i])
        i += 1
    return _view(ln, out or None)


def _view(ln: Any, cells: Optional[list]) -> Any:
    return SimpleNamespace(text=ln.text, cells=cells, offset=ln.offset, page=ln.page,
                           top=getattr(ln, "top", None))


def _reads(ln: Any) -> str:
    """The words of this line; a side-by-side half reads only its own cells."""
    return " ".join(ln.text[s:e] for s, e, _a, _b in ln.cells) if ln.cells else ln.text


def _second_table_x(ln: Any) -> Optional[float]:
    """Where a second table starts on this line: a label after a run of numbers."""
    cells = ln.cells or []
    if len(cells) < 4 or _kind(ln.text[cells[0][0]:cells[0][1]]) != "text":
        return None
    for i in range(2, len(cells)):
        here, before = (ln.text[cells[k][0]:cells[k][1]] for k in (i, i - 1))
        if _kind(here) == "text" and _kind(before) in ("int", "real", "empty"):
            return cells[i][2]
    return None


def _split_side_by_side(lines: List[Any]) -> List[Any]:
    """Two tables on one line of the page read as two: the left one's lines, then the right's.
    Needs two rows agreeing where the second table starts, so one odd row splits nothing."""
    out: List[Any] = []
    i = 0
    while i < len(lines):
        j = i
        while j < len(lines) and lines[j].cells and lines[j].page == lines[i].page:
            j += 1
        if j == i:
            out.append(lines[i])
            i += 1
            continue
        run = lines[i:j]
        xs = [x for x in map(_second_table_x, run) if x is not None]
        if len(xs) >= 2 and max(xs) - min(xs) <= ALIGN_TOL:
            at = min(xs) - ALIGN_TOL
            left = [_view(ln, [c for c in ln.cells if c[3] < at]) for ln in run]
            right = [_view(ln, [c for c in ln.cells if c[3] >= at]) for ln in run]
            out += [ln for ln in left + right if ln.cells]
        else:
            out += run
        i = j
    return out


def _restarts(kept: Sequence[Any], at: int, body: Sequence[Tuple[Any, Any]]) -> bool:
    """The rows under a repeated header start over: this is the next schedule, not a continuation."""
    after = kept[at + 1] if at + 1 < len(kept) else None
    cells = getattr(after, "cells", None)
    if not cells:
        return False
    first = after.text[cells[0][0]:cells[0][1]].casefold()
    return any(lab.text[lab.cells[0][0]:lab.cells[0][1]].casefold() == first
               for lab, _ln in body if lab.cells)


def names_a_scale(text: str) -> bool:
    return bool(_SCALE_NOTE.search(text or ""))


def _same_baseline(a: Any, b: Any) -> bool:
    ta, tb = getattr(a, "top", None), getattr(b, "top", None)
    return ta is not None and tb is not None and abs(ta - tb) <= BASELINE_TOL


def _header_ok(texts: Sequence[str]) -> bool:
    """A header is words. The one number it may hold is a year: "2023  2024"."""
    return all(_kind(t) not in ("int", "real") or _YEAR.match(t) for t in texts)


def _soft(ln: Any) -> bool:
    """A section title or the tail of a wrapped label: short words, no figures, not a sentence."""
    text = _reads(ln).strip()
    return not ln.cells and len(text) <= MAX_SOFT_CHARS and not any(c.isdigit() for c in text) \
        and not text.endswith(".")


def _caption(kept: Sequence[Any], at: int, page: int, every: Sequence[Any]) -> Optional[str]:
    """The title lines above the header, plus a scale note set elsewhere on the page."""
    parts: List[str] = []
    k = at - 1
    while k >= 0 and k >= at - 2 and kept[k].page == page and len(kept[k].cells or []) <= 1:
        text = _reads(kept[k]).strip()
        if not text or len(text) > MAX_CAPTION_CHARS or text.endswith("."):
            break
        parts.insert(0, text)
        if not _SPANNER.search(text):     # a spanning line ("Year ended ...,") has a title above it
            break
        k -= 1
    if not any(_SCALE_NOTE.search(p) for p in parts):
        for ln in every:
            if ln.page == page and _PAGE_NOTE.search(ln.text or "") and _SCALE_NOTE.search(ln.text):
                parts.append(ln.text.strip()[:MAX_CAPTION_CHARS])
                break
    return " \u00b7 ".join(parts) or None


def detect(lines: Sequence[Any], name: str) -> List[Dict[str, Any]]:
    """Tables among the assembled lines of a document. Each line carries `.cells` (from
    `line_cells`, relative to `.text`), `.offset` (where `.text` starts in the document text),
    `.page` and `.drop`.

    A financial table usually has no heading over its labels, so a header may be one cell short
    when every row then starts with a label to the left of the first column; that column is named
    `LABEL_COLUMN`. A short line of words inside a table (a section title, a wrapped label) is
    passed over, and a table may continue under the same header on the next page."""
    from .extract import raw_table
    every = [ln for ln in lines if getattr(ln, "offset", None) is not None]
    kept = _split_side_by_side([_join_currency(ln) for ln in every if not getattr(ln, "drop", False)])
    out: List[Dict[str, Any]] = []
    i = 0
    while i < len(kept):
        hdr = kept[i]
        hc = hdr.cells
        heads = [hdr.text[s:e] for s, e, _a, _b in hc] if hc else []
        if not hc or not _header_ok(heads):
            i += 1
            continue
        hx = [(a, b) for _s, _e, a, b in hc]

        def row_at(k: int, corner: int, page: int, passed: Sequence[Any]) -> Optional[Tuple[Any, Any]]:
            """(label line, figures line) when kept[k] is a row of this table. They are one line
            unless PDFium split a wrapped row: then the label is the word line on its baseline."""
            ln = kept[k]
            rc = ln.cells
            cols = hx if corner else hx[1:]
            if not rc or ln.page != page or not cols:
                return None
            if len(rc) == len(cols) + 1:
                if _kind(ln.text[rc[0][0]:rc[0][1]]) != "text":
                    return None
                if not any(_kind(ln.text[s:e]) in ("int", "real", "empty") for s, e, _a, _b in rc[1:]):
                    return None      # all words: the next table's header, in the same columns
                if corner and rc[0][3] > hx[0][0] + ALIGN_TOL:
                    return None
                aligned = _aligned(hx, [(a, b) for _s, _e, a, b in (rc[1:] if corner else rc)])
                return (ln, ln) if aligned else None
            if len(rc) == len(cols) and _aligned(cols, [(a, b) for _s, _e, a, b in rc]):
                for lab in passed:
                    if _same_baseline(lab, ln):
                        return (lab, ln)
            return None

        def next_row(j: int, page: int) -> Tuple[int, List[Any]]:
            """The next line with cells from j, passing short word lines, and the lines passed."""
            passed: List[Any] = []
            for k in range(j, min(j + MAX_SOFT_RUN + 1, len(kept))):
                if kept[k].page == page and kept[k].cells:
                    return k, passed
                if kept[k].page != page or not _soft(kept[k]):
                    return -1, passed
                passed.append(kept[k])
            return -1, passed

        first, passed = next_row(i + 1, hdr.page)
        corner = 1
        if first >= 0 and row_at(first, 1, hdr.page, passed) is None \
                and row_at(first, 0, hdr.page, passed) is not None:
            corner = 0
        body = []
        page = hdr.page
        j = i + 1
        while j < len(kept):
            k, passed = next_row(j, page)
            got = row_at(k, corner, page, passed) if k >= 0 else None
            if got is not None:
                body.append(got)
                j = k + 1
                continue
            # the same header again on a later page carries the table on
            again = next((m for m in range(j, min(j + MAX_PAGE_GAP, len(kept)))
                          if kept[m].page == page + 1 and kept[m].cells
                          and [kept[m].text[s:e] for s, e, _a, _b in kept[m].cells] == heads), -1)
            if again >= 0 and body and not _restarts(kept, again, body):
                page = kept[again].page
                j = again + 1
                continue
            break
        if len(body) >= MIN_BODY_ROWS:
            rows, spans = [], []
            for lab, ln in body:
                cells = [(ln.text[s:e], (ln.offset + s, ln.offset + e)) for s, e, _a, _b in ln.cells]
                if lab is not ln:
                    cells.insert(0, (lab.text, (lab.offset, lab.offset + len(lab.text))))
                rows.append([c[0] for c in cells])
                spans.append([c[1] for c in cells])
            width = len(hc) + corner
            kinds = [[_kind(r[c]) for r in rows] for c in range(1, width)]
            numeric = any("int" in k or "real" in k for k in kinds) and \
                any(all(x in ("int", "real", "empty") for x in k) for k in kinds)
            if numeric:
                t = raw_table(name, ([LABEL_COLUMN] if corner else []) + heads, rows, spans,
                              src_rows=list(range(1, len(rows) + 1)), header_row=0,
                              page=hdr.page)
                if t is not None:
                    cap = _caption(kept, i, hdr.page, every)
                    if cap:
                        t["caption"] = cap
                    out.append(t)
                i = j
                continue
        i += 1
    return out
