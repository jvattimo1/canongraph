"""G5-F5 / F6 / F9 / F12 — the accept path has to tell the truth about what it did.

Four defects, one theme. An `extend` accept skipped `validate_change` entirely (F5); the reviewer's
`edit` was applied but never recorded, so the accepted row showed a change that did not land (F6);
the drift fold counted EVENTS, so one re-ingested record proposed a schema migration on its own
(F9); and a migration could land with the acceptance never recorded at all (F12).

For an `extend` there is no fact event. The proposal row and its `proposal_resolved` payload ARE
the entire durable record that a human approved a schema change, which is why "the row is a bit
misleading" is not a cosmetic complaint here.
"""
import pytest


@pytest.fixture()
def S(tmp_path, monkeypatch):
    """An isolated embedded profile driving the real server write path (same shape as
    tests/test_drift_proposals.py — the schema-growth path needs a real topology file)."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as srv
    from canongraph import profile as P
    P.create_profile("truth", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("truth")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


def _row(S, pid):
    return [p for p in S.list_proposals(status=None, limit=100)["proposals"]
            if p["proposal_id"] == pid][0]


def _resolutions(S, pid):
    """Every `proposal_resolved` payload in the log for one proposal, in log order."""
    out = []
    for ev in S._store().read_events():
        if ev.get("kind") != "proposal_resolved":
            continue
        p = ev["payload"]
        if p.get("proposal_id") == pid:
            out.append(p)
    return out


def _extend_proposal(S, entity_type="company", prop="ceo_ssn"):
    return S.propose(origin="drift",
                     change={"kind": "extend", "entity_type": entity_type, "property": prop},
                     rationale="seen repeatedly")["proposal_id"]


# --- F5: validate_change runs on EVERY accept, including extend -----------------------------

def test_an_extend_accept_validates_the_edited_change(S):
    """G5-F5 / D6. `validate_change` used to run only in the `not needs_schema_growth` branch, so
    the ONE kind whose acceptance rewrites the topology was the one kind whose change nobody
    checked. A reviewer's edit went straight to `_grow_schema_for`: the reproduction handed it
    `{'nested': 'dict'}` as the property, the migration was a no-op, and the proposal was stamped
    `accepted` anyway — a recorded decision that never happened.

    DELIBERATE BREAK — moving the call back into the branch it came from, i.e. deleting the
    `_proposals.validate_change(change)` line under `if decision == "accepted":` in
    `_resolve_proposal` and restoring it as the first line of
    `if decision == "accepted" and not needs_schema_growth:`, makes this test fail with:

        E   Failed: DID NOT RAISE ValueError
    """
    pid = _extend_proposal(S, prop="headcount")
    before = set(S._store()._entity_properties["company"])

    with pytest.raises(ValueError, match="must be a string"):
        S.accept_proposal(pid, edit={"property": {"nested": "dict"}}, actor="joe")

    # Refused, and left reviewable — not resolved with a migration that did nothing.
    assert _row(S, pid)["status"] == "pending"
    assert set(S._store()._entity_properties["company"]) == before
    assert _resolutions(S, pid) == []


def test_a_valid_extend_edit_still_applies_and_the_schema_grows(S):
    """DO NOT WIDEN (standing rule 4). The new check refuses a malformed edit; a WELL-FORMED one
    must still redirect the migration exactly as before, or the fix has broken the reviewer's
    authority instead of guarding it.

    DELIBERATE BREAK — tightening the extend check to reject any edit
    (`raise ValueError("must be a string")` unconditionally under `if kind == "extend":` in
    proposals.validate_change) makes this test fail with:

        E   ValueError: must be a string
    """
    pid = _extend_proposal(S, entity_type="company", prop="ceo_ssn")
    S.accept_proposal(pid, edit={"entity_type": "advisor", "property": "desk_phone"}, actor="joe")

    assert "desk_phone" in S._store()._entity_properties["advisor"]
    assert "desk_phone" not in S._store()._entity_properties["company"]
    assert "ceo_ssn" not in S._store()._entity_properties["company"]


def test_a_non_extend_proposal_may_still_carry_structured_property_values(S):
    """DO NOT WIDEN, the other half. The string requirement is scoped to `extend`, whose two fields
    name things in a YAML topology. An ENTITY proposal's property VALUES are ordinary data and a
    list is a legitimate one — refusing those would have been a silent capture regression.

    DELIBERATE BREAK — hoisting the isinstance check out of the `if kind == "extend":` block in
    proposals.validate_change so it runs over every change dict's values makes this test fail with:

        E   ValueError: a schema-extension proposal's change.properties must be a string, got
            dict {'name': 'Structured Co', 'sector': ['saas', 'fintech']}
    """
    r = S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "company",
                          "properties": {"name": "Structured Co", "sector": ["saas", "fintech"]}})
    S.accept_proposal(r["proposal_id"], actor="joe")
    assert (S.resolve("Structured Co", "company") or {}).get("entity_id")


# --- F6: the reviewer's edit is recorded ----------------------------------------------------

def test_an_edited_accept_records_what_actually_landed(S):
    """G5-F6 / D6. The merged change is what gets APPLIED, but the resolution payload carried
    only `subject` and `evidence`, so the accepted row showed the proposer's original — the
    change that was NOT applied. The proposer's version stays put (the proposal id is
    content-addressed over it), and the effective change is recorded on the DECISION, the same
    way the reviewer's `resolution_reason` sits beside the proposer's `rationale`.

    DELIBERATE BREAK — dropping `applied_change=change if decision == "accepted" else None` from
    the `_proposals.build_resolution(...)` call in `_resolve_proposal` makes this test fail with:

        E   KeyError: 'applied_change'
    """
    r = S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "company",
                          "properties": {"name": "Bait Co"}})
    pid = r["proposal_id"]
    S.accept_proposal(pid, edit={"properties": {"name": "Switched Co"}}, actor="joe")

    row = _row(S, pid)
    assert row["change"]["properties"]["name"] == "Bait Co"          # the proposer's, preserved
    assert row["applied_change"]["properties"]["name"] == "Switched Co"   # what actually landed
    assert row["change_was_edited"] is True
    assert _resolutions(S, pid)[0]["applied_change"] == {
        "kind": "entity", "entity_type": "company", "properties": {"name": "Switched Co"}}
    # ...and the record matches the graph, which is the whole point.
    assert (S.resolve("Switched Co", "company") or {}).get("entity_id")
    assert (S.resolve("Bait Co", "company") or {}).get("entity_id") is None


def test_an_extend_accept_records_the_migration_that_actually_ran(S):
    """G5-F5's serious half, closed by F6's fix. An `extend` appends no fact event, so the
    resolution payload is the ENTIRE durable record of the decision. The reproduction proposed
    `company.ceo_ssn`, accepted it with an edit to `advisor.secret_note`, and the permanent record
    still read `company.ceo_ssn` — the migration that ran was not the one anything said was
    approved.

    DELIBERATE BREAK — dropping `applied_change=...` from the `_proposals.build_resolution(...)`
    call in `_resolve_proposal` makes this test fail with:

        E   KeyError: 'applied_change'
    """
    pid = _extend_proposal(S, entity_type="company", prop="ceo_ssn")
    S.accept_proposal(pid, edit={"entity_type": "advisor", "property": "secret_note"},
                      actor="joe")

    assert "secret_note" in S._store()._entity_properties["advisor"]
    row = _row(S, pid)
    assert row["change"] == {"kind": "extend", "entity_type": "company", "property": "ceo_ssn"}
    assert row["applied_change"] == {"kind": "extend", "entity_type": "advisor",
                                     "property": "secret_note"}
    assert row["change_was_edited"] is True


def test_an_unedited_accept_records_the_same_change_it_proposed(S):
    """The common case must read as unedited, or `change_was_edited` is noise a reviewer learns to
    ignore.

    DELIBERATE BREAK — changing the comparison in `_attach_applied_changes` to
    `r["change_was_edited"] = True` makes this test fail with:

        E   assert True is False
    """
    r = S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "company",
                          "properties": {"name": "Plain Co"}})
    S.accept_proposal(r["proposal_id"], actor="joe")
    row = _row(S, r["proposal_id"])
    assert row["applied_change"] == row["change"]
    assert row["change_was_edited"] is False


def test_the_recorded_edit_survives_a_full_rebuild(S):
    """Replay determinism is the core invariant: the record has to come back byte-identical from
    the log alone. `applied_change` is stamped on the write path and carried verbatim in the
    payload, so a rebuild reproduces it rather than recomputing anything.

    DELIBERATE BREAK — recomputing the effective change at read time instead of reading the
    payload, i.e. `applied_change[p["proposal_id"]] = row["change"]` in `_attach_applied_changes`,
    makes this test fail with:

        E   NameError: name 'row' is not defined

    and with the payload's value replaced by the proposal row's change looked up properly (the
    recompute this guards against) it fails with:

        E   AssertionError: assert 'Bait Co' == 'Rebuilt Co'
    """
    r = S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "company",
                          "properties": {"name": "Bait Co"}})
    pid = r["proposal_id"]
    S.accept_proposal(pid, edit={"properties": {"name": "Rebuilt Co"}}, actor="joe")
    S._projector().rebuild_from_log()

    row = _row(S, pid)
    assert row["applied_change"]["properties"]["name"] == "Rebuilt Co"
    assert row["change"]["properties"]["name"] == "Bait Co"
    assert row["status"] == "accepted" and row["resolved_by"] == "joe"


def test_a_pending_queue_carries_no_applied_change(S):
    """Nothing has been applied yet, so claiming otherwise would be the same class of lie in the
    other direction — and the pending queue is the hot path, which must not pay for a log scan.

    DELIBERATE BREAK — dropping the status filter and the early exit in `_attach_applied_changes`
    (`wanted = {r["proposal_id"] for r in rows}`) and adding the plausible-looking fallback
    `r["applied_change"] = eff if eff is not None else r.get("change")` ahead of the
    `if eff is None: continue` makes this test fail with:

        E   AssertionError: a pending proposal must not claim anything was applied
        E   assert 'applied_change' not in {'proposal_id': 'prop:document_extraction:...',
            'origin': 'document_extraction', 'status': 'pending', 'change': {...}, ...}
    """
    S.propose(origin="document_extraction",
              change={"kind": "entity", "entity_type": "company",
                      "properties": {"name": "Waiting Co"}})
    queued = S.list_proposals()["proposals"]
    assert len(queued) == 1
    assert "applied_change" not in queued[0], \
        "a pending proposal must not claim anything was applied"


# --- F9: drift counts distinct entities, not events ------------------------------------------

def test_re_ingesting_one_record_does_not_propose_a_schema_extension(S):
    """G5-F9. `seen[(etype, key)] += 1` counted EVENTS. Automatic session capture and
    `drain_inbox` re-write the same entity routinely, so one company mentioned three times tripped
    `min_occurrences=3` on its own and proposed a migration nobody asked for. The docstring's own
    justification — "three writes is a pattern" — is about a pattern across RECORDS.

    DELIBERATE BREAK — counting events again, i.e. replacing the `len(who)` in propose_drift's
    `ranked` comprehension with `writes[(t, k)]`, makes this test fail with:

        E   AssertionError: one re-ingested record proposed a schema migration:
            ['prop:drift:e217f141bd374201']
        E   assert ['prop:drift:...f141bd374201'] == []
    """
    for _ in range(3):
        S.ingest([{"kind": "entity", "entity_type": "company",
                   "payload": {"properties": {"name": "Same Co", "headcount": "100"}}}])

    res = S.propose_drift(min_occurrences=3)
    assert res["proposed"] == [], \
        f"one re-ingested record proposed a schema migration: {res['proposed']}"
    assert res["proposed_count"] == 0
    assert [p for p in S._store().proposals(origin="drift")] == []


def test_three_distinct_records_still_propose_and_the_rationale_states_both_numbers(S):
    """The signal itself must survive the fix — and the rationale has to make the claim it is
    actually making. "written on company 3 times" reads as "three companies have this"; only the
    second justifies a migration, so both numbers are stated.

    DELIBERATE BREAK — folding every event into one bucket, i.e. returning a constant
    `return ("key", "x")` from `_drift_record_identity`, makes this test fail with:

        E   AssertionError: three distinct records must still be a drift signal
        E   assert 0 == 1
    """
    for i, name in enumerate(["Alpha", "Beta", "Gamma"]):
        S.ingest([{"kind": "entity", "entity_type": "company",
                   "payload": {"properties": {"name": name, "headcount": str(i)}}}])
        # ...and one of them re-ingested, which must not inflate the count.
        S.ingest([{"kind": "entity", "entity_type": "company",
                   "payload": {"properties": {"name": name, "headcount": str(i)}}}])

    S.propose_drift(min_occurrences=3)
    rows = [p for p in S._store().proposals(origin="drift")
            if p["change"]["property"] == "headcount"]
    assert len(rows) == 1, "three distinct records must still be a drift signal"
    assert rows[0]["rationale"] == (
        "'headcount' was written on 3 different company records (6 writes in all) but is not "
        "declared in the topology; declaring it makes it a real, queryable property")


def test_the_same_record_spelled_differently_is_still_one_record(S):
    """Identity folding, not string equality: "Acme Corp" and "acme corp" are the same company, and
    counting them as two would re-open the defect through the back door.

    DELIBERATE BREAK — folding by the STORED key instead of the derived one, i.e. reducing
    `_drift_record_identity` to `key = ev.get("entity_key")` (deleting the `derive_key` branch),
    makes this test fail with:

        E   AssertionError: assert 1 == 0
        E    +  where 1 = len([{'proposal_id': 'prop:drift:e217f141bd374201', ...}])

    (An `entity` event stores no `entity_key` for an identity-resolved type, so every event falls
    back to its own id and the three spellings count as three records.)
    """
    for name in ["Acme Corp", "acme corp", "ACME CORP"]:
        S.ingest([{"kind": "entity", "entity_type": "company",
                   "payload": {"properties": {"name": name, "headcount": "12"}}}])
    S.propose_drift(min_occurrences=3)
    assert len(S._store().proposals(origin="drift")) == 0


# --- F12: a migration always leaves an acceptance on the record ------------------------------

def test_a_migration_that_lands_always_records_an_acceptance(S, monkeypatch):
    """G5-F12. `_grow_schema_for` runs OUTSIDE the write lock (it takes the lock itself), then the
    code re-takes the lock and re-checks `pending`. A reviewer who rejected the proposal in that
    window used to make the accept return `already_resolved` — leaving a schema that HAD grown
    whose only durable record said a human declined it. Migrate-first is still the right ordering;
    what changes is that the acceptance is recorded anyway.

    The race is simulated by rejecting from inside the migration, which is exactly the window: the
    lock is not held there, so a concurrent reviewer really can do this.

    DELIBERATE BREAK — restoring the old re-check, i.e. replacing the `superseded = again[...]`
    branch in `_resolve_proposal` with

        if again and again["status"] != "pending":
            return {"proposal_id": proposal_id, "status": again["status"],
                    "already_resolved": True, "change": change}

    makes this test fail with:

        E   AssertionError: the schema grew with no acceptance on record
        E   assert 'rejected' == 'accepted'
    """
    import canongraph.server as srv
    pid = _extend_proposal(S, entity_type="company", prop="headcount")

    real_grow = srv._grow_schema_for

    def racing_grow(change, profile):
        out = real_grow(change, profile)
        srv.reject_proposal(pid, reason="not a real attribute", actor="rival")
        return out

    monkeypatch.setattr(srv, "_grow_schema_for", racing_grow)
    res = S.accept_proposal(pid, actor="joe")

    # The migration is irreversible from here, so the record has to match it.
    assert "headcount" in S._store()._entity_properties["company"]
    row = _row(S, pid)
    assert row["status"] == "accepted", "the schema grew with no acceptance on record"
    assert row["resolved_by"] == "joe"
    assert row["applied_change"] == {"kind": "extend", "entity_type": "company",
                                     "property": "headcount"}
    assert res["superseded"] == "rejected"
    # BOTH decisions survive in the log — the rejection is not erased, only superseded.
    statuses = [(r["status"], r["resolved_by"]) for r in _resolutions(S, pid)]
    assert statuses == [("rejected", "rival"), ("accepted", "joe")]
    assert _resolutions(S, pid)[0]["reason"] == "not a real attribute"


def test_a_concurrent_acceptance_is_not_recorded_twice(S, monkeypatch):
    """DO NOT WIDEN. When the concurrent reviewer ACCEPTED, an acceptance already exists — they
    ran the same idempotent migration — so appending a second decision would make the log read as
    if two people were asked. First decision still wins in that case.

    DELIBERATE BREAK — neutering the `if again and again["status"] == "accepted":` early return
    in `_resolve_proposal` (to `if False:`) makes this test fail with:

        E   assert False is True

    on `res["already_resolved"] is True` — and with that line removed it goes on to fail with

        E   AssertionError: assert 2 == 1

    on `len(_resolutions(S, pid))`: two decisions in the log for one question.
    """
    import canongraph.server as srv
    pid = _extend_proposal(S, entity_type="company", prop="headcount")

    real_grow = srv._grow_schema_for

    def racing_grow(change, profile):
        out = real_grow(change, profile)
        monkeypatch.setattr(srv, "_grow_schema_for", real_grow)   # the rival's own accept
        srv.accept_proposal(pid, actor="rival")
        return out

    monkeypatch.setattr(srv, "_grow_schema_for", racing_grow)
    res = S.accept_proposal(pid, actor="joe")

    assert res["already_resolved"] is True
    assert "headcount" in S._store()._entity_properties["company"]
    assert len(_resolutions(S, pid)) == 1
    assert _row(S, pid)["resolved_by"] == "rival"
