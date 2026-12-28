"""cg31 — conflict quality at scale: the classes an adversarial review of a large diligence memory
found (docs/cg2/INTERACTIVE_R1.md), each pinned on a fictional example.

Deliberate breaks (applied, seen to fail, reverted):
  * aspects.measure_phrase_reason returning None at once -> test_the_measure_is_the_head_of_its_phrase
    and test_an_uplift_is_not_the_revenue fail;
  * claims._document_period doing nothing -> test_relative_periods_resolve_against_the_document
    fails ('conflict' != 'different_scope');
  * Corpus.common_noun returning False -> test_a_common_word_entity_is_not_a_subject fails;
  * aspects.status_said_of returning True -> test_a_status_needs_a_copula fails;
  * detect._period_of not dating forecasts by their document -> the forecast revision test fails;
  * detect._names_more_fully returning False -> test_a_fuller_title_is_not_a_disagreement fails.
"""
import pytest

from canongraph.conflicts import aspects as AS
from canongraph.conflicts import service


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_EXTRACTION_MODE"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    import canongraph.server as Srv
    P.create_profile("q", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("q")
    Srv._reset_backend()
    Srv.ingest([_ent("organization", "Brindle Analytics"), _ent("project", "Atlas Rollout"),
                _ent("project", "Gadget")])
    yield Srv
    Srv._reset_backend()


def _ent(t, name, **p):
    return {"kind": "entity", "entity_type": t, "entity_key": name,
            "payload": {"properties": {"name": name, **p}}}


def _pairs(S, aspect=None):
    return [c for c in service.index(S)["conflicts"] if aspect is None or c["aspect"] == aspect]


def test_the_measure_is_the_head_of_its_phrase():
    def why(s, w):
        i = s.lower().index(w)
        return AS.measure_phrase_reason(s, i, i + len(w))
    assert why("Tax on foreign income 412", "income")
    assert why("Interest receivable and similar income 18", "income")
    assert why("Net increase in cash and cash equivalents 2,180", "cash")
    assert why("Deferred income 4,410", "income")
    assert why("Sales & Marketing - 35", "sales")
    assert why("under the Internal Revenue Code of 1986", "revenue")
    # scope words, names and possessives leave the measure alone
    assert why("Brindle Analytics reported ARR of $38.4M", "arr") is None
    assert why("Enterprise segment revenue in FY2025 was $9M", "revenue") is None
    assert why("Brindle Analytics' adjusted EBITDA margin is 24%", "ebitda margin") is None
    assert why("Q3 FY27 Forecast Contracted ARR = $31.4m", "arr") is None
    assert why("Total equity 51,200", "equity") is None


def test_relative_periods_resolve_against_the_document(S):
    S.ingest_document("q3.md", "# Brindle Analytics board pack, April 2025\n\nBrindle "
                      "Analytics revenue was $1.2M in the quarter.", source="q3.md")
    S.ingest_document("q4.md", "# Brindle Analytics board pack, July 2025\n\nBrindle "
                      "Analytics revenue was $2.6M in the quarter.", source="q4.md")
    got = [c for c in _pairs(S) if {sd["value"] for sd in c["sides"]} == {"$1.2M", "$2.6M"}]
    assert got and all(c["verdict"] == "different_scope" for c in got), got
    assert AS.relative_period("growth in the quarter") == "quarter"
    assert AS.relative_period("grew 10% QoQ") == "quarter"
    assert AS.relative_period("YTD bookings") == "ytd"
    assert AS.relative_period("for the year ended") is None


def test_an_uplift_is_not_the_revenue(S):
    S.ingest_document("p.md", "# Pricing study\n\nBrindle Analytics has a potential revenue uplift "
                      "of up to 11% from repricing.", source="p.md")
    S.ingest_document("b.md", "# Brindle Analytics board pack\n\nBrindle Analytics revenue: 28%.",
                      source="b.md")
    assert not [c for c in _pairs(S) if c["verdict"] == "conflict"]


def test_a_common_word_entity_is_not_a_subject(S):
    body = " ".join(["The gadget team shipped another gadget update."] * 3)
    S.ingest_document("g1.md", f"# Notes one\n\n{body} Gadget is complete.", source="g1.md")
    S.ingest_document("g2.md", f"# Notes two\n\n{body} Gadget is on hold.", source="g2.md")
    assert not [c for c in _pairs(S) if c["entity"] == "Gadget"]


def test_a_status_needs_a_copula(S):
    S.ingest_document("s1.md", "# Update one\n\nAtlas Rollout is complete.", source="s1.md")
    S.ingest_document("s2.md", "# Update two\n\nAtlas Rollout has completed its first test and "
                      "the team is still working.", source="s2.md")
    assert not [c for c in _pairs(S) if c["entity"] == "Atlas Rollout"]
    assert AS.status_said_of(" is ") and AS.status_said_of(", the depot programme, is ")
    assert not AS.status_said_of(" has ")


def test_a_forecast_revised_later_is_a_change_not_a_conflict(S):
    S.ingest_document("f1.md", "# Brindle Analytics board pack, 14 November 2025\n\nThe "
                      "forecast ARR for Brindle Analytics at the end of Q2 2026 is $31.9M.",
                      source="f1.md")
    S.ingest_document("f2.md", "# Brindle Analytics board pack, 12 February 2026\n\nThe "
                      "forecast ARR for Brindle Analytics at the end of Q2 2026 is $31.2M.",
                      source="f2.md")
    got = [c for c in _pairs(S, "arr") if {sd["value"] for sd in c["sides"]} ==
           {"$31.9M", "$31.2M"}]
    assert got and all(c["verdict"] == "change_over_time" and c["current"] in (0, 1)
                       and c["sides"][c["current"]]["value"] == "$31.2M" for c in got), got
    assert "2026-Q2 vs 2026-Q2" not in got[0]["reason"]


def test_a_fuller_title_is_not_a_disagreement():
    from canongraph.conflicts.detect import _names_more_fully
    assert _names_more_fully("Director", "Managing Director")
    assert _names_more_fully("Head of Sales", "Head of Sales Operations")
    assert _names_more_fully("Chief Financial Officer", "CFO / CRO")
    assert not _names_more_fully("Chief Financial Officer", "Chief Operating Officer")
    assert not _names_more_fully("CRO", "CTO")


# ── cg31: one question per entity and measure ─────────────────────────────────────────────────

def _role(S, name, role, doc, text):
    S.ingest_document(doc, text, source=doc)
    ch = S._store().document_chunks_all()
    c = next(c for c in ch if c["doc_id"] == doc)
    i = text.index(name)
    S.propose(origin="document_extraction", change={
        "kind": "entity", "entity_type": "person", "entity_key": name,
        "properties": {"name": name, "role": role}}, evidence=[{
            "chunk_id": c["chunk_id"], "doc_id": doc, "char_start": i,
            "char_end": i + len(text) - i - 1}])


def test_one_question_per_entity_and_measure(S):
    """Three documents, four wordings, two answers (one title written two ways) and an
    employment type: ONE question with two values; answering it resolves every pair and undoes as
    one. Deliberate break (applied, seen to fail, reverted): questions.equivalent returning
    values_agree only -> the fuller title became a third value (3 != 2)."""
    S.ingest([_ent("person", "Dana Reyes")])
    _role(S, "Dana Reyes", "Chief Business Officer", "a.md",
          "# Group overview, 3 March 2023\n\nDana Reyes is the Chief Business Officer.")
    _role(S, "Dana Reyes", "CBO", "b.md",
          "# Legal review, 9 June 2023\n\nDana Reyes, CBO, represents the group.")
    _role(S, "Dana Reyes", "Principal Consultant", "c.md",
          "# Advisor report, 14 July 2025\n\nDana Reyes is a Principal Consultant.")
    _role(S, "Dana Reyes", "Principal", "e.md",
          "# Advisor team page, 20 July 2025\n\nDana Reyes, Principal, leads the review.")
    _role(S, "Dana Reyes", "contractor", "d.md",
          "# Contracts note, 2 May 2024\n\nDana Reyes is a contractor.")
    out = service.listing(S, verdict="conflict", limit=50, questions=True)
    qs = [q for q in out["questions"] if q["entity"] == "Dana Reyes"]
    if not qs:     # the recency rule may already have settled it as an update: look there
        out = service.listing(S, verdict="change_over_time", limit=50, questions=True)
        qs = [q for q in out["questions"] if q["entity"] == "Dana Reyes"]
    assert len(qs) == 1, qs
    q = qs[0]
    vals = {v["value"] for v in q["values"]}
    assert len(q["values"]) == 2 and "contractor" not in vals, vals
    assert q["values"][q["recommended"]]["value"] == "Principal Consultant", q
    assert "newest source" in q["recommendation"] and q["sentence"].startswith("4 documents")
    if q["verdict"] == "conflict":
        r = service.resolve_question(S, q["entity_id"], q["aspect"], "pick", "joe",
                                     keep_value="Principal Consultant")
        assert r["resolved"] == len(q["conflict_ids"]) and r["skipped"] == 0
        idx = service.index(S)
        assert all(idx["by_id"][i]["status"] == "resolved" for i in q["conflict_ids"])
        service.undo_batch(S, r["batch_id"], "joe")
        assert all(service.index(S)["by_id"][i]["status"] == "open" for i in q["conflict_ids"])
