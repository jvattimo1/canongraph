"""Graph 2.0 A4 — observations: the event, the store, the reads.

Every name is invented. Each guard records the mutation that was applied, seen to fail and
reverted (DELIBERATE-BREAK)."""
import json
from types import SimpleNamespace

import pytest

from canongraph.backends.sqlite_log_store import SqliteLogStore
from canongraph.observations import service as OS
from canongraph.observations import store as OT
from tests.autonomy_fixtures import mem  # noqa: F401  (fixture)


@pytest.fixture()
def log(tmp_path):
    s = SqliteLogStore(str(tmp_path / "log.sqlite"), resolution={"organization": ["name"]},
                       entity_types=["organization"])
    s.init_schema()
    yield s
    s.close()


def _order(log, versions=None, families=None):
    """Inject document order: versions {(doc, version): n}, families {doc: (family, rank)}."""
    versions, families = versions or {}, families or {}
    log._obs_resolver = SimpleNamespace(
        family=lambda d: families.get(d), version=lambda d, v: versions.get((d, v)))


def _live(log, sid, **kw):
    return sorted(o["value"] for o in OS.observations(log, sid, **kw)["observations"])


def _org(log, name):
    log.append_event("entity", {"properties": {"name": name}}, entity_type="organization",
                     entity_key=name)
    log.apply_incremental()
    return log.query("SELECT entity_id FROM entity WHERE json_extract(properties, '$.name')=?",
                     (name,))[0]["entity_id"]


def _src(doc="d1", quote="ARR was $4.2m", **kw):
    return {"doc_id": doc, "quote": quote, "char_start": 10, "char_end": 23, **kw}


def _rec(log, sid, value, *, period="FY25", measure="ARR", basis="actual", **kw):
    kw.setdefault("source", _src())
    return OS.record_observation(log, sid, measure, period, basis, value, **kw)


def _table(log):
    return OT.dump(log._conn)


# ── validation ───────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("bad", [
    dict(basis="estimate"), dict(value="4.2"), dict(value=float("nan")), dict(value=True),
    dict(period=""), dict(source=None), dict(source={"doc_id": "d1"}),
    dict(source={"quote": "x"}), dict(source=_src(char_end=5)),
    dict(source={"doc_id": "d1", "quote": "x", "char_start": 3}), dict(trust=2),
    dict(supersedes="d0")])
def test_bad_payloads_are_refused_at_append(log, bad):
    args = dict(subject_id="s", measure="ARR", period="FY25", basis="actual", value=1,
                source=_src())
    args.update(bad)
    with pytest.raises(ValueError):
        OS.record_observation(log, args.pop("subject_id"), args.pop("measure"),
                              args.pop("period"), args.pop("basis"), args.pop("value"), **args)
    assert log.query("SELECT 1 FROM event_log WHERE kind='observation'") == []


# ── reads ────────────────────────────────────────────────────────────────────────────────────

def test_reads_return_cited_values_by_slot_and_series(log):
    acme = _org(log, "Acme Freight")
    _rec(log, acme, 4.2, period="FY25", unit="USD", scale="million")
    _rec(log, acme, 5.0, period="FY26", basis="forecast",
         source=_src("d2", "FY26 plan: 5.0m", char_start=0, char_end=15))
    _rec(log, acme, 31.0, measure="EBITDA", period="FY25")
    out = OS.observations(log, "Acme Freight")           # by name
    assert out["subject_id"] == acme and out["count"] == 3
    arr25 = OS.observations(log, acme, measure="ARR", period="FY25")["observations"][0]
    assert arr25["value"] == 4.2 and arr25["unit"] == "USD"
    assert arr25["citation"] == {"doc_id": "d1", "quote": "ARR was $4.2m",
                                 "char_start": 10, "char_end": 23}
    at = OS.observation_at(log, acme, "ARR", "FY26")
    assert at["found"] and at["slots"][0]["basis"] == "forecast" and at["slots"][0]["value"] == 5.0
    assert not OS.observation_at(log, acme, "ARR", "FY99")["found"]
    # different periods are a time series, never a conflict
    series = OS.observations(log, acme, measure="ARR")["observations"]
    assert [o["period"] for o in series] == ["FY25", "FY26"]
    assert OS.observations(log, "Nobody Ltd")["code"] == "not_found"


def test_disagreeing_live_sources_are_a_conflict_not_a_pick(log):
    sid = _org(log, "Birch Logistics")
    _rec(log, sid, 10.0, source=_src("d1"))
    _rec(log, sid, 12.0, source=_src("d2"))
    slot = OS.observation_at(log, sid, "ARR", "FY25")["slots"][0]
    assert slot["conflict"] and "value" not in slot and len(slot["observations"]) == 2
    _rec(log, _org(log, "Cedar Works"), 7.0, source=_src("d1"))
    _rec(log, _org(log, "Cedar Works"), 7.0, source=_src("d2"))     # agree: one value, no conflict
    assert not OS.observation_at(log, "Cedar Works", "ARR", "FY25")["slots"][0]["conflict"]


# ── history ──────────────────────────────────────────────────────────────────────────────────

def test_newer_version_and_listed_families_supersede_and_history_is_kept(log):
    sid = _org(log, "Dune Systems")
    _order(log, versions={("d1", "v1"): 1, ("d1", "v2"): 2})
    _rec(log, sid, 1.0, source=_src("d1", document_version_id="v1"))
    _rec(log, sid, 2.0, source=_src("d1", document_version_id="v2"))          # newer version, same doc
    _rec(log, sid, 3.0, source=_src("d9"), supersedes=["d1"])                  # newer family member
    live = OS.observations(log, sid)["observations"]
    assert [o["value"] for o in live] == [3.0]
    hist = OS.observations(log, sid, include_history=True)["observations"]
    assert sorted(o["value"] for o in hist) == [1.0, 2.0, 3.0]
    by_val = {o["value"]: o for o in hist}
    assert by_val[1.0]["superseded_by"] == by_val[2.0]["obs_id"]
    assert by_val[2.0]["superseded_by"] == by_val[3.0]["obs_id"]
    assert "superseded_by" not in by_val[3.0]


def test_the_same_observation_twice_is_one_row(log):
    sid = _org(log, "Elm Retail")
    _rec(log, sid, 9.0)
    _rec(log, sid, 9.0)
    assert OS.observations(log, sid, include_history=True)["count"] == 1


# ── order of documents, not order of extraction ──────────────────────────────────────────────

@pytest.mark.parametrize("first,second", [("v1", "v2"), ("v2", "v1")])
def test_newer_version_is_current_whichever_was_extracted_first(log, first, second):
    # DELIBERATE-BREAK: supersede by log order (newest event wins) -> the v2-then-v1 case fails
    sid = _org(log, "Opal Mills")
    _order(log, versions={("d1", "v1"): 1, ("d1", "v2"): 2})
    val = {"v1": 1.0, "v2": 2.0}
    _rec(log, sid, val[first], source=_src("d1", document_version_id=first))
    _rec(log, sid, val[second], source=_src("d1", document_version_id=second))
    assert _live(log, sid) == [2.0]
    assert _live(log, sid, include_history=True) == [1.0, 2.0]
    inc = _table(log)
    log.replay()
    assert _table(log) == inc


@pytest.mark.parametrize("order", [("a", "b"), ("b", "a")])
def test_newer_family_member_is_current_whichever_was_extracted_first(log, order):
    sid = _org(log, "Pine Dairy")
    _order(log, families={"da": ("fam1", 0), "db": ("fam1", 1)})
    docs = {"a": ("da", 1.0), "b": ("db", 2.0)}
    for k in order:
        _rec(log, sid, docs[k][1], source=_src(docs[k][0]))
    assert _live(log, sid) == [2.0]
    inc = _table(log)
    log.replay()
    assert _table(log) == inc


def test_unrelated_documents_stay_a_conflict_whatever_the_order(log):
    sid = _org(log, "Quartz Tools")
    _order(log, families={"da": ("fam1", 0), "db": ("fam1", 1)})
    _rec(log, sid, 1.0, source=_src("dx"))
    _rec(log, sid, 2.0, source=_src("dy"))
    assert OS.observation_at(log, sid, "ARR", "FY25")["slots"][0]["conflict"]


def test_a_merge_resolves_the_slots_of_twins_holding_two_versions(log):
    # DELIBERATE-BREAK: drop resolve_slot from rewire_subject -> two live rows, a false conflict
    a, b = _org(log, "Reed Foods"), _org(log, "Reed Foods Ltd")
    _order(log, versions={("d1", "v1"): 1, ("d1", "v2"): 2},
           families={"da": ("fam1", 0), "db": ("fam1", 1)})
    _rec(log, a, 1.0, source=_src("d1", document_version_id="v2"))      # newer, on the twin kept
    _rec(log, b, 2.0, source=_src("d1", document_version_id="v1"))      # older, on the other twin
    _rec(log, a, 5.0, measure="EBITDA", source=_src("da"))
    _rec(log, b, 6.0, measure="EBITDA", source=_src("db"))              # family: db newer
    _rec(log, b, 7.0, measure="EBITDA", period="FY24", source=_src("dz"))
    _rec(log, a, 8.0, measure="EBITDA", period="FY24", source=_src("dq"))   # unrelated: conflict
    log.append_event("merge", {"entity_type": "organization", "loser_key": "Reed Foods Ltd",
                               "winner_key": "Reed Foods", "actor": "t"})
    log.apply_incremental()
    assert _live(log, a, measure="ARR") == [1.0]
    assert _live(log, a, measure="EBITDA", period="FY25") == [6.0]
    assert OS.observation_at(log, a, "EBITDA", "FY24")["slots"][0]["conflict"]
    inc = _table(log)
    log.replay()
    assert _table(log) == inc                                   # replay == incremental


def test_merge_incremental_in_place_resolves_slots_too(log):
    a, b = _org(log, "Sage Partners"), _org(log, "Sage Partners LLC")
    _order(log, versions={("d1", "v1"): 1, ("d1", "v2"): 2})
    _rec(log, a, 1.0, source=_src("d1", document_version_id="v2"))
    _rec(log, b, 2.0, source=_src("d1", document_version_id="v1"))
    with log._transaction():
        log._conn.execute("UPDATE projection_state SET last_projected_event_id = "
                          "(SELECT MAX(event_id) FROM event_log) WHERE id = 1")
    log.append_event("merge", {"entity_type": "organization", "loser_key": "Sage Partners LLC",
                               "winner_key": "Sage Partners", "actor": "t"})
    assert log.merge_incremental() is not None
    assert _live(log, a) == [1.0]
    inc = _table(log)
    log.replay()
    assert _table(log) == inc


# ── re-extraction ────────────────────────────────────────────────────────────────────────────

def test_reextracting_the_same_version_replaces_the_earlier_reading(log):
    # DELIBERATE-BREAK: drop the same-reading rule in _dominates -> a self-conflict
    sid = _org(log, "Tide Marine")
    src = _src("d1", document_version_id="v1")
    _rec(log, sid, 1.0, source=src, extractor="gliner@1")
    _rec(log, sid, 2.0, source=src, extractor="table@1")            # other extractor path: a conflict
    assert OS.observation_at(log, sid, "ARR", "FY25")["slots"][0]["conflict"]
    _rec(log, sid, 3.0, source=src, extractor="gliner@1")           # gliner@1 re-run, new value
    assert _live(log, sid) == [2.0, 3.0]
    _rec(log, sid, 1.0, source=src, extractor="gliner@1")           # re-run reads the old value again
    assert _live(log, sid) == [1.0, 2.0]
    assert _live(log, sid, include_history=True) == [1.0, 2.0, 3.0]
    inc = _table(log)
    log.replay()
    assert _table(log) == inc


def test_a_changed_rereading_never_conflicts_with_itself(log):
    sid = _org(log, "Umber Shipping")
    src = _src("d1", document_version_id="v1")
    _rec(log, sid, 4.0, source=src, extractor="x")
    _rec(log, sid, 4.5, source=src, extractor="x")
    slot = OS.observation_at(log, sid, "ARR", "FY25")["slots"][0]
    assert not slot["conflict"] and slot["value"] == 4.5


def test_identical_rerecord_keeps_a_new_supersedes_list(log):
    sid = _org(log, "Vale Capital")
    _rec(log, sid, 1.0, source=_src("d0"))
    _rec(log, sid, 3.0, source=_src("d9"))
    assert OS.observation_at(log, sid, "ARR", "FY25")["slots"][0]["conflict"]
    _rec(log, sid, 3.0, source=_src("d9"), supersedes=["d0"])
    assert _live(log, sid) == [3.0]


def test_value_four_and_four_point_zero_are_one_observation(log):
    sid = _org(log, "Wren Labs")
    _rec(log, sid, 4)
    _rec(log, sid, 4.0)
    assert OS.observations(log, sid, include_history=True)["count"] == 1


def test_raw_labels_are_kept_and_validated(log):
    sid = _org(log, "Yarrow Co")
    _rec(log, sid, 2.0, measure="ARR", period="FY27Q1", measure_label="annual recurring revenue",
         period_label="Q1 FY27", basis_label="Actuals")
    r = log.query("SELECT measure_label, period_label, basis_label FROM observation")[0]
    assert (r["measure_label"], r["period_label"], r["basis_label"]) == (
        "annual recurring revenue", "Q1 FY27", "Actuals")
    with pytest.raises(ValueError):
        _rec(log, sid, 2.0, period_label=5)


def test_a_merged_away_subject_id_reads_the_winner(log):
    a, b = _org(log, "Zinc Works"), _org(log, "Zinc Works Ltd")
    _rec(log, a, 9.0)
    log.append_event("merge", {"entity_type": "organization", "loser_key": "Zinc Works Ltd",
                               "winner_key": "Zinc Works", "actor": "t"})
    log.apply_incremental()
    assert OS.observations(log, b)["subject_id"] == a


# ── replay == incremental ────────────────────────────────────────────────────────────────────

def test_replay_equals_incremental_including_merges_and_supersession(log):
    a, b = _org(log, "Fern Holdings"), _org(log, "Fern Holdings Ltd")
    _order(log, versions={("d1", "v1"): 1, ("d1", "v2"): 2})
    _rec(log, a, 1.0, source=_src("d1", document_version_id="v1"))
    _rec(log, a, 2.0, source=_src("d1", document_version_id="v2"))
    _rec(log, b, 5.0, measure="EBITDA", source=_src("d2"))
    _rec(log, a, 3.0, period="FY26", basis="budget", source=_src("d3"), supersedes=["d1"])
    before_merge = _table(log)
    log.replay()
    assert _table(log) == before_merge                       # rebuild == what incrementals built
    # a merge, then an observation recorded AGAINST the loser after it
    log.append_event("merge", {"entity_type": "organization", "loser_key": "Fern Holdings Ltd",
                               "winner_key": "Fern Holdings", "actor": "t"})
    log.apply_incremental()
    _rec(log, b, 6.0, measure="EBITDA", period="FY26", source=_src("d4"))
    incremental = _table(log)
    assert {r[1] for r in incremental} == {a}                # everything now describes the winner
    log.replay()
    assert _table(log) == incremental


def test_merge_incremental_rewires_in_place_like_a_rebuild(log):
    a, b = _org(log, "Gale Partners"), _org(log, "Gale Partners LLC")
    _rec(log, b, 5.0, source=_src("d2"))
    with log._transaction():     # the graph projection is caught up (merge_incremental's premise)
        log._conn.execute("UPDATE projection_state SET last_projected_event_id = "
                          "(SELECT MAX(event_id) FROM event_log) WHERE id = 1")
    log.append_event("merge", {"entity_type": "organization", "loser_key": "Gale Partners LLC",
                               "winner_key": "Gale Partners", "actor": "t"})
    info = log.merge_incremental()
    assert info is not None
    in_place = _table(log)
    log.replay()
    assert _table(log) == in_place and in_place[0][1] == a


# ── redaction ────────────────────────────────────────────────────────────────────────────────

def test_redacting_a_document_purges_its_observations_from_log_and_table(log):
    sid = _org(log, "Holly Foods")
    log.append_event("document", {"doc_id": "d1", "text": "Holly Foods ARR was $4.2m in FY25"})
    log.apply_incremental()
    _rec(log, sid, 1.0, source=_src("d0", "older figure"))
    _rec(log, sid, 4.2, source=_src("d1", "Holly Foods ARR was $4.2m"), supersedes=["d0"])
    assert [o["value"] for o in OS.observations(log, sid)["observations"]] == [4.2]
    log.redact_document("d1")
    log.replay()
    blob = json.dumps([dict(r) for r in log.query("SELECT payload FROM event_log")])
    assert "4.2m" not in blob
    assert log.query("SELECT 1 FROM event_log WHERE kind='observation' AND "
                     "json_extract(payload, '$.source.doc_id')='d1'") == []
    assert all(r[9] != "d1" for r in _table(log))
    # the row the redacted source had retired is live again — nothing replaced it
    assert [o["value"] for o in OS.observations(log, sid)["observations"]] == [1.0]
    log.replay()                                            # and a second rebuild agrees
    assert [o["value"] for o in OS.observations(log, sid)["observations"]] == [1.0]


# ── MCP ──────────────────────────────────────────────────────────────────────────────────────

def test_mcp_tools_return_cited_values(mem):
    S = mem
    s = S._store()
    sid = _org(s, "Ivy Analytics")
    _rec(s, sid, 8.5, unit="USD")
    out = S.observations("Ivy Analytics", measure="ARR")
    assert out["observations"][0]["value"] == 8.5
    assert out["observations"][0]["citation"]["quote"] == "ARR was $4.2m"
    assert "notice" in out
    at = S.observation_at("Ivy Analytics", "ARR", "FY25")
    assert at["slots"][0]["observations"][0]["citation"]["doc_id"] == "d1"


# ── fix round 2: slots resolve once, at the end of a batch, from a fresh families snapshot ───

def _doc(log, doc_id, source=None):
    # unrelated by name and content, so only a person's join can make them versions
    log.append_event("document", {"doc_id": doc_id, "source": source or doc_id,
                                  "text": f"{doc_id} note. " + " ".join(
                                      f"{doc_id}-{i}-{doc_id[::-1]}" for i in range(30))})


def _join(log, *docs):
    from canongraph.families import service as FS
    ev = FS.override_event("t", "join", list(docs))
    log.append_event(ev["kind"], ev["payload"])


def _fam_of(log):
    from canongraph.families import service as FS
    return FS.families(log)["of"]


def test_a_batch_of_readings_documents_and_a_join_is_replay_pure(log):
    """The reviewer's probe: a reading, a document, a join and a reading in ONE batch. The old
    resolver ran family detection mid-batch (before the join was visible) and cached the stale
    grouping under the final signature, so replay inherited it. DELIBERATE-BREAK: resolve a slot
    inside `apply` (not at the batch end) -> incremental [1.0, 2.0] and replay differs."""
    sid = _org(log, "Quill Freight")
    _doc(log, "da", "alpha ledger.txt")
    log.apply_incremental()
    _rec(log, sid, 1.0, source=_src("da"), materialize=False)
    _rec(log, sid, 2.0, source=_src("db"), materialize=False)   # db's document comes LATER in the batch
    _doc(log, "db", "zebra memo.txt")
    _join(log, "da", "db")
    log.apply_incremental()
    assert set(_fam_of(log)) == {"da", "db"}
    assert _live(log, sid) == [2.0]
    inc = _table(log)
    log.replay()                                          # the cache is present
    assert _table(log) == inc
    log._families_cache = None
    log.replay()                                          # the cache is cleared
    assert _table(log) == inc
    assert set(_fam_of(log)) == {"da", "db"}


def test_a_join_after_both_readings_exist_re_resolves_their_slots(log):
    """DELIBERATE-BREAK: skip the order-change pass at the batch end -> a false conflict."""
    sid = _org(log, "Quill Freight")
    _doc(log, "da", "alpha ledger.txt")
    _doc(log, "db", "zebra memo.txt")
    log.apply_incremental()
    _rec(log, sid, 1.0, source=_src("da"))
    _rec(log, sid, 2.0, source=_src("db"))
    assert _live(log, sid) == [1.0, 2.0]                  # unrelated so far: a conflict
    _join(log, "da", "db")
    log.apply_incremental()
    assert _live(log, sid) == [2.0]
    inc = _table(log)
    log.replay()
    assert _table(log) == inc


def test_a_split_after_both_readings_re_resolves_too(log):
    sid = _org(log, "Quill Freight")
    _doc(log, "da", "alpha ledger.txt")
    _doc(log, "db", "zebra memo.txt")
    _join(log, "da", "db")
    log.apply_incremental()
    _rec(log, sid, 1.0, source=_src("da"))
    _rec(log, sid, 2.0, source=_src("db"))
    assert _live(log, sid) == [2.0]
    from canongraph.families import service as FS
    ev = FS.override_event("t", "split", ["da", "db"])
    log.append_event(ev["kind"], ev["payload"])
    log.apply_incremental()
    assert _live(log, sid) == [1.0, 2.0]
    inc = _table(log)
    log.replay()
    assert _table(log) == inc


def test_family_detection_runs_once_per_batch_not_per_observation(log, monkeypatch):
    """DELIBERATE-BREAK: resolve inside `apply` per event -> N detections for N readings."""
    from canongraph.families import fold as FF
    sid = _org(log, "Quill Freight")
    for d in ("da", "db"):
        _doc(log, d, f"{d} unrelated {d[::-1]}.txt")
    log.apply_incremental()
    real, calls = FF.compute, []
    monkeypatch.setattr(FF, "compute", lambda s: (calls.append(1), real(s))[1])
    for i, d in enumerate(("da", "db", "da", "db")):
        _rec(log, sid, 1.0 + i, period=f"FY2{i}", source=_src(d), materialize=False)
    for i, d in enumerate(("db", "da", "db", "da")):
        _rec(log, sid, 9.0 + i, period=f"FY2{i}", source=_src(d), materialize=False)
    log.apply_incremental()
    assert len(calls) == 1
    calls.clear()
    _rec(log, sid, 5.0, period="FY30", source=_src("da"))        # one reading: one batch
    assert len(calls) <= 1


def test_the_batch_end_never_leaves_a_stale_families_cache(log):
    sid = _org(log, "Quill Freight")
    _doc(log, "da", "alpha ledger.txt")
    _doc(log, "db", "zebra memo.txt")
    log.apply_incremental()
    _rec(log, sid, 1.0, source=_src("da"))
    _rec(log, sid, 2.0, source=_src("db"))
    _join(log, "da", "db")
    log.apply_incremental()
    assert set(_fam_of(log)) == {"da", "db"}


def _dated(log, doc_id, when):
    from canongraph.docdates import service as DS
    ev = DS.correction_event(doc_id, "t", when)
    log.append_event(ev["kind"], ev["payload"])


def test_a_dates_read_before_the_batch_does_not_poison_the_resolve(log):
    """Re-review 2's probe: a dates read BEFORE apply cached the projection's dates under the
    final log signature; the batch-end resolve (and replay) then ranked the families from that
    stale cache. DELIBERATE-BREAK: keep `_docdates_cache` in `families.fold.fresh()` -> [1.0]."""
    from canongraph.docdates import fold as DF
    sid = _org(log, "Quill Freight")
    _doc(log, "da", "alpha ledger.txt")
    _dated(log, "da", "2023-03-01")
    log.apply_incremental()
    _rec(log, sid, 1.0, source=_src("da"), materialize=False)
    _rec(log, sid, 2.0, source=_src("db"), materialize=False)
    _doc(log, "db", "zebra memo.txt")
    _dated(log, "db", "2025-03-01")
    _join(log, "da", "db")
    DF.dates(log)                                         # another reader, between append and apply
    log.apply_incremental()
    assert _live(log, sid) == [2.0]
    inc = _table(log)
    log.replay()
    assert _table(log) == inc


def test_extractor_versions_are_one_path(log):
    """`gliner@1` and `gliner@2` are one extractor path: an upgrade re-reads, never conflicts."""
    sid = _org(log, "Tide Marine")
    src = _src("d1", document_version_id="v1")
    _rec(log, sid, 1.0, source=src, extractor="gliner@1")
    _rec(log, sid, 2.0, source=src, extractor="gliner@2")
    assert _live(log, sid) == [2.0]
    _rec(log, sid, 7.0, source=src, extractor="table@1")        # another path: a conflict
    assert _live(log, sid) == [2.0, 7.0]
    inc = _table(log)
    log.replay()
    assert _table(log) == inc
