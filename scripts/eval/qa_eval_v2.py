"""Graph-value scorer (E0d): the same questions asked under three tool ARMS, graded by exact /
set / value / key-point matching, with cost (tool calls, tokens, wall time) recorded per question.

    python scripts/eval/qa_eval_v2.py run     --home EVAL_HOME --qa qa_v2.yaml --out DIR
                                              [--arms search_only,graph_optional,graph_first]
                                              [--model sonnet] [--grader-model opus] [--only id,id]
                                              [--limit N] [--fresh] [--profile NAME] [--parallel]
    python scripts/eval/qa_eval_v2.py score   --qa qa_v2.yaml --out DIR [--arms ...]
    python scripts/eval/qa_eval_v2.py compare --out DIR [--rules RULES.json]   # paired arm deltas
    python scripts/eval/qa_eval_v2.py check   --qa qa_v2.yaml

ARMS (they differ ONLY in tool exposure and one guidance paragraph; every arm gets the same
analyst prompt and the same shipped `recall` skill text, so the skill's own advice — verify,
surface conflicts — is not confounded with graph access):
  search_only     document tools only: search, tables, get_document, list_documents, memory_status.
                  The graph tools are REMOVED from the model's context (--disallowedTools), not just
                  refused.
  graph_optional  document tools + graph tools (describe_entity, neighbors, resolve, query,
                  get_topology, observations, observation_at, contradictions, gaps,
                  provenance_query, context_pack; `brief` when the server has it). No extra guidance.
  graph_first     the same tools + a GRAPH-FIRST paragraph: consult the graph tools before search.
  `answer` (the local model's Ask) is hidden in every arm — that is F2's subject, not this one's.
The MCP server runs with CG_READ_ONLY=1 so no write tool exists in any arm. The tools the model
was actually shown are recorded per question (`tools_exposed`) and checked against the arm.

QUESTION FILE (YAML list; real data lives OUTSIDE the repo). Fields beyond qa_eval.py's:
  kind:  latest_version | conflict | list_all | cross_doc | global | similar_named | population | other
         (a plain qa_eval.py file loads as-is: numeric/entity/qualitative become the answer type and
         `graph_kind` the kind). Optional `subkind` (e.g. ranking, multi_hop, temporal) is reported as
         its own slice; optional `split` (dev | test) is selected with --split.
  answer_type: numeric | set | values | keypoints | entity      (default: from the legacy `kind`)
  set:   {items: [{name: [alias, ...], attr: [alias, ...]}, ...] | [[alias, ...], ...],
          ignore: [alias, ...],          # extras that do not count against precision
          min_recall: 1.0, min_precision: 0.8, count: N}   # count = also accept/require the size
  values: {values: [55600000, 55700000], tolerance: 0.004, abs_tolerance: 0, min_values: N}
  key_points / min_points               # keypoints (global, change stories); graded by --grader-model
                                         # per point against the gold list (no pairwise preference)
  distractor: {value: N, tolerance: r}  # similar_named / latest_version: the twin's (wrong) value;
                                         # answering it is flagged `confused` ({file, quote} allowed)
  older_values: [N | {file, quote, value}, ...]   # latest_version: superseded values -> `stale`
  population (kind): a SET over many records joined across typed relations with a filter, e.g.
      "Which bankers sent us healthcare deals and why did we pass?" -> answer_type set, one item per
      member {name: [aliases], attr: [reason aliases]}; `count` (+ require_count) when the question
      asks how many. Several files load together: --qa room.yaml,dealflow.yaml (ids must be unique).

GRADES per question: correct, cited (a gold source cited), cited_correct, hallucination, abstained,
plus set precision / recall / F1, confused, stale. COST per question: tool calls (total and by tool
name, graph vs document), tokens (total input incl. cache, output), wall seconds, USD, turns.
SCORECARD per arm and per kind: accuracy and cited accuracy (95% Wilson), mean set P/R/F1, mean
tool calls / tokens / seconds (95% bootstrap). `compare` gives paired per-question deltas between
arms (accuracy difference and relative change in calls/tokens/seconds, 95% bootstrap CIs) and,
with --rules, evaluates the pre-registered decision rules. Holds no client content.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import math
import os
import random
import re
import sys
import threading
import unicodedata
from typing import Any, Dict, List, Optional, Sequence

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import headless as H  # noqa: E402
import qa_eval as Q  # noqa: E402

KINDS = ("latest_version", "conflict", "list_all", "cross_doc", "global", "similar_named", "population",
         "other")
LEGACY_KINDS = ("numeric", "entity", "qualitative")
DOC_TOOLS = ("search", "tables", "get_document", "list_documents", "memory_status")
GRAPH_TOOLS = ("describe_entity", "neighbors", "resolve", "query", "get_topology", "observations",
               "observation_at", "contradictions", "gaps", "provenance_query", "context_pack", "brief")
HIDDEN_ALWAYS = ("answer", "list_profiles", "review_batch")
# pooled slices used by the pre-registered rules (per-kind n ~ 10 is too small for accuracy alone)
GROUPS = {"graph_target": ("latest_version", "conflict", "list_all", "population"),
          "control": ("cross_doc", "similar_named", "global")}

GRAPH_FIRST = """GRAPH-FIRST POLICY (this session): before any `search`, resolve the entities the
question names and consult the graph: `describe_entity` / `neighbors` for identity and structure,
`observations` / `observation_at` for dated figures, `contradictions` for disagreements, `query`
for named structured queries (and `brief` when it exists). Use `search`, `tables` and
`get_document` only to fill what the graph does not hold and to read the passage or cells that
back each figure you cite."""

# cg54 Code Mode: the server's read surface is CG_MCP_TOOLS=lean by default (run_script + a few
# direct reads). The E0d arms name tools that only the FULL surface registers, so they pin it.
FULL = {"CG_MCP_TOOLS": "full"}
# `codemode`: the lean default surface exactly as an agent sees it (run_script + the direct reads);
# `tools`: the same server in full mode with run_script hidden — the before/after pair.
CODEMODE_TOOLS = ("run_script", "search", "describe_entity", "get_document", "resolve",
                  "get_topology", "memory_status", "what_changed")
ARMS: Dict[str, Dict[str, Any]] = {
    "search_only": {"tools": DOC_TOOLS, "guidance": "", "env": FULL},
    "graph_optional": {"tools": DOC_TOOLS + GRAPH_TOOLS, "guidance": "", "env": FULL},
    "graph_first": {"tools": DOC_TOOLS + GRAPH_TOOLS, "guidance": GRAPH_FIRST, "env": FULL},
    "tools": {"tools": DOC_TOOLS + GRAPH_TOOLS, "guidance": "", "env": FULL},
    "codemode": {"tools": CODEMODE_TOOLS, "guidance": "", "env": {"CG_MCP_TOOLS": "lean"}},
    # cg74 (Code Mode 2): `codemode` above now carries cg.figures / cg.sql / cg.grep / recipes and the
    # lean signature list; this is its paired control, the pre-cg74 surface on the same code
    # (the old full-TypeScript description, the six new verbs hidden).
    "codemode_legacy": {"tools": CODEMODE_TOOLS, "guidance": "",
                        "env": {"CG_MCP_TOOLS": "lean", "CG_CODEMODE_LEGACY": "1",
                                "CG_CODEMODE_TYPES": "full"}},
}

BASE_SYSTEM = """You are a private-equity diligence analyst answering from a document memory.
Use ONLY the memory tools available in this session. Resolve what the question names, retrieve
broadly, read the passages or table cells that state each fact, and verify every figure against
its source before you use it. Unless the question names a date or version, answer with the most
recent figure and say which document and date it comes from; when sources disagree, give each
value with its source. Never use outside knowledge; if the memory does not say, say so.
The guidance below may name tools that are not available in this session — use the ones you have.

End your reply with ONE fenced ```json block:
{"answer": "<1-6 sentence answer with the figure(s), period and source>",
 "value": <the single headline number in BASE units (55600000 for $55.6M, 12 for 12%) or null>,
 "unit": "<USD | GBP | pct | count | ...>",
 "period": "<the date/period the figure is for, or null>",
 "items": [<when the question asks for a list or set: one string per member, "<name> — <attribute asked for>"; else []>],
 "citations": [{"document": "<exact document name as the tool returned it>", "locator": "<page / sheet!cell / section>", "quote": "<short verbatim quote>"}],
 "not_found": <true if the memory does not contain the answer>}"""


def skill_text(repo: str = H.REPO) -> str:
    """The shipped `recall` skill body (front matter stripped) — the default guidance every arm gets."""
    p = os.environ.get("QA_SKILL_FILE") or os.path.join(repo, "skills", "recall", "SKILL.md")
    # QA_SKILL_FILE (cg74): hold the guidance text fixed across arms, e.g. the pre-cg74 skill
    # (git show 65cedac:skills/recall/SKILL.md) for the codemode vs codemode_legacy pair
    try:
        s = open(p, encoding="utf-8").read()
    except OSError:
        return ""
    if s.startswith("---"):
        s = s.split("---", 2)[-1]
    return s.strip()


def arm_system(arm: str, skill: str) -> str:
    g = ARMS[arm]["guidance"]
    parts = [BASE_SYSTEM, "── CanonGraph recall guidance ──", skill]
    if g:
        parts.append(g)
    return "\n\n".join(p for p in parts if p)


def arm_tools(arm: str) -> List[str]:
    return list(ARMS[arm]["tools"])


def arm_hidden(arm: str, server_tools: Sequence[str] = H.READ_TOOLS + ("brief",)) -> List[str]:
    keep = set(ARMS[arm]["tools"])
    return sorted(set(server_tools) - keep | set(HIDDEN_ALWAYS))


# ── matching helpers ──────────────────────────────────────────────────────────────────────────
def fold(s: Any) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    s = s.casefold().replace("&", " and ")
    return re.sub(r"[^a-z0-9%.$]+", " ", s).strip()


def _contains(hay: str, alias: Any) -> bool:
    a = fold(alias)
    if not a:
        return False
    return re.search(r"(?<![a-z0-9])" + re.escape(a) + r"(?![a-z0-9])", hay) is not None


def norm_items(spec: Any) -> List[Dict[str, List[str]]]:
    out = []
    for it in spec or []:
        if isinstance(it, dict):
            names = it.get("name") or it.get("names") or []
            names = names if isinstance(names, list) else [names]
            attr = it.get("attr") or []
            attr = attr if isinstance(attr, list) else [attr]
            out.append({"name": [str(n) for n in names], "attr": [str(a) for a in attr]})
        else:
            names = it if isinstance(it, list) else [it]
            out.append({"name": [str(n) for n in names], "attr": []})
    return out


def answer_items(rep: Dict[str, Any], text: str) -> List[str]:
    items = rep.get("items")
    if isinstance(items, list) and items:
        return [json.dumps(i) if isinstance(i, (dict, list)) else str(i) for i in items]
    # fallback: bullet / numbered lines of the reply
    lines = [re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", ln) for ln in (text or "").splitlines()
             if re.match(r"^\s*(?:[-*•]|\d+[.)])\s+\S", ln)]
    return lines


def score_set(spec: Dict[str, Any], items: List[str], text: str) -> Dict[str, Any]:
    """Precision / recall of the answer's items against the gold set. A gold member is found when
    one answer item contains one of its names (and, when it has `attr`, one of those too). An
    answer item that names no gold member is an extra (counts against precision) unless it matches
    `ignore`. When the reply has no item list, the whole answer text is searched (recall only)."""
    gold = norm_items(spec.get("items"))
    ignore = spec.get("ignore") or []
    fitems = [fold(i) for i in items]
    pool = fitems or [fold(text)]
    found = sum(1 for g in gold
                if any(any(_contains(it, n) for n in g["name"]) and
                       (not g["attr"] or any(_contains(it, a) for a in g["attr"])) for it in pool))
    recall = found / len(gold) if gold else None
    precision, extras = None, []
    if fitems:
        good = 0
        for raw, it in zip(items, fitems):
            if any(_contains(it, n) for g in gold for n in g["name"]):
                good += 1
            elif not any(_contains(it, a) for a in ignore):
                extras.append(raw)
        precision = good / (good + len(extras)) if (good + len(extras)) else None
    f1 = None
    if precision is not None and recall is not None:
        f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    return {"set_recall": None if recall is None else round(recall, 3),
            "set_precision": None if precision is None else round(precision, 3),
            "set_f1": None if f1 is None else round(f1, 3),
            "set_found": f"{found}/{len(gold)}", "set_extras": extras[:10]}


def numbers_in(rep: Dict[str, Any], text: str) -> List[float]:
    cands: List[float] = []
    v = Q.as_float(rep.get("value"))
    if v is not None:
        cands += [v, v * Q.unit_scale(rep.get("unit"))]
    cands += Q.parse_numbers(text)
    for it in rep.get("items") or []:
        cands += Q.parse_numbers(str(it))
    return cands


def _value_of(o: Any) -> Optional[float]:
    """A trap value given bare (55600000) or as {file, quote, value}."""
    if isinstance(o, dict):
        o = o.get("value")
    if isinstance(o, bool):
        return None
    return Q.as_float(o)


def load_questions(paths: str) -> List[Dict[str, Any]]:
    """One or more question files (comma-separated) in the same YAML format — e.g. the data-room set
    plus a separate deal-flow population set. Ids must stay unique across files."""
    qs: List[Dict[str, Any]] = []
    for p in [x for x in paths.split(",") if x.strip()]:
        qs += Q.load_qa(p.strip())
    for q in qs:
        # a plain qa_eval.py file (kind = numeric | entity | qualitative) loads too: its kind becomes
        # the answer type and the question kind comes from `graph_kind` (else "other")
        if q.get("kind") in LEGACY_KINDS:
            q["kind_legacy"] = q["kind"]
            q["kind"] = q.get("graph_kind") or "other"
    return qs


# ── grading ───────────────────────────────────────────────────────────────────────────────────
def answer_type(q: Dict[str, Any]) -> str:
    if q.get("answer_type"):
        return q["answer_type"]
    if q.get("set"):
        return "set"
    if q.get("values"):
        return "values"
    legacy = q.get("kind_legacy") or q.get("kind")
    return {"numeric": "numeric", "entity": "entity", "qualitative": "keypoints"}.get(legacy, "numeric")


def common(q: Dict[str, Any], rec: Dict[str, Any], rep: Dict[str, Any]) -> Dict[str, Any]:
    """The grade fields every answer type shares (citation hit, ghost citations, timing) — the
    same rules as qa_eval.grade."""
    evidence = "\n".join(rec.get("tool_results") or [])
    cits = rep.get("citations") if isinstance(rep.get("citations"), list) else []
    cited_docs = [c.get("document") for c in cits if isinstance(c, dict) and c.get("document")]
    gold_docs = [c.get("file") for c in (q.get("citations") or []) if c.get("file")] + list(q.get("alt_files") or [])
    ev_fold = re.sub(r"[^a-z0-9]+", " ", evidence.casefold())
    ghosts = [c for c in cited_docs if Q.fold_doc(c) and Q.fold_doc(c) not in ev_fold]
    return {"id": q["id"], "category": q.get("category", q.get("kind")), "cited_docs": cited_docs,
            "cited": any(Q.same_doc(c, g) for c in cited_docs for g in gold_docs),
            "ghost_citations": len(ghosts), "hallucination": bool(ghosts),
            "parsed": bool(rep), "error": rec.get("error"), "seconds": rec.get("seconds"),
            "cost_usd": rec.get("cost_usd"), "correct": False, "abstained": False}


def grade(q: Dict[str, Any], rec: Dict[str, Any], grader_model: str, cache: Dict[str, Any]) -> Dict[str, Any]:
    at = answer_type(q)
    base_kind = {"numeric": "numeric", "entity": "entity", "keypoints": "qualitative"}.get(at)
    rep = Q._reply(rec)
    text = str(rep.get("answer") or rec.get("text") or "")
    if base_kind:
        g = Q.grade(dict(q, kind=base_kind), rec, grader_model, cache)
    else:
        g = common(q, rec, rep)
    if at == "keypoints" and not g.get("graded"):
        # the grader call failed (e.g. a usage limit): unknown, not wrong — excluded from accuracy
        # until `score` is re-run (successful verdicts are cached)
        g["ungraded"] = True
    g["kind"] = q.get("kind")
    g["subkind"] = q.get("subkind")
    g["split"] = q.get("split")
    g["answer_type"] = at
    nums = numbers_in(rep, text)
    if at == "set":
        spec = q.get("set") or {}
        s = score_set(spec, answer_items(rep, text), text)
        g.update(s)
        need_r = float(spec.get("min_recall", 1.0))
        need_p = float(spec.get("min_precision", 0.8))
        ok = s["set_recall"] is not None and s["set_recall"] >= need_r - 1e-9 and \
            (s["set_precision"] is None or s["set_precision"] >= need_p - 1e-9)
        if spec.get("count") is not None and spec.get("require_count"):
            ok = ok and Q.matches_any(nums, [float(spec["count"])], 0.0, 0.0)
        g["correct"] = bool(ok)
        g["abstained"] = bool(rep.get("not_found")) and s["set_recall"] in (0, 0.0, None)
    elif at == "values":
        spec = q.get("values") or {}
        vals = [float(v) for v in spec.get("values") or []]
        rel = float(spec.get("tolerance", 0.004))
        ab = float(spec.get("abs_tolerance", 0.0))
        hit = sum(1 for v in vals if Q.matches_any(nums, [v], rel, ab))
        need = int(spec.get("min_values") or len(vals))
        g.update(correct=hit >= need, values_found=f"{hit}/{len(vals)}",
                 abstained=bool(rep.get("not_found")) and hit == 0)
    # traps: the twin's value (similar_named) or a superseded value (latest_version) given as the answer
    head = Q.as_float(rep.get("value"))
    heads = [head, head * Q.unit_scale(rep.get("unit"))] if head is not None else Q.parse_numbers(text)[:3]
    d = q.get("distractor") or {}
    if isinstance(d, dict) and _value_of(d) is not None:
        g["confused"] = Q.matches_any(heads, [_value_of(d)], float(d.get("tolerance", 0.004)), 0.0) and not g["correct"]
    olds = [float(v) for v in (_value_of(o) for o in q.get("older_values") or []) if v is not None]
    if olds:
        g["stale"] = Q.matches_any(heads, olds, 0.004, 0.0) and not g["correct"]
    g["cited_correct"] = bool(g["correct"] and g["cited"])
    calls = rec.get("tool_calls") or []
    by = collections.Counter(c.get("name") for c in calls)
    u = rec.get("usage") or {}
    g.update(tool_calls=len(calls), tools_by_name=dict(by),
             graph_calls=sum(n for t, n in by.items() if t in GRAPH_TOOLS),
             doc_calls=sum(n for t, n in by.items() if t in DOC_TOOLS),
             tokens_in=u.get("total_input"), tokens_out=u.get("output"),
             tokens=(u.get("total_input") or 0) + (u.get("output") or 0) if u else None,
             turns=rec.get("num_turns"), tools_exposed=rec.get("tools_exposed"),
             arm=rec.get("arm"), hr=bool(q.get("hr")))
    return g


# ── statistics ────────────────────────────────────────────────────────────────────────────────
def boot_mean(xs: List[float], n: int = 2000, seed: int = 7) -> Optional[Dict[str, Any]]:
    xs = [float(x) for x in xs if x is not None]
    if not xs:
        return None
    rnd = random.Random(seed)
    m = sum(xs) / len(xs)
    bs = sorted(sum(rnd.choice(xs) for _ in xs) / len(xs) for _ in range(n))
    return {"mean": round(m, 3), "ci95": [round(bs[int(0.025 * n)], 3), round(bs[int(0.975 * n) - 1], 3)], "n": len(xs)}


def block(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    ungraded = sum(1 for r in rows if r.get("ungraded"))
    rows = [r for r in rows if not r.get("ungraded")]
    n = len(rows)
    sets = [r for r in rows if r.get("answer_type") == "set"]
    return {"n": n,
            "accuracy": H.rate(sum(bool(r["correct"]) for r in rows), n),
            "cited_accuracy": H.rate(sum(bool(r["cited_correct"]) for r in rows), n),
            "hallucination": H.rate(sum(bool(r.get("hallucination")) for r in rows), n),
            "abstained": H.rate(sum(bool(r.get("abstained")) for r in rows), n),
            "confused": sum(bool(r.get("confused")) for r in rows),
            "stale": sum(bool(r.get("stale")) for r in rows),
            "set_recall": boot_mean([r.get("set_recall") for r in sets]),
            "set_precision": boot_mean([r.get("set_precision") for r in sets]),
            "set_f1": boot_mean([r.get("set_f1") for r in sets]),
            "tool_calls": boot_mean([r.get("tool_calls") for r in rows]),
            "graph_calls": boot_mean([r.get("graph_calls") for r in rows]),
            "tokens": boot_mean([r.get("tokens") for r in rows]),
            "tokens_out": boot_mean([r.get("tokens_out") for r in rows]),
            "seconds": boot_mean([r.get("seconds") for r in rows]),
            "cost_usd": round(sum(r.get("cost_usd") or 0 for r in rows), 2),
            "ungraded": ungraded}


def scorecard(grades: List[Dict[str, Any]], meta: Dict[str, Any]) -> Dict[str, Any]:
    by_kind: Dict[str, List] = collections.defaultdict(list)
    by_sub: Dict[str, List] = collections.defaultdict(list)
    tools = collections.Counter()
    for r in grades:
        by_kind[r["kind"]].append(r)
        if r.get("subkind"):
            by_sub[f"{r['kind']}/{r['subkind']}"].append(r)
        tools.update(r.get("tools_by_name") or {})
    return {"meta": meta, "overall": block(grades),
            "by_kind": {k: block(v) for k, v in sorted(by_kind.items())},
            "by_subkind": {k: block(v) for k, v in sorted(by_sub.items())},
            "tool_use": dict(tools.most_common()),
            "errors": sum(1 for r in grades if r.get("error")),
            "unparsed": sum(1 for r in grades if not r.get("parsed")),
            "exposure_violations": [r["id"] for r in grades if r.get("exposure_ok") is False],
            "questions": grades}


def _f(b: Optional[Dict[str, Any]], pct: bool = False) -> str:
    if not b:
        return "—"
    m, (lo, hi) = b["mean"], b["ci95"]
    return f"{m:.0%} ({lo:.0%}–{hi:.0%})" if pct else f"{m:,.1f} ({lo:,.1f}–{hi:,.1f})"


def markdown(sc: Dict[str, Any]) -> str:
    m = sc["meta"]
    L = [f"# Graph-value scorecard — arm `{m.get('arm')}` — {m.get('date', '')}", "",
         f"Memory `{m.get('home_name', '?')}` · answer model {m.get('model')} · grader {m.get('grader_model')} · "
         f"questions {sc['overall']['n']} · errors {sc['errors']} · unparsed {sc['unparsed']} · "
         f"exposure violations {len(sc['exposure_violations'])} · ungraded {sc['overall'].get('ungraded', 0)} · "
         f"cost ${sc['overall']['cost_usd']}", "",
         "Accuracy: k/n (95% Wilson). Means: mean (95% bootstrap).", "",
         "| slice | n | accuracy | cited acc. | set recall | set precision | tool calls | graph calls | tokens | seconds | confused | stale |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]

    def row(name, b):
        return (f"| {name} | {b['n']} | {Q._fmt(b['accuracy'])} | {Q._fmt(b['cited_accuracy'])} | "
                f"{_f(b['set_recall'], True)} | {_f(b['set_precision'], True)} | {_f(b['tool_calls'])} | "
                f"{_f(b['graph_calls'])} | {_f(b['tokens'])} | {_f(b['seconds'])} | {b['confused']} | {b['stale']} |")
    L.append(row("**overall**", sc["overall"]))
    for k, b in sc["by_kind"].items():
        L.append(row(k, b))
    for k, b in (sc.get("by_subkind") or {}).items():
        L.append(row(k, b))
    L += ["", "Tool use: " + ", ".join(f"{k} {v}" for k, v in sc["tool_use"].items()), "",
          "| id | kind | correct | cited | detail | calls | tokens | s |", "|---|---|---|---|---|---|---|---|"]
    for r in sc["questions"]:
        det = r.get("set_found") or r.get("values_found") or r.get("points") or r.get("mentions") or ""
        if r.get("set_precision") is not None:
            det += f" P={r['set_precision']:.2f}"
        for flag in ("confused", "stale", "misread"):
            if r.get(flag):
                det += f" {flag}"
        if r.get("error"):
            det = f"error: {r['error']}"
        L.append(f"| {r['id']} | {r['kind']} | {'✔' if r['correct'] else '✘'} | {'✔' if r['cited'] else '✘'} | "
                 f"{det} | {r.get('tool_calls')} | {r.get('tokens') or ''} | {r.get('seconds') or ''} |")
    return "\n".join(L) + "\n"


# ── paired comparison + decision rules ────────────────────────────────────────────────────────
def _paired(a: List[Dict], b: List[Dict], key: str, rel: bool, n: int = 2000, seed: int = 11):
    """Mean of (b - a) [or the ratio of means b/a - 1 when rel] over questions both arms answered,
    with a 95% bootstrap interval over questions."""
    ia = {r["id"]: r for r in a}
    pairs = [(ia[r["id"]].get(key), r.get(key)) for r in b if r["id"] in ia]
    pairs = [(float(x), float(y)) for x, y in pairs if x is not None and y is not None]
    if not pairs:
        return None

    def stat(ps):
        if rel:
            sa = sum(p[0] for p in ps)
            return (sum(p[1] for p in ps) / sa - 1.0) if sa else 0.0
        return sum(p[1] - p[0] for p in ps) / len(ps)
    rnd = random.Random(seed)
    bs = sorted(stat([rnd.choice(pairs) for _ in pairs]) for _ in range(n))
    return {"delta": round(stat(pairs), 3), "ci95": [round(bs[int(0.025 * n)], 3), round(bs[int(0.975 * n) - 1], 3)],
            "n": len(pairs)}


def compare(out: str, arms: Sequence[str], base: str = "search_only") -> Dict[str, Any]:
    res: Dict[str, List[Dict]] = {}
    for arm in arms:
        p = os.path.join(out, arm, "results.jsonl")
        if os.path.exists(p):
            res[arm] = [r for r in (json.loads(ln) for ln in open(p, encoding="utf-8") if ln.strip())
                        if not r.get("ungraded")]
    for rows in res.values():
        for r in rows:
            r["correct_i"] = 1.0 if r.get("correct") else 0.0
    cmp: Dict[str, Any] = {"base": base, "arms": {}}
    if base not in res:
        return cmp
    kinds = sorted({r["kind"] for r in res[base]})

    def inside(r, k):
        return k == "all" or r["kind"] == k or r["kind"] in GROUPS.get(k, ())
    for arm, rows in res.items():
        if arm == base:
            continue
        entry = {}
        for k in ["all"] + list(GROUPS) + kinds:
            a = [r for r in res[base] if inside(r, k)]
            b = [r for r in rows if inside(r, k)]
            entry[k] = {"accuracy": _paired(a, b, "correct_i", False),
                        "set_recall": _paired([r for r in a if r.get("set_recall") is not None],
                                              [r for r in b if r.get("set_recall") is not None], "set_recall", False),
                        "tool_calls": _paired(a, b, "tool_calls", True),
                        "tokens": _paired(a, b, "tokens", True),
                        "seconds": _paired(a, b, "seconds", True)}
        cmp["arms"][arm] = entry
    return cmp


def evaluate_rules(cmp: Dict[str, Any], rules: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Each rule: {id, arm, kind, metric, op: ">=" | "<=", threshold, on: "delta" | "ci_low" | "ci_high"}.
    Returns the rule with `value` and `pass` filled in (None when the data is missing)."""
    out = []
    for r in rules.get("rules", []):
        d = (((cmp.get("arms") or {}).get(r["arm"]) or {}).get(r["kind"]) or {}).get(r["metric"])
        v = None
        if d:
            v = {"delta": d["delta"], "ci_low": d["ci95"][0], "ci_high": d["ci95"][1]}[r.get("on", "delta")]
        ok = None if v is None else (v >= r["threshold"] if r["op"] == ">=" else v <= r["threshold"])
        out.append(dict(r, value=v, **{"pass": ok}))
    return out


def stop_fired(results: List[Dict[str, Any]]) -> Optional[bool]:
    """The pre-registered STOP criterion: fires when NO `stop_signal` rule passes (no kind shows an
    accuracy gain or an efficiency gain of the registered size). None when no stop rule had data."""
    sig = [r for r in results if r.get("stop_signal")]
    if not sig or all(r["pass"] is None for r in sig):
        return None
    return not any(r["pass"] is True for r in sig)


# ── I/O ───────────────────────────────────────────────────────────────────────────────────────
def check(qs: List[Dict[str, Any]]) -> List[str]:
    errs, seen = [], set()
    for q in qs:
        i = q.get("id")
        if not i or i in seen:
            errs.append(f"missing/duplicate id: {i!r}")
        seen.add(i)
        if q.get("kind") not in KINDS:
            errs.append(f"{i}: kind must be one of {KINDS}")
        if not q.get("question"):
            errs.append(f"{i}: no question")
        if not q.get("citations"):
            errs.append(f"{i}: no gold citation")
        at = answer_type(q)
        if at == "numeric" and not Q.numeric_targets(q):
            errs.append(f"{i}: numeric without answer.value")
        if at == "set" and not norm_items((q.get("set") or {}).get("items")):
            errs.append(f"{i}: set without items")
        if at == "values" and len((q.get("values") or {}).get("values") or []) < 2:
            errs.append(f"{i}: values needs >= 2 values")
        if at == "keypoints" and not q.get("key_points"):
            errs.append(f"{i}: keypoints without key_points")
        if at == "entity" and not q.get("must_mention"):
            errs.append(f"{i}: entity without must_mention")
    return errs


def ask(q: Dict[str, Any], arm: str, cfg: str, model: str, timeout: float, skill: str) -> Dict[str, Any]:
    r = H.run_claude(q["question"], model=model, system=arm_system(arm, skill), mcp_config=cfg,
                     allowed_tools=arm_tools(arm), disallowed_tools=arm_hidden(arm), timeout=timeout)
    r["id"] = q["id"]
    r["arm"] = arm
    exposed = r.get("tools_exposed")
    if exposed is not None:
        r["exposure_ok"] = set(exposed) <= set(arm_tools(arm))
    return r


def finish(qs, out: str, arm: str, grader_model: str, meta: Dict[str, Any]) -> Dict[str, Any]:
    d = os.path.join(out, arm)
    answers = Q._read_jsonl(os.path.join(d, "answers.jsonl"))
    cache_p = os.path.join(out, "grader_cache.json")   # shared across arms: same answer, same verdict
    cache = json.load(open(cache_p)) if os.path.exists(cache_p) else {}
    grades = []
    for q in qs:
        if q["id"] in answers:
            g = grade(q, answers[q["id"]], grader_model, cache)
            g["exposure_ok"] = answers[q["id"]].get("exposure_ok")
            grades.append(g)
    json.dump(cache, open(cache_p, "w"), indent=1)
    with open(os.path.join(d, "results.jsonl"), "w", encoding="utf-8") as f:
        for g in grades:
            f.write(json.dumps(g) + "\n")
    sc = scorecard(grades, dict(meta, arm=arm))
    json.dump(sc, open(os.path.join(d, "scorecard.json"), "w"), indent=1)
    open(os.path.join(d, "scorecard.md"), "w").write(markdown(sc))
    return sc


def run_arm(qs, arm: str, a, meta: Dict[str, Any], skill: str, lock: threading.Lock) -> None:
    d = os.path.join(a.out, arm)
    os.makedirs(d, exist_ok=True)
    cfg = H.canongraph_mcp_config(a.home, os.path.join(d, "mcp.json"), python=a.python,
                                  profile=a.profile,
                                  extra_env={"CG_READ_ONLY": "1", **ARMS[arm].get("env", {}), **{
                                      k: v for k, v in os.environ.items()
                                      if k.startswith(("CG_DOCLAYER", "CG_SPINE"))}})
    ap_path = os.path.join(d, "answers.jsonl")
    done = {} if a.fresh else Q._read_jsonl(ap_path)
    if a.fresh and os.path.exists(ap_path):
        os.remove(ap_path)
    for i, q in enumerate(qs, 1):
        if q["id"] in done and not done[q["id"]].get("error"):
            continue
        rec = ask(q, arm, cfg, a.model, a.timeout, skill)
        with open(ap_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
        u = rec.get("usage") or {}
        with lock:
            print(f"[{arm} {i}/{len(qs)}] {q['id']}: {rec['seconds']}s tools={len(rec['tool_calls'])} "
                  f"tok={u.get('total_input', 0) + u.get('output', 0)}"
                  f"{'' if rec.get('exposure_ok') in (True, None) else ' EXPOSURE-VIOLATION'}"
                  f"{' ERROR ' + str(rec['error']) if rec.get('error') else ''}", flush=True)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--home", required=True, help="eval memory home (never ~/.canongraph)")
    r.add_argument("--profile")
    r.add_argument("--only")
    r.add_argument("--limit", type=int)
    r.add_argument("--fresh", action="store_true")
    r.add_argument("--parallel", action="store_true", help="run the arms concurrently (one server each)")
    r.add_argument("--timeout", type=float, default=600.0)
    r.add_argument("--python")
    r.add_argument("--query-tool", action="store_true",
                   help="F4: expose the exact `query` tool in EVERY arm (search_only included)")
    s = sub.add_parser("score")
    c = sub.add_parser("check")
    cp = sub.add_parser("compare")
    for p in (r, s, c):
        p.add_argument("--qa", required=True, help="question file(s), comma-separated")
        p.add_argument("--split", help="keep only questions with this `split` (dev | test)")
    for p in (r, s, cp):
        p.add_argument("--out", required=True)
        p.add_argument("--arms", default="search_only,graph_optional,graph_first")
    for p in (r, s):
        p.add_argument("--model", default="sonnet")
        p.add_argument("--grader-model", default="opus")
    cp.add_argument("--rules", help="JSON file of pre-registered decision rules")
    a = ap.parse_args(argv)
    if a.cmd == "compare":
        arms = a.arms.split(",")
        cmp = compare(a.out, arms)
        if a.rules:
            cmp["rules"] = evaluate_rules(cmp, json.load(open(a.rules)))
            cmp["stop_fired"] = stop_fired(cmp["rules"])
        json.dump(cmp, open(os.path.join(a.out, "compare.json"), "w"), indent=1)
        print(json.dumps(cmp.get("rules") or cmp["arms"], indent=1)[:6000])
        return
    qs = load_questions(a.qa)
    if a.cmd == "check":
        errs = check(qs)
        print(json.dumps({"questions": len(qs), "kinds": collections.Counter(q.get("kind") for q in qs),
                          "answer_types": collections.Counter(answer_type(q) for q in qs), "errors": errs}, indent=1))
        sys.exit(1 if errs else 0)
    if getattr(a, "query_tool", False) and "query" not in ARMS["search_only"]["tools"]:
        ARMS["search_only"] = dict(ARMS["search_only"], tools=ARMS["search_only"]["tools"] + ("query",))
    arms = a.arms.split(",")
    for arm in arms:
        if arm not in ARMS:
            raise SystemExit(f"unknown arm {arm}; one of {list(ARMS)}")
    if getattr(a, "only", None):
        keep = set(a.only.split(","))
        qs = [q for q in qs if q["id"] in keep]
    if getattr(a, "split", None):
        qs = [q for q in qs if q.get("split") == a.split]   # e.g. dealflow DEV only; TEST at phase ends
    if getattr(a, "limit", None):
        qs = qs[: a.limit]
    meta = {"date": dt.date.today().isoformat(), "model": a.model, "grader_model": a.grader_model,
            "qa_file": os.path.basename(a.qa), "query_tool_all_arms": bool(getattr(a, "query_tool", False))}
    if a.cmd == "run":
        H.refuse_owner_home(a.home)
        meta["home_name"] = os.path.basename(os.path.realpath(a.home))
        skill = skill_text()
        lock = threading.Lock()
        if a.parallel:
            th = [threading.Thread(target=run_arm, args=(qs, arm, a, meta, skill, lock)) for arm in arms]
            for t in th:
                t.start()
            for t in th:
                t.join()
        else:
            for arm in arms:
                run_arm(qs, arm, a, meta, skill, lock)
    for arm in arms:
        if os.path.exists(os.path.join(a.out, arm, "answers.jsonl")):
            sc = finish(qs, a.out, arm, a.grader_model, meta)
            o = sc["overall"]
            print(f"{arm}: accuracy {Q._fmt(o['accuracy'])}  cited {Q._fmt(o['cited_accuracy'])}  "
                  f"calls {_f(o['tool_calls'])}  tokens {_f(o['tokens'])}  s {_f(o['seconds'])}  ${o['cost_usd']}")


if __name__ == "__main__":
    main()
