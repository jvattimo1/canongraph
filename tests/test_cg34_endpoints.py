"""cg34 — the import-time endpoint policy (canongraph/autonomy/endpoints.py): a relationship whose
endpoint is not a node never waits in Needs you. A corroborated proper-name endpoint is filed
tentatively and the edge goes through the policy; anything else is set aside as
`endpoint_never_filed`. Fictional names only.

Every guard names the mutation that was applied, seen to fail, and reverted (DELIBERATE-BREAK)."""
import pytest

from tests.autonomy_fixtures import FakeModel, mem  # noqa: F401

@pytest.fixture(autouse=True)
def _prose_relations_let_through(monkeypatch):
    """cg104 holds every relation the local model reads in prose (measured precision 0.29). These
    tests are about what happens to one that IS let through, so they turn the hold off; the hold
    itself is tested in tests/test_relcues.py."""
    monkeypatch.setenv("CG_TAGGER_RELATIONS", "auto")


DOC = ("Daniel Ferreira joined Lumen Shipping as head of data in May. Lumen Shipping runs the "
       "fleet desk. Daniel Ferreira works with Ostrava Freight on one pilot. Daniel Ferreira "
       "monitors open sky for the company.")


def _status(S, pid):
    return S._store().proposal(pid)["status"]


def _rel(S, tail):
    for p in S._store().proposals(status=None, limit=1000):
        c = p["change"]
        if c.get("kind") == "relationship" and c.get("to_key") == tail:
            return p
    return None


def _ent(S, name):
    return [p for p in S._store().proposals(status=None, limit=1000)
            if p["change"].get("kind") == "entity" and p["change"].get("entity_key") == name]


@pytest.fixture()
def doc(mem):
    S = mem
    FakeModel.rels = [("works_at", "Daniel Ferreira", "Lumen Shipping"),
                      ("works_at", "Daniel Ferreira", "Ostrava Freight"),
                      ("works_at", "Daniel Ferreira", "open sky")]
    S.ingest_document("a.md", DOC, source="a.md")
    return S


# ── the verdict, pure ────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("etype,name,ok", [
    ("organization", "Lumen Shipping", True),
    ("person", "Daniel Ferreira", True),
    ("technology", "Satellite Relay", True),
    ("organization", "open sky", False),          # a common noun
    ("organization", "widgets", False),
    ("person", "Head of Pricing", False),            # a job title
    ("person", "Chief Revenue Officer", False),
    ("person", "QA", False),                        # an acronym, never a person
    ("organization", "KPI", False),                 # an acronym from a quote alone
    ("organization", "OpX", False),
    ("project", "Account Manager", False),          # a kind named by whatever a document says
    ("module", "STRICTLY PRIVATE", False),
    ("organization", "Every report", False),         # a quantifier head
    ("organization", "12 Harbor Row", False),      # a number head (an address)
    ("product", "spare Equipment", False),      # a lowercase head
    ("organization", "Vessel data providers", False),  # ends in a common noun
    ("organization", "Harbor Program", False),        # a programme, not a company
    ("organization", "Tidecrest Enterprise (TCE)", False),
    ("organization", "Norway AS", False),       # a place with a legal form
    ("service", "Graphs/charts", False),              # a pair of terms
    ("organization", "Publish-subscribe", False),
])
def test_shape_reason(etype, name, ok):
    """DELIBERATE-BREAK: dropping the FILEABLE_TYPES check — "Account Manager" as a project and
    "STRICTLY PRIVATE" as a module were judged names (the real memory filed both)."""
    from canongraph.autonomy.endpoints import shape_reason
    assert (shape_reason(etype, name) is None) is ok, shape_reason(etype, name)


def test_a_table_row_endpoint_needs_only_admissions_gates():
    from canongraph.autonomy.endpoints import shape_reason
    assert shape_reason("opportunity", "QD 14 BARGES R,N", table=True) is None
    assert shape_reason("person", "analyst", table=True) is not None


def test_generic_endpoints_are_dropped_at_extraction(doc):
    """`open sky` is a lowercase common noun: admission drops the relation at extraction
    (counted), so it is never filed at all."""
    S = doc
    assert _rel(S, "open sky") is None


def test_generic_noun_endpoint_of_a_common_noun_kind():
    """A kind nouns may name (a theme, a topic) keeps a lowercase endpoint only when the entity
    pass also read it as that kind in the chunk; "governance" as the deal an office manager "advises on"
    is dropped.

    DELIBERATE-BREAK: `generic_endpoint` returning False — the governance relation survived and the
    first assert failed."""
    from canongraph import admission
    head = {"text": "Harbor Analytics", "start": 0, "end": 16}
    rel = {"head": head, "tail": {"text": "governance", "start": 30, "end": 40},
           "from_type": "organization", "to_type": "theme", "rel_key": "covers"}
    counts = {}
    out = admission.filter_found({"entities": [], "relations": [rel]}, counts)
    assert out["relations"] == [] and counts.get("relation: a generic-noun endpoint") == 1
    found_too = {"entities": [{"text": "governance", "start": 30, "end": 40,
                               "entity_type": "theme"}], "relations": [rel]}
    assert admission.filter_found(found_too, {})["relations"] == [rel]


# ── the pass at import time ──────────────────────────────────────────────────────────────────

def test_import_time_endpoint_policy(doc):
    """Lumen Shipping (written twice) is filed tentatively by the policy and the edge is decided
    by the ordinary sweep; Ostrava Freight (once) is set aside with its reason and detail. No
    edge waits on an endpoint in Needs you.

    DELIBERATE-BREAK: MIN_MENTIONS = 3 — Lumen Shipping was set aside and the first assert
    failed; removing the endpoint pass from `_spotter_pass` — both edges stayed pending as
    "endpoint_pending" and the last assert failed."""
    S = doc
    from canongraph.autonomy import needs, logfold
    lumen = _rel(S, "Lumen Shipping")
    assert lumen is not None and lumen["status"] == "accepted", lumen
    filed = [p for p in _ent(S, "Lumen Shipping") if p["status"] == "accepted"]
    assert filed, "the endpoint was not filed"
    fold = logfold.cached(S._store())
    res = fold.resolutions[filed[0]["proposal_id"]]
    assert res.get("trust") == "tentative"
    assert (res.get("policy") or {}).get("rule") == "endpoint_corroborated"
    ostrava = _rel(S, "Ostrava Freight")
    assert ostrava["status"] == "set_aside"
    mark = fold.set_aside[ostrava["proposal_id"]]
    assert mark["reason"] == "endpoint_never_filed" and "once" in (mark.get("detail") or "")
    rows = S._store().proposals(status="pending", limit=1000)
    needs.annotate(S, rows)
    assert not [r for r in rows if (r.get("needs_you") or {}).get("category") ==
                "endpoint_pending"]


def test_the_batch_end_set_aside_agrees(doc):
    """The volume pass reads the endpoint verdict too: it restores none of the edges the
    endpoint pass set aside.

    DELIBERATE-BREAK: `_fileable` returning True in volume.plan_set_aside — the Ostrava edge was
    restored (Ostrava Freight's own pending finding counted as alive) and the assert failed."""
    S = doc
    from canongraph.autonomy import volume
    c = S._store().query("SELECT chunk_id, doc_id FROM document_chunk")[0]
    i = DOC.index("Ostrava Freight")
    S._propose_batch("document_extraction", [{
        "change": {"kind": "entity", "entity_type": "organization",
                   "entity_key": "Ostrava Freight", "properties": {"name": "Ostrava Freight"}},
        "evidence": [{"doc_id": c["doc_id"], "chunk_id": c["chunk_id"], "char_start": i,
                      "char_end": i + len("Ostrava Freight")}], "score": 0.99,
        "extra": {"signals": {"extractor": "gliner2"}}}])
    rep = volume.set_aside_pass(S)
    assert rep.get("restored", 0) == 0, rep
    assert _rel(S, "Ostrava Freight")["status"] == "set_aside"


def test_a_second_document_brings_the_edge_back(doc):
    """A later document that names Ostrava Freight again corroborates it: the batch-end pass
    files it and the edge leaves Set aside."""
    S = doc
    from canongraph.autonomy import volume
    FakeModel.rels = []
    S.ingest_document("b.md", "Ostrava Freight opened an office. Ostrava Freight grew.",
                      source="b.md")
    volume.review_volume_pass(S)
    assert _rel(S, "Ostrava Freight")["status"] in ("accepted", "pending")


def test_undo_of_the_set_aside_group_restores(doc):
    S = doc
    from canongraph.autonomy import activity, logfold
    fold = logfold.cached(S._store())
    gid = fold.set_aside[_rel(S, "Ostrava Freight")["proposal_id"]]["activity"]
    assert gid.startswith("setaside:")
    out = activity.undo(S, gid, "tester")
    assert out.get("undone") == 1, out
    assert _rel(S, "Ostrava Freight")["status"] == "pending"


def test_switch_off_restores_the_old_queue(mem, monkeypatch):
    """CG_ENDPOINT_POLICY=off: the edge waits as "Needs its endpoint", exactly as before."""
    S = mem
    monkeypatch.setenv("CG_ENDPOINT_POLICY", "off")
    monkeypatch.setenv("CG_SET_ASIDE", "off")
    FakeModel.rels = [("works_at", "Daniel Ferreira", "Ostrava Freight")]
    S.ingest_document("a.md", DOC, source="a.md")
    assert _rel(S, "Ostrava Freight")["status"] == "pending"


def test_a_name_the_memory_holds_as_another_type_is_not_filed(mem):
    """An edge that types a known PLACE as an organization does not mint the organization."""
    S = mem
    from canongraph.autonomy.endpoints import Evaluator
    S.ingest_document("p.md", "Ashgrove Square is in Bergen. Ashgrove Square hosts it.",
                      source="p.md")
    S._propose_batch("document_extraction", [{
        "change": {"kind": "entity", "entity_type": "organization", "entity_key": "Ashgrove "
                   "Square", "properties": {"name": "Ashgrove Square"}}, "evidence": [],
        "extra": {"signals": {"extractor": "gliner2"}}}])
    ev = Evaluator(S)
    v, why = ev.verdict("technology", "Ashgrove Square")
    assert v == "aside" and "organization" in why
