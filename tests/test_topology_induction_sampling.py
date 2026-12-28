"""Choosing which passages a topology gets designed from.

WHERE THIS CAME FROM. A user: *"make it so in-app you can define the topology or have the model generate
it based on a prompt... then they click a button and it builds it based on all uploaded documents."*
Today's design mode reads ONE document, which is how a diligence vocabulary ended up with no
`document` type and a SOW filed under `technology`.

⚠️ THE PROPERTY THESE TESTS DEFEND IS COVERAGE, NOT TYPICALITY. The intuitive sampler — embed
everything, take the k nearest the centroid — optimises for the most representative passages, and
for schema induction that is the wrong target: it systematically under-samples the rare-but-real
type, which is the exact type most likely to be MISSING from the vocabulary. A schema is a union of
distinctions, not an average of them.

Everything here is a pure function over chunk dicts, so these are behavioural tests, not lexical
ones.
"""
import pytest

from canongraph.topology_induction import DEFAULT_SAMPLE, coverage, ground_candidates, sample_corpus


def _chunk(doc, idx, text=None, chars=400):
    """One chunk row shaped like store.document_chunks_all() returns."""
    return {
        "chunk_id": f"chunk:{doc}:{idx:04d}",
        "document_version_id": f"docver:{doc}:v1",
        "doc_id": doc,
        "chunk_index": idx,
        "text": text if text is not None else (f"{doc} passage {idx}. " + "x" * chars),
    }


def _corpus(spec):
    """spec: {doc_id: n_chunks} -> the flat, store-ordered chunk list."""
    out = []
    for doc in sorted(spec):
        out.extend(_chunk(doc, i) for i in range(spec[doc]))
    return out


def test_every_document_contributes_before_any_document_contributes_twice():
    """⚠️ THE CORE GUARANTEE. A 200-page CIM must not drown a 3-page memo whose entire subject is a
    type nothing else mentions — that memo is the reason the vocabulary would otherwise be wrong."""
    corpus = _corpus({"huge.pdf": 500, "tiny.md": 2, "medium.docx": 40})
    picked = sample_corpus(corpus, k=6)

    per_doc = {}
    for c in picked:
        per_doc[c["doc_id"]] = per_doc.get(c["doc_id"], 0) + 1

    assert set(per_doc) == {"huge.pdf", "tiny.md", "medium.docx"}, \
        f"a document contributed nothing to the sample: {per_doc}"
    assert max(per_doc.values()) - min(per_doc.values()) <= 1, \
        f"round-robin violated — one document dominated the sample: {per_doc}"


def test_a_single_enormous_document_cannot_crowd_out_a_one_chunk_document():
    """The pathological version of the above, which a proportional sampler gets wrong every time."""
    corpus = _corpus({"whale.pdf": 5000, "note.md": 1})
    picked = sample_corpus(corpus, k=DEFAULT_SAMPLE)
    docs = {c["doc_id"] for c in picked}
    assert "note.md" in docs, "the one-chunk document was never sampled"


def test_picks_within_a_document_are_spread_not_consecutive():
    """The front matter of a deck is not a description of it. Consecutive chunks from position 0
    would describe the title page and the table of contents."""
    corpus = _corpus({"only.pdf": 100})
    picked = sample_corpus(corpus, k=5)
    idxs = sorted(c["chunk_index"] for c in picked)

    assert len(idxs) == 5
    assert idxs != list(range(5)), "picked the first five chunks — no spread at all"
    gaps = [b - a for a, b in zip(idxs, idxs[1:])]
    assert min(gaps) > 1, f"consecutive chunks chosen: {idxs}"
    # And it must reach into the back half, where a deck keeps its substance.
    assert max(idxs) > 50, f"never sampled past the middle of the document: {idxs}"


def test_a_single_pick_lands_mid_document_not_on_the_title_page():
    corpus = _corpus({"only.pdf": 40})
    picked = sample_corpus(corpus, k=1)
    assert len(picked) == 1
    assert 5 < picked[0]["chunk_index"] < 35, \
        f"the one representative chunk came from the very edge: {picked[0]['chunk_index']}"


def test_sampling_is_deterministic():
    """⚠️ A TOPOLOGY IS ADDITIVE-ONLY, so what this informs is close to permanent. Being offered
    different types on a second press would make the decision feel arbitrary exactly when it is
    least reversible — and would make induction quality impossible to measure reproducibly."""
    corpus = _corpus({"a.pdf": 60, "b.pdf": 25, "c.pdf": 7})
    runs = [[c["chunk_id"] for c in sample_corpus(corpus, k=9)] for _ in range(5)]
    assert all(r == runs[0] for r in runs), "the sampler is not deterministic across runs"


def test_the_sample_is_returned_in_reading_order():
    """A person reads the sample to judge a proposed shape; scrambled order makes that harder for
    no benefit."""
    corpus = _corpus({"a.pdf": 30, "b.pdf": 30})
    picked = sample_corpus(corpus, k=8)
    keys = [(c["doc_id"], c["chunk_index"]) for c in picked]
    assert keys == sorted(keys), f"sample is not in corpus order: {keys}"


def test_short_chunks_are_skipped_when_there_is_better_material():
    """Page furniture and lone headings cannot inform a SCHEMA decision."""
    corpus = ([_chunk("d.pdf", i, text="p. %d" % i) for i in range(20)]
              + [_chunk("d.pdf", 20 + i) for i in range(5)])
    picked = sample_corpus(corpus, k=3)
    assert all(len(c["text"]) >= 200 for c in picked), \
        "boilerplate was sampled while substantial passages were available"


def test_the_short_chunk_filter_fails_open_on_a_terse_corpus():
    """⚠️ FAIL OPEN, DELIBERATELY. A memory of brief notes would otherwise report "we could not read
    your documents" — reporting an empty corpus for documents that are merely short is a worse
    failure than sampling short text."""
    corpus = [_chunk("notes.md", i, text=f"short note {i}") for i in range(10)]
    picked = sample_corpus(corpus, k=4)
    assert len(picked) == 4, "a terse corpus produced no sample at all"


def test_asking_for_more_than_exists_returns_everything_once():
    corpus = _corpus({"a.pdf": 3, "b.pdf": 2})
    picked = sample_corpus(corpus, k=50)
    assert len(picked) == 5
    assert len({c["chunk_id"] for c in picked}) == 5, "a chunk was sampled twice"


@pytest.mark.parametrize("bad", [[], None])
def test_an_empty_corpus_is_an_empty_sample_not_an_error(bad):
    assert sample_corpus(bad or [], k=5) == []


def test_zero_k_returns_nothing():
    assert sample_corpus(_corpus({"a.pdf": 5}), k=0) == []


# ── what the user is shown before deciding ──────────────────────────────────────────────────────

def test_coverage_names_the_documents_that_contributed_nothing():
    """D13: the set being decided is visible and counted before it is pressed. "3 of 4 documents"
    invites "which one?" — and a document contributing nothing to the vocabulary is exactly what
    someone needs to notice before accepting a permanent shape."""
    corpus = _corpus({"a.pdf": 10, "b.pdf": 10, "c.pdf": 10})
    picked = sample_corpus(corpus, k=2)      # fewer picks than documents
    cov = coverage(picked, corpus)

    assert cov["chunks_sampled"] == 2
    assert cov["chunks_total"] == 30
    assert cov["documents_total"] == 3
    assert cov["documents_sampled"] == 2
    assert cov["documents_missed"] == ["c.pdf"], cov
    assert cov["characters"] > 0


def test_full_coverage_reports_no_missed_documents():
    corpus = _corpus({"a.pdf": 4, "b.pdf": 4})
    cov = coverage(sample_corpus(corpus, k=8), corpus)
    assert cov["documents_missed"] == []
    assert cov["documents_sampled"] == cov["documents_total"] == 2


# ── grounding a proposed shape against the material ─────────────────────────────────────────────

def test_grounding_annotates_support_and_keeps_unattested_types_visible():
    """⚠️ NOTHING IS SILENTLY DROPPED. A type with zero support is either a bad proposal or a real
    distinction stated in words the extractor missed — and those two are worth telling apart by eye,
    not by threshold. Dropping them would hide the most informative cases."""
    candidates = [{"key": "organization"}, {"key": "person"}, {"key": "unicorn"}]
    spotted = {
        "organization": [{"surface": "VELCO"}, {"surface": "Cobalt"}, {"surface": "VELCO"}],
        "person": [{"surface": "Marisa Varga"}],
    }
    out = ground_candidates(candidates, spotted)

    assert [c["key"] for c in out] == ["organization", "person", "unicorn"], \
        "results are not ordered by support"
    org = out[0]
    assert org["support"] == 3 and org["distinct_surfaces"] == 2
    assert org["examples"] == ["VELCO", "Cobalt"], "examples are not deduplicated in order"
    assert org["attested"] is True

    unicorn = out[-1]
    assert unicorn["support"] == 0 and unicorn["attested"] is False
    assert unicorn["examples"] == []
    assert len(out) == len(candidates), "an unattested candidate was silently removed"


def test_grounding_caps_the_examples_it_shows():
    spotted = {"metric": [{"surface": f"m{i}"} for i in range(20)]}
    out = ground_candidates([{"key": "metric"}], spotted)
    assert out[0]["support"] == 20
    assert len(out[0]["examples"]) == 5, "examples are unbounded"


def test_grounding_preserves_the_rest_of_the_candidate():
    """The proposal's description and resolution keys must survive — they ARE the extraction prompt
    downstream, and a grounding pass that dropped them would silently degrade extraction."""
    cand = {"key": "finding", "description": "a stated conclusion", "resolution_keys": ["name"]}
    out = ground_candidates([cand], {"finding": [{"surface": "F-1"}]})
    assert out[0]["description"] == "a stated conclusion"
    assert out[0]["resolution_keys"] == ["name"]
