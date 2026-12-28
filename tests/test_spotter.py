"""The bundled extraction model.

Drop a document today and you get searchable text and an empty graph — correct behaviour for an
engine with no LLM, and indistinguishable from a broken app. The spotter closes that, offline, with
no agent installed.

MOST OF THESE TESTS USE A FAKE MODEL. The interesting behaviour is not "does GLiNER2 work" — it is
what this module does with what GLiNER2 returns: verifying spans, refusing self-relations, enforcing
the topology's own type constraints, and reporting an honest basis. All of that is testable without
830 MB of weights, which is what lets it run in CI.
"""
import pytest

from canongraph import spotter as SP
from canongraph import spotter_schema as SS


TEXT = "Dana Reyes works on Project Bluefin, owned by Ridgeline Analytics."


def _span(text, surface, conf=0.9):
    i = text.index(surface)
    return {"text": surface, "start": i, "end": i + len(surface), "confidence": conf}


class FakeModel:
    """Returns whatever raw dict it was constructed with, and COUNTS its calls."""

    def __init__(self, raw):
        self.raw, self.calls = raw, 0

    def create_schema(self):
        return self

    def extract(self, text, schema, **kw):
        self.calls += 1
        return self.raw


@pytest.fixture(autouse=True)
def _clean():
    SP._reset_for_tests()
    yield
    SP._reset_for_tests()


def _use(monkeypatch, raw):
    fake = FakeModel(raw)
    monkeypatch.setattr(SP, "model", lambda: fake)
    return fake


# ── the load-bearing check ────────────────────────────────────────────────────────────────────

def test_a_span_that_does_not_slice_the_source_is_dropped(monkeypatch):
    """⚠️ THE REASON TO PREFER AN EXTRACTION MODEL OVER A GENERATIVE ONE IS THAT ITS OFFSETS ARE
    REAL. An offset that does not select the text it claims to is worse than no offset at all: it
    becomes a citation that looks like proof and quotes the wrong sentence.

    Verified once, here, so nothing downstream has to trust the model.

    DELIBERATE-BREAK (applied, failed, restored): dropping the `text[start:end] != surface` check
    from `_verified_span` lets the mismatched span through and fails this.
    """
    good = _span(TEXT, "Dana Reyes")
    bad = {"text": "Dana Reyes", "start": 40, "end": 50, "confidence": 0.99}   # points elsewhere
    off = {"text": "Dana Reyes", "start": 0, "end": 9999, "confidence": 0.99}  # past the end
    _use(monkeypatch, {"entities": {"person": [good, bad, off]}})

    out = SP.entities(TEXT, None)
    assert len(out) == 1, "a span that does not quote its own claim was accepted"
    assert TEXT[out[0]["start"]:out[0]["end"]] == out[0]["text"]


def test_a_self_relation_is_refused(monkeypatch):
    """D14 measured "CEO of" (rather than "is CEO of") producing a nonsense VELCO->VELCO
    self-relation at 0.83 confidence — high enough to auto-accept. An edge from a thing to itself
    is never a fact and it is cheap to detect.

    DELIBERATE-BREAK (applied, failed, restored): removing the head/tail span equality check
    admits the self-relation and fails this.
    """
    a = _span(TEXT, "Ridgeline Analytics")
    _use(monkeypatch, {"relation_extraction": {"owned_by": [{"head": a, "tail": dict(a)}]}})
    assert SP.relations(TEXT, None) == []


def test_an_edge_is_only_as_confident_as_its_weaker_end(monkeypatch):
    """Averaging would let a certain head carry an uncertain tail over an acceptance threshold.
    An edge is a claim about BOTH endpoints."""
    head = _span(TEXT, "Dana Reyes", conf=0.99)
    # 0.65: above the 0.6 relation FIND bar, so the edge survives to be scored. An earlier version
    # used 0.55, which the separate relation threshold then filtered out — the test was asserting
    # the scoring rule through a gate that removed its own fixture.
    tail = _span(TEXT, "Project Bluefin", conf=0.65)
    _use(monkeypatch, {"relation_extraction": {"works_on": [{"head": head, "tail": tail}]}})
    assert SP.relations(TEXT, None)[0]["confidence"] == pytest.approx(0.65)


def test_a_half_verified_edge_is_dropped_rather_than_half_cited(monkeypatch):
    """An edge with one real span and one invented one is the least honest thing this module could
    produce — it would render as a grounded fact whose citation is fiction."""
    head = _span(TEXT, "Dana Reyes")
    tail = {"text": "Project Bluefin", "start": 3, "end": 8, "confidence": 0.9}   # wrong offsets
    _use(monkeypatch, {"relation_extraction": {"works_on": [{"head": head, "tail": tail}]}})
    assert SP.relations(TEXT, None) == []


# ── the topology, enforced ────────────────────────────────────────────────────────────────────

def test_relations_the_topology_forbids_are_dropped(monkeypatch):
    """⚠️ THE MODEL DOES NOT ENFORCE TYPE CONSTRAINTS AND SILENTLY PRODUCES IMPOSSIBLE EDGES.

    GLiNER2 matches relation NAMES against spans; it has no idea `knows` is declared
    person -> person. MEASURED on one 162-character sentence against personal.yaml, THREE of six
    extracted relations were type-invalid — and `knows` arrived at 0.987, high enough to
    auto-accept under a plausible threshold. The topology already knew they were impossible.

    DELIBERATE-BREAK (applied, failed, restored): skipping the endpoints check admits all three
    and fails this.
    """
    person = _span(TEXT, "Dana Reyes")
    project = _span(TEXT, "Project Bluefin")
    org = _span(TEXT, "Ridgeline Analytics")
    _use(monkeypatch, {
        "entities": {"person": [person], "project": [project], "organization": [org]},
        "relation_extraction": {
            "works_on": [{"head": person, "tail": project}],     # person -> project   VALID
            "knows":    [{"head": project, "tail": org}],        # person -> person    INVALID
            "owned_by": [{"head": project, "tail": org}],        # project -> org      VALID
        }})
    endpoints = {"works_on": ("person", "project"), "knows": ("person", "person"),
                 "owned_by": ("project", "organization")}
    kept = {r["rel_key"] for r in SP.extract(TEXT, None, endpoints=endpoints)["relations"]}
    assert kept == {"works_on", "owned_by"}, f"a forbidden edge survived: {kept}"


def test_an_endpoint_of_unknown_type_is_kept_not_rejected(monkeypatch):
    """Only a POSITIVE mismatch rejects. An endpoint whose type could not be determined — because
    the entity pass and the relation pass disagreed about a span — is unknown, not wrong. Dropping
    those would silently discard real edges."""
    head = _span(TEXT, "Dana Reyes")
    tail = _span(TEXT, "Project Bluefin")
    _use(monkeypatch, {"entities": {},   # no entities at all -> both endpoint types unknown
                       "relation_extraction": {"works_on": [{"head": head, "tail": tail}]}})
    kept = SP.extract(TEXT, None, endpoints={"works_on": ("person", "project")})["relations"]
    assert len(kept) == 1, "an edge was dropped for having an undetermined endpoint type"


def test_a_probe_schema_with_no_declared_endpoints_still_works(monkeypatch):
    """The topology-recommendation path (D19) probes with candidate types that correspond to no
    declared topology. Passing no endpoint map must disable the check rather than reject
    everything."""
    head = _span(TEXT, "Dana Reyes")
    tail = _span(TEXT, "Project Bluefin")
    _use(monkeypatch, {"relation_extraction": {"anything": [{"head": head, "tail": tail}]}})
    assert len(SP.relations(TEXT, None)) == 1


# ── basis, and honesty about uncertainty ──────────────────────────────────────────────────────

def test_one_span_returned_under_two_types_is_ambiguous_not_two_facts(monkeypatch):
    """D16. An entity the model reports at two types is ONE uncertainty, not two discoveries.
    Flattening it into two proposals would put a contradiction in the review queue disguised as
    extra findings — and a reviewer accepting both would create two entities from one thing.

    MEASURED in the wild: probing a diligence corpus typed "Holt Lane" as both organization AND
    place. That disagreement is information.
    """
    s = _span(TEXT, "Ridgeline Analytics")
    _use(monkeypatch, {"entities": {"organization": [dict(s)], "project": [dict(s)]}})
    out = SP.entities(TEXT, None)
    assert len(out) == 2
    assert all(e["basis"] == SP.BASIS_AMBIGUOUS for e in out)
    assert all(e["competing_types"] == ["organization", "project"] for e in out)


def test_an_unambiguous_span_is_extracted_and_says_so(monkeypatch):
    """`basis` is categorical precisely because it does not wobble the way a confidence does — a
    span either slices the claim out of the source or it does not (D16 as the mitigation for D15)."""
    _use(monkeypatch, {"entities": {"person": [_span(TEXT, "Dana Reyes")]}})
    out = SP.entities(TEXT, None)
    assert out[0]["basis"] == SP.BASIS_EXTRACTED
    assert "competing_types" not in out[0]


# ── running once, and degrading quietly ───────────────────────────────────────────────────────

def test_extract_runs_the_model_exactly_once(monkeypatch):
    """D18. An earlier version had `extract()` call `entities()` and `relations()`, each of which
    ran the model — two passes, and two chances for them to disagree about which spans exist, while
    the docstring claimed one.

    DELIBERATE-BREAK (applied, failed, restored): reverting `extract` to call the two wrappers
    makes this report 2.
    """
    fake = _use(monkeypatch, {"entities": {"person": [_span(TEXT, "Dana Reyes")]},
                              "relation_extraction": {}})
    SP.extract(TEXT, None)
    assert fake.calls == 1, f"the model ran {fake.calls} times for one extract()"


def test_no_model_means_no_proposals_never_an_error(monkeypatch):
    """Extraction enriches an ingest that already succeeded. On a machine where the model cannot
    run, the document is still stored, indexed and citable — it simply yields nothing.

    DELIBERATE-BREAK (applied, failed, restored): letting `model()` raise instead of returning
    None propagates and fails this.
    """
    monkeypatch.setattr(SP, "model", lambda: None)
    out = SP.extract(TEXT, None)
    assert out == {"entities": [], "relations": [], "available": False}


def test_empty_text_is_not_an_error(monkeypatch):
    _use(monkeypatch, {"entities": {}})
    assert SP.extract("", None)["entities"] == []


def test_a_model_that_raises_degrades_to_nothing(monkeypatch):
    """A malformed schema or an OOM must not turn a working ingest into a failed one."""
    class Boom:
        def extract(self, *a, **k):
            raise RuntimeError("out of memory")
    monkeypatch.setattr(SP, "model", lambda: Boom())
    assert SP.extract(TEXT, None)["entities"] == []


# ── findings -> proposals ─────────────────────────────────────────────────────────────────────

def test_offsets_are_shifted_from_chunk_relative_to_document_relative():
    """⚠️ THE SINGLE MOST LIKELY PLACE FOR THIS FEATURE TO BE SUBTLY WRONG.

    The spotter sees ONE chunk and reports offsets into that string. Evidence rows cite offsets into
    the whole document body. Ship them unshifted and every citation on a multi-chunk document quotes
    the wrong text — silently, and in a way that renders as a perfectly normal-looking citation.

    Asserted by SLICING THE DOCUMENT with the emitted offsets, which is the only check that
    actually catches it. Comparing numbers to numbers would pass a consistent off-by-N.

    DELIBERATE-BREAK (applied, failed, restored): setting `base = 0` instead of the chunk's
    char_start makes the citation quote text from the first chunk and fails this.
    """
    doc = "Intro paragraph about nothing at all. Dana Reyes works on Project Bluefin."
    chunk_text = "Dana Reyes works on Project Bluefin."
    base = doc.index(chunk_text)
    assert base > 0, "the fixture must place the chunk away from position 0 to be meaningful"

    chunk = {"chunk_id": "c1", "char_start": base, "char_end": base + len(chunk_text),
             "text": chunk_text}
    found = {"entities": [{"text": "Dana Reyes", "start": 0, "end": 10,
                           "confidence": 0.9, "entity_type": "person",
                           "basis": SP.BASIS_EXTRACTED}], "relations": []}

    ev = SP.to_proposals("doc.md", chunk, found)[0]["evidence"][0]
    assert doc[ev["char_start"]:ev["char_end"]] == "Dana Reyes", (
        f"the citation quotes {doc[ev['char_start']:ev['char_end']]!r}, not the entity")
    assert ev["chunk_id"] == "c1" and ev["doc_id"] == "doc.md"


def test_a_relationship_proposal_carries_the_declared_endpoint_types():
    """`validate_change` requires from_type/to_type on a relationship. Omitting them makes every
    relation the spotter finds fail validation — silently, since `_spotter_pass` skips a finding
    that raises so one bad item cannot abandon a document."""
    chunk = {"chunk_id": "c1", "char_start": 0, "char_end": 40, "text": TEXT[:40]}
    found = {"entities": [], "relations": [{
        "rel_key": "works_on", "head": _span(TEXT, "Dana Reyes"),
        "tail": _span(TEXT, "Project Bluefin"), "confidence": 0.8,
        "basis": SP.BASIS_EXTRACTED, "from_type": "person", "to_type": "project"}]}
    change = SP.to_proposals("doc.md", chunk, found)[0]["change"]
    assert change["from_type"] == "person" and change["to_type"] == "project"
    assert change["from_key"] == "Dana Reyes" and change["to_key"] == "Project Bluefin"


def test_basis_rides_in_the_rationale_not_the_change():
    """The change is CONTENT-ADDRESSED. Putting a model-derived judgement inside it would mean the
    same fact proposed by an agent and by the spotter no longer collides into one proposal —
    undoing exactly the dedup Phase 0.5's resolution work exists to provide."""
    chunk = {"chunk_id": "c1", "char_start": 0, "char_end": 30, "text": TEXT[:30]}
    found = {"entities": [{"text": "Dana Reyes", "start": 0, "end": 10, "confidence": 0.9,
                           "entity_type": "person", "basis": SP.BASIS_EXTRACTED}],
             "relations": []}
    p = SP.to_proposals("doc.md", chunk, found)[0]
    assert "basis" not in p["change"], "basis leaked into the content-addressed change"
    assert "extracted" in p["rationale"]


def test_an_ambiguous_finding_says_what_it_was_confused_with():
    """A reviewer deciding on an ambiguous row needs to know the alternative. "This might be an
    organization instead" is the whole content of the uncertainty."""
    chunk = {"chunk_id": "c1", "char_start": 0, "char_end": 30, "text": TEXT[:30]}
    found = {"entities": [{"text": "Dana Reyes", "start": 0, "end": 10, "confidence": 0.6,
                           "entity_type": "person", "basis": SP.BASIS_AMBIGUOUS,
                           "competing_types": ["organization", "person"]}], "relations": []}
    r = SP.to_proposals("doc.md", chunk, found)[0]["rationale"]
    assert "ambiguous" in r and "organization" in r
    assert "person" not in r.split("also read as")[-1], "it listed the type it already chose"


def test_the_spotter_gate_needs_confidence_AND_a_span_AND_no_ambiguity(monkeypatch):
    """⚠️ NARROWED FROM "unreachable by default", and the reason is a real document.

    The original rule was that NOTHING the spotter found could auto-accept until someone set a
    threshold deliberately. Safe in the abstract. Then a user ran a real SOW: 220 review rows, nothing
    accepted, a human asked to adjudicate every finding including four unambiguous organizations at
    confidence 1.0. At that volume review stops being review and becomes data entry — which is
    precisely the rubber-stamping D9 was written to prevent.

    The replacement is not "lower the bar", it is THREE separate conditions, each ruling out a
    different failure: the score says the model is sure; `extracted` says a verified span states it
    (categorical, and unlike the score it does not drift with surrounding context); and
    not-ambiguous says the model did not also read that span as something else.

    DELIBERATE-BREAK (applied, failed, restored): dropping the basis check from `may_auto_accept`
    lets an ambiguous 0.99 finding through and fails this.
    """
    monkeypatch.delenv(SP._SPOTTER_ACCEPT_ENV, raising=False)
    assert SP.accept_threshold() == 0.95

    assert SP.may_auto_accept({"basis": SP.BASIS_EXTRACTED, "confidence": 0.99})
    assert not SP.may_auto_accept({"basis": SP.BASIS_EXTRACTED, "confidence": 0.80}), \
        "a merely-probable finding landed without a human"
    assert not SP.may_auto_accept({"basis": SP.BASIS_AMBIGUOUS, "confidence": 0.99,
                                   "competing_types": ["organization", "place"]}), \
        "the model was unsure WHICH type this was, and it landed anyway"

    monkeypatch.setenv(SP._SPOTTER_ACCEPT_ENV, "nonsense")
    assert SP.accept_threshold() == 0.95, "a typo'd threshold changed the gate"


def test_findings_below_the_find_bar_are_never_proposed(monkeypatch):
    """A separate, lower-level gate than auto-accept: below this a finding does not reach the queue
    at all. MEASURED on SOW-like prose — 0.5 (GLiNER2's own default) yielded 7 entities including
    junk typed off single words; 0.85 yielded exactly the 4 real ones.

    GLiNER2's default is tuned for recall on benchmark NER. This is a queue a person reads, where a
    false positive costs human attention and a false negative costs a fact an agent can still add
    later. Those are not symmetric."""
    monkeypatch.delenv(SP._SPOTTER_FIND_ENV, raising=False)
    assert SP.find_threshold() == 0.85
    monkeypatch.setenv(SP._SPOTTER_FIND_ENV, "0.5")
    assert SP.find_threshold() == 0.5


def test_a_fragment_of_a_longer_name_is_not_a_second_entity(monkeypatch):
    """⚠️ THE FIRST THING A REAL DOCUMENT DID. One sentence produced BOTH "Project Bluefin" and
    "Bluefin", each typed `project`, each with a valid span — so both became proposals and the
    review queue held two rows for one thing.

    Phase 0.5's resolution folds a variant onto an entity the graph ALREADY holds; on a fresh
    memory there is nothing to fold onto. This is the duplicate arriving from ONE caller, which
    resolution was never going to catch.

    DELIBERATE-BREAK (applied, failed, restored): returning `found` instead of `_drop_nested(found)`
    yields both and fails this.
    """
    text = "Project Bluefin ships in Q1."
    long_ = {"text": "Project Bluefin", "start": 0, "end": 15, "confidence": 0.97}
    short = {"text": "Bluefin", "start": 8, "end": 15, "confidence": 0.52}
    _use(monkeypatch, {"entities": {"project": [long_, short]}})
    out = SP.entities(text, None)
    assert [e["text"] for e in out] == ["Project Bluefin"], (
        f"a fragment survived as a second entity: {[e['text'] for e in out]}")


def test_the_longer_reading_wins_even_when_the_fragment_is_more_confident(monkeypatch):
    """Specificity beats confidence here. A fragment can score higher precisely BECAUSE it is
    shorter and less committal, and picking it would file the fact under a partial name."""
    text = "Ridgeline Analytics acquired the unit."
    long_ = {"text": "Ridgeline Analytics", "start": 0, "end": 19, "confidence": 0.61}
    short = {"text": "Ridgeline", "start": 0, "end": 9, "confidence": 0.99}
    _use(monkeypatch, {"entities": {"organization": [long_, short]}})
    assert [e["text"] for e in SP.entities(text, None)] == ["Ridgeline Analytics"]


def test_two_DIFFERENT_types_over_the_same_span_stay_ambiguous_not_suppressed(monkeypatch):
    """⚠️ SAME TYPE ONLY. Two different types over one span is genuine ambiguity — the model saying
    it is unsure — and the reviewer should see it. Suppressing across types would silently pick a
    winner in a disagreement that is the whole content of the finding."""
    text = "Holt Lane is evaluating the asset."
    s = {"text": "Holt Lane", "start": 0, "end": 9, "confidence": 0.9}
    _use(monkeypatch, {"entities": {"organization": [dict(s)], "place": [dict(s)]}})
    out = SP.entities(text, None)
    assert len(out) == 2, "an ambiguous reading was silently resolved"
    assert all(e["basis"] == SP.BASIS_AMBIGUOUS for e in out)


def test_a_partial_overlap_is_left_alone(monkeypatch):
    """Nesting, not mere overlap. Two partially overlapping mentions are usually two real things,
    and discarding one would lose a fact — only CONTAINMENT is unambiguously a fragment."""
    text = "Acme Corp Holdings restructured."
    a = {"text": "Acme Corp", "start": 0, "end": 9, "confidence": 0.9}
    b = {"text": "Corp Holdings", "start": 5, "end": 18, "confidence": 0.9}
    _use(monkeypatch, {"entities": {"organization": [a, b]}})
    assert len(SP.entities(text, None)) == 2


def test_the_same_thing_named_two_ways_is_flagged_across_the_whole_document():
    """⚠️ THE CASE SPAN SUPPRESSION CANNOT SEE, and the one a real document produced immediately.
    A note said "Project Bluefin" in sentence one and "Bluefin" in sentence three — different
    spans, both validly typed `project`, nothing about their positions relating them.

    Phase 0.5's resolution folds a variant onto an entity the graph ALREADY holds; on a fresh
    memory there is nothing to fold onto, so both queue as separate entities.

    DELIBERATE-BREAK (applied, failed, restored): comparing whole strings instead of token sets
    finds no relation between "Bluefin" and "Project Bluefin" and returns {}.
    """
    ents = [{"text": "Project Bluefin", "entity_type": "project"},
            {"text": "Bluefin", "entity_type": "project"},
            {"text": "Dana Reyes", "entity_type": "person"}]
    kin = SP.probable_duplicates(ents)
    assert kin["Bluefin"] == ["Project Bluefin"]
    assert kin["Project Bluefin"] == ["Bluefin"]
    assert "Dana Reyes" not in kin, "an unrelated entity was flagged"


def test_it_annotates_rather_than_folding():
    """⚠️ DELIBERATE, NOT LAZY. This project measured its confident name-fold at 0.833 precision and
    ships it OFF behind CG_AUTO_RESOLVE. Folding here — at a lower bar than the engine uses on its
    own write path, in a place nobody is looking — would be that same decision made worse.

    So BOTH still become proposals; the reviewer is told and decides.
    """
    chunk = {"chunk_id": "c1", "char_start": 0, "char_end": 40, "text": "Project Bluefin ships."}
    found = {"entities": [{"text": "Project Bluefin", "start": 0, "end": 15, "confidence": 0.9,
                           "entity_type": "project", "basis": SP.BASIS_EXTRACTED}],
             "relations": []}
    out = SP.to_proposals("d.md", chunk, found, kin={"Project Bluefin": ["Bluefin"]})
    assert len(out) == 1, "a probable duplicate was silently dropped instead of surfaced"
    assert "'Bluefin'" in out[0]["rationale"]
    assert "duplicates" in out[0]["rationale"]
    assert out[0]["change"]["entity_key"] == "Project Bluefin", "the key was folded"


def test_different_types_are_never_related_to_each_other():
    """A `person` named "Bluefin" and a `project` named "Project Bluefin" are not duplicates of one
    another — cross-type identity is a merge decision, and merges never auto-accept at any
    confidence."""
    ents = [{"text": "Project Bluefin", "entity_type": "project"},
            {"text": "Bluefin", "entity_type": "person"}]
    assert SP.probable_duplicates(ents) == {}


def test_a_shared_word_is_not_enough():
    """Token CONTAINMENT, not intersection. "Project Bluefin" and "Project Aspen" share a word and
    are obviously different things; flagging every pair with a common token would make the warning
    noise and train the reviewer to ignore it."""
    ents = [{"text": "Project Bluefin", "entity_type": "project"},
            {"text": "Project Aspen", "entity_type": "project"}]
    assert SP.probable_duplicates(ents) == {}


def test_a_confident_common_noun_does_not_auto_accept():
    """⚠️ FOUND BY WATCHING WHAT LANDED FROM A REAL SOW. `person: personnel` and
    `project: capital raise` auto-accepted: the model was confident, the span was verified, and no
    competing type was offered — all three conditions satisfied, and both are still not facts.

    The distinction those conditions cannot make is NAME vs COMMON NOUN, and capitalisation carries
    it in business prose.

    ⚠️ THIS GATES AUTO-ACCEPT ONLY — a lowercase span still becomes a proposal and queues for a
    human. A `topic` genuinely named "insurance coverage" is not lost, it is asked about.

    DELIBERATE-BREAK (applied, failed, restored): dropping the `looks_like_a_name` check lets
    "personnel" through and fails this.
    """
    ok = {"basis": SP.BASIS_EXTRACTED, "confidence": 0.99}
    assert SP.may_auto_accept({**ok, "text": "East Harlow"})
    assert SP.may_auto_accept({**ok, "text": "VELCO"})
    assert not SP.may_auto_accept({**ok, "text": "personnel"}), \
        "a common noun landed in the graph without a human"
    assert not SP.may_auto_accept({**ok, "text": "capital raise"})


def test_the_name_test_is_crude_on_purpose():
    """Any leading or interior capital counts, so real-world casing survives. It should STAY crude:
    a model-based properness check would be a second thing to calibrate, in the place where being
    wrong is least visible."""
    assert SP.looks_like_a_name("iPhone") and SP.looks_like_a_name("eBay")
    assert SP.looks_like_a_name("AI emerging technologies")   # one capital is enough
    assert not SP.looks_like_a_name("insurance coverage")
    assert not SP.looks_like_a_name("")


def test_properties_attach_to_the_entity_the_SENTENCE_gives_them_to():
    """⚠️ THE MODEL RETURNS PROPERTIES AS A FLAT LIST PER TYPE, NOT PER ENTITY.
    `person: [{role: "tech lead"}, {role: "data engineer"}]` says nothing about WHICH person.

    Attaching positionally would be a guess that mislabels people the moment the model returns
    names in a different order than it found them — a wrong fact that looks exactly like a right
    one. The SPANS resolve it: a property describes the nearest PRECEDING entity of its own type.

    DELIBERATE-BREAK (applied, failed, restored): using nearest-by-distance instead of
    nearest-preceding lets "tech lead" attach forward to Marcus and swaps both roles.
    """
    text = "Dana Reyes is the tech lead. Marcus Villalobos is the data engineer."
    ents = [{"entity_type": "person", "text": "Dana Reyes", "start": 0, "end": 10,
             "confidence": 1.0, "basis": SP.BASIS_EXTRACTED},
            {"entity_type": "person", "text": "Marcus Villalobos", "start": 29, "end": 46,
             "confidence": 1.0, "basis": SP.BASIS_EXTRACTED}]
    raw = {"person": [
        {"role": {"text": "tech lead", "start": 18, "end": 27, "confidence": 0.99}},
        {"role": {"text": "data engineer", "start": 54, "end": 67, "confidence": 0.99}}]}
    SP._attach_properties(text, raw, ents)
    assert ents[0]["properties"] == {"role": "tech lead"}
    assert ents[1]["properties"] == {"role": "data engineer"}, "the roles were swapped"


def test_a_property_with_no_preceding_entity_is_dropped():
    """An orphan value is not evidence about anyone in particular. Attaching it to whatever is
    closest would invent a fact."""
    text = "The tech lead was unnamed. Dana Reyes joined later."
    ents = [{"entity_type": "person", "text": "Dana Reyes", "start": 27, "end": 37,
             "confidence": 1.0, "basis": SP.BASIS_EXTRACTED}]
    raw = {"person": [{"role": {"text": "tech lead", "start": 4, "end": 13, "confidence": 0.99}}]}
    SP._attach_properties(text, raw, ents)
    assert not ents[0].get("properties"), "a property preceding every entity was attached anyway"


def test_a_relationship_needs_BOTH_ends_to_read_as_names():
    """⚠️ A REVERSAL. Relationships were blocked from auto-accepting outright, and a user's graph showed
    the cost: 21 nodes, ZERO EDGES. A knowledge graph whose edges all need manual approval is a list
    of nouns, and the connections are the point.

    What makes it safe now is the topology's from/to enforcement, which did not exist when they
    were blocked — a relation the schema forbids never becomes a proposal. On top of that, BOTH ends
    must read as names: `Deliverables -> SOW` is two common nouns wearing a verb.
    """
    ok = {"basis": SP.BASIS_EXTRACTED, "confidence": 0.99}
    assert SP.may_auto_accept({**ok, "text": "East Harlow Ashford", "both_named": True})
    assert not SP.may_auto_accept({**ok, "text": "Deliverables SOW", "both_named": False}), \
        "an edge between two common nouns landed without a human"


def test_relations_have_their_OWN_find_threshold(monkeypatch):
    """⚠️ ONE THRESHOLD FOR BOTH SILENTLY DELETED EVERY EDGE. A user's graph: 47 nodes, ZERO edges.
    At the entity bar of 0.85 the model returned an EMPTY LIST for every relation type.

    Relations live in a different confidence range. MEASURED on one sentence:
        0.85 -> 1 relation      0.60 -> 2, both correct
        0.70 -> 1               0.50 -> 3, one wrong
                                0.30 -> 6, nonsense
    An entity at 0.85 is ordinary; a relation at 0.85 is exceptional.

    DELIBERATE-BREAK (applied, failed, restored): filtering relations at the ENTITY threshold
    returns none and fails this.
    """
    monkeypatch.delenv(SP._SPOTTER_REL_FIND_ENV, raising=False)
    assert SP.relation_find_threshold() == 0.6
    assert SP.find_threshold() == 0.85, "the two bars have been collapsed into one again"
    monkeypatch.setenv(SP._SPOTTER_REL_FIND_ENV, "0.4")
    assert SP.relation_find_threshold() == 0.4


def test_each_half_is_filtered_at_its_own_bar(monkeypatch):
    """One forward pass at the LOWER bar, then each half filtered at its own — running the model
    twice to reproduce a filter that is free afterwards would double the cost of every ingest."""
    text = "Dana Reyes works on Project Bluefin."
    strong = _span(text, "Dana Reyes", conf=0.99)
    weak = _span(text, "Project Bluefin", conf=0.70)     # below the 0.85 entity bar
    _use(monkeypatch, {
        "entities": {"person": [strong], "project": [weak]},
        "relation_extraction": {"works_on": [{"head": strong, "tail": weak}]}})
    out = SP.extract(text, None, threshold=0.85)
    assert [e["text"] for e in out["entities"]] == ["Dana Reyes"], \
        "a below-bar entity survived the entity filter"
    # The relation's confidence is its weaker end (0.70) — above the 0.6 relation bar, so it stays.
    assert len(out["relations"]) == 1, \
        "a relation was filtered at the entity bar instead of its own"


# ── Phase 3a: typed-but-wrong endpoints, and evidence that quotes the claim ────────────────────

HARBOR = "Harbor Route Capital reported that 70% of recurring revenue comes from Meridian. More text."


def test_an_endpoint_typed_only_below_the_entity_bar_as_something_else_is_dropped(monkeypatch):
    """THE MEASURED BUG: "Harbor Route (metric) measures 70% of recurring revenue (organization)".
    The pass runs at the relation bar and entities are cut at the entity bar, so a span the model
    typed `organization` at 0.7 vanished from the list the type check read, looked UNKNOWN, and
    rode through under the relation's declared type.

    DELIBERATE-BREAK (applied, failed, restored): typing endpoints against `ents` (the accepted
    entities) instead of `_all_typed_spans(raw)` — the mistyped edge survived."""
    org = _span(HARBOR, "Harbor Route Capital", conf=0.7)          # below the 0.85 entity bar
    head = _span(HARBOR, "Harbor Route Capital", conf=0.9)
    tail = _span(HARBOR, "70% of recurring revenue", conf=0.9)
    _use(monkeypatch, {"entities": {"organization": [org]},
                       "relation_extraction": {"measures": [{"head": head, "tail": tail}]}})
    out = SP.extract(HARBOR, None, threshold=0.85,
                     endpoints={"measures": ("metric", "organization")})
    assert out["entities"] == []            # not accepted as an entity...
    assert out["relations"] == []           # ...but its type still says the edge is wrong


def test_an_endpoint_inside_a_longer_span_of_another_type_is_typed_by_it(monkeypatch):
    """Exact-offset typing missed containment: head "Harbor Route" inside an `organization` span
    "Harbor Route Capital" read as unknown. DELIBERATE-BREAK (applied, failed, restored):
    `_endpoint_types` matching equal spans only — the edge survived."""
    org = _span(HARBOR, "Harbor Route Capital", conf=0.95)
    head = _span(HARBOR, "Harbor Route", conf=0.9)
    tail = _span(HARBOR, "Meridian", conf=0.9)
    _use(monkeypatch, {"entities": {"organization": [org]},
                       "relation_extraction": {"measures": [{"head": head, "tail": tail}]}})
    out = SP.extract(HARBOR, None, endpoints={"measures": ("metric", "organization")})
    assert out["relations"] == []


def test_an_endpoint_the_model_also_typed_as_the_declared_type_is_kept(monkeypatch):
    """Typed-but-wrong means NO reading matches. A span read as both the declared type and another
    one is ambiguous, not wrong — the edge stays and the reviewer sees it."""
    both = _span(TEXT, "Ridgeline Analytics", conf=0.9)
    head = _span(TEXT, "Project Bluefin", conf=0.9)
    _use(monkeypatch, {"entities": {"organization": [dict(both)], "technology": [dict(both)]},
                       "relation_extraction": {"owned_by": [{"head": head, "tail": both}]}})
    out = SP.extract(TEXT, None, endpoints={"owned_by": ("project", "organization")})
    assert [r["rel_key"] for r in out["relations"]] == ["owned_by"]


def test_relationship_evidence_quotes_the_sentence_not_the_subject_name():
    """A relation's citation used to be the HEAD's span — the subject's name alone, which proves
    nothing about the relation. It must quote the sentence stating it, shifted into document
    offsets like every other span.

    DELIBERATE-BREAK (applied, failed, restored): `_relation_evidence` returning the head's span —
    the quote was "Daniel Ferreira"."""
    body = "Intro line.\n\nDaniel Ferreira is the CFO of Harbor Analytics. Other things follow."
    chunk_start = body.index("Daniel")
    ctext = body[chunk_start:]
    h = ctext.index("Daniel Ferreira")
    t = ctext.index("Harbor Analytics")
    found = {"entities": [], "relations": [{
        "rel_key": "works_at", "from_type": "person", "to_type": "organization",
        "head": {"text": "Daniel Ferreira", "start": h, "end": h + 15, "confidence": 0.9},
        "tail": {"text": "Harbor Analytics", "start": t, "end": t + 16, "confidence": 0.9},
        "confidence": 0.9, "basis": SP.BASIS_EXTRACTED}]}
    (p,) = SP.to_proposals("d", {"chunk_id": "c", "char_start": chunk_start, "text": ctext}, found)
    ev = p["evidence"][0]
    assert body[ev["char_start"]:ev["char_end"]] == "Daniel Ferreira is the CFO of Harbor Analytics."


def test_a_run_on_sentence_falls_back_to_the_span_covering_both_endpoints():
    text = "A " + "very " * 200 + "long clause where Dana Reyes met Ridgeline Analytics " + "x " * 200
    a, b = SP._sentence_span(text, text.index("Dana"), text.index("Analytics") + 9)
    assert text[a:b] == "Dana Reyes met Ridgeline Analytics"


def test_endpoints_far_apart_cite_each_sentence_and_never_auto_accept():
    """Measured on the real model: `works_at Daniel Ferreira -> Meridian Freight`, head in the last
    paragraph, tail in the title — the "sentence" covering both was the whole transcript. Each
    endpoint's own sentence is cited instead, and the finding is marked so it cannot auto-accept.

    DELIBERATE-BREAK (applied, failed, restored): returning the minimal covering span — one
    660-character "quote" and an auto-acceptable edge."""
    ctext = ("Call with Meridian Freight.\n\n" + "Filler sentence here. " * 30
             + "\n\nInvoices go to Daniel Ferreira.")
    t, h = ctext.index("Meridian Freight"), ctext.index("Daniel Ferreira")
    found = {"entities": [], "relations": [{
        "rel_key": "works_at", "from_type": "person", "to_type": "organization",
        "head": {"text": "Daniel Ferreira", "start": h, "end": h + 15, "confidence": 0.99},
        "tail": {"text": "Meridian Freight", "start": t, "end": t + 16, "confidence": 0.99},
        "confidence": 0.99, "basis": SP.BASIS_EXTRACTED}]}
    # CG 2.8 (canongraph/relcues.py): no single clause states it, so it is not filed at all —
    # it used to be filed with each endpoint's sentence and marked never-auto-accept
    counts = {}
    assert SP.to_proposals("d", {"chunk_id": "c", "char_start": 0, "text": ctext}, found,
                           counts=counts) == []
    assert counts == {"relation: across a line, cell or sentence": 1}
    # with the walls off, the old behaviour stands
    import os
    os.environ["CG_REL_CUES"] = "off"
    try:
        (p,) = SP.to_proposals("d", {"chunk_id": "c", "char_start": 0, "text": ctext}, found)
    finally:
        del os.environ["CG_REL_CUES"]
    quotes = [ctext[e["char_start"]:e["char_end"]] for e in p["evidence"]]
    assert quotes == ["Call with Meridian Freight.", "Invoices go to Daniel Ferreira."]
    assert p["_competing"] and not SP.may_auto_accept(
        {"basis": p["_basis"], "confidence": 0.99, "competing_types": p["_competing"]})


def test_properties_are_read_per_paragraph_and_stay_in_their_paragraph(monkeypatch):
    """Real model, real transcript: `role` for Daniel Ferreira scored 0.634 over the whole chunk
    and 0.998 over its paragraph. The fake reproduces that dilution (a long text scores low), and
    also checks a role cannot attach to a person named in an EARLIER paragraph.

    DELIBERATE-BREAK (applied, failed, restored): `_properties_by_paragraph` making one pass over
    the whole text — the role scored under the bar and was lost."""
    text = ("Elena Brandt interviewed the customer.\n\n"
            "Invoices are handled by Daniel Ferreira, the Chief Operating Officer.")

    class Dilute(FakeModel):
        def extract(self, t, schema, **kw):
            self.calls += 1
            if schema == "props":
                if "Chief Operating Officer" not in t:
                    return {}
                conf = 0.99 if len(t) < 90 else 0.6
                if conf < kw.get("threshold", 0.5):      # the real model filters at the bar
                    return {"person": []}
                return {"person": [{"role": _span(t, "Chief Operating Officer", conf)}]}
            return {"entities": {"person": [_span(t, "Elena Brandt"), _span(t, "Daniel Ferreira")]}}

    m = Dilute({})
    monkeypatch.setattr(SP, "model", lambda: m)
    ents = {e["text"]: e for e in SP.extract(text, "ents", threshold=0.85,
                                              property_schema="props")["entities"]}
    assert ents["Daniel Ferreira"].get("properties") == {"role": "Chief Operating Officer"}
    assert "properties" not in ents["Elena Brandt"]

    # A value whose paragraph names nobody BEFORE it is an orphan there — it must not drift back
    # onto the person named a paragraph earlier. DELIBERATE-BREAK (applied, failed, restored):
    # attaching against every entity in the chunk — Elena Brandt became the COO.
    text2 = ("Elena Brandt interviewed the customer.\n\n"
             "The Chief Operating Officer is Daniel Ferreira.")
    ents2 = {e["text"]: e for e in SP.extract(text2, "ents", threshold=0.85,
                                               property_schema="props")["entities"]}
    assert "properties" not in ents2["Elena Brandt"]
