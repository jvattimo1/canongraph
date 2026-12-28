"""CG 2.7 — node accuracy (docs/cg2/GRAPH_REVIEW_R4.md): the junk-span shapes a hand review of a
real folder found, the person-name check on table cells, and the memory-wide demotions (an acronym
never spelled out, a column heading, an ordinary word). Synthetic names only.

DELIBERATE-BREAK checks (each applied, seen to fail, reverted):
  * `junk_shape` returning None always -> test_junk_spans_are_not_nodes fails.
  * `mapper.entity_value_ok` not calling `person_name_shape` -> test_owner_cells_must_read_as_people
    fails ("Harbor Migrations" typed a person).
  * `MemoryEvidence.expanded` returning True always -> test_an_unexplained_acronym_leaves_the_graph
    fails (the acronym stays).
  * `quality_reason` ignoring the `table` extractor -> test_quality_reason_rules fails.
  * `plan` never promoting a quality demotion back -> test_an_explained_acronym_comes_back fails.
  * `server._retype_person_orgs` never retyping -> test_an_organization_read_as_a_person_is_retyped
    fails.
  * the glued-cells rule returning None -> test_quality_reason_rules fails.
"""
import pytest

from canongraph import admission as A
from canongraph.tabular import mapper as M


@pytest.mark.parametrize("etype,name", [
    ("organization", "Marlowe\nKestrel"),                 # two slide labels glued
    ("organization", "Security &\nCompliance\n\nMedium"),
    ("organization", "Security & Compliance Medium"),       # a scorecard row: label + rating
    ("organization", "SecurityLow"),
    ("organization", "Technology Stack High"),
    ("organization", "Vessel data providers"),               # a phrase ending in a common noun
    ("organization", "Routing company"),
    ("organization", "QRX team"),
    ("organization", "REF/004417731.2"),                  # a matter reference
    ("person", "Harbor Migrations"),
    ("person", "Sales Operations"),
    ("person", "Support Desk"),
    ("person", "Procurement"),
])
def test_junk_spans_are_not_nodes(etype, name):
    assert A.reject_reason(etype, name), (etype, name)


@pytest.mark.parametrize("etype,name", [
    ("organization", "Halvorsen Shipping a.s."), ("organization", "Norsk Bank plc"),
    ("organization", "Lantern Street Partners"), ("organization", "High Street Partners"),
    ("person", "Imogen Castellan"), ("person", "Clement Rogers"), ("person", "Florence Hastings"),
    ("person", "J. R. Whitcombe"), ("person", "Anders"), ("person", "HALVARD OSTRUP"),
    ("place", "British Virgin islands"),                     # a place keeps a lowercase tail
    ("opportunity", "Tallis - Upsell 150 seats"),           # a row id is whatever it is called
    ("organization", "Freight Exchange 2024"),
])
def test_real_names_still_admitted(etype, name):
    assert A.reject_reason(etype, name) is None, (etype, name)


def test_owner_cells_must_read_as_people():
    assert M.entity_value_ok("Imogen Castellan", "person")
    assert not M.entity_value_ok("Harbor Migrations", "person")
    assert not M.entity_value_ok("Sales Ops Team", "person")
    assert not M.entity_value_ok("Northwind Bank", "person")
    # an organization cell is not held to a person's shape
    assert M.entity_value_ok("Harbor Migrations", "organization")


def test_acronym_letters_and_initialisms():
    assert A.acronym_letters("NVRS") == "NVRS"
    assert A.acronym_letters("ETAs") == "ETA"
    assert A.acronym_letters("CI/CD") == "CICD"
    assert A.acronym_letters("Lantern Street") is None
    assert A.acronym_letters("Kestrel") is None
    got = A.initialisms("the Northern Vessel Reporting Service desk; HarborTraffic data")
    assert "NVRS" in got and "HT" in got
    # an all-capital word is not its own expansion
    assert "QRX" not in A.initialisms("QRX sells to QRX customers")


class _Ev:
    def __init__(self, expanded=(), headings=(), lower=None):
        self._x, self._h, self._l = set(expanded), set(headings), dict(lower or {})

    def expanded(self, letters):
        return letters in self._x

    def is_heading(self, name):
        return M.norm_header(name) in self._h

    def lowercase_uses(self, word):
        return self._l.get(word.casefold(), 0)

    def is_category(self, name):
        return name.casefold() in {"existing business", "closed won"}


def test_quality_reason_rules():
    ev = _Ev(expanded={"NVRS"}, headings={"close date"},
             lower={"freight": 12, "kestrel": 0, "open": 9, "pipeline": 30, "harbor": 1})
    assert A.quality_reason("organization", "MEQT", {"gliner2"}, ev) == A.WHY_ACRONYM
    assert A.quality_reason("organization", "NVRS", {"gliner2"}, ev) is None
    assert A.quality_reason("metric", "ARR", {"gliner2"}, ev) is None      # metrics are acronyms
    assert A.quality_reason("technology", "EKS", {"gliner2"}, ev) is None  # so are technologies
    assert A.quality_reason("organization", "NATO", {"gliner2"}, ev) is None  # known everywhere
    assert A.quality_reason("event", "Close Date", {"gliner2"}, ev) == A.WHY_HEADING
    assert A.quality_reason("organization", "Freight", {"gliner2"}, ev) == A.WHY_COMMON
    assert A.quality_reason("organization", "Kestrel", {"gliner2"}, ev) is None
    assert A.quality_reason("organization", "OPEN PIPELINE", {"gliner2"}, ev) == \
        A.WHY_HEADING_CAPS
    assert A.quality_reason("organization", "HARBOR PIPELINE", {"gliner2"}, ev) is None
    # a table's entity column typed it (its heading says what it is): corroborated
    assert A.quality_reason("organization", "MEQT", {"table"}, ev) is None
    assert A.quality_reason("opportunity", "Existing Business", {"gliner2"}, ev) == \
        A.WHY_CATEGORY
    assert A.quality_reason("organization", "Terraform", {"gliner2"}, ev) == A.WHY_TECH
    assert A.quality_reason("organization", "Amazon Macie", {"gliner2"}, ev) == A.WHY_TECH
    assert A.quality_reason("organization", "Kestrel API", {"gliner2"}, ev) == A.WHY_PRODUCT
    assert A.quality_reason("place", "APAC", {"gliner2"}, ev) is None       # a region, not unclear
    names = {"kestrel shipping limited"}
    assert A.quality_reason("organization", "Norway Kestrel Shipping Limited", {"gliner2"}, ev,
                            names) == A.WHY_GLUED
    assert A.quality_reason("organization", "Norway Kestrel Shipping Limited", {"gliner2"}, ev,
                            set()) is None


# ── integration: the salience pass over a memory ─────────────────────────────────────────────

from tests.autonomy_fixtures import FakeModel, mem  # noqa: E402,F401


def _live(S):
    import json
    return {json.loads(r["properties"]).get("name", "").casefold(): bool(r["demoted"])
            for r in S._store().query("SELECT properties, demoted FROM entity")}


def test_an_unexplained_acronym_leaves_the_graph(mem, monkeypatch):
    from tests import autonomy_fixtures as F
    S = mem
    FakeModel.conf = 0.93                 # tentative: engine-written, not yet earned
    monkeypatch.setattr(F, "ORGS", F.ORGS + ["MEQT"])
    S.ingest_document("a.md", "MEQT was discussed at length in the review.", source="a.md")
    S.ingest_document("b.md", "The MEQT figures came up again.", source="b.md")
    assert _live(S).get("meqt") is False
    res = S._admission_pass()
    assert res["demoted"] == 1 and _live(S)["meqt"] is True
    from canongraph.autonomy import activity
    e = next(x for x in activity.feed(S)["entries"] if x["kind"] == "admission")
    assert "unclear name" in e["title"] and e["undo"]["available"]
    # undoable, and the person's choice sticks
    activity.undo(S, e["group_id"], "tester")
    assert _live(S)["meqt"] is False
    assert S._admission_pass()["demoted"] == 0


def test_an_explained_acronym_comes_back(mem, monkeypatch):
    from tests import autonomy_fixtures as F
    S = mem
    FakeModel.conf = 0.93                 # tentative: engine-written, not yet earned
    monkeypatch.setattr(F, "ORGS", F.ORGS + ["MEQT"])
    S.ingest_document("a.md", "MEQT was discussed at length in the review.", source="a.md")
    S.ingest_document("b.md", "The MEQT figures came up again.", source="b.md")
    S._admission_pass()
    assert _live(S)["meqt"] is True
    S.ingest_document("c.md", "The Mercantile Exchange Quality Trust (MEQT) was founded in Oslo.",
                      source="c.md")
    res = S._admission_pass()
    assert res["promoted"] == 1 and _live(S)["meqt"] is False


def test_an_ordinary_word_leaves_the_graph(mem, monkeypatch):
    from tests import autonomy_fixtures as F
    S = mem
    FakeModel.conf = 0.93
    monkeypatch.setattr(F, "ORGS", F.ORGS + ["Freight"])
    S.ingest_document("a.md", "Freight is the segment. We sell freight data for freight "
                              "safety and freight security.", source="a.md")
    S.ingest_document("b.md", "Freight grew again this year.", source="b.md")
    S._admission_pass()
    assert _live(S)["freight"] is True


def test_a_connected_acronym_stays(mem, monkeypatch):
    from tests import autonomy_fixtures as F
    S = mem
    FakeModel.conf = 0.93                 # tentative: engine-written, not yet earned
    monkeypatch.setattr(F, "ORGS", F.ORGS + ["MEQT"])
    FakeModel.rels = [("competes_with", "MEQT", "Harbor Analytics")]
    S.ingest_document("a.md", "MEQT competes with Harbor Analytics in every region.",
                      source="a.md")
    S.ingest_document("b.md", "MEQT competes with Harbor Analytics again.", source="b.md")
    S._admission_pass()
    rels = S._store().query("SELECT rel_key FROM relationship WHERE demoted = 0")
    if rels:                              # the policy accepted the edge: the node is connected
        assert _live(S)["meqt"] is False


def test_the_switch_turns_it_off(mem, monkeypatch):
    from tests import autonomy_fixtures as F
    S = mem
    monkeypatch.setenv("CG_NODE_QUALITY", "off")
    FakeModel.conf = 0.93
    monkeypatch.setattr(F, "ORGS", F.ORGS + ["MEQT"])
    S.ingest_document("a.md", "MEQT was discussed at length in the review.", source="a.md")
    S.ingest_document("b.md", "The MEQT figures came up again.", source="b.md")
    assert S._admission_pass()["demoted"] == 0


def test_an_organization_read_as_a_person_is_retyped():
    from canongraph import server as S

    class _NoGraph:
        def find_endpoint_id(self, t, key):
            return None

    def ent(t, k, x=None):
        return {"change": {"kind": "entity", "entity_type": t, "entity_key": k,
                           "properties": {"name": k}}, "_extractor": x}
    ents = [ent("person", "Northwind Bank"), ent("person", "Dana Reyes"),
            ent("organization", "Kestrel"), ent("person", "Kestrel"),
            ent("person", "Harbor Capital", "table")]
    rels = [{"change": {"kind": "relationship", "rel_key": "works_at", "from_type": "person",
                        "from_key": "Kestrel", "to_type": "organization",
                        "to_key": "Northwind Bank"}},
            {"change": {"kind": "relationship", "rel_key": "works_at", "from_type": "person",
                        "from_key": "Dana Reyes", "to_type": "organization",
                        "to_key": "Kestrel"}}]
    rep = {}
    n = S._retype_person_orgs(ents, rels, {"works_at": ("person", "organization")}, _NoGraph(),
                              rep)
    got = {(e["change"]["entity_type"], e["change"]["entity_key"]) for e in ents}
    assert n == 2
    assert ("organization", "Northwind Bank") in got and ("person", "Dana Reyes") in got
    assert ("person", "Kestrel") not in got
    # a table cell's type comes from its heading, not this check
    assert ("person", "Harbor Capital") in got
    # "Kestrel works_at Northwind Bank" was a claim about a person: dropped
    assert [r["change"]["from_key"] for r in rels] == ["Dana Reyes"]
    assert rep["dropped_relations"] == 1


def test_a_technology_read_as_an_organization_is_retyped(mem, monkeypatch):
    """tech-diligence declares `technology`: "Terraform" found as an organization is filed as a
    technology (the identity pass), not an organization node."""
    from tests import autonomy_fixtures as F
    S = mem
    monkeypatch.setattr(F, "ORGS", F.ORGS + ["Terraform"])
    S.ingest_document("a.md", "Infrastructure is managed with Terraform across every account.",
                      source="a.md")
    types = {r["entity_type"] for r in S._store().query(
        "SELECT entity_type, natural_key FROM entity") if "terraform" in r["natural_key"]}
    assert types == {"technology"}, types
