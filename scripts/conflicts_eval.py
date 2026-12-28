"""Conflicts evaluation (CanonGraph 2.3) on the planted corpus in tests/eval/conflicts_corpus.

    python scripts/conflicts_eval.py                         # structured detectors only
    python scripts/conflicts_eval.py --llm http://127.0.0.1:PORT --llm-key KEY   # + text level

The memory is built the way an agent would build it: the corpus's entities are written directly,
each document is ingested (tables through ingest_file), and the corpus's `extraction` list (roles,
relations) is proposed with its quote as evidence — so the numbers measure the DETECTORS, not the
extractor. Every finding the engine reports is matched to the gold pairs; a finding with no gold
pair is a false positive for its verdict (reported by name so a reader can check it).
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
CORPUS = os.path.join(REPO, "tests", "eval", "conflicts_corpus")
HELDOUT = os.path.join(REPO, "tests", "eval", "conflicts_heldout")
BLIND2 = os.path.join(REPO, "tests", "eval", "conflicts_blind2")
# CG 2.8: look-alikes that measure different things (summary cells, outline / reference / version
# numbers, counts vs amounts, per-item cells under a grouping column). Written WITH the aspect
# model, so not blind; reported separately. Its gold lists every pair the engine should report:
# any other finding is a spurious pair.
ASPECTS = os.path.join(REPO, "tests", "eval", "conflicts_aspects")


def build(llm_endpoint=None, corpus=None):
    global CORPUS
    CORPUS = corpus or CORPUS
    home = tempfile.mkdtemp(prefix="cg-cfeval-")
    docs = os.path.realpath(tempfile.mkdtemp(prefix="cg-cfeval-docs-"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_SPOTTER"):
        os.environ.pop(v, None)
    os.environ.update({"CANONGRAPH_HOME": home, "CG_INGEST_ROOTS": docs})
    from canongraph import llm, profile as P
    import canongraph.server as S
    llm.clear_endpoint()
    P.create_profile("cf", topology_src=os.path.join(REPO, "canongraph", "topologies",
                                                     "universal.yaml"))
    P.set_active_profile("cf")
    S._reset_backend()
    gold = json.load(open(os.path.join(CORPUS, "gold.json")))
    S.ingest([{"kind": "entity", "entity_type": t, "entity_key": n,
               "payload": {"properties": {"name": n}}} for t, n in gold["entities"]])
    for t, canonical, alias in gold.get("aliases") or []:
        S.alias(t, canonical, alias)
    names = {}
    for f in sorted(glob.glob(os.path.join(CORPUS, "*"))):
        base = os.path.basename(f)
        if base == "gold.json":
            continue
        dst = os.path.join(docs, base)
        shutil.copy(f, dst)
        r = S.ingest_file(dst)
        names[base[:2]] = r.get("doc_id") or base
    for x in gold["extraction"]:
        doc_id = names[x["doc"]]
        text = S._store().get_document(doc_id)["text"]
        a = text.index(x["quote"])
        chunk = next(c for c in S._store().document_chunks_all() if c["doc_id"] == doc_id
                     and c["char_start"] <= a < c["char_end"])
        ev = [{"chunk_id": chunk["chunk_id"], "doc_id": doc_id, "char_start": a,
               "char_end": a + len(x["quote"])}]
        if x["kind"] == "entity":
            ch = {"kind": "entity", "entity_type": x["entity_type"], "entity_key": x["name"],
                  "properties": {"name": x["name"], **x["properties"]}}
        else:
            ch = {"kind": "relationship", "rel_key": x["rel_key"], "from_type": "person",
                  "from_key": x["from"], "to_type": "organization", "to_key": x["to"]}
        S.propose(origin="document_extraction", change=ch, evidence=ev)
    if llm_endpoint:
        llm.set_endpoint(*llm_endpoint)
        from canongraph.conflicts import text as TX
        TX.score_pairs(S)
    return S, gold


def _norm(v):
    return " ".join(str(v).casefold().split())


def evaluate(S, gold):
    from canongraph.conflicts import service
    found = service.index(S)["conflicts"]
    gp = gold["pairs"]
    matched, fps = {}, []
    for c in found:
        vals = sorted(_norm(sd["value"]) for sd in c["sides"])
        quotes = " ".join(sd.get("quote") or "" for sd in c["sides"])
        hit = None
        for i, g in enumerate(gp):
            # entity + values identify a pair (a derived measure's key is the engine's spelling,
            # the gold's is a person's); the aspect must match only for text findings
            if g["entity"] != c.get("entity"):
                continue
            if g["detector"] == "text":
                if c["detector"] == "text" and all(m in quotes for m in g["match"]):
                    hit = i
                    break
                continue
            if sorted(_norm(v) for v in g["values"]) == vals:
                hit = i
                break
        if hit is None:
            fps.append({"entity": c.get("entity"), "aspect": c["aspect"], "verdict": c["verdict"],
                        "values": [sd["value"] for sd in c["sides"]], "detector": c["detector"],
                        "reason": c["reason"]})
        else:
            matched.setdefault(hit, c)
    rows = []
    for i, g in enumerate(gp):
        c = matched.get(i)
        got = c["verdict"] if c else None
        ok = got == g["verdict"] or got in (g.get("also") or []) or (
            got is None and g.get("optional"))
        rows.append({**g, "got": got, "ok": ok, "found_by": c["detector"] if c else None})
    # conflict precision / recall, per detector and overall
    rep = {}
    for det in ("property", "relation", "table", "text", "all"):
        gold_c = [r for r in rows if r["verdict"] == "conflict" and det in ("all", r["detector"])]
        tp = sum(1 for r in gold_c if r["got"] == "conflict")
        fp_matched = sum(1 for r in rows if r["got"] == "conflict" and r["verdict"] != "conflict"
                         and det in ("all", r["detector"]))
        fp_unmatched = sum(1 for f in fps if f["verdict"] == "conflict"
                           and det in ("all", f["detector"]))
        pred = tp + fp_matched + fp_unmatched
        rep[det] = {"gold_conflicts": len(gold_c), "found": tp,
                    "precision": round(tp / pred, 3) if pred else None,
                    "recall": round(tp / len(gold_c), 3) if gold_c else None,
                    "false_conflicts": fp_matched + fp_unmatched}
    acc = sum(1 for r in rows if r["ok"])
    return {"conflict_precision_recall": rep,
            "verdict_accuracy": {"correct": acc, "of": len(rows),
                                 "accuracy": round(acc / len(rows), 3)},
            "missed_or_wrong": [{k: r[k] for k in ("entity", "aspect", "values", "verdict", "got",
                                                   "detector")} for r in rows if not r["ok"]],
            "unmatched_findings": fps, "spurious_pairs": len(fps)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm")
    ap.add_argument("--llm-key", default=os.getenv("LLAMA_API_KEY"))
    ap.add_argument("--llm-model", default="qwen3.5-4b-q4km")
    ap.add_argument("--json")
    a = ap.parse_args()
    report = {}
    ap_only = os.getenv("CG_CONFLICTS_EVAL_ONLY")
    for name, path in (("dev", os.path.join(REPO, "tests", "eval", "conflicts_corpus")),
                       ("heldout", HELDOUT), ("blind2", BLIND2), ("aspects", ASPECTS)):
        if ap_only and name != ap_only:
            continue
        S, gold = build(None, path)
        report[f"{name}_without_model"] = evaluate(S, gold)
        if a.llm:
            S, gold = build((a.llm, a.llm_key, a.llm_model), path)
            report[f"{name}_with_model"] = evaluate(S, gold)
    print(json.dumps(report, indent=1, default=str))
    if a.json:
        json.dump(report, open(a.json, "w"), indent=1, default=str)


if __name__ == "__main__":
    main()
