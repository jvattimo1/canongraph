"""cg230 - the full read of the log must not bring the whole text of a project back for good.

cg218 stopped the engine keeping the decoded log when a project opens; the review (cg229) found
that a handful of ordinary actions still called the FULL read (`read_events()`), and the store
kept what it decoded - every document's text, every chunk set, every table - for the life of the
process. The choice made here: the store keeps ONE decoded copy, the lean one (the light read:
no document text, chunk text or table); a full read fills the four heavy kinds in from SQL for
the caller alone. Callers that wanted one kind read it by kind; callers that fold the log read the
lean copy and fetch a heavy row by id only when they copy one.

Deliberate breaks, applied and seen to fail:
  * `read_events` keeping its result in `_events_light_memo` rows  -> test_a_full_read_keeps_nothing_heavy
  * `FullById.get` returning the lean row                          -> test_full_by_id_hands_back_the_whole_row
  * `Sources.context` reading with a 12-document cache             -> test_the_quote_check_is_fast
Every name is invented.
"""
import gc
import json
import time
import tracemalloc

import pytest

from tests.autonomy_fixtures import mem  # noqa: F401

SECRET = "Zephyrine-Quokka-7731"


def _docs(S, n=24, size=40000):
    words = "amber birch cedar dune ember fjord grove heath iris juniper".split()
    total = 0
    for i in range(n):
        body = " ".join(words[(i + j) % len(words)] + str(j % 97) for j in range(size // 8))
        text = f"Kestrel Growth Partners signed a letter with Maya Okonkwo (note {i}).\n\n{body}\n"
        total += len(text)
        S.ingest_document(f"d{i}.md", text, source=f"d{i}.md")
    return total


def _held(fn):
    """Bytes still held after `fn()` and a collection, by tracemalloc."""
    gc.collect()
    a, _ = tracemalloc.get_traced_memory()
    out = fn()
    del out
    gc.collect()
    b, _ = tracemalloc.get_traced_memory()
    return b - a


@pytest.fixture()
def traced():
    tracemalloc.start()
    try:
        yield
    finally:
        tracemalloc.stop()


def _decoded_directly(st):
    rows = st.query("SELECT * FROM event_log ORDER BY event_id")
    return st._decode_events(rows)


# ── the memo ────────────────────────────────────────────────────────────────────────────────

def test_a_full_read_keeps_nothing_heavy(mem, traced):
    S = mem
    text = _docs(S)
    st = S._store()
    st.read_events(light=True)                       # what the open already holds
    held = _held(lambda: len(st.read_events()))
    assert held < 0.25 * text, f"a full read left {held} bytes held for {text} of text"
    assert getattr(st, "_events_memo", None) is None
    for r in st._events_light_memo[2]:
        p = r["payload"]
        assert "text" not in p and "chunks" not in p
        if r["kind"] in st.HEAVY_KINDS:
            assert p == {}


def test_a_full_read_is_the_old_full_read(mem):
    S = mem
    _docs(S, 4, 3000)
    st = S._store()
    want = _decoded_directly(st)
    st.read_events(light=True)
    got = st.read_events()
    assert got == want and [sorted(r) for r in got] == [sorted(r) for r in want]
    assert any(r["kind"] == "document" and r["payload"].get("text") for r in got)
    # an append, then a purge, then a full read: still the same rows
    S.ingest_document("late.md", "A late note about Maya Okonkwo.", source="late.md")
    assert st.read_events() == _decoded_directly(st)
    victim = [r["event_id"] for r in st.read_events_of(("entity",))][:1]
    st.purge_events(victim, "activity_undone", {"group_id": "t", "proposal_ids": [],
                                                "actor": "t", "at": "2026-01-01T00:00:00+00:00",
                                                "event_count": 1})
    assert st.read_events() == _decoded_directly(st)


def test_full_by_id_hands_back_the_whole_row(mem):
    S = mem
    _docs(S, 3, 2000)
    st = S._store()
    from canongraph.events_view import FullById, lean_events
    ev = lean_events(st)
    by = FullById(st, ev)
    doc = next(e for e in ev if e["kind"] == "document")
    assert "text" not in doc["payload"]
    full = by.get(doc["event_id"])
    assert full["payload"]["text"].startswith("Kestrel Growth Partners")
    assert by[doc["event_id"]]["payload"]["text"] == full["payload"]["text"]
    other = next(e for e in ev if e["kind"] not in ("document", "chunk_set_created"))
    assert by.get(other["event_id"]) is other
    assert by.get(10 ** 9) is None


# ── the actions that used to bring it back ──────────────────────────────────────────────────

def test_no_listed_action_brings_the_text_back(mem, traced):
    S = mem
    text = _docs(S)
    st = S._store()
    st.read_events(light=True)
    from canongraph import auto_schema, provenance
    from canongraph.autonomy import activity, engine, legacy_prose
    base = _held(lambda: None)
    del base
    gc.collect()
    start, _ = tracemalloc.get_traced_memory()

    def grown():
        gc.collect()
        return tracemalloc.get_traced_memory()[0] - start

    limit = 0.3 * text
    S.list_proposals("accepted", None, 200)
    S.list_proposals("rejected", None, 200)
    S.list_proposals(None, None, 200)
    assert grown() < limit, "the review list"
    provenance.origin_footprint(st, {"source_doc_id": "d1.md"})
    assert grown() < limit, "the provenance footprint"
    S.propose_drift(min_occurrences=1, limit=3)
    assert grown() < limit, "the drift proposals"
    legacy_prose.plan(S)
    assert grown() < limit, "the legacy-prose plan"
    auto_schema.plan_property_promotions(st, S._topo())
    assert grown() < limit, "the auto-schema promotions"
    feed = activity.feed(S, limit=50)
    undoable = [e for e in feed["entries"] if (e.get("undo") or {}).get("available")]
    assert undoable, "the project must have something to undo"
    activity.undo(S, undoable[0]["group_id"], "test")
    assert grown() < limit, "the undo"
    engine.apply_vetoes(S)
    assert grown() < limit, "the veto pass"
    assert getattr(st, "_events_memo", None) is None


def test_actions_answer_as_before(mem):
    """The same project read the old way (a full read, filtered) and the new way."""
    S = mem
    _docs(S, 6, 3000)
    st = S._store()
    full = st.read_events()
    from canongraph import prune
    old = [e for e in full if e["kind"] in ("demotion", "promotion")]
    assert [e["event_id"] for e in prune._events_of(st, ("demotion", "promotion"))] == \
        [e["event_id"] for e in old]
    assert st.retracted_idem_keys() == {
        k for e in full if e["kind"] in ("retraction", "activity_undone")
        for k in (e["payload"] or {}).get("retracted_idem_keys", []) or []}
    drift = S.propose_drift(min_occurrences=1, limit=3)
    assert isinstance(drift, dict)


def test_the_legacy_prose_pass_reads_nothing_once_done(mem, monkeypatch):
    S = mem
    _docs(S, 3, 1000)
    from canongraph.autonomy import legacy_prose
    first = legacy_prose.run(S)
    assert first["state"] in ("ran", "skipped", "done"), first
    if first["state"] != "ran":
        pytest.skip("the pass did not run in this environment: " + str(first))
    st = S._store()

    def boom(*a, **k):
        raise AssertionError("a converted project must not read the log")
    monkeypatch.setattr(st, "read_events", boom)
    monkeypatch.setattr(st, "read_events_of", boom)
    assert legacy_prose.run(S)["state"] == "done"


# ── redaction ───────────────────────────────────────────────────────────────────────────────

def test_a_forgotten_document_comes_back_from_no_read(mem):
    S = mem
    S.ingest_document("secret.md", f"Maya Okonkwo wrote {SECRET} in a private note.",
                      source="secret.md")
    S.ingest_document("other.md", "Kestrel Growth Partners met Maya Okonkwo.", source="other.md")
    st = S._store()
    from canongraph.autonomy import independence as I
    src = I.cached_sources(st)
    assert SECRET in src.docs["secret.md"]["text"]
    assert SECRET in json.dumps(st.read_events(), default=str)
    res = S.forget_document("secret.md") if hasattr(S, "forget_document") else None
    assert res is not None
    st = S._store()
    for read in (lambda: st.read_events(), lambda: st.read_events(light=True),
                 lambda: st.read_events_of(("document", "chunk_set_created")),
                 lambda: st.events_by_ids(range(1, 10_000))):
        assert SECRET not in json.dumps(read(), default=str)
    src = I.cached_sources(st)
    assert SECRET not in (src.docs.get("secret.md") or {}).get("text", "")
    assert SECRET not in src.context("secret.md", 0, 400)


# ── the quote check ─────────────────────────────────────────────────────────────────────────

class _TextStore:
    """The one query `_TextLoader` makes, answered from a dict (150 documents of 330 KB)."""

    def __init__(self, texts):
        self.texts = texts
        self.reads = 0

    def query(self, sql, params=()):
        if sql.startswith("SELECT text"):
            self.reads += 1
            return [{"text": self.texts[params[0]]}] if params[0] in self.texts else []
        raise RuntimeError("no SQL slicing for a document that fits the cache")


def test_the_quote_check_is_fast():
    from canongraph.autonomy import independence as I
    import random
    rnd = random.Random(5)
    texts = {f"d{i}": "".join(rnd.choice("abcdef ghij.") for _ in range(330_000))
             for i in range(150)}
    store = _TextStore(texts)
    loader = I._TextLoader(store)
    src = object.__new__(I.Sources)
    src.docs = {d: I._LazyDoc(d, loader, set(), d) for d in texts}
    picks = [(rnd.choice(sorted(texts)), rnd.randrange(0, 329_000)) for _ in range(2000)]
    for d, a in picks:                                 # the first pass reads each document once
        src.context(d, a, a + 20)
    assert store.reads <= 150
    t0 = time.perf_counter()
    for d, a in picks:
        got = src.context(d, a, a + 20)
    took = time.perf_counter() - t0
    assert took < 0.02, f"2,000 lookups took {took:.4f}s"
    assert got == texts[d][max(0, a - I.CONTEXT):a + 20 + I.CONTEXT]
    assert loader.held_bytes() <= loader._cap


def test_the_passage_is_the_same_by_substr_and_in_memory(mem):
    """A document too big to keep is sliced in SQL: `substr` counts characters, as Python's
    offsets do (non-ASCII and astral characters included); a NUL falls back to the whole text."""
    S = mem
    odd = ("héllo wörld 😀 日本語 ☃ " * 400) + "end"
    nul = "ab\x00cd 😀 " * 300
    S.ingest_document("odd.md", odd, source="odd.md")
    S.ingest_document("nul.md", nul, source="nul.md")
    from canongraph.autonomy import independence as I
    st = S._store()
    stored = {d["doc_id"]: d["text"] for d in st.current_documents()}
    loader = I._TextLoader(st, cap_bytes=1000)          # every document is "too big to keep"
    for did, text in stored.items():
        for a, b in ((0, 5), (3, 40), (500, 530), (len(text) - 10, len(text) + 50), (10, 10),
                     (len(text) + 5, len(text) + 9)):
            assert loader.slice(did, a, b) == text[a:b], (did, a, b)
        assert loader.held_bytes() == 0
    src = I.Sources(I.document_texts(st, lazy=True))
    ref = I.Sources(I.document_texts(st))
    for did in stored:
        for a in (0, 7, 900):
            assert src.context(did, a, a + 12) == ref.context(did, a, a + 12)


def test_the_cache_is_bounded_by_bytes(mem):
    S = mem
    _docs(S, 20, 8000)
    from canongraph.autonomy import independence as I
    st = S._store()
    loader = I._TextLoader(st, cap_bytes=60000)
    for d in range(20):
        loader.text(f"d{d}.md")
        assert loader.held_bytes() <= 60000
    assert 1 <= len(loader._lru) < 20


# ── cg233 review: the full read is one snapshot ────────────────────────────────────────────

def test_a_full_read_is_one_snapshot_when_another_process_rewrites_the_log(mem, monkeypatch):
    """Another process removes a document's events and an entity event (its forget, its undo)
    between the lean read and the heavy read: the full read is the log before OR after, never
    the lean rows of removed events beside heavy rows without them."""
    import sqlite3
    S = mem
    _docs(S, 3, 800)
    st = S._store()
    before = [r["event_id"] for r in _decoded_directly(st)]
    rows = _decoded_directly(st)
    gone = [r["event_id"] for r in rows if r["kind"] in ("document", "chunk_set_created")
            and (r["payload"] or {}).get("doc_id") == "d0.md"]
    gone += [r["event_id"] for r in rows if r["kind"] == "entity"][:1]
    assert len(gone) >= 2
    real, fired = st._read_events_light_memo, []

    def lean_then_another_process_deletes():
        out = real()
        if not fired:
            fired.append(1)
            c = sqlite3.connect(st.db_path)
            c.execute(f"DELETE FROM event_log WHERE event_id IN ({','.join('?' * len(gone))})",
                      gone)
            c.commit()
            c.close()
        return out
    monkeypatch.setattr(st, "_read_events_light_memo", lean_then_another_process_deletes)
    got = [r["event_id"] for r in st.read_events()]
    assert fired
    assert got in (before, [r["event_id"] for r in _decoded_directly(st)])
    assert st.read_events() == _decoded_directly(st)


def test_a_forgotten_documents_kept_text_goes_at_once(mem):
    """cg233 review: the quote check kept the text it had read (now up to 64 MB of it); after
    forget_document the store's cached `Sources` - and that `Sources`, for a sweep still holding
    it - no longer hold the forgotten text, before any later read rebuilds anything."""
    S = mem
    S.ingest_document("secret.md", f"Maya Okonkwo wrote {SECRET} in a private note.",
                      source="secret.md")
    S.ingest_document("other.md", "Kestrel Growth Partners met Maya Okonkwo.", source="other.md")
    st = S._store()
    from canongraph.autonomy import independence as I
    src = I.cached_sources(st)
    assert SECRET in src.context("secret.md", 0, 60)
    loader = src.docs["secret.md"]._loader
    assert any(SECRET in t for t in loader._lru.values())
    S.forget_document("secret.md")
    assert all(SECRET not in t for t in loader._lru.values()), "the held Sources keeps it"
    hit = getattr(st, "_autonomy_sources", None)
    assert hit is None or all(SECRET not in t for d in hit[1].docs.values()
                              for t in getattr(getattr(d, "_loader", None), "_lru", {}).values())
