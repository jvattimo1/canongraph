"""Reference-resolution evaluation (CanonGraph 2.1, canongraph/coref.py).

    python scripts/coref_eval.py                    # rules P/R + spotter + fill replay (no model)
    python scripts/coref_eval.py --record URL KEY MODEL_ID --prompt old|new [--corpus anaphora]
                                                    # ask the real local model, record its answers
    python scripts/coref_eval.py --json out.json

WHAT IT MEASURES
  1. RESOLUTION, per rule: precision and recall of `coref.resolve` against the hand labels in
     tests/eval/coref_labels.json — the e2e corpus's real references plus synthetic sentences
     covering each rule and its traps (two same-type antecedents, cross-heading, cataphora, "it"
     that is not an organization, quoted speech). A case's gold is an antecedent name, or null
     ("must stay unresolved"). A resolution counts at or above the bar (`CG_COREF_MIN`, 0.8).
  2. SPOTTER: over the e2e corpus (5 documents, tech-diligence), how many GLiNER2 relations have
     ONE sentence naming both endpoints, before (names only) and after (names or a resolved
     reference) — `spotter.to_proposals` with CG_COREF off / on.
  3. CONDUCTOR FILL: the real local model's answers (recorded once with --record, so before and
     after see IDENTICAL model output) replayed through `conductor.fill.plan_document` with
     CG_COREF off / on: relations kept, the drop reasons, and every newly admitted relation with
     its hand label (`fill_labels` in the labels file; unlabelled ones are listed).
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
CORPUS = os.path.join(REPO, "desktop", "app", "e2e", "corpus")
LABELS = os.path.join(REPO, "tests", "eval", "coref_labels.json")


# ── 1. resolution P/R ──────────────────────────────────────────────────────────────────────────

def _case_text(case, corpus):
    if case.get("doc"):
        return corpus[case["doc"]]
    return case["text"]


def resolution(labels, min_conf=None, key="cases"):
    from canongraph import coref as C
    corpus = {os.path.basename(p): open(p, encoding="utf-8").read()
              for p in glob.glob(os.path.join(CORPUS, "*"))}
    bar = C.bar() if min_conf is None else min_conf
    per_rule, misses = {}, []
    cache = {}
    for case in labels[key]:
        text = _case_text(case, corpus)
        ents = [tuple(e) for e in (case.get("entities") or labels["corpus_entities"])]
        key = (text, tuple(ents), json.dumps(case.get("roles") or {}, sort_keys=True))
        if key not in cache:
            ms = C.find_mentions(text, ents)
            cache[key] = C.resolve(text, ms, roles=case.get("roles"))
        res = cache[key]
        import re
        occ = case.get("occurrence", 1)
        hits = [m.start() for m in re.finditer(r"(?<!\w)" + re.escape(case["anaphor"]) + r"(?!\w)",
                                               text)]
        if len(hits) < occ:
            raise SystemExit(f"case {case['id']}: {case['anaphor']!r} not found")
        at = hits[occ - 1]
        end = at + len(case["anaphor"])
        got = [r for r in res.references if r.start < end and at < r.end and r.confidence >= bar]
        got_name = got[0].name if got else None
        rule = case["rule"]
        row = per_rule.setdefault(rule, {"tp": 0, "fp": 0, "fn": 0, "tn": 0, "cases": 0})
        row["cases"] += 1
        gold = case.get("gold")
        if got_name is not None and gold is not None and got_name.casefold() == gold.casefold():
            row["tp"] += 1
        elif got_name is not None:
            row["fp"] += 1
            if gold is not None:
                row["fn"] += 1       # a wrong antecedent is also a miss of the right one
            misses.append({"id": case["id"], "kind": "wrong", "gold": gold, "got": got_name})
        elif gold is not None:
            row["fn"] += 1
            un = [u for u in res.unresolved if u.start < end and at < u.end]
            low = [r for r in res.references if r.start < end and at < r.end]
            why = (un[0].reason if un else
                   f"below the bar ({low[0].confidence} -> {low[0].name})" if low else
                   "not treated as a reference")
            misses.append({"id": case["id"], "kind": "missed", "gold": gold, "why": why})
        else:
            row["tn"] += 1
    total = {"tp": 0, "fp": 0, "fn": 0, "tn": 0, "cases": 0}
    for row in per_rule.values():
        for k in total:
            total[k] += row[k]
    for row in list(per_rule.values()) + [total]:
        row["precision"] = round(row["tp"] / (row["tp"] + row["fp"]), 3) if row["tp"] + row["fp"] else None
        row["recall"] = round(row["tp"] / (row["tp"] + row["fn"]), 3) if row["tp"] + row["fn"] else None
    return {"bar": bar, "per_rule": dict(sorted(per_rule.items())), "total": total,
            "misses": misses}


# ── shared: the e2e corpus through the real spotter, chunked like ingest ───────────────────────

def corpus_findings(corpus_dir=CORPUS):
    """[(doc_name, doc_text, [(chunk, found)])] — the persisted chunks of an ingested memory and
    the spotter's findings for each, exactly as the extraction worker computes them."""
    sys.path.insert(0, os.path.join(REPO, "scripts"))
    import autonomy_eval
    autonomy_eval.CORPUS = corpus_dir
    S, _home = autonomy_eval.build_memory()
    from canongraph import spotter as sp, spotter_schema as ss
    topo = S._topo()
    model = sp.model()
    schema = ss.build_schema(model, topo)
    prop_schema = ss.build_property_schema(model, topo) if ss.has_properties(topo) else None
    endpoints = ss.relationship_endpoints(topo)
    s = S._store()
    out = []
    for d in sorted(s.current_documents(), key=lambda d: d.get("title") or d["doc_id"]):
        v = s.document_versions(d["doc_id"])[-1]
        per_chunk = []
        for ch in s.document_chunks(v["document_version_id"]):
            if not (ch.get("text") or "").strip():
                continue
            per_chunk.append((ch, sp.extract(ch["text"], schema, threshold=sp.find_threshold(),
                                             endpoints=endpoints, property_schema=prop_schema)))
        out.append((d.get("title") or d["doc_id"], d.get("text") or "", d["doc_id"], per_chunk))
    return S, topo, out


def _with_coref(on: bool):
    os.environ["CG_COREF"] = "on" if on else "off"


# ── 2. spotter ─────────────────────────────────────────────────────────────────────────────────

def spotter_counts(docs, judged=None):
    from canongraph import spotter as sp, coref as C
    out = {}
    for on in (False, True):
        _with_coref(on)
        rows = []
        for name, _text, doc_id, per_chunk in docs:
            for ch, found in per_chunk:
                for p in sp.to_proposals(doc_id, ch, found):
                    c = p["change"]
                    if c["kind"] != "relationship":
                        continue
                    ctext = ch["text"]
                    base = int(ch.get("char_start") or 0)
                    ev = p["evidence"][0]
                    q = ctext[ev["char_start"] - base:ev["char_end"] - base]
                    one = len(C.sentences(q, 0, len(q))) == 1
                    named = all(C.endpoint_support(q, 0, len(q), k, None)[0]
                                for k in (c["from_key"], c["to_key"]))
                    rows.append({"doc": name, "rel": f"{c['from_key']} -{c['rel_key']}-> "
                                                     f"{c['to_key']}",
                                 "basis": p.get("_basis"),
                                 "stated_one_sentence": one and (named or p.get("_basis") == "coref"),
                                 "coref": [r.get("surface") + " = " + r.get("name")
                                           for r in p.get("_coref") or []],
                                 "quote": q if len(q) < 240 else q[:240] + "…"})
        out["on" if on else "off"] = rows
    judged = judged or {}
    via = [dict(r, label=judged.get(r["rel"])) for r in out["on"] if r["basis"] == "coref"]
    return {"relations": len(out["off"]),
            "one_sentence_before": sum(r["stated_one_sentence"] for r in out["off"]),
            "one_sentence_after": sum(r["stated_one_sentence"] for r in out["on"]),
            "via_coref": via,
            "via_coref_right": sum(1 for r in via if r["label"] == "right"),
            "via_coref_wrong": sum(1 for r in via if r["label"] == "wrong"),
            "all_after": out["on"]}


# ── 3. conductor fill ──────────────────────────────────────────────────────────────────────────

CORPORA = {"e2e": CORPUS, "anaphora": os.path.join(REPO, "tests", "eval", "coref_corpus"),
           # written blind (with its gold) AFTER the pairs prompt was fixed — scripts/pairs_eval.py
           "heldout": os.path.join(REPO, "tests", "eval", "pairs_heldout_corpus")}


def answers_path(corpus, prompt):
    return os.path.join(REPO, "tests", "eval", f"coref_fill_answers.{corpus}.{prompt}.json")


def _qkey(prompt, inputs):
    return hashlib.sha256(json.dumps([prompt, inputs], sort_keys=True).encode()).hexdigest()[:24]


def _prompt_env(prompt):
    """old = the pre-2.1 wording (names only); new = the wording that invites references."""
    os.environ["CG_COREF_PROMPT"] = "off" if prompt == "old" else "on"


def record(docs, topo, url, key, model_id, corpus, prompt):
    from canongraph import llm
    from canongraph.conductor import common, fill
    llm.set_endpoint(url, key, model_id)
    _with_coref(True)
    _prompt_env(prompt)
    answers = {}

    def ask(task, schema, prompt_text, inputs, **kw):
        inputs = list(inputs)
        d = common.ask(task, schema, prompt_text, inputs, **kw)
        answers[_qkey(prompt_text, inputs)] = ({"output": d["output"],
                                                "model_id": d.get("model_id"),
                                                "usage": d.get("usage")} if d else None)
        return d
    reports = {}
    for name, _t, doc_id, per_chunk in docs:
        _items, rep = fill.plan_document(doc_id, per_chunk, topo, ask)
        reports[name] = {k: rep[k] for k in ("asked", "relations", "properties", "dropped")}
    with open(answers_path(corpus, prompt), "w", encoding="utf-8") as fh:
        json.dump({"model_id": model_id, "prompt": prompt, "answers": answers}, fh, indent=1,
                  sort_keys=True)
    return reports


def _run(docs, topo, answers, coref_on, prompt):
    from canongraph.conductor import fill
    _with_coref(coref_on)
    _prompt_env(prompt)

    def ask(task, schema, prompt_text, inputs, **kw):
        return answers.get(_qkey(prompt_text, list(inputs)))
    rels, dropped, missing = [], {}, 0
    for name, text, doc_id, per_chunk in docs:
        items, rep = fill.plan_document(doc_id, per_chunk, topo, ask)
        missing += rep["off_schema"]
        for k, v in rep["dropped"].items():
            dropped[k] = dropped.get(k, 0) + v
        for it in items:
            c = it["change"]
            if c["kind"] != "relationship":
                continue
            ev = it["evidence"][0]
            sig = (it.get("extra") or {}).get("signals") or {}
            rels.append({"doc": name, "key": f"{c['from_key']} -{c['rel_key']}-> {c['to_key']}",
                         "basis": sig.get("basis", "named"),
                         "quote": text[ev["char_start"]:ev["char_end"]],
                         "cited": sig.get("cited")})
    return {"relations": rels, "dropped": dropped, "unanswered": missing}


def _judge(rows, labels):
    out = []
    for r in rows:
        out.append(dict(r, label=labels.get(r["key"])))
    right = sum(1 for r in out if r["label"] == "right")
    wrong = sum(1 for r in out if r["label"] == "wrong")
    return {"n": len(out), "right": right, "wrong": wrong,
            "unlabelled": [r["key"] for r in out if r["label"] is None],
            "precision": round(right / (right + wrong), 3) if right + wrong else None,
            "rows": out}


def replay(docs, topo, labels, corpus):
    """Three configurations over RECORDED model answers:
      before     old wording, names-only rule (the shipped pre-2.1 behaviour)
      rule_only  old wording, names-or-references rule (same model output as `before`)
      after      new wording (invites references), names-or-references rule"""
    fl = (labels.get("fill_labels") or {}).get(corpus) or {}
    out = {}
    for cfg, prompt, on in (("before", "old", False), ("rule_only", "old", True),
                            ("after", "new", True)):
        path = answers_path(corpus, prompt)
        if not os.path.exists(path):
            continue
        rec = json.load(open(path, encoding="utf-8"))
        got = _run(docs, topo, rec["answers"], on, prompt)
        j = _judge(got["relations"], fl)
        out[cfg] = {"model_id": rec.get("model_id"), "relations": j["n"],
                    "right": j["right"], "wrong": j["wrong"], "precision": j["precision"],
                    "unlabelled": j["unlabelled"], "via_coref": sum(
                        1 for r in got["relations"] if r["basis"] == "coref"),
                    "dropped": got["dropped"], "unanswered": got["unanswered"],
                    "rows": j["rows"]}
    if "before" in out:
        before = {r["key"] for r in out["before"]["rows"]}
        for cfg in ("rule_only", "after"):
            if cfg in out:
                new = [r for r in out[cfg]["rows"] if r["key"] not in before]
                right = sum(1 for r in new if r["label"] == "right")
                wrong = sum(1 for r in new if r["label"] == "wrong")
                out[cfg]["new"] = {"n": len(new), "right": right, "wrong": wrong,
                                   "precision": round(right / (right + wrong), 3)
                                   if right + wrong else None}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--record", nargs=3, metavar=("URL", "KEY", "MODEL_ID"))
    ap.add_argument("--prompt", choices=("old", "new"), default="new",
                    help="the fill wording to RECORD with")
    ap.add_argument("--corpus", choices=sorted(CORPORA), default="e2e")
    ap.add_argument("--json")
    ap.add_argument("--rules-only", action="store_true")
    a = ap.parse_args()
    labels = json.load(open(LABELS, encoding="utf-8"))
    result = {"resolution": resolution(labels),
              "resolution_heldout": resolution(labels, key="heldout")}
    if not a.rules_only:
        _S, topo, docs = corpus_findings(CORPORA[a.corpus])
        if a.record:
            result["recorded"] = record(docs, topo, *a.record, corpus=a.corpus, prompt=a.prompt)
        result["spotter"] = spotter_counts(docs, (labels.get("spotter_labels") or {}).get(a.corpus)
                                           or {})
        result["fill"] = replay(docs, topo, labels, a.corpus)
    print(json.dumps(result, indent=1, default=str))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=1, default=str)


if __name__ == "__main__":
    main()
