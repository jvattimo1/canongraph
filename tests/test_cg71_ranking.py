"""cg71 - search ranking: deterministic chunk headers, the v2 keyword index and its background
migration, and query-side expansion. Fictional data only."""
import datetime as dt
import sqlite3

import pytest

from canongraph import chunkctx, queryexpand


# ── chunkctx ─────────────────────────────────────────────────────────────────────────────────────

def test_header_has_title_type_date_heading():
    f = chunkctx.document_facts("2024-03-05_RE_Project_Harbor.eml", "From: a\nSubject: Project Harbor\n")
    h = chunkctx.chunk_header(f, "Intro > Terms", "body")
    assert "RE Project Harbor" in h and "5 Mar 2024" in h and "Intro > Terms" in h
    assert "email" in h                                   # kind fallback when no classifier type


def test_header_is_deterministic():
    f = chunkctx.document_facts("Quarterly KPI report.xlsx", "x")
    assert chunkctx.chunk_header(f, "Sheet1 > A1:C9", "t") == chunkctx.chunk_header(f, "Sheet1 > A1:C9", "t")


def test_table_chunk_gets_row_labels():
    chunk = ("Table 1 on sheet ARR: A1:E5 - 4 rows x 5 columns\nCode | Customer | ARR\n"
             "CU-1 | Acme | 5\nCU-2 | Birch | 7\nCU-1 | Acme | 9")
    h = chunkctx.chunk_header(chunkctx.document_facts("cube.xlsx", ""), "ARR", chunk)
    assert "rows: CU-1, CU-2" in h and h.count("CU-1") == 1     # first column, de-duplicated


def test_row_labels_off_switch(monkeypatch):
    monkeypatch.setenv("CG_CTX_ROWS", "off")
    chunk = "Table 1 on sheet S: A1:B3\nA | B\nrow1 | 1\nrow2 | 2"
    assert "rows:" not in chunkctx.chunk_header({"title": "t"}, "S", chunk)


def test_body_year_alone_is_not_a_date():
    f = chunkctx.document_facts("cube.xlsx", "FY24 780 FY25 900 2024")
    assert f["date"] == ""


def test_header_length_is_bounded():
    h = chunkctx.chunk_header({"title": "t" * 900}, "h", "")
    assert len(h) <= 420


# ── queryexpand ──────────────────────────────────────────────────────────────────────────────────

def test_fiscal_siblings():
    t = queryexpand.fiscal_terms("What was FY25 adjusted EBITDA?")
    assert "FY2025" in t and "fiscal 2025" in t and "2025" in t and "FY25" not in t


def test_bare_year_gets_fy_spellings():
    t = queryexpand.fiscal_terms("revenue in 2024")
    assert "FY24" in t and "FY2024" in t


def test_relative_year_is_anchored_to_today():
    t = queryexpand.fiscal_terms("what happened last year", today=dt.date(2026, 10, 1))
    assert "2025" in t and "FY25" in t
    t = queryexpand.fiscal_terms("this year's plan", today=dt.date(2026, 10, 1))
    assert "2026" in t


def test_quarter_forms():
    t = queryexpand.fiscal_terms("Q3 FY25 ARR")
    assert "Q3 2025" in t and "3Q25" in t


def test_month_and_year_get_each_other_s_spellings():
    t = queryexpand.fiscal_terms("What was TTM March 2026 transferring EBITDA?")
    assert "Mar26" in t and "Mar 26" in t and "Mar 2026" in t and "March 2026" not in t
    assert not any(x in t for x in ("LTM", "TTM", "trailing twelve months")), "measured: these cost rank"
    assert not any(x.startswith("FY") or x.startswith("fiscal") for x in t), "the month's year is not a fiscal year"
    for q in ("EBITDA TTM Mar26", "EBITDA TTM Mar-26", "EBITDA TTM Mar'26", "EBITDA TTM Mar. 2026", "ebitda ttm mar/2026"):
        t = queryexpand.fiscal_terms(q)
        assert "March 2026" in t, q
    t = queryexpand.fiscal_terms("EBITDA TTM Mar-26")
    assert "Mar26" in t and "Mar 26" not in t, "the index reads Mar-26 and Mar 26 as the same words"
    assert "Sep 2025" in queryexpand.fiscal_terms("headcount at Sept 2025")
    assert "May25" in queryexpand.fiscal_terms("cash at May 2025") and "May 2025" not in queryexpand.fiscal_terms("cash at May 2025")


def test_a_month_and_a_day_is_not_a_month_and_a_year():
    assert queryexpand.fiscal_terms("the board met on Mar 26") == []
    assert queryexpand.fiscal_terms("what may 20 customers do") == []
    assert queryexpand.fiscal_terms("the market grew 26% in march") == []
    assert queryexpand.fiscal_terms("decide by December") == []
    # a year elsewhere in the question is still a fiscal year
    t = queryexpand.fiscal_terms("2025 revenue against the March 2026 budget")
    assert "FY25" in t and "Mar26" in t and "FY26" not in t


def test_year_to_date_and_no_rolling_siblings():
    assert queryexpand.fiscal_terms("YTD bookings") == ["year to date"]
    assert "YTD" in queryexpand.fiscal_terms("year-to-date bookings")
    # TTM / LTM / "last twelve months" are not siblings (measured, cg99: no gain, lost rank)
    assert queryexpand.fiscal_terms("last twelve months revenue") == []
    assert queryexpand.fiscal_terms("LTM churn") == []


def test_no_period_no_terms():
    assert queryexpand.fiscal_terms("who is the CFO of Harbor") == []


def test_off_switch(monkeypatch):
    monkeypatch.setenv("CG_QUERY_EXPAND", "off")
    assert queryexpand.extra_terms("FY25 revenue") == []


def test_alias_terms_from_dictionary():
    from canongraph import linker
    d = linker.build_dictionary([("e1", "Company", "Harbor Freight Holdings"),
                                 ("e1", "Company", "HFH"), ("e2", "Company", "Birch Labs")])
    out = queryexpand.alias_terms("tell me about Harbor Freight Holdings", d)
    assert "hfh" in out and "harbor freight holdings" not in out and "birch labs" not in out


def test_alias_terms_skip_ambiguous():
    from canongraph import linker
    d = linker.build_dictionary([("e1", "Company", "Harbor"), ("e2", "Company", "Harbor"),
                                 ("e2", "Company", "Harbor Co")])
    assert queryexpand.alias_terms("Harbor", d) == []


# ── the v2 keyword index, end to end ─────────────────────────────────────────────────────────────

@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_STRICT_PROPERTIES"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_REINDEX", "off")
    import canongraph.server as srv
    from canongraph import profile as P
    P.create_profile("cg71", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("cg71")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


def _assert_v1_retired(st):
    """After the flip `chunk_fts` is the EMPTY marker table (review M8), never the v1 shape."""
    cols = {r["name"] for r in st.query("SELECT name FROM pragma_table_info('chunk_fts')")}
    assert st._V1_RETIRED_MARK in cols
    assert not st.query("SELECT 1 AS x FROM chunk_fts LIMIT 1")


def test_new_memory_is_born_at_v2(S):
    S.ingest_document(doc_id="a", text="alpha garages", source="2025-01-02_Project_Alpha.txt")
    st = S._store()
    assert st.fts_gen() == 2
    names = {r["name"] for r in st.query("SELECT name FROM sqlite_master WHERE name LIKE 'chunk_fts%'")}
    assert "chunk_fts2" in names
    _assert_v1_retired(st)
    assert st.query("SELECT ctx FROM chunk_ctx")[0]["ctx"].startswith("2025-01-02 Project Alpha") \
        or "Project Alpha" in st.query("SELECT ctx FROM chunk_ctx")[0]["ctx"]


def test_header_finds_a_chunk_whose_body_never_says_it(S):
    """The body says nothing of 'Zolum'; the file name does - the header column reaches it."""
    S.ingest_document(doc_id="a", text="The management meeting covered pricing and churn.",
                      source="2024-05-06_Project_Zolum.txt")
    S.ingest_document(doc_id="b", text="The management meeting covered pricing and churn too.",
                      source="2024-05-07_Project_Other.txt")
    rows = S._store().keyword_search("zolum", 5)
    assert [r["doc_id"] for r in rows] == ["a"]


def test_ctx_weight_zero_means_body_only(S, monkeypatch):
    S.ingest_document(doc_id="a", text="pricing and churn.", source="Project_Zolum.txt")
    monkeypatch.setenv("CG_CTX_FTS_W", "0")
    # bm25 weight 0 still MATCHes the header column; the weight only removes it from the score, so a
    # header-only hit remains findable but cannot outscore a body hit
    S.ingest_document(doc_id="b", text="zolum zolum zolum body mention", source="Other.txt")
    rows = S._store().keyword_search("zolum", 5)
    assert rows[0]["doc_id"] == "b"


def test_search_returns_stored_text_not_the_header(S):
    S.ingest_document(doc_id="a", text="The vessel sails at noon.", source="Project_Zolum.txt")
    r = S.search("zolum vessel", top_k=3)
    assert r["passages"] and r["passages"][0]["text"] == "The vessel sails at noon."


def _hash(text):
    import hashlib
    return hashlib.sha256(text.encode()).hexdigest()


def _cache_rows_for(S, text):
    c = S._embed_cache()
    with c._lock:
        return c._conn.execute("SELECT count(*) FROM embed_cache WHERE content_hash=?",
                               (_hash(text),)).fetchone()[0]


def _no_trace(S, st, term, header_term=None):
    """`term` (and the header-only `header_term`) is in no derived copy and no file of the memory."""
    import glob
    import os
    assert not st.keyword_search(term, 5)
    for tbl in ("chunk_fts2",):
        assert not st.query(f"SELECT 1 AS x FROM {tbl} WHERE {tbl} MATCH ?", (f'"{term}"',))
        assert not st.query(f"SELECT 1 AS x FROM {tbl}_content WHERE c5 LIKE ? OR c6 LIKE ?",
                            (f"%{term}%", f"%{header_term or term}%"))
    for t in filter(None, (term, header_term)):
        assert not st.query("SELECT 1 AS x FROM chunk_ctx WHERE ctx LIKE ?", (f"%{t}%",))
    data_dir = os.path.dirname(st.db_path)
    for f in glob.glob(os.path.join(data_dir, "*.sqlite*")):
        blob = open(f, "rb").read()
        for t in filter(None, (term, header_term)):
            assert t.encode() not in blob, f"{t} survives in {os.path.basename(f)}"


def test_redact_erases_from_v2_index(S):
    """Review I4: the old version of this test called a function that does not exist and checked
    nothing. Redaction must reach chunk_fts2, chunk_ctx (the header carries the FILE NAME) and the
    embed cache, and leave the term in no file of the memory."""
    secret_text = "a secretterm only here"
    S.ingest_document(doc_id="a", text=secret_text, source="Project_Hushname.txt")
    S.ingest_document(doc_id="b", text="plain other text", source="b.txt")
    st = S._store()
    assert st.keyword_search("secretterm", 5) and st.keyword_search("hushname", 5)
    assert st.query("SELECT 1 AS x FROM chunk_ctx WHERE ctx LIKE '%Hushname%'")
    assert _cache_rows_for(S, secret_text) >= 1
    S.redact("a")
    st = S._store()
    _no_trace(S, st, "secretterm", "Hushname")
    assert _cache_rows_for(S, secret_text) == 0
    assert st.keyword_search("plain", 5)                      # the other document is untouched


# ── migration: a v1 memory is upgraded in the background without blocking reads ──────────────────

def _make_v1(S):
    """Turn a freshly built memory into the pre-cg71 shape (chunk_fts only, no ctx)."""
    st = S._store()
    rows = st.query("SELECT chunk_id, doc_id, source, page, heading_path, text FROM chunk_fts2")
    with st._lock:
        st._conn.execute("DROP TABLE chunk_fts2")
        st._conn.execute("DROP TABLE chunk_ctx")
        st._conn.execute("DROP TABLE index_meta")
        st._conn.execute("DROP TABLE IF EXISTS chunk_fts")       # the retired-v1 marker
        st._conn.execute("CREATE VIRTUAL TABLE chunk_fts USING fts5(chunk_id UNINDEXED, doc_id UNINDEXED, "
                         "source UNINDEXED, page UNINDEXED, heading_path UNINDEXED, text, "
                         "tokenize='porter unicode61')")
        for r in rows:
            st._conn.execute("INSERT INTO chunk_fts VALUES (?,?,?,?,?,?)",
                             (r["chunk_id"], r["doc_id"], r["source"], r["page"], r["heading_path"], r["text"]))
        st._conn.commit()
    st._fts_gen_known = None            # as a fresh open of a v1 file would have it
    return len(rows)


def test_v1_memory_keeps_serving_then_upgrades(S):
    from canongraph import reindex
    for i in range(5):
        S.ingest_document(doc_id=f"d{i}", text=f"document {i} about ferries and tugboats",
                          source=f"2024-0{i + 1}-10_Project_Quill{i}.txt")
    n = _make_v1(S)
    st = S._store()
    assert st.fts_gen() == 1 and reindex.status(st)["state"] == "pending"
    assert st.keyword_search("tugboats", 10)                       # v1 still answers
    # an ingest DURING the migration lands in both indexes
    st.begin_fts_migration()
    S.ingest_document(doc_id="late", text="a late document about tugboats", source="Late_Note.txt")
    assert st.fts_gen() == 1
    assert st._conn.execute("SELECT count(*) FROM chunk_fts2 WHERE doc_id='late'").fetchone()[0] == 1
    assert reindex.start(S, wait=True)
    s = reindex.status(st)
    assert s["state"] == "done" and s["done"] == s["total"] == 6
    assert st.fts_gen() == 2 and st._meta_get("fts_gen") == "2"
    _assert_v1_retired(st)
    assert {r["doc_id"] for r in st.keyword_search("tugboats", 20)} == {f"d{i}" for i in range(5)} | {"late"}
    assert st.keyword_search("quill3", 5)[0]["doc_id"] == "d3"     # header reaches the file name
    assert S.search("ferries tugboats", top_k=3)["passages"]


def test_reindex_is_idempotent(S):
    from canongraph import reindex
    S.ingest_document(doc_id="a", text="alpha", source="a.txt")
    _make_v1(S)
    reindex.start(S, wait=True)
    assert reindex.status(S._store())["state"] == "done"
    assert not reindex.needed(S._store())
    assert reindex.maybe_start(S) is False


def test_reindex_off_switch(S, monkeypatch):
    from canongraph import reindex
    S.ingest_document(doc_id="a", text="alpha", source="a.txt")
    _make_v1(S)
    monkeypatch.setenv("CG_REINDEX", "off")
    assert reindex.maybe_start(S) is False and S._store().fts_gen() == 1


def test_full_rebuild_completes_a_v1_memory(S):
    S.ingest_document(doc_id="a", text="alpha ferries", source="a.txt")
    _make_v1(S)
    S._projector().rebuild_from_log()
    assert S._store().fts_gen() == 2
    assert S._store().keyword_search("ferries", 3)


# ── observation keys (CG_CTX_OBS, opt-in) ───────────────────────────────────────────────────────

def test_observation_keys_reach_the_chunk(S, monkeypatch):
    from canongraph import reindex
    from canongraph.observations import service as OS
    body = "Management reported strong results.\n\nThe quarter closed on a high note for the company."
    S.ingest_document(doc_id="d1", text=body, source="Update.txt")
    st = S._store()
    start = body.index("closed")
    OS.record_observation(st, "subj1", "Adjusted EBITDA", "FY25", "actual", 5023.0,
                          source={"doc_id": "d1", "quote": "closed", "char_start": start,
                                  "char_end": start + 6})
    assert not st.keyword_search("ebitda", 5)               # the passage never says it
    monkeypatch.setenv("CG_CTX_OBS", "on")
    assert reindex.refresh_documents(S, ["d1"]) == 1
    rows = st.keyword_search("ebitda", 5)
    assert rows and rows[0]["doc_id"] == "d1"
    assert S.search("ebitda", top_k=2)["passages"][0]["text"].startswith("Management reported")


def test_observation_keys_off_by_default(S):
    from canongraph import chunkctx
    assert chunkctx.enabled("CG_CTX_OBS", "off") is False


# ── what the cross-encoder reads, and the rank blend ─────────────────────────────────────────────

def test_reranker_view_drops_type_only():
    h = "2025-03-17 Project Alpha | Pipeline / CRM export | 17 Mar 2025 | Sheet1 > A1:E9 | rows: a, b"
    assert chunkctx.reranker_view(h, "notype") == \
        "2025-03-17 Project Alpha | 17 Mar 2025 | Sheet1 > A1:E9 | rows: a, b"
    assert chunkctx.reranker_view(h, "title") == "2025-03-17 Project Alpha"
    assert chunkctx.reranker_view(h, "norows").endswith("Sheet1 > A1:E9")
    assert chunkctx.reranker_view(h, "on") == h
    assert chunkctx.reranker_view("", "notype") == ""


def test_rerank_blend_keeps_first_stage_rank_in_play(monkeypatch):
    import canongraph.server as srv

    class CE:                                   # scores the LAST candidate highest
        def predict(self, pairs):
            return [float(i) for i, _ in enumerate(pairs)]
    monkeypatch.setattr(srv, "_cross_encoder", lambda: CE())
    monkeypatch.setattr(srv, "_store", lambda: object())
    fused = [{"chunk_id": f"c{i}", "text": f"t{i}", "score": 1.0 - i / 10} for i in range(4)]
    monkeypatch.delenv("CG_RERANK_BLEND", raising=False)
    out, ok = srv._rerank("q", fused)
    assert ok and [p["chunk_id"] for p in out] == ["c3", "c2", "c1", "c0"]
    monkeypatch.setenv("CG_RERANK_BLEND", "100")          # first stage dominates
    out, _ = srv._rerank("q", fused)
    assert [p["chunk_id"] for p in out] == ["c0", "c1", "c2", "c3"]
    assert all("rerank_score" in p for p in out)
    scores = [p["score"] for p in out]
    assert scores == sorted(scores, reverse=True)         # score stays monotonic with position


# ── cg71 fix round: concurrency and privacy during the migration (review I1-I4, M2, M3, M8) ──────

def _v1_memory(S, n=4, extra=()):
    for i in range(n):
        S.ingest_document(doc_id=f"d{i}", text=f"document {i} about ferries and tugboats",
                          source=f"2024-0{i + 1}-10_Project_Quill{i}.txt")
    for doc_id, text, src in extra:
        S.ingest_document(doc_id=doc_id, text=text, source=src)
    _make_v1(S)
    return S._store()


def _hook_embed(monkeypatch, action):
    """Run `action` once, from INSIDE the first embedder call made after this (i.e. while a batch is
    being prepared outside the write lock), then embed normally."""
    import canongraph.project as P
    real = P._embed_documents
    fired = []

    def hooked(embedder, texts):
        if not fired:
            fired.append(1)
            action()
        return real(embedder, texts)
    monkeypatch.setattr(P, "_embed_documents", hooked)
    return fired


def _clear_cache(S):
    c = S._embed_cache()
    with c._lock:
        c._conn.execute("DELETE FROM embed_cache")
        c._conn.commit()


def test_default_reindex_embeds_nothing_and_writes_no_cache(S, monkeypatch):
    """I1 (default settings): the v1 -> v2 upgrade only rewrites keyword rows and headers, so it has
    no embedder call and no embed-cache write that could race a redact."""
    from canongraph import reindex
    import canongraph.project as P
    st = _v1_memory(S)
    _clear_cache(S)

    def boom(*a, **k):
        raise AssertionError("the default re-index must not embed")
    monkeypatch.setattr(P, "_embed_documents", boom)
    assert reindex.start(S, wait=True)
    assert reindex.status(st)["state"] == "done" and st.fts_gen() == 2
    c = S._embed_cache()
    assert c._conn.execute("SELECT count(*) FROM embed_cache").fetchone()[0] == 0


def test_redact_during_reindex_leaves_no_vector_in_the_cache(S, monkeypatch):
    """I1 (CG_CTX_EMBED=on, cold cache): a redact that lands while a batch is being embedded outside
    the lock must not be followed by a write-back of the redacted chunk's vector."""
    from canongraph import reindex
    secret = "the hushword ledger is here"
    st = _v1_memory(S, extra=[("a", secret, "Project_Hushname.txt")])
    monkeypatch.setenv("CG_CTX_EMBED", "on")
    _clear_cache(S)
    fired = _hook_embed(monkeypatch, lambda: S.redact("a"))
    assert reindex.start(S, wait=True)
    assert fired and reindex.status(st)["state"] == "done"
    st = S._store()
    assert _cache_rows_for(S, secret) == 0
    _no_trace(S, st, "hushword", "Hushname")
    assert st.keyword_search("tugboats", 10)


def _link_rows(st, doc_id):
    return sorted((r["chunk_id"], r["entity_id"]) for r in st.query(
        "SELECT chunk_id, entity_id FROM mention WHERE source='link' AND doc_id=?", (doc_id,)))


@pytest.mark.parametrize("change", ["merge", "retract"])
def test_merge_or_retract_during_reindex_keeps_link_mentions_current(S, monkeypatch, change):
    """I2: a merge or retract that lands while a batch is prepared must be what the document's link
    mentions say afterwards - the same rows a full replay produces (replay == incremental)."""
    from canongraph import reindex
    S.ingest([{"kind": "entity", "entity_type": "company", "payload": {"properties": {"name": "Acme"}}},
              {"kind": "entity", "entity_type": "company",
               "payload": {"properties": {"name": "Acme Corp"}}}])
    S.ingest_document("dl", "Acme Corp signed the ferry contract.", source="memo.txt",
                      links=[{"entity_type": "company", "entity_key": "Acme Corp"}])
    st = _v1_memory(S, n=2)
    before = _link_rows(st, "dl")
    assert before

    def act():
        if change == "merge":
            S.merge("company", "Acme", "Acme Corp")
        else:
            S.retract(target="entity", entity_type="company", key="Acme Corp")
    monkeypatch.setenv("CG_CTX_EMBED", "on")       # the only setting under which the graph is touched
    _clear_cache(S)
    # the change lands AFTER the batch was prepared (links and all) and BEFORE it takes the lock
    import canongraph.project as PJ
    name = "prepare_for_reindex" if hasattr(PJ.Projector, "prepare_for_reindex") else "_prepare_documents"
    real = getattr(PJ.Projector, name)
    fired = []

    def prep(self, *a, **kw):
        out = real(self, *a, **kw)
        if not fired:
            fired.append(1)
            act()
        return out
    monkeypatch.setattr(PJ.Projector, name, prep)
    assert reindex.start(S, wait=True)
    assert fired and reindex.status(st)["state"] == "done"
    after = _link_rows(st, "dl")
    S._projector().rebuild_from_log()
    assert after == _link_rows(st, "dl")            # what a replay says
    if change == "merge":
        assert after != before                      # the loser's id is gone from the mentions


def test_default_reindex_never_touches_the_graph(S, monkeypatch):
    """I2 (default settings): no project_incremental, so no link mention can be rewritten from stale
    resolution."""
    from canongraph import reindex
    st = _v1_memory(S)
    g = S._graph()

    def boom(*a, **k):
        raise AssertionError("the default re-index must not re-project the graph")
    monkeypatch.setattr(g, "project_incremental", boom)
    assert reindex.start(S, wait=True)
    assert reindex.status(st)["state"] == "done"


@pytest.mark.parametrize("gen", [1, 2])
def test_keyword_reads_never_wait_for_the_write_lock(S, gen, monkeypatch):
    """I3: the read path (fts_gen, chunk_ctx_map, keyword_search, fts_phrase_rows) must not queue
    behind a re-index batch / ingest holding the store-wide write lock - with per-thread read
    connections on, as in the desktop engine (CG_EXTRACTION_MODE=process)."""
    import threading
    monkeypatch.setenv("CG_STORE_READERS", "1")
    st = _v1_memory(S) if gen == 1 else (S.ingest_document(doc_id="x", text="ferries and tugboats",
                                                           source="x.txt") and S._store())
    if gen == 1:
        st.begin_fts_migration()
    assert st.fts_gen() == gen
    held, release = threading.Event(), threading.Event()

    def writer():
        with st.write_lock():
            held.set()
            release.wait(10)
    w = threading.Thread(target=writer, daemon=True)
    w.start()
    assert held.wait(5)
    out = {}

    def reader():
        out["gen"] = st.fts_gen()
        out["kw"] = st.keyword_search("tugboats", 5)
        out["ctx"] = st.chunk_ctx_map([r["chunk_id"] for r in out["kw"]])
        out["phrase"] = st.fts_phrase_rows('"tugboats"', 5)
    r = threading.Thread(target=reader, daemon=True)
    r.start()
    r.join(5)
    blocked = r.is_alive()
    release.set()
    w.join(5)
    r.join(5)
    assert not blocked, "a keyword read waited for the write lock"
    assert out["gen"] == gen and out["kw"] and out["phrase"]


@pytest.mark.parametrize("dropped", [False, True])
def test_search_at_the_moment_of_the_flip(S, monkeypatch, dropped):
    """M2: the flip commits between reading gen 1 and the MATCH. The read is answered from v2 - not
    an error, not an empty keyword arm. `dropped` = chunk_fts gone entirely (another process)."""
    from canongraph import reindex
    st = _v1_memory(S)
    st.begin_fts_migration()
    reindex._upgrade_batch(st, S._graph(), S._projector(), [f"d{i}" for i in range(4)])
    assert st.fts_gen() == 1
    real = st.query
    flipped = []

    def query(sql, params=()):
        if "FROM chunk_fts " in sql and "MATCH" in sql and not flipped:
            flipped.append(1)
            with st.write_lock():
                st.finish_fts_migration()
                if dropped:
                    st._conn.execute("DROP TABLE chunk_fts")
        return real(sql, params)
    monkeypatch.setattr(st, "query", query)
    rows = st.keyword_search("tugboats", 10)
    assert flipped and {r["doc_id"] for r in rows} == {f"d{i}" for i in range(4)}
    flipped.clear()
    st._fts_gen_known = None
    with st._lock:
        st._conn.execute("INSERT OR REPLACE INTO index_meta(key, value) VALUES ('fts_gen', '1')")
        st._conn.execute("DROP TABLE IF EXISTS chunk_fts")
        st._conn.execute("CREATE VIRTUAL TABLE chunk_fts USING fts5(chunk_id UNINDEXED, doc_id UNINDEXED, "
                         "source UNINDEXED, page UNINDEXED, heading_path UNINDEXED, text, "
                         "tokenize='porter unicode61')")
        st._conn.execute("INSERT INTO chunk_fts SELECT chunk_id, doc_id, source, page, heading_path, text "
                         "FROM chunk_fts2")
    assert st.fts_gen() == 1
    assert {r["doc_id"] for r in st.fts_phrase_rows('"tugboats"', 10)} == {f"d{i}" for i in range(4)}
    assert flipped


def test_memory_switch_mid_migration_still_upgrades_the_new_memory(S, monkeypatch):
    """M3: re-index state is per memory. Memory A's run being in flight must not stop memory B (opened
    after a switch) from upgrading, nor make B report A's progress."""
    import threading
    from canongraph import profile as P, reindex
    import canongraph.project as PJ
    _v1_memory(S, n=3)
    P.create_profile("cg71b", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("cg71b")
    S._reset_backend()
    _v1_memory(S, n=2)
    b_key = reindex._key(S._store())
    P.set_active_profile("cg71")
    S._reset_backend()

    gate, entered = threading.Event(), threading.Event()
    real = PJ.Projector.prepare_for_reindex
    calls = []

    def slow(self, doc_ids, **kw):
        calls.append(1)
        if len(calls) == 1:              # memory A's first batch parks here
            entered.set()
            gate.wait(20)
        return real(self, doc_ids, **kw)
    monkeypatch.setattr(PJ.Projector, "prepare_for_reindex", slow)
    monkeypatch.setenv("CG_REINDEX", "on")
    a = S._store()                       # opening A starts its re-index (it parks)
    a_key = reindex._key(a)
    assert entered.wait(20)
    assert reindex.status(a)["state"] == "running"
    P.set_active_profile("cg71b")
    S._reset_backend()
    b = S._store()                       # opening B must start B's own run
    assert reindex._key(b) == b_key != a_key
    tb = reindex._THREADS.get(b_key)
    assert tb is not None
    tb.join(30)
    sb = reindex.status(b)
    assert sb["state"] == "done" and sb["total"] == 2 and b.fts_gen() == 2
    gate.set()
    ta = reindex._THREADS.get(a_key)
    ta.join(30)


def test_reindex_refuses_a_store_projector_pair_from_two_memories(S, monkeypatch):
    """M3: a switch between the store and projector lookups must not flip memory A to an index built
    by memory B's projector (every document would fail `_fresh` -> an EMPTY v2 index)."""
    from canongraph import reindex
    st = _v1_memory(S, n=2)

    class Other:
        store = object()
    monkeypatch.setattr(S, "_projector", lambda: Other())
    reindex.start(S, wait=True)
    assert reindex.status(st)["state"] == "failed"
    assert st.fts_gen() == 1 and st.keyword_search("tugboats", 10)


def test_document_changed_during_batch_is_skipped_then_current(S, monkeypatch):
    """I4: a document re-ingested while its batch was prepared is skipped by `_fresh`; the index
    ends with its NEW text only."""
    from canongraph import reindex
    import canongraph.project as PJ
    st = _v1_memory(S, n=2)
    real = PJ.Projector.prepare_for_reindex
    once = []

    def prep(self, doc_ids, **kw):
        out = real(self, doc_ids, **kw)
        if not once:
            once.append(1)
            S.ingest_document(doc_id="d0", text="rewritten about hovercraft", source="2024-01-10_Project_Quill0.txt")
        return out
    monkeypatch.setattr(PJ.Projector, "prepare_for_reindex", prep)
    assert reindex.start(S, wait=True)
    assert st.fts_gen() == 2
    assert [r["doc_id"] for r in st.keyword_search("hovercraft", 5)] == ["d0"]
    assert {r["doc_id"] for r in st.keyword_search("tugboats", 5)} == {"d1"}


def test_failed_run_keeps_v1_serving_and_a_restart_completes(S, monkeypatch):
    """I4 / M5: a run that dies mid-way leaves v1 serving; the next run starts over on emptied v2
    tables and completes."""
    from canongraph import reindex
    st = _v1_memory(S, n=12)
    real = reindex._upgrade_batch
    n = []

    def dying(*a, **k):
        n.append(1)
        if len(n) == 2:
            raise RuntimeError("killed")
        return real(*a, **k)
    monkeypatch.setattr(reindex, "_upgrade_batch", dying)
    reindex.start(S, wait=True)
    assert reindex.status(st)["state"] == "failed" and st.fts_gen() == 1
    assert len(st.keyword_search("tugboats", 20)) == 12
    monkeypatch.setattr(reindex, "_upgrade_batch", real)
    assert reindex.maybe_start.__call__ and reindex.start(S, wait=True)
    assert reindex.status(st)["state"] == "done" and st.fts_gen() == 2
    assert len(st.keyword_search("tugboats", 20)) == 12


def test_an_older_app_degrades_safely_and_this_app_recovers(S):
    """M8: after the flip an older app finds an unknown `chunk_fts` shape, so at open it drops it,
    resets the watermark and rebuilds (its keyword search is whole, not silently empty); its
    read-only query of the marker returns nothing without an error. When this app reopens a memory an
    older app has written - possibly REDACTING a document - the stale v2 tables are dropped and the
    memory re-migrates from v1."""
    from canongraph import reindex
    S.ingest_document(doc_id="keep", text="kept ferries", source="k.txt")
    S.ingest_document(doc_id="gone", text="the zorblat secret", source="g.txt")
    st = S._store()
    assert st.fts_gen() == 2
    cols = tuple(r["name"] for r in st.query("SELECT name FROM pragma_table_info('chunk_fts')"))
    assert cols and cols != st._FTS_COLUMNS                   # what triggers the older app's rebuild
    # the older app's read-only keyword read of a memory it did not open for writing
    assert st.query("SELECT chunk_id, doc_id, source, NULL AS page, NULL AS heading_path, text "
                    "FROM chunk_fts WHERE chunk_fts MATCH ? ORDER BY rank LIMIT 5", ('"ferries"',)) == []
    # simulate what the older app leaves: v1 rebuilt from the log WITHOUT the document it redacted
    with st._lock:
        st._conn.execute("DROP TABLE chunk_fts")
        st._conn.execute("CREATE VIRTUAL TABLE chunk_fts USING fts5(chunk_id UNINDEXED, doc_id UNINDEXED, "
                         "source UNINDEXED, page UNINDEXED, heading_path UNINDEXED, text, "
                         "tokenize='porter unicode61')")
        st._conn.execute("INSERT INTO chunk_fts SELECT chunk_id, doc_id, source, page, heading_path, text "
                         "FROM chunk_fts2 WHERE doc_id='keep'")
        st._conn.execute("DELETE FROM document WHERE doc_id='gone'")
        st._conn.commit()
    S._reset_backend()
    st = S._store()                                     # this app reopens it
    assert st.fts_gen() == 1
    assert not st.query("SELECT 1 AS x FROM sqlite_master WHERE name IN ('chunk_fts2', 'chunk_ctx')")
    assert st.keyword_search("ferries", 5) and not st.keyword_search("zorblat", 5)
    assert reindex.start(S, wait=True)
    assert st.fts_gen() == 2 and st.keyword_search("ferries", 5)
    assert not st.keyword_search("zorblat", 5)


def test_relative_year_needs_an_explicit_anchor():
    """M10: never the wall clock."""
    assert queryexpand.fiscal_terms("revenue last year") == []
    assert queryexpand.fiscal_terms("this year's plan") == []


def test_query_expansion_is_on_by_default_and_can_be_turned_off(monkeypatch):
    """On since cg99 (measured, see queryexpand's docstring); CG_QUERY_EXPAND=off is the switch."""
    monkeypatch.delenv("CG_QUERY_EXPAND", raising=False)
    assert "FY2025" in queryexpand.extra_terms("FY25 revenue")
    monkeypatch.setenv("CG_QUERY_EXPAND", "off")
    assert queryexpand.extra_terms("FY25 revenue") == []


def test_rank_demotion_keeps_score_monotonic():
    """M1: after a rank-based demotion re-orders reranked passages, `score` is rewritten by slot (the
    passage's own logit kept as rerank_score) so sorting by score never undoes the demotion."""
    import canongraph.server as srv
    ps = [{"chunk_id": "live1", "score": 2.0}, {"chunk_id": "cold", "score": 6.0},
          {"chunk_id": "live2", "score": 1.0}]
    out = srv._rescore_by_slot(ps, True)
    assert [p["chunk_id"] for p in out] == ["live1", "cold", "live2"]
    assert [p["score"] for p in out] == [6.0, 2.0, 1.0]
    assert [p["rerank_score"] for p in out] == [2.0, 6.0, 1.0]
