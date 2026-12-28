"""The call's digest — what was said that matters, with minutes, and where it disagrees with the
documents. Deterministic and model-free: sentences are read for a number that belongs to a named
measure (churn, revenue, headcount, ...), and for the words people use to settle something ("we
agreed", "the decision was") or to take something on ("I will send", "action:", "by Friday").

Cues are deliberately few and plain. A sentence the cues miss is a miss, never an invention: every
line carries the minute and the speaker it came from, so a person can check it in one click.

CONFLICTS WITH DOCUMENTS. A figure stated on the call is compared with the same measure in the
other documents of the memory (a sentence with the same measure word and a number of the same
kind: a percentage with a percentage, an amount of money with an amount of money, a count with a
count). A different value is reported as a DIFFERENCE with both citations, in words that do not
claim to know which is right ("the call puts churn at 8.2%, the memorandum says 5.1%"): the scope
may differ (logo churn against revenue churn), which only a person can tell.
"""
from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Tuple

from . import render as R
from .model import CAPITALS

MAX_FIGURES = 12
MAX_DOC_SCAN = 400_000
MAX_PER_DOC = 40

# measure word -> (key, label)
_MEASURES: List[Tuple[str, str, str]] = [
    (r"net revenue retention|net retention|nrr|net dollar retention", "net_retention", "net revenue retention"),
    (r"gross retention|logo retention", "retention", "retention"),
    (r"churn", "churn", "churn"),
    (r"retention", "retention", "retention"),
    (r"ebitda", "ebitda", "EBITDA"),
    (r"gross margin|margins?", "margin", "margin"),
    (r"arr|annual recurring revenue", "arr", "ARR"),
    (r"mrr", "mrr", "MRR"),
    (r"revenues?|sales", "revenue", "revenue"),
    (r"bookings", "bookings", "bookings"),
    (r"backlog", "backlog", "backlog"),
    (r"pipeline", "pipeline", "pipeline"),
    (r"headcount|ftes?|employees|engineers|staff", "headcount", "headcount"),
    (r"cloud (?:bill|cost|spend)|hosting cost", "cloud_cost", "cloud cost"),
    (r"run[- ]rate", "run_rate", "run-rate cost"),
    (r"capex|capital expenditure", "capex", "capex"),
    (r"opex|operating expenses?", "opex", "opex"),
    (r"discount(?:ing)?", "discount", "discounting"),
    (r"price (?:increase|rise)|prices", "price", "prices"),
    (r"growth", "growth", "growth"),
    (r"cac|customer acquisition cost", "cac", "CAC"),
    (r"ltv|lifetime value", "ltv", "LTV"),
    (r"cost|costs|spend", "cost", "cost"),
]
_MEASURE_RX = [(re.compile(rf"\b(?:{p})\b", re.IGNORECASE), k, lab) for p, k, lab in _MEASURES]

_SCALE = {"k": 1e3, "thousand": 1e3, "m": 1e6, "mm": 1e6, "million": 1e6, "mn": 1e6,
          "b": 1e9, "bn": 1e9, "billion": 1e9}
_NUM = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_RX_PCT = re.compile(rf"(?P<n>{_NUM})\s*(?:%|percent\b|per cent\b|pct\b|percentage points?)", re.IGNORECASE)
_RX_MONEY = re.compile(
    rf"(?:[$€£]\s?(?P<n1>{_NUM})\s*(?P<s1>k|mm|mn|m|bn|b|thousand|million|billion)?\b)"
    rf"|(?:(?P<n2>{_NUM})\s*(?P<s2>thousand|million|billion|k|mm|mn|m|bn)\s*(?:dollars|usd|eur|euros|pounds|gbp)?\b)",
    re.IGNORECASE)
_RX_COUNT = re.compile(
    rf"(?P<n>{_NUM})\s+(?:ftes?|full[- ]time (?:employees|equivalents)|employees|engineers|people|"
    rf"staff|customers|accounts|stores|sites|locations|clients)\b", re.IGNORECASE)
_RX_X = re.compile(rf"(?P<n>\d+(?:\.\d+)?)\s*x\b", re.IGNORECASE)

_SENT = re.compile(rf"(?<=[.!?])\s+(?=[{CAPITALS}\[])")
# a person's name: a capital first, hyphens and apostrophes allowed ("Per-Olav", "Øyvind", "O'Hara")
_SMALL = rf"(?:(?![{CAPITALS}])[^\W\d_])"
_PERSON = rf"[{CAPITALS}]{_SMALL}+(?:[-'’][{CAPITALS}]?{_SMALL}+)*"

_DECISION = re.compile(
    r"\b(?:we|they|i|you)(?:'ve|’ve| have)?\s+(?:all\s+)?(?:agreed|decided|resolved|settled)\b"
    r"|\bthe decision (?:was|is)\b|\bdecision:|\bit was agreed\b|\bwe(?:'|’)?ll go with\b"
    r"|\bwe will go with\b|\blet(?:'|’)?s go with\b|\bwe are going with\b"
    r"|(?<!\bif )(?<!\bwhether )\bwe(?:'|’)re going with\b", re.IGNORECASE)
_ACTION = re.compile(
    r"\baction(?: items?)?\s*[:\-]|\bnext steps?\b|\bfollow[- ]?up\b"
    r"|\b(?:i|we)(?:'ll|’ll| will| shall| can| am going to|'m going to|’m going to)\s+(?:send|share|circulate|get back|provide|schedule|"
    r"set up|draft|prepare|review|confirm|forward|email|put together|come back|write|update|check|look into|look at|"
    r"follow up|take (?:that|this|it|the)|own (?:that|this|it|the)|pick (?:that|this|it) up|handle|arrange|book|organi[sz]e|"
    r"sort|line up|reach out|ask|loop|build|run|prepare|compile|collect|gather|chase|raise|propose|document|"
    r"clarify|find out|investigate|revert|report back|get (?:you|them|us|it|that|this|the)|have (?:it|that|this|the))\b"
    r"|\blet me (?:take|handle|draft|send|check|look|follow|own|pick|get|do|put|set|arrange|prepare|circulate|update|"
    r"write|come|confirm|share|review|sort|chase)\b"
    r"|\bi(?:'ve|’ve| have) got (?:that|this|it)\b"
    r"|\b[^\W\d_]+(?:[-'’][^\W\d_]+)*\s+(?:to|will)\s+(?:send|share|circulate|provide|"
    r"schedule|draft|prepare|follow up|confirm|forward|email)\b"
    r"|\b(?:can|could) you (?:send|share|provide|confirm|forward)\b", re.IGNORECASE)
_DUE = re.compile(
    r"\b(?:by|before) (?:(?:the\s+)?(?:this|next|end of)\s+)?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"week|month|quarter|day|tomorrow|eod|eow|q[1-4]|january|february|march|april|may|june|july|"
    r"august|september|october|november|december)\b|\bnext week\b|\bon (?:monday|tuesday|wednesday|"
    r"thursday|friday)\b|\btomorrow\b", re.IGNORECASE)
_OWNER = re.compile(rf"(?:action[^:]*:\s*)?\b({_PERSON}(?:\s{_PERSON})?)\s+(?:to|will)\s+\w+")
_TASKS = (r"(?:check|send|share|prepare|chase|follow up|look into|confirm|provide|draft|set up|book|arrange|"
          r"circulate|forward|email|find out|update|review|pick up|put together|come back|report back)")
# "Mette, could you check ...": asked of a named person
_ASKED = re.compile(rf"\b({_PERSON}(?:\s{_PERSON})?),\s+(?i:(?:can|could|would|will) you (?:please )?{_TASKS})\b")
# "We need to get the auditors in before May": a task with a date to do it by
_NEEDED = re.compile(
    r"(?i)(?<!\bdo )(?<!\bdid )\bwe (?:need to|have to|must) (?:get|send|sign|file|submit|finish|complete|close|"
    r"agree|book|arrange|prepare|deliver|renew|confirm|hire|appoint|decide|share|provide|set up)\b[^.!?]{0,80}?"
    r"\b(?:before|by) (?:(?:the )?end of |next )?(?:monday|tuesday|wednesday|thursday|friday|week|month|quarter|"
    r"year|january|february|march|april|may|june|july|august|september|october|november|december)\b")


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def _sentences(text: str) -> List[str]:
    return [s.strip() for s in _SENT.split(text) if s.strip()]


def _measure_in(sentence: str, start: int, end: int) -> Optional[Tuple[str, str]]:
    """The measure a number belongs to: the nearest measure word BEFORE it (within 70 characters,
    the longest phrase when several end at the same place: "net revenue retention" over
    "retention"), else one right after it as "in revenue" / "of EBITDA". A measure word further
    away is not the number's — the figure is then left out rather than attributed by guess."""
    best = None
    window = sentence[max(0, start - 70):start]
    base = max(0, start - 70)
    for rx, key, label in _MEASURE_RX:
        for m in rx.finditer(window):
            cand = (len(window) - m.end(), -(m.end() - m.start()), key, label)
            if best is None or cand < best:
                best = cand
    if best:
        return best[2], best[3]
    after = sentence[end:end + 50]
    m = re.match(r"\s*(?:in|of|for|from|on)\s+(?:[\w-]+\s+){0,2}?(?=\w)", after, re.IGNORECASE)
    if m:
        for rx, key, label in _MEASURE_RX:
            hit = rx.match(after[m.end():])
            if hit:
                return key, label
    return None


def _claim(sentence: str, shown: str = "", measure: str = "", unit: str = "") -> Dict[str, Any]:
    """A figure of a spoken or written sentence as the SAME claim shape the conflicts classifier
    reads (cg58 what_changed / conflicts/classify.py), so calls and documents share one rule for
    change-vs-level, progress so far, period and basis."""
    from ..conflicts import scope as SC
    return {"vtype": "number", "aspect": measure, "quote": sentence or "", "value_text": shown,
            "value": {"text": shown, "unit": unit}, "scope": SC.scope_of(sentence or "", measure or None)}


def is_delta(sentence: str, start: int, end: int) -> bool:
    """Is the number at [start, end) a CHANGE ("dropped 50%", "a 12% decline") rather than a level?
    The conflicts classifier decides (`classify.is_change`)."""
    from ..conflicts import classify as K1
    return K1.is_change(_claim(sentence, sentence[start:end]))


def delta_of(sentence: str, shown: str) -> Optional[bool]:
    i = sentence.find(shown)
    return None if i < 0 else is_delta(sentence, i, i + len(shown))


def figures_in(sentence: str) -> List[Dict[str, Any]]:
    """Numbers in one sentence that belong to a named measure: {measure, label, unit, value, text, delta}."""
    out: List[Dict[str, Any]] = []
    taken: List[Tuple[int, int]] = []

    def add(m, unit: str, value: float, shown: str, got=None):
        if any(a < m.end() and m.start() < b for a, b in taken):
            return
        got = got or _measure_in(sentence, m.start(), m.end())
        if not got:
            return
        taken.append((m.start(), m.end()))
        out.append({"measure": got[0], "label": got[1], "unit": unit, "value": value,
                    "text": shown, "delta": is_delta(sentence, m.start(), m.end())})

    for m in _RX_PCT.finditer(sentence):
        add(m, "%", _num(m.group("n")), f"{m.group('n')}%")
    for m in _RX_MONEY.finditer(sentence):
        n = m.group("n1") or m.group("n2")
        sc = (m.group("s1") or m.group("s2") or "").lower()
        mult = _SCALE.get(sc, 1.0)
        val = _num(n) * mult
        if mult == 1.0 and val < 1000 and not sentence[max(0, m.start() - 1):m.start()] in "$€£":
            continue
        shown = m.group(0).strip().rstrip(".,")
        add(m, "money", val, shown)
    for m in _RX_COUNT.finditer(sentence):
        noun = m.group(0).lower()
        kind = (("headcount", "headcount") if re.search(r"fte|employee|engineer|people|staff", noun)
                else ("customers", "customers") if re.search(r"customer|account|client", noun)
                else ("sites", "sites"))
        add(m, "count", _num(m.group("n")), m.group(0).strip(), kind)
    for m in _RX_X.finditer(sentence):
        add(m, "x", float(m.group("n")), m.group(0))
    return out


# A figure read OUT of a document ("the memorandum says churn was 5.1 percent") is the document's
# figure, not the speaker's: it is listed, but never set against the documents.
_QUOTING = re.compile(
    r"\b(?:memorandum|cim|deck|model|report|document|presentation|data room|spreadsheet|slides?|"
    r"page|plan|forecast|budget|file|summary|paper|brochure)\b", re.IGNORECASE)
_SAYS = re.compile(r"\b(?:says?|said|states?|stated|shows?|showed|reports?|reported|lists?|reads?|"
                   r"according to|per the|indicates?)\b", re.IGNORECASE)


def quotes_a_document(sentence: str) -> bool:
    return bool(_QUOTING.search(sentence) and _SAYS.search(sentence))


def _turn_items(lines: List[Dict[str, Any]]):
    for t in lines:
        loc = f"{t['ts']} · {t['speaker']}"
        for s in _sentences(t["text"]):
            yield t, loc, s


def call_figures(lines: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen = set()
    for t, loc, s in _turn_items(lines):
        for f in figures_in(s):
            key = (f["measure"], f["unit"], round(f["value"], 6))
            if key in seen:
                continue
            seen.add(key)
            out.append({**f, "speaker": t["speaker"], "ts": t["ts"], "locator": loc,
                        "quote": s[:240], **({"from_document": True} if quotes_a_document(s) else {})})
    return out


def _owner(sentence: str, speaker: str) -> Optional[str]:
    asked = _ASKED.search(sentence)
    if asked:
        return asked.group(1)
    if re.match(r"^(?:i|i'll|i’ll)\b", sentence, re.IGNORECASE) or re.search(
            r"(?i)\bi(?:'ll|’ll| will| can| am going to|'m going to|’m going to|'ve got|’ve got| have got)\b|\blet me\b",
            sentence):
        return speaker                                  # cg228: a first-person commitment is the speaker's
    m = _OWNER.search(sentence)
    return m.group(1) if m else None


# cg232: a first-person line that is a question, reported speech, a feeling, or what "we can" do (a
# capability: "we can handle twice the volume") is no commitment
_FIRST = re.compile(r"(?i)^(?:i|we)(?:'|’|\s)|^let me\b")
_NOT_COMMITMENT = re.compile(
    r"\?\s*$"
    r"|\b(?:said|says|told|tells|mentioned|asked|claimed|wrote|thought|promised)\b[^.]{0,40}\b(?:i|we|he|she|they)(?:'ll|’ll| will| can)\b"
    r"|\bi(?:'ve|’ve| have) got (?:that|this|the|a) (?:feeling|impression|sense|idea|thought|hunch|question)"
    r"|^\s*we can\b(?![^.]{0,80}\b(?:by|before|tomorrow|today|tonight|next week|this week|monday|tuesday|wednesday|thursday|"
    r"friday|end of|afterwards|after the call|offline)\b)", re.IGNORECASE)


def _commitment(s: str) -> bool:
    """An action cue that is not only a first-person line ruled out by `_NOT_COMMITMENT`."""
    if _ASKED.search(s) or (_NEEDED.search(s) and not s.endswith("?")):
        return True
    blocked = bool(_NOT_COMMITMENT.search(s))
    return any(not (blocked and _FIRST.match(m.group(0))) for m in _ACTION.finditer(s))


def call_cues(lines: List[Dict[str, Any]]):
    decisions, actions = [], []
    seen = set()
    for t, loc, s in _turn_items(lines):
        if s in seen:
            continue
        if _DECISION.search(s):
            seen.add(s)
            decisions.append({"text": s[:300], "speaker": t["speaker"], "ts": t["ts"],
                              "locator": loc})
        elif _commitment(s):
            seen.add(s)
            due = _DUE.search(s)
            actions.append({"text": s[:300], "speaker": t["speaker"], "ts": t["ts"],
                            "locator": loc, "owner": _owner(s, t["speaker"]),
                            "due": due.group(0) if due else None})
    return decisions, actions


def _doc_figures(text: str):
    """(measure, unit, value, shown, start, sentence, is_a_change) for the figures a document states."""
    out = []
    text = text[:MAX_DOC_SCAN]
    low = text.lower()
    if not any(w in low for w in ("churn", "retention", "revenue", "ebitda", "margin", "arr",
                                  "headcount", "fte", "employee", "cost", "growth", "backlog",
                                  "pipeline", "price", "discount", "customers", "cac", "ltv")):
        return out
    pos = 0
    for para in re.split(r"(?<=[.!?])\s+|\n+", text):
        start = text.find(para, pos) if para else pos
        if start < 0:
            start = pos
        pos = start + len(para)
        if not any(c.isdigit() for c in para):
            continue
        for f in figures_in(para):
            out.append((f["measure"], f["unit"], f["value"], f["text"], start, para.strip(), f["delta"]))
            if len(out) >= MAX_PER_DOC * 6:
                return out
    return out


_COUNT_W = (r"(?:\d+|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|several|few|couple of|"
            r"many|multiple|recent|past|last|previous|following|coming|next)")
_SPAN = re.compile(
    rf"\b(?:over|across|during|within|in|for|through)\s+(?:the\s+)?(?:{_COUNT_W}\s+){{1,2}}(?:years|quarters|months|decades)\b"
    r"|\bsince\s+(?:fy\s?)?(?:19|20)\d\d\b|\bmulti[- ]?year\b|\bcumulative(?:ly)?\b|\bcagr\b"
    r"|\b(?:the )?(?:last|past) (?:few|several|couple of) (?:years|quarters)\b|\bover time\b"
    r"|\bfrom (?:fy\s?)?(?:19|20)\d\d\s+(?:to|through|until)\s+(?:fy\s?)?(?:19|20)\d\d\b",
    re.IGNORECASE)


def span_of(sentence: str) -> Optional[str]:
    """The stretch of time a figure is said over, when it is several periods ("over several years")."""
    m = _SPAN.search(sentence or "")
    return " ".join(m.group(0).split()) if m else None


def period_text(sentence: str) -> str:
    """The period a sentence states for its figures, for showing: "FY26", "over several years", or
    "no period stated"."""
    sp = span_of(sentence)
    if sp:
        return sp
    per, _basis, many = scope_of(sentence)
    return per or ("several periods" if many else "no period stated")


def _periods_named(sentence: str) -> int:
    """How many different periods a sentence names (the classifier's own period grammar)."""
    from ..conflicts.normalize import PERIOD_RE, parse_period
    seen = set()
    for m in PERIOD_RE.finditer(sentence or ""):
        got = parse_period(m.group(0))
        seen.add(got["label"] if got else m.group(0).lower())
    return len(seen)


def scope_of(sentence: str) -> Tuple[Optional[str], Optional[str], bool]:
    """(period, basis, many) a sentence states for its figures: "We took FY26 revenue down to $28m"
    -> ("FY26", None, False). `many` is True when it names several periods (a comparison, a run of
    years): which figure belongs to which is then not known. Period and basis come from the
    classifier (conflicts/scope.py, conflicts/classify.py)."""
    from ..conflicts import classify as K1
    per = _claim(sentence)["scope"].get("period")
    cues = sorted(K1.basis_cues(sentence))
    return per, (cues[0] if cues else None), _periods_named(sentence) > 1 or span_of(sentence) is not None


def same_scope(a: str, b: str, shown_a: str = "", shown_b: str = "") -> bool:
    """Can a figure of sentence `a` be set against a figure of sentence `b`? The conflicts rule: not
    when either is progress so far, when both state a period and the periods differ, when either
    names several periods, or when both state a basis and the bases differ (budget vs actual). A
    side that names no period is the speaker's "now" or the document's headline figure and stays
    comparable."""
    from ..conflicts import classify as K1
    if _periods_named(a) > 1 or _periods_named(b) > 1 or span_of(a) or span_of(b):
        return False
    ca, cb = _claim(a, shown_a), _claim(b, shown_b)
    if K1.is_partial(ca) or K1.is_partial(cb):
        return False
    pa, pb = K1.explicit_period(ca), K1.explicit_period(cb)
    if pa and pb and pa != pb:
        return False
    ba, bb = K1.basis_cues(a), K1.basis_cues(b)
    return not (ba and bb and not (ba & bb))


_TEEN_TY = {(13, 30), (14, 40), (15, 50), (16, 60), (17, 70), (18, 80), (19, 90)}


def _lead(x: float) -> float:
    """The first two digits of a number, as 10.0 to 99.9."""
    return x / 10 ** (math.floor(math.log10(x)) - 1)


def may_be_misheard(a: float, b: float) -> bool:
    """A pair a speech model produces from one spoken figure: a dropped point (61 for 6.1), or
    -teen for -ty (15 for 50). Exact only: a real difference is rarely that tidy."""
    if a <= 0 or b <= 0 or a == b:
        return False
    hi, lo = max(a, b), min(a, b)
    if abs(hi / lo - 10) <= .05:
        return True
    pair = (round(_lead(lo)), round(_lead(hi)))
    teen, ty = sorted((pair[0], pair[1]))
    return (teen, ty) in _TEEN_TY and abs(_lead(hi) - round(_lead(hi))) < .01 \
        and abs(_lead(lo) - round(_lead(lo))) < .01


def _differs(a: float, b: float, unit: str) -> bool:
    if a == b:
        return False
    hi = max(abs(a), abs(b))
    if unit == "%":
        return abs(a - b) >= 0.5 and abs(a - b) / hi >= 0.03
    return abs(a - b) / hi >= 0.03


def _norm_ws(t: str) -> str:
    return " ".join(str(t or "").split())


def verify_in_document(doc_text: str, start: Optional[int], quote: str, shown: str,
                       measure: Optional[str] = None, unit: Optional[str] = None,
                       value: Optional[float] = None) -> Dict[str, Any]:
    """Is the claim really in the document? The quoted passage must be in the text and the figure
    must be inside it (as written, or read again from the passage as the same measure and value).
    -> {verified, where, why}; `where` is the character offset of the passage."""
    text, q = _norm_ws(doc_text), _norm_ws(quote)
    raw_at = doc_text.find((quote or "").strip()[:80]) if quote else -1
    if not q or not shown:
        return {"verified": False, "where": None, "why": "nothing to check against"}
    i = text.find(q[:200])
    if i < 0:
        return {"verified": False, "where": None, "why": "the quoted passage is not in the document"}
    where = raw_at if raw_at >= 0 else i
    window = text[max(0, i - 40): i + len(q) + 40]
    if shown in window or shown.replace(",", "") in window.replace(",", ""):
        return {"verified": True, "where": where, "why": f"{shown} appears in the document"}
    if measure is not None and any(f["measure"] == measure and f["unit"] == unit and f["value"] == value
                                   for f in figures_in(text[i:i + len(q) + 1])):
        return {"verified": True, "where": where, "why": f"{shown} appears in the document"}
    return {"verified": False, "where": where, "why": f"{shown} is not in the quoted passage"}


def conflicts_with_documents(S, call_doc_id: str, figs: List[Dict[str, Any]],
                             context_out: Optional[List[Dict[str, Any]]] = None) -> Tuple[List[Dict[str, Any]], int]:
    """(differences, agreements) between the call's figures and the memory's other documents.

    Only like is set against like: the same measure, the same kind of number, the same period,
    scenario and basis, and a change only against a change ("spend dropped 50% over several years"
    is not a difference from "cloud spend was 12% of revenue in FY24"). What was left unset for
    that reason is appended to `context_out` (read by `call_digest`): both figures with their
    periods, said to be NOT a conflict. Every difference carries `verified`: the document's figure is
    looked up in the document itself; one that cannot be found is marked `unverified` and counts
    neither as a difference nor as a match."""
    context: List[Dict[str, Any]] = context_out if context_out is not None else []
    if not figs:
        return [], 0
    from .. import changes as CH
    from .service import is_call
    store = S._store()
    ctx = CH._Ctx(S, store, [])
    by_slot: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for f in figs:
        if f.get("from_document"):
            continue
        by_slot.setdefault((f["measure"], f["unit"]), []).append(f)
    diffs: List[Dict[str, Any]] = []
    agree = 0
    reported = set()
    for d in store.current_documents():
        did = d["doc_id"]
        if did == call_doc_id or is_call(d) or d.get("demoted"):
            continue
        n_doc = 0
        dtext = d.get("text") or ""
        for measure, unit, value, shown, start, sent, d_delta in _doc_figures(dtext):
            call_figs = by_slot.get((measure, unit))
            if not call_figs:
                continue
            # a figure of another period or scenario (FY26 budget vs FY25 actual), or a change set
            # against a level, is no comparison
            same = [f for f in call_figs if same_scope(f.get("quote") or "", sent)
                    and (d_delta is None or f.get("delta") is None or bool(f.get("delta")) == d_delta)]
            if not same:
                near = min(call_figs, key=lambda x: abs(x["value"] - value))
                if _differs(value, near["value"], unit) and len(context) < 6:
                    why = ("a change is not set against a level"
                           if same_scope(near.get("quote") or "", sent) else "different periods")
                    key = (did, measure, round(value, 6), round(near["value"], 6))
                    if key not in reported:
                        reported.add(key)
                        context.append({"measure": measure, "label": near["label"], "why": why,
                                        "call": {"text": near["text"], "ts": near["ts"], "speaker": near["speaker"],
                                                 "locator": near["locator"], "period": period_text(near.get("quote") or "")},
                                        "document": {**ctx.cite(did, char_start=start, quote=sent),
                                                     "text": shown, "period": period_text(sent)}})
                continue
            call_figs = same
            if any(not _differs(value, f["value"], unit) for f in call_figs):
                if verify_in_document(dtext, None, sent, shown, measure, unit, value)["verified"]:
                    agree += 1
                continue
            f = min(call_figs, key=lambda x: abs(x["value"] - value))
            key = (did, measure, round(value, 6), round(f["value"], 6))
            if key in reported:
                continue
            reported.add(key)
            n_doc += 1
            if n_doc > 6:
                break
            cite = ctx.cite(did, char_start=start, quote=sent)
            ver = verify_in_document(dtext, start, sent, shown, measure, unit, value)
            if not cite.get("locator"):
                cite["locator"] = f"passage at character {start}"
            diffs.append({"measure": measure, "label": f["label"], "unit": unit,
                          "call": {"value": f["value"], "text": f["text"], "speaker": f["speaker"],
                                   "ts": f["ts"], "locator": f["locator"], "quote": f["quote"],
                                   "period": period_text(f.get("quote") or "")},
                          "document": {**cite, "value": value, "text": shown, "period": period_text(sent)},
                          "may_be_misheard": may_be_misheard(f["value"], value),
                          "verified": ver["verified"], "status": "verified" if ver["verified"] else "unverified",
                          "check": ver["why"]})
    diffs.sort(key=lambda c: (c["document"]["document"] or "", c["label"]))
    return diffs, agree


def call_digest(S, doc_id: str, text: str, row: Optional[Dict[str, Any]] = None,
                with_documents: bool = True) -> Dict[str, Any]:
    lines = R.parse_rendered(text)
    figs = call_figures(lines)
    decisions, actions = call_cues(lines)
    context: List[Dict[str, Any]] = []
    diffs, agree = (conflicts_with_documents(S, doc_id, figs, context) if with_documents else ([], 0))
    unverified = [x for x in diffs if not x.get("verified", True)]
    diffs = [x for x in diffs if x.get("verified", True)]
    return {"doc_id": doc_id, "figures": figs[:MAX_FIGURES], "figures_total": len(figs),
            "decisions": decisions[:10], "action_items": actions[:15],
            "differences": diffs[:10], "unverified": unverified[:6], "different_period": context,
            "agree": agree,
            "counts": {"figures": len(figs), "decisions": len(decisions),
                       "action_items": len(actions), "differences": len(diffs)}}
