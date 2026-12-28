"""cg38 — accepting a merge no longer replays the whole log.

A merge is a marker, and a marker forced `rebuild_from_log()`: every derived table re-derived from
every event, inside the lock every read of the engine takes (24-60 s on a 77,000-event memory — the
"engine did not answer /api/v1/proposals/accept within 60s"). `SqliteLogStore.merge_incremental`
applies the merge in place; these tests pin that it leaves EXACTLY the state a full rebuild would,
over every derived table, on small memories where both can run.

Deliberate breaks (applied, seen to fail, reverted):
  * `_merge_in_place` without the `UPDATE assertion_evidence …` loop  -> the evidence/mention table
    differs from the rebuild (test_merge_in_place_equals_a_full_rebuild);
  * `_merge_in_place` without the document-link rewrite              -> `document` differs;
  * `merge_incremental` accepting a batch with an `alias` marker     -> test_other_markers_are_refused.
  * cg77: an alias is folded in place too (`_alias_in_place`). Deliberate breaks: dropping the
    document-link repoint -> test_alias_in_place_equals_a_full_rebuild fails; dropping the
    natural-key-slot refusal -> test_an_alias_of_a_key_that_holds_a_slot_is_refused fails.
"""
import json

import pytest

from tests.autonomy_fixtures import mem  # noqa: F401

DOC_A = "Maya Okonkwo is the Chief Executive Officer of Harbor Analytics. Maya O. signs for it."
DOC_B = "Harbor Analytics hired Maya O. in 2021. Rachel Kim advises Harbor Analytics."


def _tables(s):
    names = [r["name"] for r in s.query(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'chunk_fts%' "
        "AND name NOT IN ('event_log','log_rewrites','schema_version','sqlite_sequence',"
        "'projection_state') "
        # the name book is derived by its own background builder after a rebuild, so it is
        # compared by its own tests, not as part of replay identity
        "AND name NOT LIKE 'name\\_%' ESCAPE '\\'")]
    return {n: sorted(json.dumps(r, sort_keys=True, default=str)
                      for r in s.query(f"SELECT * FROM {n}")) for n in names}


def _scenario(S):
    S.ingest_document("a.md", DOC_A, source="a.md")
    S.ingest_document("b.md", DOC_B, source="b.md")
    for p in S.list_proposals("pending", None, 500)["proposals"]:
        S.accept_proposal(p["proposal_id"])
    # a CITED fact about the loser, so assertion_evidence / mention rows are keyed by its id
    passage = S.search("Maya O. signs for it", top_k=1)["passages"][0]
    r = S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "person",
                          "properties": {"name": "Maya O."}},
                  evidence=[{"chunk_id": passage["chunk_id"], "doc_id": passage["doc_id"],
                             "char_start": passage["char_start"], "char_end": passage["char_end"]}])
    S.accept_proposal(r["proposal_id"], actor="t")
    S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": "Maya O.",
               "payload": {"properties": {"name": "Maya O.", "role": "CEO"}}},
              {"kind": "document", "payload": {
                  "doc_id": "linked.md", "text": "Maya O. and Maya Okonkwo met.", "source": "l.md",
                  "links": [{"entity_type": "person", "entity_key": "Maya O."}]}}])


def _names(S):
    return {e["properties"].get("name"): e["entity_id"] for e in S._store().current_entities()
            if e["entity_type"] == "person"}


def test_merge_in_place_equals_a_full_rebuild(mem):
    S = mem
    _scenario(S)
    ids = _names(S)
    assert "Maya O." in ids and "Maya Okonkwo" in ids
    s0 = S._store()
    assert s0.query("SELECT 1 FROM assertion_evidence WHERE entity_id=?", (ids["Maya O."],)), \
        "the scenario must cite the loser"
    s = S._store()
    with s.write_lock():
        s.append_events([{"kind": "merge", "actor": "t", "payload": {
            "entity_type": "person", "winner_key": "Maya Okonkwo", "loser_key": "Maya O.",
            "actor": "t"}}])
        how = S._fold_merge()
    assert how == "incremental"
    assert ids["Maya O."] not in {e["entity_id"] for e in s.current_entities()}
    # the loser's key now resolves to the winner, and its document link was repointed
    assert s.find_endpoint_id("person", "Maya O.") == ids["Maya Okonkwo"]
    inc = _tables(s)
    S._projector().rebuild_from_log(floor=S._demote_floor())
    full = _tables(s)
    for table in full:
        assert inc[table] == full[table], f"{table} differs between the in-place merge and a rebuild"


def test_a_second_merge_chains_like_a_rebuild(mem):
    S = mem
    _scenario(S)
    S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": "M. Okonkwo",
               "payload": {"properties": {"name": "M. Okonkwo"}}}])
    s = S._store()
    for loser, winner in (("Maya O.", "M. Okonkwo"), ("M. Okonkwo", "Maya Okonkwo")):
        with s.write_lock():
            s.append_events([{"kind": "merge", "actor": "t", "payload": {
                "entity_type": "person", "winner_key": winner, "loser_key": loser, "actor": "t"}}])
            assert S._fold_merge() == "incremental"
    inc = _tables(s)
    S._projector().rebuild_from_log(floor=S._demote_floor())
    full = _tables(s)
    assert inc == full


def test_other_markers_are_refused_and_fall_back_to_a_rebuild(mem):
    """cg77: an alias no longer forces the rebuild (it is folded in place); a marker the fold does
    NOT know still does."""
    S = mem
    _scenario(S)
    s = S._store()
    with s.write_lock():
        s.append_events([
            {"kind": "retraction", "actor": "t", "payload": {
                "target": "entity", "entity_type": "person", "key": "Nobody Atall", "actor": "t"}},
            {"kind": "merge", "actor": "t", "payload": {
                "entity_type": "person", "winner_key": "Maya Okonkwo", "loser_key": "Maya O.",
                "actor": "t"}}])
        assert s.merge_incremental() is None            # nothing changed ...
        assert S._fold_merge() == "rebuild"             # ... and the rebuild does it


def test_alias_in_place_equals_a_full_rebuild(mem):
    """cg77: an alias (and a merge in the same window) leaves exactly the state a rebuild does,
    over every derived table, including the document link to the alias key."""
    S = mem
    _scenario(S)
    S.ingest([{"kind": "document", "payload": {
        "doc_id": "alias-linked.md", "text": "Mayaa signed.", "source": "al.md",
        "links": [{"entity_type": "person", "entity_key": "Mayaa"}]}}])
    s = S._store()
    with s.write_lock():
        s.append_events([
            {"kind": "alias", "actor": "t", "payload": {
                "entity_type": "person", "canonical_key": "Maya Okonkwo", "alias_key": "Mayaa",
                "actor": "t"}},
            {"kind": "merge", "actor": "t", "payload": {
                "entity_type": "person", "winner_key": "Maya Okonkwo", "loser_key": "Maya O.",
                "actor": "t"}}])
        assert S._fold_merge() == "incremental"
    assert s.find_endpoint_id("person", "Mayaa") == s.find_endpoint_id("person", "Maya Okonkwo")
    inc = _tables(s)
    S._projector().rebuild_from_log(floor=S._demote_floor())
    full = _tables(s)
    for table in full:
        assert inc[table] == full[table], f"{table} differs between the in-place alias and a rebuild"


def test_a_lone_alias_resolves_at_once_without_a_rebuild(mem, monkeypatch):
    S = mem
    _scenario(S)
    s = S._store()
    from canongraph.project import Projector
    calls = []
    real = Projector.rebuild_from_log
    monkeypatch.setattr(Projector, "rebuild_from_log",
                        lambda self, *a, **k: calls.append(1) or real(self, *a, **k))
    out = S.alias("person", "Maya Okonkwo", "Mayaa")
    assert out["canonical_id"] == s.find_endpoint_id("person", "Mayaa")
    assert calls == [], "an alias of a fresh spelling must not rebuild the projection"


def test_an_alias_of_a_key_that_holds_a_slot_is_refused(mem):
    """The alias key was named by a relationship before (a natural-key slot, no entity): replay
    would re-point the evidence keyed by that slot, so the fold declines and the rebuild decides."""
    # (organizations: the tech-diligence topology declares `advises` between two of them)
    S = mem
    _scenario(S)
    s = S._store()
    with s.write_lock():
        s.append_events([{"kind": "relationship", "actor": "t", "payload": {
            "rel_key": "advises", "from_type": "organization", "from_key": "Ghost Advisors",
            "to_type": "organization", "to_key": "Harbor Analytics"}}])
    s.apply_incremental(floor=S._demote_floor())
    S._projector().project()
    with s.write_lock():
        s.append_events([{"kind": "alias", "actor": "t", "payload": {
            "entity_type": "organization", "canonical_key": "Harbor Analytics",
            "alias_key": "Ghost Advisors", "actor": "t"}}])
        assert s.merge_incremental() is None
        assert S._fold_merge() == "rebuild"
    assert s.find_endpoint_id("organization", "Ghost Advisors") is not None


def test_unknown_keys_are_refused(mem):
    S = mem
    _scenario(S)
    s = S._store()
    with s.write_lock():
        s.append_events([{"kind": "merge", "actor": "t", "payload": {
            "entity_type": "person", "winner_key": "Maya Okonkwo", "loser_key": "Nobody Atall",
            "actor": "t"}}])
        assert s.merge_incremental() is None            # replay would mint "Nobody Atall"
        assert S._fold_merge() == "rebuild"


def test_the_switch_turns_it_off(mem, monkeypatch):
    S = mem
    _scenario(S)
    monkeypatch.setenv("CG_MERGE_INCREMENTAL", "0")
    s = S._store()
    with s.write_lock():
        s.append_events([{"kind": "merge", "actor": "t", "payload": {
            "entity_type": "person", "winner_key": "Maya Okonkwo", "loser_key": "Maya O.",
            "actor": "t"}}])
        assert S._fold_merge() == "rebuild"
