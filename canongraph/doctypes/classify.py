"""Deterministic document typing (cg36): what KIND of document is this?

Pure: a file name, the opening of the text and the shapes of its tables in, one type out — with
the evidence that decided it. No model, no clock, no store. The same document always gets the
same type, so the extraction route it picks (doctypes/profiles.py) is reproducible.

SCORING. Each type collects points from four kinds of signal, strongest first:

  name       the file name (index prefixes like "1.2.4.3_" and the extension removed)   3 points
  tables     the column headers of its tables (a pipeline's Stage/Probability/Close date;
             a census's Job title/Department/Start date; a P&L's Revenue/EBITDA rows)   2-3 points
  text       the opening and the headings (WHEREAS / "This Agreement"; "This policy applies";
             speaker turns; "Board of Directors"; "due diligence")                       2 points
  extension  a .pptx with nothing else is a deck; a spreadsheet leans financial          1 point

The highest score wins when it reaches MIN_SCORE (2); ties go to the earlier type in `TYPES`
(more specific types first). Below that the document is `other` — routed like any document, so a
miss costs nothing but the type label. A person's correction (doctypes/events.py) always wins.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# (key, label) — the order is the tie-break: specific before generic
TYPES: Tuple[Tuple[str, str], ...] = (
    ("expert_call", "Expert call"),
    ("transcript", "Transcript / meeting notes"),
    ("ip_schedule", "IP schedule / register"),
    ("cap_table", "Cap table"),
    ("release_notes", "Release notes"),
    ("policy", "Policy / boilerplate"),
    ("contract", "Contract / legal agreement"),
    ("fdd", "Financial due diligence"),
    ("cdd", "Commercial due diligence"),
    ("legal_dd", "Legal due diligence"),
    ("dd_report", "Due-diligence report"),
    ("deal_note", "Deal note / memo"),
    ("board_pack", "Board pack / management report"),
    ("pipeline_export", "Pipeline / CRM export"),
    ("census", "Census / HR data"),
    ("org_chart", "Org chart"),
    ("financial_model", "Financial model / accounts"),
    ("collateral", "Marketing / product collateral"),
    ("investor_deck", "Investor / management deck"),
    ("deck", "Deck"),
    # G1: set by a person only (no cue scores it): our own / the advisor's analysis, kept apart
    # from management's figures (conflicts/classify.py: `different_view`)
    ("advisor_analysis", "Independent analysis (advisor)"),
    ("other", "Other"),
)
TYPE_KEYS = tuple(k for k, _ in TYPES)
LABELS = dict(TYPES)
_ORDER = {k: i for i, k in enumerate(TYPE_KEYS)}
MIN_SCORE = 2.0

_SPREADSHEET = {".xlsx", ".xlsm", ".xls", ".xlsb", ".csv", ".tsv", ".ods", ".numbers"}
_DECK = {".pptx", ".ppt", ".key", ".odp"}
_INDEX_PREFIX = re.compile(r"^\s*(?:\d+(?:\.\d+)*)[\s._-]+(?=\S)")


def stem(name: Optional[str]) -> str:
    """The file name a person reads: directory, extension(s) and a data-room index prefix
    ("1.2.4.3_") removed; separators as spaces; lower case."""
    base = os.path.basename(str(name or ""))
    for _ in range(2):                       # "x.pdf.pdf"
        root, ext = os.path.splitext(base)
        if ext and len(ext) <= 6 and re.fullmatch(r"\.[A-Za-z0-9]+", ext):
            base = root
    base = _INDEX_PREFIX.sub("", base)
    base = re.sub(r"[_]+", " ", base)
    return " ".join(base.split()).casefold()


def extension(name: Optional[str]) -> str:
    base = os.path.basename(str(name or ""))
    root, ext = os.path.splitext(base)
    if ext.lower() == ".pdf":
        r2, e2 = os.path.splitext(root)       # "deck.pptx.pdf" is still a pdf
        return ".pdf"
    return ext.lower()


# ── name signals (3 points) ─────────────────────────────────────────────────────────────────
_W = r"(?<![a-z0-9])"
_E = r"(?![a-z])"          # "POLICY3" still reads as policy


def _rx(*alts: str) -> "re.Pattern[str]":
    return re.compile(_W + "(?:" + "|".join(alts) + ")" + _E, re.IGNORECASE)


NAME = {
    "expert_call": _rx(r"expert (?:call|interview|network)s?(?: summary| notes| transcript)?",
                       r"call with (?:an )?expert"),
    "transcript": _rx(r"transcripts?", r"meeting notes", r"call notes", r"interview notes",
                      r"recording", r"notes from"),
    "ip_schedule": _rx(r"ip (?:schedule|register|list|assets?|portfolio|rights)",
                       r"intellectual property(?: schedule| register| list| rights)?",
                       r"(?:patent|trade ?mark|trademark|domain(?: name)?|licen[cs]e)s?"
                       r" (?:schedule|register|list|portfolio)",
                       r"schedule of (?:ip|intellectual property|patents|trade ?marks)"),
    "cap_table": _rx(r"cap(?:ital)? table", r"capitali[sz]ation table", r"share ?holders? register",
                     r"register of members", r"option ledger", r"fully diluted"),
    "release_notes": _rx(r"release notes?", r"release log", r"change ?log", r"what'?s new",
                         r"version history", r"product release"),
    "policy": _rx(r"polic(?:y|ies)", r"code of conduct", r"procedures?", r"handbook",
                  r"modern slavery statement", r"terms (?:and|&) conditions", r"t ?& ?cs?",
                  r"tcs", r"terms of (?:service|use|business)", r"terms an?d? c\w*", r"product terms", r"privacy",
                  r"whistle ?blowing", r"business continuity plan", r"guidelines?",
                  r"templates?", r"standard (?:nda|mnda|contractor agreement|terms)",
                  r"contract template", r"acceptable use", r"disclaimer"),
    "contract": _rx(r"agreements?", r"contracts?(?: of employment)?", r"spa", r"mnda", r"nda",
                    r"sale and purchase", r"share purchase", r"service agreement", r"msa",
                    r"statement of works?", r"sow", r"offer (?:letter|ltr)", r"offer",
                    r"employment", r"licen[cs]e(?: renewal)?", r"idiq", r"lease", r"addendum",
                    r"amendment", r"executed", r"signed", r"engagement letter",
                    r"increase letter", r"side letter", r"term sheet", r"solicitation"),
    "fdd": _rx(r"fdd", r"financial (?:due diligence|dd)", r"qoe", r"quality of earnings",
               r"financial diligence"),
    "cdd": _rx(r"cdd", r"commercial (?:due diligence|dd|diligence)", r"market dd"),
    "legal_dd": _rx(r"ldd", r"legal (?:due diligence|dd|diligence)", r"red flag report",
                    r"legal red flags?"),
    "dd_report": _rx(r"due diligence", r"dd(?: report)?", r"vdd", r"tech(?:nology)? dd",
                     r"tax dd", r"diligence (?:report|findings)", r"audit findings(?: report)?"),
    "deal_note": _rx(r"deal (?:notes?|memo|summary|update)", r"(?:ic|investment) memo(?:randum)?",
                     r"investment committee", r"investment (?:thesis|case)", r"deal review",
                     r"screening memo"),
    "board_pack": _rx(r"board (?:meeting|pack|deck|papers?|report|minutes|update)",
                      r"management report", r"monthly (?:report|pack|update)",
                      r"mi pack", r"kpi pack", r"investor update", r"company update",
                      r"quarterly (?:report|update)", r"lender report", r"management pack"),
    "pipeline_export": _rx(r"pipeline", r"crm", r"salesforce export", r"hubspot",
                           r"opportunit(?:y|ies)(?: report| export| list)?", r"deal (?:list|log|tracker)",
                           r"sales (?:tracker|forecast)", r"bookings", r"leads"),
    "census": _rx(r"census", r"headcount", r"employee (?:list|data)", r"staff list",
                  r"contractors(?: as at| list)?", r"payroll", r"hr data", r"people data",
                  r"roster"),
    "org_chart": _rx(r"org ?-?charts?", r"organi[sz]ation(?:al)? chart", r"organogram",
                     r"org structure", r"sales org", r"group structure", r"structure chart"),
    "financial_model": _rx(r"management accounts", r"accounts", r"forecasts?", r"budget",
                           r"financial model", r"p ?& ?l", r"profit and loss",
                           r"balance sheet", r"cash ?flow", r"arr cube", r"arr", r"revenue",
                           r"invoice(?: schedule| sch)?", r"valuation", r"lbo",
                           r"bus(?:iness)? plan forecasts?", r"financials", r"annual report",
                           r"annual return", r"statutory accounts"),
    "investor_deck": _rx(r"investor (?:presentation|deck|pitch)", r"pitch deck",
                         r"management presentation", r"mgmt presentation", r"teaser",
                         r"information memorandum", r"cim", r"capital markets day",
                         r"roadshow"),
    "collateral": _rx(r"case stud(?:y|ies)", r"white ?papers?", r"whipepaper", r"brochure",
                      r"data ?sheet", r"one ?pager", r"product (?:sheet|brief|overview)",
                      r"customer story", r"battle ?cards?", r"faq",
                      r"solution brief", r"key benefits", r"usps?", r"newsletter",
                      r"product update", r"sales training", r"marketing"),
}

# ── text signals (2 points each; read from the opening TEXT_WINDOW characters) ──────────────
TEXT_WINDOW = 4000
TEXT = {
    "contract": _rx(r"this agreement", r"whereas", r"in witness whereof", r"hereinafter",
                    r"the parties agree", r"governing law", r"entire agreement",
                    r"terms of (?:your )?employment", r"we are pleased to offer"),
    "policy": _rx(r"this policy (?:applies|sets out|is)", r"purpose of this policy",
                  r"scope of this policy", r"policy statement", r"all employees (?:must|should)",
                  r"terms and conditions"),
    "board_pack": _rx(r"board of directors", r"board meeting", r"board pack",
                      r"management report", r"kpi dashboard"),
    "expert_call": _rx(r"expert call", r"expert network", r"compliance reminder",
                       r"this call is not recorded"),
    "ip_schedule": _rx(r"patent (?:no|number)", r"trade ?mark (?:no|number)",
                       r"registration (?:no|number)", r"filing date", r"application (?:no|number)",
                       r"schedule\s+of\s+(?:registered\s+)?(?:trade\s?marks?|patents?|designs?)",
                       r"trade[\s-]?marks?\s+applications?\s+and\s+registrations?",
                       r"registrations?\s+and\s+applications?",
                       r"patent\s+applications?\s+and\s+registrations?"),
    "cap_table": _rx(r"cap(?:ital)? table", r"fully diluted", r"shares outstanding",
                     r"option pool"),
    "release_notes": _rx(r"release notes", r"bug fixes", r"new features", r"known issues"),
    "dd_report": _rx(r"due diligence", r"scope of (?:our )?work", r"red flags?",
                     r"key findings", r"basis of (?:information|preparation)"),
    "collateral": _rx(r"case study", r"white ?paper", r"book a demo", r"contact us",
                      r"request a demo", r"learn more", r"www\.", r"key features",
                      r"features (?:and|&) benefits", r"key benefits", r"how it works",
                      r"get in touch", r"find out more", r"all rights reserved",
                      r"(?:sales|info|enquiries)@", r"discover how", r"our solution"),
}
# A transcript is several SPEAKERS taking turns (each label repeated), or a run of timestamps —
# not a form of "Field Name: value" lines (an evaluation, a schedule, a CV).
TRANSCRIPT_MIN_TURNS = 8
_STAMP = re.compile(r"(?m)^\s*\[?\(?\d{1,2}:\d{2}(?::\d{2})?\]?\)?\s+\S")
# a speaker is "Speaker 2" or a person's name (two or three capitalised words) — a one-word label
# ("Date:", "Type:", "Buyer:") is a form field
_SPEAKER = re.compile(r"(?m)^\s*((?:speaker\s*\d+)|(?:[A-Z][a-z][\w.'’-]*(?: [A-Z][\w.'’-]+){1,2}))"
                      r"\s*(?:\(?\[?\d{1,2}:\d{2}(?::\d{2})?\]?\)?)?\s*:\s+\S")


def transcript_turns(head: str) -> int:
    """Speaker turns in `head`: timestamps, or labels of at least two speakers who each speak
    three or more times. 0 when it does not read as a conversation."""
    stamps = len(_STAMP.findall(head))
    if stamps >= TRANSCRIPT_MIN_TURNS:
        return stamps
    import collections as _c
    c = _c.Counter(m.casefold() for m in _SPEAKER.findall(head))
    talkers = {k: v for k, v in c.items() if v >= 3}
    turns = sum(talkers.values())
    return turns if len(talkers) >= 2 and turns >= TRANSCRIPT_MIN_TURNS else 0

# ── table signals (header vocabulary) ───────────────────────────────────────────────────────
HEADERS = {
    "pipeline_export": {"stage", "probability", "close date", "expected close", "opportunity",
                        "opportunity name", "deal", "deal name", "owner", "account",
                        "account name", "pipeline", "forecast category", "weighted",
                        "amount", "lead source", "win probability", "status"},
    "census": {"employee", "employee name", "employee id", "job title", "title", "department",
               "start date", "salary", "base salary", "location", "manager", "grade",
               "date of birth", "gender", "fte", "contract type", "nationality", "notice period"},
    "org_chart": {"reports to", "manager", "line manager", "position", "role", "level"},
    "financial_model": {"revenue", "ebitda", "gross margin", "gross profit", "opex", "cogs",
                        "net income", "arr", "mrr", "budget", "forecast", "actual", "variance",
                        "fy", "ytd", "total revenue", "operating profit", "cash"},
}
_MONTHISH = re.compile(r"^(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*[\s'-]*"
                       r"\d{0,4}|q[1-4][\s'-]*(?:fy)?\d{0,4}|fy\s?\d{2,4}|\d{4}(?:-\d{2})?|"
                       r"h[12]\s?\d{0,4})$", re.IGNORECASE)


def _norm_header(h: Any) -> str:
    return " ".join(re.sub(r"[^a-z0-9%& ]+", " ", str(h or "").casefold()).split())


def _headers(tables: Optional[Sequence[Dict[str, Any]]]) -> List[List[str]]:
    out = []
    for t in tables or []:
        cols = []
        for c in t.get("columns") or []:
            cols.append(_norm_header(c.get("label") or c.get("name") if isinstance(c, dict)
                                     else c))
        out.append([c for c in cols if c])
    return out


def _table_scores(tables) -> Dict[str, Tuple[float, str]]:
    """{type: (points, why)} from the tables' headers."""
    out: Dict[str, Tuple[float, str]] = {}
    hs = _headers(tables)
    if not hs:
        return out
    for typ, vocab in HEADERS.items():
        best = 0
        for cols in hs:
            hit = sum(1 for c in set(cols) if c in vocab)
            best = max(best, hit)
        need = 3 if typ != "org_chart" else 2
        if best >= need:
            out[typ] = (3.0 if best >= need + 2 else 2.0,
                        f"its tables have {typ.replace('_', ' ')} columns ({best} matching)")
    # period columns (months / quarters / FY) across a table: a model or accounts
    periodic = max((sum(1 for c in cols if _MONTHISH.match(c)) for cols in hs), default=0)
    if periodic >= 4:
        p, why = out.get("financial_model", (0.0, ""))
        out["financial_model"] = (p + 2.0, (why + "; " if why else "") +
                                  f"a table has {periodic} period columns")
    return out


# types whose route reads LESS of the document (policy: search-only; ip_schedule: no prose)
GUARDED = ("policy", "ip_schedule")


def _evidenced(typ: str, reasons: List[str]) -> bool:
    """Content evidence for a guarded type: the document's own text or tables back the name, or
    the text alone is strong (two different phrases). A name alone is not evidence."""
    named = any(r.startswith("its name") for r in reasons)
    content = [r for r in reasons if not r.startswith("its name")]
    if typ == "ip_schedule":              # no-prose route: a name AND the text must both say so
        return named and bool(content)
    return bool(content) if named else any(r.startswith("its opening says") and r.count(",") >= 1
                                           or r.startswith("its tables") for r in content)


def classify(name: Optional[str], text: Optional[str] = None,
             tables: Optional[Sequence[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """`{type, label, basis, why: [..], scores: {type: points}}` for one document. Pure."""
    st = stem(name)
    ext = extension(name)
    head = (text or "")[:TEXT_WINDOW]
    scores: Dict[str, float] = {}
    why: Dict[str, List[str]] = {}

    def add(typ, pts, reason):
        scores[typ] = scores.get(typ, 0.0) + pts
        why.setdefault(typ, []).append(reason)

    for typ, rx in NAME.items():
        m = rx.search(st)
        if m:
            add(typ, 3.0, f"its name says {m.group(0)!r}")
    turns = transcript_turns(head)
    if turns:
        add("transcript", 2.0, f"its text reads as {turns} speaker turns")
    for typ, rx in TEXT.items():
        hits = {" ".join(m.group(0).casefold().split()) for m in rx.finditer(head)}
        if hits:
            # one phrase is a hint ("due diligence" is a product word in a compliance brochure;
            # "terms and conditions" closes a letter); two different ones are a signal
            add(typ, 2.0 if len(hits) >= 2 else 1.0,
                "its opening says " + ", ".join(repr(h) for h in sorted(hits)[:3]))
    for typ, (pts, reason) in _table_scores(tables).items():
        add(typ, pts, reason)
    if ext in _DECK:
        add("deck", 2.0, "a slide deck")
    if ext in _SPREADSHEET:
        add("financial_model", 0.5, "a spreadsheet")
    # A deck that names a board meeting is a board pack; a spreadsheet named "revenue" is a model
    # (already scored). "Standard"/"template" agreements are boilerplate, not a deal's contract:
    # the policy name rule matched them; take the contract points away so the template wins.
    if any(r.startswith("its name") for r in why.get("policy", [])) and \
            "contract" in scores and re.search(
            r"(?<![a-z])(?:standard|template|t ?& ?cs?|tcs|terms)(?![a-z])", st):
        scores["contract"] -= 3.0
    # A NAME ALONE never sends a document to a route that reads less of it (search-only / no-prose:
    # `GUARDED`). It needs content evidence too — its text (two different phrases) or, for a name
    # that says so, its text AND name. A filled-in "template" workbook, a "terms analysis" or
    # "guidelines" spreadsheet, a letter that cites registration numbers stay readable.
    for typ in GUARDED:
        if typ in scores and not _evidenced(typ, why.get(typ, [])):
            del scores[typ]
            why.pop(typ, None)
    # an "Offer" / "employment" letter about one person is a contract, never a census
    # a tie with ip_schedule goes to the readable type: an IP assignment agreement, an IP policy
    # or a patent-portfolio deck must never fall to the no-prose route on a coin flip
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0] == "ip_schedule",
                                                    _ORDER.get(kv[0], 99)))
    if not ranked or ranked[0][1] < MIN_SCORE:
        return {"type": "other", "label": LABELS["other"], "basis": "default",
                "why": ["nothing in its name, text or tables reads as a known kind"],
                "scores": {k: round(v, 2) for k, v in scores.items()}}
    top = ranked[0][0]
    basis = "name" if any(r.startswith("its name") for r in why.get(top, [])) else \
        ("tables" if any(r.startswith("its tables") or "period columns" in r
                         for r in why.get(top, [])) else "text")
    return {"type": top, "label": LABELS[top], "basis": basis, "why": why.get(top, []),
            "scores": {k: round(v, 2) for k, v in ranked}}


def valid(typ: Any) -> bool:
    return isinstance(typ, str) and typ in LABELS
