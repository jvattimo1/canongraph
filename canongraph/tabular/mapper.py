"""Tables -> graph: a deterministic mapper from extracted tables to cited findings (CanonGraph 2.4).

WHY. A spreadsheet is the most structured thing a person drops in, and it produced the least
structured graph. Measured on a real memory: 92.8% of 2,306 nodes had no relationship, and 1,281 of
those were mentioned ONLY in table rows. GLiNER2 read each flattened `a | b | c` row line as prose,
picked the account names out of it as organizations (and sometimes the owners as persons), and
nothing turned the ROW — the thing that says "this opportunity is for that account and owned by that
person" — into edges or properties. Hundreds of lone nodes, each a real name with no context.

WHAT IT DOES. For every table in a document (`table_catalog` + the `xt_*` rows + the cell provenance
the table projection already holds), infer a ROLE for each column from its heading and its values:

  entity     the column names things of a topology type — Account / Customer / Company ->
             organization, Owner / Rep / Contact -> person, Country / City -> place, Product /
             Service / Technology / Project -> whichever of those types the memory has
  identifier the row's own name — Opportunity / Deal / Project / Task … — when the memory has a
             type for it and the column's values are (near) unique
  attribute  everything else with values: numbers, currency, dates, stages, categories
  (skipped)  generated headings (col3), running numbers (#, Row #), very long free text

and then, per row:

  * WITH an identifier: one row entity (e.g. an `opportunity`) carrying the row's attributes as
    properties, related to each entity column's value along the declared relationship the heading
    names (Account -> `for_account`, Owner -> `owned_by`, Project -> `task_of` …);
  * WITHOUT one: the entity columns related to each other where a heading pair names a declared
    relationship (Contact + Company -> `works_at`, Company + Country -> `located_in`, Customer +
    Vendor -> `customer_of` …), and the attributes attached to the PRIMARY entity — only when that
    entity appears once in the table (a value per row of a repeated account would be a guess).

A table whose shape is a SUMMARY is left a table: a pivot (period or segment headings), a
time series (Quarter / Month in the first column and no identifier), rows labelled total/subtotal.

GROUNDED, NEVER GUESSED. Every finding cites the cells it came from: an entity its cell, a row
entity the row's line in the document text (which contains every property value it carries), an
edge the row line holding both endpoints. `signals.table` names the table, row and columns, so a
reviewer can open the cell. A relationship is only ever one the TOPOLOGY declares between those two
types and one the HEADING names — no heading, no edge (an Owner column and an Account column never
become `works_at`). Nothing here writes: the findings go through `propose` like every extractor's,
so resolution (a cell that says "Harborline Freight" lands on the organization the prose already
named), content-addressed dedup, the autonomy policy and the activity feed all apply.

OWNERSHIP. The mapper OWNS the text of every table body row (and the heading line) of every table
it looked at — mapped, skipped as a summary or capped. The spotter masks owned text before GLiNER2
reads a chunk, so a table row is never ALSO read as prose (the duplicate, mistyped organizations the
measurement found). Owned text stays searchable; it is only kept out of prose extraction.

PURE AND DETERMINISTIC: no model, no store writes; the same tables always plan the same findings.
"""
from __future__ import annotations

import bisect
import os
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

EXTRACTOR = "table"


def max_rows() -> int:
    """Rows mapped per table (the rest stay queryable in SQL and searchable, just not graphed)."""
    try:
        return max(0, int(os.getenv("CG_TABLE_GRAPH_MAX_ROWS", "2000")))
    except ValueError:
        return 2000


def max_rows_per_document() -> int:
    try:
        return max(0, int(os.getenv("CG_TABLE_GRAPH_MAX_DOC_ROWS", "5000")))
    except ValueError:
        return 5000


def enabled() -> bool:
    return (os.getenv("CG_TABLE_GRAPH") or "on").strip().lower() not in ("0", "off", "false", "no")


# ── the header lexicon ──────────────────────────────────────────────────────────────────────
#
# heading phrase (normalized words) -> (role, [type candidates, first present wins]). A ROLE is what
# the relationship hints key on: "owner" and "contact" are both people, and only one of them works
# at the account in the same row.

_CODE_WORDS = {"id", "code", "ref", "reference", "no", "number"}
_ORG = ["organization"]
_PERSON = ["person"]
_PLACE = ["place"]
_OFFER = ["product", "service", "technology"]
# a "Service" heading names a line of a transitional services schedule where the memory has one
# (carve_out: tsa_service), else an offering
_SERVICE = ["tsa_service", "product", "service", "technology"]

ENTITY_HEADERS: Dict[str, Tuple[str, List[str]]] = {}


def _h(role: str, types: List[str], *phrases: str) -> None:
    for p in phrases:
        ENTITY_HEADERS[p] = (role, types)


_h("customer", _ORG, "account", "account name", "customer", "customer name", "client",
   "client name", "prospect", "buyer", "end customer", "logo")
_h("company", _ORG, "company", "company name", "organization", "organisation", "org",
   "organization name", "organisation name", "firm", "employer")
_h("vendor", _ORG, "vendor", "supplier", "provider", "vendor name", "supplier name")
_h("partner", _ORG, "partner", "partner name", "reseller", "distributor")
_h("competitor", _ORG, "competitor", "competitor name", "competition", "rival")
_h("investor", _ORG, "investor", "investors", "lead investor", "backer")
_h("target", _ORG, "target", "target company", "acquiree")
_h("acquirer", _ORG, "acquirer", "buyer company")
_h("owner", _PERSON, "owner", "opportunity owner", "deal owner", "account owner", "sales rep",
   "rep", "account executive", "ae", "salesperson", "account manager", "csm", "assignee",
   "assigned to", "responsible", "dri", "project owner", "task owner", "manager")
_h("contact", _PERSON, "contact", "contact name", "person", "employee", "full name",
   "attendee", "participant", "interviewee", "expert", "speaker", "member")
_h("officer", _PERSON, "ceo", "cfo", "coo", "cto", "founder", "co founder", "chair",
   "chairman", "president", "managing director")
_h("author", _PERSON, "author", "written by", "authors")
_h("location", _PLACE, "country", "city", "location", "hq", "headquarters", "hq country",
   "hq city", "region", "office", "site", "port")
_h("product", _OFFER, "product", "product name", "products", "offering", "offer", "solution",
   "platform", "module")
_h("product", _SERVICE, "service", "service name", "services", "tsa service", "service line")
_h("technology", ["technology", "product"], "technology", "tech", "tool", "tech stack",
   "framework", "language", "database", "system", "systems", "system name", "application",
   "applications", "app", "software", "tool name", "tools", "technologies")
_h("project", ["project"], "project", "project name", "initiative", "program", "programme",
   "workstream")
_h("document", ["document"], "document", "report", "source document")

# Headings that name the row ITSELF: phrase -> type candidates (first present wins). A row type is
# used only when the memory's topology has it (a pack may add one — see `pack_hints`).
ROW_TYPES: Dict[str, List[str]] = {
    "opportunity": ["opportunity", "deal"], "opportunity name": ["opportunity", "deal"],
    "opportunity title": ["opportunity", "deal"], "opp": ["opportunity", "deal"],
    "opp name": ["opportunity", "deal"],
    "deal": ["opportunity", "deal"], "deal name": ["opportunity", "deal"],
    "project": ["project"], "project name": ["project"], "initiative": ["project"],
    "program": ["project"], "programme": ["project"],
    "task": ["task"], "action": ["task"], "action item": ["task"], "to do": ["task"],
    "ticket": ["bug", "task"], "issue": ["bug", "task"], "bug": ["bug"],
    "event": ["event"], "meeting": ["event"],
    "risk": ["risk"], "contract": ["contract"], "decision": ["decision"],
    "feature": ["feature"], "release": ["release"], "fund": ["fund"],
}

# (row type, column role) -> relationship keys in preference order. Tried in BOTH directions: a
# project row's Owner is `leads` (person -> project), declared the other way round.
ROW_RELATIONS: Dict[Tuple[str, str], List[str]] = {
    ("opportunity", "customer"): ["for_account"], ("opportunity", "company"): ["for_account"],
    ("opportunity", "owner"): ["owned_by"],
    ("deal", "target"): ["targets"], ("deal", "company"): ["targets"],
    ("deal", "customer"): ["for_account"], ("deal", "owner"): ["owned_by"],
    ("deal", "partner"): ["advises_on"], ("deal", "investor"): ["advises_on"],
    ("task", "owner"): ["assigned_to"], ("task", "project"): ["task_of"],
    ("project", "owner"): ["leads"], ("project", "contact"): ["works_on"],
    ("bug", "product"): ["affects"], ("bug", "owner"): ["assigned_to"],
    ("event", "contact"): ["attended"], ("event", "location"): ["held_in"],
    ("risk", "company"): ["threatens"], ("risk", "customer"): ["threatens"],
    ("contract", "company"): ["party_to"], ("contract", "customer"): ["party_to"],
    ("decision", "owner"): ["decided"],
    ("feature", "product"): ["has_feature"], ("release", "product"): ["has_feature"],
    ("fund", "company"): ["invested_in"], ("fund", "investor"): ["manages"],
}

# (role A, role B) -> relationship keys, for tables WITHOUT a row identifier. Only pairs a heading
# makes unambiguous; tried in both directions against the declared endpoints.
PAIR_RELATIONS: Dict[Tuple[str, str], List[str]] = {
    ("contact", "company"): ["works_at"], ("contact", "customer"): ["works_at"],
    ("officer", "company"): ["works_at"], ("officer", "customer"): ["works_at"],
    ("contact", "vendor"): ["works_at"], ("contact", "partner"): ["works_at"],
    ("company", "location"): ["located_in"], ("customer", "location"): ["located_in"],
    ("vendor", "location"): ["located_in"], ("competitor", "location"): ["located_in"],
    ("partner", "location"): ["located_in"],
    ("customer", "vendor"): ["customer_of"], ("customer", "company"): ["customer_of"],
    ("partner", "company"): ["partner_of"], ("competitor", "company"): ["competitor_of"],
    ("investor", "company"): ["investor_in"], ("investor", "target"): ["investor_in"],
    ("acquirer", "target"): ["acquired"],
    ("company", "product"): ["owns", "provides"], ("competitor", "product"): ["owns", "provides"],
    ("vendor", "product"): ["owns", "provides"], ("partner", "product"): ["owns", "provides"],
    ("customer", "product"): ["buys", "uses"],
    ("company", "technology"): ["uses"], ("customer", "technology"): ["uses"],
    ("competitor", "technology"): ["uses"],
    ("owner", "project"): ["leads"], ("contact", "project"): ["works_on"],
    ("author", "document"): ["authored"],
}

# Values that are never a name in a table cell.
GENERIC_VALUES = frozenset({
    "other", "others", "n/a", "na", "tbd", "tbc", "unknown", "various", "none", "-", "—", "–",
    "total", "totals", "subtotal", "sub-total", "sub total", "grand total", "all", "misc",
    "miscellaneous", "internal", "external", "yes", "no", "y", "n", "true", "false", "null", "nil",
    "any", "several", "multiple", "not applicable", "not available", "not specified",
    "unassigned", "unallocated", "blank", "new", "existing", "default", "general"})
_TOTALISH = re.compile(r"^\s*(grand\s+total|sub-?\s*total|total|totals|sum|average|avg|overall|"
                       r"all\s+\w+)\b", re.IGNORECASE)
_PERIOD = re.compile(r"^(q[1-4]|h[12]|fy\s?\d{2,4}|cy\s?\d{2,4}|(19|20)\d{2}|ytd|qtd|mtd|ltm|ttm|"
                     r"jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec|january|february|march|"
                     r"april|june|july|august|september|october|november|december|total|week\s?\d+|"
                     r"w\d+|m\d+)\b", re.IGNORECASE)
_TIME_FIRST = {"quarter", "period", "month", "year", "week", "date", "fy", "fiscal year",
               "fiscal quarter", "time", "day"}
_INDEX_HEADERS = {"#", "no", "no.", "nr", "row", "row #", "row no", "index", "idx", "s no",
                  "sr no", "item no", "line", "id #"}
_GENERATED = re.compile(r"^col\d+$")
_NAME_HEADERS = {"name", "names", "full name", "person name"}
_STAGE_HEADERS = {"stage", "status", "deal stage", "opportunity stage", "sales stage"}
_ORG_SUFFIX = re.compile(r"\b(inc|ltd|llc|plc|gmbh|ag|sa|bv|corp|corporation|company|co|group|"
                         r"holdings|labs|partners|capital|bank|university|institute|foundation|"
                         r"associates|systems|technologies|solutions|services|limited)\b\.?",
                         re.IGNORECASE)


def _person_like(vals: Sequence[Any]) -> bool:
    """Most values are 2-4 capitalised words with no digits and no company suffix."""
    ok = 0
    for v in vals:
        s = " ".join(str(v).split())
        w = s.split()
        if 2 <= len(w) <= 4 and all(x[:1].isupper() for x in w) and not any(
                c.isdigit() for c in s) and not _ORG_SUFFIX.search(s):
            ok += 1
    return bool(vals) and ok >= 0.8 * len(vals)
_MAX_ATTR_CHARS = 300


def norm_header(label: Any) -> str:
    """'Opportunity Name ($)' -> 'opportunity name'. Units in brackets, punctuation and case go."""
    s = str(label or "")
    s = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", s)
    s = re.sub(r"[_/\-]+", " ", s)
    s = re.sub(r"[^\w\s#&]", " ", s.casefold())
    return " ".join(s.split())


def _lookup(h: str, table: Dict[str, Any]) -> Optional[Any]:
    """Whole heading first; then without a trailing name/id; then its last word."""
    if not h:
        return None
    if h in table:
        return table[h]
    words = h.split()
    if len(words) > 1 and words[-1] in ("name", "id", "names"):
        short = " ".join(words[:-1])
        if short in table:
            return table[short]
    if len(words) > 1 and words[-1] in table and len(words) <= 3:
        return table[words[-1]]
    return None


# ── pack hints ──────────────────────────────────────────────────────────────────────────────

def pack_hints() -> Tuple[Dict[str, List[str]], Dict[str, List[str]], Dict[str, str]]:
    """`(row_types, relation_headers, type_pack)` contributed by the bundled packs'
    `table_hints` blocks: heading -> row type candidates, relationship key -> headings that name its
    far end, and which pack provides each row type (so a missing one can be activated)."""
    row_types: Dict[str, List[str]] = {}
    rel_headers: Dict[str, List[str]] = {}
    type_pack: Dict[str, str] = {}
    try:
        from .. import packs
        for name in packs.available():
            p = packs.load(name)
            for e in p.get("entities") or []:
                type_pack.setdefault(e["key"], name)
            th = p.get("table_hints") or {}
            for t, heads in (th.get("row_types") or {}).items():
                for hd in heads or []:
                    row_types.setdefault(norm_header(hd), [])
                    if t not in row_types[norm_header(hd)]:
                        row_types[norm_header(hd)].append(t)
            for rk, heads in (th.get("relations") or {}).items():
                rel_headers.setdefault(rk, []).extend(norm_header(x) for x in heads or [])
    except Exception:  # noqa: BLE001 - hints are an enhancement; the core lexicon stands alone
        pass
    return row_types, rel_headers, type_pack


# ── value checks ────────────────────────────────────────────────────────────────────────────

def _looks_like_a_name(text: str) -> bool:
    from ..spotter import looks_like_a_name
    return looks_like_a_name(text)


def _is_number_like(s: str) -> bool:
    t = re.sub(r"[\s,$€£¥%()+\-−–.]", "", s)
    return bool(t) and t.isdigit()


def entity_value_ok(value: Any, etype: str, max_words: int = 10) -> bool:
    """Can this cell be an entity NAME of this type? Conservative: a wrong node costs more than a
    missing one (the cell is still in the table, searchable and queryable). `max_words`: a
    table's RECORD column names its rows' own things, whose names run longer (expand.record_name)."""
    if value is None or isinstance(value, (int, float)):
        return False
    s = " ".join(str(value).split())
    if not s or len(s) > 100 or len(s.split()) > max_words:
        return False
    if s.casefold() in GENERIC_VALUES or _TOTALISH.match(s):
        return False
    if _is_number_like(s) or not any(c.isalpha() for c in s):
        return False
    if re.fullmatch(r"\d{4}-\d{2}(-\d{2})?.*", s):
        return False
    if etype == "person":
        if any(c.isdigit() for c in s) or "@" in s or len(s.split()) > 5:
            return False
        # CG 2.7: an Owner / Rep cell may hold a team, a queue or a product ("Harbor Migrations",
        # "Sales Ops") — the heading says person, the cell must still read as a personal name.
        from ..admission import person_name_shape
        return _looks_like_a_name(s) and person_name_shape(s) is None
    return _looks_like_a_name(s)


# ── the plan ────────────────────────────────────────────────────────────────────────────────

def _declared(topo) -> Tuple[set, Dict[str, Tuple[str, str]]]:
    types = {e.key for e in getattr(topo, "entities", []) or [] if not getattr(e, "retired", False)}
    rels = {}
    for r in getattr(topo, "relationships", []) or []:
        if r.from_ in types and r.to in types:
            rels[r.key] = (r.from_, r.to)
    return types, rels


def _pick_rel(keys: Iterable[str], a_type: str, b_type: str,
              rels: Dict[str, Tuple[str, str]]) -> Optional[Tuple[str, bool]]:
    """(rel_key, a_is_from) for the first key declared between these two types, either way."""
    for k in keys:
        ends = rels.get(k)
        if not ends:
            continue
        if ends == (a_type, b_type):
            return k, True
        if ends == (b_type, a_type):
            return k, False
    return None


def _first_present(cands: Sequence[str], types: set) -> Optional[str]:
    return next((t for t in cands if t in types), None)


def classify_columns(columns: List[Dict[str, Any]], rows: List[List[Any]], topo,
                     hints=None) -> Dict[str, Any]:
    """Column roles for one table. `columns` = catalog columns ({name, label, type}); `rows` =
    typed rows (one value per column, `_row` excluded). Returns
    `{columns: [{name, label, kind: entity|identifier|attribute|skip, role, type, reason}],
      identifier: idx|None, row_type, summary: reason|None, missing_row_type: (type, pack)|None}`."""
    types, _rels = _declared(topo)
    hint_rows, hint_rels, type_pack = hints if hints is not None else pack_hints()
    row_lex = dict(ROW_TYPES)
    for h, ts in hint_rows.items():
        row_lex[h] = list(dict.fromkeys(ts + row_lex.get(h, [])))
    n = len(rows)
    out_cols: List[Dict[str, Any]] = []
    for j, c in enumerate(columns):
        label = c.get("label") or c.get("name") or ""
        h = norm_header(label)
        vals = [r[j] for r in rows if j < len(r) and r[j] not in (None, "")]
        col = {"name": c.get("name"), "label": label, "header": h, "kind": "attribute",
               "role": None, "type": None, "filled": len(vals),
               "distinct": len({str(v).casefold() for v in vals})}
        if not h or _GENERATED.match(c.get("name") or "") or _GENERATED.match(h.replace(" ", "")):
            col.update(kind="skip", reason="generated heading")
        elif h in _INDEX_HEADERS:
            col.update(kind="skip", reason="running number")
        elif not vals:
            col.update(kind="skip", reason="empty")
        elif c.get("type") == "TEXT" and max(len(str(v)) for v in vals) > _MAX_ATTR_CHARS \
                and _lookup(h, ENTITY_HEADERS) is None:
            col.update(kind="skip", reason="long free text")
        else:
            ent = _lookup(h, ENTITY_HEADERS)
            if ent is None and h in _NAME_HEADERS and c.get("type") == "TEXT" \
                    and "person" in types and _person_like(vals):
                # A bare "Name" column names people only when its values read as personal names.
                ent = ("contact", ["person"])
            if ent is not None and c.get("type") == "TEXT":
                role, cands = ent
                t = _first_present(cands, types)
                if t is not None:
                    ok = sum(1 for v in vals if entity_value_ok(v, t))
                    if ok >= max(1, int(0.6 * len(vals))):
                        col.update(kind="entity", role=role, type=t)
                    else:
                        col["reason"] = f"values do not read as {t} names"
            rt = _lookup(h, row_lex)
            if rt is not None and c.get("type") == "TEXT":
                col["row_candidates"] = rt
        out_cols.append(col)

    # a code column ("Service ID") beside the column that holds the names ("Service Name") of the
    # same type is the row's code, not a second entity: one entity per row, named by its name
    for col in out_cols:
        w = col["header"].split()
        if col["kind"] == "entity" and len(w) > 1 and w[-1] in _CODE_WORDS and any(
                o is not col and o["kind"] == "entity" and o["type"] == col["type"]
                and o["header"].split()[:len(w) - 1] == w[:-1] and o["header"].split()[-1:] != [w[-1]]
                for o in out_cols):
            col.update(kind="attribute", role=None, type=None, reason="a code beside the name column")
    # ── the identifier: the leftmost row-type heading whose values are (near) unique ────────
    ident, row_type, missing = None, None, None
    for j, col in enumerate(out_cols):
        cands = col.get("row_candidates")
        if not cands or col["filled"] < max(1, int(0.8 * n)):
            continue
        if col["distinct"] < 0.9 * col["filled"]:
            continue
        t = _first_present(cands, types)
        if t is None:
            prov = next(((c, type_pack[c]) for c in cands if c in type_pack), None)
            if prov and missing is None:
                missing = prov
            continue
        vals = [r[j] for r in rows if r[j] not in (None, "")]
        if sum(1 for v in vals if entity_value_ok(v, t)) < 0.6 * len(vals):
            continue
        ident, row_type = j, t
        col.update(kind="identifier", role="self", type=t)
        break
    # An entity-typed heading that is ALSO the identifier's heading (e.g. "Project") is the
    # identifier; any other row-type heading stays whatever its entity role made it.

    summary = _summary_reason(out_cols, rows, ident)
    return {"columns": out_cols, "identifier": ident, "row_type": row_type,
            "summary": summary, "missing_row_type": missing if ident is None else None}


def _summary_reason(cols: List[Dict[str, Any]], rows: List[List[Any]],
                    ident: Optional[int]) -> Optional[str]:
    """Why this table is a SUMMARY and stays a table — or None."""
    rest = [c["header"] for c in cols][1:]
    if rest and sum(1 for h in rest if _PERIOD.match(h)) >= max(2, 0.5 * len(rest)):
        return "a pivot: its headings are periods"
    if ident is None and cols and cols[0]["header"] in _TIME_FIRST \
            and not any(c["kind"] == "entity" for c in cols):
        return "a time series: its first column is a period"
    if rows:
        firsts = [r[0] for r in rows if r and isinstance(r[0], str)]
        tot = sum(1 for v in firsts if _TOTALISH.match(v))
        if firsts and tot >= max(2, 0.3 * len(firsts)):
            return "an aggregate: its rows are totals"
    ents = [c for c in cols if c["kind"] in ("entity", "identifier")]
    if not ents:
        return "no column names a kind of thing this memory holds"
    return None


class _Locator:
    """Document offsets -> the chunk that holds them."""

    def __init__(self, chunks: Sequence[Dict[str, Any]]):
        cs = sorted((c for c in chunks if c.get("char_start") is not None),
                    key=lambda c: int(c["char_start"]))
        self.chunks = cs
        self.starts = [int(c["char_start"]) for c in cs]

    def chunk_for(self, a: int, b: int) -> Optional[Dict[str, Any]]:
        i = bisect.bisect_right(self.starts, a) - 1
        if i < 0:
            return None
        c = self.chunks[i]
        end = c.get("char_end")
        if end is None:
            end = int(c["char_start"]) + len(c.get("text") or "")
        return c if b <= int(end) else None

    def evidence(self, doc_id: str, a: int, b: int) -> Optional[Dict[str, Any]]:
        c = self.chunk_for(a, b)
        if c is None:
            return None
        return {"chunk_id": c.get("chunk_id"), "doc_id": doc_id, "char_start": a, "char_end": b}


ROW_QUOTE_MAX = 1500
# A chunk left with less prose than this once its table rows are masked is not read as prose.
MIN_PROSE_CHARS = 40


def _whole_lines(text: str, span: Tuple[int, int]) -> Tuple[int, int]:
    a = text.rfind("\n", 0, span[0]) + 1
    b = text.find("\n", span[1])
    return a, (len(text) if b < 0 else b)


def _row_line(text: str, spans: List[Tuple[int, int]]) -> Optional[Tuple[int, int]]:
    """The row's own span in the document text — from its first cell to its last. A cell may hold
    a line break (a multi-line spreadsheet cell); the span is still the row's."""
    if not spans:
        return None
    a = min(s for s, _e in spans)
    b = max(e for _s, e in spans)
    if not (0 <= a < b <= len(text)):
        return None
    return a, b


def _header_line(text: str, first_row: Tuple[int, int], labels: List[str]) -> Optional[Tuple[int, int]]:
    """The heading line just above the first body row, when every heading is on it."""
    ls = text.rfind("\n", 0, first_row[0])
    if ls <= 0:
        return None
    ps = text.rfind("\n", 0, ls) + 1
    line = text[ps:ls]
    labs = [lb for lb in labels if lb and not _GENERATED.match(lb)]
    if labs and all(lb in line for lb in labs):
        return ps, ls
    return None


def plan_tables(doc_id: str, text: str, chunks: Sequence[Dict[str, Any]],
                tables: Sequence[Dict[str, Any]], topo, hints=None,
                budget: Optional[int] = None) -> Dict[str, Any]:
    """Plan every table of one document.

    `tables` = `[{sql_name, title, columns, rows: [[typed values]], cells: {(row_idx, col_name):
    (char_start, char_end)}}]` (row_idx 1-based, as the cell provenance numbers rows).

    Returns `{entities, relations, owned, tables, missing_row_types}` — `entities`/`relations` are
    proposal kwargs in the shape `spotter.to_proposals` produces (plus `_extractor`/`_table`),
    `owned` the document spans the prose extractor must not read."""
    hints = hints if hints is not None else pack_hints()
    types, rels = _declared(topo)
    loc = _Locator(chunks)
    budget = max_rows_per_document() if budget is None else budget
    ents: Dict[Tuple[str, str], Dict[str, Any]] = {}
    rel_items: Dict[Tuple[str, str, str, str, str], Dict[str, Any]] = {}
    owned: List[Tuple[int, int]] = []
    reports: List[Dict[str, Any]] = []
    anchors: List[Dict[str, Any]] = []
    missing: Dict[str, str] = {}
    cap = max_rows()

    for t in tables:
        cols = t.get("columns") or []
        rows = t.get("rows") or []
        cells = t.get("cells") or {}
        names = [c.get("name") for c in cols]
        rep: Dict[str, Any] = {"sql_name": t.get("sql_name"), "rows": len(rows)}
        reports.append(rep)
        # Ownership first: every body row line of every table, mapped or not.
        row_lines: List[Optional[Tuple[int, int]]] = []
        for i in range(len(rows)):
            sp = [cells.get((i + 1, nm)) for nm in names]
            sp = [s for s in sp if s]
            ln = _row_line(text, sp)
            row_lines.append(ln)
            if ln:
                # Owned by the LINE, not just the cells: a CSV renders "Header: value | …", and a
                # stray "Header:" left for the prose extractor is exactly the junk this prevents.
                owned.append(_whole_lines(text, ln))
        first = next((ln for ln in row_lines if ln), None)
        if first:
            hl = _header_line(text, first, [c.get("label") or "" for c in cols])
            if hl:
                owned.append(hl)
        plan = classify_columns(cols, rows, topo, hints)
        rep["columns"] = {c["name"]: (c["kind"] if c["kind"] != "entity"
                                      else f"entity:{c['type']}:{c['role']}")
                          for c in plan["columns"]}
        if plan.get("missing_row_type"):
            mt, pk = plan["missing_row_type"]
            missing[mt] = pk
            rep["missing_row_type"] = {"type": mt, "pack": pk}
        if plan["summary"]:
            rep.update(mode="skipped", reason=plan["summary"])
            continue
        pcols = plan["columns"]
        ident = plan["identifier"]
        row_type = plan["row_type"]
        ecols = [j for j, c in enumerate(pcols) if c["kind"] == "entity"]
        acols = [j for j, c in enumerate(pcols) if c["kind"] == "attribute"]
        rep["mode"] = "rows" if ident is not None else "pairs"
        if ident is not None:
            rep["row_type"] = row_type
        # Relationship plan per entity column (or column pair), resolved once per table.
        links: List[Tuple[int, int, str, bool]] = []    # (a_col, b_col, rel_key, a_is_from)
        if ident is not None:
            for j in ecols:
                keys = list(ROW_RELATIONS.get((row_type, pcols[j]["role"]), []))
                for rk, heads in hints[1].items():
                    if pcols[j]["header"] in heads and rk not in keys:
                        keys.insert(0, rk)
                got = _pick_rel(keys, row_type, pcols[j]["type"], rels)
                if got:
                    links.append((ident, j, got[0], got[1]))
        else:
            for x in range(len(ecols)):
                for y in range(len(ecols)):
                    if x == y:
                        continue
                    a, b = ecols[x], ecols[y]
                    keys = PAIR_RELATIONS.get((pcols[a]["role"], pcols[b]["role"]))
                    if not keys:
                        continue
                    got = _pick_rel(keys, pcols[a]["type"], pcols[b]["type"], rels)
                    if got and not any({a, b} == {l0, l1} for l0, l1, _k, _f in links):
                        links.append((a, b, got[0], got[1]))
        rep["relations"] = sorted({f"{pcols[a]['name']}-{k}->{pcols[b]['name']}" if f else
                                   f"{pcols[b]['name']}-{k}->{pcols[a]['name']}"
                                   for a, b, k, f in links})
        # The primary entity carries the attributes: the row entity, or (no identifier) the first
        # organization column, else the first entity column — only when it is unique per row.
        primary = ident
        if primary is None and ecols:
            def unique_filled(j):
                filled = [str(r[j]).casefold() for r in rows
                          if j < len(r) and r[j] not in (None, "")]
                # Unique AND filled in (nearly) every row: a merged spreadsheet cell leaves the
                # rows under it empty, and the first row's values are not the group's.
                return (len(set(filled)) == len(filled)
                        and len(filled) >= max(1, int(0.95 * len(rows))))
            orgs = [j for j in ecols if pcols[j]["type"] == "organization"]
            # CG 2.5: the first organization column when it is unique per row; else the leftmost
            # entity column that is ("System | Category | Vendor": the vendor repeats, the system
            # is what each row describes).
            order = orgs[:1] + [j for j in ecols if j not in orgs[:1]]
            primary = next((j for j in order if unique_filled(j)), (orgs or ecols)[0])
            primary_attrs = unique_filled(primary)
        else:
            primary_attrs = ident is not None
        rep["attributes_on"] = (pcols[primary]["name"] if primary is not None and primary_attrs
                                else None)
        if ident is None and not links and not primary_attrs:
            rep.update(mode="skipped", reason="no heading names a relationship, and no entity is "
                                              "unique per row to carry the attributes")
            continue

        seen_ids: set = set()
        mapped = capped = skipped_rows = 0
        # CG 2.5: what the subject anchor (canongraph/subject.py) needs from each mapped row — the
        # entity cells with their column roles, and the stage / vendor cells when there are any.
        stage_col = next((j for j in acols if pcols[j]["header"] in _STAGE_HEADERS), None)
        vendor_col = next((j for j in ecols if pcols[j]["role"] == "vendor"), None)
        anchor = {"sql_name": t.get("sql_name"), "title": t.get("title"),
                  "row_type": row_type if ident is not None else None,
                  "columns": [{"kind": c["kind"], "role": c["role"], "type": c["type"],
                               "label": c["label"], "name": c["name"]} for c in pcols],
                  "rows": []}
        anchors.append(anchor)
        for i, r in enumerate(rows):
            if mapped >= cap or budget <= 0:
                capped += 1
                continue
            ln = row_lines[i]
            if ln is None:
                skipped_rows += 1
                continue
            if any(isinstance(v, str) and _TOTALISH.match(v) for v in r):
                skipped_rows += 1
                continue

            def cell_text(j):
                sp = cells.get((i + 1, names[j]))
                if sp and 0 <= sp[0] < sp[1] <= len(text):
                    return text[sp[0]:sp[1]], sp
                return None, None

            # entity cells of this row
            row_ents: Dict[int, Tuple[str, str, Tuple[int, int]]] = {}
            for j in ([ident] if ident is not None else []) + ecols:
                val, sp = cell_text(j)
                if val is None or not entity_value_ok(val, pcols[j]["type"]):
                    continue
                row_ents[j] = (pcols[j]["type"], " ".join(val.split()), sp)
            if ident is not None:
                if ident not in row_ents:
                    skipped_rows += 1
                    continue
                key = row_ents[ident][1].casefold()
                if key in seen_ids:
                    skipped_rows += 1          # a repeated identifier: which row's values?
                    continue
                seen_ids.add(key)
            elif not row_ents:
                skipped_rows += 1
                continue
            mapped += 1
            budget -= 1
            tref = {"table": t.get("sql_name"), "title": t.get("title"), "row": i + 1}
            arow: Dict[str, Any] = {"row": i + 1, "span": ln, "cells": [
                {"role": pcols[j]["role"], "type": et_, "value": nm_, "span": sp_,
                 "column": pcols[j]["name"], "label": pcols[j]["label"]}
                for j, (et_, nm_, sp_) in row_ents.items() if j != ident]}
            for key_, col_ in (("stage", stage_col), ("vendor", vendor_col)):
                if col_ is not None:
                    v_, s_ = cell_text(col_)
                    if v_ and v_.strip():
                        arow[key_] = (" ".join(v_.split()), s_)
            anchor["rows"].append(arow)
            # attributes -> properties of the primary entity
            props: Dict[str, str] = {}
            if primary is not None and primary_attrs and primary in row_ents:
                for j in acols:
                    val, _sp = cell_text(j)
                    if val is None:
                        continue
                    val = val.strip()
                    if not val or val.casefold() in ("-", "—", "–", "n/a", "na", "none", "null"):
                        continue
                    pk = pcols[j]["name"]
                    if pk in ("name", "entity_key", "entity_type"):
                        pk = f"{pk}_"
                    props[pk] = val
                # CG 2.5: a Vendor column beside the thing each row describes is that thing's
                # vendor (a property the software/product packs declare) — the row states it.
                if vendor_col is not None and vendor_col != primary:
                    val, _sp = cell_text(vendor_col)
                    if val and val.strip():
                        props.setdefault("vendor", " ".join(val.split()))
            for j, (etype, name, sp) in row_ents.items():
                is_primary = j == primary and primary_attrs
                if is_primary and props:
                    # The row is the citation: it holds the name and every property value. A row
                    # too long to quote is cited cell by cell instead.
                    if ln[1] - ln[0] <= ROW_QUOTE_MAX:
                        evs = [loc.evidence(doc_id, ln[0], ln[1])]
                    else:
                        evs = [loc.evidence(doc_id, sp[0], sp[1])] + [
                            loc.evidence(doc_id, *cells[(i + 1, names[a])]) for a in acols
                            if cells.get((i + 1, names[a]))]
                    if any(e is None for e in evs):
                        props = {}
                        evs = [loc.evidence(doc_id, sp[0], sp[1])]
                else:
                    evs = [loc.evidence(doc_id, sp[0], sp[1])]
                if not evs or evs[0] is None:
                    continue
                ev = evs[0]
                k = (etype, name.casefold())
                cur = ents.get(k)
                if cur is None:
                    cur = ents[k] = {
                        "change": {"kind": "entity", "entity_type": etype, "entity_key": name,
                                   "properties": {"name": name}},
                        "evidence": [], "confidence": None, "_basis": "extracted",
                        "_competing": None, "_text": name, "_extractor": EXTRACTOR,
                        "_table": {**tref, "columns": [pcols[j]["name"]]},
                        "rationale": (f"Read from a table: the {pcols[j]['label']!r} column of "
                                      f"{t.get('title') or t.get('sql_name')!r}, row {i + 1}"),
                    }
                if is_primary and props:
                    # A primary entity appears once per table (checked above); its row line
                    # contains every property value, so the row is the citation.
                    cur["change"]["properties"].update(props)
                    cur["change"]["properties"]["name"] = name
                    cur["_table"] = {**tref, "columns": [pcols[j]["name"]]
                                     + [pcols[a]["name"] for a in acols]}
                    cur["evidence"] = evs + [e for e in cur["evidence"] if e not in evs]
                elif len(cur["evidence"]) < 3 and ev not in cur["evidence"]:
                    cur["evidence"].append(ev)
            for a, b, rk, a_from in links:
                if a not in row_ents or b not in row_ents:
                    continue
                (ta, na, _sa), (tb, nb, _sb) = row_ents[a], row_ents[b]
                if na.casefold() == nb.casefold():
                    continue
                f_t, f_n, t_t, t_n = (ta, na, tb, nb) if a_from else (tb, nb, ta, na)
                rkey = (rk, f_t, f_n.casefold(), t_t, t_n.casefold())
                # The narrowest stretch of the row that names both: from the first of the two
                # cells to the last (the cells between them ride along — it is one row).
                (_x, _y, sa), (_u, _v, sb) = row_ents[a], row_ents[b]
                ev = loc.evidence(doc_id, min(sa[0], sb[0]), max(sa[1], sb[1]))
                if ev is None:
                    continue
                cur = rel_items.get(rkey)
                if cur is None:
                    rel_items[rkey] = {
                        "change": {"kind": "relationship", "rel_key": rk,
                                   "from_type": f_t, "from_key": f_n,
                                   "to_type": t_t, "to_key": t_n},
                        "evidence": [ev], "confidence": None, "_basis": "extracted",
                        "_competing": None, "_text": f"{f_n} {t_n}",
                        "_both_named": _looks_like_a_name(f_n) and _looks_like_a_name(t_n),
                        "_extractor": EXTRACTOR,
                        "_table": {**tref, "columns": [pcols[a]["name"], pcols[b]["name"]]},
                        "rationale": (f"Read from a table: one row of "
                                      f"{t.get('title') or t.get('sql_name')!r} names both — the "
                                      f"{pcols[a]['label']!r} and {pcols[b]['label']!r} columns"),
                    }
                elif len(cur["evidence"]) < 3 and ev not in cur["evidence"]:
                    cur["evidence"].append(ev)
        rep.update(rows_mapped=mapped, rows_capped=capped, rows_skipped=skipped_rows)
        if capped:
            rep["cap"] = cap

    return {"entities": list(ents.values()), "relations": list(rel_items.values()),
            "owned": merge_spans(owned), "tables": reports, "missing_row_types": missing,
            "anchors": anchors}


def merge_spans(spans: Iterable[Tuple[int, int]]) -> List[Tuple[int, int]]:
    out: List[List[int]] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1] + 1:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def mask(text: str, base: int, owned: Sequence[Tuple[int, int]]) -> Tuple[str, int]:
    """`text` (a chunk starting at document offset `base`) with every owned character replaced by
    a space — newlines kept — so offsets are unchanged. Returns (masked, owned_chars)."""
    if not owned or not text:
        return text, 0
    end = base + len(text)
    i = bisect.bisect_right([a for a, _b in owned], base) - 1
    i = max(i, 0)
    chars = list(text)
    n = 0
    while i < len(owned) and owned[i][0] < end:
        a, b = owned[i]
        lo, hi = max(a, base) - base, min(b, end) - base
        for k in range(max(lo, 0), hi):
            if chars[k] != "\n" and chars[k] != " ":
                chars[k] = " "
                n += 1
        i += 1
    return "".join(chars), n


# ── reading the tables of a document out of the store ──────────────────────────────────────

def load_tables(store, doc_id: str) -> List[Dict[str, Any]]:
    """The document's tables in `plan_tables`'s input shape, from the table projection."""
    from . import service
    if not service.supports_tables(store):
        return []
    out = []
    for t in service.list_tables(store, doc_id):
        cols = t["columns"]
        names = [c["name"] for c in cols]
        with store._lock:
            rows = [list(r)[1:] for r in store._conn.execute(
                f'SELECT * FROM "{t["sql_name"]}" ORDER BY "_row"').fetchall()]
            from .project import text_spans
            cells = text_spans(store._conn, t["sql_name"])
        out.append({"sql_name": t["sql_name"], "title": t.get("title"), "columns": cols,
                    "rows": [r[:len(names)] for r in rows], "cells": cells})
    return out
