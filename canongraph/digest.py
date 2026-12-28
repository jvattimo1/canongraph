"""The DIFF-FIRST session digest — "since you last visited" (W1-3).

`canongraph digest` is what the SessionStart hook injects into every new session. It used to be a
STATIC summary (profile, counts, pending inbox) — and a static summary is noise you learn to
ignore. The moment that actually earns a slot in the context window is *"since you last worked
here, X changed"*. This module is that delta.

**The event log IS the diff.** The log is append-only and `event_id`-ordered (load-bearing
everywhere in this engine — see `AGENTS.md`), so a single integer watermark is a complete,
exact record of "what you had already seen". No snapshot, no comparison, no second source of
truth: everything past the watermark is, by construction, new to you.

Design rules this module exists to hold:

* **LOG-STORE-ONLY.** Everything here is a pure function over an already-read event list (plus
  two tiny filesystem helpers). Nothing opens the Kùzu graph, so the digest is always safe to
  run alongside a live `canongraph serve` holding the single-writer lock.
* **Silence is the product.** No material delta -> render() returns "" (or one collapsed line
  for a non-empty memory). A hook that speaks every session is a hook you stop reading.
* **Never surface a demoted or low-confidence fact.** The demote loop exists to suppress exactly
  those guesses; re-surfacing them in the digest would undo it.
* **Hard-capped.** This text is injected into a context window, so both the item count and the
  total character count are bounded, preferring recency and higher confidence.
* **Never raise.** A digest failure must not wedge a session, so every helper degrades to a safe
  value rather than propagating.
"""
import json
import os
from typing import Optional

# ── Caps (this text is injected into a context window) ───────────────────────────────────────
MAX_ITEMS = 12          # hard cap on NAMED facts across the whole digest
PER_SECTION = 5         # hard cap on named facts within one section
MAX_NAME_CHARS = 60     # a single fact label can't hog the budget
MAX_CHARS = 1200        # absolute ceiling on the rendered digest

# ── Watermark ────────────────────────────────────────────────────────────────────────────────
# A private, per-profile state file in the profile dir — deliberately NOT a `profile.json` key.
# profile.json is user-facing CONFIG (capture/pruning/embedder/sync key) written read-modify-write;
# the digest watermark is high-frequency session state written on every SessionStart, and a race
# between the two could drop a real config write. Same spirit as the Stop hook's per-session
# debounce watermark (hooks/capture-stop.sh): a small, disposable, self-healing state file.
WATERMARK_FILE = ".digest-state.json"


def watermark_path(root: str) -> str:
    return os.path.join(root, WATERMARK_FILE)


def read_watermark(root: str) -> Optional[int]:
    """The event_id this profile's digest last reported through, or None for "never visited".

    Returns None for a missing OR corrupt/unreadable file: an unparseable watermark degrades to a
    first run (a concise summary + a clean rewrite), which is self-healing and strictly better
    than either raising or trusting garbage."""
    if not root:
        return None
    try:
        with open(watermark_path(root), encoding="utf-8") as f:
            v = (json.load(f) or {}).get("event_id")
        return int(v) if v is not None else None
    except Exception:
        return None


def read_pending_mark(root: str) -> int:
    """The pending-inbox count recorded alongside the watermark (0 when unknown). Lets the digest
    report a GROWING capture inbox as a change without re-announcing a steady one every session."""
    if not root:
        return 0
    try:
        with open(watermark_path(root), encoding="utf-8") as f:
            return int((json.load(f) or {}).get("pending") or 0)
    except Exception:
        return 0


def write_watermark(root: str, event_id: int, pending: int = 0) -> bool:
    """Record the watermark ATOMICALLY (tmp file + os.replace, like profile.py's writers), so a
    crash mid-write can never leave a half-written file — and a torn write would only ever read
    back as "no watermark" (a first run) anyway.

    Returns False instead of raising on ANY failure (no profile root, read-only filesystem, a
    full disk): a digest that can't remember where it got to must still print, and must still
    exit 0. The caller only ever calls this AFTER the digest was computed successfully, so a
    failure path can never advance it past an unreported delta."""
    if not root:
        return False
    path = watermark_path(root)
    from .private_fs import unique_tmp as _utmp
    tmp = _utmp(path)
    try:
        os.makedirs(root, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"event_id": int(event_id), "pending": int(pending)}, f)
        os.replace(tmp, path)
        if os.name == "posix":
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        return True
    except Exception:
        try:
            os.remove(tmp)
        except Exception:
            pass
        return False


# ── Identity helpers (shared with the demote side, so targets can actually match) ────────────

def _entity_identity(store, entity_type, payload, entity_key):
    """The (entity_type, natural_key) identity of ONE entity event — via the SAME shared primitive
    the prune/demote/promote path uses (`prune.entity_ident`), so a demotion marker's target can
    actually match the event it demoted. Best-effort: falls back to the raw event columns."""
    try:
        from .prune import entity_ident
        return entity_ident(store, getattr(store, "resolution", None) or {},
                            entity_type, payload, entity_key)
    except Exception:
        return (entity_type, entity_key)


def _key_str(store, entity_type, key) -> str:
    """A stable string for a relationship endpoint key (which may be a dict for a composite-key
    type), normalized through the store's resolution policy when possible."""
    try:
        return store._natural_key(entity_type, key)
    except Exception:
        if isinstance(key, dict):
            return json.dumps(key, sort_keys=True)
        return str(key)


def _fold_confidence(current, c):
    """BEST (max) confidence per identity — mirroring `prune.select_candidates`'s `_fold_conf`, so
    one later low-confidence touch of a fact that was ONCE asserted confidently does not hide it.
    None means "no confidence recorded" and never lowers an existing maximum."""
    if c is None:
        return current
    return c if current is None else max(current, c)


def _pretty(key) -> str:
    """A HUMAN rendering of a stored/derived natural key — the ONE shared display policy
    (`canongraph.display.prettify_natural_key`), so the digest never leaks a raw derive_key string
    like "name=sarah chen" into the context window."""
    try:
        from .display import prettify_natural_key
        return prettify_natural_key(key) or str(key)
    except Exception:
        return str(key)


def _label(entity_type, name) -> str:
    text = f"{entity_type}: {name}" if entity_type else str(name)
    text = " ".join(str(text).split())
    if len(text) > MAX_NAME_CHARS:
        text = text[:MAX_NAME_CHARS - 1] + "…"
    return text


# ── The delta ────────────────────────────────────────────────────────────────────────────────

def compute_delta(events, since_event_id, *, store=None, min_confidence=0.0):
    """Classify the event window PAST `since_event_id` into a reportable delta.

    Everything before the watermark is used only to answer "did I already know this identity?" —
    which is what separates a NEW fact from an UPDATED one. Everything past it is the delta.

    Excluded from the named facts (never "here's what you know"):
      * targets that are CURRENTLY demoted (the latest marker for them is a `demotion`), and
      * facts whose BEST recorded confidence is below `min_confidence` (the same demote floor the
        prune loop uses) — they are demote candidates that simply haven't been swept yet.
    Both exclusions are counted, never silently dropped, so `--json` consumers can still see them.

    Pure: takes an already-read event list, returns a plain JSON-safe dict.
    """
    since = -1 if since_event_id is None else int(since_event_id)
    head = events[-1]["event_id"] if events else 0

    # Currently-demoted targets, folded from the WHOLE log (a demotion may predate the window).
    try:
        from .prune import demoted_target_keys
        demoted_now = demoted_target_keys(events)
    except Exception:
        demoted_now = set()

    known_entities, known_rels, known_docs = set(), set(), set()
    facts, rels, docs = {}, {}, {}
    demoted_n = promoted_n = removed_n = merged_n = 0

    for ev in events:
        try:
            kind = ev.get("kind")
            payload = ev.get("payload") or {}
            fresh = ev.get("event_id", 0) > since
            if kind == "entity":
                ident = _entity_identity(store, ev.get("entity_type"), payload,
                                         ev.get("entity_key"))
                if not fresh:
                    known_entities.add(ident)
                    continue
                rec = facts.setdefault(ident, {"kind": "entity", "type": ident[0],
                                               "key": ident[1], "name": None,
                                               "confidence": None, "event_id": 0})
                rec["name"] = (payload.get("properties") or {}).get("name") or ident[1]
                rec["confidence"] = _fold_confidence(rec["confidence"], ev.get("confidence"))
                rec["event_id"] = max(rec["event_id"], ev.get("event_id", 0))
            elif kind == "relationship":
                frm = _key_str(store, payload.get("from_type"), payload.get("from_key"))
                to = _key_str(store, payload.get("to_type"), payload.get("to_key"))
                ident = (payload.get("rel_key"), frm, to)
                if not fresh:
                    known_rels.add(ident)
                    continue
                rec = rels.setdefault(ident, {"kind": "relationship", "rel_key": ident[0],
                                              "from": frm, "to": to, "confidence": None,
                                              "event_id": 0})
                rec["confidence"] = _fold_confidence(rec["confidence"], ev.get("confidence"))
                rec["event_id"] = max(rec["event_id"], ev.get("event_id", 0))
            elif kind == "document":
                doc_id = payload.get("doc_id")
                if not fresh:
                    known_docs.add(doc_id)
                    continue
                rec = docs.setdefault(doc_id, {"kind": "document", "doc_id": doc_id,
                                               "name": None, "confidence": None, "event_id": 0})
                rec["name"] = payload.get("source") or doc_id
                rec["confidence"] = _fold_confidence(rec["confidence"], ev.get("confidence"))
                rec["event_id"] = max(rec["event_id"], ev.get("event_id", 0))
            elif fresh and kind == "demotion":
                demoted_n += 1
            elif fresh and kind == "promotion":
                promoted_n += 1
            elif fresh and kind in ("retraction", "redaction"):
                removed_n += 1
            elif fresh and kind in ("merge", "alias"):
                merged_n += 1
        except Exception:
            continue      # one odd event never costs us the whole digest

    def _target_key(rec):
        if rec["kind"] == "entity":
            return ("entity", rec["type"], rec["key"])
        if rec["kind"] == "document":
            return ("document", rec["doc_id"])
        return ("relationship", rec["rel_key"], rec["from"], rec["to"])

    def _partition(recs, known):
        new, updated, hidden = [], [], 0
        for ident, rec in recs.items():
            if _target_key(rec) in demoted_now:
                hidden += 1
                continue
            conf = rec.get("confidence")
            if conf is not None and conf < min_confidence:
                hidden += 1
                continue
            (updated if ident in known else new).append(rec)
        return new, updated, hidden

    new_facts, updated_facts, hidden_e = _partition(facts, known_entities)
    new_rels, updated_rels, hidden_r = _partition(rels, known_rels)
    new_docs, updated_docs, hidden_d = _partition(docs, known_docs)

    # Recency first (this IS a "since you last visited" window), higher confidence as the
    # tie-break — the two signals the cap is told to prefer.
    def _rank(rows):
        return sorted(rows, key=lambda r: (r["event_id"],
                                           r["confidence"] if r["confidence"] is not None else 0),
                      reverse=True)

    for rows in (new_facts, updated_facts, new_rels, updated_rels, new_docs, updated_docs):
        rows[:] = _rank(rows)

    for rec in new_facts + updated_facts:
        rec["label"] = _label(rec["type"], rec["name"] or _pretty(rec["key"]))
    for rec in new_rels + updated_rels:
        rec["label"] = _label(rec["rel_key"],
                              f"{_pretty(rec['from'])} -> {_pretty(rec['to'])}")
    for rec in new_docs + updated_docs:
        rec["label"] = _label(None, rec["name"])

    named = (len(new_facts) + len(updated_facts) + len(new_rels) + len(updated_rels)
             + len(new_docs) + len(updated_docs))
    return {
        "since_event_id": None if since_event_id is None else since,
        "head_event_id": head,
        "new_facts": new_facts, "updated_facts": updated_facts,
        "new_relationships": new_rels, "updated_relationships": updated_rels,
        "new_documents": new_docs, "updated_documents": updated_docs,
        "demoted": demoted_n, "promoted": promoted_n,
        "removed": removed_n, "merged": merged_n,
        "hidden": hidden_e + hidden_r + hidden_d,
        "named_total": named,
        "changes": named + demoted_n + promoted_n + removed_n + merged_n,
    }


def has_changes(delta, pending=0, pending_before=0) -> bool:
    """Is there anything MATERIAL to say? A growing capture inbox counts (it's actionable and new);
    a steady one does not (re-announcing it every session is exactly the noise we're removing).
    Facts hidden as demoted/low-confidence deliberately do NOT count — a window of nothing but
    suppressed guesses stays silent."""
    return bool(delta["changes"]) or pending > pending_before


# ── Rendering ────────────────────────────────────────────────────────────────────────────────

def _section(prefix, rows, budget):
    """One rendered line for up to `budget` (and PER_SECTION) rows, with a "(+N more)" elision.
    Returns (line, rows_consumed).

    When the cross-section budget is already spent, the section still gets a COUNT-ONLY line
    rather than vanishing: "3 documents you can't see" is worse than "documents: 3 (not shown)",
    and it costs one short line."""
    if not rows:
        return None, 0
    if budget <= 0:
        return f"  {prefix}: {len(rows)} (not shown)", 0
    show = rows[:min(PER_SECTION, budget)]
    line = f"  {prefix}: " + "; ".join(r["label"] for r in show)
    rest = len(rows) - len(show)
    if rest > 0:
        line += f" (+{rest} more)"
    return line, len(show)


def render(delta, profile_name, *, pending=0, pending_before=0, max_chars=MAX_CHARS) -> str:
    """The human digest — "" when there is nothing material to report, so the SessionStart hook
    emits NOTHING at all (its `[ -z "$DIGEST" ] && exit 0` guard). Hard-capped at MAX_ITEMS named
    facts and `max_chars` characters."""
    if not has_changes(delta, pending, pending_before):
        return ""

    lines = [f"CanonGraph memory '{profile_name}' — since you last visited:"]
    budget = MAX_ITEMS
    for prefix, rows in (("new", delta["new_facts"]),
                         ("updated", delta["updated_facts"]),
                         ("new links", delta["new_relationships"]),
                         ("updated links", delta["updated_relationships"]),
                         ("documents", delta["new_documents"] + delta["updated_documents"])):
        line, used = _section(prefix, rows, budget)
        if line:
            lines.append(line)
            budget -= used

    tail = []
    if delta["demoted"]:
        tail.append(f"{delta['demoted']} demoted (low confidence)")
    if delta["promoted"]:
        tail.append(f"{delta['promoted']} promoted")
    if delta["merged"]:
        tail.append(f"{delta['merged']} merged/aliased")
    if delta["removed"]:
        tail.append(f"{delta['removed']} retracted/redacted")
    if tail:
        lines.append("  also: " + ", ".join(tail))
    if pending > pending_before:
        lines.append(f"  pending capture inbox: {pending}")

    out = "\n".join(lines)
    if len(out) > max_chars:                       # belt-and-suspenders absolute ceiling
        out = out[:max_chars - 1].rstrip() + "…"
    return out


def _plural(n, one, many=None) -> str:
    return f"{n} {one}" if n == 1 else f"{n} {many or one + 's'}"


def render_unchanged(profile_name, n_entities, n_relationships, max_chars=MAX_CHARS) -> str:
    """The ONE collapsed line for "nothing changed, but you do have a memory here".

    Why not total silence? Because the SessionStart hook carries the standing "capture as you
    work" instruction in the SAME `additionalContext` as the digest, and emits NOTHING when the
    digest is empty. Going fully silent on a quiet session would therefore also drop the capture
    nudge — and a session that captures nothing produces no delta next time either, so the memory
    would latch permanently silent. One short line keeps the loop alive without the static wall of
    text this change exists to remove. Returns "" for an EMPTY memory: then there really is
    nothing to say, and a fresh install stays completely quiet."""
    if not n_entities and not n_relationships:
        return ""
    out = (f"CanonGraph memory '{profile_name}': nothing new since your last visit "
           f"({_plural(n_entities, 'entity', 'entities')} / "
           f"{_plural(n_relationships, 'relationship')} already remembered).")
    return out[:max_chars]
