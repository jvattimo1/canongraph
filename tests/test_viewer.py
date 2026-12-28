"""Read-only viewer data layer: the snapshot read and document labels."""
import os

import pytest


@pytest.fixture()
def home(monkeypatch, tmp_path):
    """Isolated CANONGRAPH_HOME with ambient CG_* cleared (same pattern as test_cli)."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    return str(tmp_path)


def _seed_default_profile():
    """Create the 'default' profile, seed its log store with entities, a relationship,
    and a document, replay to materialize state, and return the resolved profile."""
    from canongraph import profile as P
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    from canongraph.topology import load_topology

    # Seed the 'default' profile with the buyout-pe topology explicitly so this viewer
    # coverage keeps exercising PE entities (company/sector/in_sector) regardless of what
    # the bundled default starter topology is.
    P.create_profile("default", topology_src="topologies/buyout-pe.yaml")
    resolved = P.resolve_profile()
    t = load_topology(resolved.topology_path)
    log = SqliteLogStore(
        os.path.join(resolved.data_dir, "log.sqlite"),
        resolution=t.resolution_map(),
        entity_types=[e.key for e in t.entities],
        relationships={r.key: (r.from_, r.to) for r in t.relationships})
    log.init_schema()
    long_text = "X" * 900
    log.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "payload": {"properties": {"name": "Acme", "hq": "NYC"}}},
        {"kind": "entity", "entity_type": "sector", "entity_key": "SaaS",
         "payload": {"properties": {"name": "SaaS"}}},
        {"kind": "relationship", "entity_type": None, "entity_key": None,
         "payload": {"rel_key": "in_sector", "from_type": "company", "from_key": "Acme",
                     "to_type": "sector", "to_key": "SaaS", "properties": {}}},
        {"kind": "document", "entity_type": None, "entity_key": None,
         "payload": {"doc_id": "doc-1", "source": "memo.txt", "text": long_text, "links": []}},
    ])
    log.replay()
    log.close()
    return resolved


def test_read_view_data_returns_snapshot(home):
    from canongraph.viewer import read_view_data
    resolved = _seed_default_profile()

    data = read_view_data(resolved)

    assert data["profile"] == "default"
    assert data["backend"] == "embedded"

    # SF-1: the trimmed payload carries only what the client reads — the whole entities/
    # relationships/documents/counts arrays (duplicated by the graph, never read) are gone.
    assert set(data.keys()) == {
        "profile", "backend", "recent", "graph", "types", "head", "time_range", "corpus_tokens"}
    for dropped in ("entities", "relationships", "documents", "counts"):
        assert dropped not in data, dropped

    # the interactive graph carries the entities (as nodes), the relationship edge, and the doc
    node_types = {n["type"] for n in data["graph"]["nodes"]}
    assert {"company", "sector", "document"} <= node_types
    acme = next(n for n in data["graph"]["nodes"] if n["type"] == "company")
    assert acme["label"] == "Acme"
    rels = [e for e in data["graph"]["edges"] if e["rel"] == "in_sector"]
    assert len(rels) == 1
    assert {"company", "sector"} <= set(data["types"].keys())

    # the document node never carries the full 900-char text (only a bounded label)
    assert all("X" * 400 not in str(n.get("label", "")) for n in data["graph"]["nodes"])

    # transaction-time range for the scrubber (MIN/MAX(ts)) is populated
    assert data["time_range"]["first"] and data["time_range"]["last"]
    assert data["head"] >= 4

    # recent events, newest-first, summarized (no full payload)
    assert data["recent"], "expected recent events"
    ids = [r["event_id"] for r in data["recent"]]
    assert ids == sorted(ids, reverse=True)
    for r in data["recent"]:
        assert "payload" not in r
        assert {"event_id", "ts", "kind", "summary"} <= set(r.keys())


# ------------------------------------------------------------------ document labels (nice-names P1)

class _StubLog:
    """Minimal log-store stand-in for build_graph: entities/relationships/documents only."""

    def __init__(self, documents):
        self._documents = documents

    def current_entities(self):
        return []

    def current_relationships(self):
        return []

    def current_documents(self):
        return self._documents


def test_document_label_prefers_title_for_session_sources():
    """A session-captured document (source "session:<uuid>") is labeled by its TITLE — the
    extractive headline on its first text line — never by the session-id source/doc_id."""
    from canongraph.viewer import build_graph
    uuid = "550e8400-e29b-41d4-a716-446655440000"
    g = build_graph(_StubLog([
        {"doc_id": f"session-{uuid}", "source": f"session:{uuid}",
         "text": "Please scaffold a Python CLI for me.\nDate: 2026-07-16\nSession: x\n",
         "links": []},
        {"doc_id": "doc-1", "source": "memo.txt", "text": "hello world", "links": []},
    ]))
    labels = {n["key"]: n["label"] for n in g["nodes"]}
    assert labels[f"session-{uuid}"] == "Please scaffold a Python CLI for me."
    assert labels["doc-1"] == "memo.txt"      # human sources keep winning


def test_document_label_falls_back_when_title_is_idlike():
    """If the first text line is itself id-like, fall back to source/doc_id (no fake title)."""
    from canongraph.viewer import build_graph
    g = build_graph(_StubLog([
        {"doc_id": "session-abc", "source": "session:abc",
         "text": "550e8400-e29b-41d4-a716-446655440000\nbody\n", "links": []},
    ]))
    (node,) = g["nodes"]
    assert node["label"] == "session:abc"


def test_view_is_off_the_mcp_surface():
    """The desktop app's Graph screen replaces the old MCP `view` tool; it is gone."""
    import asyncio
    import canongraph.server as S
    tools = {t.name for t in asyncio.run(S.mcp.list_tools())}
    assert "view" not in tools and not hasattr(S, "view")
