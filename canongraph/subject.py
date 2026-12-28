"""The memory's SUBJECT and the relations to it that documents imply (CanonGraph 2.5).

WHY. A folder of work documents is almost always ABOUT one organization: its pipeline workbook,
its board deck, its technology portfolio, its competitor sheet, the diligence reports on it. Those
documents state most of their relations to that organization without naming it — "our main
competitors are A, B and C", "The Company's CTO, Elif Sandoval", "ARR reached $24.1M", a sheet whose
only entity column is "Competitor", a pipeline whose closed-won rows are its customers. Measured on
a real 42-document folder (docs/cg2/GRAPH_REVIEW_R2.md), every one of those relations was lost: the
subject was a weakly connected node while its competitors, technologies and metrics floated alone.

WHAT.

1. INFER the subject (`infer`): the organization the most documents are ABOUT — named in a
   document's title or opening lines (the file name counts as a title) — with a clear margin over
   the next. None when no organization clearly leads: nothing is anchored on a guess.

2. GROUND it per document (`doc_anchor`): a document is anchored to the subject only when the
   subject is that document's own subject (named in its title region, or the organization it names
   most) AND its text names the subject somewhere — that span is the second citation of every
   anchored finding, so a reviewer sees both "our competitors are …" and where the document says
   whose competitors.

3. RESOLVE references to it (`references`): "the Company" / "the Group" / "the Target" (and any role
   the document defined for the subject — `Acme Ltd (the "Supplier")`), and first-person corporate
   "we" / "our" / "us". Each becomes a MENTION of the subject at its own offsets, and the ordinary
   prose patterns (canongraph/relpatterns.py) then read "The Company competes with A, B and C",
   "The Company's CTO, X" or "Our core platform is built on Y" exactly as they read a named
   subject. Nothing else is inferred from a pronoun.

4. A few constructions that are ONLY about the subject: list introductions ("Technologies we use:
   A, B", "Key customers include A and B", "relies on a single data supplier, X"); a metric reported
   in a sentence that names no other subject; a person given an executive role with no other
   organization ("Dana Whitfield (CEO)" in the subject's own minutes); and tables whose headings imply
   the subject as the other end (a Competitor column with no company column, a Customer table, a
   technology/system inventory, the owners of the subject's own pipeline rows, and a won deal).

GROUNDED. Every finding cites the sentence or table row that states it plus the span that names the
subject in that document. Findings go through `propose` and the autonomy policy like the pattern and
table extractors' (`signals.extractor` = pattern | table, `signals.anchor` says how the subject
was reached): tentative until corroborated, never accepted on a score. No co-occurrence edges, no
entity → document edges.

PURE: texts, mentions and tables in; findings out. The server runs it at the end of a batch.
"""
from __future__ import annotations

import os
import re
from bisect import bisect_right
from functools import lru_cache
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from . import identity
from .relpatterns import Mention

ORG = "organization"


def enabled() -> bool:
    return (os.getenv("CG_SUBJECT") or "on").strip().lower() not in ("0", "off", "false", "no")


# ── 1. which organization is the folder about? ──────────────────────────────────────────────

TITLE_CHARS = 400       # the opening of a document that counts as its title region
_WORD = re.compile(r"[^\W_]+", re.UNICODE)


@lru_cache(maxsize=50_000)
def _folded_words(text: str) -> str:
    return "".join(w.casefold() for w in _WORD.findall(text or ""))


@lru_cache(maxsize=50_000)
def _word_set(text: str) -> frozenset:
    return frozenset(w.casefold() for w in _WORD.findall(text or ""))


def _core(name: str) -> Optional[str]:
    if not isinstance(name, str):
        fk = identity.fold_key(ORG, name)
        return fk[0] if fk else None
    return _core_str(name)


@lru_cache(maxsize=200_000)
def _core_str(name: str) -> Optional[str]:
    # cg29: memoized — a pure function of the name, called ~400k times per subject pass
    fk = identity.fold_key(ORG, name)
    return fk[0] if fk else None


TITLE_LINE_CHARS = 160
# Cover-page boilerplate that sits above a real title.
_BOILERPLATE = re.compile(r"^\W*(?:strictly\s+)?(?:private\s+(?:and|&)\s+)?(?:confidential|draft|"
                          r"internal(?:\s+use\s+only)?|privileged|for\s+discussion(?:\s+purposes)?"
                          r"(?:\s+only)?|page\s+\d+)\W*$", re.IGNORECASE)


def title_region(source: Optional[str], text: str) -> str:
    """The file name plus the document's TITLE LINE: its first non-empty line that is not cover
    boilerplate, capped. Not the opening paragraph — an opening that lists competitors or
    attendees would otherwise title every one of them (measured: in short documents the
    competitors outscored the subject and no subject was inferred)."""
    stem = os.path.splitext(os.path.basename(source or ""))[0]
    title = ""
    for line in (text or "")[:4 * TITLE_CHARS].splitlines():
        line = line.strip()
        if line and not _BOILERPLATE.match(line):
            title = line[:TITLE_LINE_CHARS]
            break
    return f"{stem}\n{title}"


def names_in(region: str, forms: Sequence[str]) -> bool:
    """Does `region` name one of `forms`, ignoring case, spacing and punctuation? A folded core of
    fewer than five letters must appear as its own word (an acronym inside a word is not a name)."""
    fr = _folded_words(region or "")
    words = _word_set(region or "")
    for f in forms:
        c = _core(f)
        if not c:
            continue
        if len(c) >= 5 and c in fr:
            return True
        if len(c) < 5 and c in words:
            return True
    return False


def brand_family(orgs: Dict[str, Sequence[str]], names: Dict[str, str]) -> Dict[str, List[str]]:
    """cg80 — {org id: ids of OTHER nodes (any type) whose name is the org's name followed by more
    words}: "Acme Route Planner" (a product), "Acme Technologies Inc." (its legal entity). Once the
    product type files a company's products as products, a document naming only "Acme Route
    Planner" no longer counts as naming "Acme" — measured on a round 4 room: the subject's lead
    over the runner-up fell under `infer`'s 1.5x margin and the room lost its subject. A mention
    of the brand's family counts as a mention of the brand."""
    by_first: Dict[str, List[Tuple[str, str]]] = {}
    for eid, n in names.items():
        low = " ".join(str(n or "").casefold().split())
        if low:
            by_first.setdefault(low.split()[0], []).append((eid, low))
    out: Dict[str, List[str]] = {}
    for oid, forms in orgs.items():
        base = " ".join(str(list(forms)[0] if forms else "").casefold().split())
        if len(base) < 3 or not base.split():
            continue
        fam = [eid for eid, low in by_first.get(base.split()[0], [])
               if eid != oid and low.startswith(base + " ")]
        if fam:
            out[oid] = fam
    return out


# cg80 review I8: what a brand's family may count — products / brands FILED as such
FAMILY_TYPES = frozenset({"product", "brand", "service", "technology", "product_line"})
# A name that reads as an investor, fund or adviser: in a memory it is usually the owner of the
# work (the fund's IC memos), not the company the memory is about
_INVESTORish = re.compile(
    r"(?i)\b(?:capital|partners|ventures|venture|equity|investments?|investors?|fund|funds|"
    r"advis(?:ors|ers|ory)|asset\s+management|holdings?\s+lp|lp|llp|gp|bank|securities|"
    r"private\s+equity)\s*$")
_INVESTOR_REL = re.compile(r"(?i)invest|advis|fund|backed|portfolio|acquir|owns|shareholder|"
                           r"lender|financ|sponsor")


def not_auto_subject(subj: Dict[str, Any], docs: Sequence[Dict[str, Any]],
                     orgs: Dict[str, Sequence[str]],
                     edges: Sequence[Tuple[str, str, str]] = ()) -> Optional[str]:
    """Why `infer`'s subject must not be picked WITHOUT asking — or None. The subject is picked
    alone only when one organization dominates AND is not an investor / fund / adviser of the
    memory: its name does not read as one, it holds no investing / advising / owning relation to
    another organization, and the documents it titles are not each about other organizations
    (a fund's "<Fund> – IC memo – <Target>": two or more other organizations titled beside it)."""
    name = str(subj.get("name") or "")
    if _INVESTORish.search(name):
        return "the leading organization reads as an investor, fund or adviser: a person decides"
    sid = subj.get("entity_id")
    for a, rel, b in edges or ():
        other = b if a == sid else a
        if other in orgs and _INVESTOR_REL.search(str(rel or "")):
            return ("the leading organization invests in, advises or owns another one here: a "
                    "person decides")
    others: Set[str] = set()
    sforms = list(orgs.get(sid) or [name])
    titled = shared = 0
    for d in docs:
        region = title_region(d.get("source"), d.get("text") or "")
        if not names_in(region, sforms):
            continue
        titled += 1
        hit = {eid for eid, forms in orgs.items() if eid != sid and names_in(region, forms)}
        if hit:
            shared += 1
            others |= hit
    if len(others) >= 2 and shared * 2 >= titled:
        return ("the documents it titles are about other companies too (a fund's or adviser's "
                "memos?): a person decides")
    return None


def titled_counts(regions: Sequence[str], orgs: Dict[str, Sequence[str]]
                  ) -> Dict[str, int]:
    """cg261 - `{entity_id: number of regions for which `names_in(region, forms)` holds}` for every
    organization with at least one, in one pass over the regions instead of one `names_in` call
    per organization per region. The regions' folded words are joined (NUL-separated, so no match
    can straddle two) and each distinct folded core is looked up by `str.find`; a core of fewer
    than five letters is looked up in an index of the regions' words. Exactly `names_in`'s rules."""
    folded = [_folded_words(r or "") for r in regions]
    big = "\x00".join(folded)
    ends: List[int] = []          # ends[j] = where region j+1 starts in `big`
    pos = 0
    for f in folded:
        pos += len(f) + 1
        ends.append(pos)
    word_docs: Dict[str, List[int]] = {}
    for i, r in enumerate(regions):
        for w in _word_set(r or ""):
            word_docs.setdefault(w, []).append(i)
    by_core: Dict[str, Tuple[int, ...]] = {}

    def docs_of(c: str) -> Tuple[int, ...]:
        got = by_core.get(c)
        if got is not None:
            return got
        if len(c) >= 5:
            seen: List[int] = []
            i = big.find(c)
            while i != -1:
                d = bisect_right(ends, i)
                seen.append(d)
                i = big.find(c, ends[d])      # the rest of this region cannot add a region
            got = tuple(seen)
        else:
            got = tuple(word_docs.get(c, ()))
        by_core[c] = got
        return got

    out: Dict[str, int] = {}
    for eid, forms in orgs.items():
        hit: Set[int] = set()
        for f in forms:
            c = _core(f)
            if c:
                hit.update(docs_of(c))
        if hit:
            out[eid] = len(hit)
    return out


def mentioned_counts(docs: Sequence[Dict[str, Any]], orgs: Dict[str, Sequence[str]],
                     mentions_by_doc: Optional[Dict[str, Dict[str, int]]],
                     family: Optional[Dict[str, List[str]]] = None) -> Dict[str, int]:
    """cg261 - `{entity_id: documents that mention it (or, with `family`, one of its family)}`,
    walking each document's own mention counts instead of every organization."""
    owners: Dict[str, List[str]] = {}
    for eid, fam in (family or {}).items():
        for x in fam:
            owners.setdefault(x, []).append(eid)
    out: Dict[str, int] = {}
    for d in docs:
        per = (mentions_by_doc or {}).get(d["doc_id"]) or {}
        hit = set()
        for x, c in per.items():
            if not c:
                continue
            if x in orgs:
                hit.add(x)
            for o in owners.get(x, ()):
                if o in orgs:
                    hit.add(o)
        for eid in hit:
            out[eid] = out.get(eid, 0) + 1
    return out


def infer(docs: Sequence[Dict[str, Any]], orgs: Dict[str, Sequence[str]],
          mentions_by_doc: Optional[Dict[str, Dict[str, int]]] = None,
          family: Optional[Dict[str, List[str]]] = None) -> Optional[Dict[str, Any]]:
    """The memory subject, or None.

    `docs` = [{doc_id, source, text}]; `orgs` = {entity_id: [its names/forms, display name first]};
    `mentions_by_doc` = {doc_id: {entity_id: count}} (the linker's). An organization scores 3 per
    document whose TITLE REGION names it and 1 per document that mentions it at all. The subject is
    the top scorer when it is titled in at least two documents (or a third of them) and scores at
    least 1.5x the runner-up."""
    if not docs or not orgs:
        return None
    titled = titled_counts([title_region(d.get("source"), d.get("text") or "") for d in docs],
                           orgs)
    mentioned = mentioned_counts(docs, orgs, mentions_by_doc, family)
    score = {eid: 3 * titled.get(eid, 0) + mentioned.get(eid, 0) for eid in orgs}
    ranked = sorted(score.items(), key=lambda kv: (-kv[1], kv[0]))
    if not ranked or ranked[0][1] <= 0:
        return None
    top, s1 = ranked[0]
    s2 = ranked[1][1] if len(ranked) > 1 else 0
    need = max(2, (len(docs) + 2) // 3) if len(docs) >= 3 else 1
    if titled.get(top, 0) < min(need, 2) and titled.get(top, 0) < need:
        return None
    if s2 and s1 < 1.5 * s2:
        return None
    return {"entity_id": top, "name": list(orgs[top])[0], "forms": list(orgs[top]),
            "titled_documents": titled.get(top, 0), "mentioned_documents": mentioned.get(top, 0),
            "score": s1, "runner_up": s2}


def infer_by_title(docs: Sequence[Dict[str, Any]], orgs: Dict[str, Sequence[str]],
                   mentions_by_doc: Optional[Dict[str, Dict[str, int]]] = None
                   ) -> Optional[Dict[str, Any]]:
    """The organization the documents are TITLED with, for the one consumer that must not wait for
    `infer`'s mention margin (the tables' relations to the data room's company): the top by titled
    documents when at least three name it in their title region and no other is titled in more than
    a third as many. A common word that happens to be a node ("Maritime", 22 mentions) can sink
    `infer`'s 1.5x margin; it cannot title documents."""
    if not docs or not orgs:
        return None
    titled = titled_counts([title_region(d.get("source"), d.get("text") or "") for d in docs],
                           orgs)
    mentioned = mentioned_counts(docs, orgs, mentions_by_doc)
    ranked = sorted(titled.items(), key=lambda kv: (-kv[1], -mentioned.get(kv[0], 0), kv[0]))
    if not ranked or ranked[0][1] < 3:
        return None
    top, t1 = ranked[0]
    t2 = ranked[1][1] if len(ranked) > 1 else 0
    if 3 * t2 > t1:
        return None
    return {"entity_id": top, "name": list(orgs[top])[0], "forms": list(orgs[top]),
            "titled_documents": t1, "mentioned_documents": mentioned.get(top, 0),
            "score": 3 * t1 + mentioned.get(top, 0), "runner_up": 0}


# ── 2. is this document about it, and where does it say so? ────────────────────────────────

def doc_anchor(source: Optional[str], text: str, subject: Dict[str, Any],
               spans: Sequence[Tuple[int, int]], other_org_counts: Dict[str, int]
               ) -> Optional[Tuple[int, int]]:
    """The span in `text` that grounds "this document is about the subject" — its first mention,
    preferring one in the title region — or None when the document is about something else.

    `spans` = where the subject is named in the text (the linker's matches of any of its forms);
    `other_org_counts` = mentions of every OTHER organization in this document."""
    if not spans:
        return None
    region = title_region(source, text)
    in_title = names_in(region, subject.get("forms") or [subject["name"]])
    mine = len(spans)
    top_other = max(other_org_counts.values()) if other_org_counts else 0
    if not in_title and mine < top_other:
        return None                 # another organization is this document's subject
    head = [s for s in spans if s[0] < TITLE_CHARS]
    return sorted(head or spans)[0]


# ── 3. references to the subject ────────────────────────────────────────────────────────────

_ROLE_REF = re.compile(r"\b(?:[Tt]he)\s+(Company|Group|Target|Business)(?:['’]s)?\b")
# First person, as a CORPORATE speaker: capitalised at a sentence start or in running prose. "we"
# in "we reviewed" (an advisor's report) is the advisor — so first person is used only in documents
# the subject is the subject of AND only where no other organization is the grammatical owner.
_FIRST = re.compile(r"\b(We|we|Our|our|Us|us)\b")


def references(text: str, subject_name: str, roles: Iterable[str] = (),
               first_person: bool = True) -> List[Mention]:
    """Mentions of the subject by reference, at their own offsets (typed organization)."""
    out: List[Mention] = []
    for m in _ROLE_REF.finditer(text):
        # the mention is "the Company" — a following "'s" stays text, as the patterns expect
        out.append(Mention(m.start(), m.end(1), subject_name, ORG))
    for r in roles:
        rx = re.compile(r"\b[Tt]he\s+" + re.escape(r.capitalize()) + r"\b")
        for m in rx.finditer(text):
            out.append(Mention(m.start(), m.end(), subject_name, ORG))
    if first_person:
        for m in _FIRST.finditer(text):
            out.append(Mention(m.start(), m.end(), subject_name, ORG))
    return sorted(set(out), key=lambda x: (x.start, -x.end))


# ── 4. constructions only about the subject ─────────────────────────────────────────────────

_TECH_INTRO = re.compile(
    r"\b(?:(?:technolog(?:y|ies)|tools?|tech\s+stack|stack|systems?|software|platforms?|"
    r"frameworks?|languages?)\s+(?:we\s+use|we\s+run|in\s+use|used)|we\s+use|we\s+run\s+on|"
    r"(?:our|the\s+company['’]s)\s+(?:tech(?:nology)?\s+)?stack\s+(?:includes?|is|:))\s*:?\s*",
    re.IGNORECASE)
_CUSTOMER_INTRO = re.compile(
    r"\b(?:(?:our|its|the\s+company['’]s)\s+)?(?:key|largest|biggest|main|major|top|notable|"
    r"flagship|anchor)?\s*(?:customers?|clients?)\s+(?:include|includes|are|such\s+as|like|:)\s*",
    re.IGNORECASE)
_SUPPLIER_INTRO = re.compile(
    r"\b(?:relies|rely|depends|depend)\s+on\s+(?:a|an|the|one|its|our)?\s*(?:single|sole|key|main|"
    r"primary|critical)?\s*(?:[\w-]+\s+){0,2}?(?:supplier|vendor|provider)s?\s*,?\s*(?:namely\s+)?",
    re.IGNORECASE)
# CG 2.8: "Our products include A and B", "the Company's offerings: A, B", "our platforms are A, B"
_PRODUCT_INTRO = re.compile(
    r"\b(?:our|its|the\s+company['’]s)\s+(?:core\s+|main\s+|key\s+|flagship\s+)?(?:products?|"
    r"offerings?|solutions?|platforms?|modules?)\s*(?:include|includes|are|is|such\s+as|:)\s*",
    re.IGNORECASE)
_LIST_SEP = re.compile(r"^\s*(?:,|;|,?\s+and|,?\s+or|,?\s+as\s+well\s+as|/|&)\s*(?:the\s+)?$",
                       re.IGNORECASE)
_PAST = re.compile(r"\b(?:former|formerly|previously|used\s+to|no\s+longer|churned|lost|left|"
                   r"not|never)\b", re.IGNORECASE)

EXEC_ROLE = re.compile(r"^(?:chief\s+\w+(?:\s+\w+)?\s+officer|ceo|cfo|coo|cto|cio|cmo|cro|cpo|ciso|"
                       r"founder|co-?founder|president|(?:senior\s+|executive\s+)?vice\s+president"
                       r"|svp|evp|vp\b.*|head\b.*|(?:managing\s+|executive\s+)?director\b.*|"
                       r"general\s+counsel|.*\bmanager\b.*|.*\bengineer\b.*|.*\blead\b.*)$",
                       re.IGNORECASE)
BOARD_ROLE = re.compile(r"^(?:chair(?:man|woman|person)?|non-?executive\s+director|board\s+member|"
                        r"independent\s+director)$", re.IGNORECASE)


def _list_from(text: str, pos: int, end: int, ms: Sequence[Mention], types: frozenset
               ) -> List[Mention]:
    """The mentions listed from `pos` on (first one within a few characters, then separated by
    commas/and), all of `types`, inside [pos, end)."""
    after = [m for m in ms if pos <= m.start and m.end <= end]
    out: List[Mention] = []
    cur = None
    for m in after:
        gap = text[(cur.end if cur else pos):m.start]
        if cur is None:
            if len(gap.strip(" :,-–—(\"“")) > 0 or m.type not in types:
                break
        else:
            if m.type not in types or not _LIST_SEP.match(gap):
                break
        out.append(m)
        cur = m
    return out


def _sentences(text: str) -> List[Tuple[int, int]]:
    from .coref import sentences
    return sentences(text, 0, len(text))


def construction_findings(text: str, subject: str, ms: Sequence[Mention],
                          rels: Dict[str, Tuple[str, str]], tech_types: frozenset,
                          org_types: frozenset = frozenset({ORG})) -> List[Dict[str, Any]]:
    """List introductions about the subject. Returns `[{rel_key, from_key, from_type, to_key,
    to_type, sentence, anchor}]` (offsets into `text`)."""
    from .relpatterns import _rel_for
    out: List[Dict[str, Any]] = []
    for a, b in _sentences(text):
        sent = text[a:b]
        prod_types = frozenset(t for t in tech_types if t == "product")
        for rx, sem, types, subj_first in ((_PRODUCT_INTRO, "provides", prod_types, True),
                                           (_TECH_INTRO, "use", tech_types, True),
                                           (_CUSTOMER_INTRO, "customer", org_types, False),
                                           (_SUPPLIER_INTRO, "supplier", org_types, False)):
            for m in rx.finditer(sent):
                if _PAST.search(sent[:m.end()]):
                    continue
                # "Acme's customers include …" names another owner — not the subject's.
                owners = [x for x in ms if a <= x.start and x.end <= a + m.start()
                          and x.type in org_types and x.name != subject]
                if owners and sem != "use":
                    continue
                items = _list_from(text, a + m.end(), b, ms, types)
                for it in items:
                    if it.name == subject:
                        continue
                    f_t, f_n, t_t, t_n = ((ORG, subject, it.type, it.name) if subj_first
                                          else (it.type, it.name, ORG, subject))
                    got = _rel_for(sem, f_t, t_t, rels)
                    if not got:
                        continue
                    out.append({"rel_key": got[0], "from_type": f_t, "from_key": f_n,
                                "to_type": t_t, "to_key": t_n, "sentence": (a, b),
                                "anchor": f"list: {sem}"})
    return out


_POSSESSIVE_BEFORE = re.compile(r"\b(?:its|their|his|her)\s+(?:(?:new|current|former|interim|"
                                r"acting)\s+)?$", re.IGNORECASE)


def role_findings(text: str, subject: str, persons: Sequence[Dict[str, Any]],
                  paired: Iterable[str], org_ms: Sequence[Mention],
                  rels: Dict[str, Tuple[str, str]]) -> List[Dict[str, Any]]:
    """A person the document gives an executive (or board) role WITHOUT any organization in that
    appositive, in a document about the subject, works at (or sits on the board of) the subject.
    `persons` = [{name, role, span: (a, b) of the role, sentence}] from relpatterns.find_properties;
    `paired` = person names a pattern already related to some organization in this document."""
    done = {p.casefold() for p in paired}
    out: List[Dict[str, Any]] = []
    seen = set()
    for p in persons:
        name, role = p["name"], " ".join(str(p["role"]).split())
        if name.casefold() in done or name.casefold() in seen:
            continue
        ra, rb = p["span"]
        # an organization named INSIDE the role ("CEO of Harbor") is the employer the pattern
        # already read — not the subject
        if any(ra <= m.start < rb + 40 and text[rb:m.start].strip(" ,") in ("of", "at", "")
               and m.start - rb < 6 for m in org_ms if m.name != subject):
            continue
        # "Its CEO, Owen Pratt" / "their CFO" — the owner is whatever was named before, which in
        # a document about the subject is often ANOTHER organization ("Meditrack competes with
        # <subject>. Its CEO, …"; measured: the one wrong edge this rule added on the anaphora
        # corpus). A mere list naming another firm ("Present: A (CEO), B (Harbourline)") is not
        # such a reference and stays.
        if _POSSESSIVE_BEFORE.search(text[max(0, ra - 20):ra]):
            continue
        if BOARD_ROLE.match(role) and "member_of" in rels:
            rk = "member_of"
        elif EXEC_ROLE.match(role):
            rk = "works_at"
        else:
            continue
        if rels.get(rk) != ("person", ORG):
            continue
        seen.add(name.casefold())
        out.append({"rel_key": rk, "from_type": "person", "from_key": name, "to_type": ORG,
                    "to_key": subject, "sentence": p["sentence"],
                    "anchor": f"role in the subject's document: {role}"})
    return out


# ── tables whose headings imply the subject ─────────────────────────────────────────────────

_WON = re.compile(r"^\s*(?:closed[\s/-]*won|won|signed|booked|live|active\s+customer|customer)\s*$",
                  re.IGNORECASE)
_STAGE_HEADERS = {"stage", "status", "deal stage", "opportunity stage", "sales stage"}


def table_findings(plan_tables: Sequence[Dict[str, Any]], subject: str,
                   rels: Dict[str, Tuple[str, str]]) -> List[Dict[str, Any]]:
    """Relations to the subject that a table's HEADINGS imply, from the table mapper's per-table
    plans (`mapper.subject_rows`). Returns `[{rel_key, from/to, cells: [(a, b)...], anchor}]`."""
    from .relpatterns import _rel_for
    out: List[Dict[str, Any]] = []
    for t in plan_tables:
        if t.get("spec"):
            # Graph 2.0 B3: rows the expansion admitted (tabular/expand.py) — the relation the
            # column's role names, when the memory declares it between these two types
            for row in t["rows"]:
                if row["name"].casefold() == subject.casefold():
                    continue
                for rk in row.get("rel_keys") or []:
                    if rels.get(rk) != (row["type"], ORG):
                        continue
                    out.append({"rel_key": rk, "from_type": row["type"], "from_key": row["name"],
                                "to_type": ORG, "to_key": subject, "cells": [],
                                "evidence": row["evidence"], "row_span": row.get("span"),
                                "table": {"table": t["sql_name"], "title": t.get("title"),
                                          "row": row.get("src_row"), "cell": row.get("cell"),
                                          "columns": [row["column"]]},
                                "anchor": f"table: {row['column']!r} column in the subject's document"})
                    break
            continue
        roles = {c["role"] for c in t["columns"] if c.get("kind") == "entity"}
        for row in t["rows"]:
            for c in row["cells"]:
                role, etype, name, span = c["role"], c["type"], c["value"], c["span"]
                if name.casefold() == subject.casefold():
                    continue
                sem = None
                if role == "competitor" and not roles & {"company", "vendor", "partner"}:
                    sem, subj_first = "competition", False
                elif role == "customer" and t.get("row_type") is None \
                        and not roles & {"vendor", "company"}:
                    sem, subj_first = "customer", False
                elif role == "vendor" and etype == ORG and not roles & {"customer", "competitor", "company"}:
                    # a supplier register / contract list / application inventory in the subject's
                    # document: its vendors supply the subject
                    sem, subj_first = "supplier", False
                elif role == "technology" and t.get("row_type") is None \
                        and not roles & {"company", "customer", "competitor"}:
                    sem, subj_first = "use", True
                elif role == "owner" and t.get("row_type") in ("opportunity", "deal") \
                        and etype == "person":
                    sem, subj_first = "employment", False
                elif role == "customer" and t.get("row_type") in ("opportunity", "deal") \
                        and row.get("stage") and _WON.match(row["stage"][0]):
                    sem, subj_first = "customer", False
                if sem is None:
                    continue
                # a technology row whose vendor IS the subject is the subject's own product
                if sem == "use" and row.get("vendor") and \
                        identity.fold_key(ORG, row["vendor"][0]) and \
                        identity.fold_key(ORG, row["vendor"][0])[0] == (_core(subject) or ""):
                    sem = "provides"
                f_t, f_n, t_t, t_n = ((ORG, subject, etype, name) if subj_first or sem == "provides"
                                      else (etype, name, ORG, subject))
                got = _rel_for(sem, f_t, t_t, rels)
                if not got:
                    continue
                cells = [span]
                if sem == "customer" and row.get("stage"):
                    cells.append(row["stage"][1])
                if sem == "provides" and row.get("vendor"):
                    cells.append(row["vendor"][1])
                out.append({"rel_key": got[0], "from_type": f_t, "from_key": f_n, "to_type": t_t,
                            "to_key": t_n, "cells": cells, "row_span": row["span"],
                            "table": {"table": t["sql_name"], "title": t.get("title"),
                                      "row": row["row"], "columns": [c["column"]]},
                            "anchor": f"table: {c['label']!r} column in the subject's document"})
    return out
