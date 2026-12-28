"""cg80 review round 2 (noschema-review.md): one regression per finding, from the review's own
probes. Every name is invented."""
from canongraph import selfresolve as SR

O, P = "organization", "person"


def _ctx(nodes, docs=(), edges=(), undone=(), merged=()):
    return SR.Context(nodes, [(f"d{i}", t) for i, t in enumerate(docs)], edges, undone, merged)


def _n(i, name, t=O, **props):
    return SR.Node(i, t, name, props, 0)


def _v(x, y, docs=(), t=O, **kw):
    a, b = _n("a", x, t), _n("b", y, t)
    return SR.classify(a, b, _ctx([a, b], docs, **kw))


# ── C1: change wording never merges; role / bio / provider lines are never even filed ──

def test_c1_auditor_supplier_and_bio_changes_are_never_merged():
    probes = [
        ("Calder LLP", "Brightmoor LLP", "Auditor: Brightmoor LLP (now Calder LLP) since FY24."),
        ("Nexa", "Corvel", "Logistics provider: Nexa (previously Corvel) after the 2023 tender."),
        ("Nexa", "Corvel", "The payroll contract went to Nexa, previously Corvel, in 2023."),
        ("Nexa", "Corvel", "Dana Reyes – CFO, Nexa (formerly Corvel)"),
        ("Nexa", "Corvel", "Dana Reyes, Partner at Nexa, formerly Corvel"),
        ("Nexa", "Corvel", "Dana Reyes, Partner at Nexa, also known as Corvel"),
    ]
    for x, y, t in probes:
        v = _v(x, y, [t])
        assert v["verdict"] != "merge", (t, v)
        assert not v.get("file"), (t, v)          # a bio line is not a question either


def test_c1_a_rename_of_the_company_itself_is_asked_with_its_quote():
    for t in ("Corvexa Health (formerly Medlinq Systems) is a clinic operator.",
              "In 2024 Medlinq Systems was renamed Corvexa Health.",
              "Medlinq Systems (now Corvexa Health) runs four clinics."):
        v = _v("Corvexa Health", "Medlinq Systems", [t])
        assert v["verdict"] == "ask" and v["code"] == "stated_change", (t, v)
        assert v.get("file") and v["winner"] == "Corvexa Health" and v["span"][0] == "d0"


def test_c1_an_explicit_identity_statement_still_merges():
    for t in ("Corvexa Health, also known as Medlinq Systems, runs four clinics.",
              "Kelso Provisions (trading as Brightmoor Foods) supplies the stores.",
              "Kelso Provisions d/b/a Brightmoor Foods supplies the stores."):
        names = ("Corvexa Health", "Medlinq Systems") if "Corvexa" in t else \
            ("Kelso Provisions", "Brightmoor Foods")
        assert _v(*names, [t])["verdict"] == "merge", t


# ── I1: initials alone never merge a well-known outside acronym ──

def test_i1_famous_acronyms_never_merge_on_initials_alone():
    probes = [("KKR", "Kestrel Kite Resources", "KKR submitted a rival bid."),
              ("BCG", "Blue Cedar Group", "BCG ran the commercial review."),
              ("SAP", "Southern Atlantic Partners", "The ERP runs on SAP."),
              ("DOJ", "Delmore Orchard Juices", "DOJ cleared the deal."),
              ("CMA", "Cobalt Mills Alliance", "CMA opened a review.")]
    for short, long_, t in probes:
        v = _v(short, long_, [t, f"{long_} is a portfolio company."])
        assert v["verdict"] == "ask", (short, v)


def test_i1_a_defined_acronym_merges_unless_another_name_spells_it():
    docs = ["Automatic Data Processing (ADP) runs payroll.", "ADP invoiced in May."]
    assert _v("ADP", "Automatic Data Processing", docs)["verdict"] == "merge"
    a, b, c = _n("a", "ADP"), _n("b", "Automatic Data Processing"), _n("c", "Arden Dairy Products")
    assert SR.classify(a, b, _ctx([a, b, c], docs))["verdict"] == "ask"


# ── I2: a stated group relation or a foreign / fund form is never merged ──

def test_i2_a_stated_subsidiary_is_kept_apart_and_foreign_forms_are_asked():
    v = _v("Brindle", "Brindle Ltd", ["Brindle Ltd is the UK subsidiary of Brindle."])
    assert v["verdict"] == "distinct" and v["code"] == "group_relation"
    for x, y in (("Brindle", "Brindle GmbH"), ("Harrowgate Capital", "Harrowgate Capital LP"),
                 ("Brindle", "Brindle LLC"), ("Brindle", "Brindle SICAV")):
        assert _v(x, y, [f"{x} and {y} signed."])["verdict"] == "ask", (x, y)
    assert _v("Brindle", "Brindle Ltd", ["Brindle Ltd signed. Brindle shipped."])["verdict"] \
        == "merge"
    # an identity wording elsewhere does not override a stated parent relation
    v = _v("Brindle Ltd", "Brindle", ["Brindle Ltd, trading as Brindle, ships.",
                                      "Brindle Ltd is a wholly-owned subsidiary of Brindle."])
    assert v["verdict"] != "merge"


# ── I3: a shared website is supporting evidence only ──

def test_i3_a_brand_and_its_division_on_one_domain_are_asked():
    a = _n("a", "Orrin", website="orrin.com")
    b = _n("b", "Orrin Payments", website="https://www.orrin.com/pay")
    assert SR.classify(a, b, _ctx([a, b], ["Orrin and Orrin Payments."]))["verdict"] == "ask"


# ── I4 / M1 / M2: a kept-apart pair blocks every path that would join its clusters ──

def test_i4_an_undone_pair_is_not_rejoined_through_a_third_spelling():
    undone = [("organization", "Acme Ltd", "Acme", {"d9"})]
    # pass 1 folded Acme Ltd into Acme Limited; pass 2 must not fold Acme Limited into Acme
    a, b = _n("a", "Acme Limited"), _n("b", "Acme")
    v = SR.classify(a, b, _ctx([a, b], ["Acme Limited and Acme."], undone=undone,
                               merged=[("Acme Limited", "Acme Ltd")]))
    assert v["verdict"] == "ask" and v["code"] in ("undone", "undone_new_evidence")
    # the direct pair, and a case-only spelling (M1), stay apart too
    a, b = _n("a", "ACME"), _n("b", "Acme")
    v = SR.classify(a, b, _ctx([a, b], undone=[("organization", "ACME", "Acme")]))
    assert v["verdict"] == "ask"
    # M2: retyped (a product now), the rejected pair is still kept apart
    a, b = _n("a", "Acme Ltd", "product"), _n("b", "Acme", "product")
    assert SR.classify(a, b, _ctx([a, b], undone=[("organization", "Acme Ltd", "Acme")])
                       )["verdict"] == "ask"


def test_i5_an_undone_self_found_pair_is_asked_when_new_evidence_arrives():
    undone = [("organization", "Quorvane Valve Logistics", "QVL", {"d0"})]
    docs = ["Quorvane Valve Logistics (QVL) operates.", "Quorvane Valve Logistics (QVL) again."]
    a, b = _n("a", "QVL"), _n("b", "Quorvane Valve Logistics")
    ctx = SR.Context([a, b], [("d0", docs[0])], undone=undone)
    assert SR.classify(a, b, ctx)["code"] == "undone"           # the same evidence: kept apart
    ctx = SR.Context([a, b], [("d1", docs[1])], undone=undone)
    v = SR.classify(a, b, ctx)
    assert v["code"] == "undone_new_evidence" and v.get("file")  # new document: asked
    # a REJECTED pair is never asked again by the pass
    ctx = SR.Context([a, b], [("d1", docs[1])],
                     undone=[("organization", "Quorvane Valve Logistics", "QVL")])
    assert SR.classify(a, b, ctx)["code"] == "undone"


# ── I5: undo is per merge; the other merges of the pass stay ──

import json  # noqa: E402

from tests.test_packs import mem  # noqa: E402,F401 - the fixture


def _names(S):
    return {json.loads(r["properties"])["name"] for r in
            S._store().query("SELECT properties FROM entity WHERE demoted = 0")}


def _ents(S, names, t=O):
    S.ingest([{"kind": "entity", "entity_type": t, "entity_key": n,
               "payload": {"properties": {"name": n}}} for n in names])


def test_i5_one_merge_of_a_pass_is_undone_on_its_own_and_stays_apart(mem):  # noqa: F811
    S = mem
    _ents(S, ["Brisolt Analytics Ltd", "Brisolt Analytics Limited", "Ondrava Inc.",
              "Ondrava Incorporated"])
    S.ingest_document("a.md", "Brisolt Analytics Ltd and Ondrava Inc. signed.", source="a.md")
    S.ingest_document("b.md", "Brisolt Analytics Limited and Ondrava Incorporated paid.",
                      source="b.md")
    rep = S._names_pass()
    assert rep["merged"] == 2, rep
    from canongraph.autonomy import activity
    e = next(x for x in activity.feed(S)["entries"] if x["kind"] == "identity")
    assert len(e["merges"]) == 2
    m = next(x for x in e["merges"] if "Ondrava" in (x["winner"] or ""))
    r = activity.undo_merge(S, e["group_id"], m["event_id"], "tester")
    assert r["undone"] == 1
    names = _names(S)
    assert {"Ondrava Inc.", "Ondrava Incorporated"} <= names            # this one came apart
    assert len({"Brisolt Analytics Ltd", "Brisolt Analytics Limited"} & names) == 1  # kept
    e2 = next(x for x in activity.feed(S)["entries"] if x["group_id"] == e["group_id"])
    assert len(e2["merges"]) == 1 and e2["undo"]["available"]
    assert S._names_pass()["merged"] == 0                              # never re-merged
    assert {"Ondrava Inc.", "Ondrava Incorporated"} <= _names(S)


def test_c1_a_stated_rename_is_filed_as_a_question_not_merged(mem):  # noqa: F811
    S = mem
    _ents(S, ["Corvexa Health", "Medlinq Systems", "Nexa Freight", "Corvel Freight"])
    S.ingest_document("a.md", "Corvexa Health (formerly Medlinq Systems) runs four clinics.\n"
                              "Auditor: Corvel Freight (now Nexa Freight) since FY24.",
                      source="a.md")
    rep = S._names_pass()
    assert rep.get("merged", 0) == 0, rep
    assert {"Corvexa Health", "Medlinq Systems", "Nexa Freight", "Corvel Freight"} <= _names(S)
    pend = [p["change"] for p in S.list_proposals("pending", None, 100)["proposals"]
            if p["change"]["kind"] == "merge"]
    keys = {frozenset((c["winner_key"], c["loser_key"])) for c in pend}
    assert frozenset(("Corvexa Health", "Medlinq Systems")) in keys
    assert frozenset(("Nexa Freight", "Corvel Freight")) not in keys     # an auditor line


# ── I6: model-number products are kept ──

def test_i6_model_number_products_are_not_dropped_as_ids():
    from canongraph import salience_gate as G
    for name, t in (("Airbus A320neo", "product"), ("Airbus A320neo", "organization"),
                    ("C9300X", "product"), ("SX1250", "technology"), ("Kelvar SX1250", None)):
        assert G.junk_name(name, t) is None, (name, t)
    for name, t in (("3f9a1c2b7d", "product"), ("a1b2c3d4-e5f6a7b8", "product"),
                    ("asd0fds-40yadshu", "organization")):
        assert G.junk_name(name, t) is not None, (name, t)


# ── I9: forgetting a document reaches the automatic merges it justified ──

def test_i9_redacting_the_only_evidence_of_a_stated_merge_unmerges_it(mem):  # noqa: F811
    S = mem
    _ents(S, ["Corvexa Health", "Medlinq Systems", "Brisolt Analytics Ltd",
              "Brisolt Analytics Limited"])
    S.ingest_document("a.md", "Corvexa Health, also known as Medlinq Systems, runs clinics. "
                              "Brisolt Analytics Ltd audits it.", source="a.md")
    S.ingest_document("b.md", "Medlinq Systems paid. Corvexa Health hired. Brisolt Analytics "
                              "Limited and Brisolt Analytics Ltd invoiced.", source="b.md")
    rep = S._names_pass()
    assert rep["merged"] == 2, rep
    doc_a = next(d["doc_id"] for d in S._store().current_documents() if d.get("source") == "a.md")
    S.redact(doc_a)
    names = _names(S)
    assert {"Corvexa Health", "Medlinq Systems"} <= names      # the statement is forgotten
    log = S._store().query("SELECT kind, payload FROM event_log WHERE kind IN "
                           "('merge', 'names_folded', 'activity_undone')")
    assert all(doc_a not in r["payload"] for r in log)          # no pointer into the document
    marker = S._store().query("SELECT payload FROM event_log WHERE kind = 'redaction'")
    assert any('"unmerged"' in r["payload"] for r in marker)
    # the next pass re-judges on what remains: the legal form merges again, the alias does not
    S._names_pass()
    names = _names(S)
    assert {"Corvexa Health", "Medlinq Systems"} <= names
    assert len({"Brisolt Analytics Ltd", "Brisolt Analytics Limited"} & names) == 1
