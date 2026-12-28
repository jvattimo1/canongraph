"""Team sync as signed log replication (Fable #17).

Two CanonGraph instances share memory by exchanging **signed, deduplicated log segments**. The
event log is the source of truth, so replication is: export a signed slice of the log -> the
teammate verifies (HMAC + topology fingerprint) + imports it idempotently (dedup by the per-event
content hash) -> their projection rebuilds. Dependency-free (stdlib hmac/hashlib/json only).

A *segment* is one JSON object::

    {"manifest": {...}, "events": [...], "signature": "<hmac-sha256 hex>"}

The signature is an HMAC-SHA256, keyed by the shared team key (CG_SYNC_KEY), over the canonical
bytes of {"manifest": ..., "events": ...}. Import is **fail-closed**: a tampered or wrong-key
segment, or one whose topology fingerprint is incompatible, imports NOTHING.

MERGE SEMANTICS — HONEST v1 BOUNDARY. Imported foreign events are APPENDED to the local log and
replay in the local event_id (arrival) order; the global replay order is never rewritten. So:

* **Non-conflicting facts converge.** Teammates adding facts about DIFFERENT entities, or additive
  facts, all reach the same union of knowledge after a full exchange. Entity resolution (#10) folds
  same-named entities into one. This is the common team case and it works.
* **Concurrent edits to the SAME field are NOT auto-reconciled.** If two teammates set entity X's
  SAME property to different values, the result is last-by-local-replay-order, not a principled
  merge. This is signed ADDITIVE replication, not a CRDT — see SECURITY.md.

Only additive FACT events (entity/relationship/document) are shipped; contentless markers
(redaction/retraction/alias/merge) are NOT exported — a teammate's own entity resolution folds
same-named entities, and shipping foreign delete/fold markers would reference entities the importer
may not hold. Sharing explicit merge decisions across instances is out of scope for v1.
"""
import hashlib
import hmac
import json
from datetime import datetime, timezone

from .topology import schema_fingerprint

FORMAT = "canongraph-sync/1"

# Only additive facts are replicated (see module docstring); markers stay local.
FACT_KINDS = ("entity", "relationship", "document")


class SyncError(RuntimeError):
    """A segment could not be produced or safely imported (missing key, bad signature, or an
    incompatible topology). Import raises this fail-closed, having written nothing."""


def _canonical_bytes(obj) -> bytes:
    """Deterministic UTF-8 bytes for signing/verification: sorted keys, tight separators, no
    non-ASCII escaping — so the SAME logical segment signs to the SAME bytes on any instance."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, default=str).encode("utf-8")


def _sign(body: dict, key: str) -> str:
    """HMAC-SHA256 (hex) over the canonical bytes of the segment body {manifest, events}."""
    return hmac.new(key.encode("utf-8"), _canonical_bytes(body), hashlib.sha256).hexdigest()


def topology_manifest(topo) -> dict:
    """The topology descriptor embedded in a segment: a stable fingerprint (reusing the
    projection-compatibility digest so an incompatible schema can't be silently imported) plus a
    human-readable listing of the declared entity types and relationships."""
    return {
        "fingerprint": schema_fingerprint(topo),
        "entity_types": sorted(e.key for e in topo.entities),
        "relationships": {r.key: [r.from_, r.to] for r in topo.relationships},
    }


def _export_event(ev: dict) -> dict:
    """The wire form of a log event: the re-appendable content plus origin metadata (idem_key,
    ts, event_id) for reference. payload rides AS STORED (with its _prov attribution), so a
    re-append on the importer reproduces the identical event and idempotency key."""
    return {
        "kind": ev["kind"],
        "entity_type": ev.get("entity_type"),
        "entity_key": ev.get("entity_key"),
        "payload": ev.get("payload"),
        "source": ev.get("source"),
        "confidence": ev.get("confidence"),
        "verified": bool(ev.get("verified")),
        "idem_key": ev.get("idem_key"),
        "ts": str(ev.get("ts")) if ev.get("ts") is not None else None,
        "event_id": ev.get("event_id"),
    }


def build_segment(log, topo, actor: str, key: str, since: int = 0) -> dict:
    """Build a SIGNED segment of the additive fact events with event_id > `since` (default: all).

    Read-only: reads the log, mutates nothing. Requires a team `key` (CG_SYNC_KEY) — a segment is
    only useful signed. The manifest records the exporting actor, the event count, the cursor range
    (so the importer / a later incremental export knows the slice), and the topology fingerprint."""
    if not key:
        raise SyncError(
            "no team sync key: set CG_SYNC_KEY (or the profile's sync_key) to sign a segment")
    events = [_export_event(e) for e in log.read_events_of(FACT_KINDS)    # cg230: by kind
              if (e.get("event_id") or 0) > since]
    manifest = {
        "format": FORMAT,
        "actor": actor,
        "event_count": len(events),
        "cursor": {
            "since": since,
            "from_event_id": events[0]["event_id"] if events else None,
            "to_event_id": events[-1]["event_id"] if events else None,
        },
        "topology": topology_manifest(topo),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    body = {"manifest": manifest, "events": events}
    return {**body, "signature": _sign(body, key)}


def verify_segment(segment: dict, key: str) -> None:
    """Verify a segment's format and HMAC signature. Raises SyncError (import nothing) on a
    missing key, a malformed segment, or a signature that doesn't match `key` — so a tampered
    segment OR one signed with a different team key is rejected fail-closed. Uses
    hmac.compare_digest (constant-time) for the comparison."""
    if not key:
        raise SyncError(
            "no team sync key: set CG_SYNC_KEY (or the profile's sync_key) to verify a segment")
    if not isinstance(segment, dict) or "manifest" not in segment or "events" not in segment:
        raise SyncError("malformed segment: expected {manifest, events, signature}")
    # Structural guards BEFORE the fields are read/iterated downstream: a validly-signed segment
    # whose manifest is not a dict, or whose events is not a list, would otherwise raise an
    # uncaught TypeError/AttributeError deeper in import (e.g. iterating events, or .get on the
    # manifest) instead of a clean fail-closed SyncError. Not attacker-reachable (forgery needs the
    # team key) — this just turns a malformed-but-signed segment into a clear error.
    if not isinstance(segment["manifest"], dict):
        raise SyncError("malformed segment: manifest must be a dict")
    if not isinstance(segment["events"], list):
        raise SyncError("malformed segment: events must be a list")
    got = segment.get("signature")
    if not isinstance(got, str):
        raise SyncError("segment is unsigned")
    fmt = (segment.get("manifest") or {}).get("format")
    if fmt != FORMAT:
        raise SyncError(f"unsupported segment format {fmt!r} (expected {FORMAT!r})")
    expected = _sign({"manifest": segment["manifest"], "events": segment["events"]}, key)
    if not hmac.compare_digest(got, expected):
        raise SyncError(
            "signature verification failed: the segment was tampered with or signed with a "
            "different team key — importing nothing")


def check_topology(segment: dict, topo) -> None:
    """Raise SyncError if the segment's topology fingerprint is incompatible with `topo`. Guards
    against importing facts shaped for a different schema (which would append events that then fail
    validation or mis-project). Verify the signature BEFORE calling this."""
    seg_fp = ((segment.get("manifest") or {}).get("topology") or {}).get("fingerprint")
    local_fp = schema_fingerprint(topo)
    if seg_fp != local_fp:
        raise SyncError(
            f"incompatible topology: segment fingerprint {seg_fp!r} != local {local_fp!r}; "
            f"refusing to import facts shaped for a different schema")


def import_segment(log, segment: dict, key: str, topo) -> dict:
    """Verify + idempotently import a segment into the local LOG (no projection here — the caller
    rebuilds under the write lock). Steps, fail-closed in order:

      1. verify_segment  — reject a tampered / wrong-key segment (append nothing);
      2. check_topology  — reject an incompatible topology fingerprint (append nothing);
      3. dedup by idempotency key — append ONLY events whose content hash is not already present
         locally AND not locally RETRACTED (the tombstone) AND not duplicated within the batch,
         through the normal validated append_events;

    Idempotent: importing the same segment twice appends 0 the second time. A segment that verifies
    but whose events are MALFORMED (e.g. an undeclared entity type -> ValueError, or a missing
    `kind` -> KeyError) is re-raised as SyncError with a clear message and imports NOTHING (append
    is atomic validate-first, so the log is untouched). Returns {"appended", "skipped", "actor"}.
    Callers hold write_lock() and rebuild the projection after.

    RETRACTION IS DURABLE ACROSS RE-SYNC (Fable #17). Step 3 also skips any incoming event whose
    idem_key is in the local retraction TOMBSTONE (log.retracted_idem_keys()), so a fact a teammate
    locally retracted is NOT resurrected by re-importing the sender's original segment.

    VERIFICATION STATUS IS NOT UPGRADED THROUGH RE-SYNC (intended v1). event_idem_key content-
    addresses the fact and does NOT include `verified`, so a re-sent copy that differs ONLY in its
    verified flag collides with the local copy and is skipped — idempotency is by fact CONTENT, and
    dedup of identical facts is deliberately preferred over a verification upgrade."""
    verify_segment(segment, key)      # 1 — raises before any write
    check_topology(segment, topo)     # 2 — raises before any write

    # 3 — dedup by the content-hash idempotency key computed the SAME way append_events will store
    # it, so the check matches what lands. Filter against the local log, the local retraction
    # tombstone, AND this batch. A malformed event surfaces here (event_idem_key/append validation)
    # as ValueError/KeyError — re-raise as SyncError so the CLI reports it cleanly (no traceback);
    # append_events is atomic (validate-first), so nothing is imported on failure.
    incoming = segment["events"]
    try:
        keyed = []
        for e in incoming:
            idem = log.event_idem_key(
                e["kind"], e.get("entity_type"), e.get("entity_key"), e.get("payload"),
                e.get("source"), e.get("confidence"))
            keyed.append((idem, e))
        present = log.existing_idem_keys([k for k, _ in keyed])
        tombstoned = log.retracted_idem_keys()
        to_append = []
        staged = set()
        for idem, e in keyed:
            if idem in present or idem in tombstoned or idem in staged:
                continue
            staged.add(idem)
            to_append.append({
                "kind": e["kind"], "entity_type": e.get("entity_type"),
                "entity_key": e.get("entity_key"), "payload": e.get("payload"),
                "source": e.get("source"), "confidence": e.get("confidence"),
                "verified": bool(e.get("verified"))})
        if to_append:
            # canonicalize=False (Task 3a): an imported event is a REPLICATED, content-addressed
            # fact — the idem_key computed above (and checked against the local log) is over the
            # WIRE payload, and append must store exactly those bytes or the stored idem_key
            # diverges from the wire key and every re-sync re-appends the same facts forever.
            # The sender already canonicalized under its own topology at original append time.
            log.append_events(to_append, canonicalize=False)
    except (ValueError, KeyError) as exc:
        raise SyncError(f"segment failed validation: {exc}; nothing imported") from exc
    return {"appended": len(to_append), "skipped": len(incoming) - len(to_append),
            "actor": (segment.get("manifest") or {}).get("actor")}
