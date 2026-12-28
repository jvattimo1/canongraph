"""cg255 - the clauses a subject page quotes from a contract document, chosen by RULE (no model).

A clause is a heading with the text under it, or (a document without headings) one paragraph. It is
picked when its heading, or else its first words, say one of the CLOSED list below: term, renewal,
termination, notice, fees, liability, service levels, data. The quote is a contiguous piece of the
document's own text (never reworded, never joined), cut at a sentence or word end when long, with the
character range it covers so the page can open the document at the place.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

MAX_QUOTES = 10
MAX_QUOTE_CHARS = 700
FIRST_WORDS = 8

# the closed list: (kind of clause, words and phrases that say it). The order is the order of choice.
CLAUSES: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("term", ("term", "duration", "commencement", "effective date")),
    ("renewal", ("renewal", "renewals", "renew", "renews", "renewed", "extension")),
    ("termination", ("termination", "terminate", "terminates", "terminated")),
    ("notice", ("notice",)),
    ("fees", ("fees", "fee", "charges", "price", "prices", "pricing", "payment", "payments")),
    ("liability", ("liability", "liabilities", "indemnity", "indemnification", "indemnities")),
    ("service levels", ("service level", "service levels", "sla", "availability", "uptime")),
    ("data", ("data", "personal data", "data protection")),
)
KINDS = tuple(k for k, _ in CLAUSES)

_HEADING_MD = re.compile(r"^\s{0,3}#{1,6}\s+(\S.*?)\s*#*\s*$")
_HEADING_NUM = re.compile(r"^\s*(?:article|section|clause)?\s*\d+(?:\.\d+){0,3}[.)]?\s+([A-Z][^\n]{0,70})$")
_HEADING_CAPS = re.compile(r"^\s*([A-Z][A-Z0-9 ,&/'-]{2,60})\s*$")
_SENTENCE_END = re.compile(r"[.!?](?=\s|$)")


def _fold_words(text: str) -> List[str]:
    return re.findall(r"[a-z0-9]+", text.casefold())


def _says(words: List[str], phrases: Tuple[str, ...]) -> bool:
    joined = " " + " ".join(words) + " "
    return any(f" {p} " in joined for p in phrases)


def kind_of(heading: Optional[str], body: str) -> Optional[str]:
    """The closed-list kind a clause is, by its heading first, else by its first words; None when it
    says none of them."""
    if heading:
        hw = _fold_words(heading)
        for kind, phrases in CLAUSES:
            if _says(hw, phrases):
                return kind
    fw = _fold_words(body)[:FIRST_WORDS]
    for kind, phrases in CLAUSES:
        if _says(fw, phrases):
            return kind
    return None


def _is_heading(line: str, nxt_blank_or_body: bool) -> Optional[str]:
    s = line.strip()
    if not s or len(s) > 80:
        return None
    m = _HEADING_MD.match(line)
    if m:
        return m.group(1).strip()
    m = _HEADING_NUM.match(line)
    if m and not s.endswith((".", ";", ",")) and len(s.split()) <= 9:
        return s
    m = _HEADING_CAPS.match(line)
    if m and len(s.split()) <= 8:
        return s
    return None


def clauses(text: str) -> List[Dict[str, Any]]:
    """[{heading, start, end, body_start, kind}] the document's clauses in order: `start`..`end` is the
    clause (its heading line included) as a range of `text`; `kind` is the closed-list kind or None."""
    lines: List[Tuple[int, int, str]] = []          # (start, end, text) of every line
    pos = 0
    for raw in text.split("\n"):
        lines.append((pos, pos + len(raw), raw))
        pos += len(raw) + 1
    out: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    para_start: Optional[int] = None
    para_end = 0

    def close_para():
        nonlocal para_start
        if para_start is not None and cur is None:
            body = text[para_start:para_end]
            out.append({"heading": None, "start": para_start, "end": para_end, "body_start": para_start,
                        "kind": kind_of(None, body)})
        para_start = None

    def close_clause():
        nonlocal cur
        if cur is not None:
            cur["end"] = max(cur["end"], cur["body_start"])
            body = text[cur["body_start"]:cur["end"]]
            cur["kind"] = kind_of(cur["heading"], body)
            out.append(cur)
        cur = None

    for i, (a, b, ln) in enumerate(lines):
        if not ln.strip():
            if cur is None:
                close_para()
            continue
        h = _is_heading(ln, True)
        if h is not None:
            close_para()
            close_clause()
            cur = {"heading": h, "start": a, "end": b, "body_start": b}
            continue
        if cur is not None:
            if cur["body_start"] == cur["end"]:
                cur["body_start"] = a
            cur["end"] = b
        else:
            if para_start is None:
                para_start = a
            para_end = b
    close_para()
    close_clause()
    return out


def cut(text: str, start: int, end: int, limit: int = MAX_QUOTE_CHARS) -> Tuple[int, int]:
    """The range of a quote: the whole clause when it fits, else cut at the last sentence end (or
    word end) inside `limit`. Always a contiguous range of the document's text."""
    end = max(start, end)
    piece = text[start:end]
    # trim the surrounding white space (still the document's own characters)
    lead = len(piece) - len(piece.lstrip())
    piece = piece.strip()
    start += lead
    if len(piece) <= limit:
        return start, start + len(piece)
    head = piece[:limit]
    ends = [m.end() for m in _SENTENCE_END.finditer(head)]
    if ends and ends[-1] >= limit * 0.4:
        return start, start + ends[-1]
    sp = head.rfind(" ")
    return start, start + (sp if sp > limit * 0.5 else limit)


def pick(text: str, limit: int = MAX_QUOTES) -> List[Dict[str, Any]]:
    """Up to `limit` quotes of one document: [{kind, heading, start, end, text}]. The first clause of
    each kind of the closed list in turn, then more clauses in the document's order. The quote text
    is always `text[start:end]`."""
    cl = [c for c in clauses(text) if c["kind"]]
    chosen: List[Dict[str, Any]] = []
    taken = set()
    for kind in KINDS:
        c = next((c for c in cl if c["kind"] == kind and id(c) not in taken), None)
        if c is not None and len(chosen) < limit:
            taken.add(id(c))
            chosen.append(c)
    for c in cl:
        if len(chosen) >= limit:
            break
        if id(c) not in taken:
            taken.add(id(c))
            chosen.append(c)
    chosen.sort(key=lambda c: c["start"])
    out = []
    for c in chosen:
        a, b = cut(text, c["start"], c["end"])
        if b > a:
            out.append({"kind": c["kind"], "heading": c["heading"], "start": a, "end": b, "text": text[a:b]})
    return out
