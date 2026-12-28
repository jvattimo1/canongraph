"""Task 5 — ADVISORY out-of-enum warnings on the write path, and `enums` on `get_topology`.

`ingest` succeeds unchanged (append-only log; a guessed value must never block a fact) but its
response carries `enum_warnings` when a value on an enum-declared property did not match the
declared set. Out-of-enum is never a rejection and never a silent wrong write: the value is
stored exactly as the source asserted it, and the response says so. This is the VALUE-side
sibling of `property_warnings` (which is about undeclared KEYS) — different failure, different
remedy, so a separate channel.

`get_topology` must surface `enums`, per the Task 3a-ii rule: whatever the schema surface
withholds, the schema-authoring AI reinvents — here it would invent its own value spellings
alongside the controlled set instead of mapping to it.

Runs on the EMBEDDED backend (profile wiring, zero external services), mirroring
test_property_vocabulary_warnings.py.
"""
import pytest


_ENUM_TOPOLOGY = """\
vertical: enum-test
entities:
  - key: company
    label: Company
    properties: [name, stage, notes]
    resolution_keys: [name]
    synonyms:
      stage: [round]
    enums:
      stage: [seed, series_a, series_b, growth]
  - key: person
    label: Person
    properties: [name]
    resolution_keys: [name]
relationships:
  - key: works_at
    from: person
    to: company
    rel_type: WORKS_AT
    properties: [employment_type]
    enums:
      employment_type: [full_time, contract]
"""


@pytest.fixture()
def enum_server(tmp_path, monkeypatch):
    """An isolated embedded profile whose topology declares entity AND relationship enums."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES"):
        monkeypatch.delenv(v, raising=False)
    topo = tmp_path / "enum.yaml"
    topo.write_text(_ENUM_TOPOLOGY)
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("enums", topology_src=str(topo))
    P.set_active_profile("enums")
    S._reset_backend()
    yield S
    S._reset_backend()


def _company(S, **properties):
    return S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": None,
                      "payload": {"properties": properties}}])


# ── the advisory ─────────────────────────────────────────────────────────────────────────


def test_out_of_enum_value_warns_but_ingest_succeeds(enum_server):
    S = enum_server
    out = _company(S, name="Acme", stage="pre-seed")
    assert out["appended"] == 1                          # the write NEVER blocks
    (w,) = out["enum_warnings"]
    assert w["kind"] == "entity" and w["entity_type"] == "company"
    assert w["property"] == "stage" and w["value"] == "pre-seed"
    assert w["allowed"] == ["seed", "series_a", "series_b", "growth"]
    assert "not one of the declared values" in w["warning"]


def test_the_out_of_enum_value_is_stored_verbatim(enum_server):
    """The whole point of advisory-over-strict: the fact survives exactly as asserted, so
    nothing is lost and nothing is fabricated. The user (or a later `extend`) decides."""
    S = enum_server
    _company(S, name="Acme", stage="pre-seed")
    (ev,) = [e for e in S._store().read_events() if e["kind"] == "entity"]
    assert ev["payload"]["properties"]["stage"] == "pre-seed"


def test_a_value_that_snapped_never_warns(enum_server):
    """Warning about a value the engine already fixed is noise. Byte-identical response."""
    S = enum_server
    out = _company(S, name="Acme", stage="Series A")
    assert "enum_warnings" not in out
    (ev,) = [e for e in S._store().read_events() if e["kind"] == "entity"]
    assert ev["payload"]["properties"]["stage"] == "series_a"


def test_a_clean_batch_has_no_enum_warnings_key(enum_server):
    assert "enum_warnings" not in _company(enum_server, name="Acme", stage="seed")


def test_a_value_arriving_under_a_synonym_key_snaps_and_stays_quiet(enum_server):
    """The advisory must agree with what the append path did: `round` folds to `stage` first,
    so the enum fires and there is nothing to report."""
    S = enum_server
    out = _company(S, name="Acme", round="Series B")
    assert "enum_warnings" not in out
    (ev,) = [e for e in S._store().read_events() if e["kind"] == "entity"]
    assert ev["payload"]["properties"]["stage"] == "series_b"


def test_a_bad_value_arriving_under_a_synonym_key_is_warned_on_the_canonical(enum_server):
    """Same fold, opposite outcome — the warning names the CANONICAL property, because that is
    where the value actually landed in the log."""
    S = enum_server
    out = _company(S, name="Acme", round="pre-seed")
    (w,) = out["enum_warnings"]
    assert w["property"] == "stage" and w["value"] == "pre-seed"


def test_the_warning_reports_the_value_as_stored(enum_server):
    """The append path trims a declared string before keeping it, so the advisory must echo the
    trimmed form — a warning describing a payload that isn't in the log is worse than none."""
    S = enum_server
    out = _company(S, name="Acme", stage="  pre-seed  ")
    (w,) = out["enum_warnings"]
    assert w["value"] == "pre-seed"
    (ev,) = [e for e in S._store().read_events() if e["kind"] == "entity"]
    assert ev["payload"]["properties"]["stage"] == "pre-seed"


def test_did_you_mean_hints_at_a_clear_typo(enum_server):
    """Fuzzy scoring is allowed HERE and nowhere else, because a hint rewrites no data — but
    only when the answer is UNAMBIGUOUS. A clear typo gets the obvious member."""
    S = enum_server
    out = _company(S, name="Acme", stage="seriess_a")
    (w,) = out["enum_warnings"]
    assert w["did_you_mean"] == "series_a"


def test_did_you_mean_stays_silent_when_ambiguous_or_merely_similar(enum_server):
    """REGRESSION. This test previously asserted `did_you_mean in ("series_a", "series_b")` for
    "series c" — encoding the defect as expected behavior. Two problems it hid:

      * "series c" ties series_a and series_b exactly; `max` broke the tie by DECLARATION ORDER
        and the caller could not see that a coin was flipped;
      * "pre-seed" scored 0.707 against "seed" — a DIFFERENT funding round — because the 0.6
        floor was tuned for entity display names, not short enum tokens.

    Why a cosmetic hint is worth a regression test: skills/capture tells the agent to re-ingest
    with a declared value when it sees one. So a confident-looking wrong hint is the path by
    which the fuzzy matching the SNAP forbids becomes a real append-only-log write one turn
    later. Silence is strictly better than a wrong suggestion — the caller still gets `allowed`.
    """
    S = enum_server
    for value in ("series c", "pre-seed", "growth equity"):
        (w,) = _company(S, name=f"Co-{value}", stage=value)["enum_warnings"]
        assert "did_you_mean" not in w, f"{value!r} produced a guess: {w.get('did_you_mean')!r}"
        assert w["allowed"]                       # the caller can still choose for themselves


def test_warning_deduped_per_batch(enum_server):
    S = enum_server
    out = S.ingest([
        {"kind": "entity", "entity_type": "company", "entity_key": None,
         "payload": {"properties": {"name": "Acme", "stage": "pre-seed"}}},
        {"kind": "entity", "entity_type": "company", "entity_key": None,
         "payload": {"properties": {"name": "Globex", "stage": "pre-seed"}}}])
    assert len(out["enum_warnings"]) == 1


def test_two_distinct_bad_values_each_warn(enum_server):
    S = enum_server
    out = S.ingest([
        {"kind": "entity", "entity_type": "company", "entity_key": None,
         "payload": {"properties": {"name": "Acme", "stage": "pre-seed"}}},
        {"kind": "entity", "entity_type": "company", "entity_key": None,
         "payload": {"properties": {"name": "Globex", "stage": "mezzanine"}}}])
    assert sorted(w["value"] for w in out["enum_warnings"]) == ["mezzanine", "pre-seed"]


def test_non_string_value_is_warned_not_mangled(enum_server):
    S = enum_server
    out = _company(S, name="Acme", stage=7)
    (w,) = out["enum_warnings"]
    assert w["value"] == 7
    (ev,) = [e for e in S._store().read_events() if e["kind"] == "entity"]
    assert ev["payload"]["properties"]["stage"] == 7
    assert "did_you_mean" not in w                # nothing to fuzzy-match a number against


def test_a_property_with_no_enum_never_warns(enum_server):
    assert "enum_warnings" not in _company(enum_server, name="Acme", notes="anything at all")


# ── relationships ────────────────────────────────────────────────────────────────────────


def _edge(S, employment_type):
    return S.ingest([
        {"kind": "entity", "entity_type": "person", "entity_key": None,
         "payload": {"properties": {"name": "Ada"}}},
        {"kind": "entity", "entity_type": "company", "entity_key": None,
         "payload": {"properties": {"name": "Acme"}}},
        {"kind": "relationship", "payload": {
            "rel_key": "works_at", "from_type": "person", "from_key": "Ada",
            "to_type": "company", "to_key": "Acme",
            "properties": {"employment_type": employment_type}}}])


def test_edge_property_out_of_enum_warns_with_rel_key(enum_server):
    out = _edge(enum_server, "seasonal")
    (w,) = out["enum_warnings"]
    assert w["kind"] == "relationship" and w["rel_key"] == "works_at"
    assert w["property"] == "employment_type" and w["value"] == "seasonal"


def test_edge_property_that_snaps_stays_quiet(enum_server):
    S = enum_server
    out = _edge(S, "Full Time")
    assert "enum_warnings" not in out
    (ev,) = [e for e in S._store().read_events() if e["kind"] == "relationship"]
    assert ev["payload"]["properties"]["employment_type"] == "full_time"


# ── the other advisories are unaffected ──────────────────────────────────────────────────


def test_enum_and_property_warnings_are_independent_channels(enum_server):
    """An unknown KEY and a bad VALUE are different failures with different remedies, so they
    must not be conflated — and adding this channel must not perturb the existing one."""
    S = enum_server
    out = _company(S, name="Acme", stage="pre-seed", stagee="typo")
    assert [w["property"] for w in out["enum_warnings"]] == ["stage"]
    assert [w["property"] for w in out["property_warnings"]] == ["stagee"]


# ── get_topology surfaces the vocabulary (Task 3a-ii rule) ───────────────────────────────


def test_get_topology_surfaces_entity_and_rel_enums(enum_server):
    t = enum_server.get_topology()
    company = next(e for e in t["entities"] if e["key"] == "company")
    assert company["enums"] == {"stage": ["seed", "series_a", "series_b", "growth"]}
    works_at = next(r for r in t["relationships"] if r["key"] == "works_at")
    assert works_at["enums"] == {"employment_type": ["full_time", "contract"]}


def test_get_topology_omits_enums_when_undeclared(enum_server):
    """Optional annotations are emitted only when set, so a minimal topology stays close to its
    old byte size."""
    t = enum_server.get_topology()
    person = next(e for e in t["entities"] if e["key"] == "person")
    assert "enums" not in person


# ── replay / rebuild equivalence ─────────────────────────────────────────────────────────


def _graph_stages(S):
    rows = S._graph().run_named_query(
        {"match": [{"node": "c", "type": "company"}], "return": {"name": "c.name", "stage": "c.stage"}})
    return sorted((r["name"], r["stage"]) for r in rows)


def test_full_rebuild_reproduces_the_normalized_graph_exactly(enum_server):
    """Normalization is APPEND-time, so the log already holds canonical values and a full
    rebuild is a pure fold of stored payloads — never a re-derivation. This is the property
    that lets `enums` stay out of `schema_fingerprint`: replay cannot drift from the
    incremental materialization that produced the graph the first time."""
    S = enum_server
    S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": None,
               "payload": {"properties": {"name": "Acme", "stage": "Series A"}}},
              {"kind": "entity", "entity_type": "company", "entity_key": None,
               "payload": {"properties": {"name": "Globex", "round": " GROWTH "}}},
              {"kind": "entity", "entity_type": "company", "entity_key": None,
               "payload": {"properties": {"name": "Initech", "stage": "pre-seed"}}}])
    before = _graph_stages(S)
    assert before == [("Acme", "series_a"), ("Globex", "growth"), ("Initech", "pre-seed")]
    with S._store().write_lock():
        S._projector().rebuild_from_log()
    assert _graph_stages(S) == before


def test_editing_the_enum_afterwards_changes_no_stored_event(enum_server, tmp_path):
    """The append-time decision is FINAL for events already in the log. Growing the vocabulary
    later must not retroactively rewrite (or un-rewrite) history — the log is the record of what
    was decided, and a rebuild replays it verbatim.

    REGRESSION: this test previously only ingested and rebuilt under an UNCHANGED topology, so
    it never exercised the edit it is named for. The claim it guards is asserted in three places
    (canonicalize_payload, the schema_fingerprint exclusion rationale, and the CHANGELOG) and was
    untested — it would have passed with the whole feature removed.
    """
    S = enum_server
    _company(S, name="Acme", stage="pre-seed")
    stored = [e["payload"]["properties"] for e in S._store().read_events()
              if e["kind"] == "entity"]
    assert stored == [{"name": "Acme", "stage": "pre-seed"}]

    # ACTUALLY edit the enum: grow the vocabulary so "pre-seed" would NOW snap to pre_seed.
    topo = tmp_path / "grown.yaml"
    topo.write_text(_ENUM_TOPOLOGY.replace(
        "stage: [seed, series_a, series_b, growth]",
        "stage: [seed, pre_seed, series_a, series_b, growth]"))
    from canongraph import profile as P
    import yaml as _yaml
    grown = _yaml.safe_load(topo.read_text())
    with open(P.resolve_profile("enums").topology_path, "w") as fh:
        _yaml.safe_dump(grown, fh, sort_keys=False)
    S._reset_backend()

    # History is untouched, before AND after a full replay.
    assert [e["payload"]["properties"] for e in S._store().read_events()
            if e["kind"] == "entity"] == stored
    with S._store().write_lock():
        S._projector().rebuild_from_log()
    assert [e["payload"]["properties"] for e in S._store().read_events()
            if e["kind"] == "entity"] == stored

    # ...while the NEXT write does snap — proving the edit took effect and the invariant is
    # about history specifically, not about the feature being inert.
    _company(S, name="Globex", stage="Pre Seed")
    assert [e["payload"]["properties"] for e in S._store().read_events()
            if e["kind"] == "entity"][-1]["stage"] == "pre_seed"
