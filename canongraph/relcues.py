"""Prose relation precision: one clause, and words that state the relation (CanonGraph 2.8).

WHY. Measured on a real 42-document folder (docs/cg2/GRAPH_REVIEW_R5.md): the bundled extractor's
prose relations (GLiNER2) were the weakest layer of the graph — two 20-edge hand samples scored
4/20 and 9/20 — while table edges were ~98% right. The errors had two shapes:

  * the wrong relation for a right pair ("customer_of" for "the main competitor to"): GLiNER2
    matches a relation NAME against two spans, and nothing checks that the words joining them say
    that relation;
  * endpoints from different lines of a slide, a bullet list or a flattened table row: the model
    reads a chunk, not a sentence, and pairs a name in one cell with a name in another.

WHAT. Two deterministic checks on a model relation, given the chunk text:

  1. WALLS (`same_clause`). Both endpoints must sit in ONE clause: a sentence (a newline is always
     a boundary — a slide line, a bullet, a table row), further cut at a semicolon, a table-cell
     separator ("|", a tab), a run of three or more spaces (a PDF column gap) and a bullet glyph.
     A relation across a wall is DROPPED — no single clause states it. (A sentence that names one
     end and REFERS to the other — coref.py — is still one sentence and is handled by the caller.)
  2. CUES (`supported`). Within that clause, the words between the two endpoints (and a short
     lead-in before the first one, for "Competitors: A and B") must contain a cue for the relation
     — "compet…/rival/versus" for competition, a role word or "at/of/joined" for employment …
     A relation the connecting words do not support is HELD: filed as a proposal with
     `signals.unsupported`, so the autonomy policy never accepts it on its own (it waits for a
     person or a second, independent source) and it never enters the graph unseen.

A relation key with no cue list (a pack's or a custom one) passes the cue check: the walls still
apply. PURE: strings and offsets in, verdicts out.
"""
from __future__ import annotations

import os
import re
from typing import Dict, List, Optional, Sequence, Tuple


def enabled() -> bool:
    return (os.getenv("CG_REL_CUES") or "on").strip().lower() not in ("0", "off", "false", "no")


# ── 1. walls ────────────────────────────────────────────────────────────────────────────────
# Inside a sentence: a semicolon, a table-cell separator, a PDF column gap, a bullet glyph.
_WALL = re.compile(r";|\s\|\s|\||\t| {3,}|[•●▪◦‣·]")


def clauses(text: str) -> List[Tuple[int, int]]:
    """[(start, end)] of the clauses of `text`: its sentences (coref.sentences — a newline always
    ends one), each cut further at every `_WALL`."""
    from .coref import sentences
    out: List[Tuple[int, int]] = []
    for a, b in sentences(text, 0, len(text)):
        s = a
        for m in _WALL.finditer(text, a, b):
            if text[s:m.start()].strip():
                out.append((s, m.start()))
            s = m.end()
        if text[s:b].strip():
            out.append((s, b))
    return out


def clause_of(text: str, start: int, end: int,
              cl: Optional[Sequence[Tuple[int, int]]] = None) -> Optional[Tuple[int, int]]:
    for a, b in (cl if cl is not None else clauses(text)):
        if a <= start and end <= b:
            return a, b
    return None


def same_clause(text: str, h: Tuple[int, int], t: Tuple[int, int],
                cl: Optional[Sequence[Tuple[int, int]]] = None) -> bool:
    """Do the spans `h` and `t` sit inside ONE clause of `text`?"""
    cl = cl if cl is not None else clauses(text)
    c = clause_of(text, h[0], h[1], cl)
    return c is not None and c[0] <= t[0] and t[1] <= c[1]


# ── 2. cues ─────────────────────────────────────────────────────────────────────────────────
# "Lead" and "owner" are left out: "Fleet API Lead: Dana Reyes" says who LEADS a thing, not where
# she works (measured on the real folder: team-lead cells read as works_at)
_ROLE = (r"ceo|cfo|coo|cto|cio|cmo|cro|cpo|ciso|chief|founder|co-?founder|president|chair\w*|"
         r"director|head|vp|svp|evp|vice\s+president|manager|engineer|analyst|partner|principal|"
         r"associate|consultant|advis[eo]r|counsel|officer|executive|employee|staff|"
         r"architect|scientist|rep(?:resentative)?|specialist|coordinator")
_C = {
    "employment": r"\b(?:" + _ROLE + r"|works?|worked|working|joined|rejoined|employ\w*|hired|"
                  r"found\w*|co-?found\w*|started|set\s+up|runs|ran|leads|led|heads|serves|"
                  r"served|at|of|for|with|from)\b|\(",
    "member": r"\b(?:member|board|sits?|sat|joined|committee|chair\w*|director|trustee|on)\b",
    "competition": r"\b(?:compet\w*|rivals?|vs|versus|against|alternatives?|incumbents?|"
                   r"challengers?|displac\w*|replac\w*|wins?|won|lost|loses)\b",
    "customer": r"\b(?:customers?|clients?|buys?|bought|buying|purchas\w*|licens\w*|subscri\w*|"
                r"contracts?|contracted|signed|uses?|used|using|deploy\w*|accounts?|orders?|"
                r"won|renew\w*|pilots?|served|serves)\b",
    "supplier": r"\b(?:suppl\w*|vendors?|provid\w*|sells?|sold|deliver\w*|sourc\w*|outsourc\w*|"
                r"procur\w*|contracts?|contracted|task\s+orders?|awarded|agreed\s+with)\b",
    "partner": r"\b(?:partner\w*|alliances?|resell\w*|integrat\w*|joint|collaborat\w*|teamed|"
               r"distribut\w*|co-?sell\w*)\b",
    "acquisition": r"\b(?:acqui\w*|bought|buys?|purchas\w*|took\s+over|takeover|merg\w*)\b",
    "investment": r"\b(?:invest\w*|backed|backer|funded|funding|stake|portfolio|raised|round|"
                  r"led|shareholder|owns?|owned)\b",
    "part_of": r"\b(?:subsidiar\w*|division|unit|part|arm|owned|affiliate\w*|parent|group|"
               r"belongs?|within|brand)\b",
    "location": r"\b(?:based|headquarter\w*|hq|located|offices?|in|from|incorporated|"
                r"registered|domiciled|opened|sites?)\b|-based",
    "regulates": r"\b(?:regulat\w*|supervis\w*|licens\w*|authori[sz]\w*|oversee\w*|oversight|"
                 r"fined|sanction\w*)\b",
    "reports_to": r"\b(?:reports?|reporting|reported|manag\w*|under|line\s+manager)\b",
    "leads": r"\b(?:lead\w*|led|head\w*|manag\w*|owns?|owner|runs?|ran|running|accountable|"
             r"sponsor\w*|in\s+charge|responsible|driv\w*)\b",
    "works_on": r"\b(?:work\w*|on|team|contribut\w*|assigned|staffed|member|involved|support\w*)\b",
    "attended": r"\b(?:attend\w*|spoke|speak\w*|present\w*|host\w*|chair\w*|organi[sz]\w*|joined|"
                r"at|participat\w*)\b",
    "authored": r"\b(?:wrote|written|author\w*|draft\w*|prepar\w*|by|signed|compiled)\b",
    "held_in": r"\b(?:in|at|held|took\s+place|venue|hosted)\b",
    "about": r"\b(?:about|on|covers?|covering|regarding|discuss\w*|addresses|focus\w*|re)\b|:",
    "decided": r"\b(?:decid\w*|decision|approv\w*|agreed|signed\s+off|chose|chosen|by)\b",
    "assigned": r"\b(?:assigned|owner|owns?|to|by|responsible|action|due)\b|:",
    "task_of": r"\b(?:for|of|on|within|under|part)\b|:",
    "measures": r"\b(?:of|at|for|across|in|by)\b|['’]s?\b|:",
    "uses": r"\b(?:uses?|used|using|runs?|ran|built|hosted|relies|depends|deployed|adopted|"
            r"migrat\w*|moved|standardi[sz]ed|on|stack|powered|implemented|licen[cs]\w*|backed)\b",
    "provides": r"\b(?:makes?|made|sells?|sold|offers?|offered|provid\w*|develop\w*|launch\w*|"
                r"builds?|built|operates?|owns?|owned|products?|platforms?|services?|solutions?|"
                r"['’]s)\b|['’]s?\b",
}
CUES: Dict[str, re.Pattern] = {k: re.compile(v, re.IGNORECASE) for k, v in _C.items()}
# relationship key -> cue family. Keys not here have no cue list (walls only).
REL_CUE: Dict[str, str] = {
    "works_at": "employment", "employed_by": "employment", "works_for": "employment",
    "member_of": "member", "competitor_of": "competition", "competes_with": "competition",
    "customer_of": "customer", "buys": "customer", "supplier_of": "supplier",
    "partner_of": "partner", "acquired": "acquisition", "investor_in": "investment",
    "invested_in": "investment", "part_of": "part_of", "subsidiary_of": "part_of",
    "located_in": "location", "based_in": "location", "headquartered_in": "location",
    "regulates": "regulates", "reports_to": "reports_to", "leads": "leads",
    "owns_workstream": "leads", "works_on": "works_on", "attended": "attended",
    "authored": "authored", "held_in": "held_in", "about": "about", "decided": "decided",
    "assigned_to": "assigned", "task_of": "task_of", "measures": "measures",
    "metric_of": "measures", "uses": "uses", "built_with": "uses", "provides": "provides",
    "owns": "provides",
    # a dataset lists its rows in its table; a model pairing a table title with names below it is
    # reading across lines, never a stated relation
    "mentions": "never", "mentions_person": "never",
}
# A denial is never a relation ("does not compete with", "no longer a customer of"); a past one is
# not a CURRENT one for the families that describe a state.
_DENIED = re.compile(r"\b(?:not|never|no\s+longer|n't)\b|n['’]t\b", re.IGNORECASE)
_PAST = re.compile(r"\b(?:former|formerly|previously|ex-|used\s+to|until|left|departed)\b",
                   re.IGNORECASE)
# "previously at A, now runs operations at B": the past word is about A
_NOW = re.compile(r"\b(?:now|currently|today|since|has\s+since|went\s+on)\b", re.IGNORECASE)
_STATE = frozenset({"employment", "member", "customer", "partner", "leads", "works_on", "uses",
                    "supplier", "part_of"})
LEAD_IN = 40          # characters before the first endpoint that may carry the cue ("Rivals: A, B")


def supported(rel_key: str, text: str, h: Tuple[int, int], t: Tuple[int, int],
              clause: Optional[Tuple[int, int]] = None) -> Optional[str]:
    """None when the words joining the two endpoints support `rel_key` (or the key has no cue
    list); else why not. `clause` bounds the lead-in (default: the clause holding both)."""
    fam = REL_CUE.get(rel_key)
    if fam is None:
        return None
    if fam == "never":
        return f"{rel_key} is read from tables, never from prose"
    a, b = sorted((h, t))
    between = text[a[1]:b[0]]
    cl = clause or clause_of(text, a[0], b[1]) or (a[0], b[1])
    lead = text[max(cl[0], a[0] - LEAD_IN):a[0]]
    rx = CUES[fam]
    if _DENIED.search(between) or _DENIED.search(lead[-20:]):
        return f"the sentence denies it ({rel_key.replace('_', ' ')})"
    past = _PAST.search(between)
    if fam in _STATE and past and not _NOW.search(between, past.end()):
        return f"the sentence states it in the past ({rel_key.replace('_', ' ')})"
    if rx.search(between) or rx.search(lead):
        return None
    return f"no word between the two names states {rel_key.replace('_', ' ')}"


# A later sentence that REFERS back ("Its claims engine is backed by X", "Y works alongside her as
# a vice president at the firm") instead of naming the earlier endpoint.
_REFER = re.compile(r"\b(?:it|its|they|their|she|he|her|his|(?:the|this)\s+(?:company|firm|group|"
                    r"business|boutique|bank|fund|team|startup|vendor|provider|platform|tool|"
                    r"system|product|service|authority|agency|regulator))\b", re.IGNORECASE)
NEAR_SENTENCES = 2


def near_reference(rel_key: str, text: str, h: Tuple[int, int], t: Tuple[int, int]) -> bool:
    """Two names in nearby sentences of ONE running paragraph line (no line break between them —
    never across a slide line or a cell), where the later sentence refers back to the earlier
    name and carries the relation's cue: running prose stating it through a reference. Filed
    like a one-sentence finding (tentative, quoted by the span covering both)."""
    fam = REL_CUE.get(rel_key)
    if fam in (None, "never"):
        return False
    first, second = sorted((h, t))
    span = text[first[0]:second[1]]
    if "\n" in span or "|" in span or "\t" in span or "   " in span:
        return False
    from .coref import sentences
    sents = [x for x in sentences(text, 0, len(text))]
    i = next((k for k, (a, b) in enumerate(sents) if a <= first[0] < b), None)
    j = next((k for k, (a, b) in enumerate(sents) if a <= second[0] < b), None)
    if i is None or j is None or not (0 < j - i <= NEAR_SENTENCES):
        return False
    a, b = sents[j]
    later = text[a:b]
    if not _REFER.search(later) or _DENIED.search(later):
        return False
    return bool(CUES[fam].search(later.replace(text[second[0]:second[1]], " ")))


def reanchor(text: str, h: Tuple[int, int], t: Tuple[int, int],
             cl: Optional[Sequence[Tuple[int, int]]] = None
             ) -> Tuple[Tuple[int, int], Tuple[int, int]]:
    """The model reports ONE occurrence of each endpoint's text — often the first in the chunk,
    not the one in the sentence that states the relation. When the same two names also occur
    together in one clause, use the nearest such pair (the citation then quotes that clause);
    otherwise keep the model's spans."""
    cl = cl if cl is not None else clauses(text)
    if same_clause(text, h, t, cl):
        return h, t

    def occ(span):
        w = text[span[0]:span[1]]
        return [(m.start(), m.end()) for m in
                re.finditer(r"(?<!\w)" + re.escape(w) + r"(?!\w)", text)] or [span]
    best = None
    for a in occ(h):
        for b in occ(t):
            if a == b or (a[0] < b[1] and b[0] < a[1]):
                continue
            if same_clause(text, a, b, cl):
                d = abs(a[0] - b[0])
                if best is None or d < best[0]:
                    best = (d, a, b)
    return (best[1], best[2]) if best else (h, t)


def check(rel_key: str, text: str, h: Tuple[int, int], t: Tuple[int, int],
          cl: Optional[Sequence[Tuple[int, int]]] = None) -> Tuple[str, Optional[str]]:
    """("ok" | "unsupported" | "held" | "wall", reason) for one relation between spans `h` and `t`.
    "held": across a wall, but the later endpoint's own line carries the relation's cue (a
    subjectless slide line) — filed, never accepted on its own. "wall": dropped."""
    if not enabled():
        return "ok", None
    cl = cl if cl is not None else clauses(text)
    if not same_clause(text, h, t, cl) and near_reference(rel_key, text, h, t):
        return "ok", None
    if not same_clause(text, h, t, cl):
        # A slide line that states the relation WITHOUT its subject ("Competes with A, B and C"
        # under a title naming the company): the cue is on the later endpoint's line, before it.
        # Held for a person — never in the graph unseen — instead of dropped.
        first, second = sorted((h, t))
        c2 = clause_of(text, second[0], second[1], cl)
        fam = REL_CUE.get(rel_key)
        if c2 is not None and fam not in (None, "never") \
                and CUES[fam].search(text[c2[0]:second[0]]) \
                and not _DENIED.search(text[c2[0]:second[0]]) \
                and not any(c for c in cl if c[0] <= first[0] < c[1] and c == c2):
            return "held", ("stated on a line without its subject — the other name is on an "
                            "earlier line")
        return "wall", "the two names are not in one sentence or clause (another line, cell or bullet)"
    why = supported(rel_key, text, h, t, clause_of(text, min(h[0], t[0]), max(h[1], t[1]), cl))
    return ("unsupported", why) if why else ("ok", None)
