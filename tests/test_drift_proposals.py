"""Plan 4 Task 6 — the drift producer: recurring undeclared properties propose a schema extension.

`property_warnings` is computed at write time and NEVER persisted, so recurrence has to be folded
from the LOG — where an undeclared key IS stored in the payload even though it never becomes a
graph column. There is no warnings table; the log is the only place this history exists.

This closes the loop on "users should never have to author a good topology": the schema grows from
what people actually write, with a human approving each step.
"""
import pytest


@pytest.fixture()
def S(tmp_path, monkeypatch):
    """An isolated embedded profile driving the real server write path."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as srv
    from canongraph import profile as P
    P.create_profile("drift", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("drift")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


def test_a_property_written_repeatedly_but_undeclared_becomes_a_schema_proposal(S):
    """The drift signal: users keep recording something the schema has no room for. Three writes
    is a pattern; one is a typo."""
    for i, name in enumerate(["Acme", "Beta", "Gamma"]):
        S.ingest([{"kind": "entity", "entity_type": "company",
                   "payload": {"properties": {"name": name, "ticker": f"TCK{i}"}}}])
    S.propose_drift(min_occurrences=3)
    props = S._store().proposals(origin="drift")
    assert props, "recurring undeclared property produced no proposal"
    assert "ticker" in str(props[0]["change"])
    assert props[0]["rationale"] and "3" in props[0]["rationale"], \
        "the proposal must say how often it was seen — that is the whole argument for it"


def test_a_one_off_undeclared_property_is_not_proposed(S):
    S.ingest([{"kind": "entity", "entity_type": "company",
               "payload": {"properties": {"name": "Solo", "quirk": "x"}}}])
    S.propose_drift(min_occurrences=3)
    assert not [p for p in S._store().proposals(origin="drift") if "quirk" in str(p["change"])]


def test_an_already_declared_property_never_drifts(S):
    for name in ["A", "B", "C"]:
        S.ingest([{"kind": "entity", "entity_type": "company",
                   "payload": {"properties": {"name": name}}}])
    S.propose_drift(min_occurrences=1)
    assert not [p for p in S._store().proposals(origin="drift") if "'name'" in str(p["change"])]


def test_accepting_a_drift_proposal_actually_grows_the_schema(S):
    """The loop has to close. A schema proposal that cannot be acted on is a warning with extra
    steps — and accepting one takes a different path from every other kind here: it runs the
    crash-safe `extend` migration rather than appending a fact, so it needs its own proof."""
    for i, name in enumerate(["One", "Two", "Three"]):
        S.ingest([{"kind": "entity", "entity_type": "company",
                   "payload": {"properties": {"name": name, "ticker": f"T{i}"}}}])
    S.propose_drift(min_occurrences=3)
    pid = [p for p in S._store().proposals(origin="drift")
           if "ticker" in str(p["change"])][0]["proposal_id"]
    S.accept_proposal(pid, actor="joe")

    assert S._store().proposal(pid)["status"] == "accepted"
    # `ticker` is now a real declared property, so a fresh write of it raises no drift at all.
    assert "ticker" in S._store()._entity_properties["company"]
    S.propose_drift(min_occurrences=1)
    pending = [p for p in S._store().proposals(origin="drift")
               if "ticker" in str(p["change"]) and p["status"] == "pending"]
    assert not pending, "an accepted extension was re-proposed as drift"


def test_the_facts_survive_the_schema_growth(S):
    """`extend` rebuilds the graph from the log. The entities written BEFORE the extension must
    still be there afterwards — a schema change that quietly dropped existing data would be a
    catastrophic way to accept a suggestion."""
    for i, name in enumerate(["Keep One", "Keep Two", "Keep Three"]):
        S.ingest([{"kind": "entity", "entity_type": "company",
                   "payload": {"properties": {"name": name, "ticker": f"K{i}"}}}])
    before = S._store().count_entities()
    S.propose_drift(min_occurrences=3)
    pid = [p for p in S._store().proposals(origin="drift")
           if "ticker" in str(p["change"])][0]["proposal_id"]
    S.accept_proposal(pid, actor="joe")
    assert S._store().count_entities() == before
    assert (S.resolve("Keep One", "company") or {}).get("entity_id")


def test_locked_memories_cannot_be_restructured_by_accepting_a_proposal(S, monkeypatch):
    """A privilege-escalation guard, not a convenience check.

    `extend` is a memory-ADMIN verb whose gate is UNREGISTRATION of the MCP tool. Accepting a
    proposal is a WRITER-role act that calls extend as a plain Python function, where an
    unregistered tool table means nothing — so without an explicit re-check, a user who set
    CANONGRAPH_LOCK_MEMORIES=1 exactly to forbid schema changes could still get one by accepting a
    drift proposal. Proposing and reviewing stay allowed; only applying is refused."""
    for i, name in enumerate(["Lock One", "Lock Two", "Lock Three"]):
        S.ingest([{"kind": "entity", "entity_type": "company",
                   "payload": {"properties": {"name": name, "cusip": f"C{i}"}}}])
    S.propose_drift(min_occurrences=3)
    pid = [p for p in S._store().proposals(origin="drift")
           if "cusip" in str(p["change"])][0]["proposal_id"]

    monkeypatch.setenv("CANONGRAPH_LOCK_MEMORIES", "1")
    with pytest.raises(ValueError, match="LOCK_MEMORIES"):
        S.accept_proposal(pid, actor="joe")
    monkeypatch.delenv("CANONGRAPH_LOCK_MEMORIES")

    # Refused, and left reviewable — not half-resolved with a schema that never grew.
    assert S._store().proposal(pid)["status"] == "pending"
    assert "cusip" not in (S._store()._entity_properties.get("company") or [])


def test_a_writer_role_cannot_grow_the_schema_by_accepting(S, monkeypatch):
    """The second half of extend's gating, and the easier half to miss.

    `_register_write_tools` requires the 'admin' role for memory-admin verbs, but it enforces that
    by wrapping the registered TOOL — and `accept_proposal` is registered as an ordinary 'writer'
    verb. Reaching a schema migration through propose()+accept() would therefore cross the same D1
    role boundary that calling `extend` directly enforces. Proposing and rejecting stay writer-level;
    only applying is admin."""
    import canongraph.server as srv
    for i, name in enumerate(["Role One", "Role Two", "Role Three"]):
        S.ingest([{"kind": "entity", "entity_type": "company",
                   "payload": {"properties": {"name": name, "isin": f"I{i}"}}}])
    S.propose_drift(min_occurrences=3)
    pid = [p for p in S._store().proposals(origin="drift")
           if "isin" in str(p["change"])][0]["proposal_id"]

    token = srv._REQUEST_ROLE.set("writer")
    try:
        with pytest.raises(ValueError, match="admin"):
            S.accept_proposal(pid, actor="writer-token")
        assert "isin" not in (S._store()._entity_properties.get("company") or [])
        assert S._store().proposal(pid)["status"] == "pending"
        # ...but the writer may still REJECT, which touches no schema.
        S.reject_proposal(pid, reason="an identifier we do not track")
        assert S._store().proposal(pid)["status"] == "rejected"
    finally:
        srv._REQUEST_ROLE.reset(token)


def test_running_the_drift_producer_twice_does_not_duplicate_proposals(S):
    for i, name in enumerate(["Dup One", "Dup Two", "Dup Three"]):
        S.ingest([{"kind": "entity", "entity_type": "company",
                   "payload": {"properties": {"name": name, "segment": f"S{i}"}}}])
    S.propose_drift(min_occurrences=3)
    first = len(S._store().proposals(origin="drift"))
    assert first
    S.propose_drift(min_occurrences=3)
    assert len(S._store().proposals(origin="drift")) == first


def test_a_rejected_extension_is_not_re_proposed(S):
    """Same contract as the duplicate producer: declining a suggestion has to stick, or the queue
    re-asks the same question on every run."""
    for i, name in enumerate(["Rej One", "Rej Two", "Rej Three"]):
        S.ingest([{"kind": "entity", "entity_type": "company",
                   "payload": {"properties": {"name": name, "nickname": f"N{i}"}}}])
    S.propose_drift(min_occurrences=3)
    pid = [p for p in S._store().proposals(origin="drift")
           if "nickname" in str(p["change"])][0]["proposal_id"]
    S.reject_proposal(pid, reason="an internal shorthand, not a real attribute")
    S.propose_drift(min_occurrences=3)
    assert S._store().proposal(pid)["status"] == "rejected"
    assert not [p for p in S._store().proposals(origin="drift")
                if "nickname" in str(p["change"]) and p["status"] == "pending"]
