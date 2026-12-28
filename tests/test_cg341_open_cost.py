"""cg341 - the Requests view costs what the project's request lists cost, and the Overview never waits for it.
Invented data only (plants and trees)."""
import threading
import time

import pytest

from canongraph import requestlist as RL
from tests.test_cg167_overview import S  # noqa: F401
from tests.test_cg320_requests import HEAD, INFRA, _wb


def _note(S, i):  # noqa: F811
    S.ingest_document(f"Plant note {i}.md", f"# Plant {i}\n\nWords about plant {i} and tree {i * 7}.", source=f"Plant note {i}.md")


def _spy(monkeypatch, mod, name, log):
    real = getattr(mod, name)

    def wrapped(*a, **k):
        log.append(name)
        return real(*a, **k)
    monkeypatch.setattr(mod, name, wrapped)


def _forbid(monkeypatch, mod, name):
    def boom(*a, **k):
        raise AssertionError(f"{mod.__name__}.{name} must not be called")
    monkeypatch.setattr(mod, name, boom)


# ── (c) a project with no request list costs one query for the headers ────────────────────────────

def test_a_project_without_a_request_list_folds_nothing(S, tmp_path, monkeypatch):  # noqa: F811
    for i in range(12):
        _note(S, i)
    S.ingest_file(_wb(tmp_path, "Orchard counts.xlsx", {"Sheet1": [["Tree", "Count", "Site"], ["Fir", 3, "Alder"], ["Elm", 4, "Larch"], ["Ash", 5, "Fern"]]}))
    from canongraph.doctypes import fold as DT
    from canongraph.docdates import fold as DF
    from canongraph.families import fold as FF
    from canongraph.overview import build as B
    _forbid(monkeypatch, DT, "types")
    _forbid(monkeypatch, FF, "families")
    _forbid(monkeypatch, FF, "inputs")
    _forbid(monkeypatch, DF, "dates")
    _forbid(monkeypatch, B, "_qa_scan")
    for rebuild in (True, False):
        v = RL.compute(S._store(), rebuild)
        assert v["lists"] == [] and v["rows"] == []
    assert RL.view(S)["lists"] == [] and RL.for_page(S) is None


# ── (b) the work follows the lists, not the project ───────────────────────────────────────────────

def _big(S, tmp_path, n=600, linked=8):  # noqa: F811
    rows = [HEAD] + [[f"1.{i + 1}", f"Provide the document number {i} about the {('Alder', 'Larch', 'Fern')[i % 3]} site",
                      ("" if i % 3 == 0 else "See attached" if i % 3 == 1 else f"The answer for item {i} is written here."), ""]
                     for i in range(40)]
    S.ingest_file(_wb(tmp_path, "Birch request list.xlsx", {"Sheet1": rows}))
    kinds = ["bracken", "cedar", "dahlia", "elder", "foxglove", "gorse", "hazel", "iris", "juniper", "kale"]
    for k in range(linked):
        nm = f"1.{k * 3 + 1}_survey of {kinds[k]} beds.md"
        S.ingest_document(nm, f"# {kinds[k].title()}\n\nThe {kinds[k]} beds were walked in spring and counted twice.", source=nm)
    for i in range(n - linked - 1):
        _note(S, i)


def test_the_cost_does_not_follow_the_size_of_the_project(S, tmp_path, monkeypatch):  # noqa: F811
    _big(S, tmp_path)
    from canongraph.doctypes import classify as C, fold as DT
    log = []
    _spy(monkeypatch, C, "classify", log)
    _spy(monkeypatch, DT, "types", log)
    v = RL.compute(S._store())
    assert len(v["lists"]) == 1 and v["counts"]["total"] == 40
    linked = {d["name"] for r in v["rows"] for d in r["docs"]}
    assert len(linked) >= 7
    assert len(log) <= 30, f"{len(log)} calls into the type classifier"
    assert "types" not in log


def test_the_desktop_never_builds_a_fold_for_it_and_says_updating(S, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    _big(S, tmp_path, n=40, linked=4)
    store = S._store()
    store.__dict__.pop("_families_cache", None)
    store.__dict__.pop("_docdates_cache", None)
    from canongraph.docdates import fold as DF
    from canongraph.families import fold as FF
    _forbid(monkeypatch, FF, "compute")
    _forbid(monkeypatch, DF, "_build")
    v = RL.compute(store, False)
    assert v["counts"]["total"] == 40 and v.get("updating") is True and v["as_of"] is None
    monkeypatch.undo()
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    FF.families(store)
    DF.dates(store)                                         # the two folds now in memory (the Library asked)
    v2 = RL.compute(store, False)
    assert not v2.get("updating") and v2["counts"] == v["counts"]


def test_two_versions_of_a_list_still_become_one_and_an_older_document_is_not_linked(S, tmp_path):  # noqa: F811
    old = [["1.1", "Provide the network diagram of the Alder site", "", ""],
           ["1.2", "List the hosting providers and the regions used", "Two providers.", ""],
           ["1.3", "Provide the disaster recovery plan for the sites", "", ""]]
    S.ingest_file(_wb(tmp_path, "Birch request list v1.xlsx", {"Sheet1": [HEAD] + old}))
    S.ingest_file(_wb(tmp_path, "Birch request list v2.xlsx", {"Sheet1": [HEAD] + old}))
    S.ingest_document("1.1_network diagram v1.md", "# Diagram\n\nThe Alder network in words, first draft.", source="1.1_network diagram v1.md")
    S.ingest_document("1.1_network diagram v2.md", "# Diagram\n\nThe Alder network in words, first draft.", source="1.1_network diagram v2.md")
    v = RL.compute(S._store())
    assert [x["name"] for x in v["lists"]] == ["Birch request list v2.xlsx"]
    names = {d["name"] for d in v["rows"][0]["docs"]}
    assert "1.1_network diagram v2.md" in names and "1.1_network diagram v1.md" not in names


# ── (a) the page never waits ──────────────────────────────────────────────────────────────────────

def _slow(monkeypatch):
    gate, seen = threading.Event(), []
    real = RL.compute

    def slow(store, rebuild=True):
        seen.append(threading.current_thread().name)
        assert gate.wait(30)
        return real(store, rebuild)
    monkeypatch.setattr(RL, "compute", slow)
    return gate, seen


def test_the_desktop_page_does_not_wait_for_a_cold_compute(S, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    from canongraph import startup
    startup.reset()
    S.ingest_file(_wb(tmp_path, "Birch request list.xlsx", {"Infrastructure": INFRA}))
    gate, seen = _slow(monkeypatch)
    t0 = time.monotonic()
    v, pending = RL.for_page_state(S)
    assert time.monotonic() - t0 < 5 and v is None and pending is True
    assert RL.for_page(S) is None                           # asked again while it is made: still no wait, no second compute
    gate.set()
    assert startup.join(30)
    assert seen and set(seen) == {"cg-startup"}             # made behind, on the start-up queue, once
    v = RL.for_page(S)
    assert v is not None and v["counts"]["total"] == 9


def test_the_overview_findings_do_not_wait_and_do_not_keep_a_short_answer(S, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    from canongraph import findings as FD, startup
    startup.reset()
    S.ingest_file(_wb(tmp_path, "Birch request list.xlsx", {"Infrastructure": INFRA}))
    gate, _seen = _slow(monkeypatch)
    t0 = time.monotonic()
    res = FD.collect(S, quiet=True)
    assert time.monotonic() - t0 < 10
    assert not [i for i in res["items"] if i["kind"] == "request_outstanding"] and "requests" not in res["skipped"]
    gate.set()
    assert startup.join(30)
    res = FD.collect(S, quiet=True)
    assert len([i for i in res["items"] if i["kind"] == "request_outstanding"]) == 3


def test_an_ai_apps_process_serves_what_is_saved_and_refreshes_behind(S, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CG_DERIVED_BACKGROUND", "1")
    monkeypatch.setenv("CG_LASTGOOD_MIN_INTERVAL_S", "0")
    S.ingest_file(_wb(tmp_path, "Birch request list.xlsx", {"Infrastructure": INFRA}))
    gate, seen = _slow(monkeypatch)
    t0 = time.monotonic()
    v, pending = RL.for_page_state(S)
    assert time.monotonic() - t0 < 5 and v is None and pending is True
    gate.set()
    from canongraph import lastgood
    b = lastgood._reg(S._store()).get(("behind", RL.NAME))
    assert b is not None
    for _ in range(300):
        if b.thread is None or not b.thread.is_alive():
            break
        time.sleep(0.1)
    assert seen and set(seen) != {"MainThread"}
    v, pending = RL.for_page_state(S)
    assert v is not None and v["counts"]["total"] == 9 and not pending


def test_the_exact_modes_still_compute_on_the_call(S, tmp_path):  # noqa: F811
    S.ingest_file(_wb(tmp_path, "Birch request list.xlsx", {"Infrastructure": INFRA}))
    assert RL.for_page(S)["counts"]["total"] == 9           # a script or a test: as before


# ── the week digest is a quiet read (cg341) ───────────────────────────────────────────────────────
from datetime import timedelta  # noqa: E402

from canongraph import changes, week  # noqa: E402
from tests.test_cg211_call_list import Sx  # noqa: E402,F401
from tests.test_cg338_week import NOW, _doc, _sec  # noqa: E402


@pytest.fixture()
def quiet_week(monkeypatch):
    monkeypatch.setattr(week, "_saved_requests", lambda store: {"rows": [], "counts": {"outstanding": 0}})
    monkeypatch.setattr(week, "_ready_index", lambda S_: {"conflicts": []})
    week.clear_cache()
    yield
    week.clear_cache()


def _builders(monkeypatch):
    """Record a call into any of the Overview's heavy builders (a failure inside a part is swallowed by the
    digest, so the spy records and the test asserts afterwards)."""
    from canongraph import spine
    from canongraph.overview import factsheet, kpi, pnl
    log = []
    from canongraph.families import service as fam_service
    # the digest's own road to them: graph nodes (the spine admission), the families per document and the
    # whole-project families for "replaced" values
    for mod, name in ((kpi, "scan"), (pnl, "_read_table"), (spine, "admission"), (factsheet, "current"),
                      (changes, "_new_things"), (changes, "_replaced"), (fam_service, "family_of")):
        real = getattr(mod, name)

        def wrapped(*a, _real=real, _label=f"{mod.__name__}.{name}", **k):
            log.append(_label)
            return _real(*a, **k)
        monkeypatch.setattr(mod, name, wrapped)
    return log


def test_the_week_never_runs_the_overviews_heavy_builders_and_compares_once(Sx, monkeypatch, quiet_week):  # noqa: F811
    for i in range(4):
        _doc(Sx, f"larch-budget-{i}.txt", timedelta(days=1 + i))
    log = _builders(monkeypatch)
    calls = []
    real = changes.change_set

    def spy(*a, **k):
        calls.append(1)
        return real(*a, **k)
    monkeypatch.setattr(changes, "change_set", spy)
    v = week.collect(Sx, 31, now=NOW)
    assert log == [] and len(calls) == 1                    # figures and disagreements share ONE change set
    assert _sec(v, "documents") and len(_sec(v, "documents")["lines"]) == 4


def test_above_the_limit_figures_and_disagreements_are_left_out_and_named(Sx, monkeypatch, quiet_week):  # noqa: F811
    for i in range(5):
        _doc(Sx, f"alder-note-{i}.txt", timedelta(days=1, hours=i))
    monkeypatch.setenv("CG_WEEK_FIGURE_DOCS", "3")
    calls = []
    monkeypatch.setattr(changes, "change_set", lambda *a, **k: (calls.append(1), {"counts": {}, "lines": []})[1])
    v = week.collect(Sx, 7, now=NOW)
    assert calls == [] and "figures" in v["skipped"] and "disagreements" in v["skipped"]
    sec = _sec(v, "documents")
    assert len(sec["lines"]) + sec["more"] == 5             # the other sections keep their true counts
    monkeypatch.setenv("CG_WEEK_FIGURE_DOCS", "5")
    v2 = week.collect(Sx, 7, now=NOW)
    assert calls == [1] and "figures" not in v2["skipped"]  # at the limit: compared (the fake gave nothing)


def test_the_default_limit_is_two_hundred_documents(monkeypatch):
    monkeypatch.delenv("CG_WEEK_FIGURE_DOCS", raising=False)
    assert week.figure_doc_limit() == 200
    monkeypatch.setenv("CG_WEEK_FIGURE_DOCS", "12")
    assert week.figure_doc_limit() == 12


def test_a_conflict_whose_replaced_versions_are_not_known_is_not_guessed(Sx, monkeypatch, quiet_week):  # noqa: F811
    _doc(Sx, "larch-budget.txt", timedelta(days=1))
    conflict = {"verdict": "conflict", "sides": [{"doc_id": "larch-budget.txt"}, {"doc_id": "larch-budget.txt"}]}
    monkeypatch.setattr(week, "_ready_index", lambda S_: {"conflicts": [conflict]})
    Sx._store().__dict__.pop("_families_cache", None)
    log = _builders(monkeypatch)
    v = week.collect(Sx, 7, now=NOW)
    assert "disagreements" in v["skipped"] and _sec(v, "disagreements") is None and log == []
