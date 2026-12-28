"""cg119 - captured session transcripts rank below source documents (canongraph/sessionrank.py).
Invented fixture: 20 source documents, 2 long session transcripts that paraphrase them. Each
guard records the mutation applied, seen to fail, and reverted (DELIBERATE-BREAK)."""
import pytest

import canongraph.server as S
from canongraph import sessionrank

ORGS = ["Alderwick", "Brightmoor", "Caldera", "Dunmere", "Eastholm", "Fenwick", "Garrowby",
        "Halstead", "Ivybridge", "Jarrow", "Kestrelby", "Larkfield", "Marlowe", "Nethercott",
        "Oakhurst", "Pendlebury", "Quillfen", "Ravenscar", "Sedgemoor", "Thornbury"]
FIGS = [37, 52, 64, 71, 83, 96, 108, 119, 124, 137, 142, 158, 163, 175, 181, 196, 204, 219,
        227, 238]
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"] * 2


def _source(i):
    filler = ("Delivery terms are net thirty days. Invoices are issued monthly in arrears and "
              "disputed items are escalated to the regional desk within five working days. "
              "Quality inspections follow the standard sampling plan and any shortfall is "
              "credited on the next invoice. Insurance cover and force majeure follow the "
              "framework terms. ")
    return (f"Supply agreement with {ORGS[i]}\n\n{filler * 2}\n\nThe {ORGS[i]} supply "
            f"agreement is valued at {FIGS[i]} thousand per year and renews every {MONTHS[i]}.\n\n"
            f"{filler}")


def _session_text(lo, hi):
    lines = ["Session notes", "", "## User", "Walk me through the agreements again.", ""]
    for i in range(lo, hi):
        lines += ["## Assistant",
                  f"So, restating what the documents say: the {ORGS[i]} supply agreement is worth "
                  f"about {FIGS[i]} thousand a year, it comes up for renewal each {MONTHS[i]}, and "
                  f"the agreement with {ORGS[i]} is owned by the regional desk. In short, the "
                  f"value of the {ORGS[i]} agreement is {FIGS[i]} thousand and its renewal month "
                  f"is {MONTHS[i]}.", ""]
    return "\n".join(lines)


SESSION_ONLY = [("Which codename did we choose for the warehouse relocation?", "Tidewater",
                 "We decided in this chat to give the warehouse relocation the codename Tidewater."),
                ("Who agreed to lead the pricing review we discussed?", "Ingrid Solheim",
                 "In this chat we agreed Ingrid Solheim will lead the pricing review."),
                ("What was the fallback port we picked for the shipment delay?", "Harwick Quay",
                 "We picked Harwick Quay as the fallback port for the shipment delay."),
                ("What did we name the internal dashboard project?", "Lanternfish",
                 "We named the internal dashboard project Lanternfish during this chat."),
                ("Which supplier did we shortlist as the backup?", "Orrinsby Metals",
                 "We shortlisted Orrinsby Metals as the backup supplier in this chat.")]


@pytest.fixture()
def corpus(monkeypatch, tmp_path):
    from canongraph import profile as P
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
                "CG_SESSION_RANK"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    P.create_profile("work", topology_src="canongraph/default_topology.yaml")
    P.set_active_profile("work")
    S._reset_backend()
    for i in range(20):
        S.ingest_document(f"agreements/{ORGS[i].lower()}.md", _source(i),
                          source=f"{ORGS[i].lower()}.md")
    extra = "\n\n".join(f"## Assistant\n{t[2]}\n" for t in SESSION_ONLY)
    S.ingest_document("session-aaa", _session_text(0, 10) + "\n" + extra, source="session:aaa")
    S.ingest_document("session-bbb", _session_text(10, 20), source="session:bbb")
    yield
    log, graph = S._backend()
    log.close(); graph.close()
    S._reset_backend()


def _questions():
    return [(f"In short, what is the value of the {ORGS[i]} agreement and its renewal month?", f"agreements/{ORGS[i].lower()}.md")
            for i in range(20)]


def _top_is_source(top_k=8):
    n = 0
    for q, want in _questions():
        p = S.search(q, top_k=top_k)["passages"]
        n += bool(p) and not sessionrank.is_session(p[0].get("doc_id"), p[0].get("source"))
    return n


def _session_only_found(top_k=8):
    return [any(ans in pp["text"] for pp in S.search(q, top_k=top_k)["passages"])
            for q, ans, _ in SESSION_ONLY]


def _ranks_of_answers(top_k=8):
    out = []
    for q, ans, _ in SESSION_ONLY:
        p = S.search(q, top_k=top_k)["passages"]
        out.append(next((i for i, x in enumerate(p) if ans in x["text"]), -1))
    return out


def test_sources_come_first_and_session_only_answers_are_still_in_the_first_reply(corpus,
                                                                                  monkeypatch):
    """MEASURED on this fixture (top 8, rerank off, model2vec): questions whose top result is a
    source document 0 of 20 -> 20 of 20; the 5 answered only in a session transcript are found in
    the first reply before and after (rank 5 -> 7 of 8, the last place the reply has).

    DELIBERATE-BREAK (applied, failed, restored): `weights` returning {} - the 20 stayed 0.
    DELIBERATE-BREAK (applied, failed, restored): no `keep_within` guard - the five dropped out
    of the first reply at weight 0.1."""
    monkeypatch.setenv("CG_SESSION_RANK", "off")
    before = _top_is_source()
    found_before = _ranks_of_answers()
    monkeypatch.setenv("CG_SESSION_RANK", "on")
    after = _top_is_source()
    found_after = _ranks_of_answers()
    assert (before, after) == (0, 20)
    assert all(0 <= r < 8 for r in found_before) and all(0 <= r < 8 for r in found_after)
    assert max(found_after) <= 7


def test_the_switch_off_restores_the_old_order(corpus, monkeypatch):
    monkeypatch.setenv("CG_SESSION_RANK", "off")
    assert _top_is_source() == 0


def test_notes_and_calls_are_not_session_transcripts():
    assert sessionrank.is_session("session-abc", "session:abc")
    assert sessionrank.is_session("x", "session:abc")                 # a capture with its own id
    assert not sessionrank.is_session("notes/pricing-20260101-000000", "session notes")
    assert not sessionrank.is_session("notes/x", "session:abc")       # `remember` wins
    assert not sessionrank.is_session("calls/2026-01-05-acme.md", "acme call.m4a")

    class Store:                                                      # a call named like a session
        def query(self, sql, params=()):
            return [{"doc_id": "session-call", "source": "session:call", "is_call": 1},
                    {"doc_id": "session-real", "source": "session:real", "is_call": 0}]
    assert sessionrank.session_docs(Store(), ["session-call", "session-real"]) == {"session-real"}


def test_a_remember_note_is_not_demoted_in_search(corpus):
    S.ingest_document("notes/agreements-20260101-000000",
                      "Agreements note\n\nIn short, the value of the Alderwick agreement and its "
                      "renewal month: 37 thousand, January.", source="session notes")
    p = S.search("In short, what is the value of the Alderwick agreement and its renewal month?",
                 top_k=8)["passages"]
    assert p[0]["doc_id"].startswith(("notes/", "agreements/")), [x["doc_id"] for x in p[:3]]


def test_cross_project_lines_rank_sources_first(corpus):
    from canongraph import profile as P
    P.create_profile("other", topology_src="canongraph/default_topology.yaml")
    P.set_active_profile("other")
    S._reset_backend()
    S.ingest_document("session-zzz", _session_text(0, 3), source="session:zzz")
    S.ingest_document("agreements/alderwick.md", _source(0), source="alderwick.md")
    q = "value of the Alderwick agreement renewal month"
    P.set_active_profile("work")
    S._reset_backend()
    out = S._search_keyword_cross(q, 5, ["other"])["passages"]
    assert not out[0]["source"].startswith("session:") and any(
        p["source"].startswith("session:") for p in out)              # first, and not hidden
    import os
    os.environ["CG_SESSION_RANK"] = "off"
    try:
        out = S._search_keyword_cross(q, 5, ["other"])["passages"]
        assert out[0]["source"].startswith("session:")
    finally:
        del os.environ["CG_SESSION_RANK"]


def test_reorder_never_hides_and_is_a_no_op_without_sessions():
    srcs = [{"source": f"s{i}.md", "doc_id": f"s{i}", "score": 1 - i / 10} for i in range(6)]
    sess = {"source": "session:a", "doc_id": "session-a", "score": 2.0}
    assert sessionrank.reorder_passages(srcs) is srcs
    out = sessionrank.reorder_passages([sess] + srcs, keep_within=3)
    assert [p["doc_id"] for p in out][:3] == ["s0", "s1", "session-a"]
    out = sessionrank.reorder_passages([sess] + srcs, keep_within=3, rescore=True)
    assert [p["score"] for p in out] == sorted((p["score"] for p in out), reverse=True)
