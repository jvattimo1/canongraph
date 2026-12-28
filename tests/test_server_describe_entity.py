import asyncio
import pytest
from canongraph.server import ingest, ingest_document, describe_entity


def _seed_acme():
    ingest([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "payload": {"properties": {"name": "Acme", "hq": "Denver"}}},
        {"kind": "entity", "entity_type": "sector", "entity_key": "Cyber",
         "payload": {"properties": {"name": "Cyber"}}},
        {"kind": "entity", "entity_type": "deal", "entity_key": "Alpha",
         "payload": {"properties": {"codename": "Alpha"}}},
        {"kind": "relationship", "payload": {"rel_key": "in_sector",
            "from_type": "company", "from_key": "Acme", "to_type": "sector",
            "to_key": "Cyber", "properties": {}}},
        {"kind": "relationship", "payload": {"rel_key": "targets",
            "from_type": "deal", "from_key": "Alpha", "to_type": "company",
            "to_key": "Acme", "properties": {}}},
    ])












def test_describe_entity_registered_and_read_only():
    from canongraph.server import mcp
    tools = {t.name: t for t in asyncio.run(mcp.list_tools())}
    assert "describe_entity" in tools
    assert tools["describe_entity"].annotations.readOnlyHint is True


def test_describe_entity_present_under_read_only_mode(monkeypatch):
    import canongraph.server as S
    monkeypatch.setenv("CG_READ_ONLY", "1")
    S._register_write_tools()
    try:
        names = {t.name for t in asyncio.run(S.mcp.list_tools())}
        assert "describe_entity" in names
    finally:
        monkeypatch.delenv("CG_READ_ONLY", raising=False)
        S._register_write_tools()
