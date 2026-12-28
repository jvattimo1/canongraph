"""cg80 — self-resolving duplicates (canongraph/selfresolve.py). Every name is invented."""
import json
import os

import pytest

from canongraph import selfresolve as SR
from tests.test_packs import mem  # noqa: F401 - the fixture

O, P = "organization", "person"
GOLD_DIR = os.path.join(os.path.dirname(__file__), "eval")


def _ctx(nodes, docs=(), edges=()):
    return SR.Context(nodes, [(f"d{i}", t) for i, t in enumerate(docs)], edges)


def _n(i, name, t=O, **props):
    return SR.Node(i, t, name, props, 0)


# ── the verdict, pure ─────────────────────────────────────────────────────────────────────

def test_a_unique_acronym_merges_onto_its_expansion_only_when_a_document_spells_it_out():
    a, b = _n("a", "QVL"), _n("b", "Quorvane Valve Logistics")
    # initials alone never merge (review I1)
    v = SR.classify(a, b, _ctx([a, b], ["QVL shipped.", "Quorvane Valve Logistics operates."]))
    assert v["verdict"] == "ask" and v["code"] == "acronym_undefined"
    v = SR.classify(a, b, _ctx([a, b], ["QVL shipped.",
                                        "Quorvane Valve Logistics (QVL) operates."]))
    assert v["verdict"] == "merge"
    assert v["winner"] == "Quorvane Valve Logistics" and v["loser"] == "QVL"


def test_an_acronym_two_names_spell_or_a_document_expands_otherwise_is_asked():
    a, b, c = _n("a", "KMD"), _n("b", "Kelmont Maritime Data"), _n("c", "Kestrel Media Design")
    assert SR.classify(a, b, _ctx([a, b, c]))["code"] == "acronym_ambiguous"
    a, b = _n("a", "BMS"), _n("b", "Brisolt Marine Systems")
    v = SR.classify(a, b, _ctx([a, b], ["The BMS (Battery Management System) failed."]))
    assert v["verdict"] == "ask"
    a, b = _n("a", "GTM", "project"), _n("b", "Growth Tooling Migration", "project")
    v = SR.classify(a, b, _ctx([a, b], ["GTM (go-to-market) planning is due."]))
    assert v["verdict"] == "ask"


def test_legal_forms_written_two_ways_merge_but_two_jurisdictions_stay_apart():
    for x, y in (("Brisolt Analytics Ltd", "Brisolt Analytics Limited"),
                 ("Ondrava Inc.", "Ondrava Incorporated"),
                 ("Peltrix Pte Ltd", "Peltrix Pte. Limited"),
                 ("Velquist plc", "Velquist Public Limited Company")):
        a, b = _n("a", x), _n("b", y)
        v = SR.classify(a, b, _ctx([a, b], [f"{x} and {y}"]))
        assert v["verdict"] == "merge", (x, y, v)
    for x, y in (("Peltrix GmbH", "Peltrix Inc."), ("Ondrava Ltd", "Ondrava LLC")):
        a, b = _n("a", x), _n("b", y)
        assert SR.classify(a, b, _ctx([a, b]))["verdict"] == "distinct"


def test_hard_negatives_are_kept_apart():
    pairs = [("Brisolt", "Brisolt Holdings"), ("Ondrava", "Ondrava UK"),
             ("Arbelo Growth Fund II", "Arbelo Growth Fund III"),
             ("Corvexa Fund 2021", "Corvexa Fund 2022"), ("Holdrin Foods", "Holdrin Technologies"),
             ("Galvor", "Galvor Shipping Company LLC")]
    for x, y in pairs:
        a, b = _n("a", x), _n("b", y)
        assert SR.classify(a, b, _ctx([a, b]))["verdict"] == "distinct", (x, y)
    a, b = _n("a", "Norvale Logistics"), _n("b", "Norvale Freight")
    assert SR.classify(a, b, _ctx([a, b], edges=[("a", "b")]))["code"] == "related"


def test_people_merge_only_on_a_shared_address_or_the_same_name():
    a = _n("a", "Tamsin Fairley", P, email="tfairley@ondrava.example")
    b = _n("b", "T. Fairley", P, email="tfairley@ondrava.example")
    assert SR.classify(a, b, _ctx([a, b]))["verdict"] == "merge"
    a, b = _n("a", "Ingram, Tobias", P), _n("b", "Tobias Ingram", P)
    assert SR.classify(a, b, _ctx([a, b]))["verdict"] == "merge"
    a, b = _n("a", "Dr. Silas Penhallow", P), _n("b", "Silas Penhallow", P)
    assert SR.classify(a, b, _ctx([a, b]))["verdict"] == "ask"       # a title: one or two?
    a, b = _n("a", "Isolde Brackenridge", P), _n("b", "I. Brackenridge", P)
    assert SR.classify(a, b, _ctx([a, b]))["verdict"] == "ask"       # "I." is not a numeral
    a, b = _n("a", "R. Achterberg", P), _n("b", "Rosa Achterberg", P)
    assert SR.classify(a, b, _ctx([a, b]))["verdict"] == "ask"
    a = _n("a", "Chris Lee", P, affiliation="Brisolt Analytics")
    b = _n("b", "Christopher Lee", P, affiliation="Norvale Freight")
    assert SR.classify(a, b, _ctx([a, b]))["verdict"] == "distinct"
    a, b = _n("a", "Tom Hale", P), _n("b", "Tom Hale Jr.", P)
    assert SR.classify(a, b, _ctx([a, b]))["verdict"] == "distinct"
    a = _n("a", "Jonah Marsh", P, email="marsh.family@gmail.com")
    b = _n("b", "Julia Marsh", P, email="marsh.family@gmail.com")
    assert SR.classify(a, b, _ctx([a, b]))["verdict"] == "distinct"


def test_a_document_statement_merges_and_near_misses_do_not():
    # only an explicit identity statement merges (review C1); "formerly / now / renamed" is asked
    yes = [("Corvexa Health", "Medlinq Systems", "Corvexa Health, also known as Medlinq Systems, is it."),
           ("Brightmoor Foods", "Kelso Provisions", "Kelso Provisions (trading as Brightmoor Foods) supplies."),
           ("Pyrrhan", "Pyrrhan Holdings", "Pyrrhan Holdings Ltd (“Pyrrhan”) is the guarantor.")]
    for x, y, t in yes:
        a, b = _n("a", x), _n("b", y)
        v = SR.classify(a, b, _ctx([a, b], [t]))
        assert v["verdict"] == "merge" and v["code"] == "stated", (x, y, v)
    no = [("Corvexa Health", "Medlinq Systems", "Corvexa Health (formerly part of Medlinq Systems)."),
          ("Brightmoor Foods", "Kelso Provisions", "Kelso Provisions, now Brightmoor Foods' customer.")]
    for x, y, t in no:
        a, b = _n("a", x), _n("b", y)
        assert SR.classify(a, b, _ctx([a, b], [t]))["verdict"] != "merge", (x, y)


@pytest.mark.parametrize("name", ["merge_gold.json", "merge_gold_heldout.json",
                                  "merge_gold_blind2.json", "merge_gold_blind3.json",
                                  "merge_gold_blind4.json", "merge_gold_blind5.json",
                                  "merge_gold_review2.json"])
def test_merge_precision_on_the_gold_sets(name):
    """The brief's bar: merge precision >= 98% on gold sets with hard negatives, over the pairs
    that can reach the pass (identity folding already makes case / spacing / punctuation variants
    one node at import — `merge_gold_eval.folded_at_ingest`). Every wrong merge is listed. The
    held-out and blind sets were written by agents that never saw the rules; each one's FIRST
    score is in the cg80 report (they were then used to fix the classes they exposed)."""
    path = os.path.join(GOLD_DIR, name)
    if not os.path.exists(path):
        pytest.skip("gold set not present")
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(GOLD_DIR), "..", "scripts", "eval"))
    from scripts.eval.merge_gold_eval import evaluate
    rep = evaluate(path, skip_ingest_folded=True)
    assert rep["precision"] is not None and rep["precision"] >= 0.98, rep["mistakes"]


# ── the pass over a memory ────────────────────────────────────────────────────────────────

def _names(S):
    return {json.loads(r["properties"])["name"] for r in
            S._store().query("SELECT properties FROM entity WHERE demoted = 0")}


def _ents(S, names, t=O):
    S.ingest([{"kind": "entity", "entity_type": t, "entity_key": n,
               "payload": {"properties": {"name": n}}} for n in names])


def test_the_pass_merges_strong_pairs_answers_questions_and_undo_brings_them_back(mem):  # noqa: F811
    """DELIBERATE-BREAK (applied, failed, restored): dropping the `descriptor` verdict merged
    Brisolt into Brisolt Holdings and this test failed at the first `rep` assert; dropping
    the pinned check in `selfresolve.plan` set the restored question aside again after the undo
    and the last assert failed."""
    S = mem
    _ents(S, ["QVL", "Quorvane Valve Logistics", "Brisolt Analytics Ltd",
              "Brisolt Analytics Limited", "Brisolt", "Brisolt Holdings",
              "Arbelo Growth Fund II", "Arbelo Growth Fund III"])
    S.ingest_document("a.md", "QVL shipped. Brisolt Analytics Ltd invoiced Brisolt Holdings. "
                              "Brisolt signed. Arbelo Growth Fund II and Arbelo Growth Fund III.",
                      source="a.md")
    S.ingest_document("b.md", "Quorvane Valve Logistics (QVL) operates two depots. Brisolt Analytics "
                              "Limited is registered.", source="b.md")
    # two questions a person was asked earlier ("Find duplicates")
    for w, l in (("Brisolt Holdings", "Brisolt"), ("Arbelo Growth Fund III", "Arbelo Growth Fund II")):
        S.propose(origin="duplicate", change={"kind": "merge", "entity_type": O,
                                              "winner_key": w, "loser_key": l})
    pend = [p for p in S.list_proposals("pending", None, 100)["proposals"]
            if p["change"]["kind"] == "merge"]
    assert len(pend) == 2
    rep = S._names_pass()
    assert rep["merged"] == 2 and rep["set_aside"] == 2, rep
    names = _names(S)
    assert "QVL" not in names and "Quorvane Valve Logistics" in names
    assert len({"Brisolt Analytics Ltd", "Brisolt Analytics Limited"} & names) == 1
    assert "Brisolt" in names and "Brisolt Holdings" in names
    assert "Arbelo Growth Fund II" in names and "Arbelo Growth Fund III" in names
    assert [p for p in S.list_proposals("pending", None, 100)["proposals"]
            if p["change"]["kind"] == "merge"] == []
    aside = S.list_proposals("set_aside", None, 100)["proposals"]
    from canongraph.autonomy import needs
    needs.annotate(S, aside)
    assert {p["set_aside"]["code"] for p in aside} == {"different_things"}
    # one activity entry; its undo restores every name and every question
    from canongraph.autonomy import activity
    e = next(x for x in activity.feed(S)["entries"] if x["kind"] == "identity")
    assert e["undo"]["available"] and "kept 2 pairs apart" in e["title"]
    activity.undo(S, e["group_id"], "tester")
    names = _names(S)
    assert {"QVL", "Brisolt Analytics Ltd", "Brisolt Analytics Limited"} <= names
    assert len([p for p in S.list_proposals("pending", None, 100)["proposals"]
                if p["change"]["kind"] == "merge"]) == 2
    rep2 = S._names_pass()
    assert rep2["merged"] == 0 and rep2["set_aside"] == 0, rep2
    assert "QVL" in _names(S)


def test_a_merged_question_is_answered_and_an_off_switch(mem, monkeypatch):  # noqa: F811
    S = mem
    _ents(S, ["Kelmont Maritime Data", "KMD"])
    S.ingest_document("a.md", "KMD renewed. Kelmont Maritime Data (KMD) hired.", source="a.md")
    S.propose(origin="duplicate", change={"kind": "merge", "entity_type": O,
                                          "winner_key": "Kelmont Maritime Data",
                                          "loser_key": "KMD"})
    monkeypatch.setenv("CG_SELF_RESOLVE", "off")
    assert S._names_pass() == {"skipped": "CG_SELF_RESOLVE=off"}
    monkeypatch.delenv("CG_SELF_RESOLVE")
    rep = S._names_pass()
    assert rep["merged"] == 1 and rep["set_aside"] == 1
    aside = S.list_proposals("set_aside", None, 10)["proposals"]
    assert [p["proposal_id"] for p in aside] and "KMD" not in _names(S)


def test_find_duplicates_leaves_only_the_ambiguous_for_a_person(mem):  # noqa: F811
    S = mem
    _ents(S, ["Marrowfield Logistics", "Marrowfeld Logistics", "Norvale Freight",
              "Norvale Freight Ltd"])
    S.ingest_document("a.md", "Marrowfield Logistics, Marrowfeld Logistics, Norvale Freight and "
                              "Norvale Freight Ltd today.", source="a.md")
    S.propose_duplicates(limit=50)
    # `propose_duplicates` hands the same pass to the background lane (a "cg-conductor" thread).
    # `_names_pass` runs one pass at a time and SKIPS when another holds it, so on a slower machine
    # the background pass can win and this call returns at once while it is still merging --
    # exactly what failed on Linux CI. Wait for the lane to drain first: the settled state is what
    # the product shows, and either pass producing it is correct.
    from canongraph import extraction_jobs as _xj
    assert _xj.wait_idle(60)
    S._names_pass()
    assert _xj.wait_idle(60)
    pend = [p for p in S.list_proposals("pending", None, 100)["proposals"]
            if p["change"]["kind"] == "merge"]
    keys = {frozenset((p["change"]["winner_key"], p["change"]["loser_key"])) for p in pend}
    assert frozenset(("Norvale Freight", "Norvale Freight Ltd")) not in keys
    assert frozenset(("Marrowfield Logistics", "Marrowfeld Logistics")) in keys   # the ambiguous one stays


# ── review round (cg80) ───────────────────────────────────────────────────────────────────

def test_a_pair_a_person_rejected_is_never_merged_automatically(mem):  # noqa: F811
    """Review #1. DELIBERATE-BREAK (applied, failed, restored): not reading rejected merge
    proposals in `selfresolve.plan` merged the legal-form pair and the assert failed."""
    S = mem
    _ents(S, ["Zorvane Analytics", "Zorvane Analytics Ltd"])
    S.ingest_document("a.md", "Zorvane Analytics and Zorvane Analytics Ltd signed.", source="a.md")
    r = S.propose(origin="duplicate", change={"kind": "merge", "entity_type": O,
                                              "winner_key": "Zorvane Analytics Ltd",
                                              "loser_key": "Zorvane Analytics"})
    S.reject_proposal(r["proposal_id"], reason="two different companies")
    rep = S._names_pass()
    assert rep["merged"] == 0, rep
    assert {"Zorvane Analytics", "Zorvane Analytics Ltd"} <= _names(S)


def test_a_question_whose_two_names_are_already_one_is_answered(mem):  # noqa: F811
    """Review #8."""
    S = mem
    _ents(S, ["Quillon Freight", "Qwillon Freight"])
    S.ingest_document("a.md", "Quillon Freight and Qwillon Freight.", source="a.md")
    S.propose(origin="duplicate", change={"kind": "merge", "entity_type": O,
                                          "winner_key": "Quillon Freight",
                                          "loser_key": "Qwillon Freight"})
    S.merge(O, "Quillon Freight", "Qwillon Freight")
    S._names_pass()
    pend = [p for p in S.list_proposals("pending", None, 100)["proposals"]
            if p["change"]["kind"] == "merge"]
    assert not pend


def test_the_name_scanners_stay_linear_on_column_spaced_text():
    """Review #2: `\\s+connector?\\s*Word` backtracked super-polynomially on long space runs
    (16-space gaps took minutes); every scanner must finish quickly. DELIBERATE-BREAK (applied,
    failed, restored): the old `_NAME` pattern took 34 s here and failed the bound."""
    import time
    row = ("Revenue" + " " * 24 + "Q1" + " " * 24 + "Q2" + " " * 24 + "Quorvane Valve" + " " * 24
           + "Total now\n")
    text = row * 40
    ctx = SR.Context([], [("d", text)])
    t0 = time.monotonic()
    SR._stated_names(text)
    ctx.acronym_definitions()
    SR.stated(text, "Quorvane Valve", "Revenue Q1", True)
    ctx.defined_as_phrase("QVL", "Quorvane Valve Logistics")
    assert time.monotonic() - t0 < 3.0


def test_the_pass_runs_once_at_a_time_and_drops_a_stale_plan(mem, monkeypatch):  # noqa: F811
    """Review #4: a second pass while one runs is skipped; a plan made while a decision landed is
    not applied (the next pass plans again). DELIBERATE-BREAK (applied, failed, restored):
    dropping the stale check merged QVL although an undo-like event landed during planning."""
    S = mem
    _ents(S, ["QVL", "Quorvane Valve Logistics"])
    S.ingest_document("a.md", "QVL shipped. Quorvane Valve Logistics operates.", source="a.md")
    with S._NAMES_PASS_LOCK:
        assert "running" in S._names_pass()["skipped"]
    real = SR.plan

    def plan_then_a_decision(*a, **k):
        out = real(*a, **k)
        r = S.propose(origin="duplicate", change={"kind": "merge", "entity_type": O,
                                                  "winner_key": "Quorvane Valve Logistics",
                                                  "loser_key": "QVL"})
        S.reject_proposal(r["proposal_id"], reason="a person decided meanwhile")
        return out
    monkeypatch.setattr(SR, "plan", plan_then_a_decision)
    rep = S._names_pass()
    assert rep["merged"] == 0 and "QVL" in _names(S), rep
    monkeypatch.setattr(SR, "plan", real)
    assert S._names_pass()["merged"] == 0        # and the rejection now holds for good
    assert "QVL" in _names(S)


def test_a_brand_with_several_products_is_kept_apart_from_each():
    """Measured on a round 4 room: eight "<Brand> <Product>" vs "<Brand>" questions waited in Needs
    you. A short name that prefixes three or more other names is a brand: each pair is distinct.
    DELIBERATE-BREAK (applied, failed, restored): BRAND_FAMILY_MIN = 99 left the pair asked."""
    nodes = [_n("b", "Quarlon")] + [_n(f"p{i}", f"Quarlon {x}") for i, x in
                                     enumerate(("Client Portal", "Support Desk", "Payroll"))]
    v = SR.classify(nodes[0], nodes[1], _ctx(nodes))
    assert v["verdict"] == "distinct" and v["code"] == "brand_family"
    two = nodes[:3]
    assert SR.classify(two[0], two[1], _ctx(two))["verdict"] == "ask"   # two: still unclear


def test_a_question_about_a_mention_is_answered_too(mem):  # noqa: F811
    """A "same thing?" whose end admission keeps out of the graph view (a mention) is still an
    entity: the pass judges it. DELIBERATE-BREAK (applied, failed, restored): judging only graph
    nodes left the parent / region question pending."""
    S = mem
    _ents(S, ["Brisolt", "Brisolt Holdings"])
    S.ingest_document("a.md", "Brisolt and Brisolt Holdings signed.", source="a.md")
    S.propose(origin="duplicate", change={"kind": "merge", "entity_type": O,
                                          "winner_key": "Brisolt Holdings", "loser_key": "Brisolt"})
    s = S._store()
    with s.write_lock():
        s._conn.execute("UPDATE entity SET demoted = 1 WHERE json_extract(properties, "
                        "'$.name') = 'Brisolt Holdings'")
        s._conn.commit()
    S._names_pass()
    assert [p for p in S.list_proposals("pending", None, 100)["proposals"]
            if p["change"]["kind"] == "merge"] == []
