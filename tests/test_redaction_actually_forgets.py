"""Two ways "forget this document" was FALSE — and the tests that keep it true.

`redact_document` is the one sanctioned exception to this system's append-only rule: it physically
deletes a document so the text is genuinely gone. Two paths did not actually forget, and neither
was visible to the existing suites, for the same underlying reason — both suites exercise the easy
half of a fork in the code.

A. THE EMBEDDINGS SURVIVED. The projector embeds `effective_chunks(...)` — the PERSISTED
   `document_chunk` rows, which for an `ingest_file` document come from SECTION-AWARE chunking
   (split at headings). The purge re-derived its own list with the PLAIN chunker instead. Different
   chunker, different strings, different sha256 cache keys, so the purge deleted NOTHING at all for
   every structured document — a 100% miss, not a partial one, on exactly the documents the desktop
   drop path creates. `tests/test_redaction.py` only ever redacts `ingest_document` text, where the
   two chunkers happen to agree, which is precisely why this shipped.

B. NON-ASCII DOC IDS WERE NEVER PURGED FROM THE LOG. The evidence purge prefilters candidate events
   with a LIKE built from the RAW doc_id, but the embedded backend stores payloads via
   `json.dumps(...)` at its default `ensure_ascii=True`. `contrat-café.md` is written as
   `contrat-caf\\u00e9.md` and never matched its own payload, so the spans stayed in the log and the
   next `rebuild_from_log()` put every citation back. `tests/test_assertion_evidence.py` uses ASCII
   filenames throughout, so its rebuild test passed while the guarantee did not hold.

Every assertion here is against the STORED artifact — cache rows, log payloads, materialized rows
after a rebuild — never against a return value. A redaction that reports success over rows still on
disk is the bug.
"""
import hashlib
import json
import os
import sqlite3

import pytest


# ── fixtures ─────────────────────────────────────────────────────────────────────────────────

@pytest.fixture()
def S(tmp_path, monkeypatch):
    """An isolated embedded profile driving the real server write path, with the lightweight
    default embedder so the embed cache is genuinely populated."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    import canongraph.server as srv
    from canongraph import profile as P
    P.create_profile("forget", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("forget")
    srv._reset_backend()
    yield srv
    l, g = srv._backend()
    l.close(); g.close()
    srv._reset_backend()


def _cache_path(S):
    from canongraph import profile as P
    return os.path.join(P.resolve_profile().data_dir, "embed_cache.sqlite")


def _cached_rows_for(S, chunks):
    """How many embed-cache rows exist for these exact chunk strings. Reads the cache file
    DIRECTLY: the cache is keyed by `sha256(chunk)`, so this asks the same question the purge has
    to answer, without going through the code under test."""
    hashes = [hashlib.sha256(c.encode()).hexdigest() for c in chunks]
    if not hashes:
        return 0
    con = sqlite3.connect(_cache_path(S))
    try:
        ph = ",".join("?" for _ in hashes)
        return con.execute(
            f"SELECT count(*) FROM embed_cache WHERE content_hash IN ({ph})", hashes).fetchone()[0]
    finally:
        con.close()


def _persisted_chunks(S, doc_id):
    """The chunk strings actually stored for `doc_id` — i.e. the ones the projector embedded.
    Must be read BEFORE the redaction, which deletes the version and chunk events."""
    store = S._store()
    versions = store.document_versions(doc_id)
    assert versions, f"{doc_id} has no persisted version rows — the test is not on the file path"
    dvid = versions[-1]["document_version_id"]
    return [r["text"] for r in store.document_chunks(dvid)]


# ── Defect A: a redacted document's EMBEDDINGS must not survive in the cache ─────────────────

_STRUCTURED_DOC = (
    "# Acquisition Memo\n\n"
    "Acme Corporation is acquiring Beta Industries this quarter.\n\n"
    "## Consideration\n\n"
    "The undisclosed price is quokka phosphorescent ledger nightingale million.\n\n"
    "## Retention\n\n"
    "Deal papers are kept for ninety days and then destroyed.\n"
)


def test_the_chunkers_really_do_disagree_on_a_structured_document(S, tmp_path):
    """The premise the next test rests on, pinned separately so a failure says WHICH thing broke.

    If structured and plain chunking ever produced the same strings for this document, the purge
    test below would pass no matter what the purge did — which is exactly the blind spot that let
    the defect ship. This asserts the fork is real: `ingest_file` splits at headings, `chunk_text`
    packs the sections together, and the two lists are not equal."""
    from canongraph.chunk import chunk_text

    p = tmp_path / "memo.md"
    p.write_text(_STRUCTURED_DOC)
    S.ingest_file(str(p))

    persisted = _persisted_chunks(S, "memo.md")
    plain = chunk_text(S.get_document("memo.md")["text"])
    assert len(persisted) > 1, "structured chunking did not split this document at its headings"
    assert persisted != plain, (
        "structured and plain chunking agree on this document, so it cannot detect a purge that "
        "re-chunks with the wrong chunker — pick a document with more structure")


def test_redacting_a_file_ingested_document_purges_its_embeddings(S, tmp_path):
    """THE ONE THAT DECIDES WHETHER THE VECTORS ARE GONE.

    A residual embedding is not a bookkeeping wart: embedding inversion can recover a usable
    approximation of the source text, so a cache that still holds the vectors of a redacted
    document has not forgotten it. The document arrives through `ingest_file` — the desktop drop
    path, and the path whose chunks are structured — because on the `ingest_document` text path the
    two chunkers agree and the bug is invisible.

    The assertion is over the PERSISTED chunk strings (what was embedded), read before the purge
    deletes them. Asserting over `chunk_text(text)` here would re-create the defect inside the
    test."""
    p = tmp_path / "memo.md"
    p.write_text(_STRUCTURED_DOC)
    S.ingest_file(str(p))

    persisted = _persisted_chunks(S, "memo.md")
    assert _cached_rows_for(S, persisted) == len(persisted) > 0, \
        "the document's chunks were never embedded — the test cannot prove a purge"

    S._redact_document("memo.md")

    assert _cached_rows_for(S, persisted) == 0, (
        "the embed cache still holds vectors for the redacted document's chunks: the purge "
        "re-chunked with the plain chunker and missed every structured chunk")


def test_redacting_one_document_leaves_another_documents_embeddings_alone(S, tmp_path):
    """The purge must be exactly as wide as the document it names. Fixing a 100% miss by widening
    into a cache-clearing sledgehammer would trade a privacy bug for a performance one — every
    surviving document would have to be re-embedded on the next projection."""
    doomed = tmp_path / "doomed.md"
    doomed.write_text(_STRUCTURED_DOC)
    survivor = tmp_path / "survivor.md"
    survivor.write_text("# Survivor\n\nBeta runs dental clinics.\n\n## Notes\n\nNothing to hide.\n")
    S.ingest_file(str(doomed))
    S.ingest_file(str(survivor))

    doomed_chunks = _persisted_chunks(S, "doomed.md")
    survivor_chunks = _persisted_chunks(S, "survivor.md")
    assert _cached_rows_for(S, survivor_chunks) == len(survivor_chunks) > 0

    S._redact_document("doomed.md")

    assert _cached_rows_for(S, doomed_chunks) == 0
    assert _cached_rows_for(S, survivor_chunks) == len(survivor_chunks), \
        "redacting one document evicted another document's embeddings"


def test_the_purge_and_the_projector_read_chunks_through_the_same_function(S, tmp_path):
    """A behavioural test can only catch the divergence AFTER someone reintroduces it. This pins
    the structural reason it cannot come back: there is ONE function that answers "which strings
    represent this document", and both the writer and the eraser call it."""
    import inspect
    import re
    from canongraph import project, server
    from canongraph.vault.documents import effective_chunks

    p = tmp_path / "same.md"
    p.write_text(_STRUCTURED_DOC)
    S.ingest_file(str(p))
    store = S._store()
    text = S.get_document("same.md")["text"]
    assert effective_chunks(store, "same.md", text) == _persisted_chunks(S, "same.md")

    assert "effective_chunks" in inspect.getsource(project.Projector._prepare_documents), \
        "the projector no longer embeds effective_chunks — the eraser is now aimed at nothing"
    # EVERY `cache.purge(...)` in the codebase, checked by what it is HANDED.
    #
    # THIS SWEEP USED TO NAME TWO FUNCTIONS — server._redact_document and
    # server._purge_doc_embeddings — and that is precisely how a FOURTH site survived it. The CLI's
    # own `redact` (cli.py) went on calling `cache.purge(chunk_text(doc["text"]))` for months while
    # this test reported the drift closed, because a hardcoded pair cannot notice a third caller.
    # A guard against call-site drift that only inspects the sites you already knew about is not a
    # guard. So: walk the package, find every call, and make a NEW one fail by default.
    import pathlib
    pkg = pathlib.Path(project.__file__).resolve().parent
    sites = []
    for path in sorted(pkg.rglob("*.py")):
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for arg in re.findall(r"cache\.purge\(([^\n]*)\)", line):
                sites.append((path.relative_to(pkg.parent), lineno, arg))

    assert sites, "nothing in the package purges the embed cache at all"
    for relpath, lineno, arg in sites:
        assert "embedded_chunks_all_versions" in arg, (
            f"{relpath}:{lineno} purges the cache with {arg!r} — it must hash EVERY string the "
            "projector ever embedded for this document (all versions), or it leaves vectors behind")
    # ... and that eraser must be built on the writer's function, so they cannot drift apart.
    from canongraph.vault import documents as _vd
    assert "effective_chunks" in inspect.getsource(_vd.embedded_chunks_all_versions)
    # Pin the count so a site that DISAPPEARS is caught too: a purge silently deleted is the same
    # privacy failure as a purge aimed wrong, and the loop above passes vacuously without this.
    assert len(sites) >= 3, (
        f"expected at least 3 embed-cache purge sites (CLI redact, server redact, origin purge); "
        f"found {len(sites)}: {sites}")


# ── Defect B: a non-ASCII doc_id must still be purged from the LOG, not just the table ───────

NON_ASCII_DOC_ID = "contrat-café.md"
_EVIDENCE_DOC = "# Contrat\n\nCafé Holdings signed the agreement in Paris.\n"


def test_a_non_ascii_doc_id_is_escaped_in_the_stored_payload(S, tmp_path):
    """The mechanism, pinned on its own so the rebuild test below cannot pass for the wrong reason.

    The embedded backend serializes payloads with `json.dumps(...)`, whose default
    `ensure_ascii=True` escapes `é` to `\\u00e9`. A prefilter built from the raw doc_id therefore
    cannot match its own payload — and if this ever stops being true (a backend switching to
    `ensure_ascii=False`), this test tells you the escaping story has changed rather than leaving
    the purge test silently testing nothing."""
    p = tmp_path / NON_ASCII_DOC_ID
    p.write_text(_EVIDENCE_DOC)
    S.ingest_file(str(p))
    raw = S._store().query(
        "SELECT payload FROM event_log WHERE kind = 'document'")[0]["payload"]
    assert isinstance(raw, str)
    assert NON_ASCII_DOC_ID not in raw, "payloads are no longer ascii-escaped; revisit the fix"
    assert "contrat-caf\\u00e9.md" in raw


def _evidence_spans_left_in_the_log(store, doc_id):
    """Every surviving proposal payload span that still points into `doc_id`. Read from the LOG,
    because that is what a rebuild re-derives from — the materialized table is downstream."""
    left = []
    for ev in store.read_events():
        if ev["kind"] not in ("proposal_created", "proposal_resolved"):
            continue
        payload = ev["payload"] if isinstance(ev["payload"], dict) else json.loads(ev["payload"])
        for span in payload.get("evidence") or []:
            if isinstance(span, dict) and span.get("doc_id") == doc_id:
                left.append(span)
    return left


def test_redacting_a_non_ascii_doc_id_survives_a_rebuild(S, tmp_path):
    """THE ONE THAT DECIDES WHETHER THE EVIDENCE IS GONE.

    The rebuild is the essential step, and the only one that can see this defect. Deleting the
    `assertion_evidence` rows always worked; the rows are DERIVED, so leaving the spans in the
    `proposal_created` / `proposal_resolved` payloads means the very next `rebuild_from_log()`
    faithfully reconstructs every citation into the document the user asked to forget. A privacy
    guarantee that survives only until the next rebuild is not one."""
    p = tmp_path / NON_ASCII_DOC_ID
    p.write_text(_EVIDENCE_DOC)
    S.ingest_file(str(p))
    passage = S.search("Café Holdings", top_k=1)["passages"][0]
    assert passage["doc_id"] == NON_ASCII_DOC_ID

    r = S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "company",
                          "properties": {"name": "Café Holdings"}},
                  evidence=[{"chunk_id": passage["chunk_id"], "doc_id": passage["doc_id"],
                             "char_start": passage["char_start"],
                             "char_end": passage["char_end"]}])
    S.accept_proposal(r["proposal_id"], actor="joe")
    assert S._store().assertion_evidence_for("company:Café Holdings")

    S.redact(NON_ASCII_DOC_ID)

    # The log itself no longer carries a pointer into the redacted document ...
    assert _evidence_spans_left_in_the_log(S._store(), NON_ASCII_DOC_ID) == [], \
        "the evidence spans are still in the log — a rebuild will resurrect them"

    # ... which is what makes the rebuild safe. This is the step that fails without the fix.
    with S._store().write_lock():
        S._projector().rebuild_from_log()
    assert not S._store().assertion_evidence_for("company:Café Holdings"), \
        "a rebuild re-derived evidence pointing into a redacted non-ascii document"

    # And the surgical part of the purge still holds: the review history stays, minus the spans.
    row = S._store().proposal(r["proposal_id"])
    assert row is not None and row["status"] == "accepted"
    assert row["evidence"] == []


# ── Defect B at the store level, on BOTH backends ────────────────────────────────────────────
#
# The `log_store` fixture is parametrized over Postgres and SQLite. Postgres SKIPS when it is not
# running locally, which is the normal case on a dev machine and in CI — so on a default checkout
# only the SQLite parametrization actually executes. That is stated plainly rather than papered
# over: SQLite is where the defect lives (Postgres stores payloads as JSONB and renders
# `payload::text` unescaped, so its raw-only prefilter matched by luck), and both backends now go
# through the same `evidence_doc_like_patterns` helper so they cannot drift apart again.

_SPAN_DOC = "doc-café-über.md"


def _proposal_events(doc_id, proposal_id="prop:document_extraction:x"):
    span = {"chunk_id": "chunk:1", "doc_id": doc_id, "char_start": 0, "char_end": 10}
    change = {"kind": "entity", "entity_type": "company", "properties": {"name": "Café Co"}}
    return [
        {"kind": "proposal_created",
         "payload": {"proposal_id": proposal_id, "origin": "document_extraction",
                     "status": "pending", "change": change, "evidence": [span],
                     "rationale": None, "actor": "test"}},
        {"kind": "proposal_resolved",
         "payload": {"proposal_id": proposal_id, "status": "accepted", "resolved_by": "joe",
                     "resolved_at": "2026-01-01T00:00:00+00:00", "reason": None,
                     "subject": "company:Café Co", "evidence": [span]}},
    ]


def test_redact_purges_non_ascii_evidence_on_every_backend(log_store):
    """Same guarantee, at the store contract, on whichever backends are reachable."""
    log_store.append_events(_proposal_events(_SPAN_DOC))
    log_store.replay()
    assert log_store.assertion_evidence_for("company:Café Co")

    log_store.redact_document(_SPAN_DOC)
    assert not log_store.assertion_evidence_for("company:Café Co")

    assert _evidence_spans_left_in_the_log(log_store, _SPAN_DOC) == [], \
        "the spans survived in the log payloads"
    log_store.replay()                              # the resurrection step
    assert not log_store.assertion_evidence_for("company:Café Co"), \
        "a replay re-derived evidence pointing into a redacted non-ascii document"


def test_redact_still_spares_a_different_documents_evidence_on_every_backend(log_store):
    """The widened prefilter must not widen what is actually STRIPPED. Correctness lives in the
    per-span check, and this is the pin that says so."""
    log_store.append_events(_proposal_events(_SPAN_DOC, "prop:document_extraction:doomed")
                            + _proposal_events("doc-café-other.md",
                                               "prop:document_extraction:keep"))
    log_store.replay()

    log_store.redact_document(_SPAN_DOC)
    log_store.replay()

    assert _evidence_spans_left_in_the_log(log_store, _SPAN_DOC) == []
    assert _evidence_spans_left_in_the_log(log_store, "doc-café-other.md"), \
        "redacting one document stripped a different document's spans"
    assert log_store.proposal("prop:document_extraction:keep")["evidence"]


@pytest.mark.parametrize("doc_id", [
    "plain-ascii.md",                 # unchanged: one pattern, exactly as before
    "contrat-café.pdf",               # the reported shape
    "überß.txt",            # latin-1 supplement
    "契約.md",                         # CJK — three-byte escapes
    "emoji-🔥.md",                    # astral plane: json.dumps emits a surrogate PAIR
    'quote".md',                      # a character json escapes for a NON-unicode reason
    "under_score%pct.md",             # LIKE metacharacters — must widen, never narrow
])
def test_the_prefilter_matches_the_payload_a_backend_would_actually_write(doc_id):
    """The helper's contract, checked against the real serializer rather than by inspection: at
    least one returned pattern must match the payload `json.dumps` produces, for every doc_id
    shape. Translated to Python's `fnmatch` since LIKE's `%`/`_` are `*`/`?`."""
    import fnmatch
    from canongraph.backends.log_base import evidence_doc_like_patterns

    payload = json.dumps({"evidence": [{"chunk_id": "c1", "doc_id": doc_id}]}, sort_keys=True)
    pats = evidence_doc_like_patterns(doc_id)
    globs = [p.replace("%", "*").replace("_", "?") for p in pats]
    assert any(fnmatch.fnmatchcase(payload, g) for g in globs), \
        f"no prefilter pattern {pats} matches the payload a backend writes: {payload}"

    # And the un-escaped rendering Postgres' JSONB gives back must match too.
    unescaped = json.dumps({"evidence": [{"chunk_id": "c1", "doc_id": doc_id}]},
                           sort_keys=True, ensure_ascii=False)
    assert any(fnmatch.fnmatchcase(unescaped, g) for g in globs), \
        f"no prefilter pattern {pats} matches the unescaped payload: {unescaped}"
