"""CG 2.8 — products and systems are not organizations (canongraph/products.py).

Every name here is invented."""
import pytest

from canongraph import auto_schema as A
from canongraph import products as PR
from tests.test_packs import mem  # noqa: F401 - the fixture


def test_name_signals():
    assert PR.name_signal("Kestrel API")
    assert PR.name_signal("Beacon Platform")
    assert PR.name_signal("Fleet Module")
    assert PR.name_signal("Kestrel Data") is None
    assert PR.name_signal("Platform") is None                    # one word: no name left
    assert PR.name_signal("Harbor Platform Ltd") is None         # a legal form: a company
    assert PR.name_signal("Terraform", has_technology_type=False)
    assert PR.name_signal("Terraform", has_technology_type=True) is None


def test_context_signals():
    t = "We sell the Beacon module to ports. Our platform, Lumen, runs it. Tern Labs bought it."
    assert PR.context_signal(t, t.index("Beacon"), t.index("Beacon") + 6)
    assert PR.context_signal(t, t.index("Lumen"), t.index("Lumen") + 5)
    assert PR.context_signal(t, t.index("Tern Labs"), t.index("Tern Labs") + 9) is None
    # a product noun on the NEXT line is a different cell
    t2 = "Beacon\nplatform team"
    assert PR.context_signal(t2, 0, 6) is None


def _ent(name, typ="organization", ext=None):
    k = {"change": {"kind": "entity", "entity_type": typ, "entity_key": name,
                    "properties": {"name": name}}}
    if ext:
        k["_extractor"] = ext
    return k


def _rel(rk, a, ta, b, tb, ext=None):
    k = {"change": {"kind": "relationship", "rel_key": rk, "from_type": ta, "from_key": a,
                    "to_type": tb, "to_key": b}}
    if ext:
        k["_extractor"] = ext
    return k


def test_retype_findings_moves_prose_findings_and_drops_unfit_edges():
    ents = [_ent("Kestrel API"), _ent("Tern Labs"), _ent("Fleet Module", ext="table")]
    rels = [_rel("competitor_of", "Kestrel API", "organization", "Tern Labs", "organization"),
            _rel("customer_of", "Tern Labs", "organization", "Harbor Co", "organization")]
    rep = {}
    n = PR.retype_findings([], ents, rels,
                           {"competitor_of": ("organization", "organization"),
                            "customer_of": ("organization", "organization"),
                            "owns": ("organization", "product")},
                           {"organization", "product", "person"}, rep)
    assert n == 1
    assert ents[0]["change"]["entity_type"] == "product" and "API" in ents[0]["_retyped"]
    assert ents[2]["change"]["entity_type"] == "organization"      # a table cell: its heading rules
    assert [r["change"]["rel_key"] for r in rels] == ["customer_of"]
    assert rep["dropped_relations"] == 1


def test_retype_needs_the_type_declared():
    ents = [_ent("Kestrel API")]
    assert PR.retype_findings([], ents, [], {}, {"organization"}, {}) == 0
    assert ents[0]["change"]["entity_type"] == "organization"


def test_spec_adds_only_the_product_type_and_its_relations(mem):  # noqa: F811
    spec, rels = PR.spec_with_type(mem._topo())
    keys = [e["key"] for e in spec["entities"]]
    assert "product" in keys and "feature" not in keys and "release" not in keys
    assert set(rels) == {"owns", "buys"}


def _seed(S):
    S.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": n,
               "payload": {"properties": {"name": n}}}
              for n in ("Kestrel API", "Beacon Platform", "Fleet Module", "Tern Labs")])
    S.ingest_document("a.md", "Tern Labs licenses the Kestrel API and the Beacon Platform.",
                      source="a.md")
    S.ingest_document("b.md", "The Fleet Module ships with the Beacon Platform for Tern Labs.",
                      source="b.md")


def test_plan_needs_three_names_in_two_documents_and_the_add_is_undoable(mem):  # noqa: F811
    """DELIBERATE-BREAK (applied, failed, restored): dropping the `ever_added` check re-added the
    type on the next pass after a person's undo, and this test failed at the last assert."""
    S = mem
    _seed(S)
    pl = PR.plan(S._store(), S._topo())
    assert pl["add"] and pl["names"] == 3 and pl["documents"] == 2, pl
    out = S._schema_apply_sync(PR.add_type, S._resolved(), S._topo(), pl)
    assert not out.get("error"), out
    S._reset_backend()
    assert S._topo().entity("product") is not None
    act = A.activity(S._store())
    assert act[0]["kind"] == "type_enable" and act[0]["undoable"]
    res = S._schema_apply_sync(A.undo, S._resolved(), act[0]["change_id"])
    assert not res.get("error"), res
    S._reset_backend()
    assert S._topo().entity("product").retired
    assert PR.plan(S._store(), S._topo())["add"] is False


def test_off_switch(mem, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CG_PRODUCT_TYPE", "off")
    _seed(mem)
    assert PR.plan(mem._store(), mem._topo())["add"] is False


# ── end to end: retype at extraction, and the organization twin set aside (undoable) ──────────

def test_extraction_files_a_product_and_admission_sets_the_old_organization_aside(monkeypatch,
                                                                                 tmp_path):
    """DELIBERATE-BREAK (applied, failed, restored): without the WHY_RETYPED branch in
    `admission.plan` the organization reading of the name stayed in the graph next to the
    product, and this test failed at `org_demoted`."""
    from tests import autonomy_fixtures as F
    gen = F.mem.__wrapped__(tmp_path, monkeypatch) if hasattr(F.mem, "__wrapped__") else None
    if gen is None:
        pytest.skip("fixture not wrappable")
    S = next(gen)
    try:
        monkeypatch.setattr(F, "ORGS", F.ORGS + ["Kestrel API", "Tern Labs"])
        S.ingest_document("a.md", "Tern Labs and the Kestrel API were reviewed.", source="a.md")
        import json

        def rows():
            return {(r["entity_type"], json.loads(r["properties"])["name"]): bool(r["demoted"])
                    for r in S._store().query("SELECT entity_type, properties, demoted FROM entity")}
        assert ("organization", "Kestrel API") in rows()
        out = S._schema_apply_sync(PR.add_type, S._resolved(), S._topo(),
                                   {"names": 3, "documents": 2})
        assert not out.get("error"), out
        S._reset_backend()
        S.ingest_document("b.md", "Tern Labs extended the Kestrel API contract.", source="b.md")
        got = rows()
        assert got.get(("product", "Kestrel API")) is False
        assert ("product", "Tern Labs") not in got
        S._admission_pass()
        got = rows()
        org_demoted = got[("organization", "Kestrel API")]
        assert org_demoted is True and got[("organization", "Tern Labs")] is False
        from canongraph.autonomy import activity
        e = next(x for x in activity.feed(S)["entries"] if x["kind"] == "admission")
        assert e["undo"]["available"]
        activity.undo(S, e["group_id"], "tester")
        assert rows()[("organization", "Kestrel API")] is False
    finally:
        try:
            next(gen)
        except StopIteration:
            pass


def test_what_the_text_says_a_thing_is():
    t = "Beacon (Berth Control) is Harbor Analytics' berth scheduling platform."
    assert PR.context_signal(t, 0, 6)
    t = "Lumen is a global vessel reporting system mandated by regulators."
    assert PR.context_signal(t, 0, 5)
    t = "Kestrel Data is a maritime analytics company."
    assert PR.context_signal(t, 0, 12) is None
    t = "Proposed offerings: Beacon, Insight Packs, and Lumen."
    assert PR.context_signal(t, t.index("Lumen"), t.index("Lumen") + 5)
    t = "Lumen delivered via API: we recommend a usage price."
    assert PR.context_signal(t, 0, 5)


def test_an_owner_is_never_a_product():
    """DELIBERATE-BREAK (applied, failed, restored): without the owner guard, "Harbor Analytics
    platform" read the company itself as a product and this test failed."""
    t = "Beacon is Harbor Analytics' berth platform. The Harbor Analytics platform is stable."
    assert PR.owner(t, "Harbor Analytics")
    assert PR.signal("Harbor Analytics", t, PR.occurrences(t, "Harbor Analytics")) is None
    assert PR.signal("Beacon", t, PR.occurrences(t, "Beacon"))


def test_a_name_written_with_a_legal_form_is_a_company():
    t = "Lumen Ltd granted a licence. 8. IP Rights – Lumen Software is licensed."
    assert PR.owner(t, "Lumen")
    assert PR.signal("Lumen", t, PR.occurrences(t, "Lumen")) is None


def test_the_subjects_products_connect_to_it():
    """A list introduced as the company's products, a "Products" heading and a title naming both
    connect a product to the subject (`owns`); a competitor heading never does."""
    from canongraph import subject as sj, subject_links as sl
    from canongraph.relpatterns import Mention as M
    t = "Our products include Beacon and Lumen."
    ms = [M(21, 27, "Beacon", "product"), M(32, 37, "Lumen", "product")]
    got = sj.construction_findings(t, "Harbor", ms, {"owns": ("organization", "product")},
                                   frozenset({"product", "technology"}))
    assert [(r["rel_key"], r["from_key"], r["to_key"]) for r in got] == [
        ("owns", "Harbor", "Beacon"), ("owns", "Harbor", "Lumen")]
    assert sl.heading_semantic("Overview > Our products", "product") == ("provides", False)
    assert sl.heading_semantic("Competitor products evaluated", "product") is None
    assert sl.heading_semantic("5. Detailed Product Assessments", "product") is None
    assert sl.heading_semantic("2. Our Products", "product") == ("provides", False)
    assert sl.TITLE_SEMANTICS["product"] == (("provides", False),)
