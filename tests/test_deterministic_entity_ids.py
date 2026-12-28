"""Entity ids are a pure function of the log (Phase 1, deliverable 1).

`rebuild(log) == projection` used to hold only against the EXISTING database file: ids were
`uuid4`, persisted in `entity_identifier`, and that table survived replay precisely so a rebuild
would find the same random ids again. Replaying the same log into an EMPTY database minted a
different id for every entity — so the log alone was not a backup, team sync could not agree on an
id, and "rebuild from the log" silently meant "rebuild from the log plus this one table".

An id is now `"<type>:" + sha256(type NUL normalized-natural-key)[:16]`, and replay clears
`entity_identifier` like every other derived table. These tests pin the property that matters:
replaying the log into a fresh database reproduces the live database's identity tables BYTE FOR
BYTE, through aliases, merges, retractions, relationship-only endpoint slots and document links.
"""
import json
import os
import sqlite3

import pytest

from canongraph.backends.log_base import deterministic_entity_id
from canongraph.backends.sqlite_log_store import SqliteLogStore
from canongraph.topology import load_topology


def _open(path):
    t = load_topology("topologies/buyout-pe.yaml")
    s = SqliteLogStore(path, resolution=t.resolution_map(),
                       entity_types=[e.key for e in t.entities],
                       relationships={r.key: (r.from_, r.to) for r in t.relationships},
                       personal_names=t.personal_name_map())
    s.init_schema()
    return s


def _ent(etype, **props):
    return {"kind": "entity", "entity_type": etype, "entity_key": props.get("name") or
            props.get("codename"), "payload": {"properties": props}}


def _rel(rel_key, ft, fk, tt, tk, **props):
    return {"kind": "relationship", "payload": {"rel_key": rel_key, "from_type": ft,
            "from_key": fk, "to_type": tt, "to_key": tk, "properties": props}}


def _identity_tables(store):
    """Every identity-bearing derived table, as sorted plain tuples — what "byte-identical"
    means here. entity_identifier is included on purpose: it is the table that used to survive
    replay and therefore the one that made a fresh-DB replay diverge."""
    conn = store._conn
    out = {}
    for table, cols in (("entity", "entity_id, entity_type, natural_key, properties, "
                                   "property_confidence, demoted"),
                        ("relationship", "rel_key, from_entity_id, to_entity_id, properties, demoted"),
                        ("entity_identifier", "entity_type, source, source_id, entity_id"),
                        ("document", "doc_id, source, text, links")):
        out[table] = sorted(tuple(r) for r in conn.execute(f"SELECT {cols} FROM {table}").fetchall())
    return out


def _build_live(path):
    """A live store driven the way the server drives one: plain batches materialize
    incrementally; markers (alias / merge / retraction) full-replay."""
    s = _open(path)
    s.append_events([_ent("company", name="Aegis Cloud"), _ent("sector", name="Cybersecurity"),
                     _ent("deal", codename="Aurora"),
                     _rel("targets", "deal", "Aurora", "company", "Aegis Cloud"),
                     _rel("in_sector", "company", "Aegis Cloud", "sector", "Cybersecurity")])
    s.apply_incremental()
    # A relationship whose endpoint has no entity event (yet): mints a slot only.
    s.append_events([_rel("targets", "deal", "Borealis", "company", "Beacon Labs")])
    s.apply_incremental()
    s.append_events([_ent("company", name="Aegis Cloud Inc"), _ent("company", name="Acme")])
    s.apply_incremental()
    s.append_events([{"kind": "merge", "payload": {"entity_type": "company",
                      "loser_key": "Aegis Cloud Inc", "winner_key": "Aegis Cloud",
                      "actor": "user"}}])
    s.replay()
    s.append_events([{"kind": "alias", "payload": {"entity_type": "company", "alias_key": "AC",
                      "canonical_key": "Acme", "actor": "user"}}])
    s.replay()
    s.append_events([_ent("company", name="Doomed Co")])
    s.apply_incremental()
    s.retract_entity("company", "Doomed Co")
    s.replay()
    # An edge to an endpoint that exists ONLY as the slot this edge minted — then retracted. The
    # log no longer mentions `Ghost Co` at all, so no replay may remember it either.
    s.append_events([_rel("targets", "deal", "Aurora", "company", "Ghost Co")])
    s.apply_incremental()
    s.retract_relationship("targets", "Aurora", "Ghost Co")
    s.replay()
    s.append_events([{"kind": "document", "payload": {
        "doc_id": "memo", "source": "cim", "text": "Aurora targets Aegis Cloud.",
        "links": [{"entity_type": "company", "entity_key": "Aegis Cloud Inc"}]}}])
    s.apply_incremental()
    s.append_events([_ent("company", name="Beacon Labs")])
    s.apply_incremental()
    return s


def _copy_log_into_fresh(src, dst_path):
    """The log ALONE, carried to an empty database — nothing derived comes along."""
    dst = _open(dst_path)
    rows = src._conn.execute(
        "SELECT event_id, ts, kind, entity_type, entity_key, payload, source, confidence, "
        "verified, idem_key FROM event_log ORDER BY event_id").fetchall()
    with dst._transaction():
        dst._conn.executemany(
            "INSERT INTO event_log (event_id, ts, kind, entity_type, entity_key, payload, source, "
            "confidence, verified, idem_key) VALUES (?,?,?,?,?,?,?,?,?,?)", [tuple(r) for r in rows])
    return dst


def test_replay_into_an_empty_database_reproduces_every_identity_byte_for_byte(tmp_path):
    """THE GATE. DELIBERATE-BREAK (applied, failed, restored): minting `uuid4().hex[:12]` again in
    `LogStoreBase._mint_entity_id` — every entity/relationship/identifier row differed. Separately:
    dropping `DELETE FROM entity_identifier` from SqliteLogStore.replay() — the live store kept the
    `Ghost Co` slot minted by an edge that was later retracted, which the log alone cannot
    reproduce, and entity_identifier differed."""
    live = _build_live(str(tmp_path / "live.sqlite"))
    fresh = _copy_log_into_fresh(live, str(tmp_path / "fresh.sqlite"))
    fresh.replay()
    a, b = _identity_tables(live), _identity_tables(fresh)
    assert a["entity"] and a["relationship"] and a["entity_identifier"]
    for table in a:
        assert a[table] == b[table], f"{table} differs after replay-from-log-alone"
    live.close(); fresh.close()


def test_a_live_database_equals_its_own_full_replay(tmp_path):
    """Incremental materialization and a full replay mint the SAME ids (no persisted state is
    load-bearing any more). DELIBERATE-BREAK (applied, failed, restored): the uuid4 mint — the
    replay re-minted every id the incremental path had already handed out."""
    live = _build_live(str(tmp_path / "live.sqlite"))
    before = _identity_tables(live)
    live.replay()
    assert _identity_tables(live) == before
    live.close()


def test_ids_are_the_documented_hash_of_type_and_normalized_key(tmp_path):
    s = _open(str(tmp_path / "log.sqlite"))
    s.append_events([_ent("company", name="  Aegis   CLOUD ")])
    s.apply_incremental()
    eid = s.find_endpoint_id("company", "Aegis Cloud")
    norm = s._natural_key("company", "Aegis Cloud")
    assert eid == deterministic_entity_id("company", norm)
    assert eid.startswith("company:") and len(eid.split(":", 1)[1]) == 16
    # Pure function: nothing about the store, the time, or the event id goes in.
    assert deterministic_entity_id("company", norm) == eid
    assert deterministic_entity_id("sector", norm) != eid
    s.close()


def test_a_legacy_uuid_database_is_rekeyed_on_open(tmp_path):
    """An existing memory minted uuid4 ids. Opening it must re-key every identity-bearing row to
    the deterministic id — the same ids a replay of its log would now produce — so the live DB and
    its own log agree from the first open onward. DELIBERATE-BREAK (applied, failed, restored):
    skipping `_rekey_legacy_entity_ids` in migrate() — the reopened store kept `company:<uuid>`
    and differed from its replay."""
    path = str(tmp_path / "legacy.sqlite")
    s = _build_live(path)
    # Rewrite every id into the legacy uuid shape, exactly as an old build would have left it.
    conn = s._conn
    ids = [r[0] for r in conn.execute("SELECT DISTINCT entity_id FROM entity_identifier "
                                      "WHERE source='natural_key'").fetchall()]
    legacy = {eid: f"{eid.split(':', 1)[0]}:{os.urandom(6).hex()}" for eid in ids}
    with s._transaction():
        for new, old in legacy.items():
            conn.execute("UPDATE entity SET entity_id=? WHERE entity_id=?", (old, new))
            conn.execute("UPDATE relationship SET from_entity_id=? WHERE from_entity_id=?", (old, new))
            conn.execute("UPDATE relationship SET to_entity_id=? WHERE to_entity_id=?", (old, new))
            conn.execute("UPDATE entity_identifier SET entity_id=? WHERE entity_id=?", (old, new))
            conn.execute("UPDATE entity_identifier SET source_id=? WHERE source='merged_into' "
                         "AND source_id=?", (old, new))
        conn.execute("DELETE FROM schema_version WHERE version >= 15")
    s.close()
    reopened = _open(path)
    rekeyed = _identity_tables(reopened)
    assert not any(eid in rekeyed["entity"][i] for i in range(len(rekeyed["entity"]))
                   for eid in legacy.values())
    reopened.replay()
    assert _identity_tables(reopened) == rekeyed
    reopened.close()
