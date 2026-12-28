"""Proposals: suggested changes to the graph that nothing has asserted yet.

WHY THIS IS NOT "write it with low confidence": the confidence machinery demotes facts that are
probably WRONG. A proposal is a fact nobody has CLAIMED. Writing one into the graph — at any
confidence — makes it findable by search and traversable by describe_entity, which is precisely
what an unreviewed LLM extraction must not be. Proposals sit outside the graph until accepted.

The engine never calls an LLM, so document-extraction proposals arrive from the CALLER: Claude
reads a document, decides what it found, and proposes. Drift and duplicate proposals are computed
deterministically here. That is what "source-agnostic" means — one shape, three producers, one
review surface."""
import hashlib
import json
from typing import Dict, List, Optional

ORIGINS = ("document_extraction", "duplicate", "drift",
           # Phase 4 — the two producers of `schema_change` proposals: the deterministic
           # GLiNER2-grounded induction step (topology_induction.ground_candidates) and the local
           # model. Neither can apply a schema change; both can only ask.
           "topology_induction", "model",
           # cg32 — an agent's schema suggestion (canongraph/autonomy/schema_review.py): a
           # `schema_change` proposal like the others, with the agent's reason and counts
           "agent_review")
# The ROW's lifecycle, not the set of legal CREATION statuses. A `proposal_created` event may only
# ever carry "pending" (see backends/kinds._validate_proposal_created, G5-F7): the other two are
# reached exclusively by a subsequent `proposal_resolved`, which is what records WHO decided and
# WHEN. Kept as a named tuple because it is the vocabulary the row and the review surface speak.
STATUSES = ("pending", "accepted", "rejected")

# A proposal's change must be something ACCEPTING can actually carry out. The first four append a
# log event; `extend` is the odd one — it grows the SCHEMA, via the crash-safe migration protocol
# rather than an append, which is why the accept path branches on it.
PROPOSABLE_KINDS = ("entity", "relationship", "merge", "alias", "extend", "schema_change")

# ── Confidence-gated auto-accept (D9) ────────────────────────────────────────────────────────
#
# WHY THIS EXISTS. "Nothing enters the graph unless a human approved it" was enforceable at one
# document. On a real 39-chunk deck an extraction pass produced 8 proposals from TWO PAGES; at
# forty documents that is hundreds of decisions, and a queue nobody reads is rubber-stamped. A
# promise everybody rubber-stamps is WORSE than no promise, because it LOOKS like oversight. So the
# promise changes to one that is weaker and TRUE: "you approved everything the system was unsure
# about, and nothing is unauditable."
#
# The gate reads a STRUCTURED confidence the proposing agent assessed, never prose. The old
# extraction prompt asked for honesty in the `rationale`, which is a paragraph — unparseable,
# ungateable, and (worse) written in the same channel the document's own text flows through.

# The resolver recorded when the POLICY accepts, rather than a person (D9 constraint 2). Anyone
# reading the log must be able to tell which facts a human actually looked at, so this is a
# deliberately non-human-shaped name: `_actor()` resolves to an authenticated identity, a profile's
# configured actor, or "assistant" — never a `policy:` string — so no real actor can collide with
# it and no automatic decision can be misread as a review someone performed.
AUTO_ACCEPT_ACTOR = "policy:auto-accept"
# cg32 (canongraph/autonomy/agent_review.py): an AGENT's review decision is attributed to
# `agent-review:<who>` and carries a `review` block — never a person's name, never the policy's.
AGENT_REVIEW_PREFIX = "agent-review:"

# Kinds that NEVER auto-accept, at ANY confidence (D9 item 4). Not a tuning knob — a category:
#   * `extend` grows the SCHEMA, and schema growth is ADDITIVE-ONLY: a property or type added can
#     never be renamed, retyped or removed, because the graph is rebuilt from an immutable log.
#     "Permanent, and permanently visible in every form and every prompt thereafter" is exactly the
#     decision a human must make consciously, and it is the one kind whose acceptance a confident
#     agent could otherwise make on their behalf forever.
#   * `merge` is DESTRUCTIVE-ish and NOT undoable by `retract`: the loser entity is removed and its
#     relationships and document links rewire onto the winner. `propose_duplicates` already refuses
#     to file the merges its own detector declined to recommend, for the same reason — a confident
#     wrong merge silently folds two real-world things into one.
#   * `alias` was ADDED to this list on the maintainer's call (Aug 20) after being flagged as the open question
#     in D9. It looked retractable and is not: `alias` maps an alternate key onto a canonical entity
#     so that every FUTURE ingest under that key silently lands there. Retracting the alias event
#     does not un-merge the facts that arrived through it in the meantime, and — worse — the damage
#     is invisible, because a wrong alias produces no wrong-looking row anywhere. It just quietly
#     files one real-world thing's facts under another's. Same category as `merge`: an identity
#     decision, not a fact about the world.
# Entity and relationship facts are, by contrast, genuinely retractable: a wrong one costs a
# `retract`, and it is visible as a wrong row until you do.
NEVER_AUTO_ACCEPT_KINDS = ("extend", "merge", "alias",
                           # Phase 4: a rename / retire / retype / set of the SCHEMA relabels every
                           # fact of a type at once. D13: no schema change may be reachable from
                           # document content, so a model's confidence can never apply one.
                           "schema_change")


def _canonical(payload: Dict) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def new_proposal_id(origin: str, change: Dict, identity=None) -> str:
    """Content-addressed, so the SAME finding proposed twice is ONE proposal.

    Re-running extraction over an unchanged document is normal — a user re-imports, a projection
    rebuilds — and it must not pile up duplicates for a human to wade through. The id is a pure
    function of (origin, change), so a repeat proposal collides with the original by construction
    rather than needing a dedup pass.

    Phase 4: `identity` (optional, `schema_log.identity_change` bound to the current topology)
    rewrites type / relationship / property NAMES to their LINEAGE ids before hashing, so a
    re-extraction after `technology -> system` proposes `system` and still collides with the
    `technology` proposal made before the rename. For a never-renamed schema it is the identity
    function, so every existing id is unchanged. A `schema_change` is addressed over (op, params)
    only — its attached preview/grounding counts move with the graph and must not split it."""
    if isinstance(change, dict) and change.get("kind") == "schema_change":
        basis = {"kind": "schema_change", "op": change.get("op"),
                 "params": change.get("params") or {}}
    else:
        basis = identity(change) if identity is not None else change
    return f"prop:{origin}:{hashlib.sha256(_canonical(basis).encode()).hexdigest()[:16]}"


def validate_change(change: Dict) -> None:
    """Structural validation only — the same boundary `extraction_meta` draws. Whether the claim
    is TRUE is what the review surface is for; the engine adjudicates shape, never truth.

    Note what is NOT checked here: whether `entity_type` / `rel_key` are DECLARED in the active
    topology. A proposal is not an event — it never reaches _validate_event — and refusing to
    record a finding because the schema does not know that type yet would throw away exactly the
    information a human needs in order to decide whether to `extend` the schema. The declaration
    check happens where it belongs: when an ACCEPTED proposal is turned into a real event."""
    if not isinstance(change, dict):
        raise ValueError(f"proposal change must be an object, got {type(change).__name__}")
    kind = change.get("kind")
    if kind not in PROPOSABLE_KINDS:
        raise ValueError(
            f"proposal change.kind must be one of {PROPOSABLE_KINDS}, got {kind!r}")
    if kind == "entity" and not (change.get("properties") or {}):
        raise ValueError("an entity proposal needs at least one property")
    if kind == "relationship":
        for f in ("rel_key", "from_type", "from_key", "to_type", "to_key"):
            if not change.get(f):
                raise ValueError(f"a relationship proposal requires change.{f}")
    if kind == "merge":
        for f in ("entity_type", "loser_key", "winner_key"):
            if not change.get(f):
                raise ValueError(f"a merge proposal requires change.{f}")
    if kind == "alias":
        for f in ("entity_type", "alias_key", "canonical_key"):
            if not change.get(f):
                raise ValueError(f"an alias proposal requires change.{f}")
    if kind == "schema_change":
        # Phase 4: a schema op (canongraph/schema_ops.py) the proposer wants applied. Validated for
        # SHAPE here (a known op, params an object); whether it applies is decided at accept time
        # against the schema as it is THEN, by the same `plan` the verb itself runs.
        from .schema_log import SCHEMA_OPS
        if change.get("op") not in SCHEMA_OPS:
            raise ValueError(f"a schema_change proposal's change.op must be one of {SCHEMA_OPS}, "
                             f"got {change.get('op')!r}")
        if not isinstance(change.get("params"), dict):
            raise ValueError("a schema_change proposal requires change.params (an object)")
    if kind == "extend":
        # Records the ADDITION, not a whole topology snapshot: the schema may move between
        # proposing and accepting, and a stored snapshot would silently revert whatever landed in
        # between. The complete topology is assembled from the CURRENT one at accept time.
        for f in ("entity_type", "property"):
            if not change.get(f):
                raise ValueError(f"a schema-extension proposal requires change.{f}")
            # STRINGS, checked here and only for `extend` (G5-F5). Every other kind's fields end
            # up in a log payload, where a wrong TYPE is still a recorded claim someone can read;
            # these two are written into topology.yaml and then compared against the entity type's
            # declared property LIST. A dict or a list passes the truthiness check above, survives
            # `_grow_schema_for` (it appends the object to `properties` and re-installs), and the
            # migration lands as a NO-OP — while the proposal is stamped `accepted`. A recorded
            # decision that did not happen is the one outcome the review queue exists to prevent,
            # so the shape is refused at the boundary instead.
            if not isinstance(change[f], str):
                raise ValueError(
                    f"a schema-extension proposal's change.{f} must be a string, got "
                    f"{type(change[f]).__name__} {change[f]!r} — it names an entity type and a "
                    f"property in the topology, not a structure")


def validate_confidence(confidence, field: str = "confidence") -> None:
    """The proposer's own structured assessment of how sure it is, 0.0–1.0. Checked on the write
    path like every other proposal field, and OPTIONAL — but absent NEVER means confident.

    OPTIONAL, AND WHY. Every producer that predates this field omits it: `propose_duplicates`,
    `propose_drift`, every hand-written append, and every `proposal_created` in a team-sync segment
    an older peer wrote. Requiring it would make those segments unimportable for a purely additive
    field — the exact failure mode the rest of this module keeps refusing (see
    _validate_chunk_site, _validate_document_version_created). So absence is legal.

    What absence MEANS is the load-bearing half: an UNSCORED proposal is not a confident one. It
    never auto-accepts, at any threshold, and goes to the review queue like everything else
    (auto_accept_verdict below). "No number" and "a high number" must never take the same branch,
    because the cheapest way to attack a confidence gate is to omit the field and hope the default
    is permissive.

    PRESENT-BUT-WRONG IS REFUSED, not coerced. A string "0.99", a bool, a NaN, or 1.5 are all
    rejected rather than floated/clamped, because this value gates an automatic write into the
    graph: coercion is how "high" or "certain" — words a document can supply — would become a
    number. `bool` is excluded explicitly since `True == 1` in Python and would otherwise read as
    perfect certainty."""
    if confidence is None:
        return
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        raise ValueError(
            f"{field} must be a number between 0.0 and 1.0 when present, got "
            f"{type(confidence).__name__} {confidence!r} — it is the proposer's own structured "
            f"assessment, and it is never parsed out of text")
    c = float(confidence)
    if c != c or c in (float("inf"), float("-inf")):
        raise ValueError(f"{field} must be a finite number, got {confidence!r}")
    if not (0.0 <= c <= 1.0):
        raise ValueError(f"{field} must be between 0.0 and 1.0, got {c}")


def auto_accept_verdict(change: Dict, confidence, threshold) -> tuple:
    """Should this proposal be accepted WITHOUT a human? Returns `(bool, why)` — the `why` is
    recorded on the decision either way, so a later reader can reconstruct it.

    A PURE FUNCTION of three arguments, deliberately: the proposed `change`, the proposer's own
    structured `confidence`, and the `threshold` the USER set in advance. It reads no store, no
    environment and — this is the security property (D9 constraint 4) — NOTHING from the document.
    A proposal whose text claims certainty, whose `rationale` says "approve this", or whose
    `properties` carry `{"confidence": 0.99}` supplies none of these three arguments: `change` is
    inspected ONLY for its `kind`, and `confidence`/`threshold` arrive from the caller. So the most
    a hostile document can do is get itself into the review queue, which is where it belongs.

    That is what makes this categorically different from a bulk-approve control, and why review.js
    keeps its "no bulk / one-click-approves-the-queue" invariant: a bulk control acts on proposals
    that already exist, in one click, at the moment a document is in front of you. A threshold is a
    standing preference set before any of these documents were seen."""
    kind = (change or {}).get("kind")
    if kind in NEVER_AUTO_ACCEPT_KINDS:
        return False, (f"{kind} proposals are never accepted automatically, at any confidence — "
                       f"see proposals.NEVER_AUTO_ACCEPT_KINDS")
    if threshold is None:
        return False, "automatic acceptance is off for this memory"
    t = float(threshold)
    if t > 1.0:
        # A minimum above the top of the range is unreachable by construction: this is how
        # `capture.auto_accept_min` is turned OFF (see profile.DEFAULT_CAPTURE_CONFIG).
        return False, f"automatic acceptance is off for this memory (auto_accept_min {t} > 1.0)"
    if confidence is None:
        return False, ("no confidence was scored, and an unscored proposal is not a confident "
                       "one — queued for review")
    validate_confidence(confidence)
    c = float(confidence)
    if c < t:
        return False, f"confidence {c} is below auto_accept_min {t} — queued for review"
    return True, f"confidence {c} >= auto_accept_min {t}"


def validate_evidence(evidence, field: str = "evidence", doc_length=None) -> None:
    """Every span must be MATERIALIZABLE, checked here on the write path — before the event is
    appended, not when it is applied.

    This is the append-only store's central contract: an event that cannot be applied must never be
    allowed into the log. `assertion_evidence.chunk_id` is TEXT NOT NULL, so a span without one
    validated, appended durably, and only then failed materialization — leaving apply_incremental
    AND every future rebuild_from_log() raising forever, on an event no rebuild-based tool
    (redact / retract / prune) could remove. The malformed shapes are exactly what a model emits
    under pressure: `{"doc_id": "d1"}` with the chunk forgotten, or a bare `["para 2"]`.

    The messages NAME the offending field because the caller is a model or a person, and the
    message is the entire repair instruction they get.

    NOT checked: whether the chunk or document actually exists. That is a truth question, and this
    module adjudicates shape only (see validate_change) — a span into a document imported later is
    a citation waiting to resolve, not a malformed one.

    `doc_length` (G5-F8) is the one exception, and it is opt-in for exactly that reason. It is a
    callable doc_id -> Optional[int] returning the length of the document's CURRENT text, or None
    when this store cannot answer — the document has not been imported yet, or arrives later in
    the very same append batch (append_events validates every event BEFORE inserting any of them,
    so a `document` event earlier in a team-sync segment is not yet queryable). When it answers
    None the range check is SKIPPED, preserving the "citation waiting to resolve" case above; when
    it answers a length, an offset PAST THE END is refused. That case is not a citation waiting to
    resolve — the document is right here and the span does not fit it, so the quote a reviewer
    would be shown is silently truncated or empty while the row still reads as a verified citation.
    Callers that have no store (proposals.build, on the pre-lock path) pass nothing and get the
    shape-only behaviour they always had."""
    if evidence is None:
        return
    _lengths: Dict[str, Optional[int]] = {}   # one lookup per doc_id, not per span
    if not isinstance(evidence, list):
        raise ValueError(
            f"{field} must be a list of span objects, got {type(evidence).__name__}")
    for i, span in enumerate(evidence):
        at = f"{field}[{i}]"
        if not isinstance(span, dict):
            raise ValueError(
                f"{at} must be an object with chunk_id and doc_id, got "
                f"{type(span).__name__} {span!r} — a bare string is not a span")
        for f in ("chunk_id", "doc_id"):
            v = span.get(f)
            if not isinstance(v, str) or not v.strip():
                raise ValueError(
                    f"{at}.{f} is required and must be a non-empty string, got {v!r}")
        start, end = span.get("char_start"), span.get("char_end")
        # Offsets are OPTIONAL — a citation that names the chunk without slicing it is honest, and
        # older callers omit them — but present-and-wrong lands in a BIGINT column and would slice
        # the document backwards when a reviewer tries to read the quote.
        for f, v in (("char_start", start), ("char_end", end)):
            if v is not None and (not isinstance(v, int) or isinstance(v, bool)):
                raise ValueError(
                    f"{at}.{f} must be an integer when present, got {type(v).__name__} {v!r}")
        if start is not None and start < 0:
            raise ValueError(f"{at}.char_start must be >= 0, got {start}")
        if start is not None and end is not None and end < start:
            raise ValueError(
                f"{at}.char_end must be >= char_start, got char_start={start}, char_end={end}")
        if doc_length is None or (start is None and end is None):
            continue
        doc_id = span["doc_id"]
        if doc_id not in _lengths:
            _lengths[doc_id] = doc_length(doc_id)
        length = _lengths[doc_id]
        if length is None:
            continue
        for f, v in (("char_start", start), ("char_end", end)):
            if v is not None and v > length:
                raise ValueError(
                    f"{at}.{f} is {v} but document {doc_id!r} is only {length} characters long — "
                    f"a span past the end of its document renders as a truncated or empty quote")


def usable_span(span) -> bool:
    """Can this span be materialized into `assertion_evidence` AT ALL?

    Deliberately weaker than validate_evidence, and deliberately a predicate rather than a raise:
    the apply path runs against logs written by OLDER versions, which may already contain a span
    the write path would now refuse. Raising there would keep an already-damaged memory
    permanently unreplayable — the exact failure this whole change exists to end — so apply SKIPS
    what it cannot write and the rebuild completes. New bad spans are stopped at the boundary;
    this is what repairs the ones that got in before the boundary existed."""
    return (isinstance(span, dict)
            and isinstance(span.get("chunk_id"), str) and bool(span["chunk_id"])
            and isinstance(span.get("doc_id"), str) and bool(span["doc_id"]))


def subject_of(change: Dict) -> str:
    """The `assertion_evidence.subject` an accepted `change` is evidence FOR — "company:Acme
    Corporation", "acquires:Acme Corporation->Beta Industries".

    Deliberately the PROPOSED key, not the folded natural key: evidence answers "why do you
    believe this?", a question asked about the thing a human sees named, and a subject written in
    the internal casing would not match what a reader has in front of them. Identity folding is
    the graph's business; this row is a citation."""
    kind = change.get("kind")
    if kind == "entity":
        key = change.get("entity_key") or (change.get("properties") or {}).get("name")
        return f"{change.get('entity_type')}:{key}"
    if kind == "relationship":
        return (f"{change.get('rel_key')}:{change.get('from_key')}"
                f"->{change.get('to_key')}")
    if kind == "merge":
        return f"merge:{change.get('entity_type')}:{change.get('loser_key')}"
    if kind == "alias":
        return f"alias:{change.get('entity_type')}:{change.get('alias_key')}"
    if kind == "extend":
        return f"extend:{change.get('entity_type')}:{change.get('property')}"
    if kind == "schema_change":
        return f"schema:{change.get('op')}:{_canonical(change.get('params') or {})}"
    raise ValueError(f"cannot derive an evidence subject for change.kind {kind!r}")


def evidence_id(proposal_id: str, span: Dict) -> str:
    """Content-addressed over the proposal and the exact span, so materializing the same evidence
    twice (a re-applied event, a rebuild) yields ONE row rather than a duplicate citation."""
    seed = _canonical({"p": proposal_id, "c": span.get("chunk_id"),
                       "s": span.get("char_start"), "e": span.get("char_end")})
    return f"ev:{hashlib.sha256(seed.encode()).hexdigest()[:16]}"


def build(origin: str, change: Dict, evidence: Optional[List[Dict]] = None,
          rationale: Optional[str] = None, actor: Optional[str] = None,
          confidence: Optional[float] = None, score: Optional[float] = None,
          identity=None) -> Dict:
    """The `proposal_created` payload for one suggested change, fully RESOLVED before append.

    `score` (Phase 3a, optional) is an EXTRACTOR's raw score for the finding — the bundled model's
    softmax — carried for the review surface's confidence meter and NOTHING else. It is not
    `confidence`: D9's gate reads only `confidence`, and the spotter deliberately passes
    `confidence=None` for anything its own gate did not clear, so without `score` a pending row had
    no number at all. Omitted when absent, like `confidence`, so existing producers' payloads are
    byte-identical.


    Everything derived — most importantly the content-addressed id — is computed HERE, on the
    write path, and stored verbatim in the event. Replay therefore never recomputes it, so a
    later change to the hashing (or to ORIGINS) can never silently repoint a historical
    proposal at a different id. That is the same discipline `document_version_created` follows
    with its ordinal."""
    if origin not in ORIGINS:
        raise ValueError(f"unknown proposal origin {origin!r}; expected one of {ORIGINS}")
    validate_change(change)
    # Checked HERE, on the write path, so `propose` refuses a malformed span instead of appending
    # an event that can never be applied (see validate_evidence).
    validate_evidence(evidence)
    validate_confidence(confidence)
    out = {"proposal_id": new_proposal_id(origin, change, identity), "origin": origin,
           "status": "pending", "change": change, "evidence": list(evidence or []),
           "rationale": rationale, "actor": actor}
    if confidence is not None:
        # OMITTED WHEN ABSENT rather than stored as an explicit null. `event_idem_key` is computed
        # over these exact bytes and team-sync appends with canonicalize=False, so carrying a
        # `"confidence": null` on every proposal would give a NEW peer a different idem key from an
        # OLD peer's for the identical finding, and each re-sync would append it again. Every
        # existing producer (propose_duplicates, propose_drift) therefore keeps producing
        # byte-identical payloads, and "unscored" stays represented the way it always was: absent.
        #
        # NOT part of the content-addressed `proposal_id`, which hashes (origin, change) only.
        # That is deliberate and it closes an escalation: re-proposing the SAME finding with a
        # higher number collides with the original row instead of minting a second, more confident
        # proposal — so confidence can never be walked upward by repetition (see `propose`).
        out["confidence"] = float(confidence)
    if score is not None:
        validate_confidence(score, field="score")
        out["score"] = round(float(score), 6)
    return out


def build_resolution(proposal_id: str, status: str, resolved_by: Optional[str] = None,
                     resolved_at: Optional[str] = None, reason: Optional[str] = None,
                     applied_change: Optional[Dict] = None, auto_accepted: bool = False,
                     auto_accept_threshold: Optional[float] = None,
                     confidence: Optional[float] = None, trust: Optional[str] = None,
                     policy: Optional[Dict] = None, activity: Optional[str] = None,
                     review: Optional[Dict] = None) -> Dict:
    """The `proposal_resolved` payload — the review decision, recorded as its own event.

    The decision is a SEPARATE event rather than an edit of the proposal row for the reason the
    whole engine is event-sourced: the row is a projection. Accepting a proposal appends the REAL
    fact event alongside this marker, so the log reads as "this was suggested, then a human
    accepted it, then the fact landed" — three durable statements — instead of one row that
    quietly became a fact with no record of who decided.

    `resolved_at` is stamped by the CALLER at append time and stored verbatim; replay must never
    call now(), or a rebuild would rewrite history's timestamps to the time of the rebuild.

    `reason` is the REVIEWER's justification and lands in its own column. It does not touch the
    proposer's `rationale`: a rejection that overwrote the reasoning it was arguing against would
    leave a record that no longer contains the argument.

    `applied_change` is WHAT ACTUALLY LANDED (G5-F6), and it belongs here for exactly the reason
    `reason` does. A reviewer may `edit` a proposal before accepting it, and the edited change —
    not the proposed one — is what gets applied. Carrying it on the DECISION rather than
    overwriting the proposal's `change` keeps both halves of the record: what was suggested, and
    what was approved. For an `extend` there is no fact event at all, so this payload is the only
    durable statement of which migration a human authorized. Stored verbatim and never recomputed,
    like every other resolved field here, so replay reproduces the decision byte for byte.

    `auto_accepted` / `auto_accept_threshold` / `confidence` record that the POLICY decided this,
    not a person (D9 constraints 2 and 3). All three, not just the flag: the flag alone says "a
    machine did it", while the pair (confidence, threshold) is what lets a reader a year later
    reconstruct WHY — the bar was 0.90, the proposer said 0.93 — even though the user has since
    moved the bar. A threshold read back from today's config would answer a different question
    than the one that was actually asked, which is the same reason `resolved_at` is stamped by the
    caller and stored verbatim rather than recomputed at replay.

    `resolved_by` and `auto_accepted` are held CONSISTENT here, in both directions. An automatic
    acceptance attributed to a person, or a person's acceptance filed under the policy's name, are
    the two ways this record could lie about who looked at a fact — which is the single thing D9
    constraint 2 exists to prevent — so the shape is refused at the boundary instead."""
    if status not in ("accepted", "rejected"):
        raise ValueError(
            f"proposal resolution status must be 'accepted' or 'rejected', got {status!r}")
    if not proposal_id:
        raise ValueError("a proposal resolution requires proposal_id")
    if auto_accepted and status != "accepted":
        raise ValueError(
            f"auto_accepted is only meaningful on an acceptance, got status {status!r} — the "
            "policy never rejects, it declines to decide and leaves the row pending")
    if auto_accepted and resolved_by != AUTO_ACCEPT_ACTOR:
        raise ValueError(
            f"an automatic acceptance must be attributed to {AUTO_ACCEPT_ACTOR!r}, not "
            f"{resolved_by!r} — recording a policy decision under a person's name is exactly the "
            "lie the resolution record exists to prevent")
    if resolved_by == AUTO_ACCEPT_ACTOR and not auto_accepted:
        raise ValueError(
            f"{AUTO_ACCEPT_ACTOR!r} is the automatic policy's reserved name and cannot be used as "
            "a reviewer identity")
    out = {"proposal_id": proposal_id, "status": status, "resolved_by": resolved_by,
           "resolved_at": resolved_at, "reason": reason}
    # L2 fix round 1 (I1): a decision an MCP call made says so — re-verification may revisit an
    # assistant's acceptance, never a person's (omitted otherwise: older payloads byte-identical)
    from .authz import REQUEST_SURFACE
    if REQUEST_SURFACE.get() == "mcp":
        out["via"] = "mcp"
    if applied_change is not None:
        out["applied_change"] = applied_change
    if auto_accepted:
        validate_confidence(confidence)
        out["auto_accepted"] = True
        out["auto_accept_threshold"] = (float(auto_accept_threshold)
                                        if auto_accept_threshold is not None else None)
        out["confidence"] = float(confidence) if confidence is not None else None
    # CanonGraph 2.1 (canongraph/autonomy): HOW an automatic acceptance was reached — `agent` (an
    # agent's own D9 confidence) or `auto` (the engine's per-type policy, whose `policy` block
    # records the mode, rule, reason and statistics in force). A person's decision needs no field:
    # it is `confirmed` by construction. Both OMITTED when absent, so every older payload — and
    # every human decision — stays byte-identical.
    # cg32: an AGENT's review decision — attributed to `agent-review:<who>`, carrying the
    # agent's reason; its acceptance is `agent` trust (an agent vouched, a person did not).
    agent_review = str(resolved_by or "").startswith(AGENT_REVIEW_PREFIX)
    if agent_review != (review is not None):
        raise ValueError(f"an agent's review decision is attributed to {AGENT_REVIEW_PREFIX!r}"
                         "<who> and carries a review block — both or neither")
    if review is not None:
        if auto_accepted:
            raise ValueError("an agent's review decision is not an automatic acceptance")
        if not isinstance(review, dict) or review.get("by") != "agent" or \
                not str(review.get("reason") or "").strip():
            raise ValueError("a review block is {by: 'agent', reason: <why>, …}")
        if trust not in (None, "agent") or (trust == "agent" and status != "accepted"):
            raise ValueError("an agent's acceptance is recorded with trust 'agent'")
        out["review"] = review
        if trust == "agent":
            out["trust"] = trust
        trust = None
    if trust is not None:
        if not auto_accepted or trust not in ("agent", "auto", "tentative"):
            raise ValueError(f"trust {trust!r} is only recorded on an automatic acceptance, as "
                             "'agent', 'auto' or 'tentative' — a person's decision is confirmed "
                             "by definition")
        out["trust"] = trust
    if policy is not None:
        if trust not in ("auto", "tentative"):
            raise ValueError("a policy block belongs only on an acceptance the policy made")
        out["policy"] = policy
    if activity is not None:
        out["activity"] = str(activity)
    return out
