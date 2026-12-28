"""Answer scorer (real-use evaluation): ask a built memory the questions an analyst asks, the way
Claude does over MCP, and grade the answers.

    python scripts/eval/qa_eval.py run   --home EVAL_HOME --qa qa.yaml --out DIR
                                         [--model sonnet] [--grader-model opus] [--only id,id]
                                         [--limit N] [--fresh] [--profile NAME]
    python scripts/eval/qa_eval.py score --qa qa.yaml --out DIR      # re-grade saved answers
    python scripts/eval/qa_eval.py check --qa qa.yaml                # validate the question file

Each question goes to `claude -p` (default model sonnet) with ONLY the CanonGraph MCP server,
started against EVAL_HOME (never ~/.canongraph) and limited to its read-only tools (search,
describe_entity, observations, observation_at, answer, context_pack, neighbors, tables, ...).
Built-in tools, user settings, hooks and plugins are off. The reply ends with a JSON block:
answer, value (base units), unit, period, citations [{document, locator, quote}], not_found.

QUESTION FILE (YAML list; lives OUTSIDE the repo for real data):
  - id: arr_q4                      unique
    category: arr_revenue           free text; the scorecard groups by it
    kind: numeric | entity | qualitative
    question: "..."
    answer:                         numeric: value in base units (e.g. 55600000, 12 for 12%)
      value: 55600000
      unit: USD | pct | count | ...
      period: "2026-03"             informative
      tolerance: 0.02               relative (default 0.02); `abs_tolerance` for small counts
      accept: [55000000, 56000000]  other values that count as right (e.g. a rounded figure)
    must_mention: [[Name, alias], ...]   entity: names the answer must contain
    min_mentions: 2                 entity: how many of must_mention (default all)
    key_points: ["...", ...]        qualitative: points a right answer makes
    min_points: 2                   qualitative: how many (default ceil(60%))
    citations:                      >= 1 gold source; a citation "hits" when the answer cites any
      - {file: "<basename>", loc: "p.12" | "Sheet!B7", quote: "..."}
    alt_files: ["<basename>"]       other documents that also state the answer (count as hits)

GRADES (per question)
  correct        numeric: the JSON `value` (scaled by its unit) within tolerance of the gold value
                 or an accepted value — when `value` is null, a number in the answer text counts;
                 entity: enough must_mention names present; qualitative: graded by --grader-model
                 against key_points (enough covered, no contradiction).
  cited          the answer cites a gold source (file name match on the document it names).
  cited_correct  correct AND cited.
  hallucination  numeric: a wrong value that appears nowhere in what the tools returned, or a
                 cited document the tools never returned; qualitative: the grader found a material
                 claim neither in the gold nor in the retrieved evidence.
  abstained      not_found, or no value given.
Scorecard: accuracy, cited accuracy, hallucination and abstention rates — overall, per category
and per kind — each with a 95% Wilson interval. Writes DIR/results.jsonl, DIR/scorecard.json and
DIR/scorecard.md. Holds no client content.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import math
import os
import re
import sys
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import headless as H  # noqa: E402

ANSWER_SYSTEM = """You are a private-equity diligence analyst answering from a document memory.
Use ONLY the CanonGraph memory tools (search, describe_entity, observations, observation_at,
answer, context_pack, neighbors, tables, get_document, ...). Resolve the entities named, retrieve
broadly, read the passages or table cells that state the figure, and verify every figure against
its source before you use it. Prefer the most recent document unless the question names a date or
version. Never use outside knowledge; if the memory does not say, say so.

End your reply with ONE fenced ```json block:
{"answer": "<1-4 sentence answer with the figure(s) and period>",
 "value": <the single headline number in BASE units (e.g. 55600000 for $55.6M, 12 for 12%, 216 for 216 people) or null>,
 "unit": "<USD | GBP | pct | count | ... >",
 "period": "<the date/period the figure is for, or null>",
 "citations": [{"document": "<exact document name as the tool returned it>", "locator": "<page / sheet!cell / section>", "quote": "<short verbatim quote>"}],
 "not_found": <true if the memory does not contain the answer>}"""

GRADER_SYSTEM = """You grade an analyst's answer against a gold answer for a diligence question.
Be strict and literal. You are given: the question, the gold key points, the analyst's answer, and
the evidence the analyst's tools returned. For each key point decide if the answer states it (same
meaning; figures must match within rounding). Flag `contradiction` if the answer states something
that conflicts with a key point. List `unsupported_claims`: material factual claims in the answer
that are in NEITHER the gold key points NOR the evidence (fabrications), not paraphrase or
reasonable synthesis. Reply with ONLY a JSON object:
{"points": [{"point": "<key point>", "covered": true|false}], "contradiction": true|false,
 "unsupported_claims": ["..."], "note": "<one line>"}"""

GRADER_EVIDENCE_CHARS = 120000
STOP = {"with", "from", "that", "this", "were", "have", "been", "their", "which", "into", "over",
        "than", "also", "only", "they", "there", "these", "those", "about", "after", "before"}

SCALE = {"k": 1e3, "thousand": 1e3, "m": 1e6, "mn": 1e6, "mm": 1e6, "million": 1e6, "millions": 1e6,
         "bn": 1e9, "b": 1e9, "billion": 1e9}


# ── number handling ───────────────────────────────────────────────────────────────────────────
NUM_RE = re.compile(r"(?<![\w.])[-−]?[$£€]?\s?(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*"
                    r"(k|thousand|mn|mm|m|million|millions|bn|b|billion)?\b(\s*%)?", re.I)


def parse_numbers(text: str) -> List[float]:
    """Every number in `text`, with k/m/bn scale applied (both scaled and raw are returned)."""
    out: List[float] = []
    for m in NUM_RE.finditer(text or ""):
        try:
            v = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        sc = (m.group(2) or "").lower()
        out.append(v * SCALE[sc] if sc else v)
        if sc:
            out.append(v)
    return out


def unit_scale(unit: Any) -> float:
    u = str(unit or "").lower()
    for word, f in (("billion", 1e9), ("bn", 1e9), ("million", 1e6), ("mn", 1e6), ("$m", 1e6),
                    ("usdm", 1e6), ("thousand", 1e3), ("$k", 1e3), ("usdk", 1e3), ("'000", 1e3), ("000s", 1e3)):
        if word in u.replace(" ", ""):
            return f
    return 1.0


def as_float(v: Any) -> Optional[float]:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    nums = parse_numbers(str(v))
    return nums[0] if nums else None


def close(a: float, b: float, rel: float, absol: float = 0.0) -> bool:
    return abs(a - b) <= max(abs(b) * rel, absol, 1e-9)


def numeric_targets(q: Dict[str, Any]) -> List[float]:
    a = q.get("answer") or {}
    vals = [a.get("value")] + list(a.get("accept") or [])
    return [float(v) for v in vals if isinstance(v, (int, float)) and not isinstance(v, bool)]


def matches_any(cands: List[float], targets: List[float], rel: float, absol: float) -> bool:
    return any(close(c, t, rel, absol) for c in cands for t in targets)


def supported_by(claim: Any, evidence: str, share: float = 0.7) -> bool:
    """True when >= `share` of the claim's content words (and every number in it) occur in `evidence`."""
    ev = evidence.casefold()
    words = [w for w in re.findall(r"[a-z0-9][a-z0-9&.\-]{3,}", re.sub(r"['’]s\b", "", str(claim).casefold())) if w not in STOP]
    if not words:
        return False
    ev_nums = parse_numbers(evidence)
    nums = parse_numbers(str(claim))
    if nums and not all(any(close(n, e, 0.005) for e in ev_nums) for n in nums):
        return False
    return sum(1 for w in words if w.strip(".-") in ev) >= share * len(words)


# ── document-name matching ────────────────────────────────────────────────────────────────────
def fold_doc(s: Any) -> str:
    s = os.path.basename(str(s or "")).casefold()
    s = re.sub(r"\.(pdf|docx?|xlsx?|pptx?|txt|md|csv|html?)$", "", s)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def doc_prefix(s: Any) -> Optional[str]:
    m = re.match(r"\s*(\d+(?:\.\d+){2,})[_ ]", os.path.basename(str(s or "")))
    return m.group(1) if m else None


def same_doc(cited: Any, gold: Any) -> bool:
    c, g = fold_doc(cited), fold_doc(gold)
    if not c or not g:
        return False
    if c == g or (len(c) >= 12 and c in g) or (len(g) >= 12 and g in c):
        return True
    pc, pg = doc_prefix(cited), doc_prefix(gold)
    return bool(pc and pg and pc == pg)


# ── grading ───────────────────────────────────────────────────────────────────────────────────
def _reply(rec: Dict[str, Any]) -> Dict[str, Any]:
    j = H.extract_json(rec.get("text") or "")
    return j if isinstance(j, dict) else {}


def grade(q: Dict[str, Any], rec: Dict[str, Any], grader_model: str, cache: Dict[str, Any]) -> Dict[str, Any]:
    rep = _reply(rec)
    answer_text = str(rep.get("answer") or rec.get("text") or "")
    evidence = "\n".join(rec.get("tool_results") or [])
    ev_nums = parse_numbers(evidence)
    cits = rep.get("citations") if isinstance(rep.get("citations"), list) else []
    cited_docs = [c.get("document") for c in cits if isinstance(c, dict) and c.get("document")]
    gold_docs = [c.get("file") for c in (q.get("citations") or []) if c.get("file")] + list(q.get("alt_files") or [])
    cited = any(same_doc(c, g) for c in cited_docs for g in gold_docs)
    ev_fold = re.sub(r"[^a-z0-9]+", " ", evidence.casefold())
    ghost_cites = [c for c in cited_docs if fold_doc(c) and fold_doc(c) not in ev_fold]
    not_found = bool(rep.get("not_found"))
    kind = q.get("kind", "numeric")
    g: Dict[str, Any] = {"id": q["id"], "category": q.get("category", "other"), "kind": kind,
                         "cited": cited, "cited_docs": cited_docs, "ghost_citations": len(ghost_cites),
                         "parsed": bool(rep), "error": rec.get("error"),
                         "seconds": rec.get("seconds"), "cost_usd": rec.get("cost_usd"),
                         "tool_calls": len(rec.get("tool_calls") or [])}
    if kind == "numeric":
        a = q.get("answer") or {}
        rel = float(a.get("tolerance", 0.02))
        absol = float(a.get("abs_tolerance", 0.0))
        targets = numeric_targets(q)
        v = as_float(rep.get("value"))
        cands: List[float] = []
        if v is not None:
            cands = [v, v * unit_scale(rep.get("unit"))]
        else:
            cands = parse_numbers(answer_text)
        correct = matches_any(cands, targets, rel, absol)
        abstained = not_found or (v is None and not cands)
        wrong_given = (not correct) and not abstained
        in_evidence = bool(cands) and matches_any(cands[:2] if v is not None else cands, ev_nums, 0.005, 0.0)
        g.update(correct=correct, abstained=abstained, value=v,
                 hallucination=bool((wrong_given and not in_evidence) or ghost_cites),
                 misread=bool(wrong_given and in_evidence))
    elif kind == "entity":
        groups = q.get("must_mention") or []
        low = answer_text.casefold() + " " + json.dumps(rep.get("answer", "")).casefold()
        hit = sum(1 for grp in groups
                  if any(str(n).casefold() in low for n in (grp if isinstance(grp, list) else [grp])))
        need = int(q.get("min_mentions") or len(groups))
        abstained = not_found and hit == 0
        g.update(correct=hit >= need, mentions=f"{hit}/{len(groups)}", abstained=abstained,
                 hallucination=bool(ghost_cites))
    else:
        points = q.get("key_points") or []
        need = int(q.get("min_points") or math.ceil(0.6 * len(points)))
        key = json.dumps([q["id"], answer_text, points], sort_keys=True)
        verdict = cache.get(key)
        if verdict is None:
            prompt = (f"QUESTION: {q['question']}\n\nGOLD KEY POINTS:\n" +
                      "\n".join(f"- {p}" for p in points) +
                      f"\n\nANALYST ANSWER:\n{answer_text}\n\nEVIDENCE THE TOOLS RETURNED (truncated):\n"
                      f"{evidence[:GRADER_EVIDENCE_CHARS]}")
            r = H.run_claude(prompt, model=grader_model, system=GRADER_SYSTEM, timeout=300)
            verdict = H.extract_json(r.get("text") or "") or {}
            if verdict:
                cache[key] = verdict
        pts = verdict.get("points") if isinstance(verdict, dict) else None
        covered = sum(1 for p in (pts or []) if isinstance(p, dict) and p.get("covered"))
        contra = bool(isinstance(verdict, dict) and verdict.get("contradiction"))
        unsup = list(verdict.get("unsupported_claims") or []) if isinstance(verdict, dict) else []
        # the grader may see truncated evidence: a claim whose content words are all in the FULL
        # evidence is supported, not a fabrication
        unsup = [c for c in unsup if not supported_by(c, evidence)]
        g.update(correct=bool(pts) and covered >= need and not contra, points=f"{covered}/{len(points)}",
                 abstained=not_found and covered == 0, contradiction=contra,
                 hallucination=bool(unsup or ghost_cites), unsupported=len(unsup),
                 graded=bool(pts))
    g["cited_correct"] = bool(g["correct"] and cited)
    return g


def scorecard(grades: List[Dict[str, Any]], meta: Dict[str, Any]) -> Dict[str, Any]:
    def block(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
        n = len(rows)
        return {"n": n,
                "accuracy": H.rate(sum(r["correct"] for r in rows), n),
                "cited_accuracy": H.rate(sum(r["cited_correct"] for r in rows), n),
                "citation_hit": H.rate(sum(r["cited"] for r in rows), n),
                "hallucination": H.rate(sum(bool(r.get("hallucination")) for r in rows), n),
                "abstained": H.rate(sum(bool(r.get("abstained")) for r in rows), n)}
    by_cat: Dict[str, List] = collections.defaultdict(list)
    by_kind: Dict[str, List] = collections.defaultdict(list)
    for r in grades:
        by_cat[r["category"]].append(r)
        by_kind[r["kind"]].append(r)
    secs = [r["seconds"] for r in grades if r.get("seconds")]
    cost = [r["cost_usd"] for r in grades if r.get("cost_usd")]
    return {"meta": meta, "overall": block(grades),
            "by_category": {k: block(v) for k, v in sorted(by_cat.items())},
            "by_kind": {k: block(v) for k, v in sorted(by_kind.items())},
            "errors": sum(1 for r in grades if r.get("error")),
            "unparsed": sum(1 for r in grades if not r.get("parsed")),
            "mean_seconds": round(sum(secs) / len(secs), 1) if secs else None,
            "total_cost_usd": round(sum(cost), 2) if cost else None,
            "questions": grades}


def _fmt(rt: Dict[str, Any]) -> str:
    if not rt["n"]:
        return "—"
    lo, hi = rt["ci95"]
    return f"{rt['rate']:.0%} ({rt['k']}/{rt['n']}; {lo:.0%}–{hi:.0%})"


def markdown(sc: Dict[str, Any]) -> str:
    L = [f"# Q&A scorecard — {sc['meta'].get('date', '')}", "",
         f"Memory: `{sc['meta'].get('home_name', '?')}` · answer model {sc['meta'].get('model')} · "
         f"grader {sc['meta'].get('grader_model')} · questions {sc['overall']['n']} · "
         f"errors {sc['errors']} · unparsed replies {sc['unparsed']} · "
         f"mean {sc['mean_seconds']}s/question · cost ${sc['total_cost_usd']}", "",
         "Rates are k/n with a 95% Wilson interval.", "",
         "| slice | n | accuracy | cited accuracy | hallucination | abstained |",
         "|---|---|---|---|---|---|"]

    def row(name: str, b: Dict[str, Any]) -> str:
        return (f"| {name} | {b['n']} | {_fmt(b['accuracy'])} | {_fmt(b['cited_accuracy'])} | "
                f"{_fmt(b['hallucination'])} | {_fmt(b['abstained'])} |")
    L.append(row("**overall**", sc["overall"]))
    for k, b in sc["by_kind"].items():
        L.append(row(f"kind: {k}", b))
    for k, b in sc["by_category"].items():
        L.append(row(k, b))
    L += ["", "| id | kind | correct | cited | halluc. | detail |", "|---|---|---|---|---|---|"]
    for r in sc["questions"]:
        det = r.get("points") or r.get("mentions") or ("misread" if r.get("misread") else "")
        if r.get("error"):
            det = f"error: {r['error']}"
        L.append(f"| {r['id']} | {r['kind']} | {'✔' if r['correct'] else '✘'} | "
                 f"{'✔' if r['cited'] else '✘'} | {'⚠' if r.get('hallucination') else ''} | {det} |")
    return "\n".join(L) + "\n"


# ── I/O ───────────────────────────────────────────────────────────────────────────────────────
def load_qa(path: str) -> List[Dict[str, Any]]:
    import yaml
    qs = yaml.safe_load(open(path, encoding="utf-8")) or []
    if isinstance(qs, dict):
        qs = qs.get("questions") or []
    return [q for q in qs if not q.get("disabled")]


def check(qs: List[Dict[str, Any]]) -> List[str]:
    errs, seen = [], set()
    for q in qs:
        i = q.get("id")
        if not i or i in seen:
            errs.append(f"missing/duplicate id: {i!r}")
        seen.add(i)
        k = q.get("kind", "numeric")
        if not q.get("question"):
            errs.append(f"{i}: no question")
        if not q.get("citations"):
            errs.append(f"{i}: no gold citation")
        if k == "numeric" and not numeric_targets(q):
            errs.append(f"{i}: numeric without answer.value")
        if k == "entity" and not q.get("must_mention"):
            errs.append(f"{i}: entity without must_mention")
        if k == "qualitative" and not q.get("key_points"):
            errs.append(f"{i}: qualitative without key_points")
        if k not in ("numeric", "entity", "qualitative"):
            errs.append(f"{i}: unknown kind {k}")
    return errs


def _read_jsonl(path: str) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            try:
                d = json.loads(line)
                out[d["id"]] = d
            except (ValueError, KeyError):
                continue
    return out


def ask(q: Dict[str, Any], cfg: str, model: str, timeout: float) -> Dict[str, Any]:
    tools = q.get("tools") or list(H.READ_TOOLS)
    r = H.run_claude(q["question"], model=model, system=ANSWER_SYSTEM, mcp_config=cfg,
                     allowed_tools=tools, timeout=timeout)
    r["id"] = q["id"]
    return r


def finish(qs, out: str, grader_model: str, meta: Dict[str, Any]) -> Dict[str, Any]:
    answers = _read_jsonl(os.path.join(out, "answers.jsonl"))
    cache_p = os.path.join(out, "grader_cache.json")
    cache = json.load(open(cache_p)) if os.path.exists(cache_p) else {}
    grades = [grade(q, answers[q["id"]], grader_model, cache) for q in qs if q["id"] in answers]
    json.dump(cache, open(cache_p, "w"), indent=1)
    with open(os.path.join(out, "results.jsonl"), "w", encoding="utf-8") as f:
        for g in grades:
            f.write(json.dumps(g) + "\n")
    sc = scorecard(grades, meta)
    json.dump(sc, open(os.path.join(out, "scorecard.json"), "w"), indent=1)
    open(os.path.join(out, "scorecard.md"), "w").write(markdown(sc))
    return sc


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--home", required=True, help="eval memory home (never ~/.canongraph)")
    r.add_argument("--profile", help="memory (profile) name inside the home; default: its active one")
    r.add_argument("--only", help="comma-separated question ids")
    r.add_argument("--limit", type=int)
    r.add_argument("--fresh", action="store_true", help="re-ask questions already answered in --out")
    r.add_argument("--timeout", type=float, default=600.0)
    r.add_argument("--python", help="python for the MCP server (default: this one)")
    s = sub.add_parser("score")
    c = sub.add_parser("check")
    for p in (r, s, c):
        p.add_argument("--qa", required=True)
    for p in (r, s):
        p.add_argument("--out", required=True)
        p.add_argument("--model", default="sonnet")
        p.add_argument("--grader-model", default="opus")
    a = ap.parse_args(argv)
    qs = load_qa(a.qa)
    if a.cmd == "check":
        errs = check(qs)
        kinds = collections.Counter(q.get("kind", "numeric") for q in qs)
        cats = collections.Counter(q.get("category", "other") for q in qs)
        print(json.dumps({"questions": len(qs), "kinds": kinds, "categories": cats, "errors": errs}, indent=1))
        sys.exit(1 if errs else 0)
    os.makedirs(a.out, exist_ok=True)
    if getattr(a, "only", None):
        keep = set(a.only.split(","))
        qs = [q for q in qs if q["id"] in keep]
    if getattr(a, "limit", None):
        qs = qs[: a.limit]
    meta = {"date": dt.date.today().isoformat(), "model": a.model, "grader_model": a.grader_model,
            "qa_file": os.path.basename(a.qa)}
    if a.cmd == "run":
        H.refuse_owner_home(a.home)
        meta["home_name"] = os.path.basename(os.path.realpath(a.home))
        cfg = H.canongraph_mcp_config(a.home, os.path.join(a.out, "mcp.json"), python=a.python,
                                      profile=a.profile)
        ap_path = os.path.join(a.out, "answers.jsonl")
        done = {} if a.fresh else _read_jsonl(ap_path)
        if a.fresh and os.path.exists(ap_path):
            os.remove(ap_path)
        for i, q in enumerate(qs, 1):
            if q["id"] in done and not done[q["id"]].get("error"):
                continue
            rec = ask(q, cfg, a.model, a.timeout)
            with open(ap_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
            print(f"[{i}/{len(qs)}] {q['id']}: {rec['seconds']}s tools={len(rec['tool_calls'])}"
                  f"{' ERROR ' + str(rec['error']) if rec.get('error') else ''}", flush=True)
    sc = finish(qs, a.out, a.grader_model, meta)
    o = sc["overall"]
    print(f"accuracy {_fmt(o['accuracy'])}  cited {_fmt(o['cited_accuracy'])}  "
          f"hallucination {_fmt(o['hallucination'])}  abstained {_fmt(o['abstained'])}")


if __name__ == "__main__":
    main()
