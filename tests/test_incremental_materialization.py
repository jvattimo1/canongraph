"""Incremental materialization (Fable #9, first slice): plain ingest materializes ONLY the
events since a watermark onto the EXISTING tables (O(batch)), instead of TRUNCATE + replay-all
(O(history)) — while producing state BYTE-IDENTICAL to a full replay.

The load-bearing guard is the EQUIVALENCE suite: build state via a sequence of incremental
applies, snapshot the materialized entity/relationship/document tables, then force a full
replay() and assert the two are identical. If incremental ever diverges from full replay, that
is a Critical bug and these tests must catch it. Runs on BOTH backends via the `log_store`
fixture (postgres + sqlite)."""


# ---- helpers ---------------------------------------------------------------------------------

def _snapshot(s):
    """The full materialized state as plain comparable Python (ids included — they are stable
    because entity_identifier is never truncated, so full replay reuses the same minted ids)."""
    return {
        "entities": s.current_entities(),
        "relationships": s.current_relationships(),
        "documents": s.current_documents(),
    }


def _ingest(s, events):
    """One incremental ingest batch: append then materialize only the new events."""
    s.append_events(events)
    return s.apply_incremental()


def _assert_incremental_equals_full_replay(s):
    """Capture incremental state, force a full replay, and assert byte-identical materialized
    tables. This is the equivalence guard."""
    incremental = _snapshot(s)
    s.replay()                       # full TRUNCATE + replay-all (source-of-truth rebuild)
    full = _snapshot(s)
    assert incremental["entities"] == full["entities"]
    assert incremental["relationships"] == full["relationships"]
    assert incremental["documents"] == full["documents"]


def _ent(name, **props):
    return {"kind": "entity", "entity_type": "company", "entity_key": name,
            "payload": {"properties": {"name": name, **props}}}


def _deal(codename, **props):
    return {"kind": "entity", "entity_type": "deal", "entity_key": codename,
            "payload": {"properties": {"codename": codename, **props}}}


def _rel_targets(codename, company, **props):
    return {"kind": "relationship", "payload": {
        "rel_key": "targets", "from_type": "deal", "from_key": codename,
        "to_type": "company", "to_key": company, "properties": props}}


def _doc(doc_id, text, links=None):
    return {"kind": "document", "payload": {
        "doc_id": doc_id, "text": text, "source": "test", "links": links or []}}


# ---- equivalence: the load-bearing guard -----------------------------------------------------

def test_incremental_multiple_batches_match_full_replay(log_store):
    """Multiple incremental ingest batches (entities + relationships) == one full replay."""
    s = log_store
    _ingest(s, [_ent("Acme", hq="Austin"), _deal("Alpha")])
    _ingest(s, [_rel_targets("Alpha", "Acme", lead=True)])
    _ingest(s, [_ent("Beta Corp"), _deal("Bravo"), _rel_targets("Bravo", "Beta Corp")])
    _assert_incremental_equals_full_replay(s)


def test_incremental_entity_property_merge_matches_full_replay(log_store):
    """Property merges across batches (later event folds into the existing row) — the ON CONFLICT
    upsert applied incrementally must yield the same merged properties as full replay."""
    s = log_store
    _ingest(s, [_ent("Acme", hq="Austin", sector="tech")])
    _ingest(s, [_ent("Acme", hq="Boston")])          # update: hq wins, sector retained
    _ingest(s, [_ent("Acme", ceo="Jane")])           # further merge
    ents = s.current_entities()
    acme = next(e for e in ents if e["entity_type"] == "company")
    assert acme["properties"] == {"name": "Acme", "hq": "Boston", "sector": "tech", "ceo": "Jane"}
    _assert_incremental_equals_full_replay(s)


def test_incremental_relationship_property_merge_matches_full_replay(log_store):
    s = log_store
    _ingest(s, [_ent("Acme"), _deal("Alpha"), _rel_targets("Alpha", "Acme", lead=True)])
    _ingest(s, [_rel_targets("Alpha", "Acme", stake=0.6)])   # merge onto existing rel row
    rels = s.current_relationships()
    assert len(rels) == 1
    assert rels[0]["properties"] == {"lead": True, "stake": 0.6}
    _assert_incremental_equals_full_replay(s)


def test_incremental_documents_match_full_replay(log_store):
    s = log_store
    _ingest(s, [_ent("Acme")])
    _ingest(s, [_doc("d1", "Acme is a company.", [{"entity_type": "company", "entity_key": "Acme"}])])
    _ingest(s, [_doc("d1", "Acme updated text.", [{"entity_type": "company", "entity_key": "Acme"}])])
    _ingest(s, [_doc("d2", "Another doc.")])
    assert len(s.current_documents()) == 2
    _assert_incremental_equals_full_replay(s)


def test_incremental_merge_in_the_middle_then_resume_matches_full_replay(log_store):
    """The critical scenario: a MERGE happens in the middle (full-rebuilds, resets the watermark),
    then MORE incremental ingests reference the merged-away key. Incremental must resume from the
    reset watermark and still match a full replay — including a new document that links the loser
    key (whose link full replay repoints to the winner)."""
    s = log_store
    # Batch 1: two companies + a deal targeting the loser.
    _ingest(s, [_ent("Acme", hq="Austin"), _ent("Acme Corp", ceo="Jane"), _deal("Alpha"),
                _rel_targets("Alpha", "Acme Corp", lead=True)])
    # Middle: merge the duplicate (loser "Acme Corp") into "Acme". This arrives via a command that
    # full-rebuilds; here apply_incremental sees the marker and DEFENSIVELY falls back to replay,
    # which resets the materialization watermark to head.
    s.append_events([{"kind": "merge", "actor": "t", "payload": {
        "entity_type": "company", "winner_key": "Acme", "loser_key": "Acme Corp", "actor": "t"}}])
    s.apply_incremental()
    assert len({e["entity_id"] for e in s.current_entities()
                if e["entity_type"] == "company"}) == 1   # loser folded away
    # Resume: incremental ingest that references the merged-away loser key (entity update,
    # relationship, and a document linking the loser) — all must land on the winner.
    _ingest(s, [_ent("Acme Corp", region="TX")])                       # -> winner
    _ingest(s, [_deal("Bravo"), _rel_targets("Bravo", "Acme Corp")])   # endpoint -> winner
    _ingest(s, [_doc("d1", "About Acme Corp.",
                     [{"entity_type": "company", "entity_key": "Acme Corp"}])])  # link -> winner key
    _assert_incremental_equals_full_replay(s)


def test_incremental_alias_in_the_middle_then_resume_matches_full_replay(log_store):
    """Same as the merge scenario but with an ALIAS in the middle: a later ingest under the alias
    key must resolve to the canonical entity, and a document link to the alias key must repoint to
    the canonical — identically under incremental and full replay."""
    s = log_store
    _ingest(s, [_ent("International Business Machines", hq="Armonk")])
    # Alias a not-yet-owned alternate key to the canonical (arrives via a full-rebuild command;
    # apply_incremental falls back to replay on the marker, resetting the watermark).
    s.append_events([{"kind": "alias", "actor": "t", "payload": {
        "entity_type": "company", "canonical_key": "International Business Machines",
        "alias_key": "IBM", "actor": "t"}}])
    s.apply_incremental()
    _ingest(s, [_ent("IBM", ticker="IBM")])                    # -> canonical
    _ingest(s, [_doc("d1", "IBM doc.", [{"entity_type": "company", "entity_key": "IBM"}])])
    # Exactly one company (alias did not mint a second), and the doc link repoints to canonical.
    assert len([e for e in s.current_entities() if e["entity_type"] == "company"]) == 1
    _assert_incremental_equals_full_replay(s)


# ---- SF-5: merge CYCLE — incremental doc-link display key must equal full rebuild ------------

def _merge(winner, loser):
    return {"kind": "merge", "actor": "t", "payload": {
        "entity_type": "company", "winner_key": winner, "loser_key": loser, "actor": "t"}}


def test_incremental_merge_cycle_doclink_matches_full_replay(log_store):
    """SF-5: `merge A->B` then `merge B->A` (a 2-merge CYCLE, accepted by append-time validation
    which only rejects a loser/winner resolving to the SAME key, not a cycle). A document whose
    link references the key must resolve to the SAME display key AND the SAME winner id on the
    incremental (_winner_key_map) path as on a full replay (_rewrite_document_links). Before the
    fix the incremental path stores 'Acme A' while full replay stores 'Acme B' — a divergence."""
    s = log_store
    _ingest(s, [_ent("Acme A"), _ent("Acme B")])
    # merge A -> B, then the reverse merge B -> A (the cycle). Each marker forces a full-rebuild
    # fallback in apply_incremental; the reverse merge is a no-op in replay (loser==winner) but is
    # a legitimately-appended event.
    s.append_events([_merge("Acme B", "Acme A")]); s.apply_incremental()
    s.append_events([_merge("Acme A", "Acme B")]); s.apply_incremental()
    # Ingest a document linking the loser key via the INCREMENTAL path (no marker in this batch, so
    # _winner_key_map repoints the link — this is the diverging code path).
    _ingest(s, [_doc("d1", "About Acme A.", [{"entity_type": "company", "entity_key": "Acme A"}])])

    inc_docs = s.current_documents()
    inc_link = inc_docs[0]["links"][0]["entity_key"]
    inc_id = s.find_endpoint_id("company", inc_link)

    s.replay()   # full rebuild
    full_docs = s.current_documents()
    full_link = full_docs[0]["links"][0]["entity_key"]
    full_id = s.find_endpoint_id("company", full_link)

    assert inc_docs == full_docs           # stored display key identical
    assert inc_link == full_link
    assert inc_id == full_id and inc_id is not None   # resolution lands on the same winner id


def test_incremental_longer_merge_cycle_doclink_matches_full_replay(log_store):
    """SF-5 (longer cycle): A->B, B->C, C->A (a 3-merge cycle). The closing merge C->A resolves
    loser==winner and is skipped by full replay; the incremental winner-key map must skip it too,
    so a document link to 'A' repoints to the SAME surviving key/id on both paths."""
    s = log_store
    _ingest(s, [_ent("A"), _ent("B"), _ent("C")])
    s.append_events([_merge("B", "A")]); s.apply_incremental()
    s.append_events([_merge("C", "B")]); s.apply_incremental()
    s.append_events([_merge("A", "C")]); s.apply_incremental()   # closes the cycle (no-op in replay)
    _ingest(s, [_doc("d1", "About A.", [{"entity_type": "company", "entity_key": "A"}])])

    inc_docs = s.current_documents()
    inc_id = s.find_endpoint_id("company", inc_docs[0]["links"][0]["entity_key"])
    s.replay()
    full_docs = s.current_documents()
    full_id = s.find_endpoint_id("company", full_docs[0]["links"][0]["entity_key"])

    assert inc_docs == full_docs
    assert inc_id == full_id and inc_id is not None


# ---- watermark semantics ---------------------------------------------------------------------

def test_watermark_advances_incrementally_and_resets_on_full_replay(log_store):
    s = log_store
    assert s._materialized_watermark() == 0
    _ingest(s, [_ent("Acme")])
    assert s._materialized_watermark() == s.head_event_id()      # advanced to head
    _ingest(s, [_ent("Beta")])
    assert s._materialized_watermark() == s.head_event_id()      # advanced again
    s.replay()
    assert s._materialized_watermark() == s.head_event_id()      # full replay resets to head


def test_apply_incremental_noop_when_nothing_new(log_store):
    s = log_store
    _ingest(s, [_ent("Acme")])
    assert s.apply_incremental() == 0                            # watermark already at head
    assert s.apply_incremental() == 0


# ---- defensive fallback ----------------------------------------------------------------------

def test_apply_incremental_falls_back_to_full_replay_on_marker(log_store):
    """A marker event (merge here) in an incremental batch must NOT be applied incrementally —
    apply_incremental falls back to a full replay(), which correctly folds prior state and
    resets the watermark to head."""
    s = log_store
    _ingest(s, [_ent("Acme"), _ent("Acme Corp")])
    s.append_events([{"kind": "merge", "actor": "t", "payload": {
        "entity_type": "company", "winner_key": "Acme", "loser_key": "Acme Corp", "actor": "t"}}])
    calls = {"replay": 0}
    orig = s.replay
    def spy(*args, **kwargs):
        calls["replay"] += 1
        return orig(*args, **kwargs)
    s.replay = spy
    applied = s.apply_incremental()
    assert calls["replay"] == 1                                  # fell back to full replay
    assert applied == 1
    s.replay = orig
    assert len([e for e in s.current_entities() if e["entity_type"] == "company"]) == 1
    assert s._materialized_watermark() == s.head_event_id()


# ---- perf sanity: O(batch), not O(history) ---------------------------------------------------

# ---- Tier 1 #5: confidence-floor write-time guard -- the entity-property fold must be a pure
# function of event order, so it agrees between the incremental path and a full replay EXACTLY
# like every other materialization it shares this suite with. This is the non-negotiable
# determinism invariant the brief calls out explicitly. ------------------------------------------

def _ent_conf(name, confidence, **props):
    ev = _ent(name, **props)
    ev["confidence"] = confidence
    return ev


def test_incremental_confidence_guard_matches_full_replay(log_store):
    """The guard scenario (0.95 CTO -> 0.3 VP guarded -> 0.8 correction wins), run incrementally
    across THREE separate ingest batches, must materialize byte-identically to a full replay --
    the load-bearing determinism test for the confidence-aware fold."""
    s = log_store
    _ingest(s, [_ent_conf("Sam", 0.95, role="CTO")])
    ents = s.current_entities()
    assert next(e for e in ents if e["entity_type"] == "company")["properties"]["role"] == "CTO"

    _ingest(s, [_ent_conf("Sam", 0.3, role="VP")])            # below floor: guarded
    ents = s.current_entities()
    sam = next(e for e in ents if e["entity_type"] == "company")
    assert sam["properties"]["role"] == "CTO"                 # guard holds
    assert sam["property_confidence"]["role"] == 0.95         # winning confidence persisted

    _ingest(s, [_ent_conf("Sam", 0.8, role="CTO-emeritus")])   # confident correction wins
    ents = s.current_entities()
    sam = next(e for e in ents if e["entity_type"] == "company")
    assert sam["properties"]["role"] == "CTO-emeritus"
    assert sam["property_confidence"]["role"] == 0.8

    _assert_incremental_equals_full_replay(s)   # incremental == full replay, byte-identical


def test_incremental_confidence_guard_guess_over_empty_matches_full_replay(log_store):
    """A guess DOES apply over an empty (or another guess) property, and that stays equivalent
    across incremental/full-replay too."""
    s = log_store
    _ingest(s, [_ent_conf("Robin", 0.2, rumor="maybe VP")])
    _ingest(s, [_ent_conf("Robin", 0.1, rumor="maybe Director")])
    ents = s.current_entities()
    robin = next(e for e in ents if e["entity_type"] == "company")
    assert robin["properties"]["rumor"] == "maybe Director"
    _assert_incremental_equals_full_replay(s)


def test_incremental_no_confidence_events_unchanged_matches_full_replay(log_store):
    """Events with no `confidence` behave EXACTLY as before this feature (plain last-write-wins
    among trusted values) -- and that stays incremental/full-replay equivalent."""
    s = log_store
    _ingest(s, [_ent("Jamie", role="Analyst")])
    _ingest(s, [_ent("Jamie", role="Associate")])
    _ingest(s, [_ent("Jamie", role="VP")])
    ents = s.current_entities()
    jamie = next(e for e in ents if e["entity_type"] == "company")
    assert jamie["properties"]["role"] == "VP"
    assert jamie["property_confidence"]["role"] is None
    _assert_incremental_equals_full_replay(s)


def test_incremental_confidence_guard_per_property_no_drop_matches_full_replay(log_store):
    """An update mentioning only `role` (below floor) must not drop a previously-set `hq` --
    per-property, never a wholesale replace -- and stays incremental/full-replay equivalent."""
    s = log_store
    _ingest(s, [_ent_conf("Taylor", 0.9, hq="Denver", role="CTO")])
    _ingest(s, [_ent_conf("Taylor", 0.2, role="VP")])   # below-floor, role-only
    ents = s.current_entities()
    taylor = next(e for e in ents if e["entity_type"] == "company")
    assert taylor["properties"]["name"] == "Taylor"
    assert taylor["properties"]["hq"] == "Denver"
    assert taylor["properties"]["role"] == "CTO"        # guarded
    _assert_incremental_equals_full_replay(s)


def test_entities_by_ids_decodes_property_confidence(log_store):
    """Tier 1 #5 FIX 4 (consistency): entities_by_ids() must decode `property_confidence` to a
    dict, exactly like current_entities()/candidates_for_type() already do -- a latent trap on
    SQLite, where the column is raw TEXT JSON until decoded (harmless today because project()'s
    only consumer reads it structurally, but a future caller would silently get a JSON string)."""
    s = log_store
    _ingest(s, [_ent_conf("Casey", 0.9, role="CTO")])
    ents = s.current_entities()
    casey = next(e for e in ents if e["entity_type"] == "company")
    by_ids = s.entities_by_ids([casey["entity_id"]])
    assert len(by_ids) == 1
    assert isinstance(by_ids[0]["property_confidence"], dict)
    assert by_ids[0]["property_confidence"]["role"] == 0.9
    assert by_ids[0]["property_confidence"] == casey["property_confidence"]


def test_apply_incremental_is_o_batch_not_o_history(log_store):
    """Deterministic perf guard (call-count, not wall-clock): after N events already materialized
    incrementally, ingesting a small batch applies ONLY the new events — the kind registry's
    `entity` apply() is invoked batch-size times, not N+batch times.

    Spies on KIND_REGISTRY["entity"].apply (the kinds.py materialization-dispatch registry, Plan 2
    Task 1) rather than a backend method, because dispatch is now registry-driven and shared by
    BOTH backends — this is the ONE call-count choke point that works identically on Postgres and
    SQLite, instead of a per-backend method name that would need updating twice."""
    import dataclasses
    from canongraph.backends.kinds import KIND_REGISTRY
    s = log_store
    N = 25
    for i in range(N):
        _ingest(s, [_ent(f"Company {i}")])
    assert len(s.current_entities()) == N
    # Spy on the registry's per-kind materialization dispatch (both backends look this up live —
    # see kinds.forces_full_replay's docstring on why a live dict lookup, not a snapshot).
    calls = {"n": 0}
    handler = KIND_REGISTRY["entity"]
    orig = handler.apply
    def spy(*a, **k):
        calls["n"] += 1
        return orig(*a, **k)
    KIND_REGISTRY["entity"] = dataclasses.replace(handler, apply=spy)
    try:
        applied = _ingest(s, [_ent("New One"), _ent("New Two"), _ent("New Three")])
    finally:
        KIND_REGISTRY["entity"] = handler
    assert applied == 3
    assert calls["n"] == 3            # only the 3 new events touched, NOT all N+3
    assert len(s.current_entities()) == N + 3
