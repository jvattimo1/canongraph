"""Earned-autonomy evaluation on the app's e2e corpus (CanonGraph 2.1 Track A).

    python scripts/autonomy_eval.py                       # spotter + policy + spot-check sim
    python scripts/autonomy_eval.py --llm http://127.0.0.1:18433 --llm-key KEY \\
                                    --llm-model qwen3.5-4b-q4km   # + the JEV scorer (real Qwen)
    python scripts/autonomy_eval.py --json out.json

WHAT IT MEASURES
  1. The bundled GLiNER2 spotter over desktop/app/e2e/corpus (5 documents, tech-diligence
     template), every finding matched to its hand label in tests/eval/autonomy_labels.json.
  2. TODAY'S (pre-2.1) behaviour, from the labels file's `legacy_auto` (measured on main ec86559):
     how many findings auto-accepted and at what precision.
  3. The policy engine with every type in its default `earning` mode (auto only with >= 2
     independent sources), then N simulated spot-checks answered from the labels: the fraction
     of findings auto-handled and the precision of what was auto-accepted, after each N.
  4. Optionally the JEV scorer: agreement of p(yes) with the labels, and latency vs generation.
  5. Independence: pairwise document MinHash Jaccard on the corpus, and false independence on a
     synthetic copy/version/paste/paraphrase set.

Nothing here tunes anything: the labels were written before the policy was run against them.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import shutil
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
CORPUS = os.path.join(REPO, "desktop", "app", "e2e", "corpus")
LABELS = os.path.join(REPO, "tests", "eval", "autonomy_labels.json")


def _key(change, doc_ids):
    docs = ",".join(sorted(doc_ids))
    if change["kind"] == "entity":
        props = {k: v for k, v in (change.get("properties") or {}).items() if k != "name"}
        return (f"entity|{change['entity_type']}|{change['entity_key']}|"
                f"{json.dumps(props, sort_keys=True)}|{docs}")
    return f"relationship|{change['rel_key']}|{change['from_key']}->{change['to_key']}||{docs}"


def _label_for(labels, change, doc_ids):
    k = _key(change, doc_ids)
    if k in labels:
        return labels[k]
    stem = k.rsplit("|", 1)[0] + "|"
    hits = [v for kk, v in labels.items() if kk.startswith(stem)]
    return hits[0] if hits and all(h["label"] == hits[0]["label"] for h in hits) else None


def build_memory(env_extra=None, docs=None, name="harbor", home=None, llm_endpoint=None):
    """A memory holding `docs` (basenames; default all five) under `home` (default: a fresh
    temp home — which also isolates the machine-wide calibration pool)."""
    home = home or tempfile.mkdtemp(prefix="cg-autoeval-")
    ddir = tempfile.mkdtemp(prefix="cg-autoeval-docs-")
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_AUTO_ACCEPT_MIN", "CG_AUTONOMY_TENTATIVE", "CG_AUTONOMY_POOL"):
        os.environ.pop(v, None)
    os.environ.update({"CANONGRAPH_HOME": home, "CG_SPOTTER": "on",
                       "CG_INGEST_ROOTS": os.path.realpath(ddir), "CG_CONDUCTOR": "off",
                       "CG_EXTRACTION_MODE": "inline", **(env_extra or {})})
    from canongraph import llm, profile as P
    import canongraph.server as S
    if llm_endpoint:
        llm.set_endpoint(*llm_endpoint)
        os.environ["CG_CONDUCTOR"] = "on"
    else:
        llm.clear_endpoint()
    P.create_profile(name, topology_src=os.path.join(REPO, "topologies", "tech-diligence.yaml"))
    P.set_active_profile(name)
    S._reset_backend()
    for f in sorted(glob.glob(os.path.join(CORPUS, "*"))):
        if docs is not None and os.path.basename(f) not in docs:
            continue
        dst = os.path.join(os.path.realpath(ddir), os.path.basename(f))
        shutil.copy(f, dst)
        S.ingest_file(dst)
    S.wait_for_extraction(600)
    if llm_endpoint:
        # the model lane: score every finding, then let the policy decide (extraction ran
        # inline, so the lane's filling pass — never-auto, unlabelled — is not run)
        from canongraph.autonomy import engine, scoring
        global LAST_FAST_PASS
        LAST_FAST_PASS = findings(S, _LABELS) if _LABELS else None   # (a) before the model lane
        scoring.score_pending(S, limit=1000)
        engine.apply_vetoes(S)                                        # veto AFTER
        engine.sweep(S)
    return S, home


LAST_FAST_PASS = None
_LABELS = None


def findings(S, labels):
    from canongraph.autonomy import logfold, trust
    fold = logfold.cached(S._store())
    rows = []
    for pid, p in fold.proposals.items():
        docs = {e["doc_id"] for e in p.get("evidence") or [] if isinstance(e, dict)}
        lab = _label_for(labels, p["change"], docs)
        res = fold.resolutions.get(pid) or {}
        status = res.get("status") or "pending"
        rows.append({"pid": pid, "change": p["change"], "docs": sorted(docs),
                     "label": lab["label"] if lab else None,
                     "status": status, "trust": trust.resolution_trust(fold, pid),
                     "spotchecked": pid in fold.spotchecks, "undone": pid in fold.undone,
                     "p_yes": ((fold.scored.get(pid) or {}).get("probs") or {}).get("yes"),
                     "score": p.get("score")})
    return rows


def _prec(rows):
    rows = [r for r in rows if r["label"]]
    return round(sum(r["label"] == "right" for r in rows) / len(rows), 3) if rows else None


def summarize(rows, total=None):
    """Where every finding ended up. `auto` (policy, incl. upgraded tentatives) and `confirmed`
    carry the precision guarantee; `tentative` is in the graph unguaranteed; `queue` is what a
    person must look at. coverage = (auto + confirmed + tentative-correct) / findings."""
    total = total or len(rows)
    by = lambda t: [r for r in rows if r["status"] == "accepted" and r["trust"] == t]  # noqa
    auto, tent, conf = by("auto"), by("tentative"), by("confirmed")
    queue = [r for r in rows if r["status"] == "pending"]
    rejected = [r for r in rows if r["status"] == "rejected"]
    tent_right = sum(r["label"] == "right" for r in tent)
    return {"findings": total,
            "auto": len(auto), "auto_precision": _prec(auto),
            "auto_wrong": [f"{r['change'].get('entity_type') or r['change'].get('rel_key')}: "
                           f"{r['change'].get('entity_key') or r['change'].get('from_key')}"
                           for r in auto if r["label"] == "wrong"],
            "tentative": len(tent), "tentative_precision": _prec(tent),
            "confirmed_by_spotcheck": len(conf), "rejected_by_spotcheck": len(rejected),
            "queue": len(queue), "queue_right": sum(r["label"] == "right" for r in queue),
            "coverage": round((len(auto) + len(conf) + tent_right) / total, 3) if total else 0,
            "unguarded_in_graph_wrong": sum(r["label"] == "wrong" for r in tent),
            "unlabelled": sum(1 for r in rows if r["label"] is None)}


def spotcheck_sim(S, labels, checkpoints):
    """Answer the engine's cards one at a time from the labels until the sample is exhausted."""
    from canongraph.autonomy import spotcheck, logfold, engine
    out, answered = [], 0
    by_pid = {r["pid"]: r for r in findings(S, labels)}
    out.append({"spotchecks": 0, **summarize(findings(S, labels))})
    promoted_at = {}
    while answered < max(checkpoints):
        cards = spotcheck.next_cards(S, 1)
        if not cards:
            break
        c = cards[0]
        lab = (by_pid.get(c["proposal_id"]) or {}).get("label")
        spotcheck.answer(S, c["id"], lab or "unsure", "evaluator")
        answered += 1
        for e in logfold.cached(S._store()).policy_events:
            if e.get("cause") == "promotion":
                promoted_at.setdefault(f"{e['kind']}:{e['type']}", answered)
        if answered in checkpoints:
            out.append({"spotchecks": answered, **summarize(findings(S, labels))})
    if out[-1]["spotchecks"] != answered:
        out.append({"spotchecks": answered, "exhausted": True,
                    **summarize(findings(S, labels))})
    f = logfold.cached(S._store())
    out.append({"promoted_at_answer": promoted_at,
                "strata": {f"{k[0]}:{k[1]}": {x: v[x] for x in ("right", "wrong", "n",
                                                                  "effective_n", "lower")}
                           for k, v in engine.stat_rows(S, f).items()}})
    return out


def pooled_loo(labels, llm_endpoint, checkpoints):
    """Pooled calibration, leave-one-document-out: five memories, one per corpus document (so no
    finding is answered twice). For each target document, the other four memories are built and
    answered completely first (the machine-wide pool), then the target memory is spot-checked
    from zero. Summed over the five targets."""
    names = sorted(os.path.basename(f) for f in glob.glob(os.path.join(CORPUS, "*")))
    per, totals = {}, None
    for target in names:
        home = tempfile.mkdtemp(prefix="cg-autoeval-pool-")
        for i, other in enumerate(n for n in names if n != target):
            S, _ = build_memory(None, [other], f"pool{i}", home, llm_endpoint)
            spotcheck_sim(S, labels, [10_000])
        S, _ = build_memory(None, [target], "target", home, llm_endpoint)
        per[target] = spotcheck_sim(S, labels, checkpoints)
    # sum the targets' final (exhausted) summaries and their before-any-answer summaries
    def _sum(idx):
        agg = {}
        for sim in per.values():
            row = sim[idx] if idx == 0 else [x for x in sim if "spotchecks" in x][-1]
            for k, v in row.items():
                if isinstance(v, (int, float)) and not isinstance(v, bool) and k not in (
                        "auto_precision", "tentative_precision", "coverage"):
                    agg[k] = agg.get(k, 0) + v
        return agg
    return {"per_target": {t: {"final": [x for x in sim if "spotchecks" in x][-1],
                               "promoted_at_answer": sim[-1]["promoted_at_answer"],
                               "strata": sim[-1]["strata"]} for t, sim in per.items()},
            "sum_before_answers": _sum(0), "sum_after_answers": _sum(-1)}


def independence_measure():
    from canongraph.autonomy.independence import Sources, CONTEXT
    texts = {os.path.basename(f): open(f, encoding="utf-8").read()
             for f in sorted(glob.glob(os.path.join(CORPUS, "*")))}
    corpus = Sources({d: {"text": t, "shas": {d}} for d, t in texts.items()})
    pairs = {f"{a} ~ {b}": round(j, 3) for (a, b), j in corpus.pair_jaccard.items()}
    overview = texts["Harbor Analytics - Management Overview.md"]
    para = overview[overview.index("## Leadership"):overview.index("## Products")]
    synth = {
        "overview": {"text": overview, "shas": {"o1"}},
        "overview_copy_renamed": {"text": overview, "shas": {"o1"}},
        "overview_v2_edited": {"text": overview.replace("214 people", "220 people")
                               .replace("Confidential.", "Confidential — v2."), "shas": {"o2"}},
        "deck_pastes_one_paragraph": {"text": "# Project Harbor — teaser\n\nA growing fleet "
                                      "software business with strong retention and a "
                                      "founder-led team.\n\n" + para + "\nThe sale process is "
                                      "run by Corbel Advisory.", "shas": {"d1"}},
        "paraphrase": {"text": "Harbor Analytics' leadership: the CEO is Maya Okonkwo; finance is "
                       "run by Daniel Ferreira as CFO; Priya Venkataraman is CTO.",
                       "shas": {"p1"}},
    }
    src = Sources(synth)
    claim = "Daniel Ferreira is the Chief Financial Officer"

    def span(doc):
        t = synth[doc]["text"]
        i = t.find(claim)
        return {"doc_id": doc, "char_start": i, "char_end": i + len(claim)} if i >= 0 else None
    cases = {}
    for other, truly_dependent in (("overview_copy_renamed", True), ("overview_v2_edited", True),
                                   ("deck_pastes_one_paragraph", True)):
        got = src.independent_count([span("overview"), span(other)])
        cases[other] = {"independent_sources": got["independent"],
                        "truly_dependent": truly_dependent,
                        "false_independence": truly_dependent and got["independent"] > 1}
    t = synth["paraphrase"]["text"]
    i = t.find("Daniel Ferreira")
    got = src.independent_count([span("overview"), {"doc_id": "paraphrase", "char_start": i,
                                                    "char_end": i + 15}])
    cases["paraphrase"] = {"independent_sources": got["independent"], "truly_dependent": False,
                           "false_dependence": got["independent"] < 2}
    doc_only = {k: round(v, 3) for k, v in src.pair_jaccard.items() if "overview" in k}
    return {"corpus_pairwise_minhash_jaccard": pairs, "corpus_max_pair": max(pairs.values()),
            "synthetic_cases": cases, "synthetic_doc_jaccard_vs_overview": {
                f"{a}~{b}": j for (a, b), j in doc_only.items()}, "context_chars": CONTEXT}


def corpus_false_dependence(S):
    """On the e2e corpus (five genuinely different documents) every multi-document claim should
    count each document: any claim whose documents were merged is a FALSE DEPENDENCE."""
    from canongraph.autonomy.features import Context
    ctx = Context(S)
    multi = merged = 0
    examples = []
    for key in ctx.claims:
        got = ctx.independent(key)
        if got["documents"] >= 2:
            multi += 1
            if got["independent"] < got["documents"]:
                merged += 1
                examples.append({"claim": str(key[:3]), "clusters": got["clusters"]})
    return {"multi_document_claims": multi, "falsely_merged": merged, "examples": examples[:5]}


def scorer_measure(S, labels, rows):
    """Agreement of p(yes) with the labels, and scorer vs generation latency."""
    from canongraph import llm
    from canongraph.autonomy import scoring, logfold
    from canongraph.autonomy.features import Context
    ctx = Context(S)
    agree = total = 0
    confusion = {"right": {"yes": 0, "no": 0}, "wrong": {"yes": 0, "no": 0}}
    for r in rows:
        if r["p_yes"] is None or r["label"] is None:
            continue
        said = "yes" if r["p_yes"] >= 0.5 else "no"
        confusion[r["label"]][said] += 1
        total += 1
        agree += int((said == "yes") == (r["label"] == "right"))
    # latency: 10 findings, score vs a schema-constrained generation of the same answer
    lat_s, lat_g = [], []
    schema = {"type": "object", "properties": {"answer": {"enum": ["yes", "no", "unclear"]}},
              "required": ["answer"], "additionalProperties": False}
    for pid, p in list(ctx.fold.proposals.items())[:10]:
        ev = [e for e in p.get("evidence") or [] if isinstance(e, dict)]
        q = max((ctx.quote(e) for e in ev), key=len, default="")
        if not q:
            continue
        prompt = scoring.prompt_for(p["change"], q, S._topo())
        t0 = time.monotonic()
        llm.score(prompt, ["A", "B", "C"])
        lat_s.append((time.monotonic() - t0) * 1000)
        t0 = time.monotonic()
        llm.decide("eval.claim", schema, prompt.replace("Answer with one letter: A = yes, the "
                                                        "quote states it; B = no; C = unclear.",
                                                        "Answer yes, no or unclear."), [])
        lat_g.append((time.monotonic() - t0) * 1000)
    med = lambda xs: round(sorted(xs)[len(xs) // 2], 1) if xs else None  # noqa: E731
    return {"scored": total, "agreement_with_labels": round(agree / total, 3) if total else None,
            "confusion": confusion, "median_latency_ms_score": med(lat_s),
            "median_latency_ms_generate": med(lat_g)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm")
    ap.add_argument("--llm-key", default=os.getenv("LLAMA_API_KEY"))
    ap.add_argument("--llm-model", default="qwen3.5-4b-q4km")
    ap.add_argument("--checkpoints", default="0,5,10,20,30,40,60")
    ap.add_argument("--skip-pooled", action="store_true")
    ap.add_argument("--json")
    a = ap.parse_args()
    labels = json.load(open(LABELS))["labels"]
    global _LABELS
    _LABELS = labels
    checkpoints = [int(x) for x in a.checkpoints.split(",")]
    ep = (a.llm, a.llm_key, a.llm_model) if a.llm else None
    report = {}
    legacy = [v for v in labels.values() if v.get("legacy_auto")]
    report["today"] = {"findings": len(labels), "auto": len(legacy),
                       "auto_precision": round(sum(v["label"] == "right" for v in legacy)
                                               / len(legacy), 3),
                       "queue": len(labels) - len(legacy),
                       "coverage": round(sum(v["label"] == "right" for v in legacy)
                                         / len(labels), 3),
                       "labelled_right": sum(v["label"] == "right" for v in labels.values())}
    report["independence"] = independence_measure()
    scenarios = [("earning", {"CG_AUTONOMY_TENTATIVE": "off"}, None),
                 ("earning+tentative (no model)", {"CG_AUTONOMY_TENTATIVE": "on"}, None)]
    if ep:
        scenarios += [("earning+scorer", {"CG_AUTONOMY_TENTATIVE": "off"}, ep),
                      ("earning+scorer+tentative", {}, ep)]
    report["scenarios"] = {}
    for name, env, e in scenarios:
        S, _ = build_memory(env, llm_endpoint=e)
        rows = findings(S, labels)
        entry = {"before_spotchecks": summarize(rows)}
        if name == "earning":
            report["independence"]["corpus_false_dependence"] = corpus_false_dependence(S)
        if e and "tentative" in name:
            report["scorer"] = scorer_measure(S, labels, rows)
            entry["fast_pass_before_model_lane"] = summarize(LAST_FAST_PASS)
        entry["spotcheck_simulation"] = spotcheck_sim(S, labels, checkpoints)
        report["scenarios"][name] = entry
        print(name, json.dumps(entry["before_spotchecks"]), flush=True)
    if not a.skip_pooled:
        report["pooled_leave_one_document_out"] = pooled_loo(labels, ep, checkpoints)
    print(json.dumps(report, indent=1, default=str))
    if a.json:
        with open(a.json, "w") as fh:
            json.dump(report, fh, indent=1, default=str)


if __name__ == "__main__":
    main()
