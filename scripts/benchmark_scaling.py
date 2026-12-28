#!/usr/bin/env python3
"""T2 — the scaling curve: savings GROW as your memory grows.

HONESTY NOTE (read this before quoting a number from this script):

The baseline here, `full_context`, is "no memory system at all: to answer a question you must
paste/re-load the WHOLE corpus" -- not grep, not a naive keyword search. That is the real
alternative to a memory system: without one, nothing is selectively retrievable, so the entire
accumulated context is the only thing you can hand back to the model. `canongraph` is the REAL
`search()` hybrid (vector + keyword, RRF-fused) over an embedded profile seeded with the same
corpus, walked top-k-first, accumulating tokens until the passage that actually answers the
question shows up (a correctness-gated hit, same discipline as `benchmark_recall.py`).

This script sweeps the corpus size N and shows the SHAPE of the two costs as the memory grows:
`full_context` tokens grow ~linearly with N (you're pasting more and more), while `canongraph`
tokens-to-a-cited-answer stay ~FLAT (a fixed top-k walk over ranked passages doesn't get more
expensive just because there's more stuff behind it) -- so the ratio between them climbs with N.
That climbing ratio is the "your memory pays off more over time" claim, made reproducible.

Tokens are estimated (~4 chars/token) -- the same `_est_tokens` rule of thumb used throughout
this benchmark suite; good for RELATIVE ratios, not an exact tokenizer count.

Run:  python scripts/benchmark_scaling.py [--top-k 5] [--sweep 10,25,50,100,250,500]
                                           [--max-n N] [--csv path] [--svg path]
"""
import argparse
import csv
import os
import tempfile
from typing import Dict, List, Tuple


def _est_tokens(text: str) -> int:
    """Rough token estimate (~4 chars/token). Kept identical to benchmark_recall.py's helper so
    numbers stay comparable across the benchmark suite."""
    return max(1, round(len(text) / 4))


# --------------------------------------------------------------------------------------------
# The corpus: an extension of the "Project Zephyr" world (see benchmark_recall.py) -- a second,
# larger-scale program, "Zephyr-Scale", so this benchmark's corpus is independent of that one's.
#
# ANCHORS are a small, fixed set of documents holding the facts the gold questions need. They are
# ingested FIRST and are a subset of every sweep point (the smallest default sweep value is 10,
# comfortably above len(ANCHORS)) -- so the same gold Q&A set is answerable at every N, which is
# what makes the "canongraph stays flat as N grows" comparison honest (same task, bigger haystack).
#
# Everything past the anchors is FILLER: deterministic, coherent, and grows the haystack without
# ever touching the anchor facts. Both are generated from an index alone -- no randomness, no
# wall-clock -- so re-running this script (or CI) reproduces the exact same corpus.
# --------------------------------------------------------------------------------------------
ANCHORS: List[Tuple[str, str]] = [
    ("anchor-mission",
     "Zephyr-Scale is Acme Robotics' distributed warehouse-mesh initiative, chartered in Q1 2026 "
     "to keep a thousand robots synchronized across twelve sites."),
    ("anchor-lead",
     "Priya Anand leads Zephyr-Scale's mesh-coordination team, responsible for keeping robot "
     "fleets in sync across every site."),
    ("anchor-budget",
     "Zephyr-Scale's 2026 budget is $9.6M, funding a new inter-site radio backbone."),
    ("anchor-risk",
     "Zephyr-Scale's top cross-site risk is clock drift between site controllers exceeding "
     "400 milliseconds."),
    ("anchor-metric",
     "Zephyr-Scale mesh latency averaged 68ms across sites in May, target is under 50ms by GA."),
    ("anchor-vendor",
     "Zephyr-Scale single-sources its inter-site radios from Aeronet after a 2026-05 decision."),
]

# Paraphrased questions sharing few keywords with their answer doc, so a strategy has to actually
# retrieve the right passage rather than pattern-match on shared vocabulary.
GOLD: List[Dict[str, str]] = [
    {"question": "When was the thousand-robot cross-site synchronization program chartered?",
     "answer_doc_id": "anchor-mission", "answer_substring": "chartered in Q1 2026"},
    {"question": "Who is responsible for keeping robot fleets synchronized across sites?",
     "answer_doc_id": "anchor-lead", "answer_substring": "Priya Anand leads Zephyr-Scale"},
    {"question": "What is being spent on the cross-site mesh program this year?",
     "answer_doc_id": "anchor-budget", "answer_substring": "$9.6M"},
    {"question": "What timing issue between site controllers poses the biggest cross-site risk?",
     "answer_doc_id": "anchor-risk", "answer_substring": "clock drift"},
    {"question": "How much delay is there right now between robots on different sites?",
     "answer_doc_id": "anchor-metric", "answer_substring": "68ms"},
    {"question": "Which supplier was chosen for the inter-site radios?",
     "answer_doc_id": "anchor-vendor", "answer_substring": "Aeronet"},
]

_SUBSYSTEMS = ["telemetry", "power", "chassis", "vision", "comms", "scheduler", "safety",
               "docking", "mapping", "audio", "thermal", "routing", "gripper", "calibration",
               "logging", "actuation", "networking", "storage", "diagnostics", "charging"]
_SITES = ["Site-A", "Site-B", "Site-C", "Site-D", "Site-E", "Site-F", "Site-G", "Site-H"]

DEFAULT_SWEEP = [10, 25, 50, 100, 250, 500]


def _filler_doc(i: int) -> Tuple[str, str]:
    """A deterministic, coherent filler document seeded ONLY by its index -- no randomness, no
    wall-clock. Extends the Zephyr-Scale world with distractor subsystem-status notes so the
    corpus grows without ever repeating or touching an anchor fact."""
    subsystem = _SUBSYSTEMS[i % len(_SUBSYSTEMS)]
    site = _SITES[i % len(_SITES)]
    build = 1000 + i
    tickets = i % 47
    doc_id = f"filler-{i:04d}"
    text = (f"Zephyr-Scale subsystem note #{i}: the {subsystem} module at {site} passed its "
            f"nightly regression suite on build {build}, leaving {tickets} open low-priority "
            f"tickets.")
    return doc_id, text


def _corpus_for_n(n: int) -> List[Tuple[str, str]]:
    n_fillers = max(0, n - len(ANCHORS))
    return list(ANCHORS) + [_filler_doc(i) for i in range(n_fillers)]


def _accumulate_until_hit(ranked_texts: List[Tuple[str, str]], answer_doc_id: str
                           ) -> Tuple[bool, int]:
    total = 0
    for doc_id, text in ranked_texts:
        total += _est_tokens(text)
        if doc_id == answer_doc_id:
            return True, total
    return False, total


def _run_canongraph(search_fn, question: str, top_k: int, answer_doc_id: str) -> Tuple[bool, int]:
    res = search_fn(question, top_k=top_k)
    passages = res.get("passages", [])
    ranked = [(p.get("source"), p.get("text", "")) for p in passages]
    return _accumulate_until_hit(ranked, answer_doc_id)


def run_sweep(sweep: List[int], top_k: int = 5, home: str = None) -> List[Dict]:
    """Run the real sweep against the embedded backend. Ingests cumulatively (each successive N
    only adds the NEW filler docs since the previous N), which mirrors the real-world story --
    "your memory grows over time" -- rather than rebuilding from scratch at every point."""
    sweep = sorted(set(sweep))
    own_tmpdir = None
    if home is None:
        own_tmpdir = tempfile.TemporaryDirectory()
        home = own_tmpdir.name
    try:
        os.environ["CANONGRAPH_HOME"] = home
        for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
            os.environ.pop(v, None)
        import canongraph.server as S
        from canongraph import profile as P
        profile_name = "bench-scaling"
        P.create_profile(profile_name)
        P.set_active_profile(profile_name)
        S._reset_backend()

        ingested_ids = set()
        rows: List[Dict] = []
        for n in sweep:
            docs = _corpus_for_n(n)
            for doc_id, text in docs:
                if doc_id not in ingested_ids:
                    S.ingest_document(doc_id=doc_id, text=text, source=doc_id)
                    ingested_ids.add(doc_id)

            full_context_text = "\n".join(text for _doc_id, text in docs)
            full_context_tokens = _est_tokens(full_context_text)

            hit_tokens = []
            for g in GOLD:
                hit, tok = _run_canongraph(S.search, g["question"], top_k, g["answer_doc_id"])
                if hit:
                    hit_tokens.append(tok)
            canongraph_tokens = (sum(hit_tokens) / len(hit_tokens)) if hit_tokens else float("nan")

            ratio = (full_context_tokens / canongraph_tokens
                      if canongraph_tokens == canongraph_tokens and canongraph_tokens else float("nan"))
            rows.append({
                "n": n,
                "full_context_tokens": full_context_tokens,
                "canongraph_tokens": canongraph_tokens,
                "ratio": ratio,
                "hits": len(hit_tokens),
                "gold_n": len(GOLD),
            })
        return rows
    finally:
        if own_tmpdir is not None:
            own_tmpdir.cleanup()


def write_csv(rows: List[Dict], path: str) -> None:
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["n", "full_context_tokens", "canongraph_tokens",
                                               "hits", "gold_n", "ratio"])
        writer.writeheader()
        for r in rows:
            writer.writerow({
                "n": r["n"],
                "full_context_tokens": round(r["full_context_tokens"]),
                "canongraph_tokens": round(r["canongraph_tokens"]),
                "hits": r["hits"],            # HONESTY: hit-rate travels with the ratio in the CSV too
                "gold_n": r["gold_n"],
                "ratio": round(r["ratio"], 2),
            })


def write_svg(rows: List[Dict], path: str) -> None:
    with open(path, "w") as f:
        f.write(render_svg(rows))


def render_svg(rows: List[Dict]) -> str:
    """A small, self-contained, stdlib-only SVG line chart -- no matplotlib/numpy. Two lines
    (full_context, canongraph) plotted against N, on a plain light background so it drops
    straight into a README (theme-neutral: readable on light OR dark surrounding pages since
    it carries its own opaque white plot background)."""
    W, H = 640, 400
    margin_l, margin_r, margin_t, margin_b = 70, 20, 40, 50
    plot_w = W - margin_l - margin_r
    plot_h = H - margin_t - margin_b

    ns = [r["n"] for r in rows]
    n_min, n_max = min(ns), max(ns)
    n_span = (n_max - n_min) or 1

    all_tokens = [r["full_context_tokens"] for r in rows] + [r["canongraph_tokens"] for r in rows]
    y_max = max(all_tokens) * 1.1 if all_tokens else 1.0
    y_max = y_max or 1.0

    def x_px(n: float) -> float:
        return margin_l + (n - n_min) / n_span * plot_w

    def y_px(tok: float) -> float:
        return margin_t + plot_h - (tok / y_max * plot_h)

    def polyline(key: str) -> str:
        pts = " ".join(f"{x_px(r['n']):.1f},{y_px(r[key]):.1f}" for r in rows)
        return pts

    full_pts = polyline("full_context_tokens")
    cg_pts = polyline("canongraph_tokens")

    # X-axis ticks at each sweep point; a handful of Y gridlines.
    x_ticks = "".join(
        f'<line x1="{x_px(n):.1f}" y1="{margin_t}" x2="{x_px(n):.1f}" y2="{margin_t + plot_h}" '
        f'stroke="#e5e5e5" stroke-width="1"/>'
        f'<text x="{x_px(n):.1f}" y="{margin_t + plot_h + 18}" font-size="11" fill="#333" '
        f'text-anchor="middle">{n}</text>'
        for n in ns
    )
    y_tick_count = 4
    y_ticks = ""
    for i in range(y_tick_count + 1):
        val = y_max * i / y_tick_count
        y = y_px(val)
        y_ticks += (
            f'<line x1="{margin_l}" y1="{y:.1f}" x2="{margin_l + plot_w}" y2="{y:.1f}" '
            f'stroke="#eeeeee" stroke-width="1"/>'
            f'<text x="{margin_l - 8}" y="{y + 4:.1f}" font-size="11" fill="#333" '
            f'text-anchor="end">{int(round(val))}</text>'
        )

    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" font-family="Helvetica, Arial, sans-serif">
  <rect x="0" y="0" width="{W}" height="{H}" fill="#ffffff"/>
  <text x="{W / 2:.0f}" y="20" font-size="14" fill="#111" text-anchor="middle" font-weight="bold">Tokens to a cited answer vs loading full context, as memory grows</text>
  {y_ticks}
  {x_ticks}
  <line x1="{margin_l}" y1="{margin_t}" x2="{margin_l}" y2="{margin_t + plot_h}" stroke="#333" stroke-width="1.5"/>
  <line x1="{margin_l}" y1="{margin_t + plot_h}" x2="{margin_l + plot_w}" y2="{margin_t + plot_h}" stroke="#333" stroke-width="1.5"/>
  <text x="{margin_l + plot_w / 2:.0f}" y="{H - 8}" font-size="12" fill="#333" text-anchor="middle">corpus size N (documents)</text>
  <text x="16" y="{margin_t + plot_h / 2:.0f}" font-size="12" fill="#333" text-anchor="middle" transform="rotate(-90 16 {margin_t + plot_h / 2:.0f})">estimated tokens</text>
  <polyline points="{full_pts}" fill="none" stroke="#c0392b" stroke-width="2.5"/>
  <polyline points="{cg_pts}" fill="none" stroke="#2471a3" stroke-width="2.5"/>
  <circle cx="0" cy="0" r="0" fill="none"/>
  <g font-size="12">
    <rect x="{margin_l + 10}" y="{margin_t + 4}" width="12" height="12" fill="#c0392b"/>
    <text x="{margin_l + 26}" y="{margin_t + 14}" fill="#333">full_context (no-memory baseline)</text>
    <rect x="{margin_l + 10}" y="{margin_t + 22}" width="12" height="12" fill="#2471a3"/>
    <text x="{margin_l + 26}" y="{margin_t + 32}" fill="#333">canongraph (tokens to cited answer)</text>
  </g>
</svg>
"""
    return svg


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--top-k", type=int, default=10,
                    help="canongraph retrieval budget (passages)")
    ap.add_argument("--sweep", default=",".join(str(n) for n in DEFAULT_SWEEP),
                    help="comma-separated corpus sizes to sweep")
    ap.add_argument("--max-n", type=int, default=None,
                    help="cap the sweep to values <= this (keeps runs fast, e.g. in tests)")
    ap.add_argument("--csv", default=None, help="write the (N, full_context, canongraph, ratio) curve here")
    ap.add_argument("--svg", default=None, help="write a self-contained SVG line chart here")
    args = ap.parse_args()

    sweep = [int(x) for x in args.sweep.split(",") if x.strip()]
    if args.max_n is not None:
        sweep = [n for n in sweep if n <= args.max_n]
    if not sweep:
        print("no sweep points <= --max-n; nothing to do")
        return 1

    rows = run_sweep(sweep, top_k=args.top_k)

    print(f"T2 scaling curve -- baseline is 'full_context (no-memory baseline)': re-loading the "
          f"WHOLE corpus, not grep. {len(GOLD)} gold questions per N, top_k={args.top_k}.\n")
    # HONESTY (review fix): the `hit-rate` column is REQUIRED reading — `canongraph_tok` and `ratio`
    # are computed ONLY over questions canongraph actually retrieved (hits). If hit-rate < 100%, the
    # ratio is "on the questions it answered", NOT "the same questions, just cheaper". A hit-rate
    # that DROPS as N grows means the flat/cheap line is partly canongraph missing harder questions
    # at a fixed top-k -- read the ratio together with hit-rate, never alone.
    print(f"{'N':>6} {'full_context_tok':>18} {'canongraph_tok':>16} {'hit-rate':>10} {'ratio*':>10}")
    print("-" * 66)
    for r in rows:
        cg = r["canongraph_tokens"]
        cg_str = f"{cg:.0f}" if cg == cg else "n/a"
        ratio_str = f"{r['ratio']:.1f}x" if r["ratio"] == r["ratio"] else "n/a"
        hr = f"{r['hits']}/{r['gold_n']}"
        print(f"{r['n']:>6} {r['full_context_tokens']:>18.0f} {cg_str:>16} {hr:>10} {ratio_str:>10}")
    print("-" * 66)
    print("* ratio & canongraph_tok are over HITS ONLY -- read them with hit-rate, not alone.")

    all_full_hits = all(r["hits"] == r["gold_n"] for r in rows)
    first, last = rows[0], rows[-1]
    if first["canongraph_tokens"] == first["canongraph_tokens"] and last["canongraph_tokens"] == last["canongraph_tokens"]:
        print(f"\nAt N={first['n']} (answered {first['hits']}/{first['gold_n']}): canongraph answers "
              f"in ~{first['canongraph_tokens']:.0f} tokens vs ~{first['full_context_tokens']:.0f} to "
              f"load the full context = {first['ratio']:.1f}x.")
        print(f"At N={last['n']} (answered {last['hits']}/{last['gold_n']}): canongraph answers in "
              f"~{last['canongraph_tokens']:.0f} tokens vs ~{last['full_context_tokens']:.0f} to load "
              f"the full context = {last['ratio']:.1f}x.")
    if not all_full_hits:
        print("\nNOTE: hit-rate is NOT 100% at every N -- at a fixed top-k, some questions fall out "
              "of the retrieved window as the corpus grows. The climbing ratio is therefore part "
              "cheaper-recall and part fewer-questions-answered; both are shown so the number is "
              "read honestly. Raise --top-k to trade a few tokens for higher hit-rate.")
    print("\ncanongraph tokens-to-cited-answer (over hits) stay roughly FLAT as the corpus grows "
          "(fixed top-k walk over ranked passages); full_context (no-memory baseline) grows with "
          "every document you add. This is a retrieval-correctness-gated proxy (~4 chars/token "
          "estimate), reproducible with no API and no LLM. Read the ratio WITH the hit-rate column.")

    if args.csv:
        write_csv(rows, args.csv)
        print(f"\ncsv written: {args.csv}")
    if args.svg:
        write_svg(rows, args.svg)
        print(f"svg written: {args.svg}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
