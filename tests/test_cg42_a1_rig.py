"""cg42/A1 — the graph-gold scorer wired into the acceptance gate: per-path precision from the
scorer, the headline table, the 2-point regression guard, per_path.json, the --gold guard and the
gate door's default rooms. No engine run, no model; every name here is invented.

DELIBERATE BREAKS (applied, the named test seen to FAIL, reverted):
  * graph_gold.score: the relation `rp["wrong"] += 1` lines removed        → test_per_path_precision
  * e2e_acceptance.gold_regressions: `v < b - slack` → `v < b - 1`          → test_gold_regression_guard
  * gate/acceptance.py: the default `--rooms` insertion removed             → test_gate_door_defaults_to_the_gold_rooms
"""
import json
import os
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "scripts"))
sys.path.insert(0, os.path.join(REPO, "scripts", "eval"))

import e2e_acceptance as E  # noqa: E402
import graph_gold as G  # noqa: E402
from tests.test_cg40_graph_gold import _dump, _gold  # noqa: E402


def _attributed(tmp_path):
    d = _dump()
    for e in d["entities"]:
        e["extractors"] = ["gliner2"]
    for r in d["relationships"]:
        r["extractors"] = ["pattern"] if r["rel"] == "works_at" else ["gliner2"]
    return G.score(d, _gold(tmp_path))["summary"]


def test_per_path_precision(tmp_path):
    rows = {(r["extractor"], r["kind"], r["key"]): r for r in _attributed(tmp_path)["per_path"]}
    assert rows[("pattern", "relation", "works_at")]["right"] == 1
    assert rows[("pattern", "relation", "works_at")]["precision"] == 1.0
    sup = rows[("gliner2", "relation", "supplier_of")]
    assert sup["wrong"] == 1 and sup["precision"] == 0.0                 # reversed customer edge
    org = rows[("gliner2", "entity", "organization")]
    assert org["right"] >= 2 and org["wrong"] == 1                       # Bogus Corp is the miss
    assert not any(k[1] == "relation" and k[2] == "measures" for k in rows)   # metric links are not scored


def test_unattributed_paths_are_named(tmp_path):
    keys = {r["extractor"] for r in G.score(_dump(), _gold(tmp_path))["summary"]["per_path"]}
    assert keys == {"unattributed"}


def test_headline_reads_the_summary(tmp_path):
    h = E.headline(_attributed(tmp_path))
    assert h["entity_r"] == 1.0 and h["relation_r"] == 0.5 and h["metric_strict_r"] == 1.0
    assert h["pending"] == 1 and set(h) == {k for k, *_ in E.HEADLINES}


def test_gold_regression_guard(tmp_path, monkeypatch):
    base = tmp_path / "baseline.json"
    base.write_text(json.dumps({"wow": {"entity_p": 0.90, "relation_p": 1.0, "lone_share": 0.30,
                                        "duplicates": 3}}))
    monkeypatch.setattr(E, "GOLD_BASELINE", str(base))
    ok = {"headline": {"entity_p": 0.88, "relation_p": 1.0, "lone_share": 0.31, "duplicates": 3}}
    assert E.gold_regressions("wow", ok) == []                          # within 2 points
    bad = {"headline": {"entity_p": 0.87, "relation_p": 1.0, "lone_share": 0.33, "duplicates": 4}}
    assert {k for k, *_ in E.gold_regressions("wow", bad)} == {"entity_p", "lone_share", "duplicates"}
    assert E.gold_regressions("dataroom", bad) == []                    # no baseline, nothing judged
    monkeypatch.setattr(E, "GOLD_BASELINE", str(tmp_path / "missing.json"))
    assert E.gold_regressions("wow", bad) == []


def test_markdown_prints_the_gold_table_and_per_path_json(tmp_path):
    rep = {"started": "t", "engine": "source", "mode": "fast", "head": "x", "verdict": "PASS",
           "rooms": [{"room": "wow", "files": 9, "input_mb": 0.1, "scorecard": [],
                      "gold": {"summary": {"files": 1}, "headline": {"entity_p": 0.9},
                               "per_path": [{"extractor": "pattern", "kind": "relation"}]}},
                     {"room": "fictional", "files": 1, "input_mb": 0.1, "scorecard": []}]}
    md = E.markdown(rep)
    assert "wow — gold table" in md and "| entity precision | 0.9 |" in md
    assert E.per_path_report(rep) == {"wow": [{"extractor": "pattern", "kind": "relation"}]}


def test_gold_dir_must_live_outside_the_repo(tmp_path):
    with pytest.raises(SystemExit):
        E.main(["--fast", "--folder", str(tmp_path), "--gold", os.path.join(REPO, "gold"),
                "--out", str(tmp_path / "o")])
    with pytest.raises(SystemExit):
        E.main(["--fast", "--gold", str(tmp_path), "--out", str(tmp_path / "o")])   # needs --folder


def test_gate_door_defaults_to_the_gold_rooms(monkeypatch):
    sys.path.insert(0, REPO)
    import runpy
    seen = {}
    import scripts.e2e_acceptance as door
    monkeypatch.setattr(door, "main", lambda argv: seen.setdefault("argv", argv) and 0)
    monkeypatch.setattr(sys, "argv", ["acceptance.py", "--out", "x"])
    with pytest.raises(SystemExit):
        runpy.run_path(os.path.join(REPO, "scripts", "gate", "acceptance.py"), run_name="__main__")
    assert seen["argv"][:3] == ["--fast", "--rooms", "fictional,wow,dataroom"]
    seen.clear()
    monkeypatch.setattr(sys, "argv", ["acceptance.py", "--rooms", "fictional"])
    with pytest.raises(SystemExit):
        runpy.run_path(os.path.join(REPO, "scripts", "gate", "acceptance.py"), run_name="__main__")
    assert seen["argv"] == ["--fast", "--rooms", "fictional"]


def test_baseline_file_names_only_known_headlines():
    base = json.load(open(E.GOLD_BASELINE))
    keys = {k for k, *_ in E.HEADLINES}
    assert {"wow", "dataroom"} <= set(base)
    for room in ("wow", "dataroom"):
        assert set(base[room]) <= keys and base[room]["entity_p"] >= 0.9
