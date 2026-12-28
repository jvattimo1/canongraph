"""Tier 2 — PDF text via PDFium (pypdfium2), with the pypdf reader as a fallback.

WHY PDFium. The pypdf path produced one Section per page headed "Page N": chunks could not cross a
page break (so a paragraph split across pages became two half-passages), every page's running
header and footer was indexed on every page (a 50-page report put its own title and "Confidential"
into fifty chunks, where they outscored real content for any query that shared a word), and there
was no heading structure at all, so `heading_path` said "Page 7" — a location, not a topic.
PDFium is the engine Chrome renders PDFs with: its text layer has better reading order and
spacing than pypdf's, and it exposes per-character FONT SIZE and WEIGHT, which is what lets
headings be read off the page instead of invented.

LICENSING. pypdfium2 is Apache-2.0 / BSD-3-Clause and PDFium is BSD-3 / Apache — compatible with
this MIT project and shippable inside the app. PyMuPDF (AGPL) is deliberately NOT used, and
Docling pulls torch, which the sidecar excludes.

WHAT THIS PRODUCES.
  * `text`: the pages in order, lines joined with "\n", paragraphs (a vertical gap larger than a
    line) with "\n\n", words hyphenated across a line break re-joined, running headers/footers and
    bare page numbers removed.
  * `page_spans`: `(start, end, page)` character ranges into `text`. Pages are METADATA over the
    text rather than chunk walls, so a chunk MAY cross a page break and still cite a page: its
    `page` is the page it starts on (and the chunk payload records `page_end` when it runs onto a
    later one — see vault/documents.version_events).
  * `sections`: one per detected HEADING (font noticeably larger than the body, or a whole line in
    bold at body size), with a `level` from its size rank, as a flat ordered partition — the same
    shape the Markdown and DOCX extractors emit, so `heading_paths` nests them identically.

WHAT IT DOES NOT DO. Tables are still read row-by-row as lines (no cell structure); multi-column
layouts follow PDFium's content order, which is usually but not always column-major; a scanned
page has no text layer, and `pages_without_text` is still the load-bearing number that lets a
caller say "this one needs OCR".
"""
import re
from collections import Counter
from dataclasses import dataclass
from typing import List, Optional, Tuple

from .base import ExtractedDoc, Section, normalize_text

# A running header/footer must recur on at least this share of pages (and on at least
# _RUNNING_MIN_PAGES of them) before it is removed. 40%, not 50%: books and reports alternate
# left/right headers, so each variant appears on about half the pages.
_RUNNING_SHARE = 0.4
_RUNNING_MIN_PAGES = 3
# How many lines at the top and bottom of a page are candidates for header/footer removal, and
# the band of page height they must sit in. A repeated line in the middle of a page is content
# (a table's column header, a form label), not a running header.
_BAND_LINES = 3
_BAND_FRACTION = 0.14

# A heading is a SHORT line, noticeably larger than body text or entirely bold.
_HEADING_SIZE_RATIO = 1.15
_HEADING_MAX_CHARS = 100
_HEADING_MAX_WORDS = 14
_MAX_LEVELS = 4
# Section shaping (see `_sections`): below these, a heading's section is not its own chunk wall.
_MIN_BODY_CHARS = 20
_MIN_SECTION_CHARS = 300
# If heading candidates hold more than this share of the document's CHARACTERS, they are its
# normal typography (a slide deck, a form), not headings: the weaker bold-only class is dropped,
# and then all but the largest size class. Characters, not lines — headings are short, so a
# 10-line memo with four headings is 40% of its lines but a small share of its text.
_HEADING_MAX_SHARE = 0.25
_HEADING_MAX_LINES = 0.10
_HEADING_MIN_ALLOWED = 20      # a short document may be heading-dense; the cap is for decks

# Bumped whenever how a PDF becomes chunks/pages/titles changes (the TEXT may be identical). It rides
# in `parser_version`, which is what lets ingest tell "same file, parsed by an older layout reader"
# from "same file, already current" — so dropping a document again re-indexes it instead of being
# swallowed as unchanged.
PDF_LAYOUT_REV = "cg45d"


def parser_is_stale(parser: Optional[str], parser_version: Optional[str]) -> bool:
    """True for a stored PDFium-read version that predates the current layout reader."""
    return parser == "pypdfium2" and not str(parser_version or "").endswith("+" + PDF_LAYOUT_REV)


_PAGE_NUMBER = re.compile(r"^\W*(page\s*)?\d{1,4}(\s*(of|/)\s*\d{1,4})?\W*$", re.IGNORECASE)
_DIGITS = re.compile(r"\d+")
_WS = re.compile(r"\s+")


@dataclass
class _Line:
    page: int                 # 1-based
    text: str
    size: float               # median font size of its characters (0 when unknown)
    bold: bool
    top: Optional[float]      # PDF user-space y of the line's top edge (y grows upward)
    bottom: Optional[float]
    page_height: float
    band: str = ""            # "top" | "bottom" | "" — header/footer candidacy
    drop: bool = False
    level: int = 0            # heading level, 0 = body
    # OCR only: the line's box on the page ([x, y, w, h], 0..1, top-left origin) and its
    # confidence; `offset` is where `_assemble` placed it in the text (also used by the CG 2.1 B1
    # table detector). None for text-layer lines' bbox/conf.
    bbox: Optional[List[float]] = None
    conf: Optional[float] = None
    offset: Optional[int] = None
    # CG 2.1 B1 — best-effort tables (canongraph/tabular/pdf_tables.py): the line split into cells
    # at wide gaps [(start, end, x0, x1)] relative to `text`.
    cells: Optional[list] = None


def _tables_enabled() -> bool:
    import os
    return (os.getenv("CG_PDF_TABLES") or "on").strip().lower() not in ("0", "off", "false", "no")


def extract_pdf(data: bytes, filename: str) -> ExtractedDoc:
    """PDFium when installed, else the pypdf reader. An ImportError from BOTH surfaces as
    ExtractorUnavailable through the registry, exactly as before."""
    try:
        import pypdfium2  # noqa: F401
    except ImportError:
        return _extract_pypdf(data, filename)
    from .pdfium_lock import PDFIUM_LOCK
    with PDFIUM_LOCK:          # PDFium is not thread-safe — see pdfium_lock.py
        return _extract_pdfium(data, filename)


# ── PDFium path ──────────────────────────────────────────────────────────────────────────────────

def _is_bold(raw, textpage, i: int) -> bool:
    import ctypes
    weight = raw.FPDFText_GetFontWeight(textpage, i)
    if weight and weight >= 600:
        return True
    buf = ctypes.create_string_buffer(128)
    flags = ctypes.c_int(0)
    try:
        raw.FPDFText_GetFontInfo(textpage, i, buf, 128, ctypes.byref(flags))
    except Exception:  # noqa: BLE001
        return False
    name = buf.value.decode("latin-1", "replace").lower()
    # PDF font-descriptor flag bit 19 (ForceBold) = 0x40000.
    return any(k in name for k in ("bold", "black", "heavy", "semibold")) or bool(
        flags.value & 0x40000)


def _page_lines(page, page_no: int) -> List[_Line]:
    """The page's text as lines, each with its font size, boldness and vertical position.

    `get_text_range()` indexes 1:1 with PDFium's character indices (verified on real documents:
    every character's FPDFText_GetUnicode equals the string at that index), which is what lets a
    line's characters be looked up for their font without a second pass over the page."""
    import pypdfium2.raw as raw

    tp = page.get_textpage()
    try:
        text = tp.get_text_range() or ""
        height = float(page.get_size()[1]) or 1.0
        lines: List[_Line] = []
        pos = 0
        for piece in re.split(r"(\r\n|\n|\r)", text):
            if piece in ("\r\n", "\n", "\r"):
                pos += len(piece)
                continue
            a, b = pos, pos + len(piece)
            pos = b
            if not piece.strip():
                continue
            idx = [i for i in range(a, b) if not piece[i - a].isspace()]
            # Sample at most 16 characters: the median of a sample is as good as the median of
            # all, and per-character ctypes calls are the extractor's dominant cost.
            step = max(1, len(idx) // 16)
            sample = idx[::step]
            sizes = sorted(float(raw.FPDFText_GetFontSize(tp.raw, i)) for i in sample)
            size = sizes[len(sizes) // 2] if sizes else 0.0
            bold = sum(_is_bold(raw, tp.raw, i) for i in sample) >= max(1, (len(sample) * 3) // 4)
            top = bottom = None
            try:
                boxes = [tp.get_charbox(i) for i in (idx[0], idx[-1])]
                top = max(bx[3] for bx in boxes)
                bottom = min(bx[1] for bx in boxes)
            except Exception:  # noqa: BLE001 - position is a refinement, never required
                pass
            # U+FFFE is PDFium's marker for a hyphen it removed when joining a word broken across
            # lines ("non-pay-" / "ment" arrives as "non-pay\ufffement"); drop it.
            clean = normalize_text(piece).replace("\ufffe", "").strip()
            cells = None
            if clean == piece.strip() and " " in clean and _tables_enabled():
                from ..tabular.pdf_tables import line_cells
                lead = len(piece) - len(piece.lstrip())
                got = line_cells(tp, a + lead, piece.strip(), size)
                cells = got
            lines.append(_Line(page=page_no, text=clean, size=size,
                               bold=bold, top=top, bottom=bottom, page_height=height,
                               cells=cells))
        return lines
    finally:
        tp.close()


def _norm(text: str) -> str:
    return _WS.sub(" ", _DIGITS.sub("#", text.lower())).strip()


def _is_table_line(ln: _Line) -> bool:
    """A schedule that starts each page repeats its title, header and top row in the page's top
    band. A line stating the scale, or two figures or period labels in columns, is that, not page
    furniture."""
    from ..tabular.pdf_tables import column_figures, names_a_scale
    return column_figures(ln.text, ln.cells) >= 2 or names_a_scale(ln.text)


def _mark_running(pages: List[List[_Line]]) -> int:
    """Flag running headers/footers, bare page numbers and off-page text for removal; return how
    many lines were flagged.

    CANDIDACY IS BY POSITION, NOT BY LINE ORDER. PDFium returns text in content-stream order, and
    in slide-deck and template-heavy PDFs that order is arbitrary — measured on a real 65-page
    deck, the footer was the THIRD line of every page's text. So a line is a header candidate when
    its top edge is in the top `_BAND_FRACTION` of the page, a footer candidate when its bottom
    edge is in the bottom band. Only when PDFium reports no position does line order stand in
    (first/last `_BAND_LINES` lines).

    A candidate is removed when its digit-normalised form ("Page # of #", "© # Acme | Confidential")
    recurs in the same band on at least `_RUNNING_SHARE` of pages. A bare page number in a band is
    removed on any multi-page document — it is never content. Text positioned entirely OUTSIDE the
    page box is removed too: it is template residue no reader ever sees (measured on the same deck:
    colour-palette labels parked below the page on every slide)."""
    for lines in pages:
        n = len(lines)
        for k, ln in enumerate(lines):
            h = ln.page_height or 0
            if ln.top is not None and ln.bottom is not None and h:
                if ln.top < 0 or ln.bottom > h:
                    ln.band, ln.drop = "offpage", True
                    continue
                where = ("top" if ln.top >= h * (1 - _BAND_FRACTION)
                         else "bottom" if ln.bottom <= h * _BAND_FRACTION else "")
            else:
                where = "top" if k < _BAND_LINES else ("bottom" if k >= n - _BAND_LINES else "")
            ln.band = where

    n_pages = sum(1 for p in pages if p)
    counts: Counter = Counter()
    for lines in pages:
        counts.update({(ln.band, _norm(ln.text)) for ln in lines if ln.band in ("top", "bottom")})
    needed = max(_RUNNING_MIN_PAGES, int(_RUNNING_SHARE * n_pages + 0.999))
    removed = 0
    for lines in pages:
        for ln in lines:
            if ln.band == "offpage":
                removed += 1
                continue
            if not ln.band:
                continue
            if (n_pages > 1 and _PAGE_NUMBER.match(ln.text)) or (
                    n_pages >= _RUNNING_MIN_PAGES and counts[(ln.band, _norm(ln.text))] >= needed
                    and not _is_table_line(ln)):
                ln.drop = True
                removed += 1
    return removed


def _body_size(lines: List[_Line]) -> float:
    """The most common font size, weighted by characters — the body text."""
    weights: Counter = Counter()
    for ln in lines:
        if ln.size > 0:
            weights[round(ln.size * 2) / 2] += len(ln.text)
    return weights.most_common(1)[0][0] if weights else 0.0


def _looks_like_heading(ln: _Line) -> bool:
    t = ln.text
    return (len(t) <= _HEADING_MAX_CHARS and len(t.split()) <= _HEADING_MAX_WORDS
            and any(c.isalpha() for c in t) and not t.endswith((".", ",", ";"))
            and not _PAGE_NUMBER.match(t))


def _assign_levels(lines: List[_Line]) -> int:
    """Give heading lines a level: size ranks first (largest = 1), whole-line bold at body size
    last. Returns the number of heading lines."""
    kept = [ln for ln in lines if not ln.drop]
    body = _body_size(kept)
    if not body:
        return 0
    sized = [ln for ln in kept if ln.size >= body * _HEADING_SIZE_RATIO and _looks_like_heading(ln)]
    bolded = [ln for ln in kept if ln.bold and ln.size >= body * 0.95
              and ln.size < body * _HEADING_SIZE_RATIO and _looks_like_heading(ln)]
    total = sum(len(ln.text) for ln in kept) or 1

    def share(group):
        return sum(len(ln.text) for ln in group) / total

    # Bold-only "headings" are the noisy class (a deck's bold labels, a form's field names): drop
    # them when headings would be too much of the text OR too many of the lines.
    if share(sized) + share(bolded) > _HEADING_MAX_SHARE or \
            len(sized) + len(bolded) > _HEADING_MAX_SHARE * len(kept):
        bolded = []
    if share(sized) > _HEADING_MAX_SHARE:
        # Big type everywhere: keep only the largest size class as headings.
        top = max(round(ln.size * 2) / 2 for ln in sized)
        sized = [ln for ln in sized if round(ln.size * 2) / 2 == top]
    # Too many heading LINES (a slide deck: every box title is a little larger than the body —
    # measured 27% of a 65-slide deck's lines): drop the SMALLEST size classes until headings are
    # at most `_HEADING_MAX_LINES` of the lines, keeping at least the largest class.
    classes = sorted({round(ln.size * 2) / 2 for ln in sized})
    allowed = max(_HEADING_MAX_LINES * len(kept), _HEADING_MIN_ALLOWED)
    while len(classes) > 1 and len(sized) > allowed:
        smallest = classes.pop(0)
        sized = [ln for ln in sized if round(ln.size * 2) / 2 != smallest]
    ranks = sorted({round(ln.size * 2) / 2 for ln in sized}, reverse=True)[:_MAX_LEVELS - 1]
    for ln in sized:
        r = round(ln.size * 2) / 2
        ln.level = (ranks.index(r) + 1) if r in ranks else len(ranks)
    for ln in bolded:
        ln.level = min(len(ranks) + 1, _MAX_LEVELS)
    return sum(1 for ln in kept if ln.level)


def _typical_pitch(lines: List[_Line]) -> float:
    """Median top-to-top distance between consecutive lines going DOWN the page — the body's line
    spacing. Glyph boxes are too tight to measure paragraph gaps from directly (measured: a 10 pt
    body line's box is ~7 pt tall on a 13 pt pitch), so gaps are judged against this instead."""
    pitches = sorted(p.top - n.top for p, n in zip(lines, lines[1:])
                     if p.top is not None and n.top is not None and p.top - n.top > 0.5)
    return pitches[len(pitches) // 2] if pitches else 0.0


def _new_paragraph(prev: _Line, ln: _Line, pitch: float) -> bool:
    """A paragraph break between two consecutive lines on one page: a jump noticeably wider than
    the page's usual line spacing, or a jump back UP the page (a new column or text box)."""
    if prev.top is None or ln.top is None or not pitch:
        return False
    step = prev.top - ln.top
    return step > 1.45 * pitch or step < -0.5 * max(ln.size, 1.0)


def _assemble(pages: List[List[_Line]]):
    """Build the text, page spans and heading sections from the marked lines."""
    out: List[str] = []
    length = 0
    page_spans: List[Tuple[int, int, int]] = []
    headings: List[Tuple[int, str, int, int]] = []    # (start, text, level, page)

    def emit(s: str) -> None:
        nonlocal length
        out.append(s)
        length += len(s)

    prev: Optional[_Line] = None
    for lines in pages:
        kept = [ln for ln in lines if not ln.drop]
        if not kept:
            continue
        page_no = kept[0].page
        pitch = _typical_pitch(kept)
        first = True
        for ln in kept:
            text = ln.text
            if prev is not None:
                if first:
                    # Across a page break only a sentence that visibly continues ("... the" /
                    # "next words") stays one paragraph; anything else starts a new one.
                    para = bool(ln.level or prev.level or not text[:1].islower()
                                or prev.text.rstrip().endswith((".", "!", "?", ":")))
                else:
                    para = bool(ln.level or prev.level or _new_paragraph(prev, ln, pitch))
                if ln.level and prev.level == ln.level and not first:
                    # A heading wrapped onto a second line: same line of thought, one break.
                    para = False
                if para:
                    emit("\n\n")
                elif out and out[-1].endswith("-") and len(out[-1]) > 1 \
                        and out[-1][-2].isalpha() and text[:1].islower():
                    # "exam-" / "ple" -> "example": undo end-of-line hyphenation inside a
                    # paragraph. The stored text is OURS (this function builds it), so dropping the
                    # hyphen shifts nothing a citation already points at.
                    out[-1] = out[-1][:-1]
                    length -= 1
                else:
                    emit("\n")
            if first:
                start = length
                first = False
            if ln.level:
                headings.append((length, text, ln.level, page_no))
            ln.offset = length
            emit(text)
            prev = ln
        page_spans.append((start, length, page_no))
    text = "".join(out)
    if page_spans:
        # The last page owns any trailing text; spans tile [0, len(text)) with no gaps so every
        # character resolves to a page.
        s, _e, p = page_spans[-1]
        page_spans[-1] = (s, len(text), p)
        tiled = []
        cursor = 0
        for s, e, p in page_spans:
            tiled.append((cursor, e, p))
            cursor = e
        page_spans = tiled
    headings = _merge_wrapped_headings(text, headings)
    secs = _page_walls(text, _sections(text, headings), page_spans)
    return text, page_spans, _split_side_blocks(text, secs, page_spans)


# ── side-by-side regions ─────────────────────────────────────────────────────────────────────────
# A slide or report page often holds a numeric table BESIDE a list or a note. PDFium reads them
# out one after the other, separated only by a vertical gap, and the chunker (which knows headings,
# not layout) filed the list under the table — and under whatever heading the previous page left
# open — so a plain-language question landed on the prose and never on the list. A numeric block
# next to a non-numeric block is therefore its own chunk wall, headed by the block's own first
# line (its caption: "Retail Brands", "Income statement").
_NUM_TOKEN = re.compile(r"^\(?-?[$€£]?\d[\d,]*(\.\d+)?%?\)?[mkMK]?$")
_PERIOD_TOKEN = re.compile(r"^(FY|CY|Q[1-4]|H[12]|TTM|LTM|YTD)?'?\d{2,4}[AEBF]?$|^(FY|CY|TTM|LTM|YTD)$",
                           re.IGNORECASE)
_CAPTION_MAX_CHARS = 60
_CAPTION_MAX_WORDS = 8
_MIN_SIDE_CHARS = 100


def _numeric_line(line: str) -> bool:
    toks = line.split()
    if len(toks) < 2:
        return False
    nums = sum(1 for t in toks if _NUM_TOKEN.match(t) or _PERIOD_TOKEN.match(t))
    return nums >= 3 and nums / len(toks) >= 0.4


def _block_kind(block: str) -> str:
    """"table" when most of a block's lines are rows of figures (at least three of them), else "text"."""
    lines = [ln for ln in block.split("\n") if ln.strip()]
    if len(lines) >= 3 and sum(1 for ln in lines if _numeric_line(ln)) / len(lines) >= 0.6:
        return "table"
    return "text"


def _caption_of(block: str) -> str:
    """A block's own title: its first line, when that is a short label rather than a sentence."""
    lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
    if len(lines) < 2:
        return ""
    first = lines[0]
    if len(first) > _CAPTION_MAX_CHARS or len(first.split()) > _CAPTION_MAX_WORDS \
            or first.endswith((".", ";", ",")) or _numeric_line(first) \
            or sum(1 for t in first.split() if any(ch.isdigit() for ch in t)) >= 2:
        return ""
    return first


# A page of a slide deck or a form is a unit; a page of a book is not. In a document whose pages hold
# little text (the median is under this) a page that starts a NEW paragraph is a chunk wall too, so
# a chunk never mixes the foot of one slide with the head of the next — which is what put a row on
# page 12 under a citation to page 11. A sentence that continues across the break still does not
# get a wall (the extractor only starts a new paragraph at a page top when it does not continue).
_DECK_MEDIAN_PAGE_CHARS = 2500
_MIN_PAGE_PIECE = 200


def _page_walls(text: str, sections: List[Section],
                page_spans: List[Tuple[int, int, int]]) -> List[Section]:
    if len(page_spans) < 2:
        return sections
    sizes = sorted(e - s for s, e, _p in page_spans)
    if sizes[len(sizes) // 2] >= _DECK_MEDIAN_PAGE_CHARS:
        return sections
    cuts = [(s, p) for s, _e, p in page_spans[1:] if text[s:s + 2] == "\n\n"]
    if not cuts:
        return sections
    out: List[Section] = []
    changed = False
    for sec in sections or [Section(start=0, end=len(text), heading="", level=0)]:
        inside, last = [], sec.start
        for s0, p0 in cuts:
            c = s0 + 2
            # no wall that would leave a stub (a divider slide, a title-only page) on either side
            if sec.start < c < sec.end and c - last >= _MIN_PAGE_PIECE \
                    and sec.end - c >= _MIN_PAGE_PIECE:
                inside.append((c, p0))
                last = c
        if not inside:
            out.append(sec)
            continue
        changed = True
        edges = [(sec.start, sec.page)] + inside
        for i, (a, pg) in enumerate(edges):
            b = edges[i + 1][0] if i + 1 < len(edges) else sec.end
            out.append(Section(start=a, end=b, heading=sec.heading, level=sec.level,
                               page=pg if pg is not None else sec.page))
    return out if (sections or changed) else []


def _split_side_blocks(text: str, sections: List[Section],
                       page_spans: List[Tuple[int, int, int]]) -> List[Section]:
    """Split a section at the borders between a figures-table block and a non-table block."""
    import bisect
    out: List[Section] = []
    starts = [sp[0] for sp in page_spans]

    def page_at(off: int) -> Optional[int]:
        if not page_spans:
            return None
        return page_spans[max(0, bisect.bisect_right(starts, off) - 1)][2]

    changed = False
    for sec in sections or [Section(start=0, end=len(text), heading="", level=0)]:
        body = text[sec.start:sec.end]
        if "\n\n" not in body:
            out.append(sec)
            continue
        blocks = []                      # (start, end, kind) as absolute offsets
        pos = 0
        for part in body.split("\n\n"):
            if part.strip():
                a = sec.start + pos
                blocks.append([a, a + len(part), _block_kind(part)])
            pos += len(part) + 2
        if not any(b[2] == "table" for b in blocks) or all(b[2] == "table" for b in blocks):
            out.append(sec)
            continue
        # A short label directly above a table ("Inventories") belongs to the table, not to the text.
        for k in range(len(blocks) - 1):
            if blocks[k][2] == "text" and blocks[k + 1][2] == "table" \
                    and blocks[k][1] - blocks[k][0] <= _CAPTION_MAX_CHARS:
                blocks[k][2] = "table"
        merged: List[list] = []          # consecutive blocks of one kind are one piece
        for b in blocks:
            if merged and merged[-1][2] == b[2]:
                merged[-1][1] = b[1]
            else:
                merged.append(list(b))
        # A stub is not a chunk: a piece under _MIN_SIDE_CHARS joins its neighbour (the one before,
        # or the one after for the first piece), so splitting never leaves a one-line chunk behind.
        k = 0
        while len(merged) > 1 and k < len(merged):
            if merged[k][1] - merged[k][0] >= _MIN_SIDE_CHARS:
                k += 1
                continue
            if k > 0:
                merged[k - 1][1] = merged[k][1]
                del merged[k]
            else:
                merged[1][0] = merged[0][0]
                del merged[0]
            k = 0
        if len(merged) < 2:
            out.append(sec)
            continue
        changed = True
        out.append(Section(start=sec.start, end=merged[1][0], heading=sec.heading, level=sec.level,
                           page=sec.page))
        for i, (a, b, _kind) in enumerate(merged[1:], start=1):
            end = merged[i + 1][0] if i + 1 < len(merged) else sec.end
            cap = _caption_of(text[a:b])
            out.append(Section(start=a, end=end, heading=cap, level=(sec.level or 0) + 1,
                               page=page_at(a) or sec.page))
    # A document with no sections at all stays that way unless a split was actually made.
    return out if (sections or changed) else []


def _sections(text: str, headings) -> List[Section]:
    """Heading sections as a flat ordered partition, shaped so they do not over-segment.

    Sections are CHUNK WALLS (chunk_spans_structured never lets a chunk straddle one), so every
    heading that becomes a Section also becomes at least one chunk. Taken literally, a report with
    a heading every few lines — measured: 101 headings in a 14-page report — becomes a hundred
    tiny chunks, each too short to embed meaningfully. Two rules keep the structure without that:

    1. A heading with NO BODY before the next heading (a chapter title directly followed by its
       first sub-heading) becomes a ZERO-LENGTH section at its own position, and the next section
       is extended back to cover its text. It still nests — `heading_paths` sorts it first and
       pushes it as the ancestor — so the child's path reads "Chapter > Sub-heading", and there is
       no one-line chunk holding only "Chapter".
    2. A section shorter than `_MIN_SECTION_CHARS` absorbs the following sections of the same or
       deeper level until it is long enough, keeping its OWN heading. The absorbed headings stay in
       the chunk text (they are still searchable); only their wall is gone."""
    n = len(headings)
    if not n:
        return []
    starts = [h[0] for h in headings]
    ends = [starts[i + 1] if i + 1 < n else len(text) for i in range(n)]
    # Rule 1: bodyless headings collapse to zero length; the next section starts where they did.
    zero = [False] * n
    for i in range(n - 1):
        body = text[headings[i][0] + len(headings[i][1]):ends[i]]
        if len(body.strip()) < _MIN_BODY_CHARS:
            zero[i] = True
            starts[i + 1] = starts[i]
            ends[i] = starts[i]
    out: List[Section] = []
    i = 0
    while i < n:
        h = headings[i]
        if zero[i]:
            out.append(Section(start=starts[i], end=starts[i], heading=h[1], level=h[2], page=h[3]))
            i += 1
            continue
        start, end = starts[i], ends[i]
        j = i + 1
        # Rule 2: grow a short section over following same-or-deeper sections.
        while end - start < _MIN_SECTION_CHARS and j < n and not zero[j] \
                and headings[j][2] >= h[2]:
            end = ends[j]
            j += 1
        out.append(Section(start=start, end=end, heading=h[1], level=h[2], page=h[3]))
        i = j
    return out


def _merge_wrapped_headings(text: str, headings):
    """A heading that wraps onto a second line is ONE heading: merge adjacent same-level headings
    separated only by whitespace in the text (so "Master Services" / "Agreement" -> one)."""
    merged = []
    for h in headings:
        if merged:
            p = merged[-1]
            between = text[p[0] + len(p[1]):h[0]]
            if p[2] == h[2] and p[3] == h[3] and not between.strip() and len(p[1]) < 80:
                merged[-1] = (p[0], p[1] + " " + h[1], p[2], p[3])
                continue
        merged.append(h)
    return merged


def _table_caption(table: dict, sections: List[Section]) -> str:
    """The nearest heading above a table's first cell — what names it when the page does not."""
    offs = [sp[0] for sps in table.get("spans") or [] for sp in sps or [] if sp]
    if not offs:
        return ""
    at = min(offs)
    best = ""
    for sec in sorted(sections, key=lambda x: x.start):
        if sec.start > at:
            break
        if (sec.heading or "").strip():
            best = sec.heading.strip()
    return " ".join(best.split())[:200]


def _extract_pdfium(data: bytes, filename: str) -> ExtractedDoc:
    import pypdfium2 as pdfium

    try:
        pdf = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as e:
        if "password" in str(e).lower():
            raise _locked() from e
        raise
    try:
        n_pages = len(pdf)
        pages: List[List[_Line]] = []
        images = 0
        page_images: List[int] = []
        heights: List[float] = []
        annotated: List[int] = []
        for i in range(n_pages):
            page = pdf[i]
            try:
                heights.append(float(page.get_size()[1]) or 1.0)
                lines = _page_lines(page, i + 1)
                n_img = 0
                try:
                    n_img = sum(1 for obj in page.get_objects()
                                if obj.type == pdfium.raw.FPDF_PAGEOBJ_IMAGE)
                except Exception:  # noqa: BLE001
                    pass
                images += n_img
                page_images.append(n_img)
                if pdfium.raw.FPDFPage_GetAnnotCount(page) > 0:
                    annotated.append(i)
            finally:
                page.close()
            pages.append(lines)
        # A page with NO text layer is a scan (or a picture of a page): read it with OCR when this
        # machine can. Only those pages — a text layer, when present, is always the better source.
        ocr_meta, ocr_read = _ocr_empty_pages(data, pages, heights, page_images)
        warnings = _add_annotations(data, pages, heights, annotated) if annotated else []
        empty_pages = sum(1 for lines in pages if not lines)
        removed = _mark_running(pages)
        n_headings = _assign_levels([ln for p in pages for ln in p])
        text, page_spans, sections = _assemble(pages)
        tables = []
        if _tables_enabled():
            from ..tabular.pdf_tables import detect
            try:
                tables = detect([ln for p in pages for ln in p],
                                filename.rsplit("/", 1)[-1].rsplit(".", 1)[0])
                # A line merged into its predecessor by de-hyphenation moved; a table whose cell
                # text is not where its span says is not trusted.
                tables = [t for t in tables if all(
                    sp is None or text[sp[0]:sp[1]] == str(v)
                    for row, sps in zip(t["rows"], t["spans"]) for v, sp in zip(row, sps))]
                for t in tables:
                    cap = _table_caption(t, sections)
                    if cap and cap not in (t.get("caption") or ""):
                        # the heading often states what the table's own title does not ("$000s")
                        t["caption"] = f"{cap} \u00b7 {t['caption']}"[:200] if t.get("caption") else cap
            except Exception:  # noqa: BLE001 — best effort: the text is what matters
                tables = []
    finally:
        pdf.close()
    version = getattr(getattr(pdfium, "version", None), "PYPDFIUM_INFO", None)
    meta = {"pages": n_pages, "pages_without_text": empty_pages,
            "assets": images, "assets_read": ocr_read,
            "headings": len(sections), "heading_lines": n_headings,
            "running_lines_removed": removed}
    if ocr_meta is not None:
        meta["ocr"] = ocr_meta
    if tables:
        meta["tables_found"] = len(tables)
    if warnings:
        meta["warnings"] = warnings[:10]
    layout = [{"page": ln.page, "start": ln.offset, "end": ln.offset + len(ln.text),
               "bbox": ln.bbox, "conf": ln.conf}
              for lines in pages for ln in lines
              if ln.bbox is not None and ln.offset is not None and not ln.drop]
    return ExtractedDoc(
        text=text, sections=sections, page_spans=page_spans,
        parser="pypdfium2", parser_version=f"{version or '?'}+{PDF_LAYOUT_REV}", meta=meta, layout=layout,
        tables=tables)


def _locked():
    from .base import NotReadable
    return NotReadable("the PDF is password-protected — open it, remove the password (or print it "
                       "to a new PDF) and import that", "encrypted")


def _add_annotations(data: bytes, pages: List[List[_Line]], heights: List[float],
                     annotated: List[int]) -> List[str]:
    """What is filled into a form or typed on top of a page is not in the page's text layer. Each
    such value is added as a line where it sits on the page: "[form field] ...", "[note] ...".
    Returns a warning per page that could not be read. A second handle, because reading a field
    needs the form environment set up before the page is loaded."""
    import pypdfium2 as pdfium
    warnings: List[str] = []
    pdf = pdfium.PdfDocument(data)
    try:
        try:
            pdf.init_forms()
        except Exception:  # noqa: BLE001 - no form environment: notes are still read
            pass
        for i in annotated:
            try:
                page = pdf[i]
                try:
                    found = _page_annotations(pdfium.raw, pdf, page)
                finally:
                    page.close()
            except Exception:  # noqa: BLE001
                warnings.append(f"the form fields and notes on page {i + 1} could not be read")
                found = [(0.0, 0.0, "[the form fields and notes on this page could not be read]")]
            for top, bottom, text in sorted(found, key=lambda f: -f[0]):
                lines = pages[i]
                at = next((k for k, ln in enumerate(lines)
                           # a line on the same row (its label) stays ahead of the value
                           if ln.top is not None and ln.bottom is not None and (ln.top + ln.bottom) / 2 < bottom), len(lines))
                lines.insert(at, _Line(page=i + 1, text=text, size=0.0, bold=False, top=top,
                                       bottom=bottom, page_height=heights[i]))
    finally:
        pdf.close()
    return warnings


def _page_annotations(raw, pdf, page) -> list:
    """[(top, bottom, line)] for one page's filled fields and typed notes."""
    import ctypes
    out = []
    form = pdf.formenv

    def string(call, *args) -> str:
        size = call(*args, None, 0)
        if size <= 2:
            return ""
        buf = ctypes.create_string_buffer(size)
        call(*args, ctypes.cast(buf, ctypes.POINTER(raw.FPDF_WCHAR)), size)
        return normalize_text(buf.raw[:size - 2].decode("utf-16-le", "replace")).strip()

    for k in range(raw.FPDFPage_GetAnnotCount(page)):
        annot = raw.FPDFPage_GetAnnot(page, k)
        if not annot:
            continue
        try:
            if raw.FPDFAnnot_GetFlags(annot) & (raw.FPDF_ANNOT_FLAG_HIDDEN | raw.FPDF_ANNOT_FLAG_NOVIEW):
                continue
            kind = raw.FPDFAnnot_GetSubtype(annot)
            text = ""
            if kind == raw.FPDF_ANNOT_FREETEXT:
                said = string(raw.FPDFAnnot_GetStringValue, annot, b"Contents")
                text = f"[note] {said}" if said else ""
            elif kind == raw.FPDF_ANNOT_WIDGET and form is not None:
                field = raw.FPDFAnnot_GetFormFieldType(form, annot)
                if field in (raw.FPDF_FORMFIELD_CHECKBOX, raw.FPDF_FORMFIELD_RADIOBUTTON):
                    ticked = raw.FPDFAnnot_IsChecked(form, annot)
                    if ticked or field == raw.FPDF_FORMFIELD_CHECKBOX:
                        text = f"[form field] [{'x' if ticked else ' '}]"
                elif field not in (raw.FPDF_FORMFIELD_PUSHBUTTON, raw.FPDF_FORMFIELD_SIGNATURE):
                    value = string(raw.FPDFAnnot_GetFormFieldValue, form, annot)
                    text = f"[form field] {value}" if value else ""
            if not text:
                continue
            rect = raw.FS_RECTF()
            if not raw.FPDFAnnot_GetRect(annot, ctypes.byref(rect)):
                rect.top = rect.bottom = 0.0
            out.append((max(rect.top, rect.bottom), min(rect.top, rect.bottom),
                        " ".join(text.split())))
        finally:
            raw.FPDFPage_CloseAnnot(annot)
    return out


def _ocr_empty_pages(data: bytes, pages: List[List[_Line]], heights: List[float],
                     page_images: List[int]):
    """Fill every text-less page with OCR'd lines, in place. Returns (meta, assets_read).

    OCR lines get `size = 0` ("unknown"), which keeps them out of heading detection — a glyph box
    height is not a font size, and guessing one would invent headings on every scan. Their
    vertical position IS real, so running-header removal and paragraph breaks still work on them.
    Boxes are normalised with a top-left origin; `top`/`bottom` are converted to the PDF's own
    y-up points so they mean the same thing as a text-layer line's."""
    from . import ocr

    empty = [i + 1 for i, lines in enumerate(pages) if not lines]
    # A page whose text layer decodes to garbage (bad font encoding) is "read" but useless: OCR it
    # too, and keep whichever reading is the more text-like.
    garbled = [i + 1 for i, lines in enumerate(pages)
               if lines and ocr.is_garbled("\n".join(ln.text for ln in lines))]
    if not empty and not garbled:
        return None, 0
    try:
        result = ocr.run_pdf(data, empty, garbled,
                             {p: "\n".join(ln.text for ln in pages[p - 1]) for p in garbled})
    except ocr.OcrUnavailable as e:
        return _with_garbled(ocr.summary(None, [], status_="unavailable", reason=str(e)), garbled), 0
    except ocr.OcrFailed as e:
        return _with_garbled(ocr.summary(None, [], status_="failed", reason=str(e)), garbled), 0
    read = 0
    done = []
    replaced = []
    for p in result.pages:
        idx = p.page - 1
        if not (0 <= idx < len(pages)) or not p.lines:
            continue
        if pages[idx]:
            if p.page not in garbled or not ocr.ocr_is_better(
                    "\n".join(ln.text for ln in p.lines),
                    "\n".join(ln.text for ln in pages[idx])):
                continue
            replaced.append(p.page)
        h = heights[idx]
        pages[idx] = [
            _Line(page=p.page, text=normalize_text(ln.text).strip(), size=0.0, bold=False,
                  top=(1.0 - ln.bbox[1]) * h, bottom=(1.0 - ln.bbox[1] - ln.bbox[3]) * h,
                  page_height=h, bbox=ln.bbox, conf=ln.conf)
            for ln in p.lines]
        read += page_images[idx]
        done.append(p.page)
    return _with_garbled(ocr.summary(result, done), garbled, replaced), read


def _with_garbled(meta: dict, garbled: List[int], replaced: Optional[List[int]] = None) -> dict:
    """Record which pages had an unreadable text layer and which of those OCR replaced (counts +
    a bounded page list — the ocr meta block is size-capped)."""
    if garbled:
        meta["garbled_pages"] = len(garbled)
        meta["garbled_replaced"] = len(replaced or [])
        meta["garbled_page_list"] = list(garbled)[:40]
    return meta


# ── pypdf fallback (unchanged behaviour) ─────────────────────────────────────────────────────────

def _extract_pypdf(data: bytes, filename: str) -> ExtractedDoc:
    """The original reader: one Section per page, headed "Page N". Kept so an install without
    pypdfium2 still reads PDFs exactly as before — plus OCR for text-less pages (2.1), because
    this is the reader a build WITHOUT PDFium ships, and a scan must not be refused there either
    (measured: the frozen app shipped without pypdfium2 until 2.1, so this path was the real one)."""
    import io
    import pypdf
    reader = pypdf.PdfReader(io.BytesIO(data))
    if reader.is_encrypted and not reader.decrypt(""):
        raise _locked()
    texts: List[str] = []
    page_images: List[int] = []
    images = 0
    for page in reader.pages:
        try:
            page_text = page.extract_text() or ""
        except Exception:
            page_text = ""
        # Normalize per-page BEFORE it contributes to any offset — see office.py for why: an
        # offset recorded against pre-normalization text silently drifts once normalize_text
        # changes the string's length (BOM strip, \r\n -> \n).
        texts.append(normalize_text(page_text))
        try:
            n_img = len(page.images)
        except Exception:
            n_img = 0
        images += n_img
        page_images.append(n_img)
    ocr_meta, ocr_read, ocr_lines = _ocr_pypdf_pages(data, texts, page_images)
    parts: List[str] = []
    sections: List[Section] = []
    layout: List[dict] = []
    empty_pages = 0
    for n, page_text in enumerate(texts, start=1):
        start = sum(len(p) for p in parts)
        if n in ocr_lines:
            offset = start
            joined = []
            for i, ln in enumerate(ocr_lines[n]):
                if i:
                    offset += 1
                layout.append({"page": n, "start": offset, "end": offset + len(ln.text),
                               "bbox": ln.bbox, "conf": ln.conf})
                offset += len(ln.text)
                joined.append(ln.text)
            page_text = "\n".join(joined)
        if not page_text.strip():
            empty_pages += 1
        parts.append(page_text + "\n")
        sections.append(Section(start=start, end=sum(len(p) for p in parts),
                                heading=f"Page {n}", level=1, page=n))
    text = "".join(parts)
    meta = {"pages": len(reader.pages), "pages_without_text": empty_pages,
            "assets": images, "assets_read": ocr_read}
    if ocr_meta is not None:
        meta["ocr"] = ocr_meta
    return ExtractedDoc(
        text=text, sections=[s for s in sections if s.start < len(text)],
        parser="pypdf", parser_version=getattr(pypdf, "__version__", "?"), meta=meta,
        layout=layout)


def _ocr_pypdf_pages(data: bytes, texts: List[str], page_images: List[int]):
    """OCR the text-less pages for the pypdf reader. Returns (meta, assets_read, {page: lines})."""
    from . import ocr

    empty = [i + 1 for i, t in enumerate(texts) if not t.strip()]
    garbled = [i + 1 for i, t in enumerate(texts) if t.strip() and ocr.is_garbled(t)]
    if not empty and not garbled:
        return None, 0, {}
    try:
        result = ocr.run_pdf(data, empty, garbled, {p: texts[p - 1] for p in garbled})
    except ocr.OcrUnavailable as e:
        return _with_garbled(ocr.summary(None, [], status_="unavailable", reason=str(e)), garbled), 0, {}
    except ocr.OcrFailed as e:
        return _with_garbled(ocr.summary(None, [], status_="failed", reason=str(e)), garbled), 0, {}
    lines = {}
    replaced = []
    for p in result.pages:
        if not p.lines:
            continue
        if p.page in empty:
            lines[p.page] = p.lines
        elif p.page in garbled and ocr.ocr_is_better(
                "\n".join(ln.text for ln in p.lines), texts[p.page - 1]):
            lines[p.page] = p.lines
            replaced.append(p.page)
    read = sum(page_images[p - 1] for p in lines if p in empty and 0 < p <= len(page_images))
    return _with_garbled(ocr.summary(result, sorted(lines)), garbled, replaced), read, lines
