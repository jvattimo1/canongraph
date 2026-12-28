"""CG 2.4 — deterministic relation/property patterns over prose (canongraph/relpatterns.py).
Synthetic sentences only.

DELIBERATE-BREAK checks (each applied, seen to fail, reverted):
  * removing the "named thing in between" guard in `find_relations` ->
    test_nothing_pairs_across_another_name fails (A met B at C pairs A with C).
  * removing the `_NOT_NOW` check -> test_past_and_negated_relations_are_not_current fails.
  * `_rel_for` ignoring declared endpoints -> test_only_declared_relationships fails.
"""
from canongraph import relpatterns as R
from canongraph.topology import load_topology

UNI = load_topology("topologies/universal.yaml")
TD = load_topology("topologies/tech-diligence.yaml")


def _rels(text, ents, topo=UNI):
    ms = R.mentions_in(text, [{"text": n, "entity_type": t} for n, t in ents])
    return {(r["rel_key"], r["from_key"], r["to_key"]) for r in
            R.find_relations(text, ms, R.declared_keys(topo))}


P = "person"
O = "organization"


def test_employment_constructions():
    ents = [("Dana Reyes", P), ("Northwind Analytics", O), ("Omar Farouk", P),
            ("Bluewater Labs", O), ("Lena Park", P), ("Tomas Berg", P), ("Kestrel Partners", O)]
    text = ("Dana Reyes, Chief Financial Officer of Northwind Analytics, presented. "
            "Present: Omar Farouk (Bluewater Labs). Bluewater Labs' CEO Lena Park agreed. "
            "Interviewer: Tomas Berg, Kestrel Partners")
    got = _rels(text, ents)
    assert ("works_at", "Dana Reyes", "Northwind Analytics") in got
    assert ("works_at", "Omar Farouk", "Bluewater Labs") in got
    assert ("works_at", "Lena Park", "Bluewater Labs") in got
    assert ("works_at", "Tomas Berg", "Kestrel Partners") in got


def test_business_relations_with_lists():
    ents = [("Harborline", O), ("Fleetio", O), ("Routewise", O), ("Axle Co", O),
            ("Oslo", "place")]
    text = ("Harborline competes most directly with Fleetio, Routewise and Axle Co. "
            "Harborline is headquartered in Oslo. Axle Co was acquired by Routewise.")
    got = _rels(text, ents)
    assert {("competitor_of", "Harborline", "Fleetio"), ("competitor_of", "Harborline", "Routewise"),
            ("competitor_of", "Harborline", "Axle Co")} <= got
    assert ("located_in", "Harborline", "Oslo") in got
    assert ("acquired", "Routewise", "Axle Co") in got


def test_only_declared_relationships():
    # tech-diligence declares competes_with and advises, not the core's competitor_of
    ents = [("Harborline", O), ("Fleetio", O), ("Rowan & Pike", O)]
    text = "Harborline competes with Fleetio. Harborline has engaged Rowan & Pike to advise on it."
    got = _rels(text, ents, TD)
    assert ("competes_with", "Harborline", "Fleetio") in got
    assert ("advises", "Rowan & Pike", "Harborline") in got
    assert not any(k == "competitor_of" for k, _a, _b in got)
    # the relationship is chosen by the DECLARED endpoint types, not the first key on the list
    got = _rels("Gross margin of Project Atlas rose.", [("Gross margin", "metric"),
                                                        ("Project Atlas", "project")])
    assert got == {("metric_of", "Gross margin", "Project Atlas")}


def test_nothing_pairs_across_another_name():
    ents = [("Dana Reyes", P), ("Northwind Analytics", O), ("Bluewater Labs", O)]
    assert not _rels("Dana Reyes met Bluewater Labs at Northwind Analytics.", ents)
    got = _rels("Dana Reyes, partner of Bluewater Labs at Northwind Analytics, spoke.", ents)
    assert ("works_at", "Dana Reyes", "Bluewater Labs") in got
    assert ("works_at", "Dana Reyes", "Northwind Analytics") not in got


def test_past_and_negated_relations_are_not_current():
    ents = [("Dana Reyes", P), ("Northwind Analytics", O), ("Bluewater Labs", O)]
    assert not _rels("Dana Reyes, formerly CFO of Northwind Analytics, spoke.", ents)
    assert not _rels("Bluewater Labs is not a customer of Northwind Analytics.", ents)


def test_one_sentence_only():
    ents = [("Dana Reyes", P), ("Northwind Analytics", O)]
    assert not _rels("Dana Reyes spoke first. CFO of Northwind Analytics was absent.", ents)


def test_properties_are_quoted_values():
    ents = [{"text": "Dana Reyes", "entity_type": P}, {"text": "Gross margin", "entity_type": "metric"},
            {"text": "Northwind Analytics", "entity_type": O}, {"text": "Oslo", "entity_type": "place"}]
    text = ("Dana Reyes, VP Operations at Northwind Analytics, spoke. Gross margin is 74%. "
            "Northwind Analytics, founded in 2004, is headquartered in Oslo.")
    ms = R.mentions_in(text, ents)
    got = {(p["mention"].name, p["prop"]): p for p in R.find_properties(text, ms)}
    assert got[("Dana Reyes", "role")]["value"] == "VP Operations"
    assert got[("Gross margin", "value")]["value"] == "74%"
    assert got[("Northwind Analytics", "founded")]["value"] == "2004"
    assert got[("Northwind Analytics", "headquarters")]["value"] == "Oslo"
    for p in got.values():
        a, b = p["span"]
        assert text[a:b] == p["value"]
        sa, sb = p["sentence"]
        assert sa <= a and b <= sb


def test_a_mention_recurs_everywhere_its_name_does():
    ms = R.mentions_in("Acme Labs rose. Later Acme Labs fell.", [{"text": "Acme Labs",
                                                              "entity_type": O}])
    assert [m.start for m in ms] == [0, 22]


def test_a_metric_measures_the_one_subject_of_its_sentence():
    ents = [("Harborline", O), ("Gross margin", "metric"), ("Fleetio", O), ("Churn", "metric")]
    got = _rels("Gross margin at Harborline improved to 74%. Churn rose for Harborline and Fleetio.",
                ents)
    # no reported value in the sentence: nothing is paired ("…on 30 days' notice")
    assert not _rels("Harborline may terminate at will. Churn is watched.", ents)
    assert ("measures", "Churn", "Harborline") in _rels("Harborline churn was 3.1% in May.",
                                                         [("Harborline", O), ("churn", "metric")]) \
        or ("measures", "churn", "Harborline") in _rels("Harborline churn was 3.1% in May.",
                                                        [("Harborline", O), ("churn", "metric")])
    assert ("measures", "Gross margin", "Harborline") in got
    assert not any(a == "Churn" for _k, a, _b in got)      # two subjects: nothing is guessed
