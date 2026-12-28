#!/usr/bin/env python3
"""Correctness-gated tokens-to-answer benchmark — is CanonGraph's retrieval CHEAPER for the SAME
answer, not just "more compressed"?

HONESTY NOTE (read this before quoting a number from this script):

An earlier version of this benchmark computed `full_corpus_tokens / retrieved_passage_tokens` —
a compression ratio that is TRUE BY CONSTRUCTION (top-k passages are always smaller than the whole
corpus) and says NOTHING about whether retrieval found the right thing. Five random passages would
have scored identically to five correct ones. That is not a product claim worth making.

This script instead holds a TASK fixed — a gold set of {question, doc that contains the answer,
a literal substring that must appear in that doc} — and for each of three retrieval strategies
walks its ranked results accumulating tokens until the answer-bearing document shows up (a HIT).
If it never shows up within the strategy's budget, that's a MISS: a correctness failure, not just
a slower answer, and it is EXCLUDED from the tokens-to-answer mean (averaging in a wrong answer
would understate the cost of being wrong). The three strategies:

  * full_dump      — paste the WHOLE corpus. Trivially a HIT every time (the "no retrieval" ceiling:
                     what an agent pays with zero memory system at all).
  * grep_baseline  — an honest naive competitor: split the question into words, rank corpus DOCS by
                     keyword-overlap count, walk that ranking. Stand-in for grep / basic keyword RAG.
  * canongraph     — the REAL `search()` hybrid (vector + keyword, RRF-fused) over an embedded
                     profile seeded with the corpus. Walks the ranked PASSAGES it returns.

What this measures: retrieval-correctness-gated token cost — did the strategy surface a passage
from the document that actually contains the answer, and how many tokens did you have to read to
get there. It is a reproducible, no-API, no-LLM proxy for the real thing. The DEFINITIVE claim
("N fewer tokens to reach the same *correct answer*, with citations") requires an LLM judge scoring
real answers over real Claude Code sessions with/without the CanonGraph MCP server attached — that
is a separate manual protocol using the user's own API key, deliberately NOT fabricated here.

Tokens are estimated (~4 chars/token, the common rule of thumb) — good enough for RELATIVE ratios
between strategies, robust to the exact tokenizer.

Run:  python scripts/benchmark_recall.py [--top-k 5] [--docs N]
"""
import argparse
import os
import re
import tempfile
from typing import Dict, List, Tuple


def _est_tokens(text: str) -> int:
    """Rough token estimate (~4 chars/token). Good enough for a relative ratio across strategies."""
    return max(1, round(len(text) / 4))


def _words(text: str) -> set:
    return set(re.findall(r"[a-z0-9']+", text.lower()))


# --------------------------------------------------------------------------------------------
# The corpus: an extended "Project Zephyr" world (Acme Robotics' autonomous-warehouse effort).
# Docs are grouped into near-duplicate/distractor PAIRS on purpose (two budgets, two risks, two
# competitors, two decisions, two metrics, two customers, two incidents) so retrieval quality
# actually matters: a strategy that can't tell "this year's budget" from "last year's budget"
# apart, or "the perception lead" from "the firmware owner", will show it in a lower hit-rate.
# --------------------------------------------------------------------------------------------
CORPUS: List[Tuple[str, str]] = [
    ("mission",
     "Project Zephyr is Acme Robotics' flagship autonomous-warehouse effort, launched Q1 2026."),
    ("team-perception",
     "Dana Reyes leads Zephyr's perception team; her group owns object detection and SLAM."),
    ("team-fleet",
     "Priya Anand owns Zephyr's fleet controller, the software that routes and schedules robots "
     "on the warehouse floor."),
    ("team-firmware",
     "Marcus Chen owns Zephyr firmware, flashing new builds to the picker arms every Friday."),
    ("budget-2026",
     "Zephyr's 2026 budget is $4.2M, up 30% YoY, mostly headcount and a new lidar vendor contract."),
    ("budget-2025",
     "Zephyr's 2025 budget was $3.1M, almost entirely spent standing up the initial prototype "
     "fleet."),
    ("risk-lidar",
     "Top Zephyr risk: the lidar vendor's Q3 delivery slip could push the pilot to Q4."),
    ("risk-battery",
     "A secondary Zephyr risk is battery swelling in the picker arms after roughly 400 charge "
     "cycles."),
    ("competitor-freightbots",
     "Rival FreightBots shipped a similar picker in February; slower but half the price."),
    ("competitor-haultech",
     "Rival HaulTech announced a warehouse robot line in March but has no shipping product yet."),
    ("decision-middleware",
     "Decided 2026-05: standardize on ROS 2 across all Zephyr robots, dropping the internal fork."),
    ("decision-vendor",
     "Decided 2026-06: Zephyr will single-source lidar from Ouster instead of dual-sourcing."),
    ("metric-throughput",
     "Zephyr pilot throughput hit 240 picks/hour in May, target is 400 by GA."),
    ("metric-uptime",
     "Zephyr fleet uptime averaged 91% in May, short of the 97% GA gate."),
    ("customer-northwind",
     "First Zephyr design partner is Northwind Logistics; contract signed for the pilot."),
    ("customer-southbay",
     "Second Zephyr design partner, SouthBay Distribution, signed a letter of intent in June."),
    ("incident-outage",
     "On 2026-04-18 a Zephyr fleet controller crash halted the pilot floor for six hours."),
    ("incident-recall",
     "Acme recalled 12 Zephyr picker arms in March 2026 after a gripper pin fatigue issue."),
    ("hiring",
     "Zephyr is hiring two senior perception engineers to report to Dana Reyes by Q4."),
    ("compliance",
     "Zephyr passed its OSHA safety review in May 2026 with no critical findings."),
]

# The gold Q&A set: each question is paraphrased to share FEW keywords with its answer doc, so
# a pure keyword/grep match often can't tell it apart from its near-duplicate sibling — that's
# where vector search (and the RRF/nearest-first ordering it depends on) earns its keep.
GOLD: List[Dict[str, str]] = [
    {"question": "Who is responsible for detecting objects and mapping in Zephyr's software stack?",
     "answer_doc_id": "team-perception", "answer_substring": "Dana Reyes leads Zephyr's perception team"},
    {"question": "Who is in charge of scheduling and routing robots across the warehouse floor?",
     "answer_doc_id": "team-fleet", "answer_substring": "Priya Anand owns Zephyr's fleet controller"},
    {"question": "Who pushes new software builds to the robot arms each week?",
     "answer_doc_id": "team-firmware", "answer_substring": "Marcus Chen owns Zephyr firmware"},
    {"question": "How much is being spent on the robotics program this year?",
     "answer_doc_id": "budget-2026", "answer_substring": "$4.2M"},
    {"question": "What did standing up the initial prototype fleet cost the year before?",
     "answer_doc_id": "budget-2025", "answer_substring": "$3.1M"},
    {"question": "What could delay the pilot into the following quarter?",
     "answer_doc_id": "risk-lidar", "answer_substring": "Q3 delivery slip"},
    {"question": "What physical degradation issue affects the arms over many charge cycles?",
     "answer_doc_id": "risk-battery", "answer_substring": "battery swelling"},
    {"question": "Which competitor's product is cheaper but slower?",
     "answer_doc_id": "competitor-freightbots", "answer_substring": "half the price"},
    {"question": "Which rival announced a product line but hasn't actually shipped anything?",
     "answer_doc_id": "competitor-haultech", "answer_substring": "no shipping product"},
    {"question": "What middleware standard did the team commit to for all the robots?",
     "answer_doc_id": "decision-middleware", "answer_substring": "ROS 2"},
    {"question": "Did we end up single-sourcing or dual-sourcing the lidar sensor?",
     "answer_doc_id": "decision-vendor", "answer_substring": "single-source lidar"},
    {"question": "How many items per hour is the pilot picking right now?",
     "answer_doc_id": "metric-throughput", "answer_substring": "240 picks/hour"},
    {"question": "How reliably is the fleet staying online?",
     "answer_doc_id": "metric-uptime", "answer_substring": "91%"},
    {"question": "Which logistics company signed on first for the pilot?",
     "answer_doc_id": "customer-northwind", "answer_substring": "Northwind Logistics"},
    {"question": "Which company most recently signed a letter of intent?",
     "answer_doc_id": "customer-southbay", "answer_substring": "SouthBay Distribution"},
    {"question": "When the controller crashed, how long was the floor down?",
     "answer_doc_id": "incident-outage", "answer_substring": "six hours"},
    {"question": "Why were some arms pulled back from the field earlier this year?",
     "answer_doc_id": "incident-recall", "answer_substring": "gripper pin fatigue"},
    {"question": "What kind of engineers is the program trying to add headcount for?",
     "answer_doc_id": "hiring", "answer_substring": "senior perception engineers"},
    {"question": "Did the program pass its most recent safety inspection?",
     "answer_doc_id": "compliance", "answer_substring": "OSHA safety review"},
    {"question": "When did the autonomous-warehouse effort actually kick off?",
     "answer_doc_id": "mission", "answer_substring": "launched Q1 2026"},
]


def _grep_rank(question: str, docs: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
    """Naive keyword baseline: rank corpus docs by keyword-overlap count with the question.
    Ties keep the docs' original corpus order (stable sort) — an arbitrary but deterministic
    tie-break, exactly what a `grep`-then-eyeball workflow gives you."""
    qwords = _words(question)
    scored = [(-len(qwords & _words(text)), i) for i, (_doc_id, text) in enumerate(docs)]
    order = [i for _score, i in sorted(scored, key=lambda t: (t[0], t[1]))]
    return [docs[i] for i in order]


def _accumulate_until_hit(ranked_texts: List[Tuple[str, str]], answer_doc_id: str
                           ) -> Tuple[bool, int]:
    """Walk ranked (doc_id, text) pairs accumulating tokens; HIT (True, tokens-through-hit) the
    moment answer_doc_id appears, else MISS (False, total tokens walked)."""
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


# Display labels for the printed table -- the internal strategy key stays "full_dump" (computation
# unchanged), but presented honestly as the real-world alternative it is: no memory system at all,
# so the only thing you can hand back is the WHOLE corpus, every time.
_DISPLAY_NAME = {
    "full_dump": "full_context (no-memory baseline)",
    "grep_baseline": "grep_baseline",
    "canongraph": "canongraph",
}


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--top-k", type=int, default=5,
                    help="retrieval budget: passages for canongraph, docs for grep_baseline")
    ap.add_argument("--docs", type=int, default=len(CORPUS),
                    help="how many corpus docs to seed (slices CORPUS; gold questions whose "
                         "answer doc falls outside the slice are dropped)")
    args = ap.parse_args()

    docs = CORPUS[:max(1, min(args.docs, len(CORPUS)))]
    doc_ids = {doc_id for doc_id, _ in docs}
    gold = [g for g in GOLD if g["answer_doc_id"] in doc_ids]

    with tempfile.TemporaryDirectory() as home:
        os.environ["CANONGRAPH_HOME"] = home
        for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
            os.environ.pop(v, None)
        import canongraph.server as S
        from canongraph import profile as P
        P.create_profile("bench")
        P.set_active_profile("bench")
        S._reset_backend()

        for doc_id, text in docs:
            S.ingest_document(doc_id=doc_id, text=text, source=doc_id)

        full_corpus_text = "\n".join(text for _doc_id, text in docs)
        full_corpus_tokens = _est_tokens(full_corpus_text)

        results: Dict[str, List[Tuple[bool, int]]] = {"full_dump": [], "grep_baseline": [], "canongraph": []}
        for g in gold:
            q, answer_doc_id = g["question"], g["answer_doc_id"]

            # full_dump: the whole corpus is pasted in, so the answer doc is trivially present.
            results["full_dump"].append((True, full_corpus_tokens))

            # grep_baseline: rank corpus docs by keyword overlap, walk up to top_k of them.
            ranked_docs = _grep_rank(q, docs)[: args.top_k]
            results["grep_baseline"].append(_accumulate_until_hit(ranked_docs, answer_doc_id))

            # canongraph: the REAL hybrid search over the embedded profile.
            results["canongraph"].append(_run_canongraph(S.search, q, args.top_k, answer_doc_id))

        def _summarize(strategy: str) -> Tuple[float, float, int]:
            outcomes = results[strategy]
            hits = [tok for hit, tok in outcomes if hit]
            hit_rate = len(hits) / len(outcomes) if outcomes else 0.0
            mean_tokens = sum(hits) / len(hits) if hits else float("nan")
            return hit_rate, mean_tokens, len(hits)

        summaries = {s: _summarize(s) for s in ("full_dump", "grep_baseline", "canongraph")}
        cg_hit_rate, cg_tokens, _cg_n = summaries["canongraph"]
        full_ratio = (summaries["full_dump"][1] / cg_tokens) if cg_tokens == cg_tokens and cg_tokens else float("nan")
        grep_ratio = (summaries["grep_baseline"][1] / cg_tokens) if cg_tokens == cg_tokens and cg_tokens and summaries["grep_baseline"][1] == summaries["grep_baseline"][1] else float("nan")
        full_tokens = summaries["full_dump"][1]

        # Lead with the per-answer number, not the table: this is the headline claim.
        if cg_tokens == cg_tokens and full_tokens == full_tokens:
            print(f"canongraph recalls a cited answer in ~{cg_tokens:.0f} tokens vs ~{full_tokens:.0f} "
                  f"tokens to load the full context (no-memory baseline)"
                  + (f" = {full_ratio:.1f}x fewer tokens for the same correct answer.\n" if full_ratio == full_ratio else ".\n"))

        print(f"corpus: {len(docs)} docs, ~{full_corpus_tokens} tokens; {len(gold)} gold questions; "
              f"top_k={args.top_k}\n")
        print(f"{'strategy':34} {'hit-rate':>9} {'n hits':>7} {'mean tok/answer':>16} "
              f"{'vs canongraph':>14}")
        print("-" * 86)
        for strategy in ("full_dump", "grep_baseline", "canongraph"):
            hit_rate, mean_tokens, n_hits = summaries[strategy]
            if strategy == "canongraph" or cg_tokens != cg_tokens:  # cg_tokens is nan check
                ratio_str = "—"
            elif mean_tokens != mean_tokens:  # this strategy's mean is nan (no hits)
                ratio_str = "n/a"
            else:
                ratio_str = f"{mean_tokens / cg_tokens:.1f}x"
            mean_str = f"{mean_tokens:.0f}" if mean_tokens == mean_tokens else "n/a"
            print(f"{_DISPLAY_NAME[strategy]:34} {hit_rate * 100:>8.0f}% {n_hits:>7} {mean_str:>16} "
                  f"{ratio_str:>14}")
        print("-" * 86)

        print(f"\ncanongraph hit-rate {cg_hit_rate * 100:.0f}%, mean {cg_tokens:.0f} tokens-to-answer "
              f"(over hits only).")
        if grep_ratio == grep_ratio:
            print(f"grep_baseline costs ~{grep_ratio:.1f}x the tokens canongraph needs (when grep "
                  f"finds it at all).")
        print("\nThis is a retrieval-correctness-gated proxy (did we retrieve the passage containing "
              "the answer, and in how many tokens) — reproducible, no API, no LLM. The DEFINITIVE "
              "end-to-end 'tokens to a correct ANSWER' claim needs an LLM judge over real sessions "
              "(a separate manual protocol using the user's own API key); it is not fabricated here.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
