"""Real token-savings on the MCP path (Tier 1): the `search` tool response carries a per-call
`token_savings` block, and `memory_status` carries a cumulative `token_savings_session` counter,
incremented ONLY on real agent recalls (search calls that returned passages) — never the viewer,
which costs no LLM tokens. The baseline is the honest UPPER BOUND (loading the whole memory)."""
import pytest

import canongraph.cli as C
import canongraph.server as S


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    for var in ("CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY", "CG_DATA_DIR"):
        monkeypatch.delenv(var, raising=False)
    S._reset_backend()
    S._reset_token_savings_session()          # process-lifetime counter — isolate each test
    yield tmp_path
    S._reset_backend()
    S._reset_token_savings_session()


def _seed(text="The Aurora project is led by Dana Reyes on the perception team. " * 30):
    C.main(["init", "--name", "default"])
    S._reset_backend()
    S.ingest_document(doc_id="d1", text=text, source="s")


def test_search_returns_token_savings_from_the_returned_passage_text(home):
    _seed()
    r = S.search("Aurora project perception", top_k=5)
    ts = r["token_savings"]
    assert ts["retrieved_tokens"] > 0
    assert ts["full_memory_tokens"] > 0
    # saved = full - retrieved (honest), and the ratio is consistent with those two numbers.
    assert ts["saved_tokens"] == max(0, ts["full_memory_tokens"] - ts["retrieved_tokens"])
    assert round(ts["full_memory_tokens"] / ts["retrieved_tokens"], 2) == ts["ratio"]
    assert "full memory" in ts["baseline"]


def test_zero_passage_search_saves_nothing_and_has_no_infinite_ratio(home):
    # A memory with NO document chunks — vector kNN returns the k-nearest for ANY query when docs
    # exist, so a genuine zero-passage recall needs an empty/doc-less memory, not a gibberish query.
    C.main(["init", "--name", "empty"])            # init activates it; it has no documents
    S._reset_backend()
    ts = S.search("anything at all", top_k=5)["token_savings"]
    assert ts["retrieved_tokens"] == 0
    assert ts["saved_tokens"] == 0
    assert "ratio" not in ts                        # never a divide-by-zero / ∞


def test_session_counter_accumulates_on_real_recalls(home):
    _seed()
    assert S.memory_status()["token_savings_session"] == {
        "saved_tokens": 0, "recalls": 0, "baseline": S._TOKEN_SAVINGS_BASELINE}
    s1 = S.search("Aurora perception", top_k=5)["token_savings"]
    s2 = S.search("Dana Reyes", top_k=5)["token_savings"]
    sess = S.memory_status()["token_savings_session"]
    assert sess["recalls"] == 2
    assert sess["saved_tokens"] == s1["saved_tokens"] + s2["saved_tokens"]


def test_zero_passage_search_does_not_bump_recalls(home):
    _seed()
    S.search("Aurora perception", top_k=5)          # a real recall -> recalls=1
    C.main(["init", "--name", "empty2"])            # switch active to a doc-less memory
    S._reset_backend()
    S.search("anything at all", top_k=5)            # nothing recalled -> must NOT count
    assert S.memory_status()["token_savings_session"]["recalls"] == 1


def test_viewer_search_path_does_not_touch_the_mcp_counter(home):
    """The viewer's own search (viewer.search_memory) is a separate, un-instrumented path — a human
    browsing the viewer costs no LLM tokens, so it must not move the agent-recall counter."""
    _seed()
    from canongraph import viewer
    log = S._store()
    before = S.memory_status()["token_savings_session"]["recalls"]
    viewer.search_memory(log, "Aurora perception")   # viewer path, not the MCP search tool
    assert S.memory_status()["token_savings_session"]["recalls"] == before   # unchanged


def test_cross_profile_search_savings_against_that_profiles_corpus(home):
    """search(profile=X) computes its token_savings against X's OWN corpus, not the active
    profile's — the cross-profile keyword-only path stays honest about whose memory it's
    quoting a baseline for."""
    _seed()                                          # active = "default": one small doc
    C.main(["init", "--name", "other"])               # init activates "other"
    S._reset_backend()
    other_text = "Nebula project onboarding spans dozens of pages of migration notes. " * 40
    S.ingest_document(doc_id="d2", text=other_text, source="s2")
    S._reset_backend()
    C.main(["profile", "use", "default"])             # back to "default" as the active memory
    S._reset_backend()

    out = S.search("Nebula project migration", profile="other", top_k=5)
    assert out["cross_profile"] is True
    assert out["passages"], "expected a cross-profile keyword hit in 'other'"

    ts = out["token_savings"]
    from canongraph.profile import resolve_read_profile
    from canongraph.viewer import _open_log_store, _est_tokens
    resolved_other = resolve_read_profile("other")
    log = _open_log_store(resolved_other)
    try:
        expected_full = sum(_est_tokens(d.get("text")) for d in log.current_documents())
    finally:
        log.close()
    assert ts["full_memory_tokens"] == expected_full
    assert ts["saved_tokens"] == max(0, expected_full - ts["retrieved_tokens"])
    # Sanity: "other"'s corpus is much larger than "default"'s tiny seed doc, so this also
    # guards against silently computing savings against the ACTIVE profile instead.
    assert expected_full > _est_tokens("The Aurora project is led by Dana Reyes.")
