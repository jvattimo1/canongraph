"""Percentage shares (2.3): a percentage carries WHAT it is a share of and WHOSE share; a
different whole or a different part is a different scope, never a conflict. The first case is the
false positive measured on the real e2e corpus (Harbor Analytics)."""
import pytest

from canongraph.conflicts import service


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    import canongraph.server as Srv
    P.create_profile("sh", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("sh")
    Srv._reset_backend()
    Srv.ingest([{"kind": "entity", "entity_type": t, "entity_key": n,
                 "payload": {"properties": {"name": n}}}
                for t, n in (("organization", "Harbor Analytics"), ("project", "Harbor Route"),
                             ("organization", "Meridian Freight"))])
    yield Srv
    Srv._reset_backend()


def _found(S):
    return {tuple(sorted(sd["value"] for sd in c["sides"])): c
            for c in service.index(S)["conflicts"]}


def test_two_parts_of_the_same_whole_are_different_scope_not_conflict(S):
    """THE e2e false positive: "52% vs roughly 70%" read as one measure.

    DELIBERATE-BREAK (applied, failed, restored): mine_text without mine_shares — 52% was mined as
    a `customers` claim and the pair came back `conflict` (dev eval: precision 0.923)."""
    S.ingest_document("a.md", "# Harbor Analytics overview, 2026\n\nHarbor Analytics sells "
                      "routing software. Harbor Route is the flagship product and accounts for "
                      "roughly 70% of recurring revenue.", source="a.md")
    S.ingest_document("b.md", "# Market summary, 2026\n\nHarbor Analytics competes with larger "
                      "vendors. Meridian Freight represents 19% of Harbor's recurring revenue, "
                      "and the top ten customers represent 52%.", source="b.md")
    f = _found(S)
    c = f[("52%", "roughly 70%")]
    assert c["verdict"] == "different_scope" and c["entity"] == "Harbor Analytics", c
    assert "part" in c["reason"]
    assert not [x for x in f.values() if x["verdict"] == "conflict"], f


def test_the_same_part_of_a_different_whole_is_not_compared(S):
    """CG 2.8: a share of shipment volume and a share of recurring revenue are different MEASURES
    (unrelated wholes) — not paired at all (2.3 reported them as different_scope).

    DELIBERATE-BREAK (applied, failed, restored): pairs() without `_wholes_related` — 19% vs 27%
    was paired again."""
    S.ingest_document("a.md", "# Harbor Analytics, 2026\n\nHarbor Analytics sells software. "
                      "Meridian Freight accounts for 27% of Harbor's shipment volume.", source="a.md")
    S.ingest_document("b.md", "# Harbor Analytics memo, 2026\n\nHarbor Analytics is growing. "
                      "Meridian Freight represents 19% of Harbor's recurring revenue.", source="b.md")
    assert ("19%", "27%") not in _found(S)


def test_the_same_part_of_the_same_whole_still_conflicts(S):
    """Shares are not exempt: the same part's share of the same whole, differently stated, IS a
    conflict (and a margin keeps its own measure: not mined as a share)."""
    S.ingest_document("a.md", "# Harbor Analytics, 2026\n\nHarbor Analytics sells software. "
                      "Meridian Freight represents 19% of Harbor's recurring revenue. Harbor "
                      "Analytics gross margin is 74%.", source="a.md")
    S.ingest_document("b.md", "# Harbor Analytics memo, 2026\n\nHarbor Analytics is growing. "
                      "Meridian Freight accounts for 31% of Harbor's recurring revenue. Harbor "
                      "Analytics gross margin is 70%.", source="b.md")
    f = _found(S)
    assert f[("19%", "31%")]["verdict"] == "conflict" and f[("19%", "31%")]["aspect"] == "share"
    assert f[("70%", "74%")]["aspect"] == "gross_margin"
