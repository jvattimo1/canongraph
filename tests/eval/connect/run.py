"""The "answers that lie in how things connect" measurement: no model in the loop.

    PYTHONPATH=$PWD python -m pytest -p no:cacheprovider -q -s tests/eval/test_connect_eval.py

`run(size, seed, variant_rate)` builds the fictional project (tests/eval/connect/gen.py), imports it
into a THROWAWAY memory the way a dropped file is imported (`ingest_file`), under two engine
conditions, and returns a scorecard of plain numbers (no paths):

  no_extractor        nothing reads the prose into entities: what the engine does by itself with
                      files alone (text, search index, tables)
  bundled_extractor   the engine's own bundled extractor on (CG_SPOTTER=on: GLiNER2 on onnxruntime,
                      a small local network, NOT a language model, deterministic on CPU)

Measurements, per condition: (a) link completeness, (b) search, one call, (c) search, two calls,
(d) counting by scripted queries over the read verbs (tables/sql, grep, search mentions).
"""
from __future__ import annotations

import contextlib
import json
import os
import re
try:
    import resource
except ImportError:      # Windows
    resource = None
import shutil
import sys
import tempfile
import time
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from tests.eval.connect import gen, questions  # noqa: E402

CONDITIONS = {"no_extractor": {}, "bundled_extractor": {"CG_SPOTTER": "on"}}
# Same corpus, same questions; only these switches differ. Names say what is on.
SETTINGS = {
    "graph_off": {"CG_GRAPH_ARM": "off", "CG_GRAPH_PRIOR_W": "0"},
    "defaults": {},
    "arm_only": {"CG_GRAPH_PRIOR_W": "0"},
    "prior_only": {"CG_GRAPH_ARM": "off"},
    "arm_one_hop": {"CG_GRAPH_PRIOR_W": "0", "CG_GRAPH_ARM_HOPS": "1"},
    # e2: every other setting has the name book on (its search expansion included); this one is
    # the engine as it was before it (CG_NAME_BOOK=off turns every read use off)
    "name_book_off": {"CG_NAME_BOOK": "off"},
}
VARIANT_KINDS = ["suffix", "hyphen", "joined", "last_first", "abbreviation", "initial"]
LINK_TYPES = ["names_vendor", "covers_system", "owned_by", "at_site", "renews_on"]
MAX_SECOND = 12                     # second-look queries per question (one per intermediate)
_ENV_KEYS = ["CANONGRAPH_HOME", "CG_BACKEND", "CG_DATA_DIR", "CG_TOPOLOGY", "CG_INGEST_ROOTS",
             "CG_EXTRACTION_MODE", "CG_SPOTTER", "CG_GRAPH_ARM", "CG_GRAPH_PRIOR_W",
             "CG_GRAPH_ARM_HOPS", "CG_READ_ONLY", "CG_TOKENS", "CG_AUTH_TOKEN", "CG_NAME_BOOK"]


def _norm(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip().casefold()


@contextlib.contextmanager
def _env(over: Dict[str, Optional[str]]):
    saved = {k: os.environ.get(k) for k in over}
    for k, v in over.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    try:
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _r(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(float(x), 4)


def _mean(xs: List[float]) -> Optional[float]:
    return _r(sum(xs) / len(xs)) if xs else None


def _split(rows: List[Dict], fn) -> Dict[str, Any]:
    """Aggregate `fn(rows) -> dict` over all rows and the variant / no-variant halves."""
    out = {}
    for name, sel in (("all", rows), ("variant", [r for r in rows if r["touches_variant"]]),
                      ("no_variant", [r for r in rows if not r["touches_variant"]])):
        out[name] = fn(sel)
    return out


# ── the engine, read the way the harness is allowed to (internals, for measurement (a)) ────────

class Engine:
    def __init__(self, S, truth):
        self.S, self.truth = S, truth
        self.ix = questions.index(truth)
        st = S._store()
        self.name_ids: Dict[str, Set[str]] = {}
        self.types: Dict[str, str] = {}
        for r in st.query("SELECT entity_id, entity_type, natural_key, properties FROM entity"):
            props = r["properties"]
            if isinstance(props, str):
                try:
                    props = json.loads(props)
                except ValueError:
                    props = {}
            for nm in {(props or {}).get("name"), (r["natural_key"] or "").split("=", 1)[-1]}:
                if nm:
                    self.name_ids.setdefault(_norm(nm), set()).add(r["entity_id"])
            self.types[r["entity_id"]] = r["entity_type"]
        self.n_entities = len(self.types)
        self.pairs: Set[Tuple[str, str]] = set()
        for r in st.query("SELECT rel_key, from_entity_id f, to_entity_id t FROM relationship"):
            self.pairs.add((r["f"], r["t"]))
            self.pairs.add((r["t"], r["f"]))
        self.chunk_ents: Dict[str, Set[str]] = {}
        for r in st.query("SELECT chunk_id, entity_id FROM mention WHERE source IN "
                          "('evidence', 'linked', 'coref')"):
            self.chunk_ents.setdefault(r["chunk_id"], set()).add(r["entity_id"])
        self.chunks = [(r["doc_id"], r["chunk_id"], _norm(r["text"]))
                       for r in st.query("SELECT doc_id, chunk_id, text FROM document_chunk")]
        self.tables: Dict[str, List[Dict]] = {}
        for t in S.tables(op="list").get("tables", []):
            rows = S.sql(f"SELECT * FROM {t['table']} WHERE _kind IS NULL", None, 1000)
            self.tables[t["doc_id"]] = rows.get("rows") or []

    def ids_for(self, forms: Iterable[str]) -> Set[str]:
        out: Set[str] = set()
        for f in forms:
            out |= self.name_ids.get(_norm(f), set())
        return out


def _forms(truth, ix, kind: str, ident: str) -> List[str]:
    if kind == "contract":
        return [ident]
    if kind == "date":
        return questions.date_forms(ident)
    return questions.forms_of(truth, ix, ident)


def _link_rows(truth) -> List[Dict[str, Any]]:
    ix = questions.index(truth)
    inv, reg, cf = truth["inventory_file"], truth["register_file"], truth["contract_file"]
    variant_docs: Dict[str, Set[str]] = {}
    for m in truth["mentions"]:
        if m["kind"]:
            variant_docs.setdefault(m["entity"], set()).add(m["doc"])
    out = []

    def has_variant(eid, docs):
        return any(d in docs or d.split("#")[0] in docs for d in variant_docs.get(eid, set()))

    for c in truth["contracts"]:
        docs = {cf[c["id"]], reg}
        out.append({"type": "names_vendor", "a": ("contract", c["id"]), "b": ("entity", c["vendor"]),
                    "variant": has_variant(c["vendor"], docs), "cid": c["id"], "docs": docs})
        out.append({"type": "renews_on", "a": ("contract", c["id"]), "b": ("date", c["renews"]),
                    "variant": False, "cid": c["id"], "docs": docs})
        for s in c["covers"]:
            out.append({"type": "covers_system", "a": ("contract", c["id"]), "b": ("entity", s),
                        "variant": has_variant(s, {cf[c["id"]]}), "cid": c["id"],
                        "docs": {cf[c["id"]]}})
    for s in truth["systems"]:
        for typ, other in (("owned_by", s["owner"]), ("at_site", s["site"])):
            out.append({"type": typ, "a": ("entity", s["id"]), "b": ("entity", other),
                        "variant": has_variant(s["id"], {inv}) or has_variant(other, {inv}),
                        "cid": None, "docs": {inv}})
    return out


def link_completeness(E: Engine) -> Dict[str, Any]:
    truth, ix = E.truth, E.ix
    inv, reg = truth["inventory_file"], truth["register_file"]
    reg_rows, inv_rows = E.tables.get(reg, []), E.tables.get(inv, [])
    sysform = {s["id"]: {_norm(f) for f in questions.forms_of(truth, ix, s["id"])}
               for s in truth["systems"]}
    allform = {e: {_norm(f) for f in questions.forms_of(truth, ix, e)} for e in ix["ents"]}
    rows = []
    for L in _link_rows(truth):
        af, bf = _forms(truth, ix, *L["a"]), _forms(truth, ix, *L["b"])
        ia, ib = E.ids_for(af), (E.ids_for(bf) if L["b"][0] == "entity" else set())
        edge = any((a, b) in E.pairs for a in ia for b in ib)
        linked = any(ia & ents and ib & ents for ents in E.chunk_ents.values())
        t = L["type"]
        if t == "names_vendor":
            table = any(r["contract_id"] == L["cid"] and _norm(r["vendor"]) in allform[L["b"][1]]
                        for r in reg_rows)
        elif t == "renews_on":
            table = any(r["contract_id"] == L["cid"] and str(r["renewal_date"])[:10] == L["b"][1]
                        for r in reg_rows)
        elif t in ("owned_by", "at_site"):
            col = "owner" if t == "owned_by" else "site"
            table = any(_norm(r["system"]) in allform[L["a"][1]]
                        and _norm(r[col]) in allform[L["b"][1]] for r in inv_rows)
        else:
            table = False
        na, nb = [_norm(f) for f in af], [_norm(f) for f in bf]
        raw_chunk = any(any(x in tx for x in na) and any(y in tx for y in nb)
                        for _d, _c, tx in E.chunks)
        docs_text: Dict[str, str] = {}
        for d, _c, tx in E.chunks:
            docs_text[d] = docs_text.get(d, "") + " " + tx
        raw_doc = any(any(x in tx for x in na) and any(y in tx for y in nb)
                      for tx in docs_text.values())
        rows.append({"type": t, "touches_variant": L["variant"],
                     "a_node": bool(ia), "b_node": bool(ib) if L["b"][0] == "entity" else None,
                     "edge": edge, "linked_mention": linked, "table_row": table,
                     "engine_any": edge or linked or table, "raw_chunk": raw_chunk,
                     "raw_doc": raw_doc})

    def agg(sel):
        n = len(sel)
        f = lambda k: sum(1 for r in sel if r[k])                     # noqa: E731
        nb = [r for r in sel if r["b_node"] is not None]
        return {"n": n, "a_node": f("a_node"), "b_node": sum(1 for r in nb if r["b_node"]),
                "b_node_n": len(nb), "edge": f("edge"), "linked_mention": f("linked_mention"),
                "table_row": f("table_row"), "engine_any": f("engine_any"),
                "raw_chunk": f("raw_chunk"), "raw_same_document": f("raw_doc")}

    out = {t: _split([r for r in rows if r["type"] == t], agg) for t in LINK_TYPES}
    out["entities_in_engine"] = {"nodes": E.n_entities,
                                 "by_type": _count_by(E.types.values())}
    return out


def _count_by(xs) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for x in xs:
        out[x] = out.get(x, 0) + 1
    return dict(sorted(out.items()))


# ── search ────────────────────────────────────────────────────────────────────────────────

def _score_sets(q: Dict, docs: Set[str], text: str) -> Dict[str, float]:
    gold = set(q["gold_docs"])
    cov = [any(_norm(f) in text for f in forms) for forms in q["item_forms"]]
    strict = [_norm(i) in text for i in q["items"]]
    return {"doc_recall": len(docs & gold) / len(gold) if gold else 1.0,
            "item_cov": sum(cov) / len(cov) if cov else 1.0,
            "item_cov_strict": sum(strict) / len(strict) if strict else 1.0}


def _search(S, text: str, k: int) -> List[Dict]:
    return S.search(text, top_k=k).get("passages") or []


def _passage_view(ps: List[Dict]):
    return {p.get("doc_id") for p in ps}, " ".join(_norm(p.get("text")) for p in ps)


def search_measures(S, qs: List[Dict]) -> Dict[str, Any]:
    one_call: Dict[str, Any] = {}
    two_call: Dict[str, Any] = {}
    differs: Dict[str, int] = {}
    base_docs: Dict[str, List[str]] = {}
    for name, over in SETTINGS.items():
        env = {"CG_GRAPH_ARM": None, "CG_GRAPH_PRIOR_W": None, "CG_GRAPH_ARM_HOPS": None,
               "CG_NAME_BOOK": None}
        env.update(over)
        rows1, rows2 = [], []
        with _env(env):
            for q in qs:
                ps = _search(S, q["text"], 10)
                if name == "graph_off":
                    base_docs[q["id"]] = [p.get("doc_id") for p in ps]
                elif base_docs.get(q["id"]) != [p.get("doc_id") for p in ps]:
                    differs[name] = differs.get(name, 0) + 1
                row = {"shape": q["shape"], "touches_variant": q["touches_variant"],
                       "kinds": q.get("variant_kinds") or []}
                for k in (5, 10):
                    d, t = _passage_view(ps[:k])
                    for m, v in _score_sets(q, d, t).items():
                        row[f"{m}@{k}"] = v
                rows1.append(row)
                if q["shape"] == "two_step":
                    row2 = {"shape": q["shape"], "touches_variant": q["touches_variant"]}
                    seconds = [_search(S, s, 10) for s in q["second"][:MAX_SECOND]]
                    for k in (5, 10):
                        d, t = _passage_view(ps[:k] + [p for sp in seconds for p in sp[:k]])
                        for m, v in _score_sets(q, d, t).items():
                            row2[f"{m}@{k}"] = v
                    row2["calls"] = 1 + len(seconds)
                    rows2.append(row2)

        def agg(sel, keys=("doc_recall@5", "doc_recall@10", "item_cov@5", "item_cov@10",
                           "item_cov_strict@5", "item_cov_strict@10")):
            d = {"n_questions": len(sel)}
            for k in keys:
                d[k] = _mean([r[k] for r in sel])
            if sel and "calls" in sel[0]:
                d["mean_calls"] = _mean([r["calls"] for r in sel])
            return d

        one_call[name] = {sh: _split([r for r in rows1 if r["shape"] == sh], agg)
                          for sh in ("one_step", "two_step", "counting")}
        if name in ("defaults", "name_book_off"):     # e2: by the variant kind a question touches
            one_call[name]["by_variant_kind"] = {
                kd: agg([r for r in rows1 if kd in r["kinds"]]) for kd in VARIANT_KINDS}
        if rows2:
            two_call[name] = {"two_step": _split(rows2, agg)}
    return {"one_call": one_call, "two_call": two_call,
            "questions_whose_top10_documents_differ_from_graph_off": dict(sorted(differs.items()))}


# ── counting, by scripted queries over the read verbs ─────────────────────────────────────────

class Counter:
    """One fixed script per question template and route. `exact` writes the name as the question
    gives it; `tolerant` matches on the name's distinctive word (first word; surname for a person)."""

    def __init__(self, S, E: Engine):
        self.S, self.E, self.truth, self.ix = S, E, E.truth, E.ix
        self.tabs = {t["doc_id"]: t["table"] for t in S.tables(op="list").get("tables", [])}
        self.reg = self.tabs.get(self.truth["register_file"])
        self.inv = self.tabs.get(self.truth["inventory_file"])
        docs = S.sql("SELECT doc_id FROM documents WHERE doc_id LIKE 'contract-%'", None, 1000)
        self.contract_docs = sorted(r["doc_id"] for r in (docs.get("rows") or []))
        self.form_eid = {}
        for e in self.ix["ents"]:
            for f in questions.forms_of(self.truth, self.ix, e):
                self.form_eid[_norm(f)] = e
        self._grep: Dict[Tuple[str, str], Set[str]] = {}
        self._mention: Dict[str, Set[str]] = {}

    @staticmethod
    def _tok(name: str, person: bool) -> str:
        w = name.split()
        return w[-1] if person else w[0]

    def _sql(self, query: str, params=None) -> List[Dict]:
        r = self.S.sql(query, params, 1000)
        return r.get("rows") or []

    @staticmethod
    def _cid(doc_id: str) -> Optional[str]:
        m = re.match(r"contract-(CT-\d+)\.md$", doc_id)
        return m.group(1) if m else None

    def _grep_docs(self, pattern: str) -> Set[str]:
        key = ("g", pattern)
        if key not in self._grep:
            r = self.S.grep(pattern=pattern, docs=self.contract_docs, max=1)
            self._grep[key] = {self._cid(b["doc_id"]) for b in r.get("by_doc") or []} - {None}
        return self._grep[key]

    def _mention_docs(self, eid: str) -> Optional[Set[str]]:
        """Contract documents whose search passages mention the entity: found by name through
        describe_entity, then the passages `search` returns for that name (top 50, every mention)."""
        if eid in self._mention:
            return self._mention[eid]
        name = self.ix["ents"][eid]["name"]
        d = self.S.describe_entity(name)
        out: Optional[Set[str]] = None
        if d.get("found"):
            got = d["entity_id"]
            ps = self.S.search(name, top_k=50, detail=True).get("passages") or []
            out = {self._cid(p.get("doc_id") or "") for p in ps
                   if any(m.get("id") == got for m in p.get("mentions") or [])} - {None}
        self._mention[eid] = out
        return out

    def _grep_same(self, name: str) -> Set[str]:
        """e2: contract documents grep(same_as=name) finds (every form the name book joins)."""
        key = ("s", name)
        if key not in self._grep:
            r = self.S.grep(same_as=name, docs=self.contract_docs, max=1)
            self._grep[key] = {self._cid(b["doc_id"]) for b in r.get("by_doc") or []} - {None}
        return self._grep[key]

    def _names_groups(self) -> Dict[str, str]:
        """e2: {surface: group} of the `same` rows of cg.sql's names view."""
        if not hasattr(self, "_ng"):
            rows = self._sql("SELECT surface, group_id FROM names WHERE status = 'same'")
            self._ng = {r["surface"]: r["group_id"] for r in rows}
        return self._ng

    def table_name_book(self, q: Dict) -> Optional[Set[str]]:
        """e2: the scripts an AI app writes with the name book: same_as() in SQL, the names view
        to group by."""
        t, arg = q["template"], q["arg"]
        ix = self.ix
        if t == "c1":
            return self.table(q, "exact")
        if t == "c2":
            rows = self._sql(f"SELECT system FROM {self.inv} WHERE same_as(owner, ?)",
                             [ix["ents"][arg]["name"]])
            return {self.form_eid.get(_norm(r["system"])) for r in rows} - {None}
        if t == "c3":
            rows = self._sql(f"SELECT contract_id FROM {self.reg} WHERE same_as(vendor, ?)",
                             [ix["ents"][arg]["name"]])
            return {r["contract_id"] for r in rows}
        if t == "c6":
            groups = self._names_groups()
            rows = self._sql(f"SELECT vendor v, COUNT(*) n FROM {self.reg} GROUP BY vendor")
            tot: Dict[str, int] = {}
            for r in rows:                     # one total per name-book group (or per spelling)
                g = groups.get(r["v"]) or ("=" + _norm(r["v"]))
                tot[g] = tot.get(g, 0) + r["n"]
            ent: Dict[str, Optional[str]] = {}
            for r in rows:
                g = groups.get(r["v"]) or ("=" + _norm(r["v"]))
                ent.setdefault(g, self.form_eid.get(_norm(r["v"])))
                if ent[g] is None:
                    ent[g] = self.form_eid.get(_norm(r["v"]))
            top = max(tot.values()) if tot else 0
            return {ent[g] for g, n in tot.items() if n == top and ent[g]} if top else set()
        return None

    def prose_name_book(self, q: Dict) -> Optional[Set[str]]:
        t, arg = q["template"], q["arg"]
        name = lambda e: self.ix["ents"][e]["name"]                     # noqa: E731
        if t == "c1":
            return self.prose(q, "exact")
        if t in ("c3", "c4"):
            return set(self._grep_same(name(arg)))
        if t == "c5":
            mine = self._grep_same(name(arg))
            co = {s["id"]: len(mine & self._grep_same(s["name"])) for s in self.truth["systems"]
                  if s["id"] != arg}
            top = max(co.values()) if co else 0
            return {s for s, n in co.items() if n == top} if top else set()
        if t == "c6":
            n = {v["id"]: len(self._grep_same(v["name"])) for v in self.truth["vendors"]}
            top = max(n.values()) if n else 0
            return {v for v, k in n.items() if k == top} if top else set()
        return None

    # -- per template --------------------------------------------------------------------
    def table(self, q: Dict, mode: str) -> Optional[Set[str]]:
        t, arg = q["template"], q["arg"]
        ix = self.ix
        if t == "c1":
            y, n = arg.split("-Q")
            lo = f"{y}-{(int(n) - 1) * 3 + 1:02d}-01"
            hi = f"{int(y) + (1 if n == '4' else 0)}-{(int(n) * 3) % 12 + 1:02d}-01"
            return {r["contract_id"] for r in self._sql(
                f"SELECT contract_id FROM {self.reg} WHERE renewal_date >= ? AND renewal_date < ?",
                [lo, hi])}
        if t == "c2":
            nm = ix["ents"][arg]["name"]
            if mode == "exact":
                rows = self._sql(f"SELECT system FROM {self.inv} WHERE owner = ?", [nm])
            else:
                rows = self._sql(f"SELECT system FROM {self.inv} WHERE owner LIKE ?",
                                 [f"%{self._tok(nm, True)}%"])
            return {self.form_eid.get(_norm(r["system"])) for r in rows} - {None}
        if t == "c3":
            nm = ix["ents"][arg]["name"]
            if mode == "exact":
                rows = self._sql(f"SELECT contract_id FROM {self.reg} WHERE vendor = ?", [nm])
            else:
                rows = self._sql(f"SELECT contract_id FROM {self.reg} WHERE vendor LIKE ?",
                                 [f"{self._tok(nm, False)}%"])
            return {r["contract_id"] for r in rows}
        if t == "c6":
            if mode == "exact":
                rows = self._sql(f"SELECT vendor v, COUNT(*) n FROM {self.reg} GROUP BY vendor")
                key = lambda v: self.form_eid.get(_norm(v))             # noqa: E731
            else:
                rows = self._sql("SELECT substr(vendor, 1, instr(vendor || ' ', ' ') - 1) v, "
                                 f"COUNT(*) n FROM {self.reg} GROUP BY 1")
                first = {_norm(e["name"].split()[0]): e["id"] for e in self.truth["vendors"]}
                key = lambda v: first.get(_norm(v))                      # noqa: E731
            tot: Dict[str, int] = {}
            for r in rows:
                k = key(r["v"])
                if k:
                    tot[k] = tot.get(k, 0) + r["n"]
            top = max(tot.values()) if tot else 0
            return {k for k, n in tot.items() if n == top} if top else set()
        return None

    def prose(self, q: Dict, mode: str) -> Optional[Set[str]]:
        t, arg = q["template"], q["arg"]
        ix = self.ix

        def pat(eid, person=False):
            nm = ix["ents"][eid]["name"]
            return re.escape(nm) if mode == "exact" else r"\b" + re.escape(self._tok(nm, person)) + r"\b"
        if t == "c1":
            y, n = arg.split("-Q")
            mons = gen._MONTHS[(int(n) - 1) * 3:(int(n) - 1) * 3 + 3]
            alt = "|".join(mons)
            return self._grep_docs(rf"\b\d{{1,2}} ({alt}) {y}\b|\b({alt}) \d{{1,2}}, {y}\b")
        if t == "c3":
            return set(self._grep_docs(pat(arg)))
        if t == "c4":
            return set(self._grep_docs(pat(arg)))
        if t == "c5":
            mine = self._grep_docs(pat(arg))
            co = {s["id"]: len(mine & self._grep_docs(pat(s["id"]))) for s in self.truth["systems"]
                  if s["id"] != arg}
            top = max(co.values()) if co else 0
            return {s for s, n in co.items() if n == top} if top else set()
        if t == "c6":
            n = {v["id"]: len(self._grep_docs(pat(v["id"]))) for v in self.truth["vendors"]}
            top = max(n.values()) if n else 0
            return {v for v, k in n.items() if k == top} if top else set()
        return None

    def mentions(self, q: Dict) -> Optional[Set[str]]:
        t, arg = q["template"], q["arg"]
        if t in ("c3", "c4"):
            return self._mention_docs(arg)
        if t == "c5":
            mine = self._mention_docs(arg)
            if mine is None:
                return None
            co = {}
            for s in self.truth["systems"]:
                if s["id"] != arg:
                    other = self._mention_docs(s["id"])
                    co[s["id"]] = len(mine & (other or set()))
            top = max(co.values()) if co else 0
            return {s for s, n in co.items() if n == top} if top else set()
        return None


def _score_count(q: Dict, got: Optional[Set[str]]) -> Dict[str, Any]:
    gold = set(q["item_ids"])
    if got is None:
        return {"no_answer": True, "touches_variant": q["touches_variant"]}
    hit = len(got & gold)
    return {"no_answer": False, "touches_variant": q["touches_variant"],
            "exact": got == gold, "count_ok": len(got) == len(gold),
            "recall": hit / len(gold) if gold else (1.0 if not got else 0.0),
            "precision": (hit / len(got)) if got else None}


def counting_measures(S, E: Engine, qs: List[Dict]) -> Dict[str, Any]:
    C = Counter(S, E)
    cq = [q for q in qs if q["shape"] == "counting"]
    routes = [("table", "exact"), ("table", "tolerant"), ("prose", "exact"),
              ("prose", "tolerant"), ("mentions", "exact"),
              ("table", "name_book"), ("prose", "name_book")]          # e2
    scored: Dict[str, List[Dict]] = {f"{r}/{m}": [] for r, m in routes}
    for q in cq:
        for route, mode in routes:
            if route not in q["routes"]:
                continue
            try:
                if mode == "name_book":
                    got = C.table_name_book(q) if route == "table" else C.prose_name_book(q)
                else:
                    got = (C.table(q, mode) if route == "table" else
                           C.prose(q, mode) if route == "prose" else C.mentions(q))
            except Exception:                                     # a failing script = no answer
                got = None
            row = _score_count(q, got)
            row["template"] = q["template"]
            row["kinds"] = q.get("variant_kinds") or []
            scored[f"{route}/{mode}"].append(row)

    def agg(sel):
        ans = [r for r in sel if not r["no_answer"]]
        prec = [r["precision"] for r in ans if r["precision"] is not None]
        return {"n_questions": len(sel), "answered": len(ans),
                "exact_match": sum(1 for r in ans if r["exact"]),
                "count_correct": sum(1 for r in ans if r["count_ok"]),
                "mean_recall": _mean([r["recall"] for r in ans]) if ans else None,
                "mean_recall_all_questions": _mean([r["recall"] if not r["no_answer"] else 0.0
                                                    for r in sel]),
                "mean_precision": _mean(prec), "precision_n": len(prec)}

    out = {k: _split(v, agg) for k, v in scored.items() if v}
    for k, v in scored.items():                            # e2: by the variant kind touched
        if v:
            out[k]["by_variant_kind"] = {kd: agg([r for r in v if kd in r["kinds"]])
                                         for kd in VARIANT_KINDS}
    by_tpl = {}
    for k, v in scored.items():
        for tpl in sorted({r["template"] for r in v}):
            by_tpl[f"{k}/{tpl}"] = agg([r for r in v if r["template"] == tpl])
    return {"by_route": out, "by_template": by_tpl}


# ── e2: the name book itself, against the truth ──────────────────────────────────────────────

def _variant_kinds(truth: Dict, q: Dict) -> List[str]:
    ents, gold = set(q["entities"]), set(q["gold_docs"])
    return sorted({m["kind"] for m in truth["mentions"]
                   if m["kind"] and m["entity"] in ents and m["doc"].split("#")[0] in gold})


def name_book_measures(S, truth: Dict) -> Dict[str, Any]:
    """Which written forms the book joins, against the truth (read from the store, for measuring):

    joins_by_variant_kind  per kind, of the (variant, name) pairs the project writes both of:
                           how many the book puts in one `same` group, and how many it lists as a
                           candidate instead
    wrong_joins            pairs of written forms of DIFFERENT truth things in one `same` group,
                           over every such pair the book holds (all of them, the denominator)
    distractor_wrong_joins per distractor kind: distractors in one group with the thing they
                           resemble, over the distractors the book holds"""
    from canongraph import namebook
    b = namebook.book(S._store())
    ix = questions.index(truth)
    owner: Dict[str, str] = {}
    for e in ix["ents"].values():
        for f in questions.forms_of(truth, ix, e["id"]):
            owner[namebook.norm(f)] = e["id"]
    for r in truth.get("rivals") or []:
        owner[namebook.norm(r["name"])] = r.get("same_id") or r["id"]   # round 4: forms of one
    for r in truth.get("rivals") or []:
        n = namebook.norm(r["name"])
        if len({(x.get("same_id") or x["id"]) for x in truth["rivals"]
                              if namebook.norm(x["name"]) == n}) > 1:
            # round 4: rivals told apart only by letter case ("Rush Led" / "Rush LED") cannot be
            # measured by the case-free form; the per-distractor measure below reads them by node
            owner.pop(n, None)
    held = {n: g for n, g in b.by_norm.items() if n in owner}
    groups: Dict[str, List[str]] = {}
    for n, g in held.items():
        groups.setdefault(g, []).append(n)
    wrong = sum(1 for ns in groups.values() for i, a in enumerate(ns) for c in ns[i + 1:]
                if owner[a] != owner[c])
    ids = list(held)
    total = 0
    by_id: Dict[str, int] = {}
    for n in ids:
        by_id[owner[n]] = by_id.get(owner[n], 0) + 1
    total = len(ids) * (len(ids) - 1) // 2 - sum(k * (k - 1) // 2 for k in by_id.values())
    joins: Dict[str, Dict[str, int]] = {k: {"pairs": 0, "same": 0, "candidate": 0}
                                        for k in VARIANT_KINDS}
    for e in ix["ents"].values():
        cn = namebook.norm(e["name"])
        if cn not in held:
            continue
        cands = {namebook.norm(r[2]) for r in b.candidates(held[cn])}
        for kind, text in e["variants"]:
            vn = namebook.norm(text)
            if vn not in held:
                continue
            j = joins.setdefault(kind, {"pairs": 0, "same": 0, "candidate": 0})
            j["pairs"] += 1
            if held[vn] == held[cn]:
                j["same"] += 1
            elif vn in cands:
                j["candidate"] += 1
    dis: Dict[str, Dict[str, int]] = {}
    for r in truth.get("rivals") or []:
        # round 4: by the written form (letter case kept: "Rush Led" / "Rush LED" are two rivals)
        g = b.by_node.get(namebook.node(r["name"]))
        d = dis.setdefault(r["distractor"], {"held": 0, "wrong": 0})
        if g is None:
            continue
        d["held"] += 1
        forms = r["like_names"] if r.get("like_names") else questions.forms_of(truth, ix, r["like"])
        like = {b.by_node.get(namebook.node(f)) for f in forms} - {None}
        if g in like:
            d["wrong"] += 1
    return {"groups": len(b), "forms_held": len(held), "joins_by_variant_kind": joins,
            "wrong_joins": {"pairs": wrong, "of": total},
            "distractor_wrong_joins": dict(sorted(dis.items()))}


# ── one condition, end to end ──────────────────────────────────────────────────────────────

def run_condition(truth: Dict, qs: List[Dict], room: str, tmp: str, cond: str) -> Dict[str, Any]:
    env = {"CANONGRAPH_HOME": os.path.join(tmp, f"home-{cond}"), "CG_BACKEND": "embedded",
           "CG_DATA_DIR": os.path.join(tmp, f"data-{cond}"),
           "CG_TOPOLOGY": "topologies/universal.yaml", "CG_INGEST_ROOTS": tmp,
           "CG_EXTRACTION_MODE": "inline", "CG_SPOTTER": None, "CG_READ_ONLY": None,
           "CG_TOKENS": None, "CG_AUTH_TOKEN": None}
    env.update(CONDITIONS[cond])
    cwd = os.getcwd()
    saved = {k: os.environ.get(k) for k in _ENV_KEYS}
    with _env(env):
        os.chdir(REPO)
        import canongraph.server as S
        S._reset_backend()
        try:
            t0 = time.time()
            failed = 0
            for d in truth["docs"]:
                out = S.ingest_file(os.path.join(room, d["file"]))
                failed += 0 if out.get("extracted") else 1
            ingest_s = time.time() - t0
            from canongraph import namebook as _nb       # e2 round 5: imports only ask the
            _nb.settle(S._store(), 900)                   # builder; measure once it has landed
            E = Engine(S, truth)
            res = {"documents_imported": len(truth["docs"]) - failed,
                   "link_completeness": link_completeness(E),
                   "search": search_measures(S, qs),
                   "counting": counting_measures(S, E, qs),
                   "name_book": name_book_measures(S, truth)}
            res["_secs"] = {"ingest": round(ingest_s, 1), "total": round(time.time() - t0, 1)}
            return res
        finally:
            S._reset_backend()
            os.chdir(cwd)
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


def run(size: int = gen.DEFAULT_SIZE, seed: int = gen.DEFAULT_SEED,
        variant_rate: float = gen.DEFAULT_VARIANT_RATE,
        conditions: Optional[List[str]] = None, distractors: bool = False
        ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """(scorecard, run info). The scorecard holds numbers only and is deterministic; run info holds
    timings and memory and is not."""
    tmp = tempfile.mkdtemp(prefix="cg-connect-eval-")
    t0 = time.time()
    try:
        room = os.path.join(tmp, "room")
        truth = gen.build(room, size, seed, variant_rate, distractors=distractors)
        scale = max(1, size // gen.DEFAULT_SIZE // 4)
        qs = questions.build_questions(truth, scale)
        for q in qs:
            q["variant_kinds"] = _variant_kinds(truth, q)
        card: Dict[str, Any] = {
            "size": size, "seed": seed, "variant_rate": variant_rate,
            "distractors": {"on": bool(distractors),
                            "by_kind": _count_by(r["distractor"] for r in truth.get("rivals") or [])},
            "documents": len(truth["docs"]),
            "documents_by_kind": _count_by(d["kind"] for d in truth["docs"]),
            "entities": {k: len(truth[k]) for k in ("vendors", "contracts", "systems", "people",
                                                    "sites")},
            "mentions": {"total": len(truth["mentions"]),
                         "variant": sum(1 for m in truth["mentions"] if m["kind"]),
                         "variant_by_kind": _count_by(m["kind"] for m in truth["mentions"]
                                                      if m["kind"])},
            "questions": {"total": len(qs),
                          "by_shape": _count_by(q["shape"] for q in qs),
                          "by_template": _count_by(q["template"] for q in qs),
                          "touching_variant_by_shape": _count_by(
                              q["shape"] for q in qs if q["touches_variant"])},
            "conditions": {}}
        info: Dict[str, Any] = {"secs": {}}
        for cond in (conditions or list(CONDITIONS)):
            res = run_condition(truth, qs, room, tmp, cond)
            info["secs"][cond] = res.pop("_secs")
            card["conditions"][cond] = res
        info["total_secs"] = round(time.time() - t0, 1)
        ru = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss if resource else 0
        info["peak_rss_mb"] = round(ru / (1024 * 1024 if sys.platform == "darwin" else 1024), 0)
        return card, info
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def render(card: Dict[str, Any]) -> str:
    """The scorecard as text for people (a few lines per table; the JSON has everything)."""
    L = [f"CONNECT EVAL  size {card['size']}  seed {card['seed']}  variant rate "
         f"{card['variant_rate']}  documents {card['documents']}",
         f"questions {card['questions']['by_shape']}  touching a variant "
         f"{card['questions']['touching_variant_by_shape']}",
         f"mentions {card['mentions']['variant']} variant of {card['mentions']['total']}"]
    for cond, res in card["conditions"].items():
        L.append(f"\n=== {cond}  (documents imported {res['documents_imported']}; engine entities "
                 f"{res['link_completeness']['entities_in_engine']})")
        L.append("-- (a) link completeness: links reachable / links (all | variant | no variant)")
        for t in LINK_TYPES:
            blk = res["link_completeness"][t]
            for k in ("edge", "linked_mention", "table_row", "engine_any", "raw_chunk",
                      "raw_same_document"):
                L.append(f"  {t:<14}{k:<18}" + "  ".join(
                    f"{s}: {blk[s][k]}/{blk[s]['n']}" for s in ("all", "variant", "no_variant")))
        for name in ("one_call", "two_call"):
            L.append(f"-- (b/c) search {name.replace('_', ' ')}: doc recall@5 @10 | item cov@5 @10 "
                     f"(mean over n questions)")
            for setting, shapes in res["search"][name].items():
                for shape, sp in shapes.items():
                    if shape == "by_variant_kind":
                        continue
                    for s in ("all", "variant", "no_variant"):
                        b = sp[s]
                        L.append(f"  {setting:<12}{shape:<9}{s:<11}n={b['n_questions']:<3} "
                                 f"{b['doc_recall@5']} {b['doc_recall@10']} | "
                                 f"{b['item_cov@5']} {b['item_cov@10']}")
        L.append("-- (d) counting: exact / answered / n | mean recall | mean precision (n)")
        for route, sp in res["counting"]["by_route"].items():
            for s in ("all", "variant", "no_variant"):
                b = sp[s]
                L.append(f"  {route:<17}{s:<11}{b['exact_match']}/{b['answered']}/"
                         f"{b['n_questions']}  recall {b['mean_recall']}  precision "
                         f"{b['mean_precision']} ({b['precision_n']})")
        nb = res.get("name_book")
        if nb:
            L.append(f"-- (e) name book: {nb['groups']} groups, {nb['forms_held']} known forms; "
                     f"wrong joins {nb['wrong_joins']['pairs']}/{nb['wrong_joins']['of']} pairs")
            for k, j in nb["joins_by_variant_kind"].items():
                L.append(f"  {k:<14}same {j['same']}/{j['pairs']}  candidate {j['candidate']}/{j['pairs']}")
            for k, d in nb["distractor_wrong_joins"].items():
                L.append(f"  distractor {k:<20}wrong {d['wrong']}/{d['held']}")
    return "\n".join(L)


if __name__ == "__main__":
    size = int(os.getenv("CG_CONNECT_SIZE") or gen.DEFAULT_SIZE)
    card, info = run(size)
    print(render(card))
    print(info)
