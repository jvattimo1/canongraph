"""Graph quality: is the graph CONNECTED and MEANINGFUL, not just populated? (CanonGraph 2.4)

    python scripts/eval/graph_quality.py report  <memory dir | log.sqlite> [--json out.json]
    python scripts/eval/graph_quality.py ingest  <folder> [--home DIR] [--template universal]
                                                 [--llm URL [--llm-key K] [--llm-model M]]
                                                 [--json out.json]
    python scripts/eval/graph_quality.py labelled [--json out.json]
    python scripts/eval/graph_quality.py health  <memory dir> [--json out.json]
                                                 (cg34: the app's full health report — queues,
                                                 conflicts, the agent's audited accuracy)

WHAT IT REPORTS (counts only — never names, text or filenames, so a report about a private memory
can be pasted anywhere):

  nodes / edges           live (non-demoted) entities and relationships; demoted ones separately
  isolated                share of live nodes with no live edge — overall and per type
  edges_per_node          live edges / live nodes
  property_fill           share of live nodes with >= 2 non-empty properties (name counts as one)
  proposals               pending findings by kind (what a person is asked to look at)
  trust                   accepted facts by trust state (confirmed / agent / auto / tentative)

  `labelled` builds throwaway memories from the repo's labelled corpora and adds:
  junk_rate               share of LABELLED live nodes whose finding is labelled wrong
                          (tests/eval/autonomy_labels.json, the e2e corpus)
  entity_precision        right / (right + wrong) over labelled live nodes
  relation P/R            live edges of the four gold relation types vs the blind-written gold
                          (tests/eval/pairs_heldout_gold.json, tests/eval/coref_corpus_gold.json):
                          precision over live edges of those types, recall over the gold rows

`ingest` copies nothing out of <folder>: it ingests each file into a FRESH memory under a
throwaway CANONGRAPH_HOME (default: a new temp dir), exactly like the desktop app does (background
extraction, the zero-config `universal` template, the end-of-batch auto-schema pass), waits for the
extraction lanes to drain, and reports. It never opens ~/.canongraph.
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)

E2E_CORPUS = os.path.join(REPO, "desktop", "app", "e2e", "corpus")
LABELS_DIR = os.path.join(REPO, "tests", "eval")
GOLD_CORPORA = {
    "heldout": (os.path.join(LABELS_DIR, "pairs_heldout_corpus"),
                os.path.join(LABELS_DIR, "pairs_heldout_gold.json")),
    "anaphora": (os.path.join(LABELS_DIR, "coref_corpus"),
                 os.path.join(LABELS_DIR, "coref_corpus_gold.json")),
}
SYMMETRIC = {"competes_with", "competitor_of", "partner_of"}


# ── the report over one memory's projection ──────────────────────────────────────────────────

def _open_ro(path: str) -> sqlite3.Connection:
    if os.path.isdir(path):
        path = os.path.join(path, "log.sqlite")
    if not os.path.exists(path):
        raise SystemExit(f"no log.sqlite at {path}")
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


# cg34: the structural report lives in the package (canongraph/health.py) so the app and the
# curator read the same numbers; re-exported here unchanged.
from canongraph.health import _filled, _props, report_conn, shape  # noqa: E402,F401


def trust_counts(S) -> Dict[str, int]:
    """Accepted facts by trust state, from the live server module (ingest / labelled modes)."""
    from canongraph.autonomy import logfold, trust
    fold = logfold.cached(S._store())
    c = collections.Counter()
    for pid, res in fold.resolutions.items():
        if res.get("status") == "accepted":
            c[trust.resolution_trust(fold, pid) or "?"] += 1
    return dict(c)


def origin_counts(S) -> Dict[str, Dict[str, int]]:
    """Accepted / pending findings by extractor (gliner2, table, model, agent)."""
    from canongraph.autonomy import logfold
    from canongraph.autonomy.features import extractor_of
    fold = logfold.cached(S._store())
    out: Dict[str, Dict[str, int]] = {}
    for pid, p in fold.proposals.items():
        st = (fold.resolutions.get(pid) or {}).get("status") or "pending"
        row = out.setdefault(extractor_of(p), {})
        row[st] = row.get(st, 0) + 1
    return out


# ── building a throwaway memory the way the app does ─────────────────────────────────────────

def build(folder: str, *, home: Optional[str] = None, template: str = "universal",
          name: str = "gq", llm: Optional[tuple] = None, timeout: float = 7200.0,
          files: Optional[List[str]] = None, mode: str = "background", env=None):
    home = home or tempfile.mkdtemp(prefix="cg-gq-")
    if os.path.realpath(home).startswith(os.path.realpath(os.path.expanduser("~/.canongraph"))):
        raise SystemExit("refusing to build a measurement memory inside ~/.canongraph")
    stage = tempfile.mkdtemp(prefix="cg-gq-docs-")
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_AUTO_ACCEPT_MIN", "CG_AUTONOMY_POOL"):
        os.environ.pop(v, None)
    os.environ.update({"CANONGRAPH_HOME": home, "CG_SPOTTER": "on",
                       "CG_INGEST_ROOTS": os.path.realpath(stage),
                       "CG_DEFAULT_TEMPLATE": template,
                       "CG_CONDUCTOR": "on" if llm else "off",
                       "CG_EXTRACTION_MODE": mode, **(env or {})})
    from canongraph import llm as _llm, profile as P
    import canongraph.server as S
    if llm:
        _llm.set_endpoint(*llm)
    else:
        _llm.clear_endpoint()
    src = os.path.join(REPO, "topologies", f"{template}.yaml")
    P.create_profile(name, topology_src=src if os.path.exists(src) else None)
    P.set_active_profile(name)
    S._reset_backend()
    t0 = time.monotonic()
    paths = files if files is not None else sorted(
        p for p in glob.glob(os.path.join(folder, "*")) if os.path.isfile(p))
    failed = 0
    not_added: Dict[str, int] = {}        # reason_code -> count: why a file produced no document
    for p in paths:
        dst = os.path.join(os.path.realpath(stage), os.path.basename(p))
        shutil.copy(p, dst)
        try:
            res = S.ingest_file(dst)
            if isinstance(res, dict) and res.get("reason_code") and not res.get("extracted"):
                not_added[res["reason_code"]] = not_added.get(res["reason_code"], 0) + 1
        except Exception as exc:  # noqa: BLE001 - counted, never named
            failed += 1
            print(f"ingest failed ({type(exc).__name__})", file=sys.stderr)
    S.wait_for_extraction(timeout)
    return S, home, {"files": len(paths), "ingest_failed": failed, "not_added": not_added,
                     "seconds": round(time.monotonic() - t0, 1)}


def _live_report(S) -> Dict[str, Any]:
    s = S._store()
    with s._lock:
        conn = s._conn
        rep = report_conn(conn)
    rep["trust"] = trust_counts(S)
    rep["findings_by_extractor"] = origin_counts(S)
    return rep


# ── labelled corpora ─────────────────────────────────────────────────────────────────────────

def _label_rows(S, labels) -> Dict[str, Any]:
    from canongraph.autonomy import logfold
    fold = logfold.cached(S._store())
    s = S._store()
    live = {}
    for r in s.query("SELECT entity_id, entity_type, natural_key, demoted FROM entity"):
        live[(r["entity_type"], str(r["natural_key"]).casefold())] = not r["demoted"]
    right = wrong = unl = 0
    seen = set()
    node_labels: Dict[tuple, set] = {}
    for k, v in labels.items():
        kind, et, name = k.split("|")[:3]
        if kind == "entity":
            node_labels.setdefault((et, name.casefold()), set()).add(v["label"])
    for pid, p in fold.proposals.items():
        ch = p.get("change") or {}
        if ch.get("kind") != "entity":
            continue
        if (fold.resolutions.get(pid) or {}).get("status") != "accepted":
            continue
        key = (ch.get("entity_type"), str(ch.get("entity_key") or "").casefold())
        if key in seen or not live.get(key, True):
            continue                  # counted once; a demoted node is not a live node
        seen.add(key)
        # A NODE is junk when every labelled finding naming it (any properties, any document) is
        # wrong: whether a property value is right is a different question from whether the
        # thing exists as that type.
        labs = node_labels.get(key)
        if not labs:
            unl += 1
        elif "right" in labs:
            right += 1
        else:
            wrong += 1
    n = right + wrong
    return {"labelled_live_nodes": n, "right": right, "wrong": wrong, "unlabelled": unl,
            "entity_precision": round(right / n, 3) if n else None,
            "junk_rate": round(wrong / n, 3) if n else None}


def _gold_pr(S, gold_path) -> Dict[str, Any]:
    gold = json.load(open(gold_path, encoding="utf-8"))
    rels = {x["rel"] for x in gold}

    def canon(rel, a, b):
        a, b = " ".join(a.split()).casefold(), " ".join(b.split()).casefold()
        if rel in SYMMETRIC:
            a, b = sorted((a, b))
        return (rel, a, b)
    g = {canon(x["rel"], x["from"], x["to"]) for x in gold}
    s = S._store()
    names = {}
    for r in s.query("SELECT entity_id, properties, natural_key, demoted FROM entity"):
        names[r["entity_id"]] = (_props(r["properties"]).get("name") or r["natural_key"],
                                 bool(r["demoted"]))
    got = set()
    for r in s.query("SELECT rel_key, from_entity_id, to_entity_id, demoted FROM relationship"):
        if r["demoted"] or r["rel_key"] not in rels:
            continue
        a, b = names.get(r["from_entity_id"]), names.get(r["to_entity_id"])
        if not a or not b or a[1] or b[1]:
            continue
        got.add(canon(r["rel_key"], a[0], b[0]))
    tp = len(got & g)
    return {"gold": len(g), "edges": len(got), "right": tp, "wrong": len(got - g),
            # the labelled corpora are fictional — listing their wrong edges is safe
            "wrong_list": sorted(" ".join(x) for x in got - g),
            "precision": round(tp / len(got), 3) if got else None,
            "recall": round(tp / len(g), 3) if g else None}


def labelled(llm=None) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    labels = json.load(open(os.path.join(LABELS_DIR, "autonomy_labels.json")))["labels"]
    S, _h, meta = build(E2E_CORPUS, template="tech-diligence", name="e2e", llm=llm,
                        mode="background")
    rep = _live_report(S)
    rep.update(_label_rows(S, labels))
    rep["build"] = meta
    out["e2e"] = rep
    for name, (corpus, gold) in GOLD_CORPORA.items():
        S, _h, meta = build(corpus, template="tech-diligence", name=name, llm=llm,
                            mode="background")
        rep = _live_report(S)
        rep["relations_vs_gold"] = _gold_pr(S, gold)
        rep["build"] = meta
        out[name] = rep
    return out


# ── the synthetic "wow" corpus (CG 2.5): identity, types, subject hub, edges, properties ─────

WOW_CORPUS = os.path.join(LABELS_DIR, "wow_corpus")
WOW_GOLD = os.path.join(LABELS_DIR, "wow_corpus_gold.json")


def _fold(s: Any) -> str:
    return " ".join(str(s or "").split()).casefold()


def wow_score_rows(ents: List[Dict[str, Any]], rels: List[Dict[str, Any]],
                   gold: Dict[str, Any]) -> Dict[str, Any]:
    """Score a graph against the hand-written wow gold. PURE: `ents` = [{entity_id, entity_type,
    name, properties, demoted}], `rels` = [{rel_key, from_entity_id, to_entity_id, demoted}].

      entity_recall      gold things that have at least one live node (under any alias)
      duplicate_nodes    live nodes BEYOND the first for one gold thing (the triplets a person sees)
      type_accuracy      live nodes of gold things whose type is an acceptable one
      junk_nodes         live nodes named like a `not_nodes` entry (role nouns, labels, cells)
      relation P/R       live edges between two gold things vs the gold relations (an edge whose
                         ends are both gold things and matches no gold row is WRONG); edges with a
                         non-gold end are counted as `unjudged`, not scored
      property_recall    gold property values found on a node of their thing (key contains the
                         gold key, value contains the gold value — case-insensitive)
      subject            the subject's live node count, its degree (all its nodes) and its degree
                         rank among all live nodes (1 = the hub), and the share of live nodes within
                         two hops of it
    """
    live = {e["entity_id"]: e for e in ents if not e.get("demoted")}
    by_name: Dict[str, List[str]] = {}
    for eid, e in live.items():
        by_name.setdefault(_fold(e.get("name")), []).append(eid)
    gold_ids: Dict[str, List[str]] = {}
    found = dups = typed_ok = typed_n = 0
    mistyped: Dict[str, int] = collections.Counter()
    for g in gold["entities"]:
        names = {_fold(g["name"])} | {_fold(a) for a in g.get("aliases") or []}
        ids = sorted({i for n in names for i in by_name.get(n, [])})
        gold_ids[g["name"]] = ids
        if ids:
            found += 1
            dups += len(ids) - 1
        for i in ids:
            typed_n += 1
            if live[i]["entity_type"] in g["types"]:
                typed_ok += 1
            else:
                mistyped[f"{g['types'][0]}->{live[i]['entity_type']}"] += 1
    junk = sum(len(by_name.get(_fold(n), [])) for n in gold.get("not_nodes") or [])
    # relations
    live_edges = [(r["rel_key"], r["from_entity_id"], r["to_entity_id"]) for r in rels
                  if not r.get("demoted") and r["from_entity_id"] in live
                  and r["to_entity_id"] in live]
    owner: Dict[str, str] = {i: n for n, ids in gold_ids.items() for i in ids}
    gold_rows = []
    for g in gold["relations"]:
        gold_rows.append((set(g["rels"]), g["from"], g["to"], bool(g.get("symmetric"))))

    def matches(edge, row):
        rk, a, b = edge
        rels_, f, t, sym = row
        if rk not in rels_:
            return False
        fa, tb = owner.get(a), owner.get(b)
        return (fa == f and tb == t) or (sym and fa == t and tb == f)
    hit_rows = set()
    right = wrong = unjudged = 0
    wrong_by_rel: Dict[str, int] = collections.Counter()
    wrong_list: List[str] = []
    for e in live_edges:
        if e[1] not in owner or e[2] not in owner:
            unjudged += 1
            continue
        ok = False
        for k, row in enumerate(gold_rows):
            if matches(e, row):
                hit_rows.add(k)
                ok = True
        if ok:
            right += 1
        else:
            wrong += 1
            wrong_by_rel[e[0]] += 1
            wrong_list.append(f"{owner[e[1]]} -{e[0]}-> {owner[e[2]]}")
    # properties
    p_hit = 0
    for gp in gold.get("properties") or []:
        want_k, want_v = _fold(gp["prop"]).replace(" ", "_"), _fold(gp["value"])
        ok = False
        for i in gold_ids.get(gp["entity"], []):
            for k, v in (live[i].get("properties") or {}).items():
                if want_k in _fold(k).replace(" ", "_") and want_v in _fold(v):
                    ok = True
        p_hit += int(ok)
    # the subject as the hub
    deg: Dict[str, int] = collections.Counter()
    adj: Dict[str, set] = {}
    for _rk, a, b in live_edges:
        deg[a] += 1
        deg[b] += 1
        adj.setdefault(a, set()).add(b)
        adj.setdefault(b, set()).add(a)
    subj_ids = gold_ids.get(gold.get("subject") or "", [])
    subj_deg = sum(deg.get(i, 0) for i in subj_ids)
    ranked = sorted(deg.values(), reverse=True)
    rank = (1 + sum(1 for d in ranked if d > subj_deg)) if subj_deg else None
    near = set(subj_ids)
    frontier = set(subj_ids)
    for _ in range(2):
        nxt = set()
        for x in frontier:
            nxt |= adj.get(x, set())
        frontier = nxt - near
        near |= nxt
    n_gold = len(gold["entities"])
    n_gold_rel = len(gold_rows)
    n_prop = len(gold.get("properties") or [])
    iso = sum(1 for i in live if not deg.get(i))
    return {
        "live_nodes": len(live), "live_edges": len(live_edges),
        "isolated_share": round(iso / len(live), 3) if live else None,
        "entity_recall": round(found / n_gold, 3), "entities_found": found,
        "duplicate_nodes": dups,
        "duplicate_rate": round(dups / (found + dups), 3) if found else None,
        "type_accuracy": round(typed_ok / typed_n, 3) if typed_n else None,
        "mistyped": dict(mistyped), "junk_nodes": junk,
        "relations": {"gold": n_gold_rel, "found": len(hit_rows), "right_edges": right,
                      "wrong_edges": wrong, "unjudged_edges": unjudged,
                      "precision": round(right / (right + wrong), 3) if right + wrong else None,
                      "recall": round(len(hit_rows) / n_gold_rel, 3),
                      "wrong_by_rel": dict(wrong_by_rel),
                      # names are the synthetic corpus's own (fictional) — never run on real data
                      "wrong_list": sorted(wrong_list)},
        "property_recall": round(p_hit / n_prop, 3) if n_prop else None,
        "subject": {"nodes": len(subj_ids), "degree": subj_deg, "degree_rank": rank,
                    "within_2_hops": round(len(near) / len(live), 3) if live else None},
    }


def wow_score(S, gold_path: str = WOW_GOLD) -> Dict[str, Any]:
    gold = json.load(open(gold_path, encoding="utf-8"))
    s = S._store()
    ents = []
    for r in s.query("SELECT entity_id, entity_type, natural_key, properties, demoted "
                     "FROM entity"):
        p = _props(r["properties"])
        ents.append({"entity_id": r["entity_id"], "entity_type": r["entity_type"],
                     "name": p.get("name") or r["natural_key"], "properties": p,
                     "demoted": bool(r["demoted"])})
    rels = [dict(r) for r in s.query("SELECT rel_key, from_entity_id, to_entity_id, demoted "
                                     "FROM relationship")]
    return wow_score_rows(ents, rels, gold)


def wow_weak(S, gold: Dict[str, Any]) -> Dict[str, Any]:
    """CG 2.6: the weak "appears in the subject's documents" links, counted APART from edges —
    never right, never wrong. `to_weak_ok`: a node the gold says may hang on the subject that way;
    `gold_has_relation`: a node the gold relates to the subject for real (a missed relation the
    weak link stands in for); `other`: anything else (a gold thing or not)."""
    from canongraph import subject_links as SL
    weak = SL.weak_links(S._store())
    ok = {_fold(n) for n in gold.get("weak_ok") or []}
    subj = _fold(gold.get("subject"))
    real = set()
    for r in gold["relations"]:
        if _fold(r["to"]) == subj:
            real.add(_fold(r["from"]))
        if _fold(r["from"]) == subj:
            real.add(_fold(r["to"]))
    c = collections.Counter()
    for w in weak:
        n = _fold(w["entity_key"])
        c["to_weak_ok" if n in ok else "gold_has_relation" if n in real else "other"] += 1
    return {"weak_links": len(weak), **{k: c.get(k, 0) for k in
                                         ("to_weak_ok", "gold_has_relation", "other")}}


def wow(llm=None) -> Dict[str, Any]:
    from canongraph import subject_links as SL
    S, _h, meta = build(WOW_CORPUS, template="universal", name="wow", llm=llm,
                        mode="background")
    rep = _live_report(S)
    rep["wow"] = wow_score(S)
    rep["build"] = meta
    # CG 2.6: a person confirms the subject (gold `confirm`), the subject passes re-run, and the
    # graph is scored again — weak links counted apart, never as edges
    gold = json.load(open(WOW_GOLD, encoding="utf-8"))
    if gold.get("confirm"):
        SL.confirm(S, gold["confirm"]["subject"], gold["confirm"]["forms"], "eval")
        refresh = S._subject_refresh()
        rep["wow_confirmed"] = wow_score(S)
        rep["wow_confirmed"]["weak"] = wow_weak(S, gold)
        rep["wow_confirmed"]["anchored_documents"] = refresh["subject"].get("anchored_documents")
        rep["wow_confirmed"]["file_name_anchored"] = refresh["subject"].get("file_name_anchored",
                                                                          0)
    return rep


# ── confirming the memory's subject on an ingested memory (CG 2.6) ────────────────────────────

def _bind_home(home: str, profile: str = "gq"):
    if os.path.realpath(home).startswith(os.path.realpath(os.path.expanduser("~/.canongraph"))):
        raise SystemExit("refusing to measure a memory inside ~/.canongraph")
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_AUTO_ACCEPT_MIN", "CG_AUTONOMY_POOL"):
        os.environ.pop(v, None)
    os.environ.update({"CANONGRAPH_HOME": home, "CG_SPOTTER": "on", "CG_CONDUCTOR": "off",
                       "CG_EXTRACTION_MODE": "inline"})
    from canongraph import llm as _llm, profile as P
    import canongraph.server as S
    _llm.clear_endpoint()
    P.set_active_profile(profile)
    S._reset_backend()
    return S


def _edge_set(S) -> set:
    s = S._store()
    names = {}
    for r in s.query("SELECT entity_id, entity_type, properties, natural_key, demoted FROM entity"):
        names[r["entity_id"]] = (r["entity_type"], _props(r["properties"]).get("name")
                                 or r["natural_key"], bool(r["demoted"]))
    out = set()
    for r in s.query("SELECT rel_key, from_entity_id, to_entity_id, demoted FROM relationship"):
        a, b = names.get(r["from_entity_id"]), names.get(r["to_entity_id"])
        if r["demoted"] or not a or not b or a[2] or b[2]:
            continue
        out.add((r["rel_key"], a[0], a[1], b[0], b[1]))
    return out


def _subject_counts(S, sid: Optional[str]) -> Dict[str, Any]:
    from canongraph import subject_links as SL
    s = S._store()
    deg = 0
    if sid:
        for r in s.query("SELECT from_entity_id, to_entity_id, demoted FROM relationship"):
            if not r["demoted"] and sid in (r["from_entity_id"], r["to_entity_id"]):
                deg += 1
    return {"subject_degree": deg, "weak_links": len(SL.weak_links(s))}


def confirm_subject(home: str, subject: str, forms: List[str], profile: str = "gq",
                    sample_out: Optional[str] = None, sample_n: int = 30) -> Dict[str, Any]:
    """Counts before and after a person confirms the subject (`subject_links.confirm`) on an
    already-ingested memory. Weak links are counted APART — never as edges. `sample_out` (a path
    outside the repo) receives a random sample of the NEW real edges, with names, for hand-checking;
    the report itself stays counts only."""
    import random
    from canongraph import subject_links as SL, subject_rest as SR
    S = _bind_home(home, profile)
    rep0 = S._subject_refresh()
    st = SR.status(S)
    cands = st.get("candidates") or []
    before = _live_report(S)
    sid0 = (st.get("subject") or {}).get("entity_id")
    b_edges = _edge_set(S)
    b_sub = _subject_counts(S, sid0)
    out = SL.confirm(S, subject, forms, "eval")
    rep1 = S._subject_refresh()
    after = _live_report(S)
    sid1 = out.get("entity_id")
    a_edges = _edge_set(S)
    a_sub = _subject_counts(S, sid1)
    new = sorted(a_edges - b_edges)
    if sample_out:
        rnd = random.Random(26)
        pick = rnd.sample(new, min(sample_n, len(new)))
        with open(sample_out, "w") as fh:
            json.dump([list(e) for e in pick], fh, indent=1)

    def iso(rep):
        return {t: v["isolated"] for t, v in rep["by_type"].items()}
    return {
        "candidates": {"offered": len(cands), "suggested": sum(1 for c in cands if c["suggested"]),
                       "by_kind": dict(collections.Counter(c["kind"] for c in cands))},
        "confirm": {"forms": len(forms), "merged": len(out["merged"]),
                    "aliased": len(out["aliased"]), "skipped": len(out["skipped"])},
        "before": {"anchored_documents": rep0["subject"].get("anchored_documents"),
                   "documents": rep0["subject"].get("documents"),
                   "nodes": before["nodes"], "edges": before["edges"],
                   "isolated_share": before["isolated_share"], "isolated_by_type": iso(before),
                   **b_sub},
        "after": {"anchored_documents": rep1["subject"].get("anchored_documents"),
                  "file_name_anchored": rep1["subject"].get("file_name_anchored", 0),
                  "documents": rep1["subject"].get("documents"),
                  "nodes": after["nodes"], "edges": after["edges"],
                  "isolated_share": after["isolated_share"], "isolated_by_type": iso(after),
                  **a_sub},
        "links_pass": {k: v for k, v in (rep1.get("links") or {}).items()},
        "new_real_edges": len(new),
        "new_edges_by_rel": dict(collections.Counter(e[0] for e in new)),
    }


def health_of_dir(path: str) -> Dict[str, Any]:
    """`canongraph.health.report` over a memory directory `<home>/<name>` (a copy — never under
    ~/.canongraph): binds a throwaway engine to it, read-only use."""
    path = os.path.abspath(path.rstrip("/"))
    home, name = os.path.dirname(path), os.path.basename(path)
    S = _bind_home(home, name)
    from canongraph import health
    return health.report(S)


def _brief(rep: Dict[str, Any]) -> str:
    keys = ("nodes", "edges", "isolated_share", "edges_per_node", "property_fill",
            "demoted_nodes", "junk_rate", "entity_precision")
    return json.dumps({k: rep.get(k) for k in keys if k in rep})


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("report")
    r.add_argument("path")
    h = sub.add_parser("health", help="the app's health report over a memory dir (counts only)")
    h.add_argument("path")
    i = sub.add_parser("ingest")
    i.add_argument("folder")
    i.add_argument("--home")
    i.add_argument("--template", default="universal")
    lab = sub.add_parser("labelled")
    w = sub.add_parser("wow")
    c = sub.add_parser("confirm", help="confirm the subject on an ingested memory; counts only")
    c.add_argument("home")
    c.add_argument("--subject", required=True)
    c.add_argument("--form", action="append", default=[])
    c.add_argument("--profile", default="gq")
    c.add_argument("--sample-out", help="write a sample of new real edges (names) here — "
                                        "outside the repo")
    for p in (r, h, i, lab, w, c):
        p.add_argument("--json")
    for p in (i, lab, w):
        p.add_argument("--llm")
        p.add_argument("--llm-key", default=os.getenv("LLAMA_API_KEY", ""))
        p.add_argument("--llm-model", default="qwen3.5-4b-q4km")
    a = ap.parse_args(argv)
    llm = (a.llm, a.llm_key, a.llm_model) if getattr(a, "llm", None) else None
    if a.cmd == "report":
        with _open_ro(a.path) as conn:
            rep = report_conn(conn)
    elif a.cmd == "health":
        rep = health_of_dir(a.path)
    elif a.cmd == "ingest":
        S, home, meta = build(a.folder, home=a.home, template=a.template, llm=llm)
        rep = _live_report(S)
        rep["build"] = meta
        rep["home"] = home
    elif a.cmd == "wow":
        rep = wow(llm)
    elif a.cmd == "confirm":
        rep = confirm_subject(a.home, a.subject, a.form, a.profile, a.sample_out)
    else:
        rep = labelled(llm)
    if a.cmd == "wow":
        print(json.dumps(rep["wow"]))
        if rep.get("wow_confirmed"):
            print(json.dumps(rep["wow_confirmed"]))
    elif a.cmd == "confirm":
        print(json.dumps({k: rep[k] for k in ("before", "after", "new_real_edges")}))
    elif a.cmd == "labelled":
        for k, v in rep.items():
            print(k, _brief(v), json.dumps(v.get("relations_vs_gold") or {}))
    else:
        print(_brief(rep))
    print(json.dumps(rep, indent=1, default=str))
    if a.json:
        with open(a.json, "w") as fh:
            json.dump(rep, fh, indent=1, default=str)


if __name__ == "__main__":
    main()
