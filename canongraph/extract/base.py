"""The extraction contract: what every format extractor returns, and nothing about any format.

WHY THIS LIVES OUTSIDE THE ENGINE: `ingest_document` takes TEXT, never a file. That boundary is
deliberate — it keeps the event log, replay, and both backends ignorant of parsing, so a new
format is additive at the edge and can never change the shape of a stored fact. Extractors
produce text plus a COVERAGE CLAIM, and the caller hands the text to the engine.

Sections carry OFFSETS into the extracted text, not copies of it. That is the same currency
`chunk.chunk_spans` speaks, which is what lets Phase B chunk on structure without either side
having to re-derive the other's boundaries.
"""
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


class ExtractorUnavailable(Exception):
    """A known format whose optional dependency is not installed.

    Distinct from "unsupported format" ON PURPOSE: unavailable is a fixable local condition that
    should tell the user what to install, while unsupported means nothing can read this and the
    honest response is to store the bytes and move on."""


class NotReadable(ValueError):
    """cg33: a file this build cannot read, with a SPECIFIC machine-readable reason.

    A ValueError, so `ingest_file` reports it as "not added" (never a 500) and reads `reason_code`
    off it. Every code used here is registered in `canongraph/import_failures.py`; the ones raised
    by extractors are PERMANENT (the same bytes fail the same way): `unsupported_type` (nothing in
    this build reads it — the message says what to save it as), `encrypted` (password-protected),
    `damaged` (the bytes are not a valid file of the type they claim), `empty_file`, `no_text`."""

    def __init__(self, message: str, reason_code: str = "unsupported_type"):
        super().__init__(message)
        self.reason_code = reason_code


@dataclass(frozen=True)
class Child:
    """cg33: one file INSIDE a container — an email attachment, a zip entry. `ingest_file` ingests
    each child as its own document (doc_id `"<parent doc_id>/<name>"`, its bytes in the asset vault
    like any file). `data` is None when the extractor already knows the child cannot be read
    (encrypted entry, over a zip-bomb limit, an unsafe path): `reason`/`reason_code` say why, and
    the child is reported in the parent's result instead of being silently dropped."""
    name: str
    data: Optional[bytes] = None
    reason: str = ""
    reason_code: str = ""


@dataclass(frozen=True)
class Section:
    """One structural region of a document — a heading's span, a spreadsheet sheet, a slide, a
    PDF page. `start`/`end` are character offsets into the owning ExtractedDoc.text."""
    start: int
    end: int
    heading: str = ""
    level: int = 0
    page: Optional[int] = None


@dataclass(frozen=True)
class ExtractedDoc:
    text: str
    meta: Dict[str, Any] = field(default_factory=dict)
    sections: List[Section] = field(default_factory=list)
    parser: str = ""
    parser_version: str = ""
    # `(start, end, page)` character ranges into `text`, tiling it, for formats with pagination
    # that is NOT structure (PDF). Pages used to be Sections, which made every page break a chunk
    # wall; as metadata they let a chunk cross a break and still cite the page it starts on (see
    # vault/documents.version_events). Empty for every format that reports pages as sections.
    page_spans: List[Tuple[int, int, int]] = field(default_factory=list)
    # Tables that STAY TABLES (CG 2.1 Track B1). Each is a `canongraph.tabular.RawTable` dict —
    # header, rows, and where every cell sits (sheet/page, source row + column, and its character
    # span in `text` when the cell's text appears there). The text above is still produced for
    # search; this is the structured copy that becomes a `table_extracted` event and a SQL table.
    # Empty for every format that has no tables, so nothing changes for them.
    tables: List[Dict[str, Any]] = field(default_factory=list)
    # OCR geometry (2.1): one `{page, start, end, bbox, conf}` per recognised line, `start`/`end`
    # offsets into `text`, `bbox` = [x, y, w, h] normalised to the page with a TOP-LEFT origin.
    # Too large for `meta` (capped at 4 KB in the log), so `ingest_file` stores it beside the
    # document's bytes for later highlighting (see canongraph/vault/ocr_layout.py). Empty
    # for every page that had a text layer.
    layout: List[Dict[str, Any]] = field(default_factory=list)
    # A workbook's sheet inventory (CG 3.0): `{"sheets": [{name, state, rows, tables, error?…}],
    # "repairs": [...]}`. It rides the document's `table_extracted` event (canongraph/tabular), not
    # `meta` (capped at 4 KB). Empty for every other format.
    inventory: Dict[str, Any] = field(default_factory=dict)
    # cg33: files carried INSIDE this one (email attachments, archive entries). The container's own
    # text (headers + body, or the archive's listing) is `text`; each child becomes its own
    # document. Empty for every format that is not a container.
    children: List[Child] = field(default_factory=list)


def normalize_text(raw: str) -> str:
    """Strip a BOM and normalize line endings. DELIBERATELY NOTHING ELSE.

    It must not collapse or trim whitespace: Plan 2's chunker computes offsets against exactly
    the text that gets stored, and any normalization applied after that computation — or applied
    here but not there — reintroduces precisely the citation drift that work removed."""
    if raw.startswith("﻿"):
        raw = raw[1:]
    return raw.replace("\r\n", "\n").replace("\r", "\n")
