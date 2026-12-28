import pytest
from canongraph.server import ingest, query


@pytest.fixture()
def buyout_pe_default(tmp_path, monkeypatch):
    """Isolate CANONGRAPH_HOME and seed the default profile with the buyout-pe sample so this
    test's query names (deals_in_sector) are present regardless of the machine's real
    ~/.canongraph or the generic bundled default starter."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    P.create_profile("default", topology_src="topologies/buyout-pe.yaml")
    import canongraph.server as S
    S._reset_backend()
    yield
    S._reset_backend()


def test_unknown_query_id_lists_available(buyout_pe_default):
    out = query("nope")
    assert "error" in out and "deals_in_sector" in out["available"]


def _seed_deals(n):
    """n deals each targeting its own company in sector Cyber. deals_in_sector returns rows
    ordered by company name, so C00..C{n-1} give a deterministic order."""
    events = [{"kind": "entity", "entity_type": "sector", "entity_key": "Cyber",
               "payload": {"properties": {"name": "Cyber"}}}]
    for i in range(n):
        co = f"C{i:02d}"
        deal = f"D{i:02d}"
        events += [
            {"kind": "entity", "entity_type": "company", "entity_key": co,
             "payload": {"properties": {"name": co}}},
            {"kind": "entity", "entity_type": "deal", "entity_key": deal,
             "payload": {"properties": {"codename": deal}}},
            {"kind": "relationship", "payload": {"rel_key": "in_sector",
                "from_type": "company", "from_key": co, "to_type": "sector",
                "to_key": "Cyber", "properties": {}}},
            {"kind": "relationship", "payload": {"rel_key": "targets",
                "from_type": "deal", "from_key": deal, "to_type": "company",
                "to_key": co, "properties": {}}},
        ]
    ingest(events)




