"""Phase 1 gates: the embedded engine runs with NO Kùzu, and a pre-Phase-1 memory migrates itself.

1. `import canongraph.server` and a full ingest -> search -> view-data round trip succeed in a
   process where `import kuzu` is impossible (`sys.modules['kuzu'] = None`) — the frozen sidecar
   no longer bundles it.
2. Opening a memory written by an older build — uuid entity ids, a positional-id keyword index and
   vector store, no mention table, a `graph.kuzu` beside the log — just works: projections are
   rebuilt from the log on first open, ids become deterministic, and `graph.kuzu` is left exactly
   as it was (the user's file; never deleted as a side effect of an upgrade).
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent

_ROUND_TRIP = r"""
import json, os, sys
sys.modules["kuzu"] = None                     # any `import kuzu` now raises ImportError
import canongraph.server as S
from canongraph import profile as P
from canongraph.viewer import read_view_data
P.create_profile("nokuzu", topology_src="topologies/buyout-pe.yaml")
P.set_active_profile("nokuzu")
S._reset_backend()
S.ingest(events=[{"kind": "entity", "entity_type": "company", "entity_key": "Aegis",
                  "payload": {"properties": {"name": "Aegis"}}}])
S.ingest_document(doc_id="memo", text="Aegis builds parking garages across Europe.",
                  links=[{"entity_type": "company", "entity_key": "Aegis"}])
hit = S.search("parking garages", top_k=1)["passages"][0]
data = read_view_data(P.resolve_profile(explicit="nokuzu"))
print(json.dumps({"doc": hit["doc_id"], "cited": hit["cited"],
                  "mentions": [m["name"] for m in hit["mentions"]],
                  "kuzu_loaded": "kuzu" in sys.modules and sys.modules["kuzu"] is not None,
                  "graph_kuzu": os.path.exists(os.path.join(P.profile_dir("nokuzu"), "graph.kuzu")),
                  "view_keys": sorted(data)[:50]}))
"""


def test_the_embedded_engine_runs_end_to_end_without_kuzu(tmp_path):
    """DELIBERATE-BREAK (applied, failed, restored): an `import kuzu` in the factory's embedded
    branch — the subprocess died with ImportError."""
    env = {**os.environ, "CANONGRAPH_HOME": str(tmp_path / "home"),
           "PYTHONPATH": str(REPO_ROOT)}
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        env.pop(v, None)
    out = subprocess.run([sys.executable, "-c", _ROUND_TRIP], cwd=str(REPO_ROOT), env=env,
                         capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-3000:]
    res = json.loads(out.stdout.strip().splitlines()[-1])
    assert res["doc"] == "memo" and res["cited"] is True
    assert res["mentions"] == ["Aegis"]
    assert res["kuzu_loaded"] is False and res["graph_kuzu"] is False
    assert res["view_keys"]


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as srv
    from canongraph import profile as P
    P.create_profile("legacy", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("legacy")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


def _make_it_legacy(S):
    """Rewind a freshly written memory to what an older build left on disk."""
    data_dir = S._resolved().data_dir
    log, graph = S._backend()
    conn = log._conn
    # 1. uuid-shaped entity ids (the v15 re-key's input).
    ids = [r[0] for r in conn.execute(
        "SELECT entity_id FROM entity_identifier WHERE source='natural_key'").fetchall()]
    with log._transaction():
        for new in ids:
            old = f"{new.split(':', 1)[0]}:{os.urandom(6).hex()}"
            conn.execute("UPDATE entity SET entity_id=? WHERE entity_id=?", (old, new))
            conn.execute("UPDATE relationship SET from_entity_id=? WHERE from_entity_id=?", (old, new))
            conn.execute("UPDATE relationship SET to_entity_id=? WHERE to_entity_id=?", (old, new))
            conn.execute("UPDATE entity_identifier SET entity_id=? WHERE entity_id=?", (old, new))
        # 2. no mention table, schema before v15.
        conn.execute("DROP TABLE mention")
        conn.execute("DELETE FROM schema_version WHERE version >= 15")
    # 3. the old keyword index: positional ids, old row shape.
    with log._lock:
        for t in ("chunk_fts", "chunk_fts2", "chunk_ctx", "index_meta"):   # cg71 tables: not in an old memory
            conn.execute(f"DROP TABLE IF EXISTS {t}")
        conn.execute("CREATE VIRTUAL TABLE chunk_fts USING fts5(chunk_id UNINDEXED, doc_id "
                     "UNINDEXED, source UNINDEXED, text, tokenize='porter unicode61')")
        conn.execute("INSERT INTO chunk_fts (chunk_id, doc_id, source, text) VALUES "
                     "('memo#c0', 'memo', 'memo', 'stale positional row')")
    # 4. the old vector store: positional ids only.
    rag = graph._ensure_rag()
    for cid in list(rag.stored_chunk_ids()):
        rag.delete_chunks([cid])
    rag.upsert_chunks([{"chunk_id": "memo#c0", "doc_id": "memo", "text": "stale",
                        "embedding": [0.0] * rag._dim}])
    # 5. a graph.kuzu beside the log, as every pre-Phase-1 memory has.
    kz = Path(data_dir) / "graph.kuzu"
    kz.write_bytes(b"KUZU-LEGACY-BYTES")
    graph.close(); log.close()
    S._reset_backend()
    return kz


def test_an_old_memory_with_graph_kuzu_migrates_on_first_open(S):
    """DELIBERATE-BREAK (applied, failed, restored): removing the `_catch_up_projection` call from
    server._backend() — the first search after the upgrade hit the stale positional index."""
    S.ingest(events=[{"kind": "entity", "entity_type": "company", "entity_key": "Aegis",
                      "payload": {"properties": {"name": "Aegis"}}}])
    S.ingest_document(doc_id="memo", text="Aegis builds parking garages across Europe.",
                      links=[{"entity_type": "company", "entity_key": "Aegis"}])
    kz = _make_it_legacy(S)
    before = kz.read_bytes()

    hit = S.search("parking garages", top_k=1)["passages"][0]       # first open after upgrade
    assert hit["doc_id"] == "memo" and hit["cited"] is True
    assert hit["chunk_id"].startswith("chunk:docver:memo:")
    assert [m["name"] for m in hit["mentions"]] == ["Aegis"]
    log, graph = S._backend()
    ids = graph._ensure_rag().stored_chunk_ids()
    assert ids and all(c.startswith("chunk:") for c in ids)           # positional rows gone
    assert all(r["chunk_id"].startswith("chunk:") for r in log.query("SELECT chunk_id FROM chunk_fts2"))
    eid = log.find_endpoint_id("company", "Aegis")
    from canongraph.backends.log_base import deterministic_entity_id
    assert eid == deterministic_entity_id("company", log._natural_key("company", "Aegis"))
    assert kz.read_bytes() == before                                  # the user's file, untouched
