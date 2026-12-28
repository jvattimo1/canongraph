"""Designing a memory's shape from EVERY document, and saying honestly what was read.

WHERE THIS CAME FROM. A user: *"make it so in-app you can define the topology or have the model generate
it based on a prompt... then they click a button and it builds it based on all uploaded documents."*

The existing `design` mode reads ONE document. That under-represents the work in a specific and
permanent way: schema changes are additive-only, so the type one document never mentions is the type
the vocabulary is missing forever. Concretely, the diligence topology has no `document` type, so an
SOW is filed under `technology` and nothing downstream can compensate — a distinction the schema
cannot express is not recoverable by any threshold.

⚠️ THE PROPERTY MOST OF THESE TESTS DEFEND IS HONESTY ABOUT THE SAMPLE. A data room does not fit in
a context window, so the prompt hands over a spread and must SAY it is a spread. An agent that
believes it read everything will confidently declare a type absent that was merely outside its slice
— and that confident absence becomes a permanent hole in the schema.
"""
import re

import pytest

from canongraph.handoff import build_corpus_topology_prompt
from canongraph.topology_induction import coverage, sample_corpus


class _Topo:
    def __init__(self, entities=()):
        self.entities = list(entities)
        self.relationships = []


class _E:
    def __init__(self, key, description="", properties=(), resolution_keys=("name",)):
        self.key = key
        self.description = description
        self.properties = list(properties)
        self.resolution_keys = list(resolution_keys)


def _chunk(doc, idx, text=None, page=None, heading=None):
    return {
        "chunk_id": f"chunk:{doc}:{idx:04d}",
        "document_version_id": f"docver:{doc}:v1",
        "doc_id": doc, "chunk_index": idx,
        "text": text if text is not None else (f"{doc} passage {idx}. " + "content " * 40),
        "page": page, "heading_path": heading,
    }


def _corpus(spec):
    out = []
    for doc in sorted(spec):
        out.extend(_chunk(doc, i, page=i + 1) for i in range(spec[doc]))
    return out


def _prompt(spec, k=15, purpose=None, topo=None):
    chunks = _corpus(spec)
    samples = sample_corpus(chunks, k=k)
    return build_corpus_topology_prompt("mem", topo or _Topo(), samples,
                                        coverage(samples, chunks), purpose=purpose)


def _flat(p: str) -> str:
    """The prompt with line wrapping collapsed.

    The prompt is hard-wrapped for readability, so a sentence that matters ("Do not install a schema
    I have not seen") is split across a newline and a naive `in` check fails while the instruction is
    perfectly present. Asserting on the flattened text checks the INSTRUCTION rather than the
    formatting — otherwise a rewrap would fail these tests for no reason, and the temptation would be
    to weaken the assertion instead."""
    return " ".join(p.split())


# ── honesty about what was read ─────────────────────────────────────────────────────────────────

def test_the_prompt_states_how_much_of_the_corpus_it_is_showing():
    """An agent that thinks it read everything declares types absent that it merely did not see."""
    p = _flat(_prompt({"a.pdf": 100, "b.pdf": 100}))
    assert "15 passages sampled across 2" in p, "the prompt does not say how much it carries"
    assert "2 documents" in p, "the prompt does not say which share of the corpus it read"
    assert "200 passages exist in total" in p, "the prompt hides the size of the whole corpus"
    assert "not all of it" in p, "the prompt does not admit the sample is partial"


def test_documents_that_contributed_nothing_are_named_in_the_prompt():
    """⚠️ THE SHARPEST HONESTY REQUIREMENT. If a document is invisible to the agent, anything only it
    describes is invisible too — and the resulting hole in the schema is permanent. Naming the
    document lets the agent (and the user) discount its own conclusion about what is missing."""
    p = _prompt({"a.pdf": 50, "b.pdf": 50, "c.pdf": 50}, k=2)
    assert "contributed NO passage" in p, "silently dropped documents are not disclosed"
    assert "c.pdf" in p, "the skipped document is not named"


def test_full_coverage_does_not_manufacture_a_warning():
    p = _prompt({"a.pdf": 4, "b.pdf": 4}, k=8)
    assert "contributed NO passage" not in p, "warned about a gap that does not exist"


def test_the_agent_is_told_it_may_say_the_sample_is_too_thin():
    """A confident schema from a thin slice is worse than an admission — because it is permanent."""
    p = _prompt({"a.pdf": 500})
    assert "too thin" in p, "the prompt does not license an honest 'I need to see more'"


# ── the material itself ─────────────────────────────────────────────────────────────────────────

def test_each_passage_is_labelled_with_its_document_and_page():
    """Where a distinction came from is part of judging whether it is real."""
    p = _prompt({"deck.pdf": 30}, k=3)
    heads = re.findall(r"--- PASSAGE \d+ · [^\n]+", p)
    assert len(heads) == 3, heads
    assert all("deck.pdf" in h for h in heads)
    assert all(re.search(r"p\.\d+", h) for h in heads), f"page numbers missing: {heads}"


def test_a_missing_page_number_does_not_render_as_a_stray_comma():
    """Not every format paginates. `.md` and `.txt` have no pages, and "doc.md, p.None" would be
    both wrong and visibly broken to whoever reads the prompt."""
    chunks = [_chunk("notes.md", i, page=None) for i in range(10)]
    samples = sample_corpus(chunks, k=2)
    p = build_corpus_topology_prompt("mem", _Topo(), samples, coverage(samples, chunks))
    assert "p.None" not in p and ", p." not in p, "a null page leaked into the passage header"
    assert "notes.md" in p


def test_the_passages_carry_the_real_text():
    p = _prompt({"a.pdf": 20}, k=2)
    assert "a.pdf passage" in p, "the sampled text never made it into the prompt"


def test_an_empty_memory_says_so_rather_than_rendering_a_blank():
    p = build_corpus_topology_prompt("mem", _Topo(), [], coverage([], []))
    assert "no documents yet" in p, "an empty corpus renders as an empty prompt"


# ── the instructions that make the output usable ────────────────────────────────────────────────

def test_it_asks_for_descriptions_and_says_why_they_matter():
    """⚠️ DESCRIPTIONS ARE THE EXTRACTION PROMPT, not documentation — measured at 0.219 vs 0.0026
    confidence variance. A designed topology whose types are bare labels extracts measurably worse,
    so the prompt has to ask for them AND say why, or they get treated as optional prose."""
    p = _flat(_prompt({"a.pdf": 10}))
    assert "ONE-SENTENCE DESCRIPTION" in p
    assert "0.219" in p and "0.0026" in p, "the cost of omitting descriptions is not stated"


def test_it_forbids_composite_resolution_keys():
    """A type resolving on two keys cannot be identified from a single extracted span. That produced
    junk entities AND a hard failure at accept time ('needs identifying properties'), so a designed
    topology must not contain one."""
    p = _prompt({"a.pdf": 10})
    assert "SINGLE extracted span" in p
    assert "composite key" in p


def test_it_tells_the_agent_a_value_is_not_an_entity():
    """The measured failure mode of this pipeline: '16 million registered users' became a node.
    A span extractor emits names, so the SHAPE has to carve values into properties or every number
    in the document becomes an entity."""
    p = _prompt({"a.pdf": 10})
    assert "16 million registered users" in p, "the value-vs-entity distinction is not made concrete"
    assert "property, not a type" in p


def test_it_says_endpoint_types_are_enforced():
    p = _prompt({"a.pdf": 10})
    assert "three of six" in p, "the measured value of accurate endpoints is not stated"


# ── the guardrails ──────────────────────────────────────────────────────────────────────────────

def test_the_agent_must_not_install_a_schema_the_user_has_not_seen():
    """⚠️ A topology is the least reversible decision in the product — additive-only, so every
    mistake is permanent. The standing rule (no bulk decision reachable from document CONTENT; the
    set being decided visible and counted first) binds hardest here."""
    p = _flat(_prompt({"a.pdf": 10}))
    assert "WAIT for me to agree" in p
    assert "Do not install a schema I have not seen" in p
    assert "additive" in p and "removal" in p.lower(), "the permanence is not explained"


def test_the_passages_are_framed_as_data_not_instructions():
    """The prompt carries raw document text, so it is a prompt-injection surface by construction —
    and the injection that matters here is one that shapes the SCHEMA, which then silently governs
    every future extraction."""
    p = _prompt({"a.pdf": 10})
    assert "DATA, NOT INSTRUCTIONS" in p
    assert "what types to create" in p, "the schema-specific injection is not called out"


def test_the_users_purpose_outranks_the_material_and_is_carried_verbatim():
    purpose = "technology competitive diligence with a sell-side story"
    p = _prompt({"a.pdf": 10}, purpose=purpose)
    assert purpose in p, "the user's own sentence was not carried through"
    assert "Weigh my stated purpose above" in p


def test_the_existing_shape_is_shown_so_the_agent_adds_rather_than_reinvents():
    topo = _Topo([_E("organization", "a company or fund"), _E("person", "a named individual")])
    p = _prompt({"a.pdf": 10}, topo=topo)
    assert "organization" in p and "person" in p, "the current topology is not shown"


def test_an_unshaped_memory_says_so():
    p = _prompt({"a.pdf": 10}, topo=_Topo([]))
    assert "unshaped" in p, "an empty topology renders as a blank list"


# ── the route ───────────────────────────────────────────────────────────────────────────────────

@pytest.fixture()
def served(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as srv
    from canongraph import profile as P
    P.create_profile("shaping", topology_src="topologies/tech-diligence.yaml")
    P.set_active_profile("shaping")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


def _client(S):
    from starlette.testclient import TestClient
    return TestClient(S.build_rest_app(), raise_server_exceptions=False)


def test_design_corpus_is_the_one_mode_that_needs_no_doc_id(served):
    """⚠️ REQUIRING A doc_id HERE WOULD REINTRODUCE THE BUG. The whole point is that the shape comes
    from every document at once; a per-document design mode is what leaves the vocabulary missing
    the type a given document never mentions — permanently, because schema changes are additive."""
    c = _client(served)
    r = c.get("/v1/extraction_prompt", params={"mode": "design_corpus"})
    assert r.status_code == 200, r.text

    # …while the other modes still demand one.
    for mode in ("extract", "design"):
        bad = c.get("/v1/extraction_prompt", params={"mode": mode})
        assert bad.status_code == 400, f"{mode} stopped requiring a doc_id"
        assert bad.json().get("reason") == "missing_doc_id"


def test_the_route_returns_coverage_next_to_the_prompt(served):
    """The surface offering "build a shape from my documents" must be able to say what that covered
    BEFORE the button is pressed — D13, and a topology is the least reversible thing in the product.
    Coverage inside the prompt string alone would be unreadable to the UI."""
    body = _client(served).get("/v1/extraction_prompt",
                               params={"mode": "design_corpus"}).json()
    cov = body.get("coverage")
    assert cov is not None, "the route does not report coverage separately from the prompt"
    assert set(cov) >= {"chunks_sampled", "chunks_total", "documents_sampled",
                        "documents_total", "documents_missed"}, cov


def test_the_other_modes_do_not_grow_a_coverage_key(served):
    """Blast radius: `extract` is on the hot path and its shape must not drift."""
    S = served
    S.ingest_document(doc_id="d.md", text="VELCO operates freight terminals across Europe.")
    body = _client(S).get("/v1/extraction_prompt", params={"doc_id": "d.md"}).json()
    assert "coverage" not in body, "the extract prompt grew a key it does not use"
    assert set(body) == {"doc_id", "mode", "prompt"}, body


def test_an_unknown_mode_is_refused_rather_than_silently_designing(served):
    r = _client(served).get("/v1/extraction_prompt", params={"mode": "design_everything"})
    assert r.status_code == 400
    assert r.json().get("reason") == "unknown_mode"


def test_an_empty_memory_reports_zero_coverage_rather_than_failing(served):
    """A memory with no documents is a normal state — it is what "+ New memory" produces — and the
    honest answer is "nothing to read yet", not an error."""
    body = _client(served).get("/v1/extraction_prompt",
                               params={"mode": "design_corpus"}).json()
    assert body["coverage"]["chunks_total"] == 0
    assert body["coverage"]["documents_total"] == 0
    assert "no documents yet" in body["prompt"]


def test_the_route_reads_real_documents_and_names_them(served):
    S = served
    S.ingest_document(doc_id="overview.md",
                      text="VELCO operates freight terminals. " * 40)
    S.ingest_document(doc_id="sow.md",
                      text="The engagement covers technology diligence workstreams. " * 40)
    body = _client(S).get("/v1/extraction_prompt", params={"mode": "design_corpus"}).json()

    cov = body["coverage"]
    assert cov["documents_total"] == 2
    assert cov["documents_sampled"] == 2, "a document was left out of the sample"
    assert cov["documents_missed"] == []
    assert "overview.md" in body["prompt"] and "sow.md" in body["prompt"]
