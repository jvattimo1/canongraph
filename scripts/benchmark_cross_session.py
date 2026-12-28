#!/usr/bin/env python3
"""T3 -- cross-session reconstruction: you don't re-explain yourself every session.

HONESTY NOTE (read this before quoting a number from this script):

The baseline here, `no_memory`, is "you must re-supply the accumulated context of ALL M prior
sessions" -- not grep, not a summary. Without a persistent memory, a model retains nothing
across sessions, so the only way to make a fact from session #1 available again in session M+1
is to re-paste (or re-explain) everything you've told it so far. That cost GROWS with M.
`canongraph` is the REAL `search()` hybrid over an embedded profile that has one document per
session ingested as it happened; answering the same question is ONE recall, walked top-k-first,
accumulating tokens until the session-1 passage that actually contains the fact shows up (a
correctness-gated hit, same discipline as `benchmark_recall.py` / `benchmark_scaling.py`).

Model: M prior sessions have happened. Session #1 established a fact (e.g. a policy, a decision)
that a question NOW needs. Sweep M and watch the ratio between `no_memory` and `canongraph`
climb -- the "savings compound the longer a project runs" story.

Tokens are estimated (~4 chars/token), same convention as the rest of this benchmark suite.

Run:  python scripts/benchmark_cross_session.py [--top-k 5] [--sweep 1,3,5,10,20] [--csv path]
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


DEFAULT_SWEEP = [1, 3, 5, 10, 20]

# Facts established in session #1 that a LATER session needs -- the thing you'd otherwise have
# to re-explain from scratch every time memory doesn't persist across sessions.
_SESSION1_FACTS: List[Tuple[str, str]] = [
    ("The team decided the API deploy-key rotation policy is every 90 days, enforced by CI.",
     "every 90 days"),
    ("The staging database for Project Kestrel lives in the us-west-2 region, not us-east-1.",
     "us-west-2"),
    ("Kestrel's on-call rotation owner for the payments service is Sam Ibarra.",
     "Sam Ibarra"),
]

GOLD: List[Dict[str, str]] = [
    {"question": "How often are API deploy keys supposed to be rotated?",
     "answer_doc_id": "session-1", "answer_substring": "every 90 days"},
    {"question": "Which AWS region hosts the Kestrel staging database?",
     "answer_doc_id": "session-1", "answer_substring": "us-west-2"},
    {"question": "Who is on-call for the payments service in Kestrel?",
     "answer_doc_id": "session-1", "answer_substring": "Sam Ibarra"},
]

_TOPICS = ["frontend refactor", "onboarding docs", "load-test tuning", "billing edge cases",
           "search relevance", "CI flakiness", "log retention", "auth token expiry",
           "cache invalidation", "queue backpressure", "release notes", "dashboard redesign",
           "test flakiness triage", "schema migration", "rate limiting", "retry policy",
           "webhook signing", "feature flag cleanup", "incident postmortem", "cost report"]


def _session_text(session_num: int) -> str:
    """A deterministic, coherent session transcript summary seeded ONLY by its own index -- no
    randomness, no wall-clock. Session #1 carries the facts the gold questions need; every other
    session is an unrelated distractor topic, so growing M never touches the session-1 facts."""
    if session_num == 1:
        return " ".join(fact for fact, _sub in _SESSION1_FACTS)
    topic = _TOPICS[(session_num - 2) % len(_TOPICS)]
    return (f"Session #{session_num} covered {topic}: the team reviewed open items, agreed next "
            f"steps, and closed out {session_num % 7} follow-up tasks from the prior sync.")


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
    """Run the real sweep against the embedded backend. Sessions accumulate cumulatively as M
    grows (each M only adds the NEW sessions since the previous M) -- mirroring how a real
    project actually racks up sessions over time."""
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
        profile_name = "bench-cross-session"
        P.create_profile(profile_name)
        P.set_active_profile(profile_name)
        S._reset_backend()

        ingested = 0
        rows: List[Dict] = []
        for m in sweep:
            for session_num in range(ingested + 1, m + 1):
                doc_id = f"session-{session_num}"
                S.ingest_document(doc_id=doc_id, text=_session_text(session_num), source=doc_id)
            ingested = max(ingested, m)

            no_memory_text = "\n".join(_session_text(i) for i in range(1, m + 1))
            no_memory_tokens = _est_tokens(no_memory_text)

            hit_tokens = []
            for g in GOLD:
                hit, tok = _run_canongraph(S.search, g["question"], top_k, g["answer_doc_id"])
                if hit:
                    hit_tokens.append(tok)
            canongraph_tokens = (sum(hit_tokens) / len(hit_tokens)) if hit_tokens else float("nan")

            ratio = (no_memory_tokens / canongraph_tokens
                      if canongraph_tokens == canongraph_tokens and canongraph_tokens else float("nan"))
            rows.append({
                "m": m,
                "no_memory_tokens": no_memory_tokens,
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
        writer = csv.DictWriter(f, fieldnames=["m", "no_memory_tokens", "canongraph_tokens",
                                               "hits", "gold_n", "ratio"])
        writer.writeheader()
        for r in rows:
            writer.writerow({
                "m": r["m"],
                "no_memory_tokens": round(r["no_memory_tokens"]),
                "canongraph_tokens": round(r["canongraph_tokens"]),
                "hits": r["hits"],
                "gold_n": r["gold_n"],
                "ratio": round(r["ratio"], 2),
            })


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--top-k", type=int, default=5, help="canongraph retrieval budget (passages)")
    ap.add_argument("--sweep", default=",".join(str(m) for m in DEFAULT_SWEEP),
                    help="comma-separated session counts (M) to sweep")
    ap.add_argument("--csv", default=None, help="write the (M, no_memory, canongraph, ratio) curve here")
    args = ap.parse_args()

    sweep = [int(x) for x in args.sweep.split(",") if x.strip()]
    if not sweep:
        print("empty --sweep; nothing to do")
        return 1

    rows = run_sweep(sweep, top_k=args.top_k)

    print(f"T3 cross-session reconstruction -- baseline is 'no_memory (re-supply all M prior "
          f"sessions)': without persistent memory, nothing carries over between sessions, so "
          f"the only way to make session #1's fact available again is to re-paste everything "
          f"said so far. {len(GOLD)} gold questions (all answered by session #1), top_k={args.top_k}.\n")
    # HONESTY (review fix): show hit-rate alongside the ratio (ratio is over hits only), same as
    # benchmark_scaling.py — so a silent MISS-drop can never inflate the number undisclosed.
    print(f"{'M':>6} {'no_memory_tok':>16} {'canongraph_tok':>16} {'hit-rate':>10} {'ratio*':>10}")
    print("-" * 64)
    for r in rows:
        cg = r["canongraph_tokens"]
        cg_str = f"{cg:.0f}" if cg == cg else "n/a"
        ratio_str = f"{r['ratio']:.1f}x" if r["ratio"] == r["ratio"] else "n/a"
        hr = f"{r['hits']}/{r['gold_n']}"
        print(f"{r['m']:>6} {r['no_memory_tokens']:>16.0f} {cg_str:>16} {hr:>10} {ratio_str:>10}")
    print("-" * 64)
    print("* ratio & canongraph_tok are over HITS ONLY -- read them with hit-rate, not alone.")

    first, last = rows[0], rows[-1]
    if first["canongraph_tokens"] == first["canongraph_tokens"] and last["canongraph_tokens"] == last["canongraph_tokens"]:
        print(f"\nAt M={first['m']} prior session(s): canongraph recalls the fact in "
              f"~{first['canongraph_tokens']:.0f} tokens vs ~{first['no_memory_tokens']:.0f} to "
              f"re-supply all prior sessions = {first['ratio']:.1f}x.")
        print(f"At M={last['m']} prior session(s): canongraph recalls the fact in "
              f"~{last['canongraph_tokens']:.0f} tokens vs ~{last['no_memory_tokens']:.0f} to "
              f"re-supply all prior sessions = {last['ratio']:.1f}x.")
    # Same honesty discipline as benchmark_scaling.py: if the ratio was ever computed over fewer
    # than all gold questions (a MISS), say so — the ratio is "on the questions canongraph
    # answered," never "the same questions, just cheaper." (In this benchmark hit-rate is 100% at
    # every M today; the guard is here so a future retrieval regression can't hide behind the ratio.)
    if not all(r["hits"] == r["gold_n"] for r in rows):
        print("\nNOTE: hit-rate is NOT 100% at every M -- the ratio above is over the questions "
              "canongraph actually retrieved (see the hit-rate column), not the full gold set.")
    print("\ncanongraph tokens-to-recall stay roughly CONSTANT no matter how many sessions have "
          "piled up (one recall of the session-1 passage); no_memory (re-supply all M prior "
          "sessions) grows with every session you add -- so the ratio compounds the longer a "
          "project runs. This is a retrieval-correctness-gated proxy (~4 chars/token estimate), "
          "reproducible with no API and no LLM.")

    if args.csv:
        write_csv(rows, args.csv)
        print(f"\ncsv written: {args.csv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
