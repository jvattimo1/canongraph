"""Tests for the T3 cross-session-reconstruction benchmark (`scripts/benchmark_cross_session.py`).

The claim under test: a fact established in session #1 is needed to answer a question later.
Without memory, you must re-supply the accumulated context of ALL M prior sessions (because
nothing persists across sessions) -> `no_memory` tokens grow with M. With canongraph, one recall
finds the session-1 fact regardless of how many sessions came after it -> `canongraph` tokens
stay ~constant. The ratio between them should climb with M -- "savings compound over time."
"""
import csv
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "benchmark_cross_session.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("benchmark_cross_session", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_gold_set_is_coherent_with_session_one():
    bm = _load_module()
    assert bm.GOLD, "gold set must not be empty"
    session1_text = bm._session_text(1)
    for g in bm.GOLD:
        assert g["answer_doc_id"] == "session-1"
        assert g["answer_substring"] in session1_text


def test_session_generation_is_deterministic():
    bm1 = _load_module()
    bm2 = _load_module()
    for i in (1, 2, 5, 20):
        assert bm1._session_text(i) == bm2._session_text(i)


def test_stdout_and_csv_disclose_hit_rate(tmp_path, monkeypatch, capsys):
    """Same honesty guard as the scaling benchmark: the ratio is over HITS ONLY, so hit-rate must
    be surfaced wherever the ratio is (stdout table + CSV), so a silent MISS-drop can't inflate it."""
    bm = _load_module()
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    monkeypatch.setattr("sys.argv", ["benchmark_cross_session.py", "--sweep", "1,3",
                                     "--csv", str(tmp_path / "s.csv")])
    bm.main()
    out = capsys.readouterr().out
    assert "hit-rate" in out and "HITS ONLY" in out
    header = (tmp_path / "s.csv").read_text().splitlines()[0]
    assert "hits" in header and "gold_n" in header


def test_sweep_runs_end_to_end_and_ratio_compounds(monkeypatch, tmp_path):
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    bm = _load_module()
    sweep = bm.DEFAULT_SWEEP
    assert sweep == sorted(sweep)

    rows = bm.run_sweep(sweep, top_k=5, home=str(tmp_path))
    assert len(rows) == len(sweep)

    by_m = {r["m"]: r for r in rows}
    smallest, biggest = min(sweep), max(sweep)

    for r in rows:
        assert r["no_memory_tokens"] > 0
        assert r["canongraph_tokens"] > 0
        assert r["ratio"] > 0

    # no_memory must grow with M (re-supplying more and more prior sessions).
    assert by_m[biggest]["no_memory_tokens"] > by_m[smallest]["no_memory_tokens"]

    # canongraph stays ~constant: nowhere near proportional to M's growth.
    growth_factor = biggest / smallest
    cg_growth = by_m[biggest]["canongraph_tokens"] / by_m[smallest]["canongraph_tokens"]
    assert cg_growth < growth_factor / 2

    # The headline: ratio at the biggest M beats the ratio at the smallest M.
    assert by_m[biggest]["ratio"] > by_m[smallest]["ratio"]


def test_csv_has_a_row_per_m(tmp_path):
    bm = _load_module()
    rows = [
        {"m": 1, "no_memory_tokens": 50, "canongraph_tokens": 40, "ratio": 1.25, "hits": 3, "gold_n": 3},
        {"m": 5, "no_memory_tokens": 250, "canongraph_tokens": 42, "ratio": 5.95, "hits": 3, "gold_n": 3},
    ]
    csv_path = tmp_path / "sessions.csv"
    bm.write_csv(rows, str(csv_path))
    with open(csv_path, newline="") as f:
        read_rows = list(csv.DictReader(f))
    assert len(read_rows) == len(rows)
    assert read_rows[0]["m"] == "1"
    assert read_rows[1]["m"] == "5"


def test_script_runs_end_to_end_via_cli(tmp_path):
    env = dict(os.environ)
    env["CG_EMBEDDER"] = "model2vec"
    csv_path = tmp_path / "sessions.csv"
    r = subprocess.run(
        [sys.executable, str(SCRIPT), "--sweep", "1,3,5", "--top-k", "3",
         "--csv", str(csv_path)],
        capture_output=True, text=True, timeout=300, cwd=REPO, env=env,
    )
    assert r.returncode == 0, r.stderr[-2000:]
    out = r.stdout
    assert "no_memory" in out
    assert "canongraph" in out
    assert "re-supply" in out.lower()
    assert csv_path.exists()
