"""Task 3a-iii — ADVISORY unknown-property warnings on the write path.

`ingest` succeeds unchanged (append-only log; a drifted key must never block a fact) but its
response carries `property_warnings` when an event's payload.properties uses a key the
topology doesn't declare — naming the closest declared key — because an undeclared property
is silently DROPPED from the graph projection (declared columns only) and the user was never
told. Declared synonyms never warn: they canonicalized at append (Task 3a-i).

Strict rejection is OPT-IN via CG_STRICT_PROPERTIES=reject (enforced at append, batch-atomic).
Advisory is the default because the generic starter topology grows via `extend`, which is
admin-gated and suppressed by CANONGRAPH_LOCK_MEMORIES — strict-by-default would leave a
writer-role or locked-memories user with no legal move.

Runs on the EMBEDDED backend (profile wiring, zero external services), mirroring
test_server_name_warnings.py.
"""
import pytest


@pytest.fixture()
def emb_server(tmp_path, monkeypatch):
    """An isolated embedded profile (buyout-pe topology) served by canongraph.server."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("me", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("me")
    S._reset_backend()
    yield S
    S._reset_backend()


_SYN_TOPOLOGY = """\
vertical: syn-test
entities:
  - key: person
    label: Person
    properties: [name, role, email]
    resolution_keys: [name]
    synonyms:
      role: [title, position]
  - key: company
    label: Company
    properties: [name]
    resolution_keys: [name]
relationships:
  - key: works_at
    from: person
    to: company
    rel_type: WORKS_AT
    synonyms: [employed_by]
"""


@pytest.fixture()
def syn_server(tmp_path, monkeypatch):
    """An isolated embedded profile whose topology declares property + rel synonyms."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES"):
        monkeypatch.delenv(v, raising=False)
    topo = tmp_path / "syn.yaml"
    topo.write_text(_SYN_TOPOLOGY)
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("syn", topology_src=str(topo))
    P.set_active_profile("syn")
    S._reset_backend()
    yield S
    S._reset_backend()


# ── advisory warnings (the default) ──────────────────────────────────────────────────────


def test_unknown_key_warns_but_ingest_succeeds(emb_server):
    S = emb_server
    out = S.ingest([{"kind": "entity", "entity_type": "deal", "entity_key": None,
                     "payload": {"properties": {"codename": "Neptune", "codname": "typo"}}}])
    assert out["appended"] == 1                          # the write NEVER blocks
    (w,) = out["property_warnings"]
    assert w["kind"] == "entity" and w["entity_type"] == "deal"
    assert w["property"] == "codname"
    assert "not a declared property" in w["warning"]
    assert w["did_you_mean"] == "codename"               # via _name_similarity


def test_losing_synonym_in_a_collision_is_warned_not_silent(syn_server):
    """REGRESSION companion to test_synonym_canonicalization's collision test. `role:
    [title, position]` means only ONE of them may fold; the loser keeps its raw key and so will
    NOT reach the graph. The advisory must say so — a value sitting in the log that silently
    never projects is the exact failure mode this warning exists to end. The WINNER must not
    warn, since it did land."""
    S = syn_server
    out = S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": None,
                     "payload": {"properties": {"name": "Ada", "title": "CEO",
                                                "position": "Chief of Staff"}}}])
    assert out["appended"] == 1
    (w,) = out["property_warnings"]                 # exactly one: the loser only
    assert w["property"] == "title"                 # 'position' folded (first by sort order)
    assert w["did_you_mean"] == "role"


def test_a_lone_synonym_still_never_warns(syn_server):
    """The ordinary case must stay quiet: one synonym, no competition, it folds and lands."""
    S = syn_server
    out = S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": None,
                     "payload": {"properties": {"name": "Ada", "title": "CEO"}}}])
    assert "property_warnings" not in out


def test_declared_keys_produce_no_property_warnings_key(emb_server):
    """Byte-identical response when the vocabulary is clean."""
    S = emb_server
    out = S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": None,
                     "payload": {"properties": {"name": "Acme", "hq": "Denver"}}}])
    assert "property_warnings" not in out


def test_warning_deduped_per_batch(emb_server):
    S = emb_server
    ev = {"kind": "entity", "entity_type": "company", "entity_key": None,
          "payload": {"properties": {"name": "Acme", "revnue": "10"}}}
    out = S.ingest([dict(ev),
                    {**dict(ev), "payload": {"properties": {"name": "Globex", "revnue": "9"}}}])
    assert len(out["property_warnings"]) == 1


def test_relationship_property_unknown_key_warns_with_rel_key(emb_server):
    """Rel properties are dropped at projection exactly like entity properties — same truth-
    telling, labeled by rel_key."""
    S = emb_server
    out = S.ingest([
        {"kind": "entity", "entity_type": "deal", "entity_key": None,
         "payload": {"properties": {"codename": "Neptune"}}},
        {"kind": "entity", "entity_type": "advisor", "entity_key": None,
         "payload": {"properties": {"name": "GS"}}},
        {"kind": "relationship", "payload": {
            "rel_key": "advised_by", "from_type": "deal", "from_key": "Neptune",
            "to_type": "advisor", "to_key": "GS", "properties": {"fees": "2.0"}}}])
    (w,) = out["property_warnings"]
    assert w["kind"] == "relationship" and w["rel_key"] == "advised_by"
    assert w["property"] == "fees"
    assert w["did_you_mean"] == "fee"


def test_declared_synonym_never_warns_and_canonicalizes(syn_server):
    S = syn_server
    out = S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": None,
                     "payload": {"properties": {"name": "Ada", "title": "CEO"}}}])
    assert "property_warnings" not in out
    (ev,) = [e for e in S._store().read_events() if e["kind"] == "entity"]
    assert ev["payload"]["properties"].get("role") == "CEO"   # the LOG holds canonical form
    assert "title" not in ev["payload"]["properties"]


def test_synonym_collision_warns_and_points_at_the_canonical(syn_server):
    """Event carries BOTH the canonical and its synonym: the canonical wins, the synonym stays
    under its raw key (never silently dropped) — and the warning names the canonical."""
    S = syn_server
    out = S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": None,
                     "payload": {"properties": {"name": "Ada", "role": "CEO",
                                                "title": "Chief"}}}])
    (w,) = out["property_warnings"]
    assert w["property"] == "title"
    assert w["did_you_mean"] == "role"


def test_rel_synonym_event_checks_against_the_canonical_rel(syn_server):
    """An event written under a rel synonym is judged against the CANONICAL rel's declared
    properties (the synonym canonicalized at append) — no spurious warning."""
    S = syn_server
    out = S.ingest([
        {"kind": "entity", "entity_type": "person", "entity_key": None,
         "payload": {"properties": {"name": "Ada"}}},
        {"kind": "entity", "entity_type": "company", "entity_key": None,
         "payload": {"properties": {"name": "Acme"}}},
        {"kind": "relationship", "payload": {
            "rel_key": "employed_by", "from_type": "person", "from_key": "Ada",
            "to_type": "company", "to_key": "Acme"}}])
    assert "property_warnings" not in out
    rels = [e for e in S._store().read_events() if e["kind"] == "relationship"]
    assert rels[0]["payload"]["rel_key"] == "works_at"


# ── strict mode (opt-in) ─────────────────────────────────────────────────────────────────


def test_strict_mode_rejects_with_did_you_mean_and_appends_nothing(emb_server, monkeypatch):
    S = emb_server
    monkeypatch.setenv("CG_STRICT_PROPERTIES", "reject")
    with pytest.raises(ValueError, match="did you mean 'codename'"):
        S.ingest([{"kind": "entity", "entity_type": "deal", "entity_key": None,
                   "payload": {"properties": {"codename": "Neptune", "codname": "x"}}}])
    # batch-atomic: nothing leaked in (the Phase 4 schema baseline written at first open is not
    # part of the batch)
    from canongraph.schema_log import SCHEMA_KINDS
    assert [e for e in S._store().read_events() if e["kind"] not in SCHEMA_KINDS] == []


def test_strict_mode_never_fires_on_a_declared_synonym(syn_server, monkeypatch):
    """Canonicalization runs BEFORE validation, so a declared synonym is legal even under
    strict mode — strictness constrains genuinely unknown keys only."""
    S = syn_server
    monkeypatch.setenv("CG_STRICT_PROPERTIES", "reject")
    out = S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": None,
                     "payload": {"properties": {"name": "Ada", "position": "CTO"}}}])
    assert out["appended"] == 1


def test_strict_mode_accepts_declared_keys(emb_server, monkeypatch):
    S = emb_server
    monkeypatch.setenv("CG_STRICT_PROPERTIES", "reject")
    out = S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": None,
                     "payload": {"properties": {"name": "Acme", "hq": "Denver"}}}])
    assert out["appended"] == 1
