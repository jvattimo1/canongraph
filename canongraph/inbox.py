"""Capture inbox — lock-free spool between out-of-process capture producers (hooks, the
`ingest-transcript`/`spool-transcript` CLI) and the single lock-holding writer (the running MCP
server, or the next CLI invocation that opens the backend directly).

Why this exists (F1): the embedded backend's Kùzu graph is single-writer / file-locked. A hook
that shells out to a second process and tries to open that same graph collides with a live
`canongraph serve` and fails — silently, if the hook swallows the error. The fix is architectural:
a hook (or any out-of-process producer) NEVER opens the graph. It only ever touches this inbox —
plain files on disk — and the process that already holds the lock (the running server, in a
background timer or opportunistically at the top of a write tool) or an explicit `canongraph
drain` / `ingest-transcript` direct use, drains it into the graph.

Atomicity: every write here (a spooled item, an updated attempts counter, a ledger line) uses the
tmp-file-in-the-same-directory + os.replace() pattern, so a reader (`pending()`, `drain()`) can
never observe a half-written file — os.replace is an atomic rename on POSIX, and the destination
either doesn't exist yet, holds the OLD complete content, or holds the NEW complete content.

Fail-safe: everything in this module that isn't itself the core "ingest one item" call is wrapped
so it can't raise into the caller — capture/observability plumbing must never break a live write."""
import hashlib
import json
import os
import re
import time
import uuid


def _safe_filename(doc_id: str) -> str:
    """A filesystem-safe, path-traversal-proof, DETERMINISTIC inbox filename for a doc_id.
    A crafted session id (doc_id = "session-<id>") could otherwise contain "/" or ".." and
    escape the inbox dir or collide across profiles. A readable slug keeps files greppable; a
    short hash of the FULL doc_id guarantees determinism (so a re-spool of the same doc_id
    overwrites the same file) without collisions between different doc_ids whose slugs coincide.
    The real doc_id is always stored inside the item JSON, never derived back from the name."""
    slug = re.sub(r"[^A-Za-z0-9._-]", "_", doc_id)[:64] or "item"
    h = hashlib.sha1(doc_id.encode("utf-8"), usedforsecurity=False).hexdigest()[:12]
    return f"{slug}-{h}.json"

_MAX_ATTEMPTS = 5
_MAX_LEDGER_LINES = 1000
_LEDGER_TRUNCATE_CHECK_BYTES = 200_000   # cheap os.path.getsize gate before an O(n) line count


def inbox_dir(profile_root: str) -> str:
    """The profile's capture-inbox directory, creating it on first use."""
    d = os.path.join(profile_root, "inbox")
    os.makedirs(d, exist_ok=True)
    return d


def _failed_dir(profile_root: str) -> str:
    d = os.path.join(inbox_dir(profile_root), "failed")
    os.makedirs(d, exist_ok=True)
    return d


def _atomic_write_json(path: str, obj: dict) -> None:
    """tmp-in-same-dir + os.replace: a crash mid-write leaves the tmp file (never the real path)
    incomplete; a reader of `path` only ever sees the prior complete state or the new one."""
    tmp = path + f".tmp-{uuid.uuid4().hex[:8]}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def spool_session(profile_root: str, doc_id: str, text: str, source: str,
                  session_id: str, meta: dict = None) -> str:
    """Atomically drop a capture item into the profile's inbox. Same doc_id re-spooled later
    simply OVERWRITES the pending item (last write wins — matches ingest_document's replace
    semantics for the stable session doc_id; also gives a re-spooled item a fresh attempts
    budget, undoing any prior near-quarantine).

    Never opens the graph, never loads an embedder — this is filesystem-only and near-instant,
    safe to call from a hook on the session's own time budget."""
    item = {"format": "canongraph-capture/1", "kind": "document",
            "doc_id": doc_id, "text": text, "source": source,
            "session_id": session_id, "spooled_at": time.time(),
            "attempts": 0, "meta": meta or {}}
    d = inbox_dir(profile_root)
    # Deterministic, path-traversal-proof name per doc_id -> re-spool replaces, never duplicates.
    path = os.path.join(d, _safe_filename(doc_id))
    _atomic_write_json(path, item)
    return path


def pending(profile_root: str) -> list:
    """Paths of pending inbox items, oldest-first (sorted lexically — spool filenames are stable
    per doc_id, not time-ordered by name, so this is a deterministic, not strictly chronological,
    order; drain() processes whatever's here regardless of exact order). [] if there's no inbox
    yet (nothing has ever spooled) or no profile root at all."""
    if not profile_root:
        return []
    d = os.path.join(profile_root, "inbox")
    if not os.path.isdir(d):
        return []
    return sorted(
        os.path.join(d, n) for n in os.listdir(d)
        if n.endswith(".json") and os.path.isfile(os.path.join(d, n)))


def _safe_call(fn, *args, **kwargs):
    """Call fn, swallowing any exception — used for the caller-supplied ledger_fn so a broken
    observability hook can never break the drain it's observing."""
    if fn is None:
        return
    try:
        fn(*args, **kwargs)
    except Exception:
        pass


def _rewrite_item(path: str, item: dict) -> None:
    """Best-effort: persist an updated attempts/last_error onto a still-pending item. If this
    itself fails, the item is simply retried next drain with its OLD attempts count — never
    worse than not updating it, never a reason to fail the drain."""
    try:
        _atomic_write_json(path, item)
    except Exception:
        pass


def _quarantine(profile_root: str, path: str, item: dict, reason: str) -> None:
    """Move a poison item aside to inbox/failed/ after it has exhausted its attempts budget, so
    one permanently-broken item can never wedge the queue forever. Best-effort; if the move
    itself fails, the item is left in place (still pending, will be retried — worse than
    quarantine but never a crash)."""
    try:
        item = dict(item)
        item["quarantined_at"] = time.time()
        item["quarantined_reason"] = reason
        dest = os.path.join(_failed_dir(profile_root), os.path.basename(path))
        _atomic_write_json(dest, item)
        os.remove(path)
    except Exception:
        pass


def drain(profile_root: str, ingest_document_fn, ledger_fn=None,
          max_attempts: int = _MAX_ATTEMPTS, project_fn=None) -> dict:
    """Ingest every pending item via the CALLER's ingest path (the caller holds whatever lock
    that path needs — this function itself takes no lock). A file is removed ONLY after its
    ingest_document_fn call succeeds. A poison item (one whose ingest keeps raising) survives and
    is retried on the next drain — its `attempts` counter (persisted in the item JSON) increments
    each failure — until it reaches `max_attempts`, at which point it is moved aside to
    inbox/failed/ and ledgered, so it can never wedge the queue forever.

    ``project_fn`` (Fable P5 — batched drain projection, optional, default None): when supplied,
    EVERY per-item call passes ``defer_projection=True`` to ``ingest_document_fn`` (append +
    materialize, but skip the expensive projection/reindex), and ``project_fn()`` runs exactly
    ONCE after the whole batch — converting N reindexes (the measured O(N^2) cost: the embedded
    backend's chunk/vector index rebuild is O(current corpus) per document) into one. Omitted
    (the default), behavior is UNCHANGED from before this parameter existed: ``ingest_document_fn``
    is called with its original 3-arg shape (doc_id, text, source) and does its own projection
    per item — this is what every existing caller/test (a plain ``(doc_id, text, source=None)``
    fake) still gets. ``project_fn`` is skipped entirely if nothing in the batch actually
    succeeded (nothing changed to project) and any exception it raises is ledgered, not raised —
    the documents it would have indexed are ALREADY durably appended + materialized (P1's
    remove-only-on-commit guarantee is about the log, not the derived search index), so a failed
    batch projection is a self-healing lag (the next successful projection, anywhere, catches up
    via the same incremental watermark), never a data-loss risk.

    Returns {"drained": N, "failed": N, "remaining": N}."""
    done = failed = 0
    batched = project_fn is not None
    for path in pending(profile_root):
        try:
            with open(path, encoding="utf-8") as f:
                item = json.load(f)
        except Exception as e:
            # The item file itself is corrupt/unreadable -- it can never succeed; quarantine it
            # immediately rather than retrying forever on an unparseable file.
            failed += 1
            _safe_call(ledger_fn, "drain", ok=False, error=f"corrupt inbox item: {e}", path=path)
            try:
                dest = os.path.join(_failed_dir(profile_root), os.path.basename(path))
                os.replace(path, dest)
            except Exception:
                pass
            continue

        doc_id, session_id = item.get("doc_id"), item.get("session_id")
        try:
            if batched:
                ingest_document_fn(doc_id=doc_id, text=item.get("text"),
                                   source=item.get("source"), defer_projection=True)
            else:
                ingest_document_fn(doc_id=doc_id, text=item.get("text"), source=item.get("source"))
        except Exception as e:
            failed += 1
            attempts = int(item.get("attempts") or 0) + 1
            _safe_call(ledger_fn, "drain", ok=False, error=str(e), doc_id=doc_id,
                       session=session_id, attempts=attempts)
            item["attempts"] = attempts
            item["last_error"] = str(e)
            if attempts >= max_attempts:
                _quarantine(profile_root, path, item, reason=str(e))
            else:
                _rewrite_item(path, item)
            continue

        try:
            os.remove(path)
        except FileNotFoundError:
            pass   # already gone (e.g. a concurrent drain raced us) -- not an error
        done += 1
        _safe_call(ledger_fn, "drain", ok=True, doc_id=doc_id, session=session_id)

    if batched and done > 0:
        try:
            project_fn()
        except Exception as e:
            # See the docstring: the batch's documents are already durably appended +
            # materialized -- only the search-index reindex failed. Ledger it; never raise (a
            # broken projection must not turn an otherwise-successful drain into a failure), and
            # never re-attempt the individual items (they're correctly removed -- they succeeded).
            _safe_call(ledger_fn, "drain", ok=False, error=f"batch projection failed: {e}")

    _maybe_truncate_ledger(profile_root)
    return {"drained": done, "failed": failed, "remaining": len(pending(profile_root))}


# ── Capture ledger (P2) ─────────────────────────────────────────────────────────────────────────
# An append-only JSONL trail at <profile_root>/capture-ledger.jsonl: one line per pipeline step
# (spool/ingest/drain/structured/demote) with ok/error, so "did capture run, and what happened"
# is answerable without a sandbox reproduction. Writing it must NEVER raise into the caller — a
# broken ledger must never break the capture pipeline it's trying to observe.

def _ledger_path(profile_root: str) -> str:
    return os.path.join(profile_root, "capture-ledger.jsonl")


def append_ledger(profile_root: str, step: str, ok: bool = True, **fields) -> None:
    """Append one ledger line. Fail-safe (never raises); a no-op with no profile_root (e.g. an
    ad-hoc env profile with no on-disk root)."""
    if not profile_root:
        return
    try:
        line = {"ts": time.time(), "step": step, "ok": bool(ok), **fields}
        with open(_ledger_path(profile_root), "a", encoding="utf-8") as f:
            f.write(json.dumps(line, default=str) + "\n")
    except Exception:
        pass


def _maybe_truncate_ledger(profile_root: str, max_lines: int = _MAX_LEDGER_LINES) -> None:
    """Cap the ledger at ~max_lines, oldest-first truncation. Called at the end of drain() (the
    natural maintenance point — every drain already touches this profile's capture state). Gated
    behind a cheap os.path.getsize check so a small ledger never pays the cost of a full read."""
    if not profile_root:
        return
    try:
        path = _ledger_path(profile_root)
        if not os.path.isfile(path):
            return
        if os.path.getsize(path) < _LEDGER_TRUNCATE_CHECK_BYTES:
            return
        with open(path, encoding="utf-8") as f:
            lines = f.readlines()
        if len(lines) > max_lines:
            _atomic_write_lines(path, lines[-max_lines:])
    except Exception:
        pass


def _atomic_write_lines(path: str, lines: list) -> None:
    tmp = path + f".tmp-{uuid.uuid4().hex[:8]}"
    with open(tmp, "w", encoding="utf-8") as f:
        f.writelines(lines)
    os.replace(tmp, path)


def read_ledger(profile_root: str, n: int = 20) -> list:
    """The last `n` ledger entries, oldest-first within that window. [] on any error, a missing
    ledger file, or no profile_root."""
    if not profile_root:
        return []
    path = _ledger_path(profile_root)
    if not os.path.isfile(path):
        return []
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.readlines()
        for ln in lines[-n:]:
            ln = ln.strip()
            if not ln:
                continue
            try:
                out.append(json.loads(ln))
            except Exception:
                continue
    except Exception:
        return []
    return out
