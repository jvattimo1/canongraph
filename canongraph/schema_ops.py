"""Schema verbs — every way the topology changes, in one module (Phase 4, "the living schema").

Two families live here, and both write the change INTO THE EVENT LOG (canongraph/schema_log.py):

1. The crash-safe MIGRATION PROTOCOL verbs that used to live in cli.py — `extend`,
   `promote_property`, `unify_property`. Moved (not rewritten) so the CLI and the server call ONE
   implementation and the server no longer imports the CLI to change a schema. They now record the
   schema change as log events (granular `*_added` + a `topology_set` for what those cannot say)
   before rebuilding, so a rebuild from the log alone reproduces the topology they installed.

2. The EVENTED verbs — rename / retire / restore / retype / retarget / describe / add — each with:
     * `preview(log, op, params)`  a dry run returning the IMPACT (entities, edges, properties,
       proposals, evidence touched; sample rows; warnings) plus a `preview_fingerprint`;
     * `apply(r, op, params, preview_fingerprint=...)`  appends the change event(s), rewrites the
       topology.yaml cache from the fold, and rebuilds every projection from the log — refusing if
       the log moved since the preview (the counts you confirmed are the counts you get);
     * `undo(r, change_id)`  appends the INVERSE change. Events are never deleted.

GATES LIVE INSIDE THE VERBS, not at registration: this codebase has recorded eight "gated where the
verb is registered, not where it is called" bugs. `preview`, `apply` and `undo` each assert the
memory-admin preconditions themselves (admin role, CG_READ_ONLY, CANONGRAPH_LOCK_MEMORIES — see
authz), and `apply` additionally refuses an in-progress migration and a memory another process is
serving (it would keep validating writes against the old schema).

D13 — NO SCHEMA CHANGE IS REACHABLE FROM DOCUMENT CONTENT. Nothing in the ingest / extraction path
calls into this module's mutating verbs. A model or the topology-induction grounding step can only
file a `schema_change` PROPOSAL (`propose_payload` below), which is never auto-accepted at any
confidence (proposals.NEVER_AUTO_ACCEPT_KINDS); accepting one is an admin act that runs `apply`.
"""
from __future__ import annotations

import hashlib
import json
import os
from typing import Any, Dict, List, Optional

from .profile import configured_actor
from .schema_log import (SCHEMA_KINDS, SchemaState, apply_event, pascal_label, read_schema_events,
                         spec_hash, spec_of, stamp_cache_header, state_of, topology_set_event,
                         write_topology_cache)


def _demote_floor_for(r) -> float:
    """The profile<env-resolved confidence floor (the ONE resolver server._demote_floor and
    cli._cli_demote_floor also use), so a rebuild here materializes what theirs would."""
    from .profile import effective_capture_config
    return effective_capture_config(r.root, env=os.environ)["demote_floor"]


# ══════════════════════════════════════════════════════════════════════════════════════════════
# The crash-safe migration protocol verbs (moved verbatim from cli.py; Phase 4 additions marked)
# ══════════════════════════════════════════════════════════════════════════════════════════════

def _open_log_only(r, topo):
    """Open ONLY the log store for the resolved profile under `topo` (source of truth). Used by
    `extend`, which must acquire the write-lock and rebuild WITHOUT first opening the (about to be
    recreated) graph — after a crashed extend the on-disk graph may already carry the new schema."""
    import os
    from .backends.sqlite_log_store import SqliteLogStore
    os.makedirs(r.data_dir, exist_ok=True)
    log = SqliteLogStore(
        os.path.join(r.data_dir, "log.sqlite"),
        resolution=topo.resolution_map(),
        entity_types=[e.key for e in topo.entities],
        relationships={rel.key: (rel.from_, rel.to) for rel in topo.relationships},
        personal_names=topo.personal_name_map(),
        # Phase 4: lineage ids / retired types / coercions, so a rebuild through this handle
        # mints the SAME ids and applies the SAME coercions as every other open.
        type_ids=topo.type_id_map(), retired_types=topo.retired_types(),
        coercions=topo.coercion_map())
    log.init_schema()
    return log


def _load_migration_context(r, kind):
    """Capture the in-progress migration marker and load the CURRENT topology with torn-write
    recovery — the front half of the crash-safe migration protocol, extracted VERBATIM from
    `_extend_apply` so `extend` and `promote_property` share one implementation.

    Returns (entry_mig, resuming, current). `resuming` is True only when a migration of THIS
    `kind` is in progress — a crashed extend never resumes as a promote or vice versa.

    Torn-write recovery: a prior migration that crashed mid-swap may have left topology.yaml
    truncated. If loading it fails WHILE a same-kind migration is in progress and a .bak (the
    OLD topology) is present, restore from .bak (atomically) and retry — so the supported
    recovery command (re-run with the SAME spec/args) resumes cleanly instead of raising here
    on the corrupt file. A corrupt topology with NO in-progress migration is a genuine breakage
    and still raises."""
    import os

    from .profile import read_migration
    from .topology import load_topology

    entry_mig = read_migration(r.root) if r.root else None
    resuming = bool(entry_mig and entry_mig.get("status") == "migrating"
                    and entry_mig.get("kind") == kind)
    try:
        current = load_topology(r.topology_path)
    except Exception:
        bak_path = r.topology_path + ".bak"
        if resuming and os.path.exists(bak_path):
            _install_topology(bak_path, r.topology_path)
            current = load_topology(r.topology_path)
        else:
            raise
    return entry_mig, resuming, current


def _section(log):
    """cg77: the write section of a schema change. A REQUEST waits at most the bounded lock / busy
    time (then 409 "busy", which the app retries); any other caller blocks as it always did."""
    from . import deferred as _d
    from . import server as _srv
    return _d.section(_srv, log)


def _defer_rebuild() -> bool:
    """cg77: True inside a REST request that may leave the projection's rebuild to the background
    catch-up (the schema events are in the log and force a full replay, so `deferred.apply` finds
    them pending). The caller schedules it after the engine's handles were reset."""
    from . import deferred as _d
    from . import server as _srv
    if _d.interactive(_srv):
        _d.note_deferred()
        return True
    return False


def _migration_protocol(r, from_spec, current, new, *, kind, summary,
                        entry_mig, resuming, pre_rebuild=None):
    """The crash-safe schema-migration ENGINE (spec §7), extracted VERBATIM from
    `_extend_apply` so `extend` and `promote_property` run the exact same protocol instead of
    a second hand-rolled path. Callers do their own diff validation / dry_run handling first;
    this function mutates.

    Protocol (under the log write-lock): stamp migration={migrating,<kind>}; back up
    topology.yaml -> .bak; install the new topology; [pre_rebuild hook]; recreate the graph
    FRESH under the new topology and `rebuild_from_log()` (the immutable log's EXISTING events
    are never touched); verify the rebuilt graph answers. On success: migration={committed} +
    drop the .bak. On ANY failure during that block: restore topology.yaml from .bak, remove
    the partial graph, and LEAVE the 'migrating' marker so re-running with the SAME spec/args
    recovers (idempotent).

    `pre_rebuild(log)` (optional) is invoked INSIDE the write lock and INSIDE the rollback
    try-block, AFTER the new topology is installed and BEFORE the graph is recreated, with the
    log opened under the NEW topology (so appended events validate against it). Its return
    dict is merged into the success result. `promote_property` appends its minted concept/edge
    events here so the immediately-following rebuild materializes and projects them; the hook
    MUST be idempotent across re-runs (promote dedups by idem-key), because a crash after its
    append committed still leaves those events in the log when the rollback restores the old
    topology — non-corrupting (materialization is type-blind and projection warns-and-skips
    unknown types), and the supported recovery is the same re-run.

    Returns a plain dict (never raises for an EXPECTED/handled outcome):
      {"error": ..., "code": "no_root"}          - ad-hoc profile, nothing to migrate
      {**pre_rebuild_result, "summary": [...], "resuming": bool}   - committed
      {"error": ..., "code": "graph_in_use"}     - a live server held the graph's single-writer
        lock. Normal (fresh) path: the pre-mutation probe caught it, so NOTHING was touched (no
        marker, no swap, the graph left intact) — the caller just retries with no server.
        Backstop path (resume, or a server that grabbed the lock after the probe): caught in
        the outer except after the inner rollback restored topology.yaml + removed the partial
        graph and the marker was cleared. Invariant either way: the log's existing events are
        untouched and the graph is a rebuildable projection.
      {"error": ..., "code": "migration_failed"} - rolled back; marker LEFT 'migrating' for
        recovery (only the write-lock block is caught this way)
    Any OTHER exception (e.g. the current on-disk topology.yaml is corrupt with no recoverable
    .bak) propagates uncaught, exactly as before this refactor."""
    import os
    import shutil

    from .backends.sqlite_graph_store import SqliteGraphStore, vec_store_path
    from .embed import make_embedder
    from .profile import graph_in_use, write_migration
    from .server import _reconcile_embedder
    from .project import Projector

    if not r.root:
        return {"error": f"{kind} requires a named profile (an ad-hoc env target has no on-disk "
                          "topology to migrate)", "code": "no_root"}

    topo_path = r.topology_path
    bak_path = topo_path + ".bak"

    # The memory's RECORDED embedder (same rule as the server — embed_migrate.preferred_name),
    # not the process default: a bge-small memory rebuilt with potion would fail the dim guard.
    from .embed_migrate import preferred_name as _preferred_embedder
    embedder = make_embedder(_preferred_embedder(r))
    # Reuse the embedder-reconcile guard (like redact/rebuild) BEFORE mutating: a dim mismatch
    # would make the post-swap rebuild re-embed at the wrong dim and crash mid-migration.
    # allow_migration_kind=<kind> lets a re-run RESUME its own crashed migration (marker left
    # 'migrating') instead of being blocked by it — the crash-recovery path.
    _reconcile_embedder(r, embedder=embedder, allow_migration_kind=kind)

    # PI-2 in-use probe (fresh extend only): a schema migration rewrites topology.yaml and
    # rebuilds every projection from the log, so it must not run under a live `canongraph serve`
    # that would keep serving (and writing) against the OLD schema. Refuse with graph_in_use having
    # mutated NOTHING. Two engines may share one memory now (SQLite serializes their writes), so
    # this is the advisory engine lock (canongraph/engine_lock.py), not a graph file lock. Skipped
    # on a resume (the recovery path).
    if not resuming and graph_in_use(r):
        return {"error": f"the {r.name!r} memory is in use by another running CanonGraph "
                         f"process; stop it, then re-run", "code": "graph_in_use"}

    log = _open_log_only(r, new)
    defer = _defer_rebuild()
    try:
        with _section(log):
            # 1. Stamp the recovery marker BEFORE any on-disk swap.
            write_migration(r.root, {"status": "migrating", "kind": kind})
            # 2. Back up the current topology, then install the new one ATOMICALLY (os.replace,
            #    never a partial file) so a crash mid-install can't truncate topology.yaml.
            if os.path.exists(topo_path):
                shutil.copyfile(topo_path, bak_path)
            _install_topology(from_spec, topo_path)
            extra = {}
            try:
                # 2b. Caller hook (promote_property): append pre-computed events under the NEW
                #     topology, INSIDE the rollback try-block, BEFORE the graph is recreated —
                #     so the rebuild below includes them, and a failure here still restores
                #     topology.yaml and leaves the recovery marker.
                if pre_rebuild is not None:
                    extra = pre_rebuild(log)
                # 2c. Phase 4 — the schema change is recorded IN THE LOG (granular
                #     type_added/property_added/relationship_added events, plus a `topology_set`
                #     for whatever they cannot express). Computed against the log's own fold, so a
                #     resumed run appends nothing twice. The log, not topology.yaml, is now the
                #     truth; the rebuild binds to the fold (which carries the lineage ids).
                _record_schema_change(log, new, configured_actor(r.meta) or "user", kind,
                                      current=current)
                new = state_of(log).topology() or new
                log.bind_topology(new)
                # 3. Rebuild every projection from the log under the new topology. The embedded
                #    graph is the log store's own tables (re-derived by the replay inside
                #    rebuild_from_log); its vectors/mentions are rewritten by the forced rebuild.
                graph = SqliteGraphStore(new, log, vec_store_path(r.data_dir))
                try:
                    if not defer:
                        graph.drop_vector_index()
                        Projector(log, graph, new, embedder=embedder).rebuild_from_log(floor=_demote_floor_for(r))
                        # 4. Verify: the rebuilt graph answers under the new topology.
                        graph.run_query("RETURN 1")
                    # (cg77: in a request the schema events -- which force a full replay -- are in
                    # the log; the background catch-up rebuilds under the new topology)
                finally:
                    graph.close()
            except Exception:
                # Roll back the topology swap + partial graph; LEAVE the 'migrating' marker so a
                # re-run recovers. The log is untouched. Restore atomically (os.replace) so the
                # rollback itself can't leave a torn topology.yaml.
                if os.path.exists(bak_path):
                    _install_topology(bak_path, topo_path)
                # The projections may be half-rebuilt under the NEW schema. Declare them stale
                # (zero watermark) so the next open rebuilds them from the untouched log.
                _mark_projection_stale(log)
                raise
            # 5. Commit: clear the marker, drop the backup.
            write_migration(r.root, {"status": "committed"})
            if os.path.exists(bak_path):
                os.remove(bak_path)
    except Exception as e:
        from .server import _is_graph_lock_error
        if _is_graph_lock_error(e):
            # BACKSTOP for a lock error that slipped past the pre-mutation probe — a resume (probe
            # skipped) or a server that grabbed the lock in the window between probe and the real
            # open (step 3). The inner except already restored topology.yaml and removed the partial
            # graph; the log's existing events are untouched. Clear the 'migrating' marker back to
            # its prior state (fresh profile -> 'committed', i.e. "nothing in progress") so it isn't
            # mistaken for a crashed migration needing recovery; the caller just re-runs once the
            # server is stopped.
            if r.root:
                write_migration(r.root, entry_mig or {"status": "committed"})
            return {"error": str(e), "code": "graph_in_use"}
        return {"error": str(e), "code": "migration_failed"}
    finally:
        log.close()

    return {**extra, "summary": summary, "resuming": resuming}


def _extend_apply(r, from_spec, dry_run=False):
    """Core additive-schema-migration entrypoint (spec §7) — the SINGLE implementation shared by
    `cmd_extend` (CLI) and the `extend` MCP tool, so both invocation paths run the EXACT same
    crash-safe protocol. `r` is an already-resolved profile (ResolvedProfile); `from_spec` is a
    PATH to the candidate new topology YAML (a caller holding an in-memory spec — e.g. the MCP
    tool's inline `topology` dict/string — writes it to a temp file first, since `load_topology`/
    `_install_topology` are path-based).

    Additive-only: `additive_diff` rejects any removal/rename/retype/resolution-key change (exit 2,
    mutate nothing) — destructive schema change is a separate, deliberate path
    (`promote_property` for the one sanctioned column->reference conversion).

    The crash-safe engine itself lives in `_migration_protocol` (shared with promote_property);
    this wrapper owns extend's SPECIFICS: the additive-only diff, the added summary, and
    `dry_run`. Result codes (see `_migration_protocol` for the protocol-level ones):
      {"error": ..., "code": "invalid_spec"}                        - from_spec doesn't load/validate
      {"error": ..., "code": "not_additive", "violations": [...]}   - refused; nothing mutated
      {"dry_run": True, "summary": [...]}                           - preview only; nothing mutated
      {"summary": [...], "resuming": bool}                          - committed
      plus no_root / graph_in_use / migration_failed from the protocol."""
    from .migrate import added_summary, additive_diff
    from .topology import load_topology

    # Capture the in-progress marker BEFORE anything mutates it, so we can (a) recover a torn write
    # and (b) report a "recovered" summary if this run merely resumes a crashed extend.
    entry_mig, resuming, current = _load_migration_context(r, kind="extend")
    try:
        new = load_topology(from_spec)
    except Exception as e:
        return {"error": str(e), "code": "invalid_spec"}
    # Phase 4: `get_topology` hides RETIRED types, and a caller building the complete new spec from
    # it would otherwise "remove" them (refused as non-additive) or silently un-retire them. The
    # hidden state — retired flags, coercion rules — is carried over; extend only ever ADDS.
    carried = _carry_hidden_state(current, new)
    if carried is not None:
        new, from_spec = carried

    violations = additive_diff(current, new)
    if violations:
        if carried is not None:
            try:
                os.remove(from_spec)
            except OSError:
                pass
        return {"error": "the new topology is not additive-only (nothing changed)",
                "code": "not_additive", "violations": violations}

    summary = added_summary(current, new)
    try:
        if dry_run:
            return {"dry_run": True, "summary": summary}
        return _migration_protocol(r, from_spec, current, new, kind="extend", summary=summary,
                                   entry_mig=entry_mig, resuming=resuming)
    finally:
        if carried is not None:
            try:
                os.remove(from_spec)
            except OSError:
                pass


def _pascal_label(key: str) -> str:
    """snake_case entity key -> PascalCase label satisfying _LABEL_RE ("ip_address" -> "IpAddress")."""
    return "".join(part.capitalize() for part in key.split("_") if part)


def _promote_scan_counts(log, entity_type, prop):
    """Read-only dry-run scan: how many materialized `entity_type` rows carry a promotable
    `prop` value, and how many DISTINCT normalized values there are (== concept nodes a real
    run would mint). Mirrors _promote_mint_events' value filter exactly."""
    scanned = with_value = 0
    distinct = set()
    for ent in log.current_entities():
        if ent.get("entity_type") != entity_type:
            continue
        scanned += 1
        raw = (ent.get("properties") or {}).get(prop)
        items = raw if isinstance(raw, list) else [raw]
        items = [i for i in items if isinstance(i, (str, int, float))
                 and not isinstance(i, bool) and str(i).strip()]
        if items:
            with_value += 1
            for i in items:
                distinct.add(log._normalize(str(i)))
    return {"entities_scanned": scanned, "entities_with_value": with_value,
            "distinct_values": len(distinct)}


def _promote_mint_events(log, entity_type, prop, to, rel, actor, fp):
    """The promote_property migration payload (the `pre_rebuild` hook): walk the MATERIALIZED
    entities of `entity_type`, mint one concept `entity` event per DISTINCT normalized value of
    `prop` plus one `relationship` event per (entity, value), and append them — the immediately
    following rebuild_from_log materializes and projects them.

    NEVER touches existing log rows: historical payloads keep their flat value (rewriting them
    would corrupt idem-keys, break sync dedup, and falsify provenance). What this migration
    removes is the COLUMN (the topology edit, fingerprinted); the residue in materialized
    properties is deliberate — it is what makes the verb reversible (re-extend the property and
    a rebuild repopulates the column from the log).

    IDEMPOTENT across re-runs (the crash-recovery contract): every minted event is
    DETERMINISTIC — no timestamps, a stable actor, the NEW topology's fingerprint — so its
    idem-key (computed exactly as append_events will stamp it: post-_apply_prov payload) is
    stable, and events already in the log from a crashed prior run are skipped. Even a
    hypothetical double-append is semantically idempotent (same natural keys -> same node;
    relationship PK -> same edge); the dedup only prevents log bloat.

    Entities whose `prop` is missing/empty mint nothing (no node, no edge). List values mint
    one edge per item. An entity whose identity properties can't form an endpoint key is
    skipped and counted."""
    minted = []
    seen_concepts = set()
    scanned = promoted = skipped = 0
    target_rkey = (log.resolution.get(to) or ["name"])[0]
    rkeys = log.resolution.get(entity_type) or []
    for ent in log.current_entities():
        if ent.get("entity_type") != entity_type:
            continue
        scanned += 1
        props = ent.get("properties") or {}
        raw = props.get(prop)
        items = raw if isinstance(raw, list) else [raw]
        items = [i for i in items if isinstance(i, (str, int, float))
                 and not isinstance(i, bool) and str(i).strip()]
        if not items:
            continue                     # missing/empty: no node, no edge — nothing to promote
        # The entity's endpoint key: its identity PROPERTIES (dict-shaped for composite
        # types), mirroring how ingest expansion keys the minted edges.
        if len(rkeys) == 1:
            from_key = props.get(rkeys[0])
        elif rkeys:
            from_key = {k: props.get(k) for k in rkeys}
        else:
            from_key = ent.get("natural_key")
        if from_key in (None, "") or (isinstance(from_key, dict)
                                      and not all(from_key.values())):
            skipped += 1
            continue
        promoted += 1
        for item in items:
            # Strip here so the minted payload already equals what append will STORE (Task 5
            # trims declared string properties). Otherwise the idem-key precomputed below misses
            # the stored one and crash-recovery re-appends. Whitespace is not part of a concept.
            if isinstance(item, str):
                item = item.strip()
            nk = log._natural_key(to, str(item))
            if nk not in seen_concepts:  # one concept event per normalized value (log hygiene)
                seen_concepts.add(nk)
                minted.append({"kind": "entity", "entity_type": to, "entity_key": str(item),
                               "payload": {"properties": {target_rkey: item}},
                               "source": "promote_property", "actor": actor,
                               "schema_version": fp})
            minted.append({"kind": "relationship",
                           "payload": {"rel_key": rel, "from_type": entity_type,
                                       "from_key": from_key, "to_type": to,
                                       "to_key": item, "properties": {}},
                           "source": "promote_property", "actor": actor,
                           "schema_version": fp})
    # Idempotent recovery: precompute each event's idem-key exactly as append_events will stamp
    # it and skip anything already in the log from a crashed prior run — plus in-batch
    # duplicates (a list with a repeated value).
    #
    # The keys are canonical and the rel/direction declared, so synonym folding is a no-op here.
    # TRIM (Task 5) is not guaranteed to be: a minted concept name carrying leading/trailing
    # whitespace is trimmed at append, and the precomputed key would then miss the stored one.
    # Consequence is bounded — the mint is semantically idempotent (same natural key -> same
    # node), so a missed dedup costs log bloat on crash-recovery, never a wrong graph — but the
    # blanket "canonicalize is a no-op" claim that used to sit here was false. Values are
    # stripped below so the precompute matches what append stores.
    keyed = [(log.event_idem_key(ev["kind"], ev.get("entity_type"), ev.get("entity_key"),
                                 log._apply_prov(ev["payload"], ev),
                                 ev.get("source"), ev.get("confidence")), ev)
             for ev in minted]
    existing = log.existing_idem_keys([k for k, _ in keyed])
    seen_keys, fresh = set(), []
    for k, ev in keyed:
        if k in existing or k in seen_keys:
            continue
        seen_keys.add(k)
        fresh.append(ev)
    if fresh:
        log.append_events(fresh)
    return {"entities_scanned": scanned, "entities_promoted": promoted,
            "entities_skipped": skipped, "concept_nodes": len(seen_concepts),
            "edges": sum(1 for ev in minted if ev["kind"] == "relationship"),
            "events_appended": len(fresh)}


def _promote_apply(r, entity_type, prop, to, rel, dry_run=False):
    """Core promote_property migration (Task 2) — shared by the `promote_property` MCP tool
    (and any future CLI command), running the SAME crash-safe `_migration_protocol` as extend.

    Converts an existing FLAT property into a reference: the property moves from `properties`
    to `references` in topology.yaml (auto-declaring a minimal `to` entity / `rel` relationship
    when absent), concept nodes + edges are minted from the CURRENT materialized entities
    (inside the protocol's write lock, deduped by idem-key so recovery re-runs never
    double-append), and the graph is rebuilt fresh from the immutable log.

    THE LOG'S EXISTING EVENTS ARE NEVER MODIFIED. The flat value survives in each entity's
    materialized properties (Kùzu: the `props` JSON catch-all; Neo4j: a native property) —
    unreachable BY QUERY once the column is gone, not destroyed. That residue is what makes
    this reversible: `extend` with the property restored to `properties` (additive) and the
    reference entry removed re-creates the column, repopulated from the log on the rebuild.

    Returns a plain dict (never raises for an EXPECTED/handled outcome):
      {"error": ..., "code": "invalid_args"}               - bad names / undeclared / identity /
        display_property / target-composite / rel-endpoint mismatch; nothing mutated
      {"error": ..., "code": "invalid_spec"}               - the promoted topology fails
        validate_topology; nothing mutated
      {"error": ..., "code": "queries_reference_column", "violations": [...]} - a named query
        still reads the doomed column; nothing mutated (fix the query first, not mid-crash)
      {"promoted": False, "already": True, "message": ...} - run-twice no-op
      {"dry_run": True, "summary": [...], ...scan counts}  - preview only; nothing mutated
      {"summary": [...], "resuming": bool, ...mint counts} - committed
      plus no_root / graph_in_use / migration_failed from `_migration_protocol` (a crashed run
      leaves the 'migrating' marker; re-run with the SAME arguments recovers)."""
    import copy
    import re as _re
    import tempfile

    import yaml as _yaml

    from .migrate import additive_diff
    from .topology import load_topology, schema_fingerprint, validate_queries_for_columns

    _key_re = _re.compile(r"^[a-z][a-z0-9_]*\Z")
    for name, val in (("entity_type", entity_type), ("property", prop), ("to", to), ("rel", rel)):
        if not isinstance(val, str) or not _key_re.match(val):
            return {"error": f"{name} must be snake_case, got {val!r}", "code": "invalid_args"}

    entry_mig, resuming, current = _load_migration_context(r, kind="promote_property")

    edef = current.entity(entity_type)
    if edef is None:
        return {"error": f"unknown entity type {entity_type!r} (declared: "
                         f"{sorted(e.key for e in current.entities)})", "code": "invalid_args"}
    existing_ref = next((rf for rf in edef.references if rf.property == prop), None)
    already_promoted = existing_ref is not None and prop not in edef.properties
    if already_promoted:
        if (existing_ref.to, existing_ref.rel) != (to, rel):
            return {"error": f"{entity_type!r}.{prop} is already a reference to "
                             f"{existing_ref.to!r} via {existing_ref.rel!r}, not {to!r}/{rel!r}",
                    "code": "invalid_args"}
        if not resuming:
            # Run-twice no-op: the promotion committed. (A RESUME falls through instead — the
            # crashed run's topology swap already hit the disk, so the current topology IS the
            # target and the protocol below completes the append + rebuild it never finished.)
            return {"promoted": False, "already": True,
                    "message": f"{entity_type}.{prop} is already a reference "
                               f"({entity_type} -{rel}-> {to}); nothing to do"}
    else:
        if prop in edef.resolution_keys:
            return {"error": f"{prop!r} is a resolution key of {entity_type!r} — identity "
                             f"cannot be promoted away into an edge", "code": "invalid_args"}
        if prop not in edef.properties:
            return {"error": f"{prop!r} is not a declared property of {entity_type!r} "
                             f"(declared: {sorted(edef.properties)})", "code": "invalid_args"}
        if edef.display_property == prop:
            return {"error": f"{prop!r} is the display_property of {entity_type!r} — the "
                             f"human-facing label cannot become an edge", "code": "invalid_args"}
    target = current.entity(to)
    if target is not None and len(target.resolution_keys) != 1:
        return {"error": f"reference target {to!r} has composite identity "
                         f"({list(target.resolution_keys)}) — a concept node minted from one "
                         f"value needs a single resolution key", "code": "invalid_args"}
    rdef = current.relationship(rel)
    if rdef is not None and (rdef.from_, rdef.to) != (entity_type, to):
        return {"error": f"relationship {rel!r} is declared {rdef.from_}->{rdef.to}, but this "
                         f"promotion needs {entity_type}->{to}", "code": "invalid_args"}

    # Build the NEW topology by surgically mutating the RAW on-disk yaml — the minimal
    # transformation (queries/metrics/pruning and field order preserved), diffable by a human.
    with open(r.topology_path) as f:
        data = _yaml.safe_load(f)
    dropped = []
    if not already_promoted:
        for ent in data.get("entities", []):
            if ent.get("key") != entity_type:
                continue
            ent["properties"] = [p for p in (ent.get("properties") or []) if p != prop]
            for field in ("single_valued", "expected"):
                if prop in (ent.get(field) or []):
                    ent[field] = [p for p in ent[field] if p != prop]
                    dropped.append(f"{field} entry {prop!r}")
            # `enums` belongs in this list for the same reason as its three siblings: the
            # property is becoming a NODE, so a controlled vocabulary declared on the flat
            # column no longer has anything to constrain — the value's home is the concept
            # type's identity now. Missing it made promote_property a hard DEAD END on any
            # enum'd property: validation correctly rejected the half-migrated topology
            # ("enums entry is a reference property"), nothing mutated, and the verb that
            # promises to perform the edit for you could not.
            for field in ("property_types", "enums"):
                if prop in (ent.get(field) or {}):
                    ent[field].pop(prop)
                    dropped.append(f"{field} entry {prop!r}")
            ent.setdefault("references", []).append({"property": prop, "to": to, "rel": rel})
        if target is None:
            data["entities"].append({"key": to, "label": _pascal_label(to),
                                     "properties": ["name"], "resolution_keys": ["name"]})
        if rdef is None:
            data.setdefault("relationships", []).append(
                {"key": rel, "from": entity_type, "to": to, "rel_type": rel.upper()})

    summary = [f"property {entity_type!r}.{prop} -> reference ({entity_type} -{rel}-> {to})"]
    if target is None:
        summary.append(f"entity {to!r} ({_pascal_label(to)})")
    if rdef is None:
        summary.append(f"relationship {rel!r} ({entity_type} -{rel.upper()}-> {to})")
    summary += [f"dropped {d}" for d in dropped]

    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete_on_close=False) as tmp:
        tmp.write(_yaml.safe_dump(data, sort_keys=False))
        tmp.flush()
        dsl_issues = _declarative_query_issues(data)
        if dsl_issues:
            return {"error": f"named queries still reference {entity_type}.{prop} — update or "
                             f"remove them first", "code": "queries_reference_column",
                    "violations": dsl_issues}
        try:
            new = load_topology(tmp.name)
        except Exception as e:
            return {"error": f"promoted topology does not validate: {e}", "code": "invalid_spec"}
        # Pre-flight (legacy `cypher:` queries): a named query reading the doomed column must fail
        # HERE with a clean error rather than mid-migration. On Neo4j such a query would silently
        # return nulls, so pre-flighting is honest on every backend. Declarative queries were
        # checked structurally above (`_declarative_query_issues`).
        cols = {e.label: set(["entity_id"] + list(e.properties)) for e in new.entities}
        cols["Chunk"] = {"chunk_id", "text", "source", "doc_id", "embedding"}
        qissues = validate_queries_for_columns([(q.id, q.cypher) for q in new.queries], cols)
        if qissues:
            return {"error": f"named queries still reference {entity_type}.{prop} — update or "
                             f"remove them first", "code": "queries_reference_column",
                    "violations": qissues}
        # By-construction guard: beyond the ONE sanctioned removal, the diff must be additive —
        # proves the yaml surgery above changed nothing else.
        stripped = copy.deepcopy(current)
        for e2 in stripped.entities:
            if e2.key == entity_type:
                e2.properties = [p for p in e2.properties if p != prop]
        violations = additive_diff(stripped, new)
        if violations:
            return {"error": "internal: promotion produced changes beyond the sanctioned "
                             "property removal", "code": "not_additive",
                    "violations": violations}

        if dry_run:
            log = _open_log_only(r, current)
            try:
                counts = _promote_scan_counts(log, entity_type, prop)
            finally:
                log.close()
            return {"dry_run": True, "summary": summary, **counts}

        if not r.root:
            return {"error": "promote_property requires a named profile (an ad-hoc env target "
                             "has no on-disk topology to migrate)", "code": "no_root"}

        actor = configured_actor(r.meta) or "user"
        fp = schema_fingerprint(new)

        def _pre_rebuild(log):
            return _promote_mint_events(log, entity_type, prop, to, rel, actor, fp)

        return _migration_protocol(r, tmp.name, current, new, kind="promote_property",
                                   summary=summary, entry_mig=entry_mig, resuming=resuming,
                                   pre_rebuild=_pre_rebuild)


# ── unify_property (Task 6): the one-shot key-rewrite migration ───────────────────────────────
# WHAT A "KEY REWRITE" CAN HONESTLY MEAN HERE, stated up front because the obvious reading is
# wrong. The event log is append-only and IS the source of truth; rewriting a historical payload
# would change its idem-key (breaking team-sync dedup and the retraction tombstones that address
# events by hash) and falsify provenance — it would claim a source asserted a key it never wrote.
# So the log keeps its drift, permanently, and `canongraph rebuild` will keep replaying it.
#
# What this verb actually does is the SAME trade `promote_property` made:
#   * TOPOLOGY  — the alias keys move out of `properties` into `synonyms[canonical]`, so every
#                 FUTURE write folds at append (Task 3a) and the alias stops being a column;
#   * DATA      — one correction event per drifted entity re-asserts the CURRENT value under the
#                 canonical key, appended (never rewritten), so the projection unifies;
#   * RESIDUE   — the alias value survives in materialized properties (Kùzu's `props` catch-all /
#                 a native Neo4j property), unreachable BY QUERY, not destroyed. That residue is
#                 exactly what makes the verb reversible.
#
# Two costs that are real and are not papered over:
#   1. PROVENANCE. The correction event's source is `unify_property`, not the document the value
#      originally came from — the materialized store keeps per-property CONFIDENCE (carried
#      through below) but no per-property source, so there is nothing truer to copy. The original
#      assertion is still in the log under the alias key; the canonical column's provenance now
#      says "a migration put it here", which is true.
#   2. HISTORY. Only the entity's CURRENT alias value is corrected, not each historical
#      assertion. Twinning every past event would append them at the END of the log, where a
#      superseded older value would overwrite a newer one — append-only means you cannot insert
#      into the middle. Correcting current state is the only order-safe reading, and it is the
#      one that matches what the graph shows.
#
# NEVER on identity. An alias or canonical in `resolution_keys` is refused outright: rewriting an
# identity key moves the entity's natural key while relationship/alias ENDPOINT keys (which never
# pass through property canonicalization) keep deriving the old one — nodes fracture from the
# edges pointing at them. Same hazard class Task 5 barred `enums` from identity for.


def _unify_plan(log, entity_type, canonical, aliases):
    """Walk the MATERIALIZED entities of `entity_type` and decide, per entity, which alias value
    (if any) should be re-asserted under `canonical`. Pure: appends nothing. Returns
    ``(events, counts)``.

    FOLD-ONLY-WHEN-ABSENT, mirroring ``LogStoreBase._fold_property_synonyms`` exactly: an entity
    that already has a canonical value is LEFT ALONE (the canonical wins; canonicalization must
    never destroy data), and when several aliases are present the winner is the FIRST BY SORTED
    KEY ORDER — the same deterministic collision rule, so a value written today and the same
    value migrated tomorrow land identically. Both cases are counted as `conflicts` and reported.

    The correction event carries the entity's IDENTITY properties alongside the canonical key,
    because replay derives an entity event's natural key from its payload (``derive_key``) and
    would otherwise raise on the missing identity property. Re-asserting identity with the value
    it already has is a no-op merge — the entity_id never moves.

    Per-property CONFIDENCE is carried onto the correction, so a low-confidence alias value does
    not silently become a trusted canonical one."""
    events, counts = [], {"entities_scanned": 0, "entities_corrected": 0,
                          "entities_skipped": 0, "conflicts": 0}
    rkeys = log.resolution.get(entity_type) or []
    alias_order = sorted(aliases)

    def _filled(v):
        if v is None:
            return False
        if isinstance(v, str):
            return v.strip() != ""
        if isinstance(v, (list, dict, tuple, set)):
            return len(v) > 0
        return True

    for ent in log.current_entities():
        if ent.get("entity_type") != entity_type:
            continue
        counts["entities_scanned"] += 1
        props = ent.get("properties") or {}
        present = [a for a in alias_order if _filled(props.get(a))]
        if not present:
            continue
        if _filled(props.get(canonical)):
            counts["conflicts"] += 1     # canonical already set: it wins, nothing to correct
            continue
        if len(present) > 1:
            counts["conflicts"] += 1     # several aliases: first-by-sorted-order wins, rest stay
        if rkeys and not all(props.get(k) for k in rkeys):
            counts["entities_skipped"] += 1   # no derivable identity -> no safe correction
            continue
        ident = {k: props[k] for k in rkeys}
        if not rkeys:
            entity_key = ent.get("natural_key")
        elif len(rkeys) == 1:
            entity_key = props[rkeys[0]]
        else:
            entity_key = dict(ident)
        ev = {"kind": "entity", "entity_type": entity_type, "entity_key": entity_key,
              "payload": {"properties": {**ident, canonical: props[present[0]]}},
              "source": "unify_property"}
        conf = (ent.get("property_confidence") or {}).get(present[0])
        if conf is not None:
            ev["confidence"] = conf
        counts["entities_corrected"] += 1
        events.append(ev)
    return events, counts


def _unify_mint_events(log, entity_type, canonical, aliases, actor, fp):
    """The `unify_property` migration payload (the `pre_rebuild` hook): append the corrections
    planned by `_unify_plan` so the immediately-following rebuild materializes them.

    NEVER touches existing log rows. IDEMPOTENT across re-runs (the crash-recovery contract):
    every event is DETERMINISTIC — no timestamps, a stable actor, the NEW topology's fingerprint
    — and the payload is CANONICALIZED here first (the same `canonicalize_payload` append will
    run), so the precomputed idem-key is exact by construction and a crashed prior run's events
    are skipped rather than double-appended."""
    events, counts = _unify_plan(log, entity_type, canonical, aliases)
    for ev in events:
        ev["actor"] = actor
        ev["schema_version"] = fp
        # Pre-apply the append-time transform (synonym fold is a no-op here — the payload is
        # already canonical — but the Task 5 enum snap / trim is NOT, and an idem-key computed
        # on the untransformed payload would miss the stored one and re-append on recovery).
        ev["payload"] = log.canonicalize_payload("entity", entity_type, ev["payload"])
    keyed = [(log.event_idem_key(ev["kind"], ev.get("entity_type"), ev.get("entity_key"),
                                 log._apply_prov(ev["payload"], ev),
                                 ev.get("source"), ev.get("confidence")), ev)
             for ev in events]
    existing = log.existing_idem_keys([k for k, _ in keyed])
    seen, fresh = set(), []
    for k, ev in keyed:
        if k in existing or k in seen:
            continue
        seen.add(k)
        fresh.append(ev)
    if fresh:
        log.append_events(fresh)
    return {**counts, "events_appended": len(fresh)}


def _unify_apply(r, entity_type, canonical, aliases, dry_run=False):
    """Core `unify_property` migration (Task 6) — shared by the `unify_property` MCP tool,
    running the SAME crash-safe `_migration_protocol` as extend/promote_property.

    Returns a plain dict (never raises for an EXPECTED/handled outcome):
      {"error": ..., "code": "invalid_args"}   - bad names / unknown type / identity / display /
        reference / cross-canonical alias / column-type mismatch; nothing mutated
      {"error": ..., "code": "invalid_spec"}   - the unified topology fails validate_topology
      {"error": ..., "code": "queries_reference_column", "violations": [...]} - a named query
        still reads a doomed alias column; nothing mutated
      {"unified": False, "already": True, "message": ...}  - run-twice no-op
      {"dry_run": True, "summary": [...], ...scan counts}  - preview only; nothing mutated
      {"summary": [...], "resuming": bool, ...correction counts} - committed
      plus no_root / graph_in_use / migration_failed from `_migration_protocol` (a crashed run
      leaves the 'migrating' marker; re-run with the SAME arguments recovers)."""
    import copy
    import re as _re
    import tempfile

    import yaml as _yaml

    from .migrate import additive_diff
    from .topology import load_topology, schema_fingerprint, validate_queries_for_columns

    _key_re = _re.compile(r"^[a-z][a-z0-9_]*\Z")
    if not isinstance(aliases, (list, tuple)) or not aliases:
        return {"error": "aliases must be a non-empty list of property keys",
                "code": "invalid_args"}
    for name, val in [("entity_type", entity_type), ("canonical", canonical)] + \
            [("alias", a) for a in aliases]:
        if not isinstance(val, str) or not _key_re.match(val):
            return {"error": f"{name} must be snake_case, got {val!r}", "code": "invalid_args"}
    alias_list = sorted(dict.fromkeys(aliases))
    if canonical in alias_list:
        return {"error": f"{canonical!r} cannot be both the canonical and an alias",
                "code": "invalid_args"}

    entry_mig, resuming, current = _load_migration_context(r, kind="unify_property")

    edef = current.entity(entity_type)
    if edef is None:
        return {"error": f"unknown entity type {entity_type!r} (declared: "
                         f"{sorted(e.key for e in current.entities)})", "code": "invalid_args"}
    ref_props = {rf.property for rf in edef.references}
    declared_alt = {s: c for c, alts in edef.synonyms.items() for s in alts}

    # ── canonical: must be a real, FLAT, non-identity property ───────────────────────────────
    if canonical in edef.resolution_keys:
        return {"error": f"{canonical!r} is a resolution key of {entity_type!r} — identity "
                         f"cannot be a synonym canonical: re-asserting it would move the "
                         f"entity's natural key while relationship endpoint keys kept deriving "
                         f"the old one", "code": "invalid_args"}
    if canonical in ref_props:
        return {"error": f"{canonical!r} is a reference property of {entity_type!r} — its value "
                         f"becomes a node, so unifying onto it would need concept nodes minted; "
                         f"that is `promote_property`'s job, not a key rewrite",
                "code": "invalid_args"}
    if canonical not in edef.properties:
        return {"error": f"{canonical!r} is not a declared property of {entity_type!r} "
                         f"(declared: {sorted(edef.properties)}) — declare it with `extend` "
                         f"first", "code": "invalid_args"}

    # ── run-twice no-op: every alias already folded onto this canonical ──────────────────────
    already = all(declared_alt.get(a) == canonical and a not in edef.properties
                  for a in alias_list)
    if already and not resuming:
        return {"unified": False, "already": True,
                "message": f"{', '.join(alias_list)} are already synonyms of "
                           f"{entity_type}.{canonical}; nothing to do"}

    # ── aliases: each must be foldable away without moving identity or a concept ─────────────
    for a in alias_list:
        if a in edef.resolution_keys:
            return {"error": f"{a!r} is a resolution key of {entity_type!r} — identity cannot "
                             f"be folded into another key", "code": "invalid_args"}
        if a == edef.display_property:
            return {"error": f"{a!r} is the display_property of {entity_type!r} — the "
                             f"human-facing label cannot be folded away", "code": "invalid_args"}
        if a in ref_props:
            return {"error": f"{a!r} is a reference property of {entity_type!r} — its value is a "
                             f"node, not a flat key; retract the edges or use `extend` instead",
                    "code": "invalid_args"}
        if a in edef.synonyms:
            return {"error": f"{a!r} is itself a synonym canonical on {entity_type!r} "
                             f"(alternates {sorted(edef.synonyms[a])}) — unify those first",
                    "code": "invalid_args"}
        other = declared_alt.get(a)
        if other is not None and other != canonical:
            return {"error": f"{a!r} is already a declared synonym of {other!r} on "
                             f"{entity_type!r}", "code": "invalid_args"}
        at = edef.property_types.get(a)
        ct = edef.property_types.get(canonical)
        if a in edef.properties and (at or "STRING") != (ct or "STRING"):
            return {"error": f"{entity_type!r}.{a} is declared {at or 'STRING'} but "
                             f"{canonical!r} is {ct or 'STRING'} — a fold across column types "
                             f"would fail at graph write", "code": "invalid_args"}

    # ── surgically mutate the RAW on-disk yaml (minimal, human-diffable) ─────────────────────
    with open(r.topology_path) as f:
        data = _yaml.safe_load(f)
    alias_set = set(alias_list)
    dropped, removed_cols = [], []
    for ent in data.get("entities", []):
        if ent.get("key") != entity_type:
            continue
        removed_cols = [p for p in (ent.get("properties") or []) if p in alias_set]
        ent["properties"] = [p for p in (ent.get("properties") or []) if p not in alias_set]
        # Every sibling field keyed by a property name has to let go of the alias too, for the
        # same reason promote_property drops them: the key is no longer a property, so a
        # leftover entry is either a validation failure or a silent no-op. `indexes` matters
        # most — an index on a column that no longer exists is invalid DDL.
        for field in ("single_valued", "expected", "indexes"):
            hits = [p for p in (ent.get(field) or []) if p in alias_set]
            if hits:
                ent[field] = [p for p in ent[field] if p not in alias_set]
                dropped += [f"{field} entry {p!r}" for p in hits]
        for field in ("property_types", "enums"):
            for p in sorted(alias_set & set(ent.get(field) or {})):
                ent[field].pop(p)
                dropped.append(f"{field} entry {p!r}")
        syn = ent.setdefault("synonyms", {})
        syn[canonical] = sorted(set(syn.get(canonical) or []) | alias_set)

    summary = [f"property {entity_type!r}.{a} -> synonym of {canonical!r}" for a in alias_list]
    summary += [f"dropped {d}" for d in dropped]

    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete_on_close=False) as tmp:
        tmp.write(_yaml.safe_dump(data, sort_keys=False))
        tmp.flush()
        dsl_issues = _declarative_query_issues(data)
        if dsl_issues:
            return {"error": f"named queries still reference a folded {entity_type} column "
                             f"({', '.join(removed_cols) or ', '.join(alias_list)}) — update or "
                             f"remove them first", "code": "queries_reference_column",
                    "violations": dsl_issues}
        try:
            new = load_topology(tmp.name)
        except Exception as e:
            return {"error": f"unified topology does not validate: {e}", "code": "invalid_spec"}
        # Pre-flight the same way promote_property does: a named query still reading a doomed
        # column must fail HERE, not mid-migration.
        cols = {e.label: set(["entity_id"] + list(e.properties)) for e in new.entities}
        cols["Chunk"] = {"chunk_id", "text", "source", "doc_id", "embedding"}
        qissues = validate_queries_for_columns([(q.id, q.cypher) for q in new.queries], cols)
        if qissues:
            return {"error": f"named queries still reference a folded {entity_type} column "
                             f"({', '.join(removed_cols) or ', '.join(alias_list)}) — update or "
                             f"remove them first", "code": "queries_reference_column",
                    "violations": qissues}
        # By-construction guard: beyond the sanctioned alias removals, the diff must be additive.
        stripped = copy.deepcopy(current)
        for e2 in stripped.entities:
            if e2.key == entity_type:
                e2.properties = [p for p in e2.properties if p not in alias_set]
        violations = additive_diff(stripped, new)
        if violations:
            return {"error": "internal: unification produced changes beyond the sanctioned "
                             "property removals", "code": "not_additive",
                    "violations": violations}

        if dry_run:
            log = _open_log_only(r, current)
            try:
                _events, counts = _unify_plan(log, entity_type, canonical, alias_list)
            finally:
                log.close()
            return {"dry_run": True, "summary": summary, **counts}

        if not r.root:
            return {"error": "unify_property requires a named profile (an ad-hoc env target has "
                             "no on-disk topology to migrate)", "code": "no_root"}

        actor = configured_actor(r.meta) or "user"
        fp = schema_fingerprint(new)

        def _pre_rebuild(log):
            return _unify_mint_events(log, entity_type, canonical, alias_list, actor, fp)

        return _migration_protocol(r, tmp.name, current, new, kind="unify_property",
                                   summary=summary, entry_mig=entry_mig, resuming=resuming,
                                   pre_rebuild=_pre_rebuild)


def _declarative_query_issues(data) -> list:
    """Load-time issues of the DECLARATIVE named queries in a topology dict about to be installed
    — the pre-flight that tells a caller "a named query still reads the column you are removing"
    (queries_reference_column) instead of a generic invalid-spec error. Validation of a
    declarative query is structural (canongraph/query_dsl.py), so it needs no graph engine."""
    from .query_dsl import QuerySpecError, parse, query_spec
    from .topology import Topology
    try:
        t = Topology.model_validate(data)
    except Exception:
        return []            # malformed beyond queries: load_topology reports it properly
    out = []
    for q in t.queries:
        spec = query_spec(q)
        if spec is None:
            continue
        try:
            parse(spec, t)
        except QuerySpecError as e:
            out.append(f"query {q.id!r}: {e}")
    return out


def _mark_projection_stale(log):
    """Reset the projection watermark to 0: the next `Projector.project()` / server open rebuilds
    every projection from the log (the zero-watermark branch). Best-effort."""
    try:
        with log._lock:
            log._conn.execute("UPDATE projection_state SET last_projected_event_id = 0 WHERE id = 1")
    except Exception:
        pass


def _install_topology(src, topo_path):
    """Atomically install `src` as `topo_path` (topology.yaml): copy to a sibling `.tmp`, then
    os.replace it into place. os.replace is atomic on the same filesystem, so a crash mid-install
    either leaves the OLD file intact or the NEW file fully in place — never a truncated partial
    (the torn-write hole the naive shutil.copyfile onto topology.yaml left open)."""
    import os
    import shutil
    from .private_fs import unique_tmp as _utmp
    tmp = _utmp(topo_path)
    shutil.copyfile(src, tmp)
    os.replace(tmp, topo_path)



# ══════════════════════════════════════════════════════════════════════════════════════════════
# Recording a protocol migration (extend / promote / unify) in the log
# ══════════════════════════════════════════════════════════════════════════════════════════════

def _entity_def_json(e) -> Dict[str, Any]:
    d = json.loads(e.model_dump_json(by_alias=True, exclude_defaults=True))
    for f in ("type_id", "property_ids"):
        d.pop(f, None)
    return d


def _rel_def_json(r) -> Dict[str, Any]:
    d = json.loads(r.model_dump_json(by_alias=True, exclude_defaults=True))
    for f in ("rel_id", "property_ids"):
        d.pop(f, None)
    return d


def _carry_hidden_state(current, new):
    """Carry the state `get_topology` does not show — retired types (and the relationships that
    touch them) and property coercion rules — from `current` into a caller's complete `new` spec.
    Returns None when nothing needed carrying, else `(new_topology, temp_spec_path)`; the caller
    removes the temp file."""
    import tempfile

    import yaml

    from .topology import load_topology
    data = spec_of(new)
    ents = {e["key"]: e for e in data.get("entities") or []}
    changed = False
    retired = {e.key for e in current.entities if e.retired}
    for e in current.entities:
        if e.key not in ents and e.retired:
            data.setdefault("entities", []).append(_entity_def_json(e))
            changed = True
        elif e.key in ents:
            ne = ents[e.key]
            if e.retired and not ne.get("retired"):
                ne["retired"] = True
                changed = True
            for p, rule in e.coercions.items():
                if p in (ne.get("properties") or []) and p not in (ne.get("coercions") or {}):
                    ne.setdefault("coercions", {})[p] = rule
                    changed = True
    rels = {r["key"] for r in data.get("relationships") or []}
    for r in current.relationships:
        if r.key not in rels and (r.from_ in retired or r.to in retired):
            data.setdefault("relationships", []).append(_rel_def_json(r))
            changed = True
    if not changed:
        return None
    fd, path = tempfile.mkstemp(suffix=".yaml", prefix="cg-extend-")
    with os.fdopen(fd, "w") as f:
        yaml.safe_dump(data, f, sort_keys=False)
    return load_topology(path), path


def diff_events(state: SchemaState, new, actor: str, reason: str) -> List[Dict[str, Any]]:
    """The log events that take `state` to the topology `new`: granular `type_added` /
    `property_added` / `relationship_added` for what `new` adds (that is what `extend` becomes),
    then a `topology_set` for anything those cannot express (synonyms, enums, queries, a promoted
    reference, ...). Empty when `state` already means `new` — which is what makes a resumed
    migration append nothing twice."""
    meta = {"actor": actor, "at": _now(), "reason": reason}
    if state.spec is None:
        return [topology_set_event(new, actor, reason)]
    target = spec_hash(new)
    if spec_hash(state.topology()) == target:
        return []
    st = state.copy()
    out: List[Dict[str, Any]] = []

    def push(kind, payload):
        if apply_event(st, kind, payload) is None:
            out.append({"kind": kind, "actor": actor, "payload": {**payload, **meta}})
            return True
        return False

    for e in new.entities:
        cur = st.entity(e.key)
        if cur is None:
            push("type_added", {"def": _entity_def_json(e)})
        else:
            for p in e.properties:
                if p not in (cur.get("properties") or []):
                    push("property_added", {"type": e.key, "property": p,
                                            **({"property_type": e.property_types[p]}
                                               if p in e.property_types else {})})
    for r in new.relationships:
        cur = st.relationship(r.key)
        if cur is None:
            push("relationship_added", {"def": _rel_def_json(r)})
        else:
            for p in r.properties:
                if p not in (cur.get("properties") or []):
                    push("property_added", {"type": r.key, "property": p,
                                            "on_relationship": True})
    if spec_hash(st.topology()) != target:
        out.append(topology_set_event(new, actor, reason))
    return out


def _record_schema_change(log, new, actor: str, reason: str, current=None) -> List[int]:
    """Append the events taking the log's schema to `new`. A log with no schema yet (a memory
    migrated before it was ever opened by a Phase-4 build) first gets its BASELINE — `current` —
    so the history shows what the migration changed rather than starting at its result."""
    state = state_of(log)
    ids: List[int] = []
    if state.spec is None and current is not None:
        from .schema_log import BOOTSTRAP_ACTOR
        ids += log.append_events([topology_set_event(
            current, BOOTSTRAP_ACTOR, "first schema change: baseline moved into the event log")])
        state = state_of(log)
    events = diff_events(state, new, actor, reason)
    return ids + (log.append_events(events) if events else [])


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ══════════════════════════════════════════════════════════════════════════════════════════════
# The evented verbs: preview / apply / undo
# ══════════════════════════════════════════════════════════════════════════════════════════════

from .schema_log import SCHEMA_OPS as OPS  # noqa: E402  (one list, shared with proposals)
ADMIN_VERB = "schema"


class SchemaOpError(ValueError):
    def __init__(self, message: str, code: str = "invalid"):
        super().__init__(message)
        self.code = code


def _gate() -> None:
    """The memory-admin preconditions, asserted AT THE CALL (admin role, CG_READ_ONLY,
    CANONGRAPH_LOCK_MEMORIES). Raises authz.MemoryAdminDenied."""
    from .authz import require_memory_admin
    require_memory_admin(ADMIN_VERB)


def _need(p: Dict[str, Any], *names) -> None:
    for n in names:
        if p.get(n) in (None, ""):
            raise SchemaOpError(f"`{n}` is required")


def plan(state: SchemaState, op: str, params: Optional[Dict[str, Any]], actor: str,
         reason: Optional[str] = None, undoes: Optional[int] = None) -> List[Dict[str, Any]]:
    """The events `op` appends, VALIDATED by folding them onto a copy of `state` — the same fold
    replay uses, so an op that plans cleanly is one the log will apply. Raises SchemaOpError."""
    if op not in OPS:
        raise SchemaOpError(f"unknown schema op {op!r}; expected one of {OPS}", "unknown_op")
    if state.spec is None:
        raise SchemaOpError("this memory has no schema in its log yet (open it once first)",
                            "no_schema")
    p = dict(params or {})
    evs: List[tuple] = []
    if op == "add_type":
        key = p.get("type") or p.get("key")
        _need({"type": key}, "type")
        d: Dict[str, Any] = {"key": key, "label": p.get("label") or pascal_label(str(key)),
                             "properties": list(p.get("properties") or ["name"])}
        for f in ("description", "resolution_keys", "property_types"):
            if p.get(f):
                d[f] = p[f]
        evs.append(("type_added", {"def": d}))
    elif op == "add_property":
        _need(p, "type", "property")
        pay = {"type": p["type"], "property": p["property"]}
        if p.get("property_type"):
            pay["property_type"] = p["property_type"]
        if p.get("on") == "relationship":
            pay["on_relationship"] = True
        evs.append(("property_added", pay))
    elif op == "add_relationship":
        key = p.get("key") or p.get("rel")
        _need({"key": key, "from": p.get("from"), "to": p.get("to")}, "key", "from", "to")
        d = {"key": key, "from": p["from"], "to": p["to"],
             "rel_type": p.get("rel_type") or str(key).upper()}
        for f in ("description", "properties"):
            if p.get(f):
                d[f] = p[f]
        evs.append(("relationship_added", {"def": d}))
    elif op == "rename_type":
        _need(p, "from", "to")
        cur = state.entity(p["from"])
        pay = {"from": p["from"], "to": p["to"],
               "prev_label": (cur or {}).get("label")}
        if p.get("label"):
            pay["label"] = p["label"]
        evs.append(("type_renamed", pay))
    elif op == "rename_property":
        _need(p, "type", "from", "to")
        pay = {"type": p["type"], "from": p["from"], "to": p["to"]}
        if p.get("on") == "relationship":
            pay["on_relationship"] = True
        evs.append(("property_renamed", pay))
    elif op == "rename_relationship":
        _need(p, "from", "to")
        cur = state.relationship(p["from"])
        pay = {"from": p["from"], "to": p["to"], "prev_rel_type": (cur or {}).get("rel_type")}
        if p.get("rel_type"):
            pay["rel_type"] = p["rel_type"]
        evs.append(("relationship_renamed", pay))
    elif op in ("retire_type", "restore_type"):
        _need(p, "type")
        cur = state.entity(p["type"])
        if cur is not None and bool(cur.get("retired")) == (op == "retire_type"):
            raise SchemaOpError(f"type {p['type']!r} is already "
                                f"{'retired' if op == 'retire_type' else 'active'}", "no_change")
        evs.append(("type_retired" if op == "retire_type" else "type_restored",
                    {"type": p["type"]}))
    elif op == "retype_property":
        _need(p, "type", "property", "to_type")
        cur = state.entity(p["type"])
        if cur is None:
            raise SchemaOpError(f"no such type {p['type']!r}")
        if p["property"] in (cur.get("resolution_keys") or ["name"]):
            raise SchemaOpError(f"{p['type']}.{p['property']} is a resolution key — retyping "
                                f"identity would move entity ids", "identity")
        from_type = (cur.get("property_types") or {}).get(p["property"], "STRING")
        prev_rule = (cur.get("coercions") or {}).get(p["property"])
        rule = p.get("coercion") or "strict"
        if from_type == p["to_type"] and prev_rule == rule and "restore_coercion" not in p:
            raise SchemaOpError(f"{p['type']}.{p['property']} is already {from_type} ({rule})",
                                "no_change")
        pay = {"type": p["type"], "property": p["property"], "to_type": p["to_type"],
               "coercion": rule, "from_type": from_type, "prev_coercion": prev_rule}
        if "restore_coercion" in p:
            pay["restore_coercion"] = p["restore_coercion"]
        evs.append(("property_retyped", pay))
    elif op == "retarget_relationship":
        _need(p, "key")
        cur = state.relationship(p["key"])
        pay = {"key": p["key"], "prev_from": (cur or {}).get("from"),
               "prev_to": (cur or {}).get("to")}
        for f in ("from_type", "to_type"):
            if p.get(f):
                pay[f] = p[f]
        evs.append(("relationship_retargeted", pay))
    elif op == "describe":
        if not (p.get("type") or p.get("rel")):
            raise SchemaOpError("`type` or `rel` is required")
        if not isinstance(p.get("description"), str):
            raise SchemaOpError("`description` (a string) is required")
        tgt = state.entity(p["type"]) if p.get("type") else state.relationship(p["rel"])
        pay = {("type" if p.get("type") else "rel"): p.get("type") or p.get("rel"),
               "description": p["description"],
               "prev_description": (tgt or {}).get("description", "")}
        evs.append(("type_described", pay))
    elif op == "set_topology":
        from .topology import Topology, validate_topology
        spec = p.get("spec")
        try:
            t = Topology.model_validate(spec)
        except Exception as exc:
            raise SchemaOpError(f"spec is not a topology: {exc}")
        issues = validate_topology(t)
        if issues:
            raise SchemaOpError(f"spec does not validate: {issues}")
        evs.append(("topology_set", {"spec": spec_of(t), "spec_hash": spec_hash(t)}))
    meta = {"actor": actor, "at": _now()}
    if reason:
        meta["reason"] = reason
    if undoes is not None:
        meta["undoes"] = int(undoes)
    st = state.copy()
    out = []
    for kind, pay in evs:
        err = apply_event(st, kind, pay)
        if err is not None:
            raise SchemaOpError(err, "refused")
        out.append({"kind": kind, "actor": actor, "payload": {**pay, **meta}})
    return out


# ── impact ──────────────────────────────────────────────────────────────────────────────────

def _decode(v):
    if isinstance(v, (str, bytes, bytearray)):
        try:
            return json.loads(v)
        except ValueError:
            return {}
    return v or {}


def _display(row) -> str:
    props = _decode(row.get("properties"))
    return str(props.get("name") or props.get("title") or row.get("natural_key")
               or row.get("entity_id"))


def _entities_of_type(log, etype) -> List[Dict[str, Any]]:
    rows = log.query("SELECT entity_id, entity_type, natural_key, properties FROM entity "
                     "WHERE entity_type=%s ORDER BY entity_id", (etype,))
    for r in rows:
        r["properties"] = _decode(r.get("properties"))
    return rows


def _count_edges_touching(log, ids) -> int:
    return len(_edges_touching(log, ids))


def _edges_touching(log, ids) -> set:
    ids = list(ids)
    seen = set()
    if not ids:
        return seen
    for i in range(0, len(ids), 400):
        batch = ids[i:i + 400]
        marks = ",".join(["%s"] * len(batch))
        for r in log.query(
                f"SELECT rel_key, from_entity_id, to_entity_id FROM relationship WHERE "
                f"from_entity_id IN ({marks}) OR to_entity_id IN ({marks})",
                tuple(batch) + tuple(batch)):
            seen.add((r["rel_key"], r["from_entity_id"], r["to_entity_id"]))
    return seen


def _count_evidence_for_ids(log, ids) -> int:
    return len(_evidence_for_ids(log, ids))


def _evidence_for_ids(log, ids) -> set:
    ids = list(ids)
    seen = set()
    for i in range(0, len(ids), 300):
        batch = ids[i:i + 300]
        marks = ",".join(["%s"] * len(batch))
        for r in log.query(
                f"SELECT evidence_id FROM assertion_evidence WHERE entity_id IN ({marks}) "
                f"OR from_entity_id IN ({marks}) OR to_entity_id IN ({marks})",
                tuple(batch) * 3):
            seen.add(r["evidence_id"])
    return seen


def _proposals_matching(log, pred) -> Dict[str, Any]:
    out: Dict[str, Any] = {"total": 0, "pending": 0, "keys": set()}
    for r in log.query("SELECT proposal_id, status, change FROM proposal"):
        ch = _decode(r.get("change"))
        if isinstance(ch, dict) and pred(ch):
            out["total"] += 1
            out["keys"].add((r.get("proposal_id"), r.get("status")))
            if r.get("status") == "pending":
                out["pending"] += 1
    return out


def _mentions_type(t):
    def pred(ch):
        return t in (ch.get("entity_type"), ch.get("from_type"), ch.get("to_type"))
    return pred


def impact(log, state: SchemaState, op: str, params: Dict[str, Any]) -> Dict[str, Any]:
    """What `op` touches, counted against the CURRENT materialized state. The numbers are the
    ones the change will produce (see tests/test_schema_ops.py: preview == actual)."""
    return _impact_and_basis(log, state, op, params)[0]


def _impact_and_basis(log, state: SchemaState, op: str, params: Dict[str, Any]):
    """`(impact, basis)`. The BASIS is the exact set of rows the reported impact was computed
    from — the ids (and, where the impact depends on them, the values/statuses) of the touched
    entities, edges, evidence and proposals. The preview fingerprint hashes it, so an append that
    cannot change the impact (a background lane writing about some other type) leaves the preview
    valid, while one that would (a new entity of the type being renamed) stales it."""
    basis: Dict[str, Any] = {}
    p = dict(params or {})
    out: Dict[str, Any] = {"entities": 0, "edges": 0, "properties": 0, "proposals": 0,
                           "proposals_pending": 0, "evidence": 0, "samples": []}
    warnings: List[str] = []
    if op in ("rename_type", "retire_type", "restore_type"):
        t = p.get("from") if op == "rename_type" else p.get("type")
        ents = _entities_of_type(log, t)
        ids = [e["entity_id"] for e in ents]
        edges, evid = _edges_touching(log, ids), _evidence_for_ids(log, ids)
        out["entities"] = len(ents)
        out["edges"] = len(edges)
        out["evidence"] = len(evid)
        pr = _proposals_matching(log, _mentions_type(t))
        out["proposals"], out["proposals_pending"] = pr["total"], pr["pending"]
        basis.update(entities=ids, edges=sorted(edges), evidence=sorted(evid),
                     proposals=sorted(pr["keys"], key=str))
        out["relationship_types"] = sorted(
            r["key"] for r in (state.spec or {}).get("relationships") or []
            if t in (r.get("from"), r.get("to")))
        out["samples"] = [_display(e) for e in ents[:5]]
        if op == "retire_type" and pr["pending"]:
            warnings.append(f"{pr['pending']} pending proposal(s) name {t!r}; they cannot be "
                            f"accepted while it is retired (restore it first)")
        if op == "rename_type":
            qs = [q.get("id") for q in (state.spec or {}).get("queries") or []
                  if any(isinstance(s, dict) and s.get("type") == t for s in q.get("match") or [])]
            if qs:
                warnings.append(f"named queries rewritten to the new name: {sorted(qs)}")
    elif op == "rename_property":
        t, prop = p.get("type"), p.get("from")
        if p.get("on") == "relationship":
            rows = log.query("SELECT rel_key, from_entity_id, to_entity_id, properties FROM "
                             "relationship WHERE rel_key=%s", (t,))
            hits = [r for r in rows if prop in _decode(r.get("properties"))]
            out["edges"] = out["properties"] = len(hits)
            basis["edges"] = sorted((r["rel_key"], r["from_entity_id"], r["to_entity_id"])
                                    for r in hits)
        else:
            ents = [e for e in _entities_of_type(log, t) if prop in e["properties"]]
            out["entities"] = out["properties"] = len(ents)
            out["samples"] = [{"entity": _display(e), "value": e["properties"][prop]}
                              for e in ents[:5]]
            basis["entities"] = [e["entity_id"] for e in ents]
        pr = _proposals_matching(
            log, lambda ch: (ch.get("entity_type") == t or ch.get("rel_key") == t)
            and (prop in (ch.get("properties") or {}) or ch.get("property") == prop))
        out["proposals"], out["proposals_pending"] = pr["total"], pr["pending"]
        basis["proposals"] = sorted(pr["keys"], key=str)
    elif op == "retype_property":
        from .schema_log import coerce_value
        t, prop = p.get("type"), p.get("property")
        to_type, rule = p.get("to_type"), p.get("coercion") or "strict"
        ents = [e for e in _entities_of_type(log, t) if prop in e["properties"]]
        out["entities"] = out["properties"] = len(ents)
        failing_now = [e for e in ents if not coerce_value(e["properties"][prop], to_type, rule)[0]]
        out["entities_with_failing_current_value"] = len(failing_now)
        # Quarantine is per EVENT (every historical value the rule refuses is kept), so count it
        # the way materialization will: over the translated log, per entity event of the type.
        quarantined, samples, qev = 0, [], []
        for ev in log._translated_events():
            if ev["kind"] != "entity" or ev.get("entity_type") != t:
                continue
            props = (ev.get("payload") or {}).get("properties") or {}
            if prop in props and not coerce_value(props[prop], to_type, rule)[0]:
                quarantined += 1
                qev.append(ev.get("event_id"))
                if len(samples) < 5:
                    samples.append(props[prop])
        out["values_quarantined"] = quarantined
        out["samples"] = [{"entity": _display(e), "value": e["properties"][prop],
                           "coerces": coerce_value(e["properties"][prop], to_type, rule)[0]}
                          for e in ents[:5]]
        out["quarantine_samples"] = samples
        basis.update(entities=[(e["entity_id"], json.dumps(e["properties"][prop], sort_keys=True,
                                                           default=str)) for e in ents],
                     quarantined_events=qev)
        if quarantined:
            warnings.append(f"{quarantined} value(s) do not coerce to {to_type} under the "
                            f"{rule!r} rule; they will be QUARANTINED (kept raw and flagged, not "
                            f"dropped) — try coercion='lenient' or fix them first")
    elif op == "rename_relationship":
        k = p.get("from")
        erows = log.query("SELECT from_entity_id, to_entity_id FROM relationship "
                          "WHERE rel_key=%s", (k,))
        out["edges"] = len(erows)
        pr = _proposals_matching(log, lambda ch: ch.get("rel_key") == k)
        out["proposals"], out["proposals_pending"] = pr["total"], pr["pending"]
        basis.update(edges=sorted((r["from_entity_id"], r["to_entity_id"]) for r in erows),
                     proposals=sorted(pr["keys"], key=str))
    elif op == "retarget_relationship":
        k = p.get("key")
        cur = state.relationship(k) or {}
        ft, tt = p.get("from_type") or cur.get("from"), p.get("to_type") or cur.get("to")
        rows = log.query(
            "SELECT r.from_entity_id, r.to_entity_id, f.entity_type AS ft, t.entity_type AS tt "
            "FROM relationship r LEFT JOIN entity f ON f.entity_id = r.from_entity_id "
            "LEFT JOIN entity t ON t.entity_id = r.to_entity_id WHERE r.rel_key=%s", (k,))
        out["edges"] = len(rows)
        bad = [r for r in rows if r.get("ft") != ft or r.get("tt") != tt]
        out["nonconforming_edges"] = len(bad)
        basis["edges"] = sorted((r["from_entity_id"], r["to_entity_id"], r.get("ft"), r.get("tt"))
                                for r in rows)
        if bad:
            warnings.append(f"{len(bad)} existing {k!r} edge(s) do not match {ft}->{tt}; they "
                            f"are KEPT (data is never dropped) but new writes must match")
    elif op == "set_topology":
        from .topology import Topology
        new = Topology.model_validate(p.get("spec"))
        cur = {e["key"] for e in (state.spec or {}).get("entities") or []}
        nxt = {e.key for e in new.entities}
        out["types_added"] = sorted(nxt - cur)
        out["types_removed"] = sorted(cur - nxt)
        if cur - nxt:
            warnings.append(f"types dropped from the schema keep their data (it still "
                            f"materializes, undeclared): {sorted(cur - nxt)}")
    return {"impact": out, "warnings": warnings}, basis


def fingerprint(log, state: SchemaState, op: str, params: Dict[str, Any], basis=None) -> str:
    """Binds a preview to WHAT ITS IMPACT DEPENDS ON — the op, the effective schema (every schema
    event, via the fold), and the impact basis (the touched rows; see `_impact_and_basis`) — and
    NOT to the log head.

    ⚠️ IT USED TO BE THE HEAD EVENT ID, and with the local model on that made apply impossible:
    the background lanes (conductor fill/veto/adjudication, auto-schema, autonomy sweeps) append
    continuously, so every preview was stale by the time a person pressed Apply (409 forever).
    An append about some other type cannot change what a rename of `technology` touches, so it
    no longer stales the preview; a new `technology` entity, a new edge to one, a proposal naming
    it, or any schema change still does."""
    if basis is None:
        basis = _impact_and_basis(log, state, op, params or {})[1]
    blob = json.dumps({"op": op, "params": params or {}, "basis": basis,
                       "schema": spec_hash(state.topology()) if state.spec else ""},
                      sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def preview(log, op: str, params: Optional[Dict[str, Any]] = None, *, actor: str = "preview",
            gate: bool = True) -> Dict[str, Any]:
    """DRY RUN: what `op` would change, and a fingerprint to hand back to `apply`. Mutates
    nothing. Gated like `apply` (a preview is the admin verb's surface) unless `gate=False`, which
    only the proposal path uses to attach a preview to a `schema_change` proposal."""
    if gate:
        _gate()
    state = state_of(log)
    try:
        events = plan(state, op, params, actor)
        imp, basis = _impact_and_basis(log, state, op, params or {})
    except SchemaOpError as e:
        return {"error": str(e), "code": e.code, "op": op}
    from .schema_log import describe_change
    return {"op": op, "params": params or {}, "dry_run": True,
            "changes": [describe_change(e["kind"], e["payload"]) for e in events],
            **imp, "preview_fingerprint": fingerprint(log, state, op, params or {}, basis)}


def _open_backend(r):
    from .backends.factory import make_backend
    from .topology import load_topology
    return make_backend(load_topology(r.topology_path), backend=r.backend, data_dir=r.data_dir,
                        topology_path=r.topology_path)


def apply(r, op: str, params: Optional[Dict[str, Any]] = None, *,
          preview_fingerprint: Optional[str] = None, actor: Optional[str] = None,
          embedder=None, reason: Optional[str] = None,
          undoes: Optional[int] = None) -> Dict[str, Any]:
    """Append the change event(s) for `op`, rewrite the topology.yaml cache from the fold, and
    rebuild every projection from the log under the new schema. Returns a plain dict; an EXPECTED
    refusal is `{"error", "code"}` with nothing mutated.

    `preview_fingerprint` (strongly recommended — the REST route requires it): refused with
    `stale_preview` if the log moved since that preview was computed."""
    _gate()
    from .profile import graph_in_use, read_migration
    params = dict(params or {})
    if not r.root:
        return {"error": "schema changes require a named memory (an ad-hoc env target has no "
                         "on-disk topology)", "code": "no_root"}
    mig = read_migration(r.root)
    if mig and mig.get("status") == "migrating":
        return {"error": f"a {mig.get('kind') or 'schema'} migration did not finish; re-run it "
                         f"first", "code": "migration_in_progress"}
    if graph_in_use(r):
        return {"error": f"the {r.name!r} memory is in use by another running CanonGraph process "
                         f"(it would keep validating writes against the OLD schema); stop it, "
                         f"then re-run", "code": "graph_in_use"}
    actor = actor or configured_actor(r.meta) or "user"
    from .backends.sqlite_graph_store import SqliteGraphStore, vec_store_path
    from .embed import make_embedder
    from .project import Projector
    from .embed_migrate import preferred_name as _preferred_embedder
    embedder = embedder or make_embedder(_preferred_embedder(r))
    log, graph = _open_backend(r)
    cache = None
    ids: List[int] = []
    defer = _defer_rebuild()
    try:
        with _section(log):
            # ATOMIC with respect to every other writer — the local model's background lanes
            # included, which write through the SERVER's own store (a different handle, so this
            # handle's RLock alone would not exclude them). `exclusive()` holds SQLite's write
            # lock (BEGIN IMMEDIATE) across the fingerprint recheck, the plan AND the append: no
            # append can land between "the impact is still what you confirmed" and the change.
            with log.exclusive():
                state = state_of(log)
                try:
                    events = plan(state, op, params, actor, reason=reason, undoes=undoes)
                    imp, basis = _impact_and_basis(log, state, op, params)
                except SchemaOpError as e:
                    return {"error": str(e), "code": e.code, "op": op}
                if preview_fingerprint and preview_fingerprint != fingerprint(
                        log, state, op, params, basis):
                    return {"error": "what this change touches has changed since the preview — "
                                     "preview again and confirm the new counts",
                            "code": "stale_preview"}
                before = state.topology()
                if before is not None:
                    # Mark the file as OUR cache of the current schema before the log moves: a
                    # crash between the append and the rewrite below then reads as "stale cache"
                    # on the next open (rewritten from the log) rather than as a hand edit (which
                    # would be adopted and silently revert this change).
                    stamp_cache_header(r.topology_path, before)
                ids = log.append_events(events)
            new_topo = state_of(log).topology()
            write_topology_cache(r.topology_path, new_topo)
            log.bind_topology(new_topo)
            graph.close()
            graph = SqliteGraphStore(new_topo, log, vec_store_path(r.data_dir))
            if r.data_dir:
                from .embed_cache import EmbedCache
                cache = EmbedCache(os.path.join(r.data_dir, "embed_cache.sqlite"),
                                   embedder.identity_string())
            if not defer:
                Projector(log, graph, new_topo, embedder=embedder,
                          embed_cache=cache).rebuild_from_log(floor=_demote_floor_for(r))
            # (cg77: in a request the schema events are in the log and force a full replay; the
            # background catch-up rebuilds under the new topology once the engine's handles are
            # reset -- `server._schema_apply_sync`)
        return {"applied": True, "op": op, "params": params, "change_ids": ids, **imp,
                "fingerprint": spec_hash(new_topo)}
    except Exception as e:
        if ids:
            _mark_projection_stale(log)
        return {"error": str(e), "code": "apply_failed", "change_ids": ids}
    finally:
        for h in (cache, graph, log):
            try:
                if h is not None:
                    h.close()
            except Exception:
                pass


# ── undo ────────────────────────────────────────────────────────────────────────────────────

def _schema_event(log, change_id) -> Dict[str, Any]:
    rows = log.query("SELECT event_id, kind, payload FROM event_log WHERE event_id=%s",
                     (int(change_id),))
    if not rows or rows[0]["kind"] not in SCHEMA_KINDS:
        raise SchemaOpError(f"change {change_id!r} is not a schema change", "not_found")
    ev = rows[0]
    ev["payload"] = _decode(ev["payload"])
    return ev


def inverse(log, change_id) -> tuple:
    """`(op, params)` that undoes schema change `change_id` — its INVERSE, appended as a new
    event (history is never rewritten). Names recorded in the event are mapped to their CURRENT
    names through the lineage (a retype recorded as `system.cost` is undone on `technology.cost`
    if the type has since been renamed back). Raises SchemaOpError(code='not_undoable') for an
    additive property/relationship add (nothing to take back without deleting data)."""
    from .schema_log import ReplayPlan
    ev = _schema_event(log, change_id)
    k, p = ev["kind"], ev["payload"]
    cid = int(change_id)
    plan = ReplayPlan(read_schema_events(log))
    before, after = plan._segment(cid), plan._segment(cid + 1)

    def T(name, seg=after):
        return plan.type_name(name, seg)

    def R(key, seg=after):
        return plan.rel_name(key, seg)

    def P(owner, prop, on_rel=False, seg=after):
        lineage = ("r", seg[1].get(owner, owner)) if on_rel else ("e", seg[0].get(owner, owner))
        return next(iter(plan._props({prop: None}, lineage, seg)))

    if k == "type_added":
        return "retire_type", {"type": T((p.get("def") or {}).get("key"))}
    if k == "type_renamed":
        out = {"from": T(p["to"]), "to": p["from"]}
        if p.get("prev_label"):
            out["label"] = p["prev_label"]
        return "rename_type", out
    if k == "type_retired":
        return "restore_type", {"type": T(p["type"])}
    if k == "type_restored":
        return "retire_type", {"type": T(p["type"])}
    if k == "type_described":
        if p.get("type"):
            return "describe", {"type": T(p["type"]), "description": p.get("prev_description") or ""}
        return "describe", {"rel": R(p.get("rel")), "description": p.get("prev_description") or ""}
    if k == "property_renamed":
        on_rel = bool(p.get("on_relationship"))
        owner = R(p["type"]) if on_rel else T(p["type"])
        out = {"type": owner, "from": P(p["type"], p["to"], on_rel), "to": p["from"]}
        if on_rel:
            out["on"] = "relationship"
        return "rename_property", out
    if k == "property_retyped":
        return "retype_property", {"type": T(p["type"]), "property": P(p["type"], p["property"]),
                                   "to_type": p.get("from_type") or "STRING",
                                   "coercion": p.get("prev_coercion") or "strict",
                                   "restore_coercion": p.get("prev_coercion")}
    if k == "relationship_renamed":
        out = {"from": R(p["to"]), "to": p["from"]}
        if p.get("prev_rel_type"):
            out["rel_type"] = p["prev_rel_type"]
        return "rename_relationship", out
    if k == "relationship_retargeted":
        return "retarget_relationship", {"key": R(p["key"]),
                                         "from_type": T(p.get("prev_from"), before),
                                         "to_type": T(p.get("prev_to"), before)}
    if k == "topology_set":
        prior = [e for e in read_schema_events(log) if int(e["event_id"]) < cid]
        from .schema_log import fold
        base = fold(prior)
        if base.spec is None:
            raise SchemaOpError("the first topology_set of a memory is its baseline and cannot "
                                "be undone", "not_undoable")
        return "set_topology", {"spec": spec_of(base.topology())}
    raise SchemaOpError(f"a {k} is additive and cannot be undone without deleting data; retire "
                        f"the type instead", "not_undoable")


def preview_undo(log, change_id, *, gate: bool = True) -> Dict[str, Any]:
    if gate:
        _gate()
    try:
        op, params = inverse(log, change_id)
    except SchemaOpError as e:
        return {"error": str(e), "code": e.code}
    out = preview(log, op, params, gate=False)
    out["undoes"] = int(change_id)
    return out


def undo(r, change_id, *, preview_fingerprint: Optional[str] = None,
         actor: Optional[str] = None, embedder=None) -> Dict[str, Any]:
    """Append the inverse of schema change `change_id` (see `inverse`) through `apply` — the same
    gates, the same fingerprint check, the same rebuild."""
    _gate()
    log, graph = _open_backend(r)
    try:
        op, params = inverse(log, change_id)
    except SchemaOpError as e:
        return {"error": str(e), "code": e.code}
    finally:
        graph.close()
        log.close()
    out = apply(r, op, params, preview_fingerprint=preview_fingerprint, actor=actor,
                embedder=embedder, reason=f"undo of change {int(change_id)}",
                undoes=int(change_id))
    out["undoes"] = int(change_id)
    return out


# ══════════════════════════════════════════════════════════════════════════════════════════════
# Read views
# ══════════════════════════════════════════════════════════════════════════════════════════════

def history(log, limit: int = 200) -> List[Dict[str, Any]]:
    """Every schema change, NEWEST first: change_id (the event id — what `undo` takes), kind,
    summary, actor, time, whether it applied, and which change it undoes."""
    return list(reversed(state_of(log).history))[:max(1, int(limit))]


def view(log, topology=None, history_limit: int = 50) -> Dict[str, Any]:
    """The effective schema WITH counts: per type (entities, per property value counts,
    quarantined values), per relationship (edges), retired flags, descriptions, lineage ids, and
    the recent change history."""
    state = state_of(log)
    topo = state.topology() or topology
    if topo is None:
        return {"types": [], "relationships": [], "history": []}
    ent_counts = {r["entity_type"]: int(r["n"]) for r in log.query(
        "SELECT entity_type, COUNT(*) AS n FROM entity GROUP BY entity_type")}
    rel_counts = {r["rel_key"]: int(r["n"]) for r in log.query(
        "SELECT rel_key, COUNT(*) AS n FROM relationship GROUP BY rel_key")}
    prop_counts: Dict[str, Dict[str, int]] = {}
    for r in log.query("SELECT entity_type, properties FROM entity"):
        pc = prop_counts.setdefault(r["entity_type"], {})
        for k in _decode(r.get("properties")):
            pc[k] = pc.get(k, 0) + 1
    quarantine: Dict[tuple, int] = {}
    for q in log.quarantined_values():
        key = (q.get("entity_type"), q.get("property"))
        quarantine[key] = quarantine.get(key, 0) + 1
    types = []
    for e in topo.entities:
        pc = prop_counts.get(e.key, {})
        props = []
        for name in list(dict.fromkeys(list(e.properties) + list(e.resolution_keys))):
            item = {"name": name, "type": e.property_types.get(name, "STRING"),
                    "count": pc.get(name, 0), "identity": name in e.resolution_keys}
            if name in e.coercions:
                item["coercion"] = e.coercions[name]
            if quarantine.get((e.key, name)):
                item["quarantined"] = quarantine[(e.key, name)]
            props.append(item)
        types.append({"key": e.key, "label": e.label, "description": e.description,
                      "retired": e.retired, "type_id": e.lineage_id(),
                      "resolution_keys": list(e.resolution_keys),
                      "count": ent_counts.get(e.key, 0), "properties": props})
    rels = [{"key": r.key, "from": r.from_, "to": r.to, "rel_type": r.rel_type,
             "description": r.description, "properties": list(r.properties),
             "count": rel_counts.get(r.key, 0),
             "touches_retired": bool({r.from_, r.to} & topo.retired_types())}
            for r in topo.relationships]
    return {"vertical": topo.vertical, "fingerprint": spec_hash(topo),
            "head_event_id": log.head_event_id(), "types": types, "relationships": rels,
            "retired_types": sorted(topo.retired_types()),
            "history": list(reversed(state.history))[:history_limit]}


# ══════════════════════════════════════════════════════════════════════════════════════════════
# Schema-change PROPOSALS — the seam GLiNER2-grounded induction and the local model use
# ══════════════════════════════════════════════════════════════════════════════════════════════

def proposal_change(op: str, params: Dict[str, Any], preview_result: Optional[Dict] = None,
                    grounding: Optional[Dict] = None) -> Dict[str, Any]:
    """The `change` of a `schema_change` proposal. Content-addressed over (op, params) ONLY
    (proposals.new_proposal_id strips `preview`/`grounding`), so proposing the same op twice is one
    proposal even as the counts move."""
    change: Dict[str, Any] = {"kind": "schema_change", "op": op, "params": dict(params or {})}
    if preview_result and not preview_result.get("error"):
        change["preview"] = {"impact": preview_result.get("impact"),
                             "warnings": preview_result.get("warnings") or [],
                             "changes": preview_result.get("changes") or []}
    if grounding:
        change["grounding"] = grounding
    return change


def induction_changes(candidates, spotted) -> List[Dict[str, Any]]:
    """Candidate entity types (from a model reading sampled chunks) -> `schema_change` proposal
    changes, each carrying its GROUNDING: how many spans the memory's own extractor attested for
    it over the same sample (topology_induction.ground_candidates). Nothing is dropped — a type
    with zero support is shown with zero support, and the human decides."""
    from .topology_induction import ground_candidates
    out = []
    for c in ground_candidates(candidates, spotted or {}):
        key = c.get("key")
        if not key:
            continue
        params = {"type": key, "properties": list(c.get("properties") or ["name"])}
        if c.get("description"):
            params["description"] = c["description"]
        if c.get("label"):
            params["label"] = c["label"]
        grounding = {f: c[f] for f in ("support", "distinct_surfaces", "examples", "attested")}
        out.append(proposal_change("add_type", params, grounding=grounding))
    return out
