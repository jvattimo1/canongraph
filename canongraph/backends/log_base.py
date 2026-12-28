import contextlib
import contextvars
import hashlib
import json
import os
import re
import unicodedata
from typing import Optional

# ONE definition of the enum matching rule, shared with validate_topology's collision check —
# see topology.enum_norm. topology.py imports nothing from canongraph, so this is acyclic.
from ..topology import enum_norm
from .kinds import KIND_REGISTRY

# Graph 2.0 L1 fix (C1/I4): a maintenance RUN (the table-links backfill) tags every event it
# appends with its run id, in `payload._prov.run`, so the run can be resumed and taken back EXACTLY
# — never an event a concurrent import (another thread / process: the context is not inherited)
# wrote meanwhile. Unset (the default) leaves every payload byte-identical.
_RUN_TAG: contextvars.ContextVar = contextvars.ContextVar("canongraph_run_tag", default=None)


def current_run_tag() -> Optional[str]:
    return _RUN_TAG.get()


@contextlib.contextmanager
def run_tag(tag: Optional[str]):
    token = _RUN_TAG.set(tag)
    try:
        yield tag
    finally:
        _RUN_TAG.reset(token)


class WriteLockTimeout(RuntimeError):
    """Raised when the write lock can't be acquired within the wait budget (engine busy).
    A RuntimeError subclass so callers (and the server's busy->429/503 mapping) catch it
    uniformly across every backend."""


# ── Entity identity: a pure function of the log ───────────────────────────────────────────
def deterministic_entity_id(entity_type: str, normalized_key: str) -> str:
    """THE id of an entity: `"<type>:" + sha256(type NUL normalized-natural-key)[:16]`.

    ⚠️ WHY IT IS NOT A uuid4 ANY MORE. A random id had to be REMEMBERED to be stable, so
    `entity_identifier` survived replay, and `rebuild(log) == projection` was only true against the
    existing database file: replaying the same log into an empty database minted a different id
    for every entity. The log alone was not a backup, and two peers syncing the same events could
    never agree on an id.

    WHAT GOES IN, AND WHY ONLY THAT. `(type, normalized natural key)` is exactly the identity slot
    `entity_identifier` is keyed by (`source='natural_key'`), so the id is 1:1 with the slot a
    uuid used to be minted for — deriving it changes no resolution decision anywhere.
    Deliberately NOT included: the event_id that first minted it. Event ids are local sequence
    numbers — a team-sync import appends a peer's events under NEW event ids — so salting with one
    would re-create the very disagreement this removes, and would make an entity re-created after
    a retraction depend on which event happened to come first. Aliases and merges need nothing
    here: they are redirects BETWEEN these ids, re-derived from their markers on every replay.

    16 hex chars (64 bits) per type: collision odds stay negligible far beyond a local memory's
    size, and the width distinguishes a derived id from a legacy 12-char uuid at a glance (and in
    `_rekey_legacy_entity_ids`, which relies on the two never colliding)."""
    digest = hashlib.sha256(f"{entity_type}\x00{normalized_key}".encode("utf-8")).hexdigest()
    return f"{entity_type}:{digest[:16]}"


# ── Canonical schema, shared by every LogStore backend ───────────────────────────────────
# Defined here (dep-free) so the embedded SQLite backend reuses the
# same migration ladder. The DDL is authored in Postgres dialect; SqliteLogStore translates it via _sqlite_ddl at apply time.

SCHEMA = """
CREATE TABLE IF NOT EXISTS event_log (
    event_id    BIGSERIAL PRIMARY KEY,
    ts          TIMESTAMPTZ NOT NULL DEFAULT now(),
    kind        TEXT NOT NULL,
    entity_type TEXT,
    entity_key  TEXT,
    payload     JSONB NOT NULL,
    source      TEXT,
    confidence  REAL,
    verified    BOOLEAN NOT NULL DEFAULT false
);
CREATE TABLE IF NOT EXISTS entity (
    entity_id   TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL,
    natural_key TEXT NOT NULL,
    properties  JSONB NOT NULL DEFAULT '{}'::jsonb
);
CREATE TABLE IF NOT EXISTS entity_identifier (
    entity_type TEXT NOT NULL,
    source      TEXT NOT NULL,
    source_id   TEXT NOT NULL,
    entity_id   TEXT NOT NULL,
    confidence  REAL NOT NULL DEFAULT 1.0,
    PRIMARY KEY (entity_type, source, source_id)
);
CREATE TABLE IF NOT EXISTS relationship (
    rel_key        TEXT NOT NULL,
    from_entity_id TEXT NOT NULL,
    to_entity_id   TEXT NOT NULL,
    properties     JSONB NOT NULL DEFAULT '{}'::jsonb,
    PRIMARY KEY (rel_key, from_entity_id, to_entity_id)
);
CREATE TABLE IF NOT EXISTS document (
    doc_id TEXT PRIMARY KEY,
    source TEXT,
    text   TEXT NOT NULL,
    links  JSONB NOT NULL DEFAULT '[]'::jsonb
);
"""

# Ordered schema migrations. Each entry is (version, DDL). Version 1 is the base schema,
# written idempotently (CREATE TABLE IF NOT EXISTS) so it applies cleanly to a database that
# predates migration tracking. To evolve the schema, append (2, "ALTER TABLE ..."), bump
# SCHEMA_VERSION, and the engine applies the gap in order at startup.
_MIGRATIONS = [
    (1, SCHEMA),
    # v2: projection watermark — how far the graph projection has caught up to the log, so a
    # failed projection (log ahead of a stale graph) is detectable instead of silent.
    (2, """
CREATE TABLE IF NOT EXISTS projection_state (
    id                      INT PRIMARY KEY,
    last_projected_event_id BIGINT NOT NULL DEFAULT 0,
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);
INSERT INTO projection_state (id) VALUES (1) ON CONFLICT (id) DO NOTHING;
"""),
    # v3: materialization watermark — how far the materialized entity/relationship/document
    # tables have caught up to the log. Distinct from last_projected_event_id (the GRAPH
    # projection watermark): this tracks the incremental MATERIALIZATION path. A full replay
    # resets it to head; an incremental apply advances it by the batch, so plain ingest applies
    # only NEW events to the existing tables (O(batch)) instead of truncate-and-replay-all.
    (3, """
ALTER TABLE projection_state ADD COLUMN IF NOT EXISTS last_materialized_event_id BIGINT NOT NULL DEFAULT 0;
"""),
    # v4: idempotency key (Fable #17 — team sync). A content-hash of each event's logical
    # identity, stamped at append time (see event_idem_key), so a teammate importing a signed log
    # segment can dedup events they already hold and re-importing is a no-op. It is a DEDICATED
    # indexed column (NOT rideng in payload._prov) so existing _prov-shape assertions stay exact
    # and the key is queryable. NULLABLE: legacy rows predate it (they never dedup on import — they
    # are local-only anyway), so no backfill is required.
    (4, """
ALTER TABLE event_log ADD COLUMN IF NOT EXISTS idem_key TEXT;
CREATE INDEX IF NOT EXISTS event_log_idem_key_idx ON event_log (idem_key);
"""),
    # v5 (SF-2 — pre-launch scale audit): secondary indexes on the relationship ENDPOINT columns.
    # The relationship PK is (rel_key, from_entity_id, to_entity_id) — leading column rel_key — so a
    # query filtering on the endpoints ALONE (relationships_with_endpoints, relationships_by_triples,
    # _replay_merge's "WHERE from_entity_id=? OR to_entity_id=?", and _compute_changed's O(batch)
    # endpoint sweep that runs on EVERY incremental projection) could not use the PK and full-table
    # scanned. These restore the claimed "keyed on the indexed endpoint columns" access. Idempotent
    # (IF NOT EXISTS) and dialect-neutral — the same DDL applies on Postgres and (via _sqlite_ddl,
    # which leaves it untouched) SQLite.
    (5, """
CREATE INDEX IF NOT EXISTS relationship_from_entity_id_idx ON relationship (from_entity_id);
CREATE INDEX IF NOT EXISTS relationship_to_entity_id_idx ON relationship (to_entity_id);
"""),
    # v6: automated pruning (Fable #20 — reversible soft demote). A `demoted` flag on each
    # materialized row, set/unset by appended `demotion`/`promotion` markers (see _validate_event).
    # Default false, so legacy rows and every non-demoted fact are unaffected. NOT part of any
    # ON CONFLICT ... SET list, so a re-ingest of a demoted fact never un-demotes it; a full replay
    # re-derives it from the markers, so it survives a cold rebuild. Appended AFTER the v5 rel-index
    # migration (audit SF-2) so the ladder stays ordered + idempotent on a pre-existing populated DB.
    (6, """
ALTER TABLE entity ADD COLUMN IF NOT EXISTS demoted BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE relationship ADD COLUMN IF NOT EXISTS demoted BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE document ADD COLUMN IF NOT EXISTS demoted BOOLEAN NOT NULL DEFAULT false;
"""),
    # v7 (P4 review, perf finding): PARTIAL indexes on `demoted` (WHERE demoted only — the row set
    # is normally tiny/empty) so has_active_demotions()'s existence check is a real index lookup,
    # not a sequential scan over the whole entity/relationship/document table in the common case
    # (nothing demoted) that auto_promotions() runs on EVERY ingest. Dialect-neutral: partial
    # indexes are supported by both Postgres and SQLite, and this DDL needs no _sqlite_ddl
    # translation (no BOOLEAN literal, no JSONB, etc.).
    (7, """
CREATE INDEX IF NOT EXISTS entity_demoted_idx ON entity (entity_id) WHERE demoted;
CREATE INDEX IF NOT EXISTS relationship_demoted_idx ON relationship (rel_key, from_entity_id) WHERE demoted;
CREATE INDEX IF NOT EXISTS document_demoted_idx ON document (doc_id) WHERE demoted;
"""),
    # v8 (Tier 1 #5 -- confidence-floor write-time guard): a per-entity `property_confidence` JSONB
    # column, PERSISTING the winning confidence of each currently-materialized property alongside
    # its value. Needed for the entity-property fold to stay a PURE function of (prior materialized
    # state, next event): fold_entity_properties() (below) decides whether a new event's value wins
    # PER PROPERTY by comparing its confidence to the CURRENT value's recorded confidence, so that
    # decision must be resumable from persisted state, not re-derived from the whole log, or
    # apply_incremental() (resumes from a watermark) could disagree with a full replay() (folds from
    # empty). Default '{}' -- a pre-existing row upgrades with NO known per-property confidence for
    # its CURRENT values, which the fold treats as trusted (the same "None is never-low" convention
    # entity_property_confidence/_fold_conf already use) -- i.e. NO retroactive guarding of history
    # written before this migration; only a NEW below-floor write is ever guarded against clobbering
    # a value already on the row.
    (8, """
ALTER TABLE entity ADD COLUMN IF NOT EXISTS property_confidence JSONB NOT NULL DEFAULT '{}'::jsonb;
"""),
    # v9 (Task 7 -- extraction-coverage probe): a per-document `extraction_meta` JSONB column
    # recording what the CALLER reported about how this document's text was produced -- notably
    # how many embedded assets (images/figures/diagrams) the source carried and how many of them
    # were actually READ. The engine never sees the file (ingest_document takes TEXT), so it can
    # neither measure nor verify this; it is a caller assertion carried faithfully, exactly like
    # `source` and `confidence` already are.
    #
    # It lives on the DOCUMENT ROW (mirroring `links`, which is likewise caller-supplied payload
    # data materialized onto the row) rather than being re-derived from the log on read, because
    # the question it answers -- "did anything in this document go unread?" -- is asked LONG after
    # the write, by get_document, and a log fold there would be O(log) on a paging read path.
    # Last write wins per doc_id, like text/source/links: the row describes the LATEST extraction
    # of that document, not a history of extractions (the log keeps that).
    #
    # Default '{}' -- every pre-existing row upgrades to "nothing was reported", which is honestly
    # distinct from "nothing was missed" and is exactly why an absent/empty meta NEVER warns.
    (9, """
ALTER TABLE document ADD COLUMN IF NOT EXISTS extraction_meta JSONB NOT NULL DEFAULT '{}'::jsonb;
"""),
    # v10 (Vault Task 4 -- document versions + persisted chunks): the two tables a CITATION can
    # point at. Until now a document's chunk boundaries existed only for the duration of a
    # projection pass -- `Projector._prepare_documents` re-ran `chunk_text(document.text)` every
    # time -- so there was no durable object to cite. A re-parse that shifted one boundary
    # silently repointed every later citation at different text, which is fatal in a product whose
    # claim is that a search result resolves to the exact span it came from.
    #
    # Both tables are DERIVED, not authoritative: they are written ONLY by the `apply` callables of
    # the `document_version_created` / `chunk_set_created` kinds (backends/kinds.py), so
    # `rebuild_from_log()` reconstructs them exactly. Nothing on the write path INSERTs into them
    # directly -- a row that a rebuild cannot reproduce would vanish on the next rebuild and take
    # its citations with it.
    #
    # `document_version` -- one row per INGEST of a doc_id, ordinal 1.. in append order. It is not
    # a diff and not a copy of the text (`document.text` already holds the current body): it is the
    # stable anchor a chunk hangs off. `asset_id` is NULL for direct-text ingest (`ingest_document`
    # takes text, never a file) and carries the AssetStore's content address when the text came out
    # of a stored file. `content_sha256` is what lets a reader prove the chunks still describe the
    # CURRENT text (the projector checks exactly this before trusting them).
    #
    # `document_chunk` -- the persisted boundaries themselves, one row per chunk, keyed by the
    # content-addressed `chunk_id` (vault/ids.py: position AND a hash of the text). Chunk text is
    # stored rather than recomputed BECAUSE recomputation is the failure being fixed; it costs a
    # second copy of the body, which is the honest price of a citation that cannot drift. Rows of
    # SUPERSEDED versions are deliberately kept: a citation made against v1 must keep resolving to
    # the text it was actually made from after the doc is re-ingested as v2.
    #
    # NO foreign keys, matching the rest of this schema: a rebuild replays the log in event order
    # and must be free to construct these rows without FK ordering constraints.
    (10, """
CREATE TABLE IF NOT EXISTS document_version (
    document_version_id TEXT PRIMARY KEY,
    doc_id              TEXT NOT NULL,
    ordinal             BIGINT NOT NULL,
    asset_id            TEXT,
    content_sha256      TEXT NOT NULL,
    source              TEXT
);
CREATE INDEX IF NOT EXISTS document_version_doc_idx ON document_version (doc_id, ordinal);
CREATE TABLE IF NOT EXISTS document_chunk (
    chunk_id            TEXT PRIMARY KEY,
    document_version_id TEXT NOT NULL,
    doc_id              TEXT NOT NULL,
    chunk_index         BIGINT NOT NULL,
    text                TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS document_chunk_version_idx
    ON document_chunk (document_version_id, chunk_index);
CREATE INDEX IF NOT EXISTS document_chunk_doc_idx ON document_chunk (doc_id);
"""),
    # v11 (Vault Task 4b -- citation offsets): where each chunk BEGINS AND ENDS in its document's
    # text. `document.text[char_start:char_end]` IS the chunk, so a consumer can highlight the
    # exact source region a passage came from -- the thing the product actually promises, and the
    # form Task 5's citations take.
    #
    # These columns could not exist before the chunker was rewritten (canongraph/chunk.py). The
    # old one stripped each sentence, rejoined with single spaces, and PREPENDED the previous
    # chunk's tail as overlap, so a chunk was generally not a contiguous substring of the source:
    # against a document with double spaces, ZERO chunks appeared verbatim in it, chunk 0
    # included. There was no honest (start, end) pair to store. `chunk_spans` now SELECTS spans,
    # and vault/documents.py derives the stored text from the stored span so the two cannot
    # disagree.
    #
    # NULLABLE, and deliberately NOT backfilled. A row written before this migration came from
    # the transforming chunker, and there is no offset pair that would be TRUE of it -- computing
    # one from today's chunker would point a citation at a span that is not the text the row
    # holds, which is worse than admitting the offset is unknown. A re-ingest of the document
    # writes a new version WITH offsets; readers treat NULL as "not citable by span, only by
    # text". This also keeps an older peer's log segment importable over team sync unchanged
    # (kinds._validate_chunk_set_created validates the offsets only when they are present).
    (11, """
ALTER TABLE document_chunk ADD COLUMN IF NOT EXISTS char_start BIGINT;
ALTER TABLE document_chunk ADD COLUMN IF NOT EXISTS char_end BIGINT;
"""),
    # v12 (Plan 3 -- multi-format extraction): WHICH PARSER produced this version's text.
    #
    # It lives on `document_version` rather than in a separate parse-artifact table because a
    # version IS one parse: it is created exactly when a document's text is produced, and
    # re-parsing with a better parser already yields a new version through the existing
    # mechanism. A separate table would be a second row per parse, 1:1 with the first, with no
    # writer that creates one without the other. Independent parse-artifact versioning only earns
    # its keep when a re-parse happens WITHOUT a re-ingest, which nothing does yet.
    #
    # NULLABLE and not backfilled: no parser name is TRUE of a version whose text arrived through
    # `ingest_document` directly, and inventing one would falsify provenance on exactly the rows
    # whose origin we do not know.
    (12, """
ALTER TABLE document_version ADD COLUMN IF NOT EXISTS parser TEXT;
ALTER TABLE document_version ADD COLUMN IF NOT EXISTS parser_version TEXT;
ALTER TABLE document_version ADD COLUMN IF NOT EXISTS page_count BIGINT;
"""),
    # v13 (Plan 3 -- citation metadata): WHERE IN ITS SOURCE a chunk came from.
    #
    # `page` and `heading_path` exist for the citation UI as much as for retrieval: a passage the
    # user can act on says "page 4, Architecture > Retention", not "characters 4180-5230". They are
    # STRUCTURAL -- read off the document's own headings and pagination by the extractor, never
    # generated -- because the engine does not call an LLM and a generated label would be a claim
    # the source never made.
    #
    # They live on `document_chunk` rather than on a section table because a section is not
    # separately addressable: nothing points at one, cites one, or reads one. Chunking already
    # resolves each chunk to exactly ONE section (chunk.chunk_spans_structured never lets a chunk
    # straddle a heading), so the section's identity is a per-chunk fact with no independent
    # lifetime, and a second table would be rows nobody selects joined to rows everybody does.
    #
    # Only the heading/level/page of that section are stored. Its own start/end are deliberately
    # NOT: they are already implied by the chunk's `char_start`/`char_end`, and a second copy is a
    # second source of truth for one fact -- exactly the drift the v11 offsets exist to remove.
    #
    # NULLABLE and deliberately NOT backfilled. A plain-text document HAS no page and no heading,
    # and a placeholder ("page 1", "") would make every citation on it assert structure its source
    # never had -- the same reason v12's parser columns stay NULL for text that arrived as text.
    # Rows written before this migration keep NULL for the same reason: the sections they were cut
    # against were never recorded, so there is no heading that is TRUE of them, and a re-ingest is
    # what earns a document its structure back.
    (13, """
ALTER TABLE document_chunk ADD COLUMN IF NOT EXISTS page BIGINT;
ALTER TABLE document_chunk ADD COLUMN IF NOT EXISTS heading_path TEXT;
"""),
    # v14 (Plan 4 -- the proposal queue): SUGGESTED changes awaiting review, and the spans that
    # justify accepted ones.
    #
    # `proposal` is deliberately NOT part of the graph. A proposal is a fact nobody has asserted
    # yet; writing it into the graph at low confidence would make it findable by search and
    # traversable by describe_entity, which is exactly what an unreviewed LLM extraction must not
    # be. It lives here until a human or agent accepts it, at which point the REAL fact event is
    # appended alongside a `proposal_resolved` -- the row is never mutated into a fact.
    #
    # `status` is materialized rather than folded on read because the review surface pages over
    # pending proposals constantly and a log fold there would be O(log) per page.
    #
    # `assertion_evidence` is the table Plan 2 deferred: it links a graph fact to the chunk span
    # that justified it, and it was meaningless until facts began arriving FROM documents, which
    # is what this plan creates. NO foreign keys, matching the rest of this schema -- a rebuild
    # replays in event order and must construct rows without FK ordering constraints.
    (14, """
CREATE TABLE IF NOT EXISTS proposal (
    proposal_id  TEXT PRIMARY KEY,
    origin       TEXT NOT NULL,
    status       TEXT NOT NULL,
    change       JSONB NOT NULL,
    evidence     JSONB NOT NULL DEFAULT '[]'::jsonb,
    rationale    TEXT,
    actor        TEXT,
    resolved_by  TEXT,
    resolved_at  TIMESTAMPTZ,
    -- The REVIEWER's reason, kept apart from the PROPOSER's `rationale` above. "Why was this
    -- suggested" and "why was it declined" are two different statements, and the pair only reads
    -- as an argument if both survive: folding the rejection into `rationale` would overwrite the
    -- more informative half of the record with the terser one.
    resolution_reason TEXT
);
CREATE INDEX IF NOT EXISTS proposal_status_idx ON proposal (status, origin);
CREATE TABLE IF NOT EXISTS assertion_evidence (
    evidence_id  TEXT PRIMARY KEY,
    subject      TEXT NOT NULL,
    chunk_id     TEXT NOT NULL,
    doc_id       TEXT NOT NULL,
    char_start   BIGINT,
    char_end     BIGINT,
    proposal_id  TEXT
);
CREATE INDEX IF NOT EXISTS assertion_evidence_subject_idx ON assertion_evidence (subject);
CREATE INDEX IF NOT EXISTS assertion_evidence_doc_idx ON assertion_evidence (doc_id);
"""),
    # v15 (Phase 1 -- deterministic entity ids). The DDL is only an index: the re-key of a legacy
    # uuid-minted database rides this version as a DATA migration (see `_DATA_MIGRATIONS` and
    # `LogStoreBase._rekey_legacy_entity_ids`), applied in the SAME transaction as this DDL and the
    # version stamp, so a crash can never leave half the ids re-keyed with the version recorded.
    # The index serves that re-key and `_follow_merged`'s by-id lookups alike.
    (15, """
CREATE INDEX IF NOT EXISTS entity_identifier_entity_idx ON entity_identifier (entity_id);
"""),
    # v16 (Phase 1 -- the mention table): WHICH ENTITIES A CHUNK MENTIONS, keyed by the one chunk
    # id every index shares. This is the join that makes retrieval graph-aware: `search` asks it
    # for the entities behind each passage, and the graph prior scores passages by it.
    #
    # Two sources, recorded as such so neither can masquerade as the other:
    #   * 'evidence' — an ACCEPTED fact's evidence span: chunk-level and span-precise, the entity
    #     really is named there (a human or the review policy accepted the span as the reason);
    #   * 'link'     — a document's caller-supplied `links`: document-level by construction (the
    #     caller said "this document is about X"), applied to every chunk of the current version,
    #     exactly as the old MENTIONS edges were.
    # A DERIVED projection like every other table here: rebuilt from the log (assertion_evidence +
    # documents) on replay, maintained per changed document on ingest. NULL spans for 'link' rows —
    # no span is true of a document-level claim.
    (16, """
CREATE TABLE IF NOT EXISTS mention (
    chunk_id    TEXT NOT NULL,
    entity_id   TEXT NOT NULL,
    doc_id      TEXT NOT NULL,
    char_start  BIGINT,
    char_end    BIGINT,
    source      TEXT NOT NULL,
    PRIMARY KEY (chunk_id, entity_id, source)
);
CREATE INDEX IF NOT EXISTS mention_entity_idx ON mention (entity_id);
CREATE INDEX IF NOT EXISTS mention_doc_idx ON mention (doc_id);
"""),
    # v17 (Phase 3a -- linked mentions): a third `mention` source, 'linked' (the chunk's own words
    # name the entity; canongraph/linker.py). No DDL — the table already takes any source — but
    # every memory written before it has no linked rows, and nothing incremental would ever add
    # them for documents that do not change. Zeroing the projection watermark is how this engine
    # says "re-derive every projection from the log": the next open's catch-up path
    # (server._catch_up_projection) and, failing that, the next projection's zero-watermark branch
    # both rebuild — so an existing memory gains linked mentions on first open, from the log.
    (17, """
UPDATE projection_state SET last_projected_event_id = 0 WHERE id = 1;
"""),
    # v18 (Phase 4 -- the living schema). Two derived additions:
    #   * assertion_evidence is keyed by ENTITY ID, not only by the `type:display-name` subject
    #     string. A subject string breaks the moment a type is renamed or an entity merged (the
    #     string still names the old type / the loser), orphaning the citation. The id columns are
    #     filled at materialization (the entity the accepted change is ABOUT, or both endpoints +
    #     rel_key of an edge) and re-pointed through merges/aliases at the end of every replay.
    #     `subject` stays, as the human-readable label and the fallback for old rows.
    #   * property_quarantine holds the values a `property_retyped` coercion rule REFUSED — kept
    #     raw and flagged, never dropped. Derived (cleared + re-filled by every replay).
    # The DATA step resets the projection watermark when evidence rows exist, so the next open
    # rebuilds from the log and fills the new columns for every existing citation (the tested
    # upgrade path, see server._catch_up_projection).
    (18, """
ALTER TABLE assertion_evidence ADD COLUMN IF NOT EXISTS entity_id TEXT;
ALTER TABLE assertion_evidence ADD COLUMN IF NOT EXISTS rel_key TEXT;
ALTER TABLE assertion_evidence ADD COLUMN IF NOT EXISTS from_entity_id TEXT;
ALTER TABLE assertion_evidence ADD COLUMN IF NOT EXISTS to_entity_id TEXT;
CREATE INDEX IF NOT EXISTS assertion_evidence_entity_idx ON assertion_evidence (entity_id);
CREATE INDEX IF NOT EXISTS assertion_evidence_edge_idx
    ON assertion_evidence (rel_key, from_entity_id, to_entity_id);
CREATE TABLE IF NOT EXISTS property_quarantine (
    entity_id   TEXT NOT NULL,
    property    TEXT NOT NULL,
    event_id    BIGINT NOT NULL,
    raw_value   JSONB,
    to_type     TEXT NOT NULL,
    rule        TEXT NOT NULL,
    PRIMARY KEY (entity_id, property, event_id)
);
"""),
]

# Versions that also carry a DATA step, run inside the migration's own transaction after its DDL.
# Named here (not inferred) so a backend can't silently skip one: both LogStore migrate() loops
# consult this set.
_DATA_MIGRATIONS = frozenset({15, 18})
SCHEMA_VERSION = _MIGRATIONS[-1][0]

# Tables that must physically exist for the engine to operate. schema_is_current() verifies
# these are present, so a dropped table isn't masked by an up-to-date version integer.
_REQUIRED_TABLES = frozenset({
    "event_log", "entity", "entity_identifier", "relationship", "document",
    "schema_version", "projection_state",
    # Derived (v10) but REQUIRED: the projector reads document_chunk to decide what to index, so a
    # dropped table must surface as schema drift here rather than as silently unchunked documents.
    "document_version", "document_chunk",
    # Derived (v14) and likewise REQUIRED: a dropped `proposal` table would make every pending
    # proposal silently vanish from the review surface — a queue that looks EMPTY is indistinguishable
    # from one that was never written, so the drift has to surface as drift.
    "proposal", "assertion_evidence",
    # Derived (v16) and REQUIRED: `search` joins passages to entities through it; a dropped table
    # would make every passage report no mentions and silently turn the graph prior off.
    "mention",
    # Derived (v17): the quarantined values of a retyped property. REQUIRED for the same reason as
    # `proposal` — a missing table would make every quarantined value silently vanish.
    "property_quarantine",
})


def evidence_doc_like_patterns(doc_id: str):
    """The LIKE patterns that must ALL be tried to find every payload citing `doc_id`.

    `_purge_evidence_for_document` narrows the events it inspects with a LIKE over the serialized
    payload before running the precise per-span check. That prefilter used the RAW doc_id, and the
    embedded backend serializes payloads with `json.dumps(...)` at its default `ensure_ascii=True`
    — so a doc_id like `contrat-café.pdf` is stored as `contrat-caf\\u00e9.pdf` and NEVER matched
    its own payload. The spans were left in the log, and the next `rebuild_from_log()` re-derived
    every citation into a document the user had asked to forget. Silent, and specific to non-ASCII
    names, which is why it survived a suite full of ASCII doc ids.

    Both forms are returned (deduped, so the ASCII case is one pattern exactly as before): the raw
    text, which is what Postgres' JSONB renders back as, and the JSON-escaped inner form, which is
    what SQLite holds. Widening is always SAFE — the prefilter is an optimisation only, and the
    per-span `s.get("doc_id") != doc_id` check behind it decides what is actually stripped. That is
    also why LIKE metacharacters in a doc_id (`%`, `_`) are deliberately left unescaped: they can
    only widen the candidate set, never narrow it, and correctness does not live here.
    """
    raw = f'%"doc_id"%{doc_id}%'
    escaped = f'%"doc_id"%{json.dumps(doc_id)[1:-1]}%'
    return [raw] if escaped == raw else [raw, escaped]


def _chunk_offsets(chunk):
    """The `(char_start, char_end)` a chunk payload declares, or `(None, None)`.

    Shared by both backends so the two dialects cannot drift on what an offset-less chunk
    means. Absence is the honest answer for a chunk written before the chunker became
    span-selecting (see the v11 migration): there is no offset pair that is TRUE of such a row,
    so it stores NULL rather than a plausible-looking guess a citation would then trust.
    kinds._validate_chunk_set_created has already rejected a present-but-malformed pair at append
    time, so anything reaching here is either both-ints or absent."""
    start, end = chunk.get("char_start"), chunk.get("char_end")
    if start is None or end is None:
        return None, None
    return int(start), int(end)


def _chunk_site(chunk):
    """The `(page, heading_path)` a chunk payload declares — WHERE IN THE SOURCE it came from — or
    `(None, None)`.

    The sibling of `_chunk_offsets`, and shared for the same reason: two dialects that each decided
    for themselves what an absent field means would drift, and this one's absent case is the common
    one. Every chunk of a plain-text document omits both (it has no page and no heading), as does
    every chunk written before the v13 migration, and NULL is the honest record of that — see the
    migration for why a placeholder would be worse than a blank.

    An empty `heading_path` collapses to None so the "no heading" case has exactly ONE
    representation in the column, rather than a reader having to test for both."""
    page = chunk.get("page")
    return (None if page is None else int(page)), (chunk.get("heading_path") or None)


# ── Extraction coverage (Task 7) ─────────────────────────────────────────────────────────────
# What the CALLER reports about how a document's text was produced. The engine never receives the
# file — `ingest_document` takes TEXT — so it cannot measure any of this and does not pretend to.
# See _validate_extraction_meta for the (deliberately shallow) validation boundary.
_MAX_EXTRACTION_META_BYTES = 4096


def _validate_extraction_meta(meta) -> None:
    """Structural-only validation of a document event's `extraction_meta`.

    THE HONEST FRAME: `extraction_meta` is a CLAIM, not a measurement — the same category as
    `source` ("pasted note") and `confidence` (0.9), both of which the engine has always carried
    without adjudicating. A caller that says `{"assets": 0}` about a diagram-heavy PDF is wrong in
    exactly the way a caller that says `confidence: 1.0` about a guess is wrong, and the fix is the
    same one this codebase already uses: record the claim, attribute it, and let provenance tools
    act on the origin. So NOTHING here checks whether the numbers are true, and no key is required.

    What IS enforced is only what keeps the log and the document row well-formed:
      * a dict (a scalar or list would break the JSONB column and every reader of it),
      * JSON-serializable (it is stored as JSON on the row and hashed into the idempotency key),
      * bounded (it is echoed back in responses and materialized on the row — an unbounded blob
        here would be a cheap way to bloat both).
    Unknown keys are ACCEPTED, deliberately: advisory beats strict everywhere on this write path,
    and a caller describing its extractor in richer terms than the engine knows about is doing the
    right thing, not a schema violation."""
    import json
    if not isinstance(meta, dict):
        raise ValueError(
            f"document payload.extraction_meta must be an object, got {type(meta).__name__}")
    try:
        blob = json.dumps(meta, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    except (TypeError, ValueError) as e:
        raise ValueError(f"document payload.extraction_meta must be JSON-serializable: {e}")
    nbytes = len(blob.encode("utf-8"))
    if nbytes > _MAX_EXTRACTION_META_BYTES:
        raise ValueError(
            f"document payload.extraction_meta too large: {nbytes} bytes "
            f"(max {_MAX_EXTRACTION_META_BYTES}) — it describes the extraction, it is not a place "
            f"to store extracted content")


# ── Confidence-floor write-time guard (Tier 1 #5) ────────────────────────────────────────────
# The entity-property fold both backends' replay()/apply_incremental() use to merge a NEW event's
# `properties` onto the entity's already-materialized (properties, property_confidence). A PURE
# function of its inputs (no I/O, no clock, no randomness) so it folds identically regardless of
# WHICH path calls it (a full replay() from empty state, or apply_incremental() resuming from a
# watermark) -- the load-bearing property for the apply_incremental() == rebuild_from_log()
# equivalence invariant. See the v8 migration (above) for why the winning confidence must be
# PERSISTED (entity.property_confidence) rather than re-derived from the log on every fold.

def fold_entity_properties(existing_props: dict, existing_conf: dict, new_props: dict,
                            new_conf, floor: float):
    """Per-property confidence-aware fold: given an entity's CURRENT materialized
    ``(existing_props, existing_conf)`` and a new `entity` event's ``new_props`` (its
    payload.properties dict) + ``new_conf`` (the event's single top-level `confidence`, applying
    to every property it asserts), decide -- PER PROPERTY the event mentions -- whether the new
    value wins or the current one is kept (DECISION: GUARD, Tier 1 #5):

      - ``new_conf`` is None or >= ``floor``      -> the new value ALWAYS wins (a confident write
                                                      or correction always applies -- unchanged
                                                      last-write-wins behavior for the common case).
      - ``new_conf`` < ``floor`` (an unsure/'rumor' update) AND the property already has a value
        whose recorded confidence is trusted (None, or >= ``floor``)
                                                   -> KEEP the current (value, confidence) -- a
                                                      guess must never clobber a trusted fact. The
                                                      unsure event is NOT applied to this property,
                                                      but it stays in the append-only log/history
                                                      untouched -- nothing is lost, it's simply not
                                                      surfaced as the current value.
      - ``new_conf`` < ``floor`` AND the property has NO current value, or its current value is
        ALSO below ``floor``                       -> the new value wins (a guess may fill an empty
                                                      property, or replace another guess).

    A property `new_props` does NOT mention is left completely untouched in the returned dicts
    (per-property merge; this function must never be used to wholesale-replace an entity's
    properties with only what one event asserts). ``None`` confidence is treated as trusted/
    never-low throughout -- the same convention ``entity_property_confidence``/prune's
    ``_fold_conf`` already use for a plain write with no explicit confidence.

    Pure: never mutates ``existing_props``/``existing_conf``; returns brand new
    ``(merged_properties, merged_property_confidence)`` dicts."""
    merged_props = dict(existing_props)
    merged_conf = dict(existing_conf)
    for p, v in new_props.items():
        had_value = p in existing_props
        cur_conf = existing_conf.get(p)
        if new_conf is None or new_conf >= floor:
            merged_props[p] = v
            merged_conf[p] = new_conf
        elif had_value and (cur_conf is None or cur_conf >= floor):
            continue   # GUARD: an unsure update never overwrites a trusted current value
        else:
            merged_props[p] = v
            merged_conf[p] = new_conf
    return merged_props, merged_conf


def default_confidence_floor(env=None) -> float:
    """The confidence floor a materialization call (replay()/apply_incremental()) falls back to
    when its caller doesn't pass an explicit `floor` -- the ENV-ONLY half of the effective
    demote-floor precedence (`profile.effective_capture_config`/`prune._demote_floor`): built-in
    default (0.35) < CG_PRUNE_MIN_CONFIDENCE / legacy CANONGRAPH_DEMOTE_FLOOR env. NOT profile.json
    aware -- a bare LogStore has no profile `root` to read one from; server.py's write paths (which
    DO know the active profile) pass the fully profile<env-resolved floor explicitly via
    `_demote_floor()`, so this default only governs a caller that talks to a LogStore directly
    (tests, or the CLI, which has not yet been wired to pass a profile-aware floor here -- see the
    Tier 1 #5 report)."""
    from ..profile import resolve_capture_config
    return resolve_capture_config(None, env=env)["demote_floor"]


# ── Personal-name identity folding (opt-in via a topology's `personal_name_keys`) ─────────
# "Smith, John" and "John Smith" are one person; every CSV/CRM export produces the inverted
# form, so it is the highest-volume duplicate class in name-keyed data. The fold below is
# deliberately narrow — see LogStoreBase._fold_personal_name for the full bail-out list.

# Max whitespace tokens allowed on EITHER side of the comma. "van der berg, jan willem" is 3+2
# and folds; "smith, jones & partners llp" is over the limit on the right (and also carries org
# markers). Longer phrases are organizations/titles/lists, not "Last, First".
_PERSONAL_NAME_MAX_TOKENS = 3

# Tokens that mean "this is an organization, not a person". Their presence on EITHER side of the
# comma vetoes the fold outright, so an org name sitting in a person-typed field ("acme, inc.",
# "smith, jones & co", "hooli, llc") is left byte-identical rather than reordered into a
# fabricated identity. Matched against whole normalized tokens, so a person legitimately named
# e.g. "Coe" or "Ang" is unaffected. Kept as bare + dotted forms because `_normalize` does not
# strip punctuation.
_ORG_NAME_MARKERS = frozenset({
    "inc", "inc.", "incorporated", "llc", "l.l.c.", "llp", "lp", "plc", "pllc",
    "ltd", "ltd.", "limited", "co", "co.", "corp", "corp.", "corporation", "company",
    "gmbh", "ag", "sa", "s.a.", "nv", "n.v.", "bv", "b.v.", "ab", "as", "oy", "pty", "kk",
    "&", "and", "group", "holdings", "partners", "associates", "trust", "fund", "capital",
    "ventures", "university", "institute", "foundation", "society", "association",
    "brothers", "bros", "bros.", "sons", "daughters", "college", "school", "hospital",
    "bank", "insurance", "systems", "solutions", "technologies", "labs", "industries",
})

# A name-shaped token: STARTS with a letter (any script), then letters plus only the punctuation
# real names carry — hyphen ("jean-luc"), apostrophe ("o'brien" / "o’brien"), period ("q."), and
# combining marks NFKC may leave behind. Anything else — digits, '=', '\x1f', '&', '/', '(' —
# vetoes the fold, which is also what stops it mangling an already-DERIVED key like "name=smith".
_NAME_TOKEN_RE = re.compile(r"^[^\W\d_](?:[^\W\d_]|[-'’.̀-ͯ])*$", re.UNICODE)


class LogStoreBase:
    """Backend-agnostic event validation + identity derivation shared by all LogStores.
    Subclasses implement the SQL-touching methods (append/replay/resolve/watermark/etc.)."""

    def _init_identity(self, resolution=None, entity_types=None, relationships=None, *,
                       personal_names=None, property_synonyms=None, rel_synonyms=None,
                       entity_properties=None, rel_properties=None,
                       entity_enums=None, rel_enums=None,
                       type_ids=None, retired_types=None, coercions=None):
        # Phase 4 (schema_log): {type key -> lineage id} for RENAMED types only ({} otherwise, so
        # minting is byte-identical for every never-renamed memory); the retired type keys (new
        # facts of these types are refused at append, their data still materializes); and
        # {type: {property: (column type, coercion rule)}} applied at materialization.
        self._type_ids = dict(type_ids or {})
        self._retired_types = frozenset(retired_types or ())
        self._coercions = {k: dict(v) for k, v in (coercions or {}).items() if v}
        self.resolution = resolution or {}
        self._entity_types = set(entity_types) if entity_types is not None else None
        self._relationships = dict(relationships) if relationships is not None else None
        # {entity_type: [identity property names whose values are PERSONAL names]} — the
        # topology's OPT-IN `personal_name_keys`. Empty ({}) unless a topology opts a type in,
        # which is what keeps derive_key byte-identical for every existing profile.
        self.personal_names = {k: frozenset(v) for k, v in (personal_names or {}).items() if v}
        # Vocabulary discipline (Task 3a). property_synonyms: {entity_type: {alt: canonical}};
        # rel_synonyms: {alt_rel_key: declared rel_key} — both consumed by canonicalize_payload
        # at APPEND time only. entity_properties / rel_properties are the DECLARED vocabularies
        # ({type_or_rel_key: frozenset(props)}), present only when a topology is bound — None
        # means legacy/no-topology and disables the unknown-property check entirely.
        self.property_synonyms = {k: dict(v) for k, v in (property_synonyms or {}).items() if v}
        self.rel_synonyms = dict(rel_synonyms or {})
        self._entity_properties = ({k: frozenset(v) for k, v in entity_properties.items()}
                                   if entity_properties is not None else None)
        self._rel_properties = ({k: frozenset(v) for k, v in rel_properties.items()}
                                if rel_properties is not None else None)
        # Value discipline (Task 5). {type_or_rel_key: {property: [declared members]}} — the
        # topology's OPT-IN `enums`, consumed by canonicalize_payload at APPEND time only.
        # Empty ({}) unless a topology opts a property in, which is what keeps the write path
        # byte-identical for every existing profile. `_enum_index` is the same declaration
        # pre-reduced to {normalized member -> declared member} so the per-value snap is a dict
        # lookup rather than a rescan of the member list.
        self.entity_enums = {k: {p: list(v) for p, v in m.items() if v}
                             for k, m in (entity_enums or {}).items() if m}
        self.rel_enums = {k: {p: list(v) for p, v in m.items() if v}
                          for k, m in (rel_enums or {}).items() if m}
        self._enum_index = {
            kind: {tkey: {p: {enum_norm(m): m for m in members if isinstance(m, str)}
                          for p, members in pmap.items()}
                   for tkey, pmap in decl.items()}
            for kind, decl in (("entity", self.entity_enums),
                               ("relationship", self.rel_enums))}

    def canonicalize_payload(self, kind: str, entity_type, payload):
        """Fold topology-declared vocabulary to its canonical form (Tasks 3a and 5) — BEFORE
        validation, idem-key hashing, and append, so the LOG stores the canonical shape and
        replay stays a pure fold of stored payloads (never re-derived at materialization or
        projection time; a later synonym/enum edit changes ZERO historical behavior).

        Runs on EVERY normal write path — server ingest, CLI ingest, drain_inbox, transcripts —
        because they all reach the log through `append_events`, on both backends. The ONE
        deliberate bypass is team-sync import (`append_events(canonicalize=False)`), whose
        content-addressed idem-key dedup requires stored bytes to match wire bytes exactly; the
        sender already canonicalized under its own topology at original append time.

        Folds, all no-ops when nothing applies (the SAME payload object is returned, so legacy
        paths and no-topology stores stay byte-identical):
          * entity property-KEY synonyms (EntityDef.synonyms) — folded ONLY when the canonical
            key is absent from the event; if both are present, the canonical value wins and the
            synonym stays under its raw key (canonicalization must never destroy data — the
            raw key then trips the unknown-property advisory instead);
          * property VALUE normalization (Task 5) — enum snap + trim, see
            `_normalize_property_values`. Runs AFTER the key fold, and it must: an enum is
            declared against the CANONICAL key, so a value arriving under a synonym
            (`title: "Series A"` for canonical `stage`) would never find its enum otherwise;
          * relationship-type synonyms (RelationshipDef.synonyms) — rel_key rewritten;
          * reversed-edge auto-flip — ONLY when the declared endpoint types are ASYMMETRIC
            (from_type != to_type) and the event's endpoints are EXACTLY the declared pair
            reversed. Self-type edges have no detectable reversal (their endpoint pair is
            symmetric), and any other mismatch still hard-fails _validate_event unchanged.

        Pure: never mutates the caller's payload; returns a new dict only when a fold fired.
        (Callers rely on this — `ingest`'s advisories re-derive what happened here from the
        UNMODIFIED event list, which is why `enum_violations` exists as a sibling.)"""
        if not isinstance(payload, dict):
            return payload
        if kind == "entity":
            props = payload.get("properties")
            if not isinstance(props, dict):
                return payload
            out = self._fold_property_synonyms(entity_type, props)
            out = self._normalize_property_values("entity", entity_type, out)
            return payload if out is props else {**payload, "properties": out}
        if kind == "relationship":
            out = payload
            rk = out.get("rel_key")
            if rk in self.rel_synonyms:
                out = {**out, "rel_key": self.rel_synonyms[rk]}
            if self._relationships is not None:
                decl = self._relationships.get(out.get("rel_key"))
                if decl:
                    want_from, want_to = decl
                    if (want_from != want_to
                            and (out.get("from_type"), out.get("to_type"))
                            == (want_to, want_from)):
                        out = {**out,
                               "from_type": want_from, "from_key": out.get("to_key"),
                               "to_type": want_to, "to_key": out.get("from_key")}
            # Edge property values (Task 5) — keyed by the POST-synonym rel_key, so an alternate
            # rel_key still finds the declared relationship's enums. Relationships have no
            # property-key synonyms, so there is no key fold to sequence against here.
            rprops = out.get("properties")
            if isinstance(rprops, dict):
                norm = self._normalize_property_values(
                    "relationship", out.get("rel_key"), rprops)
                if norm is not rprops:
                    out = {**out, "properties": norm}
            return out
        return payload

    def _fold_property_synonyms(self, entity_type, props: dict) -> dict:
        """Task 3a-i: rewrite synonym property KEYS to their canonical key. Returns the SAME
        dict object when nothing folds (the byte-identical guarantee).

        COLLISION RULE: several synonyms may name the same canonical ("role: [title, position]"),
        and an LLM can plausibly emit two of them in one payload. Exactly ONE may fold — folding
        both would land two values on one key and SILENTLY DESTROY the loser inside an
        append-only log, which is strictly worse than the drift this whole feature exists to
        prevent. The winner is the first by SORTED key order so the outcome is deterministic
        rather than dict-insertion-dependent; every other synonym of that canonical stays under
        its raw key and is reported by the `property_warnings` advisory, exactly like the
        canonical-also-present case."""
        syn = self.property_synonyms.get(entity_type)
        if not syn or not any(k in syn and syn[k] not in props for k in props):
            return props
        claimed = set()
        folded = {}
        for k in sorted(props):
            canon = syn.get(k)
            if canon and canon not in props and canon not in claimed:
                claimed.add(canon)
                folded[canon] = props[k]
            else:
                folded[k] = props[k]
        return folded

    def _normalize_property_values(self, kind: str, type_key, props: dict) -> dict:
        """Task 5 — normalize declared property VALUES at append. Returns the SAME dict object
        when nothing changes.

        BE PRECISE ABOUT THE SCOPE, because an earlier version of this docstring was not: a
        topology declaring no enums is NOT byte-identical to before this feature. TRIM still
        fires, on every declared string property of every bound topology — the guard is
        `not index and vocab is None`, and `vocab` is non-None whenever a topology is bound. Only
        an unbound store (no topology at all) passes through untouched. The CHANGELOG says this;
        the comment must too, or the next reader trusts an invariant that isn't there.

        TWO transforms, deliberately of very different reach:

        1. ENUM SNAP, on properties a topology explicitly declared a controlled set for. A
           string value whose `enum_norm` form equals a member's `enum_norm` form is rewritten
           to that member's DECLARED spelling ("Series A" -> "series_a"). Exact-after-
           normalization only — see `enum_norm` for why nothing fuzzy is allowed to rewrite a
           logged value. A value that does NOT match is left EXACTLY as written: out-of-enum is
           an advisory (`enum_warnings`, computed by `enum_violations`), never a rejection and
           never a silent wrong write. Advisory-beats-strict is the standing rule — a user
           spinning up a memory mid-workflow must not hit a wall because the AI guessed a value.

        2. TRIM, on every DECLARED string property. Leading/trailing whitespace only — the outer
           edges — and NOT internal whitespace collapse, which would flatten the newlines out of
           a multi-line `notes` or `summary` and destroy data inside an append-only log. Case is
           NOT touched either: casefolding a display value would turn "Acme Corp" into
           "acme corp" in every read.

           The scope is safe for one specific reason worth stating: trim is IDENTITY-NEUTRAL.
           `_normalize` (NFKC + casefold + whitespace-collapse) already runs on every identity
           value, so `strip()`-ing a resolution-key property cannot move an entity's key or
           desync it from an endpoint key. That is exactly the property an enum snap lacks,
           which is why `validate_topology` forbids enums on resolution keys and why trim needs
           no such restriction. Undeclared keys are left alone: transforming a key the schema
           doesn't describe is churn the author never asked for (and the projection drops it).

        Document `text` is never touched — this only ever sees `payload["properties"]`."""
        index = self._enum_index[kind].get(type_key) or {}
        declared = self._entity_properties if kind == "entity" else self._rel_properties
        vocab = declared.get(type_key) if declared is not None else None
        if not index and vocab is None:
            return props
        out = None
        for k, v in props.items():
            new = v
            if isinstance(v, str):
                if k in index:
                    # Snap to the declared spelling, or keep the raw value verbatim (trimmed —
                    # an enum member can never carry edge whitespace, so a trim here can only
                    # ever help the reader and never changes whether a value matched).
                    new = index[k].get(enum_norm(v), v.strip())
                elif vocab is not None and k in vocab:
                    new = v.strip()
            if new is not v and new != v:
                if out is None:
                    out = dict(props)
                out[k] = new
        return props if out is None else out

    def enum_violations(self, kind: str, type_key, payload) -> list:
        """Task 5 (advisory side): which declared-enum properties in `payload` did NOT match
        their declared set, as [{property, value, allowed}]. The ingest response turns these
        into `enum_warnings`; the write itself always lands.

        Exists as a SIBLING of `canonicalize_payload` rather than an output of it because
        canonicalization is pure — `ingest` still holds the UNMODIFIED events after append, and
        an advisory computed from them must reproduce exactly what the append path decided. So
        this re-applies the same synonym fold first (same ordering rule) and consults the same
        `_enum_index`, which makes agreement structural rather than a duplicated rule that can
        drift (the failure mode `_fold_winner` documents on the property_warnings side).

        Callers pass the POST-rel-synonym `rel_key` as `type_key` for relationships."""
        index = self._enum_index[kind].get(type_key)
        if not index or not isinstance(payload, dict):
            return []
        props = payload.get("properties")
        if not isinstance(props, dict):
            return []
        if kind == "entity":
            props = self._fold_property_synonyms(type_key, props)
        out = []
        for prop, lookup in index.items():
            if prop not in props:
                continue
            v = props[prop]
            if v is None:
                continue   # an absent-in-all-but-name value is the `gaps` radar's business
            if isinstance(v, str):
                if enum_norm(v) in lookup:
                    continue
                # Report the value AS STORED. The append path trims a declared string before
                # keeping it, so echoing the untrimmed input would describe a payload that
                # isn't in the log. (Trimming cannot change whether it matched — enum_norm
                # already ignores edge whitespace.)
                v = v.strip()
            out.append({"property": prop, "value": v,
                        "allowed": list(self._declared_enum(kind, type_key, prop))})
        return out

    def _declared_enum(self, kind: str, type_key, prop) -> list:
        """The declared member list for one enum, in topology order (the order an author reads
        in their YAML and the order the advisory should echo back)."""
        decl = self.entity_enums if kind == "entity" else self.rel_enums
        return (decl.get(type_key) or {}).get(prop) or []

    def _validate_event(self, kind: str, entity_type, entity_key, payload: dict) -> None:
        """Reject malformed events BEFORE they are appended to the source-of-truth log.
        When a topology is bound (self._entity_types is set), also reject events that
        reference entity types, relationship keys, or endpoint/link types NOT declared in it
        — so ingest can't silently succeed and then drop the fact at projection time.

        Per-kind validation is delegated to the shared registry (backends/kinds.py) — see
        that module for why: adding a kind used to mean editing a closed if/elif chain here
        AND parallel chains in both backends' replay(), kept in lockstep by hand."""
        handler = KIND_REGISTRY.get(kind)
        if handler is None:
            raise ValueError(f"unknown event kind {kind!r}")
        if not isinstance(payload, dict):
            raise ValueError("payload must be a dict")
        handler.validate(self, entity_type, entity_key, payload)

    def _refuse_retired(self, entity_type) -> None:
        """Phase 4: a RETIRED type keeps its data but takes no NEW facts — restore it first. (Not
        applied to retraction/alias/merge: managing existing data of a hidden type stays legal.)"""
        if entity_type in self._retired_types:
            raise ValueError(
                f"entity type {entity_type!r} is retired (hidden, data kept) — restore it with "
                f"schema(op='restore_type') before writing new facts of this type")

    def _require_declared_entity(self, entity_type) -> None:
        """Raise if a topology is bound and entity_type is not one of its declared types."""
        if self._entity_types is not None and entity_type not in self._entity_types:
            raise ValueError(
                f"entity type {entity_type!r} is not declared in the topology "
                f"(declared: {sorted(self._entity_types)})")

    def _validate_endpoint_key(self, entity_type, key) -> None:
        """Validate that a relationship/document-link endpoint key satisfies the target type's
        resolution policy BEFORE append, so an event that would crash replay can't enter the
        log. Mirrors _resolve_endpoint's key-shape rules without touching the database."""
        keys = self.resolution.get(entity_type)
        if not keys:
            return  # no policy (legacy): any key shape is accepted
        if isinstance(key, dict):
            props = key
        elif len(keys) == 1:
            props = {keys[0]: key}
        else:
            raise ValueError(
                f"{entity_type} endpoint needs identifying properties {keys}; got a bare value")
        self.derive_key(entity_type, props)   # raises if a required identity property is missing

    def _check_property_vocabulary(self, kind: str, type_key, props) -> None:
        """STRICT-MODE-ONLY rejection of undeclared property keys (CG_STRICT_PROPERTIES=reject,
        Task 3a-iii). The DEFAULT is advisory: undeclared keys append fine and the server
        surfaces `property_warnings` (mirroring name_warnings) — because the generic starter
        topology is designed to grow as you capture, and growing requires `extend`, which is
        admin-gated and suppressed by CANONGRAPH_LOCK_MEMORIES: strict-by-default would leave a
        writer-role or locked-memories user with NO legal move (can neither write the new key
        nor extend the schema). Runs AFTER canonicalize_payload, so declared synonyms never
        trip it. No-topology stores (declared map is None) are never checked. Note the env is
        read per call, so strict mode also gates CLI ingest, drain_inbox, transcripts, and —
        as a SyncError — team-sync import of a drifted segment: uniform is correct for an
        explicit opt-in."""
        if os.getenv("CG_STRICT_PROPERTIES", "").strip().lower() != "reject":
            return
        declared = self._entity_properties if kind == "entity" else self._rel_properties
        if declared is None or not isinstance(props, dict):
            return
        vocab = declared.get(type_key)
        if vocab is None:
            return
        unknown = [k for k in props if k not in vocab]
        if unknown:
            import difflib
            hints = []
            for k in unknown:
                close = difflib.get_close_matches(k, sorted(vocab), n=1, cutoff=0.6)
                hints.append(f"{k!r}" + (f" (did you mean {close[0]!r}?)" if close else ""))
            raise ValueError(
                f"unknown {'property' if len(unknown) == 1 else 'properties'} "
                f"{', '.join(hints)} on {type_key!r} (CG_STRICT_PROPERTIES=reject; declared: "
                f"{sorted(vocab)})")

    # Provenance fields an event may carry alongside its payload. They ride in payload["_prov"]
    # (no schema migration) and are inert to materialization — replay reads payload["properties"]
    # / document fields only, never _prov (Plan B2 / spec §4).
    #
    # `observed_at` (Fable #16 — valid time) rides the SAME channel: it records WHEN the fact was
    # true in the world, as distinct from `ts` (the append/transaction time). It is additive
    # metadata — absent on legacy events (which then default observed_at := ts on read), so no
    # schema migration and existing events stay byte-identical.
    #
    # `resolved_from` (Task 1 — auto-resolve on write) rides here too: when the write path folds
    # an entity event onto an existing canonical identity, it records the identity value the
    # source ACTUALLY asserted ("Acme Inc") alongside the canonical the event was filed under —
    # so the log reads honestly and the fold is auditable per event. Set as a TOP-LEVEL event
    # field by the resolver and folded into _prov by _apply_prov like every other field here;
    # NEVER written into payload["_prov"] directly (the short-circuit below would then drop
    # actor/source_doc_id/schema_version/observed_at from the folded event).
    #
    # `source_ref` (Task 7 — extraction coverage) rides here too, as the SUB-LOCATOR inside
    # `source_doc_id`: "p.2 architecture diagram", "table 3", "slide 11". `source_doc_id` names the
    # document; once facts start coming from a diagram on one page of an eight-page PDF, naming the
    # document is too coarse to re-check the fact against — "from the architecture PDF" and "from
    # the page-2 diagram" are not the same claim. Free text, caller-supplied, never parsed: it is a
    # pointer for a HUMAN (or a re-reading agent) to go look, not an identifier the engine keys on.
    # It is deliberately NOT an origin selector (provenance.ORIGIN_FIELDS) — "p.2" is not unique
    # across documents, so `distrust`/`purge` on it would sweep unrelated facts. Set as a TOP-LEVEL
    # event field, exactly like source_doc_id; NEVER written into payload["_prov"] directly.
    _PROV_FIELDS = ("actor", "source_doc_id", "schema_version", "observed_at", "resolved_from",
                    "source_ref")

    @classmethod
    def _apply_prov(cls, payload: dict, ev: dict) -> dict:
        """Return a payload with provenance folded into a `_prov` key, NON-destructively.

        If the event dict carries any of actor/source_doc_id/schema_version (non-None), stamp
        them under payload['_prov']. An existing '_prov' is never CLOBBERED — but absent keys are
        BACKFILLED into it, and adds nothing when the event carries no provenance, so legacy
        events stay byte-identical. Returns a NEW dict (the caller's payload is never mutated).

        The backfill matters: this method used to `return payload` unchanged whenever a `_prov`
        existed, which silently DISCARDED every server-set provenance field for that event. On
        the authenticated path a client `_prov` is stripped first (server.py:656-662) so the loss
        was invisible, but a LOCAL caller supplying its own `_prov` lost `actor`,
        `schema_version` — and, once auto-resolve landed, `resolved_from`, the record of the
        spelling the source actually asserted. Losing that is the exact silent-data-loss class
        this codebase keeps paying for. Non-clobbering + backfill keeps the original guarantee
        (a caller's asserted value always wins) while making omission impossible."""
        prov = {k: ev[k] for k in cls._PROV_FIELDS if ev.get(k) is not None}
        tag = _RUN_TAG.get()
        if tag:
            prov["run"] = tag
        existing = payload.get("_prov")
        if isinstance(existing, dict):
            missing = {k: v for k, v in prov.items() if k not in existing}
            if not missing:
                return payload
            return {**payload, "_prov": {**existing, **missing}}
        if "_prov" in payload or not prov:
            return payload            # non-dict _prov: leave exactly as-is
        return {**payload, "_prov": prov}

    # ── Idempotency key (Fable #17 — signed log replication) ─────────────────────────────────
    # A globally-stable content hash of an event's logical identity, stamped into the dedicated
    # `idem_key` column at append time. Two instances that hold the SAME event compute the SAME
    # key, so a teammate importing a signed segment can skip events already present (dedup) and a
    # re-import is a no-op. Stdlib only (hashlib/json), so it stays dependency-free.

    @staticmethod
    def event_idem_key(kind, entity_type, entity_key, payload, source, confidence) -> str:
        """Deterministic sha256 (hex) over an event's canonicalized logical content:
        {kind, entity_type, entity_key, payload, source, confidence}. `payload` is hashed AS
        STORED — i.e. INCLUDING its `_prov` (actor / observed_at / source_doc_id / schema_version) —
        so attribution and valid-time are part of the identity, and two events differing only in
        who observed them get distinct keys. Canonicalization is json.dumps(sort_keys=True,
        separators=(',',':')) so the bytes are stable across instances and Python runs; `default=str`
        guards any exotic value. Independent of the DB-assigned event_id/ts, so the SAME fact
        exported from A and re-appended on B hashes identically (content-addressed dedup)."""
        import hashlib
        import json
        canon = json.dumps(
            {"kind": kind, "entity_type": entity_type, "entity_key": entity_key,
             "payload": payload, "source": source, "confidence": confidence},
            sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
        return hashlib.sha256(canon.encode("utf-8")).hexdigest()

    def existing_idem_keys(self, keys) -> set:
        """The subset of `keys` (idempotency keys) already present in the local event log — the
        dedup filter for import. Chunked so a large segment can't blow the SQL parameter limit.
        Backend-agnostic (query() translates %s -> ? for SQLite)."""
        keys = [k for k in keys if k is not None]
        if not keys:
            return set()
        out: set = set()
        chunk = 400
        for i in range(0, len(keys), chunk):
            part = keys[i:i + chunk]
            placeholders = ",".join(["%s"] * len(part))
            rows = self.query(
                f"SELECT idem_key FROM event_log WHERE idem_key IN ({placeholders})", tuple(part))
            out.update(r["idem_key"] for r in rows if r["idem_key"] is not None)
        return out

    def idem_keys_for_events(self, event_ids) -> list:
        """The idem_keys of the given `event_ids` (skipping legacy rows with a NULL key). Used by
        retract_* to record WHICH events it is about to physically purge into the `retraction`
        tombstone (retracted_idem_keys), BEFORE the delete removes those rows. Chunked to respect
        the SQL parameter limit; backend-agnostic (query() translates %s -> ? for SQLite)."""
        ids = [i for i in event_ids if i is not None]
        if not ids:
            return []
        out: list = []
        chunk = 400
        for i in range(0, len(ids), chunk):
            part = ids[i:i + chunk]
            placeholders = ",".join(["%s"] * len(part))
            rows = self.query(
                f"SELECT idem_key FROM event_log WHERE event_id IN ({placeholders})", tuple(part))
            out.extend(r["idem_key"] for r in rows if r["idem_key"] is not None)
        return out

    def retracted_idem_keys(self) -> set:
        """The TOMBSTONE set (Fable #17): every idem_key physically purged by a `retraction` marker
        in the log, unioned across all such markers. Content-address hashes ONLY (sha256 hex) — no
        plaintext — so it stays privacy-preserving even though the underlying events were purged.

        REBUILDABLE from the log: retraction markers are retained (never purged), so a full replay
        preserves this set. Import dedup consults it (alongside existing_idem_keys) so a
        LOCALLY-RETRACTED fact is not resurrected by re-importing a teammate's original segment —
        'forget' survives re-sync. Backend-agnostic (walks read_events())."""
        out: set = set()
        for ev in self.read_events_of(("retraction", "activity_undone")):
            # `activity_undone` (canongraph/autonomy) purges events exactly like a retraction and
            # carries the same tombstone field, so a re-import cannot resurrect an undone fact.
            if ev["kind"] in ("retraction", "activity_undone"):
                for k in (ev["payload"] or {}).get("retracted_idem_keys", []) or []:
                    out.add(k)
        return out

    def _events_after(self, event_id: int) -> list:
        """Events with `event_id` greater than the given one, decoded (oldest first). Backends with
        a cheaper way to read only the tail override it."""
        return [e for e in self.read_events() if e["event_id"] > event_id]

    def _entity_event_index(self) -> dict:
        """cg38: `{(entity_type, natural_key): [translated `entity` events, oldest first]}`.

        `entity_provenance`, `entity_history` and `entity_property_confidence` each used to walk the
        WHOLE log (translate every event, `derive_key` every entity event) to find one entity's
        events — three passes, ~0.5 s each on a 37,000-event memory, repeated for every dossier. The
        index is built once per log signature and EXTENDED, not rebuilt, when only appends happened
        since (the curator and the extract worker only append): a dossier then costs a dict lookup.
        It is rebuilt in full when anything else moved — an in-place rewrite of the log, a schema
        event (the rename plan changes), or the identity policy (`resolution`)."""
        import threading
        lock = self.__dict__.get("_eei_lock")
        if lock is None:
            from .. import bgpriority as _bgp
            lock = self.__dict__.setdefault("_eei_lock", _bgp.Turn())
        with lock:
            sig = self.log_signature()
            res_fp = repr(sorted((k, tuple(v)) for k, v in (self.resolution or {}).items()))
            gen = getattr(self, "_rewrite_gen", 0)
            memo = self.__dict__.get("_eei")
            if memo is not None and memo["res"] == res_fp and memo["gen"] == gen:
                if memo["sig"] == sig:
                    return memo["idx"]
                if sig[0] >= memo["sig"][0] and sig[2] == memo["sig"][2]:
                    try:
                        from ..schema_log import SCHEMA_KINDS
                        fresh = self._events_after(memo["sig"][0])
                        if (memo["sig"][1] + len(fresh) == sig[1]
                                and not any(e["kind"] in SCHEMA_KINDS for e in fresh)):
                            plan = memo["plan"]
                            for ev in fresh:
                                self._eei_add(memo["idx"], plan.translate(ev) if plan else ev)
                            memo["sig"] = sig
                            return memo["idx"]
                    except Exception:  # noqa: BLE001 - fall through to a full rebuild
                        pass
            idx: dict = {}
            plan = None
            try:
                from ..schema_log import SCHEMA_KINDS as _SK
            except Exception:  # noqa: BLE001
                _SK = ()
            # cg218: only the entity facts and the schema events are read (by kind), not the whole
            # decoded log
            events = self.read_events_of(("entity", *_SK))
            # cg229: the index is kept under `sig`, read before these rows: an append landing in
            # between (another process's) is left for the next call's extension, which reads every
            # event past sig's head - kept here too, it was indexed twice
            events = [e for e in events if e["event_id"] <= sig[0]]
            try:
                from ..schema_log import ReplayPlan, SCHEMA_KINDS
                p = ReplayPlan([e for e in events if e["kind"] in SCHEMA_KINDS])
                if not p.trivial:
                    plan = p
            except Exception:  # noqa: BLE001
                plan = None
            for ev in events:
                self._eei_add(idx, plan.translate(ev) if plan else ev)
            self.__dict__["_eei"] = {"sig": sig, "res": res_fp, "gen": gen, "idx": idx, "plan": plan}
            return idx

    def read_events_of(self, kinds) -> list:
        """The events of `kinds`, in event_id order (a backend without a kind-indexed read folds
        the whole log; SqliteLogStore reads them by kind)."""
        ks = set(kinds)
        return [e for e in self.read_events() if e["kind"] in ks]

    def _eei_add(self, idx: dict, ev: dict) -> None:
        if ev["kind"] != "entity":
            return
        et = ev["entity_type"]
        props = (ev["payload"] or {}).get("properties", {})
        derived = self.derive_key(et, props)
        idx.setdefault((et, derived if derived is not None else ev["entity_key"]), []).append(ev)

    def _entity_events(self, entity_type: str, entity_key: str) -> list:
        return list(self._entity_event_index().get((entity_type, entity_key), ()))

    def entity_provenance(self, entity_type: str, entity_key: str) -> list:
        """Provenance of every event that materializes this entity, NEWEST-FIRST.

        Each record: {event_id, ts, observed_at, source, confidence, actor, source_doc_id,
        source_ref, schema_version, resolved_from} — source/confidence from the event columns,
        actor/source_doc_id/source_ref/schema_version/resolved_from from payload['_prov']
        (defaulting None; resolved_from is the identity spelling the source actually asserted when
        the Task 1 write-path fold filed the event under a canonical identity, and source_ref is
        the Task 7 sub-locator WITHIN source_doc_id — "p.2 architecture diagram"), and observed_at
        (Fable #16 valid time) from payload['_prov'] DEFAULTING to the event's ts when the
        event carried none.
        Entities are matched by the SAME identity the log uses: the resolution-derived key when a
        policy exists (so a create and a later update of one entity both attribute to it), else the
        raw entity_key. Backend-agnostic: walks read_events(), so both stores share one
        implementation (conformance parity)."""
        out = []
        for ev in self._entity_events(entity_type, entity_key):
            prov = (ev["payload"] or {}).get("_prov", {}) or {}
            out.append({
                "event_id": ev["event_id"], "ts": ev["ts"],
                "observed_at": prov.get("observed_at") or ev["ts"],
                "source": ev.get("source"), "confidence": ev.get("confidence"),
                "actor": prov.get("actor"), "source_doc_id": prov.get("source_doc_id"),
                "source_ref": prov.get("source_ref"),
                "schema_version": prov.get("schema_version"),
                "resolved_from": prov.get("resolved_from")})
        out.reverse()   # read_events() is oldest-first (event_id asc) -> newest-first
        return out

    # ── Temporal reads over the append-only log (Fable #16) ──────────────────────────────────
    # observed_at (valid time), derived superseded_at, and as-of (transaction time) are all
    # READS over the event log — the log already retains full history (each event has a `ts`
    # transaction-time column) and rides observed_at in the `_prov` provenance channel. NOTHING
    # here mutates materialized tables, the graph projection, or any watermark: these are
    # ephemeral in-memory folds, entirely separate from replay()/apply_incremental().

    def _translated_events(self) -> list:
        """`read_events()` with every historical type / relationship / property NAME mapped to its
        current name (Phase 4, schema_log.ReplayPlan) — for the log folds that filter by type
        (history, provenance, as-of, retraction targets). Without it, after `technology -> system`
        `retract("system", X)` would find none of X's pre-rename events. Identical to
        `read_events()` for a log that never renamed anything."""
        try:                       # cg230: the lean read: names and keys, no document text
            events = self.read_events(light=True)
        except TypeError:
            events = self.read_events()
        try:
            from ..schema_log import ReplayPlan, SCHEMA_KINDS
            plan = ReplayPlan([e for e in events if e["kind"] in SCHEMA_KINDS])
        except Exception:
            return events
        if plan.trivial:
            return events
        return [plan.translate(e) for e in events]

    def recent_events(self, limit: int):
        """The newest `limit` log events (event_id DESC), for the viewer's recent-captures feed —
        WITHOUT scanning the whole log. Payload is decoded to a dict on both backends (Postgres
        already returns a dict; SQLite stores it as TEXT JSON). Backend-agnostic: rides the shared
        `query` helper, which translates %s -> ? for SQLite."""
        import json
        rows = self.query(
            "SELECT event_id, ts, kind, entity_type, entity_key, payload "
            "FROM event_log ORDER BY event_id DESC LIMIT %s", (int(limit),))
        for r in rows:
            p = r.get("payload")
            if isinstance(p, (str, bytes, bytearray)):
                try:
                    r["payload"] = json.loads(p)
                except Exception:
                    r["payload"] = {}
        return rows

    def event_time_range(self):
        """{'first','last'} transaction-time bounds over the whole log via MIN/MAX(ts) — a single
        aggregate row, not a full read. Values are returned as they leave the driver (SQLite: the
        raw 'YYYY-MM-DD HH:MM:SS' string; Postgres: the datetime str()-ified) so the result is
        JSON-serializable and the client's Date parser accepts it. Empty log -> both None."""
        rows = self.query("SELECT MIN(ts) AS first, MAX(ts) AS last FROM event_log")
        r = rows[0] if rows else {}

        def _s(v):
            return v if v is None or isinstance(v, str) else str(v)
        return {"first": _s(r.get("first")), "last": _s(r.get("last"))}

    @staticmethod
    def _parse_ts(value):
        """Parse a log `ts` (or a caller's as-of ISO string) to a timezone-AWARE datetime so
        transaction times compare correctly across backends: Postgres returns an aware datetime
        (TIMESTAMPTZ), SQLite a naive UTC string (`datetime('now')` -> 'YYYY-MM-DD HH:MM:SS').
        A naive value is assumed UTC. stdlib only."""
        from datetime import datetime, timezone
        if isinstance(value, datetime):
            dt = value
        else:
            s = str(value).strip()
            try:
                dt = datetime.fromisoformat(s)
            except ValueError:
                dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt

    def entity_history(self, entity_type: str, entity_key: str) -> list:
        """Ordered (OLDEST-first) history view of an entity's own `entity` events, each carrying
        its observed_at (valid time) and a DERIVED superseded_at (Fable #16). Read-only over the
        log — no new storage.

        For each event on the resolved key, superseded_at is the observed_at (fallback ts) of the
        NEXT event on that same key in log order — i.e. WHEN this value stopped being the current
        one. The latest (current) value has superseded_at = None. Identity is matched with the
        SAME derive_key / natural-key logic entity_provenance uses, so a create and every later
        update of one entity form a single ordered sequence. Backend-agnostic (walks
        read_events()), so both stores share one implementation (conformance parity)."""
        events = []
        for ev in self._entity_events(entity_type, entity_key):
            props = (ev["payload"] or {}).get("properties", {})
            prov = (ev["payload"] or {}).get("_prov", {}) or {}
            events.append({
                "event_id": ev["event_id"], "ts": ev["ts"],
                "observed_at": prov.get("observed_at") or ev["ts"],
                "confidence": ev.get("confidence"),   # per-value trust: lets recall flag a single
                                                      # low-confidence property on an otherwise-
                                                      # trusted (non-demoted) entity.
                "properties": props})
        for i, rec in enumerate(events):
            # Earlier value is superseded WHEN the next event on this key was observed (fallback
            # its ts). The current (last) value is still in force -> superseded_at = None.
            rec["superseded_at"] = events[i + 1]["observed_at"] if i + 1 < len(events) else None
        return events

    def entity_property_confidence(self, entity_type: str, entity_key: str) -> dict:
        """The CURRENT confidence of each of an entity's properties: ``{property_name: confidence}``.

        Folds the entity's `entity` events oldest->newest and, for every property an event writes,
        records that event's confidence — so the value for property P is the confidence of the LAST
        event that SET P. This is genuinely PER-PROPERTY: unlike ``entity_history``'s event-level
        ``superseded_at`` (which a later update to an UNRELATED property flips off), it stays correct
        under interleaved updates. It's what recall reads to flag a single low-confidence current
        property on an otherwise-trusted, non-demoted entity. Backend-agnostic (walks read_events)."""
        conf = {}
        for ev in self._entity_events(entity_type, entity_key):
            props = (ev["payload"] or {}).get("properties", {})
            c = ev.get("confidence")
            for p in props:
                conf[p] = c                # oldest->newest, so the last writer of P wins
        return conf

    def entity_materialized_property_confidence(self, entity_type: str, entity_key: str) -> dict:
        """The GUARD's actual persisted winning confidence for each of an entity's CURRENT
        properties: ``{property_name: confidence}`` read from the materialized
        ``entity.property_confidence`` column (Tier 1 #5's write-time confidence-floor guard),
        NOT re-derived from raw event history the way ``entity_property_confidence()`` is.

        This is the confidence of whichever write actually WON ``fold_entity_properties()`` for
        each property, so — unlike ``entity_property_confidence()``, which reports the LAST
        assertion regardless of whether the guard accepted or rejected it — this NEVER disagrees
        with the value actually surfaced in ``properties``: a below-floor rumor that the guard
        rejected never shows up here, because it never won the fold. Matches by natural key
        against the currently MATERIALIZED entity row (current_entities()), so it reflects
        whatever a caller holding write_lock() last committed — read-only, no I/O beyond that
        lookup. Returns ``{}`` if no materialized row matches (the entity was retracted, or never
        existed)."""
        row = self.entity_row(entity_type, entity_key)
        return dict((row or {}).get("property_confidence") or {})

    def entity_row(self, entity_type: str, natural_key: str):
        """The one materialized entity row for (type, natural key), or None — by key, not by
        scanning every entity. Backends with an index override; this default scans."""
        for row in self.current_entities():
            if row.get("entity_type") == entity_type and row.get("natural_key") == natural_key:
                return row
        return None

    def entities_as_of(self, as_of, floor: Optional[float] = None) -> list:
        """EPHEMERAL in-memory replay of entity state as of transaction-time T: an ordered fold of
        the `entity` events with `ts <= T`, WITH the `merge`/`alias` markers whose `ts <= T` applied
        exactly as replay() applies them — folding losers into winners and following aliases — so
        the returned entity SET and identities match a real replay bounded to T. Properties fold
        per resolved identity with the SAME confidence-aware guard live materialization uses
        (`fold_entity_properties`, Tier 1 #5) — NOT plain last-write-wins — so a below-floor
        'rumor' update that the guard would have rejected at write time is ALSO rejected here: an
        as-of read can never surface a value the real materialized graph at T would never have
        shown. The winning per-property confidence is tracked on the fly during this fold (computed
        fresh from the events <= T, same as replay() would derive it — it doesn't need the
        persisted `entity.property_confidence` column since this is a replay, not a resumption).
        Returns a list of {entity_type, natural_key, properties, property_confidence, first_ts,
        observed_at} — one per entity that existed by T (empty if none did). Fable #16 as-of query.

        `floor` (Tier 1 #5, optional): the confidence floor `fold_entity_properties()` applies.
        Defaults to `default_confidence_floor()` (env-only) when omitted — the SAME default
        `replay()`/`apply_incremental()` fall back to. A caller that knows the active profile's
        fully-resolved floor (server.py's `_demote_floor()`) MUST pass it explicitly so this as-of
        fold agrees with what a real `rebuild_from_log()` bounded to T (same floor) would have
        materialized — the equivalence invariant extends to the as-of read path.

        Marker semantics MIRROR replay's incremental fold, but keyed by the entity's NORMALIZED
        natural-key identity (a read-only in-memory analog of replay's entity_id, 1:1 with it): a
        `merge` before T redirects the loser identity to the winner and drops the loser's row; an
        `alias` before T redirects the alias identity to the canonical. Both take effect only for
        events AT OR AFTER the marker's log position — the same "incremental from its position"
        rule replay uses (`_replay_merge`/`_replay_alias`/`_replay_resolve_key`), so this is the
        SAME resolution, not a fork. A `retraction`/`redaction` marker with `ts <= T` is inert here.

        RETRACTION IS LOSSY: retract_entity physically PURGES the entity's events from the log, so an
        as-of query for a time BEFORE a retraction cannot reconstruct the purged entity (it reports
        the entity absent even though true history had it present). This is unavoidable.

        v1 uses TRANSACTION time (`ts`) — "what the log knew by T" — NOT valid time; documented as
        a deliberate v1 choice. Read-ONLY: reads the log and folds in memory; it MUST NOT touch the
        materialized tables, the graph projection, or any watermark (it is entirely separate from
        replay()/apply_incremental())."""
        if floor is None:
            floor = default_confidence_floor()
        cutoff = self._parse_ts(as_of)
        state: dict = {}
        # Marker resolution state, mirroring replay() but keyed by the NORMALIZED natural-key
        # identity (et, normkey) instead of a minted entity_id: `redirect` maps a merged loser
        # identity -> its winner identity; `alias` maps an alias identity -> the canonical identity.
        # Both are INCREMENTAL — a marker affects only references at or after its log position.
        redirect: dict = {}
        alias: dict = {}

        def resolve_key(entity_type, key, use_redirect):
            # Read-only analog of _replay_resolve_key: honor an in-effect alias, else the key's own
            # identity, then follow any merge redirect. (Alias-of-canonical passes use_redirect=False
            # to match _replay_alias resolving the canonical with an EMPTY redirect.)
            ident = (entity_type, self._natural_key(entity_type, key))
            base = alias.get(ident, ident)
            return self._follow(base, redirect) if use_redirect else base

        for ev in self._translated_events():
            if self._parse_ts(ev["ts"]) > cutoff:
                continue
            kind, payload = ev["kind"], ev["payload"] or {}
            if kind == "alias":
                et = payload["entity_type"]
                canon = resolve_key(et, payload["canonical_key"], use_redirect=False)
                alias[(et, self._natural_key(et, payload["alias_key"]))] = canon
                continue
            if kind == "merge":
                et = payload["entity_type"]
                loser = resolve_key(et, payload["loser_key"], use_redirect=True)
                winner = resolve_key(et, payload["winner_key"], use_redirect=True)
                if loser == winner:
                    continue
                redirect[loser] = winner
                state.pop(loser, None)   # mirror replay's DELETE of the loser entity row
                continue
            if kind != "entity":
                continue   # retraction/redaction/document markers materialize no entity here
            props = payload.get("properties", {})
            derived = self.derive_key(ev["entity_type"], props)
            natural_key = derived if derived is not None else ev["entity_key"]
            ident = (ev["entity_type"], self._normalize(natural_key))
            canon = self._follow(alias.get(ident, ident), redirect)
            rec = state.get(canon)
            if rec is None:
                prov = payload.get("_prov", {}) or {}
                rec = {"entity_type": canon[0], "natural_key": natural_key,
                       "properties": {}, "property_confidence": {}, "first_ts": ev["ts"],
                       "observed_at": prov.get("observed_at") or ev["ts"]}
                state[canon] = rec
            # Tier 1 #5: the SAME confidence-aware fold live materialization uses, not plain
            # last-write-wins -- so a below-floor 'rumor' event is rejected here exactly as the
            # write-time guard would reject it, and a real rebuild_from_log() bounded to T agrees.
            rec["properties"], rec["property_confidence"] = fold_entity_properties(
                rec["properties"], rec["property_confidence"], props, ev.get("confidence"), floor)
        return list(state.values())

    # ── Fact-level RETRACTION: which log events physically contribute a fact (Fable #14) ──────
    # Backend-agnostic identity matching shared by both stores (conformance parity). retract_*
    # physically DELETEs these events from the source-of-truth log (the deliberate exception to
    # append-only, exactly like redact_document), then appends a contentless `retraction` marker
    # and the caller full-rebuilds — so the fact vanishes from materialized state AND the graph.

    def _entity_retraction_targets(self, entity_type: str, key) -> list:
        """event_ids of the log events that materialize entity (entity_type, key), PLUS the
        cascade: every `relationship` event with that entity as an endpoint (an edge to a deleted
        entity is meaningless). Identity is matched with the SAME derive_key/natural-key logic
        materialization uses — an entity's create AND every later update share one resolution key,
        so all of them are purged. Domain-blind; returns a sorted list of event_ids (possibly
        empty). Raises on a missing/undeclared type or a malformed key."""
        if not entity_type or key in (None, ""):
            raise ValueError("retract entity requires entity_type and a non-empty key")
        # A whitespace-only key normalizes to empty (matches nothing); reject it with the SAME
        # clean error as "" so retract_entity raises BEFORE appending any spurious no-op marker.
        if isinstance(key, str) and not key.strip():
            raise ValueError("retract entity requires entity_type and a non-empty key")
        self._require_declared_entity(entity_type)
        target = self._natural_key(entity_type, key)   # normalized resolution key (raises if bad)
        victims = []
        for ev in self._translated_events():
            kind, p = ev["kind"], ev["payload"] or {}
            if kind == "entity" and ev["entity_type"] == entity_type:
                derived = self.derive_key(entity_type, p.get("properties", {}))
                nk = derived if derived is not None else ev["entity_key"]
                if self._normalize(nk) == target:
                    victims.append(ev["event_id"])
            elif kind == "relationship":
                if ((p.get("from_type") == entity_type
                        and self._natural_key(entity_type, p["from_key"]) == target)
                        or (p.get("to_type") == entity_type
                            and self._natural_key(entity_type, p["to_key"]) == target)):
                    victims.append(ev["event_id"])
        return sorted(victims)

    def _entity_own_slot_id(self, entity_type: str, key):
        """The entity_id held in this key's OWN natural-key slot — WITHOUT the alias fallback or
        the merged_into follow that find_endpoint_id applies. So a merge LOSER resolves to its
        OWN (now-deleted) id here, never to the winner. Returns None if the key has no natural-key
        slot (e.g. a pure alias key, or a key that never named a real entity). Backs the retraction
        guard, which must tell a winner apart from a loser by the entity's own identity."""
        norm = self._natural_key(entity_type, key)   # raises on a malformed composite key
        rows = self.query(
            "SELECT entity_id FROM entity_identifier WHERE entity_type=%s AND source='natural_key' "
            "AND source_id=%s", (entity_type, norm))
        return rows[0]["entity_id"] if rows else None

    # ── Document-link winner map for the incremental path (shared; mirrors full replay) ──────
    # _winner_key_map (each backend) reads ONLY the log's alias/merge markers and folds them into
    # the (type, normalized old key) -> surviving display key map that _repoint_link consumes, so a
    # newly-ingested document's links repoint to the merge/alias winner EXACTLY as full replay's
    # final _rewrite_document_links pass would — WITHOUT an O(history) scan. The fold below mirrors
    # _replay_alias/_replay_merge (same id resolution through the accumulated redirect/alias maps,
    # same self-merge skip) so the two paths agree even on a merge CYCLE (SF-5).

    def _resolve_marker_key(self, entity_type, key, alias, redirect):
        """Read-only id resolution mirroring _replay_resolve_key WITHOUT minting: honor an
        in-effect alias, else the key's OWN natural-key slot id (never following the persisted
        merge chain — the in-memory `redirect` built from markers in order is the analog of full
        replay's redirect map), then follow that redirect to the surviving winner. Returns None
        only for a key with no natural-key slot and no alias (not reachable for a validated
        marker whose endpoints name real entities)."""
        akey = (entity_type, self._natural_key(entity_type, key))
        base = alias[akey] if akey in alias else self._entity_own_slot_id(entity_type, key)
        return self._follow(base, redirect)

    def _fold_winner_key_map(self, markers) -> dict:
        """Fold ordered (kind, payload) alias/merge markers into the (type, normalized old key) ->
        surviving display key map, resolving loser/winner ids through the accumulated redirect/alias
        maps and SKIPPING a merge whose resolved loser == resolved winner — byte-identical to how
        _replay_alias/_replay_merge build `winner_key` during a full replay. Mirroring that
        resolution (not just re-reading the raw payload keys) is what makes a merge CYCLE
        (`A->B` then `B->A`) repoint a document link the SAME way on the incremental path as on a
        full rebuild (SF-5). Backend-agnostic — the backend's _winner_key_map supplies the decoded
        markers in event_id order."""
        wk: dict = {}
        redirect: dict = {}
        alias: dict = {}
        for kind, p in markers:
            et = p["entity_type"]
            if kind == "alias":
                # Resolve the canonical with an EMPTY redirect, exactly as _replay_alias does.
                canon = self._resolve_marker_key(et, p["canonical_key"], alias, {})
                akey = (et, self._natural_key(et, p["alias_key"]))
                alias[akey] = canon
                wk[akey] = p["canonical_key"]
            else:   # merge
                loser = self._resolve_marker_key(et, p["loser_key"], alias, redirect)
                winner = self._resolve_marker_key(et, p["winner_key"], alias, redirect)
                if loser == winner:
                    continue   # same guard _replay_merge applies (self-merge / closed cycle)
                redirect[loser] = winner
                wk[(et, self._natural_key(et, p["loser_key"]))] = p["winner_key"]
        return wk

    def _entity_has_folded_in_identities(self, entity_type: str, key) -> bool:
        """True if the entity identified by (entity_type, key) is a merge WINNER or an alias
        TARGET — i.e. some OTHER identity (a merged-away loser key, or an alias key) has been
        folded into it. Retracting such an entity would strand that folded-in identity: the
        surviving `alias`/`merge` marker still NAMES the retracted key, so on rebuild
        _replay_alias/_replay_merge re-mint a fresh PHANTOM id (with alias/merged_into slots) that
        has no backing entity row, and resolve/find_endpoint_id keep returning a deleted entity.
        The retraction path REFUSES this case instead of cascading.

        Resolved via the entity's OWN natural-key slot (_entity_own_slot_id), NOT following merge/
        alias — so a merge LOSER (whose own slot holds its own id, never the entity_id of a
        merged_into/alias row) is NOT caught, and retracting a loser by its own key stays safe.
        Domain-blind; works on both backends (query() translates %s -> ? for SQLite)."""
        eid = self._entity_own_slot_id(entity_type, key)
        if eid is None:
            return False   # no live entity of its own -> nothing folded into it (keep old behavior)
        rows = self.query(
            "SELECT 1 FROM entity_identifier WHERE entity_type=%s "
            "AND source IN ('merged_into','alias') AND entity_id=%s LIMIT 1", (entity_type, eid))
        return bool(rows)

    def _guard_retractable_entity(self, entity_type: str, key) -> None:
        """Raise a clear error if (entity_type, key) is a merge winner / alias target (see
        _entity_has_folded_in_identities). Called by both backends' retract_entity BEFORE any
        delete/marker append, so a refused retraction leaves the log completely unchanged."""
        if self._entity_has_folded_in_identities(entity_type, key):
            raise ValueError(
                f"cannot retract {key!r}: it has folded-in identities (aliases/merged entities) "
                f"pointing to it. Retraction of merged/aliased entities is not supported in this "
                f"version.")

    def _relationship_retraction_targets(self, rel_key: str, from_key, to_key) -> list:
        """event_ids of the `relationship` events for the SPECIFIC edge
        (rel_key, from_key -> to_key). Endpoints are compared by resolved natural key (under each
        event's own endpoint types) so a create and a later property-update of the same edge both
        match. ONLY that edge is targeted — endpoint entities are untouched. Returns a sorted list
        of event_ids (possibly empty)."""
        if not rel_key or from_key in (None, "") or to_key in (None, ""):
            raise ValueError("retract relationship requires rel_key, from_key and to_key")
        victims = []
        for ev in self._translated_events():
            if ev["kind"] != "relationship":
                continue
            p = ev["payload"] or {}
            if p.get("rel_key") != rel_key:
                continue
            ft, tt = p.get("from_type"), p.get("to_type")
            if (self._natural_key(ft, p["from_key"]) == self._natural_key(ft, from_key)
                    and self._natural_key(tt, p["to_key"]) == self._natural_key(tt, to_key)):
                victims.append(ev["event_id"])
        return sorted(victims)

    # ── Incremental GRAPH projection: changed-set computation (Fable #9, 2nd slice) ──────────
    # Shared by both backends. Given the events appended PAST the graph watermark
    # (last_projected_event_id), report which entities / relationships / documents they touched —
    # resolved to the CURRENT surviving ids (following alias/merge redirects) so the projector can
    # upsert only those rows and produce a graph identical to a full rebuild. Backends supply the
    # raw event dicts (payload decoded to a dict) and the row/watermark SQL; the resolution logic
    # lives here so both stores compute the changed set identically (conformance parity).

    def _mint_entity_id(self, entity_type: str, normalized_key: str) -> str:
        """The id a NEW identity slot gets. Both backends mint through here so they cannot drift.

        Phase 4: derived from the type's LINEAGE id, not its display key, so a `type_renamed`
        moves no id (see schema_log's module docstring for the decision). `_type_ids` only holds
        renamed types, so for everything else this is exactly the pre-Phase-4 id."""
        return deterministic_entity_id(self._type_ids.get(entity_type, entity_type),
                                       normalized_key)

    def exclusive(self):
        """Hold the backend's database write lock across a read-check-append block (see
        SqliteLogStore.exclusive). Default: no extra lock beyond the caller's write_lock()."""
        import contextlib
        return contextlib.nullcontext()

    def bind_topology(self, topology) -> None:
        """(Re)bind every topology-derived map this store validates, canonicalizes and mints
        with — the effective topology after a schema change, without reopening the store."""
        self._init_identity(**topology.store_kwargs())

    @staticmethod
    def _rekey_legacy_entity_ids(fetch, execute) -> int:
        """v15 data migration: rewrite a legacy database's uuid4 ids to their deterministic form.

        Every minted id belongs to exactly one `natural_key` slot, and that slot's `source_id` IS
        the normalized key the deterministic id is derived from — so the old->new map is computed
        from the slot table alone, with no topology and no replay. It is therefore exactly the id a
        replay of the log now mints, which is the property the migration exists to establish.

        Rewritten everywhere an entity id is stored: entity rows, both relationship endpoints,
        every identifier row's `entity_id` (natural_key / alias / merged_into targets) and each
        `merged_into` row's `source_id` (the LOSER's id). New ids are 16 hex chars against the
        legacy 12, so no rewrite can collide with a not-yet-rewritten row mid-migration.

        The projection watermark is reset to 0 when anything moved: a graph projection (Neo4j, or
        a still-open Kùzu file) holds the old ids, and `Projector.project` treats a zero watermark
        on a non-empty log as "never projected" and rebuilds instead of upserting beside them.

        `fetch(sql)` returns dict rows and `execute(sql, params)` runs one statement, both on the
        migration's own transaction and in the backend's placeholder dialect (`%s`, translated by
        the SQLite caller). Returns the number of ids re-keyed."""
        remap = {}
        for r in fetch("SELECT entity_type, source_id, entity_id FROM entity_identifier "
                       "WHERE source='natural_key'"):
            new = deterministic_entity_id(r["entity_type"], r["source_id"])
            if r["entity_id"] != new:
                remap[r["entity_id"]] = new
        for old, new in remap.items():
            execute("UPDATE entity SET entity_id=%s WHERE entity_id=%s", (new, old))
            execute("UPDATE relationship SET from_entity_id=%s WHERE from_entity_id=%s", (new, old))
            execute("UPDATE relationship SET to_entity_id=%s WHERE to_entity_id=%s", (new, old))
            execute("UPDATE entity_identifier SET entity_id=%s WHERE entity_id=%s", (new, old))
            execute("UPDATE entity_identifier SET source_id=%s WHERE source='merged_into' "
                    "AND source_id=%s", (new, old))
        if remap:
            execute("UPDATE projection_state SET last_projected_event_id = 0 WHERE id = 1", ())
        return len(remap)

    # ── Phase 4: evidence keyed by entity id, and coercion quarantine ──────────────────────

    def _evidence_resolve(self, entity_type, norm, ctx) -> str:
        """The id a citation about (type, normalized natural key) belongs to, WITHOUT minting an
        identity slot: in a replay, an in-effect alias else the deterministic id, then any merge
        redirect seen so far (later merges are applied by the end-of-replay rewrite); in an
        incremental apply, the persisted registry (which already reflects every marker)."""
        if (ctx or {}).get("mode") == "replay":
            base = ctx["alias"].get((entity_type, norm)) or self._mint_entity_id(entity_type, norm)
            return self._follow(base, ctx["redirect"])
        return (self.find_entity_id(entity_type, norm)
                or self._mint_entity_id(entity_type, norm))

    def _evidence_subject_ids(self, cursor, payload, ctx) -> dict:
        """`{entity_id}` or `{rel_key, from_entity_id, to_entity_id}` for the accepted change a
        `proposal_resolved` payload carries evidence FOR. Reads the change the decision applied
        (`applied_change`), else the proposal row's own change — both already translated to the
        current schema by replay. Returns {} for changes that name no fact (merge/alias/extend/
        schema) or that cannot be keyed; a citation then keeps only its subject string."""
        change = payload.get("applied_change")
        if not isinstance(change, dict):
            change = self._proposal_change_for(cursor, payload.get("proposal_id"))
        if not isinstance(change, dict):
            return {}
        try:
            kind = change.get("kind")
            if kind == "entity":
                et = change.get("entity_type")
                derived = self.derive_key(et, change.get("properties") or {})
                key = derived if derived is not None else change.get("entity_key")
                if not key:
                    return {}
                return {"entity_id": self._evidence_resolve(et, self._normalize(str(key)), ctx)}
            if kind == "relationship":
                ft, tt = change.get("from_type"), change.get("to_type")
                return {"rel_key": change.get("rel_key"),
                        "from_entity_id": self._evidence_resolve(
                            ft, self._natural_key(ft, change.get("from_key")), ctx),
                        "to_entity_id": self._evidence_resolve(
                            tt, self._natural_key(tt, change.get("to_key")), ctx)}
        except (ValueError, TypeError, KeyError, AttributeError):
            return {}
        return {}

    def _alias_ids(self, alias: dict) -> dict:
        """The deterministic id of every alias KEY -> the canonical id it now resolves to."""
        out = {}
        for (et, norm), canon in alias.items():
            try:
                out[self._mint_entity_id(et, norm)] = canon
            except Exception:
                continue
        return out

    def _coerce_properties(self, entity_type, props):
        """Apply the `property_retyped` coercion rules for `entity_type` to one event's properties.
        Returns `(properties to materialize, [(prop, raw, to_type, rule), ...] refused)`. A refused
        value is left OUT of the materialized properties (the typed column never holds a value of
        the wrong type) and handed back so the caller QUARANTINES it — kept raw, flagged, never
        dropped. Pure; the SAME rule on replay and incremental apply, so they agree."""
        rules = self._coercions.get(entity_type)
        if not rules or not isinstance(props, dict):
            return props, []
        from ..schema_log import coerce_value
        out, bad = dict(props), []
        for prop, (to_type, rule) in rules.items():
            if prop not in out:
                continue
            ok, val = coerce_value(out[prop], to_type, rule)
            if ok:
                out[prop] = val
            else:
                bad.append((prop, out.pop(prop), to_type, rule))
        return out, bad

    def quarantined_values(self, entity_id=None) -> list:
        """Values a retype's coercion refused: [{entity_id, entity_type, property, event_id,
        raw_value, to_type, rule}], optionally for one entity."""
        where, params = "", ()
        if entity_id:
            where, params = " WHERE q.entity_id=%s", (entity_id,)
        rows = self.query(
            "SELECT q.entity_id, e.entity_type, q.property, q.event_id, q.raw_value, q.to_type, "
            "q.rule FROM property_quarantine q LEFT JOIN entity e ON e.entity_id = q.entity_id"
            f"{where} ORDER BY q.entity_id, q.property, q.event_id", params)
        for r in rows:
            if isinstance(r.get("raw_value"), str):
                try:
                    r["raw_value"] = json.loads(r["raw_value"])
                except ValueError:
                    pass
        return rows

    def assertion_evidence_for_entity(self, entity_id: str, subject: Optional[str] = None) -> list:
        """The citations for ONE entity, by its id (Phase 4) — a rename or merge never orphans
        them. Rows materialized before v17 carry no id; `subject` (the old display-string key)
        is the fallback for exactly those, so nothing that used to resolve stops resolving."""
        rows = self.query(
            "SELECT * FROM assertion_evidence WHERE entity_id=%s ORDER BY evidence_id",
            (entity_id,))
        if subject:
            seen = {r["evidence_id"] for r in rows}
            legacy = self.query(
                "SELECT * FROM assertion_evidence WHERE subject=%s AND entity_id IS NULL "
                "AND rel_key IS NULL ORDER BY evidence_id", (subject,))
            rows += [r for r in legacy if r["evidence_id"] not in seen]
        return rows

    def assertion_evidence_for_edges(self, triples) -> dict:
        """`{(rel_key, from_id, to_id): [citation rows]}` for many edges in one pass, by id."""
        want = [tuple(t) for t in dict.fromkeys(tuple(t) for t in triples)]
        out = {t: [] for t in want}
        if not want:
            return out
        froms = list({t[1] for t in want})
        for i in range(0, len(froms), 400):
            batch = froms[i:i + 400]
            rows = self.query(
                "SELECT * FROM assertion_evidence WHERE from_entity_id IN "
                f"({','.join(['%s'] * len(batch))}) ORDER BY evidence_id", tuple(batch))
            for r in rows:
                key = (r.get("rel_key"), r.get("from_entity_id"), r.get("to_entity_id"))
                if key in out:
                    out[key].append(r)
        return out

    # ── The mention projection (v16) ────────────────────────────────────────────────────────

    def endpoint_or_derived_id(self, entity_type, key):
        """Public name for `_mention_entity_id` — the Projector resolves document links with it."""
        return self._mention_entity_id(entity_type, key)

    def _mention_entity_id(self, entity_type, key):
        """The id a mention of (type, key) should carry: the resolved id when the key has a slot
        (following alias/merge), else the id minting WILL give it — deterministic ids make that
        knowable in advance, so a document linking an entity that does not exist yet needs no
        re-projection when it appears. None when the key cannot be shaped for the type."""
        try:
            eid = self.find_endpoint_id(entity_type, key)
            if eid:
                return eid
            return self._mint_entity_id(entity_type, self._natural_key(entity_type, key))
        except (ValueError, TypeError, KeyError):
            return None

    def _entity_ids_of_change(self, change) -> list:
        """The entity ids an accepted change is ABOUT: the entity itself, or both endpoints of a
        relationship. Merge/alias/extend changes name no single entity a span mentions."""
        if not isinstance(change, dict):
            return []
        kind = change.get("kind")
        try:
            if kind == "entity":
                et = change.get("entity_type")
                props = change.get("properties") or {}
                derived = self.derive_key(et, props)
                key = derived if derived is not None else change.get("entity_key")
                if not key:
                    return []
                eid = self.find_entity_id(et, key) or self._mint_entity_id(
                    et, self._normalize(key))
                return [eid]
            if kind == "relationship":
                return [e for e in (self._mention_entity_id(change.get("from_type"),
                                                            change.get("from_key")),
                                    self._mention_entity_id(change.get("to_type"),
                                                            change.get("to_key"))) if e]
        except (ValueError, TypeError, KeyError):
            return []
        return []

    def mention_rows(self, doc_ids=None) -> list:
        """Every EVIDENCE mention row for `doc_ids` (None = the whole store), computed from
        materialized state: the accepted evidence pointing into each document, placed on the
        current version's chunks. Rows are `(chunk_id, entity_id, doc_id, char_start, char_end,
        'evidence')`. The document-level 'link' rows are written by the graph store that projects
        documents (it already holds each document's chunk ids and resolved links); each side
        replaces only its own rows.

        EVIDENCE CUT AGAINST AN OLDER VERSION still counts when that chunk's TEXT survived into the
        current version: the span is re-pointed at the current chunk carrying identical text (and
        its offsets shifted by the same amount), because a chunk id names a (version, position),
        and a re-ingest that changed one paragraph must not orphan every citation in the others.
        Evidence whose text is gone is dropped — no current chunk says it any more."""
        from ..vault.documents import effective_chunk_rows
        if doc_ids is None:
            docs = self.current_documents()
        else:
            docs = [d for d in (self.get_document(x) for x in dict.fromkeys(doc_ids)) if d]
        out = []
        for d in docs:
            did = d["doc_id"]
            rows = effective_chunk_rows(self, did, d.get("text") or "")
            current = {r["chunk_id"]: r for r in rows}
            by_text = {}
            for r in rows:
                by_text.setdefault(r["text"], r)
            seen = set()

            def add(cid, eid, start, end, source):
                if (cid, eid, source) in seen or not eid:
                    return
                seen.add((cid, eid, source))
                out.append((cid, eid, did, start, end, source))

            evidence = [e for e in self._evidence_for_doc(did)]
            changes = self._applied_changes({e["proposal_id"] for e in evidence
                                             if e.get("proposal_id") and not (
                                                 e.get("entity_id") or e.get("from_entity_id"))})
            for ev in evidence:
                cid, start, end = ev["chunk_id"], ev.get("char_start"), ev.get("char_end")
                if cid not in current:
                    old = self._chunk_row_by_id(cid)
                    moved = by_text.get(old["text"]) if old else None
                    if moved is None:
                        continue
                    if start is not None and old.get("char_start") is not None \
                            and moved.get("char_start") is not None:
                        shift = int(moved["char_start"]) - int(old["char_start"])
                        start, end = int(start) + shift, (int(end) + shift if end is not None
                                                          else None)
                    else:
                        start = end = None
                    cid = moved["chunk_id"]
                # Phase 4: the evidence row's own entity ids (stable across rename/merge); the
                # change-derived ids only for a row materialized before v17 carried them.
                ids = [x for x in (ev.get("entity_id"), ev.get("from_entity_id"),
                                   ev.get("to_entity_id")) if x]
                for eid in ids or self._entity_ids_of_change(changes.get(ev.get("proposal_id"))):
                    add(cid, eid, start, end, "evidence")
        return out

    def chunk_mentions(self, chunk_ids) -> dict:
        """`{chunk_id: [{id, name, type}]}` — the entities each chunk mentions, read from the
        `mention` table joined to the MATERIALIZED entity (a mention of an entity that does not
        exist — retracted, or never asserted — is not reported). `{chunk_id: []}` for chunks with
        none. Chunk-level evidence mentions come first, then document-level link mentions, each
        entity once."""
        ids = list(dict.fromkeys(chunk_ids))
        out = {c: [] for c in ids}
        if not ids:
            return out
        seen = set()
        for i in range(0, len(ids), 500):
            batch = ids[i:i + 500]
            marks = ",".join(["%s"] * len(batch))
            rows = self.query(
                "SELECT m.chunk_id AS cid, m.entity_id AS id, e.entity_type AS type, "
                "e.properties AS properties, m.source AS source FROM mention m "
                "JOIN entity e ON e.entity_id = m.entity_id "
                f"WHERE m.chunk_id IN ({marks}) "
                "ORDER BY m.chunk_id, CASE m.source WHEN 'evidence' THEN 0 WHEN 'linked' THEN 1 "
                "WHEN 'coref' THEN 2 ELSE 3 END, "
                "m.entity_id", tuple(batch))
            for r in rows:
                if (r["cid"], r["id"]) in seen:
                    continue
                if r["type"] in self._retired_types:
                    continue       # Phase 4: a retired type is hidden from search, data kept
                seen.add((r["cid"], r["id"]))
                props = r["properties"]
                if isinstance(props, str):
                    try:
                        props = json.loads(props)
                    except ValueError:
                        props = {}
                name = (props or {}).get("name") or r["id"]
                out.setdefault(r["cid"], []).append({"id": r["id"], "name": name,
                                                     "type": r["type"]})
        return out

    def refresh_mentions(self, doc_ids=None) -> int:
        """Recompute the EVIDENCE `mention` rows of `doc_ids` (None = every document) and swap them
        in atomically per call. Returns the number of rows written. Caller holds write_lock()."""
        ids = None if doc_ids is None else [d for d in dict.fromkeys(doc_ids) if d]
        if ids is not None and not ids:
            return 0
        rows = self.mention_rows(ids)
        self._replace_mentions(ids, rows)
        self._refresh_retyped_mentions(ids)
        return len(rows)

    def _refresh_retyped_mentions(self, ids) -> None:
        """A3b: the mention rows a retype demotion carries to the surviving product
        (canongraph/retype_carry.py) — derived from the demotion markers, so undoing the demotion
        drops them on the next refresh. Maintained after every refresh of the sources it copies."""
        from .. import retype_carry
        self._replace_mentions(ids, retype_carry.mention_rows(self, ids),
                               source=retype_carry.SOURCE)

    # ── Linked mentions (Phase 3a): deterministic entity linking over chunk text ────────────
    # The third source of `mention` rows, next to 'evidence' (accepted spans) and 'link' (caller-
    # supplied document links): 'linked' — the chunk's own words name the entity. See
    # canongraph/linker.py for the matching rules and the ambiguity decision. Owned by THIS store
    # (it holds the entities and the chunk rows), replaced per document, derived only from
    # materialized state — so a rebuild from the log reproduces it exactly.

    def link_surface_forms(self) -> list:
        """`[(entity_id, entity_type, form)]` for every MATERIALIZED entity: its `name`, its identity
        value when the type has exactly one resolution key, and every natural-key/alias identifier
        that resolves to it (following merges). A composite-key type contributes only its name —
        a component of a composite key is not a name for the whole (module docstring)."""
        live = {}
        out = []
        for r in self.query("SELECT entity_id, entity_type, properties FROM entity "
                            "ORDER BY entity_id"):
            props = r["properties"]
            if isinstance(props, str):
                try:
                    props = json.loads(props)
                except ValueError:
                    props = {}
            props = props or {}
            eid, etype = r["entity_id"], r["entity_type"]
            live[eid] = etype
            keys = self.resolution.get(etype) or []
            out.append((eid, etype, props.get("name")))
            if len(keys) == 1:
                out.append((eid, etype, props.get(keys[0])))
                # CG 2.5: another NAME of the node — a legal name or a defined short form the
                # documents stated (canongraph/identity.py ALIAS_PROPS) — is a surface form too.
                for ap in ("legal_name", "short_name"):
                    if isinstance(props.get(ap), str):
                        out.append((eid, etype, props.get(ap)))
        merged = {r["source_id"]: r["entity_id"] for r in self.query(
            "SELECT source_id, entity_id FROM entity_identifier WHERE source='merged_into'")}
        for r in self.query(
                "SELECT entity_type, source_id, entity_id FROM entity_identifier "
                "WHERE source IN ('natural_key', 'alias') ORDER BY entity_type, source_id"):
            etype = r["entity_type"]
            if len(self.resolution.get(etype) or []) > 1:
                continue
            eid, seen = r["entity_id"], set()
            while eid in merged and eid not in seen:
                seen.add(eid)
                eid = merged[eid]
            if live.get(eid) == etype:
                # identifiers are stored as "<key>=<value>" ("name=voltra"); the surface form is
                # the VALUE — with the prefix, an alias could never match prose
                form = r["source_id"]
                keys = self.resolution.get(etype) or []
                if keys and isinstance(form, str) and form.startswith(keys[0] + "="):
                    form = form[len(keys[0]) + 1:]
                out.append((eid, etype, form))
        return out

    def link_dictionary(self):
        from ..linker import build_dictionary
        return build_dictionary(self.link_surface_forms())

    def _search_only_doc_ids(self, docs) -> set:
        """A2: documents typed SEARCH-ONLY (policies, terms, templates; canongraph/doctypes) get no
        linked or coref mentions — the text stays indexed and searchable, but the document is not
        attributed graph nodes (the measured-right route: a policy wants 0 nodes)."""
        try:
            from ..doctypes import fold as _dtf
            return _dtf.search_only_docs(self, docs)
        except Exception:  # noqa: BLE001 - typing never stops linking
            return set()

    def linked_mention_rows(self, doc_ids=None, dictionary=None) -> list:
        """Every 'linked' mention row for `doc_ids` (None = every document): one row per (chunk,
        entity) at the entity's FIRST occurrence in the chunk. Offsets are into the DOCUMENT body
        when the chunk's position is persisted and verified, else NULL (the NULL-not-placeholder
        rule the citation code follows)."""
        from ..linker import first_spans, link_chunk
        from ..vault.documents import effective_chunk_rows
        d = dictionary if dictionary is not None else self.link_dictionary()
        if doc_ids is None:
            docs = self.current_documents()
        else:
            docs = [x for x in (self.get_document(i) for i in dict.fromkeys(doc_ids)) if x]
        out = []
        if not len(d):
            return out
        skip = self._search_only_doc_ids(docs)
        for doc in docs:
            did, body = doc["doc_id"], doc.get("text") or ""
            if did in skip:
                continue
            for r in effective_chunk_rows(self, did, body):
                text = r["text"] or ""
                spans = first_spans(link_chunk(text, d))
                cs = r.get("char_start")
                for eid in sorted(spans):
                    s, e = spans[eid]
                    if cs is not None and body[int(cs) + s:int(cs) + e] == text[s:e]:
                        a, b = int(cs) + s, int(cs) + e
                    else:
                        a = b = None
                    out.append((r["chunk_id"], eid, did, a, b, "linked"))
        return out

    def refresh_linked_mentions(self, doc_ids=None, dictionary=None) -> int:
        """Recompute and swap in the 'linked' rows of `doc_ids` (None = all). Caller holds
        write_lock()."""
        ids = None if doc_ids is None else [x for x in dict.fromkeys(doc_ids) if x]
        if ids is not None and not ids:
            return 0
        rows = self.linked_mention_rows(ids, dictionary)
        self._replace_mentions(ids, rows, source="linked")
        # 2.1: the 'coref' rows are a function of the same inputs (documents + dictionary), so
        # they are maintained on exactly the same trigger — incremental == rebuild holds for both.
        self._replace_mentions(ids, self.coref_mention_rows(ids, dictionary), source="coref")
        self._refresh_retyped_mentions(ids)
        return len(rows)

    def coref_mention_rows(self, doc_ids=None, dictionary=None) -> list:
        """'coref' mention rows (CanonGraph 2.1, canongraph/coref.py): a chunk that REFERS to an
        entity ("The company employs 214 people", "She leads the platform team") without naming
        it — typically because the chunk starts mid-paragraph, after the name. Resolution runs over
        the DOCUMENT body (so a paragraph split across chunks keeps its antecedent), with the
        linker's unambiguous name matches as the named mentions; each resolved reference at or
        above `coref.bar()` inside a chunk that does not already name that entity becomes one row
        (first occurrence). Deterministic rules only — no model — so replay reproduces it."""
        from .. import coref as _coref
        from ..linker import first_spans, link_chunk
        from ..vault.documents import effective_chunk_rows
        if not _coref.enabled():
            return []
        d = dictionary if dictionary is not None else self.link_dictionary()
        if doc_ids is None:
            docs = self.current_documents()
        else:
            docs = [x for x in (self.get_document(i) for i in dict.fromkeys(doc_ids)) if x]
        out = []
        if not len(d):
            return out
        bar = _coref.bar()
        skip = self._search_only_doc_ids(docs)
        for doc in docs:
            did, body = doc["doc_id"], doc.get("text") or ""
            if did in skip:
                continue
            named = [_coref.Mention(m.start, m.end, m.surface, d.types.get(m.entity_ids[0]) or "",
                                    m.entity_ids[0]) for m in link_chunk(body, d)]
            if not named:
                continue
            refs = [r for r in _coref.resolve(body, named).references
                    if r.confidence >= bar and r.entity_id]
            if not refs:
                continue
            for r in effective_chunk_rows(self, did, body):
                cs, text = r.get("char_start"), r["text"] or ""
                if cs is None or body[int(cs):int(cs) + len(text)] != text:
                    continue
                cs = int(cs)
                linked = set(first_spans(link_chunk(text, d)))
                seen = set()
                for ref in refs:
                    if not (cs <= ref.start and ref.end <= cs + len(text)):
                        continue
                    if ref.entity_id in linked or ref.entity_id in seen:
                        continue
                    seen.add(ref.entity_id)
                    out.append((r["chunk_id"], ref.entity_id, did, ref.start, ref.end, "coref"))
        return out

    def linked_docs_for_entities(self, entity_ids, dictionary=None) -> list:
        """The documents whose 'linked' rows may change because `entity_ids` changed (new entity,
        new name/alias, a form that just became ambiguous): documents already linking one of them
        (a renamed entity's old spans must go) plus documents whose text could contain one of their
        CURRENT forms (the prefilter never has a false negative — see linker.may_contain). O(corpus
        text) in memory, no re-chunking; only the returned documents are re-linked."""
        from ..linker import may_contain, norm_token
        ids = [e for e in dict.fromkeys(entity_ids or []) if e]
        if not ids:
            return []
        out = []
        for i in range(0, len(ids), 500):
            batch = ids[i:i + 500]
            marks = ",".join(["%s"] * len(batch))
            out += [r["doc_id"] for r in self.query(
                f"SELECT DISTINCT doc_id FROM mention WHERE source='linked' "
                f"AND entity_id IN ({marks})", tuple(batch))]
        d = dictionary if dictionary is not None else self.link_dictionary()
        forms = d.forms_of(ids)
        if forms:
            for r in self.query("SELECT doc_id, text FROM document ORDER BY doc_id"):
                if may_contain(norm_token(r["text"] or ""), forms):
                    out.append(r["doc_id"])
        return list(dict.fromkeys(out))

    def _evidence_for_doc(self, doc_id) -> list:
        return self.query(
            "SELECT chunk_id, char_start, char_end, proposal_id, entity_id, from_entity_id, "
            "to_entity_id FROM assertion_evidence WHERE doc_id=%s ORDER BY evidence_id", (doc_id,))

    def _chunk_row_by_id(self, chunk_id):
        rows = self.query("SELECT * FROM document_chunk WHERE chunk_id=%s", (chunk_id,))
        return rows[0] if rows else None

    def _compute_changed(self, events) -> dict:
        """Reduce the events past the watermark to the set of changed graph identities.

        DEFENSIVE FALLBACK signal: if any event is a marker (redaction/retraction/alias/merge) it
        folds / removes / rewires PRIOR graph state and cannot be applied as an incremental upsert —
        return has_marker=True so the projector falls back to a FULL re-projection. Markers only ever
        reach the graph via commands that already full-rebuild, so this is belt-and-suspenders.

        Otherwise resolve each event to its current identity (mirroring how materialization keyed
        it): an entity event -> its surviving entity_id; a relationship event -> the
        (rel_key, from_id, to_id) triple with endpoints resolved through any merge/alias; a document
        event -> its doc_id. Ids are resolved read-only (no minting) against the ALREADY-materialized
        registry, so a new entity created earlier in the same batch is found. Order-preserving,
        de-duplicated."""
        if not events:
            return {"has_marker": False, "entity_ids": [], "rel_ids": [], "doc_ids": [], "head": 0}
        head = events[-1]["event_id"]
        if any(ev["kind"] in ("redaction", "retraction", "alias", "merge") for ev in events):
            return {"has_marker": True, "entity_ids": [], "rel_ids": [], "doc_ids": [], "head": head}
        entity_ids, rel_ids, doc_ids = [], [], []
        e_seen, r_seen, d_seen = set(), set(), set()
        mention_extra = []
        if any(ev["kind"] in ("demotion", "promotion") for ev in events):
            from .. import retype_carry          # A3b: a retype demotion/undo moves mention rows
            mention_extra = retype_carry.affected_docs(self, events)
        # Documents whose MENTION rows may have changed: a new body/version, or accepted evidence
        # pointing into them. Kept apart from `doc_ids` so evidence alone never re-prepares
        # (re-chunks, re-embeds) a document whose text did not change.
        mention_docs = []
        for ev in events:
            kind, p = ev["kind"], ev["payload"] or {}
            if kind in ("document", "document_version_created", "chunk_set_created"):
                mention_docs.append(p.get("doc_id"))
            elif kind == "proposal_resolved" and p.get("status") == "accepted":
                for span in p.get("evidence") or []:
                    if isinstance(span, dict):
                        mention_docs.append(span.get("doc_id"))
            if kind == "entity":
                props = p.get("properties", {})
                derived = self.derive_key(ev["entity_type"], props)
                natural_key = derived if derived is not None else ev["entity_key"]
                eid = self.find_entity_id(ev["entity_type"], natural_key)
                if eid and eid not in e_seen:
                    e_seen.add(eid); entity_ids.append(eid)
            elif kind == "relationship":
                frm = self.find_endpoint_id(p["from_type"], p["from_key"])
                to = self.find_endpoint_id(p["to_type"], p["to_key"])
                if frm and to:
                    triple = (p["rel_key"], frm, to)
                    if triple not in r_seen:
                        r_seen.add(triple); rel_ids.append(triple)
            elif kind == "document":
                did = p.get("doc_id")
                if did and did not in d_seen:
                    d_seen.add(did); doc_ids.append(did)
        # DEFERRED-ENDPOINT FIX (relationships). Edge creation is `MATCH (a),(b) MERGE (a)-[]->(b)`:
        # if an endpoint NODE is absent the MATCH fails and the edge is SILENTLY skipped. An endpoint
        # first referenced by a relationship is minted as an entity_identifier slot only (NO entity
        # row, NO node), so that first edge is dropped. When a LATER batch gives that id its first
        # entity event, the node is created and the id is in `entity_ids` — but the earlier
        # relationship event is BEHIND the graph watermark, so it is NOT otherwise in the changed set.
        # Pull those PRE-EXISTING relationships back in so their edges are (re)MERGEd now the node
        # exists. MERGE is idempotent — re-MERGEing an already-present edge is cheap and harmless — so
        # this sweep is UNCONDITIONAL over every changed entity (not just first-materialized ones). In
        # the common case (a new entity nothing yet references) the lookup returns empty, so this
        # stays O(batch): it is keyed by the indexed endpoint columns.
        #
        # The analogous DOCUMENT sweep (MENTIONS) is NOT done here: re-projecting a document is the
        # EXPENSIVE path (Kùzu drops/recreates the Chunk table + rebuilds the vector index over ALL
        # documents), so it must fire ONLY for an entity whose node is materialized for the FIRST
        # time this batch — never for a re-updated entity that already has its MENTIONS. That gate
        # needs the pre-batch graph node set, so it lives in Projector.project() (which holds the
        # GraphStore); here we expose only the raw changed set.
        if entity_ids:
            for row in self.relationships_with_endpoints(set(entity_ids)):
                triple = (row["rel_key"], row["from_entity_id"], row["to_entity_id"])
                if triple not in r_seen:
                    r_seen.add(triple); rel_ids.append(triple)
        return {"has_marker": False, "entity_ids": entity_ids, "rel_ids": rel_ids,
                "doc_ids": doc_ids, "head": head,
                "mention_doc_ids": [d for d in dict.fromkeys(mention_docs + mention_extra) if d]}

    # ── Cheap aggregate counts (SF-8) ────────────────────────────────────────────────────────
    # A write returns "how many entities / relationships exist now" purely for the caller's info.
    # Answer it with SELECT COUNT(*) instead of len()-ing a full current_entities()/
    # current_relationships() load — same number, O(1)-ish instead of materializing every row.
    # Backend-agnostic: rides the shared `query` helper (translates %s -> ? for SQLite).

    def demoted_doc_ids(self) -> list:
        """doc_ids whose materialized `demoted` flag is set (the v7 partial index serves it)."""
        return [r["doc_id"] for r in self.query("SELECT doc_id FROM document WHERE demoted")]

    def document_lengths(self) -> list:
        """The character length of every current document body — WITHOUT loading the bodies.
        Backs `search`'s token-savings baseline, which used to pull the whole corpus text into
        Python on every search (`_corpus_tokens`) just to measure it."""
        return [int(r["n"] or 0) for r in self.query("SELECT LENGTH(text) AS n FROM document")]

    def count_entities(self) -> int:
        rows = self.query("SELECT COUNT(*) AS c FROM entity")
        return rows[0]["c"] if rows else 0

    def count_relationships(self) -> int:
        rows = self.query("SELECT COUNT(*) AS c FROM relationship")
        return rows[0]["c"] if rows else 0

    def has_active_demotions(self) -> bool:
        """Cheap "is ANYTHING currently demoted?" existence check against the MATERIALIZED
        `demoted` flag on entity/relationship/document (backed by the v7 partial indexes above,
        so this is an index lookup — never a full table scan, let alone the O(log-history)
        ``current_demotions()`` fold over every event). Lets ``prune.auto_promotions`` short-
        circuit to a no-op on the overwhelmingly common ingest where nothing is demoted, instead
        of paying for a full ``read_events()`` on every single ingest.

        Equivalence with ``current_demotions()`` non-emptiness: ``_apply_demotion`` is the ONLY
        writer of the `demoted` column, and it is invoked for every `demotion` (sets true) and
        `promotion` (sets false) marker as it materializes — on the SAME row `current_demotions`'s
        target-key fold would resolve to. So for any target whose materialized row still exists,
        "some row has demoted=true" and "current_demotions() is non-empty for that target" rise
        and fall together. The one known divergence is a target whose row was later physically
        removed by retraction/merge/redaction (not a `promotion`): the log fold can still surface
        a stale `demotion` marker with no row anywhere to carry `demoted=true`. That divergence is
        SAFE for this gate — a promotion marker for a fact that no longer materially exists (or
        was recreated fresh, which materializes demoted=false already) would be a no-op anyway, so
        skipping the log scan in that case loses no real promotion, only a redundant marker."""
        rows = self.query(
            "SELECT (EXISTS(SELECT 1 FROM entity WHERE demoted) OR "
            "EXISTS(SELECT 1 FROM relationship WHERE demoted) OR "
            "EXISTS(SELECT 1 FROM document WHERE demoted)) AS c")
        return bool(rows[0]["c"]) if rows else False

    def documents_referencing(self, entity_ids) -> list:
        """doc_ids of documents whose links RESOLVE to any of `entity_ids` (the surviving
        canonical id, following alias/merge — exactly how _prepare_documents resolves links for
        projection). Backs the deferred-endpoint fix: a document linking an entity that had no node
        when the doc was first projected gets its MENTIONS dropped; once that entity materializes,
        the document must be re-projected so the MENTIONS is created. Candidates are narrowed to
        docs-with-links (a linkless doc can never gain a MENTIONS); their links are resolved in
        Python because resolution (derive_key + normalize + alias/merge follow) has no pure-SQL
        index. Order-preserving over doc_id."""
        wanted = set(entity_ids)
        if not wanted:
            return []
        out = []
        for row in self.documents_with_links():
            for link in row["links"] or []:
                if self.find_endpoint_id(link.get("entity_type"), link.get("entity_key")) in wanted:
                    out.append(row["doc_id"])
                    break
        return out

    @staticmethod
    def _normalize(key: str) -> str:
        # NFKC canonicalizes Unicode composition/compatibility (so precomposed "Café" (U+00E9)
        # and decomposed "Café" (e + U+0301), or a fullwidth "ＡＣＭＥ", fold to one identity);
        # casefold is the correct case-insensitive fold (e.g. "ß" -> "ss", where str.lower would
        # not). For ASCII this is a no-op — NFKC is the identity and casefold == lower — so
        # existing ASCII keys/data normalize byte-identically to the prior lower()+collapse.
        # Both the incremental and full-replay paths key identity through this ONE function
        # (derive_key / _natural_key), so it is a resolution-QUALITY fix, not a divergence.
        return " ".join(unicodedata.normalize("NFKC", key).casefold().split())

    @classmethod
    def _fold_personal_name(cls, value: str) -> str:
        """Fold an inverted personal name ("smith, john") to its natural order ("john smith") so
        both spellings derive ONE identity. Input must already be `_normalize`d (casefolded,
        whitespace-collapsed); output is again normalized, and the fold is IDEMPOTENT (its result
        has no comma, so re-applying is a no-op).

        Applied ONLY to identity properties a topology opted in via `personal_name_keys`, and even
        then it is deliberately CONSERVATIVE — a wrong fold fabricates an identity, which is far
        worse than a missed one. Everything below bails out (returns `value` unchanged):

          * not exactly one comma — "smith" (none), "smith, john, jr." (a suffix list), and any
            list-shaped value stay put;
          * an empty side — ", john" / "smith," are malformed, not inverted;
          * more than `_PERSONAL_NAME_MAX_TOKENS` tokens on either side — long phrases are
            organizations/titles, not "Last, First";
          * ANY token that is an organization/legal marker ("acme, inc." -> "inc" ; "smith, jones
            & co" -> "&"/"co"), so an org name that slipped into a person-typed field is left
            alone rather than reordered into nonsense;
          * ANY token that isn't name-shaped (letters plus - ' . and combining marks). This also
            makes the fold refuse ALREADY-DERIVED keys: "name=smith, john" has a token containing
            '=', so `_natural_key`'s re-derivation of a derived key can't be mangled by it."""
        if value.count(",") != 1:
            return value
        last, first = (part.strip() for part in value.split(","))
        if not last or not first:
            return value
        tokens = last.split() + first.split()
        if len(last.split()) > _PERSONAL_NAME_MAX_TOKENS or \
                len(first.split()) > _PERSONAL_NAME_MAX_TOKENS:
            return value
        for tok in tokens:
            if tok in _ORG_NAME_MARKERS or not _NAME_TOKEN_RE.match(tok):
                return value
        return f"{first} {last}"

    def _identity_value(self, entity_type: str, prop: str, value) -> str:
        """The normalized form of ONE identity property value. `_normalize` for every type
        (unchanged), plus the opted-in personal-name fold for the properties a topology listed in
        `personal_name_keys`. Kept OUT of `_normalize` on purpose: `_normalize` is also applied to
        already-DERIVED composite keys ("name=smith, john", "a=x\\x1fb=y"), where reordering around
        a comma would corrupt the key — this hook only ever sees a single raw property value."""
        norm = self._normalize(str(value))
        if prop in self.personal_names.get(entity_type, ()):
            return self._fold_personal_name(norm)
        return norm

    def _natural_key(self, entity_type: str, key) -> str:
        """The NORMALIZED natural-key string an endpoint/alias/merge key resolves to — the exact
        value stored in entity_identifier.source_id. Mirrors _resolve_endpoint's key-shape rules
        (derive for a resolution-policy type, raw key otherwise), then normalizes, so alias/merge/
        document-link keys compare identically to how identity resolution keys them. Domain-blind;
        used by validation (self-merge check) and replay (alias/merge/doc-link folding)."""
        keys = self.resolution.get(entity_type)
        if not keys:
            return self._normalize(key if isinstance(key, str) else str(key))
        if isinstance(key, dict):
            props = key
        elif len(keys) == 1:
            props = {keys[0]: key}
        else:
            raise ValueError(
                f"{entity_type} key needs identifying properties {keys}; got a bare value")
        return self._normalize(self.derive_key(entity_type, props))

    def owns_own_entity(self, entity_type: str, key) -> bool:
        """True if `key` already resolves to its OWN materialized entity via its natural-key slot —
        an existing entity, NOT merely an alias target. Backs the alias tool/CLI guard: aliasing a
        key that already owns an entity would leave that entity live (a "zombie") while replay
        redirects new ingests to the canonical, and the read path (find_endpoint_id checks the
        natural-key slot BEFORE the alias slot) keeps returning the orphan — a read/write
        divergence. To unify two EXISTING entities, callers should `merge` instead. Mirrors
        `_natural_key`'s key-shape derivation so the alias key is keyed exactly as identity
        resolution keys it. Works on both backends (query() translates %s -> ? for SQLite)."""
        norm = self._natural_key(entity_type, key)
        rows = self.query(
            "SELECT entity_id FROM entity_identifier WHERE entity_type=%s AND source='natural_key' "
            "AND source_id=%s", (entity_type, norm))
        if not rows:
            return False
        # A merged-away natural key still has a slot but its entity was deleted; follow the merge
        # chain and confirm the survivor is materialized before treating it as an owned entity.
        eid = self._follow_merged(entity_type, rows[0]["entity_id"])
        return self.entity_properties(eid) is not None

    @staticmethod
    def _follow(entity_id, redirect: dict):
        """Follow a loser->winner redirect chain to its surviving endpoint (cycle-guarded).
        Used during replay so a reference to a merged-away id resolves to the canonical winner,
        including chained merges (B->A then A->C yields C)."""
        seen = set()
        while entity_id in redirect and entity_id not in seen:
            seen.add(entity_id)
            entity_id = redirect[entity_id]
        return entity_id

    def derive_key(self, entity_type: str, properties: dict) -> Optional[str]:
        """Canonical identity for an entity, built from the topology's resolution_keys.
        Returns None when no policy is configured for the type (legacy entity_key fallback).
        Raises ValueError when a declared identity property is missing/empty. Domain-blind:
        works for any topology's keys, single or composite, via one code path."""
        keys = self.resolution.get(entity_type)
        if not keys:
            return None
        missing = [k for k in keys if not properties.get(k)]
        if missing:
            raise ValueError(
                f"{entity_type} event missing identity "
                f"{'property' if len(missing) == 1 else 'properties'} {missing} "
                f"required by resolution_keys {keys}")
        # Per-value normalize first so spaces adjacent to the separator can't shift the key;
        # \x1f (unit separator) cannot occur in normalized text, so segments are unambiguous.
        return "\x1f".join(f"{k}={self._identity_value(entity_type, k, properties[k])}"
                           for k in keys)
