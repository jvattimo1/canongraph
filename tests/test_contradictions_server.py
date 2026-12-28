"""W3-11 — the contradiction radar wired end-to-end through the MCP server (embedded backend).

Ingest two differently-sourced claims about one `single_valued` property, then assert the
READ-ONLY `contradictions` tool surfaces BOTH sides with their provenance — and that it stays
silent for a property no topology opted in.
"""
import shutil
import tempfile
import textwrap

import canongraph.server as S

TOPOLOGY = textwrap.dedent("""
    vertical: crm
    entities:
      - key: company
        label: Company
        properties: [name, status, tags]
        resolution_keys: [name]
        single_valued: [status]
    relationships: []
""")


def _setup(monkeypatch):
    d = tempfile.mkdtemp()
    path = f"{d}/topology.yaml"
    with open(path, "w") as f:
        f.write(TOPOLOGY)
    monkeypatch.setenv("CG_BACKEND", "embedded")
    monkeypatch.setenv("CG_DATA_DIR", d)
    monkeypatch.setenv("CG_TOPOLOGY", path)
    monkeypatch.delenv("CG_READ_ONLY", raising=False)
    S._reset_backend()
    return d


def _teardown(d):
    log, graph = S._backend()
    log.close()
    graph.close()
    S._reset_backend()
    shutil.rmtree(d, ignore_errors=True)


def _ent(props, source, at, confidence=None):
    ev = {"kind": "entity", "entity_type": "company", "entity_key": props["name"],
          "payload": {"properties": props}, "source": source, "observed_at": at}
    if confidence is not None:
        ev["confidence"] = confidence
    return ev


def test_contradictions_tool_surfaces_both_sides(monkeypatch):
    d = _setup(monkeypatch)
    try:
        S.ingest([
            _ent({"name": "Acme", "status": "customer", "tags": "enterprise"},
                 source="contract.pdf", at="2026-06-01T00:00:00+00:00", confidence=0.9),
            _ent({"name": "Acme", "status": "churned", "tags": "smb"},
                 source="slack", at="2026-06-08T00:00:00+00:00", confidence=0.8),
        ])
        out = S.contradictions()
        assert out["watched"] == {"company": ["status"]}
        assert out["contradiction_count"] == 1
        c = out["contradictions"][0]
        assert (c["entity_type"], c["property"], c["name"]) == ("company", "status", "Acme")
        # BOTH sides, each with its own source -- nothing silently dropped.
        assert [v["value"] for v in c["values"]] == ["churned", "customer"]
        assert {v["sources"][0]["source"] for v in c["values"]} == {"slack", "contract.pdf"}
        assert c["gap_days"] == 7.0
        # `tags` disagrees too, but nobody declared it single-valued -> no noise.
        assert all(x["property"] == "status" for x in out["contradictions"])
        assert "metadata" in out["notice"]
    finally:
        _teardown(d)


def test_contradictions_tool_says_so_when_nothing_is_watched(monkeypatch):
    d = _setup(monkeypatch)
    try:
        out = S.contradictions(property="tags")
        assert out["watched"] == {}
        assert out["contradiction_count"] == 0
        assert "single_valued" in out["notice"]
    finally:
        _teardown(d)


def test_contradictions_tool_is_registered_read_only():
    from tests.mcp_surface import assert_read_verb
    assert_read_verb("contradictions")
