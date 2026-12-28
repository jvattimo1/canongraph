"""Tier 1 — Office formats via pure-Python libraries. No native code, so they package cleanly
under PyInstaller for the desktop app.

Every extractor here reports `assets` (embedded images/figures found) and `assets_read` (always
0 — none of these does OCR). That is the honest claim: the caller's `extraction_meta` warning
then fires for a document whose figures were never read, which is exactly the failure mode that
motivated the coverage check (an 8-page PDF whose entire technology stack lived in one diagram).
"""
import io
import re
from typing import List, Optional

from ..tabular.extract import _is_header, raw_table
from .base import ExtractedDoc, Section, normalize_text


# The revision of the Word / PowerPoint / Excel readers (chunk walls, headings, pages, table
# titles and headers). It rides in `parser_version` ("1.1.2+cg47"), which is what lets ingest tell
# "same file, read by an older reader" from "already current": dropping the file again re-indexes
# it instead of being swallowed as unchanged. Bump it when a reader's OUTPUT changes.
OFFICE_LAYOUT_REV = "cg103q"   # q: tracked insertions, notes, comments, diagrams. p: cells shown in thousands. s1a (n): bumped when number reading changed (a thousands dot, a reference): a re-dropped file is read again
_OFFICE_PARSERS = ("python-docx", "python-pptx", "openpyxl", "cg-xlsb", "cg-xls")


def versioned(version: str) -> str:
    return f"{version}+{OFFICE_LAYOUT_REV}"


def parser_is_stale(parser, parser_version) -> bool:
    """True for a stored Word / PowerPoint / Excel version read before the current revision."""
    return parser in _OFFICE_PARSERS and not str(parser_version or "").endswith(
        "+" + OFFICE_LAYOUT_REV)


def _docx_table_lines(table, depth: int = 0) -> List[str]:
    """One line per row, cells joined by ` | `, recursing into nested tables.

    Merged cells repeat in python-docx's `row.cells`, so a merged value appears once per column it
    spans. That is deliberate: repeating a value the document really shows is a far smaller sin
    than dropping one, and this function exists because dropping was the bug."""
    lines: List[str] = []
    if depth > 4:                  # pathological nesting; the outer levels are already captured
        return lines
    for row in table.rows:
        try:
            cells = list(row.cells)
        except (IndexError, ValueError):        # malformed grid — skip the row, keep the table
            continue
        values = [normalize_text(c.text).replace("\n", " ").strip() for c in cells]
        if any(values):
            lines.append(" | ".join(values))
        for c in cells:
            for nested in getattr(c, "tables", []):
                lines.extend(_docx_table_lines(nested, depth + 1))
    return lines


# A cell that states a value rather than labels a column: no letters at all ("2014", "21%",
# "$1.2M", "12/03/2025"), optionally with a currency word/scale suffix.
_VALUE_LIKE = re.compile(r"^\W*(?:[A-Z]{3}\s*)?[\d.,/:\-\s%]+\s*(?:[kKmMbB]n?|bn|mm|%)?\W*$")


def _cell_text(cell) -> str:
    return normalize_text(cell.text).replace("\n", " ").strip()


class _TextSink:
    """Append-only text with a running length, so every cell's span is recorded against the exact
    string that ends up in `text` (no O(n^2) re-measuring)."""

    def __init__(self, parts: List[str], length: int = 0):
        self.parts = parts
        self.length = length

    def add(self, s: str) -> tuple:
        a = self.length
        self.parts.append(s)
        self.length += len(s)
        return a, self.length


def _table_rows_out(sink: "_TextSink", rows: List[List[str]], nested=None):
    """Write table rows as ` | `-joined lines (the text search and prose extraction always saw)
    and return `(values, spans, source row numbers)` for the rows that had any value. `nested`
    (row index -> extra text lines) is written right after its row, as before."""
    vals_out, spans_out, src = [], [], []
    for ri, values in enumerate(rows, start=1):
        if any(values):
            spans = []
            for k, v in enumerate(values):
                if k:
                    sink.add(" | ")
                a, b = sink.add(v)
                spans.append((a, b) if v else None)
            sink.add("\n")
            vals_out.append(values)
            spans_out.append(spans)
            src.append(ri)
        for line in (nested or {}).get(ri, []):
            sink.add(line + "\n")
    return vals_out, spans_out, src


def _raw_from_rows(name: str, vals, spans, src, *, page=None) -> Optional[dict]:
    """A RawTable when the FIRST written row reads as a header (>= 2 text cells) and a body
    follows — the same conservative rule a spreadsheet sheet gets (canongraph/tabular/extract.py).
    A key/value grid with no header row stays text. Every Word/PowerPoint cell is a string, so the
    header must also read as LABELS: each filled cell has a letter and is not a number, amount,
    percentage or date ("Founded | 2014" is a key/value row, not a header)."""
    if len(vals) < 2 or not _is_header(vals[0]):
        return None
    if any(v and _VALUE_LIKE.match(v) for v in vals[0]):
        return None
    return raw_table(name, vals[0], vals[1:], spans[1:], src_rows=src[1:], header_row=src[0],
                     page=page)


def _short_caption(text: str, limit: int = 200) -> str:
    return " ".join(str(text or "").split())[:limit]


def _label_like(text: str) -> bool:
    """A paragraph that can caption a table: short, and a label rather than a sentence."""
    t = " ".join(text.split())
    return 0 < len(t) <= 100 and not t.endswith((".", ";", ",")) and len(t.split()) <= 14


def _docx_blocks(d):
    """The document body IN ORDER, as ("p", Paragraph) / ("tbl", Table).

    `d.paragraphs` skips paragraphs inside tables, which is how a DOCX whose numbers live in a
    table extracted clean-looking prose with the table silently gone — the same shape as the
    diagram-only PDF this branch exists to catch, on the format where tables carry the numbers.
    Walking the body elements is also what keeps the table text IN PLACE, so a heading's span still
    covers the table that belongs to it rather than drifting past it."""
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    for child in d.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            yield "p", Paragraph(child, d)
        elif tag == "tbl":
            yield "tbl", Table(child, d)


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_GONE = {_W + "del", _W + "moveFrom",           # tracked deletions; a text box's second (VML) copy
         "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"}
_WRAPPERS = {_W + t for t in ("ins", "moveTo", "smartTag", "customXml", "fldSimple")}
_PROPS = {_W + "smartTagPr", _W + "customXmlPr", _W + "fldData"}


def _as_read(root) -> None:
    """Change the XML in place to what a reader of the finished document sees: tracked deletions
    gone, tracked insertions and content controls unwrapped (python-docx looks only at a
    paragraph's own runs, so it skipped them), a ticked box or a picked entry written as text.
    A part with none of these is left as it is."""
    picked = False                       # between a drop-down's field code and its end: the entry again
    for el in list(root.iter()):
        tag, parent = el.tag, el.getparent()
        if parent is None:
            continue
        if picked and tag == _W + "t":
            parent.remove(el)
            continue
        if tag in _GONE:
            parent.remove(el)
        elif tag == _W + "sdt":
            content = el.find(_W + "sdtContent")
            # an unfilled control shows its prompt ("Click here to enter a date"): not a value
            empty = el.find(f"{_W}sdtPr/{_W}showingPlcHdr") is not None
            _unwrap(el, [] if content is None or empty else list(content))
        elif tag in _WRAPPERS:
            _unwrap(el, [c for c in el if c.tag not in _PROPS])
        elif tag == _W + "fldChar":
            if el.get(_W + "fldCharType") == "end":
                picked = False
            shown = _form_value(el.find(_W + "ffData"))
            picked = picked or bool(shown)
            if shown:
                t = parent.makeelement(_W + "t", {})
                t.text = shown
                el.addnext(t)


def _unwrap(el, children) -> None:
    for c in children:
        el.addprevious(c)
    el.getparent().remove(el)


def _on(el) -> bool:
    return el is not None and el.get(_W + "val") not in ("0", "false", "off")


def _form_value(ff) -> str:
    """What an old-style form check box or drop-down shows (a text field keeps its own text)."""
    if ff is None:
        return ""
    box = ff.find(_W + "checkBox")
    if box is not None:
        state = box.find(_W + "checked")
        if state is None:
            state = box.find(_W + "default")
        return "[x]" if _on(state) else "[ ]"
    drop = ff.find(_W + "ddList")
    if drop is None:
        return ""
    entries = [e.get(_W + "val") or "" for e in drop.findall(_W + "listEntry")]
    picked = drop.find(_W + "result")
    if picked is None:
        picked = drop.find(_W + "default")
    try:
        return entries[int(picked.get(_W + "val")) if picked is not None else 0]
    except (IndexError, ValueError, TypeError):
        return ""


_PAGE_ONLY = re.compile(r"^\W*(page\s*)?\d{1,4}(\s*(of|/)\s*\d{1,4})?\W*$", re.IGNORECASE)


class _DocxExtras:
    """The text of a Word file that is not in the body: footnotes, endnotes, comments, text boxes,
    headers and footers. Each line says what it is, in brackets."""

    def __init__(self, d):
        self.d = d
        self.warnings: List[str] = []
        self.footnote = self._notes("footnotes", "footnote")
        self.endnote = self._notes("endnotes", "endnote")
        self.comment = self._notes("comments", "comment")
        self.used: set = set()
        self.boxes = 0

    def _root(self, part):
        from docx.oxml import parse_xml
        root = getattr(part, "_element", None)
        if root is None:
            root = parse_xml(part.blob)
        _as_read(root)
        return root

    def _paras(self, el) -> List[str]:
        from docx.text.paragraph import Paragraph
        out = []
        for p in el.iter(_W + "p"):
            t = " ".join(normalize_text(Paragraph(p, self.d).text).split())
            if t:
                out.append(t)
        return out

    def _failed(self, what: str) -> None:
        line = f"the {what} of this Word file could not be read"
        if line not in self.warnings:
            self.warnings.append(line)

    def _notes(self, rel_kind: str, tag: str) -> dict:
        out = {}
        try:
            for rel in self.d.part.rels.values():
                if rel.is_external or not rel.reltype.endswith("/" + rel_kind):
                    continue
                for n in self._root(rel.target_part).findall(_W + tag):
                    if n.get(_W + "type") in (None, "normal"):
                        text = " ".join(self._paras(n))
                        if text:
                            out[n.get(_W + "id")] = (n.get(_W + "author") or "", text)
        except Exception:                                      # noqa: BLE001
            self._failed(rel_kind)
        return out

    def _note(self, kind: str, key, lines: List[str]) -> None:
        got = getattr(self, kind).get(key)
        if got is None or (kind, key) in self.used:
            return
        self.used.add((kind, key))
        by = f" by {got[0]}" if kind == "comment" and got[0] else ""
        lines.append(f"[{kind}{by}] {got[1]}")

    def after(self, el) -> List[str]:
        """The lines to write after a paragraph or a table row: what it points at or anchors."""
        lines: List[str] = []
        for node in el.iter(_W + "footnoteReference", _W + "endnoteReference",
                            _W + "commentReference", _W + "txbxContent"):
            if node.tag == _W + "txbxContent":
                if node not in self.used:
                    self.used.add(node)
                    for inner in node.iter(_W + "txbxContent"):
                        self.used.add(inner)
                    lines.extend(f"[text box] {t}" for t in self._paras(node))
            else:
                self._note(node.tag[len(_W):-len("Reference")], node.get(_W + "id"), lines)
        return lines

    def tail(self) -> List[str]:
        """Once, at the end: comments the body never pointed at, then headers and footers."""
        lines: List[str] = []
        for key in self.comment:
            self._note("comment", key, lines)
        try:
            even = self.d.settings.odd_and_even_pages_header_footer if any(
                r.reltype.endswith("/settings") for r in self.d.part.rels.values()) else False
            seen = set()
            for sect in self.d.element.body.iter(_W + "sectPr"):
                first = _on(sect.find(_W + "titlePg"))
                for kind in ("header", "footer"):
                    for ref in sect.findall(_W + kind + "Reference"):
                        shown = ref.get(_W + "type")
                        if (shown == "first" and not first) or (shown == "even" and not even):
                            continue
                        rid = ref.get("{http://schemas.openxmlformats.org/officeDocument/2006/"
                                      "relationships}id")
                        for t in self._paras(self._root(self.d.part.related_parts[rid])):
                            line = f"[{kind}] {t}"
                            if line not in seen and not _PAGE_ONLY.match(t):
                                seen.add(line)
                                lines.append(line)
        except Exception:                                      # noqa: BLE001
            self._failed("headers and footers")
        return lines


def _page_breaks(el) -> tuple:
    """`(before, inside)` for a body element: page breaks Word recorded when it last laid the
    document out (`lastRenderedPageBreak`) or that the author inserted (`br type=page`,
    `pageBreakBefore`). `before` is True when the break precedes the element's first text (the
    element starts the new page); `inside` counts breaks that fall after text has begun (the next
    element starts the new page). A file never laid out by Word (generated) has neither, and then
    no page is claimed at all."""
    before, inside, seen_text = False, 0, False
    for node in el.iter():
        tag = node.tag
        if tag == _W + "pageBreakBefore":
            before = True
        elif tag == _W + "lastRenderedPageBreak" or (
                tag == _W + "br" and node.get(_W + "type") == "page"):
            if seen_text:
                inside += 1
            elif not before:
                before = True
            else:
                inside += 1
        elif tag == _W + "t" and (node.text or "").strip():
            seen_text = True
    return before, inside


def extract_docx(data: bytes, filename: str) -> ExtractedDoc:
    import docx
    from .archive import check_zip_limits
    check_zip_limits(data, "Word file")
    d = docx.Document(io.BytesIO(data))
    _as_read(d.element.body)
    extras = _DocxExtras(d)
    parts: List[str] = []
    length = 0                     # running len("".join(parts)) — offsets must not be O(n^2)
    sections: List[Section] = []
    pending: List[tuple] = []      # (offset, level, heading)
    paragraphs = tables = 0
    raw_tables: List[dict] = []
    last_para = ""                 # the paragraph just above the next table, if it reads as a label
    last_heading = ""
    page, page_marks = 1, [(0, 1)]   # (offset where a page starts, page): kept only if Word marked any
    carry = 0                        # page breaks that fall INSIDE the previous block
    saw_breaks = False
    for kind, block in _docx_blocks(d):
        brk_before, brk_inside = _page_breaks(block._element)
        if brk_before or brk_inside:
            saw_breaks = True
        if carry or brk_before:
            page += carry + (1 if brk_before else 0)
            page_marks.append((length, page))
        carry = brk_inside
        if kind == "tbl":
            tables += 1
            # CG 2.5: the same ` | ` lines as before (byte-identical text), now ALSO a structured
            # table with every cell's span, so the table mapper sees a Word table the way it sees
            # a sheet. Nested tables stay text only.
            rows, nested = [], {}
            for ri, row in enumerate(block.rows, start=1):
                try:
                    cells = list(row.cells)
                except (IndexError, ValueError):     # malformed grid — skip the row
                    continue
                rows.append([_cell_text(c) for c in cells])
                extra = []
                for c in cells:
                    for nt in getattr(c, "tables", []):
                        extra.extend(_docx_table_lines(nt, 1))
                extra.extend(extras.after(row._tr))
                if extra:
                    nested[len(rows)] = extra
            sink = _TextSink(parts, length)
            vals, spans, src = _table_rows_out(sink, rows, nested)
            length = sink.length
            t = _raw_from_rows(filename, vals, spans, src)
            if t is not None:
                # Title the table from what sits above it: a short label paragraph, else the
                # nearest heading. Without it every table in a Word file was "<file> (n)".
                cap = last_para or last_heading
                if cap:
                    t["caption"] = cap
                raw_tables.append(t)
            last_para = ""
            continue
        paragraphs += 1
        style = (block.style.name or "") if block.style is not None else ""
        # Normalize each fragment BEFORE it contributes to any offset: normalize_text can change
        # length (BOM strip, \r\n -> \n), and offsets must be recorded against the exact string
        # that ends up in `text`, not a pre-normalization draft of it.
        txt = normalize_text(block.text)
        if style.startswith("Heading") and txt.strip():
            last_heading, last_para = _short_caption(txt), ""
        elif txt.strip():
            last_para = _short_caption(txt) if _label_like(txt) else ""
        if style.startswith("Heading"):
            tail = style.replace("Heading", "").strip()
            level = int(tail) if tail.isdigit() else 1
            pending.append((length, level, txt.strip()))
        parts.append(txt + "\n")
        length += len(txt) + 1
        for line in extras.after(block._element):
            parts.append(line + "\n")
            length += len(line) + 1
    body_end = length
    tail = extras.tail() + [f"[{w}]" for w in extras.warnings]
    parts.extend(line + "\n" for line in tail)
    text = "".join(parts)
    for i, (start, level, heading) in enumerate(pending):
        end = pending[i + 1][0] if i + 1 < len(pending) else body_end
        sections.append(Section(start=min(start, len(text)), end=min(end, len(text)),
                                heading=heading, level=level))
    if tail and body_end < len(text):
        sections.append(Section(start=body_end, end=len(text), heading="Headers, footers and notes",
                                level=1))
    images = sum(1 for r in d.part.rels.values() if "image" in r.reltype)
    page_spans: List[tuple] = []
    if saw_breaks and text:
        marks = sorted({m[0]: m for m in page_marks}.values())      # one mark per offset
        for i, (off, pg) in enumerate(marks):
            end = marks[i + 1][0] if i + 1 < len(marks) else len(text)
            if end > off or i + 1 == len(marks):
                page_spans.append((off if i else 0, max(end, off), pg))
        if page_spans:
            page_spans[-1] = (page_spans[-1][0], len(text), page_spans[-1][2])
    return ExtractedDoc(
        text=text, sections=sections, parser="python-docx", page_spans=page_spans,
        parser_version=versioned(getattr(docx, "__version__", "?")),
        # `tables`/`tables_read` are the same honesty as `assets`/`assets_read`: they are now
        # equal because the cells ARE read, and stating both is what makes a future regression
        # (or a table this parser cannot walk) visible in `extraction_meta` instead of silent.
        meta={"assets": images, "assets_read": 0, "paragraphs": paragraphs,
              "tables": tables, "tables_read": tables,
              **({"tables_found": len(raw_tables)} if raw_tables else {}),
              **({"warnings": extras.warnings} if extras.warnings else {})},
        tables=raw_tables)


def extract_xlsx(data: bytes, filename: str) -> ExtractedDoc:
    """Every sheet's TABLES as tables (CG 2.1 Track B1; regions, multi-row headers, totals and a
    robust reader since CG 3.0 — `canongraph/extract/workbook.py`) and, for search, ONE short text
    region per table (its header, first rows and totals) plus each sheet's loose text. The full
    rows live in SQL; a 60-tab trial balance no longer becomes thousands of chunks of numbers.

    MERGE NOTE (cg29/ingest bounded this function's text with `CG_XLSX_TEXT_MAX_CHARS`): the
    workbook reader keeps that knob as its workbook-wide text ceiling."""
    from .workbook import extract
    return extract(data, filename)



CHART_POINTS = 60                 # category points written per series; a longer series says how many more


def _chart_number(v) -> str:
    if v is None:
        return ""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if f.is_integer() and abs(f) < 1e15:
        return str(int(f))
    return f"{f:.4f}".rstrip("0").rstrip(".") if abs(f) >= 1 else f"{f:.4g}"


def _chart_text(shape) -> str:
    """A slide chart as text: its title, then one line per series, `label = value` for each
    category. Empty when the chart cannot be read (a damaged or linked chart is not an error)."""
    try:
        chart = shape.chart
        lines: List[str] = []
        title = ""
        try:
            if chart.has_title and chart.chart_title.has_text_frame:
                title = normalize_text(chart.chart_title.text_frame.text).strip()
        except Exception:                                      # noqa: BLE001
            title = ""
        for plot in chart.plots:
            try:
                cats = [normalize_text(str(c)).strip() for c in plot.categories]
            except Exception:                                  # noqa: BLE001
                cats = []
            for series in plot.series:
                try:
                    vals = list(series.values)
                except Exception:                              # noqa: BLE001
                    continue
                pairs = []
                for i, v in enumerate(vals[:CHART_POINTS]):
                    n = _chart_number(v)
                    if not n:
                        continue
                    label = cats[i] if i < len(cats) and cats[i] else str(i + 1)
                    pairs.append(f"{label} = {n}")
                if not pairs:
                    continue
                more = f"; and {len(vals) - CHART_POINTS} more" if len(vals) > CHART_POINTS else ""
                name = normalize_text(str(series.name or "")).strip() or "series"
                lines.append(f"{name}: " + "; ".join(pairs) + more)
        if not lines:
            return ""
        return "\n".join([f"Chart: {title}" if title else "Chart"] + lines)
    except Exception:                                          # noqa: BLE001
        return ""

_DGM = "{http://schemas.openxmlformats.org/drawingml/2006/diagram}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_R_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def _diagram_lines(part, ids) -> List[str]:
    """The words in a SmartArt drawing, one line per box (they are in a part of their own)."""
    from pptx.oxml import parse_xml
    root = parse_xml(part.related_part(ids.get(_R_NS + "dm")).blob)
    out = []
    for pt in root.iter(_DGM + "pt"):
        if pt.get("type") in (None, "node", "asst"):
            t = " ".join("".join(n.text or "" for n in pt.iter(_A + "t")).split())
            if t:
                out.append(normalize_text(t))
    return out


def extract_pptx(data: bytes, filename: str) -> ExtractedDoc:
    import pptx
    from .archive import check_zip_limits
    check_zip_limits(data, "PowerPoint file")
    pres = pptx.Presentation(io.BytesIO(data))
    parts: List[str] = []
    sink = _TextSink(parts)
    sections: List[Section] = []
    raw_tables: List[dict] = []
    counts = {"images": 0, "tables": 0, "groups": 0}
    warnings: List[str] = []

    def unread(what: str, slide_no: int) -> None:
        warnings.append(f"the {what} on slide {slide_no} could not be read")
        sink.add(f"[the {what} on this slide could not be read]\n")

    def walk(shapes, slide_no: int, state: dict, depth: int = 0) -> None:
        # CG 2.5: GROUPED shapes and TABLES used to be skipped — only top-level text frames were
        # read, so a slide whose content sat in a group or a table contributed nothing, not even
        # search text (measured on a real deck folder: over a hundred tables and groups unread).
        for shape in shapes:
            st = getattr(shape, "shape_type", None)
            if st is not None and st == 13:
                counts["images"] += 1
            if depth < 8 and st is not None and st == 6 and hasattr(shape, "shapes"):
                counts["groups"] += 1
                walk(shape.shapes, slide_no, state, depth + 1)
                continue
            if getattr(shape, "has_table", False):
                counts["tables"] += 1
                rows = []
                for row in shape.table.rows:
                    try:
                        rows.append([_cell_text(c) for c in row.cells])
                    except (IndexError, ValueError):
                        continue
                vals, spans, src = _table_rows_out(sink, rows)
                t = _raw_from_rows(filename, vals, spans, src, page=slide_no)
                if t is not None:
                    if state["title"]:           # the slide's title names the table on it
                        t["caption"] = _short_caption(state["title"])
                    raw_tables.append(t)
                if vals and not state["title"]:
                    state["title"] = " ".join(vals[0]).strip()
                continue
            if getattr(shape, "has_chart", False):
                # A chart drawn in the deck keeps its numbers in the file: each series with its
                # category labels. They used to be skipped, so a slide that was one chart read as
                # empty and its figures were nowhere in the text.
                t = _chart_text(shape)
                if t:
                    counts["charts"] = counts.get("charts", 0) + 1
                    sink.add(t + "\n")
                continue
            ids = shape._element.find(f".//{_DGM}relIds")
            if ids is not None:
                try:
                    for line in _diagram_lines(state["part"], ids):
                        sink.add(line + "\n")
                except Exception:                              # noqa: BLE001
                    unread("diagram", slide_no)
                continue
            if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                t = normalize_text(shape.text_frame.text)
                if t.strip():
                    if not state["title"]:
                        state["title"] = t.strip().splitlines()[0]
                    sink.add(t + "\n")

    for i, slide in enumerate(pres.slides, start=1):
        start = sink.length
        state = {"title": "", "part": slide.part}
        walk(slide.shapes, i, state)
        try:
            if slide.has_notes_slide:
                frame = slide.notes_slide.notes_text_frame
                said = normalize_text(frame.text).strip() if frame is not None else ""
                if said:
                    sink.add(f"Notes: {said}\n")       # the label the .ppt reader writes
        except Exception:                                      # noqa: BLE001
            unread("speaker notes", i)
        sections.append(Section(start=start, end=sink.length,
                                heading=state["title"] or f"Slide {i}", level=1, page=i))
    text = "".join(parts)
    return ExtractedDoc(text=text, sections=[s for s in sections if s.start < len(text)],
                        parser="python-pptx", parser_version=versioned(getattr(pptx, "__version__", "?")),
                        meta={"slides": len(pres.slides),
                              "assets": counts["images"], "assets_read": 0,
                              **({"tables": counts["tables"], "tables_read": counts["tables"]}
                                 if counts["tables"] else {}),
                              **({"tables_found": len(raw_tables)} if raw_tables else {}),
                              **({"warnings": warnings[:10]} if warnings else {})},
                        tables=raw_tables)
