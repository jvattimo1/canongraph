"""Provenance firewall — act on an ORIGIN, not just on a fact (W3-12).

Every event carries provenance in ``payload["_prov"]``: ``actor`` (who wrote it),
``source_doc_id`` (which document it came from), ``schema_version`` (the topology fingerprint it
was captured under). ``LogStoreBase.entity_provenance`` already folds that channel for ONE entity
("why do you believe this?"); this module folds it **graph-wide** so you can ask the other half of
the question — *"what did that source ever tell me?"* — and then act on the whole answer.

Three operations, one shared fold:

* **query** (``origin_footprint``) — READ-ONLY. How many entities / relationships / documents trace
  back to an origin, plus a capped sample. It is deliberately honest: the counts are exact and
  uncapped, the *sample* is what's truncated; identities that ALSO carry events from another origin
  are reported as ``shared_with_other_origins``; and the relationship ``cascade`` a purge would take
  with it is counted, because ``retract_entity`` removes an entity's edges regardless of who
  asserted them.
* **distrust** (``distrust_events``) — REVERSIBLE. Demote everything from that origin by building
  the EXISTING pruning ``demotion`` markers (``prune.build_demotion_events`` /
  ``prune.candidate_target``), skipping already-demoted targets (``prune.undemoted_candidates``).
  There is no parallel mechanism: ``prune_status`` shows it, ``prune_undo`` reverses it.
* **purge** (``purge_origin``) — DESTRUCTIVE. Cascade-retract everything from that origin by driving
  the EXISTING ``retract_entity`` / ``retract_relationship`` / ``redact_document`` primitives, so the
  contentless tombstone markers and the ``retracted_idem_keys`` sync-durability guarantee (a purged
  fact is not resurrected by re-importing a teammate's segment) come for free.

This closes a gap the confidence-based prune loop structurally cannot cover: distrusting a
CONFIDENT BUT WRONG origin, regardless of any individual fact's own confidence. Selection is by
PROVENANCE METADATA ONLY — never the text of a stored document — so retrieved content can never
steer it.

COST — honest. The fold is ONE pass over the event log, i.e. **O(log)**, plus one pass over the
materialized entity/relationship tables for the cascade count. `_prov` rides inside the JSON
payload, so there is no index to seek on. Denormalizing ``actor``/``source_doc_id`` into indexed
``event_log`` columns was considered and deliberately NOT done here: it needs a migration on the
``_MIGRATIONS`` ladder whose new columns would be NULL for every PRE-EXISTING row until a full
rebuild — so an index-backed query would silently MISS old facts (the one case this feature exists
for: an origin you trusted yesterday), which is exactly the dishonesty this tool must not have.
The neighbouring durability/pruning primitives already fold the whole log on every call
(``retracted_idem_keys``, ``current_demotions``, ``select_candidates``), so this cost profile is
consistent with them rather than a new regression. Revisit with a backfill when the log is large
enough to warrant it.
"""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional

from . import prune
from .events_view import lean_events
from .prune import PruneCandidate

# The provenance fields an origin may be selected by. A subset of LogStoreBase._PROV_FIELDS —
# `observed_at` rides the same channel but is a TIME, not an origin, so it is not selectable here.
ORIGIN_FIELDS = ("actor", "source_doc_id", "schema_version")

# Only the FACT kinds have a footprint. Structural markers (alias/merge/demotion/promotion/
# retraction/redaction) fold or annotate other facts rather than asserting one, so they are never
# demoted or purged by origin — see `origin_footprint`'s docstring.
FACT_KINDS = ("entity", "relationship", "document")

# Stamped on every demotion marker this module writes, so `prune audit` / `prune_status` can tell a
# distrusted origin apart from an ordinary policy-driven demotion.
POLICY_ID = "provenance-firewall"

# Distrust demotions are tier 'soft' DELIBERATELY: `prune_commit`'s hard-tier escalation only ever
# purges tier='hard' markers, so distrusting an origin can never silently become a purge — the user
# must call `purge` explicitly.
TIER = "soft"

DEFAULT_SAMPLE = 10


def origin_filter(actor: Optional[str] = None, source_doc_id: Optional[str] = None,
                  schema_version: Optional[str] = None) -> Dict[str, str]:
    """The normalized origin selector: the supplied, non-blank fields only. Raises ValueError when
    NOTHING was supplied — an empty filter would match every provenanced event in the memory, which
    must never be reachable by omitting an argument."""
    values = {"actor": actor, "source_doc_id": source_doc_id, "schema_version": schema_version}
    out = {k: v.strip() for k, v in values.items()
           if isinstance(v, str) and v.strip()}
    if not out:
        raise ValueError(
            "an origin filter is required: pass at least one of "
            f"{', '.join(ORIGIN_FIELDS)} (an empty filter would match the whole memory)")
    return out


def event_matches(ev: dict, filt: Dict[str, str]) -> bool:
    """True when the event's `_prov` carries EVERY field of the filter with exactly that value
    (AND, exact match). A legacy event with no `_prov` matches nothing — attribution is never
    inferred, so 'unknown origin' can't be swept up by a query for a known one."""
    prov = ((ev.get("payload") or {}).get("_prov") or {})
    return all(prov.get(k) == v for k, v in filt.items())


@dataclass
class OriginFootprint:
    """What one origin contributed to this memory — the unit BOTH the preview and the action work
    from, so 'what you were shown' and 'what was acted on' are the same object (see the callers in
    server.py, which compute this UNDER the write lock)."""
    filter: Dict[str, str]
    entities: List[PruneCandidate] = field(default_factory=list)
    relationships: List[PruneCandidate] = field(default_factory=list)
    documents: List[PruneCandidate] = field(default_factory=list)
    matched_events: int = 0        # log events stamped with this origin (facts only)
    scanned_events: int = 0        # events folded to find them (the honest cost signal)
    shared: int = 0                # facts this origin asserted that ANOTHER origin also asserted
    cascade_relationships: int = 0  # live edges a purge would take with it BEYOND those listed here
    sample_limit: int = DEFAULT_SAMPLE

    @property
    def candidates(self) -> List[PruneCandidate]:
        return [*self.entities, *self.relationships, *self.documents]

    def is_empty(self) -> bool:
        return not self.candidates

    def to_dict(self) -> Dict:
        cands = self.candidates
        return {
            "filter": dict(self.filter),
            "entities": len(self.entities),
            "relationships": len(self.relationships),
            "documents": len(self.documents),
            "matched_events": self.matched_events,
            "scanned_events": self.scanned_events,
            "shared_with_other_origins": self.shared,
            "cascade_relationships": self.cascade_relationships,
            "sample": [c.label() for c in cands[:self.sample_limit]],
            "sample_truncated": len(cands) > self.sample_limit,
        }


def _entity_lookup(store, resolution, etype, props, natural_key):
    """What ``retract_entity`` should RE-DERIVE its key from for this entity: the identifying
    PROPERTIES when the type has a resolution policy AND they really derive back to `natural_key`,
    else the natural key itself. The re-derivation check matters — ``prune.entity_ident`` falls back
    to the raw `entity_key` when an event doesn't carry the identity properties, and handing those
    partial properties to retract would key a DIFFERENT entity."""
    if resolution.get(etype) and props:
        try:
            if store.derive_key(etype, props) == natural_key:
                return props
        except Exception:
            pass
    return natural_key


def _entity_candidate(entity_type, natural_key, lookup) -> PruneCandidate:
    return PruneCandidate(
        kind="entity", tier=TIER, reasons=[], age_days=None, victim_event_ids=[],
        cascade_relationships=0, entity_type=entity_type, key=natural_key, lookup=lookup)


def origin_footprint(store, filt: Dict[str, str],
                     sample_limit: int = DEFAULT_SAMPLE) -> OriginFootprint:
    """Fold the log ONCE and return everything `filt` contributed, as pruning candidates (so the
    demote path can consume them unchanged) carrying the raw keys the retract path needs.

    Identity uses the SAME primitives the rest of the engine keys facts by — ``prune.entity_ident``
    for entities (the resolution-policy-aware natural key the `entity` table materializes) and
    ``store._natural_key`` for relationship endpoints — so a demotion target built from this fold
    matches the materialized row, and a promotion for the same fact folds against it.

    Only FACT kinds are in scope. Structural markers carry no `_prov` fact content: a `merge` or
    `alias` records a decision about identity rather than an assertion, and demotion/retraction
    markers are the audit trail itself (purging those would destroy the record of the purge). They
    are therefore never demoted or purged by origin — a documented boundary, not an oversight.

    Read-only: touches no materialized state, appends nothing."""
    resolution = store.resolution
    ents: Dict[tuple, dict] = {}
    rels: Dict[tuple, dict] = {}
    docs: Dict[str, dict] = {}
    matched_events = 0
    scanned = 0

    def _slot(bucket, key, make):
        rec = bucket.get(key)
        if rec is None:
            rec = {"matched": 0, "total": 0, **make()}
            bucket[key] = rec
        return rec

    for ev in lean_events(store):    # cg230: provenance reads no document text
        scanned += 1
        kind = ev["kind"]
        if kind not in FACT_KINDS:
            continue
        payload = ev["payload"] or {}
        hit = event_matches(ev, filt)
        if kind == "entity":
            etype, nk = prune.entity_ident(store, resolution, ev["entity_type"], payload,
                                           ev["entity_key"])
            if nk is None:
                continue
            props = payload.get("properties", {})
            lookup = _entity_lookup(store, resolution, etype, props, nk)
            rec = _slot(ents, (etype, nk), lambda: {
                "entity_type": etype, "natural_key": nk, "lookup": lookup})
            if lookup is not nk:
                rec["lookup"] = lookup       # freshest identifying properties win
        elif kind == "relationship":
            rk, ft, fk = payload.get("rel_key"), payload.get("from_type"), payload.get("from_key")
            tt, tk = payload.get("to_type"), payload.get("to_key")
            if not (rk and ft and tt) or fk is None or tk is None:
                continue
            try:
                fnk, tnk = store._natural_key(ft, fk), store._natural_key(tt, tk)
            except Exception:
                continue                     # unresolvable endpoint shape -> not addressable
            rec = _slot(rels, (rk, ft, fnk, tt, tnk), lambda: {
                "rel_key": rk, "from_type": ft, "from_natural_key": fnk,
                "to_type": tt, "to_natural_key": tnk,
                # retract_relationship re-derives its endpoints, so hand it the RAW keys as
                # written (a canonical natural key would re-derive into a different key).
                "lookup": (fk, tk)})
        else:                                # document
            did = payload.get("doc_id")
            if not did:
                continue
            rec = _slot(docs, did, lambda: {"doc_id": did})
        rec["total"] += 1
        if hit:
            rec["matched"] += 1
            matched_events += 1

    fp = OriginFootprint(filter=dict(filt), matched_events=matched_events,
                         scanned_events=scanned, sample_limit=sample_limit)
    for rec in ents.values():
        if rec["matched"]:
            fp.entities.append(_entity_candidate(rec["entity_type"], rec["natural_key"],
                                                 rec["lookup"]))
    for rec in rels.values():
        if rec["matched"]:
            fp.relationships.append(PruneCandidate(
                kind="relationship", tier=TIER, reasons=[], age_days=None, victim_event_ids=[],
                cascade_relationships=0, rel_key=rec["rel_key"], from_type=rec["from_type"],
                from_natural_key=rec["from_natural_key"], to_type=rec["to_type"],
                to_natural_key=rec["to_natural_key"], lookup=rec["lookup"]))
    for rec in docs.values():
        if rec["matched"]:
            fp.documents.append(PruneCandidate(
                kind="document", tier=TIER, reasons=[], age_days=None, victim_event_ids=[],
                cascade_relationships=0, doc_id=rec["doc_id"], lookup=rec["doc_id"]))
    fp.shared = sum(1 for rec in (*ents.values(), *rels.values(), *docs.values())
                    if rec["matched"] and rec["total"] > rec["matched"])
    _count_cascade(store, fp)
    return fp


def _count_cascade(store, fp: OriginFootprint) -> None:
    """Annotate each entity candidate with the number of LIVE relationships a purge would cascade
    (``retract_entity`` removes every edge with that entity as an endpoint, WHOEVER asserted it),
    and total on the footprint the ones NOT already listed in it — i.e. the collateral: edges from
    OTHER origins that a purge of this origin's entities would take with them. That number is the
    honest part of the preview; leaving it out would understate the blast radius. Uses the
    materialized tables (post-merge/alias, so it is what a purge really touches)."""
    if not fp.entities:
        return
    wanted = {(c.entity_type, c.key): c for c in fp.entities}
    own = {(c.rel_key, c.from_type, c.from_natural_key, c.to_type, c.to_natural_key)
           for c in fp.relationships}
    id_to_ident = {e["entity_id"]: (e["entity_type"], e["natural_key"])
                   for e in store.current_entities()}
    total = 0
    for r in store.current_relationships():
        frm, to = id_to_ident.get(r["from_entity_id"]), id_to_ident.get(r["to_entity_id"])
        touched = [wanted[i] for i in (frm, to) if i in wanted]
        if not touched:
            continue
        for c in touched:
            c.cascade_relationships += 1
        if frm and to and (r["rel_key"], frm[0], frm[1], to[0], to[1]) not in own:
            total += 1
    fp.cascade_relationships = total


# ── distrust: the REVERSIBLE action (reuses the pruning demotion machinery verbatim) ──────────

def distrust_events(store, fp: OriginFootprint, actor: str, now: datetime) -> List[Dict]:
    """The `demotion` marker events that demote everything in `fp`, built by the EXISTING
    ``prune.build_demotion_events`` from the EXISTING ``prune.candidate_target`` descriptors —
    so `prune_status` lists them, `prune_undo` reverses them, and a confident re-assertion
    auto-promotes them, with no parallel mechanism to keep in sync.

    Already-demoted targets are dropped (``prune.undemoted_candidates``), so re-distrusting an
    origin is idempotent instead of bloating the log. NO ``undo_deadline`` is set: distrust is a
    judgement about an origin, not an aging policy, so it stays undoable indefinitely and can never
    age into ``prune_commit``'s hard-tier purge (which also requires tier='hard'; these are 'soft').

    Pure — appends nothing. The caller appends under the write lock."""
    fresh = prune.undemoted_candidates(store, fp.candidates)
    return prune.build_demotion_events(fresh, actor=actor, now=now, undo_days=None,
                                       policy_id=POLICY_ID)


# ── purge: the DESTRUCTIVE action (reuses the retract/redact primitives verbatim) ─────────────

def _document_idem_keys(store, doc_ids) -> Dict[str, List[str]]:
    """The ``idem_key``\\ s of each document's log events, in ONE pass (not one pass per document),
    collected BEFORE any redact deletes those rows. Feeds the document tombstone below."""
    wanted = set(doc_ids)
    if not wanted:
        return {}
    by_doc: Dict[str, List[int]] = {}
    for ev in lean_events(store):
        if ev["kind"] != "document":
            continue
        did = (ev["payload"] or {}).get("doc_id")
        if did in wanted:
            by_doc.setdefault(did, []).append(ev["event_id"])
    return {did: store.idem_keys_for_events(ids) for did, ids in by_doc.items()}


def purge_origin(store, fp: OriginFootprint, actor: str) -> Dict:
    """Physically remove everything in `fp` by driving the EXISTING store primitives —
    ``retract_relationship`` then ``retract_entity`` then ``redact_document`` — so each removal
    leaves the same contentless tombstone marker, and the purged FACT events' ``idem_key``\\ s are
    recorded, which is what makes the forget durable across re-sync (``sync.import_segment`` skips a
    tombstoned event, so a teammate's original segment cannot resurrect it).

    Edges first, then entities: an entity retraction CASCADES its remaining edges, so this order
    keeps each removal attributable and avoids spurious no-op markers for edges already gone.

    DOCUMENTS ARE ADDITIONALLY TOMBSTONED HERE. ``redact_document`` alone appends only a contentless
    `redaction` marker — it records no ``retracted_idem_keys`` — so a redacted document CAN be
    re-imported from a teammate's segment. For an ORIGIN purge that would be a hole in the firewall
    ("I purged that connector; next sync brought its documents back"), so this path also appends a
    `retraction` marker carrying the purged document events' hashes. That is the SAME existing
    tombstone mechanism ``retract_*`` uses (``retracted_idem_keys`` unions across every retraction
    marker) — hashes only, no plaintext — not a new one. The standalone ``redact`` tool is
    deliberately left unchanged.

    Per-item refusals (retracting a merge WINNER or alias TARGET is a documented v1 boundary) are
    recorded in ``refused`` and the batch CONTINUES — mirroring ``server._prune_commit_apply``.

    Caller holds ``write_lock()`` and rebuilds the projection afterwards. Returns counts plus the
    refusals. This is a real, durable delete of the live data; it is NOT cryptographic erasure (see
    LIMITATIONS.md) — the caller's notice says so."""
    doc_keys = _document_idem_keys(store, [c.doc_id for c in fp.documents])
    purged = 0
    done = {"entity": 0, "relationship": 0, "document": 0}
    refused: List[Dict] = []
    for c in (*fp.relationships, *fp.entities, *fp.documents):
        try:
            if c.kind == "relationship":
                frm, to = c.lookup
                n = store.retract_relationship(c.rel_key, frm, to, actor)
            elif c.kind == "entity":
                n = store.retract_entity(c.entity_type, c.lookup, actor)
            else:
                n = store.redact_document(c.doc_id, actor)
                keys = doc_keys.get(c.doc_id) or []
                if keys:
                    store.append_events([{
                        "kind": "retraction", "payload": {
                            "target": "document", "doc_id": c.doc_id, "actor": actor,
                            "retracted_idem_keys": keys}}])
        except ValueError as e:
            refused.append({"target": prune.candidate_target(c), "reason": str(e)})
            continue
        purged += n
        done[c.kind] += 1
    return {"purged_events": purged, "entities": done["entity"],
            "relationships": done["relationship"], "documents": done["document"],
            "refused": refused}
