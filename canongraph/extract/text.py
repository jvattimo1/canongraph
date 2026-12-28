"""Tier 0 — stdlib only, always available, zero bundle cost.

Structured formats (csv/json/yaml/toml) are rendered to READABLE TEXT rather than dumped raw,
because the text is what gets embedded and searched: `{"datastore":"postgres"}` and
`datastore: postgres` retrieve very differently, and the second is what a user would ask about.
A malformed file degrades to its raw bytes with `parse_error` recorded — a broken file is still
a document, and refusing it would lose content the user can plainly see."""
import codecs
import csv
import io
import json
import re
from typing import List, Tuple

from .base import ExtractedDoc, Section, normalize_text

# The revision of the CSV / text table reader (decoding, delimiter, typed columns). It is the stored
# parser_version, so a CSV read by an older reader is stale and a re-drop reads it again (server ingest).
CSV_READER_REV = "3"


def parser_is_stale(parser, parser_version) -> bool:
    return parser == "stdlib-csv" and str(parser_version or "") != CSV_READER_REV


_MD_HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*$")
_MD_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


def _markdown_marks(text: str) -> List[Tuple[int, int, str]]:
    """(offset, level, heading) for every ATX heading OUTSIDE a fenced code block.

    The fence tracking is not pedantry: `# Download the tarball` inside a ```bash block is a shell
    comment, and reading it as a heading invents a section the document does not have — which moves
    a chunk boundary into the middle of the code AND persists a `heading_path` that a search passage
    then reports as a STRUCTURAL citation. This branch's rule is that such metadata is read off the
    document, never generated, so a heading that is really a comment is worse than no heading.

    CommonMark's fence rules, only as far as they matter here: an opening ``` or ~~~ run (indented
    at most 3 spaces) opens a block that only a run of the SAME character and AT LEAST the same
    length closes, so a ``` line inside a ```` block is content, not a terminator."""
    marks: List[Tuple[int, int, str]] = []
    fence: Tuple[str, int] = ("", 0)          # (fence char, run length); ("", 0) == not in a fence
    pos = 0
    for line in text.split("\n"):
        run = _MD_FENCE.match(line)
        if fence[1]:
            # Only a closing run of the same char and at least the opening length ends the block,
            # and a closing fence carries no info string.
            if run and run.group(1)[0] == fence[0] and len(run.group(1)) >= fence[1] \
                    and not line[run.end():].strip():
                fence = ("", 0)
        elif run:
            fence = (run.group(1)[0], len(run.group(1)))
        else:
            m = _MD_HEADING.match(line)
            if m:
                marks.append((pos, len(m.group(1)), m.group(2).strip()))
        pos += len(line) + 1                  # +1 for the "\n" split consumed
    return marks


def _markdown_sections(text: str) -> List[Section]:
    """One Section per ATX heading, spanning from the heading to the next heading of ANY level
    (or end of document). Nesting is expressed by `level`, not by containment, so a chunker can
    treat sections as a flat ordered partition."""
    marks = _markdown_marks(text)
    out: List[Section] = []
    for i, (start, level, heading) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < len(marks) else len(text)
        out.append(Section(start=start, end=end, heading=heading, level=level))
    return out


def decode_bytes(data: bytes) -> str:
    """s1a L3: a BOM decides (UTF-8, UTF-16, UTF-32); else strict UTF-8; else, when the correctly decoded
    non-ASCII characters outnumber the replaced bytes, UTF-8 with only the bad bytes replaced (a stray byte);
    else Windows-1252 (an older Excel or Notepad export), else Latin-1, which maps every byte."""
    if data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        return data.decode("utf-32", errors="replace")
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", errors="replace")
    if data.startswith(codecs.BOM_UTF8):
        return data.decode("utf-8-sig", errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    out = data.decode("utf-8", errors="replace")
    stray = out.count("�") - data.count(b"\xef\xbf\xbd")
    good = sum(1 for ch in out if ord(ch) > 127 and ch != "�")
    if good > stray:                       # more real UTF-8 characters than stray bytes: a UTF-8 file
        return out
    for enc in ("cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return out


def _decimal_halves(raw: str) -> bool:
    """Most non-empty lines hold digits,digits: the halves of decimal commas ("1,5;2,5")."""
    lines = [ln for ln in raw.split("\n", 60)[:60] if ln.strip()]
    return bool(lines) and sum(1 for ln in lines if re.search(r"\d,\d", ln)) * 2 > len(lines)


def sniff_delimiter(raw: str) -> str:
    """s1a M1: the delimiter (comma, semicolon, tab, pipe) that splits the first lines into the most rows of
    one steady width above one column; a tie goes to the comma, except that between comma and semicolon the
    semicolon wins when the comma-split fields look like halves of decimal numbers."""
    lines = [ln for ln in raw.split("\n", 60)[:60] if ln.strip()]
    sample = "\n".join(lines)
    scores = {}
    for d in (",", ";", "\t", "|"):
        try:
            widths = [len(r) for r in csv.reader(io.StringIO(sample), delimiter=d) if r]
        except csv.Error:
            continue
        if not widths:
            continue
        mode = max(set(widths), key=lambda w: (widths.count(w), w))
        scores[d] = (widths.count(mode), mode) if mode > 1 else (0, 0)
    best, best_score = ",", (0, 0)
    for d, sc in scores.items():
        if sc > best_score:
            best, best_score = d, sc
    if best == "," and best_score > (0, 0) and scores.get(";") == best_score and _decimal_halves(sample):
        return ";"
    return best


def extract_plain(data: bytes, filename: str) -> ExtractedDoc:
    text = normalize_text(decode_bytes(data))
    sections = _markdown_sections(text) if filename.lower().endswith((".md", ".markdown")) else []
    return ExtractedDoc(text=text, meta={"bytes": len(data)}, sections=sections,
                        parser="stdlib-text", parser_version="1")


def _filled(r) -> int:
    return sum(1 for v in r if str(v).strip())


def _is_title_line(rows, h: int) -> bool:
    """Is rows[h] a title ("Report, Q3 2024") rather than the header? It is when it has fewer
    filled cells than the row after it, all of them packed at the left, and the row after it
    is not itself data — a header with a blank first cell (",Q1,Q2") keeps its
    leading gap and is not a title."""
    from ..tabular.profile import header_looks_like_data
    row = rows[h]
    if h + 1 >= len(rows):
        return False
    filled = [i for i, v in enumerate(row) if v.strip()]
    nxt = rows[h + 1]
    if not filled or len(filled) >= _filled(nxt) or filled != list(range(len(filled))):
        return False
    return not header_looks_like_data(nxt, rows[h + 2:])


def _header_row(rows) -> int:
    """The row holding the column names: the first with two or more filled cells that is neither a
    title line nor a "#" comment. Notes above it are text, not labels (0 if nothing qualifies)."""
    h = 0
    while h < len(rows) - 1 and (_filled(rows[h]) < 2 or (h + 2 < len(rows) and _is_title_line(rows, h))
                                 or str(rows[h][0]).lstrip().startswith("#")):
        h += 1
    return h if _filled(rows[h]) >= 2 else 0


def _csv_table(stem: str, rows, header_line: str, spans):
    """The RawTable of a CSV (Graph 2.0 B1). The header is the first row with two or more filled
    cells — a title line above it ("Quarterly report", then the header) is not the header — and a
    first row that is really DATA ("Acme, Jane Roe, 2024-01-05, 1200" over rows of the same shape)
    is no header at all: the table gets positional names (`col1`..) and the first row stays a body
    row, so no cell of data is ever a column name."""
    from ..tabular.extract import raw_table
    from ..tabular.profile import header_looks_like_data
    h = _header_row(rows)
    if _filled(rows[h]) < 2:
        return None
    header, body = rows[h], rows[h + 1:]
    # spans: rows[0]'s cells sit in the header line; every later row has its own entry in `spans`
    line_spans, pos = [], 0
    for i, v in enumerate(rows[0]):
        pos += 3 if i else 0
        line_spans.append((pos, pos + len(v)) if v else None)
        pos += len(v)
    all_spans = [line_spans] + list(spans)
    if h == 0 and header_looks_like_data(header, body):
        width = max(len(r) for r in rows)
        t = raw_table(stem, [f"col{i + 1}" for i in range(width)], rows, all_spans,
                      src_rows=[i + 1 for i in range(len(rows))], header_row=0)
        if t is not None:
            t["headerless"] = True
        return t
    t = raw_table(stem, header, body, all_spans[h + 1:], src_rows=[i + h + 2 for i in range(len(body))],
                  header_row=h + 1)
    if t is not None and h:
        t["caption"] = " · ".join(" ".join(c for c in r if c.strip()) for r in rows[:h] if _filled(r))[:200] or None
    return t


def extract_csv(data: bytes, filename: str) -> ExtractedDoc:
    """Delimiter-separated rows, rendered as `header: value` pairs so the labels are searchable.

    `.tsv` is TAB-separated. Reading it with the default comma dialect parses the whole file as ONE
    column and turns each header line into the label of its own row — the file looks read and is
    not, on a format the CLI help advertises as always-readable.

    A row WIDER than the header keeps every cell: the extras are labelled positionally (`col3`)
    rather than dropped, because `zip(header, row)` truncated them out of the text entirely, so
    they were unsearchable and uncitable with no parse_error to show for it. `ragged_rows` records
    that it happened, so a caller reading `extraction_meta` later can see the file was not the
    clean rectangle it looks like."""
    raw = normalize_text(decode_bytes(data))
    delimiter = "\t" if filename.lower().endswith(".tsv") else sniff_delimiter(raw)
    rows = list(csv.reader(io.StringIO(raw), delimiter=delimiter))
    if not rows:
        return ExtractedDoc(text="", meta={"rows": 0}, parser="stdlib-csv", parser_version=CSV_READER_REV)
    from ..tabular.extract import raw_table
    stem = filename.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    starts = _table_starts(rows)
    text_parts: List[str] = []
    tables, counts, pos = [], {"rows": 0, "ragged": 0}, 0
    columns = 0
    for k, (a, b) in enumerate(zip(starts, starts[1:] + [len(rows)])):
        if k:
            text_parts.append("\n")
            pos += 1
        block = rows[a:b]
        h = _header_row(block)
        header, body = block[h], block[h + 1:]
        parts, spans, ragged = _rows_text(block, h, pos)
        text_parts.extend(parts)
        pos += sum(len(p) for p in parts)
        counts["rows"] += len(body)
        counts["ragged"] += ragged
        table = _csv_table(stem if not k else f"{stem} ({k + 1})", block, parts[0], spans) if body else None
        if table:
            if a:                                        # row numbers are those of the file
                table["src_rows"] = [r + a for r in table["src_rows"]]
                table["header_row"] = table["header_row"] + a if table.get("header_row") else 0
            tables.append(table)
        if not k:
            columns = len(header)
            if table and table.get("header_row", 1) > 1 and table.get("header"):
                columns = len(table["header"])          # the header actually used, not the title line
    meta = {"rows": counts["rows"], "columns": columns}
    if counts["ragged"]:
        meta["ragged_rows"] = counts["ragged"]
    return ExtractedDoc(text="".join(text_parts), meta=meta, parser="stdlib-csv",
                        parser_version=CSV_READER_REV, tables=tables)


_NO_FIGURE = re.compile(r"(?i)^(?:n/?a|nil|none|tb[acd]|nm|-+|–|—)$")


_HEADS = re.compile(r"(?i)(?<!next )(?<!last )(?<!this )(?<!per )\b(?:name|id|no|number|manager|depot|warehouse|branch|store|employee|asset|contact|month|code|type|category|class|group|item|product|service|description|"
                    r"detail|vendor|supplier|customer|client|company|site|location|region|country|city|unit|units|"
                    r"department|team|role|owner|account|project|system|status|date|day|week|month|quarter|year|period|"
                    r"start|end|qty|quantity|count|headcount|volume|hours|rate|price|fee|cost|costs|amount|total|value|"
                    r"revenue|sales|spend|budget|actual|forecast|margin|share|currency|tonnes|tons|tonnage|kg|km|mwh?|people|staff|heads|visits|calls|orders|score|weight|size|area|"
                    r"length|age|balance|tax|discount|salary|wage|bonus)\b|^#$|^%$")


def _table_starts(rows) -> List[int]:
    """The rows a new table begins at: 0, and each row after a blank one that heads figures of its
    own — words only, differing from the heading above, over a row with a number under one of them,
    and not fitting the columns of the table before it."""
    from ..tabular.extract import period_of
    from ..tabular.profile import header_looks_like_data
    number = re.compile(r"^\W*(?:[A-Z]{3}\s*)?[-+(]?[$£€]?\d[\d.,'\s]*\)?\s*%?$")
    starts = [0]
    for i in range(1, len(rows)):
        if _filled(rows[i - 1]) or not _filled(rows[i]):
            continue
        j = i
        while j < len(rows) and _filled(rows[j]):
            j += 1
        block = rows[i:j]
        h = _header_row(block)
        head, body = [c.strip() for c in block[h]], block[h + 1:]
        cells = [c for c in head if c]
        if len(cells) < 2 or not body or any(number.match(c) or _NO_FIGURE.match(c) for c in cells):
            continue
        over = any(c and k < len(body[0]) and number.match(body[0][k].strip()) for k, c in enumerate(head))
        if not over or header_looks_like_data(block[h], body):
            continue
        last = rows[starts[-1]:i]
        lh = _header_row(last)
        above = [r for r in last[lh + 1:] if _filled(r)]
        if not above or head == [c.strip() for c in last[lh]]:
            continue
        # a column of numbers above that this row writes a word in, or another number of columns
        numeric = [k for k in range(len(head))
                   if 2 * sum(1 for r in above if k < len(r) and number.match(r[k].strip())) > len(above)]
        other = len(cells) != _filled(last[lh])
        if not other and any(head[k] for k in numeric):
            # as many columns: "Heating, Per, 40k" and "Heating, Per, disputed" are rows. It is a heading
            # only when it repeats one of the first table's, or each word over a number column is one
            was = {c.strip().casefold() for c in last[lh] if c.strip()}
            over = [head[k] for k in numeric if head[k]]
            other = any(c.casefold() in was for c in cells) \
                or all(period_of(c) or (c.casefold() != "no" and _HEADS.fullmatch(c)) for c in over) \
                or (all(_HEADS.search(c) or period_of(c) for c in over)            # "Site, Manager, Unit price", but not
                    and any(_HEADS.fullmatch(c) for c in cells if c not in over))  # "Heating, Per, no charge"
        if other:
            starts.append(i)
    return starts


def _rows_text(rows, h: int, pos: int):
    """(the text pieces, each later row's cell spans, the rows of another width) of one table, its
    first piece starting at offset `pos`."""
    header, body = rows[h], rows[h + 1:]
    # The text is built piece by piece so every cell's character span is KNOWN, not searched for:
    # the table copy (`tables`) cites a cell by the exact range of `text` it was rendered into.
    # `spans` has an entry for every row after the first. Notes above the header stay plain lines:
    # labelling each row with a note's words hid the columns and split the note at its commas.
    above = [", ".join(c.strip() for c in r if c.strip()) for r in rows[:h]]
    parts: List[str] = ["\n".join(above + [" | ".join(header)])]
    pos += len(parts[0])
    ragged = 0
    spans: List[List] = [[None] * len(r) for r in rows[1:h + 1]]
    for r in body:
        if len(r) != len(header):
            ragged += 1
        parts.append("\n")
        pos += 1
        row_spans: List = [None] * max(len(r), len(header))
        first = True
        for i, v in enumerate(r):
            if v == "":
                continue
            label = header[i] if i < len(header) else f"col{i + 1}"
            piece = ("" if first else " | ") + f"{label}: "
            parts.append(piece)
            pos += len(piece)
            row_spans[i] = (pos, pos + len(v))
            parts.append(v)
            pos += len(v)
            first = False
        spans.append(row_spans)
    return parts, spans, ragged


def _render(obj, indent: int = 0) -> str:
    pad = "  " * indent
    if isinstance(obj, dict):
        return "\n".join(f"{pad}{k}:" + ("\n" + _render(v, indent + 1)
                         if isinstance(v, (dict, list)) else f" {v}") for k, v in obj.items())
    if isinstance(obj, list):
        return "\n".join(_render(v, indent) for v in obj)
    return f"{pad}{obj}"


def extract_json(data: bytes, filename: str) -> ExtractedDoc:
    raw = normalize_text(decode_bytes(data))
    try:
        return ExtractedDoc(text=_render(json.loads(raw)), meta={},
                            parser="stdlib-json", parser_version="1")
    # `except Exception`, matching extract_yaml and extract_toml: deeply nested input raises
    # RecursionError (not a ValueError) out of both json.loads and _render, and that escaped
    # from_bytes entirely — ingest_file catches only ValueError and ExtractorUnavailable, so the
    # identical bytes degraded politely as .yaml and crashed as .json. One module, one failure
    # contract: a broken file is still a document.
    except Exception as e:
        return ExtractedDoc(text=raw, meta={"parse_error": str(e)[:200]},
                            parser="stdlib-json", parser_version="1")


def extract_yaml(data: bytes, filename: str) -> ExtractedDoc:
    raw = normalize_text(decode_bytes(data))
    try:
        import yaml  # already a hard dependency (pyyaml>=6.0,<7) — topologies are YAML
        return ExtractedDoc(text=_render(yaml.safe_load(raw)), meta={},
                            parser="pyyaml", parser_version=getattr(yaml, "__version__", "?"))
    except Exception as e:
        return ExtractedDoc(text=raw, meta={"parse_error": str(e)[:200]},
                            parser="pyyaml", parser_version="?")


def extract_toml(data: bytes, filename: str) -> ExtractedDoc:
    raw = normalize_text(decode_bytes(data))
    try:
        import tomllib  # stdlib on 3.11+; absent on 3.10
    except ImportError:
        return ExtractedDoc(text=raw, meta={"parse_error": "tomllib requires Python 3.11+"},
                            parser="stdlib-toml", parser_version="1")
    try:
        return ExtractedDoc(text=_render(tomllib.loads(raw)), meta={},
                            parser="stdlib-toml", parser_version="1")
    except Exception as e:
        return ExtractedDoc(text=raw, meta={"parse_error": str(e)[:200]},
                            parser="stdlib-toml", parser_version="1")
