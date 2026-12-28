"""Document VERSIONS and their persisted chunks — the durable object a citation points at.

The problem this exists to fix: document text used to be re-chunked on every projection pass
(`Projector._prepare_documents` called `chunk_text(document.text)` each time), so chunk
boundaries were EPHEMERAL. Nothing durable existed for a citation to reference, and a re-parse
that shifted one boundary silently repointed every later citation at different text.

The shape of the fix, and the one rule it must obey: the boundaries are computed ONCE, HERE, at
append time, and written into the event log as their own events (`document_version_created`,
`chunk_set_created`). Materialization then just replays what the log already says. That ordering
is not incidental — the log is authoritative and replay must stay a PURE FOLD, so every
transformation happens BEFORE the append; nothing downstream ever recomputes boundaries or
rewrites a historical payload. A rebuild therefore reproduces the exact same rows, and the
citation Task 5 hangs off them keeps resolving to the same span.

Each chunk carries BOTH its text and its `(char_start, char_end)` offsets into the document body.
The offsets are the citation primitive: `document.text[char_start:char_end]` IS the chunk, so a
consumer can highlight the exact source region a passage came from. That is only expressible
because `chunk.chunk_spans` selects spans rather than rebuilding text — the previous chunker
stripped each sentence, rejoined with single spaces, and PREPENDED the previous chunk's tail as
overlap, so a chunk was generally not a contiguous substring of the source and no (start, end)
pair could recover it.

The text is stored ALONGSIDE the offsets rather than being dropped in favour of them, for two
reasons. It is what makes a chunk of a SUPERSEDED version still readable after the document row's
body has moved on (offsets alone would resolve against the wrong text, silently). And it is what
`redact_document` has to purge: persisting chunk text re-opens the privacy hole redaction exists
to close, so the compensating obligation is that redaction purges these events too (both backends
do) or a physical purge would leave the body behind in the chunk events.
"""
import hashlib
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from ..chunk import chunk_spans_structured, chunk_text
from .ids import chunk_id, document_version_id, fallback_chunk_id

if TYPE_CHECKING:  # pragma: no cover - import only for type checkers
    from ..extract.base import Section

DOCUMENT_VERSION_CREATED = "document_version_created"
CHUNK_SET_CREATED = "chunk_set_created"


def content_sha256(text: str) -> str:
    """Content address of a document's text. Persisted on the version row so a reader can prove
    the stored chunks still describe the CURRENT `document.text` — the guard that keeps a
    document written through some OTHER path (a raw `document` event with no companion version
    events) from being served stale chunks."""
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def heading_paths(sections: Optional[List["Section"]]) -> Dict[int, Optional[str]]:
    """`{id(section): "Architecture > Retention"}` — each section's heading prefixed by the
    ancestor headings that ENCLOSE it, joined by `" > "`.

    A leaf heading alone is frequently ambiguous: "Retention" says nothing in a document that
    retains logs, backups and staff, and a citation that names only the leaf sends the reader to
    the wrong part of the document. The path is what disambiguates it.

    Nesting is read from `level`, not from containment, because that is how extractors express it:
    `_markdown_sections` (and the DOCX heading walker) emit a FLAT ordered partition where each
    section runs to the next heading of ANY level, so `## Retention` does not lie inside
    `# Architecture` positionally — only ordinally. Hence the stack: walking sections in document
    order and popping every entry whose level is >= this one leaves exactly the still-open
    ancestors. A section carrying no heading (a spreadsheet's untitled sheet) gets None and is not
    pushed — it is not an ancestor of anything, and inventing a name for it would be the same
    fabrication the NULL columns exist to avoid.

    Keyed by `id()` rather than by the Section: two structurally identical sections are `==` (it is
    a frozen dataclass) but occupy different positions in the document and so have different
    paths, and the caller is handed back the very objects it passed in.
    """
    stack: List[Tuple[int, str]] = []          # the enclosing headings, outermost first
    out: Dict[int, Optional[str]] = {}
    for sec in sorted(sections or [], key=lambda s: (s.start, s.end)):
        heading = (sec.heading or "").strip()
        if not heading:
            out[id(sec)] = None
            continue
        while stack and stack[-1][0] >= sec.level:
            stack.pop()
        out[id(sec)] = " > ".join([h for _, h in stack] + [heading])
        stack.append((sec.level, heading))
    return out


def next_ordinal(store, doc_id: str) -> int:
    """The ordinal this ingest of `doc_id` gets: 1 for the first, then 1.. in append order.

    Read from the MATERIALIZED version rows, which every write path brings up to date inside the
    same write_lock span it appends under, so the count is current. The ordinal is resolved here,
    ONCE, and then stored in the event payload — replay never recomputes it, which is what keeps a
    rebuild from renumbering versions (and so re-deriving different `document_version_id`s, and so
    different `chunk_id`s) if history is ever replayed in a different context.
    """
    return len(store.document_versions(doc_id)) + 1


def version_events(doc_id: str, text: str, ordinal: int, *,
                   asset_id: Optional[str] = None,
                   source: Optional[str] = None,
                   parser: Optional[str] = None,
                   parser_version: Optional[str] = None,
                   page_count: Optional[int] = None,
                   sections: Optional[List["Section"]] = None,
                   page_spans: Optional[List[Tuple[int, int, int]]] = None
                   ) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Build the two events that make this ingest's chunk boundaries durable.

    Returns `(events, chunks)` — the caller appends `events` in the SAME batch as the `document`
    event they describe (one atomic append: a version that outlived its document, or a document
    with no version, would both be states the log should never be able to express), and uses
    `chunks` for its own response so the reported count is provably the count that was persisted
    rather than a second, independently-computed chunking.

    `asset_id` is None for direct-text ingest — `ingest_document` receives TEXT, never a file, so
    there is no stored asset to point at. It carries the AssetStore's content address only when
    the text was extracted from a file the vault holds.

    `parser`/`parser_version`/`page_count` (v12) are that extraction's provenance, and are None
    for the same reason: no parser name is TRUE of text that arrived as text. They are recorded
    here, in the event, rather than derived on read, because a later re-parse with a better
    extractor has to be able to ask which versions are still holding the OLD parser's output —
    and the log is the only thing that still remembers, after the file is gone.

    `sections` (v13) is the extractor's structural map of this text — the headings, sheets, slides
    or pages it found. It is consumed HERE and never stored as itself: it does two things and then
    it is gone. It moves the chunk boundaries (a chunk no longer straddles a heading), and it tells
    each chunk which section it landed in, so the chunk can record the `page` and `heading_path` a
    citation reads back. None for direct-text ingest, which is what makes that path's events
    byte-identical to the ones it wrote before this feature existed.

    `page_spans` (optional) is `ExtractedDoc.page_spans`: `(start, end, page)` ranges tiling the
    text, for a format whose pages are NOT chunk walls (PDF). When given, a chunk's `page` is the
    page its FIRST character is on — whatever section it is in — and a chunk that runs onto a later
    page also records `page_end`. That is what lets a paragraph broken across a page boundary be
    ONE chunk and still cite a page. `page_end` is OMITTED when the chunk stays on one page (the
    common case, and every chunk of every other format), so those payloads are unchanged.
    """
    dvid = document_version_id(doc_id, ordinal)
    # Spans first, text derived from them — the SAME derivation `chunk_text` uses, so the stored
    # offsets and the stored text cannot disagree about what the chunk is. Computed ONCE here,
    # at append time, exactly like the ordinal: replay never re-chunks.
    #
    # `chunk_spans_structured` with no sections IS `chunk_spans` (a literal delegation), so a
    # structureless document's boundaries are unchanged by this call — the only documents whose
    # chunks move are the ones that actually have structure to chunk on.
    spans = chunk_spans_structured(text or "", sections or [])
    chunks = [(text or "")[s:e] for s, e, _sec in spans]
    paths = heading_paths(sections)
    version = {
        "kind": DOCUMENT_VERSION_CREATED,
        "payload": {"document_version_id": dvid, "doc_id": doc_id, "ordinal": int(ordinal),
                    "asset_id": asset_id, "content_sha256": content_sha256(text),
                    "source": source,
                    # OMITTED entirely when unknown, never written as an explicit null — exactly
                    # the rule `extraction_meta` follows on the document event. The event payload
                    # is what `idem_key` hashes, so a version event written by direct-text ingest
                    # stays BYTE-IDENTICAL to one written before this feature existed, and team
                    # sync keeps deduping it against an older peer's segment.
                    **({"parser": parser} if parser else {}),
                    **({"parser_version": parser_version} if parser_version else {}),
                    **({"page_count": int(page_count)} if page_count is not None else {})},
    }
    chunk_set = {
        "kind": CHUNK_SET_CREATED,
        "payload": {"document_version_id": dvid, "doc_id": doc_id,
                    "chunks": [_chunk_payload(dvid, i, c, s, e, sec, paths, page_spans,
                                              own_start=_own_start(spans, i))
                               for i, (c, (s, e, sec)) in enumerate(zip(chunks, spans))]},
    }
    return [version, chunk_set], chunks


def _own_start(spans, i: int) -> int:
    """Where chunk `i`'s OWN text begins: its start, unless the chunker carried sentences of the
    previous chunk in front of it (bounded overlap, `chunk._carry_start`), in which case it is the
    previous chunk's end. Overlap is context for the reader, not content the chunk is about: a
    chunk led by the last two lines of page 11 that is otherwise page 12 must cite page 12."""
    s, e, sec = spans[i]
    if i and spans[i - 1][2] is sec and spans[i - 1][1] > s:
        return min(e, spans[i - 1][1])
    return s


def _chunk_payload(dvid: str, index: int, text: str, start: int, end: int,
                   section: Optional["Section"],
                   paths: Dict[int, Optional[str]],
                   page_spans: Optional[List[Tuple[int, int, int]]] = None,
                   own_start: Optional[int] = None) -> Dict[str, Any]:
    """One chunk's entry in the `chunk_set_created` payload.

    Only `heading`/`level`/`page` of the section survive, via `heading_path` and `page`. The
    section's own `start`/`end` are NOT carried: they are already implied by this chunk's
    `char_start`/`char_end`, and storing them would be a second source of truth for one fact.

    `page`/`heading_path` are OMITTED entirely when the chunk has no section, never written as an
    explicit null — the rule `parser`/`extraction_meta` already follow. The event payload is what
    `idem_key` hashes, so a chunk event from a structureless document stays BYTE-IDENTICAL to one
    written before this feature existed, and team sync keeps deduping it against an older peer's
    segment."""
    page = section.page if section is not None else None
    page_end = None
    if page_spans:
        # The page of the chunk's first OWN character (past any carried overlap and whitespace).
        first = max(start, own_start if own_start is not None else start)
        body = (text or "")
        while first < end - 1 and (text is not None) and 0 <= first - start < len(body) \
                and body[first - start].isspace():
            first += 1
        page = _page_at(page_spans, first)
        last = _page_at(page_spans, max(first, end - 1))
        page_end = last if (page is not None and last is not None and last > page) else None
    path = paths.get(id(section)) if section is not None else None
    return {"chunk_id": chunk_id(dvid, index, text), "index": index, "text": text,
            "char_start": start, "char_end": end,
            **({"page": int(page)} if page is not None else {}),
            **({"page_end": int(page_end)} if page_end is not None else {}),
            **({"heading_path": path} if path else {})}


def _page_at(page_spans: List[Tuple[int, int, int]], offset: int) -> Optional[int]:
    """The page whose `(start, end)` range holds character `offset`, or None."""
    import bisect
    i = bisect.bisect_right([sp[0] for sp in page_spans], offset) - 1
    if 0 <= i < len(page_spans) and page_spans[i][0] <= offset < page_spans[i][1]:
        return int(page_spans[i][2])
    return None


def current_chunks(store, doc_id: str, text: str) -> Optional[List[str]]:
    """The persisted chunk text for `doc_id`'s current version, or None when there is none to
    trust — in which case the caller falls back to chunking `text` directly.

    None is returned in exactly two situations, both of which mean "these rows do not describe
    the text in front of me":
      * no version rows at all — the document was written through a path that appends a bare
        `document` event (a batched `ingest`, a team-sync import, a direct store call in a test);
      * the latest version's `content_sha256` does not match `text` — some later `document` event
        replaced the body without a companion version, so the stored chunks are stale.
    Serving stale chunks would be worse than re-chunking: search would return text the document
    no longer contains. The fallback is the compatibility seam, not the intended path — every
    document ingested through `ingest_document` has its boundaries persisted.
    """
    versions = store.document_versions(doc_id)
    if not versions:
        return None
    latest = versions[-1]
    if latest.get("content_sha256") != content_sha256(text):
        return None
    return [r["text"] for r in store.document_chunks(latest["document_version_id"])]


def effective_chunks(store, doc_id: str, text: str) -> List[str]:
    """THE chunk strings this document is represented by — persisted rows when they describe the
    current body, the plain re-chunk only when they do not. `current_chunks` plus its fallback, in
    one place.

    This exists because the fallback is a two-line idiom that MUST NOT be written twice. The
    projector embeds these strings; `redact_document` purges the embed cache by hashing them. When
    the purge re-derived its own list with `chunk_text(doc["text"])` instead, the two disagreed for
    every document that was chunked with structure — `ingest_file` runs `chunk_spans_structured`,
    which splits at headings, while `chunk_text` packs sections together — so the purge hashed
    strings that were never embedded and deleted NOTHING. The embed cache kept the vectors of text
    the user had asked to be forgotten, and the miss was total (not partial) precisely for the
    documents that arrive as files.

    Anything that needs "the chunks that were embedded" calls this, so the writer and the eraser
    cannot drift apart again.
    """
    chunks = current_chunks(store, doc_id, text)
    return chunk_text(text or "") if chunks is None else chunks


def effective_chunk_rows(store, doc_id: str, text: str) -> List[Dict[str, Any]]:
    """`effective_chunks` WITH identity: one dict per chunk carrying the id every index (vectors,
    FTS, mentions) and every citation now shares, plus where the chunk sits in its source.

    Persisted rows (the current version) contribute their own `chunk_id`, offsets, `page` and
    `heading_path`. The re-chunk fallback gets `fallback_chunk_id` ids and None metadata — it has
    no persisted boundaries, so no offset or heading is TRUE of it (the NULL-not-placeholder rule
    the v11/v13 migrations follow). The texts are exactly `effective_chunks`' texts, in order."""
    versions = store.document_versions(doc_id)
    if versions and versions[-1].get("content_sha256") == content_sha256(text):
        latest = versions[-1]
        return [{"chunk_id": r["chunk_id"], "text": r["text"],
                 "document_version_id": latest["document_version_id"],
                 "char_start": r.get("char_start"), "char_end": r.get("char_end"),
                 "page": r.get("page"), "heading_path": r.get("heading_path")}
                for r in store.document_chunks(latest["document_version_id"])]
    return [{"chunk_id": fallback_chunk_id(doc_id, i, c), "text": c, "document_version_id": None,
             "char_start": None, "char_end": None, "page": None, "heading_path": None}
            for i, c in enumerate(chunk_text(text or ""))]


def prepared_chunk_entries(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Flatten one PREPARED document (Projector._prepare_document's shape) into per-chunk entries:
    `{chunk_id, doc_id, source, text, embedding?, page, heading_path, ...}`.

    The single place every index derives its rows from, so the vector store, FTS and mentions
    cannot disagree about a chunk's id. A prepared document that carries no `chunk_ids` (a caller
    predating them, or a hand-built snapshot) gets `fallback_chunk_id`s — the same namespace, never
    the retired positional one."""
    texts = doc.get("chunks") or []
    ids = doc.get("chunk_ids") or [fallback_chunk_id(doc["doc_id"], i, t)
                                   for i, t in enumerate(texts)]
    metas = doc.get("chunk_meta") or [{} for _ in texts]
    ctxs = doc.get("chunk_ctx") or []
    embs = doc.get("embs")
    out = []
    for i, (cid, text) in enumerate(zip(ids, texts)):
        e = {"chunk_id": cid, "doc_id": doc["doc_id"], "source": doc.get("source"), "text": text}
        meta = metas[i] if i < len(metas) else {}
        for k in ("document_version_id", "char_start", "char_end", "page", "heading_path"):
            if meta.get(k) is not None:
                e[k] = meta[k]
        if embs is not None and i < len(embs):
            e["embedding"] = embs[i]
        if i < len(ctxs) and ctxs[i]:
            e["ctx"] = ctxs[i]
        out.append(e)
    return out


def embedded_chunks_all_versions(store, doc_id: str, text: str) -> List[str]:
    """Every chunk string this document has EVER been embedded as — the current representation
    plus the persisted chunks of every superseded version.

    The eraser's list, not the writer's. A superseded version was embedded while it was current,
    so its vectors sit in the content-hash embed cache. Purging only `effective_chunks` (the current
    body) left them there: redacting an edited document kept the vectors of every earlier draft."""
    seen = dict.fromkeys(effective_chunks(store, doc_id, text))
    for v in store.document_versions(doc_id) or []:
        for r in store.document_chunks(v["document_version_id"]):
            seen.setdefault(r["text"], None)
    return list(seen)
