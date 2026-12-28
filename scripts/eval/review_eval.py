"""The agent reviewer (cg32) against gold: does a reviewer following skills/review/ decide right?

    python scripts/eval/review_eval.py dump   --out DIR      # build the labelled memories, write
                                                            # the review items + the gold (apart)
    python scripts/eval/review_eval.py standin --dir DIR    # the deterministic stand-in reviewer
    python scripts/eval/review_eval.py score  --dir DIR --decisions FILE   # score any reviewer
    python scripts/eval/review_eval.py apply  --dir DIR --decisions FILE   # replay the decisions
                                                            # through review_decide (end to end)

THE CORPORA (all fictional, in the repo):
  e2e        desktop/app/e2e/corpus with the bundled GLiNER2, autonomy OFF so every finding waits
             for review; gold = tests/eval/autonomy_labels.json (right → accept, wrong → reject).
  heldout    tests/eval/pairs_heldout_corpus, autonomy off; gold = pairs_heldout_gold.json for
             the gold relation types (in gold → accept, else reject); other findings unlabelled.
  conflicts  dev / heldout / blind2 / aspects (scripts/conflicts_eval.py builds them); every open
             finding of the four review categories, gold = the matched pair's verdict (a finding
             matching no gold pair is spurious: not a conflict).

`items.json` holds exactly what `review_batch` serves (claim, passages, table cells, what the
memory holds, may_apply) — no gold. `gold.json` is written apart, so a reviewer (a person, a model
following the skill) reads only the items.

SCORING. Findings: a decision is right when accept/reject equals gold; `unsure` is an abstention
(coverage reported). Conflicts: on a gold CONFLICT the right call is to keep it (unsure, pick,
source_outdated) and the wrong one to dismiss it (not_a_conflict, both_valid, history); on a gold
different_scope → both_valid / not_a_conflict; change_over_time → history / source_outdated (or
not_a_conflict); rounding / same_value / spurious → not_a_conflict / both_valid.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import shutil
import sys
import tempfile
from typing import Any, Dict, List, Optional

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "scripts"))

E2E = os.path.join(REPO, "desktop", "app", "e2e", "corpus")
HELDOUT = os.path.join(REPO, "tests", "eval", "pairs_heldout_corpus")
HELDOUT_GOLD = os.path.join(REPO, "tests", "eval", "pairs_heldout_gold.json")
LABELS = os.path.join(REPO, "tests", "eval", "autonomy_labels.json")
SYMMETRIC = {"competes_with", "competitor_of", "partner_of"}


def _build(folder: str, name: str):
    home = tempfile.mkdtemp(prefix="cg-reval-")
    ddir = os.path.realpath(tempfile.mkdtemp(prefix="cg-reval-docs-"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_AUTO_ACCEPT_MIN", "CG_AUTONOMY_TENTATIVE", "CG_AUTONOMY_POOL"):
        os.environ.pop(v, None)
    os.environ.update({"CANONGRAPH_HOME": home, "CG_SPOTTER": "on", "CG_INGEST_ROOTS": ddir,
                       "CG_CONDUCTOR": "off", "CG_EXTRACTION_MODE": "inline",
                       # every finding waits for review: what is measured is the reviewer
                       "CG_AUTONOMY": "off", "CG_SET_ASIDE": "off", "CG_AUTO_KNOWN": "off"})
    from canongraph import llm, profile as P
    import canongraph.server as S
    llm.clear_endpoint()
    P.create_profile(name, topology_src=os.path.join(REPO, "topologies", "tech-diligence.yaml"))
    P.set_active_profile(name)
    S._reset_backend()
    for f in sorted(glob.glob(os.path.join(folder, "*"))):
        if os.path.isfile(f) and not f.endswith("gold.json"):
            dst = os.path.join(ddir, os.path.basename(f))
            shutil.copy(f, dst)
            S.ingest_file(dst)
    S.wait_for_extraction(1200)
    return S


def _all_items(S) -> List[Dict[str, Any]]:
    from canongraph.autonomy import agent_review as AR
    from canongraph.autonomy.features import Context
    from canongraph.autonomy.needs import Needs
    ctx = Context(S)
    nd = Needs(S, ctx=ctx)
    out = []
    for r in sorted(S._store().proposals(status="pending", limit=10 ** 6),
                    key=lambda r: r["proposal_id"]):
        if (r.get("change") or {}).get("kind") not in ("entity", "relationship"):
            continue
        try:
            need = nd.of(r)
        except Exception:  # noqa: BLE001
            need = None
        out.append(AR._proposal_item(S, ctx, r, need))
    return out


def _canon(rel, a, b):
    a, b = " ".join(str(a).split()).casefold(), " ".join(str(b).split()).casefold()
    if rel in SYMMETRIC:
        a, b = sorted((a, b))
    return (rel, a, b)


def dump_findings(out: Dict[str, Any], gold: Dict[str, Any]) -> None:
    from autonomy_eval import _label_for
    labels = json.load(open(LABELS))["labels"]
    S = _build(E2E, "e2e")
    for it in _all_items(S):
        docs = {p["doc_id"] for p in it["passages"] if p.get("doc_id")}
        lab = _label_for(labels, it["change"], docs)
        it["corpus"] = "e2e"
        out["items"].append(it)
        if lab:
            gold[it["id"]] = {"kind": "finding", "gold": "accept" if lab["label"] == "right"
                              else "reject", "why": lab.get("why")}
    g = json.load(open(HELDOUT_GOLD))
    rels = {x["rel"] for x in g}
    gs = {_canon(x["rel"], x["from"], x["to"]) for x in g}
    S = _build(HELDOUT, "heldout")
    for it in _all_items(S):
        it["corpus"] = "heldout"
        out["items"].append(it)
        ch = it["change"]
        if ch.get("kind") == "relationship" and ch.get("rel_key") in rels:
            gold[it["id"]] = {"kind": "finding", "gold": "accept" if _canon(
                ch["rel_key"], ch["from_key"], ch["to_key"]) in gs else "reject"}


def dump_conflicts(out: Dict[str, Any], gold: Dict[str, Any]) -> None:
    import conflicts_eval as CE
    from canongraph.autonomy import agent_review as AR
    from canongraph.conflicts import service
    for name, path in (("dev", CE.CORPUS if os.path.basename(CE.CORPUS) == "conflicts_corpus"
                        else os.path.join(REPO, "tests", "eval", "conflicts_corpus")),
                       ("heldout", CE.HELDOUT), ("blind2", CE.BLIND2), ("aspects", CE.ASPECTS)):
        S, g = CE.build(None, path)
        found = service.index(S)["conflicts"]
        for c in found:
            if c.get("verdict") not in ("conflict", "change_over_time", "different_scope"):
                continue
            vals = sorted(CE._norm(sd["value"]) for sd in c["sides"])
            hit = None
            for gp in g["pairs"]:
                if gp["entity"] == c.get("entity") and gp["detector"] != "text" and \
                        sorted(CE._norm(v) for v in gp["values"]) == vals:
                    hit = gp
                    break
            it = AR._conflict_item(c)
            it["id"] = f"{name}:{c['id']}"
            it["corpus"] = f"conflicts_{name}"
            out["items"].append(it)
            gold[it["id"]] = {"kind": "conflict", "engine": c["verdict"],
                              "gold": (hit or {}).get("verdict") or "spurious",
                              "also": (hit or {}).get("also") or []}


def dump(dirpath: str) -> None:
    os.makedirs(dirpath, exist_ok=True)
    out: Dict[str, Any] = {"items": []}
    gold: Dict[str, Any] = {}
    dump_findings(out, gold)
    dump_conflicts(out, gold)
    json.dump(out, open(os.path.join(dirpath, "items.json"), "w"), indent=1, default=str)
    json.dump(gold, open(os.path.join(dirpath, "gold.json"), "w"), indent=1, default=str)
    print(json.dumps({"items": len(out["items"]), "labelled": len(gold)}))


# ── schema review: planted defects on the e2e corpus ────────────────────────────────────────
#
# The e2e corpus read through the tech-diligence topology PLUS two types nothing in it uses. What
# a schema reviewer should find from the counts alone (PLANTED, written before any review ran):
#   retire_type vessel, retire_type patent         the planted unused types
#   a product type (add_type product, or retype)   product names filed as organizations
#   organization properties the customer table      arr_usd / segment / contract_end /
#   carries (add_property, or the auto-schema       renewal_risk on organization nodes
#   promotion already planned)
PLANTED_TYPES = """
  - key: vessel
    label: Vessel
    description: A ship or boat the company operates or tracks.
    properties: [name]
    resolution_keys: [name]
  - key: patent
    label: Patent
    description: A granted patent or patent application.
    properties: [name]
    resolution_keys: [name]
"""
PLANTED = [{"op": "retire_type", "match": {"type": "vessel"}},
           {"op": "retire_type", "match": {"type": "patent"}},
           {"op": ("add_type", "retype_entities"), "match": {"type": "product"}},
           {"op": ("add_property", "promote_property"),
            "match": {"type": "organization", "property": ("arr_usd", "segment",
                                                            "contract_end", "renewal_risk")}}]


def schema_dump(dirpath: str) -> None:
    os.makedirs(dirpath, exist_ok=True)
    src = open(os.path.join(REPO, "topologies", "tech-diligence.yaml")).read()
    topo = src.replace("\nrelationships:\n", PLANTED_TYPES + "\nrelationships:\n", 1)
    path = os.path.join(tempfile.mkdtemp(prefix="cg-reval-topo-"), "planted.yaml")
    open(path, "w").write(topo)
    os.environ["CG_AUTONOMY"] = "on"
    S = _build_with_topology(E2E, "schema", path)
    from canongraph.autonomy import schema_review
    ctx = schema_review.context(S)
    json.dump(ctx, open(os.path.join(dirpath, "schema_context.json"), "w"), indent=1,
              default=str)
    print(json.dumps({"types": len(ctx["types"]), "unused": ctx["unused_types"]}))


def _build_with_topology(folder: str, name: str, topo_path: str):
    home = tempfile.mkdtemp(prefix="cg-reval-")
    ddir = os.path.realpath(tempfile.mkdtemp(prefix="cg-reval-docs-"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_AUTO_ACCEPT_MIN", "CG_AUTONOMY_POOL"):
        os.environ.pop(v, None)
    os.environ.update({"CANONGRAPH_HOME": home, "CG_SPOTTER": "on", "CG_INGEST_ROOTS": ddir,
                       "CG_CONDUCTOR": "off", "CG_EXTRACTION_MODE": "inline"})
    from canongraph import llm, profile as P
    import canongraph.server as S
    llm.clear_endpoint()
    P.create_profile(name, topology_src=topo_path)
    P.set_active_profile(name)
    S._reset_backend()
    for f in sorted(glob.glob(os.path.join(folder, "*"))):
        if os.path.isfile(f):
            dst = os.path.join(ddir, os.path.basename(f))
            shutil.copy(f, dst)
            S.ingest_file(dst)
    S.wait_for_extraction(1200)
    return S


def schema_score(suggestions: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Planted-defect recall, and how many suggestions address no planted defect (judged by a
    person: `extra_reasonable` is filled in by hand in the report, not here)."""
    def hit(p, sg):
        ops = p["op"] if isinstance(p["op"], tuple) else (p["op"],)
        if sg.get("op") not in ops:
            return False
        prm = sg.get("params") or {}
        for k, want in p["match"].items():
            got = prm.get(k) or prm.get({"type": "into"}.get(k, "")) or prm.get("to")
            wants = want if isinstance(want, tuple) else (want,)
            if k == "type" and sg.get("op") == "retype_entities":
                got = prm.get("to") or prm.get("type")
            if got not in wants:
                return False
        return True
    found = [p for p in PLANTED if any(hit(p, sg) for sg in suggestions)]
    extra = [sg for sg in suggestions if not any(hit(p, sg) for p in PLANTED)]
    return {"planted": len(PLANTED), "found": len(found), "recall": round(len(found) /
                                                                          len(PLANTED), 3),
            "suggestions": len(suggestions), "not_planted": len(extra),
            "missed": [p["op"] if isinstance(p["op"], str) else "/".join(p["op"])
                       for p in PLANTED if p not in found]}


# ── the deterministic stand-in reviewer ─────────────────────────────────────────────────────

def standin(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """A rule reviewer that follows the skill's letter without a model: accept a finding whose
    every cited sentence contains its name(s) verbatim and whose name reads as a name; reject a
    common noun or a number; unsure otherwise. Conflicts: keep a `conflict` (unsure), accept the
    engine's reading of a scope difference or a change over time."""
    from canongraph.salience import looks_like_a_quantity
    from canongraph.spotter import looks_like_a_name
    out = []
    for it in items:
        if it["item"] == "conflict":
            v = it.get("verdict")
            if v == "conflict":
                out.append({"id": it["id"], "decision": "unsure",
                            "reason": "two sources disagree; the passages do not say which is right"})
            else:
                out.append({"id": it["id"], "decision": "resolve",
                            "resolution": "both_valid" if v == "different_scope" else "history",
                            "reason": f"the engine reads this as {v}; the passages agree"})
            continue
        ch = it["change"]
        quotes = " ".join(p.get("quote") or "" for p in it.get("passages") or [])
        names = ([ch.get("entity_key")] if ch.get("kind") == "entity"
                 else [ch.get("from_key"), ch.get("to_key")])
        if any(looks_like_a_quantity(str(n)) or not looks_like_a_name(str(n)) for n in names) \
                and ch.get("kind") == "entity" and ch.get("entity_type") not in (
                    "metric", "topic", "task", "decision", "finding", "risk"):
            out.append({"id": it["id"], "decision": "reject",
                        "reason": "a common noun or a number, not a name of that type"})
        elif all(str(n) in quotes for n in names):
            out.append({"id": it["id"], "decision": "accept",
                        "reason": "the cited sentence names it verbatim"})
        else:
            out.append({"id": it["id"], "decision": "unsure",
                        "reason": "the cited sentence does not name it verbatim"})
    return out


# ── scoring ─────────────────────────────────────────────────────────────────────────────────

KEEP = {"pick", "source_outdated"}
DISMISS = {"not_a_conflict", "both_valid", "history"}


def _conflict_ok(g: Dict, d: Dict) -> Optional[bool]:
    if d.get("decision") == "unsure":
        return True if g["gold"] == "conflict" else None      # an abstention elsewhere
    r = d.get("resolution")
    gv = g["gold"]
    if gv == "conflict":
        return r in KEEP
    if gv == "different_scope":
        return r in ("both_valid", "not_a_conflict")
    if gv == "change_over_time":
        return r in ("history", "source_outdated", "not_a_conflict")
    return r in ("not_a_conflict", "both_valid")              # rounding / same value / spurious


def score(gold: Dict[str, Any], decisions: List[Dict[str, Any]]) -> Dict[str, Any]:
    by = {d["id"]: d for d in decisions}
    rep: Dict[str, Any] = {}
    for kind in ("finding", "conflict"):
        rows = [(k, g) for k, g in gold.items() if g["kind"] == kind]
        decided = right = unsure = missing = 0
        wrong_list = []
        wrong_accepts = 0
        for k, g in rows:
            d = by.get(k)
            if d is None:
                missing += 1
                continue
            if kind == "finding":
                if d["decision"] == "unsure":
                    unsure += 1
                    continue
                decided += 1
                ok = d["decision"] == g["gold"]
                if not ok and d["decision"] == "accept":
                    wrong_accepts += 1
            else:
                ok = _conflict_ok(g, d)
                if ok is None:
                    unsure += 1
                    continue
                decided += 1
            right += bool(ok)
            if not ok:
                wrong_list.append({"id": k, "gold": g["gold"], "decision": d.get("decision"),
                                   "resolution": d.get("resolution"), "reason": d.get("reason")})
        rep[kind] = {"labelled": len(rows), "decided": decided, "right": right,
                     "accuracy": round(right / decided, 3) if decided else None,
                     "unsure": unsure, "not_reviewed": missing,
                     "coverage": round(decided / len(rows), 3) if rows else None,
                     **({"wrong_accepts": wrong_accepts} if kind == "finding" else {}),
                     "wrong": wrong_list}
    return rep


def apply(dirpath: str, decisions: List[Dict[str, Any]]) -> Dict[str, Any]:
    """End to end on the e2e memory: the finding decisions through review_decide, in calls of 50."""
    S = _build(E2E, "e2e-apply")
    pend = {r["proposal_id"] for r in S._store().proposals(status="pending", limit=10 ** 6)}
    ds = [d for d in decisions if d["id"] in pend]
    tot: Dict[str, int] = {}
    b = S.review_batch(size=1)
    for i in range(0, len(ds), 50):
        r = S.review_decide(ds[i:i + 50], run_id=b["run_id"], model="eval")
        for k in ("applied", "held", "unsure", "skipped", "failed"):
            tot[k] = tot.get(k, 0) + r.get(k, 0)
    return tot


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("dump")
    d.add_argument("--out", required=True)
    s = sub.add_parser("standin")
    s.add_argument("--dir", required=True)
    c = sub.add_parser("score")
    c.add_argument("--dir", required=True)
    c.add_argument("--decisions", required=True)
    sd = sub.add_parser("schema-dump")
    sd.add_argument("--out", required=True)
    ss = sub.add_parser("schema-score")
    ss.add_argument("--suggestions", required=True)
    a = sub.add_parser("apply")
    a.add_argument("--dir", required=True)
    a.add_argument("--decisions", required=True)
    ns = ap.parse_args()
    if ns.cmd == "dump":
        dump(ns.out)
        return
    if ns.cmd == "schema-dump":
        schema_dump(ns.out)
        return
    if ns.cmd == "schema-score":
        print(json.dumps(schema_score(json.load(open(ns.suggestions))), indent=1))
        return
    gold = json.load(open(os.path.join(ns.dir, "gold.json")))
    if ns.cmd == "standin":
        items = json.load(open(os.path.join(ns.dir, "items.json")))["items"]
        dec = standin(items)
        json.dump(dec, open(os.path.join(ns.dir, "standin_decisions.json"), "w"), indent=1)
        print(json.dumps(score(gold, dec), indent=1))
    elif ns.cmd == "score":
        print(json.dumps(score(gold, json.load(open(ns.decisions))), indent=1))
    else:
        print(json.dumps(apply(ns.dir, json.load(open(ns.decisions))), indent=1))


if __name__ == "__main__":
    main()
