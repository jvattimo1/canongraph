"""Correctness-gated tokens-to-answer benchmark tests.

Two things are checked:
  1. The gold Q&A set itself is coherent (every answer_doc_id exists in CORPUS, and every
     answer_substring literally occurs in that doc's text) — so the gold set can't silently rot
     out from under the benchmark.
  2. The benchmark script runs end-to-end on the embedded backend and reports hit-rate + mean
     tokens-to-answer for all three strategies (full_dump, grep_baseline, canongraph), with
     canongraph strictly cheaper than the full-dump ceiling. This asserts STRUCTURE and monotonic
     sanity, not a brittle exact number — the printed table (run manually) is where you look for
     the real numbers.
"""
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "benchmark_recall.py"


def _load_benchmark_module():
    spec = importlib.util.spec_from_file_location("benchmark_recall", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_gold_set_is_coherent_with_the_corpus():
    """Every gold question's answer_doc_id must exist in CORPUS, and its answer_substring must
    literally occur in that doc's text — otherwise the benchmark would silently gate on a doc
    that can't actually answer the question."""
    bm = _load_benchmark_module()
    assert bm.GOLD, "gold set must not be empty"
    assert len(bm.CORPUS) >= 15, "corpus should be rich enough for retrieval quality to matter"

    docs_by_id = dict(bm.CORPUS)
    assert len(docs_by_id) == len(bm.CORPUS), "CORPUS doc_ids must be unique"

    for g in bm.GOLD:
        doc_id = g["answer_doc_id"]
        assert doc_id in docs_by_id, f"gold question references unknown doc_id {doc_id!r}"
        assert g["answer_substring"] in docs_by_id[doc_id], (
            f"answer_substring {g['answer_substring']!r} does not occur in doc {doc_id!r}"
        )


def test_benchmark_reports_gated_hit_rate_and_tokens_per_strategy(monkeypatch, tmp_path):
    """Run the real thing in-process (embedded backend, model2vec embedder) and check the
    reported numbers have the right STRUCTURE: hit-rates in [0, 1], and canongraph's gated
    tokens-to-answer materially below the full_dump ceiling — the whole point of the rewrite."""
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(var, raising=False)

    bm = _load_benchmark_module()
    import canongraph.server as S
    from canongraph import profile as P

    P.create_profile("bench-test")
    P.set_active_profile("bench-test")
    S._reset_backend()

    docs = bm.CORPUS
    for doc_id, text in docs:
        S.ingest_document(doc_id=doc_id, text=text, source=doc_id)

    full_corpus_tokens = bm._est_tokens("\n".join(text for _doc_id, text in docs))

    results = {"full_dump": [], "grep_baseline": [], "canongraph": []}
    for g in bm.GOLD:
        q, answer_doc_id = g["question"], g["answer_doc_id"]
        results["full_dump"].append((True, full_corpus_tokens))
        ranked_docs = bm._grep_rank(q, docs)[:5]
        results["grep_baseline"].append(bm._accumulate_until_hit(ranked_docs, answer_doc_id))
        results["canongraph"].append(bm._run_canongraph(S.search, q, 5, answer_doc_id))

    def summarize(strategy):
        outcomes = results[strategy]
        hits = [tok for hit, tok in outcomes if hit]
        hit_rate = len(hits) / len(outcomes)
        mean_tokens = sum(hits) / len(hits) if hits else None
        return hit_rate, mean_tokens

    for strategy in ("full_dump", "grep_baseline", "canongraph"):
        hit_rate, _mean_tokens = summarize(strategy)
        assert 0.0 <= hit_rate <= 1.0

    full_hit_rate, full_tokens = summarize("full_dump")
    cg_hit_rate, cg_tokens = summarize("canongraph")

    # full_dump is a correctness ceiling: every question's answer doc is (trivially) in the dump.
    assert full_hit_rate == 1.0
    # The whole point of the rewrite: canongraph is gated on ACTUALLY finding the answer, and
    # still costs materially fewer tokens than dumping the whole corpus.
    assert cg_hit_rate > 0.0, "canongraph should retrieve the answer doc for at least some questions"
    assert cg_tokens is not None
    assert cg_tokens < full_tokens, "gated canongraph tokens-to-answer must be less than full_dump"


def test_benchmark_script_runs_end_to_end_and_prints_the_table():
    """Smoke test: the CLI entry point runs clean and prints hit-rate + tokens-to-answer for all
    three strategies, plus the honesty note — keeps the harness from rotting."""
    env = dict(os.environ)
    env["CG_EMBEDDER"] = "model2vec"
    r = subprocess.run(
        [sys.executable, str(SCRIPT), "--docs", "8", "--top-k", "3"],
        capture_output=True, text=True, timeout=300, cwd=REPO, env=env,
    )
    assert r.returncode == 0, r.stderr[-2000:]
    out = r.stdout
    assert "full_context (no-memory baseline)" in out
    assert "full_dump" not in out  # old strawman-ish label must not leak into the printed output
    assert "grep_baseline" in out
    assert "canongraph" in out
    assert "hit-rate" in out
    assert "tokens-to-answer" in out
    assert "LLM judge" in out  # the honesty note about the definitive claim
    # The summary line must LEAD with the per-answer number, ahead of the table.
    lead_idx = out.index("canongraph recalls a cited answer in")
    table_idx = out.index("strategy")
    assert lead_idx < table_idx, "summary should lead with the per-answer number, before the table"
