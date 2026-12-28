"""Pytest wrapper for the tokens-to-answer benchmark (W1-2).

The CI gate. Runs the benchmark once and asserts its gate metrics against
tests/eval/thresholds.py:TOKENS_TO_ANSWER_THRESHOLDS — LOWER bounds for correctness and for the
savings ratio, UPPER bounds for the two token costs. The pairing is what makes the gate real: a
change that cut tokens by returning less context would break the correctness floor, and a change
that raised correctness by returning everything would break the cost ceiling.

The report is printed (visible under `pytest -s` / on failure) so a regression shows exactly
which metric slipped and by how much.
"""

import pytest

from tests.eval import corpus
from tests.eval import tokens_to_answer as bench
from tests.eval.thresholds import TOKENS_TO_ANSWER_THRESHOLDS


@pytest.fixture(scope="module")
def report():
    """Run the whole benchmark once for the module (ingest + embed is the slow part)."""
    r = bench.run_benchmark()
    print("\n" + bench.format_report(r))
    return r


@pytest.fixture(scope="module")
def metrics(report):
    return {m.name: m for m in bench.gate_metrics(report)}


@pytest.mark.parametrize("metric", list(TOKENS_TO_ANSWER_THRESHOLDS))
def test_metric_meets_baseline(metrics, metric):
    spec = TOKENS_TO_ANSWER_THRESHOLDS[metric]
    assert metric in metrics, f"benchmark produced no result for {metric!r}"
    value = metrics[metric].value
    thr, direction = spec["threshold"], spec["direction"]
    if direction == ">=":
        assert value >= thr, (
            f"{metric} regressed: {value:.3f} < baseline {thr:.3f}. Retrieval got less correct "
            f"(or lost ground against dumping whole files).")
    else:
        assert value <= thr, (
            f"{metric} regressed: {value:.3f} > baseline {thr:.3f}. Grounding an answer now "
            f"costs more context than the recorded ceiling.")


def test_token_counter_is_in_the_right_ballpark():
    """The estimator is an approximation, but a broken one would silently rescale every number.
    English prose should land near the well-known ~4 characters/token rule (3.0-5.0 is generous),
    and the counter must be monotone in text length."""
    text = " ".join(t for _id, t in corpus.DOCUMENTS)
    tokens = bench.count_tokens(text)
    assert tokens > 0
    assert 3.0 <= len(text) / tokens <= 5.0, "token estimator drifted out of the prose ballpark"
    assert bench.count_tokens(text + text) > tokens


def test_correctness_gate_actually_gates():
    """A context that is missing part of the fact chain must NOT score as correct — otherwise the
    benchmark could be gamed by returning less."""
    keys = ["Dana Reyes", "Project Bluefin", "Ridgeline Analytics"]
    assert bench.is_answer_bearing(
        "dana reyes works on project bluefin, which ridgeline analytics owns", keys)
    assert not bench.is_answer_bearing("Ridgeline Analytics owns several projects.", keys)
    # Whitespace/case normalization: a key split across a line break still matches.
    assert bench.is_answer_bearing("Dana\n  Reyes Project Bluefin Ridgeline Analytics", keys)


def test_every_answer_is_reachable_from_the_documents_alone(report):
    """The fixture's honesty invariant: the naive arms are never rigged to fail. Every question's
    grounding is present in the raw document text, so `full-dump` — which reads nothing but the
    documents — must be correct on all of them. If this breaks, a question was written so that
    only the graph can answer it, and the comparison is no longer fair."""
    dump = report["arms"]["full-dump"]
    assert dump["correct"] == dump["questions"] == len(corpus.TTA_QUESTIONS)


def test_report_shape(report):
    """The published surface (README/PR numbers) must not silently lose a field."""
    assert set(report["arms"]) == {name for name, _fn in bench.ARMS}
    assert report["corpus"]["questions"] == len(corpus.TTA_QUESTIONS)
    assert report["token_counting"] == bench.TOKENIZER_METHOD
    assert sorted(report["by_kind"]) == ["long-doc", "multi-hop", "short-doc"]
    assert len(report["per_question"]) == len(corpus.TTA_QUESTIONS) * len(bench.ARMS)
