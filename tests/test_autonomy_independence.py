"""Deliverable 2 — corroboration counts INDEPENDENT sources: versions of one document, byte copies
under another name, near-duplicate documents and pasted passages all collapse to one source; a
genuine restatement in another document counts twice; extractor agreement never counts."""
import pytest

from canongraph.autonomy import independence as I
from canongraph.autonomy.features import Context
from tests.autonomy_fixtures import find, mem  # noqa: F401

OVERVIEW = (
    "# Harbor Analytics — Management Overview\n\nPrepared for Kestrel Growth Partners, September "
    "2026.\n\n## Leadership\n\nMaya Okonkwo is the Chief Executive Officer of Harbor Analytics. "
    "Daniel Ferreira is the Chief Financial Officer and joined from Cortland Freight in 2022. "
    "Priya Venkataraman is the Chief Technology Officer and leads a platform team of 61 "
    "engineers.\n\n## Products\n\nHarbor Route is the flagship route optimisation product and "
    "accounts for roughly 70% of recurring revenue. Harbor Fleet provides vehicle telematics and "
    "driver safety scoring.\n")
CLAIM = "Daniel Ferreira is the Chief Financial Officer"


def _span(docs, doc, needle=CLAIM):
    t = docs[doc]["text"]
    i = t.index(needle)
    return {"doc_id": doc, "char_start": i, "char_end": i + len(needle)}


def _docs(**texts):
    return {k: {"text": v, "shas": {f"sha-{hash(v)}"}} for k, v in texts.items()}


def test_copies_versions_and_pastes_are_one_source_a_restatement_is_two():
    """The four synthetic cases scripts/autonomy_eval.py reports, as a regression test.

    DELIBERATE-BREAK (applied, failed, restored): skipping the passage-copy union in
    `Sources.independent_count` — the lightly edited v2 counted as a second independent source
    (on a document this short, two edits drop the whole-document Jaccard below 0.8), and so does
    the pasted-paragraph deck, whose whole-document Jaccard is ~0.3."""
    para = OVERVIEW[OVERVIEW.index("## Leadership"):OVERVIEW.index("## Products")]
    docs = _docs(
        overview=OVERVIEW,
        renamed=OVERVIEW,
        v2=OVERVIEW.replace("61 engineers", "64 engineers").replace("September", "October"),
        deck="# Project Harbor — teaser\n\nA growing fleet software business with strong "
             "retention.\n\n" + para + "\nThe sale is run by Corbel Advisory.",
        paraphrase="Harbor's CFO is Daniel Ferreira, who came over from Cortland in 2022; the "
                   "CEO is Maya Okonkwo.")
    docs["renamed"]["shas"] = set(docs["overview"]["shas"])            # same bytes, same hash
    src = I.Sources(docs)
    for other in ("renamed", "v2", "deck"):
        got = src.independent_count([_span(docs, "overview"), _span(docs, other)])
        assert got["independent"] == 1, (other, got)
    assert src.pair_jaccard.get(("deck", "overview"), 0.0) < I.DOC_NEAR_DUP     # doc-level would miss it
    para_span = _span(docs, "paraphrase", "Daniel Ferreira")
    assert src.independent_count([_span(docs, "overview"), para_span])["independent"] == 2


def test_versions_of_one_document_are_one_source():
    docs = {"memo": {"text": OVERVIEW, "shas": {"a", "b"}},
            "memo-old": {"text": "an unrelated body of text entirely", "shas": {"b"}}}
    # `memo-old` holds bytes identical to one of memo's versions: the same document, twice.
    assert I.Sources(docs).cluster_of("memo-old") == I.Sources(docs).cluster_of("memo")


def test_minhash_is_deterministic_and_estimates_jaccard():
    a, b = OVERVIEW, OVERVIEW.replace("Harbor Fleet", "Harbor Ship")
    assert I.minhash(a) == I.minhash(a)
    est = I.estimated_jaccard(I.minhash(a), I.minhash(b))
    exact = I.jaccard(I.shingles(a, 5), I.shingles(b, 5))
    assert abs(est - exact) < 0.15, (est, exact)


def test_the_same_finding_in_a_second_document_is_kept_as_a_sighting(mem):
    """Content-addressed proposal ids collapse an identical finding from two documents into ONE
    proposal, which used to drop the second document's evidence — making real corroboration
    invisible. The second document is now recorded (`finding_sighted`) and counts.

    DELIBERATE-BREAK (applied, failed, restored): `engine.sightings` returning [] — the claim
    counted 1 independent source and Kestrel stayed pending."""
    S = mem
    S.ingest_document("a.md", "Kestrel Growth Partners signed the letter of intent.",
                      source="a.md")
    S.ingest_document("b.md", "The buyer, Kestrel Growth Partners, is in diligence now.",
                      source="b.md")
    (p,) = find(S, "Kestrel Growth Partners")
    f = Context(S).features(p["proposal_id"])
    assert f["min_independent"] == 2 and f["corroborated"], f["claims"]
    assert p["status"] == "accepted"
    assert S.describe_entity("Kestrel Growth Partners")["trust"] == "auto"


def test_extractor_agreement_is_recorded_but_never_counted(mem):
    """The local model and GLiNER2 reading the SAME span agree because they read the same words;
    agreement is reported as a signal and adds no independent source."""
    S = mem
    S.ingest_document("a.md", "Kestrel Growth Partners signed the letter of intent.",
                      source="a.md")
    (p,) = find(S, "Kestrel Growth Partners")
    items = [{"change": p["change"], "evidence": p["evidence"], "rationale": "model",
              "confidence": None, "extra": {"basis": "model_extracted",
                                            "model": {"model_id": "qwen"}}}]
    S._propose_batch("model", items)
    f = Context(S).features(p["proposal_id"])
    assert f["extractor_agreement"] is True
    assert f["min_independent"] == 1 and not f["corroborated"]
