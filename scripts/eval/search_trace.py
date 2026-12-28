"""Where a known passage drops out of `search`, stage by stage (numbers only).

`real_check.py` says HOW OFTEN a passage's own rarest words fail to bring its document back. This
says WHERE: for the same sample and the same queries it watches the rows that pass through each
stage of one `search` call and records the place of the source document (and of its family) at
each one:

    keyword arm, as read   vector arm, as read      (the two retrievers, read deep)
    keyword arm, capped    vector arm, capped       (after the per-document cap; what fusion gets)
    graph arm
    fused                                           (the candidate pool)
    reranked                                        (the cross-encoder's order, when it ran)
    final                                           (the reply)

A query whose target is not in the first K of the reply is put in exactly one class, the first
stage that lost it. Nothing in the engine is changed: the stages are watched by wrapping four
functions for the length of the run. Like the check it reads a PRIVATE COPY, writes nothing into
it (same guard) and prints integers, floats and fixed labels only.

    CANONGRAPH_HOME=<folder holding the COPY> CG_SUPPORT_DIR=<an empty folder> \
    PYTHONPATH=$PWD python scripts/eval/search_trace.py --project NAME --out <file>.json --settle
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import real_check as rc  # noqa: E402

STAGES = ("keyword_read", "vector_read", "keyword_capped", "vector_capped", "graph", "fused",
          "reranked", "final")
# the one class a query lands in, for a target (document or family) and a cut K
CLASSES = ("found", "in_no_arm", "lost_at_arm_cap", "lost_at_fusion", "rerank_did_not_promote",
           "rerank_demoted", "lost_after_rerank")
RANK_BUCKETS = ("rank_1", "rank_2_to_5", "rank_6_to_10", "rank_11_to_40", "rank_41_plus", "absent")
CUTS = (5, 10)
TARGETS = ("document", "family")
TIMERS = ("keyword_ms", "vector_ms", "rerank_ms", "search_ms", "rest_ms")
LABELS = frozenset(STAGES + CLASSES + RANK_BUCKETS + TARGETS + TIMERS + rc.LENGTHS
                   + rc.FAMILY_BAND_LABELS + (
    "check", "search_trace_v1", "seed", "n_requested", "size", "documents", "passages",
    "passage_query", "title_query", "all", "by_length", "by_family_size", "n", "classes",
    "cut_5", "cut_10", "place", "arms", "only_keyword", "only_vector", "both", "neither",
    "reranker_ran", "timing", "median", "p90", "project_unchanged", "files_checked",
    "engine_cache_files_written", "settle_files_changed", "run_seconds", "no_usable_query",
    "fused_pool_median", "keyword_read_median", "vector_read_median", "top_10_share_when_in_pool",
    "rerank_moved", "up_into_cut", "down_out_of_cut", "stayed_in", "stayed_out",
))


def scrub(obj: Any) -> Any:
    """Refuse anything but fixed labels as keys and numbers / booleans / fixed labels as values."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k not in LABELS:
                raise rc.ScrubError("key")
            scrub(v)
    elif isinstance(obj, (list, tuple)):
        raise rc.ScrubError("list")
    elif isinstance(obj, str):
        if obj not in LABELS:
            raise rc.ScrubError("text")
    elif not isinstance(obj, (bool, int, float)):
        raise rc.ScrubError("type")
    return obj


def place(rows: Optional[Sequence[Dict]], pred: Callable[[Dict], bool]) -> int:
    """1-based place of the first row that satisfies `pred`; 0 when none (or the stage did not run)."""
    for i, r in enumerate(rows or (), 1):
        if pred(r):
            return i
    return 0


def bucket(rank: int) -> str:
    if rank <= 0:
        return "absent"
    if rank == 1:
        return "rank_1"
    if rank <= 5:
        return "rank_2_to_5"
    if rank <= 10:
        return "rank_6_to_10"
    if rank <= 40:
        return "rank_11_to_40"
    return "rank_41_plus"


def classify(p: Dict[str, int], k: int, reranked: bool) -> str:
    """The first stage that lost the target, given its place at each stage (0 = absent)."""
    if 0 < p["final"] <= k:
        return "found"
    if not (p["keyword_read"] or p["vector_read"] or p["graph"]):
        return "in_no_arm"
    if not (p["keyword_capped"] or p["vector_capped"] or p["graph"]):
        return "lost_at_arm_cap"
    if not p["fused"]:
        return "lost_at_fusion"
    if reranked:
        if 0 < p["reranked"] <= k:
            return "lost_after_rerank"
        return "rerank_demoted" if p["fused"] <= k else "rerank_did_not_promote"
    # no cross-encoder: the fused order is the ranking
    return "lost_after_rerank" if p["fused"] <= k else "lost_at_fusion"


class Watch:
    """Wraps the two retrievers, the fusion and the reranker for the length of a `with` block and
    keeps what the latest `search` call passed through them. Private: rows hold document ids."""

    def __init__(self, S):
        self.S = S
        self.seen: Dict[str, Any] = {}
        self._undo: List[Tuple[Any, str, Any]] = []

    def _wrap(self, owner: Any, name: str, make: Callable[[Callable], Callable]) -> None:
        orig = getattr(owner, name)
        self._undo.append((owner, name, orig))
        setattr(owner, name, make(orig))

    def __enter__(self) -> "Watch":
        S, seen = self.S, self.seen

        def kw(orig):
            def keyword_search(self_, *a, **kw_):
                t0 = time.perf_counter()
                rows = orig(self_, *a, **kw_)
                seen["keyword_ms"] = seen.get("keyword_ms", 0.0) + (time.perf_counter() - t0) * 1000
                seen.setdefault("keyword_read", list(rows or []))
                return rows
            return keyword_search

        def vec(orig):
            def vector_search(self_, *a, **kw_):
                t0 = time.perf_counter()
                rows = orig(self_, *a, **kw_)
                seen["vector_ms"] = seen.get("vector_ms", 0.0) + (time.perf_counter() - t0) * 1000
                seen.setdefault("vector_read", list(rows or []))
                return rows
            return vector_search

        def fuse(orig):
            def _rrf_fuse(vector_rows, keyword_rows, top_k, *a, **kw_):
                out = orig(vector_rows, keyword_rows, top_k, *a, **kw_)
                if "fused" not in seen:
                    seen["vector_capped"] = list(vector_rows or [])
                    seen["keyword_capped"] = list(keyword_rows or [])
                    seen["graph"] = list(kw_.get("graph_rows") or [])
                    seen["fused"] = list(out or [])
                return out
            return _rrf_fuse

        def rer(orig):
            def _rerank(query, fused):
                t0 = time.perf_counter()
                out, did = orig(query, fused)
                seen["rerank_ms"] = seen.get("rerank_ms", 0.0) + (time.perf_counter() - t0) * 1000
                if did and "reranked" not in seen:
                    seen["reranked"] = list(out or [])
                return out, did
            return _rerank

        self._wrap(type(S._store()), "keyword_search", kw)
        self._wrap(type(S._graph()), "vector_search", vec)
        self._wrap(S, "_rrf_fuse", fuse)
        self._wrap(S, "_rerank", rer)
        return self

    def __exit__(self, *exc) -> None:
        for owner, name, orig in reversed(self._undo):
            setattr(owner, name, orig)
        self._undo = []

    def search(self, q: str, top_k: int = rc.TOP_K) -> Dict[str, Any]:
        self.seen.clear()
        t0 = time.perf_counter()
        res = self.S.search(q, top_k=top_k)
        got = dict(self.seen)
        got["search_ms"] = (time.perf_counter() - t0) * 1000
        got["final"] = list(res.get("passages") or [])
        return got


def trace_one(S, P: "rc.Project", got: Dict[str, Any], doc: str) -> Dict[str, Any]:
    """Places of the document and of its family at every stage of one watched search."""
    def doc_of(r: Dict) -> Optional[str]:
        return r.get("doc_id") or S.doc_id_of_chunk(r.get("chunk_id"))

    def unit(d: Optional[str]) -> str:
        return P.family.get(d) or ("doc:" + str(d))

    fam = unit(doc)
    out: Dict[str, Any] = {"doc": doc, "reranked": "reranked" in got}
    out["document"] = {s: place(got.get(s), lambda r: doc_of(r) == doc) for s in STAGES}
    out["family"] = {s: place(got.get(s), lambda r: unit(doc_of(r)) == fam) for s in STAGES}
    out["sizes"] = {s: len(got.get(s) or ()) for s in ("keyword_read", "vector_read", "fused")}
    out["ms"] = {t: float(got.get(t, 0.0)) for t in ("keyword_ms", "vector_ms", "rerank_ms", "search_ms")}
    out["ms"]["rest_ms"] = max(0.0, out["ms"]["search_ms"] - out["ms"]["keyword_ms"]
                               - out["ms"]["vector_ms"] - out["ms"]["rerank_ms"])
    return out


def _median(xs: List[float]) -> float:
    return round(statistics.median(xs), 1) if xs else 0.0


def aggregate(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {"n": len(rows), "reranker_ran": sum(1 for r in rows if r["reranked"])}
    for target in TARGETS:
        t: Dict[str, Any] = {}
        for k in CUTS:
            counts = {c: 0 for c in CLASSES}
            for r in rows:
                counts[classify(r[target], k, r["reranked"])] += 1
            t["cut_%d" % k] = {"classes": counts}
        t["place"] = {s: {b: 0 for b in RANK_BUCKETS} for s in STAGES}
        for r in rows:
            for s in STAGES:
                t["place"][s][bucket(r[target][s])] += 1
        arms = {"only_keyword": 0, "only_vector": 0, "both": 0, "neither": 0}
        moved = {"up_into_cut": 0, "down_out_of_cut": 0, "stayed_in": 0, "stayed_out": 0}
        for r in rows:
            p = r[target]
            kw, ve = bool(p["keyword_read"]), bool(p["vector_read"])
            arms["both" if kw and ve else "only_keyword" if kw else "only_vector" if ve else "neither"] += 1
            if r["reranked"] and p["fused"]:
                was, now = p["fused"] <= 10, 0 < p["reranked"] <= 10
                moved["stayed_in" if was and now else "down_out_of_cut" if was else
                      "up_into_cut" if now else "stayed_out"] += 1
        t["arms"] = arms
        t["rerank_moved"] = moved
        out[target] = t
    out["keyword_read_median"] = _median([r["sizes"]["keyword_read"] for r in rows])
    out["vector_read_median"] = _median([r["sizes"]["vector_read"] for r in rows])
    out["fused_pool_median"] = _median([r["sizes"]["fused"] for r in rows])
    out["timing"] = {t: {"median": _median([r["ms"][t] for r in rows]),
                         "p90": round(rc._percentile([r["ms"][t] for r in rows], 0.9), 1)}
                     for t in TIMERS}
    return out


def _grouped(rows: List[Dict[str, Any]], P: "rc.Project") -> Dict[str, Any]:
    band = {d: rc.length_band(len(P.chunks_of.get(d, []))) for d in P.docs}
    fb = {d: rc.family_band(P.family_size.get(P.family.get(d), 1)) for d in P.docs}
    out: Dict[str, Any] = {"all": aggregate(rows), "by_length": {}, "by_family_size": {}}
    for b in rc.LENGTHS:
        part = [r for r in rows if band.get(r["doc"]) == b]
        if part:
            out["by_length"][b] = aggregate(part)
    for b in rc.FAMILY_BAND_LABELS:
        part = [r for r in rows if fb.get(r["doc"]) == b]
        if part:
            out["by_family_size"][b] = aggregate(part)
    return out


def run_trace(n: int = rc.DEFAULT_N, seed: int = rc.DEFAULT_SEED, out_path: Optional[str] = None,
              settle_first: bool = False) -> Dict[str, Any]:
    for k, v in rc.READ_ENV.items():
        os.environ[k] = v
    t0 = time.perf_counter()
    import canongraph.server as S
    folder = rc.project_folder(S)
    if out_path is not None and not rc.outside(folder, out_path):
        raise ValueError("--out must be a file outside the project folder")
    settled = 0
    if settle_first:
        for _ in range(4):
            moved = rc.settle()
            settled += moved
            if not moved:
                break
    before = rc.snapshot(folder)
    passage_rows: List[Dict[str, Any]] = []
    title_rows: List[Dict[str, Any]] = []
    skipped = 0
    try:
        P = rc.Project(S)
        if P.docs:
            S.search("warm up", top_k=1)
        sample = rc.choose_sample(P.docs, P.chunks_of, n, seed)
        titled = set()
        with Watch(S) as W:
            for doc, chunk in sample:
                q = rc.passage_query(P.text_of(chunk), P.df, P.n_passages)
                if not q:
                    skipped += 1
                    continue
                passage_rows.append(trace_one(S, P, W.search(q), doc))
                if doc not in titled:
                    titled.add(doc)
                    tq = rc.title_query(P.source.get(doc, ""))
                    if tq:
                        title_rows.append(trace_one(S, P, W.search(tq), doc))
        result: Dict[str, Any] = {
            "check": "search_trace_v1", "seed": seed, "n_requested": n,
            "size": {"documents": len(P.docs), "passages": P.n_passages},
            "passage_query": _grouped(passage_rows, P),
            "title_query": _grouped(title_rows, P),
            "no_usable_query": skipped,
        }
    finally:
        S._reset_backend()
    after = rc.snapshot(folder)
    rc.assert_unchanged(before, after)
    result["project_unchanged"] = True
    result["files_checked"] = len(before)
    result["engine_cache_files_written"] = rc.exempt_changes(before, after)
    if settle_first:
        result["settle_files_changed"] = settled
    result["run_seconds"] = round(time.perf_counter() - t0, 1)
    return scrub(result)


def render(res: Dict[str, Any]) -> str:
    lines = ["size   documents %d  passages %d" % (res["size"]["documents"], res["size"]["passages"])]
    for qk in ("passage_query", "title_query"):
        for part, groups in (("all", {"all": res[qk]["all"]}), ("by_length", res[qk]["by_length"]),
                             ("by_family_size", res[qk]["by_family_size"])):
            for name, a in groups.items():
                if not a["n"]:
                    continue
                for target in TARGETS:
                    c = a[target]["cut_10"]["classes"]
                    lines.append("%-13s %-19s %-8s n %4d  " % (qk, name, target, a["n"])
                                 + "  ".join("%s %d" % (k, c[k]) for k in CLASSES))
        a = res[qk]["all"]
        if a["n"]:
            for target in TARGETS:
                lines.append("%-13s %-8s arms %s   rerank moved %s" % (
                    qk, target, "  ".join("%s %d" % kv for kv in a[target]["arms"].items()),
                    "  ".join("%s %d" % kv for kv in a[target]["rerank_moved"].items())))
                for s in STAGES:
                    lines.append("    %-15s %s" % (s, "  ".join(
                        "%s %d" % (b, a[target]["place"][s][b]) for b in RANK_BUCKETS)))
            lines.append("%-13s rows read: keyword %.0f  vector %.0f  pool %.0f   reranker ran %d of %d" % (
                qk, a["keyword_read_median"], a["vector_read_median"], a["fused_pool_median"],
                a["reranker_ran"], a["n"]))
            lines.append("%-13s ms median / p90: " % qk + "  ".join(
                "%s %.0f / %.0f" % (t, a["timing"][t]["median"], a["timing"][t]["p90"]) for t in TIMERS))
    lines.append("project unchanged: %s (%d files checked)  run %.0f s" % (
        res["project_unchanged"], res["files_checked"], res["run_seconds"]))
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Where a known passage drops out of search "
                                 "(numbers only). Run it on a private COPY of a project.")
    ap.add_argument("--project", help="the project's name (sets CANONGRAPH_PROFILE)")
    ap.add_argument("--out", required=True, help="where to write the JSON: a file OUTSIDE the project")
    ap.add_argument("--n", type=int, default=rc.DEFAULT_N)
    ap.add_argument("--seed", type=int, default=rc.DEFAULT_SEED)
    ap.add_argument("--settle", action="store_true")
    a = ap.parse_args(argv)
    if a.project:
        os.environ["CANONGRAPH_PROFILE"] = a.project
    if not (os.environ.get("CANONGRAPH_PROFILE") or
            (os.environ.get("CG_DATA_DIR") and os.environ.get("CG_TOPOLOGY"))):
        print("name the project: --project NAME (with CANONGRAPH_HOME set)", file=sys.stderr)
        return 2
    if REPO not in sys.path:
        sys.path.insert(0, REPO)
    try:
        res = run_trace(a.n, a.seed, a.out, settle_first=a.settle)
    except rc.ProjectChanged as e:
        print("STOP: " + str(e), file=sys.stderr)
        return 3
    except rc.ScrubError as e:
        print("STOP: the output held a value that is not allowed (" + str(e) + "); nothing written",
              file=sys.stderr)
        return 4
    except ValueError as e:
        print("STOP: " + str(e), file=sys.stderr)
        return 2
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(res, indent=2, sort_keys=True) + "\n")
    print(render(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
