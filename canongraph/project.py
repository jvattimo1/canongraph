import logging
import os
import threading
from typing import Callable, List, Optional
from .topology import Topology, validate_topology

logger = logging.getLogger("canongraph")

# ── cg29: the extract worker DEFERS the 'linked' / 'coref' mention refresh ───────────────────────
# Every accepted entity re-links every document whose text may contain its name — on a 280-document
# memory ~15 s per extracted document, mostly re-resolving coreference. Nothing the extraction of the
# NEXT document reads comes from those rows (the spotter, patterns, identity and the autonomy policy
# read the entity tables and the link dictionary directly; the rows feed search's graph arm, the
# graph view's mention edges and the whole-memory passes). So the extract worker process records
# what each projection WOULD have re-linked and re-links the union, against the dictionary then in
# force, every few documents and always before the whole-memory passes (`flush_linked`). The result
# equals refreshing after every projection: a document not re-linked later contains none of the
# forms that changed since (the same prefilter guarantee incremental re-linking already rests on).
# Pending work is handed to `PENDING_SINK` (the worker persists it), so a crash loses none of it.
_LINK_PENDING: dict = {}                 # db path -> {"docs": set, "entities": set}
_LINK_LOCK = threading.Lock()
PENDING_SINK: Optional[Callable[[dict], None]] = None
# cg31: in the desktop engine's API process, the linked re-linking a person's accept / merge
# would run on the request (1.5–2.5 s on a 7,000-entity memory: the dictionary, every document the
# entity's names may appear in, coreference) is HANDED to the extract worker instead — the same
# deferral the worker applies to its own projections. Set by the server; None elsewhere.
HANDOFF: Optional[Callable[[list, list], bool]] = None


def defer_linked_enabled() -> bool:
    return ((os.getenv("CG_WORKER_LANE") or "").strip() == "extract"
            and (os.getenv("CG_DEFER_LINKED") or "on").strip().lower() not in ("0", "off",
                                                                               "false", "no"))


def pending_linked(store) -> dict:
    with _LINK_LOCK:
        p = _LINK_PENDING.get(getattr(store, "db_path", id(store))) or {}
        return {"docs": sorted(p.get("docs") or ()), "entities": sorted(p.get("entities") or ())}


def add_pending_linked(store, doc_ids, entity_ids) -> None:
    key = getattr(store, "db_path", id(store))
    with _LINK_LOCK:
        p = _LINK_PENDING.setdefault(key, {"docs": set(), "entities": set()})
        p["docs"].update(d for d in (doc_ids or ()) if d)
        p["entities"].update(e for e in (entity_ids or ()) if e)
    sink = PENDING_SINK
    if sink is not None:
        try:
            sink(pending_linked(store))
        except Exception:  # noqa: BLE001
            logger.debug("could not record pending linked refresh", exc_info=True)


def constraint_statements(t: Topology) -> List[str]:
    """One uniqueness constraint on entity_id per entity label."""
    out = []
    for e in t.entities:
        cname = f"{e.key}_entity_id"
        out.append(
            f"CREATE CONSTRAINT {cname} IF NOT EXISTS "
            f"FOR (n:{e.label}) REQUIRE n.entity_id IS UNIQUE")
    return out


def index_statements(t: Topology) -> List[str]:
    """Lookup indexes on the properties reads filter by, so queries don't label-scan at scale.
    Defaults to each entity's resolution_keys (what identity/queries key on) plus any extra
    `indexes` the topology declares. Property names are topology-validated (safe to interpolate)."""
    out = []
    for e in t.entities:
        seen = set()
        for p in list(e.resolution_keys) + list(e.indexes):
            if p in seen:
                continue
            seen.add(p)
            out.append(
                f"CREATE INDEX {e.key}_{p}_idx IF NOT EXISTS FOR (n:{e.label}) ON (n.{p})")
    return out


from .vault.documents import effective_chunk_rows
from .embed import document_context, render_with_context
from .embed import embed_documents as _embed_documents
from .backends.interfaces import GraphStore, LogStore


class Projector:
    """Snapshot orchestrator: reads materialized state from the log store, prepares a
    projection snapshot (entities/relationships/documents, embeddings computed here so the
    slow part stays outside the graph transaction), and drives the GraphStore to project or
    rebuild it. Schema/atomicity/Cypher live in the GraphStore; the watermark lives here."""

    def __init__(self, store: LogStore, graph: GraphStore, topology: Topology, embedder=None,
                 embed_cache=None):
        # Enforce validation at the boundary: labels/rel_types are interpolated into
        # Cypher, so an unvalidated topology must never reach project(). validate_topology
        # restricts them to safe regexes (no Cypher metacharacters).
        issues = validate_topology(topology)
        if issues:
            raise ValueError(f"invalid topology, refusing to project: {issues}")
        self.store, self.graph, self.t, self.embedder = store, graph, topology, embedder
        # Optional content-hash embedding cache (Plan P1a): when present, embed only
        # cache-miss chunks so an unchanged rebuild re-embeds O(changed) not O(all) chunks.
        # Behavior is UNCHANGED when embed_cache is None (server/ad-hoc paths, tests).
        self.embed_cache = embed_cache
        self._label = {e.key: e.label for e in topology.entities}

    def snapshot(self):
        """The materialized state to project: current entities/relationships plus prepared
        documents (chunks + embeddings + resolved links). Embeddings are computed here, OUTSIDE
        any graph transaction, so embedding — the slow part — doesn't hold the projection open."""
        return {"entities": self.store.current_entities(),
                "relationships": self.store.current_relationships(),
                "documents": self._prepare_documents()}

    def _materialized_mark(self):
        """The materialization watermark, or None for a store that has none (then marks are as before)."""
        fn = getattr(self.store, "_materialized_watermark", None)
        return int(fn()) if fn is not None else None

    def _mark_through(self, since, changed, mat):
        """s7/F1: mark the projection current up to the LOWER of the changed-set head and the
        materialization watermark read before it, never past an event that is logged but not yet
        materialized, and never below where it stood. One engine: head == mat == MAX, so the mark is
        what `mark_projected()` made."""
        if mat is None:
            self.store.mark_projected()
            return
        head = changed.get("head") or mat
        self.store.mark_projected(upto=max(int(since), min(int(head), mat)))

    def _another_process_rebuilds(self):
        """s7/F2: another process holds the rebuild lock, so it is doing the full rebuild this write
        would repeat (an O(corpus) re-index beside it). This process holding it itself does not count."""
        try:
            from .xlock import held_elsewhere, rebuild_claim_path
            claim = rebuild_claim_path(self.store)
            return bool(claim) and held_elsewhere(claim)
        except Exception:  # noqa: BLE001
            return False

    def project(self):
        """INCREMENTAL projection of materialized state into the graph, atomically (Fable #9, 2nd
        slice). Schema first (own txns), then upsert ONLY what changed since the graph watermark
        (last_projected_event_id), then advance the watermark — a failed projection raises before
        mark_projected, leaving the log ahead of the watermark (detectable lag / stale /ready).

        Changed-set: the events appended past the graph watermark tell us exactly which entities /
        relationships / documents differ from the served graph (materialization — already applied —
        is a deterministic per-event upsert, so nothing else can have drifted). We MERGE only those
        rows; unchanged rows are already projected. No row is ever DELETED on this path — deletions
        happen only via merge/redact/alias, which route through rebuild_from_log() (full wipe +
        watermark reset), so MERGE-only is equivalent to a full rebuild here. The chunk subgraph —
        Kùzu's Chunk nodes + MENTIONS edges and the sqlite-vec vectors behind the RagIndex seam
        (canongraph/rag/; see KuzuGraphStore's own docstrings) — and Neo4j's chunks are touched
        ONLY when a document changed in the batch.

        DEFENSIVE FALLBACK: if the changed window somehow contains a marker (merge/alias/redaction
        — which fold/remove/rewire prior graph state and cannot be applied as an incremental
        upsert), fall back to a FULL re-projection (rebuild) for safety. Markers only ever reach the
        graph via commands that already full-rebuild, so this is belt-and-suspenders.

        Watermark consistency: correctness relies on the caller holding write_lock for the whole
        append -> materialize -> project -> mark span (server.ingest / ingest_document do), so
        mark_projected()'s MAX(event_id) equals the head the changed-set was computed against, and a
        concurrent ingest can't advance head mid-projection. The changed set is computed from the
        GRAPH watermark independent of the materialization watermark, so a projection that failed on
        a prior batch (watermark left behind) self-heals: the next projection re-projects every
        event since the last SUCCESSFUL projection."""
        self.graph.ensure_schema(self.embedder.dim if self.embedder else None)
        since = self.store.projected_watermark()
        # s7/F1: what has been MATERIALIZED, read before the changed set. Another process appends,
        # materializes and projects in three separate transactions; marking past this would hide an
        # event that is in the log but not yet in the tables.
        mat = self._materialized_mark()
        changed = self.store.changed_since(since)
        # A ZERO watermark over a non-empty log means "this graph was never projected — or was
        # declared stale": the v15 identity re-key resets it after rewriting every entity id, and
        # an incremental upsert would then MERGE the new ids BESIDE the old ones instead of
        # replacing them. Rebuild (wipe + project) instead. On a genuinely fresh store the two are
        # equivalent, so this costs nothing there.
        if changed["has_marker"] or (since == 0 and changed.get("head")):
            # A marker slipped into the incremental window (or the graph was never projected) —
            # fold prior graph state safely. The keyword index is rebuilt from the SAME snapshot,
            # exactly as rebuild_from_log does, so the two chunk sets cannot disagree.
            if since == 0 and self._another_process_rebuilds():
                # s7/F2: never projected here and another process is rebuilding: its rebuild covers
                # this write (it is in the log). Only then: with a non-zero mark the holder may already
                # have read its changes, and nobody would project this document (review 2, R3).
                return
            snap = self.snapshot()
            self.graph.rebuild(snap)
            self.store.index_chunks(snap["documents"])
            self._refresh_mentions(None)
            self._refresh_linked(None)
            self._mark_through(since, changed, mat)
            # a full snapshot is a picture from before this call ends: whatever another engine
            # logged and materialized meanwhile is past the mark, so one incremental pass puts it
            # back (s7/F1; the same step rebuild_from_log takes). Once only, and only on progress.
            if not getattr(self, "_followup", False):
                now = self.store.projected_watermark()
                if now > since and self.store.head_event_id() > now:
                    self._followup = True
                    try:
                        self.project()
                    finally:
                        self._followup = False
            return
        entities = self.store.entities_by_ids(changed["entity_ids"])
        relationships = self.store.relationships_by_triples(changed["rel_ids"])
        # DEFERRED-DOCUMENT sweep (the EXPENSIVE half of the deferred-endpoint fix), GATED on FIRST
        # materialization. A document whose linked entity had no node when the doc was first projected
        # got its MENTIONS silently dropped (MATCH on the absent node fails); it must be re-projected
        # once that entity's node is FIRST created. But an entity that ALREADY had a node already had
        # that MENTIONS established, so re-projecting it is pure waste — and because _prepare_documents
        # re-emits the FULL document set, which means CHUNKING AND EMBEDDING every document again
        # here (the graph store now writes only the chunks that changed, but this side still pays to
        # discover that), sweeping on every changed entity re-introduces the O(all-documents) cost #9
        # removed on a common pattern (updating a property of any doc-linked entity). So sweep ONLY entities
        # whose graph NODE does not YET exist — materialized for the first time in THIS batch (the
        # node is created by the project_incremental below). existing_entity_ids reflects the PRE-batch
        # graph, so a just-deferred endpoint reads absent (swept) and a re-updated entity reads present
        # (skipped); it is O(batch) (one indexed lookup per label). We only need this when the batch
        # carries no document event of its own — a window document already forces the full doc set.
        deferred_docs = False
        if changed["entity_ids"] and not changed["doc_ids"]:
            already = self.graph.existing_entity_ids(changed["entity_ids"])
            first_materialized = [e for e in changed["entity_ids"] if e not in already]
            deferred_docs = bool(first_materialized
                                 and self.store.documents_referencing(first_materialized))
        # Prepare (chunk + embed) documents ONLY when a document changed in the batch, or a deferred
        # document must gain a MENTIONS. This carries the FULL current document set: it is what lets
        # the graph store diff the corpus and write only the chunks that actually differ (see
        # KuzuGraphStore._write_documents), and what lets Neo4j re-establish the same chunk set.
        # An entity/relationship-only batch that touches no first-materialized doc-linked entity
        # prepares NO documents, so no chunk/index work happens at all.
        # SELF-HEAL after the vector-store split: a vault created before chunk vectors moved to
        # sqlite-vec has its Chunk table retired at open (KuzuGraphStore._migrate_legacy_chunk_layout),
        # which discards the chunk subgraph the log can rebuild. The graph reports that here so the
        # first projection after the upgrade prepares the FULL document set once — restoring the
        # Chunk nodes, the MENTIONS edges and the vectors together — instead of waiting for a
        # document to happen to change. False on every backend/store that hasn't lost anything, so
        # the common path is unaffected; the flag is cleared once the documents are written.
        chunks_stale = bool(getattr(self.graph, "chunks_need_reprojection", lambda: False)())
        # PER-DOCUMENT, NOT PER-CORPUS (Phase 1). A graph store that can take a PARTIAL document
        # set (SqliteGraphStore) is handed ONLY the documents that changed in this batch: each one
        # is chunked/embedded here and its vectors, FTS rows and link mentions are replaced in
        # place. Ingesting one file into a 5,000-chunk memory therefore touches that file's chunks,
        # not all 5,000 — the previous path re-prepared (re-chunked, re-embedded via the cache) and
        # re-indexed the whole corpus on every document ingest. A store that needs the full set
        # (Neo4j, which re-establishes its chunk subgraph from it) still gets the full set, and a
        # stale chunk projection is still healed with the full set.
        partial = (getattr(self.graph, "supports_partial_documents", False) and not chunks_stale
                   and hasattr(self.store, "reindex_documents"))
        scope = "changed" if partial else "all"
        if not (changed["doc_ids"] or deferred_docs or chunks_stale):
            documents = []
        elif partial:
            documents = self._prepare_documents(only=changed["doc_ids"])
        else:
            documents = self._prepare_documents()
        self.graph.project_incremental(
            {"entities": entities, "relationships": relationships, "documents": documents,
             "documents_scope": scope})
        # Keep the lexical keyword index (#12) in lockstep with the graph's chunk set: per changed
        # document when the documents are partial, a full replace when they are the full set, and
        # untouched when no document changed (an entity/relationship-only ingest).
        if documents:
            if partial:
                self.store.reindex_documents(documents)
            else:
                self.store.index_chunks(documents)
        # Mentions follow the documents AND the evidence that changed in the window — an accepted
        # proposal changes which entities a chunk mentions without touching the document at all.
        # A stale chunk projection (full document set prepared) refreshes every document.
        self._refresh_mentions(None if chunks_stale else
                               list(dict.fromkeys(list(changed["doc_ids"]) +
                                                  list(changed.get("mention_doc_ids") or []))))
        # Linked mentions (Phase 3a) follow the documents that changed AND the entities that did: a
        # new entity, a renamed one, or a name that just became ambiguous changes which chunks name
        # it without touching any document. Only the affected documents are re-linked.
        docs = (None if chunks_stale else
                list(changed["doc_ids"]) + list(changed.get("mention_doc_ids") or []))
        hand = HANDOFF
        if docs is not None and defer_linked_enabled() and \
                getattr(self.store, "refresh_linked_mentions", None) is not None:
            add_pending_linked(self.store, docs, changed["entity_ids"])   # cg29: see above
        elif docs is not None and hand is not None and \
                getattr(self.store, "refresh_linked_mentions", None) is not None and \
                hand(list(docs), list(changed["entity_ids"])):
            pass                                                          # cg31: the worker's
        else:
            self._refresh_linked(docs, changed["entity_ids"])
        self._mark_through(since, changed, mat)

    def merge_incremental(self, floor: Optional[float] = None) -> bool:
        """cg38: fold the merge(s) past the watermark into the materialized state and the mention
        projections IN PLACE — the work of `rebuild_from_log()` for a merge, restricted to what a
        merge changes (see SqliteLogStore.merge_incremental). False means "not eligible, nothing
        was changed": the caller does the full rebuild it always did. Caller holds write_lock()."""
        fold = getattr(self.store, "merge_incremental", None)
        if fold is None or not getattr(self.graph, "supports_partial_documents", False):
            return False
        info = fold(floor=floor)
        if info is None:
            return False
        link_docs, docs = info["link_docs"], sorted(set(info["link_docs"]) | set(info["mention_docs"]))
        if link_docs:
            # a document whose links repointed: its link mentions are the graph store's half
            documents = self._prepare_documents(only=link_docs)
            self.graph.project_incremental({"entities": [], "relationships": [],
                                            "documents": documents, "documents_scope": "changed"})
        self._refresh_mentions(docs)
        # The linker re-reads every affected document (0.1-0.25 s each; a hub entity's merge names
        # dozens): the engine hands it to the extract worker exactly as `project()` does, so the
        # accept does not wait for it. Until it lands the loser's `linked` mentions name an entity
        # that is gone; nothing reads them as a fact.
        hand = HANDOFF
        if hand is not None and getattr(self.store, "refresh_linked_mentions", None) is not None \
                and hand(list(docs), list(info["winners"])):
            pass
        else:
            self._refresh_linked(docs, info["winners"])
        self.store.mark_projected()
        return True

    def flush_linked_batch(self, limit: int) -> int:
        """cg77: re-link at most `limit` of the pending documents (caller holds the write lock);
        returns how many are STILL pending. The dictionary is rebuilt per batch, so a document
        linked in a later batch sees any entity a writer added between batches."""
        key = getattr(self.store, "db_path", id(self.store))
        with _LINK_LOCK:
            p = _LINK_PENDING.get(key)
            if not p or not (p["docs"] or p["entities"]):
                return 0
            take = sorted(p["docs"])[:max(1, int(limit))]
            ents = sorted(p["entities"]) if not p["docs"] or len(take) >= len(p["docs"]) else []
        self._refresh_linked(take, ents)
        with _LINK_LOCK:
            p = _LINK_PENDING.get(key)
            if p:
                p["docs"].difference_update(take)
                if ents:
                    p["entities"].difference_update(ents)
                left = len(p["docs"]) + len(p["entities"])
                snap = {"docs": sorted(p["docs"]), "entities": sorted(p["entities"])}
            else:
                left, snap = 0, {"docs": [], "entities": []}
        sink = PENDING_SINK
        if sink is not None:
            try:
                sink(snap)
            except Exception:  # noqa: BLE001
                pass
        return left

    def flush_linked(self) -> int:
        """cg29: re-link everything the deferred projections would have (caller holds the write
        lock). Returns the number of documents considered."""
        key = getattr(self.store, "db_path", id(self.store))
        with _LINK_LOCK:
            p = _LINK_PENDING.pop(key, None)
        if p and (p["docs"] or p["entities"]):
            try:
                self._refresh_linked(sorted(p["docs"]), sorted(p["entities"]))
            except Exception:
                add_pending_linked(self.store, p["docs"], p["entities"])   # kept for the next try
                raise
        sink = PENDING_SINK
        if sink is not None:
            try:
                sink({"docs": [], "entities": []})
            except Exception:  # noqa: BLE001
                pass
        return len((p or {}).get("docs") or ())

    def _refresh_linked(self, doc_ids, entity_ids=()):
        """Maintain the 'linked' mention rows (canongraph/linker.py) for `doc_ids` (None = all)
        plus every document `entity_ids` may now link differently. One dictionary per call."""
        refresh = getattr(self.store, "refresh_linked_mentions", None)
        if refresh is None:
            return
        d = self.store.link_dictionary()
        if doc_ids is not None:
            docs = list(dict.fromkeys(list(doc_ids) +
                                      self.store.linked_docs_for_entities(entity_ids, d)))
            if not docs:
                return
            refresh(docs, d)
        else:
            refresh(None, d)

    def _refresh_mentions(self, doc_ids):
        """Maintain the log store's `mention` projection (v16) for `doc_ids` (None = all). A store
        without one (a test double) is simply skipped."""
        refresh = getattr(self.store, "refresh_mentions", None)
        if refresh is not None and (doc_ids is None or doc_ids):
            refresh(doc_ids)

    def _prepare_documents(self, only=None):
        """Compute chunks + embeddings (and resolve link targets) BEFORE opening the Neo4j
        tx, so embedding — the slow part — doesn't hold the projection transaction open.

        Chunks come from the PERSISTED `document_chunk` rows (Vault Task 4), not from re-running
        `chunk_text(d["text"])` here. That re-chunk was the bug: it made boundaries a property of
        whenever the projection last ran rather than of the ingest, so nothing durable existed for
        a citation to point at and a re-parse could silently repoint every later citation at
        different text. `current_chunks` falls back to chunking the text when a document has no
        version rows that provably describe its CURRENT body — see its docstring for the two cases
        (a bare `document` event from some other write path, or a body replaced without a
        companion version). The chunk STRINGS are identical either way, so the projected chunk set
        and every id derived from it are unchanged; what changes is that they now have a durable
        source.

        That persisted-rows-then-fallback rule is `effective_chunks`, and it is called rather than
        inlined so `redact_document`'s embed-cache purge can hash the very strings embedded here.
        The two used to be written separately and silently diverged for every structured document
        — see `effective_chunks` for what that cost."""
        if self.embedder is None:
            return []
        if only is None:
            docs = self.store.current_documents()
        else:
            # Keyed lookups — never load every document body to project one of them.
            docs = [d for d in (self.store.get_document(x) for x in dict.fromkeys(only)) if d]
        return [self._prepare_document(d) for d in docs]

    def prepare_for_reindex(self, doc_ids, *, embed: bool = False):
        """cg71 background re-index: prepare `doc_ids` WITHOUT writing anything shared.

        `embed=False` (the default re-index: the embedding framing is unchanged) chunks and builds
        headers only - no embedder call, no embed-cache write, no link resolution. `embed=True`
        (CG_CTX_EMBED=on) also embeds, but DEFERS the cache write-back: each prepared document
        carries its miss rows as `_cache_rows`, which the caller `put`s only after re-checking the
        document under the write lock (a redact in between purged the cache under that lock and
        must not be undone - review I1). Links are never resolved here: the caller resolves them
        under the lock (review I2)."""
        docs = [d for d in (self.store.get_document(x) for x in dict.fromkeys(doc_ids)) if d]
        if embed and self.embedder is None:
            return []
        return [self._prepare_document(d, embed=embed, defer_cache=True, links=False) for d in docs]

    def resolve_links(self, links):
        """[(label, entity_id)] for a document's raw `links` (see `_prepare_document`)."""
        # A link to a key with no identity slot yet still resolves: ids are deterministic, so the
        # id minting WILL give it is known now (and a graph store MATCHing an absent node simply
        # skips it, as before). That is what lets a mention precede its entity.
        resolve = getattr(self.store, "endpoint_or_derived_id", None) or self.store.find_endpoint_id
        out = []
        for link in links or ():
            label = self._label.get(link["entity_type"])
            eid = resolve(link["entity_type"], link["entity_key"])
            if label and eid:
                out.append((label, eid))
        return out

    def _prepare_document(self, d, *, embed: bool = True, defer_cache: bool = False,
                          links: bool = True):
        """Chunk + embed ONE document and resolve its links (see `_prepare_documents`).

        ONE CHUNK IDENTITY: `chunk_ids` are the vault's ids (`chunk:docver:…`), the SAME ids
        citations and `assertion_evidence` carry, and `chunk_meta` carries each chunk's offsets,
        page and heading path. Every index written from this (vectors, FTS, mentions) keys on them;
        the positional `{doc_id}#c{i}` namespace is gone."""
        rows = effective_chunk_rows(self.store, d["doc_id"], d["text"])
        chunks = [r["text"] for r in rows]
        # DOCUMENT-side embedding (an asymmetric encoder prefixes queries and passages
        # differently — see embed.embed_documents). An embedder that opts in with
        # `contextualize_documents` also sees "title > heading path" in front of each chunk; the
        # chunk TEXT that is stored, indexed and cited is untouched (see embed.document_context).
        embed_fn = lambda texts: _embed_documents(self.embedder, texts)  # noqa: E731
        contexts = None
        # cg71: the deterministic header (title | type | date | section | row labels) rides with every
        # chunk into the keyword index and (below) the embedding text; stored/cited text is untouched.
        from . import chunkctx
        headers = chunkctx.doc_headers(d.get("source") or d["doc_id"], d.get("text"), rows,
                                       store=self.store, doc_id=d["doc_id"]) \
            if chunks else []
        if chunks and getattr(self.embedder, "contextualize_documents", False):
            title = d.get("source") or d["doc_id"]
            # OFF by default: measured no better than the title > heading framing (cg71 report), and
            # leaving it keeps every existing vector valid, so the v1 -> v2 upgrade re-embeds nothing.
            if chunkctx.enabled("CG_CTX_EMBED", "off"):
                contexts = headers
            else:
                contexts = [document_context(title, r.get("heading_path")) for r in rows]
        cache_rows = []
        if not embed:
            embs = None                      # index-only (cg71 re-index): vectors untouched
        elif not chunks:
            embs = []
        elif self.embed_cache is not None and defer_cache:
            embs, cache_rows = self.embed_cache.embed_deferred(chunks, embed_fn, contexts=contexts,
                                                               render=render_with_context)
        elif self.embed_cache is not None:
            # Memoize by (embedder identity, context, chunk content): only cache-miss chunks are
            # embedded (batched), producing embeddings identical to the non-cached path.
            embs = self.embed_cache.embed_cached(chunks, embed_fn, contexts=contexts,
                                                 render=render_with_context)
        else:
            embs = embed_fn([render_with_context(x, c) for x, c in
                             zip(contexts or [""] * len(chunks), chunks)])
        out = {"doc_id": d["doc_id"], "source": d["source"],
               "chunks": chunks, "embs": embs,
               "links": self.resolve_links(d["links"]) if links else [], "chunk_ctx": headers,
                "chunk_ids": [r["chunk_id"] for r in rows],
                "chunk_meta": [{k: r[k] for k in ("document_version_id", "char_start",
                                                  "char_end", "page", "heading_path")}
                               for r in rows]}
        if defer_cache:
            out["_cache_rows"] = cache_rows
        return out

    def rebuild_from_log(self, floor: Optional[float] = None, defer_linked: bool = False):
        """Source-of-truth rebuild: replay the event log into materialized state, then
        atomically swap the graph projection. The wipe and the re-projection run in ONE
        transaction (in the GraphStore), so a mid-rebuild failure rolls back — the
        previously-served graph is never left empty or half-projected. The log is never
        modified.

        `floor` (Tier 1 #5 confidence-floor guard, optional): forwarded to
        ``store.replay()`` -- the confidence floor its entity-property fold applies. Callers that
        know the active profile's fully-resolved floor (server.py's `_demote_floor()`) should pass
        it explicitly so this full rebuild reproduces exactly what prior incremental
        apply_incremental() calls (with the SAME floor) already decided (the equivalence
        invariant); omitted, it falls back to the store's env-only default.

        `defer_linked` (cg77): do not run the whole-memory `linked`/`coref` mention refresh here
        -- record every document as pending instead (`add_pending_linked`) and let the caller
        drain it in batches (`flush_linked_batch`), each under its own short write lock, so the
        longest part of a rebuild no longer holds one transaction-length lock. The result after
        the drain is identical to the inline refresh.

        Trade-off: a full rebuild is one large transaction; fine at current scale, but very
        large graphs may need a batched/namespace-swap strategy (Neo4j Community has no
        online DB swap). See docs/LIMITATIONS.md."""
        folded = self.store.replay(floor=floor)
        mat = None if isinstance(folded, int) else self._materialized_mark()   # s7/F7
        self.graph.ensure_schema(self.embedder.dim if self.embedder else None)
        snap = self.snapshot()
        self.graph.rebuild(snap)
        # Rebuild the lexical keyword index (#12) from the SAME snapshot document set, so a full
        # rebuild (redact/merge/alias/marker fallback) drops removed docs' chunks from the keyword
        # index too — self-healing and identical to the graph's chunk set (empty set wipes it).
        self.store.index_chunks(snap["documents"])
        self._refresh_mentions(None)
        if defer_linked and getattr(self.store, "refresh_linked_mentions", None) is not None:
            # the rows of documents that no longer exist go now (a batch only replaces the
            # documents it names); the rest are re-linked batch by batch
            drop = getattr(self.store, "drop_orphan_linked_mentions", None)
            if drop is not None:
                drop()
            with _LINK_LOCK:
                _LINK_PENDING.pop(getattr(self.store, "db_path", id(self.store)), None)
            add_pending_linked(self.store, [d["doc_id"] for d in self.store.current_documents()], ())
        else:
            self._refresh_linked(None)
            with _LINK_LOCK:              # a full re-link covers whatever was deferred (cg29)
                _LINK_PENDING.pop(getattr(self.store, "db_path", id(self.store)), None)
        if not isinstance(folded, int):
            # s7/F7: same rule as project(): not past what is materialized
            if mat is None:
                self.store.mark_projected()
            else:
                self.store.mark_projected(upto=mat)
            return
        # s7/H1: the steps above work from what replay() folded. Another process may have
        # appended (and projected) a document meanwhile, and the whole-table replace of the graph
        # and keyword index drops it. Mark only what was folded; whatever came later is then still
        # past the watermark, and one incremental pass puts it back. One engine: head == folded,
        # nothing is past it, and nothing extra runs.
        self.store.mark_projected(upto=folded)
        if self.store.head_event_id() > folded:
            self.project()
