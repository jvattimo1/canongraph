"""Event-kind handler registry — one declaration per kind, shared by BOTH backends.

Before this, adding an event kind meant editing a closed if/elif chain in `_validate_event`
(log_base.py) plus parallel chains in SqliteLogStore.replay and Store.replay, kept in lockstep
by hand. That is fine for 10 kinds and a bug factory for 19: the failure mode is replay
DIVERGENCE, where SQLite and Postgres materialize the same log differently and nothing notices
until a rebuild disagrees with an incremental apply.

A handler declares four things the engine needs to know without inspecting the kind:
  * how to validate a payload of that kind,
  * whether it is a contentless MARKER (carries no fact content, only a target + actor),
  * whether its presence in a batch forces FULL replay instead of incremental materialization,
  * how to MATERIALIZE it (`apply`) — the piece this module didn't unify at first. Validation and
    the full-replay decision were closed here from the start, but each backend still carried its
    own `elif ev["kind"] == "..."` chain in replay()/apply_incremental()/_apply_materialized_event
    — 11 checks per backend, hand-mirrored, in exactly the code where SQLite and Postgres would
    silently diverge on how they materialize the same log. `apply` closes that gap: one callable
    per kind, shared by both backends, holding the DECISION logic (which fields to read, which
    identity-resolution strategy applies); each backend supplies only genuinely dialect-specific
    SQL execution, invoked through a passed-in cursor. `verification` is the one kind that
    legitimately materializes nothing — it's consumed by reading the log directly (prune.py) — so
    its `apply` stays `None`.

The full-replay flag is load-bearing and deliberately explicit: a kind that gets it wrong corrupts
materialized state silently.
"""
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional


@dataclass(frozen=True)
class KindHandler:
    kind: str
    validate: Callable[[Any, str, Any, dict], None]
    is_marker: bool
    forces_full_replay: bool
    materializes: bool
    apply: "Optional[Callable[[Any, Any, dict, dict], None]]" = None


KIND_REGISTRY: Dict[str, KindHandler] = {}


def register(handler: KindHandler) -> None:
    """Register a kind. Re-registering the same kind is a programming error, not a no-op —
    silently replacing a handler is how two subtly different validators end up in one process."""
    if handler.kind in KIND_REGISTRY:
        raise ValueError(f"event kind {handler.kind!r} is already registered")
    KIND_REGISTRY[handler.kind] = handler


def known_kinds() -> frozenset:
    return frozenset(KIND_REGISTRY)


def forces_full_replay(kind: str) -> bool:
    """Whether an event of this `kind`, if present in an incremental batch, forces a full
    replay() instead of incremental apply_incremental() materialization.

    Looked up from KIND_REGISTRY at CALL time — NOT snapshotted into a module-level frozenset
    the way the two backends used to do it. A kind registered from any module other than this
    one, imported after a backend module (and so after that backend's would-be snapshot ran),
    would be silently absent from a frozenset built at import time. That is exactly the
    silent-corruption class this registry exists to prevent, so the check has to stay live.
    Cheap: a single dict lookup, called once per incremental batch (not per event)."""
    handler = KIND_REGISTRY.get(kind)
    return bool(handler and handler.forces_full_replay)


# ---- validators, moved verbatim from log_base.LogStoreBase._validate_event ----------------
#
# Each function takes (store, entity_type, entity_key, payload) — `store` stands in for the
# `self` the original if/elif branch closed over, so every `self.xxx` reference below becomes
# `store.xxx`. The generic `payload must be a dict` guard, which ran unconditionally BEFORE the
# kind dispatch in the original code, stays in log_base._validate_event (it isn't any one
# kind's business) — see log_base.py.


def _validate_pruning_marker(kind: str, payload: dict) -> None:
    # Contentless pruning marker (Fable #20): reversibly demote (or re-promote) a fact from
    # default reads WITHOUT deleting it. Records WHAT (`target`: an {type: entity|
    # relationship|document, ...identity} descriptor) and BY WHOM (`actor`); it carries NO
    # fact content, so validation stops at those two fields. It MAY additionally carry
    # `tier` / `policy_id` / `undo_deadline` / `demoted_idem_keys` (hashes only) — optional
    # metadata that stays privacy-safe and needs no extra validation.
    #
    # `verification` (the human "I vouch for this" up-pole) shares this exact shape and
    # validation deliberately. It is the counterweight to demotion: pruning can only ever
    # LOWER trust on its own, so the only way a human raises it is by appending one of
    # these. It is contentless for the same reason the others are — a target descriptor
    # plus an actor, never the fact's content — which is what lets it apply UNIFORMLY to
    # entities, relationships AND documents. (Re-asserting the fact with `verified=true`
    # cannot: entity properties MERGE on materialization but document `text` REPLACES, so
    # a contentless re-assertion would silently blank a document.) It MAY carry
    # `verified: false` (withdrawing a prior confirmation — latest marker wins, exactly
    # like demotion/promotion) and an optional free-text `note`.
    target = payload.get("target")
    if not isinstance(target, dict) or not target.get("type") or not payload.get("actor"):
        raise ValueError(
            f"{kind} event requires payload.target (an object with a 'type') and payload.actor")
    tt = target["type"]
    if tt not in ("entity", "relationship", "document"):
        raise ValueError(f"{kind} target.type {tt!r} must be entity|relationship|document")


def _validate_demotion(store, entity_type, entity_key, payload) -> None:
    _validate_pruning_marker("demotion", payload)


def _validate_promotion(store, entity_type, entity_key, payload) -> None:
    _validate_pruning_marker("promotion", payload)


def _validate_verification(store, entity_type, entity_key, payload) -> None:
    _validate_pruning_marker("verification", payload)


def _validate_extraction_requested(store, entity_type, entity_key, payload) -> None:
    # Contentless handoff marker: "a human asked an agent to build the graph from THIS document."
    #
    # The engine contains no LLM. `ingest_file` makes text searchable and makes ZERO proposals;
    # turning that text into entities and relationships is a separate pass an agent performs over
    # MCP. Between the drop and the agent's first proposal there was previously NO recorded state
    # at all, so Review and Graph rendered "empty" for a document that was in fact waiting on
    # someone — which reads, correctly, as a broken app. This marker is that missing state.
    #
    # Shaped exactly like the pruning/verification markers and validated the same way: a `target`
    # descriptor plus an `actor`, never any document content. Two tightenings over
    # `_validate_pruning_marker`, because this marker only ever means one thing:
    #   * target.type MUST be "document" — there is nothing to extract FROM an entity or an edge,
    #     so a target of any other type is a caller bug, refused at append rather than folded into
    #     a state nothing will ever read;
    #   * `requested_at` is REQUIRED and lives in the PAYLOAD, not read off the row's `ts`. The
    #     payload is what a replay, an export, and a team-sync import all carry identically; the
    #     `ts` column is the local database's clock at insert time and would give an imported
    #     segment a different answer than the log it came from. Identical bytes must mean the
    #     identical thing, so the timestamp is part of the bytes.
    target = payload.get("target")
    if not isinstance(target, dict) or not payload.get("actor"):
        raise ValueError(
            "extraction_requested event requires payload.target (an object) and payload.actor")
    if target.get("type") != "document":
        raise ValueError(
            f"extraction_requested target.type {target.get('type')!r} must be 'document'")
    if not target.get("doc_id"):
        raise ValueError("extraction_requested target requires a doc_id")
    if not isinstance(payload.get("requested_at"), str) or not payload["requested_at"]:
        raise ValueError("extraction_requested event requires a payload.requested_at string")


def _validate_redaction(store, entity_type, entity_key, payload) -> None:
    # Contentless audit marker (never produced by user ingest — only by
    # redact_document). It records WHAT was redacted (target) and BY WHOM (actor);
    # it must carry NO sensitive content, so validation stops at those two fields.
    if not payload.get("target") or not payload.get("actor"):
        raise ValueError("redaction event requires payload.target and payload.actor")


def _validate_retraction(store, entity_type, entity_key, payload) -> None:
    # Contentless audit marker for FACT-level retraction (never produced by user ingest —
    # only by retract_entity/retract_relationship). Like redaction it records WHAT was
    # retracted (target: 'entity' | 'relationship', plus the identifying key(s)) and BY
    # WHOM (actor), carrying NO non-identity property values — so validation stops at the
    # two mandatory fields. It MAY additionally carry `retracted_idem_keys` (a list of
    # sha256 content-address hashes of the purged events; Fable #17 tombstone) — an OPTIONAL
    # field that stays privacy-safe (hashes only) and needs no extra validation.
    if not payload.get("target") or not payload.get("actor"):
        raise ValueError("retraction event requires payload.target and payload.actor")


def _validate_alias(store, entity_type, entity_key, payload) -> None:
    # Resolution marker: map an alternate key to an EXISTING canonical entity of the
    # same type (Item 10 write-path). No entity is created/removed — future resolution
    # of alias_key lands on the canonical. Endpoint-key shapes are validated (like a
    # relationship endpoint) so a composite-key type can't be aliased by a bare value,
    # which would poison replay.
    for f in ("entity_type", "alias_key", "canonical_key", "actor"):
        if not payload.get(f):
            raise ValueError(f"alias event requires payload.{f}")
    store._require_declared_entity(payload["entity_type"])
    store._validate_endpoint_key(payload["entity_type"], payload["alias_key"])
    store._validate_endpoint_key(payload["entity_type"], payload["canonical_key"])


def _validate_merge(store, entity_type, entity_key, payload) -> None:
    # Fold a duplicate entity (loser) into a canonical one (winner) of the same type:
    # loser is removed from materialized state and its relationships + document links
    # rewire to the winner (Item 10 write-path). Reject a self-merge (loser and winner
    # resolving to the same identity), which would delete the entity outright.
    for f in ("entity_type", "loser_key", "winner_key", "actor"):
        if not payload.get(f):
            raise ValueError(f"merge event requires payload.{f}")
    store._require_declared_entity(payload["entity_type"])
    store._validate_endpoint_key(payload["entity_type"], payload["loser_key"])
    store._validate_endpoint_key(payload["entity_type"], payload["winner_key"])
    if (store._natural_key(payload["entity_type"], payload["loser_key"])
            == store._natural_key(payload["entity_type"], payload["winner_key"])):
        raise ValueError("merge loser_key and winner_key resolve to the same entity")


def _validate_entity(store, entity_type, entity_key, payload) -> None:
    if not isinstance(payload.get("properties", {}), dict):
        raise ValueError("entity payload.properties must be a dict")
    store._require_declared_entity(entity_type)
    store._refuse_retired(entity_type)
    if store.resolution.get(entity_type):
        # identity is derived from resolution_keys -> required properties must be present
        store.derive_key(entity_type, payload.get("properties", {}))  # raises if missing
    elif not entity_type or not entity_key:
        raise ValueError("entity event requires entity_type and entity_key")
    store._check_property_vocabulary("entity", entity_type,
                                     payload.get("properties", {}))


def _validate_relationship(store, entity_type, entity_key, payload) -> None:
    required = ("rel_key", "from_type", "from_key", "to_type", "to_key")
    missing = [k for k in required if not payload.get(k)]
    if missing:
        raise ValueError(f"relationship event missing fields: {missing}")
    # Undeclared endpoint types first (clearest error), then the topology shape.
    store._require_declared_entity(payload.get("from_type"))
    store._require_declared_entity(payload.get("to_type"))
    store._refuse_retired(payload.get("from_type"))
    store._refuse_retired(payload.get("to_type"))
    if store._relationships is not None:
        if payload["rel_key"] not in store._relationships:
            raise ValueError(
                f"relationship key {payload['rel_key']!r} is not declared in the topology")
        want_from, want_to = store._relationships[payload["rel_key"]]
        if (payload["from_type"], payload["to_type"]) != (want_from, want_to):
            raise ValueError(
                f"relationship {payload['rel_key']!r} endpoints must be "
                f"{want_from}->{want_to}, got {payload['from_type']}->{payload['to_type']}")
    # Endpoint keys must satisfy the target type's resolution policy, else the event
    # would append but crash replay (composite-key type given a bare key) — poisoning
    # the source-of-truth log.
    store._validate_endpoint_key(payload["from_type"], payload["from_key"])
    store._validate_endpoint_key(payload["to_type"], payload["to_key"])
    store._check_property_vocabulary("relationship", payload["rel_key"],
                                     payload.get("properties", {}) or {})


def _validate_document(store, entity_type, entity_key, payload) -> None:
    if not payload.get("doc_id") or not payload.get("text"):
        raise ValueError("document event requires payload.doc_id and payload.text")
    for link in payload.get("links", []) or []:
        store._require_declared_entity(link.get("entity_type"))
        store._validate_endpoint_key(link.get("entity_type"), link.get("entity_key"))
    if "extraction_meta" in payload:
        # Deferred import: log_base imports KIND_REGISTRY from this module at module load
        # time, so importing log_base back at module level here would be circular. By the
        # time this validator actually runs, log_base is fully loaded.
        from .log_base import _validate_extraction_meta
        _validate_extraction_meta(payload["extraction_meta"])


def _validate_document_version_created(store, entity_type, entity_key, payload) -> None:
    # Vault Task 4: one version per INGEST of a doc_id — the durable anchor a citation points at.
    # The payload is fully RESOLVED before it is appended (vault/documents.version_events): the
    # ordinal is counted at write time and the version id derived from it, so replay never
    # recomputes either. Validation therefore checks only that the resolved identity is present
    # and well-formed. `asset_id` is deliberately NOT required — it is None for direct-text
    # ingest, which is the common case (`ingest_document` takes text, never a file).
    for f in ("document_version_id", "doc_id", "content_sha256"):
        if not payload.get(f):
            raise ValueError(f"document_version_created event requires payload.{f}")
    ordinal = payload.get("ordinal")
    if not isinstance(ordinal, int) or isinstance(ordinal, bool) or ordinal < 1:
        raise ValueError("document_version_created payload.ordinal must be a positive integer")
    # v12 parse provenance, checked only WHEN PRESENT — every event written before it existed
    # (and every direct-text ingest since) omits all three, and rejecting those would make an
    # older peer's log segment unimportable over team sync for fields that are purely additive.
    # Present-but-wrong is a different matter: `page_count` lands in a BIGINT column, so a string
    # would append cleanly here and only fail later, inside materialization of the source of truth.
    page_count = payload.get("page_count")
    if page_count is not None and (not isinstance(page_count, int)
                                   or isinstance(page_count, bool) or page_count < 0):
        raise ValueError(
            "document_version_created payload.page_count must be a non-negative integer")


def _validate_chunk_set_created(store, entity_type, entity_key, payload) -> None:
    # The persisted chunk boundaries for one document version. `chunks` may legitimately be EMPTY
    # (an empty/whitespace-only document chunks to nothing), so an empty list is valid — what is
    # not valid is a chunk missing any of the three fields the row is built from, which would
    # append cleanly and then crash materialization, poisoning the source-of-truth log.
    for f in ("document_version_id", "doc_id"):
        if not payload.get(f):
            raise ValueError(f"chunk_set_created event requires payload.{f}")
    chunks = payload.get("chunks")
    if not isinstance(chunks, list):
        raise ValueError("chunk_set_created payload.chunks must be a list")
    for c in chunks:
        if (not isinstance(c, dict) or not c.get("chunk_id")
                or not isinstance(c.get("index"), int) or isinstance(c.get("index"), bool)
                or not isinstance(c.get("text"), str)):
            raise ValueError(
                "each chunk_set_created chunk requires chunk_id, an integer index, and text")
        # Checked BEFORE the offsets below, whose "both absent" case short-circuits the loop body
        # with a `continue` — a chunk may legitimately declare a heading without offsets.
        _validate_chunk_site(c)
        # Citation offsets (Task 4b): `document.text[char_start:char_end]` is the chunk. Checked
        # only WHEN PRESENT — they are absent from every chunk event written before the chunker
        # became span-selecting, and rejecting those would make an older peer's log segment
        # unimportable over team sync for a field that is additive. Present-but-nonsensical is a
        # different matter and is rejected: an offset pair that cannot describe a span would
        # append cleanly and then hand a citation a range that highlights nothing.
        start, end = c.get("char_start"), c.get("char_end")
        if start is None and end is None:
            continue
        if (not isinstance(start, int) or isinstance(start, bool)
                or not isinstance(end, int) or isinstance(end, bool)
                or start < 0 or end < start):
            raise ValueError(
                "chunk_set_created char_start/char_end must both be integers with "
                "0 <= char_start <= char_end")


def _document_length(store):
    """A doc_id -> Optional[int] resolver for proposals.validate_evidence's range check (G5-F8).

    Returns None for a document this store cannot see — not yet imported, redacted, or arriving
    LATER IN THE SAME BATCH (both backends validate every event in an append batch before
    inserting any of them, so a `document` event ahead of a `proposal_created` in one team-sync
    segment is not queryable yet). None means "skip", which keeps the deliberate stance in
    validate_evidence's docstring: a span into a document that is not here is a citation waiting
    to resolve, not a malformed one. A document that IS here and is SHORTER than the span is the
    case this closes.

    Safe to call from a validator on both backends: append_events validates the whole batch
    BEFORE opening its transaction (sqlite_log_store.append_events:363,374 /
    store.append_events:369,381), so this read never nests inside the write it is guarding."""
    def resolve(doc_id):
        doc = store.get_document(doc_id)
        if not doc:
            return None
        text = doc.get("text")
        return len(text) if isinstance(text, str) else None
    return resolve


def _validate_proposal_created(store, entity_type, entity_key, payload) -> None:
    """A SUGGESTED change awaiting review (Plan 4). Like `document_version_created`, the payload is
    fully RESOLVED before it is appended (canongraph/proposals.build): the content-addressed
    `proposal_id` is computed at write time and stored, so replay never recomputes it and a later
    change to the hashing cannot silently repoint historical proposals.

    Validation is STRUCTURAL only, and deliberately does NOT call _require_declared_entity on the
    change's entity_type: a proposal is not a fact and never reaches the graph, so refusing to
    RECORD a finding about an undeclared type would discard exactly the information a reviewer
    needs to decide whether to `extend` the schema. The declaration check happens when an accepted
    proposal is turned into a real event, where the topology genuinely binds."""
    # Deferred import for the same reason _validate_document defers log_base: this module is
    # imported at log_base load time, and proposals.py is a leaf that pulls nothing from backends.
    from ..proposals import ORIGINS, validate_change, validate_confidence, validate_evidence
    for f in ("proposal_id", "origin", "status", "change"):
        if not payload.get(f):
            raise ValueError(f"proposal_created event requires payload.{f}")
    if payload["origin"] not in ORIGINS:
        raise ValueError(
            f"proposal_created origin {payload['origin']!r} must be one of {ORIGINS}")
    # PENDING ONLY — deliberately narrower than proposals.STATUSES (G5-F7). STATUSES describes the
    # ROW's lifecycle, not a legal CREATION payload. A real accept is TWO events: a
    # `proposal_created` (which `build` hardcodes to "pending") and a later `proposal_resolved`
    # carrying the decision, the decider and the time. A lone created-with-"accepted" is therefore
    # a shape no honest producer emits — only a raw append or a hand-edited/corrupt team-sync
    # segment — and what it produces is a row that is already resolved, so it never appears in the
    # review queue, cannot be accepted or rejected (`already_resolved`), and is attributed to
    # NOBODY (resolved_by/resolved_at stay None). A later legitimate proposal of the same finding
    # then collides with it and is told "deduped, accepted" — "you already decided this" — when no
    # human ever did. That is the one lie the review queue exists to make impossible.
    #
    # REJECTED OUTRIGHT, NOT DOWNGRADED TO PENDING. Downgrading would mean a validator MUTATING the
    # payload, and this payload is content-addressed twice over: `event_idem_key` is computed from
    # the payload right after this returns, and team-sync import appends with canonicalize=False
    # precisely so the stored bytes equal the WIRE bytes its dedup key was computed over
    # (sync.import_segment). Rewriting a field here would make the stored idem_key disagree with
    # the sender's, so every re-sync would re-append the same proposal forever. It would also split
    # the log from itself: an already-stored "accepted" created event still replays as accepted
    # (validation runs on append only, never on replay), so a downgrade-on-write would make the
    # same bytes mean two different things depending on which side of this fix they arrived on.
    # Refusing keeps replay a pure fold of what is in the log, and it fails LOUDLY at the boundary
    # — which for an atomic, validate-first append means nothing is imported and the operator is
    # told, rather than a silent demotion nobody reads. A peer that genuinely accepted this
    # finding can still replicate it: send the pending `proposal_created` plus its
    # `proposal_resolved`, which is the shape their own log already has.
    if payload["status"] != "pending":
        raise ValueError(
            f"proposal_created status must be 'pending', got {payload['status']!r} — a "
            "resolution is recorded by a separate proposal_resolved event, so a proposal "
            "created as already-resolved would never be reviewed by anyone")
    validate_change(payload["change"])
    # Per-SPAN, not merely "is a list": a span missing chunk_id passes the list check, appends
    # durably, and then fails materialization against assertion_evidence.chunk_id TEXT NOT NULL —
    # bricking every future rebuild of an append-only log. `propose` already checks this via
    # proposals.build; repeating it at the event boundary is what refuses a HAND-APPENDED or
    # team-sync-IMPORTED event that never went through propose at all.
    #
    # The RANGE check (G5-F8) can only run here, not in proposals.build: `propose` builds the
    # payload before it takes the write lock and without touching the store, so the document's
    # length is not knowable there. It is knowable here, and only here on the write path.
    validate_evidence(payload.get("evidence"), "proposal_created payload.evidence",
                      doc_length=_document_length(store))
    # The proposer's structured self-assessment (D9). OPTIONAL — every event written before it
    # existed omits it, and refusing those would make an older peer's segment unimportable for a
    # purely additive field. Present-but-wrong is refused HERE and not merely in `propose`, because
    # this value GATES AN AUTOMATIC WRITE INTO THE GRAPH: a hand-appended or team-sync-imported
    # event carrying `confidence: "certain"` or `confidence: 5` never went through `propose` at
    # all, and a gate that coerced or clamped it would be a gate a producer can talk its way past.
    # Absence stays legal and means UNSCORED, which never auto-accepts (proposals.validate_confidence).
    validate_confidence(payload.get("confidence"), "proposal_created payload.confidence")
    # Phase 5b: a model-made proposal says so. `basis` (e.g. "model_extracted") is what the review
    # surface shows; `model` is the decision's provenance (model id + weights hash, prompt hash,
    # input chunk ids). Both OPTIONAL and additive — every older producer omits them.
    if payload.get("basis") is not None and not isinstance(payload["basis"], str):
        raise ValueError("proposal_created payload.basis must be a string when present")
    if payload.get("model") is not None and not (
            isinstance(payload["model"], dict) and payload["model"].get("model_id")):
        raise ValueError("proposal_created payload.model must be an object naming model_id")


def _validate_proposal_resolved(store, entity_type, entity_key, payload) -> None:
    """The review DECISION on one proposal — accepted or rejected, by whom, when.

    `pending` is rejected here even though it is a legal proposal STATUS: this kind exists to
    record a decision, and "resolved to pending" is not one. `resolved_at` is a caller-stamped
    ISO string carried verbatim (replay must never call now(), or a rebuild would rewrite
    history's timestamps to the time of the rebuild); absent is honest for a decision whose
    time was never recorded, so it is optional."""
    if not payload.get("proposal_id"):
        raise ValueError("proposal_resolved event requires payload.proposal_id")
    if payload.get("status") not in ("accepted", "rejected"):
        raise ValueError(
            "proposal_resolved payload.status must be 'accepted' or 'rejected', got "
            f"{payload.get('status')!r}")
    # An ACCEPT carries the proposal's spans FORWARD into this payload (server.accept_proposal),
    # and _apply_proposal_resolved materializes them — so this kind is the one that actually
    # writes assertion_evidence, and the same boundary check belongs here. Checking only
    # `proposal_created` would leave the write that fails unguarded.
    #
    # The G5-F8 RANGE check deliberately does NOT run here, only on `proposal_created`. A citation
    # is minted at creation and validated against the document as it stood then; the document may
    # legitimately have been re-ingested SHORTER in between, and re-checking at accept time would
    # make a reviewer unable to resolve the proposal at all — locking the queue over a fact the
    # human can see is stale. D3 already decided how that case is handled: the quote renders with a
    # visible stale marker (assertion_evidence pins document_version_id + content_sha256), because
    # surfacing the drift is the point. Refusing the accept would suppress it instead.
    from ..proposals import AUTO_ACCEPT_ACTOR, validate_confidence, validate_evidence
    validate_evidence(payload.get("evidence"), "proposal_resolved payload.evidence")
    # WHO ACTUALLY DECIDED (D9 constraint 2), held consistent at the event boundary — the same
    # invariant proposals.build_resolution enforces on the write path, repeated here for the
    # payloads that never went through it (a hand-appended event, an imported team-sync segment).
    #
    # This is the one field of the whole record that a reader uses to tell "a person looked at this
    # fact" from "a threshold did", so both lies are refused: an acceptance flagged automatic but
    # attributed to a human, and an acceptance filed under the policy's reserved name without the
    # flag. Neither is recoverable later — a log that misattributes a decision cannot be corrected
    # by replaying it — so it is refused at append rather than materialized and believed.
    auto = payload.get("auto_accepted")
    if auto is not None and not isinstance(auto, bool):
        raise ValueError(
            f"proposal_resolved payload.auto_accepted must be a boolean, got {auto!r}")
    if auto and payload.get("status") != "accepted":
        raise ValueError(
            "proposal_resolved payload.auto_accepted is only meaningful on an acceptance")
    if auto and payload.get("resolved_by") != AUTO_ACCEPT_ACTOR:
        raise ValueError(
            f"an automatically accepted proposal must record resolved_by "
            f"{AUTO_ACCEPT_ACTOR!r}, got {payload.get('resolved_by')!r}")
    if payload.get("resolved_by") == AUTO_ACCEPT_ACTOR and not auto:
        raise ValueError(
            f"{AUTO_ACCEPT_ACTOR!r} is the automatic policy's reserved resolver name and cannot "
            "be used as a reviewer identity")
    # cg32: an agent's review decision — `agent-review:<who>` with a review block, both or neither
    from ..proposals import AGENT_REVIEW_PREFIX
    is_agent = str(payload.get("resolved_by") or "").startswith(AGENT_REVIEW_PREFIX)
    rv = payload.get("review")
    if is_agent != (rv is not None):
        raise ValueError(f"an agent's review decision is resolved_by {AGENT_REVIEW_PREFIX!r}<who> "
                         "and carries payload.review — both or neither")
    if rv is not None and (not isinstance(rv, dict) or rv.get("by") != "agent" or auto):
        raise ValueError("proposal_resolved payload.review must be {by: 'agent', …} on a "
                         "decision that is not automatic")
    validate_confidence(payload.get("confidence"), "proposal_resolved payload.confidence")
    validate_confidence(payload.get("auto_accept_threshold"),
                        "proposal_resolved payload.auto_accept_threshold")


def _validate_chunk_site(chunk) -> None:
    """The v13 citation site (`page`, `heading_path`), checked only WHEN PRESENT.

    Absent is the normal case, not a defect — every chunk of a structureless document omits both,
    as does every chunk event written before v13 — so requiring them would make an older peer's
    log segment unimportable over team sync for fields that are purely additive. Present-but-wrong
    is the case worth catching: `page` lands in a BIGINT column, so a string appends cleanly here
    and only fails later, inside materialization of the source of truth, which is the one place a
    failure is expensive."""
    page = chunk.get("page")
    if page is not None and (not isinstance(page, int) or isinstance(page, bool) or page < 0):
        raise ValueError("chunk_set_created chunk page must be a non-negative integer")
    heading_path = chunk.get("heading_path")
    if heading_path is not None and not isinstance(heading_path, str):
        raise ValueError("chunk_set_created chunk heading_path must be a string")
    # `page_end` (optional): the LAST page of a chunk that crosses a page break (PDF). Same int
    # rule as `page`, and it can never precede it.
    page_end = chunk.get("page_end")
    if page_end is not None and (not isinstance(page_end, int) or isinstance(page_end, bool)
                                 or page is None or page_end < page):
        raise ValueError("chunk_set_created chunk page_end must be an integer >= page")


# ---- materialization dispatch — moved from both backends' replay paths --------------------
#
# `apply(store, cursor, ev, ctx)` is the ONE place a materializing kind's decision logic lives.
# `store` stands in for `self` exactly as it does for the validators above. `cursor` is whatever
# the calling backend uses to run SQL (a psycopg cursor for Postgres, the shared sqlite3
# connection for SQLite — both expose `.execute()`, returning something with
# `.fetchone()`/`.fetchall()`, so nothing here cares which). `ev` is a plain dict with an
# ALREADY-DECODED `payload` (never a raw JSON string —
# each backend decodes once, at its call site, before invoking `apply`, so JSON encoding — a
# genuinely dialect-specific concern: Postgres jsonb decodes automatically, SQLite stores payload
# as TEXT — never leaks in here).
#
# `ctx` carries the materialization-PASS state a few kinds need beyond one event:
#   * mode: "replay" | "incremental". Entity/relationship identity resolution differs between a
#     full replay (which tracks alias/merge redirects in an IN-MEMORY map as it walks the log in
#     order — a later marker must not affect an earlier reference) and an incremental apply
#     (which never sees a marker in its own batch — forces_full_replay() already routed any batch
#     containing one through a full replay instead — so it resolves purely against the PERSISTED
#     identity registry, which by construction already reflects every marker to date).
#   * alias, redirect: the in-memory maps replay() builds as it walks the log (replay mode only;
#     unused/absent in incremental mode).
#   * winner_key: the (type, normalized old key) -> surviving display key map that lets a
#     document's links repoint to a merge/alias winner. In replay mode it is built up
#     PROGRESSIVELY by the same pass, so a document event does NOT repoint its links inline —
#     replay() does one FINAL pass (_rewrite_document_links) after the whole loop, once the map is
#     complete. In incremental mode it is computed once upfront from the log's FULL alias/merge
#     history (an incremental batch can never contain a marker, so nothing "later" exists relative
#     to it), so a new document's links repoint INLINE, per event.
#   * floor: the confidence floor fold_entity_properties() applies (Tier 1 #5).
#
# This is the highest-risk seam in the registry: get identity resolution or the winner_key timing
# wrong and materialized state diverges SILENTLY between backends (or between a full rebuild and
# an incremental apply) until a query returns the wrong answer. Each function below is a pure
# relocation of an existing branch body — no resolution strategy is changed, only moved — which is
# what tests/test_logstore_conformance.py (byte-unedited) exists to hold the line on.


def dispatch(store, cursor, ev, ctx, decode=None) -> bool:
    """Route one event to its kind's `apply`. Returns True if a handler ran.

    This guard is the single enforcement point for "a non-materializing kind never
    materializes" — it deliberately lives here, once, rather than hand-copied into each
    backend's replay and incremental loops, which is the drift this registry exists to prevent.
    `decode` adapts a backend's stored payload shape (SQLite keeps payload as TEXT).
    """
    handler = KIND_REGISTRY.get(ev["kind"])
    if handler is None or handler.apply is None:
        return False   # e.g. verification: consumed elsewhere, never materializes
    handler.apply(store, cursor, decode(ev) if decode else ev, ctx)
    return True


def _apply_entity(store, cursor, ev, ctx) -> None:
    payload = ev["payload"]
    props = payload.get("properties", {})
    derived = store.derive_key(ev["entity_type"], props)
    natural_key = derived if derived is not None else ev["entity_key"]
    if ctx["mode"] == "replay":
        eid = store._replay_resolve(cursor, ev["entity_type"], natural_key,
                                    ctx["alias"], ctx["redirect"])
    else:
        eid = store._resolve_or_mint_entity(cursor, ev["entity_type"], natural_key)
    # Phase 4 `property_retyped`: coerce to the declared column type; a value the recorded rule
    # refuses is QUARANTINED (kept raw, flagged), never written into the typed column, never
    # dropped. Identity is derived from the UNcoerced payload above (a resolution key cannot be
    # retyped — the verb refuses — so this never moves an id).
    props, refused = store._coerce_properties(ev["entity_type"], props)
    store._materialize_entity_row(cursor, eid, ev["entity_type"], natural_key, props,
                                  ev.get("confidence"), ctx["floor"])
    if refused:
        store._quarantine_values(cursor, eid, ev.get("event_id") or 0, refused)


def _apply_relationship(store, cursor, ev, ctx) -> None:
    p = ev["payload"]
    if ctx["mode"] == "replay":
        frm = store._replay_endpoint(cursor, p["from_type"], p["from_key"],
                                     ctx["alias"], ctx["redirect"])
        to = store._replay_endpoint(cursor, p["to_type"], p["to_key"],
                                    ctx["alias"], ctx["redirect"])
    else:
        frm = store._resolve_or_mint_endpoint(cursor, p["from_type"], p["from_key"])
        to = store._resolve_or_mint_endpoint(cursor, p["to_type"], p["to_key"])
    store._upsert_relationship(cursor, p["rel_key"], frm, to, p.get("properties", {}))


def _apply_document(store, cursor, ev, ctx) -> None:
    p = ev["payload"]
    # `or []` deliberately aligns replay with the incremental path's long-standing `or []`:
    # a payload with `links: None` used to write SQL null on replay and `[]` incrementally —
    # this FIXES that latent replay-vs-incremental divergence. Do not "restore" the null.
    links = p.get("links", []) or []
    if ctx["mode"] == "incremental":
        # Replay mode does NOT repoint here — it defers to one final pass over ALL documents
        # after the whole loop (_rewrite_document_links), once winner_key is complete. Repointing
        # inline here too would be harmless in effect but would diverge from the moved code's
        # original branch, which is the thing this move must not do.
        links = [store._repoint_link(l, ctx["winner_key"]) for l in links]
    store._materialize_document_row(cursor, p["doc_id"], p.get("source"), p["text"], links,
                                    p.get("extraction_meta") or {})


def _apply_document_version(store, cursor, ev, ctx) -> None:
    """Materialize one `document_version` row. Mode-independent: unlike entity/relationship there
    is no identity to resolve — the version id was fixed at append time — so replay and
    incremental produce the same row from the same payload, which is exactly what makes a rebuild
    reproduce these rows byte-for-byte."""
    p = ev["payload"]
    store._materialize_document_version_row(
        cursor, p["document_version_id"], p["doc_id"], int(p["ordinal"]),
        p.get("asset_id"), p["content_sha256"], p.get("source"),
        # v12 parse provenance. `.get()` for all three: every version event appended before this
        # existed — and every direct-text ingest after it — carries none of these keys, and NULL
        # is the honest materialization of "this version's parser is not known".
        p.get("parser"), p.get("parser_version"), p.get("page_count"))


def _apply_chunk_set(store, cursor, ev, ctx) -> None:
    """Materialize this version's `document_chunk` rows. Also mode-independent. The backend
    helper REPLACES the version's whole chunk set (delete-then-insert) rather than upserting
    row-by-row, so re-applying a chunk set that got SHORTER cannot leave stale trailing chunks
    behind — the positional-id bug in miniature, and the reason the ids are content-addressed."""
    p = ev["payload"]
    store._materialize_chunk_rows(cursor, p["document_version_id"], p["doc_id"],
                                  p.get("chunks") or [])


def _apply_proposal_created(store, cursor, ev, ctx) -> None:
    """Materialize one `proposal` row — OUTSIDE the graph, which is the whole point (see the v14
    migration). Mode-independent, exactly like the document-version kinds: there is no identity to
    resolve (the content-addressed id was fixed at append time), so replay and incremental produce
    the same row from the same payload — which is what makes a rebuild reproduce it byte-for-byte.

    FIRST CREATION WINS (the backend helper inserts, never updates). Re-proposing a finding that a
    human already ACCEPTED or REJECTED must not quietly reopen it: an extraction pass re-run over an
    unchanged document would otherwise resurrect every rejection, and the reviewer's decision — the
    scarcest thing in this whole pipeline — would be undone by a rerun."""
    p = ev["payload"]
    store._materialize_proposal_row(
        cursor, p["proposal_id"], p["origin"], p["status"], p["change"],
        p.get("evidence") or [], p.get("rationale"), p.get("actor"))


def _validate_proposal_retired(store, entity_type, entity_key, payload) -> None:
    """A retirement names a proposal and says why. Both are required.

    `reason` is not decoration here: retiring is the one operation that makes a decision the user
    already made stop binding, so a row with no explanation is a hole in the audit trail at exactly
    the point someone will ask "why is it asking me this again?"."""
    if not isinstance(payload, dict):
        raise ValueError("proposal_retired payload must be an object")
    for f in ("proposal_id", "reason"):
        if not str(payload.get(f) or "").strip():
            raise ValueError(f"proposal_retired event requires payload.{f}")


def _apply_proposal_retired(store, cursor, ev, ctx) -> None:
    """DELETE one proposal row, freeing its content-addressed id for a future proposal.

    ⚠️ WHY THIS KIND HAS TO EXIST. Proposal ids are content-addressed over (origin, change) and
    creation never overwrites an existing row — which is correct, and is what stops a re-scan of an
    unchanged document from re-offering something already declined. But it also means a RESOLVED
    proposal occupies its id forever, so a memory can never be asked about that fact again.

    MEASURED, and it silently broke a common testing workflow: clear a memory, upload the same
    document again, and get NOTHING. `propose()` returns `deduped=True` for all of it and the queue
    stays empty. One test memory sat at 0 entities with 85 accepted and 77 rejected proposals — 162
    facts that memory had permanently lost the ability to reconsider.

    ⚠️ RETIRING IS NOT REJECTING, and the distinction is the whole design. A rejection says "I looked
    at this and said no", and it must stay durable while the evidence is still present. A retirement
    says "the evidence for this is gone, so my earlier answer no longer binds" — which is only true
    when the document that produced it has been forgotten.

    Deterministic under replay: events apply in log order, so created -> resolved -> retired ->
    created lands exactly where an incremental apply does. No full replay is forced, because this
    touches only the one row its payload names.

    Delegates to the store rather than issuing SQL here, matching `_apply_proposal_resolved`: the two
    backends use different placeholder dialects, and a raw statement in this file would work on one
    and fail on the other."""
    store._retire_proposal_row(cursor, ev["payload"]["proposal_id"])


def _apply_proposal_resolved(store, cursor, ev, ctx) -> None:
    """Flip one proposal's materialized `status` to the review decision. Also mode-independent.

    It does NOT force a full replay: it folds no prior FACT state — it touches exactly the one row
    its own payload names, and log order alone (created before resolved) makes an incremental apply
    and a full rebuild agree. A resolution whose proposal row is missing is a harmless no-op, the
    same way a pruning marker with no target is."""
    p = ev["payload"]
    store._resolve_proposal_row(cursor, p["proposal_id"], p["status"],
                                p.get("resolved_by"), p.get("resolved_at"), p.get("reason"))
    # An ACCEPTED proposal's spans become citations on the fact that just landed: "why do you
    # believe this?" answered with the exact sentence rather than a document name. Written from
    # THIS payload alone (the subject and spans were resolved at accept time), so a rebuild
    # reproduces the same rows — and, because the ids are content-addressed over the span, a
    # re-applied event produces one citation and not two.
    if p.get("status") == "accepted" and p.get("evidence"):
        from ..proposals import evidence_id, usable_span
        # Phase 4: key the citation by ENTITY ID as well as by the display subject, so a type
        # rename or a merge never orphans it (the subject string would still name the old type /
        # the loser). Computed once per decision, from the change it accepted.
        ids = store._evidence_subject_ids(cursor, p, ctx)
        for span in p["evidence"] if isinstance(p["evidence"], list) else []:
            if not usable_span(span):
                # SKIP, never raise. Two reasons, and the second is the load-bearing one:
                #   * a span with no doc_id cannot be purged when that document is redacted, so an
                #     un-purgeable pointer to source text is the exact leak this table avoids; and
                #     a span with no chunk_id cannot satisfy assertion_evidence.chunk_id NOT NULL.
                #   * the write path now REFUSES both (proposals.validate_evidence), so anything
                #     reaching here came from a log an OLDER version wrote. Raising would make that
                #     memory permanently unreplayable — apply_incremental and every future
                #     rebuild_from_log failing forever, with no rebuild-based tool (redact,
                #     retract, prune) able to reach in and remove the event. Skipping is what lets
                #     an already-bricked memory be repaired by upgrading.
                continue
            store._materialize_assertion_evidence(
                cursor, evidence_id(p["proposal_id"], span), p.get("subject") or "",
                span["chunk_id"], span["doc_id"], span.get("char_start"),
                span.get("char_end"), p["proposal_id"], **ids)


def _apply_alias(store, cursor, ev, ctx) -> None:
    # alias is a marker kind with forces_full_replay=True, so it is only ever reachable via
    # replay()'s ctx (5 keys: mode/alias/redirect/winner_key/floor). An incremental ctx (3 keys:
    # mode/winner_key/floor) has no "alias" key and would KeyError below — assert the precondition
    # explicitly rather than leave it an accident of the routing table.
    assert ctx["mode"] == "replay"
    store._replay_alias(cursor, ev["payload"], ctx["alias"], ctx["winner_key"])


def _apply_merge(store, cursor, ev, ctx) -> None:
    # See _apply_alias above: merge is likewise routed exclusively through replay() by
    # forces_full_replay=True, and unconditionally indexes ctx["redirect"]/ctx["alias"], which an
    # incremental ctx does not carry.
    assert ctx["mode"] == "replay"
    store._replay_merge(cursor, ev["payload"], ctx["redirect"], ctx["alias"], ctx["winner_key"])


def _apply_pruning_flag(store, cursor, ev, ctx) -> None:
    # Reversible soft-prune marker (Fable #20): flip the target row's `demoted` flag. Shared body
    # for BOTH demotion (set) and promotion (clear) — exactly as both backends already called the
    # SAME _apply_demotion() from both replay() and apply_incremental() before this move.
    store._apply_demotion(cursor, ev["payload"], ev["kind"] == "demotion")


def _apply_recognized_elsewhere(store, cursor, ev, ctx) -> None:
    """redaction/retraction materialize by DELETING the underlying entity/relationship/document
    events from the log at APPEND time (redact_document/retract_entity/retract_relationship) —
    which is also why they force a full replay (the deleted rows must vanish from materialized
    state too, and only a full rebuild sees the deletion). By the time a materialization pass
    reaches one of these markers, its effect has already happened; there is nothing left to apply.
    Kept as an explicit (not None) callable — never skipped — because `materializes=True` demands
    one (see test_every_materializing_kind_has_an_apply_callable): a kind that materializes MUST
    have an apply, even when that apply is "nothing more to do here," so a future kind can never
    quietly copy `materializes=True` without an actual dispatch body the way `verification` could
    before this field existed."""
    return None


# `materializes` declares whether this kind is expected to change materialized entity/
# relationship/document state (verified against BOTH backends' actual replay()/
# apply_incremental() dispatch by REALLY DISPATCHING — see tests/test_kind_registry.py's
# test_materializing_kinds_actually_dispatch_through_the_registry, which spies on every
# materializing kind's `apply` and drives one of each through a real store, rather than trusting
# the declaration on faith):
#   * entity/relationship/document write their own row directly.
#   * alias/merge write entity_identifier (and, for merge, delete/rewire entity+relationship
#     rows) via _replay_alias/_replay_merge.
#   * demotion/promotion flip the materialized `demoted` column via _apply_demotion.
#   * redaction/retraction materialize by DELETING the underlying entity/relationship/document
#     events from the log at append time (redact_document/retract_entity/retract_relationship),
#     which is exactly why they force a full replay — the deleted rows must disappear from
#     materialized state too. Both backends' materialization loop dispatches them to
#     _apply_recognized_elsewhere (above), a deliberate no-op: the underlying purge already
#     happened at append time, so there is nothing left to apply.
#   * verification materializes NOTHING, ever: its handler's `apply` is None, so NEITHER
#     backend's materialization loop dispatches it at all — it is consumed exclusively by
#     reading the log directly (current_verifications / protect_verified /
#     _promotion_target_for_event / auto_promotions in prune.py).
register(KindHandler("entity", _validate_entity, is_marker=False, forces_full_replay=False,
                      materializes=True, apply=_apply_entity))
register(KindHandler("relationship", _validate_relationship, is_marker=False,
                      forces_full_replay=False, materializes=True, apply=_apply_relationship))
register(KindHandler("document", _validate_document, is_marker=False, forces_full_replay=False,
                      materializes=True, apply=_apply_document))
# Vault Task 4 — document versions + persisted chunks. NOT markers (they carry content, not a
# target+actor descriptor) and they never fold or rewire prior state, so they do not force a full
# replay: applying them incrementally produces exactly what a rebuild would. Both are pure
# derivations of their own payload, which is what the authority contract requires — no row here
# may exist that rebuild_from_log() cannot reconstruct.
register(KindHandler("document_version_created", _validate_document_version_created,
                      is_marker=False, forces_full_replay=False, materializes=True,
                      apply=_apply_document_version))
register(KindHandler("chunk_set_created", _validate_chunk_set_created, is_marker=False,
                      forces_full_replay=False, materializes=True, apply=_apply_chunk_set))
# Plan 4 -- the proposal queue. NOT markers: a marker is a contentless target+actor descriptor,
# whereas `proposal_created` carries the whole suggested change and `proposal_resolved` carries the
# decision. Neither forces a full replay -- each writes ONLY the one `proposal` row its own payload
# names, and log order (created before resolved) is enough for an incremental apply to land exactly
# what a rebuild would. They materialize into `proposal`, which is deliberately OUTSIDE the graph:
# an unreviewed extraction must not be findable by search or traversable by describe_entity.
register(KindHandler("proposal_created", _validate_proposal_created, is_marker=False,
                      forces_full_replay=False, materializes=True,
                      apply=_apply_proposal_created))
register(KindHandler("proposal_resolved", _validate_proposal_resolved, is_marker=False,
                      forces_full_replay=False, materializes=True,
                      apply=_apply_proposal_resolved))
# `proposal_retired` FREES a content-addressed proposal id so the same finding can be offered again.
# See `_apply_proposal_retired` for why that is necessary and why it is not the same as rejecting.
register(KindHandler("proposal_retired", _validate_proposal_retired, is_marker=False,
                      forces_full_replay=False, materializes=True,
                      apply=_apply_proposal_retired))
register(KindHandler("redaction", _validate_redaction, is_marker=True, forces_full_replay=True,
                      materializes=True, apply=_apply_recognized_elsewhere))
register(KindHandler("retraction", _validate_retraction, is_marker=True, forces_full_replay=True,
                      materializes=True, apply=_apply_recognized_elsewhere))
register(KindHandler("alias", _validate_alias, is_marker=True, forces_full_replay=True,
                      materializes=True, apply=_apply_alias))
register(KindHandler("merge", _validate_merge, is_marker=True, forces_full_replay=True,
                      materializes=True, apply=_apply_merge))
register(KindHandler("demotion", _validate_demotion, is_marker=True, forces_full_replay=False,
                      materializes=True, apply=_apply_pruning_flag))
register(KindHandler("promotion", _validate_promotion, is_marker=True, forces_full_replay=False,
                      materializes=True, apply=_apply_pruning_flag))
register(KindHandler("verification", _validate_verification, is_marker=True,
                      forces_full_replay=False, materializes=False))
# The graph handoff: "a human asked an agent to build the graph from this document."
#
# materializes=False / apply=None — the SAME shape as `verification`, and chosen for the same
# reason. It writes no materialized row anywhere; `dispatch()` returns False for it in both
# backends, so neither backend's replay() nor apply_incremental() touches state on its account.
# That makes replay determinism hold by CONSTRUCTION rather than by review: there is no
# materialization function that could read anything but this event's own payload, because there
# is no materialization function. It is consumed by reading the log directly (see
# server._extraction_requests), exactly as verification is consumed by prune.py.
#
# is_marker=True because it is contentless — a target descriptor plus an actor, no document text
# and no fact content — which is what `is_marker` has always declared.
#
# forces_full_replay=False because it folds NO prior state: it neither rewires identity (alias/
# merge) nor deletes earlier events (redaction/retraction). An incremental apply and a full
# rebuild both do nothing with it, which is the strongest possible form of "they agree".
register(KindHandler("extraction_requested", _validate_extraction_requested, is_marker=True,
                      forces_full_replay=False, materializes=False))


# ── Phase 5b — the model in the box: advisory adjudication ──────────────────────────────────
#
# `proposal_advice` is the local model's CHARACTERISATION of a contested proposal ("role changed
# over time", "different people", "same entity, typo"), with a quote from each side. It is ADVICE:
#   * it is NOT `proposal_resolved` — nothing about the proposal's status changes, and no fact is
#     written. A 4B model has no business deciding a disagreement; it may only describe it.
#   * materializes=False / apply=None, exactly like `verification`: no row is written anywhere, so
#     replay and incremental apply agree by construction. The review surface reads it straight off
#     the log (Store.proposal_advice), which is also what makes a rebuild reproduce it for free —
#     and replay never re-asks the model, because the answer IS the event.
#   * not a marker: it carries content (the verdict, the model's note, located quote spans).
#   * redaction deletes it outright when it cites the forgotten document (its note may paraphrase
#     the text), see `_purge_evidence_for_document`.
PROPOSAL_ADVICE_VERDICTS = (
    # a single-valued property disagreement
    "changed_over_time", "same_meaning", "one_source_wrong", "both_true", "different_entities",
    # an identity question (merge / alias candidates)
    "same_entity", "same_entity_typo",
    "unclear")


def _validate_proposal_advice(store, entity_type, entity_key, payload) -> None:
    """Structural: which proposal, what verdict (a closed vocabulary), which model said so, and
    spans that are materializable citations. Never whether the advice is RIGHT."""
    from ..proposals import validate_evidence
    if not isinstance(payload, dict):
        raise ValueError("proposal_advice payload must be an object")
    for f in ("proposal_id", "verdict"):
        if not isinstance(payload.get(f), str) or not payload[f].strip():
            raise ValueError(f"proposal_advice event requires payload.{f}")
    if payload["verdict"] not in PROPOSAL_ADVICE_VERDICTS:
        raise ValueError(f"proposal_advice verdict must be one of {PROPOSAL_ADVICE_VERDICTS}, "
                         f"got {payload['verdict']!r}")
    model = payload.get("model")
    if not isinstance(model, dict) or not model.get("model_id"):
        raise ValueError("proposal_advice requires payload.model.model_id — advice nobody can "
                         "attribute to a model is not advice")
    validate_evidence(payload.get("evidence"), "proposal_advice payload.evidence")
    if not isinstance(payload.get("doc_ids") or [], list):
        raise ValueError("proposal_advice payload.doc_ids must be a list")


register(KindHandler("proposal_advice", _validate_proposal_advice, is_marker=False,
                      forces_full_replay=False, materializes=False))


# ── Phase 4 — the living schema (canongraph/schema_log.py) ───────────────────────────────────
#
# The topology moved INTO the log. Every schema-changing kind:
#   * is_marker=False — it carries the change itself (a spec, a rename), not a target descriptor;
#   * forces_full_replay=True — the effective topology changes how the WHOLE log projects (a
#     rename relabels history), so an incremental batch containing one must fall back to replay();
#   * materializes=False / apply=None — like `verification`, nothing dispatches it row by row.
#     replay() consumes these kinds through `schema_log.ReplayPlan` (a translation pre-pass over
#     the whole log), and the read surfaces fold them straight off the log (`schema_log.fold`).
#
# Validation here is STRUCTURAL only (schema_log.validate_schema_payload). The semantic checks —
# does the type exist, is the new name free — run in the verbs (schema_ops) against the fold under
# the write lock, and the fold is TOTAL, so an inapplicable event that slips in some other way is
# recorded as skipped rather than bricking replay.
def _make_schema_validator(kind):
    def _validate(store, entity_type, entity_key, payload) -> None:
        from ..schema_log import validate_schema_payload
        validate_schema_payload(kind, payload)
    _validate.__name__ = f"_validate_{kind}"
    return _validate


def _register_schema_kinds():
    from ..schema_log import SCHEMA_KINDS
    for _k in SCHEMA_KINDS:
        register(KindHandler(_k, _make_schema_validator(_k), is_marker=False,
                             forces_full_replay=True, materializes=False))


_register_schema_kinds()


# ── CG 2.1 Track B1 — tables that stay tables (canongraph/tabular/) ─────────────────────────
#
# `table_extracted` carries every table of ONE document version: typed columns, typed rows, and
# where each cell came from. It materializes into `xt_<name>` SQL tables + cell provenance +
# `table_catalog` in the SQLite log DB (tabular/project.py). NOT a marker (it carries content) and
# NOT forces_full_replay: it replaces only its own document's tables, a pure function of its own
# payload, so an incremental apply lands exactly what a rebuild would. Redaction deletes these
# events with the document and forces the full replay that drops the tables.
def _validate_table_extracted(store, entity_type, entity_key, payload) -> None:
    from ..tabular.model import validate_payload
    validate_payload(payload)


def _apply_table_extracted(store, cursor, ev, ctx) -> None:
    import sqlite3
    if not isinstance(cursor, sqlite3.Connection):
        return
    from ..tabular.project import apply as _apply_tables
    _apply_tables(cursor, ev["payload"])


register(KindHandler("table_extracted", _validate_table_extracted, is_marker=False,
                     forces_full_replay=False, materializes=True, apply=_apply_table_extracted))


# ── CanonGraph 2.1 Track A — earned autonomy (canongraph/autonomy/events.py) ─────────────────
# spotcheck_answered · autonomy_policy_changed · finding_scored · activity_undone. Registered from
# their own module (one import) so this registry stays the single place every kind is known.
from ..autonomy import events as _autonomy_events  # noqa: E402,F401


# ── CanonGraph 2.3 — conflicts across data points (canongraph/conflicts/events.py) ──────────
# conflict_resolved · conflict_resolution_undone · consistency_reported · text_conflict_scored.
from ..conflicts import events as _conflict_events  # noqa: E402,F401


# ── CanonGraph 2.6 — the confirmed memory subject and weak subject links ─────────────────────
# subject_confirmed · subject_unconfirmed · subject_link (canongraph/subject_links.py).
from .. import subject_links as _subject_links  # noqa: E402

_subject_links.register_kinds()

# ── CanonGraph 2.8 — partial-name folds (canongraph/partial_names.py) ─────────────────────────
# names_folded: the merges one identity pass made because the documents define two names as one.
from .. import partial_names as _partial_names  # noqa: E402

_partial_names.register_kinds()

# ── reading (canongraph/reading.py) ──────────────────────────────────────────────────────────
# reading_recorded · reading_card: what a model read and quoted, kept so replay never asks again.
from .. import reading as _reading  # noqa: E402

_reading.register_kinds()

# ── consent and "what was sent" (canongraph/consent.py) ──────────────────────────────────────
# consent_changed · text_sent: contentless admin records of who turned a send-to-Anthropic feature
# on or off and what was sent. Read off the log; never materialized.
from .. import consent as _consent  # noqa: E402

_consent.register_kinds()

# ── CanonGraph 2.6 — document dates (canongraph/docdates/events.py) ─────────────────────────
# document_dated: the resolver's "as of" date at ingest, or a person's correction.
from ..docdates import events as _docdate_events  # noqa: E402,F401

# ── cg36 — document types and document families (canongraph/doctypes, canongraph/families) ──
# document_typed: a person's (or the model fallback's) type for a document; family_override: a
# person's "these are not versions" / "these are versions" / undo. Both folded off the log.
from ..doctypes import events as _doctype_events  # noqa: E402,F401
from ..families import events as _family_events  # noqa: E402,F401

# ── Graph 2.0 A4 — observations (canongraph/observations/events.py) ──────────────────────────
# observation: a dated, sourced figure on the entity it describes; materialized into the
# `observation` table.
from ..observations import events as _observation_events  # noqa: E402,F401

# ── Graph 2.0 B2 — the model table mapper's cache (canongraph/tabular/mapping_events.py) ─────
# table_mapping: what a table layout's columns mean, asked of a model once per header signature
# (or a person's edit, which wins); read by folding the log, never materialized.
from ..tabular import mapping_events as _mapping_events  # noqa: E402,F401

# ── Graph 2.0 B3 — table records (canongraph/tabular/records.py) ─────────────────────────────
# table_records: the rows of a business export as queryable records with typed links (not graph
# nodes); one event per document version, replacing the document's earlier records.
from ..tabular import records as _table_records  # noqa: E402

_table_records.register_kind()

# table_figures: the set of a document's table-expansion figures in force (tabular/figures.py); a
# changed mapping or a version without tables retires the figures outside it.
from ..tabular import figures as _table_figures  # noqa: E402

_table_figures.register_kind()

# ── cg64 — the project ledger (canongraph/ledger/events.py) ──────────────────────────────────
# ledger_entry · ledger_entry_closed · hypothesis_evidence · hypothesis_status ·
# prediction_resolved · ledger_undone · ledger_setting. All read off the log by ledger.fold (none
# materializes, none is a marker, none forces a full replay); scrubbed on a document's redaction.
from ..ledger import events as _ledger_events  # noqa: E402,F401

# ── cg68 — the templates library's built outputs (canongraph/templates/outputs.py) ───────────
# output_built: which template made which file from which document versions; read off the log,
# never materialized; deleted with a source document's redaction.
from ..templates import outputs as _template_outputs  # noqa: E402,F401

# ── cg74 — saved analysis recipes (canongraph/codemode/recipes.py) ───────────────────────────
# recipe_saved · recipe_run · recipe_removed: versioned run_script programs and a record of which
# document versions each run read; read off the log, never materialized; a run is deleted with any
# source document's redaction.
from ..codemode import recipes as _codemode_recipes  # noqa: E402,F401

# ── cg135 — custom panels (canongraph/panels.py) ─────────────────────────────────────────────
# panel_saved · panel_removed: a named view of a saved recipe (display type + options); read off the
# log, never materialized, no result stored; quarantined / renamed on a source document's redaction.
from .. import panels as _panels  # noqa: E402,F401

# ── cg161 — the briefing's person actions (canongraph/briefing/events.py) ───────────────────
# briefing_action: caught up (the marker), its undo, Later, a client-question click. Read off the
# log by kind, never materialized.
from ..briefing import events as _briefing_events  # noqa: E402,F401

# ── cg167 — the Overview's fact sheet (canongraph/overview/events.py) ─────────────────────────
# overview_fact: checked answers per key document and evidence version, the summary paragraph, the
# run record. Read off the log by kind, never materialized; deleted with a quoted document.
from ..overview import events as _overview_events  # noqa: E402,F401

# ── e2 — the name book's person corrections (canongraph/namebook.py) ──────────────────────────
# names_same · names_different: a person said two written names are (or are not) one thing; an AI
# app's proposal (payload.proposed) changes nothing until the person answers it; an undo is the same
# kind naming the event. Read off the log by the name book's derivation, never materialized, never a
# full replay. A correction names surfaces, not a document: it survives a redaction.
from .. import namebook as _namebook  # noqa: E402,F401
