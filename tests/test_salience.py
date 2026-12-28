"""Does this deserve a node? — the question nothing in the pipeline was asking.

WHERE THIS CAME FROM. A user, on a graph built from a real SOW: *"the graph also doesn't really connect
anything and creates a lot of nodes"* and *"it is just creating nodes for everything vs.
relationships or properties."*

⚠️ THE MODEL WAS NOT WRONG, WHICH IS WHY FIVE ROUNDS OF THRESHOLD TUNING DID NOTHING. `person:
personnel` arrived at 0.99 and "personnel" IS a personhood word; `metric: revenue` is genuinely a
metric word. Confidence answers "is this span an X?" and answered correctly every time. Salience
answers "does this X deserve a node?" and was never asked. Two different axes — no movement along
the first can substitute for the second.

MEASURED ON THE REAL 171-ROW QUEUE from a real diligence SOW (130 entity proposals, 40 relationships):

    isolated (1 mention, no edge, no value, lowercase)   68   52%
    connected to something                               14
    carrying any property beyond a name                   1
    repeated across the document                         15

  the isolated bucket:  staffing · production · security posture · integrations · cybersecurity ·
                        point of sale · identification · decisions · templates · training
  the kept bucket:      SOW · East Harlow · EU Commission · PCI DSS Compliance · ACH · eCommerce ·
                        Occupancy and Capacity Management

⚠️ BOTH BUCKETS CONTAIN ERRORS, AND THAT IS THE ARGUMENT FOR ANNOTATING RATHER THAN DROPPING.
"data breach response plan" is isolated but plausibly a real thing; "elease" survives and is a
truncation artifact. There is no labelled set, so there is no threshold anyone can defend — and this
codebase already learned that lesson once, when the spotter's confident duplicate-fold measured
0.833 precision and shipped OFF.
"""
import pytest

from canongraph.salience import (annotate, document_repetition, looks_like_a_quantity, rank_key,
                                 related_surfaces, signals, summarize)


def _e(text, **props):
    return {"text": text, "properties": {"name": text, **props}}


# ── repetition is a property of the DOCUMENT, not of a chunk ────────────────────────────────────

def test_repetition_counts_across_the_whole_document():
    """⚠️ THE SCOPE IS THE FIX. Extraction runs chunk by chunk, so everything the pipeline knew about
    recurrence was within ONE chunk — a term appearing once per chunk across forty chunks looked
    exactly like a term mentioned once. That is the difference between the subject of a document and
    a word in it, and it was invisible."""
    rep = document_repetition([_e("VELCO"), _e("templates"), _e("VELCO"), _e("VELCO")])
    assert rep["velco"] == 3
    assert rep["templates"] == 1


def test_repetition_folds_case_and_whitespace_but_not_distinct_names():
    rep = document_repetition([_e("VELCO"), _e("Velco"), _e("  VELCO  ")])
    assert rep["velco"] == 3, "the same name in different case counted as different things"

    # Interior punctuation is NOT stripped: folding it would merge AT&T into ATT.
    rep2 = document_repetition([_e("AT&T"), _e("ATT")])
    assert len(rep2) == 2, "two distinct names were folded together"


# ── connectedness ───────────────────────────────────────────────────────────────────────────────

def test_related_surfaces_reads_both_endpoint_shapes():
    """⚠️ A relation may carry endpoint TEXT or endpoint KEY depending on whether it resolved yet.
    Reading only one shape would silently miss half the edges — and would therefore under-rate
    exactly the entities that are most embedded in the graph, which is the opposite of the job."""
    rels = [{"from": "VELCO", "to_key": "Flow Next"},
            {"from_text": "Marisa", "to": {"name": "East Harlow"}}]
    got = related_surfaces(rels)
    assert {"velco", "flow next", "marisa", "east harlow"} <= got


def test_a_thing_that_relates_to_nothing_is_marked_unconnected():
    rep = document_repetition([_e("VELCO"), _e("templates")])
    rel = related_surfaces([{"from": "VELCO", "to": "Flow Next"}])
    assert signals(_e("VELCO"), rep, rel)["connected"] is True
    assert signals(_e("templates"), rep, rel)["connected"] is False


# ── carrying a value ────────────────────────────────────────────────────────────────────────────

def test_a_name_alone_is_not_a_value():
    """`name` is excluded because every entity has one by construction — counting it would make the
    signal fire for everything and therefore mean nothing."""
    rep, rel = {}, set()
    assert signals(_e("revenue"), rep, rel)["valued"] is False
    assert signals(_e("revenue", value="EUR 940m"), rep, rel)["valued"] is True


def test_an_empty_property_does_not_count_as_a_value():
    rep, rel = {}, set()
    assert signals(_e("revenue", value=""), rep, rel)["valued"] is False
    assert signals(_e("revenue", value="   "), rep, rel)["valued"] is False
    assert signals(_e("revenue", value=None), rep, rel)["valued"] is False


# ── a value that lost its subject ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text", [
    "16 million registered users", "240 basis points", "€940m", "3.5% churn", "12,000 spaces",
])
def test_a_span_that_leads_with_a_number_is_a_value_not_a_thing(text):
    """The clearest instance of the shape problem: the document states the measure and the number in
    one breath, and a span extractor returns the whole phrase because that is what it does."""
    assert looks_like_a_quantity(text) is True


@pytest.mark.parametrize("text", [
    # ⚠️ EVERY COMPANY HERE WAS A REAL FALSE POSITIVE, caught by this test across two attempts.
    # v1 ("leads with a number") flagged 3M. v2 ("number with content after it") still flagged
    # 7-Eleven, 23andMe and 3i Group. Down-ranking the target company of a diligence graph is the
    # exact damage salience is meant to prevent, so these stay pinned by name.
    "3M", "7-Eleven", "23andMe", "3i Group",
    "Q4 2026", "1,200", "VELCO", "Flow Next", "EU Commission", "PCI DSS Compliance",
])
def test_a_name_that_merely_contains_a_digit_is_not_a_quantity(text):
    """A measurement puts a SPACE between its number and its subject; a name runs them together."""
    assert looks_like_a_quantity(text) is False


# ── the composite ───────────────────────────────────────────────────────────────────────────────

def test_signals_are_counted_not_weighted():
    """⚠️ NO INVENTED COEFFICIENTS. The obvious move is `0.4*repetition + 0.3*connected + …`, and
    those numbers would be fabricated — this project has already produced five rounds of values
    chosen from screenshots, and a weighted sum would be a sixth wearing a formula. "How many
    independent signals agree" is a statement about evidence and needs no calibration."""
    rep = document_repetition([_e("VELCO"), _e("VELCO")])
    rel = related_surfaces([{"from": "VELCO", "to": "Flow"}])
    s = signals(_e("VELCO", role="target"), rep, rel)
    assert s["signals"] == 4, s      # repeated + connected + valued + proper
    assert isinstance(s["signals"], int), "a float here means someone introduced weights"


def test_isolated_is_the_combination_actually_observed_to_be_junk():
    """Mentioned once, attached to nothing, carrying no value, not a name. Every example a user
    flagged — "Template", "training", bare "revenue" — satisfies all four."""
    rep = document_repetition([_e("templates")])
    assert signals(_e("templates"), rep, set())["isolated"] is True


def test_a_capitalised_span_is_never_isolated():
    """⚠️ THE CONSERVATISM THAT MAKES THIS SAFE TO ACT ON. Verified against the real queue: of 68
    isolated rows, ZERO were capitalised. A proper noun mentioned once still reads as a real thing,
    so the signal declines to judge it."""
    rep = document_repetition([_e("Ashford")])
    assert signals(_e("Ashford"), rep, set())["isolated"] is False


@pytest.mark.parametrize("saving", ["repetition", "connected", "valued"])
def test_any_single_positive_signal_rescues_a_lowercase_span(saving):
    """A lowercase common noun that recurs, or connects, or carries a value is not noise — and a
    `theme` legitimately named "cybersecurity" is exactly the case that must survive."""
    item = _e("cybersecurity")
    rep, rel = {"cybersecurity": 1}, set()
    if saving == "repetition":
        rep = {"cybersecurity": 4}
    elif saving == "connected":
        rel = {"cybersecurity"}
    else:
        item = _e("cybersecurity", summary="a recurring theme")
    assert signals(item, rep, rel)["isolated"] is False


def test_a_quantity_is_isolated_even_when_other_signals_fire():
    """"16 million registered users" repeated three times is still a value that lost its subject, not
    a thing worth a node. Repetition cannot rescue a span that is structurally the wrong shape."""
    rep = {"16 million registered users": 3}
    s = signals(_e("16 million registered users"), rep, {"16 million registered users"})
    assert s["isolated"] is True, "repetition and connectedness overrode the shape test"


# ── ordering ────────────────────────────────────────────────────────────────────────────────────

def test_ranking_puts_the_best_evidenced_findings_first():
    """⚠️ ORDERING IS THE SAFE USE OF AN UNCALIBRATED SIGNAL — that is why it exists before any gate.
    Re-ordering loses nothing: every row is still there and still decidable, and being wrong costs a
    reader a few seconds. Dropping on the same evidence would be irreversible and invisible."""
    ents = [_e("templates"), _e("VELCO"), _e("VELCO"), _e("revenue", value="EUR 940m")]
    ann = annotate(ents, [{"from": "VELCO", "to": "Flow"}])
    ann.sort(key=rank_key)
    assert ann[0]["text"] == "VELCO"
    assert ann[-1]["text"] == "templates", [a["text"] for a in ann]


def test_the_order_is_total_and_stable():
    """A queue that reshuffles between two loads of identical data is one people stop trusting."""
    ents = [_e("b"), _e("a"), _e("c"), _e("a")]
    runs = [[x["text"] for x in sorted(annotate(ents, []), key=rank_key)] for _ in range(5)]
    assert all(r == runs[0] for r in runs)


def test_annotate_does_not_drop_anything():
    """⚠️ THE STANDING LESSON. The spotter's confident duplicate-fold measured 0.833 precision and
    ships OFF; a silent drop of a real thing is invisible and unrecoverable, while a bad row in a
    queue is neither. Both salience buckets contain errors on real data, which is the whole argument."""
    ents = [_e(t) for t in ("templates", "VELCO", "training", "revenue", "East Harlow")]
    ann = annotate(ents, [])
    assert len(ann) == len(ents)
    assert {a["text"] for a in ann} == {e["text"] for e in ents}


def test_annotation_preserves_the_original_finding():
    """The evidence, type and confidence must survive — the annotated row IS the proposal downstream."""
    e = {"text": "VELCO", "type": "organization", "confidence": 0.97,
         "properties": {"name": "VELCO"}, "evidence": [{"doc_id": "d.pdf"}]}
    got = annotate([e], [])[0]
    assert got["type"] == "organization" and got["confidence"] == 0.97
    assert got["evidence"] == [{"doc_id": "d.pdf"}]
    assert "salience" in got


# ── the sentence a review surface leads with ────────────────────────────────────────────────────

def test_summarize_counts_the_set_before_it_is_decided():
    """D13: a set being decided is visible and COUNTED before it is pressed. "68 of 130 of these were
    mentioned once, connect to nothing and carry no value" is what turns an unreadable queue into a
    decision — and it is the honest version of "Accept these 50", which offers a bulk action over
    whatever happens to be on the current page."""
    ents = [_e("templates"), _e("training"), _e("VELCO"), _e("VELCO"),
            _e("revenue", value="EUR 940m"), _e("16 million users")]
    got = summarize(annotate(ents, [{"from": "VELCO", "to": "Flow"}]))
    assert got["total"] == 6
    assert got["isolated"] == 3          # templates, training, 16 million users
    assert got["connected"] == 2         # both VELCO rows
    assert got["valued"] == 1
    assert got["repeated"] == 2
    assert got["quantities"] == 1


def test_summarize_of_an_empty_queue_is_zeroes_not_an_error():
    assert summarize([])["total"] == 0
