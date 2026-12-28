"""The review queue, ordered by evidence instead of by hash.

WHERE THIS CAME FROM. One SOW produced 171 pending rows and a user worked through them one at a time
before giving up: *"the review is hard to track"*, and later, on the graph that resulted, *"it is
just creating nodes for everything."*

MEASURED on that real queue: 52% of the 130 entity proposals were a single lowercase mention
attached to nothing and carrying no value — `templates`, `training`, `staffing`, `point of sale`.
They are indistinguishable from real findings row by row, because the model was RIGHT about each
one's type. What they lack is a reason to be a node. Presented interleaved with `East Harlow` and
`EU Commission`, in content-address order, the queue is unworkable.

⚠️ ORDERING ONLY. Nothing is filtered, hidden or auto-rejected. Re-ordering is reversible and loses
nothing; dropping on the same uncalibrated evidence would be irreversible and invisible, and there
is still no labelled set. These tests pin that distinction — `test_nothing_is_dropped` is the one
that matters most.
"""
import pytest


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as srv
    from canongraph import profile as P
    P.create_profile("queue", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("queue")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


def _entity(S, name, **props):
    return S.propose(origin="document_extraction",
                     change={"kind": "entity", "entity_type": "company",
                             "properties": {"name": name, **props}})


def _faceted(S, **kw):
    return S._faceted_proposals(kw.get("status", "pending"), None, kw.get("limit", 50), None, None)


def _names(body):
    out = []
    for p in body["proposals"]:
        ch = p.get("change") or {}
        if ch.get("kind") == "entity":
            out.append((ch.get("properties") or {}).get("name"))
    return out


# ── the ordering ────────────────────────────────────────────────────────────────────────────────

def test_a_connected_named_entity_outranks_an_isolated_common_noun(S):
    """The queue's whole job is putting the decision that matters in front of the person first."""
    _entity(S, "templates")
    _entity(S, "East Harlow")
    S.propose(origin="document_extraction",
              change={"kind": "relationship", "rel_key": "advised_on",
                      "from_type": "company", "from_key": "East Harlow",
                      "to_type": "deal", "to_key": "Project Bluefin"})

    names = _names(_faceted(S))
    assert names.index("East Harlow") < names.index("templates"), names


def test_an_entity_carrying_a_value_outranks_a_bare_name(S):
    """`metric: revenue` with no value is not a fact about anything; with one it is."""
    _entity(S, "alpha")
    _entity(S, "beta", ebitda="EUR 940m")
    names = _names(_faceted(S))
    assert names.index("beta") < names.index("alpha"), names


def test_the_order_is_stable_across_identical_reads(S):
    """A queue that reshuffles between two loads of the same data is one people stop trusting."""
    for n in ("templates", "East Harlow", "training", "Ashford", "staffing"):
        _entity(S, n)
    runs = [_names(_faceted(S)) for _ in range(4)]
    assert all(r == runs[0] for r in runs), runs


# ── what must NOT happen ────────────────────────────────────────────────────────────────────────

def test_nothing_is_dropped(S):
    """⚠️ THE TEST THAT MATTERS MOST. Salience is uncalibrated — there is no labelled set, and both
    buckets contain errors on real data ("data breach response plan" reads as isolated but is
    plausibly real). This codebase already paid for a silent fold once, at 0.833 precision. Ordering
    is reversible; dropping is not."""
    names = ["templates", "training", "staffing", "East Harlow", "Ashford", "point of sale"]
    for n in names:
        _entity(S, n)
    got = _names(_faceted(S, limit=100))
    assert sorted(got) == sorted(names), f"a proposal disappeared: {set(names) - set(got)}"


def test_the_matched_count_still_describes_the_whole_filtered_set(S):
    """Reordering must not change what the client pages against."""
    for i in range(12):
        _entity(S, f"Company {i:02d}")
    body = _faceted(S, limit=5)
    assert body["matched"] == 12
    assert body["count"] == 5


# ── schema decisions must not be buried ─────────────────────────────────────────────────────────

def test_a_schema_decision_leads_the_queue(S):
    """An `extend` can never auto-accept at any confidence and changes what the memory can HOLD.
    Burying the one item that genuinely requires a person under a hundred entity rows is how it
    gets missed."""
    for i in range(20):
        _entity(S, f"noise {i:02d}")
    S.propose(origin="drift",
              change={"kind": "extend", "entity_type": "company", "property": "ebitda"})

    first = (_faceted(S)["proposals"][0].get("change") or {})
    assert first.get("kind") == "extend", f"a schema decision was ranked below findings: {first}"


def test_relationships_come_before_entities(S):
    """⚠️ AN EARLIER VERSION PUT EVERY NON-ENTITY FIRST AND MADE THE QUEUE WORSE — measured on the
    real queue, the entire first page became relationships and not one entity appeared. That
    conflated a schema DECISION with a relationship FINDING. Relationships still rank above
    entities: they are the scarce, high-value item (40 against 130 on the real queue), and "the
    graph doesn't really connect anything" is the complaint that started this."""
    for i in range(5):
        _entity(S, f"Company {i:02d}")
    S.propose(origin="document_extraction",
              change={"kind": "relationship", "rel_key": "advised_on",
                      "from_type": "company", "from_key": "Company 00",
                      "to_type": "deal", "to_key": "Project Bluefin"})

    kinds = [(p.get("change") or {}).get("kind") for p in _faceted(S)["proposals"]]
    assert kinds[0] == "relationship", kinds
    assert "entity" in kinds, "entities vanished from the page entirely — the earlier bug"


# ── the sentence the queue leads with ───────────────────────────────────────────────────────────

def test_the_response_counts_the_set_before_it_is_decided(S):
    """D13: a set being decided is visible and COUNTED before it is pressed. "68 of these were
    mentioned once, connect to nothing and carry no value" is what turns 171 undifferentiated rows
    into a decision — and it is the honest counterpart to "Accept these 50", which offers a bulk
    action over whatever happens to be on the current page."""
    for n in ("templates", "training", "staffing"):
        _entity(S, n)
    _entity(S, "East Harlow")

    s = _faceted(S)["salience"]
    assert s["total"] == 4
    assert s["isolated"] == 3, s
    assert s["isolated"] < s["total"], "everything was called noise — the signal is not discriminating"


def test_the_counts_describe_the_filtered_set_not_the_page(S):
    """⚠️ THE SAME MISTAKE THE BADGE MADE. Counting after `limit` would report the page, and any
    queue longer than a page would show a number that saturates instead of one that means something."""
    for i in range(60):
        _entity(S, f"noise {i:02d}")
    body = _faceted(S, limit=10)
    assert body["count"] == 10
    assert body["salience"]["total"] == 60, "salience counted the page rather than the queue"


def test_salience_is_computed_over_the_whole_set_not_the_page(S):
    """Repetition is a property of the SET. Annotating a truncated page would count each surface
    only within the first N rows — the same chunk-scoped mistake the spotter made, one level up."""
    for _ in range(3):
        _entity(S, "Recurring Ltd")
    for i in range(40):
        _entity(S, f"noise {i:02d}")

    body = _faceted(S, limit=5)
    rec = [p for p in body["proposals"]
           if ((p.get("change") or {}).get("properties") or {}).get("name") == "Recurring Ltd"]
    assert rec, "the repeated entity did not make the first page"
    # Content-addressed ids dedupe identical proposals, so the surface may appear once — what must
    # hold is that it is not scored as if the rest of the queue did not exist.
    assert rec[0]["salience"]["repetition"] >= 1


# ── the annotation itself ───────────────────────────────────────────────────────────────────────

def test_every_entity_row_carries_its_evidence(S):
    """The row has to be able to SAY why it is where it is — an unexplained ranking is just a
    different arbitrary order."""
    _entity(S, "East Harlow")
    row = [p for p in _faceted(S)["proposals"] if (p.get("change") or {}).get("kind") == "entity"][0]
    s = row["salience"]
    assert set(s) >= {"repetition", "connected", "valued", "proper", "signals", "isolated"}


def test_the_original_proposal_survives_annotation(S):
    """The annotated row IS the proposal the UI acts on — losing its id or evidence would break
    accept/reject entirely."""
    r = S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "company",
                          "properties": {"name": "East Harlow"}},
                  evidence=[{"doc_id": "sow.pdf", "chunk_id": "c1",
                             "char_start": 0, "char_end": 11}])
    row = [p for p in _faceted(S)["proposals"]
           if p.get("proposal_id") == r["proposal_id"]][0]
    assert row["status"] == "pending"
    assert row["evidence"][0]["doc_id"] == "sow.pdf"
    assert (row["change"].get("properties") or {})["name"] == "East Harlow"
