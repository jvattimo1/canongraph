"""Relation filling: model-proposed triples vs engine-enumerated pairs (CanonGraph 2.1).

    python scripts/pairs_eval.py --corpus e2e|anaphora                    # replay (no model)
    python scripts/pairs_eval.py --corpus e2e --live URL KEY MODEL_ID     # ask the real model,
                                                                          # record, time both modes

WHAT IT MEASURES (same corpora and labels as scripts/coref_eval.py)
  fill relations, per mode — count, hand-judged right/wrong, precision, and which correct
  relations one mode found that the other lost:
    triples  the shipped design (model proposes head/rel/tail + quote; coref-aware check; the
             reference-inviting wording) — its answers were recorded by coref_eval.py
    pairs    conductor/pairs.py — the engine enumerates co-occurring pairs per sentence; the
             model scores A..Y / Z=none in one forward pass (answers recorded here)
  latency (live only): wall time of the relation work per document in each mode.
  spotter: GLiNER2's relations as shipped vs RESTRICTED to pairs that co-occur in one sentence
           (named or referenced), and vs GLiNER2 run per SENTENCE.
Labels: tests/eval/coref_labels.json `fill_labels` / `spotter_labels` (right/wrong per relation
key); a relation with no label is listed as unlabelled, never counted.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "scripts"))
import coref_eval as CE  # noqa: E402

LABELS = CE.LABELS


def scores_path(corpus):
    return os.path.join(REPO, "tests", "eval", f"pairs_scores.{corpus}.json")


def _key(c):
    return f"{c['from_key']} -{c['rel_key']}-> {c['to_key']}"


GOLD = {"anaphora": os.path.join(REPO, "tests", "eval", "coref_corpus_gold.json"),
        "heldout": os.path.join(REPO, "tests", "eval", "pairs_heldout_gold.json")}


def with_gold(labels, corpus):
    """Explicit labels first; for a corpus with a blind-written gold, any other relation is right
    iff the gold states it (competes_with read as symmetric) — the gold lists every relation of
    the four types it covers, so a relation outside it is one the documents do not state."""
    if corpus not in GOLD:
        return labels
    g = set()
    for x in json.load(open(GOLD[corpus], encoding="utf-8")):
        g.add(f"{x['from']} -{x['rel']}-> {x['to']}")
        if x["rel"] == "competes_with":
            g.add(f"{x['to']} -{x['rel']}-> {x['from']}")

    class _L(dict):
        def get(self, k, d=None):
            return dict.get(self, k) or ("right" if k in g else "wrong")
    return _L(labels)


def _judge(keys, labels):
    rows = [(k, labels.get(k)) for k in keys]
    right = sum(1 for _k, l in rows if l == "right")
    wrong = sum(1 for _k, l in rows if l == "wrong")
    return {"n": len(rows), "right": right, "wrong": wrong,
            "precision": round(right / (right + wrong), 3) if right + wrong else None,
            "unlabelled": [k for k, l in rows if l is None],
            "right_keys": sorted(k for k, l in rows if l == "right")}


def _canon(k):
    """competes_with is symmetric: A->B and B->A are one relation for counting."""
    f, rest = k.split(" -", 1)
    rel, t = rest.split("-> ", 1)
    if rel.endswith("_with"):
        f, t = sorted((f, t))
    return f"{f} -{rel}-> {t}"


def run_pairs(docs, topo, score):
    from canongraph.conductor import fill
    os.environ["CG_COREF"] = "on"
    os.environ.pop("CG_FILL_RELATIONS", None)
    keys, reports, ms = [], {}, 0
    rows = []
    for name, text, doc_id, per_chunk in docs:
        t0 = time.monotonic()
        items, rep = fill.plan_document(doc_id, per_chunk, topo, lambda *a, **k: None,
                                        score=score)
        ms += int((time.monotonic() - t0) * 1000)
        reports[name] = {k: rep.get(k) for k in ("relation_mode", "pairs_asked", "pairs_none",
                                                  "pairs_unscored", "pairs_ms", "relations",
                                                  "relation_fallback")}
        for it in items:
            c = it["change"]
            if c["kind"] == "relationship":
                keys.append(_key(c))
                ev = it["evidence"][0]
                sig = (it.get("extra") or {}).get("signals") or {}
                rows.append({"key": _key(c), "p": (sig.get("pair") or {}).get("p"),
                             "basis": sig.get("basis", "named"),
                             "quote": text[ev["char_start"]:ev["char_end"]]})
    return keys, reports, ms, rows


def recording_scorer(url, key, model_id, store):
    from canongraph import llm
    llm.set_endpoint(url, key, model_id)

    def score(prompt, labels, **kw):
        got = llm.score(prompt, labels, **kw)
        store[CE._qkey(prompt, list(labels))] = (
            {k: got[k] for k in ("probs", "label", "mass", "model_id", "latency_ms")}
            if got else None)
        return got
    return score


def replay_scorer(store):
    def score(prompt, labels, **kw):
        if prompt.startswith("Answer with the letter A."):
            return {"probs": {"A": 1.0}, "label": "A"}
        return store.get(CE._qkey(prompt, list(labels)))
    return score


def triples(docs, topo, corpus, labels):
    """The shipped design, replayed from coref_eval.py's recorded answers."""
    path = CE.answers_path(corpus, "new")
    rec = json.load(open(path, encoding="utf-8"))
    os.environ["CG_FILL_RELATIONS"] = "triples"
    got = CE._run(docs, topo, rec["answers"], True, "new")
    os.environ.pop("CG_FILL_RELATIONS", None)
    return [r["key"] for r in got["relations"]]


def live_fill_ms(docs, topo, url, key, model_id, mode):
    """Wall time of the WHOLE fill pass (properties included) in one relation mode."""
    from canongraph import llm
    from canongraph.conductor import common, fill
    llm.set_endpoint(url, key, model_id)
    os.environ["CG_FILL_RELATIONS"] = mode
    ms = 0
    for _n, _t, doc_id, per_chunk in docs:
        t0 = time.monotonic()
        fill.plan_document(doc_id, per_chunk, topo, common.ask, score=llm.score)
        ms += int((time.monotonic() - t0) * 1000)
    os.environ.pop("CG_FILL_RELATIONS", None)
    return ms


def spotter_restricted(docs, topo, slabels):
    """GLiNER2 relations: as shipped, restricted to sentence co-occurring pairs, and per sentence."""
    from canongraph import coref as C, spotter as sp, spotter_schema as ss
    from canongraph.conductor import pairs as P
    model = sp.model()
    schema = ss.build_schema(model, topo)
    endpoints = ss.relationship_endpoints(topo)
    shipped, restricted, per_sentence = [], [], []
    for _name, _text, _doc_id, per_chunk in docs:
        for ch, found in per_chunk:
            text = ch["text"]
            cands = [{"name": e["text"], "type": e["entity_type"]}
                     for e in found.get("entities") or []]
            for r in found.get("relations") or []:
                for end, t in ((r["head"], r.get("from_type")), (r["tail"], r.get("to_type"))):
                    cands.append({"name": end["text"], "type": t})
            res = C.resolve(text, C.find_mentions(text, [(c["name"], c["type"]) for c in cands]))
            co = set()
            for p in P.enumerate_pairs(text, cands, topo, res):
                co.add(frozenset((p.x.casefold(), p.y.casefold())))
            for r in found.get("relations") or []:
                k = f"{r['head']['text']} -{r['rel_key']}-> {r['tail']['text']}"
                shipped.append(k)
                if frozenset((r["head"]["text"].casefold(), r["tail"]["text"].casefold())) in co:
                    restricted.append(k)
            for pa, pb in C.paragraphs(text):
                for a, b in C.sentences(text, pa, pb):
                    f = sp.extract(text[a:b], schema, threshold=sp.find_threshold(),
                                   endpoints=endpoints)
                    for r in f["relations"]:
                        per_sentence.append(f"{r['head']['text']} -{r['rel_key']}-> "
                                            f"{r['tail']['text']}")
    return {"shipped": _judge(sorted(set(shipped)), slabels),
            "restricted_to_cooccurring": _judge(sorted(set(restricted)), slabels),
            "per_sentence": _judge(sorted(set(per_sentence)), slabels)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", choices=sorted(CE.CORPORA), default="e2e")
    ap.add_argument("--live", nargs=3, metavar=("URL", "KEY", "MODEL_ID"))
    ap.add_argument("--json")
    a = ap.parse_args()
    labels = json.load(open(LABELS, encoding="utf-8"))
    fl = with_gold((labels.get("fill_labels") or {}).get(a.corpus) or {}, a.corpus)
    _S, topo, docs = CE.corpus_findings(CE.CORPORA[a.corpus])
    out = {"corpus": a.corpus}
    tr = triples(docs, topo, a.corpus, labels)
    if a.live:
        store = {}
        pk, reps, pms, prow = run_pairs(docs, topo, recording_scorer(*a.live, store))
        with open(scores_path(a.corpus), "w", encoding="utf-8") as fh:
            json.dump(store, fh, indent=1, sort_keys=True)
        out["latency_ms"] = {"pairs_relation_pass": pms,
                             "triples_full_fill": live_fill_ms(docs, topo, *a.live, "triples"),
                             "pairs_full_fill": live_fill_ms(docs, topo, *a.live, "pairs")}
    else:
        store = json.load(open(scores_path(a.corpus), encoding="utf-8"))
        pk, reps, pms, prow = run_pairs(docs, topo, replay_scorer(store))
    out["pair_reports"] = reps
    t, p = _judge(tr, fl), _judge(pk, fl)
    out["triples"], out["pairs"] = t, p
    tr_right = {_canon(k) for k in t["right_keys"]}
    p_right = {_canon(k) for k in p["right_keys"]}
    out["correct_lost_by_pairs"] = sorted(tr_right - p_right)
    out["correct_gained_by_pairs"] = sorted(p_right - tr_right)
    out["pair_rows"] = prow
    # threshold sensitivity (the same recorded scores, a different CG_PAIR_MIN)
    sens = {}
    for m in (0.0, 0.5, 0.7, 0.9):
        os.environ["CG_PAIR_MIN"] = str(m)
        k2, _r, _m, _rows = run_pairs(docs, topo, replay_scorer(store))
        j = _judge(k2, fl)
        sens[str(m)] = {x: j[x] for x in ("n", "right", "wrong", "precision")}
    os.environ.pop("CG_PAIR_MIN", None)
    out["pair_min_sensitivity"] = sens
    out["spotter"] = spotter_restricted(docs, topo, with_gold(
        (labels.get("spotter_labels") or {}).get(a.corpus) or {}, a.corpus))
    out["correct_canonical"] = {"triples": len(tr_right), "pairs": len(p_right)}
    if a.corpus in GOLD:
        gold = {_canon(f"{x['from']} -{x['rel']}-> {x['to']}")
                for x in json.load(open(GOLD[a.corpus], encoding="utf-8"))}
        out["gold_recall"] = {"gold": len(gold), "triples": len(tr_right & gold),
                              "pairs": len(p_right & gold)}
    print(json.dumps(out, indent=1, default=str))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(out, fh, indent=1, default=str)


if __name__ == "__main__":
    main()
