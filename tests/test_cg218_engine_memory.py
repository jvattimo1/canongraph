"""cg218 - the main engine held 12.9 GB on a project of about 1,500 documents. What held it, and
what now does not. Every name is invented.

The holders (measured on a synthetic project of the real one's shape, `scripts/eval/memory/`):
  * the whole decoded event log kept by the store (`_events_memo`): every document's text, every
    chunk's text again, every table, read by `st.read_events()` in the open-time warm-up and by
    three readers that wanted only one kind of event;
  * `Sources` (the independence index every review, trust and dossier read goes through) holding
    the text of every document for as long as the store lives;
  * the graph snapshot and the families fold reading every document and chunk into a list.

Each guard below states what must stay the same (the answers) and what must not come back (the
retention). Deliberate breaks, applied and seen to fail:
  * `_entity_event_index` back on `read_events()`        -> test_the_dossier_index_does_not_decode_the_log
  * `Sources` built with `document_texts(store)` (eager) -> test_sources_do_not_hold_document_text
  * `_light_row` returning the row unchanged             -> test_light_read_leaves_out_text_not_the_rest
  * `_corpus_tokens` counting every length as ASCII      -> test_corpus_tokens_equal_the_text_count
"""
import json

import pytest

from tests.autonomy_fixtures import mem  # noqa: F401


def _person(name):
    return {"kind": "entity", "entity_type": "person", "entity_key": name,
            "payload": {"properties": {"name": name}}}


def _docs(S, n=6, size=2500):
    words = "amber birch cedar dune ember fjord grove heath iris juniper".split()
    for i in range(n):
        body = " ".join(words[(i + j) % len(words)] for j in range(size // 7))
        S.ingest_document(doc_id=f"d{i}", source=f"Memo {words[i % 10]} {i}.md",
                          text=f"Note {i} by Maya Okonkwo at Harbor Labs.\n\n{body}\n")


# ── the kind read ─────────────────────────────────────────────────────────────────────────────

def test_read_events_of_is_the_filtered_full_read(mem):
    S = mem
    _docs(S, 3)
    S.ingest([_person("Kind Reader")])
    st = S._store()
    full = st.read_events()
    for kinds in (("entity",), ("document", "entity"), ("chunk_set_created",), ("no_such_kind",)):
        got = st.read_events_of(kinds)
        want = [e for e in full if e["kind"] in kinds]
        assert [(e["event_id"], e["kind"], e["payload"]) for e in got] == \
            [(e["event_id"], e["kind"], e["payload"]) for e in want]
        assert [sorted(e) for e in got] == [sorted(e) for e in want]      # the same row shape
    assert st.read_events_of(()) == []


def test_read_events_of_keeps_nothing(mem):
    S = mem
    _docs(S, 3)
    st = S._store()
    st._events_memo = None
    st._events_light_memo = None
    st.read_events_of(("document", "chunk_set_created"))
    assert st._events_memo is None and st._events_light_memo is None


def test_light_read_leaves_out_text_not_the_rest(mem):
    S = mem
    _docs(S, 3)
    st = S._store()
    full = {e["event_id"]: e for e in st.read_events()}
    light = {e["event_id"]: e for e in st.read_events(light=True)}
    assert set(full) == set(light)
    kinds = {e["kind"] for e in full.values()}
    assert {"document", "chunk_set_created"} <= kinds
    for eid, e in full.items():
        l = light[eid]
        if e["kind"] == "document":
            assert "text" in e["payload"] and "text" not in l["payload"]
            assert l["payload"] == {k: v for k, v in e["payload"].items() if k != "text"}
        elif e["kind"] == "chunk_set_created":
            assert e["payload"]["chunks"] and "chunks" not in l["payload"]
            assert l["payload"] == {k: v for k, v in e["payload"].items() if k != "chunks"}
        elif e["kind"] in st.HEAVY_KINDS:
            assert l["payload"] == {}
        else:
            assert l["payload"] == e["payload"]
    # the light view of a fully decoded log is the same thing
    st.read_events()
    again = {e["event_id"]: e for e in st.read_events(light=True)}
    assert {k: v["payload"] for k, v in again.items()} == {k: v["payload"] for k, v in light.items()}


def test_the_autonomy_fold_does_not_keep_document_text(mem):
    S = mem
    _docs(S, 4)
    from canongraph.autonomy import logfold
    st = S._store()
    st._autonomy_fold = None
    st._events_memo = None
    st._events_light_memo = None
    logfold.cached(st)
    assert st._events_memo is None
    held = st._events_light_memo[2]
    assert not any("text" in e["payload"] for e in held if e["kind"] == "document")
    assert not any("chunks" in e["payload"] for e in held if e["kind"] == "chunk_set_created")


def test_the_dossier_index_does_not_decode_the_log(mem):
    S = mem
    _docs(S, 3)
    S.ingest([_person("Index Person"), _person("Second Person")])
    st = S._store()
    st.__dict__.pop("_eei", None)
    st._events_memo = None
    idx = st._entity_event_index()
    assert st._events_memo is None, "the per-entity index decoded the whole log"
    ref = {}
    for ev in st.read_events():
        st._eei_add(ref, ev)
    assert {k: [e["event_id"] for e in v] for k, v in idx.items()} == \
        {k: [e["event_id"] for e in v] for k, v in ref.items()}
    assert idx


def test_the_warm_up_does_not_decode_the_log(mem, monkeypatch):
    """Opening a project warms the read caches in the background; it used to call
    `st.read_events()`, which the store then kept."""
    import threading
    import time
    S = mem
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    _docs(S, 4)
    st = S._store()
    S._WARMED.clear()
    st._events_memo = None
    S._warm_read_caches()
    end = time.monotonic() + 30
    while time.monotonic() < end and any(t.is_alive() and t.name == "cg-warm"
                                         for t in threading.enumerate()):
        time.sleep(0.05)
    assert st._events_memo is None, "the open-time warm-up kept the decoded log"


def test_contradictions_and_scored_text_read_by_kind(mem, monkeypatch):
    S = mem
    _docs(S, 3)
    S.ingest([_person("Some Person")])
    st = S._store()
    st._events_memo = None
    from canongraph.conflicts import text as TX
    assert TX._scored_events(st) == []
    assert st._events_memo is None


# ── Sources: the text of a document is read when asked ────────────────────────────────────────

def test_lazy_document_texts_are_the_eager_ones(mem):
    S = mem
    _docs(S, 5)
    from canongraph.autonomy import independence as I
    st = S._store()
    eager = I.document_texts(st)
    lazy = I.document_texts(st, lazy=True)
    assert list(eager) == list(lazy)
    for d in eager:
        assert lazy[d]["text"] == eager[d]["text"]
        assert lazy[d].get("text") == eager[d]["text"]
        assert lazy[d]["shas"] == eager[d]["shas"] and lazy[d]["source"] == eager[d]["source"]
        assert lazy[d].get("source") == eager[d]["source"]
        assert lazy[d] and len(lazy[d]) == 3


def test_sources_answer_as_before(mem):
    S = mem
    _docs(S, 6)
    from canongraph.autonomy import independence as I
    st = S._store()
    old = I.Sources(I.document_texts(st))
    new = I.Sources(I.document_texts(st, lazy=True))
    assert old.cluster == new.cluster
    assert old.pair_jaccard == new.pair_jaccard
    for d, v in old.docs.items():
        assert old.context(d, 40, 90) == new.context(d, 40, 90)
        assert old.context(d, None, 90) == new.context(d, None, 90) == ""
        assert (new.docs.get(d) or {}).get("text") == v["text"]
    assert new.docs.get("missing") is None


def test_sources_do_not_hold_document_text(mem):
    S = mem
    _docs(S, 30, size=4000)
    from canongraph.autonomy import independence as I
    st = S._store()
    for a in ("_autonomy_sources",):
        st.__dict__.pop(a, None)
    src = I.cached_sources(st)
    loader = src.docs["d0"]._loader
    loader._lru.clear()
    loader._held = 0
    loader._cap = 20000                       # cg230: the bound is bytes, not a count of documents
    total = sum(len(src.docs[d]["text"]) for d in src.docs)           # reads each, one at a time
    held = sum(len(t) for t in loader._lru.values())
    assert loader.held_bytes() <= loader._cap + 6000 and held < total
    assert len(src.docs) == 30
    # a text read after the build is the document's current text
    assert src.docs["d7"]["text"].startswith("Note 7 by Maya Okonkwo")


def test_a_redacted_document_is_not_served_from_the_loader(mem):
    S = mem
    _docs(S, 4)
    from canongraph.autonomy import independence as I
    st = S._store()
    src = I.cached_sources(st)
    assert src.docs["d1"]["text"].startswith("Note 1")
    S.ingest_document(doc_id="d1", source="Memo changed.md", text="A different body for d1.")
    src2 = I.cached_sources(st)
    assert src2.docs["d1"]["text"] == "A different body for d1."


# ── the graph snapshot and the families fold ──────────────────────────────────────────────────

def test_corpus_tokens_equal_the_text_count(mem):
    S = mem
    _docs(S, 4)
    S.ingest_document(doc_id="uni", source="Uni.md", text="Zoë Müller and 東京 — a note ✓ " * 30)
    S.ingest_document(doc_id="short", source="Short.md", text="x")
    S.ingest_document(doc_id="nul", source="Nul.md", text="before\x00after the break " * 40)
    from canongraph import viewer
    st = S._store()
    want = sum(viewer._est_tokens(d.get("text")) for d in st.current_documents())
    assert viewer._corpus_tokens(st) == want and want > 0


def test_graph_documents_are_the_stored_ones(mem):
    S = mem
    _docs(S, 3)
    S.ingest_document(doc_id="session-1", source="session:abc123", text="Headline of the session\nmore")
    S.ingest_document(doc_id="9f8e7d6c5b4a39281706", source="9f8e7d6c5b4a39281706",
                      text="Quarterly renewal summary for Harbor Labs\n\nbody")
    from canongraph import viewer
    st = S._store()
    ref = st.current_documents()
    got = viewer._graph_documents(st)
    assert [d["doc_id"] for d in got] == [d["doc_id"] for d in ref]
    for g, r in zip(got, ref):
        assert g["source"] == r["source"] and g["links"] == r["links"]
        assert viewer._doc_label(g) == viewer._doc_label(r)


def test_families_inputs_are_the_same_without_reading_every_body(mem):
    S = mem
    for i in range(4):
        S.ingest_document(doc_id=f"r{i}", source=f"Quarterly Review v{i + 1}.docx",
                          text="Harbor Labs reviewed the renewal plan in detail this quarter, "
                               "and the plan names Maya Okonkwo as owner.\n\n"
                               + ("A paragraph about the fleet and its costs, long enough to count. " * 4)
                               + f"\n\nRevision {i}: " + "x" * 50)
    from canongraph.families import fold as FF
    st = S._store()
    lean = FF.inputs(st)

    class _NoQuery:
        """The same store without a SQL surface: the pre-cg218 reads (whole bodies, whole chunks)."""

        def __init__(self, s):
            self._s = s

        def __getattr__(self, name):
            if name == "query":
                raise AttributeError(name)
            return getattr(self._s, name)

    eager = FF.inputs(_NoQuery(st))
    key = lambda r: r["doc_id"]  # noqa: E731
    lean, eager = sorted(lean, key=key), sorted(eager, key=key)
    assert [(r["doc_id"], r["source"], sorted(r["shas"]), sorted(r["chunks"]), sorted(r["marks"] or ()),
             r["date_key"]) for r in lean] == \
        [(r["doc_id"], r["source"], sorted(r["shas"]), sorted(r["chunks"]), sorted(r["marks"] or ()),
          r["date_key"]) for r in eager]
    assert any(r["chunks"] for r in lean)


def test_the_graph_snapshot_is_built_without_listing_every_body(mem, monkeypatch):
    """`graph_base` and the families fold used `current_documents()` (every body). Neither calls it
    now; the nodes are the same."""
    S = mem
    _docs(S, 5)
    S.ingest([_person("Snapshot Person")])
    from canongraph import viewer
    st = S._store()
    base_ref = viewer.graph_base(st)
    calls = []
    real = type(st).current_documents

    def spy(self):
        calls.append(1)
        return real(self)
    monkeypatch.setattr(type(st), "current_documents", spy)
    base = viewer.graph_base(st)
    from canongraph.families import fold as FF
    FF.inputs(st)
    assert not calls, "a snapshot read every document body"
    assert {k: v["label"] for k, v in base["nodes"].items()} == \
        {k: v["label"] for k, v in base_ref["nodes"].items()}
    assert sorted(map(json.dumps, base["edges"], [True] * len(base["edges"]))) == \
        sorted(map(json.dumps, base_ref["edges"], [True] * len(base_ref["edges"])))


# ── a memory bound (generous: the saving cannot silently come back) ───────────────────────────

def test_the_open_time_reads_keep_far_less_than_the_documents(mem, monkeypatch):
    """40 documents of 40 KB (1.6 MB of text). After the autonomy fold, the sources index and the
    families inputs are built, what the process holds on their account is a small fraction of the
    text (before cg218: the text twice over, plus the decoded log, so well above it)."""
    import gc
    import tracemalloc
    monkeypatch.setenv("CG_SOURCE_TEXT_CACHE_MB", "0.25")   # cg230: the text cache is bounded by bytes
    S = mem
    body = "".join(f"Sentence {j} about Harbor Labs and the {j % 13} plan. " for j in range(800))
    for i in range(40):
        S.ingest_document(doc_id=f"big{i}", source=f"Big {i}.md", text=f"Doc {i}\n\n{body}{i}")
    st = S._store()
    for a in ("_autonomy_fold", "_autonomy_sources", "_events_memo", "_events_light_memo",
              "_families_cache", "_families_doc_memo", "_eei"):
        st.__dict__[a] = None
    gc.collect()
    text_bytes = 40 * len(body)
    tracemalloc.start()
    base = tracemalloc.get_traced_memory()[0]
    from canongraph.autonomy import independence as I, logfold
    from canongraph.families import fold as FF
    logfold.cached(st)
    I.cached_sources(st)
    FF.inputs(st)
    st._entity_event_index()
    gc.collect()
    held = tracemalloc.get_traced_memory()[0] - base
    tracemalloc.stop()
    assert held < 0.6 * text_bytes, f"held {held} bytes for {text_bytes} bytes of text"


# ── cg229 review: the per-entity index and an append landing during its read ──────────────────

def test_the_dossier_index_never_counts_an_event_twice(mem):
    """The index is stored under the log signature read BEFORE its by-kind read. An append (the
    extract worker's, another process) landing between the two put the new event in the index
    while the signature said it was not there yet: the next call extended the index with the same
    event again (a dossier showing one fact twice), and kept it so until a rewrite."""
    S = mem
    S.ingest([_person("Race Person")])
    st = S._store()
    st.__dict__.pop("_eei", None)
    real = st.read_events_of
    fired = []

    def append_then_read(kinds):
        if not fired:
            fired.append(1)
            S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": "Race Person",
                       "payload": {"properties": {"name": "Race Person", "role": "Partner"}}}])
        return real(kinds)

    st.read_events_of = append_then_read
    try:
        st._entity_event_index()
    finally:
        del st.read_events_of
    idx = st._entity_event_index()            # the next dossier read extends the index
    ids = [e["event_id"] for v in idx.values() for e in v]
    assert len(ids) == len(set(ids)), f"an event indexed twice: {ids}"
    ref = {}
    for ev in st.read_events():
        st._eei_add(ref, ev)
    assert {k: [e["event_id"] for e in v] for k, v in idx.items()} == \
        {k: [e["event_id"] for e in v] for k, v in ref.items()}


# ── cg229 review: opening a dossier must not bring the decoded log back ───────────────────────

def test_the_dossier_impact_reads_do_not_decode_the_log(log_store):
    """Opening a dossier asks `/v1/facts/impact` (FactActions), which folds the demotion and the
    verification markers. Through `read_events()` that decoded the whole log - every document's
    text, every chunk set, every table - and the store kept it for the life of the process: the
    first dossier click undid cg218's saving. Same answers, read by kind."""
    from canongraph import prune as P
    s = log_store
    a = {"type": "entity", "entity_type": "company", "natural_key": "name=harbor labs"}
    b = {"type": "entity", "entity_type": "company", "natural_key": "name=osprey works"}
    s.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Harbor Labs",
         "payload": {"properties": {"name": "Harbor Labs"}}},
        {"kind": "entity", "entity_type": "company", "entity_key": "Osprey Works",
         "payload": {"properties": {"name": "Osprey Works"}}},
        {"kind": "document", "payload": {"doc_id": "m1", "text": "Harbor Labs memo. " * 200,
                                         "links": []}},
        {"kind": "demotion", "payload": {"target": a, "actor": "pruner", "tier": "soft"}},
        {"kind": "demotion", "payload": {"target": b, "actor": "pruner", "tier": "soft"}},
        {"kind": "promotion", "payload": {"target": b, "actor": "user"}},
    ])
    s.append_events(P.build_verification_events([a], actor="user", verified=True))
    s.append_events(P.build_verification_events([a], actor="user", verified=False))
    s.append_events(P.build_verification_events([b], actor="user", verified=True))
    s.apply_incremental()
    s._events_memo = s._events_light_memo = None
    dem, ver = P.current_demotions(s), P.current_verifications(s)
    assert s._events_memo is None, "a dossier's impact read decoded and kept the whole log"
    full = s.read_events()
    assert dem == P.demotions_from_events(full)
    assert [d["target"] for d in dem] == [a]
    want = {}
    for ev in full:
        if ev["kind"] == "verification":
            want[P._target_key((ev["payload"] or {}).get("target") or {})] = \
                bool((ev["payload"] or {}).get("verified", True))
    assert ver == want and ver[P._target_key(a)] is False and ver[P._target_key(b)] is True
