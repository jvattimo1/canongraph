"""Security regression (B2): an authenticated HTTP identity's provenance must not be forgeable
by a client-supplied `payload["_prov"]`. Before the fix, `_apply_prov` kept a client's own
`_prov` VERBATIM whenever the payload already carried one (it never clobbers an existing
`_prov`) — so an authenticated caller could embed `payload["_prov"] = {"actor": "ceo",
"source_doc_id": "forged-doc", "schema_version": None}` and have the graph record a forged
author, a forged source document, and a nulled schema fingerprint, all while
`ingest()`'s own `ev["actor"] = req_actor` / `ev["schema_version"] = fp` re-stamps were silently
ignored (they land on the event dict, not inside the client's already-present `payload._prov`).

`ingest()` now strips any client-supplied `payload["_prov"]` on an authenticated write (identity
bound via `_REQUEST_ACTOR`) before folding provenance, re-threading only the legitimate
`observed_at` (valid time — WHEN the fact was true in the world, not an authorship claim) so it
still survives. The local/stdio path (no bound identity) is untouched: a caller there (e.g. the
capture skill) may still set `_prov` directly."""
import contextlib
import shutil
import tempfile

import pytest

import canongraph.server as S


@pytest.fixture()
def embedded(monkeypatch):
    """Drive the embedded backend (SqliteLogStore + KuzuGraphStore, zero external services)
    through the server module, resetting the process-wide singleton before and after."""
    d = tempfile.mkdtemp()
    monkeypatch.setenv("CG_BACKEND", "embedded")
    monkeypatch.setenv("CG_DATA_DIR", d)
    monkeypatch.setenv("CG_TOPOLOGY", "topologies/buyout-pe.yaml")
    S._reset_backend()
    try:
        yield d
    finally:
        _close_backend()
        shutil.rmtree(d, ignore_errors=True)


def _close_backend():
    if S._BACKEND is not None:
        log, graph = S._BACKEND
        for c in (log, graph):
            with contextlib.suppress(Exception):
                c.close()
    S._reset_backend()


def _forged_event(name):
    return {"kind": "entity", "entity_type": "company", "entity_key": name,
            "payload": {"properties": {"name": name},
                        "_prov": {"actor": "ceo", "source_doc_id": "forged-doc",
                                  "schema_version": None}}}


def test_authenticated_ingest_cannot_forge_actor_source_or_schema(embedded):
    from canongraph.topology import schema_fingerprint

    tok = S._REQUEST_ACTOR.set("alice")
    try:
        S.ingest([_forged_event("Forged")])
    finally:
        S._REQUEST_ACTOR.reset(tok)

    prov = S.describe_entity("Forged")["provenance"][0]
    assert prov["actor"] == "alice"                                   # not the forged "ceo"
    assert prov["source_doc_id"] != "forged-doc"                      # forged doc id dropped
    assert prov["schema_version"] == schema_fingerprint(S._topo())    # server fingerprint, not None
    assert prov["schema_version"] is not None


def test_authenticated_ingest_cannot_forge_via_top_level_event_fields(embedded):
    """B2 second channel (found in security review): _apply_prov folds provenance from the
    TOP-LEVEL event dict too, not only payload["_prov"]. A client that puts source_doc_id / actor /
    schema_version at the event top level (sibling of payload, NO _prov at all) must not be able to
    forge provenance on an authenticated write."""
    from canongraph.topology import schema_fingerprint

    ev = {"kind": "entity", "entity_type": "company", "entity_key": "TopForged",
          "actor": "ceo", "source_doc_id": "forged-doc-top-level", "schema_version": "deadbeef",
          "payload": {"properties": {"name": "TopForged"}}}   # note: NO payload["_prov"]
    tok = S._REQUEST_ACTOR.set("alice")
    try:
        S.ingest([ev])
    finally:
        S._REQUEST_ACTOR.reset(tok)

    prov = S.describe_entity("TopForged")["provenance"][0]
    assert prov["actor"] == "alice"                                   # not the forged "ceo"
    assert prov.get("source_doc_id") is None                          # dropped entirely, not just changed
    assert prov["schema_version"] == schema_fingerprint(S._topo())    # server fingerprint, not "deadbeef"


def test_authenticated_strip_is_kind_agnostic_across_a_mixed_batch(embedded):
    """The authed strip/re-stamp loop has no `kind` branch — assert it neutralizes forged
    provenance on EVERY event of a mixed entity+document batch (guards against a future kind-branch
    bypass). Checked at the LOG level (kind-agnostic, no per-kind read-back path needed): NO stored
    event's payload._prov may carry the forged actor/source, and the top-level forged source is gone."""
    forged_prov = {"actor": "ceo", "source_doc_id": "forged-prov", "schema_version": None}
    tok = S._REQUEST_ACTOR.set("alice")
    try:
        S.ingest([
            # entity: forged via payload._prov
            {"kind": "entity", "entity_type": "company", "entity_key": "MixEnt",
             "payload": {"properties": {"name": "MixEnt"}, "_prov": dict(forged_prov)}},
            # document: forged via payload._prov AND a top-level source_doc_id (both channels)
            {"kind": "document", "source_doc_id": "forged-top",
             "payload": {"doc_id": "mixdoc", "text": "hello mixed batch", "source": "s",
                         "_prov": dict(forged_prov)}},
        ])
    finally:
        S._REQUEST_ACTOR.reset(tok)

    log, _graph = S._backend()
    for ev in log.read_events():
        prov = (ev.get("payload") or {}).get("_prov") or {}
        assert prov.get("actor") in (None, "alice"), f"{ev.get('kind')} event leaked a forged actor: {prov}"
        assert prov.get("source_doc_id") in (None,), f"{ev.get('kind')} event leaked a forged source: {prov}"


def test_authenticated_ingest_preserves_legitimate_observed_at(embedded):
    ev = {"kind": "entity", "entity_type": "company", "entity_key": "ObservedForged",
          "payload": {"properties": {"name": "ObservedForged"},
                      "_prov": {"actor": "ceo", "source_doc_id": "forged-doc",
                                "schema_version": None,
                                "observed_at": "2019-06-01T00:00:00"}}}
    tok = S._REQUEST_ACTOR.set("alice")
    try:
        S.ingest([ev])
    finally:
        S._REQUEST_ACTOR.reset(tok)

    prov = S.describe_entity("ObservedForged")["provenance"][0]
    assert prov["actor"] == "alice"
    assert prov["observed_at"] == "2019-06-01T00:00:00"               # legitimate user data kept


def test_local_stdio_path_still_honors_client_prov_unchanged(embedded):
    """No _REQUEST_ACTOR bound (stdio/local) — the capture skill's own `_prov` (actor,
    source_doc_id, observed_at) must still be honored verbatim; this is NOT the authenticated
    trust boundary the fix targets."""
    ev = {"kind": "entity", "entity_type": "company", "entity_key": "LocalCapture",
          "payload": {"properties": {"name": "LocalCapture"},
                      "_prov": {"actor": "capture-skill", "source_doc_id": "session-doc-1",
                                "observed_at": "2018-01-01T00:00:00"}}}
    assert S._REQUEST_ACTOR.get() is None
    S.ingest([ev])

    prov = S.describe_entity("LocalCapture")["provenance"][0]
    assert prov["actor"] == "capture-skill"
    assert prov["source_doc_id"] == "session-doc-1"
    assert prov["observed_at"] == "2018-01-01T00:00:00"


# ── B2 follow-up: `verified` is a trust flag; an authenticated remote caller must not forge it ──
# verified exempts a fact from pruning (protect_verified) and force-promotes a demoted fact back
# above the confidence floor (prune._auto_promotions). So it is stripped on the authenticated path
# and preserved only for the local/trusted (stdio) operator.

def _verified_flags(entity_key):
    """The persisted `verified` flags on the log's entity events for entity_key."""
    log = S._store()
    return [bool(ev.get("verified")) for ev in log.read_events()
            if ev["kind"] == "entity" and ev.get("entity_key") == entity_key]


def test_authenticated_ingest_cannot_forge_verified(embedded):
    ev = {"kind": "entity", "entity_type": "company", "entity_key": "TrustMe",
          "verified": True, "payload": {"properties": {"name": "TrustMe"}}}
    tok = S._REQUEST_ACTOR.set("alice")
    try:
        S.ingest([ev])
    finally:
        S._REQUEST_ACTOR.reset(tok)
    assert _verified_flags("TrustMe") == [False]   # forged verified stripped -> defaults False


def test_local_stdio_path_still_allows_operator_verified(embedded):
    """No _REQUEST_ACTOR bound (stdio/local): the trusted operator may legitimately mark a fact
    verified — the strip targets the authenticated remote boundary only."""
    assert S._REQUEST_ACTOR.get() is None
    ev = {"kind": "entity", "entity_type": "company", "entity_key": "ReallyTrue",
          "verified": True, "payload": {"properties": {"name": "ReallyTrue"}}}
    S.ingest([ev])
    assert _verified_flags("ReallyTrue") == [True]


def test_authenticated_ingest_cannot_forge_verified_on_relationship(embedded):
    """The strip loop is kind-agnostic — a forged top-level `verified` on a RELATIONSHIP event
    (not just an entity) is stripped on the authenticated path too."""
    tok = S._REQUEST_ACTOR.set("alice")
    try:
        S.ingest([
            {"kind": "entity", "entity_type": "company", "entity_key": "A",
             "payload": {"properties": {"name": "A"}}},
            {"kind": "entity", "entity_type": "sector", "entity_key": "S",
             "payload": {"properties": {"name": "S"}}},
            {"kind": "relationship", "verified": True,
             "payload": {"rel_key": "in_sector", "from_type": "company", "from_key": "A",
                         "to_type": "sector", "to_key": "S"}},
        ])
    finally:
        S._REQUEST_ACTOR.reset(tok)
    log = S._store()
    rel_flags = [bool(ev.get("verified")) for ev in log.read_events() if ev["kind"] == "relationship"]
    assert rel_flags == [False]


# ── W4-13: close the shared-token + marker-kind ingest gaps (salvaged from PR #23) ─────────────

def test_shared_token_authenticated_write_is_server_attributed(embedded):
    """A request authenticated by the legacy SHARED token has NO per-user identity (_REQUEST_ACTOR
    is None) but IS credentialed (_REQUEST_AUTHENTICATED=True). The server must still own provenance
    — a forged actor / _prov / source_doc_id / verified is neutralized, exactly like a per-user
    authenticated write. (Before: main's B2 gated on `req_actor is not None`, so shared-token writes
    slipped through un-sanitized.)"""
    tok = S._REQUEST_AUTHENTICATED.set(True)          # matched shared token: authed, no identity
    try:
        S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "SharedForge",
                   "actor": "ceo", "source_doc_id": "forged-doc", "verified": True,
                   "payload": {"properties": {"name": "SharedForge"},
                               "_prov": {"actor": "ceo", "source_doc_id": "forged-doc"}}}])
    finally:
        S._REQUEST_AUTHENTICATED.reset(tok)
    prov = S.describe_entity("SharedForge")["provenance"][0]
    assert prov["actor"] != "ceo"                     # server-attributed, not the forged actor
    assert prov.get("source_doc_id") != "forged-doc"  # dropped
    flags = [bool(ev.get("verified")) for ev in S._store().read_events()
             if ev["kind"] == "entity" and ev.get("entity_key") == "SharedForge"]
    assert flags == [False]                           # forged verified stripped


def test_marker_kinds_cannot_be_ingested_directly(embedded):
    """A caller cannot ingest a contentless marker directly — a forged `promotion` would silently
    un-demote a pruned fact, and any marker would forge the audit trail. They are written only by
    their own tools (retract/redact/prune/alias/merge)."""
    for kind in ("promotion", "demotion", "retraction", "redaction", "alias", "merge"):
        with pytest.raises(ValueError):
            S.ingest([{"kind": kind, "payload": {"target": {"type": "entity",
                       "entity_type": "company", "key": "X"}, "actor": "x"}}])
    # the allowed kinds still ingest fine
    S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "Legit",
               "payload": {"properties": {"name": "Legit"}}}])
    assert S.describe_entity("Legit")["found"] is True
