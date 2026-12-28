"""A citation's LOCATOR: one short, human-checkable string saying where in the source a passage
lives, whatever the format.

    call           12:34 · Speaker Name   (turn 7 · Speaker Name when the transcript has no times)
    PDF            p.12            (pp.12-13 when the chunk crosses a break)
    PowerPoint     slide 7
    Word           Payment terms > Late fees, para 41, p.3
    Excel / CSV    Sheet name!A3:H24   (the sheet alone for loose text outside a table)
    text, markdown heading path, else line N

It is DERIVED from what the chunk row already records (page, heading_path, char_start) and the
document text — never generated. `para` for Word counts blocks of the extracted text (a paragraph
or a table row is one block), the same count `get_document` shows, so it can be checked there.
Word's page is claimed only when Word recorded its own page breaks in the file.
"""
from __future__ import annotations

import os
import re
from typing import Optional

_RANGE = re.compile(r"^\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?")
_SHEET_EXT = (".xlsx", ".xlsm", ".xls", ".csv", ".tsv")
_DOCX_EXT = (".docx", ".docm", ".dotx")
_SEP = " > "
_CALL_PLACE = re.compile(r"^(?:\d{1,2}:\d{2}(?::\d{2})?|turn \d+) · \S")


def _pages(page, page_end) -> Optional[str]:
    if page is None:
        return None
    return f"pp.{page}-{page_end}" if page_end and page_end > page else f"p.{page}"


def _block(text: Optional[str], char_start) -> Optional[int]:
    """1-based number of the block (line) of the extracted text where the chunk begins."""
    if not text or char_start is None:
        return None
    start = int(char_start)
    while start < len(text) - 1 and text[start] in " \t\r\n":
        start += 1
    return text.count("\n", 0, start) + 1


def needs_text(source: Optional[str], *, page=None, heading_path: Optional[str] = None) -> bool:
    """cg163: does `locator` read the document text for this chunk (a line or paragraph count)?
    False for a call turn, a sheet, a slide, and a paged non-Word document: there `text` is never
    looked at, so a caller need not read it. Mirrors the branches of `locator` below."""
    ext = os.path.splitext(str(source or "").lower())[1]
    if _CALL_PLACE.match((heading_path or "").strip()):
        return False
    if ext in _SHEET_EXT or ext in (".pptx", ".pptm", ".ppt"):
        return False
    if ext in _DOCX_EXT:
        return True
    return _pages(page, None) is None


_UPTO_SLACK = 4096


def text_upto(store, doc_id: str, char_start, cache: Optional[dict] = None) -> Optional[str]:
    """cg163: as much of a document's text as `_block(text, char_start)` reads - everything up to
    the first non-blank character at or after `char_start` - instead of the whole text (a
    data-room PDF's text is megabytes, and the Conflicts page read one per cited chunk). Exact:
    a prefix `substr(text, 1, char_start + 4096)` (SQLite counts characters, as Python slices do)
    is returned when it reaches a non-blank character at or after `char_start`, or when it is the
    whole text; otherwise (a blank run longer than the slack) the whole text is read. `cache`
    keeps the longest prefix read per document for one call."""
    if char_start is None:
        return None
    start = max(0, int(char_start))
    want = start + _UPTO_SLACK
    key = ("text_upto", doc_id)
    got = cache.get(key) if cache is not None else None
    if got is not None and (got[1] or len(got[0]) >= want):
        text, whole = got
    else:
        rows = store.query("SELECT substr(text, 1, ?) AS t, length(text) AS n FROM document "
                           "WHERE doc_id = ?", (want, doc_id))
        if not rows:
            return None
        text = rows[0]["t"] or ""
        whole = len(text) >= int(rows[0]["n"] or 0)
        if not whole and not text[start:].strip():
            rows = store.query("SELECT text FROM document WHERE doc_id = ?", (doc_id,))
            text, whole = (rows[0]["text"] or "") if rows else "", True
        if cache is not None:
            cache[key] = (text, whole)
    if whole:
        return text
    # a prefix: exact for `_block` only when a non-blank character follows `char_start` inside it
    if text[start:want].strip():
        return text
    rows = store.query("SELECT text FROM document WHERE doc_id = ?", (doc_id,))
    text = (rows[0]["text"] or "") if rows else ""
    if cache is not None:
        cache[key] = (text, True)
    return text


# A data room's download stamp ("confidential <name> <domain> <date> <time> <zone>") and a
# copyright notice are printed on every page, often in large type, so the PDF reader took them for
# headings. They say nothing about where a passage is.
_STAMP_DOMAIN = re.compile(r"\b[\w-]+\.[a-z]{2,6}\b", re.I)
_STAMP_TIME = re.compile(r"\b\d{1,2}:\d{2}\b")
_STAMP_DATE = re.compile(r"\b(?:\d{4}|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|"
                         r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? \d{1,2})\b", re.I)
_NOTICE = re.compile(r"^\s*(?:©|\(c\)\s|copyright\s+(?:©|\d{4}))", re.I)


_INLINE_STAMP = re.compile(
    r"(?:\bconfidential\s+)?(?:[A-Z][\w'’.-]*\s+){1,4}[\w-]+\.[a-z]{2,6}\s+[A-Z][a-z]{2}\w*\.?\s+\d{1,2},\s+\d{4}"
    r"\s+\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AP]M)?(?:\s+[A-Z]{2,5}(?:[+-]\d{1,2}(?::\d{2})?)?)?")


def strip_stamps(text: str) -> str:
    """`text` without download stamps, whether they are a line of their own or run into a sentence."""
    return "\n".join(ln for ln in _INLINE_STAMP.sub(" ", str(text or "")).splitlines() if not is_stamp(ln))


def is_stamp(line: str) -> bool:
    t = (line or "").strip()
    if not t or len(t) > 140:           # a stamp is a short line; a sentence that quotes one is not
        return False
    if _NOTICE.match(t):
        return True
    return bool(_STAMP_DOMAIN.search(t) and _STAMP_TIME.search(t) and _STAMP_DATE.search(t))


def without_stamps(heading_path: str) -> str:
    if not heading_path:
        return heading_path
    return _SEP.join(p for p in heading_path.split(_SEP) if not is_stamp(p))


def locator(source: Optional[str], *, page=None, page_end=None, heading_path: Optional[str] = None,
            text: Optional[str] = None, char_start=None) -> Optional[str]:
    ext = os.path.splitext(str(source or "").lower())[1]
    heading = (heading_path or "").strip()
    if _CALL_PLACE.match(heading):
        return heading               # a call turn: the minute and who was speaking, whatever the file
    if ext not in _SHEET_EXT:
        heading = without_stamps(heading)
    if ext in _SHEET_EXT:
        if not heading:
            return None
        parts = heading.split(_SEP)
        sheet = parts[0]
        if len(parts) > 1:
            m = _RANGE.match(parts[1])
            if m:
                return f"{sheet}!{m.group(0).replace('$', '')}"
        return sheet
    if ext in (".pptx", ".pptm", ".ppt"):
        return f"slide {page}" if page is not None else (heading or None)
    if ext in _DOCX_EXT:
        out = [heading] if heading else []
        n = _block(text, char_start)
        if n is not None:
            out.append(f"para {n}")
        pg = _pages(page, page_end)
        if pg:
            out.append(pg)
        return ", ".join(out) or None
    pg = _pages(page, page_end)
    if pg:
        return f"{pg}" + (f" · {heading}" if heading else "")
    n = _block(text, char_start)
    out = [heading] if heading else []
    if n is not None:
        out.append(f"line {n}")
    return ", ".join(out) or None
