"""Task 3a × Fable #17 — team-sync import BYPASSES vocabulary canonicalization.

import_segment pre-computes each incoming event's idem_key over the WIRE payload and dedups
re-imports against it. If append canonicalized an imported payload (a sender on an older
engine, or a topology copy without the importer's synonyms), the STORED idem_key would diverge
from the wire key and every re-sync would re-append the same facts forever. So imported events
are replicated byte-verbatim (append_events(..., canonicalize=False)) — content-address
fidelity beats vocabulary discipline for replication; local writes keep the default fold.
"""
import pytest

from canongraph import sync
from canongraph.backends.sqlite_log_store import SqliteLogStore
from canongraph.topology import EntityDef, RelationshipDef, Topology

KEY = "team-shared-secret-key"


def _topology() -> Topology:
    """person/company with a role synonym + a works_at rel synonym. Synonyms are EXCLUDED from
    schema_fingerprint, so this fingerprint also matches a sender's synonym-free copy."""
    return Topology(
        vertical="t",
        entities=[
            EntityDef(key="person", label="Person", properties=["name", "role"],
                      synonyms={"role": ["title"]}),
            EntityDef(key="company", label="Company", properties=["name"]),
        ],
        relationships=[
            RelationshipDef(key="works_at", **{"from": "person"}, to="company",
                            rel_type="WORKS_AT", synonyms=["employed_by"]),
        ])


def _store(tmp_path, name, *, with_synonyms):
    """A store for one teammate. `with_synonyms=False` models a sender whose engine/topology
    predates the synonym declarations (the drifted-key source)."""
    t = _topology()
    kw = dict(resolution=t.resolution_map(),
              entity_types=[e.key for e in t.entities],
              relationships={r.key: (r.from_, r.to) for r in t.relationships})
    if with_synonyms:
        kw.update(property_synonyms=t.property_synonym_map(),
                  rel_synonyms=t.rel_synonym_map(),
                  entity_properties=t.entity_property_map(),
                  rel_properties=t.rel_property_map())
    s = SqliteLogStore(str(tmp_path / f"{name}.sqlite"), **kw)
    s.init_schema()
    return s


@pytest.fixture()
def sender_receiver(tmp_path):
    sender = _store(tmp_path, "sender", with_synonyms=False)
    receiver = _store(tmp_path, "receiver", with_synonyms=True)
    yield sender, receiver
    sender.close()
    receiver.close()


def test_imported_payload_lands_byte_verbatim(sender_receiver):
    sender, receiver = sender_receiver
    sender.append_events([{"kind": "entity", "entity_type": "person", "entity_key": None,
                           "payload": {"properties": {"name": "Ada", "title": "CEO"}}}])
    seg = sync.build_segment(sender, _topology(), actor="alice", key=KEY)
    out = sync.import_segment(receiver, seg, KEY, _topology())
    assert out["appended"] == 1
    (ev,) = receiver.read_events()
    # The drifted key is preserved exactly as sent — NOT folded to `role` — because the
    # stored bytes must content-address identically to the wire bytes.
    assert ev["payload"]["properties"]["title"] == "CEO"
    assert "role" not in ev["payload"]["properties"]
    assert ev["idem_key"] == seg["events"][0]["idem_key"]


def test_reimport_appends_zero(sender_receiver):
    """The invariant the bypass protects: re-syncing the same segment is a no-op forever,
    even though the receiver's synonym map WOULD fold the payload on a local write."""
    sender, receiver = sender_receiver
    sender.append_events([{"kind": "entity", "entity_type": "person", "entity_key": None,
                           "payload": {"properties": {"name": "Ada", "title": "CEO"}}}])
    seg = sync.build_segment(sender, _topology(), actor="alice", key=KEY)
    assert sync.import_segment(receiver, seg, KEY, _topology())["appended"] == 1
    again = sync.import_segment(receiver, seg, KEY, _topology())
    assert again["appended"] == 0 and again["skipped"] == 1


def test_local_writes_on_the_receiver_still_canonicalize(sender_receiver):
    """The bypass is import-only: the receiver's own writes keep the default fold."""
    _, receiver = sender_receiver
    receiver.append_events([{"kind": "entity", "entity_type": "person", "entity_key": None,
                             "payload": {"properties": {"name": "Grace", "title": "RADM"}}}])
    (ev,) = receiver.read_events()
    assert ev["payload"]["properties"] == {"name": "Grace", "role": "RADM"}
