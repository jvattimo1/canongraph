"""cg49 — conflict detection that fired on nothing (fictional fixtures).

Measured on a real diligence folder: the corpus stated the same figures differently in the
management deck, the IT cost deck and an advisor's analysis, yet the conflicts index held no
disagreement at all. Root causes, each tested here:
  1. every document had a DIFFERENT subject (the advisor's firm on its cover, the legal name, the
     codename) although a person had confirmed one — so no two documents' unattributed figures
     were ever about the same entity;
  2. the miner did not know the measure dictionary's measures ("IT run-rate", "IT burden",
     "technology operating expense", "one-off cost") — one figure, no key;
  3. a statement inside one document was never compared with another statement of it;
plus the precision guards the wider net needs (figure rows, footnote markers, a part and a whole,
"$6.9 million annual operating budget, and $11.2 million of …").
"""
import pytest

from canongraph.conflicts import aspects as AS, claims as C, detect as D, normalize as N, service


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    import canongraph.server as Srv
    P.create_profile("al", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("al")
    Srv._reset_backend()
    Srv.ingest([_org("Northwind Foods"), _org("Brightline Advisory")])
    yield Srv
    Srv._reset_backend()


def _org(name):
    return {"kind": "entity", "entity_type": "organization", "entity_key": name,
            "payload": {"properties": {"name": name}}}


DECK = ("Project Kestrel - Standalone IT cost assumptions, March 2026\n\n"
        "The annual IT run-rate is $6.4M for the standalone organisation.\n\n"
        "These fees are charged separately and are not included in the $6.5M run-rate.")
REVIEW = ("Project Kestrel - Technology review by Brightline Advisory, March 2026\n\n"
          "Brightline Advisory prepared this review for the buyer.\n\n"
          "We recommend a $6.9 million annual IT operating budget, and $11.2 million of "
          "one-off cost.\n\n"
          "The single base case is $6.9 million of technology operating expense.")


def _run_rate(S):
    return [c for c in service.index(S)["conflicts"] if c["aspect"] == "it_run_rate_cost"]


def _confirm(S):
    from canongraph import subject_links as SL
    SL.confirm(S, "Northwind Foods", ["Project Kestrel"], actor="joe")


def test_the_confirmed_subject_owns_figures_in_documents_titled_with_it(S):
    """DELIBERATE-BREAK (applied, failed, restored): Corpus.subject without the confirmed-subject
    rule — the review's subject was the advisor firm its title names, so no cross-document pair."""
    S.ingest_document("deck.md", DECK, source="deck.md")
    S.ingest_document("review.md", REVIEW, source="review.md")
    _confirm(S)
    corpus = C.Corpus(S)
    sid = corpus.confirmed_subject()["entity_id"]
    assert corpus.subject("deck.md") == corpus.subject("review.md") == sid
    pairs = {tuple(sorted((sd["doc_id"], sd["value"]) for sd in c["sides"])): c
             for c in _run_rate(S)}
    cross = pairs[(("deck.md", "$6.4M"), ("review.md", "$6.9 million"))]
    assert cross["verdict"] == "conflict"
    assert cross["entity_id"] == sid


def test_without_a_confirmation_the_title_rule_is_unchanged(S):
    S.ingest_document("review.md", REVIEW, source="review.md")
    corpus = C.Corpus(S)
    assert corpus.confirmed_subject() is None
    assert corpus.names.get(corpus.subject("review.md")) == "Brightline Advisory"


def test_dictionary_measures_give_prose_one_key(S):
    """"IT run-rate", "IT operating budget", "technology operating expense" and a bare "run-rate"
    in a document that names the IT run-rate are one measure; the money measure takes the amount
    attached to it, not the next one across "and".

    DELIBERATE-BREAK (applied, failed, restored): Measures without dictionary_surfaces — no
    it_run_rate_cost claim at all."""
    S.ingest_document("deck.md", DECK, source="deck.md")
    S.ingest_document("review.md", REVIEW, source="review.md")
    _confirm(S)
    got = sorted((c["doc_id"], c["value_text"]) for c in C.all_claims(S)
                 if c["aspect"] == "it_run_rate_cost")
    assert got == [("deck.md", "$6.4M"), ("deck.md", "$6.5M"), ("review.md", "$6.9 million"),
                   ("review.md", "$6.9 million")], got
    one_off = [c["value_text"] for c in C.all_claims(S)
               if c["aspect"] == "one_time_separation_cost"]
    assert one_off == ["$11.2 million"], one_off


def test_one_document_stating_one_figure_twice_is_compared(S):
    """$6.4M and $6.5M run-rate in one deck: an inconsistency (genuine). Far apart in one document
    is not paired (two different things far more often than one mistake).

    DELIBERATE-BREAK (applied, failed, restored): `pairs` skipping every same-document pair — no
    finding."""
    S.ingest_document("deck.md", DECK, source="deck.md")
    _confirm(S)
    same = [c for c in _run_rate(S) if {sd["doc_id"] for sd in c["sides"]} == {"deck.md"}]
    assert len(same) == 1 and same[0]["verdict"] == "conflict"
    assert sorted(sd["value"] for sd in same[0]["sides"]) == ["$6.4M", "$6.5M"]
    a = {"source_kind": "text", "vtype": "number", "char_start": 1, "scope": {},
         "aspect": "it_run_rate_cost",  # cg49b: a measure the dictionary names
         "value": {"value": 6.4e6, "currency": "USD", "unit": "currency"}}
    b = {**a, "char_start": 99, "value": {"value": 8.1e6, "currency": "USD", "unit": "currency"}}
    assert D.same_document_pair(a, {**a, "char_start": 50,
                                     "value": {"value": 6.5e6, "currency": "USD"}})
    assert not D.same_document_pair(a, b)                  # 27% apart
    assert not D.same_document_pair(a, {**a})              # the same sentence
    assert not D.same_document_pair(a, {**a, "char_start": 7, "scope": {"period": "FY25"}})


def test_figure_rows_and_footnote_markers_are_not_figures():
    s = "Net sales 407,923 366,047 357,562 350,719"
    assert C.figure_row(s, C._numbers(s))
    s2 = "standalone costs (33,724) (32,746) (36,335)"
    assert C.figure_row(s2, C._numbers(s2))
    s3 = "Revenue grew to $40M in 2025, and costs fell to $30M"
    assert not C.figure_row(s3, C._numbers(s3))
    assert AS.junk_number("Net Sales(2)", 10, 11) == "a footnote marker"
    assert [n[2]["text"] for n in C._numbers("Sales(1) were $5M")] == ["$5M"]


def test_a_part_and_a_whole_neither_naming_its_owner_is_different_scope():
    """306 people vs a 16-person team, both read as the document's subject: different scope."""
    def num(t):
        return {"value": N.parse_number(t), "value_text": t}
    a = {"vtype": "number", "kind": "stock", "scope": {}, "entity_basis": "document_subject",
         "aspect": "fte", **num("306")}
    b = {**a, **num("16")}
    v = D.judge(a, b)
    assert v["verdict"] == "different_scope" and "part and a whole" in v["reason"]
    named = {**b, "entity_basis": "named"}
    assert D.judge(a, named)["verdict"] == "conflict"
    close = {**b, **num("280")}
    assert D.judge(a, close)["verdict"] == "conflict"


def test_a_multiple_of_the_run_rate_is_not_the_run_rate(S):
    S.ingest_document("deck.md", DECK + "\n\nOne-off vs run-rate: 1.2x run-rate = $7.7M.",
                      source="deck.md")
    _confirm(S)
    vals = sorted(c["value_text"] for c in C.all_claims(S) if c["aspect"] == "it_run_rate_cost")
    assert vals == ["$6.4M", "$6.5M"], vals
