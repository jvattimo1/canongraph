"""Document diversity in search (canongraph/diversify.py): one long document must not fill the
whole candidate pool or the whole answer. Fictional rows only."""
from canongraph import diversify as D


def _rows(spec):
    # spec: list of doc ids, in ranked order; chunk ids are unique per position
    return [{"chunk_id": f"{d}#c{i}", "doc_id": d, "text": f"t{i}"} for i, d in enumerate(spec)]


def test_cap_per_doc_keeps_order_and_limits_each_document():
    rows = _rows(["big"] * 6 + ["a", "big", "b", "c"])
    out = D.cap_per_doc(rows, 2, 5)
    assert [r["doc_id"] for r in out] == ["big", "big", "a", "b", "c"]


def test_cap_per_doc_zero_means_off():
    rows = _rows(["big"] * 6)
    assert D.cap_per_doc(rows, 0, 4) == rows[:4]


def test_cap_per_doc_doc_id_falls_back_to_chunk_id():
    rows = [{"chunk_id": "d1#c1"}, {"chunk_id": "d1#c2"}, {"chunk_id": "d2#c1"}]
    out = D.cap_per_doc(rows, 1, 5, doc_of=lambda r: r["chunk_id"].split("#")[0])
    assert [r["chunk_id"] for r in out] == ["d1#c1", "d2#c1"]


def test_spread_moves_overflow_after_other_documents_and_backfills():
    rows = _rows(["big", "big", "big", "big", "a", "b"])
    out = D.spread(rows, 2)
    assert [r["doc_id"] for r in out] == ["big", "big", "a", "b", "big", "big"]
    # nothing is dropped: a one-document memory still gets its passages
    one = _rows(["only"] * 4)
    assert D.spread(one, 2) == one


def test_spread_off_is_identity():
    rows = _rows(["big", "big", "big", "a"])
    assert D.spread(rows, 0) == rows


def test_settings_read_env(monkeypatch):
    monkeypatch.setenv("CG_SEARCH_DOC_CAP", "3")
    monkeypatch.setenv("CG_SEARCH_ARM_DOC_CAP", "junk")
    s = D.settings()
    assert s.out_cap == 3
    assert s.arm_cap == D.DEFAULT_ARM_CAP
    monkeypatch.setenv("CG_SEARCH_DOC_CAP", "-1")
    assert D.settings().out_cap == D.DEFAULT_OUT_CAP


# ── through `search` ─────────────────────────────────────────────────────────────────────────
import pytest  # noqa: E402

import canongraph.server as S  # noqa: E402


@pytest.fixture()
def embedded_profile(monkeypatch, tmp_path):
    from canongraph import profile as P
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    monkeypatch.setenv("CG_RERANK_DEFAULT", "off")
    P.create_profile("work", topology_src="canongraph/default_topology.yaml")
    P.set_active_profile("work")
    S._reset_backend()
    yield "work"
    log, graph = S._backend()
    log.close(); graph.close()
    S._reset_backend()


def _ingest_corpus():
    block = ("Turbine maintenance schedule for the Brenmoor site: the turbine maintenance "
             "window, turbine maintenance crew rota and turbine maintenance parts list. ")
    long_doc = "\n\n".join(f"Section {i}. " + block * 6 for i in range(24))
    S.ingest_document("export", long_doc, source="export.csv")
    for name in ("memo-a", "memo-b", "memo-c"):
        S.ingest_document(name, f"{name}: the turbine maintenance schedule slipped a week.",
                          source=f"{name}.txt")


def _docs(res):
    return [p["source"] for p in res["passages"]]


def test_one_long_document_no_longer_fills_the_answer(embedded_profile, monkeypatch):
    _ingest_corpus()
    res = S.search("turbine maintenance schedule", top_k=5)
    docs = _docs(res)
    # the three short memos all reach the top 5; the long export keeps at most two slots there
    assert {"memo-a.txt", "memo-b.txt", "memo-c.txt"} <= set(docs)
    assert docs.count("export.csv") == 2
    # mutation check: with diversity off the long document takes every slot
    monkeypatch.setenv("CG_SEARCH_ARM_DOC_CAP", "0")
    monkeypatch.setenv("CG_SEARCH_DOC_CAP", "0")
    off = _docs(S.search("turbine maintenance schedule", top_k=5))
    assert off.count("export.csv") > 2
