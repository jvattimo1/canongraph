"""The event-kind registry is the single source of truth for what kinds exist.

Nine vault kinds are coming. Before this registry, adding one meant ~4 hand-edits in
log_base.py plus parallel edits in BOTH backends, kept in lockstep by hand — the exact
conditions that produce replay divergence between SQLite and Postgres.
"""
import dataclasses

from canongraph.backends.kinds import KIND_REGISTRY, known_kinds
from canongraph.proposals import build as build_proposal, build_resolution as resolve_proposal
from canongraph.vault.documents import version_events


def _version_events(doc_id, text, ordinal):
    """The (document_version_created, chunk_set_created) pair for one ingest — production's own
    builder, so these events carry exactly the payload shape the registry validates and applies."""
    events, _chunks = version_events(doc_id, text, ordinal)
    return events

# The kinds that exist. A new kind must be added DELIBERATELY, here and in the registry — never
# by accident. `document_version_created`/`chunk_set_created` are Vault Task 4's: a document
# VERSION (the durable anchor a citation points at) and the persisted chunk set that hangs off it.
# `proposal_created`/`proposal_resolved` are Plan 4's: a SUGGESTED change nobody has asserted yet,
# and the review decision on it — the only two kinds that materialize OUTSIDE the graph.
# `extraction_requested` is the graph handoff's: a human asked an agent to build the graph from a
# document. Contentless and NON-materializing (apply=None), like `verification` — read straight
# off the log by server._extraction_requests, never folded into a materialized row.
# `proposal_retired` FREES a content-addressed proposal id so the same finding can be offered again.
# It is deliberately NOT a third review verdict — accept and reject judge a finding, while retiring
# is a statement about its EVIDENCE ("the document that produced this was removed, so what I decided
# no longer binds"). Added because a resolved proposal owned its id forever: clearing a memory and
# re-uploading returned `deduped=True` for every finding and an empty queue, measured on a memory
# holding 0 entities against 162 resolved proposals.
BASELINE_KINDS = {
    "entity", "relationship", "document", "redaction", "retraction",
    "alias", "merge", "demotion", "promotion", "verification",
    "document_version_created", "chunk_set_created",
    "proposal_created", "proposal_resolved", "proposal_retired",
    "extraction_requested",
    # Phase 5b — the local model's ADVICE on a contested proposal. Non-materializing (read off the
    # log like `verification`), not a marker (it carries content), never a resolution.
    "proposal_advice",
    # Phase 4 — the living schema: the topology moved INTO the log (canongraph/schema_log.py).
    # All force a full replay, none is a marker, none materializes a row (replay consumes them
    # through schema_log.ReplayPlan).
    "topology_set", "type_added", "type_renamed", "type_retired", "type_restored",
    "type_described", "property_added", "property_renamed", "property_retyped",
    "relationship_added", "relationship_renamed", "relationship_retargeted",
    # CG 2.1 B1 — tables that stay tables (canongraph/tabular): every table of one document
    # version, typed, with per-cell provenance. Materializes into xt_* SQL tables; not a marker;
    # no full replay (it replaces only its own document's tables).
    "table_extracted",
    "observation",
    # Graph 2.0 B3 — a document version's table records (tabular/records.py): queryable rows with
    # typed links; materializes into table_record*; not a marker; no full replay.
    "table_records",
    # Graph 2.0 B3 fix round 1 — the set of a document's table-expansion figures in force
    # (tabular/figures.py): retires the document's table figures outside it; not a marker.
    "table_figures",
    # Graph 2.0 B2 — the model table mapper's cache (canongraph/tabular/mapping_events.py): what a
    # table layout's columns mean, per header signature (or a person's edit). Read by folding the
    # log; not a marker, no full replay, materializes nothing.
    "table_mapping",
    # B2 fix round 1 — a document that used a mapping it did not produce, and an unusable answer
    # under one prompt version and model (contentless, read off the log; not markers: they force no replay).
    "table_mapping_used", "table_mapping_failed",
    # CanonGraph 2.1 Track A — earned autonomy (canongraph/autonomy/events.py). Four are read off
    # the log (non-materializing, like `verification`); `activity_undone` is a contentless marker
    # that purges at append time and forces a full replay, exactly like `retraction`.
    "spotcheck_answered", "autonomy_policy_changed", "finding_scored", "finding_sighted",
    "activity_undone",
    # 2.1 round 2 — a tentative fact the policy now accepts outright (read off the log).
    "trust_upgraded",
    # round 3 — a per-memory autonomy setting (the tentative tier: on / off / auto).
    "autonomy_setting",
    # veto after — tentative facts the local model doubted, demoted (purge + restorable marker).
    "fact_vetoed",
    # 2.3 — conflicts across data points (canongraph/conflicts/events.py): three read off the log,
    # one purge marker that undoes a resolution (like `activity_undone`).
    "conflict_resolved", "conflict_resolution_undone", "consistency_reported",
    "text_conflict_scored",
    # 2.6 — the memory's subject (canongraph/subject_links.py): a person's confirmation and the
    # weak links are read off the log; `subject_unconfirmed` is a purge marker that takes a
    # confirmation's merge/alias events back (like `activity_undone`).
    "subject_confirmed", "subject_link", "subject_unconfirmed",
    # 2.6 — a document's "as of" date: the resolver's at ingest, or a person's correction
    # (canongraph/docdates/events.py). Read off the log; purged with the document on redaction.
    "document_dated",
    # cg27 — a person's fiscal-year start for the memory (canongraph/docdates/events.py). Read off
    # the log (docdates.fiscal); an INFERRED start rides the `document_dated` event instead.
    "fiscal_year_set",
    # Graph 2.0 K1 — a person's source-authority order for the memory (conflicts/authority.py).
    # Read off the log; the conflict classification it drives is derived.
    "source_authority_set",
    # cg168c — whether the conflicts base compares spreadsheet cells (conflicts/tables_setting.py)
    "conflict_tables_set",
    # cg28 — a partial-name fold pass (canongraph/partial_names.py): the merges the documents
    # define, owned by one record; undone through `activity_undone` (the merges purged).
    "names_folded",
    # reading (canongraph/reading.py)
    "reading_recorded", "reading_card",
    # cg32 — review volume (canongraph/autonomy/volume.py, agent_review.py): pending findings set
    # aside as zero-value and restored; an agent's review decision; a person's audit of it.
    "proposal_set_aside", "proposal_restored", "agent_reviewed", "agent_review_audited",
    # cg36 — a person's (or the model fallback's) document type (canongraph/doctypes/events.py)
    # and a person's word on document families (canongraph/families/events.py). Read off the log.
    "document_typed", "family_override",
    # cg64 — the project ledger (canongraph/ledger/events.py): lines, their closing, hypothesis
    # evidence and verdicts, forecast outcomes, undo and the share setting. All read off the log
    # by ledger.fold; none materializes, none is a marker, none forces a full replay.
    "ledger_entry", "ledger_entry_closed", "hypothesis_evidence", "hypothesis_status",
    "prediction_resolved", "ledger_undone", "ledger_setting",
    # cg68: the templates library records what it built (read off the log, never materialized)
    "output_built",
    # cg74: saved analysis recipes (read off the log, never materialized)
    "recipe_saved", "recipe_run", "recipe_removed",
    # cg135: custom panels (a named view of a recipe; read off the log, never materialized)
    "panel_saved", "panel_removed", "panel_proposed", "panel_proposal_closed",
    # cg108: consent and "what was sent" (canongraph/consent.py), contentless, never materialized
    "consent_changed", "text_sent", "legacy_prose_reviewed",
    # cg161: the briefing's person actions (caught up, its undo, Later, client questions), read
    # off the log, never materialized
    "briefing_action",
    # cg162: the briefing judge's verdicts and runs (canongraph/briefing/judge.py), read off the
    # log, never materialized
    "briefing_verdict",
    # cg167: the Overview's checked answers, summary and run records (canongraph/overview/),
    # read off the log, never materialized
    "overview_fact",
    # e2: a person's name-book corrections (canongraph/namebook.py), read off the log
    "names_same", "names_different",
}


def test_registry_covers_exactly_the_known_kinds():
    assert known_kinds() == BASELINE_KINDS


def test_every_handler_declares_its_replay_semantics():
    """`forces_full_replay` decides incremental-vs-full materialization. A kind that gets this
    wrong corrupts state silently, so it must be explicit rather than defaulted."""
    for kind, h in KIND_REGISTRY.items():
        assert isinstance(h.is_marker, bool), kind
        assert isinstance(h.forces_full_replay, bool), kind
        assert isinstance(h.materializes, bool), kind
        assert callable(h.validate), kind


def test_markers_are_the_kinds_that_force_full_replay():
    """These two properties are related but not identical; pin the relationship so a future
    kind cannot quietly claim marker status without the replay consequence."""
    markers = {k for k, h in KIND_REGISTRY.items() if h.is_marker}
    assert markers == {"redaction", "retraction", "alias", "merge",
                       "demotion", "promotion", "verification", "extraction_requested",
                       "activity_undone", "fact_vetoed", "conflict_resolution_undone",
                       "subject_unconfirmed",
                       # cg32: contentless (ids + reason codes), status-only, no full replay —
                       # like demotion / promotion
                       "proposal_set_aside", "proposal_restored"}


def test_every_materializing_kind_has_an_apply_callable():
    """The registry's whole purpose is that a new kind is ONE registration. A kind that
    materializes but has no apply callable would need hand-edits in BOTH backends — the exact
    divergence condition the registry exists to remove, and the one this plan is about to
    stress with new document kinds."""
    for kind, h in KIND_REGISTRY.items():
        if h.materializes:
            assert h.apply is not None, f"{kind} materializes but has no apply callable"
        else:
            assert h.apply is None, f"{kind} declares no materialization but has an apply"


# ── materializes vs actual dispatch: checked by REALLY DISPATCHING, not by reading source ──────
#
# Before Plan 2 Task 1, materialization dispatch was a hand-written `elif ev["kind"] == "..."`
# chain duplicated in both backends, so the only way to check `materializes` against "what the
# backend really does" was to grep that chain's source for the kind's string literal
# (`_dispatched_kinds`, removed here). Now that dispatch is registry-driven — both backends look
# up `KIND_REGISTRY[ev["kind"]].apply` at call time instead of naming kinds inline — that
# source-scan would find NOTHING (the literals it used to match no longer appear in replay()/
# apply_incremental() at all) and silently pass no matter what `apply` was wired to. A regression
# there wants a FAILING test, not a vacuously-true one.
#
# So verify the real thing directly: monkeypatch every materializing kind's `apply` with a
# call-counting spy, drive one of EACH materializing kind's real event through a real store (both
# replay's full-rebuild pass and apply_incremental's incremental pass), and assert every spy
# actually fired. A kind whose `apply` is never reached by either materialization path — the
# `verification`-before-this-field failure mode this whole registry exists to catch — fails here
# instead of shipping silently.
def _spy_every_materializing_apply(monkeypatch):
    calls = {kind: 0 for kind, h in KIND_REGISTRY.items() if h.materializes}
    for kind in calls:
        handler = KIND_REGISTRY[kind]
        orig = handler.apply
        def make_spy(kind, orig):
            def spy(*a, **k):
                calls[kind] += 1
                return orig(*a, **k)
            return spy
        monkeypatch.setitem(KIND_REGISTRY, kind, dataclasses.replace(handler, apply=make_spy(kind, orig)))
    return calls


def test_materializing_kinds_actually_dispatch_through_the_registry(log_store, monkeypatch):
    """Drive one event of every materializing kind through a real backend and confirm the
    registry's `apply` is what actually gets called — by BOTH replay() (full rebuild) and
    apply_incremental() (the common ingest path) — rather than trusting the declaration on
    faith. Runs on Postgres AND SQLite via the parametrized `log_store` fixture, so a kind wired
    correctly on one backend but forgotten on the other fails here."""
    s = log_store
    calls = _spy_every_materializing_apply(monkeypatch)

    # entity / relationship / document, plus enough extra entities to alias/merge/retract below
    # without starving any of them of a surviving row to materialize.
    s.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "payload": {"properties": {"name": "Acme"}}},
        {"kind": "entity", "entity_type": "company", "entity_key": "Beta",
         "payload": {"properties": {"name": "Beta"}}},
        {"kind": "entity", "entity_type": "deal", "entity_key": "Aurora",
         "payload": {"properties": {"codename": "Aurora"}}},
        {"kind": "entity", "entity_type": "sector", "entity_key": "Cyber",
         "payload": {"properties": {"name": "Cyber"}}},
        {"kind": "relationship", "payload": {"rel_key": "targets", "from_type": "deal",
            "from_key": "Aurora", "to_type": "company", "to_key": "Acme"}},
        {"kind": "relationship", "payload": {"rel_key": "in_sector", "from_type": "company",
            "from_key": "Acme", "to_type": "sector", "to_key": "Cyber"}},
        {"kind": "document", "payload": {"doc_id": "d1", "text": "redact me", "source": "s"}},
        {"kind": "document", "payload": {"doc_id": "d2", "text": "keep me", "source": "s"}},
        # Vault Task 4 — d2's version + persisted chunk set. Built through the real helper so the
        # ids are the content-addressed ones production writes, not hand-spelled look-alikes.
        *_version_events("d2", "keep me", 1),
    ])
    s.redact_document("d1")                                         # kind=redaction; d2 survives
    s.append_events([{"kind": "alias", "payload": {
        "entity_type": "company", "alias_key": "Ac.", "canonical_key": "Acme", "actor": "t"}}])
    s.append_events([{"kind": "merge", "payload": {
        "entity_type": "company", "loser_key": "Beta", "winner_key": "Acme", "actor": "t"}}])
    acme_target = {"type": "entity", "entity_type": "company", "key": "Acme"}
    s.append_events([{"kind": "demotion", "payload": {"target": acme_target, "actor": "t"}}])
    s.retract_entity("deal", "Aurora")                # kind=retraction; cascades 'targets' too

    # One full replay() exercises every marker + entity/relationship/document arm above
    # (alias/merge/redaction/retraction FORCE full replay; the surviving in_sector relationship
    # and d2 document exercise the entity/relationship/document arms in "replay" mode).
    s.replay()
    # Snapshot call counts right after replay() and BEFORE any incremental dispatch, so the
    # per-kind comparison below can prove apply_incremental() itself dispatched through the
    # registry — not merely that replay() did (replay() above already fired every materializing
    # kind's spy at least once, so a bare `calls[k] >= 1` after this point would pass even with a
    # completely broken apply_incremental() dispatch loop).
    replay_counts = dict(calls)

    # A fresh, non-marker batch exercises the SAME kinds' apply() again via apply_incremental()
    # (the "incremental" mode) — entity/relationship/document/demotion never force a full replay.
    s.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Delta",
         "payload": {"properties": {"name": "Delta"}}},
        {"kind": "relationship", "payload": {"rel_key": "in_sector", "from_type": "company",
            "from_key": "Delta", "to_type": "sector", "to_key": "Cyber"}},
        {"kind": "document", "payload": {"doc_id": "d3", "text": "incremental", "source": "s"}},
        *_version_events("d3", "incremental", 1),
    ])
    applied = s.apply_incremental()
    assert applied == 5
    delta_target = {"type": "entity", "entity_type": "company", "key": "Delta"}
    s.append_events([{"kind": "demotion", "payload": {"target": delta_target, "actor": "t"}}])
    s.apply_incremental()

    # Plan 4 — the proposal queue's two kinds, driven through the SAME incremental path. Neither
    # touches the graph (they materialize into `proposal`, deliberately OUTSIDE it), so they appear
    # in none of the entity/relationship/document assertions below; the spy plus the status
    # read-back is what proves they really dispatched through the registry on this backend.
    prop = build_proposal("duplicate", {"kind": "merge", "entity_type": "company",
                                        "loser_key": "Acme Inc", "winner_key": "Acme"})
    s.append_events([{"kind": "proposal_created", "payload": prop}])
    s.append_events([{"kind": "proposal_resolved", "payload": resolve_proposal(
        prop["proposal_id"], "rejected", resolved_by="t")}])
    s.apply_incremental()
    assert s.proposal(prop["proposal_id"])["status"] == "rejected"

    # ⚠️ AND THE THIRD PROPOSAL KIND: retiring FREES the row so the same finding can be offered
    # again. Exercised on a SEPARATE proposal from the rejected one above, because that assertion
    # is still live — retiring it would delete the row this test just proved survives a rebuild.
    #
    # Retiring is not a review verdict. Accept and reject judge a finding; retiring says its
    # EVIDENCE is gone. Without it a resolved proposal owned its content-addressed id forever, so
    # clearing a memory and re-uploading returned `deduped=True` for everything and an empty queue.
    gone = build_proposal("duplicate", {"kind": "merge", "entity_type": "company",
                                        "loser_key": "Acme Ltd", "winner_key": "Acme"})
    s.append_events([{"kind": "proposal_created", "payload": gone}])
    s.apply_incremental()
    assert s.proposal(gone["proposal_id"]) is not None, "setup: the row should exist first"
    s.append_events([{"kind": "proposal_retired",
                      "payload": {"proposal_id": gone["proposal_id"],
                                  "reason": "its document was removed",
                                  "previous_status": "pending"}}])
    s.apply_incremental()
    assert s.proposal(gone["proposal_id"]) is None, \
        "a retired proposal's row survived — its id is still occupied and cannot be re-proposed"

    # cg32: set aside, then restored — a pending row's status moves and comes back
    aside = build_proposal("duplicate", {"kind": "merge", "entity_type": "company",
                                         "loser_key": "Acme Co", "winner_key": "Acme"})
    s.append_events([{"kind": "proposal_created", "payload": aside}])
    s.append_events([{"kind": "proposal_set_aside", "payload": {
        "proposal_ids": [aside["proposal_id"]], "actor": "t", "reasons": {}}}])
    s.apply_incremental()
    assert s.proposal(aside["proposal_id"])["status"] == "set_aside"
    s.append_events([{"kind": "proposal_restored", "payload": {
        "proposal_ids": [aside["proposal_id"]], "actor": "t"}}])
    s.apply_incremental()
    assert s.proposal(aside["proposal_id"])["status"] == "pending"

    # CG 2.1 B1: a document version's tables, through the same incremental path.
    from canongraph.tabular.extract import raw_table
    from canongraph.tabular.model import build_payload
    rt = raw_table("t", ["a", "b"], [["x", "1"]], [[None, None]], src_rows=[2], header_row=1)
    s.append_events([{"kind": "table_extracted",
                      "payload": build_payload("d2", None, "t.csv", [rt])}])
    s.apply_incremental()

    # Graph 2.0 A4: an observation, through the same incremental path.
    s.append_events([{"kind": "observation", "payload": {
        "subject_id": "x", "measure": "ARR", "period": "FY25", "basis": "actual", "value": 1,
        "source": {"doc_id": "d2", "quote": "q"}}}])
    s.apply_incremental()

    # Graph 2.0 B3: table records, through the same incremental path.
    s.append_events([{"kind": "table_records", "payload": {
        "doc_id": "d2", "tables": [{"sql_name": "xt_t", "records": [
            {"row": 1, "identity": "k:x", "fields": {"a": "x"}, "links": [], "values": []}]}]}}])
    s.apply_incremental()
    s.append_events([{"kind": "table_figures", "payload": {"doc_id": "d2", "obs_ids": []}}])
    s.apply_incremental()

    # Prove apply_incremental() itself dispatched through the registry for every kind an
    # incremental batch can carry (entity/relationship/document/demotion never force a full
    # replay — alias/merge/redaction/retraction do, so those are proven by replay() only, above).
    for k in ("entity", "relationship", "document", "demotion",
              "document_version_created", "chunk_set_created", "table_extracted",
              "observation", "table_records", "table_figures"):
        assert calls[k] > replay_counts[k], f"{k} never dispatched through apply_incremental"

    # Observable materialized effects, checked BEFORE the call-count assertion below so a spy
    # that "fires" without the real body running (e.g. a broken monkeypatch) can't false-green
    # this test. This also exercises `promotion` (only demoted above, never yet promoted).
    beta_nk = s.derive_key("company", {"name": "Beta"})
    acme_nk = s.derive_key("company", {"name": "Acme"})
    ents = {e["natural_key"]: e for e in s.current_entities() if e["entity_type"] == "company"}
    assert beta_nk not in ents                                       # merge: loser removed
    assert ents[acme_nk]["demoted"]                                  # demotion set, then...
    # Checked HERE, BEFORE the second s.replay() below, so this proves d3 was materialized by
    # apply_incremental() itself rather than by the next full rebuild re-materializing it anyway.
    assert {d["doc_id"] for d in s.current_documents()} == {"d2", "d3"}   # redaction removed d1
    s.append_events([{"kind": "promotion", "payload": {"target": acme_target, "actor": "t"}}])
    # 2.1: an `activity_undone` marker (its purge happens at append time, like a retraction's), so
    # the second replay below dispatches it through the registry too.
    s.append_events([{"kind": "activity_undone", "payload": {
        "group_id": "x:d2:1", "proposal_ids": [], "actor": "t"}}])
    s.append_events([{"kind": "fact_vetoed", "payload": {
        "proposal_ids": ["prop:x"], "restore": [], "actor": "t"}}])
    s.append_events([{"kind": "conflict_resolution_undone", "payload": {
        "conflict_id": "cf:x", "actor": "t"}}])
    # 2.6: a `subject_unconfirmed` marker (it purges a confirmation's folds at append time)
    s.append_events([{"kind": "subject_unconfirmed", "payload": {"actor": "t"}}])
    s.replay()
    ents = {e["natural_key"]: e for e in s.current_entities() if e["entity_type"] == "company"}
    assert not ents[acme_nk]["demoted"]                              # ...promotion cleared it
    assert s.find_entity_id("company", "Ac.") == s.find_entity_id("company", "Acme")   # alias
    assert s.find_entity_id("deal", "Aurora") is None                # retraction removed it
    # The review decision survived a FULL rebuild: `proposal` rows are derived from the log like
    # every other materialized table, and a rejection that a replay silently reset to 'pending'
    # would resurrect work a human already dismissed.
    assert s.proposal(prop["proposal_id"])["status"] == "rejected"

    for kind, n in calls.items():
        assert n >= 1, (
            f"{kind}: KindHandler.materializes=True but its apply() was never invoked by either "
            f"replay() or apply_incremental() on {type(s).__name__} — the registry declaration "
            "disagrees with actual dispatch")
