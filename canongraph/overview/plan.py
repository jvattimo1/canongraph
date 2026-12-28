"""cg242 item 1 - ONE reading plan per document of the project.

Every current document gets one record, worked out with no model call and stored with the Overview's
base (`base["plan"]`):

    kind      what the document IS: company_narrative (memorandum, presentation, report), dd_report,
              statement_workbook (model, databook), register (a list of contracts, customers, sites,
              people, systems; also an unanswered request list), qa_document (a request list with
              responses, a questions log, a questionnaire), contract, call, market_research,
              comparison, other_company, older_version, other (unknown).
    about     subject | market | several | other_company | parent_group | unknown
    feeds     the Overview sections its TABLES and text may feed (figures, statement, measures, sites,
              people, systems, vendors, customers). Market research, a comparison study, another
              company's document and the parent group's tables feed none of them. A document of an
              unknown kind feeds a section only through a reader that finds the subject's own table in
              it (`via_reader`).
    readers   which readers apply: statement table, register, people table, measures table,
              question-and-answer rows, narrative questions.
    coverage  after a build: per reader what was read (sheets, pages, rows, characters), the facts it
              gave per section, and what was skipped with a reason of a closed list (SKIP_REASONS).

The readers take their candidate documents FROM the plan (`Plan.excluded(section)`,
`Plan.older_ids()`): on documents whose kind already allowed it the plan changes nothing; only the new
kinds (market research, question-and-answer documents) add to it.
"""
from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Optional, Set

SECTIONS = ("figures", "statement", "measures", "sites", "people", "systems", "vendors", "customers")
KINDS = ("company_narrative", "dd_report", "statement_workbook", "register", "qa_document", "contract",
         "call", "market_research", "comparison", "other_company", "older_version", "template", "other")
ABOUT = ("subject", "market", "several", "other_company", "parent_group", "unknown")
READERS = ("statement table", "register", "people table", "measures table",
           "question-and-answer rows", "narrative questions")
# the closed list of reasons a document (or some of its rows) was not read
SKIP_REASONS = ("unanswered rows", "over the call budget", "set aside", "older version",
                "no table of that kind", "market research", "nothing stated", "template")
# kinds that feed none of the company's sections (cg294: the adviser's own report template is one)
NO_FEED = ("market_research", "comparison", "other_company", "template")
TABLE_READERS = ("statement table", "register", "people table", "measures table")


def _kind_of_role(role: Optional[str], doctype: Optional[str]) -> Optional[str]:
    if role in ("cim", "management_presentation") or doctype == "investor_deck":
        return "company_narrative"
    if role and (role.endswith("_dd") or role == "dd_report") or doctype in ("fdd", "cdd", "legal_dd", "dd_report"):
        return "dd_report"
    if role == "financial_model" or doctype == "financial_model":
        return "statement_workbook"
    if role in ("engagement", "process_letter", "errata") or doctype == "contract":
        return "contract" if role != "errata" else "company_narrative"
    if role in ("request_list", "requirements", "project_plan", "status_report", "steering") or \
            doctype in ("ip_schedule", "cap_table", "census", "org_chart", "pipeline_export"):
        return "register"
    if doctype in ("board_pack", "deal_note", "deck", "collateral", "policy"):
        return "company_narrative"
    return None


def _documents(store) -> List[Dict[str, Any]]:
    """Every current document: id, name, size, opening, and whether it is a recorded call."""
    from . import keydocs as K
    try:
        rows = store.query("SELECT doc_id, source, LENGTH(text) AS chars, substr(text, 1, ?) AS head, "
                           "extraction_meta FROM document ORDER BY doc_id", (K.HEAD_CHARS,))
    except Exception:  # noqa: BLE001
        rows = [{"doc_id": d["doc_id"], "source": d.get("source"), "chars": len(d.get("text") or ""),
                 "head": (d.get("text") or "")[:4000], "extraction_meta": d.get("extraction_meta")}
                for d in store.current_documents()]
    out = []
    for r in rows:
        src = str(r.get("source") or r["doc_id"])
        if src.startswith("session:") or str(r["doc_id"]).startswith("notes/"):
            continue
        em = r.get("extraction_meta")
        call = K.call_meta(em)
        out.append({"doc_id": r["doc_id"], "name": src, "chars": int(r.get("chars") or 0),
                    "head": str(r.get("head") or ""), "call": bool(call)})
    return out


class Plan:
    """{doc_id: record} and the questions the readers ask of it."""

    def __init__(self, records: Dict[str, Dict[str, Any]], older: Iterable[str] = ()):
        self.records = records
        self.older = set(older)

    # ── what the readers ask ───────────────────────────────────────────────────────────────
    def excluded(self, section: Optional[str] = None) -> Set[str]:
        """The documents whose tables never feed `section` (None: any): market research, a comparison,
        another company's document and the parent group's tables."""
        out = set()
        for d, r in self.records.items():
            if r["kind"] in NO_FEED or r["about"] == "parent_group":
                if section is None or section not in r["feeds"]:
                    out.add(d)
        return out

    def older_ids(self) -> List[str]:
        return sorted(self.older)

    def kind(self, doc_id: str) -> str:
        return (self.records.get(doc_id) or {}).get("kind") or "other"

    def of_kind(self, *kinds: str) -> List[str]:
        return sorted(d for d, r in self.records.items() if r["kind"] in kinds)

    def feeds(self, doc_id: str, section: str) -> bool:
        r = self.records.get(doc_id)
        return bool(r) and (section in r["feeds"] or section in r.get("via_reader", []))

    # ── what the base keeps ────────────────────────────────────────────────────────────────
    def to_json(self) -> Dict[str, Dict[str, Any]]:
        return json.loads(json.dumps(self.records))

    def kinds_count(self) -> Dict[str, int]:
        c: Dict[str, int] = {}
        for r in self.records.values():
            c[r["kind"]] = c.get(r["kind"], 0) + 1
        return c


def build(store, ctx=None, *, market: Optional[Dict[str, Dict[str, Any]]] = None,
          qa: Optional[Dict[str, Dict[str, Any]]] = None, older: Iterable[str] = (),
          key_ids: Iterable[str] = (), types: Optional[Dict[str, str]] = None,
          docs: Optional[List[Dict[str, Any]]] = None, templates: Optional[Dict[str, Dict[str, Any]]] = None) -> Plan:
    """The plan of every current document. `ctx`: `subject.Context` (which documents are about another
    company, compare several, or are the parent group's). `market`: `market.find`'s documents. `qa`: `qa.scan`'s
    summary per document. No call, no table read beyond what those two already read."""
    from . import keydocs as K
    docs = docs if docs is not None else _documents(store)
    types = types if types is not None else K._doctypes(store)
    older = set(older)
    if templates is None:                           # cg294: placeholders, not facts (rules only)
        try:
            from . import template as TP
            templates = TP.find(store, docs)
        except Exception:  # noqa: BLE001
            templates = {}
    market = market or {}
    qa = qa or {}
    keys = set(key_ids)
    group = set(getattr(ctx, "group", ()) or ())
    recs: Dict[str, Dict[str, Any]] = {}
    for d in docs:
        did = d["doc_id"]
        about_rec = (getattr(ctx, "about", {}) or {}).get(did) or {}
        role, signal = K.role_of(d["name"], d["head"], types.get(did))
        how = ""
        if about_rec.get("about") == "other" and about_rec.get("market"):
            kind, about, how = "market_research", "market", about_rec.get("how") or "market"
        elif about_rec.get("about") == "other" and about_rec.get("compares"):
            kind, about, how = "comparison", "several", about_rec.get("how") or "comparison"
        elif about_rec.get("about") == "other":
            kind, about, how = "other_company", "other_company", \
                (f"about another company ({about_rec['company']})" if about_rec.get("company") else "names another company")
        elif did in market:
            kind, about, how = "market_research", "market", market[did].get("how") or "market"
        elif did in templates:
            kind, about, how = "template", "unknown", templates[did].get("why") or "placeholders"
        elif d.get("call"):
            kind, about, how = "call", "subject", "recorded call"
        elif did in older:
            kind, about, how = "older_version", "unknown", "an older version of another document"
        elif did in qa and qa[did].get("answered"):
            kind, about, how = "qa_document", "subject", "request / response columns"
        else:
            k = _kind_of_role(role, types.get(did))
            if k is None:
                k = "other"
            kind = k
            about = "subject" if about_rec.get("about") == "subject" else "unknown"
            how = f"{role} ({signal})" if role else (f"document type {types.get(did)}" if types.get(did) else "")
        if did in group and kind not in NO_FEED:
            about = "parent_group"
        feeds: List[str] = []
        via: List[str] = []
        if kind in NO_FEED or about == "parent_group" or kind == "older_version":
            pass
        elif kind in ("other", "call"):
            via = list(SECTIONS) if kind == "other" else ["people"]
        else:
            feeds = list(SECTIONS)
        readers: List[str] = []
        if kind not in NO_FEED and kind != "older_version" and about != "parent_group":
            if kind == "qa_document":
                readers.append("question-and-answer rows")
            if kind != "call":
                readers += list(TABLE_READERS)
            if did in keys:
                readers.append("narrative questions")
        recs[did] = {"doc_id": did, "name": d["name"], "kind": kind, "about": about, "how": how,
                     "feeds": feeds, "via_reader": via, "readers": readers, "key": did in keys,
                     "coverage": None}
    return Plan(recs, older)


def with_keys(plan: Plan, key_ids: Iterable[str]) -> Plan:
    """The plan after the key documents are chosen: marks them and adds the narrative reader."""
    keys = set(key_ids)
    for d, r in plan.records.items():
        r["key"] = d in keys
        if d in keys and "narrative questions" not in r["readers"] and r["kind"] not in NO_FEED \
                and r["about"] != "parent_group":
            r["readers"].append("narrative questions")
        if d not in keys and "narrative questions" in r["readers"]:
            r["readers"].remove("narrative questions")
    return plan


# ── what was read, after a build ─────────────────────────────────────────────────────────────

_SLOT_SECTION = (("t_systems", "systems"), ("t_vendors", "vendors"), ("t_customers", "customers"), ("t_sites", "sites"),
                 ("t_team", "people"), ("t_financials", "statement"), ("pnl", "statement"), ("q|", "statement"),
                 ("key_people", "people"), ("km|", "measures"))


def _section_of(slot: str) -> str:
    s = str(slot or "")
    for pre, sec in _SLOT_SECTION:
        if s.startswith(pre):
            return sec
    return "figures"


# the page's list sections whose ROWS cite their document (a row is one fact of its section, whatever sub-facts it has)
_ROW_SECTIONS = (("locations", "sites"), ("people", "people"), ("people_other", "people"), ("technology", "systems"),
                 ("vendors", "vendors"), ("customers", "customers"), ("headcount", "people"))


def row_sources(sec: Dict[str, Any]) -> Dict[str, Dict[str, int]]:
    """cg245: {doc_id: {section: rows}} of the page's list sections: a site, person, system, vendor or customer row
    counts once for each document it cites (its own source, a person's `appears`, a merged row's `sources`). The fact
    index alone holds only the rows' numeric sub-facts, so a site register or a management table that fed the page
    was listed as having fed nothing ("no table of that kind")."""
    out: Dict[str, Dict[str, int]] = {}
    for key, section in _ROW_SECTIONS:
        for row in (sec or {}).get(key) or []:
            if not isinstance(row, dict):
                continue
            docs = set()
            for src in [row.get("source")] + list(row.get("sources") or []) + \
                    [a.get("source") for a in row.get("appears") or [] if isinstance(a, dict)] + \
                    [((row.get("count") or {}) if isinstance(row.get("count"), dict) else {}).get("source")]:
                d = (src or {}).get("doc_id") if isinstance(src, dict) else None
                if d:
                    docs.add(d)
            for d in docs:
                out.setdefault(d, {})
                out[d][section] = out[d].get(section, 0) + 1
    return out


def fill_coverage(plan: Plan, cells: Dict[str, Dict[str, Any]], recs: Dict[str, Dict[str, Any]],
                  key_ids: Iterable[str], qa_live: Optional[Dict[str, Dict[str, Any]]] = None,
                  km_docs: Optional[Dict[str, int]] = None, rows: Optional[Dict[str, Dict[str, int]]] = None) -> Plan:
    """Per document: `coverage` {facts {section: n}, read {reader: what}, phrase, skipped}. `cells`: the page's
    fact index (slot, source doc); `recs`: the key documents' stored answers (the request lists carry `qa`);
    `qa_live`: this build's request-list coverage (a budget that cut one short); `km_docs`: key measures per document."""
    keys = set(key_ids)
    facts: Dict[str, Dict[str, int]] = {}
    for c in cells.values():
        d = c.get("doc_id")
        if d:
            sec = _section_of(c.get("slot"))
            facts.setdefault(d, {})
            facts[d][sec] = facts[d].get(sec, 0) + 1
    for d, n in (km_docs or {}).items():
        facts.setdefault(d, {})["measures"] = n
    for d, by in (rows or {}).items():           # cg245: a list section counts its rows (never fewer than its sub-facts)
        for sec_, n in by.items():
            facts.setdefault(d, {})
            facts[d][sec_] = max(facts[d].get(sec_, 0), n)
    for did, r in plan.records.items():
        f = dict(sorted(facts.get(did, {}).items()))
        read: Dict[str, Any] = {}
        phrase: List[str] = []
        skipped: Optional[str] = None
        rec = recs.get(did)
        qa = (rec or {}).get("qa") or (qa_live or {}).get(did)
        if r["kind"] == "market_research":
            skipped = "market research"
        elif r["kind"] == "template":
            skipped = "template"
        elif r["kind"] in ("comparison", "other_company") or r["about"] == "parent_group":
            skipped = "set aside"
        elif r["kind"] == "older_version":
            skipped = "older version"
        if qa:
            sheets = qa.get("sheets") or []
            read["question-and-answer rows"] = {"sheets": len(sheets), "answered": qa["pairs"], "requests": qa["requests"],
                                                  "read": qa["read"], "not_read": qa["not_read"], "skipped": qa.get("skipped") or {}}
            phrase.append(f"{len(sheets)} of {len(sheets)} sheets" if not qa["not_read"] else f"{len(sheets)} sheets")
            phrase.append(f"{qa['read']} of {qa['requests']} answered rows" if not qa["not_read"]
                          else f"{qa['read']} of {qa['pairs']} answered rows read, {qa['not_read']} not read (over the call budget)")
            if qa["not_read"] and not skipped:
                skipped = "over the call budget" if not f else None
            if qa.get("skipped") and not qa["not_read"]:
                read["question-and-answer rows"]["unanswered"] = sum(qa["skipped"].values())
        elif did in keys and r["kind"] not in NO_FEED:
            if rec is not None:
                n = len(rec.get("answers") or [])
                read["narrative questions"] = {"answers": n, "calls": rec.get("followups", 0) + 1}
                phrase.append("read in full")
            elif not f:
                skipped = "over the call budget"
        if not phrase and f and not skipped:
            phrase.append("tables read")
        if not f and not skipped:
            skipped = "nothing stated" if did in keys or qa else "no table of that kind"
        r["coverage"] = {"facts": f, "read": read, "phrase": " · ".join(phrase), "skipped": skipped}
    return plan
