"""Deterministic identity for vault objects.

Content-addressing is a CORRECTNESS requirement here, not tidiness. Chunk ids were positional
(`{doc_id}#c{i}`), so a re-parse that shifted boundaries by one silently repointed every later
citation at different text — in a product whose entire claim is that a citation resolves to the
exact span it came from.

The chunk id carries BOTH position and a content hash: position because two identical chunks in
one document are still distinct locations, and the hash because it is what lets a consumer
detect that the text under a citation changed.
"""
import hashlib


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def asset_id(sha256: str) -> str:
    return f"asset:sha256:{sha256}"


def document_version_id(doc_id: str, ordinal: int) -> str:
    return f"docver:{doc_id}:v{ordinal}"


def chunk_id(doc_version_id: str, index: int, text: str) -> str:
    return f"chunk:{doc_version_id}:{index:06d}:{_sha256(text)[:12]}"


# The ordinal a document that has NO persisted version is indexed under. Real ordinals start at 1
# (`documents.next_ordinal`), so a v0 id can never collide with a persisted chunk's id.
FALLBACK_ORDINAL = 0


def fallback_chunk_id(doc_id: str, index: int, text: str) -> str:
    """The chunk id of a document with no persisted boundaries (a bare `document` event from a
    batched `ingest` or a team-sync import, re-chunked at projection time).

    ONE NAMESPACE. Such a chunk used to be `{doc_id}#c{i}` — and so was every OTHER chunk in the
    search index, FTS and MENTIONS, while citations and evidence used `chunk:docver:…`. The two
    were never joined, which is why `chunk_mentions` was always empty for uploaded files. Now there
    is one shape everywhere; a fallback chunk is marked only by its impossible ordinal (v0), not by
    a second format. It is still content-addressed, so a changed body yields new ids."""
    return chunk_id(document_version_id(doc_id, FALLBACK_ORDINAL), index, text)


def doc_id_of_chunk(cid: str):
    """The doc_id a chunk id belongs to, parsed from the id itself — no lookup.

    `chunk:docver:<doc_id>:v<n>:<index>:<hash>` is split from the RIGHT, so a doc_id that itself
    contains ':' survives. The legacy positional `{doc_id}#c{i}` form is still understood so a
    caller holding an old id (a pre-upgrade index row) degrades gracefully. None when `cid` is
    neither."""
    if not cid:
        return None
    if cid.startswith("chunk:docver:"):
        parts = cid[len("chunk:"):].rsplit(":", 2)
        if len(parts) == 3:
            dvid = parts[0]
            head, sep, ver = dvid[len("docver:"):].rpartition(":")
            if sep and ver.startswith("v"):
                return head
        return None
    did, sep, _ = cid.rpartition("#c")
    return did if sep else None
