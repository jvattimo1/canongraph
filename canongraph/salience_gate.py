"""cg80 TAG LESS — file only what is SALIENT, so the graph stays a map and Needs you stays short.

WHY. Answers come from documents (rounds 3-5); the graph's job is navigation. Measured on a
1,067-file deal-flow memory built with the earlier core: most nodes had no edge, and the junk that
reached the graph or the review queue had recognisable shapes — table furniture ("Table 1",
"Total"), a generic document kind as a "document" ("INVESTMENT COMMITTEE MEMO"), an undated event
("Management meeting", "Transaction"), a measure with no figure ("revenue", "Weak growth"), a
one-word verdict as a "decision" ("Pass"), a bare "risk".

WHAT. `filter_found(found, text, counts)` runs on the extractor's findings for one chunk, after
admission's name checks (canongraph/admission.py) and before anything is proposed. It drops:

  * any finding whose NAME is junk (`junk_name`): table / figure / exhibit / page labels, totals and
    placeholders, a name made only of generic document-kind words, an id-like string;
  * an EVENT whose sentence states no date or period (a date / event is a DATED occurrence);
  * a FIGURE (`metric`) whose sentence states no number besides the name itself;
  * a DECISION or a RISK stated in fewer than two words ("Pass", "risk");
  * every relation with a dropped endpoint.

The text stays indexed and searchable; only the tag is not filed. Counts per reason go into the
pass report (`counts`, the same dict admission fills). `CG_TAG_LESS=off` turns it off.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, Optional

# A label word ALONE or followed by a label ("Table 2", "Exhibit A", "Section 12.3", "Fig. 4") —
# never a word that only starts like one ("Tableau", "Figma", "Rowan", "Sourcefire").
_FURNITURE = re.compile(
    r"^(?:table|tab|figure|fig\.?|exhibit|appendix|annex|chart|graph|slide|page|section|note|"
    r"sheet|item|row|column|footnote|source)s?"
    r"(?:\s+(?:no\.?\s*)?(?:\d+[a-z]?(?:\.\d+)*|[ivxlc]+|[a-z])|\s*\d+[a-z]?(?:\.\d+)*)?[.:)]?$",
    re.IGNORECASE)
_PLACEHOLDER = frozenset("""
total totals subtotal sub-total grand-total sum average avg mean median n/a na nil none tbd tbc tba
other others misc miscellaneous various unknown unspecified see above below etc
""".split()) | frozenset({"grand total", "see above", "see below", "not applicable", "to be confirmed",
                          "to be determined", "all other", "other income", "other costs"})
# Words that name a KIND of document, not a document: a name made only of these (and connectors)
# is a generic reference ("the IC memo", "INVESTMENT COMMITTEE MEMO", "Management presentation").
_DOC_KIND = frozenset("""
memo memorandum deck presentation report reports pack board update summary overview cim im ioi loi
nda teaser email mail letter note notes minutes agenda brief briefing paper whitepaper proposal
draft final version v1 v2 investment committee ic management information confidential appendix
model spreadsheet workbook file document documents attachment slides slide transcript call
""".split())
_CONNECT = frozenset({"of", "and", "&", "for", "the", "a", "an", "to", "on", "in", "-", "–"})
_DATE = re.compile(
    r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b|\b(?:19|20)\d{2}\b|"
    r"\bQ[1-4]\b|\bH[12]\b|\bFY\s?'?\d{2,4}\b|\b\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\b|"
    r"\b(?:mon|tues|wednes|thurs|fri|satur|sun)day\b|\b(?:today|tomorrow|yesterday|"
    r"next|last|this)\s+(?:week|month|quarter|year)\b", re.IGNORECASE)
_NUMBER = re.compile(r"(?<![A-Za-z])[-+~≈<>]?[$€£¥]?\d[\d,.]*\s*(?:%|x|k|m|mm|bn|b|million|"
                     r"billion|thousand|bps|pp)?(?![A-Za-z])", re.IGNORECASE)


def enabled() -> bool:
    return (os.getenv("CG_TAG_LESS") or "on").strip().lower() not in ("0", "off", "false", "no")


def junk_name(name: str, entity_type: Optional[str] = None) -> Optional[str]:
    """Why `name` is not a thing worth a tag — or None. A pure function of the name (and type)."""
    n = " ".join(str(name or "").split()).strip(" .,:;")
    if not n:
        return "empty"
    low = n.casefold()
    if _FURNITURE.match(n):
        return "a table, figure or page label"
    if low in _PLACEHOLDER or low.removeprefix("the ") in _PLACEHOLDER:
        return "a total or placeholder"
    words = [w for w in re.split(r"[\s/]+", low) if w]
    if entity_type in (None, "document", "organization", "project", "event") and words and \
            all(w.strip("()[].,:;'\"") in _DOC_KIND | _CONNECT for w in words):
        return "a kind of document, not a document"
    if re.fullmatch(r"[\W\d_]+", n):
        return "no letters"
    try:
        from .display import is_idlike
        if is_idlike(n) and not _model_name(n, entity_type):
            return "an id-like string, not a name"
    except Exception:  # noqa: BLE001 - the heuristic is optional
        pass
    return None


# Types whose names are often model numbers ("C9300X", "SX1250", "A320neo") — review cg80 I6.
_PRODUCT_TYPES = frozenset({"product", "technology", "service", "system", "product_line"})
_HEXY = re.compile(r"(?:[0-9a-f]{8,}|[0-9a-f]{4,}(?:-[0-9a-f]{4,})+)", re.IGNORECASE)


def _model_name(n: str, entity_type: Optional[str]) -> bool:
    """A product name with a model number: a capitalised brand word plus a model ("Airbus
    A320neo"), or a letters-and-digits model filed as a product / technology / service. A
    hex run or a UUID-like token is never one."""
    toks = re.findall(r"[A-Za-z0-9]+", n)
    if not toks or any(_HEXY.fullmatch(t) and any(c.isdigit() for c in t) for t in toks):
        return False
    if not any(re.search(r"[A-Za-z]", t) and re.search(r"\d", t) for t in toks):
        return False
    if entity_type in _PRODUCT_TYPES:
        return True
    return len(toks) >= 2 and any(re.fullmatch(r"[A-Z][a-z]{2,}", t) for t in toks)


def _sentence(text: str, start: int, end: int) -> str:
    try:
        from .spotter import _sentence_span
        a, b = _sentence_span(text, start, end)
        return text[a:b]
    except Exception:  # noqa: BLE001
        return text[max(0, start - 200):end + 200]


def finding_reason(e: Dict[str, Any], text: str) -> Optional[str]:
    """Why one extracted ENTITY is not salient — or None to keep it."""
    et = e.get("entity_type")
    name = str(e.get("text") or "")
    why = junk_name(name, et)
    if why:
        return why
    words = name.split()
    start, end = int(e.get("start") or 0), int(e.get("end") or 0)
    props = e.get("properties") or {}
    if et == "event":
        if _DATE.search(name) or props.get("date"):
            return None
        if not text or not _DATE.search(_sentence(text, start, end)):
            return "an event with no date"
    elif et == "metric":
        if props.get("value"):
            return None
        sent = _sentence(text, start, end) if text else ""
        rest = sent.replace(name, " ")
        if not _NUMBER.search(rest):
            return "a measure with no figure"
    elif et in ("decision", "risk"):
        if len(words) < 2:
            return f"a one-word {et}"
    elif et in UNNAMED_TYPES and not _named(name):
        return f"a generic phrase, not a named {et}"
    return None


# A project or a contract is a NAMED thing ("Project Atlas", "the Master Services Agreement"):
# "cloud migration" or "new plan" is a phrase, not one (measured in a round 4 room: three such
# waited in Needs you as "not a name"). A date / event, a risk or a decision may be a phrase.
UNNAMED_TYPES = ("project", "contract")


def _named(name: str) -> bool:
    return any(c.isupper() or c.isdigit() for c in str(name or ""))


def filter_found(found: Dict[str, Any], text: str, counts: Dict[str, int]) -> Dict[str, Any]:
    """The chunk's findings with the non-salient entities — and every relation touching one —
    removed. `counts` is incremented per reason."""
    if not enabled() or not found:
        return found
    keep, dropped = [], set()
    for e in found.get("entities") or []:
        why = finding_reason(e, text)
        if why:
            key = "tag less: " + why
            counts[key] = counts.get(key, 0) + 1
            dropped.add((e.get("start"), e.get("end")))
        else:
            keep.append(e)
    rels = []
    for r in found.get("relations") or []:
        h, t = r.get("head") or {}, r.get("tail") or {}
        bad = None
        for end, typ in ((h, r.get("from_type")), (t, r.get("to_type"))):
            if (end.get("start"), end.get("end")) in dropped:
                bad = "an endpoint is not salient"
                break
            why = junk_name(str(end.get("text") or ""), typ)
            if why:
                bad = why
                break
        if bad:
            key = "tag less: relation: " + bad
            counts[key] = counts.get(key, 0) + 1
        else:
            rels.append(r)
    return {**found, "entities": keep, "relations": rels}
