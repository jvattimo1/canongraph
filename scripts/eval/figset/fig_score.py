"""Memory score: from gold cells through figures to conflicts, on a memory built from the test set.

    python scripts/eval/figset/fig_score.py --home EVALHOME --root SETDIR --split dev [--json out.json]

EVALHOME holds one memory per world. Refuses ~/.canongraph and writes nothing to the memory.

  figures    of the planted cells, how many became a claim with the right company, measure and
             period, and whether the number is right once its scale is applied
  wrong      claims about a planted measure whose number matches nothing that document says, or
             that match only with the scale ignored
  conflicts  planted pairs on the Conflicts page, how many open issues are not planted (false
             alarms), and which decoys were raised
  tokens     for each planted value, one agent search: was the number in the reply, and how big
             was the reply (characters / 4, an estimate of tokens, not a tokenizer count)
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.environ.get("CG_SCORE_REPO") or REPO)

ASPECTS = {
    "revenue": {"revenue"},
    "gross_profit": {"gross_profit"},
    "gross_margin": {"gross_margin", "gross_margin_pct", "margin"},
    "ebitda": {"ebitda", "ebitda_reported"},
    "adj_ebitda": {"ebitda_adjusted", "adj_ebitda", "adjusted_ebitda"},
    "capex": {"capex", "capital_expenditures"},
    "cash": {"cash"},
    "customers": {"customers", "customer_count"},
    "nrr": {"nrr", "net_revenue_retention"},
    "headcount": {"headcount", "fte", "ftes"},
    "seg_a": {"revenue"}, "seg_b": {"revenue"},
}
PERIOD = {"FY22": "2022", "FY23": "2023", "FY24": "2024", "LTM": "2025-03", "FY25B": "2025"}


def aspect_of(c) -> str:
    return str(c.get("aspect") or "").replace("prop:", "")


def num(c):
    return float((c.get("value") or {}).get("value"))


def close(a, b, rel=.006):
    return abs(a - b) <= max(abs(b) * rel, .051)


def scaled(gold, c):
    """Is this claim the gold cell's number? ('right' with its scale applied, 'noscale' without.)"""
    v = num(c)
    # compare at the precision the document showed: "$3.1 million" is a right 3,057,000
    shown = round(gold["value"] / 1e6, 1) * 1e6 if gold.get("scale") == "m" else gold["value"]
    if close(v, gold["value"]) or close(v, shown):
        return "right"
    if gold["unit"] == "usd" and gold.get("scale") in ("k", "m"):
        k = {"k": 1e3, "m": 1e6}[gold["scale"]]
        if close(v * k, gold["value"]) or close(v * k, shown):
            return "noscale"
    return None


def period_ok(gold, c) -> bool:
    sc = c.get("scope") or {}
    return PERIOD[gold["period"]] in str(sc.get("period") or "")


def score_figures(gold, claims, doc_file):
    names = {gold["short"].casefold(), gold["company"].casefold(), gold["alias"].casefold()}
    by = collections.defaultdict(list)
    for c in claims:
        by[doc_file.get(c.get("doc_id")), aspect_of(c)].append(c)
    rows = []
    for g in gold["cells"]:
        cands = [c for a in ASPECTS[g["metric"]] for c in by[g["file"], a]]
        best = {"claimed": False, "value": False, "period": False, "company": False, "noscale": False}
        for c in cands:
            s = scaled(g, c)
            if s is None:
                continue
            best["claimed"] = True
            best["noscale"] = best["noscale"] or s == "noscale"
            if s == "right":
                best["value"] = True
                if period_ok(g, c):
                    best["period"] = True
                    ent = str(c.get("entity") or "").casefold()
                    want = {g["company"].casefold()} if g["company"].casefold() not in names else names
                    if ent in want or any(ent in n or n in ent for n in want):
                        best["company"] = True
        rows.append({**{k: g[k] for k in ("doc", "metric", "period", "style", "unit_at", "prose", "shown")}, **best})
    n = len(rows)
    sum_ = {"cells": n, **{k: sum(r[k] for r in rows) for k in ("claimed", "noscale", "value", "period", "company")}}
    # a claim about a planted measure that no cell in its document explains
    wrong = 0
    noscale = 0
    examples = []
    want_asp = {a for s in ASPECTS.values() for a in s}
    for c in claims:
        if aspect_of(c) not in want_asp:
            continue
        cells = [g for g in gold["cells"] if g["file"] == doc_file.get(c.get("doc_id"))
                 and aspect_of(c) in ASPECTS[g["metric"]]]
        ss = [scaled(g, c) for g in cells]
        if "right" in ss:
            continue
        if "noscale" in ss:
            noscale += 1
        else:
            wrong += 1
            if len(examples) < 6:
                examples.append(f"{c.get('source_kind')}:{aspect_of(c)}={c.get('value_text')} <- {str(c.get('quote'))[:70]}")
    sum_.update(claims=len(claims), wrong_number=wrong, wrong_scale=noscale, wrong_examples=examples)
    return rows, sum_


def side_values(c, CS=None):
    from canongraph.conflicts.normalize import parse_number
    out = []
    for s in c.get("sides") or []:
        p = parse_number(str(s.get("value") or ""))
        if p and isinstance(p.get("value"), (int, float)):
            out.append(float(p["value"]))
    return out


def loose(x, v):
    """x is v in some scale, or v as a document shows it to one decimal in millions."""
    return any(close(x * k, v, .012) or close(x * k, round(v / 1e6, 1) * 1e6, .002) for k in (1, 1e3, 1e6))


def score_conflicts(gold, S):
    from canongraph.conflicts import issues as IS, service as CS
    idx = CS.index(S) or {}
    every = [c for c in idx.get("conflicts", [])]
    genuine = [c for c in every if c.get("verdict") == "conflict" and c.get("status") == "open"]

    def pair(c, a, b):
        vs = side_values(c)
        return any(loose(x, a) for x in vs) and any(loose(x, b) for x in vs)

    found = []
    matched = set()
    for g in gold["conflicts"]:
        hits = [c for c in genuine if pair(c, g["keep_value"], g["other_value"])]
        anyf = [c for c in every if pair(c, g["keep_value"], g["other_value"])]
        found.append({"id": g["id"], "metric": g["metric"], "period": g["period"], "note": g["note"],
                      "result": "found" if hits else ("set_aside" if anyf else "missing"),
                      "klass": (anyf[0].get("klass") if anyf and not hits else None)})
        matched |= {id(c) for c in hits}
    alarms = [c for c in genuine if id(c) not in matched]
    decoys = [d["id"] for d in gold["decoys"] if any(pair(c, d["a"], d["b"]) for c in genuine)]
    return {"planted": len(found), "found": sum(r["result"] == "found" for r in found),
            "set_aside": sum(r["result"] == "set_aside" for r in found), "detail": found,
            "open_genuine": len(genuine), "false_alarms": len(alarms), "decoys_raised": decoys,
            "alarm_examples": [f"{c.get('entity')} {c.get('aspect')} {[str(s.get('value'))[:14] for s in c.get('sides', [])][:3]}"
                               for c in alarms[:6]],
            "page_open": IS.issues(S, "open", 300).get("open")}


def score_tokens(gold):
    from canongraph import slim
    rows = []
    for g in gold["conflicts"]:
        for doc, v in ((g["keep_doc"], g["keep_value"]), (g["other_doc"], g["other_value"])):
            cell = next((c for c in gold["cells"] if c["doc"] == doc and c["metric"] == g["metric"]
                         and c["period"] == g["period"]), None)
            if cell is None:
                continue
            q = f"{gold['short']} {cell['label']} {cell['period_label']}"
            txt = slim.search(q)
            rows.append({"q": q, "shown": cell["shown"], "hit": cell["shown"] in txt, "tokens": len(txt) // 4})
    return {"lookups": len(rows), "value_in_reply": sum(r["hit"] for r in rows),
            "avg_tokens": round(sum(r["tokens"] for r in rows) / max(1, len(rows))), "rows": rows}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", required=True)
    ap.add_argument("--root", required=True)
    ap.add_argument("--split", required=True, choices=["dev", "heldout", "exam2", "exam3"])
    ap.add_argument("--json")
    a = ap.parse_args()
    home = os.path.realpath(a.home)
    if home.startswith(os.path.realpath(os.path.expanduser("~/.canongraph"))):
        raise SystemExit("EVALHOME must be an eval copy, never ~/.canongraph")
    os.environ["CANONGRAPH_HOME"] = home
    os.environ.setdefault("CG_ONNX_THREADS", "2")
    from canongraph import profile as P
    import canongraph.server as S
    from canongraph.conflicts import claims as C
    report = {}
    for gp in sorted(glob.glob(os.path.join(a.root, a.split, "*", "gold.json"))):
        gold = json.load(open(gp, encoding="utf-8"))
        P.set_active_profile(gold["world"])
        S._reset_backend()
        corpus = C.Corpus(S)
        claims = C.all_claims(S, corpus)
        doc_file = {k: os.path.basename(str(v.get("source") or "")) for k, v in corpus.docs.items()}
        rows, fig = score_figures(gold, claims, doc_file)
        fig["by_source"] = dict(collections.Counter(c["source_kind"] for c in claims))
        report[gold["world"]] = {"figures": fig, "rows": rows, "conflicts": score_conflicts(gold, S),
                                 "tokens": score_tokens(gold),
                                 "company_entities": sorted({str(c.get("entity")) for c in claims})[:12]}
    tot = collections.Counter()
    for r in report.values():
        for k in ("cells", "claimed", "value", "period", "company", "wrong_number", "wrong_scale"):
            tot[k] += r["figures"][k]
        for k in ("planted", "found", "set_aside", "false_alarms"):
            tot[k] += r["conflicts"][k]
        tot["lookups"] += r["tokens"]["lookups"]
        tot["value_in_reply"] += r["tokens"]["value_in_reply"]
        tot["token_sum"] += r["tokens"]["avg_tokens"] * r["tokens"]["lookups"]
    tot["avg_tokens"] = round(tot.pop("token_sum") / max(1, tot["lookups"]))
    print(json.dumps({"total": tot, **{w: {k: v for k, v in r.items() if k != "rows"} for w, r in report.items()}}, indent=1, default=str))
    if a.json:
        json.dump({"total": tot, "worlds": report}, open(a.json, "w"), indent=1, default=str)


if __name__ == "__main__":
    main()
