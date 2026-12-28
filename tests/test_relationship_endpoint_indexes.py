"""SF-2 (pre-launch scale audit): the `relationship` table PK is
(rel_key, from_entity_id, to_entity_id) — leading column rel_key — so endpoint-only queries
(relationships_with_endpoints / relationships_by_triples / _compute_changed's O(batch) sweep,
which runs on EVERY incremental projection) full-table-scanned. The claimed "keyed on the
indexed endpoint columns" index did not exist. This adds secondary indexes on from_entity_id
and to_entity_id via the shared migration ladder, on BOTH backends.
"""
import shutil
import tempfile

import pytest

from canongraph.backends.log_base import SCHEMA_VERSION
from canongraph.backends.sqlite_log_store import SqliteLogStore
from canongraph.topology import load_topology


def _topo_kwargs():
    t = load_topology("topologies/buyout-pe.yaml")
    return dict(resolution=t.resolution_map(),
                entity_types=[e.key for e in t.entities],
                relationships={r.key: (r.from_, r.to) for r in t.relationships})


def _sqlite_rel_indexes(store):
    rows = store.query(
        "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='relationship'")
    return {r["name"] for r in rows}


def _seed_edge(store):
    """A company -> sector edge, materialized, so endpoint queries have a real row to return."""
    store.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "payload": {"properties": {"name": "Acme"}}},
        {"kind": "entity", "entity_type": "sector", "entity_key": "Cyber",
         "payload": {"properties": {"name": "Cyber"}}},
        {"kind": "relationship", "payload": {"rel_key": "in_sector",
            "from_type": "company", "from_key": "Acme", "to_type": "sector",
            "to_key": "Cyber", "properties": {}}},
    ])
    store.replay()


# ---------------------------------------------------------------- SQLite (embedded)

def test_sqlite_migration_creates_endpoint_indexes():
    d = tempfile.mkdtemp()
    try:
        s = SqliteLogStore(f"{d}/log.sqlite", **_topo_kwargs())
        s.init_schema()
        assert s.schema_version() == SCHEMA_VERSION
        idx = _sqlite_rel_indexes(s)
        assert "relationship_from_entity_id_idx" in idx
        assert "relationship_to_entity_id_idx" in idx
        s.close()
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_sqlite_migration_idempotent_on_populated_db():
    """Re-running init_schema on an already-populated, already-migrated DB is a no-op and the
    indexes still exist (mirrors a pre-existing DB upgrading through the ladder)."""
    d = tempfile.mkdtemp()
    try:
        s = SqliteLogStore(f"{d}/log.sqlite", **_topo_kwargs())
        s.init_schema()
        _seed_edge(s)
        s.init_schema()   # idempotent re-run
        s.init_schema()
        assert s.schema_version() == SCHEMA_VERSION
        idx = _sqlite_rel_indexes(s)
        assert {"relationship_from_entity_id_idx", "relationship_to_entity_id_idx"} <= idx
        # exactly one schema_version row per version (no double-apply)
        rows = s.query("SELECT version, COUNT(*) AS c FROM schema_version GROUP BY version")
        assert rows and all(r["c"] == 1 for r in rows)
        s.close()
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_sqlite_endpoint_queries_correct_after_migration():
    d = tempfile.mkdtemp()
    try:
        s = SqliteLogStore(f"{d}/log.sqlite", **_topo_kwargs())
        s.init_schema()
        _seed_edge(s)
        acme = s.find_endpoint_id("company", "Acme")
        cyber = s.find_endpoint_id("sector", "Cyber")
        by_from = s.relationships_with_endpoints({acme})
        by_to = s.relationships_with_endpoints({cyber})
        assert [(r["rel_key"], r["from_entity_id"], r["to_entity_id"]) for r in by_from] \
            == [("in_sector", acme, cyber)]
        assert [(r["rel_key"], r["from_entity_id"], r["to_entity_id"]) for r in by_to] \
            == [("in_sector", acme, cyber)]
        triples = s.relationships_by_triples([("in_sector", acme, cyber)])
        assert len(triples) == 1
        s.close()
    finally:
        shutil.rmtree(d, ignore_errors=True)
