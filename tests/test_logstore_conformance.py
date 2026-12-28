import pytest

def test_append_and_read_events(log_store):
    ids = log_store.append_events([
        {"kind":"entity","entity_type":"company","entity_key":"Acme",
         "payload":{"properties":{"name":"Acme","hq":"Boston"}}}])
    assert len(ids) == 1
    evs = log_store.read_events()
    assert len(evs) == 1 and evs[0]["kind"] == "entity"

def test_batch_is_atomic(log_store):
    good = {"kind":"entity","entity_type":"company","entity_key":"A","payload":{"properties":{"name":"A"}}}
    bad  = {"kind":"entity","entity_type":"spaceship","entity_key":"X","payload":{"properties":{"name":"X"}}}
    with pytest.raises(ValueError):
        log_store.append_events([good, bad])
    assert log_store.read_events() == []

def test_replay_materializes_entities(log_store):
    log_store.append_events([{"kind":"entity","entity_type":"company","entity_key":"Acme",
                              "payload":{"properties":{"name":"Acme"}}}])
    log_store.replay()
    ents = log_store.current_entities()
    assert len(ents) == 1 and ents[0]["properties"]["name"] == "Acme"

def test_entity_properties_returns_decoded_dict(log_store):
    """Codex #4: entity_properties() returns a decoded dict on EVERY backend (never a raw
    JSON string), so resolve()'s response shape is identical on Postgres and SQLite."""
    log_store.append_events([{"kind":"entity","entity_type":"company","entity_key":"Acme",
                              "payload":{"properties":{"name":"Acme","hq":"NYC"}}}])
    log_store.replay()
    eid = log_store.current_entities()[0]["entity_id"]
    props = log_store.entity_properties(eid)
    assert isinstance(props, dict)
    assert props == {"name":"Acme","hq":"NYC"}
    assert log_store.entity_properties("company:does-not-exist") is None

def test_identity_dedup_across_normalization(log_store):
    a = log_store.resolve_entity_id("company", "Acme Inc")
    b = log_store.resolve_entity_id("company", "  acme inc ")
    assert a == b

def test_composite_endpoint_resolution(log_store):
    log_store.append_events([
        {"kind":"entity","entity_type":"company","entity_key":"Acme","payload":{"properties":{"name":"Acme"}}},
        {"kind":"entity","entity_type":"deal","entity_key":"Alpha","payload":{"properties":{"codename":"Alpha"}}},
        {"kind":"entity","entity_type":"metric","payload":{"properties":{
            "company":"Acme","name":"revenue","value":10,"period":"2024"}}},
        {"kind":"relationship","payload":{"rel_key":"has_metric","from_type":"deal","from_key":"Alpha",
            "to_type":"metric","to_key":{"company":"Acme","name":"revenue","period":"2024"}}}])
    log_store.replay()
    assert len(log_store.current_relationships()) == 1

def test_undeclared_type_rejected(log_store):
    with pytest.raises(ValueError, match="type"):
        log_store.append_events([{"kind":"entity","entity_type":"gadget","entity_key":"X",
                                  "payload":{"properties":{"name":"X"}}}])

def test_replay_atomic_on_failure(log_store):
    log_store.append_events([{"kind":"entity","entity_type":"company","entity_key":"Acme",
                              "payload":{"properties":{"name":"Acme"}}}])
    log_store.replay()
    assert len(log_store.current_entities()) == 1
    log_store._inject_raw_event(0, "entity", "company", None, {"properties":{}})
    with pytest.raises(Exception):
        log_store.replay()
    assert len(log_store.current_entities()) == 1  # rolled back — prior state survives

def test_watermark_and_head(log_store):
    assert log_store.projection_lag()["up_to_date"]
    log_store.append_events([{"kind":"entity","entity_type":"company","entity_key":"Acme",
                              "payload":{"properties":{"name":"Acme"}}}])
    lag = log_store.projection_lag()
    assert lag["lag"] >= 1 and not lag["up_to_date"]
    assert log_store.head_event_id() >= 1
    log_store.mark_projected()
    assert log_store.projection_lag()["up_to_date"]

def test_migration_and_drift(log_store):
    from canongraph.backends.log_base import SCHEMA_VERSION
    assert log_store.schema_version() == SCHEMA_VERSION
    assert log_store.schema_is_current()


def test_append_records_provenance_into_prov(log_store):
    """Plan B2 Task 1: an event carrying actor/source_doc_id/schema_version lands as
    payload['_prov'] (non-None only); source/confidence stay event columns; and _prov is
    inert to materialization (never leaks into the entity's properties)."""
    log_store.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "payload": {"properties": {"name": "Acme", "hq": "Boston"}},
         "actor": "assistant", "source_doc_id": "d1", "confidence": 0.9}])
    ev = log_store.read_events()[0]
    assert ev["payload"]["_prov"] == {"actor": "assistant", "source_doc_id": "d1"}
    assert ev["confidence"] == 0.9

    # An event with NO provenance fields gets NO _prov key at all.
    log_store.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Beta",
         "payload": {"properties": {"name": "Beta"}}}])
    ev2 = [e for e in log_store.read_events() if e["entity_key"] == "Beta"][0]
    assert "_prov" not in ev2["payload"]

    # _prov is inert to projection: replay materializes properties unchanged (no _prov leak).
    log_store.replay()
    props = {e["natural_key"]: e["properties"] for e in log_store.current_entities()}
    acme_props = next(p for k, p in props.items() if "acme" in k)
    assert acme_props == {"name": "Acme", "hq": "Boston"}
    assert "_prov" not in acme_props


def test_entity_provenance_newest_first(log_store):
    """Plan B2 Task 2: entity_provenance returns one record per contributing event, newest
    first, attributing BOTH a create and a later update to the SAME entity (resolution-derived
    key), with actor/source/confidence surfaced and no payload leak."""
    log_store.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "payload": {"properties": {"name": "Acme", "hq": "Boston"}},
         "actor": "user", "source": "memo", "confidence": 0.7}])
    log_store.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "payload": {"properties": {"name": "Acme", "hq": "NYC"}},
         "actor": "assistant", "source_doc_id": "d1", "source": "doc", "confidence": 0.95}])

    key = log_store.derive_key("company", {"name": "Acme"})
    prov = log_store.entity_provenance("company", key)
    assert len(prov) == 2                       # create + update both attributed to one entity
    assert [p["confidence"] for p in prov] == [0.95, 0.7]       # newest-first
    assert prov[0]["actor"] == "assistant" and prov[0]["source_doc_id"] == "d1"
    assert prov[0]["source"] == "doc"
    assert prov[1]["actor"] == "user" and prov[1]["source_doc_id"] is None
    # observed_at (Fable #16) defaults to the event's ts when not explicitly provided.
    assert all(p["observed_at"] == p["ts"] for p in prov)
    # No raw payload leaks into the provenance records.
    assert all("payload" not in p and "properties" not in p for p in prov)
    # The provenance keyset is pinned EXACTLY on purpose: it is a public response shape, and a
    # silent addition is how a field escapes review. Growing it is a deliberate edit, made twice
    # so far — `resolved_from` (Task 1) and `source_ref` (Task 7).
    assert all(set(p) == {"event_id", "ts", "observed_at", "source", "confidence", "actor",
                          "source_doc_id", "schema_version", "resolved_from",
                          "source_ref"} for p in prov)
    # Both are None on an ordinary write: resolved_from only when auto-resolve folded the
    # identity, source_ref only when the caller said WHERE inside a document the fact came from.
    assert all(p["resolved_from"] is None for p in prov)
    assert all(p["source_ref"] is None for p in prov)

    # Unknown entity -> empty list.
    assert log_store.entity_provenance("company", "name=nobody") == []


def test_idem_key_stamped_and_stable(log_store):
    """Fable #17: every appended event carries a content-hash idempotency key in the dedicated
    idem_key column, and the same logical fact hashes to the SAME key (content-addressed) while
    a different fact hashes differently — the basis for dedup-on-import."""
    log_store.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "payload": {"properties": {"name": "Acme", "hq": "Boston"}}, "actor": "alice"}])
    ev = log_store.read_events()[0]
    assert ev["idem_key"] and len(ev["idem_key"]) == 64          # sha256 hex
    # Recomputing over the stored event content reproduces the key (stable across instances).
    recomputed = log_store.event_idem_key(
        ev["kind"], ev["entity_type"], ev["entity_key"], ev["payload"],
        ev.get("source"), ev.get("confidence"))
    assert recomputed == ev["idem_key"]
    # A different fact -> a different key; existing_idem_keys reports which are already present.
    log_store.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Beta",
         "payload": {"properties": {"name": "Beta"}}, "actor": "alice"}])
    keys = [e["idem_key"] for e in log_store.read_events()]
    assert len(set(keys)) == 2
    assert log_store.existing_idem_keys(keys) == set(keys)
    assert log_store.existing_idem_keys(["deadbeef"]) == set()


def test_idem_key_carries_attribution(log_store):
    """The idem key hashes the payload AS STORED (including _prov), so the SAME fact observed by
    two different actors gets DISTINCT keys — both survive an exchange for entity resolution to
    fold, rather than one silently deduping the other."""
    log_store.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "payload": {"properties": {"name": "Acme"}}, "actor": "alice"}])
    log_store.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "payload": {"properties": {"name": "Acme"}}, "actor": "bob"}])
    keys = {e["idem_key"] for e in log_store.read_events()}
    assert len(keys) == 2


def _doc(doc_id, text):
    return {"kind": "document", "source": "memo",
            "payload": {"doc_id": doc_id, "text": text, "source": "memo", "links": []}}


def test_redact_document_parity(log_store):
    """Redaction is identical on both backends: the target doc's events are physically
    removed, a contentless marker is appended, other documents survive, and the marker never
    materializes on replay. Runs against Postgres AND SQLite via the parametrized fixture."""
    log_store.append_events([_doc("d1", "secret alpha content"),
                             _doc("d2", "public beta content")])
    removed = log_store.redact_document("d1")
    assert removed == 1

    evs = log_store.read_events()
    assert not any(e["kind"] == "document" and e["payload"].get("doc_id") == "d1" for e in evs)
    assert any(e["kind"] == "document" and e["payload"].get("doc_id") == "d2" for e in evs)
    markers = [e for e in evs if e["kind"] == "redaction"]
    assert len(markers) == 1
    assert markers[0]["payload"] == {"target": "d1", "actor": "user", "kind": "document"}
    assert "secret alpha content" not in str(markers[0]["payload"])

    log_store.replay()
    assert {d["doc_id"] for d in log_store.current_documents()} == {"d2"}
    # No such document -> nothing removed (but a marker is still appended for the audit trail).
    assert log_store.redact_document("nope") == 0


def test_document_recency_bounded_and_latest_wins(log_store):
    """document_recency returns {doc_id: recency datetime} for the REQUESTED doc_ids only (bounded —
    no whole-log scan): observed_at of the LATEST event per doc_id, else the append ts."""
    from canongraph.backends.log_base import LogStoreBase
    log_store.append_events([
        {"kind": "document", "observed_at": "2020-01-01T00:00:00+00:00",
         "payload": {"doc_id": "d1", "text": "one", "source": "s"}},
        {"kind": "document", "observed_at": "2024-06-01T00:00:00+00:00",
         "payload": {"doc_id": "d1", "text": "one-updated", "source": "s"}},   # latest event wins
        {"kind": "document", "payload": {"doc_id": "d2", "text": "two", "source": "s"}},  # no observed_at
    ])
    rec = log_store.document_recency(["d1", "d2", "missing"])
    assert set(rec) == {"d1", "d2"}                          # bounded; 'missing' absent
    assert rec["d1"] == LogStoreBase._parse_ts("2024-06-01T00:00:00+00:00")   # latest observed_at wins
    assert rec["d2"] is not None                             # falls back to the append ts
    assert set(log_store.document_recency(["d2"])) == {"d2"}  # only the requested doc, not d1
    assert log_store.document_recency([]) == {}
