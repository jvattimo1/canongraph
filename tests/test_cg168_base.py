"""cg168 - the conflicts base: saved in two files and read lazily, claims reused per document,
table matching on a switch. Same findings as before, field by field. Invented data only."""
import glob
import json
import os
import threading
import time

import pytest

from canongraph import derived
from canongraph.conflicts import claims as C, issues as I, service as CS
from tests import cg163_project as G
from tests.test_cg163_conflicts_cost import S, _quiet  # noqa: F401


def _workbook(path, rev):
    import openpyxl
    w = openpyxl.Workbook()
    ws = w.active
    ws.title = "Plan"
    ws.append(["Portfolio summary"])
    ws.append(["USD thousands"])
    ws.append([])
    ws.append(["Company", "FY2025 ARR", "FY2025 Headcount"])
    for i in range(6):
        ws.append([f"Org {i:04d} Holdings", rev + i, 100 + i])
    w.save(path)


def _project(S, n=24):
    G.build(S, n_docs=n, n_orgs=10, per_doc=5, filler=1)
    for k, rev in enumerate((20, 21)):
        p = str(S.tmp / f"book{k}.xlsx")
        _workbook(p, rev)
        S.ingest_file(p)
    S.wait_for_extraction(120)


def _build(S):
    s = S._store()
    s.__dict__.pop("_conflicts_index", None)
    return CS._build_base(S, s, CS._sig(s))


def _full(base):
    return list(base["conflicts"])


def _dir(S):
    return derived._dir(S._store())


@pytest.fixture()
def P(S, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    _project(S)
    return S


def test_the_split_base_holds_the_same_findings_as_the_one_file_base(P, monkeypatch):
    monkeypatch.setenv("CG_CONFLICTS_SPLIT", "off")
    monkeypatch.setenv("CG_CLAIMS_CACHE", "off")
    ref = _build(P)
    assert not isinstance(ref, CS.LazyBase) and not glob.glob(_dir(P) + "/conflicts_explained_*")
    ref_conflicts = _full(ref)
    assert len(ref_conflicts) > 50
    monkeypatch.delenv("CG_CONFLICTS_SPLIT")
    monkeypatch.delenv("CG_CLAIMS_CACHE")
    got = _build(P)
    assert isinstance(got, CS.LazyBase)
    assert 0 < len(got.primary) < len(ref_conflicts)
    assert not got.loaded()                       # holding the base does not hold the second file
    assert json.loads(json.dumps(_full(got))) == json.loads(json.dumps(ref_conflicts))
    # a process that only loads the saved files sees the same
    s = P._store()
    s.__dict__.pop("_conflicts_index", None)
    derived._MEMO.clear()
    idx = CS.index(P)
    assert json.loads(json.dumps(idx["conflicts"])) == json.loads(json.dumps(
        CS._overlay_list(ref_conflicts, CS._resolutions(s))))
    assert set(idx["by_id"]) == {c["id"] for c in ref_conflicts}
    # the first file is a fraction of the findings, the second is the rest
    a = os.path.getsize(_dir(P) + "/conflicts_index.json")
    b = sum(os.path.getsize(f) for f in glob.glob(_dir(P) + "/conflicts_explained_*.json"))
    assert a < b


def test_the_conflicts_page_reads_the_first_file_only_and_answers_as_before(P, monkeypatch):
    monkeypatch.setenv("CG_CONFLICTS_SPLIT", "off")
    ref_base = _build(P)
    s = P._store()
    ref = I.issues(P, "open", limit=100, idx=CS._overlay(s, ref_base))
    ref_checked = I.issues(P, "checked", limit=100, idx=CS._overlay(s, ref_base))
    monkeypatch.delenv("CG_CONFLICTS_SPLIT")
    base = _build(P)
    s.__dict__.pop("_conflicts_index", None)
    derived._MEMO.clear()
    idx = CS._overlay(s, CS._versioned(derived.load(s, "conflicts_index", None), s))
    assert isinstance(idx, CS.OverlaidSplit)
    out = I.issues(P, "open", limit=100, idx=idx)
    out_checked = I.issues(P, "checked", limit=100, idx=idx)
    assert not idx.base.loaded(), "issues() must not read the second file"
    assert json.dumps(out, sort_keys=True, default=str) == json.dumps(ref, sort_keys=True, default=str)
    assert json.dumps(out_checked, sort_keys=True, default=str) == json.dumps(
        ref_checked, sort_keys=True, default=str)
    assert out["explained"] == ref["explained"]
    # the other screens still get everything, from the second file
    lst = CS.listing(P, limit=500)
    assert lst["by_verdict"]


def test_a_check_shows_at_once_on_the_split_base(P):
    base = _build(P)
    s = P._store()
    first = I.issues(P, "open", limit=5, idx=CS._overlay(s, base))
    assert first["issues"]
    it = first["issues"][0]
    I.check(P, it["entity_id"], it["aspect"], "neither", "tester")
    after = I.issues(P, "checked", limit=100, idx=CS._overlay(s, base))
    assert any(x["entity_id"] == it["entity_id"] and x["aspect"] == it["aspect"]
               for x in after["issues"])


def test_claims_are_reused_per_document_and_equal_a_fresh_read(P, monkeypatch):
    s = P._store()
    calls = []
    real = C.mine_text
    monkeypatch.setattr(C, "mine_text", lambda corpus, d: (calls.append(d), real(corpus, d))[1])
    monkeypatch.setenv("CG_CLAIMS_CACHE", "off")
    ref = json.loads(json.dumps(_full(_build(P))))
    n_docs = len(calls)
    assert n_docs >= 20
    calls.clear()
    monkeypatch.delenv("CG_CLAIMS_CACHE")
    first = json.loads(json.dumps(_full(_build(P))))
    assert len(calls) == n_docs and first == ref          # a first build reads everything
    calls.clear()
    second = json.loads(json.dumps(_full(_build(P))))
    assert calls == [] and second == ref                 # nothing changed: nothing re-read
    # a new document that names no new entity: only it is read, everything else is reused
    P.ingest_document("late.md", "# Late note\n\nOrg 0001 Holdings reported ARR of $99.0M.",
                      source="late.md")
    calls.clear()
    third = json.loads(json.dumps(_full(_build(P))))
    reread = list(calls)
    monkeypatch.setenv("CG_CLAIMS_CACHE", "off")
    fresh = json.loads(json.dumps(_full(_build(P))))
    assert third == fresh
    print("re-read after one new document:", len(reread), "of", n_docs + 1)
    assert "late.md" in reread


def test_a_changed_input_is_never_served_from_the_cache(P, monkeypatch):
    base = _build(P)
    s = P._store()
    cache = s.__dict__["_claims_cache"]
    assert cache["docs"]
    # a new entity changes what the miners link: the whole cache is refused, the result is fresh
    P.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": "Zed Works",
               "payload": {"properties": {"name": "Zed Works"}}}])
    P.ingest_document("zed.md", "# Zed\n\nZed Works reported ARR of $5.0M. Org 0002 Holdings "
                      "reported ARR of $77.0M.", source="zed.md")
    after = json.loads(json.dumps(_full(_build(P))))
    monkeypatch.setenv("CG_CLAIMS_CACHE", "off")
    fresh = json.loads(json.dumps(_full(_build(P))))
    assert after == fresh


def test_table_matching_is_a_switch_left_on(P, monkeypatch):
    assert C.tables_enabled()
    on = _full(_build(P))
    tables_on = sum(1 for c in on if c.get("detector") == "table")
    assert tables_on > 0
    monkeypatch.setenv("CG_CONFLICTS_TABLES", "off")
    assert not C.tables_enabled()
    off = _full(_build(P))
    assert sum(1 for c in off if c.get("detector") == "table") < tables_on
    assert len(off) < len(on)
    monkeypatch.setenv("CG_CONFLICTS_TABLES", "on")
    assert C.tables_enabled()


def test_a_redaction_leaves_nothing_of_the_document_in_either_file(P):
    P.ingest_document("secret.md", "# Larch secret\n\nOrg 0003 Holdings reported ARR of $123456.7M "
                      "in the Larchsecretword plan.", source="secret.md")
    base = _build(P)
    d = _dir(P)
    assert glob.glob(d + "/conflicts_explained_*.json")
    did = next(r["doc_id"] for r in P._store().query("SELECT doc_id, source FROM document")
               if r["source"] == "secret.md")
    P.redact(did)
    for f in glob.glob(d + "/**/*", recursive=True):
        if os.path.isfile(f):
            text = open(f, errors="ignore").read()
            assert "Larchsecretword" not in text and "123456.7" not in text, f
    assert not glob.glob(d + "/conflicts_explained_*.json")
    _quiet(P)


def test_a_split_base_is_truthy_so_no_caller_rebuilds_it_on_a_request(P):
    base = _build(P)
    s = P._store()
    assert isinstance(base, CS.LazyBase) and bool(base)
    assert bool(CS._overlay(s, base))
    assert CS.index(P) and CS._read_index(P)


def _mine(S):
    return json.loads(json.dumps(C._mine_texts(C.Corpus(S)), default=str))


def test_a_name_that_becomes_an_ordinary_word_elsewhere_is_not_served_from_the_cache(S, monkeypatch):  # noqa: F811
    """cg168b: a document names "Widget" by its short form only; another document then writes
    "widget" in lower case often enough that the name reads as an ordinary word. The first
    document's text, mentions and own words did not change, but its claims did."""
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    S.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": "Widget",
               "payload": {"properties": {"name": "Widget", "short_name": "Wgtco"}}}])
    S.ingest_document("a.md", "# Quarterly note\n\nWgtco reported ARR of $5.0M in 2025.",
                      source="a.md")
    S.wait_for_extraction(60)
    assert any(c["entity"] == "Widget" for c in _mine(S))
    S.ingest_document("b.md", "# Shop\n\nThe widget is small. A widget, a widget, another widget "
                      "and one more widget were sold.", source="b.md")
    S.wait_for_extraction(60)
    cached = _mine(S)
    monkeypatch.setenv("CG_CLAIMS_CACHE", "off")
    assert cached == _mine(S)


def test_a_redaction_removes_unfinished_writes_of_either_file(P):
    """cg168b: a crash between writing and renaming leaves a temporary file holding the quotes."""
    _build(P)
    d = _dir(P)
    left = [os.path.join(d, "conflicts_explained_abc123.json.999.1.tmp"),
            os.path.join(d, "conflicts_index.json.999.1.tmp")]
    for f in left:
        with open(f, "w") as fh:
            fh.write('{"quote": "Larchleftover"}')
    CS.forget(P)
    assert not any(os.path.exists(f) for f in left)
    _quiet(P)
