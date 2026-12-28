"""24 Dec 2026: with the Conflicts feature switched off (the packaged app) nothing builds its index behind a
search, an import or the Briefing; a direct request still answers."""
import os
import re

import pytest


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_DERIVED_BACKGROUND", "1")
    monkeypatch.setenv("CG_DERIVED_IDLE_S", "0")
    from canongraph import profile as P
    import canongraph.server as srv
    P.create_profile("off", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("off")
    srv._reset_backend()
    srv.ingest_document("Alder one.md", "# Alder Foods\n\nAlder Foods has 120 employees.\n")
    srv.ingest_document("Alder two.md", "# Alder Foods\n\nAlder Foods has 180 employees.\n")
    yield srv
    srv._reset_backend()


@pytest.fixture()
def built(monkeypatch):
    from canongraph.conflicts import service as CS
    n = []
    real = CS._build_base
    monkeypatch.setattr(CS, "_build_base", lambda *a, **k: (n.append(1), real(*a, **k))[1])
    return n


def _settle():
    import threading
    for t in list(threading.enumerate()):
        if t.name.startswith("cg-derived-build"):
            t.join(20)


@pytest.mark.parametrize("off", [True, False])
def test_a_search_starts_no_conflicts_index_when_the_feature_is_off(S, built, monkeypatch, off):
    from canongraph import slim
    monkeypatch.setenv("CG_CONFLICTS", "off" if off else "on")
    assert "Alder" in slim.search("Alder employees")
    _settle()
    assert bool(built) is not off


def _pending(S):
    return S._job_store().task_pending("derive", {"name": "conflicts_index"})


def test_an_import_leaves_it_too(S, built, monkeypatch):
    monkeypatch.setenv("CG_CONFLICTS", "off")
    S.ingest_document("Alder three.md", "# Alder Foods\n\nAlder Foods has 190 employees.\n")
    assert S._batch_consistency(["Alder one.md", "Alder three.md"]) == {"reported": 0}
    _settle()
    assert not built


@pytest.mark.parametrize("process", [True, False])
def test_nothing_that_is_about_something_else_builds_it(S, built, monkeypatch, process):
    """The app's start (health, the queue counts), the AI app's what_changed, a relationship's card, a search."""
    from canongraph import bgworker, changes, context_notes, edge_inspect, health, slim
    from canongraph.curator import queues
    monkeypatch.setattr(bgworker, "ensure", lambda *a, **k: None)
    monkeypatch.setenv("CG_CONFLICTS", "off")
    if process:
        monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    assert health.report(S)["conflicts"] is None
    assert queues.counts(S)["conflicts_person"] == 0
    assert changes._index(S, True) is None and changes._index(S, False) is None
    assert context_notes._open_genuine(S) == []
    edge_inspect._conflicts(S, ["x"])
    slim.search("Alder employees")
    assert "conflicts" not in str(slim.what_changed())          # it never says it is still checking
    _settle()
    assert not built and not _pending(S)


def test_the_briefing_is_ready_without_it(S, built, monkeypatch):
    from canongraph.briefing import build as B
    monkeypatch.setenv("CG_CONFLICTS", "off")
    view = B.collect(S)
    assert view["state"] == "ready" and view["lines"] == [] and not built


def test_a_page_saved_as_preparing_is_ready_after_the_switch_goes_off_and_asks_again_when_it_is_back(S, built, monkeypatch):
    from canongraph import derived
    from canongraph.briefing import build as B
    monkeypatch.setenv("CG_CONFLICTS", "on")
    before = B.index_stamp(S)
    assert B.collect(S)["state"] == "preparing"
    monkeypatch.setenv("CG_CONFLICTS", "off")
    assert B.index_stamp(S) != before and B.collect(S)["state"] == "ready"
    assert not (derived.load(S._store(), B.SEEN, None) or {})          # nothing dated "first seen" meanwhile
    monkeypatch.setenv("CG_CONFLICTS", "on")
    assert B.index_stamp(S) == before and B.collect(S)["state"] == "preparing"


def test_a_direct_request_in_the_connector_keeps_its_fast_path(S, monkeypatch):
    """Another process wrote: the newest index answers and the rebuild is asked for behind it, off or on."""
    from canongraph import derived
    from canongraph.conflicts import service as CS
    monkeypatch.setenv("CG_CONFLICTS", "off")
    CS.index(S)
    asked = []
    monkeypatch.setattr(derived, "build_in_background", lambda S_, name, *a, **k: asked.append(name))
    monkeypatch.setattr(CS, "_sig", lambda s, real=CS._sig: tuple(real(s)[:-1]) + ("moved",))
    monkeypatch.setattr(CS, "_usable_stale", lambda s, sig, hit: hit[1])
    monkeypatch.setattr(derived, "load", lambda *a, **k: None)
    assert CS._read_index(S)["conflicts"] is not None and asked == ["conflicts_index"]


def test_a_direct_request_still_answers(S, built, monkeypatch):
    from canongraph.conflicts import service as CS
    monkeypatch.setenv("CG_CONFLICTS", "off")
    assert isinstance(CS.index(S)["conflicts"], list) and built


def test_the_app_switches_the_engine_and_the_screens_together():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    screens = open(os.path.join(root, "desktop/app/src/lib/features.ts"), encoding="utf-8").read()
    engine = open(os.path.join(root, "desktop/sidecar.py"), encoding="utf-8").read()
    shown = re.search(r"^(?:let|const) \w+(?:: boolean)? = (true|false)", screens, re.M).group(1) == "true"
    assert ('setdefault("CG_CONFLICTS", "off")' in engine) is not shown
