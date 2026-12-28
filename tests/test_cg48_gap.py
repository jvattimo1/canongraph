"""cg48 fix round, C1 / M2 — a read in the gap between a log append and its materialization.

THE BUG: with read connections on (the desktop engine), an in-process write is two commits — the
log append (the log signature moves) and then the materialization/projection — and an off-lock
reader can run between them. The signature was the log alone, so whatever a reader built in that
gap (the review queue, the documents, the graph snapshot, families, document dates, Sources) was
cached under the FINAL signature and served until the log moved again: an accepted finding stayed
in Needs you, and clicking it again failed.

THE FIX: `log_signature()` carries the materialized and projected watermarks, read in ONE
statement with the head/count/rewrites (no torn hybrid). A gap build is keyed on a signature the
finished write never repeats. Document-scoped keys (document dates) carry "has the projection
caught up with the newest document event".

Every test runs with read connections forced ON and OFF (CG_STORE_READERS=1 / 0). All data is
fictional.

Deliberate breaks (applied, seen to fail, reverted):
  * `_SIG_SQL` without the two watermark columns -> every gap test fails with readers on;
  * docdates `_dates_sig` without the materialized flag -> test_document_dates_built_in_the_gap_are_not_pinned fails.
"""
import threading
import types

import pytest

from canongraph.backends.sqlite_log_store import SqliteLogStore


def _ev(name):
    return {"kind": "entity", "entity_type": "organization", "entity_key": name,
            "payload": {"properties": {"name": name}}}


def _doc(doc_id, text):
    return {"kind": "document", "payload": {"doc_id": doc_id, "source": f"{doc_id}.txt",
                                            "text": text}}


@pytest.fixture(params=["1", "0"], ids=["readers-on", "readers-off"])
def gstore(request, tmp_path, monkeypatch):
    monkeypatch.setenv("CG_STORE_READERS", request.param)
    s = SqliteLogStore(str(tmp_path / "log.sqlite"), resolution={"organization": ["name"]},
                       entity_types=["organization"], relationships={})
    s.init_schema()
    s.append_events([_ev("Alpha Fictional Group")])
    s.apply_incremental()
    s._test_readers = request.param
    yield s
    s.close()


def _in_gap(s, events, reader):
    """Run `reader()` on another thread while a writer holds the write lock between its log
    append (commit 1) and its materialization (commit 2). Returns what the reader returned."""
    in_gap, done = threading.Event(), threading.Event()
    out = {}

    def writer():
        with s.write_lock():
            s.append_events(events)          # commit 1: the log moves
            in_gap.set()
            done.wait(0.5)                   # the projection takes a moment
            s.apply_incremental()            # commit 2: the projection catches up

    def read():
        in_gap.wait(5)
        try:
            out["v"] = reader()
        finally:
            done.set()

    tw, tr = threading.Thread(target=writer), threading.Thread(target=read)
    tw.start(); tr.start(); tw.join(10); tr.join(10)
    return out["v"]


def test_a_reader_in_the_gap_never_gets_the_final_signature(gstore):
    sig, ents = _in_gap(gstore, [_ev("Beta Fictional Group")],
                        lambda: (gstore.log_signature(),
                                 sorted(e["natural_key"] for e in gstore.current_entities())))
    final_sig = gstore.log_signature()
    final = sorted(e["natural_key"] for e in gstore.current_entities())
    assert len(final) == 2
    assert not (sig == final_sig and ents != final), \
        f"pre-materialization state {ents} under the final signature {final_sig}"


def test_signature_is_one_snapshot_with_both_watermarks(gstore):
    sig = gstore.log_signature()
    assert len(sig) == 5
    head, count, rewrites, materialized, projected = sig
    assert head == count == 1 and rewrites == 0 and materialized == 1
    gstore.append_events([_ev("Gamma Fictional Group")])
    moved = gstore.log_signature()
    assert moved[:2] == (2, 2) and moved[3] == 1      # appended, not yet materialized
    gstore.apply_incremental()
    assert gstore.log_signature()[3] == 2


def test_readcache_does_not_pin_a_body_built_in_the_gap(gstore, tmp_path, monkeypatch):
    from canongraph import readcache
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")    # desktop engine: the read cache is on
    readcache.clear()
    S = types.SimpleNamespace(_store=lambda: gstore,
                              _resolved=lambda: types.SimpleNamespace(data_dir=str(tmp_path)))
    build = lambda: sorted(e["natural_key"] for e in gstore.current_entities())  # noqa: E731
    readcache.cached(S, "ents", "", build)                                       # warm
    _in_gap(gstore, [_ev("Beta Fictional Group")],
            lambda: readcache.cached(S, "ents", "", build))                      # a poll in the gap
    later = [readcache.cached(S, "ents", "", build) for _ in range(3)]
    readcache.clear()
    assert later[-1] == build() and len(later[-1]) == 2


def test_document_dates_built_in_the_gap_are_not_pinned(gstore):
    from canongraph.docdates import fold as DF
    gstore.append_events([_doc("fictional-memo-a", "Northwind Fictional memo, March 2024.")])
    gstore.apply_incremental()
    assert set(DF.dates(gstore)) == {"fictional-memo-a"}
    got = _in_gap(gstore, [_doc("fictional-memo-b", "Southwind Fictional memo, May 2024.")],
                  lambda: set(DF.dates(gstore)))
    assert set(DF.dates(gstore)) == {"fictional-memo-a", "fictional-memo-b"}, \
        f"dates built in the gap ({sorted(got)}) are still served"


def test_sources_built_in_the_gap_are_not_pinned(gstore):
    from canongraph.autonomy.independence import cached_sources, document_texts
    gstore.append_events([_doc("fictional-memo-a", "Northwind Fictional memo about the harbour.")])
    gstore.apply_incremental()
    cached_sources(gstore)
    _in_gap(gstore, [_doc("fictional-memo-b", "Southwind Fictional memo about the river.")],
            lambda: cached_sources(gstore))
    src = cached_sources(gstore)
    assert set(document_texts(gstore)) == {"fictional-memo-a", "fictional-memo-b"}
    assert src is getattr(gstore, "_autonomy_sources")[1]
    assert getattr(gstore, "_autonomy_sources")[0] == tuple(sorted(
        (d, tuple(sorted(v["shas"]))) for d, v in document_texts(gstore).items())), \
        "Sources built in the gap are still served under the final signature"


def test_families_doclayer_and_spine_keys_move_after_the_gap(gstore):
    from canongraph.families import fold as FF
    from canongraph.doclayer import fold as DL
    from canongraph import spine as SP
    docs = lambda: sorted(d["doc_id"] for d in gstore.current_documents())  # noqa: E731
    keys = lambda: (FF._sig(gstore), DL._sig(gstore), SP._sig(gstore), docs())  # noqa: E731
    gap = _in_gap(gstore, [_doc("fictional-memo-c", "Eastwind Fictional memo.")], keys)
    final = keys()
    assert final[3] == ["fictional-memo-c"]
    for name, a, b in zip(("families", "doclayer", "spine"), gap[:3], final[:3]):
        assert not (a == b and gap[3] != final[3]), \
            f"{name}: a build in the gap ({gap[3]}) would be keyed like the final state"


def test_doclayer_marks_follow_the_longer_signature(gstore):
    from canongraph.doclayer import fold as DL
    sig = DL._sig(gstore)
    assert len(sig) == len(gstore.log_signature()) + len(DL._MARKED)
    assert tuple(sig[-len(DL._MARKED):]) == DL._marks(gstore)
