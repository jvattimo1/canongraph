"""Gate-3 integrity gaps in the log store (legacy `links` shapes, purge confidence floor).

These go through the `log_store` fixture (tests/conftest.py), the embedded SqliteLogStore.

G3-I7 -- `documents_with_links()` must tolerate a legacy non-array `links` value (it once errored on
  the removed Postgres backend).

  `document.links` is `JSONB NOT NULL DEFAULT '[]'::jsonb`, but NOT NULL does not exclude the jsonb
  SCALAR `'null'::jsonb`. `kinds._apply_document` documents that this codebase used to write SQL
  null on replay and `[]` incrementally for `links: None`; any Postgres database materialized
  before that fix and not rebuilt since still holds such rows. Measured against PostgreSQL 16.14:

      jsonb_array_length('null'::jsonb)     -> ERROR: cannot get array length of a scalar
      jsonb_array_length('{"a":1}'::jsonb)  -> ERROR: cannot get array length of a non-array
      jsonb_array_length('"s"'::jsonb)      -> ERROR: cannot get array length of a scalar

  SQLite's json_array_length returns 0 for every one of those, so the row is simply skipped. The
  blast radius of the Postgres error is not the one bad document: `documents_with_links()` is a
  whole-table scan, so ONE legacy row takes down `describe_entity` (via `documents_referencing`)
  and the deferred-endpoint document sweep for the ENTIRE memory.

G3-I8 -- `_purge_apply` rebuilds under a DIFFERENT confidence floor than every other rebuild.
  Guarded here as a STRICT xfail because the one-line fix lives in `canongraph/server.py`, which
  this change does not own. See `test_purge_rebuild_uses_the_profile_resolved_floor`.
"""
import pytest


# The legacy jsonb shapes that a bare jsonb_array_length() raises on. `null` is the one this
# codebase actually wrote; the others are included because the fix must fold ALL non-arrays to
# length 0 exactly as SQLite's json_array_length does, not just the one observed shape.
_NON_ARRAY_LINKS = ["null", '{"a": 1}', '"scalar-string"', "5"]


def _force_legacy_links(store, doc_id: str, raw_json: str) -> None:
    """Overwrite one materialized document row's `links` with a raw JSON literal, reproducing the
    legacy on-disk shape that no current write path can produce. Backend-specific because the
    column is JSONB on Postgres (a text parameter has no assignment cast to jsonb) and TEXT on
    SQLite."""
    store.query("UPDATE document SET links = %s WHERE doc_id = %s", (raw_json, doc_id))
    # Prove the write actually landed in the shape we intend to test, so a silently-ignored
    # UPDATE cannot make these tests pass vacuously.
    got = store.query("SELECT links FROM document WHERE doc_id = %s", (doc_id,))[0]["links"]
    # links is TEXT on SQLite, so it reads back as the raw JSON literal.
    assert got == raw_json, f"legacy links did not land: {got!r}"


def _seed(store):
    """d1 links Acme; d2 is the row we corrupt into the legacy shape."""
    store.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "payload": {"properties": {"name": "Acme"}}},
        {"kind": "document", "payload": {
            "doc_id": "d1", "source": "memo.pdf", "text": "Acme memo.",
            "links": [{"entity_type": "company", "entity_key": "Acme"}]}},
        {"kind": "document", "payload": {
            "doc_id": "d2", "source": "legacy.txt", "text": "written before the links fix.",
            "links": []}},
    ])
    store.replay()


@pytest.mark.integration
@pytest.mark.parametrize("raw_json", _NON_ARRAY_LINKS)
def test_documents_with_links_skips_non_array_links_instead_of_raising(log_store, raw_json):
    """G3-I7: a document row whose `links` holds non-array JSON is SKIPPED on both backends.

    DELIBERATE BREAK (STANDING RULE 2): revert canongraph/store.py's WHERE clause to the original
        WHERE jsonb_array_length(links) > 0
    Confirmed on live PostgreSQL 16.14: all 4 postgres params fail with
    psycopg.errors.InvalidParameterValue "cannot get array length of a scalar" / "...of a
    non-array". Restored -> 8/8 pass. (The sqlite params pass either way -- that asymmetry IS the
    finding: SQLite-only CI cannot see this bug, which is why the guard must be parametrized.)
    """
    _seed(log_store)
    _force_legacy_links(log_store, "d2", raw_json)

    rows = log_store.documents_with_links()

    # The good row survives, fully formed -- the fix must not narrow the result set.
    assert [r["doc_id"] for r in rows] == ["d1"]
    assert rows[0]["source"] == "memo.pdf"
    assert rows[0]["links"] == [{"entity_type": "company", "entity_key": "Acme"}]
    assert "text" not in rows[0]      # SF-3: the text column is still never selected


@pytest.mark.integration
@pytest.mark.parametrize("raw_json", _NON_ARRAY_LINKS)
def test_documents_referencing_survives_a_legacy_links_row(log_store, raw_json):
    """G3-I7 blast radius: the real caller (`documents_referencing`, which backs describe_entity
    and the deferred-endpoint sweep) keeps working for EVERY entity when one unrelated document
    carries legacy links -- it must not be collateral damage of one bad row.

    DELIBERATE BREAK (STANDING RULE 2): same mutation as above (restore the bare
    `WHERE jsonb_array_length(links) > 0`). Confirmed on live PostgreSQL 16.14: all 4 postgres
    params fail with psycopg.errors.InvalidParameterValue. Restored -> 8/8 pass.
    """
    _seed(log_store)
    _force_legacy_links(log_store, "d2", raw_json)

    acme = log_store.find_endpoint_id("company", "Acme")
    assert acme is not None

    assert log_store.documents_referencing([acme]) == ["d1"]
    # ...and an entity nothing links to still answers empty rather than exploding.
    assert log_store.documents_referencing(["company:does-not-exist"]) == []


@pytest.mark.integration
def test_empty_array_links_are_still_excluded(log_store):
    """STANDING RULE 4 (do not widen the fix): `links = []` must remain EXCLUDED. The CASE
    expression folds non-arrays to length 0; a fix that instead dropped the length test would
    start returning every linkless document and silently inflate the describe_entity doc list.

    DELIBERATE BREAK (STANDING RULE 2): change the WHERE clause to
        WHERE jsonb_typeof(links) = 'array'
    (i.e. keep the type guard, drop the `> 0` length test). Confirmed on live PostgreSQL 16.14:
    fails with `assert ['d1', 'd2'] == ['d1']` -- d2, whose links are `[]`, leaks in. Restored ->
    passes. (sqlite param unaffected by that mutation; postgres param is the guard.)
    """
    _seed(log_store)      # d2 is left with its real, event-written `links: []`
    assert [r["doc_id"] for r in log_store.documents_with_links()] == ["d1"]


# ── G3-I8 · _purge_apply rebuilds under the wrong confidence floor ─────────────────────────────
# NOT Postgres-specific (it reproduces on the embedded backend), but it is the second gate-3
# integrity gap this change was asked to close, so it is guarded alongside I7.


@pytest.fixture()
def embedded_profile(monkeypatch, tmp_path):
    """A real named profile on disk, so `capture.demote_floor` actually resolves (mirrors
    tests/test_capture_config_consumers.py)."""
    import canongraph.server as S
    from canongraph import profile as P
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    P.create_profile("work", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("work")
    S._reset_backend()
    yield "work"
    l, g = S._backend()
    l.close(); g.close()
    S._reset_backend()


def test_the_confidence_floor_actually_changes_the_graph(log_store):
    """The premise I8 rests on: the SAME log materializes a DIFFERENT graph under two floors, so
    "which floor a rebuild used" is not a cosmetic detail. A 0.5-confidence re-assertion wins the
    property under floor 0.35 and is correctly ignored under floor 0.6.

    DELIBERATE BREAK (STANDING RULE 2): in `log_base.fold_entity_properties`, drop the floor test
    (accept every assertion regardless of confidence). Confirmed: both backends fail with
    `assert 'RUMOR-Austin' == 'Boston'` on the floor=0.6 branch. Restored -> passes.
    """
    log_store.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "payload": {"properties": {"name": "Acme", "hq": "Boston"}}, "confidence": 0.9},
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "payload": {"properties": {"name": "Acme", "hq": "RUMOR-Austin"}}, "confidence": 0.5},
    ])
    log_store.replay(floor=0.35)
    assert log_store.current_entities()[0]["properties"]["hq"] == "RUMOR-Austin"
    log_store.replay(floor=0.6)
    assert log_store.current_entities()[0]["properties"]["hq"] == "Boston"


# The strict xfail that used to sit here is GONE, exactly as it instructed: `_purge_apply` now
# passes `floor=_demote_floor()`. It did its job — the suite went red the moment the fix landed,
# which is the whole point of a strict xfail over a skip. Worth copying: an agent that cannot own
# the file holding the fix can still leave behind a guard that fails loudly when someone else
# fixes it, instead of a TODO nobody reads.
def test_purge_rebuild_uses_the_profile_resolved_floor(embedded_profile, monkeypatch):
    """G3-I8: `_purge_apply`'s full rebuild must use the SAME profile-resolved confidence floor
    every other rebuild uses (`_demote_floor()`; server.py:3417, 3465, 3479, 3551, 3586, 3898,
    4926 all pass it). It is the only rebuild in the codebase that does not, so a
    provenance-firewall purge re-folds the whole memory under 0.35 while the active profile says
    0.6 -- and per `test_the_confidence_floor_actually_changes_the_graph` above that is a
    DIFFERENT graph from the same log, breaking replay determinism with no event explaining it.

    MEASURED (live, embedded backend): floors seen by rebuild_from_log == [None] -> 0.35, against
    a profile whose _demote_floor() is 0.6.

    DELIBERATE BREAK (STANDING RULE 2): the mutation IS the fix -- change server.py:5119 to
    `_projector().rebuild_from_log(floor=_demote_floor())`. Applied transiently and confirmed:
    the assertion below flips to [0.6] and the test XPASSes (which, being strict, reports as a
    failure -- delete the marker). Reverted; server.py is unmodified by this change.
    """
    import canongraph.server as S
    from canongraph.project import Projector

    S.configure_capture(demote_floor=0.6)
    assert S._demote_floor() == 0.6                      # profile floor != the 0.35 env default

    S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "PurgeCo",
               "payload": {"properties": {"name": "PurgeCo"}},
               "actor": "agent://rumor", "confidence": 0.9}])

    seen = []
    real = Projector.rebuild_from_log
    monkeypatch.setattr(Projector, "rebuild_from_log",
                        lambda self, floor=None: (seen.append(floor), real(self, floor=floor))[1])

    out = S.purge(actor="agent://rumor", confirm=True)
    assert out["purged_events"] >= 1                     # the purge really ran (not a no-op)
    assert seen == [0.6], f"purge rebuilt under floor {seen}, not the profile's 0.6"
