"""cg31 — the interactive routes' p95 on a synthetic memory while "another process" writes
(scripts/bench_interactive.py, small scale). Budgets are per route and generous; the regressions
this guards against took 10–90 s at the owner's scale (docs/cg2/INTERACTIVE_R1.md).

No deliberate break is recorded here: at this scale a rebuild still fits the budgets, so the
mechanisms are pinned structurally (no rebuild, no whole-memory evaluation) by
tests/test_cg31_interactive.py, each with its own break; this test catches what those cannot
(a new O(memory) step on a route).
"""
import importlib.util
import os
import shutil

import pytest

pytestmark = pytest.mark.skipif(os.getenv("CG_SKIP_LATENCY") == "1",
                                reason="CG_SKIP_LATENCY=1 (an overloaded machine)")


def _bench():
    path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "scripts",
                        "bench_interactive.py")
    spec = importlib.util.spec_from_file_location("bench_interactive", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_interactive_routes_stay_within_budget(tmp_path, monkeypatch):
    B = _bench()
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    S, home, facts = B.build(scale=0.15, home=str(tmp_path / "home"))
    try:
        rep = B.measure(S, facts, rounds=3)
    finally:
        S._reset_backend()
        shutil.rmtree(home, ignore_errors=True)
    slow = {k: v for k, v in rep.items() if not v["ok"]}
    assert not slow, slow
    assert {"viewdata", "entity", "proposals_facets", "conflicts", "resolve", "undo",
            "activity"} <= set(rep)


@pytest.mark.skipif(os.getenv("CG_LATENCY_LARGE") != "1",
                    reason="minutes to build: run with CG_LATENCY_LARGE=1 (the release gate's perf "
                           "stage runs the same bench at this scale)")
def test_interactive_routes_at_the_owners_scale(tmp_path, monkeypatch):
    """≥7,000 entities and ≥13,000 findings (the size at which the review queue and the schema
    plan stopped answering)."""
    B = _bench()
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    S, home, facts = B.build(scale=3, home=str(tmp_path / "home"), findings=13000)
    try:
        n = S._store().query("SELECT COUNT(*) AS n FROM proposal")[0]["n"]
        e = S._store().query("SELECT COUNT(*) AS n FROM entity")[0]["n"]
        assert n >= 13000 and e >= 7000, (n, e)
        rep = B.measure(S, facts, rounds=3)
    finally:
        S._reset_backend()
        shutil.rmtree(home, ignore_errors=True)
    slow = {k: v for k, v in rep.items() if not v["ok"]}
    assert not slow, slow
