"""Relationship score: can an AI see how documents relate, on a memory built from the test set?

    python scripts/eval/relset/rel_score.py --home EVALHOME --root SETDIR --split dev [--json out.json]

EVALHOME holds one memory per world. Refuses ~/.canongraph. No model, no cost. Answer quality needs
agent runs and a judge; this measures what the tools put in front of the agent.

  questions  one search per gold question: were all the documents it needs in the reply, and the
             figures it needs, and how big was the reply (characters / 4, an estimate)
  relations  are the relation's documents tied, and tied in the same way for decoys, which should
             not be. strict = one recorded relationship has evidence in both documents. loose = they
             share a specific name (one found in under half the documents). Loose alone is weak: it
             is why decoys are counted beside it.
  names      does each alias reach the same entity as the canonical name. Role words ("the Borrower")
             are counted apart: they only mean something inside one document.
  conflicts  planted disagreements on the Conflicts page, split into plain and hidden, and how many
             open conflicts are not planted (false alarms). Matched on values; a value in words
             (2026-11-09) also needs the same two documents and the words as stated.

A relation chained through three or more documents counts as tied only if every step is.
"""
from __future__ import annotations

import argparse
import collections
import glob
import itertools
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))

NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def values(text) -> list:
    return [float(x.replace(",", "")) for x in NUMBER.findall(str(text or ""))]


def first_value(text):
    v = values(text)
    return v[0] if v else None


def scales(v: float) -> list:
    return [v, v * 1e3, v * 1e6, v / 1e3, v / 1e6]


def same_value(a, b) -> bool:
    return a is not None and b is not None and any(abs(x - b) <= max(abs(b) * .006, .051) for x in scales(a))


def connected(docs, ties) -> bool:
    """Every document reachable from the first through tied pairs."""
    seen, todo = {docs[0]}, [docs[0]]
    while todo:
        d = todo.pop()
        for o in docs:
            if o not in seen and frozenset((d, o)) in ties:
                seen.add(o)
                todo.append(o)
    return len(seen) == len(docs)


def doc_ties(s, doc_file) -> tuple:
    """(strict, loose): sets of frozenset({file, file})."""
    strict, loose = set(), set()
    n_docs = max(1, len(doc_file))
    groups = collections.defaultdict(set)
    for r in s.query("SELECT rel_key, from_entity_id, to_entity_id, doc_id FROM assertion_evidence "
                     "WHERE rel_key IS NOT NULL"):   # a row without one is evidence for a property, not a tie
        f = doc_file.get(r["doc_id"])
        if f:
            groups[r["rel_key"], r["from_entity_id"], r["to_entity_id"]].add(f)
    for files in groups.values():
        strict |= {frozenset(p) for p in itertools.combinations(sorted(files), 2)}
    by_entity = collections.defaultdict(set)
    for r in s.query("SELECT DISTINCT entity_id, doc_id FROM mention"):
        f = doc_file.get(r["doc_id"])
        if f:
            by_entity[r["entity_id"]].add(f)
    for files in by_entity.values():
        if 2 <= len(files) < n_docs / 2:
            loose |= {frozenset(p) for p in itertools.combinations(sorted(files), 2)}
    return strict, loose | strict


def score_questions(gold, doc_file):
    from canongraph import slim
    rows = []
    for q in gold["questions"]:
        txt = slim.search(q["question"])
        need = q.get("must_cite") or []
        seen = [d for d in need if d in txt]
        nums = q.get("numbers") or []
        got = [n for n in nums if str(n) in txt]
        rows.append({"id": q["id"], "relation": q.get("relation"), "docs_needed": len(need), "docs_shown": len(seen),
                     "all_docs": len(seen) == len(need), "numbers": len(nums), "numbers_shown": len(got),
                     "tokens": len(txt) // 4})
    n = max(1, len(rows))
    return {"questions": len(rows), "all_docs": sum(r["all_docs"] for r in rows),
            "docs_shown": sum(r["docs_shown"] for r in rows), "docs_needed": sum(r["docs_needed"] for r in rows),
            "numbers_shown": sum(r["numbers_shown"] for r in rows), "numbers": sum(r["numbers"] for r in rows),
            "avg_tokens": round(sum(r["tokens"] for r in rows) / n), "rows": rows}


def score_relations(gold, strict, loose):
    rows = [{"id": r["id"], "kind": r["kind"], "difficulty": r["difficulty"], "docs": len(r["docs"]),
             "strict": connected(r["docs"], strict), "loose": connected(r["docs"], loose)} for r in gold["relations"]]
    decoys = [{"id": d["id"], "strict": connected(d["docs"], strict), "loose": connected(d["docs"], loose)}
              for d in gold["decoys"]]

    def roll(key):
        out = collections.defaultdict(collections.Counter)
        for r in rows:
            out[r[key]]["n"] += 1
            out[r[key]]["strict"] += r["strict"]
            out[r[key]]["loose"] += r["loose"]
        return {k: dict(v) for k, v in sorted(out.items())}
    return {"relations": len(rows), "strict": sum(r["strict"] for r in rows), "loose": sum(r["loose"] for r in rows),
            "by_kind": roll("kind"), "by_difficulty": roll("difficulty"), "decoys": len(decoys),
            "decoys_strict": sum(d["strict"] for d in decoys), "decoys_loose": sum(d["loose"] for d in decoys),
            "rows": rows, "decoy_rows": decoys}


def score_names(gold, s):
    from canongraph import glossary, slim
    tally = collections.Counter()
    rows = []
    known = glossary.get(s)
    for g in gold.get("names") or []:
        a, _ = slim._find_entity(s, g["canonical"])
        for alias in g.get("aliases") or []:
            kind = "role" if alias.casefold().startswith("the ") else "name"
            b, _ = slim._find_entity(s, alias)
            ga, gb = known.within(g["canonical"]), known.within(alias)
            ok = bool(a and b and a["entity_id"] == b["entity_id"]) or (ga is not None and ga is gb)
            tally[kind] += 1
            tally[kind + "_same"] += ok
            rows.append({"canonical": g["canonical"], "alias": alias, "kind": kind, "same": ok, "canonical_found": bool(a)})
    return {**tally, "rows": rows}


def score_conflicts(gold, S):
    from canongraph.conflicts import service as CS
    idx = CS.index(S) or {}
    every = idx.get("conflicts", [])
    genuine = [c for c in every if c.get("verdict") == "conflict" and c.get("status") == "open"]

    def side_values(c):
        return [v for x in c.get("sides") or [] for v in values(x.get("value"))]

    def said(c, v):
        w = re.sub(r"\s+", " ", str(v or "")).strip().casefold()
        return bool(w) and any(w in re.sub(r"\s+", " ", str(x.get("value") or "")).casefold()
                               for x in c.get("sides") or [])

    def hit(c, g):
        a, b = first_value(g["value_a"]), first_value(g["value_b"])
        vs = side_values(c)
        if any(same_value(x, a) for x in vs) and any(same_value(x, b) for x in vs):
            return True
        # a value in words ("about a quarter", "three weeks"): the same two documents, and each
        # side's words as stated
        docs = {os.path.basename(str(x.get("doc_id") or "")) for x in c.get("sides") or []}
        return (a is None or b is None) and docs == {g["doc_a"], g["doc_b"]} and \
            all(said(c, v) if first_value(v) is None else any(same_value(x, first_value(v)) for x in vs)
                for v in (g["value_a"], g["value_b"]))

    rows, matched = [], set()
    for g in gold["conflicts"]:
        hits = [c for c in genuine if hit(c, g)]
        seen = [c for c in every if hit(c, g)]
        matched |= {id(c) for c in hits}
        rows.append({"id": g["id"], "hidden": g["hidden"], "result": "found" if hits else ("set_aside" if seen else "missing")})
    plain = [r for r in rows if not r["hidden"]]
    hidden = [r for r in rows if r["hidden"]]
    return {"planted": len(rows), "found": sum(r["result"] == "found" for r in rows),
            "plain": len(plain), "plain_found": sum(r["result"] == "found" for r in plain),
            "hidden": len(hidden), "hidden_found": sum(r["result"] == "found" for r in hidden),
            "set_aside": sum(r["result"] == "set_aside" for r in rows),
            "open_genuine": len(genuine), "false_alarms": sum(id(c) not in matched for c in genuine), "rows": rows}


TOTALS = {"questions": ("questions", "all_docs", "docs_shown", "docs_needed", "numbers_shown", "numbers"),
          "relations": ("relations", "strict", "loose", "decoys", "decoys_strict", "decoys_loose"),
          "names": ("name", "name_same", "role", "role_same"),
          "conflicts": ("planted", "found", "plain", "plain_found", "hidden", "hidden_found", "set_aside",
                        "open_genuine", "false_alarms")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", required=True)
    ap.add_argument("--root", required=True)
    ap.add_argument("--split", required=True, choices=["dev", "sealed"])
    ap.add_argument("--json")
    ap.add_argument("--no-questions", action="store_true", help="skip the searches, which load the embedder")
    a = ap.parse_args()
    home = os.path.realpath(a.home)
    if home.startswith(os.path.realpath(os.path.expanduser("~/.canongraph"))):
        raise SystemExit("EVALHOME must be an eval copy, never ~/.canongraph")
    os.environ["CANONGRAPH_HOME"] = home
    os.environ["CG_QUESTION_LOG"] = "off"
    os.environ["CG_ANSWER_CACHE"] = "off"
    os.environ.setdefault("CG_ONNX_THREADS", "2")
    from canongraph import profile as P
    import canongraph.server as S
    report = {}
    for gp in sorted(glob.glob(os.path.join(a.root, a.split, "*", "gold.json"))):
        gold = json.load(open(gp, encoding="utf-8"))
        name = os.path.basename(os.path.dirname(gp))
        P.set_active_profile(name)
        S._reset_backend()
        s = S._store()
        known = {d["file"] for d in gold["docs"]}
        doc_file = {}
        for d in s.query("SELECT doc_id, source FROM document"):
            f = os.path.basename(str(d["source"] or d["doc_id"]))
            if f in known:
                doc_file[d["doc_id"]] = f
        strict, loose = doc_ties(s, doc_file)
        report[name] = {"documents": len(doc_file), "entities": len(s.query("SELECT entity_id FROM entity")),
                        "edges": len(s.current_relationships()), "doc_pairs_strict": len(strict),
                        "doc_pairs_loose": len(loose), "relations": score_relations(gold, strict, loose),
                        "names": score_names(gold, s), "conflicts": score_conflicts(gold, S)}
        if not a.no_questions:
            report[name]["questions"] = score_questions(gold, doc_file)
    total = {}
    for part, keys in TOTALS.items():
        have = [r[part] for r in report.values() if part in r]
        if have:
            total[part] = {k: sum(h.get(k, 0) for h in have) for k in keys}
    print(json.dumps({"total": total}, indent=1))
    if a.json:
        json.dump({"total": total, "worlds": report}, open(a.json, "w"), indent=1, default=str)


if __name__ == "__main__":
    main()
