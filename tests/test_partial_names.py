"""CG 2.8 — duplicates by partial name (canongraph/partial_names.py). Every name is invented."""
import json

from canongraph import identity
from canongraph import partial_names as PN
from tests.test_packs import mem  # noqa: F401 - the fixture

O = "organization"


def test_pairing():
    assert PN.pair_kind("KMD", "Kestrel Maritime Data", O) == ("acronym", "KMD",
                                                               "Kestrel Maritime Data")
    assert PN.pair_kind("Kestrel Maritime Data Ltd", "KMD", O)[0] == "acronym"   # legal form
    assert PN.pair_kind("BoA", "Bank of America", O) is None                 # not all capitals
    assert PN.pair_kind("Tern", "Tern Ocean Analytics", O) == ("short_form", "Tern",
                                                               "Tern Ocean Analytics")
    assert PN.pair_kind("Harbor", "Harbor Holdings", O)[0] == "descriptor"
    assert PN.pair_kind("Harbor", "Harbor Global", O)[0] == "descriptor"
    assert PN.pair_kind("Harbor", "Harbor Norway", O)[0] == "descriptor"     # a place
    assert PN.pair_kind("Ace", "Ace Freight", O) is None                     # too short a core
    assert PN.pair_kind("Kestrel Data", "Kestrel Maritime", O) is None       # similar, not a form


def test_definitions():
    t = "Kestrel Maritime Data (KMD) and Tern Ocean Analytics Limited (“Tern”) signed."
    assert PN.definition(t, "KMD", "Kestrel Maritime Data")
    assert PN.definition(t, "Tern", "Tern Ocean Analytics")
    assert PN.definition("KMD (Kestrel Maritime Data) won.", "KMD", "Kestrel Maritime Data")
    assert PN.definition("Kestrel Maritime Data and KMD met.", "KMD", "Kestrel Maritime Data") \
        is None


def test_identity_defined_terms_read_an_unquoted_acronym():
    t = "Kestrel Maritime Data (KMD) is a supplier."
    aliases, _ = identity.defined_terms(t, [(0, 21, "Kestrel Maritime Data", O)])
    assert [a["alias"] for a in aliases] == ["KMD"]
    t2 = "Kestrel Maritime Data (UK) is a supplier."
    assert identity.defined_terms(t2, [(0, 21, "Kestrel Maritime Data", O)])[0] == []


def _names(S):
    return {json.loads(r["properties"])["name"]: bool(r["demoted"])
            for r in S._store().query("SELECT properties, demoted FROM entity")}


def test_the_pass_merges_defined_pairs_proposes_likely_ones_and_undo_is_exact(mem):  # noqa: F811
    """DELIBERATE-BREAK (applied, failed, restored): treating a pair named together in one
    document as grounded (no `definition` check) merged Tern into Tern Ocean Analytics and this
    test failed at `"Tern" in names`; dropping the `undone_pairs` check re-folded KMD on the pass
    after the undo and it failed at the last assert."""
    S = mem
    S.ingest([{"kind": "entity", "entity_type": O, "entity_key": n,
               "payload": {"properties": {"name": n}}}
              for n in ("Kestrel Maritime Data", "KMD", "Tern", "Tern Ocean Analytics", "Harbor",
                        "Harbor Holdings")])
    S.ingest_document("a.md", "Kestrel Maritime Data (KMD) supplies AIS feeds.", source="a.md")
    S.ingest_document("b.md", "Tern met Tern Ocean Analytics. Harbor and Harbor Holdings too.",
                      source="b.md")
    S.ingest_document("c.md", "KMD renewed.", source="c.md")
    rep = S._names_pass()
    assert rep["merged"] == 1 and rep["proposed"] == 1, rep
    names = _names(S)
    assert "KMD" not in names and "Kestrel Maritime Data" in names
    assert "Tern" in names and "Harbor" in names and "Harbor Holdings" in names
    props = [p for p in S.list_proposals(None, None, 100)["proposals"]
             if p["change"]["kind"] == "merge"]
    assert [(p["change"]["loser_key"], p["change"]["winner_key"]) for p in props] == [
        ("Tern", "Tern Ocean Analytics")]
    assert len(props[0]["evidence"]) == 2
    # the fold is one activity entry, and its undo brings KMD back for good
    from canongraph.autonomy import activity
    e = next(x for x in activity.feed(S)["entries"] if x["kind"] == "identity")
    assert "Folded 1 name" in e["title"] and e["undo"]["available"]
    activity.undo(S, e["group_id"], "tester")
    assert "KMD" in _names(S)
    assert S._names_pass()["merged"] == 0
    assert "KMD" in _names(S)


def test_off_switch(mem, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CG_PARTIAL_NAMES", "off")
    assert mem._names_pass() == {"skipped": "CG_PARTIAL_NAMES=off"}


def test_a_registered_company_of_the_brand_is_not_proposed_without_a_definition(mem):  # noqa: F811
    S = mem
    S.ingest([{"kind": "entity", "entity_type": O, "entity_key": n,
               "payload": {"properties": {"name": n}}}
              for n in ("Nimbus", "Nimbus Freight Services Ltd")])
    S.ingest_document("a.md", "Nimbus and Nimbus Freight Services Ltd signed.", source="a.md")
    rep = S._names_pass()
    assert rep["merged"] == 0 and rep["proposed"] == 0
    assert any("registered company" in k for k in rep["skipped"])


def test_a_name_written_with_its_own_acronym_folds_onto_the_clean_name(mem):  # noqa: F811
    S = mem
    assert PN.self_defined("Port Authority of Ardena", "Port Authority of Ardena (PAA)", O) == "PAA"
    assert PN.self_defined("Port Authority of Ardena", "Port Authority of Ardena (UK)", O) is None
    S.ingest([{"kind": "entity", "entity_type": O, "entity_key": n,
               "payload": {"properties": {"name": n}}}
              for n in ("Port Authority of Ardena", "Port Authority of Ardena (PAA)")])
    S.ingest_document("a.md", "Port Authority of Ardena (PAA) | renewal", source="a.md")
    rep = S._names_pass()
    assert rep["merged"] == 1
    names = _names(S)
    assert "Port Authority of Ardena" in names and "Port Authority of Ardena (PAA)" not in names


def test_self_definition_allows_a_dropped_trailing_word():
    assert PN.self_defined("Maritime and Port Authority of Ardena",
                           "Maritime and Port Authority of Ardena (MPA)", O) == "MPA"
    assert PN.self_defined("Maritime and Port Authority of Ardena",
                           "Maritime and Port Authority of Ardena (XYZ)", O) is None
