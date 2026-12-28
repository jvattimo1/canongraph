"""Deterministic relation and property patterns over prose — the no-model path to connected nodes.

WHY (CanonGraph 2.4). Measured on a real memory: 823 nodes shared a prose chunk with another named
entity and still had no relationship. GLiNER2 matches relation NAMES against spans, one chunk at a
time, and at the relation bar it returns few edges (its measured precision on the blind held-out
corpus is ~0.4-0.5); the local model, which fills relations well, was off for most documents. A
memory must be well connected WITHOUT a model; the model should only improve it.

WHAT. English business prose states most relations in a handful of fixed constructions, and those
are cheap to read exactly:

    "Maya Okonkwo, CEO of Harbor Analytics"          employment   Maya -> Harbor
    "Hannah Stroud (Oakmere Capital)"                 employment
    "Harbor Analytics' CFO Paul Adeyemi"              employment   (reversed order)
    "Acme is headquartered in Oslo" / "Oslo-based Acme"  location
    "Acme competes with Birch and Cobalt"             competition  (a list names several)
    "Acme acquired Birch" / "Birch was acquired by Acme"  acquisition
    "Acme runs on Snowflake" / "Acme's warehouse runs on Snowflake"  use
    "Birch has engaged Rowan & Pike to advise …"      advice
    "Birch, a subsidiary of Acme"                     part-of
    "Harbor's gross margin" / "churn at Harbor"       a metric OF an organization

A pattern fires only between two MENTIONS the engine already knows — entities the extractor found
in this chunk, or entities the graph already holds (the linker) — only inside ONE sentence, and only
when the words between them are the construction itself (no other named thing in between, except a
list of the same kind). Each hit maps a SEMANTIC relation to whichever relationship this memory's
topology declares for those two types (employment -> `works_at`, competition -> `competitor_of` or
`competes_with` …): no declared relationship, no finding.

GROUNDED. Every finding cites the sentence that contains both names — a verified quote — and goes
through `propose` and the autonomy policy like any extractor's (`signals.extractor = "pattern"`):
tentative until a second independent source corroborates it; never accepted on a calibrated score.

PROPERTIES from the same constructions, also quoted: a person's `role` ("Maya Okonkwo, CEO of …",
"CFO Paul Adeyemi", "Laura Finch (CEO)"), an organization's `headquarters` ("… is headquartered in
Oslo", "Oslo-based Acme") and `founded` year ("Acme, founded in 2004, …"), an email or web address
written next to a name.

PURE: text + mentions + the declared relationships in, findings out. No model, no store.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

EXTRACTOR = "pattern"


def enabled() -> bool:
    return (os.getenv("CG_REL_PATTERNS") or "on").strip().lower() not in ("0", "off", "false", "no")


@dataclass(frozen=True)
class Mention:
    start: int
    end: int
    name: str          # the entity's canonical name (the text, or the graph entity's name)
    type: str


# ── type classes ────────────────────────────────────────────────────────────────────────────
PERSON = frozenset({"person"})
ORG = frozenset({"organization", "company", "firm", "customer", "vendor", "investor"})
PLACE = frozenset({"place", "location", "city", "country"})
TECH = frozenset({"technology", "product", "service", "tool", "platform", "system"})
PROJ = frozenset({"project", "workstream", "initiative", "program"})
METRIC = frozenset({"metric", "kpi"})
DOC = frozenset({"document", "paper", "report"})
EVENT = frozenset({"event", "meeting"})
ANY_THING = ORG | TECH | PROJ

# semantic relation -> relationship keys it may be declared as, in preference order
SEMANTIC_KEYS: Dict[str, List[str]] = {
    "employment": ["works_at", "employed_by", "works_for"],
    "location": ["located_in", "based_in", "headquartered_in"],
    "competition": ["competitor_of", "competes_with"],
    "acquisition": ["acquired"],
    "investment": ["investor_in", "invested_in"],
    "customer": ["customer_of", "buys"],
    "supplier": ["supplier_of"],
    "regulates": ["regulates"],
    "use": ["uses", "built_with"],
    "partner": ["partner_of"],
    "advice": ["advises", "advises_on"],
    "part_of": ["part_of", "subsidiary_of"],
    "reports_to": ["reports_to"],
    "leads": ["leads", "owns_workstream"],
    "works_on": ["works_on"],
    "member_of": ["member_of"],
    "authored": ["authored", "wrote"],
    "attended": ["attended"],
    "measures": ["measures", "metric_of"],
    "provides": ["provides", "owns", "offers"],
}
SYMMETRIC = {"competition", "partner"}

_ROLE = (r"(?:chief\s+\w+(?:\s+\w+)?\s+officer|ceo|cfo|coo|cto|cio|cmo|cro|cpo|ciso|founder|"
         r"co-?founder|president|chair(?:man|woman|person)?|(?:managing\s+|executive\s+|"
         r"non-executive\s+)?director|head(?:\s+of\s+[\w&\- ]{1,30}?)?|(?:senior\s+|executive\s+)?"
         r"vice\s+president|svp|evp|vp(?:\s+of\s+[\w&\- ]{1,30}?)?|(?:managing\s+|general\s+)?partner|"
         r"(?:general\s+|product\s+|engineering\s+|program\s+|project\s+|account\s+|sales\s+)?"
         r"manager|(?:staff\s+|senior\s+|lead\s+|principal\s+)?engineer|analyst|principal|associate|"
         r"(?:chief\s+)?(?:executive|economist|scientist|architect)|consultant|adviser|advisor|"
         r"counsel|general\s+counsel|owner|lead|officer|board\s+member|investor|operating\s+partner)")
_ROLE_RE = re.compile(r"\b" + _ROLE + r"\b", re.IGNORECASE)
_POSS = r"(?:'s|’s|'|’)"

# (semantic, left class, right class, between regex, direction, after regex | None, name)
#   direction "lr": left is the FROM end; "rl": right is.
_P: List[Tuple[str, frozenset, frozenset, str, str, Optional[str], str]] = [
    # employment
    ("employment", PERSON, ORG, r"\s*,\s*(?:the\s+|a\s+|an\s+|its\s+)?(?:[\w&\-]+\s+){0,4}?" + _ROLE
     + r"(?:\s+[\w&\-]+){0,5}?\s+(?:of|at|for|with)\s+(?:the\s+)?", "lr", None, "role of/at"),
    ("employment", PERSON, ORG, r"\s*,\s*", "lr", r"\s*(?:$|[;)])", "name, org (end of line)"),
    ("employment", PERSON, ORG, r"\s+(?:(?:co-?)?founded|started|set\s+up)\s+", "lr", None, "founded"),
    ("employment", PERSON, ORG, r"\s+(?:is|was)\s+(?:a\s+|an\s+)?(?:[\w&\-]+\s+){0,2}?(?:employed|"
     r"contracted|engaged)\s+by\s+", "lr", None, "employed by"),
    ("employment", PERSON, ORG, r"\s+(?:leads|runs|heads|manages|oversees|has\s+run|has\s+led)\s+"
     r"(?:the\s+)?(?:[\w&\-]+\s+){1,4}?at\s+(?:the\s+)?", "lr", None, "leads X at"),
    ("employment", PERSON, ORG, r"\s*\(\s*(?:[^()]{0,40}?,\s*)?", "lr", r"\s*[),]", "(org)"),
    ("employment", PERSON, ORG, r"\s+(?:(?:now\s+|currently\s+)?(?:works|worked|working)\s+(?:at|for)|"
     r"(?:is|was)\s+employed\s+(?:at|by)|(?:has\s+|had\s+)?(?:joined|rejoined)|"
     r"(?:serves|served|is|was)\s+as\s+(?:the\s+|a\s+|an\s+)?(?:[\w&\-]+\s+){0,3}?" + _ROLE
     + r"\s+(?:of|at)|(?:is|was)\s+(?:the\s+|a\s+|an\s+)?(?:[\w&\-]+\s+){0,3}?" + _ROLE
     + r"\s+(?:of|at))\s+(?:the\s+)?", "lr", None, "works at / joined"),
    ("employment", ORG, PERSON, r"\s*" + _POSS + r"\s*(?:[\w&\-]+\s+){0,3}?" + _ROLE + r"\s*,?\s*",
     "rl", None, "org's role"),
    ("employment", ORG, PERSON, r"\s+(?:[\w&\-]+\s+){0,2}?" + _ROLE + r"\s*,?\s*", "rl", None,
     "org role name"),
    ("employment", PERSON, ORG, r"\s*,\s*(?:the\s+)?", "lr", r"\s*" + _POSS + r"\s*(?:[\w&\-]+\s+){0,3}?"
     + _ROLE + r"\b", "name, org's role"),
    # location
    ("location", ORG, PLACE, r"(?:\s*,[^,.;]{1,40},)?\s*,?\s+(?:is\s+|was\s+|are\s+)?"
     r"(?:headquartered|based|located|"
     r"incorporated|registered|domiciled)\s+in\s+(?:the\s+)?", "lr", None, "based in"),
    ("location", ORG, PLACE, r"\s+(?:has|have|had|opened|operates|runs)\s+(?:an?\s+|its\s+)?"
     r"(?:(?:head\s+)?offices?|headquarters|hq|operations|site|facility|plant)\s+in\s+(?:the\s+)?",
     "lr", None, "offices in"),
    ("location", PLACE, ORG, r"\s*-\s*(?:based|headquartered)\s+(?:[\w&\-]+\s+){0,3}?", "rl", None,
     "P-based"),
    # competition
    ("competition", ORG | TECH, ORG | TECH, r"\s+(?:has\s+|have\s+|had\s+)?(?:competes|competed|"
     r"competing|compete)\s+(?:(?:most\s+|more\s+)?\w+ly\s+|head-to-head\s+)*(?:with|against)\s+",
     "lr", None, "competes with"),
    ("competition", ORG | TECH, ORG | TECH, r"\s+(?:regularly\s+|often\s+|usually\s+)?(?:wins|won|win|"
     r"loses|lost|lose)\s+(?:\w+\s+){0,2}?(?:against|to|from)\s+", "lr", None, "wins against / loses to"),
    ("competition", ORG | TECH, ORG | TECH, r"\s*" + _POSS + r"?\s+(?:main\s+|key\s+|closest\s+|"
     r"direct\s+|primary\s+|largest\s+|biggest\s+)?(?:competitors?|rivals?)\s*(?:include|includes|"
     r"are|is|such\s+as|like|:)\s*", "lr", None, "competitors include"),
    ("competition", ORG | TECH, ORG | TECH, r"\s+(?:is|are|was|were)\s+(?:a\s+|the\s+|its\s+)?"
     r"(?:main\s+|key\s+|closest\s+|direct\s+|primary\s+)?(?:competitor|rival)s?\s+(?:of|to)\s+",
     "lr", None, "is a competitor of"),
    # acquisition
    ("acquisition", ORG, ORG, r"\s+(?:has\s+|had\s+)?(?:acquired|bought|purchased|took\s+over|"
     r"agreed\s+to\s+(?:acquire|buy))\s+", "lr", None, "acquired"),
    ("acquisition", ORG, ORG, r"\s+(?:was|were|has\s+been|had\s+been|is\s+being)\s+(?:acquired|"
     r"bought|purchased)\s+by\s+", "rl", None, "acquired by"),
    ("acquisition", ORG, ORG, r"\s*" + _POSS + r"\s*(?:acquisition|purchase)\s+of\s+", "lr", None,
     "acquisition of"),
    # investment
    ("investment", ORG, ORG, r"\s+(?:has\s+|had\s+)?(?:invested|investing)\s+in\s+", "lr", None,
     "invested in"),
    ("investment", ORG, ORG, r"\s+(?:is|was|are|were)\s+(?:backed|funded)\s+by\s+", "rl", None,
     "backed by"),
    ("investment", ORG, ORG, r"\s*" + _POSS + r"\s*investment\s+in\s+", "lr", None, "investment in"),
    # customer
    ("customer", ORG, ORG, r"\s+(?:is|was|are|were|became)\s+(?:a\s+|an\s+)?(?:long-?time\s+|"
     r"major\s+|key\s+|large\s+|big\s+)?(?:customer|client)s?\s+of\s+", "lr", None, "customer of"),
    ("customer", ORG, ORG, r"\s*" + _POSS + r"\s*(?:largest\s+|biggest\s+|key\s+|main\s+|major\s+|"
     r"top\s+)?(?:customers?|clients?)\s*(?:include|includes|are|is|such\s+as|like|:)?\s*", "rl",
     None, "customers include"),
    # supplier
    ("supplier", ORG, ORG, r"\s+(?:supplies|supplied|provides\s+services\s+to|sells\s+to|"
     r"(?:is|was|are|were)\s+(?:a\s+|an\s+|the\s+)?(?:key\s+|main\s+|preferred\s+|major\s+)?"
     r"(?:supplier|vendor|provider)s?\s+(?:to|of|for))\s+", "lr", None, "supplier to"),
    ("supplier", ORG, ORG, r"\s*" + _POSS + r"\s*(?:key\s+|main\s+|largest\s+)?(?:suppliers?|"
     r"vendors?)\s*(?:include|includes|are|is|such\s+as|like|:)\s*", "rl", None,
     "suppliers include"),
    # regulation
    ("regulates", ORG, ORG, r"\s+(?:regulates|regulated|supervises|supervised|oversees|licenses)\s+",
     "lr", None, "regulates"),
    ("regulates", ORG, ORG, r"\s+(?:is|was|are|were)\s+(?:regulated|supervised|licensed)\s+by\s+",
     "rl", None, "regulated by"),
    # use (org/service -> technology)
    ("use", ORG | TECH | PROJ, TECH, r"(?:\s*" + _POSS + r"\s*(?:[\w&\-]+\s+){1,3}?)?\s*(?:uses|used|"
     r"is\s+using|runs\s+on|run\s+on|ran\s+on|is\s+built\s+on|was\s+built\s+on|built\s+on|is\s+backed\s+by|"
     r"relies\s+on|depends\s+on|migrated\s+to|moved\s+to|adopted|deployed|standardi[sz]ed\s+on|"
     r"is\s+hosted\s+on|hosted\s+on|(?:runs|hosts|moved|migrated|keeps)\s+its\s+(?:[\w&\-]+\s+)"
     r"{1,3}?(?:on|to|in)|(?:recently\s+|also\s+|now\s+)(?:uses|runs\s+on|moved\s+to|"
     r"migrated\s+to|relies\s+on|depends\s+on))\s+", "lr", None, "uses"),
    ("use", ORG | PROJ, TECH, r"\s+(?:runs|operates)\s+", "lr", r"\s+(?:as|for)\b", "runs X as"),
    # CG 2.5: "Acme's / our core data platform is built on X" without the possessive on "our"
    ("use", ORG | PROJ, TECH, r"\s+(?:[\w&\-]+\s+){1,3}?(?:(?:is|are|was|were)\s+(?:built|hosted|"
     r"deployed|based|running)\s+on|runs\s+on|run\s+on)\s+(?:the\s+)?", "lr", None, "X platform is built on"),
    # partnership
    ("partner", ORG, ORG, r"\s+(?:has\s+|have\s+)?(?:partnered|partners|teamed\s+up)\s+with\s+", "lr",
     None, "partnered with"),
    ("partner", ORG, ORG, r"\s+(?:is|are|was|were)\s+(?:a\s+|an\s+)?(?:\w+\s+)?partners?\s+(?:of|to)\s+",
     "lr", None, "is a partner of"),
    # advice
    ("advice", ORG, ORG, r"\s+(?:advises|advised|is\s+advising|was\s+advising|advising)\s+", "lr",
     None, "advises"),
    ("advice", ORG, ORG, r"\s+(?:is|was|are|were|has\s+been)\s+(?:being\s+)?advised\s+by\s+", "rl",
     None, "advised by"),
    ("advice", ORG, ORG, r"(?:\s*,[^,]{1,40},)?\s+(?:has\s+|have\s+|had\s+)?(?:engaged|hired|"
     r"retained|appointed|mandated|brought\s+in)\s+", "rl",
     r"\s+(?:to\s+(?:advise|run|conduct|perform|prepare|lead|support|review|manage)|as\s+"
     r"(?:its\s+|their\s+|the\s+)?(?:[\w&\-]+\s+){0,2}?(?:advis[eo]rs?|counsel|bankers?|auditors?|"
     r"consultants?|accountants?))", "engaged to advise"),
    ("advice", ORG, ORG, r"(?:\s*,[^,]{1,40},)?\s+(?:has\s+|have\s+|had\s+)?(?:engaged|retained|"
     r"mandated)\s+", "rl", r"\s*(?:[.;]|$)", "retained"),
    ("advice", ORG, ORG, r"\s+(?:was|were|has\s+been|had\s+been)\s+(?:engaged|hired|retained|"
     r"appointed|mandated)\s+by\s+(?:the\s+)?", "lr",
     r"\s+(?:to\s+(?:advise|run|conduct|perform|prepare|lead|support|review)|as\s+)",
     "hired by to advise"),
    # part of
    ("part_of", ORG, ORG, r"\s*,?\s+(?:is\s+|was\s+|a\s+|an\s+|as\s+a\s+)?(?:(?:wholly[- ]owned\s+)?"
     r"subsidiary|division|unit|business\s+unit|arm|part|affiliate|portfolio\s+company)\s+of\s+",
     "lr", None, "subsidiary of"),
    ("part_of", ORG, ORG, r"\s*" + _POSS + r"\s*(?:wholly[- ]owned\s+)?(?:subsidiary|division|unit|"
     r"business\s+unit|arm)\s*,?\s*", "rl", None, "org's subsidiary"),
    # people and work
    ("reports_to", PERSON, PERSON, r"\s*,?\s+(?:who\s+)?(?:reports|reported|reporting)\s+(?:directly\s+)?"
     r"to\s+", "lr", None, "reports to"),
    ("leads", PERSON, PROJ | ORG, r"\s*,?\s+(?:who\s+)?(?:leads|led|is\s+leading|heads|headed|runs|ran|"
     r"owns|manages|managed|is\s+accountable\s+for)\s+(?:the\s+)?", "lr", None, "leads"),
    ("leads", PROJ, PERSON, r"\s+(?:is|was|will\s+be)\s+(?:being\s+)?(?:led|headed|run|owned|managed)"
     r"\s+by\s+", "rl", None, "led by"),
    ("works_on", PERSON, PROJ, r"\s+(?:works|worked|is\s+working|was\s+working)\s+on\s+(?:the\s+)?",
     "lr", None, "works on"),
    ("member_of", PERSON, ORG, r"\s+(?:is|was)\s+(?:a\s+)?member\s+of\s+(?:the\s+)?|\s+(?:sits|sat|is|was)"
     r"\s+on\s+(?:the\s+)?(?:board\s+of\s+(?:directors\s+of\s+)?)?", "lr", None, "member of"),
    ("authored", PERSON, DOC, r"\s+(?:wrote|authored|co-?authored|drafted|prepared|signed)\s+"
     r"(?:the\s+)?", "lr", None, "wrote"),
    ("authored", DOC, PERSON, r"\s*,?\s+(?:was\s+)?(?:written|authored|drafted|prepared|signed)\s+by\s+",
     "rl", None, "written by"),
    ("attended", PERSON, EVENT, r"\s+(?:attended|spoke\s+at|presented\s+at|hosted|chaired|"
     r"organi[sz]ed)\s+(?:the\s+)?", "lr", None, "attended"),
    ("provides", ORG, TECH, r"\s+(?:makes|sells|offers|provides|develops|launched|builds|operates|"
     r"owns)\s+(?:the\s+|its\s+)?(?:[\w&\-]+\s+){0,2}?", "lr", None, "makes/offers"),
    ("provides", ORG, TECH, r"\s*" + _POSS + r"\s*(?:flagship\s+|core\s+|main\s+|new\s+)?"
     r"(?:product|platform|service|offering|app|tool|solution)\s*,?\s*", "lr", None,
     "org's product"),
    # CG 2.8: "Beacon (Berth Control) is Harbor Analytics' berth scheduling platform" — the text
    # says whose product it is (the owner names it; products.py reads the same construction)
    ("provides", TECH, ORG, r"\s+(?:\([^()\n]{1,60}\)\s+)?(?:is|was)\s+", "rl",
     r"\s*['’]s?\s+(?:[\w\-/&]+\s+){0,5}?(?:platform|product|module|app|api|suite|solution|"
     r"system|tool|service|offering|software|application)s?\b", "is org's product"),
    # metrics
    ("measures", ORG | PROJ | TECH, METRIC, r"\s*" + _POSS + r"\s*(?:[\w&\-]+\s+){0,2}?", "rl", None,
     "org's metric"),
    ("measures", METRIC, ORG | PROJ | TECH, r"\s+(?:of|at|for|across)\s+(?:the\s+)?", "lr", None,
     "metric of org"),
]
_COMPILED = [(sem, lc, rc, re.compile(r"^(?:" + bt + r")$", re.IGNORECASE), d,
              re.compile(r"^(?:" + af + r")", re.IGNORECASE) if af else None, name)
             for sem, lc, rc, bt, d, af, name in _P]
_LIST_SEP = re.compile(r"^\s*(?:,|;|,?\s+and|,?\s+or|,?\s+as\s+well\s+as|/|&)\s*(?:the\s+)?$",
                       re.IGNORECASE)
MAX_BETWEEN = 140
from .relcues import _WALL  # noqa: E402 - one definition of a clause wall
# A construction about the PAST or a denial is not a current relation: "X, formerly CFO of Y",
# "X left Y", "X is not a customer of Y".
_NOT_NOW = re.compile(r"\b(?:former|formerly|previously|ex-|prior|until|left|departed|resigned|"
                      r"retired|used\s+to|no\s+longer|not|never|n't)\b", re.IGNORECASE)
_CURRENT_ONLY = {"employment", "member_of", "leads", "works_on", "reports_to", "customer", "use",
                 "partner", "part_of", "location", "provides"}


def _sentences(text: str) -> List[Tuple[int, int]]:
    from .coref import sentences
    return sentences(text, 0, len(text))


def declared_keys(topo) -> Dict[str, Tuple[str, str]]:
    types = {e.key for e in getattr(topo, "entities", []) or [] if not getattr(e, "retired", False)}
    return {r.key: (r.from_, r.to) for r in getattr(topo, "relationships", []) or []
            if r.from_ in types and r.to in types}


def _rel_for(sem: str, ft: str, tt: str, rels: Dict[str, Tuple[str, str]]
             ) -> Optional[Tuple[str, bool]]:
    """(rel_key, swapped) — the declared relationship for this semantic between these types. A
    symmetric semantic may be declared either way round."""
    for k in SEMANTIC_KEYS.get(sem, []):
        ends = rels.get(k)
        if ends == (ft, tt):
            return k, False
        if sem in SYMMETRIC and ends == (tt, ft):
            return k, True
    return None


def find_relations(text: str, mentions: Sequence[Mention],
                   rels: Dict[str, Tuple[str, str]]) -> List[Dict[str, Any]]:
    """Pattern relations inside single sentences of `text`. Returns
    `[{rel_key, semantic, pattern, head: {start,end,text}, tail: {...}, from_type, to_type,
    from_key, to_key, sentence: (a, b)}]` — offsets into `text`; head is the FROM end."""
    ms = sorted({(m.start, m.end, m.name, m.type) for m in mentions})
    ms = [Mention(*m) for m in ms]
    out: List[Dict[str, Any]] = []
    seen = set()
    for a, b in _sentences(text):
        inside = [m for m in ms if a <= m.start and m.end <= b]
        # overlapping mentions: keep the longest at each start
        inside = [m for m in inside if not any(o is not m and o.start <= m.start and m.end <= o.end
                                               and (o.end - o.start) > (m.end - m.start)
                                               for o in inside)]
        for i, left in enumerate(inside):
            for j in range(i + 1, len(inside)):
                right = inside[j]
                between = text[left.end:right.start]
                if len(between) > MAX_BETWEEN:
                    break
                if right.start < left.end:
                    continue
                # CG 2.8 (relcues.py): a table-cell separator, a semicolon, a column gap or a
                # bullet between the two names is a wall — two cells are not one statement
                if _WALL.search(between):
                    continue
                # A named thing in between breaks the construction ("A, CEO of B and C" is fine
                # through the list rule below, "A met B at C" never pairs A with C).
                if any(left.end <= o.start and o.end <= right.start for o in inside[i + 1:j]):
                    continue
                after = text[right.end:b]
                for sem, lc, rc, rx, d, arx, pname in _COMPILED:
                    if left.type not in lc or right.type not in rc:
                        continue
                    if not rx.match(between):
                        continue
                    if sem in _CURRENT_ONLY and _NOT_NOW.search(between):
                        continue
                    if arx is not None and not arx.match(after):
                        continue
                    targets = [right] + _list_tail(text, inside, j, rc)
                    for tgt in targets:
                        f, t = (left, tgt) if d == "lr" else (tgt, left)
                        got = _rel_for(sem, f.type, t.type, rels)
                        if got is None or f.name.casefold() == t.name.casefold():
                            continue
                        rk, swap = got
                        if swap:
                            f, t = t, f
                        key = (rk, f.name.casefold(), t.name.casefold())
                        if key in seen:
                            continue
                        seen.add(key)
                        out.append({"rel_key": rk, "semantic": sem, "pattern": pname,
                                    "head": {"start": f.start, "end": f.end,
                                             "text": text[f.start:f.end]},
                                    "tail": {"start": t.start, "end": t.end,
                                             "text": text[t.start:t.end]},
                                    "from_type": f.type, "to_type": t.type,
                                    "from_key": f.name, "to_key": t.name, "sentence": (a, b)})
                    break
    out.extend(_metric_subjects(text, ms, rels, seen))
    return out


_REPORTED_VALUE = re.compile(r"(?:[$€£¥]\s?\d|\d\s?%|\b\d[\d,.]*\s?(?:k|m|bn|million|billion|"
                             r"thousand)\b)", re.IGNORECASE)


def _metric_subjects(text: str, ms: List[Mention], rels: Dict[str, Tuple[str, str]],
                     seen: set) -> List[Dict[str, Any]]:
    """A metric no pattern placed, in a sentence that names exactly ONE thing it could measure
    (one organization, project or product — however often), measures that thing: "ARR grew 40%
    at Harborline" / "Harborline: net revenue retention 112%". The sentence is the quote; with two
    candidate subjects nothing is guessed."""
    out: List[Dict[str, Any]] = []
    placed = {k[1] for k in seen} | {k[2] for k in seen}
    for a, b in _sentences(text):
        inside = [m for m in ms if a <= m.start and m.end <= b]
        subjects = {m.name.casefold(): m for m in inside if m.type in ORG | PROJ | TECH}
        if len(subjects) != 1:
            continue
        # ...and only when the sentence REPORTS a value (a currency, a percentage or a magnitude)
        # — measured on a real memory, "the one subject" alone paired notice periods ("30 days")
        # and assessment dimensions with whatever company the sentence named.
        if not _REPORTED_VALUE.search(text[a:b]):
            continue
        subj = next(iter(subjects.values()))
        for m in inside:
            if m.type not in METRIC or m.name.casefold() in placed:
                continue
            from .admission import reject_reason
            if reject_reason("metric", m.name):
                continue
            # CG 2.8: the metric's OWN value must follow it ("churn was 3.1%", "ARR: $4.2M") —
            # measured on a real folder, "the one subject in its sentence" alone read a client
            # row ("100k churn - 1 client (X)") and a table line ("X Denmark Churn $16,000") as
            # that client's metric
            if not (_METRIC_VALUE.match(text[m.end:b]) or _METRIC_MOVED.match(text[m.end:b])):
                continue
            got = _rel_for("measures", m.type, subj.type, rels)
            if got is None:
                continue
            key = (got[0], m.name.casefold(), subj.name.casefold())
            if key in seen:
                continue
            seen.add(key)
            placed.add(m.name.casefold())
            out.append({"rel_key": got[0], "semantic": "measures",
                        "pattern": "the one subject in its sentence",
                        "head": {"start": m.start, "end": m.end, "text": text[m.start:m.end]},
                        "tail": {"start": subj.start, "end": subj.end,
                                 "text": text[subj.start:subj.end]},
                        "from_type": m.type, "to_type": subj.type, "from_key": m.name,
                        "to_key": subj.name, "sentence": (a, b)})
    return out


def _list_tail(text: str, inside: List[Mention], j: int, rc: frozenset) -> List[Mention]:
    """Mentions of the same class listed right after inside[j] ("… with B, C and D")."""
    out = []
    cur = inside[j]
    for k in range(j + 1, len(inside)):
        nxt = inside[k]
        if nxt.type not in rc or nxt.type != cur.type:
            break
        if not _LIST_SEP.match(text[cur.end:nxt.start]):
            break
        out.append(nxt)
        cur = nxt
    return out


# ── properties ──────────────────────────────────────────────────────────────────────────────
_ROLE_AFTER = re.compile(r"^\s*(?:,\s*(?:the\s+|a\s+|an\s+|its\s+|our\s+)?|\(\s*)(" + _ROLE
                         + r")\b", re.IGNORECASE)
_ROLE_BEFORE = re.compile(r"(?:^|[\s(,;:])(" + _ROLE + r")\s*,?\s*$", re.IGNORECASE)
_ROLE_OF = re.compile(r"\s+of\s+(?:(?!at\b|for\b|with\b|in\b|since\b|from\b|and\b|the\b)"
                      r"[\w&\-]+(?:\s+(?!at\b|for\b|with\b|in\b|since\b|from\b|and\b)[\w&\-]+)"
                      r"{0,2})", re.IGNORECASE)
_ROLE_CAPS = re.compile(r"\s+(?!At\b|For\b|With\b|In\b)[A-Z][\w&\-]+(?:\s+(?!At\b)[A-Z][\w&\-]+)?"
                        r"(?=\s+(?:at|of|for|with)\b|\s*[,;)]|\s*$)")
# "Gross margin is 74%", "ARR of $38.4M", "churn reached 3.1%": a metric's VALUE in its sentence.
_METRIC_VALUE = re.compile(r"^\s*(?:\([^)]{0,20}\)\s*)?(?:is|was|were|are|of|at|reached|hit|grew\s+to|"
                           r"rose\s+to|fell\s+to|stood\s+at|came\s+in\s+at|totall?ed|equals?|:|=)\s+"
                           r"(?:about\s+|around\s+|approximately\s+|roughly\s+|~\s*)?"
                           r"([-+]?[$€£¥]?\s?\d[\d,]*(?:\.\d+)?\s?(?:%|[kKmMbB]n?\b|x\b|bps\b|"
                           r"(?:thousand|million|billion)\b)?)")
_METRIC_MOVED = re.compile(r"^\s*(?:grew|rose|fell|increased|decreased|declined|improved|dropped|"
                           r"remained|stayed)\s+(?:by\s+|to\s+|at\s+)?[-+~]?[$€£¥]?\s?\d",
                           re.IGNORECASE)
_HQ = re.compile(r"^(?:\s*,[^,.;]{1,40},)?\s*,?\s+(?:is\s+|was\s+)?(?:headquartered|based)\s+in\s+"
                 r"(?:the\s+)?$",
                 re.IGNORECASE)
_FOUNDED = re.compile(r"^\s*(?:,\s*(?:which\s+was\s+|that\s+was\s+)?|\s+(?:was|is)\s+)?"
                      r"(?:founded|established|incorporated|formed|started)\s+(?:in\s+)?"
                      r"(?:[A-Z][a-z]+\s+)?((?:18|19|20)\d{2})\b")
_EMAIL = re.compile(r"^\s*(?:\(|<|,|:|-|–)?\s*([\w.+-]+@[\w-]+(?:\.[\w-]+)+)")
_WEB = re.compile(r"^\s*(?:\(|<|,|:|-|–)?\s*((?:https?://)?(?:www\.)[\w-]+(?:\.[\w-]+)+(?:/[\w./-]*)?)")


def find_properties(text: str, mentions: Sequence[Mention],
                    places: Optional[Sequence[Mention]] = None) -> List[Dict[str, Any]]:
    """Appositive / pattern properties. Returns `[{mention, prop, value, span: (a, b),
    sentence: (a, b)}]` — `span` is the value's own offsets in `text`."""
    out: List[Dict[str, Any]] = []
    sents = _sentences(text)

    def sent_of(pos: int) -> Optional[Tuple[int, int]]:
        return next(((a, b) for a, b in sents if a <= pos < b), None)

    places = list(places or [m for m in mentions if m.type in PLACE])
    for m in mentions:
        sb = sent_of(m.start)
        if sb is None:
            continue
        a, b = sb
        tail = text[m.end:b]
        if m.type in PERSON:
            r = _ROLE_AFTER.match(tail)
            if r:
                end = m.end + r.end(1)
                # "VP of Operations", "Head of Engineering": the function belongs to the title —
                # unless what follows "of" is a named thing ("CEO of Harbor Analytics").
                ext = _ROLE_OF.match(text[end:b]) or _ROLE_CAPS.match(text[end:b])
                if ext and not any(end < o.end and o.start < end + ext.end()
                                   for o in mentions if o is not m):
                    end += ext.end()
                val = " ".join(text[m.end + r.start(1):end].split())
                out.append({"mention": m, "prop": "role", "value": val,
                            "span": (m.end + r.start(1), end), "sentence": sb})
            else:
                lead = text[max(a, m.start - 60):m.start]
                r2 = _ROLE_BEFORE.search(lead)
                if r2 and r2.group(1)[:1].isupper():
                    off = m.start - len(lead)
                    out.append({"mention": m, "prop": "role",
                                "value": " ".join(r2.group(1).split()),
                                "span": (off + r2.start(1), off + r2.end(1)), "sentence": sb})
            e = _EMAIL.match(tail)
            if e:
                out.append({"mention": m, "prop": "email", "value": e.group(1),
                            "span": (m.end + e.start(1), m.end + e.end(1)), "sentence": sb})
        if m.type in METRIC:
            v = _METRIC_VALUE.match(tail)
            if v and v.group(1).strip():
                val = v.group(1).strip()
                out.append({"mention": m, "prop": "value", "value": val,
                            "span": (m.end + v.start(1), m.end + v.start(1) + len(val)),
                            "sentence": sb})
        if m.type in ORG:
            f = _FOUNDED.match(tail)
            if f:
                out.append({"mention": m, "prop": "founded", "value": f.group(1),
                            "span": (m.end + f.start(1), m.end + f.end(1)), "sentence": sb})
            w = _WEB.match(tail)
            if w:
                out.append({"mention": m, "prop": "website", "value": w.group(1),
                            "span": (m.end + w.start(1), m.end + w.end(1)), "sentence": sb})
            for p in places:
                if p.start >= m.end and p.end <= b and _HQ.match(text[m.end:p.start]):
                    out.append({"mention": m, "prop": "headquarters", "value": p.name,
                                "span": (p.start, p.end), "sentence": sb})
                    break
                if p.end <= m.start and p.start >= a and re.fullmatch(
                        r"\s*-\s*(?:based|headquartered)\s+(?:[\w&\-]+\s+){0,3}?",
                        text[p.end:m.start], re.IGNORECASE):
                    out.append({"mention": m, "prop": "headquarters", "value": p.name,
                                "span": (p.start, p.end), "sentence": sb})
                    break
    return out


def mentions_in(text: str, entities: Iterable[Dict[str, Any]],
                linked: Iterable[Tuple[int, int, str, str]] = ()) -> List[Mention]:
    """Every mention the patterns may pair: each extracted entity at EVERY place its name occurs in
    `text` (the extractor reports one span; the name may recur), plus the linker's matches of
    entities the graph already holds (`(start, end, name, type)`)."""
    out: Dict[Tuple[int, int], Mention] = {}
    for e in entities:
        name = e.get("text") or ""
        et = e.get("entity_type")
        if not name or not et or e.get("competing_types"):
            continue
        for mm in re.finditer(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text):
            out.setdefault((mm.start(), mm.end()), Mention(mm.start(), mm.end(), name, et))
    for s, e_, name, et in linked:
        out.setdefault((s, e_), Mention(s, e_, name, et))
    return sorted(out.values(), key=lambda m: (m.start, -m.end))
