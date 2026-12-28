"""Task 1 — auto-resolve on write.

`ingest()` resolves each eligible entity event against EXISTING entities before append. Three
bands, none blocking: an exact identity hit updates as today; a borderline near-match CREATES
the entity and reports advisory `resolution_warnings` (shipped ON); a confident match FOLDS the
write onto the matched entity — identity PROPERTY rewritten to the canonical spelling (identity
derives from properties; rewriting entity_key would be a no-op), the source's original spelling
preserved as provenance `resolved_from` — ONLY when CG_AUTO_RESOLVE=on (the fold ships OFF and
degrades to the warning band). Composite-identity and no-policy types are exempt everywhere,
including `resolve`'s confident suggestion. Per-event `on_conflict` overrides the call-level
default, because contextual judgment beats string similarity in both directions.

Runs on the EMBEDDED backend (buyout-pe topology: `company`/`deal` single-key, `metric`
composite), mirroring the test_server_name_warnings.py conventions.
"""
import pytest


@pytest.fixture()
def S(monkeypatch):
    """An isolated embedded profile (buyout-pe topology) served by canongraph.server.
    CANONGRAPH_HOME isolation comes from the suite-wide autouse fixture."""
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_AUTO_RESOLVE"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("ar", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("ar")
    S._reset_backend()
    yield S
    S._reset_backend()


@pytest.fixture()
def fold_on(monkeypatch):
    monkeypatch.setenv("CG_AUTO_RESOLVE", "on")


def _company(name, **props):
    return {"kind": "entity", "entity_type": "company", "entity_key": name,
            "payload": {"properties": {"name": name, **props}}}


def _companies(S):
    return [e for e in S._store().current_entities() if e["entity_type"] == "company"]


def _entity_events(S):
    return [e for e in S._store().read_events() if e["kind"] == "entity"]


# ── the bands, fold gated OFF (the shipped default) ──────────────────────────────────────


def test_confident_match_degrades_to_warning_when_fold_gated_off(S):
    S.ingest([_company("Acme Corporation")])
    out = S.ingest([_company("Acme Corporaton")])          # typo, scores >= the confident bar
    assert len(_companies(S)) == 2                          # no silent merge with the gate off
    (w,) = out["resolution_warnings"]
    assert w["entity_type"] == "company" and w["name"] == "Acme Corporaton"
    assert any(c["name"] == "Acme Corporation" and c["score"] >= 0.85
               for c in w["candidates"])
    # No fold happened, so nothing claims one: no resolved_from anywhere in the log.
    assert all("resolved_from" not in (e["payload"].get("_prov") or {})
               for e in _entity_events(S))


def test_borderline_creates_and_warns(S):
    S.ingest([_company("Globex Inc")])
    out = S.ingest([_company("Globex Incorporated")])       # suffix variant: below the bar
    assert len(_companies(S)) == 2
    (w,) = out["resolution_warnings"]
    assert w["candidates"][0]["name"] == "Globex Inc"
    assert 0.6 <= w["candidates"][0]["score"] < 0.85
    assert "merge" in w["warning"]


def test_below_floor_creates_silently(S):
    S.ingest([_company("Acme Corporation")])
    out = S.ingest([_company("Nakatomi Trading")])
    assert "resolution_warnings" not in out                 # byte-identical clean response
    assert len(_companies(S)) == 2


def test_exact_hit_is_untouched(S):
    S.ingest([_company("Acme Corporation", hq="Boston")])
    out = S.ingest([_company("ACME corporation", hq="NYC")])   # normalizes to the same identity
    assert "resolution_warnings" not in out
    assert len(_companies(S)) == 1
    assert _companies(S)[0]["properties"]["hq"] == "NYC"


# ── the confident fold (CG_AUTO_RESOLVE=on) ──────────────────────────────────────────────


def test_confident_fold_reuses_the_canonical_identity(S, fold_on):
    S.ingest([_company("Acme Corporation")])
    out = S.ingest([_company("Acme Corporaton", hq="Boston")])
    assert out["appended"] == 1
    assert "resolution_warnings" not in out                 # silent per spec
    (ent,) = _companies(S)                                  # ONE node
    assert ent["properties"]["name"] == "Acme Corporation"
    assert ent["properties"]["hq"] == "Boston"              # non-identity props merged onto it
    # The log stores the CANONICAL identity and preserves what the source actually said.
    folded = _entity_events(S)[-1]
    assert folded["payload"]["properties"]["name"] == "Acme Corporation"
    assert folded["payload"]["_prov"]["resolved_from"] == "Acme Corporaton"


def test_acceptance_punctuation_variant_folds(S, fold_on):
    """The spec's acceptance case: {name:'Acme Inc'} then {name:'Acme, Inc.'} -> ONE node."""
    S.ingest([_company("Acme Inc")])
    S.ingest([_company("Acme, Inc.")])
    assert len(_companies(S)) == 1


def test_entity_provenance_surfaces_the_fold(S, fold_on):
    S.ingest([_company("Acme Inc")])
    S.ingest([_company("Acme, Inc.")])
    s = S._store()
    prov = s.entity_provenance("company", s.derive_key("company", {"name": "Acme Inc"}))
    assert prov[0]["resolved_from"] == "Acme, Inc."         # newest-first: the folded write
    assert prov[1]["resolved_from"] is None                 # the original create


def test_short_names_never_fold(S, fold_on):
    """_confident_bar, not a flat 0.85: 'Ian'/'Ivan' score 0.857 — above a flat bar, far below
    the near-exact short-name bar — so a short name is warned about, never silently merged."""
    S.ingest([_company("Ivan")])
    out = S.ingest([_company("Ian")])
    assert len(_companies(S)) == 2
    assert out["resolution_warnings"][0]["candidates"][0]["name"] == "Ivan"


def test_fold_provenance_keeps_actor_and_schema(S, fold_on):
    """resolved_from rides the normal _apply_prov fold as a TOP-LEVEL field — it must never
    displace the other provenance (writing payload._prov directly would short-circuit the fold
    and drop actor/schema_version from every folded event)."""
    from canongraph.topology import schema_fingerprint
    S.ingest([_company("Acme Inc")])
    S.ingest([_company("Acme, Inc.")])
    prov = _entity_events(S)[-1]["payload"]["_prov"]
    assert prov["resolved_from"] == "Acme, Inc."
    assert prov["actor"] == "assistant"
    assert prov["schema_version"] == schema_fingerprint(S._topo())


# ── batch-consistent rewriting ───────────────────────────────────────────────────────────


def test_same_batch_relationship_follows_the_fold(S, fold_on):
    """An edge referencing the PRE-fold spelling in the same batch must land on the canonical
    node, not dangle on a phantom identity that never materializes."""
    S.ingest([_company("Acme Corporation")])
    S.ingest([
        _company("Acme Corporaton"),                        # folds to Acme Corporation
        {"kind": "entity", "entity_type": "deal", "entity_key": "Alpha",
         "payload": {"properties": {"codename": "Alpha"}}},
        {"kind": "relationship", "payload": {
            "rel_key": "targets", "from_type": "deal", "from_key": "Alpha",
            "to_type": "company", "to_key": "Acme Corporaton"}}])   # pre-fold spelling
    assert len(_companies(S)) == 1
    rel = S._store().current_relationships()[0]
    canonical_id = _companies(S)[0]["entity_id"]
    assert rel["to_entity_id"] == canonical_id
    # The LOG stores the rewritten endpoint too — replay is a pure fold of canonical identity.
    rel_ev = [e for e in S._store().read_events() if e["kind"] == "relationship"][0]
    assert rel_ev["payload"]["to_key"] == "Acme Corporation"


def test_same_batch_dict_shaped_endpoint_follows_the_fold(S, fold_on):
    S.ingest([_company("Acme Corporation")])
    S.ingest([
        _company("Acme Corporaton"),
        {"kind": "entity", "entity_type": "deal", "entity_key": "Alpha",
         "payload": {"properties": {"codename": "Alpha"}}},
        {"kind": "relationship", "payload": {
            "rel_key": "targets", "from_type": "deal", "from_key": "Alpha",
            "to_type": "company", "to_key": {"name": "Acme Corporaton"}}}])
    rel_ev = [e for e in S._store().read_events() if e["kind"] == "relationship"][0]
    assert rel_ev["payload"]["to_key"] == {"name": "Acme Corporation"}   # dict stays dict


def test_same_batch_document_link_follows_the_fold(S, fold_on):
    S.ingest([_company("Acme Corporation")])
    S.ingest([
        _company("Acme Corporaton"),
        {"kind": "document", "payload": {
            "doc_id": "d1", "text": "acme memo",
            "links": [{"entity_type": "company", "entity_key": "Acme Corporaton"}]}}])
    doc_ev = [e for e in S._store().read_events() if e["kind"] == "document"][0]
    assert doc_ev["payload"]["links"][0]["entity_key"] == "Acme Corporation"


# ── composite-identity exemption ─────────────────────────────────────────────────────────


def _metric(company, name, period, value="1"):
    return {"kind": "entity", "entity_type": "metric", "entity_key": None,
            "payload": {"properties": {"company": company, "name": name,
                                       "period": period, "value": value}}}


def test_composite_type_never_folds_or_warns(S, fold_on):
    """`metric` declares resolution_keys [company, name, period]: 2023 and 2024 revenue are
    DISTINCT by declared identity even though their display names are identical — no fold, and
    no noise warnings from a score that says nothing about composite identity."""
    S.ingest([_metric("Acme", "revenue", "2023")])
    out = S.ingest([_metric("Acme", "revenue", "2024")])
    assert "resolution_warnings" not in out
    metrics = [e for e in S._store().current_entities() if e["entity_type"] == "metric"]
    assert len(metrics) == 2
    assert all("resolved_from" not in (e["payload"].get("_prov") or {})
               for e in _entity_events(S))


def test_composite_endpoint_keys_pass_through_unchanged(S, fold_on):
    key = {"company": "Acme", "name": "revenue", "period": "2024"}
    S.ingest([
        _metric("Acme", "revenue", "2024"),
        {"kind": "entity", "entity_type": "deal", "entity_key": "Alpha",
         "payload": {"properties": {"codename": "Alpha"}}},
        {"kind": "relationship", "payload": {
            "rel_key": "has_metric", "from_type": "deal", "from_key": "Alpha",
            "to_type": "metric", "to_key": dict(key)}}])
    rel_ev = [e for e in S._store().read_events() if e["kind"] == "relationship"][0]
    assert rel_ev["payload"]["to_key"] == key


def test_resolve_never_suggests_confident_reuse_for_composite_types(S):
    """Same exemption on the READ path: the capture skill's resolve-then-reuse protocol must
    not be told to reuse a composite-identity entity that ingest refuses to fold — that would
    move the cross-merge into the protocol by hand."""
    S.ingest([_metric("Acme", "revenue", "2023")])
    r = S.resolve("revenue", "metric",
                  properties={"company": "Acme", "name": "revenue", "period": "2024"})
    assert r["is_new"] is True
    assert r["candidates"], "candidates still surface as information"
    assert r["candidates"][0]["score"] >= 0.85              # would be 'confident' for a company
    assert r["is_new_suggested"] is True                    # but never claims confidence here


# ── per-event and call-level on_conflict ─────────────────────────────────────────────────


def test_per_event_force_new_beats_a_confident_match(S, fold_on):
    S.ingest([_company("Acme Corporation")])
    out = S.ingest([{**_company("Acme Corporaton"), "on_conflict": "force_new"}])
    assert len(_companies(S)) == 2                          # contextual judgment wins
    assert "resolution_warnings" not in out
    assert all("resolved_from" not in (e["payload"].get("_prov") or {})
               for e in _entity_events(S))


def test_per_event_merge_folds_a_borderline_match_despite_the_gate(S):
    """merge:<key> is the caller's explicit judgment — it applies with CG_AUTO_RESOLVE off."""
    S.ingest([_company("Globex Inc")])
    out = S.ingest([{**_company("Globex Incorporated", hq="Berlin"),
                     "on_conflict": "merge:Globex Inc"}])
    assert "resolution_warnings" not in out
    (ent,) = _companies(S)
    assert ent["properties"]["name"] == "Globex Inc" and ent["properties"]["hq"] == "Berlin"
    assert _entity_events(S)[-1]["payload"]["_prov"]["resolved_from"] == "Globex Incorporated"


def test_call_level_merge_applies_to_a_single_entity_batch(S):
    S.ingest([_company("Globex Inc")])
    out = S.ingest([_company("Globex Incorporated", hq="Berlin")],
                   on_conflict="merge:Globex Inc")
    assert "resolution_warnings" not in out
    (ent,) = _companies(S)
    assert ent["properties"]["name"] == "Globex Inc" and ent["properties"]["hq"] == "Berlin"


def test_per_event_merge_rewrites_same_batch_references(S):
    """A mixed batch (entity + deal + edge) is the normal capture shape — the per-event
    directive carries the merge, and same-batch references still follow the fold."""
    S.ingest([_company("Globex Inc")])
    S.ingest([
        {**_company("Globex Incorporated"), "on_conflict": "merge:Globex Inc"},
        {"kind": "entity", "entity_type": "deal", "entity_key": "Beta",
         "payload": {"properties": {"codename": "Beta"}}},
        {"kind": "relationship", "payload": {
            "rel_key": "targets", "from_type": "deal", "from_key": "Beta",
            "to_type": "company", "to_key": "Globex Incorporated"}}])
    assert len(_companies(S)) == 1
    rel_ev = [e for e in S._store().read_events() if e["kind"] == "relationship"][0]
    assert rel_ev["payload"]["to_key"] == "Globex Inc"


def test_merge_target_missing_raises_and_appends_nothing(S):
    S.ingest([_company("Globex Inc")])
    before = len(S._store().read_events())
    with pytest.raises(ValueError, match="does not resolve"):
        S.ingest([{**_company("Globex Incorporated"), "on_conflict": "merge:Nonexistent Co"}])
    assert len(S._store().read_events()) == before          # batch-atomic: nothing leaked


def test_merge_on_an_entity_that_already_exists_raises(S):
    """Two EXISTING entities are the `merge` tool's job — the directive only redirects a NEW
    assertion."""
    S.ingest([_company("Globex Inc"), _company("Globex Incorporated")])
    with pytest.raises(ValueError, match="already exists as its own entity"):
        S.ingest([{**_company("Globex Incorporated"), "on_conflict": "merge:Globex Inc"}])


def test_call_level_merge_with_two_entity_events_is_ambiguous(S):
    S.ingest([_company("Globex Inc")])
    with pytest.raises(ValueError, match="ambiguous"):
        S.ingest([_company("A"), _company("B")], on_conflict="merge:Globex Inc")


def test_merge_on_composite_type_raises(S):
    S.ingest([_metric("Acme", "revenue", "2023")])
    with pytest.raises(ValueError, match="composite"):
        S.ingest([{**_metric("Acme", "revenue", "2024"), "on_conflict": "merge:x"}])


@pytest.mark.parametrize("bad", ["merge:", "reject", "", None, "AUTO"])
def test_invalid_on_conflict_raises(S, bad):
    with pytest.raises(ValueError, match="on_conflict"):
        S.ingest([_company("Acme")], on_conflict=bad)


def test_invalid_per_event_on_conflict_raises(S):
    with pytest.raises(ValueError, match="on_conflict"):
        S.ingest([{**_company("Acme"), "on_conflict": "bogus"}])


# ── in-batch resolution ──────────────────────────────────────────────────────────────────


def test_in_batch_variants_converge_when_fold_on(S, fold_on):
    """The acceptance case with both spellings arriving TOGETHER: later events resolve against
    batch-pending entities too, and fold to the pending event's spelling."""
    out = S.ingest([_company("Acme Corporation"), _company("Acme Corporaton", hq="Boston")])
    assert out["appended"] == 2
    (ent,) = _companies(S)
    assert ent["properties"]["name"] == "Acme Corporation"
    assert ent["properties"]["hq"] == "Boston"
    assert _entity_events(S)[-1]["payload"]["_prov"]["resolved_from"] == "Acme Corporaton"


def test_in_batch_exact_twin_is_silent(S):
    out = S.ingest([_company("Acme Corporation"), _company("acme corporation", hq="NYC")])
    assert "resolution_warnings" not in out                 # same natural key = same node
    assert len(_companies(S)) == 1


def test_in_batch_variant_warns_when_fold_off(S):
    out = S.ingest([_company("Acme Corporation"), _company("Acme Corporaton")])
    assert len(_companies(S)) == 2
    (w,) = out["resolution_warnings"]
    assert w["candidates"][0]["why"] == "created earlier in this batch"
    assert w["candidates"][0]["id"] is None                 # no entity_id exists yet


def test_in_batch_relationship_to_pending_fold_lands_on_one_node(S, fold_on):
    S.ingest([
        _company("Acme Corporation"),
        _company("Acme Corporaton"),                        # folds onto the pending first event
        {"kind": "entity", "entity_type": "deal", "entity_key": "Alpha",
         "payload": {"properties": {"codename": "Alpha"}}},
        {"kind": "relationship", "payload": {
            "rel_key": "targets", "from_type": "deal", "from_key": "Alpha",
            "to_type": "company", "to_key": "Acme Corporaton"}}])
    assert len(_companies(S)) == 1
    rel = S._store().current_relationships()[0]
    assert rel["to_entity_id"] == _companies(S)[0]["entity_id"]


# ── security / sync / determinism ────────────────────────────────────────────────────────


def test_authenticated_client_cannot_forge_resolved_from(S):
    """resolved_from is the SERVER's fold record — a client-supplied top-level value is dropped
    on the authenticated path exactly like source_doc_id (B2 second channel)."""
    ev = {**_company("Honest Co"), "resolved_from": "Forged Original"}
    tok = S._REQUEST_ACTOR.set("alice")
    try:
        S.ingest([ev])
    finally:
        S._REQUEST_ACTOR.reset(tok)
    prov = _entity_events(S)[-1]["payload"]["_prov"]
    assert prov.get("resolved_from") is None
    assert prov["actor"] == "alice"


def test_local_caller_resolved_from_rides_like_source_doc_id(S):
    """The local/stdio path is trusted (matches source_doc_id semantics exactly): a top-level
    resolved_from from a local caller survives into _prov."""
    S.ingest([{**_company("Local Co"), "resolved_from": "Local Original"}])
    assert _entity_events(S)[-1]["payload"]["_prov"]["resolved_from"] == "Local Original"


def test_sync_import_bypasses_resolution(S, fold_on, tmp_path, monkeypatch):
    """Team-sync is STRUCTURALLY exempt: import_segment appends at the store layer, never
    through server.ingest — an imported variant lands byte-verbatim (no fold, no
    resolved_from) even with CG_AUTO_RESOLVE=on, preserving content-address dedup."""
    from canongraph import sync
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    from canongraph.topology import load_topology
    t = load_topology("topologies/buyout-pe.yaml")
    kw = dict(resolution=t.resolution_map(),
              entity_types=[e.key for e in t.entities],
              relationships={r.key: (r.from_, r.to) for r in t.relationships})
    sender = SqliteLogStore(str(tmp_path / "sender.sqlite"), **kw)
    sender.init_schema()
    sender.append_events([_company("Acme Corporaton")])     # the would-fold variant
    seg = sync.build_segment(sender, t, actor="alice", key="k")

    S.ingest([_company("Acme Corporation")])                # receiver already holds the canonical
    receiver = S._store()
    with receiver.write_lock():
        out = sync.import_segment(receiver, seg, "k", t)
    assert out["appended"] == 1
    imported = _entity_events(S)[-1]
    assert imported["payload"]["properties"]["name"] == "Acme Corporaton"   # byte-verbatim
    assert "resolved_from" not in (imported["payload"].get("_prov") or {})
    sender.close()


def test_rebuild_equivalence_over_a_folded_log(S, fold_on):
    """The replay-determinism guardrail: a log containing folded events must rebuild to the
    SAME materialized state — the fold decision lives in the log (rewritten identity), and
    materialization never calls the fuzzy scorer."""
    S.ingest([_company("Acme Corporation")])
    S.ingest([
        _company("Acme Corporaton", hq="Boston"),
        {"kind": "entity", "entity_type": "deal", "entity_key": "Alpha",
         "payload": {"properties": {"codename": "Alpha"}}},
        {"kind": "relationship", "payload": {
            "rel_key": "targets", "from_type": "deal", "from_key": "Alpha",
            "to_type": "company", "to_key": "Acme Corporaton"}}])
    s = S._store()

    def _state():
        ents = sorted((e["entity_type"], e["natural_key"], tuple(sorted(e["properties"].items())))
                      for e in s.current_entities())
        rels = sorted((r["rel_key"], r["from_entity_id"], r["to_entity_id"])
                      for r in s.current_relationships())
        return ents, rels

    before = _state()
    with s.write_lock():
        s.replay()                                          # full rebuild from the log
    assert _state() == before


# ── Review round 3: provenance must survive a caller-supplied _prov ───────────────────────


def test_local_prov_does_not_swallow_resolved_from(S, fold_on):
    """REGRESSION (review D1). `_apply_prov` used to return early whenever the payload already
    carried a `_prov`, silently discarding every server-set field for that event. On the
    authenticated path a client `_prov` is stripped first, so the loss was invisible — but a
    LOCAL caller supplying its own `_prov` lost `actor`, `schema_version`, and (once the fold
    landed) `resolved_from`: the record of the spelling the source actually asserted. Same
    silent-data-loss class as the synonym collision, reached through a different door.

    Backfill is non-clobbering — the caller's own keys still win.
    """
    S.ingest([_company("Globex Corporation")])
    S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "Globex Corporaton",
               "payload": {"properties": {"name": "Globex Corporaton"},
                           "_prov": {"actor": "local-tool"}}}])
    prov = _entity_events(S)[-1]["payload"].get("_prov", {})
    assert prov["actor"] == "local-tool"                      # caller value NOT clobbered
    assert prov.get("resolved_from") == "Globex Corporaton"   # ...fold still recorded
    assert prov.get("schema_version")                         # server fields backfilled


def test_merge_key_records_resolved_from_with_caller_prov(S):
    """The same hole is reachable in the DEFAULT (gate-off) config via explicit
    `on_conflict: merge:<key>`, which folds regardless of CG_AUTO_RESOLVE — so that path must
    record the original spelling too."""
    S.ingest([_company("Initech LLC")])
    S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "Initech",
               "on_conflict": "merge:Initech LLC",
               "payload": {"properties": {"name": "Initech"},
                           "_prov": {"actor": "local-tool"}}}])
    prov = _entity_events(S)[-1]["payload"].get("_prov", {})
    assert prov["actor"] == "local-tool"
    assert prov.get("resolved_from") == "Initech"


def test_rest_strips_per_event_on_conflict(S, monkeypatch):
    """REGRESSION (review D2). `_rest_ingest` passes on_conflict="force_new" and both the comment
    and the CHANGELOG claim REST "keeps today's byte-identical behavior" — but a PER-EVENT
    `on_conflict` overrides the call-level value, so a REST caller could fold anyway, including
    `merge:<key>` with the gate OFF. Not a privilege escalation (a REST writer could always write
    the canonical spelling directly), but a documented scope claim has to be true or it is worse
    than no claim. REST strips the per-event field so the call-level value is authoritative."""
    from starlette.testclient import TestClient
    from canongraph.server import build_http_app
    monkeypatch.setenv("CG_AUTH_TOKEN", "secret")
    client = TestClient(build_http_app())
    S.ingest([_company("Globex Incorporated")])
    r = client.post("/api/v1/ingest", headers={"Authorization": "Bearer secret"}, json={"events": [
        {"kind": "entity", "entity_type": "company", "entity_key": "Globex",
         "on_conflict": "merge:Globex Incorporated",
         "payload": {"properties": {"name": "Globex"}}}]})
    assert r.status_code == 200, r.text
    names = sorted(e["properties"].get("name") for e in _companies(S))
    assert names == ["Globex", "Globex Incorporated"]     # NOT folded — two distinct entities
