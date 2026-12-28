"""The document-date resolution rules: one authoritative "as of" date, where it came from, and
how precise it is. Deterministic over (text, file name, file metadata); no clock, no model.

THE SOURCES
  metadata   the file's own created / modified stamps (meta.py) — PDF info dictionary, Office
             core properties. Never the filesystem mtime.
  title      a date on the title line / cover: the first six non-empty lines (≤ 400 chars)
  filename   a date or date code in the file name ("… - 250914.xlsx", "… - Feb 2021.pdf",
             "2023-11-Depot-Plan.pptx", US "4.13.26", and "9.30" month.day with the year from
             the metadata or another stamp in the name); outline prefixes ("4.3.2.11_") and version tags
             ("v2") are stripped first
  text       the document's own date stated in its body: a labelled date ("Date: …", "Report
             date: …", "Last updated: …", "As at …", "Prepared on …", "Snapshot …") — the LATEST
             such date, since a revised document keeps its older dates and adds a newer one.
             When nothing else dates it, a full date alone on a line near the front (a cover
             behind a notice page)

THE ORDER, AND THE ONE PLACE IT BENDS
  The owner's order is metadata → title → file name → text. Measured on real diligence folders,
  metadata is the least trustworthy of the four when it DISAGREES with a stated date: 2020/2021
  due-diligence PDFs carried /CreationDate stamps from 2026 (a re-export of the data room), and
  decks built on an old template carry the template's `created`. A stamp records when THIS FILE
  was produced, not the date the document is about. So:

  1. A STATED date is chosen first, from title → file name → text (the first source with a
     usable date wins; within a source the most precise date, ties to the latest).
  2. Metadata `created` (else `modified`) then:
       * falls INSIDE the stated date's interval  -> it wins: the day-precise date, basis
         `metadata_created` (the stated source recorded as corroboration). This is the owner's
         "metadata first", whenever metadata can be believed;
       * lies OUTSIDE it                          -> the stated date stands and the ignored stamp
         is recorded in `note` (a copy / re-export / template);
       * is the only date                         -> it is used (basis `metadata_created` /
         `metadata_modified`).
  3. Metadata is also an UPPER BOUND on stated dates: a document cannot be "as of" a date after
     its file was created, so a title's "2030 Fleet Vision" or a body's "by Q4 2027" in a
     file created in 2025 is a target, not the document's date, and is skipped.

  Candidates a source rejects are kept (≤ 6) so the app can show the alternatives a person can
  pick when correcting the date.

FISCAL LABELS AND THE MEMORY'S FISCAL-YEAR START
  At ingest the resolver reads fiscal labels ("Q3 FY26", "FY2025-26") under the CALENDAR default
  (`fy_start=1`) and records, on the date, the label it chose as `fiscal_src` ({kind, year, n?,
  split, basis, evidence}) and `fiscal_labels: true` when ANY candidate it weighed (chosen or
  rejected) was a fiscal label. Under another start `docdates.fold` re-runs `resolve` over the
  document's text, name and RECORDED metadata with that start — the whole rule set, so a label
  the upper bound rejected under the calendar reading can win under an April one — and falls back
  to `refiscal` (the recorded label re-mapped, step 2 re-run) when the text is not at hand. A
  date without either marker (no fiscal label, or recorded before cg27) keeps its interval.
"""
from __future__ import annotations

import os
import re
from datetime import date, timedelta
from typing import Dict, List, Optional

from . import parse as P

RESOLVER = "docdates/7"

_COVER_LINES = 6
_COVER_CHARS = 400
_FRONT_CHARS = 1500
_LONE_CHARS = 3000
_TEXT_SCAN_CHARS = 200_000

# A date is not the document's own when the words before it make it something else: a start,
# an end, a target, a founding.
_NOT_OWN = re.compile(
    r"(?:\b(?:since|founded|established|est\.?|incorporated|launched|acquired|opened|from|by|"
    r"until|till|through|thru|to|between|and|timeline|horizon|target|goal|born|expires?|expiry|"
    r"due)(?:\s+(?:in|on|at|around|circa))?\s*[:\-–(]*\s*$)", re.IGNORECASE)

_MARK = (r"(?:(?:report|document|catalog(?:ue)?|issue|publication|effective|version|reporting|"
         r"valuation|release|agreement|statement|balance\s+sheet|cut-?off)\s+date|"
         r"dated?(?:\s+(?:this|as\s+of))?|as\s+(?:at|of)|last\s+(?:updated|revised|modified|"
         r"reviewed)|updated(?:\s+on)?|revised(?:\s+on)?|prepared(?:\s+on)?|published(?:\s+on)?|"
         r"issued(?:\s+on)?|made(?:\s+(?:on|as\s+of))|"
         r"effective(?:\s+(?:from|as\s+of|on))?|"
         r"(?:for\s+the\s+)?(?:fiscal\s+|financial\s+)?(?:year|quarter|month|period|half[- ]year)s?\s+"
         r"(?:ended|ending)(?:\s+on)?|"
         r"snapshot(?:\s+(?:as\s+(?:at|of)|taken|date))?)")
_MARK_COLON = re.compile(_MARK + r"\s*[:：]\s*", re.IGNORECASE)
_MARK_LINE = re.compile(r"(?m)^[\W_]{0,4}" + _MARK + r"\s+", re.IGNORECASE)
_MARK_INLINE = re.compile(r"\b(?:as\s+(?:at|of)|snapshot|dated|last\s+updated|made\s+on|"
                          r"(?:year|quarter|month|period)\s+ended)\s+",
                          re.IGNORECASE)

_EXT = re.compile(r"\.[A-Za-z0-9]{1,5}$")
_OUTLINE = re.compile(r"^\s*(?:\d+[._])+\d*[\s_\-]*")
_VERSION = re.compile(r"\bv\d+(?:\.\d+)*\b", re.IGNORECASE)


# What the words right before a date make of it. A date something matures, ends or aims at is not
# the document's. A version, draft, "date" or "as of" date is. An effective date is used only when
# nothing else dates the document.
_OTHER = re.compile(
    r"\b(?:matur(?:es|ed|ity|ing)|target(?:ed)?(?:[ \t]+\w+)?|expir(?:es|ed|y|ing|ation)|"
    r"(?:start|end|due|renewal|termination|delivery|birth|completion)[ \t]+date)"
    r"(?:[ \t]+(?:date|day|is|on|in|at|of|by))*[ \t]*[:\-–(]*[ \t]*$", re.IGNORECASE)
_EFFECTIVE = re.compile(r"\b(?:effective|ends|closing)(?:[ \t]+(?:date|from|as[ \t]+of|on))*[ \t]*[:\-–(]*[ \t]*$",
                        re.IGNORECASE)
_BESIDE = re.compile(
    r"^[\W_]*(?:(?:version|draft)\b(?:[ \t]+(?:v?\d[\w.]*|of|date))?[ \t]*[,:\-–(]*|"
    r"(?:(?:report|document|issue|publication|version|release)[ \t]+)?dated?(?:[ \t]+(?:of|as[ \t]+of|this))?[ \t]*[:\-–(]*|"
    r"(?:last[ \t]+)?(?:updated|revised)(?:[ \t]+on)?[ \t]*:?|as[ \t]+(?:of|at)[ \t]*:?)[ \t]*$", re.IGNORECASE)
# "your letter dated", "to the lease dated", "replaces the version dated": another document's date
_CITED = re.compile(r"\b(?:the|that|its|your|our|my|his|her|their|replac\w+|supersed\w+|amend(?:s|ed|ing))\b.*\bdated"
                    r"(?:[ \t]+(?:of|as[ \t]+of))?[ \t]*$", re.IGNORECASE)
# "Lease dated: 1 June 2025" below a memo's own first line: the lease's date. As the first line it is the title
_THING_DATED = re.compile(r"^[ \t]*(?:[^\W\d_]+[ \t]+){0,3}(?:lease|agreement|contract|letter|deed|amendment|licen[cs]e|sow|order)[ \t]+dated"
                          r"[ \t]*:?[ \t]*$", re.IGNORECASE)
# lines a Word file keeps outside its body: a template's footer or an old comment does not date it
_ASIDE = re.compile(r"(?m)^\[(?:comment|header|footer|footnote|endnote)\b[^\]\n]*\].*$")
_OWN_DATE, _PLAIN_DATE, _LAST_RESORT, _NOT_ITS_DATE = 2, 1, 0, -1


def _role(text: str, d: Dict) -> int:
    before = text[max(0, d["start"] - 160):d["start"]].rsplit("\n", 1)[-1]
    if _OTHER.search(before):
        return _NOT_ITS_DATE
    if _EFFECTIVE.search(before) or _CITED.search(before) or (
            _THING_DATED.search(before) and re.search(r"\b(?:19|20)\d\d\b[^\n]*\n", text[:d["start"]])):     # after a date of its own
        return _LAST_RESORT
    if d["precision"] in ("day", "month") and _BESIDE.search(before):
        return _OWN_DATE
    return _PLAIN_DATE


def _later(b: Dict, a: Dict) -> bool:
    return (b["to_month"], b.get("day") or "") > (a["to_month"], a.get("day") or "")


def _sortkey(d: Dict):
    """Most precise first, then latest."""
    return (P.rank(d["precision"]), -(d.get("to_month") or 0), -(d.get("from_month") or 0),
            "" if not d.get("day") else "~" + d["day"])


def _own(text: str, d: Dict) -> bool:
    return not _NOT_OWN.search(text[max(0, d["start"] - 24):d["start"]])


_COVER_LINE_MAX = 100


def _cover(text: str) -> str:
    """The title / cover: the first six non-empty lines within 400 characters, keeping only
    TITLE-SHAPED lines — short (≤ 100 chars: a sentence of prose is body text, and its "launched
    in 2021" is not the document's date) and not a row of dates (≥ 3 dates on one line is a
    spreadsheet's header of month-ends, not a cover)."""
    kept, seen, total = [], 0, 0
    for ln in (text or "").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        seen += 1
        total += len(ln) + 1
        if len(ln) <= _COVER_LINE_MAX and len(P.find(P.unglue(ln))) < 3:
            kept.append(ln)
        if seen >= _COVER_LINES or total >= _COVER_CHARS:
            break
    return P.unglue("\n".join(kept))[:_COVER_CHARS]


def _stem(source: Optional[str]) -> str:
    name = os.path.basename(str(source or "").replace("\\", "/"))
    name = _EXT.sub("", name)
    name = _OUTLINE.sub("", name)
    return _VERSION.sub(" ", name)


def _title_year(c: str, d: Dict) -> bool:
    """A bare year on a cover is a TITLE's year ("2025 Technology Vision", "Market Report 2025")
    only when it opens or closes its line, or the line is a short title (≤ 5 words); mid-line it
    is a data point ("Units shipped 2019 across Europe")."""
    a = c.rfind("\n", 0, d["start"]) + 1
    b = c.find("\n", d["end"])
    b = len(c) if b < 0 else b
    line = c[a:b]
    head = re.sub(r"[\W_]+", "", c[a:d["start"]])
    tail = re.sub(r"[\W_]+", "", c[d["end"]:b])
    return not head or not tail or len(line.split()) <= 5


def cover_candidates(text: str, fy_start: int = 1) -> List[Dict]:
    c = _cover(text)
    out = []
    for d in P.find(c, fy_start=fy_start):
        if d.get("range") or not _own(c, d):
            continue
        if d["precision"] == "year" and not d.get("fiscal") and not _title_year(c, d):
            continue
        out.append({**d, "role": _role(c, d)})
    return out


def filename_candidates(source: Optional[str], fy_start: int = 1,
                        meta: Optional[Dict[str, str]] = None) -> List[Dict]:
    s = _stem(source)
    out = [d for d in P.find(s, compact=True, fy_start=fy_start)
           if not d.get("range") and _own(s, d)]
    if not any(d["precision"] == "day" for d in out):
        # "… Analysis 9.30": month.day, the year from another dated stamp in the name, else
        # from the file's own metadata (never after the file was created)
        stamp = (P.from_iso_timestamp((meta or {}).get("created") or "")
                 or P.from_iso_timestamp((meta or {}).get("modified") or ""))
        year = P.ym(out[0]["from_month"])[0] if out else None
        if year is None and stamp:
            year = P.ym(stamp["from_month"])[0]
        bound = stamp["to_month"] if stamp and year == P.ym(stamp["from_month"])[0] else None
        taken = [(d["start"], d["end"]) for d in out]
        for d in P.find_month_day(s, year, bound):
            if not any(d["start"] < b and a < d["end"] for a, b in taken) and _own(s, d):
                out.append(d)
    return [{**d, "role": _role(s, d)} for d in out]


def text_candidates(text: str, fy_start: int = 1) -> List[Dict]:
    """Labelled dates: "<marker>: <date>" anywhere, "<marker> <date>" at a line start, and
    "as at / snapshot / dated <date>" inline in the front matter."""
    t = (text or "")[:_TEXT_SCAN_CHARS]
    out, seen = [], set()

    def take(pos: int, window: int = 40):
        seg = t[pos:pos + window]
        got = P.find(seg, fy_start=fy_start)
        if got and got[0]["start"] <= 2:
            d = dict(got[0])
            d["start"] += pos
            d["end"] += pos
            if (d["start"], d["end"]) not in seen and not d.get("range"):
                seen.add((d["start"], d["end"]))
                out.append({**d, "role": _role(t, d)})

    for m in _MARK_COLON.finditer(t):
        take(m.end())
    for m in _MARK_LINE.finditer(t):
        take(m.end())
    for m in _MARK_INLINE.finditer(t[:_FRONT_CHARS]):
        take(m.end())
    return out


# a label, an event or a signature on a neighbouring line: the date is that thing's
_NOT_COVER = re.compile(
    r"\b(?:dates?|deadline|birth|dob|born|commence\w*|deliver\w*|meeting|hearing|invit\w*|before|due|"
    r"expir\w*|renew\w*|terminat\w*|clos(?:e|es|ing)|sign(?:ed|ature)|execut(?:ed|ion)|witness\w*|"
    r"founded|history|(?:letter|agreement|lease|contract)[ \t]+(?:of|dated))\b|[:：][ \t]*$", re.IGNORECASE)
_COVER_LABEL = re.compile(
    r"^[\W_]*(?:(?:report|document|issue|publication|version|release)[ \t]+)?date(?:d|[ \t]+of[ \t]+(?:issue|report))?"
    r"[\W_]*$", re.IGNORECASE)
_NEIGHBOUR_MAX = 60


def _beside_a_label(lines: List[str], i: int) -> bool:
    """Is one of the two lines above line `i`, or the one below it, a short line that names
    another thing's date?"""
    above = [ln for ln in lines[:i] if ln.strip()][-2:]
    below = [ln for ln in lines[i + 1:] if ln.strip()][:1]
    if above and _COVER_LABEL.match(above[-1]):
        return False
    return any(len(ln.strip()) <= _NEIGHBOUR_MAX and _NOT_COVER.search(ln) for ln in above + below)


def lone_line_date(text: str, fy_start: int = 1, latest: Optional[str] = None) -> List[Dict]:
    """The one full date that stands alone on a line near the front: the cover behind a notice
    page ("March 27, 2026" on page 2), or a letter's date under its letterhead. Only when every
    such line there states the same day (two different ones are a schedule, not a cover), no line
    beside it names another thing's date, and it is not after `latest`, the file's last stamp: an
    event comes after the invitation to it was written."""
    head = (text or "")[:_LONE_CHARS]
    if len(text or "") > _LONE_CHARS:                                    # the cut may leave half a line
        head = head[:head.rfind("\n") + 1]
    out, pos, lines = [], 0, head.split("\n")
    for i, raw in enumerate(lines):
        start, pos = pos, pos + len(raw) + 1
        if not 5 <= len(raw.strip()) <= 40 or not re.search(r"[^\W\d_]{3}", raw):     # a month in words, not a cell
            continue
        got = P.find(raw, fy_start=fy_start)
        if (len(got) != 1 or got[0]["precision"] != "day" or got[0].get("range")
                or re.sub(r"[\W_]+", "", raw[:got[0]["start"]] + raw[got[0]["end"]:])):
            continue
        d = got[0]
        if _beside_a_label(lines, i) or (latest and d["day"] > latest):
            return []
        out.append({**d, "start": d["start"] + start, "end": d["end"] + start, "role": _PLAIN_DATE})
    return out[:1] if len({d["day"] for d in out}) == 1 else []


def _latest_stamp(*stamps) -> Optional[str]:
    """The day after the file's latest stamp (time zones), or None when it carries none."""
    days = [s["day"] for s in stamps if s and s.get("day")]
    return (date.fromisoformat(max(days)) + timedelta(days=1)).isoformat() if days else None


_STAMP_ONLY = ("no date found in the document or its name — this is when the file was "
               "created or saved, not necessarily the date the document is about")


def _within(meta_d: Dict, d: Dict) -> bool:
    return d["from_month"] <= meta_d["from_month"] <= d["to_month"]


def _cand(basis: str, d: Dict) -> Dict:
    return {"basis": basis, "label": d["label"], "display": d["display"],
            "precision": d["precision"], "evidence": (d.get("text") or "")[:60]}


# Python libraries that build Office files stamp every file with their own template's dates
# (python-docx: 23 Dec 2013, python-pptx: 27 Jan 2013). Such a stamp says nothing about the
# document: a memo generated last week carries it unchanged. It is dropped, not used as a date.
_LIBRARY_STAMPS = frozenset({
    "2013-12-23T23:15:00Z",                          # python-docx default.docx
    "2013-01-27T09:14:16Z", "2013-01-27T09:15:58Z",  # python-pptx default.pptx
})


def _library_stamped(meta: Dict[str, str]) -> bool:
    """Every stamp the file carries is a known library template's."""
    vals = [str(meta.get(k) or "").strip() for k in ("created", "modified")]
    vals = [v for v in vals if v]
    return bool(vals) and all(v in _LIBRARY_STAMPS for v in vals)


def _this_month() -> int:
    from datetime import date
    t = date.today()
    return P.from_iso_timestamp(f"{t.isoformat()}T00:00:00Z")["to_month"]


def resolve(text: str, source: Optional[str] = None,
            meta: Optional[Dict[str, str]] = None, fy_start: int = 1,
            today: Optional[date] = None) -> Optional[Dict]:
    """The document's date, or None when nothing dates it. The result:

        {label, display, from_month, to_month, precision, day?, fiscal?, fiscal_src?,
         basis: metadata_created | metadata_modified | title | filename | text,
         evidence, corroborated_by?, note?, candidates: [...], resolver}

    `fy_start` is the fiscal-year start month fiscal labels are read under (see the module
    docstring: ingest records the calendar reading and `refiscal` re-maps it)."""
    meta = meta or {}
    aside = "\n".join(re.sub(r"^\[[^\]]*\]\s*", "", m.group(0)) for m in _ASIDE.finditer(text or "")
                      if m.group(0).startswith(("[header", "[footer")))
    text = _ASIDE.sub(lambda m: " " * len(m.group(0)), text or "")
    # no document is dated after the day it is read in (a stamp may be a day ahead: time zones)
    today = today or date.today()
    this_month = P.ordinal(today.year, today.month)
    latest_stamp = (today + timedelta(days=1)).isoformat()
    meta = {k: v for k, v in meta.items()
            if k not in ("created", "modified")
            or ((P.from_iso_timestamp(v or "") or {}).get("day") or "") <= latest_stamp}
    templated = _library_stamped(meta)
    if templated:
        meta = {k: v for k, v in meta.items() if k not in ("created", "modified")}
    created = P.from_iso_timestamp(meta.get("created") or "")
    modified = P.from_iso_timestamp(meta.get("modified") or "")
    # A document cannot be "as of" a date after the LATEST stamp its file carries. The creation
    # stamp alone is a poor bound: a file built from a 2013 template and saved last week was
    # "created" in 2013, and every date the document states since then was rejected as a target.
    stamps = [x["to_month"] for x in (created, modified) if x]
    bound = max(stamps) + 1 if stamps else None
    if templated:
        # the file's stamps were a library's, so the only bound left is today: a year stated
        # after it is still a target ("2030 Vision"), not the document's date
        bound = _this_month()

    sources = (("title", cover_candidates(text, fy_start)),
               ("filename", filename_candidates(source, fy_start, meta)),
               ("text", text_candidates(text, fy_start)))
    if aside and not any(d["role"] > _LAST_RESORT for _b, cands in sources for d in cands):
        sources += (("text", cover_candidates(aside, fy_start) + text_candidates(aside, fy_start)),)     # nothing in the body dates it
    if not any(d["role"] > _NOT_ITS_DATE for _b, cands in sources for d in cands):
        sources += (("text", lone_line_date(text, fy_start, _latest_stamp(created, modified))),)     # before falling back to the file's stamp
    fiscal_labels = any(d.get("fiscal_src") for _b, cands in sources for d in cands)
    chosen = chosen_basis = None
    rejected: List[Dict] = []
    bests = []
    for basis, cands in sources:
        usable = []
        for d in cands:
            if d["role"] == _NOT_ITS_DATE:
                rejected.append({**_cand(basis, d), "rejected": "a date it names, not its own"})
                continue
            if d["from_month"] > this_month or (d.get("day") or "") > today.isoformat():
                rejected.append({**_cand(basis, d), "rejected": "after the import day"})
                continue
            # an explicit US M.D.Y stamp in a file name outranks metadata: a copy's creation
            # stamp can predate the date the name states
            if bound is not None and d["from_month"] > bound and d.get("code") != "M.D.Y":
                if d["precision"] in ("day", "month") and not d.get("fiscal"):
                    # an exact date the document itself states (its cover, a labelled "Date:",
                    # a date code in its name) is its date even when every stamp on the file is
                    # older: a template or a stripped file keeps the stamp of the day it was made.
                    # Only vague dates (a year, a quarter, a fiscal label) are read as targets.
                    d = {**d, "after_stamp": True}
                else:
                    rejected.append({**_cand(basis, d), "rejected": "after the file was created"})
                    continue
            usable.append(d)
        if not usable:
            continue
        # a date with a label beats one without only by being later (the sort below): a revision is;
        # "Dated: 2 February 2025" under "Re: Services Agreement" is not
        role = max(min(d["role"], _PLAIN_DATE) for d in usable)
        usable = [d for d in usable if d["role"] >= role]
        if basis == "text":
            # the LATEST stated own-date (a revision adds a newer one), then precision
            usable.sort(key=lambda d: (-(d["to_month"]), P.rank(d["precision"]),
                                       "" if not d.get("day") else "~" + d["day"]))
            best = usable[0]
        else:
            best = sorted(usable, key=_sortkey)[0]
        bests.append((basis, best))
    # the date beside "Version", "Date" or "as of" first, whichever source states it; then title,
    # file name, text
    if bests:
        first = 0
        for i in range(1, len(bests)):
            a, b = bests[first][1], bests[i][1]
            # a labelled date takes over from the title's or the name's only when it is later: a
            # revision is; "Date: 3 January 2023" over a table of orders is not
            if b["role"] > a["role"] and (a["role"] < _PLAIN_DATE or _later(b, a)):
                first = i
        chosen_basis, chosen = bests.pop(first)
    for basis, best in bests:
        if (P.rank(best["precision"]) < P.rank(chosen["precision"])
                and chosen["from_month"] <= best["from_month"] and best["to_month"] <= chosen["to_month"]
                and not chosen.get("fiscal_src")):
            # a later source states the SAME period more exactly ("FY2025-26" on the cover,
            # "250909" in the name): the exact date refines the coarse one it sits inside
            rejected.append(_cand(chosen_basis, chosen))
            chosen, chosen_basis = best, basis
        else:
            rejected.append(_cand(basis, best))

    out: Optional[Dict] = None
    note = None
    if chosen is not None:
        out, note = _with_stamp(chosen, chosen_basis, chosen["text"][:60], meta)
        if chosen.get("after_stamp"):
            note = (note + "; " if note else "") + (
                "the document states a date later than every stamp on the file — the stated "
                "date is used (a template or reset stamp)")
        if chosen.get("fiscal_src"):
            out["fiscal_src"] = {**chosen["fiscal_src"], "basis": chosen_basis,
                                 "evidence": chosen["text"][:60]}
    elif created:
        out = {**P.public(created), "basis": "metadata_created",
               "evidence": meta.get("created")}
        note = _STAMP_ONLY
    elif modified:
        out = {**P.public(modified), "basis": "metadata_modified",
               "evidence": meta.get("modified")}
        note = _STAMP_ONLY
    if out is None:
        return None
    if note:
        out["note"] = note
    if rejected:
        out["candidates"] = rejected[:6]
    if fiscal_labels:
        out["fiscal_labels"] = True
    out["resolver"] = RESOLVER
    return out


def _with_stamp(chosen: Dict, basis: str, evidence: str, meta: Dict):
    """Step 2: the file's own stamp against a stated date -> (date, note)."""
    created = P.from_iso_timestamp(meta.get("created") or "")
    modified = P.from_iso_timestamp(meta.get("modified") or "")
    stamp = created or modified
    stamp_basis = "metadata_created" if created else "metadata_modified"
    pub = {k: v for k, v in P.public(chosen).items() if k != "fiscal_src"}
    if stamp and _within(stamp, chosen) and P.rank(chosen["precision"]) > 0:
        return ({**P.public(stamp), "basis": stamp_basis,
                 "evidence": (meta.get("created") if created else meta.get("modified")),
                 "corroborated_by": {"basis": basis, "display": chosen["display"],
                                     "evidence": evidence}}, None)
    note = None
    if stamp and not _within(stamp, chosen):
        note = (f"the file's own stamp says {stamp['display']} — ignored: it records when "
                f"this file was made (a copy, re-export or template), not the date the "
                f"document states")
    return {**pub, "basis": basis, "evidence": evidence}, note


def refiscal(d: Optional[Dict], meta: Optional[Dict[str, str]], fy_start: int) -> Optional[Dict]:
    """A stored resolver date re-mapped under the memory's fiscal-year start: when the date came
    from a fiscal label (`fiscal_src`), its interval is recomputed and step 2 (the file's stamp
    inside it refines it; outside it, ignored) re-runs. Anything else is returned unchanged."""
    src = (d or {}).get("fiscal_src")
    if not src:
        return d
    fd = P.fiscal_date(src, fy_start)
    if fd is None:
        return d
    out, note = _with_stamp(fd, src.get("basis") or d.get("basis"), src.get("evidence") or "",
                            meta or {})
    out["fiscal_src"] = src
    if note:
        out["note"] = note
    for k in ("candidates", "resolver"):
        if d.get(k) is not None:
            out[k] = d[k]
    return out


BASIS_TEXT = {
    "metadata_created": "the file's creation date",
    "metadata_modified": "the file's last-modified date",
    "title": "the title / cover",
    "filename": "the file name",
    "text": "a date the document states",
    "user": "set by you",
    "re-reading": "the period re-reading found (checked by the app)",
}


def explain(d: Optional[Dict]) -> str:
    """One line: "Feb 2021 · from the file name"."""
    if not d:
        return "Undated — nothing in the file, its name or its text dates it"
    why = BASIS_TEXT.get(d.get("basis"), d.get("basis") or "")
    s = f"{d.get('display')} · " + (why if d.get("basis") == "user" else f"from {why}")
    cb = d.get("corroborated_by")
    if cb:
        s += f" (matches {BASIS_TEXT.get(cb.get('basis'), cb.get('basis'))})"
    return s
