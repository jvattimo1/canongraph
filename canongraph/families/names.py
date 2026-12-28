"""A file name read as a family key: the CORE title, the VERSION markers, and the PERIOD labels.

    "2.4.1_Harbor Upsell Map 8.31.26_JDK.xlsx"
        core "harbor upsell map", day 2026-08-31, initials "JDK"
    "HARBOR - BOARD PACK - Q3 2024-25 - FINAL.pdf"
        core "harbor board pack", period "Q3 2024-25", status final
    "Battle Cards - Copy 1.pptx"              core "battle cards", copy

VERSION markers (they say WHICH EDITION of one document this is): v2 / version 3 / rev 4, a
zero-padded revision ("- 001", "- 005"), FINAL / UPDATED / DRAFT / CLEAN / REDLINE / EXECUTED /
SIGNED, "- Copy" / "Copy of" / "(1)", and a DAY-precise date ("4.13.26", "260703", "13032020",
"2025.03.06", "13 Oct 2023") — a snapshot's stamp.

PERIOD labels (they say WHAT PERIOD it reports on): a quarter, half, fiscal year, year, year range
or month ("Q4 2025-26", "FY26", "2024-25", "May 2026", "March"), an issue number ("Issue 11"), a
part ("Part 2", "II"). Two documents whose cores match but whose periods differ are a SERIES
(board packs by quarter, accounts by year, release notes by issue) — not versions of each other,
and never grouped as a family.

Deterministic: the docdates parser (docdates/parse.py, docdates/resolve.filename_candidates)
reads every date in the name, so a family and a document's date always agree on what a date is.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Tuple

_KNOWN_EXT = frozenset(
    ".pdf .docx .doc .docm .dotx .rtf .txt .md .html .htm .xlsx .xlsm .xls .xlsb .csv .tsv .ods "
    ".numbers .pptx .ppt .pptm .key .odp .odt .pages .png .jpg .jpeg .gif .tif .tiff .heic .bmp "
    ".webp .eml .msg .json .xml .zip".split())
# a data-room outline prefix: "1.2.4.3_", "1.10_", "3.12 - " (dotted numbers), never "2026-27 …"
_OUTLINE = re.compile(r"^\s*\d+(?:\.\d+)+\.?(?:[\s_]+-?\s*|_)|^\s*\d{1,2}_(?=\D)")
_YEARS = re.compile(r"(?<![0-9])((?:19|20)\d{2})(?:\s*[-–/]\s*((?:19|20)?\d{2}))?(?![0-9])")
_COPY = re.compile(r"(?:\bcopy\s+of\b|\bcopy(?:\s*\(?\d+\)?)?(?=\s*$|\s*[-_)(])|\(\d{1,2}\)(?=\s*$)|"
                   r"\bcopy\d*\b)", re.IGNORECASE)
_VERSION = re.compile(r"(?<![a-z0-9])(?:v|ver|version|rev|revision)\s*\.?\s*(\d+(?:\.\d+)*)"
                      r"(?![0-9])", re.IGNORECASE)
_REV3 = re.compile(r"(?:^|\s[-–]\s|\s)(\d{3})(?=\s*(?:[-–]|$))")
_STATUS = {"draft": 0, "wip": 0, "preliminary": 0, "redline": 1, "redlined": 1,
           "revised": 2, "updated": 2, "update": 2, "latest": 3, "clean": 3, "final": 3,
           "approved": 4, "executed": 4, "signed": 4}
_STATUS_RX = re.compile(r"(?<![a-z])(?:fully\s+)?(" + "|".join(sorted(_STATUS, key=len,
                                                                       reverse=True))
                        + r")(?![a-z])", re.IGNORECASE)
_DDMMYYYY = re.compile(r"(?<!\d)(\d{2})(\d{2})((?:19|20)\d{2})(?!\d)")
_DAY_MONTH = re.compile(r"(?<![a-z0-9])(\d{1,2})(?:st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|"
                        r"sep|sept|oct|nov|dec)[a-z]*\.?\s+((?:19|20)?\d{2})(?!\d)", re.IGNORECASE)
_ISSUE = re.compile(r"(?<![a-z])(?:issue|no\.?|edition|ed\.|part|vol(?:ume)?)\s*#?\s*(\d+)\b",
                    re.IGNORECASE)
_ROMAN_END = re.compile(r"\s(ii|iii|iv|vi|vii|viii|ix)\s*$", re.IGNORECASE)
_MONTH_WORD = re.compile(r"(?<![a-z])(january|february|march|april|may|june|july|august|september|"
                         r"october|november|december)(?![a-z])", re.IGNORECASE)
_INITIALS_END = re.compile(r"_([A-Z]{2,3})\s*$")
_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug",
                                       "sep", "oct", "nov", "dec"], 1)}
GENERIC = frozenset({"report", "document", "presentation", "deck", "notes", "file", "data",
                     "update", "summary", "analysis", "overview", "draft", "untitled", "new",
                     "book", "sheet", "workbook", "export", "list", "doc", "slides", "memo",
                     "agenda", "minutes", "scan", "image", "pdf", "copy"})
_STOP = frozenset({"the", "of", "and", "a", "an", "for", "to", "in", "on", "with", "x"})


def base(source: Optional[str]) -> str:
    """The file name without directory, extension(s) or a data-room outline prefix."""
    name = os.path.basename(str(source or "").replace("\\", "/"))
    for _ in range(2):                       # "deck.pdf.pdf"; never "4.13.26" → "4.13"
        root, ext = os.path.splitext(name)
        if ext.lower() not in _KNOWN_EXT:
            break
        name = root
    for _ in range(2):                       # "1.9.1.1_3.2 - Data …"
        name = _OUTLINE.sub("", name)
    return name.strip()


def fmt_class(source: Optional[str]) -> str:
    ext = os.path.splitext(str(source or ""))[1].lower()
    if ext in (".xlsx", ".xlsm", ".xls", ".xlsb", ".csv", ".tsv", ".ods", ".numbers"):
        return "sheet"
    if ext in (".pptx", ".ppt", ".key", ".odp"):
        return "slides"
    if ext in (".png", ".jpg", ".jpeg", ".gif", ".tif", ".tiff", ".heic", ".bmp", ".webp"):
        return "image"
    return "doc"


def _cut(s: str, spans: List[Tuple[int, int]]) -> str:
    out, last = [], 0
    for a, b in sorted(spans):
        if a < last:
            a = last
        out.append(s[last:a])
        out.append(" ")
        last = max(last, b)
    out.append(s[last:])
    return "".join(out)


def parse(source: Optional[str]) -> Dict[str, Any]:
    """{core, words, day, version, rev, status, copy, periods, initials} for one file name."""
    from ..docdates import resolve as R
    b = base(source)
    s = b.replace("_", " ")
    spans: List[Tuple[int, int]] = []
    day: Optional[int] = None
    periods: List[str] = []
    try:
        cands = R.filename_candidates(os.path.basename(str(source or "").replace("\\", "/")))
    except Exception:  # noqa: BLE001
        cands = []
    # filename_candidates offsets are into docdates' stem; map them by searching their text
    for d in cands:
        txt = d.get("text") or ""
        i = s.lower().find(txt.lower()) if txt else -1
        if i < 0:
            continue
        spans.append((i, i + len(txt)))
        if d.get("precision") == "day":
            v = int(d["to_month"]) * 31 + int(str(d.get("day") or "x-x-1").split("-")[-1])
            day = max(day or 0, v)
        else:
            periods.append(str(d.get("label") or txt).casefold())
    for m in _YEARS.finditer(s):
        if not any(a < m.end() and m.start() < b2 for a, b2 in spans):
            spans.append((m.start(), m.end()))
            periods.append(m[0].replace(" ", "").replace("–", "-"))
    for m in _DDMMYYYY.finditer(s):
        dd, mm, yy = int(m[1]), int(m[2]), int(m[3])
        if 1 <= mm <= 12 and 1 <= dd <= 31 and not any(a <= m.start() < b2 for a, b2 in spans):
            spans.append((m.start(), m.end()))
            day = max(day or 0, (yy * 12 + mm - 1) * 31 + dd)
    for m in _DAY_MONTH.finditer(s):
        if any(a <= m.start() < b2 for a, b2 in spans):
            continue
        y = int(m[3])
        y = y + 2000 if y < 100 else y
        mo = _MONTHS.get(m[2][:3].lower())
        if mo:
            spans.append((m.start(), m.end()))
            day = max(day or 0, (y * 12 + mo - 1) * 31 + int(m[1]))
    version: Tuple[int, ...] = ()
    for m in _VERSION.finditer(s):
        if not any(a <= m.start() < b2 for a, b2 in spans):
            spans.append((m.start(), m.end()))
            version = max(version, tuple(int(x) for x in m[1].split(".")))
    initials = None
    mi = _INITIALS_END.search(_cut(b, spans).rstrip())
    if mi and mi[1] not in ("PS", "AI", "UK", "US", "EU", "HR", "IT", "QA", "CS", "DA"):
        initials = mi[1]
    t = _cut(s, spans)
    if initials:
        t = re.sub(r"[_\s]" + initials + r"\s*$", " ", t.rstrip())
    copy = bool(_COPY.search(t))
    t = _COPY.sub(" ", t)
    status = None
    for m in _STATUS_RX.finditer(t):
        r = _STATUS[m[1].lower()]
        status = r if status is None else max(status, r)
    t = _STATUS_RX.sub(" ", t)
    rev = None
    for m in _REV3.finditer(t):
        rev = max(rev or 0, int(m[1]))
    t = _REV3.sub(" ", t)
    for m in _ISSUE.finditer(t):
        periods.append(f"issue {int(m[1])}")
    t = _ISSUE.sub(" ", t)
    m = _ROMAN_END.search(t)
    if m:
        periods.append(f"part {m[1].lower()}")
        t = t[:m.start()]
    for m in _MONTH_WORD.finditer(t):
        periods.append(m[1].lower()[:3])
    t = _MONTH_WORD.sub(" ", t)
    words = [w for w in re.findall(r"[a-z0-9]+", t.casefold()) if w not in _STOP]
    # trailing standalone number tokens stay in the core ("Customer Story 3"): they are parts
    core = " ".join(words)
    return {"base": b, "core": core, "words": tuple(words), "day": day, "version": version,
            "rev": rev, "status": status, "copy": copy, "periods": tuple(sorted(set(periods))),
            "initials": initials, "fmt": fmt_class(source)}


def specific(p: Dict[str, Any]) -> bool:
    """Is the core title specific enough to group by name alone? Two or more words, at least one
    not generic, and ten or more letters."""
    ws = [w for w in p["words"] if not w.isdigit()]
    return (len(ws) >= 2 and any(w not in GENERIC for w in ws)
            and sum(len(w) for w in ws) >= 10)


def word_jaccard(a: Dict[str, Any], b: Dict[str, Any]) -> float:
    x, y = set(a["words"]), set(b["words"])
    if not x or not y:
        return 0.0
    return len(x & y) / len(x | y)


def has_version_marker(p: Dict[str, Any]) -> bool:
    return bool(p["day"] or p["version"] or p["rev"] is not None or p["status"] is not None
                or p["copy"])


def order_key(p: Dict[str, Any], doc_date: Optional[Tuple[int, int, str]], seq: int) -> Tuple:
    """Newer sorts HIGHER. The name's own day stamp, else the document's "as of" date (docdates),
    then the version number, the revision, the status (draft < final < executed), not-a-copy over
    a copy, then the order the memory received them."""
    if p.get("day"):
        when = int(p["day"])
    elif doc_date:
        to_month, _from, day = doc_date
        dd = int(str(day).split("-")[-1]) if day else 31
        when = int(to_month) * 31 + dd
    else:
        when = -1
    return (when, p.get("version") or (), p.get("rev") if p.get("rev") is not None else -1,
            p.get("status") if p.get("status") is not None else 1, 0 if p.get("copy") else 1,
            seq)
