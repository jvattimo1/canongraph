"""Percentage SHARES: a percentage is only comparable with another share of the same WHOLE held
by the same PART.

"Harbor Route accounts for roughly 70% of recurring revenue" and "the top ten customers represent
52%" are both "a % of Harbor's recurring revenue", but of two different parts — reading them as
one measure produced a false `conflict` on the real e2e corpus. So a percentage that is a share is
mined HERE, before the ordinary measure pass, as

    aspect  "share"
    scope   share_of   what it is a share OF — the whole's measure key ("recurring_revenue",
                       "revenue", "shipment_volume"), with the whole's qualifiers (total, a
                       geography, a segment) read by scope_of as for any claim
            partition  WHOSE share — the part: an entity's name when the part names one
                       ("meridian freight"), else the part's own words ("top ten customers")
    entity  the OWNER of the whole ("Harbor's recurring revenue" -> Harbor Analytics), else the
            document's subject

and scope_difference makes a different `share_of` or `partition` a DIFFERENT SCOPE, never a
conflict. A percentage is a share when it is followed by "of <whole>" or preceded by a share verb
("represents", "accounts for", "makes up", "contributes", "comprises"); a percentage that belongs
to a percent-native measure in its own clause (a margin, growth, retention, churn: "gross margin
is 74%") is not a share and is left to the ordinary pass. A share whose sentence never says of
what ("the top ten customers represent 52%") takes the whole of the previous share in the same
sentence, else "unspecified".
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from . import normalize as N

SHARE_VERBS = (r"represents?|represented|accounts?\s+for|accounted\s+for|makes?\s+up|made\s+up|"
               r"contributes?|contributed|comprises?|comprised|generates?|generated|"
               r"is\s+responsible\s+for|are\s+responsible\s+for")
_VERB_BEFORE = re.compile(rf"\b(?:{SHARE_VERBS})\s+(?:about\s+|roughly\s+|approximately\s+|"
                          rf"around\s+|nearly\s+|almost\s+|over\s+|some\s+|just\s+under\s+|"
                          rf"just\s+over\s+)?\s*$", re.IGNORECASE)
_OF_AFTER = re.compile(
    r"^\s+of\s+(?:(?P<own>(?:[A-Z][\w&.-]*\s+){0,3}[A-Z][\w&.-]*)(?:'s|’s|')\s+|"
    r"(?:the|its|their|our|his|her|total)\s+)?"
    r"(?P<whole>[A-Za-z][\w&-]*(?:\s+(?!and\b|or\b|from\b|in\b|for\b|by\b|while\b|with\b|"
    r"which\b|at\b|as\b)[A-Za-z][\w&-]*){0,4})")
_SHARE_OF = re.compile(       # "Harbor Route's share of revenue is 70%", "share of revenue from X"
    r"(?:(?P<part1>(?:[A-Z][\w&.-]*\s+){0,3}[A-Z][\w&.-]*)(?:'s|’s)\s+)?share\s+of\s+"
    r"(?P<whole>(?:[A-Za-z][\w&-]*\s+){0,3}?[A-Za-z][\w&-]*)"
    r"(?:\s+(?:from|of|held\s+by|contributed\s+by)\s+(?:the\s+)?(?P<part2>[^,;]+?))?"
    r"\s+(?:is|was|stood\s+at|reached|of|at|came\s+to)\s+$", re.IGNORECASE)
# a percentage these measures own is their value, not a share
PCT_NATIVE = ("margin", "growth", "nrr", "churn", "retention", "rate", "yield", "return")
_PART_STOP = re.compile(r"^(?:the|a|an|its|their|our|this|that|these|those|which|who|it|they|"
                        r"and|while|whereas|but|with)\s+", re.IGNORECASE)
_PRONOUNS = {"which", "who", "it", "they", "that", "this", "these", "he", "she"}
_TIME = re.compile(r"^(?:the\s+)?(?:time|year|quarter|month|period|cases|respondents)\b", re.I)


def _whole_key(measures, whole: str) -> Optional[str]:
    whole = " ".join(whole.split())
    if not whole or _TIME.match(whole):
        return None
    got = measures.aspect_in(whole)
    if got and got[0] != "share":
        return got[0]
    from .measures import normalize_key
    return normalize_key(whole)


def _is_native(measures, clause: str) -> bool:
    for key, _a, _b in measures.aspects_in(clause):
        if any(w in key for w in PCT_NATIVE):
            return True
    return bool(re.search(r"\b(?:margin|growth|grew|growing|retention|churn|rate|increase|"
                          r"decline|decrease|higher|lower|yoy|year[- ]over[- ]year)\b",
                          clause, re.IGNORECASE))


def _owner(corpus, doc_id: str, own: Optional[str]) -> Optional[str]:
    """The entity a possessive names ("Harbor's"): a linked name, else the one ORGANIZATION whose
    name starts with it (the document's subject first)."""
    if not own:
        return None
    for m in corpus.links(own):
        return m.entity_ids[0]
    low = own.casefold()
    subj = corpus.subject(doc_id)
    if subj and str(corpus.names.get(subj) or "").casefold().startswith(low + " "):
        return subj
    orgs = [e for e, n in corpus.names.items() if corpus.types.get(e) == "organization"
            and (str(n or "").casefold() == low or str(n or "").casefold().startswith(low + " "))]
    return orgs[0] if len(orgs) == 1 else None


def _partition(corpus, doc_id: str, a: int, sent: str, lo: int, hi: int) -> Optional[str]:
    """WHOSE share: an entity named in sent[lo:hi] (the part before the verb), else its words; a
    pronoun ("which represents 19%") takes the nearest entity named before it in the sentence."""
    ms = [m for m in corpus.mentions_in(doc_id, a + lo, a + hi) if a + lo <= m[0] and m[1] <= a + hi
          and corpus.types.get(m[2]) not in ("metric", "dataset", "document", "topic")]
    if ms:
        return str(corpus.names.get(ms[-1][2]) or ms[-1][2]).casefold()
    words = sent[lo:hi].strip(" ,;:-—")
    words = re.split(r"[,;:]|\band\b|\bwhile\b|\bwhereas\b|\bbut\b", words)[-1].strip()
    first = words.split()[0].lower() if words.split() else ""
    if not words or first in _PRONOUNS:
        prior = [m for m in corpus.mentions_in(doc_id, a, a + lo) if a <= m[0] and m[1] <= a + lo
                 and corpus.types.get(m[2]) not in ("metric", "dataset", "document", "topic")]
        return str(corpus.names.get(prior[-1][2]) or "").casefold() if prior else None
    while _PART_STOP.match(words):
        words = _PART_STOP.sub("", words, count=1)
    words = " ".join(words.lower().split())
    return words or None


def mine_shares(corpus, doc_id: str, doc: Dict[str, Any], a: int, b: int, sent: str,
                year: Optional[int]) -> Tuple[List[Dict[str, Any]], List[Tuple[int, int]]]:
    """(share claims, spans they consumed — the numbers and the "of <whole>" phrases)."""
    from .claims import _claim
    from .scope import scope_of
    out, spans = [], []
    last_whole: Optional[Tuple[str, Optional[str], str]] = None
    clause_lo = 0
    for m in N.NUMBER_RE.finditer(sent):
        if not m.group("pct") or m.group("pct").lower() in ("pp", "percentage points"):
            continue
        val = N.parse_number(sent[m.start():m.end() + 40])
        if not val or val["span"][0] != 0 or val.get("unit") != "%":
            continue
        s0 = m.start() + len(m.group(0)) - len(m.group(0).lstrip())   # NUMBER_RE eats a space
        before = sent[:s0]
        # this percentage's clause starts after the last separator before it
        seps = [x.end() for x in re.finditer(r"[,;:]|\band\b|\bwhile\b|\bwhereas\b|\bbut\b",
                                            before)]
        lo = max([clause_lo] + seps) if seps else clause_lo
        clause_before = before[lo:]
        of = _OF_AFTER.match(sent[m.end():])
        verb = _VERB_BEFORE.search(clause_before)
        sof = _SHARE_OF.search(before[max(0, lo - 80):] if not verb else "")
        if _is_native(corpus.measures, clause_before) and not sof:
            continue
        whole_key, own, whole_text = None, None, ""
        if of:
            whole_key = _whole_key(corpus.measures, of.group("whole"))
            own = of.group("own")
        if sof and not whole_key:
            whole_key = _whole_key(corpus.measures, sof.group("whole"))
        if whole_key is None and not verb and not sof:
            continue                       # "70% of the time", a bare percentage: not a share
        if whole_key is None and verb:
            whole_key, own, whole_text = last_whole if last_whole else ("unspecified", None, "")
        # the part: "X's share of", "share of Y from X", else the words before the verb
        if sof and (sof.group("part1") or sof.group("part2")):
            part = " ".join((sof.group("part1") or sof.group("part2")).lower().split())
            linked = corpus.links(part)
            if linked:
                part = str(corpus.names.get(linked[0].entity_ids[0]) or part).casefold()
        else:
            vend = lo + (verb.start() if verb else len(clause_before))
            part = _partition(corpus, doc_id, a, sent, lo, vend)
        eid = _owner(corpus, doc_id, own) or corpus.subject(doc_id)
        if not eid:
            continue
        last_whole = (whole_key, own, whole_text or (of.group("whole") if of else ""))
        end = m.end() + (of.end() if of else 0)
        spans.append((s0, end))
        # an inherited whole brings its own qualifiers ("recurring" in "recurring revenue")
        sc = scope_of(sent[lo:end], "share", year, extra=whole_text if not of else "",
                      fy_start=getattr(corpus, "fy_start", 1))
        sc.update({"share_of": whole_key, "partition": part or "unspecified"})
        basis = "possessive" if own and _owner(corpus, doc_id, own) else "document_subject"
        out.append(_claim(
            source_kind="text", entity_id=eid, entity=corpus.names.get(eid, eid),
            entity_basis=basis, aspect="share", kind="stock", vtype="number", value=val,
            value_text=val["text"], doc_id=doc_id, char_start=a, char_end=b,
            chunk_id=corpus.chunk_of(doc_id, a, b), quote=sent, scope=sc,
            doc_date=doc["date"], trust=None))
        clause_lo = end
    return out, spans
