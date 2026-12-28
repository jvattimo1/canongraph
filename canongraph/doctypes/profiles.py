"""The extraction ROUTE per document type (cg36).

A route says what the graph may take from a document of that kind. It is applied in two places
with ONE predicate (`allows`), so a fresh import and an existing memory agree:

  * at extraction (`filter_found` in server._spotter_pass): a search-only document is not read by
    the model at all; for the others the findings the route excludes are not filed;
  * after a batch, retroactively (admission.plan, `WHY_DOCTYPE`): an ENGINE-written node or edge
    whose every source is a document whose route excludes it is kept out of the graph view with
    the reversible `demotion` marker — and promoted back if the type is corrected.

Nothing is deleted: the text stays searchable (chunks, keyword and vector indexes, the `tables`
tool) whatever the route.

ROUTES
  policy           search only: policies, terms and conditions, templates, HR boilerplate
  contract         parties (organizations, people), places (governing law), dates, terms; no
                   products/technology/metric nodes from prose
  board_pack       everything (KPIs by period, people and roles, decisions)
  pipeline_export, financial_model, census
                   a WORKBOOK is read through the TABLE MAPPER; from its other cells only the
                   names of people and organizations (no other kind, no relation); a document of
                   these types with no table (a PDF, a memo) is read in full
  transcript       people, organizations, topics; a model relation is HELD (review) unless a
                   deterministic pattern states it (prose patterns are cue-based by construction)
  collateral       products, technology, services, organizations; no people or metrics
  dd_report, deck, org_chart, other
                   everything (the default route)
"""
from __future__ import annotations

import re
from typing import Any, Dict, FrozenSet, Optional

ALL = None  # every class

# semantic classes a topology's type keys map to (by name: memories name their types freely)
_CLASS_RX = (
    ("person", re.compile(r"^(?:person|people|individual|employee|contact|executive|"
                          r"staff|founder|director|officer)s?$")),
    ("organization", re.compile(r"^(?:organi[sz]ation|company|org|customer|client|vendor|"
                                r"competitor|investor|firm|supplier|partner|acquirer|"
                                r"counterparty|party|bank|fund|lender)s?$")),
    ("product", re.compile(r"^(?:product|offering|module|solution|brand)s?$")),
    ("technology", re.compile(r"^(?:technology|technologies|system|tool|platform|software|"
                              r"application|app|stack)s?$")),
    ("service", re.compile(r"^(?:service|capability|capabilities)s?$")),
    ("location", re.compile(r"^(?:location|country|city|region|place|jurisdiction|"
                            r"geography|site|office)s?$")),
    ("topic", re.compile(r"^(?:topic|theme|issue|risk|subject|concern|finding)s?$")),
    ("metric", re.compile(r"^(?:metric|kpi|measure|figure)s?$")),
    ("event", re.compile(r"^(?:event|meeting|deal|transaction|date|milestone)s?$")),
    ("project", re.compile(r"^(?:project|initiative|program|programme|workstream)s?$")),
    ("dataset", re.compile(r"^dataset$")),
)


def type_class(entity_type: Optional[str]) -> str:
    """'person' / 'organization' / … / 'other' for a topology type key."""
    k = re.sub(r"[^a-z]+", "_", str(entity_type or "").casefold()).strip("_")
    for cls, rx in _CLASS_RX:
        if rx.match(k) or rx.match(k.replace("_", "")):
            return cls
    return "other"


ROUTES: Dict[str, Dict[str, Any]] = {
    "policy": {"graph": False},
    "contract": {"graph": True, "classes": frozenset({"person", "organization", "location",
                                                      "event", "dataset"})},
    "board_pack": {"graph": True},
    "pipeline_export": {"graph": True, "tables_first": True},
    "financial_model": {"graph": True, "tables_first": True},
    "census": {"graph": True, "tables_first": True},
    "transcript": {"graph": True, "classes": frozenset({"person", "organization", "topic",
                                                        "dataset"}),
                   "hold_model_relations": True},
    "collateral": {"graph": True, "classes": frozenset({"product", "technology", "service",
                                                        "organization", "dataset"})},
    "dd_report": {"graph": True},
    # A2: finer due-diligence kinds read like a general DD report (everything)
    "fdd": {"graph": True},
    "cdd": {"graph": True},
    "legal_dd": {"graph": True},
    # A2: an expert call is a conversation: read like a transcript
    "expert_call": {"graph": True, "classes": frozenset({"person", "organization", "topic",
                                                         "dataset"}),
                    "hold_model_relations": True},
    # A2: a cap table is a workbook of holders and holdings: tables first
    "cap_table": {"graph": True, "tables_first": True},
    # A2: an IP schedule's class text (names of marks, patents, filings) is search-only; only
    # its table rows (if the mapper finds a table) may become findings. `prose: False` also
    # tells the extractor not to run the model over it.
    "ip_schedule": {"graph": True, "tables_first": True, "prose": False,
                    "classes": frozenset({"dataset"})},
    # A2: release notes are product collateral
    "release_notes": {"graph": True, "classes": frozenset({"product", "technology", "service",
                                                           "organization", "dataset"})},
    "investor_deck": {"graph": True},
    "deal_note": {"graph": True},
    "deck": {"graph": True},
    "advisor_analysis": {"graph": True},
    "org_chart": {"graph": True},
    "other": {"graph": True},
}
DEFAULT = {"graph": True}

PROSE_EXTRACTORS = frozenset({"gliner2", "pattern"})


def route(doc_type: Optional[str]) -> Dict[str, Any]:
    return ROUTES.get(doc_type or "other", DEFAULT)


def reads_prose(doc_type: Optional[str]) -> bool:
    """May the model read this kind of document's prose at all? (False: only its tables.)"""
    return bool(route(doc_type).get("prose", True))


def describe(doc_type: Optional[str]) -> str:
    """One line for a person: how this kind of document is read for the graph."""
    r = route(doc_type)
    if not r.get("graph", True):
        return "searchable only — not read for the graph"
    parts = []
    if r.get("prose") is False:
        parts.append("text searchable only; table rows read for the graph")
    elif r.get("tables_first"):
        parts.append("tables read for the graph; prose only when there is no table")
    if r.get("classes"):
        parts.append("only " + ", ".join(sorted(c for c in r["classes"] if c != "dataset")))
    if r.get("hold_model_relations"):
        parts.append("relations held for review unless clearly stated")
    return "; ".join(parts) or "read for the graph in full"


def allows(doc_type: Optional[str], kind: str, cls: str, extractor: Optional[str],
           has_tables: bool = False) -> bool:
    """May a finding of `kind` ('entity' | 'relationship'), about a node of class `cls` (for a
    relationship: either end's class must be allowed), from `extractor`, come from a document of
    `doc_type`? Findings a person or an agent wrote are never excluded by a route."""
    if extractor not in ("gliner2", "pattern", "table"):
        return True
    r = route(doc_type)
    if not r.get("graph", True):
        return extractor == "table"      # search-only text; a table's rows are still mapped
    if r.get("tables_first") and has_tables and extractor in PROSE_EXTRACTORS:
        return False
    classes: Optional[FrozenSet[str]] = r.get("classes")
    if classes is not None and extractor in PROSE_EXTRACTORS and cls not in classes:
        return False
    if kind == "relationship" and r.get("hold_model_relations") and extractor == "gliner2":
        return False
    return True


def filter_found(found: Dict[str, Any], doc_type: Optional[str], has_tables: bool,
                 counts: Dict[str, int]) -> Dict[str, Any]:
    """The spotter's findings for one chunk with what the route excludes removed (counted by
    reason in `counts`). Relations the route HOLDS (transcripts) are kept here — the caller files
    them held (`held_reason`), for review rather than lost."""
    r = route(doc_type)
    if r is DEFAULT or (r.get("graph", True) and not r.get("classes")
                        and not r.get("hold_model_relations")
                        and not (r.get("tables_first") and has_tables)):
        return found
    keep, dropped = [], set()
    for e in found.get("entities") or []:
        cls = type_class(e.get("entity_type"))
        if allows(doc_type, "entity", cls, "gliner2", has_tables):
            keep.append(e)
        else:
            k = f"doctype {doc_type}: {cls} not read from this kind of document"
            counts[k] = counts.get(k, 0) + 1
            dropped.add((e.get("start"), e.get("end")))
    rels = []
    for rel in found.get("relations") or []:
        h, t = rel.get("head") or {}, rel.get("tail") or {}
        if (h.get("start"), h.get("end")) in dropped or (t.get("start"), t.get("end")) in dropped:
            k = f"doctype {doc_type}: relation with an excluded end"
            counts[k] = counts.get(k, 0) + 1
            continue
        if r.get("tables_first") and has_tables:
            k = f"doctype {doc_type}: prose relation in a workbook"
            counts[k] = counts.get(k, 0) + 1
            continue
        rels.append(rel)                 # held (transcripts) by `held_reason`, not dropped
    return {**found, "entities": keep, "relations": rels}


def held_reason(doc_type: Optional[str]) -> Optional[str]:
    """Why a model-read relation from this kind of document is held for review (None: not)."""
    if route(doc_type).get("hold_model_relations"):
        return (f"read from a {str(doc_type).replace('_', ' ')}: a relation the model reads in "
                "conversation is held for review unless a pattern states it")
    return None
