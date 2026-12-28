"""SF-7 — CI coverage of the MCP tool surface on the EMBEDDED backend.

The behavioral tests for the primary MCP tools (describe_entity, resolve, ingest/ingest_document,
the search NOTICE) live in test_server_*.py behind @pytest.mark.integration, so they SKIP without
live Postgres+Neo4j. CI runs embedded-only, so the MCP tool wrappers / response-shaping ran there
only indirectly. These variants drive the SAME server.* tool functions on an EMBEDDED (SQLite +
Kùzu) profile — mirroring the embedded-profile pattern in test_fact_retraction.py — so the MCP
surface is exercised in CI. The integration variants are NOT replaced; these are additive.
"""
import pytest


# ── embedded profile fixture (same pattern as test_fact_retraction.py) ─────────────────────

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


def _ent(entity_type, **props):
    return {"kind": "entity", "entity_type": entity_type, "payload": {"properties": props}}


def _rel(rel_key, from_type, from_key, to_type, to_key):
    return {"kind": "relationship", "payload": {
        "rel_key": rel_key, "from_type": from_type, "from_key": from_key,
        "to_type": to_type, "to_key": to_key, "properties": {}}}


def _seed(S):
    S.ingest([
        _ent("company", name="Acme", hq="Denver"),
        _ent("sector", name="Cyber"),
        _ent("deal", codename="Alpha"),
        _rel("in_sector", "company", "Acme", "sector", "Cyber"),
        _rel("targets", "deal", "Alpha", "company", "Acme"),
    ])


# ── ingest: round-trip through the MCP tool ────────────────────────────────────────────────

def test_mcp_ingest_round_trip(embedded_profile):
    import canongraph.server as S
    out = S.ingest([
        _ent("company", name="Acme", hq="Austin"),
        _ent("deal", codename="Alpha"),
        _rel("targets", "deal", "Alpha", "company", "Acme"),
    ])
    assert out["appended"] == 3
    assert out["entities"] == 2 and out["relationships"] == 1
    # The facts round-trip: resolve reflects the newly-ingested entity.
    assert S.resolve("Acme", "company")["is_new"] is False


# ── resolve: exact hit shape + ranked candidates on a near-miss ────────────────────────────

def test_mcp_resolve_exact_and_candidates(embedded_profile):
    import canongraph.server as S
    S.ingest([_ent("company", name="Acme")])

    # EXACT hit shape (case/space variant normalizes to the stored entity).
    hit = S.resolve("  acme ", "company")
    assert hit["is_new"] is False and hit["entity_id"]
    assert hit["properties"] == {"name": "Acme"}
    assert hit["exact"] is not None and hit["exact"]["id"] == hit["entity_id"]
    assert hit["candidates"] == [] and hit["is_new_suggested"] is False

    # MISS surfaces the existing entity as a ranked near-match candidate (reuse over duplicate).
    miss = S.resolve("Acme Corporation", "company")
    assert miss["is_new"] is True and miss["entity_id"] is None and miss["exact"] is None
    assert hit["entity_id"] in [c["id"] for c in miss["candidates"]]
    top = miss["candidates"][0]
    assert 0.0 < top["score"] <= 1.0 and top["why"].startswith("name similarity")

    # A genuinely novel name has no candidates and is confidently new.
    novel = S.resolve("Zephyr Quantum Dynamics", "company")
    assert novel["is_new"] is True and novel["candidates"] == []
    assert novel["is_new_suggested"] is True


# ── resolve: "Lastname, Firstname" gap (T7 Part A #1) ───────────────────────────────────────

def test_mcp_resolve_lastname_comma_firstname_finds_existing_entity(embedded_profile):
    """'Doe, Jane' vs an existing 'Jane Doe' scores BELOW even the 0.6 candidate floor today
    (the comma stays glued to 'doe,' so _token_cosine's set-based match never fires) — a
    genuine 'Lastname, Firstname' query surfaces ZERO candidates, silently missing an entity
    that plainly already exists. After stripping comparison-only punctuation, the tokens become
    {doe, jane} on both sides, matching exactly regardless of order."""
    import canongraph.server as S
    S.ingest([_ent("advisor", name="Jane Doe")])
    r = S.resolve("Doe, Jane", "advisor")
    assert r["candidates"], "'Doe, Jane' should surface 'Jane Doe' as a near-match candidate"
    assert any(c["name"] == "Jane Doe" for c in r["candidates"])
    # The comma-normalized form is a full token match, so it's confident, not merely offered.
    assert r["is_new_suggested"] is False


# ── resolve: length-aware confident-reuse bar for short names (T7 Part A #2) ────────────────

def test_mcp_resolve_short_name_near_miss_is_not_auto_confident(embedded_profile):
    """A genuinely DIFFERENT short name ('Ian' vs an existing 'Ivan') scores ~0.857 under
    _name_similarity — ABOVE the flat 0.85 confident-reuse bar — so today it would silently
    auto-reuse 'Ivan' for a resolve('Ian', ...) call. Short names carry the highest per-character
    risk from a single edit, so the confident bar must be stricter there; this must remain a
    (strong) CANDIDATE, never an auto-confident merge."""
    import canongraph.server as S
    S.ingest([_ent("advisor", name="Ivan")])
    r = S.resolve("Ian", "advisor")
    assert r["is_new"] is True and r["exact"] is None
    assert r["candidates"], "'Ian' should still surface 'Ivan' as a candidate"
    assert r["candidates"][0]["name"] == "Ivan"
    assert r["is_new_suggested"] is True, (
        "a different short name scoring ~0.857 against an existing short name must NOT "
        "auto-confident-reuse")


def test_mcp_resolve_long_single_word_typo_still_confident(embedded_profile):
    """Regression (T7 review): 'short' must be by CHARACTER length, not token count. A LONG
    single-word name ('Salesforce') is not per-character-fragile, so an ordinary one-char typo
    ('Saleforce', ~0.95) must STILL confidently reuse — not get demoted to candidate-only just for
    being one token. (Genuinely short single words like 'Ian' are still caught by the length rule.)"""
    import canongraph.server as S
    S.ingest([_ent("company", name="Salesforce")])
    r = S.resolve("Saleforce", "company")
    assert r["candidates"] and r["candidates"][0]["name"] == "Salesforce"
    assert r["is_new_suggested"] is False, (
        "a long single-word one-char typo must confidently reuse (0.85 bar), not fall to "
        "candidate-only because it is a single token")


def test_mcp_resolve_short_name_punctuation_variant_still_confident(embedded_profile):
    """The length-aware bar must not become a blanket 'short names never confident-reuse' rule:
    a punctuation-only variant of the SAME short name (identical once comparison-only
    punctuation is stripped) still confidently reuses -- only genuinely-different short names
    are held back."""
    import canongraph.server as S
    S.ingest([_ent("advisor", name="Acme")])
    r = S.resolve("Acme,", "advisor")   # trailing comma -> distinct identity key -> a MISS ...
    assert r["is_new"] is True and r["exact"] is None
    assert r["candidates"] and r["candidates"][0]["name"] == "Acme"
    # ... but a near-match so strong (identical after punctuation-stripping) it's still confident.
    assert r["is_new_suggested"] is False


def test_mcp_resolve_real_duplicate_and_typo_still_confident(embedded_profile):
    """Guard: existing confident-reuse behavior for LONGER names is unaffected by the
    length-aware bar (real duplicates like 'Acme'/'Acme Corp' stay candidates as before; this
    just re-confirms the exact-match path for a case/space typo variant, which is untouched)."""
    import canongraph.server as S
    S.ingest([_ent("company", name="Acme Global Holdings")])
    hit = S.resolve("  acme global holdings ", "company")   # case/space variant -> EXACT
    assert hit["is_new"] is False and hit["is_new_suggested"] is False


# ── resolve: single-token names (T7 Part A #3 — investigated, locked) ───────────────────────

def test_mcp_resolve_single_token_exact_match_is_confident(embedded_profile):
    """Investigation: does a single-token query ('Dana') that EXACTLY matches an existing
    single-token entity confidently reuse? Yes -- the EXACT match path (identity natural-key
    lookup) handles this BEFORE near-match scoring ever runs, so it's already correct. Locking
    this behavior with a test rather than changing anything (per the brief: fix only what's
    actually broken)."""
    import canongraph.server as S
    S.ingest([_ent("advisor", name="Dana")])
    r = S.resolve("Dana", "advisor")
    assert r["is_new"] is False and r["is_new_suggested"] is False
    assert r["exact"] is not None and r["exact"]["id"] == r["entity_id"]


def test_mcp_resolve_single_token_subset_of_longer_name_is_strong_candidate_not_auto_merged(
        embedded_profile):
    """The ACTUAL single-token gap: a single-token query ('Dana') against an existing MULTI-token
    entity ('Dana Reyes') is a strict-subset case, not an exact match. This is a deliberate
    judgment call (per the brief): surface it as a strong top candidate so the agent can choose
    to reuse it, but don't auto-merge -- 'Dana' the query could plausibly be a different person
    entirely, so this must stay a candidate, not a confident reuse."""
    import canongraph.server as S
    S.ingest([_ent("advisor", name="Dana Reyes")])
    r = S.resolve("Dana", "advisor")
    assert r["is_new"] is True and r["exact"] is None
    assert r["candidates"] and r["candidates"][0]["name"] == "Dana Reyes"
    assert r["is_new_suggested"] is True


# ── describe_entity: full shape (props, neighbors, documents, provenance) ───────────────────

def test_mcp_describe_entity_shape(embedded_profile):
    import canongraph.server as S
    _seed(S)
    S.ingest_document("cimA", "Acme is a leading cyber firm.", source="cimA.pdf",
                      links=[{"entity_type": "company", "entity_key": "Acme"}])

    out = S.describe_entity("Acme")
    assert out["found"] is True and out["entity_type"] == "company"
    assert out["properties"]["hq"] == "Denver"
    # both relationships (company in_sector sector; deal targets company) are surfaced
    assert {n["rel_key"] for n in out["neighbors"]} == {"in_sector", "targets"}
    assert out["neighbors_total"] == 2
    assert any(d["doc_id"] == "cimA" for d in out["documents"])
    # provenance (who recorded it) — actor defaults to "assistant" on the MCP write path.
    assert out["provenance"] and out["provenance"][0]["actor"] == "assistant"

    # resolve-by-id path also works through the tool.
    r = S.resolve("Acme", "company")
    assert S.describe_entity(r["entity_id"])["entity_id"] == r["entity_id"]

    # a miss returns the found=false shape, not an exception.
    miss = S.describe_entity("Nonexistent Co")
    assert miss["found"] is False and "error" in miss


# ── describe_entity: neighbor edge semantics (rel_key/properties/direction) — T7 Part B ─────

def test_mcp_describe_entity_neighbors_surface_rel_key_properties_and_direction(embedded_profile):
    """Two neighbors of the SAME entity via DIFFERENT relationship types must be distinguishable
    from the response alone: rel_key (relationship type) + the edge's own properties + direction.
    Mirrors the review's "Maya leads Atlas" vs "Raj works_on Atlas" example using this topology's
    'targets' (no edge properties) and 'advised_by' (property-bearing: role/fee) relationships."""
    import canongraph.server as S
    S.ingest([
        _ent("deal", codename="Alpha"),
        _ent("company", name="Acme"),
        _ent("advisor", name="Jane Doe"),
        _rel("targets", "deal", "Alpha", "company", "Acme"),
        {"kind": "relationship", "payload": {
            "rel_key": "advised_by", "from_type": "deal", "from_key": "Alpha",
            "to_type": "advisor", "to_key": "Jane Doe",
            "properties": {"role": "lead advisor", "fee": 500000}}},
    ])

    # 'deal's resolution key is 'codename', so its natural_key is 'codename=alpha' rather than a
    # bare 'alpha' -- describe_entity's own free-text matcher (_entity_matches) only checks the
    # 'name' PROPERTY/natural_key/entity_id, so resolve by entity_id here (unrelated to this
    # test's actual target: the neighbor edge shape).
    deal_id = S.resolve("Alpha", "deal")["entity_id"]
    out = S.describe_entity(deal_id)
    by_name = {n["name"]: n for n in out["neighbors"]}

    # existing fields stay intact (additive, not a replacement) ...
    assert by_name["Acme"]["entity_type"] == "company"
    assert by_name["Jane Doe"]["entity_type"] == "advisor"
    # ... plus rel_key/properties/direction distinguish the two edges from the return alone.
    assert by_name["Acme"]["rel_key"] == "targets"
    assert by_name["Acme"]["properties"] == {}
    assert by_name["Acme"]["direction"] == "out"
    assert by_name["Jane Doe"]["rel_key"] == "advised_by"
    assert by_name["Jane Doe"]["properties"] == {"role": "lead advisor", "fee": 500000}
    assert by_name["Jane Doe"]["direction"] == "out"


# ── ingest_document + search: round-trip + the untrusted-content NOTICE field ───────────────

def test_mcp_ingest_document_and_search_notice(embedded_profile):
    import canongraph.server as S
    from canongraph.server import _UNTRUSTED_CONTENT_NOTICE

    # The NOTICE is present even on an EMPTY graph (no passages, a `note` explaining why).
    empty = S.search("anything", top_k=3)
    assert empty["passages"] == [] and "note" in empty
    assert empty["notice"] == _UNTRUSTED_CONTENT_NOTICE

    out = S.ingest_document("cimA", "Northstar grew revenue 40% driven by cloud expansion.",
                            source="cimA.pdf")
    assert out["doc_id"] == "cimA" and out["chunks_indexed"] >= 1

    # search finds the passage AND every response carries the untrusted-content notice.
    res = S.search("what drove revenue growth", top_k=3)
    assert res["passages"] and res["passages"][0]["source"] == "cimA.pdf"
    assert res["notice"] == _UNTRUSTED_CONTENT_NOTICE


# ── Tier 1 #5: confidence-floor write-time guard + read-time controls ──────────────────────
# GUARD (Part B, the core change): a below-floor ("unsure") entity-property update must NOT
# overwrite a property whose CURRENT value is above-floor ("trusted"); a confident correction
# (>= floor) always applies. Verified through the public MCP ingest/describe_entity tools (not
# just the backend directly) so the whole write path — including auto-promotion/floor resolution
# — is exercised. See tests/test_incremental_materialization.py for the lower-level
# fold_entity_properties()/backend-conformance coverage (the determinism invariant).

def _person(name, confidence=None, **props):
    # The "company" entity type's identity is derived from its `name` (resolution_keys=["name"]),
    # so EVERY entity event asserting it must carry `name` (the engine's existing constraint —
    # unrelated to this feature: an update naming only a non-identity property is rejected at
    # append/validation, before any materialization). The confidence-floor guard fold still only
    # touches the OTHER properties an event mentions; `name` itself is just always re-asserted.
    ev = {"kind": "entity", "entity_type": "company", "entity_key": name,
          "payload": {"properties": {"name": name, **props}}}
    if confidence is not None:
        ev["confidence"] = confidence
    return ev


def test_mcp_confidence_guard_keeps_trusted_value_then_confident_correction_wins(embedded_profile):
    """The brief's guard scenario: Sam.role=CTO @0.95 -> VP @0.3 (guard holds, stays CTO) ->
    CTO-emeritus @0.8 (confident correction wins)."""
    import canongraph.server as S
    S.ingest([_person("Sam", confidence=0.95, role="CTO")])
    out = S.describe_entity("Sam")
    assert out["properties"]["role"] == "CTO"

    S.ingest([_person("Sam", confidence=0.3, role="VP")])   # below floor (default 0.35): a guess
    out = S.describe_entity("Sam")
    assert out["properties"]["role"] == "CTO"               # GUARD: unsure update did not clobber
    assert out["property_confidence"]["role"] == 0.3        # the RAW last-write signal still shows
                                                              # the rejected guess's confidence...
    assert out["surfaced_confidence"]["role"] == 0.95        # ...but the GUARD's actual winning
                                                              # confidence is the trusted 0.95...
    assert out["low_confidence"]["role"] is False            # ...so low_confidence does NOT lie
                                                              # about the surfaced value (Fix 3).
    # The 0.3 assertion is in history (nothing lost), even though it isn't the surfaced value.
    assert any(h["properties"].get("role") == "VP" for h in out["history"])

    S.ingest([_person("Sam", confidence=0.8, role="CTO-emeritus")])   # confident correction
    out = S.describe_entity("Sam")
    assert out["properties"]["role"] == "CTO-emeritus"       # confident correction wins
    assert out["property_confidence"]["role"] == 0.8
    assert out["surfaced_confidence"]["role"] == 0.8
    assert out["low_confidence"]["role"] is False


def test_mcp_describe_entity_as_of_respects_confidence_guard(embedded_profile):
    """Fix 1: describe_entity(as_of=T), between a guarded rumor and a later confident correction,
    must show the still-trusted value (NOT the rumor) — exercising the confidence-aware as-of
    fold through the public MCP surface, and matching a real rebuild bounded to the same T."""
    from datetime import datetime, timedelta, timezone
    import canongraph.server as S
    S.ingest([_person("Sam", confidence=0.95, role="CTO")])
    S.ingest([_person("Sam", confidence=0.3, role="VP")])   # below floor: guarded rumor
    S.ingest([_person("Sam", confidence=0.8, role="CTO-emeritus")])   # later confident correction

    log = S._store()
    # Stamp strictly increasing, controlled transaction times: SQLite's `ts` column has only
    # whole-SECOND resolution ("YYYY-MM-DD HH:MM:SS"), so three back-to-back MCP ingests can
    # otherwise land in the SAME wall-clock second and make the as-of cutoff ambiguous between
    # the guarded rumor and the later correction. Mirrors test_temporal.py's `_append_at` pattern.
    base = datetime(2020, 1, 1, tzinfo=timezone.utc)
    entity_events = [e for e in log.read_events() if e["kind"] == "entity"]
    for i, ev in enumerate(entity_events):
        ts = (base + timedelta(days=i)).isoformat()
        log.query("UPDATE event_log SET ts = %s WHERE event_id = %s", (ts, ev["event_id"]))
    cutoff = (base + timedelta(days=1, hours=12)).isoformat()   # between the rumor and correction

    out = S.describe_entity("Sam", as_of=cutoff)
    assert out["found"] is True
    assert out["properties"]["role"] == "CTO"    # NOT the 0.3 rumor

    # Equals a REAL rebuild bounded to the same cutoff (drop events after it, replay, compare).
    events = log.read_events()
    to_drop = [e["event_id"] for e in events if log._parse_ts(e["ts"]) > log._parse_ts(cutoff)]
    assert to_drop   # sanity: the later correction really is past the cutoff
    ph = ",".join("%s" for _ in to_drop)
    log.query(f"DELETE FROM event_log WHERE event_id IN ({ph})", tuple(to_drop))
    log.replay()
    rebuilt = next(e for e in log.current_entities() if e["entity_type"] == "company")
    assert rebuilt["properties"]["role"] == out["properties"]["role"] == "CTO"


def test_mcp_confidence_guard_guess_over_empty_or_guess_property_applies(embedded_profile):
    """A guess DOES apply when there's no current value, or the current value is ALSO a guess —
    the guard only blocks a below-floor write against an ABOVE-floor (trusted) current value."""
    import canongraph.server as S
    S.ingest([_person("Robin", confidence=0.2, rumor="maybe VP")])
    out = S.describe_entity("Robin")
    assert out["properties"]["rumor"] == "maybe VP"          # guess filled an empty property

    S.ingest([_person("Robin", confidence=0.1, rumor="maybe Director")])
    out = S.describe_entity("Robin")
    assert out["properties"]["rumor"] == "maybe Director"    # guess replaced another guess


def test_mcp_no_confidence_events_unchanged_last_write_wins(embedded_profile):
    """Events with NO explicit `confidence` are trusted/high (the existing 'None is never-low'
    convention) — a plain sequence of such writes materializes EXACTLY as before this feature:
    last-write-wins among trusted values, no guarding."""
    import canongraph.server as S
    S.ingest([_person("Jamie", role="Analyst")])
    S.ingest([_person("Jamie", role="Associate")])
    S.ingest([_person("Jamie", role="VP")])
    out = S.describe_entity("Jamie")
    assert out["properties"]["role"] == "VP"                 # plain last-write-wins, unaffected
    assert out["property_confidence"]["role"] is None
    assert out["low_confidence"]["role"] is False


def test_mcp_per_property_update_does_not_drop_other_properties(embedded_profile):
    """An update mentioning only `role` (plus the identity `name`) must not drop a previously-set
    `hq` (or any other previously-set property) — the fold is PER-PROPERTY, never a wholesale
    replace."""
    import canongraph.server as S
    S.ingest([_person("Taylor", confidence=0.9, hq="Denver", role="CTO")])
    S.ingest([_person("Taylor", confidence=0.2, role="VP")])   # below-floor, role-only update
    out = S.describe_entity("Taylor")
    assert out["properties"]["name"] == "Taylor"              # untouched
    assert out["properties"]["hq"] == "Denver"                # untouched
    assert out["properties"]["role"] == "CTO"                 # guarded (unsure update)


def test_mcp_search_min_confidence_excludes_low_confidence_passage(embedded_profile):
    """search(min_confidence=...) is opt-in (default None = unchanged) and excludes a passage
    whose document was never asserted at/above it."""
    import canongraph.server as S
    S.ingest([{"kind": "document", "confidence": 0.9,
               "payload": {"doc_id": "trusted", "text": "Acme grew revenue via cloud expansion."}},
              {"kind": "document", "confidence": 0.3,
               "payload": {"doc_id": "rumor", "text": "Acme revenue growth cloud expansion rumor."}}])

    plain = S.search("revenue growth cloud expansion", top_k=5)
    plain_texts = " ".join(p["text"] for p in plain["passages"])
    assert "rumor" in plain_texts.lower()   # sanity: the plain (unfiltered) search DOES include it

    floored = S.search("revenue growth cloud expansion", top_k=5, min_confidence=0.5)
    assert floored["min_confidence"] == 0.5
    # None of the surfaced passages come from the low-confidence ("rumor") document's text.
    assert all("rumor" not in (p["text"] or "").lower() for p in floored["passages"])
