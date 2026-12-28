"""CG 2.8 — prose relations need one clause and words that state them (canongraph/relcues.py).

Every name here is invented."""
import pytest
from canongraph import relcues as rc
from canongraph import spotter as sp


@pytest.fixture(autouse=True)
def _prose_relations_let_through(monkeypatch):
    """cg104 holds every relation the local model reads in prose (measured precision 0.29). These
    tests are about what happens to one that IS let through, so they turn the hold off; the hold
    itself is tested in tests/test_relcues.py."""
    monkeypatch.setenv("CG_TAGGER_RELATIONS", "auto")


def _span(text, name, nth=0):
    i = -1
    for _ in range(nth + 1):
        i = text.index(name, i + 1)
    return (i, i + len(name))


def test_clauses_cut_at_lines_cells_semicolons_and_column_gaps():
    t = "Harbor Analytics | Oslo\nNimbus Freight; Tern Labs    Kestrel Data • Brightwave"
    parts = [t[a:b].strip() for a, b in rc.clauses(t)]
    assert parts == ["Harbor Analytics", "Oslo", "Nimbus Freight", "Tern Labs", "Kestrel Data",
                     "Brightwave"]


def test_same_clause_refuses_a_slide_line_pair():
    t = "Key accounts\nNimbus Freight\nTern Labs"
    assert not rc.same_clause(t, _span(t, "Nimbus Freight"), _span(t, "Tern Labs"))
    t2 = "Nimbus Freight is a customer of Tern Labs."
    assert rc.same_clause(t2, _span(t2, "Nimbus Freight"), _span(t2, "Tern Labs"))


def test_wrong_relation_for_a_right_pair_is_unsupported():
    t = "Kestrel Data is the main competitor to Tern Labs in the region."
    h, tl = _span(t, "Kestrel Data"), _span(t, "Tern Labs")
    assert rc.check("customer_of", t, h, tl)[0] == "unsupported"
    assert rc.check("competitor_of", t, h, tl) == ("ok", None)


def test_lead_in_cue_supports_a_list():
    t = "Main rivals: Kestrel Data and Tern Labs"
    assert rc.check("competitor_of", t, _span(t, "Kestrel Data"), _span(t, "Tern Labs"))[0] == "ok"


def test_employment_cues():
    t = "Maya Okonkwo, CFO of Harbor Analytics, spoke."
    assert rc.check("works_at", t, _span(t, "Maya Okonkwo"), _span(t, "Harbor Analytics"))[0] == "ok"


def test_dataset_edges_never_come_from_prose():
    t = "The Pipeline sheet lists Nimbus Freight."
    assert rc.check("mentions", t, _span(t, "Pipeline"), _span(t, "Nimbus Freight"))[0] == \
        "unsupported"


def test_unknown_relation_keys_only_get_walls():
    t = "Nimbus Freight Tern Labs"
    assert rc.check("custom_rel", t, _span(t, "Nimbus Freight"), _span(t, "Tern Labs")) == \
        ("ok", None)


def test_off_switch(monkeypatch):
    monkeypatch.setenv("CG_REL_CUES", "off")
    t = "A Co\nB Co"
    assert rc.check("customer_of", t, (0, 4), (5, 9)) == ("ok", None)


def _rel(text, rel, a, b, ta="organization", tb="organization"):
    ha, hb = _span(text, a), _span(text, b)
    return {"rel_key": rel, "from_type": ta, "to_type": tb, "confidence": 0.9, "basis": "extracted",
            "head": {"text": a, "start": ha[0], "end": ha[1], "confidence": 0.9},
            "tail": {"text": b, "start": hb[0], "end": hb[1], "confidence": 0.9}}


def test_to_proposals_drops_cross_line_and_holds_unsupported():
    text0 = "Competitors\nKestrel Data\nTern Labs\n"
    found = {"entities": [], "relations": [
        _rel(text0, "competitor_of", "Kestrel Data", "Tern Labs"),          # lines 2/3
    ]}
    counts = {}
    out = sp.to_proposals("d1", {"chunk_id": "c1", "char_start": 0, "text": text0}, found,
                          counts=counts)
    assert out == [] and counts == {"relation: across a line, cell or sentence": 1}
    text = text0 + "Kestrel Data is the main competitor to Tern Labs."
    i = text.index("Kestrel Data is")
    j = text.index("Tern Labs.")
    r = {"rel_key": "customer_of", "from_type": "organization", "to_type": "organization",
         "confidence": 0.9, "basis": "extracted",
         "head": {"text": "Kestrel Data", "start": i, "end": i + 12, "confidence": 0.9},
         "tail": {"text": "Tern Labs", "start": j, "end": j + 9, "confidence": 0.9}}
    out = sp.to_proposals("d1", {"chunk_id": "c1", "char_start": 0, "text": text},
                          {"entities": [], "relations": [r]}, counts=counts)
    assert len(out) == 1 and out[0]["_unsupported"]
    r["rel_key"] = "competitor_of"
    out = sp.to_proposals("d1", {"chunk_id": "c1", "char_start": 0, "text": text},
                          {"entities": [], "relations": [r]})
    assert len(out) == 1 and out[0]["_unsupported"] is None


def test_policy_holds_unsupported_unless_corroborated():
    from canongraph.autonomy import policy
    f = {"change_kind": "relationship", "verified_quote": True, "name_like": True,
         "ends_exist": True, "unsupported": True}
    ok, why = policy.gates_pass(f)
    assert not ok and "do not state" in why
    assert policy.gates_pass({**f, "corroborated": True})[0]
    assert policy.gates_pass({**f, "unsupported": False})[0]


def test_patterns_do_not_pair_across_a_cell():
    from canongraph import relpatterns as rp
    t = "Maya Okonkwo | Harbor Analytics"
    ms = [rp.Mention(0, 12, "Maya Okonkwo", "person"), rp.Mention(15, 31, "Harbor Analytics",
                                                                   "organization")]
    rels = {"works_at": ("person", "organization")}
    assert rp.find_relations(t, ms, rels) == []
    t2 = "Maya Okonkwo (Harbor Analytics) joined."
    ms2 = [rp.Mention(0, 12, "Maya Okonkwo", "person"),
           rp.Mention(14, 30, "Harbor Analytics", "organization")]
    assert [r["rel_key"] for r in rp.find_relations(t2, ms2, rels)] == ["works_at"]


def test_a_denial_or_a_past_state_is_not_a_relation():
    t = "Harbor Analytics does not compete directly with Tern Labs."
    assert rc.check("competitor_of", t, _span(t, "Harbor Analytics"), _span(t, "Tern Labs"))[0] \
        == "unsupported"
    t = "Maya Okonkwo, formerly CFO of Harbor Analytics, joined us."
    assert rc.check("works_at", t, _span(t, "Maya Okonkwo"), _span(t, "Harbor Analytics"))[0] \
        == "unsupported"


def test_a_team_lead_cell_is_not_employment():
    t = "Fleet Engine Lead: Dana Reyes"
    assert rc.check("works_at", t, _span(t, "Dana Reyes"), _span(t, "Fleet Engine"))[0] == \
        "unsupported"


def test_a_subjectless_slide_line_is_held_not_dropped():
    """DELIBERATE-BREAK (applied, failed, restored): returning "wall" for every cross-line pair
    dropped these true-but-subjectless slide lines and this test failed."""
    t = "Kestrel Data overview\nLowest price in the market.\nCompetes with Tern Labs and Nimbus."
    assert rc.check("competitor_of", t, _span(t, "Kestrel Data"), _span(t, "Tern Labs"))[0] == \
        "held"
    # no cue on the line: dropped
    t = "Kestrel Data overview\nTern Labs"
    assert rc.check("competitor_of", t, _span(t, "Kestrel Data"), _span(t, "Tern Labs"))[0] == \
        "wall"


def test_a_metric_needs_its_own_value_to_attach_to_the_one_subject():
    from canongraph import relpatterns as rp
    rels = {"measures": ("metric", "organization")}
    t = "ARR grew 40% at Harborline."
    ms = [rp.Mention(0, 3, "ARR", "metric"), rp.Mention(16, 26, "Harborline", "organization")]
    assert [r["rel_key"] for r in rp.find_relations(t, ms, rels)] == ["measures"]
    t = "100k churn - 1 client (Harborline - no budget)"
    ms = [rp.Mention(5, 10, "churn", "metric"), rp.Mention(23, 33, "Harborline", "organization")]
    assert rp.find_relations(t, ms, rels) == []


def test_reanchor_moves_endpoints_to_the_clause_that_states_them():
    """DELIBERATE-BREAK (applied, failed, restored): without `reanchor`, the model's first
    occurrence of a name (a header line) made a one-sentence relation look like a cross-line pair
    and `to_proposals` dropped it."""
    text = "Expert: Gail Morrow, Nimbus Freight\n\nNimbus Freight runs its fleet on Geotab."
    first = text.index("Nimbus Freight")
    g = text.index("Geotab")
    r = {"rel_key": "uses", "from_type": "organization", "to_type": "technology",
         "confidence": 0.9, "basis": "extracted",
         "head": {"text": "Nimbus Freight", "start": first, "end": first + 14, "confidence": 0.9},
         "tail": {"text": "Geotab", "start": g, "end": g + 6, "confidence": 0.9}}
    (p,) = sp.to_proposals("d", {"chunk_id": "c", "char_start": 0, "text": text},
                           {"entities": [], "relations": [r]})
    ev = p["evidence"][0]
    assert text[ev["char_start"]:ev["char_end"]] == "Nimbus Freight runs its fleet on Geotab."
    assert p["_unsupported"] is None


def test_previously_at_one_now_at_another():
    t = "Derek Oman, previously at Nimbus Freight, now runs operations at Tern Labs."
    assert rc.check("works_at", t, _span(t, "Derek Oman"), _span(t, "Tern Labs"))[0] == "ok"
    t = "Elena Vasquez founded Tern Labs in 2014."
    assert rc.check("works_at", t, _span(t, "Elena Vasquez"), _span(t, "Tern Labs"))[0] == "ok"


def test_running_prose_that_refers_back_is_kept_but_a_slide_line_is_not():
    """DELIBERATE-BREAK (applied, failed, restored): with `near_reference` returning False the
    prose case was dropped as a wall and this test failed."""
    t = "Tern Labs sells billing software. Its claims engine is backed by PostgreSQL."
    assert rc.check("uses", t, _span(t, "Tern Labs"), _span(t, "PostgreSQL")) == ("ok", None)
    t = "Tern Labs sells billing software.\nIts claims engine is backed by PostgreSQL."
    assert rc.check("uses", t, _span(t, "Tern Labs"), _span(t, "PostgreSQL"))[0] != "ok"
    t = "Tern Labs sells billing software. Nimbus is backed by PostgreSQL."     # no reference
    assert rc.check("uses", t, _span(t, "Tern Labs"), _span(t, "PostgreSQL"))[0] != "ok"


def test_a_product_the_text_says_an_organization_owns():
    from canongraph import relpatterns as rp
    t = "Beacon (Berth Control) is Harbor Analytics' berth scheduling platform."
    ms = [rp.Mention(0, 6, "Beacon", "product"),
          rp.Mention(t.index("Harbor"), t.index("Harbor") + 16, "Harbor Analytics", "organization")]
    got = rp.find_relations(t, ms, {"owns": ("organization", "product")})
    assert [(r["rel_key"], r["from_key"], r["to_key"]) for r in got] == [
        ("owns", "Harbor Analytics", "Beacon")]


def test_a_relation_read_in_prose_is_held_by_default(monkeypatch):
    """cg104: 29 of 100 live prose edges were right, so the local model's prose relations wait
    for something else to state them; the switch restores the old behaviour."""
    from canongraph import spotter
    monkeypatch.delenv("CG_TAGGER_RELATIONS", raising=False)
    assert not spotter.prose_relations_auto()
    monkeypatch.setenv("CG_TAGGER_RELATIONS", "auto")
    assert spotter.prose_relations_auto()
    monkeypatch.setenv("CG_TAGGER_RELATIONS", "held")
    assert not spotter.prose_relations_auto()


def test_a_plainly_stated_prose_relation_is_still_held_until_something_else_states_it(monkeypatch):
    text = "Kestrel Data is the main competitor to Tern Labs."
    found = {"entities": [], "relations": [_rel(text, "competitor_of", "Kestrel Data", "Tern Labs")]}
    chunk = {"chunk_id": "c1", "char_start": 0, "text": text}
    monkeypatch.setenv("CG_TAGGER_RELATIONS", "auto")
    assert sp.to_proposals("d1", chunk, found)[0]["_unsupported"] is None
    monkeypatch.delenv("CG_TAGGER_RELATIONS")
    out = sp.to_proposals("d1", chunk, found)
    assert len(out) == 1 and out[0]["_unsupported"] == sp.PROSE_RELATION_HELD
