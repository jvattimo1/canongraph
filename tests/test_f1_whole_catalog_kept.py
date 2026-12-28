"""The table finder read and decoded the whole table list on every search (field test follow-up,
21 Dec). The list is kept while its signature is unchanged, and a new or re-read table is seen."""
from canongraph.tabular import service as tab
from tests.test_tables import mem  # noqa: F401  (fixture)


def test_kept_until_the_catalog_changes(mem, monkeypatch):  # noqa: F811
    S, tmp = mem
    S.ingest_file(str(tmp / "arr.csv"))
    st = S._store()
    calls = []
    real = tab.list_tables
    monkeypatch.setattr(tab, "list_tables", lambda store, doc_id=None: calls.append(doc_id) or real(store, doc_id))
    first = tab.find_tables(st, "ARR by segment")
    assert first and calls == [None]
    assert tab.find_tables(st, "ARR by segment") == first
    assert tab.find_tables(st, "customer region") and calls == [None]        # not read again
    S.ingest_file(str(tmp / "churn.xlsx"))                                   # a new table arrives
    del calls[:]                                                             # (the import lists tables itself)
    got = tab.find_tables(S._store(), "monthly churn")
    assert calls == [None]                                                   # the finder read the list once more
    assert any("churn" in str(t.get("source") or "").lower() for t in got)
    assert tab.table_hits(S._store(), "ARR segment") and calls == [None]


def test_one_document_and_no_question_still_read_the_list(mem, monkeypatch):  # noqa: F811
    S, tmp = mem
    S.ingest_file(str(tmp / "arr.csv"))
    st = S._store()
    doc = tab.list_tables(st)[0]["doc_id"]
    assert tab.find_tables(st) and tab.find_tables(st, "ARR", doc_id=doc)
    assert "_tab_whole_catalog" not in st.__dict__


def test_a_store_that_cannot_answer_the_signature_reads_afresh(mem, monkeypatch):  # noqa: F811
    S, tmp = mem
    S.ingest_file(str(tmp / "arr.csv"))
    st = S._store()
    want = tab.find_tables(st, "ARR by segment")
    st.__dict__.pop("_tab_whole_catalog", None)
    monkeypatch.setattr(type(st), "query", lambda self, *a, **k: (_ for _ in ()).throw(RuntimeError("no")))
    assert tab._whole_catalog(st) and "_tab_whole_catalog" not in st.__dict__
    monkeypatch.undo()
    assert tab.find_tables(st, "ARR by segment") == want
