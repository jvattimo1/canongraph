"""ADD · UPDATE · CONFLICT · NOOP — what a candidate MEANS relative to what is already known.

WHERE THIS CAME FROM. A user: *"entity, conflict resolution, contradictory statements, etc. are tracked
as things are uploaded (e.g., upload a call transcript and it raises conflicting information in a
previously uploaded doc)."*

⚠️ THE PIPELINE ONLY KNEW ONE VERB, AND IT WAS `ADD`. A document restating a known fact produced a
proposal anyway; one refining a fact produced a competitor; one contradicting a fact produced a
duplicate rather than a correction. Every threshold tuned in this codebase was an attempt to shrink
the queue by extracting LESS — the actual fix is to extract the same amount and decide better.

⚠️ WHAT CONTENT-ADDRESSING ALREADY COVERS, AND WHAT IT DOES NOT. MEASURED: re-proposing an IDENTICAL
(origin, change) dedupes to the same row and the queue does not grow — so reconcile adds nothing
there. The same fact arriving from a DIFFERENT document or pass hashes differently and becomes a
fresh row asking a human about something the graph already asserts. That is the multi-document case,
which is where a data room lands, and it is the gap this closes.

⚠️ AND IT ANNOTATES RATHER THAN SUPPRESSES, for a correctness reason and not out of caution.
Dropping a NOOP would discard the second document's citation, and `_facts_from_document` relies on
exactly those citations to decide whether removing a document should RETRACT a fact or merely remove
one of its sources. Suppressing would make `forget_document` retract facts that a second, still
present document supports.
"""
import pytest

from canongraph.reconcile import ADD, CONFLICT, NOOP, UPDATE, decide, summarize


def E(etype="organization", **props):
    return {"kind": "entity", "entity_type": etype, "entity_key": props.get("name"),
            "properties": props}


# ── the four verbs ──────────────────────────────────────────────────────────────────────────────

def test_an_unknown_entity_is_new():
    assert decide(E(name="VELCO"), None)["verb"] == ADD


def test_a_restatement_of_something_known_is_a_noop():
    """⚠️ THE VERB THAT COLLAPSES THE QUEUE. Not a higher threshold — a restatement is not wrong and
    not new, and it does not need a human."""
    got = decide(E(name="VELCO", kind="parking operator"),
                 {"name": "VELCO", "kind": "parking operator"})
    assert got["verb"] == NOOP
    assert "already known" in got["reason"]


def test_a_new_property_on_a_known_entity_enriches_rather_than_competes():
    got = decide(E(name="VELCO", headquarters="Stuttgart"), {"name": "VELCO"})
    assert got["verb"] == UPDATE
    assert got["new_properties"] == {"headquarters": "Stuttgart"}
    assert "headquarters" in got["reason"]


def test_a_differing_single_valued_property_is_a_disagreement():
    """A user's scenario exactly: a later document says something incompatible with an earlier one."""
    got = decide(E(name="VELCO", headquarters="Munich"),
                 {"name": "VELCO", "headquarters": "Stuttgart"},
                 single_valued={"headquarters"})
    assert got["verb"] == CONFLICT
    assert got["conflicts"]["headquarters"] == {"known": "Stuttgart", "incoming": "Munich"}


def test_both_sides_of_a_disagreement_are_reported():
    """`contradictions` returns both sides so a human can resolve it and neither is silently
    dropped. A reconcile that reported only "conflict" would be strictly less useful than the tool
    that already exists for facts in the graph."""
    got = decide(E(name="VELCO", headquarters="Munich"),
                 {"name": "VELCO", "headquarters": "Stuttgart"},
                 single_valued={"headquarters"})
    c = got["conflicts"]["headquarters"]
    assert c["known"] and c["incoming"], "one side of the disagreement was dropped"


def test_a_conflict_does_not_swallow_the_new_information_riding_with_it():
    """A transcript that both corrects a status AND adds a summary carries two things. Reporting
    only the conflict loses the summary, and re-proposing it later would look like a new finding."""
    got = decide(E("workstream", name="AI disruption", status="closed", summary="wrapped in Nov"),
                 {"name": "AI disruption", "status": "active"},
                 single_valued={"status"})
    assert got["verb"] == CONFLICT
    assert got["new_properties"] == {"summary": "wrapped in Nov"}


# ── what is NOT a disagreement ──────────────────────────────────────────────────────────────────

def test_a_differing_multi_valued_property_is_an_addition_not_a_conflict():
    """⚠️ `single_valued` IS OPT-IN AND STAYS OPT-IN. A company has many `sector` tags and exactly
    one `headquarters`, and nothing in the data says which is which — guessing produces a firehose of
    false alarms on genuinely multi-valued properties. The same call `contradictions` already made."""
    got = decide(E(name="VELCO", sector="mobility"), {"name": "VELCO", "sector": "parking"})
    assert got["verb"] == UPDATE, "a second legitimate value was reported as a contradiction"


def test_with_no_topology_annotations_nothing_is_a_conflict():
    """The safe direction: UPDATE where it would otherwise be CONFLICT."""
    got = decide(E(name="VELCO", headquarters="Munich"),
                 {"name": "VELCO", "headquarters": "Stuttgart"}, single_valued=None)
    assert got["verb"] == UPDATE


@pytest.mark.parametrize("known_v,incoming_v", [
    ("Boston", "  boston "), ("Boston", "Boston"), (1, 1.0), ("EUR 940m", "eur 940m"),
])
def test_a_formatting_difference_is_not_a_disagreement(known_v, incoming_v):
    """⚠️ SHARED WITH `contradictions` BY IMPORT, NOT REIMPLEMENTED. Two subsystems disagreeing about
    what "the same value" MEANS would be worse than one private import: this module would flag a
    conflict the contradictions surface then declined to report, or the reverse."""
    got = decide(E(name="X", hq=incoming_v), {"name": "X", "hq": known_v}, single_valued={"hq"})
    assert got["verb"] == NOOP, f"{incoming_v!r} vs {known_v!r} was called a disagreement"


def test_an_empty_incoming_value_asserts_nothing():
    """A cleared or blank field is not a claim, so it is neither an update nor a conflict."""
    for empty in ("", "   ", None):
        got = decide(E(name="VELCO", headquarters=empty),
                     {"name": "VELCO", "headquarters": "Stuttgart"}, single_valued={"headquarters"})
        assert got["verb"] == NOOP, f"{empty!r} was treated as an assertion"


def test_the_name_alone_never_counts_as_new_information():
    """⚠️ IDENTITY IS NOT AN ASSERTION ABOUT THE ENTITY — it is how the entity was FOUND. Counting
    `name` as a property would make every restatement of a known entity look like an enrichment,
    which is precisely the noise this exists to remove."""
    assert decide(E(name="VELCO"), {"name": "VELCO"})["verb"] == NOOP


def test_a_known_entity_whose_stored_properties_omit_the_name_is_still_known():
    """⚠️ THE CASE THAT MAKES THE IDENTITY FILTER LOAD-BEARING, and it was found by MUTATION rather
    than by reading: deleting `_IDENTITY_FIELDS` broke nothing, because when both sides carry the
    same `name` the values simply agree and the verb is NOOP either way.

    The filter only shows its worth when the stored side does NOT carry `name` — an entity
    materialised as a relationship endpoint, or any future write path that records identity in the
    natural key alone. Without the filter, reconcile reports UPDATE with the reason "adds name" about
    an entity that is already identified BY that name, which is both wrong and unintelligible.

    Pinned defensively: it costs one assertion and it removes a class of nonsense, whereas relying on
    every write path to always duplicate identity into properties is an assumption nothing enforces.
    """
    got = decide(E(name="VELCO"), {})
    assert got["verb"] == NOOP, f"reported {got['verb']} ({got.get('reason')}) for a known entity"


# ── kinds that are decisions, not observations ──────────────────────────────────────────────────

@pytest.mark.parametrize("kind", ["merge", "alias", "extend", "drift"])
def test_a_schema_or_identity_decision_is_never_reconciled_away(kind):
    """⚠️ AN `extend` THAT GOT NOOP'd WOULD SILENTLY DROP A SCHEMA CHANGE. These are decisions about
    what the memory can HOLD or about identity itself — reconciling them against entity properties
    is a category error."""
    got = decide({"kind": kind, "entity_type": "company", "property": "ebitda"}, None)
    assert got["verb"] == ADD


def test_a_relationship_already_in_the_graph_is_a_noop():
    rel = {"kind": "relationship", "rel_key": "advised_on",
           "from_type": "company", "from_key": "A", "to_type": "deal", "to_key": "B"}
    assert decide(rel, {"exists": True})["verb"] == NOOP
    assert decide(rel, None)["verb"] == ADD


# ── the report ──────────────────────────────────────────────────────────────────────────────────

def test_summarize_gives_the_account_of_what_a_document_did():
    """"12 new, 3 enriched, 1 disagreement, 154 already known" is the honest account of an upload —
    and the number a user was never shown next to a 171-row queue."""
    got = summarize([{"verb": ADD}, {"verb": ADD}, {"verb": NOOP},
                     {"verb": UPDATE}, {"verb": CONFLICT}, {"verb": None}, None])
    assert got == {ADD: 2, NOOP: 1, UPDATE: 1, CONFLICT: 1}


def test_summarize_of_nothing_is_zeroes_not_an_error():
    assert summarize([]) == {NOOP: 0, UPDATE: 0, CONFLICT: 0, ADD: 0}


def test_an_initialism_is_the_same_value_not_a_conflict():
    """Measured on the real e2e corpus: "CEO" (board minutes) vs "Chief Executive Officer"
    (management overview) flagged a CONFLICT on every executive and buried the one real
    disagreement. DELIBERATE-BREAK (applied, failed, restored): `values_agree` without the
    initialism rule — the first assertion reported CONFLICT."""
    from canongraph import reconcile as R
    known = {"name": "Maya Okonkwo", "role": "CEO"}
    same = R.decide({"kind": "entity", "entity_type": "person",
                     "properties": {"name": "Maya Okonkwo", "role": "Chief Executive Officer"}},
                    known, single_valued={"role"})
    assert same["verb"] == R.NOOP
    differ = R.decide({"kind": "entity", "entity_type": "person",
                       "properties": {"name": "Maya Okonkwo", "role": "Chief Operating Officer"}},
                      known, single_valued={"role"})
    assert differ["verb"] == R.CONFLICT
    # narrow on purpose: lower-case or partial initials are NOT agreement
    from canongraph.contradictions import values_agree
    assert not values_agree("ceo", "Chief Executive Officer")
    assert not values_agree("CE", "Chief Executive Officer")
    assert values_agree("CFO", "chief financial officer")
