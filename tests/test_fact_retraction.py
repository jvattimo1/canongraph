"""Fact-level retraction (Fable #14) — mirrors document redaction for entity/relationship facts.

Core log-store behavior runs against BOTH backends via the `log_store` conformance fixture
(Postgres + SQLite); server/MCP + CLI end-to-end drive the embedded (SQLite + Kùzu) stack.
"""
import io
import contextlib

import pytest


# ── helpers ──────────────────────────────────────────────────────────────────────────

def _ent(entity_type, name, **props):
    return {"kind": "entity", "entity_type": entity_type,
            "payload": {"properties": {"name": name, **props}}}


def _deal(codename):
    return {"kind": "entity", "entity_type": "deal",
            "payload": {"properties": {"codename": codename}}}


def _rel(rel_key, from_type, from_key, to_type, to_key, **props):
    return {"kind": "relationship",
            "payload": {"rel_key": rel_key, "from_type": from_type, "from_key": from_key,
                        "to_type": to_type, "to_key": to_key, "properties": props}}


def _doc(doc_id, text, links):
    return {"kind": "document", "source": "memo",
            "payload": {"doc_id": doc_id, "text": text, "source": "memo", "links": links}}


def _seed(s):
    """Two companies in one sector, a deal targeting one of them, and a document mentioning it."""
    s.append_events([
        _ent("company", "Acme"), _ent("company", "Beta"), _ent("sector", "Cloud"),
        _deal("Alpha"),
        _rel("in_sector", "company", "Acme", "sector", "Cloud"),
        _rel("in_sector", "company", "Beta", "sector", "Cloud"),
        _rel("targets", "deal", "Alpha", "company", "Acme"),
        _doc("d1", "Acme is a cloud company.",
             [{"entity_type": "company", "entity_key": "Acme"}]),
    ])
    s.replay()


def _companies(s):
    return {e["natural_key"] for e in s.current_entities() if e["entity_type"] == "company"}


def _rel_pairs(s):
    """(rel is stored by resolved endpoint ids) — return {rel_key} present, for coarse checks."""
    return s.current_relationships()


def _seed_merge(s):
    """Two real company entities, then merge the loser (Acme) into the winner (Acme Corp).
    Afterward 'Acme Corp' is a MERGE WINNER (a merged_into slot points at its id)."""
    s.append_events([_ent("company", "Acme"), _ent("company", "Acme Corp")])
    s.replay()
    s.append_events([{"kind": "merge", "payload": {
        "entity_type": "company", "loser_key": "Acme", "winner_key": "Acme Corp",
        "actor": "user"}}])
    s.replay()


def _seed_alias(s):
    """A real canonical company entity, then an alias key pointing at it. Afterward 'Acme Corp'
    is an ALIAS TARGET (an alias slot points at its id)."""
    s.append_events([_ent("company", "Acme Corp")])
    s.replay()
    s.append_events([{"kind": "alias", "payload": {
        "entity_type": "company", "canonical_key": "Acme Corp", "alias_key": "Acme",
        "actor": "user"}}])
    s.replay()


# ── GUARD: retracting a merge-winner / alias-target is REFUSED (no phantom identity) ────

def test_retract_merge_winner_is_refused_no_phantom(log_store):
    s = log_store
    _seed_merge(s)
    winner = s.find_endpoint_id("company", "Acme Corp")
    assert winner is not None and s.entity_properties(winner) is not None

    before = s.read_events()
    with pytest.raises(ValueError, match="folded-in identities"):
        s.retract_entity("company", "Acme Corp")
    after = s.read_events()
    # Nothing deleted, and NO retraction marker appended.
    assert len(after) == len(before)
    assert not any(e["kind"] == "retraction" for e in after)

    # After a rebuild the entity + its merge still resolve exactly as before — NO phantom
    # (find_endpoint_id must land on an id that has a backing entity row).
    s.replay()
    assert s.find_endpoint_id("company", "Acme Corp") == winner
    assert s.entity_properties(winner) is not None
    assert s.find_endpoint_id("company", "Acme") == winner   # loser still folds in


def test_retract_alias_target_is_refused_no_phantom(log_store):
    s = log_store
    _seed_alias(s)
    canon = s.find_endpoint_id("company", "Acme Corp")
    assert canon is not None and s.entity_properties(canon) is not None

    before = s.read_events()
    with pytest.raises(ValueError, match="folded-in identities"):
        s.retract_entity("company", "Acme Corp")
    after = s.read_events()
    assert len(after) == len(before)
    assert not any(e["kind"] == "retraction" for e in after)

    s.replay()
    assert s.find_endpoint_id("company", "Acme Corp") == canon
    assert s.entity_properties(canon) is not None
    assert s.find_endpoint_id("company", "Acme") == canon   # alias still resolves to canonical


def test_retract_merge_loser_by_own_key_still_works(log_store):
    """Regression: retracting a merge LOSER by its OWN key was already safe — the guard must
    NOT catch it (its own natural-key slot points at its own id, never named as a winner)."""
    s = log_store
    _seed_merge(s)
    removed = s.retract_entity("company", "Acme")   # loser — must NOT raise
    assert removed >= 1
    s.replay()
    winner = s.find_endpoint_id("company", "Acme Corp")
    assert winner is not None and s.entity_properties(winner) is not None


def test_retract_loser_keeps_winner_entity_id_stable(log_store):
    """SF-6: retracting a merged-away LOSER must NOT churn the surviving WINNER's entity_id.
    `retract_entity`'s slot-purge must delete only the entity's OWN natural-key slot
    (_entity_own_slot_id), never following the merge chain to the winner (find_endpoint_id) and
    deleting the winner's slot — which would re-mint the winner with a NEW id on rebuild, breaking
    any external caller holding it."""
    s = log_store
    _seed_merge(s)   # loser 'Acme' folded into winner 'Acme Corp'
    winner_before = s.find_endpoint_id("company", "Acme Corp")
    assert winner_before is not None and s.entity_properties(winner_before) is not None

    removed = s.retract_entity("company", "Acme")   # retract the LOSER
    assert removed >= 1
    s.replay()   # mandatory rebuild

    winner_after = s.find_endpoint_id("company", "Acme Corp")
    assert winner_after == winner_before                       # id STABLE — no re-mint
    assert s.entity_properties(winner_after) is not None       # winner still resolves


def test_retract_nonmerged_entity_still_fully_removes_and_cascades(log_store):
    """SF-6 regression: for the common NON-merged entity, purging the OWN slot is identical to the
    old find_endpoint_id behavior — the entity and its edges are still fully removed and its slot
    forgotten (resolve reports it new after rebuild)."""
    s = log_store
    _seed(s)   # Acme + Beta + Cloud + deal Alpha + edges + doc
    assert _companies(s) == {"name=acme", "name=beta"}

    removed = s.retract_entity("company", "Acme")
    assert removed == 3   # 1 entity + 2 relationship events (in_sector, targets)
    s.replay()

    assert _companies(s) == {"name=beta"}                      # entity fully removed
    assert len(s.current_relationships()) == 1                 # Acme edges cascaded, Beta->Cloud left
    assert s.find_endpoint_id("company", "Acme") is None       # slot forgotten (nothing re-mints it)


def test_retract_entity_rejects_whitespace_key(log_store):
    """A whitespace-only key normalizes to empty; it must raise the SAME clean error as '' and
    append NO spurious retraction marker."""
    s = log_store
    _seed(s)
    before = s.read_events()
    with pytest.raises(ValueError):
        s.retract_entity("company", "   ")
    after = s.read_events()
    assert len(after) == len(before)
    assert not any(e["kind"] == "retraction" for e in after)


# ── entity retraction: removal + cascade + physical purge (both backends) ──────────────

def test_retract_entity_removes_entity_cascades_rels_and_purges_log(log_store):
    s = log_store
    _seed(s)
    assert _companies(s) == {"name=acme", "name=beta"}
    assert len(s.current_relationships()) == 3   # Acme->Cloud, Beta->Cloud, Alpha->Acme

    removed = s.retract_entity("company", "Acme")
    # 1 entity event + 2 relationship events (in_sector Acme, targets Acme) = 3.
    assert removed == 3
    s.replay()

    # Entity gone from materialized state; the OTHER company survives.
    assert _companies(s) == {"name=beta"}
    # Cascade: no relationship with Acme as an endpoint survives; Beta->Cloud remains.
    rels = s.current_relationships()
    assert len(rels) == 1
    # The document that MENTIONED Acme still exists (only its MENTIONS endpoint is gone).
    assert {d["doc_id"] for d in s.current_documents()} == {"d1"}

    # Physical purge: the contributing events are gone from the source-of-truth log.
    evs = s.read_events()
    assert not any(e["kind"] == "entity" and e["entity_type"] == "company"
                   and (e["payload"].get("properties") or {}).get("name") == "Acme"
                   for e in evs)
    assert not any(e["kind"] == "relationship"
                   and (e["payload"].get("from_key") == "Acme"
                        or e["payload"].get("to_key") == "Acme")
                   for e in evs)
    # A single contentless retraction marker records WHAT + BY WHOM, with no property values —
    # plus the OPTIONAL privacy-safe tombstone (Fable #17): idem_key HASHES of the purged events.
    markers = [e for e in evs if e["kind"] == "retraction"]
    assert len(markers) == 1
    payload = markers[0]["payload"]
    assert set(payload.keys()) <= {"target", "entity_type", "key", "actor", "retracted_idem_keys"}
    assert {"target", "entity_type", "key", "actor"} <= set(payload.keys())
    assert payload["target"] == "entity"
    assert payload["entity_type"] == "company"
    assert payload["actor"] == "user"
    # Tombstone carries sha256 content-address hashes only (no plaintext) — privacy-preserving.
    assert all(len(h) == 64 and all(c in "0123456789abcdef" for c in h)
               for h in payload.get("retracted_idem_keys", []))


# ── relationship retraction: only that edge, endpoints survive (both backends) ─────────

def test_retract_relationship_removes_only_that_edge(log_store):
    s = log_store
    _seed(s)
    removed = s.retract_relationship("in_sector", "Acme", "Cloud")
    assert removed == 1
    s.replay()

    # Both endpoint entities survive.
    assert _companies(s) == {"name=acme", "name=beta"}
    assert any(e["entity_type"] == "sector" for e in s.current_entities())
    # Only the Acme->Cloud edge is gone: Beta->Cloud and Alpha->Acme remain (3 - 1 = 2).
    assert len(s.current_relationships()) == 2

    evs = s.read_events()
    # The specific relationship event is purged; the marker names the edge (no property values).
    assert not any(e["kind"] == "relationship" and e["payload"].get("rel_key") == "in_sector"
                   and e["payload"].get("from_key") == "Acme" for e in evs)
    markers = [e for e in evs if e["kind"] == "retraction"]
    payload = dict(markers[-1]["payload"])     # cg267: a read's payloads are shared: copy to change
    # The identity fields are exact; the OPTIONAL tombstone (Fable #17) carries idem_key hashes only.
    tombstone = payload.pop("retracted_idem_keys", [])
    assert payload == {"target": "relationship", "rel_key": "in_sector",
                       "from_key": "Acme", "to_key": "Cloud", "actor": "user"}
    assert all(len(h) == 64 and all(c in "0123456789abcdef" for c in h) for h in tombstone)


# ── rebuild equivalence: retract+replay is deterministic vs a fresh replay ──────────────

def test_retract_then_rebuild_equivalence(log_store):
    s = log_store
    _seed(s)
    s.retract_entity("company", "Acme")
    s.replay()
    ents1, rels1, docs1 = s.current_entities(), s.current_relationships(), s.current_documents()
    # A second full replay of the (now compacted) surviving log yields byte-identical state.
    s.replay()
    assert s.current_entities() == ents1
    assert s.current_relationships() == rels1
    assert s.current_documents() == docs1


# ── incremental path: a retraction marker in the window forces a full rebuild ───────────

def test_retraction_marker_forces_full_rebuild_and_resets_watermark(log_store):
    s = log_store
    _seed(s)
    s.apply_incremental()   # materialization watermark now at head
    assert "name=acme" in _companies(s)

    # retract deletes contributing events (BELOW the watermark) and appends a marker (ABOVE it).
    s.retract_entity("company", "Acme")
    # Incremental alone couldn't re-materialize a below-watermark delete; the marker triggers a
    # full replay() fallback (see apply_incremental), so Acme actually disappears.
    applied = s.apply_incremental()
    assert applied >= 1
    assert "name=acme" not in _companies(s)
    # Watermark reset to head: a follow-up incremental is a no-op.
    assert s.apply_incremental() == 0


# ── idempotency / errors: retracting a nonexistent fact returns 0, log intact ───────────

def test_retract_missing_entity_returns_zero(log_store):
    s = log_store
    _seed(s)
    assert s.retract_entity("company", "Ghost") == 0
    s.replay()
    assert _companies(s) == {"name=acme", "name=beta"}   # nothing corrupted


def test_retract_missing_relationship_returns_zero(log_store):
    s = log_store
    _seed(s)
    assert s.retract_relationship("in_sector", "Acme", "Nowhere") == 0
    s.replay()
    assert len(s.current_relationships()) == 3


def test_retract_entity_rejects_empty_key(log_store):
    with pytest.raises(ValueError):
        log_store.retract_entity("company", "")


# ── validation: the contentless 'retraction' marker kind is accepted ───────────────────

def test_retraction_kind_validates():
    from canongraph.backends.log_base import LogStoreBase
    b = LogStoreBase()
    b._init_identity()
    b._validate_event("retraction", None, None, {"target": "entity", "actor": "user"})   # ok
    with pytest.raises(ValueError):
        b._validate_event("retraction", None, None, {})   # missing target + actor


# ── server + MCP + CLI end-to-end (embedded backend) ───────────────────────────────────

@pytest.fixture()
def embedded_profile(monkeypatch, tmp_path):
    """Isolated embedded (SQLite + Kùzu) profile with a rebuilt server singleton."""
    import canongraph.server as S
    from canongraph import profile as P
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    P.create_profile("work", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("work")
    S._reset_backend()
    yield "work"
    l, g = S._backend()
    l.close(); g.close()
    S._reset_backend()


def _seed_server():
    import canongraph.server as S
    S.ingest([
        _ent("company", "Acme"), _ent("company", "Beta"), _ent("sector", "Cloud"),
        _rel("in_sector", "company", "Acme", "sector", "Cloud"),
        _rel("in_sector", "company", "Beta", "sector", "Cloud"),
    ])
    S.ingest_document("d1", "Acme is a cloud company.", source="memo",
                      links=[{"entity_type": "company", "entity_key": "Acme"}])


def test_mcp_retract_entity_end_to_end(embedded_profile):
    import canongraph.server as S
    _seed_server()
    assert S.resolve("Acme", "company")["is_new"] is False

    res = S.retract(target="entity", entity_type="company", key="Acme")
    assert res["removed"] == 2   # 1 entity event + 1 in_sector relationship event
    assert res["target"] == {"target": "entity", "entity_type": "company", "key": "Acme"}

    # resolve/describe reflect the removal; the other company + sector survive.
    assert S.resolve("Acme", "company")["is_new"] is True
    assert S.resolve("Beta", "company")["is_new"] is False
    # The retracted entity has no graph node → no MENTIONS edge, but the document itself survives.
    assert {d["doc_id"] for d in S._store().current_documents()} == {"d1"}
    # keyword search over the document chunk is unaffected (docs aren't touched).
    assert S.search("cloud company", top_k=5)["passages"]
    # The audit marker records the assistant (MCP path).
    markers = [e for e in S._store().read_events() if e["kind"] == "retraction"]
    assert markers and markers[-1]["payload"]["actor"] == "assistant"


def test_mcp_retract_relationship_end_to_end(embedded_profile):
    import canongraph.server as S
    _seed_server()
    res = S.retract(target="relationship", rel_key="in_sector", from_key="Acme", to_key="Cloud")
    assert res["removed"] == 1
    # Both endpoints survive; only the edge is gone.
    assert S.resolve("Acme", "company")["is_new"] is False
    assert S.resolve("Cloud", "sector")["is_new"] is False
    assert len(S._store().current_relationships()) == 1   # only Beta->Cloud remains


def test_mcp_retract_bad_target_returns_error(embedded_profile):
    import canongraph.server as S
    _seed_server()
    assert "error" in S.retract(target="entity")                      # missing entity_type/key
    assert "error" in S.retract(target="relationship", rel_key="x")   # missing endpoints
    assert "error" in S.retract(target="nonsense")


def test_cli_retract_entity_and_relationship(embedded_profile):
    import canongraph.server as S
    import canongraph.cli as C
    _seed_server()
    # Release the server-held embedded graph before the CLI opens the same store.
    l, g = S._backend(); l.close(); g.close(); S._reset_backend()

    def _cli(argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = C.main(argv)
        return code, buf.getvalue()

    code, out = _cli(["--profile", embedded_profile, "retract", "entity", "company", "Acme"])
    assert code == 0
    assert "removed" in out

    # Reopen the server backend and confirm the entity is gone but Beta survives.
    S._reset_backend()
    assert S.resolve("Acme", "company")["is_new"] is True
    assert S.resolve("Beta", "company")["is_new"] is False

    l, g = S._backend(); l.close(); g.close(); S._reset_backend()
    code, out = _cli(["--profile", embedded_profile,
                      "retract", "relationship", "in_sector", "Beta", "Cloud"])
    assert code == 0
    S._reset_backend()
    assert len(S._store().current_relationships()) == 0   # Acme edge cascaded earlier, Beta now


# ── refusal of merge-winner / alias-target retraction surfaces on MCP + CLI ─────────────

def test_mcp_retract_merge_winner_refused(embedded_profile):
    import canongraph.server as S
    S.ingest([_ent("company", "Acme"), _ent("company", "Acme Corp")])
    S.merge("company", "Acme Corp", "Acme")   # winner=Acme Corp, loser=Acme

    res = S.retract(target="entity", entity_type="company", key="Acme Corp")
    assert "error" in res
    assert "removed" not in res
    # No phantom + nothing forgotten: the winner still resolves and the loser still folds in.
    assert S.resolve("Acme Corp", "company")["is_new"] is False
    assert S.resolve("Acme", "company")["is_new"] is False
    # No retraction marker was appended.
    assert not any(e["kind"] == "retraction" for e in S._store().read_events())


def test_mcp_retract_alias_target_refused(embedded_profile):
    import canongraph.server as S
    S.ingest([_ent("company", "Acme Corp")])
    S.alias("company", "Acme Corp", "Acme")   # alias Acme -> canonical Acme Corp

    res = S.retract(target="entity", entity_type="company", key="Acme Corp")
    assert "error" in res
    assert S.resolve("Acme Corp", "company")["is_new"] is False
    assert S.resolve("Acme", "company")["is_new"] is False
    assert not any(e["kind"] == "retraction" for e in S._store().read_events())


def test_cli_retract_merge_winner_refused(embedded_profile):
    import canongraph.server as S
    import canongraph.cli as C
    S.ingest([_ent("company", "Acme"), _ent("company", "Acme Corp")])
    S.merge("company", "Acme Corp", "Acme")
    l, g = S._backend(); l.close(); g.close(); S._reset_backend()

    def _cli(argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = C.main(argv)
        return code, out.getvalue(), err.getvalue()

    code, out, err = _cli(["--profile", embedded_profile,
                           "retract", "entity", "company", "Acme Corp"])
    assert code != 0                       # non-zero exit
    assert "folded-in identities" in err   # message on stderr

    # Nothing was forgotten: the winner still resolves and no marker was appended.
    S._reset_backend()
    assert S.resolve("Acme Corp", "company")["is_new"] is False
    assert not any(e["kind"] == "retraction" for e in S._store().read_events())
