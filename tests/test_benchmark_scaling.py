"""Tests for the T2 scaling-curve benchmark (`scripts/benchmark_scaling.py`).

The claim under test: as the memory (corpus) grows, `full_context` tokens (the no-memory
baseline: paste the whole thing) grow ~linearly with N, while `canongraph` tokens-to-a-cited
-answer stay ~FLAT (a fixed top-k walk over ranked passages doesn't get more expensive just
because the corpus behind it got bigger) — so the ratio between them climbs with N. That's
the "savings grow with your memory" story.

Kept FAST: the in-process structural test caps the sweep at --max-n 100 (the script's own
default sweep still goes to 500; only the test trims it).
"""
import csv
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "benchmark_scaling.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("benchmark_scaling", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_gold_set_is_coherent_with_the_corpus():
    bm = _load_module()
    assert bm.ANCHORS, "anchor set must not be empty"
    anchor_ids = {doc_id for doc_id, _ in bm.ANCHORS}
    assert len(anchor_ids) == len(bm.ANCHORS), "anchor doc_ids must be unique"
    assert bm.GOLD, "gold set must not be empty"
    for g in bm.GOLD:
        assert g["answer_doc_id"] in anchor_ids, (
            f"gold question references unknown anchor {g['answer_doc_id']!r}"
        )
        anchor_text = dict(bm.ANCHORS)[g["answer_doc_id"]]
        assert g["answer_substring"] in anchor_text

    # Anchors must fit inside the SMALLEST sweep point, or they wouldn't exist at every N.
    assert len(bm.ANCHORS) <= min(bm.DEFAULT_SWEEP)


def test_corpus_generation_is_deterministic():
    """Same index -> same filler doc, across two independent module loads (no wall-clock /
    randomness in generation)."""
    bm1 = _load_module()
    bm2 = _load_module()
    for i in (0, 1, 17, 250, 499):
        assert bm1._filler_doc(i) == bm2._filler_doc(i)


def test_sweep_runs_end_to_end_and_curve_has_the_right_shape(monkeypatch, tmp_path):
    """Run the real sweep in-process (embedded backend, model2vec) capped at N<=100 for speed,
    and check the STRUCTURE of the curve: full_context grows a lot from N=10 to N=100,
    canongraph stays within a small factor (roughly flat, not linear), and the ratio increases."""
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")

    bm = _load_module()
    sweep = [n for n in bm.DEFAULT_SWEEP if n <= 100]
    assert sweep, "expected at least one sweep point <= 100"

    rows = bm.run_sweep(sweep, top_k=5, home=str(tmp_path))
    assert len(rows) == len(sweep)

    by_n = {r["n"]: r for r in rows}
    smallest, biggest = min(sweep), max(sweep)
    assert biggest > smallest

    full_small = by_n[smallest]["full_context_tokens"]
    full_big = by_n[biggest]["full_context_tokens"]
    cg_small = by_n[smallest]["canongraph_tokens"]
    cg_big = by_n[biggest]["canongraph_tokens"]

    assert full_small > 0 and full_big > 0
    assert cg_small > 0 and cg_big > 0

    # full_context must grow substantially with N (roughly linear in doc count).
    assert full_big > full_small * (biggest / smallest) * 0.5

    # canongraph must stay roughly flat: nowhere near proportional to corpus growth.
    growth_factor = biggest / smallest
    cg_growth = cg_big / cg_small
    assert cg_growth < growth_factor / 2, (
        f"canongraph tokens grew {cg_growth:.2f}x while corpus grew {growth_factor:.2f}x — "
        "not flat enough"
    )

    # The ratio (the headline number) must increase with N.
    assert by_n[biggest]["ratio"] > by_n[smallest]["ratio"]

    for r in rows:
        assert r["full_context_tokens"] > 0
        assert r["canongraph_tokens"] > 0
        assert r["ratio"] > 0
        # HONESTY (review fix): hit-rate MUST travel with every row so the ratio can't be read as
        # "same questions, just cheaper" when canongraph actually missed some. gold_n is the full
        # set; hits is how many were answered. Guard against a garbage hit-rate too.
        assert r["gold_n"] == len(bm.GOLD)
        assert 0 <= r["hits"] <= r["gold_n"]
        assert r["hits"] >= r["gold_n"] * 0.5, "hit-rate collapsed — ratio would be over too few Qs"


def test_stdout_and_csv_disclose_hit_rate(tmp_path, monkeypatch, capsys):
    """The headline ratio is over HITS ONLY, so hit-rate must be surfaced everywhere the ratio is
    (stdout table + CSV). This is the exact review finding: a silent MISS-drop inflates the ratio."""
    bm = _load_module()
    monkeypatch.setattr("sys.argv", ["benchmark_scaling.py", "--sweep", "10,25",
                                     "--csv", str(tmp_path / "c.csv")])
    bm.main()
    out = capsys.readouterr().out
    assert "hit-rate" in out and "HITS ONLY" in out          # table header + the caveat line
    csv_text = (tmp_path / "c.csv").read_text()
    assert "hits" in csv_text.splitlines()[0] and "gold_n" in csv_text.splitlines()[0]


def test_svg_is_written_and_looks_like_svg(tmp_path):
    bm = _load_module()
    rows = [
        {"n": 10, "full_context_tokens": 100, "canongraph_tokens": 50, "ratio": 2.0, "hits": 6, "gold_n": 6},
        {"n": 100, "full_context_tokens": 1000, "canongraph_tokens": 55, "ratio": 18.18, "hits": 6, "gold_n": 6},
    ]
    svg_path = tmp_path / "curve.svg"
    bm.write_svg(rows, str(svg_path))
    content = svg_path.read_text()
    assert content.strip().startswith("<svg") or "<?xml" in content.splitlines()[0]
    assert "</svg>" in content
    assert "full_context" in content
    assert "canongraph" in content
    # Cheap validity check: stdlib XML parser can parse it.
    import xml.etree.ElementTree as ET
    ET.fromstring(content)


def test_csv_has_a_row_per_n(tmp_path):
    bm = _load_module()
    rows = [
        {"n": 10, "full_context_tokens": 100, "canongraph_tokens": 50, "ratio": 2.0, "hits": 6, "gold_n": 6},
        {"n": 25, "full_context_tokens": 250, "canongraph_tokens": 52, "ratio": 4.8, "hits": 5, "gold_n": 6},
    ]
    csv_path = tmp_path / "curve.csv"
    bm.write_csv(rows, str(csv_path))
    with open(csv_path, newline="") as f:
        read_rows = list(csv.DictReader(f))
    assert len(read_rows) == len(rows)
    assert read_rows[0]["n"] == "10"
    assert read_rows[1]["n"] == "25"


def test_script_runs_end_to_end_via_cli(tmp_path):
    """Smoke test: the CLI entry point runs clean with a small capped sweep, prints the table,
    and writes both the CSV and SVG artifacts."""
    env = dict(os.environ)
    env["CG_EMBEDDER"] = "model2vec"
    csv_path = tmp_path / "out.csv"
    svg_path = tmp_path / "out.svg"
    r = subprocess.run(
        [sys.executable, str(SCRIPT), "--max-n", "25", "--top-k", "3",
         "--csv", str(csv_path), "--svg", str(svg_path)],
        capture_output=True, text=True, timeout=300, cwd=REPO, env=env,
    )
    assert r.returncode == 0, r.stderr[-2000:]
    out = r.stdout
    assert "full_context" in out
    assert "canongraph" in out
    assert "ratio" in out
    assert csv_path.exists()
    assert svg_path.exists()
