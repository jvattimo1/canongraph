"""Graph 2.0 K1 — every disagreement CLASSIFIED, so only a genuine contradiction reaches a person.

Each fact carries TWO DATES (bi-temporal): the PERIOD it describes (its sentence's / column's
period, else what its document covers) and its source's AS-OF (the document's date, version and
place in a series). Two values for one slot are then one of:

  superseded        a newer version / edition of the same document family or series says otherwise
                    (or the recency rule: a newer source updates a changeable value)
  restated          the figure is explicitly restated / revised, or a later edition of a series
                    gives a different figure for a period an earlier edition already reported
  different_basis   budget vs actual vs forecast vs LTM vs pro forma; a different perimeter
                    (consolidated vs one subsidiary), scope, currency or unit; a different
                    subject (two teasers about two deals); equal within rounding
  different_period  the two figures are for different periods (by their sentence, their
                    column, or the editions their documents are)
  authority         resolved by SOURCE AUTHORITY (conflicts/authority.py): the higher-ranked
                    source is current; never when the gap is material
  mapping_suspect   two sources' figures for one measure are PLAINLY different line items or
                    units — different row labels, explicit unit / scale markers, or different
                    statements — mapped to one measure. Only with that positive evidence: a
                    magnitude ratio or a sign flip alone is a hint on a genuine disagreement
  genuine           the same thing, measured the same way, for the same period, from sources
                    nothing above separates — the person decides
  different_view    (G1) one side is OUR analysis (an advisor_analysis document) and the other is
                    management's / the data room's: a deliberate "our view vs management"
                    comparison, shown side by side. Management's figure stands; ours never
                    overwrites it, and it is not a contradiction for a person to settle
  agree             not a disagreement (the same value, another spelling)

Every class but `genuine` is resolved automatically (`auto`), with its reason and, where one side
wins, `current` (0 / 1). A person's decision always wins: a value a person confirmed (or an agent
wrote) is never made history by a rule — such a pair stays genuine. Pure functions of their
inputs: a replay and an incremental apply classify alike.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import authority as AU

CLASSES = ("genuine", "superseded", "restated", "different_basis", "different_period",
           "authority", "mapping_suspect", "different_view", "agree")
LABELS = {"genuine": "Genuine contradiction", "superseded": "Superseded",
          "restated": "Restated", "different_basis": "Different basis",
          "different_period": "Different period", "authority": "Resolved by authority",
          "mapping_suspect": "Likely mis-mapped",
          "different_view": "Independent view vs management",
          "agree": "Same value"}
AUTO = frozenset(CLASSES) - {"genuine"}
PROTECTED_TRUST = ("confirmed", "agent")
ROUNDING = 0.005                       # 0.5 %: two figures this close are one figure rounded

_RESTATED = re.compile(r"\brestat(?:ed|ement|es)\b|\bre-stated\b|\brevised\b|\bas revised\b|"
                       r"\bcorrected\b|\bamended\b|\bupdated (?:figure|number|estimate)s?\b",
                       re.IGNORECASE)
# "budget": only where the sentence is about a budget / plan / target FIGURE — never the bare
# word "target" (in diligence text "the Target" is the acquisition target) or "plan"
_BASIS = (("budget", r"\bbudget(?:ed|s)?\b|\bplanned\b|\bper plan\b|\b(?:business|operating|"
                     r"annual) plan\b|\bplan (?:vs\.?|versus)\b|\b(?:vs\.?|versus) plan\b|"
                     r"\btargets? (?:vs\.?|versus|v)\b|\b(?:vs\.?|versus) targets?\b|"
                     r"\btargeted\b|\btarget of [$£€]|\bon target\b"),
          ("forecast", r"\bforecast(?:ed)?\b|\bprojected\b|\bprojections?\b|\bestimated?\b|"
                       r"\boutlook\b|\bguidance\b"),
          ("ltm", r"\bltm\b|\bttm\b|\blast twelve months\b|\btrailing twelve months\b"),
          ("run_rate", r"\brun[- ]rate\b|\bannuali[sz]ed\b|\bexit rate\b"),
          ("pro_forma", r"\bpro[- ]forma\b"),
          ("ytd", r"\bytd\b|\byear[- ]to[- ]date\b"),
          ("actual", r"\bactuals?\b|\baudited\b|\bunaudited\b|\breported\b"))
_BASIS_RX = tuple((k, re.compile(p, re.IGNORECASE)) for k, p in _BASIS)
_MAGNITUDE = re.compile(r"\d\s?(?:k|m|mm|mn|bn|b|thousand|million|billion)\b|\$\s?\d", re.IGNORECASE)


ADVISOR = "advisor_analysis"


def is_advisor(info: Dict[str, Any]) -> bool:
    return (info or {}).get("cls") == ADVISOR


def _view(ia: Dict[str, Any], ib: Dict[str, Any], mine_is_a: bool) -> Dict[str, Any]:
    ours, theirs = (ia, ib) if mine_is_a else (ib, ia)
    return result("different_view", f"{_doc(ours)} is an independent analysis; {_doc(theirs)} is "
                                    "management's — two views kept side by side, neither "
                                    "overwrites the other", code="advisor_view")


def basis_cues(text: Optional[str]) -> frozenset:
    return frozenset(k for k, rx in _BASIS_RX if rx.search(text or ""))


def _norm(s: Any) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", str(s or "").casefold()))


def result(klass: str, reason: str, current: Optional[int] = None,
           code: Optional[str] = None) -> Dict[str, Any]:
    out = {"klass": klass, "klass_reason": reason, "auto": klass in AUTO}
    if current in (0, 1):
        out["current"] = current
    if code:
        out["klass_code"] = code
    return out


# ── cg92: a name that means a different thing in every document ──────────────────────────────
# "this Agreement", "the Company", "Customer", "Services" are defined terms: each contract means
# itself, its own parties, its own services. The tagger files them as one entity, and two
# contracts then "disagree" about that entity's date or status. They are not one thing stated
# twice, so the pair is not a conflict (a false alarm on every search of a contracts folder).

_RELATIVE_HEAD = re.compile(r"^(this|such|said|these|those)\s+\S", re.I)
_RELATIVE_NOUNS = frozenset("""agreement contract company customer client supplier vendor provider
service services party parties buyer seller purchaser licensor licensee term amendment addendum
schedule exhibit annex appendix sow business group employer employee contractor consultant
effective date work order deliverables fees""".split()) | {"statement of work", "effective date",
                                                           "work order", "master agreement"}


def relative_name(name: Any) -> bool:
    """True for a name that is a document's own defined term, not a thing shared by documents."""
    n = " ".join(str(name or "").split())
    if not n:
        return False
    if _RELATIVE_HEAD.match(n):
        return True
    low = re.sub(r"^(the|an|a)\s+", "", n.casefold())
    return low in _RELATIVE_NOUNS


def relative_name_pass(found: List[Dict[str, Any]]) -> int:
    """Class a finding about a relative name, between two different documents, as two different
    things (not open, not counted). Returns how many were classed."""
    n = 0
    for c in found:
        if c.get("verdict") != "conflict" or c.get("auto") or c.get("detector") == "reading":
            continue
        docs = {sd.get("doc_id") for sd in c.get("sides") or []}
        if len(docs) < 2 or not relative_name(c.get("entity")):
            continue
        c.update(result("different_basis",
                        f'"{c.get("entity")}" is each document\'s own term (its own agreement, '
                        "its own parties): two things, not one stated twice",
                        code="relative_name"))
        n += 1
    return n


# ── verdicts the detectors already reach ─────────────────────────────────────────────────────

def from_verdict(v: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The class of a pair the detectors already settled (anything but `conflict`)."""
    verdict = v.get("verdict")
    reason = str(v.get("reason") or "")
    if verdict == "same_value":
        return result("agree", reason or "the same value")
    if verdict == "rounding":
        return result("different_basis", reason or "equal to the precision shown", code="rounding")
    if verdict == "different_scope":
        if "period" in reason:
            return result("different_period", reason, code="period")
        return result("different_basis", reason, code="scope")
    if verdict == "change_over_time":
        if v.get("basis") == "newer_source":
            return result("superseded", reason, v.get("current"),
                          code="family" if v.get("family") else "newer_source")
        return result("different_period", reason or "dated and ordered — a change over time",
                      code="history")
    return None



# ── K1b: works_at needs EMPLOYER evidence ────────────────────────────────────────────────────

EMPLOYER_RELS = frozenset({"works_at"})
_TITLES = (r"director|officer|manager|president|head|partner|founder|ceo|cfo|cto|coo|chair\w*|"
           r"vp|principal|analyst|engineer|counsel|banker|executive|associate|consultant|"
           r"advis[eo]r|md|svp|evp")
_EMPLOYS = re.compile(r"(?:\bat\b|\bjoined\b|\bjoins\b|\bemployed\b|\bworks?\b|"
                      r"\bworking\b|\bemployees?\b|\bstaff\b|\b(?:" + _TITLES +
                      r")\s+(?:of|at|for)\b)", re.IGNORECASE)


def employer_evidence(claim: Dict[str, Any], cls: Optional[str]) -> Tuple[bool, str]:
    """Does this quote say the PERSON works for the ORGANIZATION? A CRM / pipeline row names a
    customer and an account owner in two columns (neither is an employer); an email header names
    a sender; "MDA Lead: X", "a loan made by Y to X", "Z is managed by X" name a product line, a
    lender, a manager. Employment is evidenced by an HR roster (the roster IS the employer's), or
    by the person and the organization joined by an employment cue ("X at Y", "X joined Y",
    "Chief Financial Officer of Y")."""
    if cls == "hr_records":
        return True, "an HR roster lists the person as staff"
    if cls == "crm_export":
        return False, "a CRM / pipeline row names a customer and an owner, not an employer"
    raw = str(claim.get("quote") or "")
    low = raw.casefold()
    surname = str(claim.get("entity") or "").split()[-1:] or [""]
    org = str(claim.get("value_text") or "")
    pr, orr = low.find(surname[0].casefold()), low.find(org.casefold())
    if not (surname[0] and org) or pr < 0 or orr < 0:
        return False, "the passage does not name both the person and the organization"
    first, second = sorted([(pr, len(surname[0])), (orr, len(org))])
    between = raw[first[0] + first[1]:second[0]]
    if len(between) <= 80 and _EMPLOYS.search(between):
        return True, "the passage joins the person to the organization as an employee"
    return False, "the passage names the person and the organization but not as employer"


# ── K1b: dates of different fields, roles over time, line-mapping suspects ───────────────────

_DATE_FIELDS = (
    ("pipeline", r"\bpipeline\b|\bstage\b|\bview [a-z]\b|\bexpected close\b|\bcrm\b|"
                 # cg49b: a deal's closing — "due to close in Q1", "could close Q3", "closing in"
                 r"\b(?:due|expected|likely|set|scheduled|planned|could|should|will|may|to)\s+"
                 r"(?:to\s+)?close\b|\bclos(?:e|ing)\s+(?:in|by|on|date)\b"),
    ("completion", r"\bcompletion date\b|\bperiod of performance\b|\bperformance (?:period|"
                   r"date)\b|\bcpars\b|\bcompleted\b"),
    ("start", r"\bstart date\b|\bcommencement\b|\beffective date\b|\binception\b|"
              r"\bbegin(?:s|ning)?\b|\bstarts?\b"),
    ("end", r"\bend date\b|\bexpir\w+\b|\btermination date\b|\bmaturity\b|\bends?\b"),
    ("signing", r"\bsign(?:ed|ing)\b|\bexecution date\b|\bexecuted\b"),
)
_DATE_FIELD_RX = tuple((k, re.compile(p, re.IGNORECASE)) for k, p in _DATE_FIELDS)
_ROLE_ASPECTS = frozenset({"role", "title", "job_title", "position"})


def _aspect(c: Dict[str, Any]) -> str:
    return str(c.get("aspect") or "").split(":")[-1].casefold()


def date_fields(c: Dict[str, Any], info: Dict[str, Any]) -> frozenset:
    """Which date FIELD(s) a date claim's sentence is about (a pipeline close date, a contract's
    completion / performance date, a start, an end, a signing), from its quote and its document's
    kind and name — empty when it does not say."""
    text = f"{c.get('quote') or ''} {info.get('name') or ''}"
    got = {k for k, rx in _DATE_FIELD_RX if rx.search(text)}
    if info.get("cls") == "crm_export":
        got.add("pipeline")
    return frozenset(got)


def magnitude_hint(x: float, y: float) -> Optional[str]:
    """A HINT shown to the person beside a genuine disagreement: the two figures are >= 2x apart
    or of opposite signs, so they may be different line items. Never a reason to resolve."""
    if not x or not y:
        return None
    ratio = max(abs(x), abs(y)) / min(abs(x), abs(y))
    flip = (x < 0) != (y < 0)
    if ratio < 2.0 and not flip:
        return None
    n = f"{ratio:.0f}" if ratio >= 10 else f"{ratio:.1f}".rstrip("0").rstrip(".")
    return (f"values differ ~{n}×{' and have opposite signs' if flip else ''} — possibly "
            "different line items")


_STATEMENTS = (("income statement", r"p\s*&\s*l|\bpnl\b|profit|income|\bis\b"),
               ("balance sheet", r"balance|\bbs\b|b/s|financial position"),
               ("cash flow", r"cash"))
_STATEMENT_RX = tuple((k, re.compile(p, re.IGNORECASE)) for k, p in _STATEMENTS)


def _statement(cell: Optional[str]) -> Optional[str]:
    if not cell or "!" not in str(cell):
        return None
    sheet = str(cell).split("!", 1)[0]
    sheet = sheet.split(" - ", 1)[-1]               # "CONSOL - P&L" -> the statement part
    for k, rx in _STATEMENT_RX:
        if rx.search(sheet):
            return k
    return None


def line_evidence(a: Dict[str, Any], b: Dict[str, Any]) -> Optional[str]:
    """POSITIVE evidence that two rows are different line items or units, not two answers to one
    question: different row labels after normalisation, explicit unit / scale markers that
    differ, or different statements (a P&L row vs a balance-sheet row). A magnitude ratio or a
    sign flip is NOT evidence. None: no evidence."""
    la, lb = _norm(a.get("measure_raw")), _norm(b.get("measure_raw"))
    if la and lb and la != lb:
        return f"different row labels — '{a.get('measure_raw')}' vs '{b.get('measure_raw')}'"
    ua, ub = _norm(a.get("unit")), _norm(b.get("unit"))
    if ua and ub and ua != ub:
        return f"different units — {a.get('unit')} vs {b.get('unit')}"
    sa, sb = _norm(a.get("scale")), _norm(b.get("scale"))
    if sa and sb and sa != sb:
        return f"different units — {a.get('scale')} vs {b.get('scale')}"
    ta, tb = _statement(a.get("cell")), _statement(b.get("cell"))
    if ta and tb and ta != tb:
        return f"different statements — {ta} vs {tb}"
    return None


# ── one pair of claims the detectors call a conflict ─────────────────────────────────────────

def _protected(c: Dict[str, Any]) -> bool:
    return c.get("trust") in PROTECTED_TRUST


def _when(info: Dict[str, Any]) -> str:
    return info.get("as_of_display") or (info.get("covers") or {}).get("label") or "undated"


def _newer_index(ia: Dict[str, Any], ib: Dict[str, Any]) -> Optional[int]:
    a, b = ia.get("as_of"), ib.get("as_of")
    if a and b and a != b:
        return 1 if b[1] > a[1] or (b[1] == a[1] and b[0] > a[0]) else 0
    return None


def _units(a: Dict[str, Any], b: Dict[str, Any]) -> Optional[str]:
    """One figure stated with its magnitude ("$13.2M"), the other bare under a heading that
    carried it ("13.2"): the same number."""
    va, vb = a.get("value"), b.get("value")
    if not (isinstance(va, dict) and isinstance(vb, dict)):
        return None
    ta, tb = str(va.get("text") or a.get("value_text")), str(vb.get("text") or b.get("value_text"))
    ma, mb = bool(_MAGNITUDE.search(ta)), bool(_MAGNITUDE.search(tb))
    if ma == mb:
        return None
    big, small = (va, vb) if ma else (vb, va)
    x, y = float(big["value"]), float(small["value"])
    if not y:
        return None
    for scale, word in ((1e3, "thousands"), (1e6, "millions"), (1e9, "billions")):
        tol = max(float(small.get("tol") or 0) * scale, abs(x) * ROUNDING)
        if abs(x - y * scale) <= tol:
            return (f"the same figure — {big.get('text')} and {small.get('text')} "
                    f"(stated in {word} under its heading)")
    return None


def classify_pair(a: Dict[str, Any], b: Dict[str, Any], v: Dict[str, Any], info: "AU.DocInfo",
                  st: Dict[str, Any]) -> Dict[str, Any]:
    """The class of one pair of claims (`v` = the detectors' verdict)."""
    got = from_verdict(v)
    if got is not None:
        return got
    ia, ib = info.get(a.get("doc_id")), info.get(b.get("doc_id"))
    if is_advisor(ia) != is_advisor(ib):
        return _view(ia, ib, is_advisor(ia))

    def guard(r: Dict[str, Any]) -> Dict[str, Any]:
        """A rule that makes one side history never overrides a person's (or agent's) value."""
        cur = r.get("current")
        if cur in (0, 1) and _protected((a, b)[1 - cur]) and not _protected((a, b)[cur]):
            return result("genuine", f"{r['klass_reason']} — but the other value was confirmed "
                                     "by a person (or written by an agent), so a person decides",
                          code="protected")
        return r

    # 0. K1b: two dates of DIFFERENT FIELDS (a pipeline close date vs a contract completion date)
    if "date" in _aspect(a) or a.get("vtype") == "date":
        fa, fb = date_fields(a, ia), date_fields(b, ib)
        if fa and fb and not (fa & fb):
            return result("different_basis", f"different date fields — {'/'.join(sorted(fa))} "
                                             f"vs {'/'.join(sorted(fb))}: two things, not one "
                                             "date stated twice", code="date_field")
    # 0b. cg49b: an EVENT date (a close, a completion, a start …) that neither sentence ties to
    # a named transaction — both read as the document's subject's. A company closes many deals
    # and completes many contracts; two such dates are two events, not one stated twice
    if a.get("vtype") == "date" and not _ONCE.search(_aspect(a)) and \
            a.get("entity_basis") == "document_subject" and \
            b.get("entity_basis") == "document_subject":
        return result("different_basis", "neither sentence names which deal or contract the "
                                         "date is for — a company has many; two events, not one "
                                         "date stated twice", code="unnamed_event")
    # 0c. cg49b: a figure stated as a CHANGE (a delta, "up $3m on", "decreased by"), as
    # progress so far ("already achieved", "to date", "> $2m"), or for a period other than the
    # other's, is not a second statement of the same level for the same period
    if a.get("vtype") == "number" and "table" not in (a.get("source_kind"), b.get("source_kind")):
        got = number_gate(a, b)
        if got is not None:
            return guard(got)
    # 1. explicitly restated / revised
    ra, rb = bool(_RESTATED.search(a.get("quote") or "")), bool(_RESTATED.search(b.get("quote") or ""))
    if ra != rb and _cue_may_restate(ia, ib, 0 if ra else 1, st):
        return guard(result("restated", f"{_doc((ia, ib)[0 if ra else 1])} states the figure as "
                                        "restated / revised", 0 if ra else 1, code="explicit"))
    # 2. a different basis named in the sentences (budget vs actual, LTM vs run-rate …)
    ba, bb = basis_cues(a.get("quote")), basis_cues(b.get("quote"))
    if ba and bb and not (ba & bb):
        return result("different_basis", f"different basis: {'/'.join(sorted(ba))} vs "
                                         f"{'/'.join(sorted(bb))}", code="basis")
    # 3. the same number in different units
    if a.get("vtype") == "number":
        u = _units(a, b)
        if u:
            return result("different_basis", u, code="units")
    # 4. two documents about two different subjects (two deals' teasers)
    sa, sb = ia.get("subject"), ib.get("subject")
    ent = _norm(a.get("entity"))
    if sa and sb and sa != sb and ent not in (sa, sb) and not (ent and (ent in sa or ent in sb)):
        return result("different_basis", f"different subjects — {_doc(ia)} is about "
                                         f"{sa.title()}, {_doc(ib)} about {sb.title()}; neither "
                                         f"figure describes {a.get('entity') or 'this entity'}",
                      code="subject")
    # 4b. K1b: a ROLE in documents whose dates do not overlap is a change over time
    if _aspect(a) in _ROLE_ASPECTS:
        xa, xb = ia.get("as_of"), ib.get("as_of")
        if xa and xb and (xa[1] < xb[0] or xb[1] < xa[0]):
            new_i = 0 if xa[0] > xb[1] else 1
            return guard(result("superseded", f"a role changes over time — {_doc((ia, ib)[new_i])}"
                                              f" ({_when((ia, ib)[new_i])}) is newer than "
                                              f"{_doc((ia, ib)[1 - new_i])} "
                                              f"({_when((ia, ib)[1 - new_i])})",
                                new_i, code="role_history"))
    # 5. two editions of one document for different periods, the figure's period not stated
    sca, scb = a.get("scope") or {}, b.get("scope") or {}
    if (ia.get("core") and ia.get("core") == ib.get("core") and ia.get("periods")
            and ib.get("periods") and ia["periods"] != ib["periods"]
            and sca.get("period_first") is None and scb.get("period_first") is None):
        return result("different_period", f"two editions of one document for different periods "
                                          f"({', '.join(ia['periods'])} vs "
                                          f"{', '.join(ib['periods'])}) — each figure is its "
                                          "own edition's", code="edition")
    # 6. source authority
    auth = _authority(ia, ib, v.get("gap"), a.get("vtype") == "number", st)
    if auth is not None and not _contract_on_results(a, ia, ib, auth):
        return guard(auth)
    return result("genuine", str(v.get("reason") or "the same measure, scope and period"),
                  code="genuine")


# a date that happens ONCE for its subject (founded, incorporated …): two values are one
# event stated twice, whoever states it
_ONCE = re.compile(r"found|incorporat|establish|inception|formed|born|birth", re.IGNORECASE)

# a figure stated as a change: "$5m above FY24", "$3m up on H1", "a £100k increase in",
# "decreased by £40k", "a reduction in revenue of £70k"
_CHANGE_AFTER = re.compile(
    r"^\)?\s*(?:\w+\s+){0,1}(?:above|below|up|down|higher|lower|ahead|behind|more than|less than|"
    r"increase|increased|decrease|decreased|improvement|deterioration|uplift|reduction|"
    r"decline|rise|fall|drop|change|swing|variance|favou?rable|adverse)\b", re.IGNORECASE)
_CHANGE_BEFORE = re.compile(
    r"(?:\b(?:increased?|decreased?|grew|fell|rose|declined?|dropped|improved|reduced|"
    r"up|down|higher|lower|changed?|moved|swung)\s+(?:by\s+)?|"
    r"\b(?:increase|decrease|reduction|decline|growth|uplift|change|improvement|movement|"
    r"variance)\s+(?:of\s+|in\b[^.;]{0,60}?\bof\s+))[(+\-–−]*\s*$", re.IGNORECASE)
# progress so far, or a lower bound — not the period's figure
_PARTIAL = re.compile(r"\balready\b|\bto date\b|\bso far\b|\bthus far\b|\bin progress\b|"
                      r"\b(?:year|quarter|month)[- ]to[- ]date\b|\b[yqm]td\b", re.IGNORECASE)
_LOWER_BOUND = re.compile(r"(?:>|≥|\bover|\bmore than|\bat least|\bin excess of|\bexceeding)\s*"
                          r"[$£€]?\s*$", re.IGNORECASE)
# a period in the sentence that is the BASE of a comparison ("9% growth on March 2024",
# "up on H1 prior year", "above FY 2022-23") is not the figure's own period
_PERIOD_BASE = re.compile(r"\b(?:growth|increase|decrease|decline|improvement|up|down|above|"
                          r"below|higher|lower|ahead|behind)\s+(?:on|over|vs\.?|versus|from|"
                          r"against|compared (?:to|with))\b", re.IGNORECASE)
# measures that are themselves a change: their figure is never "a delta of a level"
_CHANGE_MEASURES = re.compile(r"growth|yoy|cagr|change|increase|decrease|uplift|churn|variance",
                              re.IGNORECASE)


_BARE_CHANGE = re.compile(r"increases?|decreases?|changes?|reductions?|movements?|variances?|"
                          r"uplifts?|declines?|differences?", re.IGNORECASE)


def _value_at(c: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    """(text before, text after) the claim's value in its quote, or None."""
    q = str(c.get("quote") or "")
    v = (c.get("value") or {}).get("text") if isinstance(c.get("value"), dict) else None
    for t in (v, c.get("value_text")):
        t = str(t or "").split(" ")[0]
        if t and t in q:
            i = q.index(t)
            return q[:i], q[i + len(t):]
    return None


def is_change(c: Dict[str, Any]) -> bool:
    """The claim's figure is a CHANGE of the measure (a delta), not its level."""
    if _CHANGE_MEASURES.search(_aspect(c)):
        return False
    at = _value_at(c)
    if at is None:
        return False
    before, after = at
    return bool(_CHANGE_AFTER.search(after[:40]) or _CHANGE_BEFORE.search(before[-90:]))


def is_partial(c: Dict[str, Any]) -> bool:
    """Progress so far ("already achieved", "to date") or a lower bound ("> $2m")."""
    if _PARTIAL.search(str(c.get("quote") or "")):
        return True
    at = _value_at(c)
    return bool(at and _LOWER_BOUND.search(at[0][-14:]))


def explicit_period(c: Dict[str, Any]) -> Optional[Tuple[int, int]]:
    """The period the claim's OWN sentence states for its figure — (first, last) months — or
    None: none stated, one taken from the document, or the sentence's period is the base of a
    comparison ("growth on March 2024")."""
    sc = c.get("scope") or {}
    if sc.get("period_first") is None or sc.get("period_basis") == "document":
        return None
    if _PERIOD_BASE.search(str(c.get("quote") or "")):
        return None
    return int(sc["period_first"]), int(sc.get("period_last") or sc["period_first"])


def _is_rate(c: Dict[str, Any]) -> bool:
    v = c.get("value") if isinstance(c.get("value"), dict) else {}
    return (v or {}).get("unit") == "%" or c.get("unit") == "percent"


def number_gate(a: Dict[str, Any], b: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """cg49b: what must hold before two prose figures for one measure are `genuine` — both
    levels (not a change or progress so far), and for the SAME period: both state it, equally;
    or neither does (and two rates come from documents of one date). A forecast for one period
    made at two dates is a forecast revised (the newer one current). None: the gate passes."""
    if _BARE_CHANGE.fullmatch(_aspect(a)):
        return result("different_basis", "a change of something the sentence does not name — "
                                         "two changes, of two things", code="change_not_level")
    if is_change(a) or is_change(b):
        return result("different_basis", "one figure is a change (a difference from another "
                                         "period or figure), the other a level — not two "
                                         "statements of one figure", code="change_not_level")
    if is_partial(a) or is_partial(b):
        return result("different_basis", "one figure is progress so far or a lower bound, not "
                                         "the period's figure", code="progress")
    pa, pb = explicit_period(a), explicit_period(b)
    if pa and pb and pa != pb:
        return result("different_period", "the two sentences state different periods",
                      code="period_mismatch")
    if bool(pa) != bool(pb):
        return result("different_period", "only one sentence states the period its figure is "
                                          "for — the other's period is unknown",
                      code="one_period")
    da, db = a.get("doc_date"), b.get("doc_date")
    if pa and pb and da and db and tuple(da) != tuple(db) and \
            ("forecast" in basis_cues(a.get("quote")) | basis_cues(b.get("quote")) or
             "forecast" in ((a.get("scope") or {}).get("definition") or ()) or
             "forecast" in ((b.get("scope") or {}).get("definition") or ())):
        new_i = 1 if tuple(db) > tuple(da) else 0
        return result("superseded", "a forecast for one period made at two dates — the newer "
                                    "forecast revises the older", new_i, code="forecast_revised")
    if not pa and not pb and _is_rate(a) and _is_rate(b) and da and db and \
            tuple(da) != tuple(db):
        return result("different_period", "two rates that state no period, from documents of "
                                          "different dates — probably different periods",
                      code="rate_undated")
    return None


def _cue_may_restate(ia: Dict[str, Any], ib: Dict[str, Any], new_i: int,
                     st: Dict[str, Any]) -> bool:
    """A word cue ("revised", "restated" ...) classifies `restated` only inside one source family
    / series, or when the restating document's authority is at least the other's: a cue word
    never beats a higher-authority source (that disagreement goes on to the material check)."""
    new, old = (ia, ib)[new_i], (ia, ib)[1 - new_i]
    for k in ("series_id", "core"):
        if new.get(k) and new.get(k) == old.get(k):
            return True
    rn, ro = AU.rank(st, new.get("cls")), AU.rank(st, old.get("cls"))
    rn, ro = 99 if rn is None else rn, 99 if ro is None else ro
    return rn <= ro


def _doc(i: Dict[str, Any]) -> str:
    return str(i.get("name") or i.get("doc_id") or "a document")


# What a business reports about itself. A contract is the last word on its own terms, not on these:
# a bank letter quoting last year's revenue does not outrank the accounts it quoted.
_RESULTS = re.compile(r"revenue|sales|turnover|ebitda|ebit\b|profit|margin|net_debt|cash|capex|"
                      r"headcount|fte|volume", re.IGNORECASE)


def _contract_on_results(a: Dict[str, Any], ia: Dict[str, Any], ib: Dict[str, Any],
                         auth: Dict[str, Any]) -> bool:
    if a.get("vtype") != "number" or not _RESULTS.search(_aspect(a)):
        return False
    win = (ia, ib)[auth["current"]] if auth.get("current") in (0, 1) else None
    return bool(win) and win.get("cls") == "contract" and auth.get("klass_code") == "authority"


def _authority(ia: Dict[str, Any], ib: Dict[str, Any], gap: Optional[float], numeric: bool,
               st: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    # a call never replaces a document, whatever the memory's order and however large the gap: the
    # document stands and what was said is a question to check
    if bool(ia.get("is_call")) != bool(ib.get("is_call")):
        hi = 1 if ia.get("is_call") else 0
        win, lose = (ia, ib) if hi == 0 else (ib, ia)
        out = result("authority", f"{_doc(win)} stands — {_doc(lose)} is a call, and what is said on a "
                                  "call never replaces a document's figure; check it against the "
                                  "document", hi, code="call_vs_document")
        out["check_call"] = True
        return out
    ra, rb = AU.rank(st, ia.get("cls")), AU.rank(st, ib.get("cls"))
    if ra is None or rb is None or ra == rb:
        return None
    hi = 0 if ra < rb else 1
    win, lose = (ia, ib) if hi == 0 else (ib, ia)
    wl, ll = AU.LABELS[win["cls"]].lower(), AU.LABELS[lose["cls"]].lower()
    mg = float(st.get("material_gap", AU.MATERIAL_GAP))
    if numeric and isinstance(gap, (int, float)) and gap > mg:
        return result("genuine", f"{wl} ({_doc(win)}) and {ll} ({_doc(lose)}) differ by "
                                 f"{gap:.0%} — more than the {mg:.0%} a source's authority "
                                 "settles alone", code="material")
    return result("authority", f"{wl} outranks {ll} in this memory's source authority — "
                               f"{_doc(win)} is current, {_doc(lose)} kept", hi, code="authority")


def side_dates(c: Dict[str, Any], i: Dict[str, Any]) -> Dict[str, Any]:
    """The two dates a side carries: the period it describes and its source's as-of."""
    sc = c.get("scope") or {}
    per = sc.get("period") if sc.get("period_first") is not None else None
    return {"period": per or (i.get("covers") or {}).get("label"),
            "period_basis": "stated" if per else ("document" if i.get("covers") else None),
            "as_of": i.get("as_of_display"), "authority": i.get("cls"),
            "authority_label": AU.LABELS.get(i.get("cls") or "")}


# ── a record slot: every live figure for one (subject, measure, period, basis) ──────────────

def _perimeter(cell: Optional[str]) -> Optional[str]:
    """The perimeter a cell's SHEET names: "CONSOL - P&L!G8" -> "consol", "CWD - P&L" -> "cwd"."""
    if not cell or "!" not in str(cell):
        return None
    sheet = str(cell).split("!", 1)[0]
    if " - " not in sheet:
        return None
    return _norm(sheet.split(" - ", 1)[0]) or None


def _covers(i: Dict[str, Any], span: Optional[Tuple[int, int]]) -> Optional[bool]:
    c = i.get("covers")
    if not c or not span:
        return None
    return c["start"] <= span[0] and span[1] <= c["end"]


def _rel_gap(x: float, y: float) -> float:
    den = max(abs(x), abs(y))
    return abs(x - y) / den if den else 0.0


def classify_slot(rows: List[Dict[str, Any]], info: "AU.DocInfo", st: Dict[str, Any],
                  span: Optional[Tuple[int, int]]) -> Dict[str, Any]:
    """The rows of ONE slot with two or more distinct live values -> {klass (the slot's: genuine
    when any pair is), klass_reason, current_obs (the row that stands), rows: {obs_id: {klass,
    reason}}, versus (the row the person would compare with the current one)}. `span`: the slot
    period's months (None when it is unanchored)."""
    per: Dict[str, Dict[str, Any]] = {}
    nonzero = any(float(r["value"]) != 0 for r in rows)
    live = []
    for r in rows:
        i = info.get(r["doc_id"])
        if float(r["value"]) == 0 and nonzero and _covers(i, span) is False:
            per[r["obs_id"]] = result("different_period", f"{_doc(i)} covers "
                                      f"{i['covers']['label']}; its 0 for this period is an "
                                      "unfilled column, not a figure", code="outside_coverage")
        else:
            live.append(r)
    groups: Dict[Optional[str], List[Dict[str, Any]]] = {}
    for r in live:
        groups.setdefault(_perimeter(r.get("cell")), []).append(r)
    leads: List[Dict[str, Any]] = []
    for perim, rs in groups.items():
        lead = min(rs, key=lambda r: _lead_key(r, info, st, span))
        leads.append(lead)
        for r in rs:
            if r is lead:
                continue
            per[r["obs_id"]] = _row_vs_lead(r, lead, info, st, span)
    if len(groups) > 1:
        # one row per perimeter stands: the perimeters are different scopes of one subject
        first = min(leads, key=lambda r: _lead_key(r, info, st, span))
        for r in leads:
            if r is not first and float(r["value"]) != float(first["value"]):
                per[r["obs_id"]] = result(
                    "different_basis", f"a different perimeter — {_sheet(r)} vs {_sheet(first)}",
                    code="perimeter")
    lead = min(leads, key=lambda r: _lead_key(r, info, st, span)) if leads else rows[0]
    gen = [oid for oid, x in per.items() if x["klass"] == "genuine"]
    if gen:
        g = next(r for r in rows if r["obs_id"] == gen[0])
        top = per[gen[0]]
        klass, reason, versus = "genuine", top["klass_reason"], g
    else:
        # the class of the disagreement a person would look at first: the row furthest from
        # the one that stands
        others = [r for r in rows if r is not lead and float(r["value"]) != float(lead["value"])]
        versus = max(others, key=lambda r: _rel_gap(float(r["value"]), float(lead["value"]))) \
            if others else next(r for r in rows if r is not lead)
        top = per.get(versus["obs_id"]) or result("agree", "the same value")
        klass, reason = top["klass"], top["klass_reason"]
    return {"klass": klass, "klass_reason": reason, "auto": klass in AUTO,
            "klass_code": top.get("klass_code"), "current_obs": lead["obs_id"],
            "versus_obs": versus["obs_id"], "rows": per}


def _sheet(r: Dict[str, Any]) -> str:
    return str(r.get("cell") or "").split("!", 1)[0] or "another sheet"


def _lead_key(r: Dict[str, Any], info: "AU.DocInfo", st: Dict[str, Any],
              span: Optional[Tuple[int, int]]) -> Tuple:
    """Which row of a slot stands: the most authoritative source, then the latest edition of a
    series (its rank), then a document covering the period, then the newest as-of, then the
    latest reading."""
    i = info.get(r["doc_id"])
    rk = AU.rank(st, i.get("cls"))
    sr = i.get("series_rank")
    cov = _covers(i, span)
    asof = i.get("as_of") or (0, 0)
    blank = 1 if float(r["value"]) == 0 else 0      # a blank cell never stands over a figure
    # G1: our own analysis never stands over a management / data-room figure
    return (1 if is_advisor(i) else 0, blank, rk if rk is not None else 99, -(sr if sr is not None else -1),
            0 if cov else 1, -asof[1], -int(r.get("seq") or 0), r["obs_id"])


def _row_vs_lead(r: Dict[str, Any], lead: Dict[str, Any], info: "AU.DocInfo", st: Dict[str, Any],
                 span: Optional[Tuple[int, int]]) -> Dict[str, Any]:
    x, y = float(r["value"]), float(lead["value"])
    if x == y:
        return result("agree", "the same value")
    ir, il = info.get(r["doc_id"]), info.get(lead["doc_id"])
    gap = _rel_gap(x, y)
    if gap <= ROUNDING:
        return result("different_basis", f"equal within rounding ({gap:.2%} apart)",
                      code="rounding")
    if is_advisor(ir) != is_advisor(il):
        return _view(ir, il, is_advisor(ir))
    if x == 0 and y != 0:
        rr, rl = AU.rank(st, ir.get("cls")), AU.rank(st, il.get("cls"))
        if not (rr is not None and (rl is None or rr < rl)):
            return result("different_basis", f"{_doc(ir)} leaves this cell at 0 ({_cell(r)}) — "
                                             "a blank, not a figure; "
                                             f"{_doc(il)} reports {_fmt(y)}", code="blank")
    if r["doc_id"] == lead["doc_id"]:
        return result("genuine", f"{_doc(il)} states two values for this slot ({_cell(r)} vs "
                                 f"{_cell(lead)})", code="same_document")
    sid = il.get("series_id")
    if sid and sid == ir.get("series_id") and il.get("series_rank") != ir.get("series_rank"):
        if (il.get("series_rank") or 0) > (ir.get("series_rank") or 0):
            if _covers(ir, span):
                return result("restated", f"the later edition ({_doc(il)}) restates the figure "
                                          f"{_doc(ir)} first reported", code="series")
            if not (r.get("cell") and lead.get("cell")) or r["cell"] == lead["cell"]:
                return result("superseded", f"a later edition of the series ({_doc(il)}) "
                                            f"replaces {_doc(ir)}", code="series")
            # K1b: another cell is another line or period — not this cell, made history
    if r.get("period_rel") and lead.get("period_rel"):
        # a RELATIVE period ("current", "LTM") is anchored at the document's as-of date; two
        # documents that cover different periods mean different periods by it
        cr, cl = ir.get("covers"), il.get("covers")
        if cr and cl and (cr["start"], cr["end"]) != (cl["start"], cl["end"]):
            return result("different_period", f"'{r.get('period_rel')}' in {_doc(ir)} is "
                                              f"{cr['label']}, in {_doc(il)} {cl['label']}",
                          code="relative")
        if (il.get("core") and il["core"] == ir.get("core") and il.get("periods") and
                ir.get("periods") and il["periods"] != ir["periods"]):
            return result("different_period", f"two editions for different periods "
                                              f"({', '.join(ir['periods'])} vs "
                                              f"{', '.join(il['periods'])})", code="edition")
    mg = float(st.get("material_gap", AU.MATERIAL_GAP))
    hint = magnitude_hint(x, y)
    if gap > mg:
        why = line_evidence(r, lead)
        if why:
            return result("mapping_suspect", f"likely different line items or units — {why}",
                          code="mapping_suspect")
    auth = _authority(il, ir, gap, True, st)
    if auth is not None:
        auth = {**auth, "current": None} if auth["klass"] == "authority" else auth
        if auth["klass"] == "genuine" and hint:
            auth["klass_reason"] += f"; {hint}"
        return auth
    return result("genuine", f"{_fmt(x)} ({_doc(ir)}) vs {_fmt(y)} ({_doc(il)}) — the same "
                             "measure, period and basis" + (f"; {hint}" if hint else ""),
                  code="genuine")


def _cell(r: Dict[str, Any]) -> str:
    return str(r.get("cell") or "?")


def _fmt(v: float) -> str:
    return f"{v:,.2f}".rstrip("0").rstrip(".")


def counts(items: Iterable[Dict[str, Any]]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for c in items:
        k = c.get("klass") or "unclassified"
        out[k] = out.get(k, 0) + 1
    return out


# ── deal flow: the CRM export vs what the prose says (prose_events `ev_conflict` rows) ──────

_NICK = {
    "andrew": ("drew", "andy"), "richard": ("rick", "rich", "dick"), "katherine": ("kate", "kathy",
    "katie", "kat"), "catherine": ("cathy", "kate", "cat"), "kathryn": ("kate", "kathy"),
    "michael": ("mike", "mick"), "gregory": ("greg",), "charles": ("charlie", "chuck", "chas"),
    "cassandra": ("cass", "cassie"), "anthony": ("tony",), "antonio": ("tony",),
    "victoria": ("tori", "vicky", "vic"), "daniel": ("dan", "danny"), "danielle": ("dani",),
    "william": ("will", "bill", "billy", "liam"), "robert": ("rob", "bob", "bobby", "robbie"),
    "james": ("jim", "jimmy", "jamie"), "thomas": ("tom", "tommy"), "elizabeth": ("liz", "beth",
    "lizzie", "eliza"), "jennifer": ("jen", "jenny"), "christopher": ("chris",), "christina":
    ("chris", "tina"), "matthew": ("matt",), "nicholas": ("nick", "nico"), "benjamin": ("ben",),
    "alexander": ("alex", "sasha", "xander"), "alexandra": ("alex", "sasha", "lexi"),
    "samuel": ("sam",), "samantha": ("sam",), "jonathan": ("jon", "jonny"), "joseph": ("joe",
    "joey"), "edward": ("ed", "eddie", "ted"), "margaret": ("maggie", "meg", "peggy"),
    "patricia": ("pat", "trish"), "patrick": ("pat",), "rebecca": ("becky", "becca"),
    "stephen": ("steve",), "steven": ("steve",), "timothy": ("tim",), "theodore": ("theo", "ted"),
    "nathaniel": ("nate", "nat"), "nathan": ("nate",), "zachary": ("zach",), "jacob": ("jake",),
    "joshua": ("josh",), "kenneth": ("ken",), "ronald": ("ron",), "donald": ("don",),
    "douglas": ("doug",), "gerald": ("gerry",), "harold": ("harry",), "henry": ("harry", "hank"),
    "lawrence": ("larry",), "leonard": ("leo", "len"), "peter": ("pete",), "philip": ("phil",),
    "raymond": ("ray",), "susan": ("sue", "susie"), "deborah": ("deb", "debbie"),
    "abigail": ("abby",), "vincent": ("vince",), "frederick": ("fred", "freddie"),
    "albert": ("al",), "jessica": ("jess",), "nikhil": ("nik",), "rosalind": ("ros", "roz"),
    "isabella": ("bella", "izzy"), "evelyn": ("evie",), "gabriel": ("gabe",), "gabrielle":
    ("gabby",), "benedict": ("ben",), "dominic": ("dom",), "frances": ("fran",),
    "francis": ("frank",), "franklin": ("frank",), "valerie": ("val",), "veronica": ("ronnie",),
}
_FORMS: Dict[str, set] = {}
for _full, _nicks in _NICK.items():
    _FORMS.setdefault(_full, set()).update(_nicks)
    for _n in _nicks:
        _FORMS.setdefault(_n, set()).add(_full)


def _first_forms(fn: str) -> set:
    out = {fn} | _FORMS.get(fn, set())
    for x in list(out):
        out |= _FORMS.get(x, set())
    return out


def _dl(a: str, b: str) -> int:
    """Damerau-Levenshtein (optimal string alignment) distance."""
    d = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i in range(len(a) + 1):
        d[i][0] = i
    for j in range(len(b) + 1):
        d[0][j] = j
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            c = 0 if a[i - 1] == b[j - 1] else 1
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + c)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                d[i][j] = min(d[i][j], d[i - 2][j - 2] + 1)
    return d[len(a)][len(b)]


def _person_tokens(name: str) -> List[str]:
    s = str(name or "").strip()
    if s.count(",") == 1:                       # "Joett, Daniel" -> "Daniel Joett"
        a, b = (x.strip() for x in s.split(","))
        if a and b:
            s = f"{b} {a}"
    return [t for t in re.findall(r"[a-z]+", s.casefold())]


def same_person(a: str, b: str) -> Optional[str]:
    """Why two written names are ONE person ("Dan Joett" / "Joett, Daniel", "A. Nenury" /
    "Tony Nenury", "Nikhil Grimcombe" / "Nikhil Girmcombe"), or None. The surname must agree
    (from its first letter on: one slip or swapped pair, two in a long one); the first names agree as
    an initial, a nickname, or the same name."""
    ta, tb = _person_tokens(a), _person_tokens(b)
    if len(ta) < 2 or len(tb) < 2:
        return None
    la, lb = ta[-1], tb[-1]
    slip = 0 if la == lb else _dl(la, lb)
    if slip and (la[0] != lb[0] or slip > (1 if min(len(la), len(lb)) < 7 else 2)):
        return None                       # "Nash" / "Bash" are two people
    fa, fb = ta[0], tb[0]
    ga, gb = _first_forms(fa), _first_forms(fb)
    if fa == fb:
        how = "the same name"
    elif len(fa) == 1 or len(fb) == 1:
        ini, other = (fa, gb) if len(fa) == 1 else (fb, ga)
        if not any(x.startswith(ini) for x in other):
            return None
        how = "an initial"
    elif ga & gb:
        how = "a nickname"
    elif min(len(fa), len(fb)) >= 5 and _dl(fa, fb) <= 1:
        how = "a spelling slip"
    else:
        return None
    return (f"'{a}' and '{b}' are one person — {how}" +
            (", the surname with a spelling slip" if slip else ""))


def classify_crm_vs_prose(c: Dict[str, Any], info: "AU.DocInfo", st: Dict[str, Any]
                          ) -> Dict[str, Any]:
    """A prose_events conflict row ({Field, CRM Value, Prose Value, CRM Source (doc id), _doc
    (the prose document), Prose Date}) -> {klass, klass_reason, current: 'crm' | 'prose' | None,
    crm_as_of}."""
    crm_doc, prose_doc = c.get("CRM Source"), c.get("_doc")
    ic, ip = info.get(crm_doc), info.get(prose_doc)
    out: Dict[str, Any] = {"crm_as_of": ic.get("as_of_display"), "crm_authority": ic.get("cls"),
                           "prose_authority": ip.get("cls")}
    field = c.get("Field")
    if field == "banker":
        why = same_person(str(c.get("CRM Value") or ""), str(c.get("Prose Value") or ""))
        if why:
            return {**out, **result("agree", why, code="same_person"), "current": None}
    rc, rp = AU.rank(st, ic.get("cls")), AU.rank(st, ip.get("cls"))
    if rc is None or rp is None or rc == rp:
        return {**out, **result("genuine", "the CRM export and the prose disagree and neither "
                                           "source outranks the other in this memory",
                                code="genuine"), "current": None}
    win = "prose" if rp < rc else "crm"
    wl = AU.LABELS[(ip if win == "prose" else ic)["cls"]].lower()
    ll = AU.LABELS[(ic if win == "prose" else ip)["cls"]].lower()
    extra = ""
    if field == "status" and win == "prose":
        extra = (f" — the export (as of {ic.get('as_of_display') or 'its date'}) still shows it "
                 "Active, but a decided deal does not become active again")
    return {**out, **result("authority", f"{wl} outranks {ll} in this memory's source "
                                         f"authority{extra}", code="authority"),
            "current": win}
