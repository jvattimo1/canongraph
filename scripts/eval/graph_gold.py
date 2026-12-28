"""Graph gold scorer (cg40, Graph Build 2.0): precision / recall of the graph per FACT KIND against a
hand-labelled gold set, so every graph change re-scores on the same files.

    python scripts/eval/graph_gold.py build  <folder> --home DIR            # ingest <= 60 files, fresh memory
    python scripts/eval/graph_gold.py dump   <memory dir | log.sqlite> --out dump.json
    python scripts/eval/graph_gold.py score  --dump dump.json --gold GOLD_DIR [--json out.json] [--per-file]
    python scripts/eval/graph_gold.py run    <folder> --gold GOLD_DIR --home DIR [--json out.json]

GOLD_DIR holds one YAML per labelled file plus `manifest.tsv` (`<id>\t<file basename>`); a gold whose
`file` is "*" applies to every document (a small synthetic corpus labelled as a whole). The gold for
a REAL folder must live OUTSIDE the repository (it names client entities); this script holds no
client content and prints only counts unless `--names` is given (never use --names on real data in
a shared log).

Gold file (YAML):
  id, doc_type, scope (full | key_facts), subject, as_of
  entities:    [{name, type, aliases}]            node-worthy things this file should yield
  acceptable:  [name]                             real, fine as nodes, not required ("mention level")
  table_records: [{sheet, header_row, column, type}]   cell values that are acceptable record nodes
  not_nodes:   [name]                             junk a careful reader would never make a node of
  relations:   [{from, rel, to, optional}]        typed relations (canonical vocabulary below)
  properties:  [{entity, prop, value}]
  metrics:     [{subject, measure, period, basis, value}]   dated metric observations (key facts;
               set `metrics_exhaustive: true` to judge every other numeric fact as wrong)
  tables:      [{sheet, header_row, columns, ...}] the right header mapping (scored on dataset columns)

FACT KINDS SCORED
  entity     nodes attributed to the file (evidence mention, accepted evidence, or a finding's
             evidence) judged gold / acceptable / junk / wrong (full scope) or unjudged (key_facts):
             correctness P = (gold+acceptable)/judged, salience P = gold/judged, recall over gold.
  relation   live edges with evidence in the file, ends mapped to gold names; right if the edge
             matches ANY gold relation (canonical vocabulary + direction), recall per file.
             Dataset structural edges (mentions*) are reported apart.
  metric     numeric facts attributed to the file: metric nodes' values and numeric properties of
             any node. loose = value (within 1%) + a measure word; strict = also the right subject
             (property of, or edge to, the subject node) and the period.
  table      table-extractor nodes/edges (signals.extractor == table) judged like the above, and
             dataset `columns` vs the gold header (Jaccard >= 0.8).
  doubts     findings still pending / set aside per file (what a person or the curator must read).
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import math
import os
import re
import sqlite3
import sys
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "scripts", "eval"))

MAX_FILES = 60          # the load rule: never more than 60 files in one extraction run
OWNER_HOME = os.path.realpath(os.path.expanduser("~/.canongraph"))

# ── canonical relation vocabulary: gold rel -> engine rel keys (same direction) / (reversed) ───────
REL_SAME: Dict[str, Set[str]] = {
    "works_at": {"works_at", "member_of", "employed_by", "director_of", "leads", "executive_of"},
    "director_of": {"director_of", "works_at", "member_of", "board_member_of"},
    "founded": {"founded", "founder_of", "works_at"},
    "customer_of": {"customer_of", "buys", "client_of", "for_account_of"},
    "supplier_of": {"supplier_of", "vendor_of", "provides", "supplies", "data_supplier_of"},
    "competitor_of": {"competitor_of", "competes_with"},
    "partner_of": {"partner_of", "partners_with"},
    "acquired": {"acquired", "acquires", "acquirer_of"},
    "invested_in": {"invested_in", "investor_in", "owns_stake_in", "shareholder_of", "backs"},
    "shareholder_of": {"shareholder_of", "invested_in", "investor_in", "owns_stake_in"},
    "subsidiary_of": {"subsidiary_of", "part_of", "owned_by", "unit_of"},
    "unit_of": {"unit_of", "part_of", "division_of", "subsidiary_of", "segment_of"},
    "in_unit": {"in_unit", "part_of", "sold_by_unit"},
    "part_of": {"part_of", "component_of", "feature_of", "in_unit"},
    "includes": {"includes", "has_feature", "has_component"},
    "offers": {"offers", "owns", "makes", "sells", "provides", "develops", "has_product"},
    "owns": {"owns", "offers"},
    "licenses": {"licenses", "uses", "licensed_from"},
    "located_in": {"located_in", "headquartered_in", "based_in", "held_in"},
    "advises": {"advises", "advises_on", "advisor_to", "auditor_of"},
    "auditor_of": {"auditor_of", "advises", "advisor_to"},
    "lender_to": {"lender_to", "lends_to", "creditor_of"},
    "party_to": {"party_to", "signed"},
    "signed": {"signed", "party_to"},
    "targets": {"targets", "about", "concerns"},
    "leads": {"leads", "owns", "works_on"},
    "merged_into": {"merged_into", "acquired_by", "part_of"},
    "acquired_by": {"acquired_by", "merged_into"},
}
REL_REVERSED: Dict[str, Set[str]] = {
    "works_at": {"employs", "has_employee"},
    "customer_of": {"supplier_of", "has_customer", "serves", "sells_to"},
    "supplier_of": {"customer_of", "buys", "has_supplier"},
    "acquired": {"acquired_by", "merged_into"},
    "acquired_by": {"acquired", "acquires"},
    "invested_in": {"has_investor", "backed_by", "owned_by"},
    "subsidiary_of": {"owns", "parent_of", "has_subsidiary"},
    "unit_of": {"has_unit", "owns"},
    "offers": {"offered_by", "product_of", "made_by", "owned_by"},
    "advises": {"advised_by"},
    "lender_to": {"borrows_from"},
    "targets": {"targeted_by"},
}
SYMMETRIC = {"competitor_of", "partner_of"}
STRUCTURAL_RELS = {"mentions", "mentions_person", "mentions_organization", "appears_in", "in_dataset"}

# gold type -> engine types that count as the right type
TYPE_OK: Dict[str, Set[str]] = {
    "organization": {"organization", "company", "customer", "competitor", "fund", "investor"},
    "person": {"person"},
    "product": {"product", "service", "technology", "feature"},
    "business_unit": {"business_unit", "segment", "division", "organization", "team"},
    "place": {"place", "location", "country", "city"},
    "deal": {"deal", "project"},
    "contract": {"contract", "document", "agreement"},
    "data_asset": {"data_asset", "dataset", "product", "technology"},
    "fund": {"fund", "organization"},
}
EXCLUDED_TYPES = {"dataset", "document_node"}   # datasets are structure, never scored as entities

_LEGAL = re.compile(r"\b(limited|ltd|llc|llp|lp|l\.p|inc|plc|pte|pty|s\.?a|s\.?à r\.?l|gmbh|ag|bv|b\.v|sac|co)\.?$")
_STOP = {"the", "of", "and", "a", "an", "in", "for", "to", "by", "per", "on", "at", "%", "&", "total",
         "annual", "number", "value"}


def fold(s: Any) -> str:
    """Name key: casefold, unify quotes/dashes, drop punctuation and one trailing legal form."""
    s = str(s or "").replace("’", "'").replace("‘", "'").replace("–", "-")
    s = " ".join(s.casefold().split())
    s = re.sub(r"[\"'`.,()\[\]]", "", s)
    s = re.sub(r"\s*[/|]\s*", "/", s)
    s = s.strip(" -:;")
    t = _LEGAL.sub("", s).strip(" ,")
    return t or s


def words(s: Any) -> Set[str]:
    return {w for w in re.findall(r"[a-z0-9&]+", str(s or "").casefold()) if w not in _STOP}


# ── numbers ──────────────────────────────────────────────────────────────────────────────────
_SCALE = {"k": 1e3, "thousand": 1e3, "m": 1e6, "mm": 1e6, "mn": 1e6, "million": 1e6,
          "b": 1e9, "bn": 1e9, "billion": 1e9, "t": 1e12, "tn": 1e12, "trillion": 1e12}
_NUM = re.compile(r"(\(?-?[$£€]?\s?\d[\d,]*(?:\.\d+)?)\s*(%|k|thousand|mm|mn|m|million|bn|b|billion|tn|t|trillion)?(?![a-z0-9])",
                  re.I)


def numbers(text: Any) -> List[float]:
    """Every number in a value string, scaled: '$47.0m' -> 4.7e7, '28.5%' -> 0.285, '(1,117)' -> -1117."""
    out: List[float] = []
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return [float(text)]
    for m in _NUM.finditer(str(text or "")):
        raw, unit = m.group(1), (m.group(2) or "").lower()
        neg = raw.startswith("(") or raw.lstrip("($£€ ").startswith("-")
        digits = re.sub(r"[^\d.]", "", raw)
        if not digits or digits == ".":
            continue
        try:
            v = float(digits)
        except ValueError:
            continue
        if unit == "%":
            v /= 100.0
        elif unit in _SCALE:
            v *= _SCALE[unit]
        out.append(-v if neg else v)
    return out


def gold_value(v: Any) -> Optional[float]:
    """A gold value: a YAML number, or a string YAML did not read as one ('47.0e6'), or a value
    string ('$47.0m', '28.5%')."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        n = numbers(v)
        return n[0] if n else None


def same_number(a: float, b: float, rel: float = 0.01) -> bool:
    if b == 0:
        return abs(a) < 1e-9
    if abs(a - b) <= abs(b) * rel:
        return True
    # a value written in thousands / millions of the gold unit ("$'000" tables, "(000s $)")
    for k in (1e3, 1e6, 100.0):
        if abs(a * k - b) <= abs(b) * rel:
            return True
    # percentages, both ways: a fraction (0.12) and its percent form (12) are the same figure
    # (the engine stores a %-formatted 0.125 as 12.5; the gold may say 12.5% = 0.125 or 12.5)
    if 0 < abs(b) <= 1 and abs(a / 100.0 - b) <= abs(b) * rel:
        return True
    return False


def period_ok(gold_period: Any, text: str) -> bool:
    if not gold_period:
        return True
    gp = str(gold_period).casefold()
    toks = set(re.findall(r"\d{4}|\d{2}|fy\d{2,4}|q[1-4]|ltm", gp))
    years = {t for t in toks if len(t) == 4}
    t = text.casefold()
    if years and any(y in t for y in years):
        return True
    fy = re.findall(r"fy\d{2,4}", gp)
    return bool(fy) and any(f in t.replace(" ", "") for f in fy)


# ── the dump: what the graph holds, attributed to documents (counts + names, read-only) ─────────
def _open(path: str) -> sqlite3.Connection:
    if os.path.isdir(path):
        cand = glob.glob(os.path.join(path, "**", "log.sqlite"), recursive=True)
        if not cand:
            raise SystemExit(f"no log.sqlite under {path}")
        path = cand[0]
    if os.path.realpath(path).startswith(OWNER_HOME):
        raise SystemExit("refusing to read a memory inside ~/.canongraph (score a COPY)")
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def _props(raw) -> Dict[str, Any]:
    try:
        p = json.loads(raw) if isinstance(raw, str) else (raw or {})
    except ValueError:
        return {}
    return p if isinstance(p, dict) else {}


def dump(path: str) -> Dict[str, Any]:
    conn = _open(path)
    q = lambda sql, *a: conn.execute(sql, a).fetchall()  # noqa: E731
    docs = {d: (s or d) for d, s in q("SELECT doc_id, source FROM document")}
    ents = {}
    for eid, t, nk, props, dem in q("SELECT entity_id, entity_type, natural_key, properties, demoted FROM entity"):
        p = _props(props)
        ents[eid] = {"id": eid, "type": t, "name": p.get("name") or re.sub(r"^name=", "", nk or ""),
                     "props": p, "demoted": bool(dem), "docs": set(), "via": set()}
    alias: Dict[Tuple[str, str], str] = {}
    merged: Dict[str, str] = {}
    for et, src, sid, eid in q("SELECT entity_type, source, source_id, entity_id FROM entity_identifier"):
        if src == "merged_into":
            merged[sid] = eid
        else:
            alias[(et, sid)] = eid

    def resolve(t: str, key: str) -> Optional[str]:
        eid = alias.get((t, "name=" + str(key).casefold())) or alias.get((t, str(key).casefold()))
        seen = 0
        while eid and eid in merged and seen < 10:
            eid, seen = merged[eid], seen + 1
        return eid if eid in ents else None

    for eid, d, src in q("SELECT entity_id, doc_id, source FROM mention"):
        if eid in ents:
            ents[eid]["docs"].add(d)
            ents[eid]["via"].add(src)
    rels = []
    for k, a, b, dem in q("SELECT rel_key, from_entity_id, to_entity_id, demoted FROM relationship"):
        rels.append({"rel": k, "from": a, "to": b, "demoted": bool(dem), "docs": set()})
    rel_ix = {(r["rel"], r["from"], r["to"]): r for r in rels}
    cols = {r[1] for r in q("PRAGMA table_info(assertion_evidence)")}
    if {"entity_id", "rel_key"} <= cols:
        for eid, rk, fa, tb, d in q("SELECT entity_id, rel_key, from_entity_id, to_entity_id, doc_id "
                                    "FROM assertion_evidence"):
            if rk and (rk, fa, tb) in rel_ix:
                rel_ix[(rk, fa, tb)]["docs"].add(d)
            elif eid in ents:
                ents[eid]["docs"].add(d)
    # edges written directly with a document as their `source` (Graph 2.0 B3: a segment's edge to
    # its owner — an endpoint identified by two properties cannot ride a proposal)
    def _nk(t: str, key: Any) -> Optional[str]:
        if isinstance(key, dict):
            parts = [f"{k}={' '.join(str(key[k]).casefold().split())}" for k in ("owner", "name")
                     if key.get(k)]
            return " ".join(parts) if len(parts) == 2 else None     # the store folds \x1f to a space
        return "name=" + str(key).casefold()
    for payload, src in q("SELECT payload, source FROM event_log WHERE kind = 'relationship'"):
        if src not in docs:
            continue
        p = _props(payload)
        ids = []
        for t, k in ((p.get("from_type"), p.get("from_key")), (p.get("to_type"), p.get("to_key"))):
            nk = _nk(t, k)
            eid = alias.get((t, nk)) or alias.get((t, str(k).casefold())) if nk else None
            seen = 0
            while eid and eid in merged and seen < 10:
                eid, seen = merged[eid], seen + 1
            ids.append(eid)
        r = rel_ix.get((p.get("rel_key"), ids[0], ids[1]))
        if r is not None:
            r["docs"].add(src)
    # findings: every proposal, its evidence documents, extractor and current status
    status = {pid: st for pid, st in q("SELECT proposal_id, status FROM proposal")}
    findings = []
    for (payload,) in q("SELECT payload FROM event_log WHERE kind = 'proposal_created'"):
        p = _props(payload)
        ch = p.get("change") or {}
        pdocs = sorted({e.get("doc_id") for e in (p.get("evidence") or []) if e.get("doc_id")})
        f = {"pid": p.get("proposal_id"), "kind": ch.get("kind"), "status": status.get(p.get("proposal_id"), "?"),
             "extractor": (p.get("signals") or {}).get("extractor") or p.get("origin"),
             "docs": pdocs, "type": ch.get("entity_type"), "key": ch.get("entity_key"),
             "rel": ch.get("rel_key"), "from": [ch.get("from_type"), ch.get("from_key")],
             "to": [ch.get("to_type"), ch.get("to_key")]}
        if f["kind"] == "entity" and f["type"]:
            eid = resolve(f["type"], f["key"])
            f["entity_id"] = eid
            if eid and f["status"] == "accepted":
                ents[eid]["docs"].update(pdocs)
                ents[eid]["via"].add("finding")
                ents[eid].setdefault("extractors", set()).add(f["extractor"])
        elif f["kind"] == "relationship":
            a = resolve(*(f["from"])) if f["from"][0] else None
            b = resolve(*(f["to"])) if f["to"][0] else None
            f["ends"] = [a, b]
            r = rel_ix.get((f["rel"], a, b))
            if r is not None:
                r["docs"].update(pdocs)
                r.setdefault("extractors", set()).add(f["extractor"])
        findings.append(f)
    # dataset nodes carry their file in a property
    for e in ents.values():
        if e["type"] == "dataset":
            src = e["props"].get("source_document")
            if src:
                e["docs"].add(src)
    # Graph 2.0 A4/B3: dated figures (observations) and table records, per document
    obs = []
    ocols = {r[1] for r in q("PRAGMA table_info(observation)")}
    if {"obs_id", "value", "measure", "subject_id"} <= ocols:
        for sid, meas, per, basis, val, unit, scale, doc, cell, sup, mlab in q(
                "SELECT subject_id, measure, period, basis, value, unit, scale, doc_id, cell, "
                "superseded_by, measure_label FROM observation"):
            obs.append({"subject": sid, "measure": meas, "period": per, "basis": basis,
                        "value": val, "unit": unit, "scale": scale, "doc": doc, "cell": cell,
                        "superseded": bool(sup), "label": mlab})
    recs: Dict[str, int] = {}
    if q("SELECT 1 FROM sqlite_master WHERE name='table_record'"):
        for d, n in q("SELECT doc_id, COUNT(*) FROM table_record GROUP BY doc_id"):
            recs[d] = n
    conn.close()

    def ser(x):
        return sorted(x) if isinstance(x, set) else x
    return {"documents": docs, "observations": obs, "records": recs,
            "entities": [{k: ser(v) for k, v in e.items()} for e in ents.values()],
            "relationships": [{k: ser(v) for k, v in r.items()} for r in rels],
            "findings": findings}


# ── gold ───────────────────────────────────────────────────────────────────────────────────────
def load_gold(gold_dir: str) -> Dict[str, Any]:
    import yaml
    manifest: Dict[str, str] = {}
    mp = os.path.join(gold_dir, "manifest.tsv")
    if os.path.exists(mp):
        for line in open(mp, encoding="utf-8"):
            parts = line.rstrip("\n").split("\t")
            if len(parts) >= 2:
                manifest[parts[0]] = parts[1]
    files = {}
    for p in sorted(glob.glob(os.path.join(gold_dir, "*.yaml"))):
        if os.path.basename(p) == "same_as.yaml":
            continue
        g = yaml.safe_load(open(p, encoding="utf-8")) or {}
        gid = g.get("id") or os.path.splitext(os.path.basename(p))[0]
        g["file"] = g.get("file") or manifest.get(gid)
        files[gid] = g
    # the cross-file registry: every canonical name -> all its spellings (union over files)
    same_as = []
    sp = os.path.join(gold_dir, "same_as.yaml")
    if os.path.exists(sp):
        same_as = yaml.safe_load(open(sp, encoding="utf-8")) or []
    canon: Dict[str, str] = {}
    types: Dict[str, str] = {}
    for g in files.values():
        for e in g.get("entities") or []:
            c = e["name"]
            types.setdefault(fold(c), e.get("type"))
            for n in [c] + list(e.get("aliases") or []):
                canon.setdefault(fold(n), fold(c))
    for group in same_as:   # [canonical, spelling, spelling...]
        c = fold(group[0])
        for n in group:
            canon[fold(n)] = c
    # chase chains (A -> B where B -> C)
    for k in list(canon):
        seen = 0
        while canon.get(canon[k], canon[k]) != canon[k] and seen < 5:
            canon[k] = canon[canon[k]]
            seen += 1
    rels = set()
    for g in files.values():
        for r in g.get("relations") or []:
            rels.add((tuple(r["rel"]) if isinstance(r["rel"], list) else r["rel"], canon.get(fold(r["from"]), fold(r["from"])),
                      canon.get(fold(r["to"]), fold(r["to"]))))
    # business units roll up: an edge to a BU of X also states the edge to X (unit_of / in_unit)
    parent: Dict[str, str] = {}
    for gr, a, b in rels:
        if gr in ("unit_of",):
            parent.setdefault(a, b)
    return {"files": files, "canon": canon, "types": types, "all_relations": rels, "parent": parent}


def _ensure_repo_on_path() -> None:
    repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if repo not in sys.path:
        sys.path.insert(0, repo)


def _table_values(folder: Optional[str], g: Dict[str, Any]) -> Set[str]:
    """Cell values of the gold's `table_records` columns (acceptable record nodes)."""
    out: Set[str] = set()
    specs = g.get("table_records") or []
    if not specs or not folder or not g.get("file"):
        return out
    path = os.path.join(folder, g["file"])
    if not os.path.exists(path):
        return out
    _ensure_repo_on_path()
    try:
        # the engine's own tolerant reader (repairs malformed print-title defined names etc.);
        # plain openpyxl refuses such files and the lookup silently came back empty
        from canongraph.extract import workbook as W
        with open(path, "rb") as f:
            wbk = W.read_workbook(f.read())
    except Exception:  # noqa: BLE001 - a workbook neither reader can open: no records, not a crash
        return out
    sheets = {sh.title: sh for sh in wbk.sheets}
    for s in specs:
        sh = sheets.get(s.get("sheet"))
        if sh is None:
            continue
        hr = int(s.get("header_row") or 1)
        hdr = {c: str(cell.value if cell.value is not None else "").strip()
               for c, cell in sh.rows.get(hr, {}).items()}
        cols = [c for c, name in hdr.items() if name == s["column"]]
        if not cols:
            continue
        col = cols[0]
        for r, cells in sh.rows.items():
            cell = cells.get(col)
            if r > hr and cell is not None and cell.value not in (None, ""):
                out.add(fold(cell.value))
                out.add(fold(W.cell_text(cell)))
    return out


# ── scoring ───────────────────────────────────────────────────────────────────────────────────
def _rel_match(gold_rel, eng_rel: str, ga: str, gb: str, ea: str, eb: str) -> bool:
    if isinstance(gold_rel, (list, tuple)):
        return any(_rel_match(g, eng_rel, ga, gb, ea, eb) for g in gold_rel)
    if gold_rel in SYMMETRIC and eng_rel in REL_SAME.get(gold_rel, {gold_rel}):
        return {ga, gb} == {ea, eb}
    if eng_rel in REL_SAME.get(gold_rel, {gold_rel}) and (ga, gb) == (ea, eb):
        return True
    return eng_rel in REL_REVERSED.get(gold_rel, set()) and (ga, gb) == (eb, ea)


def _ratio(a: int, b: int) -> Optional[float]:
    return round(a / b, 3) if b else None


def score(dmp: Dict[str, Any], gold: Dict[str, Any], folder: Optional[str] = None,
          names: bool = False) -> Dict[str, Any]:
    canon, gtypes = gold["canon"], gold["types"]
    ents = {e["id"]: e for e in dmp["entities"]}
    live = {i: e for i, e in ents.items() if not e["demoted"]}
    live_rels = [r for r in dmp["relationships"]
                 if not r["demoted"] and r["from"] in live and r["to"] in live]
    deg = collections.Counter()
    for r in live_rels:
        deg[r["from"]] += 1
        deg[r["to"]] += 1
    docs = dmp["documents"]
    by_base = {}
    for d, s in docs.items():
        by_base[os.path.basename(str(s))] = d
        by_base[os.path.basename(str(d))] = d

    def cname(e) -> str:
        n = fold(e["name"])
        return canon.get(n, n)

    totals = collections.Counter()
    per_file: Dict[str, Any] = {}
    # per-path precision (A1): extractor x fact kind x node type | relation key -> right / wrong / unjudged
    per_path: Dict[Tuple[str, str, str], collections.Counter] = collections.defaultdict(collections.Counter)

    def path_of(x) -> str:
        return "+".join(sorted(str(v) for v in (x.get("extractors") or []) if v)) or "unattributed"
    rel_kinds = collections.Counter()
    gold_nodes_global: Dict[str, Set[str]] = collections.defaultdict(set)
    for i, e in live.items():
        if e["type"] not in EXCLUDED_TYPES and cname(e) in gtypes:
            gold_nodes_global[cname(e)].add(i)

    for gid, g in sorted(gold["files"].items()):
        star = g.get("file") == "*"
        doc = None if star else by_base.get(os.path.basename(str(g.get("file") or "")))
        if not star and doc is None:
            per_file[gid] = {"missing_document": True}
            totals["missing_documents"] += 1
            continue
        in_doc = (lambda x: True) if star else (lambda x: doc in (x.get("docs") or []))
        full = (g.get("scope") or "full") == "full"
        g_ents = {}
        for e in g.get("entities") or []:
            c = canon.get(fold(e["name"]), fold(e["name"]))
            g_ents[c] = e.get("type")
        acceptable = {canon.get(fold(n), fold(n)) for n in g.get("acceptable") or []}
        acceptable |= _table_values(folder, g)
        junk = {fold(n) for n in g.get("not_nodes") or []}
        fe = collections.Counter()
        wrong_names: List[str] = []
        found: Set[str] = set()
        type_ok = type_n = 0
        file_nodes = [x for x in live.values() if in_doc(x) and x["type"] not in EXCLUDED_TYPES]
        for x in file_nodes:
            if x["type"] == "metric":   # metrics are scored as FACTS (below), never as entities
                fe["metric_nodes"] += 1
                if not any(numbers(v) for k, v in x["props"].items() if k != "name"):
                    fe["bare_metric"] += 1
                continue
            c = cname(x)
            pp = per_path[(path_of(x), "entity", x["type"])]
            if c in g_ents:
                pp["right"] += 1
                fe["gold"] += 1
                found.add(c)
                type_n += 1
                type_ok += int(x["type"] in TYPE_OK.get(g_ents[c] or "", {g_ents[c]}))
            elif fold(x["name"]) in junk or c in junk:
                pp["wrong"] += 1
                fe["junk"] += 1
                wrong_names.append(x["name"])
            elif c in acceptable or c in gtypes:
                pp["right"] += 1
                fe["acceptable"] += 1
            elif full:
                pp["wrong"] += 1
                fe["wrong"] += 1
                wrong_names.append(x["name"])
            else:
                pp["unjudged"] += 1
                fe["unjudged"] += 1
            fe["lone"] += int(not deg.get(x["id"]))
        judged = fe["gold"] + fe["acceptable"] + fe["junk"] + fe["wrong"]
        # relations
        fr = collections.Counter()
        rel_wrong: List[str] = []
        hit: Set[int] = set()
        g_rels = [(tuple(r["rel"]) if isinstance(r["rel"], list) else r["rel"], canon.get(fold(r["from"]), fold(r["from"])),
                   canon.get(fold(r["to"]), fold(r["to"])), bool(r.get("optional")))
                  for r in g.get("relations") or []]
        for r in live_rels:
            if not in_doc(r):
                continue
            if r["rel"] in STRUCTURAL_RELS:
                fr["structural"] += 1
                continue
            a, b = live[r["from"]], live[r["to"]]
            if "metric" in (a["type"], b["type"]):
                fr["metric_links"] += 1
                continue
            ca, cb = cname(a), cname(b)
            rel_kinds[r["rel"]] += 1
            ok = False
            par = gold.get("parent") or {}
            ends = {(ca, cb), (par.get(ca, ca), cb), (ca, par.get(cb, cb))}
            for k, (gr, ga, gb, _opt) in enumerate(g_rels):
                if any(_rel_match(gr, r["rel"], ga, gb, x, y) for x, y in ends):
                    hit.add(k)
                    ok = True
            if not ok:
                ok = any(_rel_match(gr, r["rel"], ga, gb, x, y)
                         for gr, ga, gb in gold["all_relations"] for x, y in ends)
            known = lambda c: c in gtypes  # noqa: E731
            rp = per_path[(path_of(r), "relation", r["rel"])]
            if ok:
                rp["right"] += 1
                fr["right"] += 1
                fr[f"right:{r['rel']}"] += 1
            elif known(ca) and known(cb):
                rp["wrong"] += 1
                fr["wrong"] += 1
                fr[f"wrong:{r['rel']}"] += 1
                rel_wrong.append(f"{a['name']} -{r['rel']}-> {b['name']}")
            elif full and (fold(a["name"]) in junk or fold(b["name"]) in junk
                           or (ca not in acceptable and not known(ca))
                           or (cb not in acceptable and not known(cb))):
                rp["wrong"] += 1
                fr["wrong"] += 1
                fr[f"wrong:{r['rel']}"] += 1
                rel_wrong.append(f"{a['name']} -{r['rel']}-> {b['name']}")
            else:
                rp["unjudged"] += 1
                fr["unjudged"] += 1
        req = [k for k, x in enumerate(g_rels) if not x[3]]
        # metrics
        fm = collections.Counter()
        facts = []   # (holder entity, key, text)
        for x in file_nodes:
            for k, v in (x["props"] or {}).items():
                if k in ("name", "source_document", "sheet", "columns", "row_count", "sql_table"):
                    continue
                if numbers(v):
                    facts.append((x, k, str(v)))
        _MULT = {"thousand": 1e3, "million": 1e6, "billion": 1e9}
        for o in dmp.get("observations") or []:
            if o.get("superseded") or (not star and o.get("doc") != doc) or o["subject"] not in ents:
                continue
            x = ents[o["subject"]]
            mult = _MULT.get(str(o.get("scale") or "").casefold(), 1.0)
            vals = {o["value"], o["value"] * mult}
            per_txt = str(o.get("period") or "")
            facts.append((x, str(o.get("label") or o["measure"]),
                          " ".join(str(v) for v in sorted(vals)) + f" {o.get('unit') or ''} {per_txt}"))
        neigh = collections.defaultdict(set)
        for r in live_rels:
            neigh[r["from"]].add(cname(live[r["to"]]))
            neigh[r["to"]].add(cname(live[r["from"]]))
        m_loose = m_strict = 0
        used = set()
        for m in g.get("metrics") or []:
            gv = gold_value(m.get("value"))
            if gv is None:
                continue
            mw = words(m.get("measure"))
            subj = canon.get(fold(m.get("subject")), fold(m.get("subject")))
            lo = st = False
            for j, (x, k, text) in enumerate(facts):
                if not any(same_number(n, gv) for n in numbers(text)):
                    continue
                ctx = f"{x['name']} {k} {text} {' '.join(str(v) for v in x['props'].values())}"
                if mw and not (mw & words(ctx)):
                    continue
                lo = True
                used.add(j)
                holder_ok = cname(x) == subj or subj in neigh.get(x["id"], set())
                if holder_ok and period_ok(m.get("period"), ctx):
                    st = True
            m_loose += int(lo)
            m_strict += int(st)
        gold_values = [v for v in (gold_value(m.get("value")) for m in g.get("metrics") or []) if v is not None]
        n_metrics = len(gold_values)
        for j, (x, k, text) in enumerate(facts):
            if j in used or any(same_number(n, gv) for n in numbers(text) for gv in gold_values):
                fm["fact_right"] += 1
            elif g.get("metrics_exhaustive"):
                fm["fact_wrong"] += 1
            else:   # gold metric lists are key facts unless declared exhaustive: unmatched = unjudged
                fm["fact_unjudged"] += 1
        # table-derived (the table extractor's live findings for this file)
        ft = collections.Counter()
        for f in dmp["findings"]:
            if f.get("extractor") != "table" or (not star and doc not in (f.get("docs") or [])):
                continue
            ft[f"{f['kind']}:{f['status']}"] += 1
            if f["kind"] == "entity" and f["status"] == "accepted" and f.get("entity_id") in live:
                c = cname(live[f["entity_id"]])
                ft["entity_gold" if c in g_ents else "entity_acceptable" if (c in acceptable or c in gtypes)
                   else "entity_junk" if c in junk else "entity_other"] += 1
        # header mapping: dataset nodes of this file vs the gold header
        hdr_ok = hdr_n = 0
        dsets = [x for x in live.values() if x["type"] == "dataset" and in_doc(x)]
        for t in g.get("tables") or []:
            gcols = [c for c in (t.get("columns") or []) if not str(c).startswith("<")]
            if not gcols:
                continue
            hdr_n += 1
            want = {fold(c) for c in gcols}
            best = 0.0
            for dsx in dsets:
                if t.get("sheet") and fold(t["sheet"]) not in fold(dsx["props"].get("sheet") or dsx["name"]):
                    continue
                got = {fold(c) for c in str(dsx["props"].get("columns") or "").split(", ")}
                if got:
                    best = max(best, len(want & got) / len(want | got))
            hdr_ok += int(best >= 0.8)
        # doubts
        fd = collections.Counter(f["status"] for f in dmp["findings"]
                                 if star or doc in (f.get("docs") or []))
        rec = {
            "doc_type": g.get("doc_type"), "scope": g.get("scope", "full"),
            "nodes": len(file_nodes), "entity": dict(fe), "type_accuracy": _ratio(type_ok, type_n),
            "entity_recall": _ratio(len(found), len(g_ents)), "gold_entities": len(g_ents),
            "entity_precision": _ratio(fe["gold"] + fe["acceptable"], judged),
            "salience_precision": _ratio(fe["gold"], judged),
            "relation": dict(fr), "relation_recall": _ratio(len(hit & set(req)), len(req)),
            "gold_relations": len(req),
            "relation_precision": _ratio(fr["right"], fr["right"] + fr["wrong"]),
            "metric": dict(fm), "metric_recall_loose": _ratio(m_loose, n_metrics),
            "metric_recall_strict": _ratio(m_strict, n_metrics), "gold_metrics": n_metrics,
            "metric_precision": _ratio(fm["fact_right"], fm["fact_right"] + fm["fact_wrong"]),
            "table": dict(ft), "header_ok": hdr_ok, "header_n": hdr_n,
            "findings": dict(fd),
        }
        if names:
            rec["wrong_nodes"] = sorted(wrong_names)[:80]
            rec["wrong_edges"] = sorted(rel_wrong)[:80]
            rec["missed_entities"] = sorted(set(g_ents) - found)[:80]
            rec["missed_relations"] = sorted(f"{g_rels[k][1]} -{g_rels[k][0]}-> {g_rels[k][2]}"
                                             for k in set(req) - hit)[:80]
        per_file[gid] = rec
        for k in ("gold", "acceptable", "junk", "wrong", "unjudged", "lone", "bare_metric", "metric_nodes"):
            totals[f"ent_{k}"] += fe[k]
        totals["ent_found"] += len(found)
        totals["ent_gold_total"] += len(g_ents)
        totals["type_ok"] += type_ok
        totals["type_n"] += type_n
        totals["rel_right"] += fr["right"]
        totals["rel_wrong"] += fr["wrong"]
        totals["rel_unjudged"] += fr["unjudged"]
        totals["rel_structural"] += fr["structural"]
        totals["rel_metric_links"] += fr["metric_links"]
        totals["rel_hit"] += len(hit & set(req))
        totals["rel_gold"] += len(req)
        for k, v in fr.items():
            if k.startswith(("right:", "wrong:")):
                totals[k] += v
        totals["met_loose"] += m_loose
        totals["met_strict"] += m_strict
        totals["met_gold"] += n_metrics
        totals["fact_right"] += fm["fact_right"]
        totals["fact_wrong"] += fm["fact_wrong"]
        totals["fact_unjudged"] += fm["fact_unjudged"]
        totals["hdr_ok"] += hdr_ok
        totals["hdr_n"] += hdr_n
        for k, v in ft.items():
            totals[f"table_{k}"] += v
        for k, v in fd.items():
            totals[f"findings_{k}"] += v
        totals["files"] += 1
    t = totals
    jud = t["ent_gold"] + t["ent_acceptable"] + t["ent_junk"] + t["ent_wrong"]
    dup = sum(len(v) - 1 for v in gold_nodes_global.values() if len(v) > 1)
    rel_by_type = {}
    for k in sorted({k.split(":", 1)[1] for k in t if k.startswith(("right:", "wrong:"))}):
        r, w = t[f"right:{k}"], t[f"wrong:{k}"]
        rel_by_type[k] = {"right": r, "wrong": w, "precision": _ratio(r, r + w)}
    lone_all = [x for x in live.values() if x["type"] not in EXCLUDED_TYPES]
    lone_by_type = collections.defaultdict(lambda: [0, 0])
    for x in lone_all:
        lone_by_type[x["type"]][0] += 1
        lone_by_type[x["type"]][1] += int(not deg.get(x["id"]))
    summary = {
        "files": t["files"], "missing_documents": t["missing_documents"],
        "live_nodes": len(lone_all), "live_edges": len(live_rels),
        "edges_per_node": _ratio(len(live_rels), len(lone_all)),
        "lone_share": _ratio(sum(1 for x in lone_all if not deg.get(x["id"])), len(lone_all)),
        "lone_by_type": {k: {"n": v[0], "lone_share": _ratio(v[1], v[0])}
                         for k, v in sorted(lone_by_type.items(), key=lambda kv: -kv[1][0])},
        "entity": {"recall": _ratio(t["ent_found"], t["ent_gold_total"]),
                   "precision": _ratio(t["ent_gold"] + t["ent_acceptable"], jud),
                   "salience_precision": _ratio(t["ent_gold"], jud),
                   "type_accuracy": _ratio(t["type_ok"], t["type_n"]),
                   "junk": t["ent_junk"], "wrong": t["ent_wrong"], "unjudged": t["ent_unjudged"],
                   "duplicate_nodes": dup, "metric_nodes": t["ent_metric_nodes"],
                   "bare_metric_nodes": t["ent_bare_metric"]},
        "relation": {"recall": _ratio(t["rel_hit"], t["rel_gold"]),
                     "precision": _ratio(t["rel_right"], t["rel_right"] + t["rel_wrong"]),
                     "right": t["rel_right"], "wrong": t["rel_wrong"], "unjudged": t["rel_unjudged"],
                     "structural_dataset_edges": t["rel_structural"],
                     "metric_links": t["rel_metric_links"], "by_type": rel_by_type},
        "metric": {"recall_loose": _ratio(t["met_loose"], t["met_gold"]),
                   "recall_strict": _ratio(t["met_strict"], t["met_gold"]),
                   "fact_precision": _ratio(t["fact_right"], t["fact_right"] + t["fact_wrong"]),
                   "facts_matched": t["fact_right"], "facts_unjudged": t["fact_unjudged"],
                   "gold": t["met_gold"]},
        "table": {"header_accuracy": _ratio(t["hdr_ok"], t["hdr_n"]), "headers_scored": t["hdr_n"],
                  **{k[6:]: v for k, v in t.items() if k.startswith("table_")}},
        "findings": {k[9:]: v for k, v in t.items() if k.startswith("findings_")},
        "per_path": [{"extractor": ex, "kind": kind, "key": key, "right": c["right"], "wrong": c["wrong"],
                      "unjudged": c["unjudged"], "precision": _ratio(c["right"], c["right"] + c["wrong"])}
                     for (ex, kind, key), c in sorted(per_path.items())],
    }
    return {"summary": summary, "per_file": per_file}


# ── an offline extractor's JSON (the Claude prose pass, a pilot) as a dump ──────────────────────
def from_extraction(outputs: Dict[str, Dict[str, Any]], texts: Dict[str, str]) -> Dict[str, Any]:
    """`outputs`: doc file -> {"entities", "relations", "observations"} (the cg40 extractor shape);
    `texts`: doc file -> its text, to verify every quote. Unverified quotes are DROPPED and counted
    (`quote_check`), exactly as the engine would refuse them. Observations become numeric properties
    of their subject node (`<measure> <period> <basis>`), so the metric scorer reads them."""
    ents: Dict[Tuple[str, str], Dict[str, Any]] = {}
    rels = []
    qc = collections.Counter()

    def norm_ws(t: str) -> str:
        return " ".join(str(t or "").split()).casefold()

    def node(doc, name, typ="organization"):
        k = (doc, fold(name))
        if k not in ents:
            ents[k] = {"id": f"x{len(ents)}", "type": typ, "name": name, "props": {"name": name},
                       "demoted": False, "docs": [doc], "via": ["extract"]}
        return ents[k]
    for doc, out in outputs.items():
        text = norm_ws(texts.get(doc, ""))

        def ok(item) -> bool:
            q = norm_ws(item.get("quote"))
            good = bool(q) and q in text
            qc["verified" if good else "unverified"] += 1
            return good
        names = {}
        for e in out.get("entities") or []:
            if not ok(e):
                continue
            n = node(doc, e["name"], e.get("type") or "organization")
            n["type"] = e.get("type") or n["type"]
            if e.get("role"):
                n["props"]["role"] = e["role"]
            for a in e.get("aliases") or []:
                names[fold(a)] = n
            names[fold(e["name"])] = n
        for r in out.get("relations") or []:
            if not ok(r):
                continue
            a = names.get(fold(r["from"])) or node(doc, r["from"])
            b = names.get(fold(r["to"])) or node(doc, r["to"])
            rels.append({"rel": r["rel"], "from": a["id"], "to": b["id"], "demoted": False, "docs": [doc]})
        for o in out.get("observations") or []:
            if not ok(o):
                continue
            n = names.get(fold(o.get("subject"))) or node(doc, o.get("subject") or "?")
            key = " ".join(str(o.get(k) or "") for k in ("measure", "period", "basis")).strip()
            n["props"][key] = f"{o.get('value')} {o.get('unit') or ''} {o.get('period') or ''}".strip()
    return {"documents": {d: d for d in outputs}, "entities": list(ents.values()), "relationships": rels,
            "findings": [], "quote_check": dict(qc)}


# ── build: a fresh memory, the way the app builds one, under the load rule ─────────────────────
def build(folder: str, home: str, files: Optional[List[str]] = None,
          template: str = "universal") -> Dict[str, Any]:
    if os.path.realpath(home).startswith(OWNER_HOME):
        raise SystemExit("refusing to build inside ~/.canongraph")
    paths = files if files is not None else sorted(
        p for p in glob.glob(os.path.join(folder, "*")) if os.path.isfile(p))
    if len(paths) > MAX_FILES:
        raise SystemExit(f"{len(paths)} files: the load rule allows at most {MAX_FILES} per run")
    os.environ.setdefault("CG_ONNX_THREADS", "4")
    os.environ.setdefault("OMP_NUM_THREADS", "4")
    import ocr_helper
    ocr_helper.ensure_env()          # scanned PDFs are read, or loudly not (CG_OCR_HELPER=off)
    import graph_quality as GQ
    _S, home, meta = GQ.build(folder, home=home, files=paths, template=template)
    meta["home"] = home
    return meta


def _print(summary: Dict[str, Any]) -> None:
    s = summary
    print(f"files {s['files']}  nodes {s['live_nodes']}  edges {s['live_edges']}  "
          f"edges/node {s['edges_per_node']}  lone {s['lone_share']}")
    for k in ("entity", "relation", "metric", "table", "findings"):
        v = {kk: vv for kk, vv in s[k].items() if kk != "by_type"}
        print(f"  {k:9} {json.dumps(v)}")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("folder")
    b.add_argument("--home", required=True)
    b.add_argument("--template", default="universal", help="bundled topology (e.g. diligence)")
    d = sub.add_parser("dump")
    d.add_argument("path")
    d.add_argument("--out", required=True)
    s = sub.add_parser("score")
    s.add_argument("--dump", required=True)
    s.add_argument("--gold", required=True)
    s.add_argument("--folder", help="the scored files (for table_records cell lookups)")
    x = sub.add_parser("from-json", help="score an offline extractor's JSON outputs")
    x.add_argument("--outputs", required=True, help="dir of <id>.json extractor outputs")
    x.add_argument("--texts", required=True, help="dir of <id>.txt document texts")
    x.add_argument("--gold", required=True)
    x.add_argument("--json")
    x.add_argument("--per-file", action="store_true")
    x.add_argument("--names", action="store_true")
    r = sub.add_parser("run")
    r.add_argument("folder")
    r.add_argument("--gold", required=True)
    r.add_argument("--home", required=True)
    r.add_argument("--template", default="universal", help="bundled topology (e.g. diligence)")
    for p in (s, r):
        p.add_argument("--json")
        p.add_argument("--per-file", action="store_true")
        p.add_argument("--names", action="store_true",
                       help="include wrong/missed NAMES (synthetic corpora only; never paste for real data)")
    a = ap.parse_args(argv)
    if a.cmd == "build":
        print(json.dumps(build(a.folder, a.home, template=a.template)))
        return
    if a.cmd == "dump":
        json.dump(dump(a.path), open(a.out, "w"), default=sorted)
        return
    if a.cmd == "from-json":
        gold = load_gold(a.gold)
        ids = {gid: g.get("file") for gid, g in gold["files"].items()}
        outputs, texts = {}, {}
        for p in sorted(glob.glob(os.path.join(a.outputs, "*.json"))):
            gid = os.path.splitext(os.path.basename(p))[0]
            if gid in ids:
                outputs[ids[gid]] = json.load(open(p))
                tp = os.path.join(a.texts, gid + ".txt")
                texts[ids[gid]] = open(tp).read() if os.path.exists(tp) else ""
        gold["files"] = {gid: g for gid, g in gold["files"].items() if g.get("file") in outputs}
        dmp = from_extraction(outputs, texts)
        res = score(dmp, gold, names=a.names)
        res["summary"]["quote_check"] = dmp["quote_check"]
        _print(res["summary"])
        print("  quotes   ", json.dumps(dmp["quote_check"]))
        if a.per_file:
            for gid, rec in res["per_file"].items():
                print(gid, json.dumps({k: rec.get(k) for k in (
                    "entity_precision", "entity_recall", "relation_precision", "relation_recall",
                    "metric_recall_loose", "metric_recall_strict")}))
        if a.json:
            json.dump(res, open(a.json, "w"), indent=1, default=sorted)
        return
    if a.cmd == "run":
        build(a.folder, a.home, template=a.template)
        dmp = dump(a.home)
        folder = a.folder
    else:
        dmp = json.load(open(a.dump))
        folder = a.folder
    res = score(dmp, load_gold(a.gold), folder=folder, names=a.names)
    _print(res["summary"])
    if a.per_file:
        for gid, rec in res["per_file"].items():
            print(gid, json.dumps({k: rec.get(k) for k in (
                "doc_type", "nodes", "entity_precision", "entity_recall", "relation_precision",
                "relation_recall", "metric_recall_loose", "metric_recall_strict", "findings")}))
    if a.json:
        json.dump(res, open(a.json, "w"), indent=1, default=sorted)


if __name__ == "__main__":
    main()
