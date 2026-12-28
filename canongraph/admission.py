"""Node admission: which spans deserve to be NODES (CanonGraph 2.4).

WHY. Measured on a real memory: 92.8% of 2,306 nodes had no relationship, and the pending queue was
mostly junk — `issue assigned_to team`, `analyst works_at <the company>`, an aggregate row label
("Stalled Renewal deals") typed as an organization. A node is a claim that a THING exists; a role noun,
a plural, a label or a number is not a thing, and a name mentioned once in passing with nothing
said about it is a keyword, not a node. Both kinds crowded out the real graph.

TWO GATES, both deterministic, both about the NAME and its evidence — never about what a document
says about itself:

1. LEXICAL (at extraction time, `reject_reason`) — a finding is not filed at all when its name is
     * a generic role or common noun ("analyst", "team", "issue", "customers", "the company"),
       from a core stoplist plus any pack's `admission.stoplist`;
     * an aggregate or label phrase: its last word is a lowercase plural/aggregate head
       ("Stalled Renewal deals", "Quarter Booked totals") — for types that name proper things;
     * a number or value ("19%", "11% a year", "$4.2M") as a metric's or thing's name;
     * not a proper name at all (no capital anywhere) for a type whose instances are proper names
       (person, organization, place, technology, product, service …).
   The text stays searchable — the chunk is indexed whatever the extractor filed — and the
   report counts what was dropped, by reason. Topics, metrics, tasks, decisions and other kinds
   legitimately named by common nouns keep their lowercase names.

2. SALIENCE (after a batch, `plan`) — an ENGINE-written node (trust `tentative`) with no live
   relationship, no property beyond its name, ONE mention in ONE document, AND a low-salience
   name is DEMOTED with the existing reversible `demotion` marker (actor `policy:admission`).
   Low salience (`low_salience`): a kind named by common nouns (a metric with no value, a topic, a
   task …), an extractor score below 0.9, or a single-word name the extractor was not sure of
   (< 0.97). A multi-word proper name read confidently ("Lantern Street Partners", "Rachel Kim")
   stays a node even when it is mentioned once — measured on the labelled corpus, demoting every
   lone one-off removed seven right nodes for every wrong one. It stays in search, in the
   Library and in its document's mentions; it leaves the graph view. It is PROMOTED back (a
   `promotion` marker, same actor) as soon as it earns a place: an edge, a property, a second
   mention or document, or a person confirming it. A person's own promotion (undo in the activity
   feed) is never overridden. One activity entry per pass: "Kept 214 one-off mentions out of the
   graph (still searchable) · Undo".

CG 2.7 (docs/cg2/GRAPH_REVIEW_R4.md) — measured by hand on 170 nodes of a real 42-document folder,
where 32% of the sampled nodes were junk, a wrong type, an unexplained acronym or a duplicate:

3. JUNK SHAPES join the lexical gate (`junk_shape`): spans across a line break, dates and periods
   read as events, date-field labels, rating/score values, breakdown titles, labels with a rating
   glued on, two names joined by "+", phrases ending in a lowercase common noun, contract-defined
   roles ("Material Customer"), reference numbers, and person spans that are not personal names
   (`person_name_shape` — also applied to a table's Owner/Rep cells, tabular/mapper.py).
4. MEMORY-WIDE EVIDENCE joins the salience gate (`quality_reason`, `MemoryEvidence`): a bare
   (no edge, no property) engine-written node — tentative OR policy-accepted — whose name the
   memory itself shows is not a thing is demoted with the same reversible marker: an acronym no
   document spells out (a place, a metric and a universally known acronym excepted), a table
   column heading, a category value repeated down a table column, an ordinary word the documents
   write in lowercase, a heading in capitals, a software technology or a product/system filed as
   an organization, a country or rating glued to a name the memory holds. A name a table's entity
   column typed is corroborated by its heading and never demoted here. `CG_NODE_QUALITY=off`
   turns part 4 off.

5. DOCUMENT TYPES (cg36, canongraph/doctypes): an ENGINE-written node or edge whose every source
   is a document whose type's route excludes it — a policy or template (search only), a
   collateral's person, a contract's product, a workbook's prose, a transcript's model-read
   relation — is demoted with the same reversible marker (`WHY_DOCTYPE`), and promoted back when a
   person corrects the type (or another source states it). The same predicate
   (`doctypes.profiles.allows`) decides what a fresh extraction files, so an existing memory and a
   re-import agree. `CG_DOCTYPES=off` turns part 5 off; applying it to what is already written is OPT-IN
   (`CG_DOCTYPES_RETRO=on`).
6. PRECISION (cg36, canongraph/precision.py): an ENGINE-written node or edge whose every source is
   an extraction path measured below the bar for automatic writing is demoted the same way
   (`WHY_BELOW_BAR`) — the rule the sweep applies to new findings (`policy.gates_pass`), applied
   to what was written before it — OPT-IN (`CG_PRECISION_RETRO=on`, precision.retro_enabled).
"""
from __future__ import annotations

import os
import re
import sys
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

ACTOR = "policy:admission"

# Types whose instances are PROPER names. A lowercase span of one of these is not a node.
PROPER_TYPES = frozenset({
    "person", "organization", "place", "technology", "product", "service", "repository", "fund",
    "opportunity", "company", "vendor", "customer", "api_endpoint", "paper"})
# Types a common noun may legitimately name ("customer concentration", "gross margin").
COMMON_OK = frozenset({"metric", "topic", "task", "decision", "finding", "risk", "theme", "claim",
                       "feature", "workstream", "method", "result", "obligation", "clause",
                       "goal", "habit", "health_condition", "feedback", "bug", "event", "project",
                       "document", "deadline", "module"})

STOPLIST = frozenset("""
analyst analysts team teams issue issues manager managers management customer customers client
clients user users partner partners vendor vendors supplier suppliers company companies firm firms
organization organizations organisation organisations business businesses board committee staff
employee employees personnel people person founder founders investor investors owner owners
executive executives leadership sales marketing finance engineering operations product products
service services platform platforms system systems project projects program programme report
reports document documents meeting meetings deal deals pipeline market markets industry region
regions headquarters office offices government regulator regulators competitor competitors buyer
buyers seller sellers ceo cfo cto coo cio cmo vp svp evp director directors chairman chair
president head lead leads consultant consultants advisor advisors adviser advisers counsel
contractor contractors developer developers engineer engineers stakeholder stakeholders
shareholder shareholders member members participant participants attendee attendees speaker
speakers interviewer interviewee expert experts respondent respondents author authors reviewer
reviewers sponsor sponsors target targets acquirer bidder bidders lender lenders bank banks
group groups division divisions unit units department departments subsidiary subsidiaries
entity entities account accounts contact contacts lead prospect prospects opportunity
opportunities segment segments category categories total totals subtotal summary overview
breakdown data dataset table sheet row rows column columns value values item items
it they we he she them its their our us
day days week weeks month months year years hour hours minute minutes volume critical high low
medium amount number count rate price cost costs value
ae sdr bdr csm bdm kam
""".split()) | frozenset({
    "the company", "the firm", "the business", "the group", "the team", "the client",
    "the customer", "the target", "the board", "the market", "the platform", "the product",
    "the project", "the deal", "our team", "our company", "their team", "senior management",
    "management team", "leadership team", "sales team", "board of directors", "grand total"})
_STOP = None

# A lowercase last word that marks a label or an aggregate, not a proper name.
AGGREGATE_TAILS = frozenset("""
deals totals total opportunities accounts customers clients items rows values counts count
amounts amount numbers figures metrics summary overview breakdown split rates rate pipeline
bookings wins losses leads prospects segments categories regions markets teams issues tasks
projects services products users sessions orders transactions revenues costs expenses
""".split())

# A first word that is a number or a value: "19%", "$4.2M", "1,200", "3x", "2024". Not "3M" or
# "7-Eleven" (a capital letter or a hyphenated word makes it a name).
_NUMERIC_WORD = re.compile(r"^[-+~≈<>]?(?:[$€£¥]\d[\d,.]*(?:[kKmMbB]|bn|mm)?|\d[\d,.]*(?:%|x|k|bn|mm)?)$")
# Words that make up a TITLE, not a name: "Former Executive", "Senior Vice President".
ROLE_WORDS = frozenset("""
former ex senior junior chief executive executives officer officers vice president director
directors managing manager head lead principal associate partner partners interim acting deputy
assistant general regional global group founder founders co cofounder chair chairman chairwoman
member members board advisor adviser consultant analyst engineer staff employee team of the and
ceo cfo cto coo cio cmo cro cpo ciso vp svp evp md
""".split())
_DETERMINER = re.compile(r"^(?:the|a|an|this|that|these|those|our|their|its|his|her|my|your)\s+",
                         re.IGNORECASE)


def enabled() -> bool:
    return (os.getenv("CG_ADMISSION") or "on").strip().lower() not in ("0", "off", "false", "no")


def _stoplist() -> frozenset:
    """The core stoplist plus every bundled pack's `admission.stoplist` (lowercased)."""
    global _STOP
    if _STOP is None:
        extra: Set[str] = set()
        try:
            from . import packs
            for n in packs.available():
                for w in ((packs.load(n).get("admission") or {}).get("stoplist") or []):
                    extra.add(" ".join(str(w).casefold().split()))
        except Exception:  # noqa: BLE001 - the core list stands alone
            pass
        _STOP = STOPLIST | frozenset(extra)
    return _STOP


def _has_capital(text: str) -> bool:
    from .spotter import looks_like_a_name
    return looks_like_a_name(text)


def reject_reason(entity_type: str, name: str) -> Optional[str]:
    """Why a span named `name` of `entity_type` must not become a node — or None to admit it."""
    if not enabled():
        return None
    n = " ".join(str(name or "").split())
    low = n.casefold()
    if not n or not any(c.isalpha() for c in n):
        return "not a name: no letters"
    stop = _stoplist()
    if low in stop or _DETERMINER.sub("", low) in stop:
        return "a generic role or common noun"
    if entity_type in PROPER_TYPES or entity_type == "metric":
        words = n.split()
        if _NUMERIC_WORD.match(words[0].rstrip(",.;:")) and not any(
                w[:1].isupper() for w in words[1:]):
            return "a number or value, not a name"
    if entity_type in PROPER_TYPES:
        words = n.split()
        last = words[-1].strip("\"'()[]{}.,;:!?")
        if len(words) > 1 and last and last.islower() and last.casefold() in AGGREGATE_TAILS:
            return "an aggregate or label phrase"
        if _DETERMINER.match(n) and not any(w[:1].isupper() for w in words[1:]):
            return "a common noun with a determiner"
        if not _has_capital(n):
            return "not a proper name"
        if entity_type == "person" and any(c.isdigit() for c in n):
            return "not a personal name"
        if entity_type == "person" and all(w.casefold().strip(".,") in ROLE_WORDS for w in words):
            return "a title, not a personal name"
    # CG 2.7 (docs/cg2/GRAPH_REVIEW_R4.md): the junk-span shapes the hand review found
    return junk_shape(entity_type, name)


# ── CG 2.7: junk-span shapes (measured on a real 42-document folder, docs/cg2/GRAPH_REVIEW_R4.md)

# A lowercase last word that still ends a real name: a legal form, a particle.
_LOWER_TAIL_OK = frozenset("""
plc ltd ltd. limited inc inc. llc llp lp gmbh ag sa s.a. bv b.v. nv n.v. co co. corp corp. spa
s.p.a. srl s.r.l. pte pty as a.s. a/s ab oy kk sdn bhd bhd. se asa oyj kg
de da do dos das del della di du la le van von der den y e und et al
""".split())
# Types a prose span of which, ending in a lowercase common noun, is a phrase and not a name
# ("Vessel data providers", "QRX team"). Places are left out ("British
# Virgin islands" is a misspelt real place), and so are row identifiers (an opportunity's name is
# whatever the pipeline calls it).
_TAIL_TYPES = frozenset({"person", "organization", "company", "vendor", "customer", "fund"})
# A rating read off a scorecard glued onto its label ("Security & Compliance Medium",
# "SecurityLow"): a cell pair, not a thing.
_GLUED_RATING = re.compile(r"[a-z](?:Low|Medium|High|Critical|Moderate|Minimal|Severe)$")
_RATING_WORD = frozenset({"low", "medium", "high", "critical", "moderate", "minimal", "severe"})
# A document/matter reference: a run of 5+ digits ("REF/004417731.2 21 No.").
_LONG_NUMBER = re.compile(r"\d{5,}")
# Words that make a person-typed span a THING: common-noun endings and team/queue words.
# Deliberately about endings personal names do not have ("Harbor Migrations", "Sales Operations").
_NOUN_ENDING = re.compile(r"(?:tions|sions|ments|ities|ware|ology|ologies|ships|ists)$|"
                          r"(?:tion|sion|ment|ness)$(?<=\w{8})", re.IGNORECASE)
_NOT_PERSON_WORDS = frozenset("""
team teams desk ops operations support sales admin administrator queue bot system systems group
department dept office unit division services service solutions migrations migration company
limited ltd inc llc plc gmbh corp corporation bank capital partners holdings global international
unassigned tbd tbc account accounts channel channels marketing finance legal hr it
""".split())


def person_name_shape(name: str) -> Optional[str]:
    """Why `name` cannot be a PERSON's name — or None when it reads as one. A personal name is
    1-5 words, each capitalised (or an initial), none a common-noun ending ("Migrations",
    "Operations", "Procurement") or a team/queue word ("Desk", "Support") or an organization word
    ("Bank", "Ltd"). Endings surnames share (-ers, -ings, -ence: Rogers, Hastings, Florence) are
    deliberately NOT on the list, and a singular -tion/-ment/-ness needs 8+ letters (Clement)."""
    words = [w.strip("\"'()[]{}.,;:!?") for w in str(name or "").split()]
    words = [w for w in words if w]
    if not words or len(words) > 5:
        return "not a personal name"
    for i, w in enumerate(words):
        low = w.casefold()
        if low in _NOT_PERSON_WORDS:
            return "a team, product or organization word in a person's name"
        if not (w[:1].isupper() or (len(w) <= 2 and w[:1].isalpha())):
            return "not a personal name"
        if len(w) >= 6 and _NOUN_ENDING.search(w):
            return "a common noun, not a personal name"
    return None


_PERIOD_TOKEN = re.compile(
    r"^(?:q[1-4]|h[12]|fy\s?\d{2,4}|cy\d{2,4}|(?:19|20)\d{2}(?:-\d{2})?|\d{1,2}|ytd|qtd|mtd|ltm|ttm|"
    r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|week|w\d{1,2}|"
    r"q[1-4]fy\d{2,4}|fy\d{2,4}q[1-4]|early|mid|late|end|start|of|to|and|–|-)$", re.IGNORECASE)
_VALUE_WORD = re.compile(r"^[-+~≈<>]?[$€£¥]?\d[\d,.]*(?:[kKmMbB]|bn|mm|%|x)?(?:[-–]\d[\d,.]*"
                         r"(?:[kKmMbB]|bn|mm|%|x)?)?$")
_UNITS = frozenset({"usd", "eur", "gbp", "jpy", "chf", "aud", "sgd", "cad", "k", "m", "bn", "mm",
                    "%", "pct", "days", "day", "weeks", "months", "years", "hours", "ms", "gb",
                    "tb", "mb", "users", "seats", "ships", "vessels"})
# A role a contract capitalises as a defined term ("Material Customer", "Material Suppliers"):
# not an organization's name.
_ROLE_TAILS = frozenset({"customer", "customers", "supplier", "suppliers", "agent", "agents",
                         "buyer", "buyers", "seller", "sellers", "party", "parties", "contract",
                         "contracts", "provider", "providers", "licensee", "licensor",
                         "counterparty", "counterparties", "guarantor", "borrower", "lender"})
_RATING_VALUE = re.compile(r"^(?:low|medium|high|critical|moderate|minimal|severe)"
                           r"(?:\s*\(\d+\))?$", re.IGNORECASE)


def junk_shape(entity_type: str, name: str) -> Optional[str]:
    """CG 2.7 — the shapes a hand review of 170 nodes of a real folder found to be extraction
    noise, not things (docs/cg2/GRAPH_REVIEW_R4.md). A pure function of the NAME, for prose
    findings (the text stays searchable):

      * a span across a line break — two slide/table labels glued ("Marlowe\\nKestrel") — any type
        but a document (a title may wrap);
      * a date or period read as an EVENT ("June 2026", "Q1 FY26"), or a date field's label
        ("Close Date", "Expiry date");
      * a score or rating value ("Critical (1)", "Medium"), a number with a unit ("500 USD");
      * a breakdown title as a METRIC ("Win Rates by Segment");
      * for proper-name types: a label with a rating glued on ("Security & Compliance Medium",
        "SecurityLow"), two names joined by " + ", a phrase ending in a lowercase common noun
        ("Vessel data providers", "QRX team"), a contract's defined role ("Material Customer"), a
        reference number ("REF/004417731.2"), and a person-typed span that is not a personal
        name (`person_name_shape`)."""
    raw = str(name or "")
    n = " ".join(raw.split())
    if not n:
        return None
    if "\n" in raw.strip() and entity_type != "document":
        return "a span across lines: labels glued together"
    words = n.split()
    low_words = [w.casefold().strip(",.;:()") for w in words]
    if _RATING_VALUE.match(n):
        return "a rating value, not a thing"
    if _NUMERIC_WORD.match(words[0].rstrip(",.;:")) and len(words) > 1 \
            and all(w in _UNITS for w in low_words[1:]):
        return "a number or value, not a name"
    # CG 2.8: a range of values ("35K to 45K USD", "10–20%")
    if _VALUE_WORD.match(words[0]) and len(words) > 1 and all(
            _VALUE_WORD.match(w) or w in _UNITS or w in ("to", "-", "–", "and")
            for w in low_words[1:]):
        return "a number or value, not a name"
    if entity_type == "event":
        if all(_PERIOD_TOKEN.match(w) for w in re.split(r"[\s/,]+", n) if w):
            return "a date or period, not an event"
        if len(words) > 1 and low_words[-1] in ("date", "dates"):
            return "a date field's label, not an event"
    if entity_type == "metric" and len(words) > 2 and " by " in f" {n.casefold()} ":
        return "a breakdown title, not a metric"
    if entity_type not in PROPER_TYPES:
        return None
    last = words[-1].strip("\"'()[]{}.,;:!?")
    if entity_type != "opportunity" and (
            (len(words) > 1 and last.casefold() in _RATING_WORD)
            or _GLUED_RATING.search(n)):
        return "a label with a rating value"
    if " + " in f" {n} " or n.startswith("+ ") or n.endswith(" +"):
        return "two names joined, not one name"
    if entity_type in _TAIL_TYPES and len(words) > 1 and last and last.islower() \
            and last.isalpha() and last.casefold() not in _LOWER_TAIL_OK:
        return "a phrase ending in a common noun"
    if entity_type in _TAIL_TYPES and entity_type != "person" and len(words) > 1 \
            and last.casefold() in _ROLE_TAILS \
            and all(w[:1].isupper() and not w.isupper() for w in words):
        return "a defined role (a contract's capitalised term), not a name"
    if entity_type != "opportunity" and _LONG_NUMBER.search(n):
        return "a reference number, not a name"
    if entity_type == "person":
        why = person_name_shape(n)
        if why:
            return why
    return None


def filter_found(found: Dict[str, Any], counts: Dict[str, int]) -> Dict[str, Any]:
    """The spotter's findings for one chunk with rejected entities — and every relation that has a
    rejected endpoint — removed. `counts` is incremented per reason."""
    if not enabled():
        return found
    keep, dropped = [], set()
    for e in found.get("entities") or []:
        why = reject_reason(e.get("entity_type"), e.get("text"))
        if why:
            counts[why] = counts.get(why, 0) + 1
            dropped.add((e.get("start"), e.get("end")))
        else:
            keep.append(e)
    rels = []
    kept_spans = {(e.get("start"), e.get("end"), e.get("entity_type")) for e in keep}
    kept_names = {(" ".join(str(e.get("text") or "").split()).casefold(), e.get("entity_type"))
                  for e in keep}
    for r in found.get("relations") or []:
        h, t = r.get("head") or {}, r.get("tail") or {}
        bad = None
        for end, typ in ((h, r.get("from_type")), (t, r.get("to_type"))):
            if generic_endpoint(typ, end.get("text"), (end.get("start"), end.get("end"), typ)
                                in kept_spans or (" ".join(str(end.get("text") or "").split())
                                                  .casefold(), typ) in kept_names):
                bad = "a generic-noun endpoint"
                break
        if bad:
            counts["relation: " + bad] = counts.get("relation: " + bad, 0) + 1
            continue
        if _same_name(h.get("text"), t.get("text")):
            counts["relation: a thing related to itself"] = counts.get(
                "relation: a thing related to itself", 0) + 1
            continue
        for end, typ in ((h, r.get("from_type")), (t, r.get("to_type"))):
            if (end.get("start"), end.get("end")) in dropped:
                bad = "an endpoint is not a name"
                break
            why = reject_reason(typ, end.get("text")) if typ else None
            if why:
                bad = why
                break
        if bad:
            counts["relation: " + bad] = counts.get("relation: " + bad, 0) + 1
        else:
            rels.append(r)
    return {**found, "entities": keep, "relations": rels}


def generic_endpoint(entity_type: Optional[str], text: Optional[str],
                     found_as_entity: bool = False) -> bool:
    """cg34 — is a RELATION endpoint a generic noun phrase ("widgets", "open sky", "governance",
    "safeguards"), not a thing the graph could hold? No capital letter and no digit anywhere.
    Measured on a real memory: of 831 endpoints of waiting edges, the lowercase ones were common
    nouns throughout. Kept only when the entity pass ALSO read the same span (or name) as an
    entity of that type in the chunk and the type is one a common noun may name (a metric "gross
    margin", a topic) — then the edge is about a thing the memory files anyway."""
    if not enabled():
        return False
    n = " ".join(str(text or "").split())
    if not n or any(c.isupper() or c.isdigit() for c in n):
        return False
    return not (found_as_entity and (entity_type or "") in COMMON_OK)


def _same_name(a, b) -> bool:
    """"Northwind" and "Northwind’s" name one thing: an edge between them is a self-relation."""
    def k(x):
        x = " ".join(str(x or "").split()).casefold()
        return re.sub(r"(?:'s|’s|'|’)$", "", x)
    return bool(a) and k(a) == k(b)


# ── 2. salience ─────────────────────────────────────────────────────────────────────────────

def _target(row: Dict[str, Any]) -> Dict[str, Any]:
    if row.get("_target"):
        return dict(row["_target"])
    return {"type": "entity", "entity_type": row["entity_type"], "key": row["natural_key"],
            "natural_key": row["natural_key"]}


LOW_SCORE = 0.9
SINGLE_WORD_SCORE = 0.97


def low_salience(entity_type: str, name: str, score: Optional[float]) -> bool:
    """Is this name weak evidence of a THING (see the module docstring)? `score` is the best
    extractor score any finding gave it (None: not a scored extractor's finding)."""
    if entity_type not in PROPER_TYPES:
        return True
    if score is None:
        return False
    if score < LOW_SCORE:
        return True
    return len(str(name or "").split()) == 1 and score < SINGLE_WORD_SCORE


def _findings_index(fold, store=None) -> Tuple[Dict[Tuple[str, str], float],
                                                 Dict[Tuple[str, str], Set[str]]]:
    """`(scores, extractors)` keyed by (CURRENT type name, folded name): the best extractor score
    any finding gave the node, and which extractors (gliner2 / table / pattern / model / agent)
    filed it. A proposal names the type it was filed under, so its type is mapped through the
    schema's renames."""
    rp = None
    if store is not None:
        try:
            from .schema_log import plan_for
            rp = plan_for(store)
            rp = None if rp.trivial else rp
        except Exception:  # noqa: BLE001
            rp = None
    scores: Dict[Tuple[str, str], float] = {}
    extractors: Dict[Tuple[str, str], Set[str]] = {}
    for p in fold.proposals.values():
        ch = p.get("change") or {}
        if ch.get("kind") != "entity":
            continue
        et = ch.get("entity_type")
        if rp is not None:
            et = rp.type_name(et, rp._segment(p.get("event_id")))
        k = (et, " ".join(str(ch.get("entity_key") or "").split()).casefold())
        sig = p.get("signals") or {}
        extractors.setdefault(k, set()).add(
            sig.get("extractor") or ("gliner2" if isinstance(p.get("score"), (int, float))
                                     else "agent"))
        sc = p.get("score")
        if isinstance(sc, (int, float)):
            scores[k] = max(scores.get(k, 0.0), float(sc))
    return scores, extractors


def _best_scores(fold, store=None) -> Dict[Tuple[str, str], float]:
    return _findings_index(fold, store)[0]


def plan(store, fold=None) -> Dict[str, List[Dict[str, Any]]]:
    """`{demote: [entity rows], promote: [entity rows]}` — what the salience gate calls for now.

    Deterministic over the projections and the log. Demote: live, `tentative` (engine-written,
    unreviewed), no live edge, no property beyond `name`, and EITHER one mention chunk in one
    document with a low-salience name (CG 2.4) OR — CG 2.7, `quality_reason`, for `tentative` or
    `auto` (policy-accepted) nodes — a name the memory itself shows is not a thing: an acronym it never expands, a table column heading, or a common
    word it writes in lowercase. Not already demoted. Promote: demoted BY THIS GATE (the latest
    marker is ours) and no longer all of those. Never touches a node a person demoted/distrusted,
    or one a person promoted back. Each demotion row carries `_why` (its marker's reason)."""
    from .autonomy import logfold, trust as _trust
    fold = fold or logfold.cached(store)
    ti = _trust.index(store)
    ents = store.query("SELECT entity_id, entity_type, natural_key, properties, demoted "
                       "FROM entity")
    deg: Dict[str, int] = {}
    for r in store.query("SELECT from_entity_id a, to_entity_id b FROM relationship "
                         "WHERE demoted = 0"):
        deg[r["a"]] = deg.get(r["a"], 0) + 1
        deg[r["b"]] = deg.get(r["b"], 0) + 1
    chunks: Dict[str, Set[str]] = {}
    docs: Dict[str, Set[str]] = {}
    for r in store.query("SELECT entity_id, chunk_id, doc_id FROM mention"):
        chunks.setdefault(r["entity_id"], set()).add(r["chunk_id"])
        docs.setdefault(r["entity_id"], set()).add(r["doc_id"])
    last = latest_markers(store)
    scores, extractors = _findings_index(fold, store)
    evidence = MemoryEvidence(store) if quality_enabled() else None
    live_names: Set[str] = set()
    if evidence is not None:
        import json as _j
        for e in ents:
            if not e["demoted"]:
                p_ = e["properties"]
                p_ = _j.loads(p_) if isinstance(p_, str) else (p_ or {})
                live_names.add(" ".join(str(p_.get("name") or e["natural_key"]).split())
                               .casefold())
    demote, promote = [], []
    import json as _json
    dt = DocTypeGate.build(store, fold)
    # CG 2.8 (canongraph/products.py): names the memory now holds as a PRODUCT
    product_names: Set[str] = set()
    product_keys: Dict[str, Tuple[str, str]] = {}
    product_count: Dict[str, int] = {}
    for e in ents:
        if e["entity_type"] == "product" and not e["demoted"]:
            p_ = e["properties"]
            try:
                p_ = _json.loads(p_) if isinstance(p_, str) else (p_ or {})
            except ValueError:
                p_ = {}
            pn = " ".join(str(p_.get("name") or e["natural_key"]).split()).casefold()
            product_names.add(pn)
            product_keys.setdefault(pn, (e["entity_type"], str(e["natural_key"])))
            product_count[pn] = product_count.get(pn, 0) + 1
    for e in ents:
        eid = e["entity_id"]
        props = e["properties"]
        if isinstance(props, str):
            try:
                props = _json.loads(props)
            except ValueError:
                props = {}
        filled = [k for k, v in (props or {}).items() if k != "name" and v not in (None, "", [], {})]
        t = ti.entity(eid)
        name = (props or {}).get("name") or e["natural_key"]
        fk = (e["entity_type"], " ".join(str(name).split()).casefold())
        sc = scores.get(fk)
        bare = not deg.get(eid) and not filled
        why = None
        if bare and t == "tentative" and len(chunks.get(eid, ())) <= 1 and len(docs.get(eid, ())) <= 1 \
                and low_salience(e["entity_type"], name, sc):
            why = ONE_OFF
        elif product_names and e["entity_type"] in ("organization", "project") \
                and t in ENGINE_TRUST and fk[1] in product_names \
                and "table" not in (extractors.get(fk) or set()):
            # the same name, now filed as a product: the organization reading was the wrong type
            why = WHY_RETYPED
        elif bare and t in ENGINE_TRUST and evidence is not None:
            why = quality_reason(e["entity_type"], name, extractors.get(fk) or set(), evidence,
                                 live_names)
        if not why and t in ENGINE_TRUST and dt is not None:
            why = dt.excluded("entity", [e["entity_type"]], ti.entities.get(eid) or [])
        mk = last.get((e["entity_type"], str(e["natural_key"])))
        ours = bool(mk) and mk["kind"] == "demotion" and mk["actor"] == ACTOR
        person_promoted = bool(mk) and mk["kind"] == "promotion" and mk["actor"] != ACTOR
        if why and not e["demoted"] and not person_promoted:
            row = {**e, "_why": why}
            if why == WHY_RETYPED and product_count.get(fk[1]) == 1:
                # A3b: its provenance follows (retype_carry) — only to a name ONE live product holds;
                # two owners' products sharing a name is ambiguous, so nothing is carried
                row["_carry_to"] = product_keys[fk[1]]
            demote.append(row)
        elif not why and e["demoted"] and ours:
            promote.append(e)
    if dt is not None:
        d2, p2 = dt.edges(store, ti, last)
        demote.extend(d2)
        promote.extend(p2)
    return {"demote": demote, "promote": promote}


def doctypes_retro_enabled() -> bool:
    """Part 5 on what is ALREADY written is OPT-IN (`CG_DOCTYPES_RETRO=on`), like part 6: an
    existing memory keeps its facts on upgrade; a fresh extraction is routed either way."""
    return (os.getenv("CG_DOCTYPES_RETRO") or "off").strip().lower() in ("1", "on", "true", "yes")


class DocTypeGate:
    """cg36 part 5: is a fact excluded by the routes of EVERY document that states it?"""

    def __init__(self, fold, types: Dict[str, Dict[str, Any]], routes: bool = True):
        self.fold = fold
        self.types = types
        self.routes = routes

    @classmethod
    def build(cls, store, fold) -> "Optional[DocTypeGate]":
        try:
            from .doctypes import fold as _dtf, service as _dts
            from . import precision as _pr
            routes = _dts.enabled() and doctypes_retro_enabled()
            if not routes and not _pr.retro_enabled():
                return None
            return cls(fold, _dtf.types(store), routes=routes)
        except Exception:  # noqa: BLE001 - typing decorates; it never blocks the gate
            return None

    def excluded(self, kind: str, types: Sequence[Optional[str]], sources: List[Dict],
                 rel_key: Optional[str] = None) -> Optional[str]:
        """WHY_DOCTYPE / WHY_BELOW_BAR when NO source may put this fact in the graph by itself:
        each is excluded by its document's route, or (cg36 part 6) is an extraction path whose
        measured precision is below the bar (canongraph/precision.py). None otherwise."""
        from .doctypes import profiles as P
        from . import precision as PR
        if not sources:
            return None
        seen, by_route = False, True
        for src in sources:
            if src.get("trust") not in ENGINE_TRUST:
                return None                     # a person's or an agent's fact: never excluded
            prop = self.fold.proposals.get(src.get("proposal_id")) or {}
            ex = (prop.get("signals") or {}).get("extractor") or (
                "gliner2" if isinstance(prop.get("score"), (int, float)) else "agent")
            for d in src.get("doc_ids") or []:
                t = self.types.get(d)
                if t is None:
                    return None                 # a source we cannot type: keep
                seen = True
                tabs = bool(t.get("has_tables"))
                if self.routes and not all(P.allows(t.get("type"), kind, P.type_class(ty), ex,
                                                    tabs) for ty in types):
                    continue
                by_route = False
                what = rel_key if kind == "relationship" else P.type_class(types[0])
                if not PR.retro_enabled() or \
                        PR.verdict(ex, kind, str(what or ""), PR.where_of(t))["cleared"]:
                    return None
        if not seen:
            return None
        return WHY_DOCTYPE if by_route else WHY_BELOW_BAR

    def edges(self, store, ti, last) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """(demote, promote) relationship rows (with `_target`) under part 5."""
        ents = {r["entity_id"]: r for r in store.query(
            "SELECT entity_id, entity_type, natural_key FROM entity")}
        demote, promote = [], []
        for r in store.query("SELECT rel_key, from_entity_id, to_entity_id, demoted "
                             "FROM relationship"):
            a, b = ents.get(r["from_entity_id"]), ents.get(r["to_entity_id"])
            if not a or not b:
                continue
            tgt = {"type": "relationship", "rel_key": r["rel_key"],
                   "from_type": a["entity_type"], "from_key": a["natural_key"],
                   "from_natural_key": a["natural_key"], "to_type": b["entity_type"],
                   "to_key": b["natural_key"], "to_natural_key": b["natural_key"]}
            mk = last.get(marker_key(tgt))
            ours = bool(mk) and mk["kind"] == "demotion" and mk["actor"] == ACTOR and \
                mk.get("reason") in (WHY_DOCTYPE, WHY_BELOW_BAR)
            person = bool(mk) and mk["actor"] != ACTOR
            srcs = ti.rels.get((r["rel_key"], r["from_entity_id"], r["to_entity_id"])) or []
            ex = self.excluded("relationship", [a["entity_type"], b["entity_type"]], srcs,
                               r["rel_key"])
            row = {"_target": tgt, "_why": ex or WHY_DOCTYPE, "entity_type": "relationship",
                   "natural_key": r["rel_key"]}
            if ex and not r["demoted"] and not person:
                demote.append(row)
            elif not ex and r["demoted"] and ours:
                promote.append(row)
        return demote, promote


# ── 3. what the MEMORY says about a name (CG 2.7) ───────────────────────────────────────────
#
# Three questions the extractor cannot answer from one chunk, answered from the whole memory:
#   * is this acronym EXPANDED anywhere ("Northern Vessel Reporting Service (NVRS)")?
#   * is this name a table COLUMN HEADING ("Close Date", "Qualified Date")?
#   * does the memory write this single word in LOWERCASE as an ordinary word ("freight")?
# Each answer only ever DEMOTES a bare, engine-written, unconnected node (reversible, one activity
# entry, promoted back the moment it earns an edge, a property or a person's confirmation).

# Engine-written trust tiers the memory-wide rules may demote: unreviewed, or accepted by the
# policy on repetition alone. A person's (`confirmed`) or an agent's (`agent`) fact is never touched.
ENGINE_TRUST = frozenset({"tentative", "auto"})
ONE_OFF = "a one-off mention: no relationship, no property, one passage"
WHY_ACRONYM = "an acronym the documents never spell out, with nothing said about it"
WHY_HEADING = "a table column heading, not a thing"
WHY_COMMON = "an ordinary word the documents also write in lowercase"
WHY_CATEGORY = "a category value repeated down a table column, not a thing"
WHY_TECH = "a software technology, not an organization"
WHY_HEADING_CAPS = "a heading in capitals made of ordinary words, not a name"
WHY_PRODUCT = "a product or system, not an organization"
WHY_GLUED = "a country or rating and a name from two cells, glued"
WHY_RETYPED = "filed again as a product or system — the organization reading was the wrong type"
WHY_DOCTYPE = ("found only in documents of a kind not read for this (a policy or template, or "
               "outside what that kind of document is read for) — still searchable")
WHY_BELOW_BAR = ("written by an extraction path measured below the precision bar for automatic "
                 "writing — kept out of the graph until a person or the curator confirms it; "
                 "still searchable")
# The last word of a PRODUCT or SYSTEM name, not a company's ("Kestrel API", "Atlas Platform").
_PRODUCT_TAILS = frozenset({"api", "apis", "sdk", "platform", "module", "modules", "suite", "app",
                            "portal", "dashboard", "infrastructure", "stack", "engine"})


def quality_enabled() -> bool:
    return (os.getenv("CG_NODE_QUALITY") or "on").strip().lower() not in ("0", "off", "false",
                                                                           "no")


_ACRONYM = re.compile(r"^[A-Z][A-Z0-9&/.\-]{1,7}s?$")
# words skipped inside an expansion: "Department of Homeland Security", "Profit and Loss"
_CONNECTORS = frozenset({"of", "and", "&", "for", "the", "de", "du", "des", "la", "le", "on",
                         "in", "to", "a", "an", "und", "y"})
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'’\-]*|&")


def acronym_letters(name: str) -> Optional[str]:
    """"NVRS" -> "NVRS", "CI/CD" -> "CICD", "ETAs" -> "ETA", "L&T" -> "LT"; None when `name` is not
    an acronym (a single all-capital token of 2-8 letters, a plural `s` allowed)."""
    n = str(name or "").strip()
    if " " in n or not _ACRONYM.match(n):
        return None
    core = n[:-1] if n.endswith("s") and n[:-1].isupper() else n
    letters = "".join(c for c in core if c.isalpha())
    if not (2 <= len(letters) <= 8) or not letters.isupper():
        return None
    return letters


def initialisms(text: str) -> Set[str]:
    """Every initialism a run of capitalised words in `text` spells: "Northern Vessel Reporting
    Service" -> {"NV", "NVR", "NVRS", "VR", "VRS", "RS"} (connectors skipped inside a run), and
    a CamelCase word's capitals ("HarborTraffic" -> "HT"). All-capital words do not count: an
    acronym is not its own expansion."""
    out: Set[str] = set()
    run: List[str] = []

    def flush():
        caps = [w for w in run if w]
        for i in range(len(caps)):
            acc = ""
            for j in range(i, min(len(caps), i + 8)):
                acc += caps[j]
                if len(acc) >= 2:
                    out.add(acc)
        run.clear()

    for m in _WORD_RE.finditer(text or ""):
        w = m.group(0)
        if w[:1].isupper() and not w.isupper():
            caps = "".join(c for c in w if c.isupper())
            run.append(caps if len(caps) > 1 else w[0])
            if len(caps) > 1:
                out.add(caps)
        elif w.casefold() in _CONNECTORS and run:
            continue
        else:
            flush()
    flush()
    return out


class MemoryEvidence:
    """What the memory's own documents and tables say about names — computed once per pass,
    per-document parts cached by (doc_id, text length) across passes."""

    _CACHE: Dict[Tuple[str, str, int], Tuple[Set[str], Dict[str, int]]] = {}

    def __init__(self, store):
        self.initialisms: Set[str] = set()
        self.lower: Dict[str, int] = {}
        self.headings: Set[str] = set()
        self.categories: Set[str] = set()
        # cg263: one document's text at a time (`iter_document_texts`), not the whole set in a
        # list: the per-document parts below are all that is kept. Same documents, same order.
        try:
            it = getattr(store, "iter_document_texts", None)
            docs = it() if it is not None else (
                (d.get("doc_id"), d.get("text")) for d in store.current_documents())
            docs = iter(docs)
        except Exception:  # noqa: BLE001
            docs = iter(())
        root = str(getattr(store, "path", "") or id(store))
        while True:
            try:
                did, text = next(docs)
            except StopIteration:
                break
            except Exception:  # noqa: BLE001 - as `current_documents()` failing: no documents
                break
            text = text or ""
            key = (root, did or "", len(text))
            got = self._CACHE.get(key)
            if got is None:
                got = (initialisms(text), _lowercase_counts(text))
                if len(self._CACHE) > 4096:
                    self._CACHE.clear()
                self._CACHE[key] = got
            self.initialisms |= got[0]
            for w, c in got[1].items():
                self.lower[w] = self.lower.get(w, 0) + c
        try:
            import json as _json
            from .tabular.mapper import ENTITY_HEADERS, _lookup, norm_header
            for r in store.query("SELECT sql_name, columns FROM table_catalog"):
                cols = r["columns"]
                cols = _json.loads(cols) if isinstance(cols, str) else (cols or [])
                for c in cols:
                    h = norm_header(c.get("label") or c.get("name") or "")
                    if h:
                        self.headings.add(h)
                    # A TEXT column that is not an entity column (Stage, Type, Segment …): a value
                    # it repeats down 3+ rows is a CATEGORY ("Existing Business", "Closed Won").
                    if c.get("type") != "TEXT" or _lookup(h, ENTITY_HEADERS) is not None:
                        continue
                    self.categories |= _repeated_values(store, r["sql_name"], c.get("name"))
        except Exception:  # noqa: BLE001 - a store without tables
            pass

    def expanded(self, letters: str) -> bool:
        return letters in self.initialisms

    def is_heading(self, name: str) -> bool:
        from .tabular.mapper import norm_header
        return norm_header(name) in self.headings

    def lowercase_uses(self, word: str) -> int:
        return self.lower.get(word.casefold(), 0)

    def is_category(self, name: str) -> bool:
        return " ".join(str(name or "").split()).casefold() in self.categories


_SQL_IDENT = re.compile(r"^[a-z][a-z0-9_]{0,80}$")
CATEGORY_MIN_ROWS = 3


def _repeated_values(store, sql_name: str, col: str) -> Set[str]:
    """Folded values of one table column that repeat down CATEGORY_MIN_ROWS+ rows. The table and
    column names are validated identifiers (tabular.model.validate_payload); checked again here
    because they are interpolated."""
    if not (isinstance(sql_name, str) and sql_name.startswith("xt_") and _SQL_IDENT.match(sql_name)
            and isinstance(col, str) and _SQL_IDENT.match(col)):
        return set()
    try:
        rows = store.query(f'SELECT "{col}" v, COUNT(*) n FROM "{sql_name}" GROUP BY "{col}" '
                           f"HAVING COUNT(*) >= ?", (CATEGORY_MIN_ROWS,))
    except Exception:  # noqa: BLE001 - the table was not materialized here
        return set()
    return {" ".join(str(r["v"]).split()).casefold() for r in rows
            if isinstance(r["v"], str) and r["v"].strip()}


# a lowercase word in running text — not part of a URL, an e-mail address or a file name
_LOWER_WORD = re.compile(r"(?<![\w'’\-./@:])[a-z]{3,}(?![\w'’\-@]|\.\w|/|:)")


def _lowercase_counts(text: str) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for m in _LOWER_WORD.finditer(text or ""):
        w = sys.intern(m.group(0))      # cg263: one string per word across documents, not one each
        out[w] = out.get(w, 0) + 1
    return out


COMMON_MIN_LOWER = 3


def quality_reason(entity_type: str, name: str, extractors: Set[str],
                   ev: "MemoryEvidence", names: Optional[Set[str]] = None) -> Optional[str]:
    """Why a BARE engine-written node (no edge, no property, tentative) should leave the graph
    view, judged against the whole memory — or None. A name a table's entity column typed (its
    heading says what it is) is corroborated and never demoted here."""
    if "table" in extractors or not extractors:
        return None
    n = " ".join(str(name or "").split())
    from .gazetteer import is_known_acronym, is_place, is_technology
    if entity_type == "organization" and is_technology(n):
        return WHY_TECH
    words = n.split()
    if entity_type == "organization" and len(words) > 1 \
            and words[-1].casefold() in _PRODUCT_TAILS:
        return WHY_PRODUCT
    if entity_type in PROPER_TYPES and names and len(words) > 2:
        # "Australia <an organization the memory holds>": a Country cell and a Registrant cell
        # read as one span. The rest must be a name the memory already holds, of 2+ words.
        for k in (1, 2):
            head, rest = " ".join(words[:k]), " ".join(words[k:])
            if (is_place(head) or head.casefold() in _RATING_WORD) \
                    and len(rest.split()) >= 2 and rest.casefold() in names:
                return WHY_GLUED
    if entity_type not in ("dataset", "document") and ev.is_category(n):
        return WHY_CATEGORY
    letters = acronym_letters(n)
    # a technology, product or service is routinely NAMED by its acronym (AWS, EKS, SQL)
    if letters is not None and entity_type not in ("metric", "dataset", "document", "place",
                                                   "technology", "product", "service") \
            and not is_place(n) and not is_known_acronym(n):
        if not ev.expanded(letters):
            return WHY_ACRONYM
        return None
    if entity_type not in ("metric", "dataset") and ev.is_heading(n):
        return WHY_HEADING
    if entity_type in PROPER_TYPES and len(words) == 1 and words[0][:1].isupper() \
            and words[0][1:].islower() and words[0].isalpha() \
            and ev.lowercase_uses(words[0]) >= COMMON_MIN_LOWER:
        return WHY_COMMON
    # A slide heading in capitals ("OPEN PIPELINE", "KEY COMPETITORS"): two or more words, each an
    # ordinary word of 4+ letters the documents also write in lowercase. (A short all-capital
    # token is an acronym, judged above; a name in a table cell never reaches here.)
    alpha = [w for w in words if w.isalpha()]
    if entity_type in PROPER_TYPES and len(words) >= 2 and len(alpha) == len(words) \
            and all(w.isupper() and len(w) >= 4 for w in words) \
            and all(ev.lowercase_uses(w) >= COMMON_MIN_LOWER for w in words):
        return WHY_HEADING_CAPS
    return None


def marker_key(tg: Dict[str, Any]) -> Optional[Tuple]:
    """The identity a demotion/promotion target names: (entity_type, natural_key) for an entity,
    ("rel", rel_key, from_type, from_natural_key, to_type, to_natural_key) for an edge."""
    if tg.get("type") == "entity":
        return (tg.get("entity_type"), str(tg.get("natural_key") or tg.get("key")))
    if tg.get("type") == "relationship":
        return ("rel", tg.get("rel_key"), tg.get("from_type"),
                str(tg.get("from_natural_key") or tg.get("from_key")), tg.get("to_type"),
                str(tg.get("to_natural_key") or tg.get("to_key")))
    return None


def latest_markers(store) -> Dict[Tuple, Dict[str, Any]]:
    """{marker_key: {kind, actor, event_id}} — the latest demotion/promotion marker per entity or
    relationship target, read from the log."""
    out: Dict[Tuple, Dict[str, Any]] = {}
    for ev in _marker_events(store):
        key = marker_key((ev.get("payload") or {}).get("target") or {})
        if key is None:
            continue
        out[key] = {"kind": ev["kind"], "actor": (ev.get("payload") or {}).get("actor"),
                    "event_id": ev.get("event_id"),
                    "activity": (ev.get("payload") or {}).get("activity"),
                    "reason": (ev.get("payload") or {}).get("reason")}
    return out


def _marker_events(store) -> List[Dict[str, Any]]:
    """The demotion/promotion markers, oldest first — read by kind, not by folding every event
    (a log holding document text is large)."""
    import json as _json
    try:
        rows = store.query("SELECT event_id, kind, payload FROM event_log WHERE kind IN "
                           "('demotion', 'promotion') ORDER BY event_id")
    except Exception:  # noqa: BLE001 - another backend: fold the log
        return [e for e in store.read_events() if e.get("kind") in ("demotion", "promotion")]
    out = []
    for r in rows:
        p = r["payload"]
        out.append({"event_id": r["event_id"], "kind": r["kind"],
                    "payload": _json.loads(p) if isinstance(p, str) else p})
    return translated(store, out)


def translated(store, events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """`events` with every historical type / relationship name mapped to its CURRENT name — the
    same translation replay applies (schema_log.ReplayPlan). A marker written before a type was
    renamed names the old type; read raw, it would match nothing after the rename (measured by the
    release gate: rename a type, and every node this gate hid came back into the graph view)."""
    try:
        from .schema_log import plan_for
        rp = plan_for(store)
    except Exception:  # noqa: BLE001 - a store without schema events: names are current
        return events
    if rp.trivial:
        return events
    return [rp.translate(e) for e in events]


def events(plan_: Dict[str, List[Dict[str, Any]]], group: str, at: str) -> List[Dict[str, Any]]:
    """The marker events for a plan — contentless (target + actor), one activity group."""
    out = []
    for kind, rows in (("demotion", plan_.get("demote") or []),
                       ("promotion", plan_.get("promote") or [])):
        for e in rows:
            ev = {"kind": kind, "actor": ACTOR,
                  "payload": {"target": _target(e), "actor": ACTOR, "activity": group,
                              "reason": (e.get("_why") or ONE_OFF
                                         if kind == "demotion" else
                                         "it earned a place: an edge, a property, a second "
                                         "mention or a person's confirmation"),
                              "at": at}}
            if kind == "demotion" and e.get("_carry_to"):
                ev["payload"]["carry_to"] = {"entity_type": e["_carry_to"][0],
                                             "natural_key": e["_carry_to"][1]}
            out.append(ev)
    return out


HIDING_ACTORS = (ACTOR, "policy:rebuild")


def hidden_keys(store) -> Set[Tuple]:
    """marker keys of every node and edge the engine's own graph gates (this admission gate and a
    rebuild's reconcile) currently keep out of the graph view. A person's demotion (distrust) is
    not here: that fact stays in the graph, marked."""
    return {k for k, v in latest_markers(store).items()
            if v["kind"] == "demotion" and v["actor"] in HIDING_ACTORS}


def hidden_entity_keys(store) -> Set[Tuple[str, str]]:
    return {k for k in hidden_keys(store) if k[0] != "rel"}
