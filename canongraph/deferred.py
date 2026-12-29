"""cg77 - every app action that used to rebuild the whole projection inside the request.

THE PROBLEM (cg76 found it for the subject card, `.superpowers/sdd/subject-report.md`). A person's
click -- alias, redact, forget, retract, undo, restore, demote, prune, a schema change, accepting a
merge -- appended its event(s) and then ran `Projector.rebuild_from_log()` INSIDE THE REQUEST, under
the store's write lock. During a large import the rebuild queued behind the worker process's write
transaction (the desktop engine waits up to 60 s for it, which is also the shell's request timeout),
and the click read "the engine did not answer within 60s".

THE RECIPE (the same one cg76 applied to Confirm):

  1. The request is the LOG APPEND only. Its waits are bounded: the store's write lock
     (`CG_ACTION_LOCK_WAIT`, default 20 s) and the database busy timeout (`CG_ACTION_BUSY_MS`,
     default 8 s). Past either it answers 409 `memory_in_use` + `busy: true` (the handler that
     already exists), which the app retries calmly.
  2. The projection catches up in the BACKGROUND (`schedule` / `apply`): the worker process in the
     desktop engine, a lane thread elsewhere. It is idempotent and log-derived -- it rebuilds only
     while an event that forces a full replay (an alias, a merge, a redaction, an undo marker, a
     schema event...) is newer than the projection's watermark -- so a rebuild an ingest already
     ran is not repeated, a crash loses nothing (the next open / ingest / request finds the same
     pending events), and two schedulings run once.
  3. The answer says `applying: true` (the ASGI middleware below adds it to the JSON body of any
     request that deferred), and `applying()` is true until the projection has caught up.
  4. PRIVACY ACTIONS (redact, forget, retract, purge, prune commit) do not wait for the rebuild to
     HIDE content: `scrub_documents` / `scrub_entity` / `scrub_relationship` delete the rows the
     removed thing owns from every read surface -- the document, its versions and chunks, the
     keyword index, the chunk vectors, the mentions, the evidence, the table projections, the
     entity and its edges -- in the same bounded request, in one short transaction, right after
     the log purge. The deferred rebuild then reconciles everything else (and `secure_scrub`s the
     freed pages); until it lands, no read path returns the removed content.

WHEN IT APPLIES. Only for a REQUEST (the REST app's middleware marks one) and only when
`enabled()`: not under `CG_EXTRACTION_MODE=inline`, not when `CG_DEFER_ACTIONS=0`. A direct call (an
agent's MCP tool, the CLI, a test) runs the original synchronous path unchanged: it has no 60 s
shell timeout, and its caller reads its own write at once.

WHAT IT DOES NOT DO (honest limits):
  * the rebuild itself is still ONE write transaction (it must be: a half-replayed projection would
    be visible to readers, and a concurrent ingest between the replay and the graph re-projection
    would have its chunks deleted). Only the `linked` mention refresh -- the longest part on a
    large memory -- yields: it runs in batches, each under its own short write lock
    (`CG_APPLY_LINK_BATCH`, default 25 documents);
  * an alias or a merge whose projection is current is folded IN PLACE (store.merge_incremental),
    so the common case does not rebuild at all.
"""
from __future__ import annotations

import contextlib
import contextvars
import json
import logging
import os
import sys
import threading
import time
from typing import Any, Dict, Iterable, List, Optional

logger = logging.getLogger("canongraph")

# The per-request holder the REST middleware installs. A dict (mutable) so a deferral made on a
# worker thread (asyncio.to_thread copies the context, not the object) reaches the middleware.
_REQ: "contextvars.ContextVar[Optional[Dict[str, Any]]]" = contextvars.ContextVar(
    "cg77_request", default=None)

# Kinds whose removal-from-view must be immediate (they carry a person's "forget this").
PRIVACY_KINDS = ("redaction", "retraction")


# ── switches and waits ───────────────────────────────────────────────────────────────────────

def _mode(S) -> str:
    try:
        return S._extraction_mode()
    except Exception:  # noqa: BLE001
        return "background"


def enabled(S) -> bool:
    """Deferral is on for a REST request unless the memory runs inline or `CG_DEFER_ACTIONS=0`."""
    v = (os.getenv("CG_DEFER_ACTIONS") or "").strip().lower()
    if v in ("0", "off", "false", "no"):
        return False
    if v in ("1", "on", "true", "yes"):
        return True
    return _mode(S) != "inline"


def interactive(S) -> bool:
    """True inside a REST request whose action may defer its projection."""
    return _REQ.get() is not None and enabled(S)


def lock_wait() -> float:
    """How long a request waits for the store's write lock before answering "busy"."""
    try:
        return max(1.0, float(os.getenv("CG_ACTION_LOCK_WAIT") or 20))
    except ValueError:
        return 20.0


def busy_ms() -> int:
    """How long a request's log writes wait for ANOTHER PROCESS's write transaction."""
    try:
        return max(100, int(os.getenv("CG_ACTION_BUSY_MS") or 8000))
    except ValueError:
        return 8000


def _bounded(s):
    lim = getattr(s, "busy_limit", None)
    return lim(busy_ms()) if lim else contextlib.nullcontext()


@contextlib.contextmanager
def section(S, s=None):
    """The write section of an action: `s.write_lock()` as before for a direct call; bounded (lock
    wait + database busy timeout) for a request, so a busy memory answers 409 in seconds."""
    s = s if s is not None else S._store()
    if not interactive(S):
        with s.write_lock():
            yield s
        return
    with s.write_lock(timeout=lock_wait()), _bounded(s):
        yield s


@contextlib.contextmanager
def request_scope():
    """Run a block AS a request (tests; an embedder that calls the verbs directly): the block's
    actions defer their projection and bound their waits exactly as a REST write does."""
    holder: Dict[str, Any] = {"deferred": False}
    tok = _REQ.set(holder)
    try:
        yield holder
    finally:
        _REQ.reset(tok)


def note_deferred() -> None:
    h = _REQ.get()
    if h is not None:
        h["deferred"] = True


def deferred_in_request() -> bool:
    h = _REQ.get()
    return bool(h and h.get("deferred"))


# ── what is pending ──────────────────────────────────────────────────────────────────────────

def _forcing_kinds() -> List[str]:
    from .backends import kinds as _k
    return sorted(k for k, h in _k.KIND_REGISTRY.items() if h.forces_full_replay)


def pending_kinds(s, kinds: Optional[Iterable[str]] = None) -> List[str]:
    """Kinds of the events newer than the projection that force a full replay (oldest first)."""
    if not hasattr(s, "projected_watermark"):
        return []
    ks = [k for k in (kinds or _forcing_kinds()) if k.replace("_", "").isalnum()]
    if not ks:
        return []
    marks = ",".join("?" for _ in ks)
    rows = s.query(f"SELECT kind FROM event_log WHERE event_id > ? AND kind IN ({marks}) "
                   "ORDER BY event_id", (int(s.projected_watermark()), *ks))
    return [r["kind"] for r in rows]


def pending_full_replay(s) -> bool:
    if not hasattr(s, "projected_watermark"):
        return False
    wm = int(s.projected_watermark())
    ks = _forcing_kinds()
    marks = ",".join("?" for _ in ks)
    rows = s.query(f"SELECT 1 AS x FROM event_log WHERE event_id > ? AND kind IN ({marks}) LIMIT 1",
                   (wm, *ks))
    return bool(rows)


_LOCK = threading.Lock()
_INFLIGHT: Dict[str, int] = {}


@contextlib.contextmanager
def inflight(key: str):
    """While the block runs `applying()` says true for `key` (s7/F3: an engine waiting to catch up a
    project another process is rebuilding)."""
    with _LOCK:
        _INFLIGHT[key] = _INFLIGHT.get(key, 0) + 1
    try:
        yield
    finally:
        with _LOCK:
            _INFLIGHT[key] = max(0, _INFLIGHT.get(key, 1) - 1)


def _key(S) -> str:
    try:
        r = S._resolved()
        return r.data_dir or f"mem:{r.name}"
    except Exception:  # noqa: BLE001
        return ""


def applying(S) -> bool:
    """True while an action's projection has not caught up: an event that forces a full replay is
    newer than the projection, or a catch-up is queued / running for this memory."""
    try:
        s = S._store()
        if pending_full_replay(s):
            return True
    except Exception:  # noqa: BLE001
        pass
    with _LOCK:
        if _INFLIGHT.get(_key(S), 0) > 0:
            return True
    try:
        if S._process_mode():
            return bool(S._job_store().task_pending("projection_apply"))
    except Exception:  # noqa: BLE001
        pass
    return False


# ── applying ─────────────────────────────────────────────────────────────────────────────────

def link_batch() -> int:
    try:
        return max(1, int(os.getenv("CG_APPLY_LINK_BATCH") or 25))
    except ValueError:
        return 25


def apply(S) -> bool:
    """Make the projection reflect every pending forcing event. Idempotent, log-derived. Returns
    True when it rebuilt. Called by the background catch-up, never by a request.

    One rebuild (one write transaction, under the write lock), except that the `linked` mention
    refresh runs afterwards in batches, each under its own short lock -- so another writer waits
    for at most the replay and one batch, not for the whole re-link."""
    s = S._store()
    if not hasattr(s, "projected_watermark"):
        return False
    rebuilt = False
    if pending_full_replay(s):
        with s.write_lock():
            if pending_kinds(s):
                S._projector().rebuild_from_log(floor=S._demote_floor(), defer_linked=True)
                rebuilt = True
        if rebuilt:
            _flush_linked_in_batches(S, s)
    if wipe_owed(s):                 # also when an import's own refresh did the rebuild first
        _wipe(S, s)
    return rebuilt


_WIPED = "wiped_upto"                # index_meta: the newest privacy event whose words left the files


def _last_privacy_event(s) -> int:
    marks = ",".join("?" for _ in PRIVACY_KINDS)
    rows = s.query(f"SELECT COALESCE(MAX(event_id), 0) AS n FROM event_log WHERE kind IN ({marks})", PRIVACY_KINDS)
    return int(rows[0]["n"]) if rows else 0


def wipe_owed(s) -> bool:
    """True until the files were wiped after the newest "forget this". Kept in the project, not in the
    process that rebuilds: whoever refreshes the projection first (an import often does), and whatever
    is restarted in between, the words still leave the journals."""
    if not hasattr(s, "_meta_read"):
        return False
    return _last_privacy_event(s) > int(s._meta_read(_WIPED) or 0)


def finish_wipe(S, tries: int = 4) -> None:
    """The worker process's catch-up runs once: try a wipe that a reader held up again, for some seconds."""
    for i in range(tries):
        if not wipe_owed(S._store()):
            return
        time.sleep(2.0 * (i + 1))
        _wipe(S, S._store())


def _wipe(S, s) -> None:
    """What `_redact_document` does inline after its rebuild: put back what the OTHER documents say in
    the deal-event view (from the cache, no model call), then -- hardening, after the content is
    already unreachable -- truncate the WAL / VACUUM the store and scrub the chunk-vector file. Noted
    as done only when both files were emptied; a reader in the way leaves it owed."""
    try:
        from . import prose_events as _pe
        _pe.refold(S)
    except Exception as exc:  # noqa: BLE001 - privacy holds; the next pass re-folds
        logger.warning("deferred redact: the deal-event view was not re-folded (%s)",
                       type(exc).__name__)
    try:
        with s.write_lock():
            upto = _last_privacy_event(s)
            done = S._scrub_graph(S._graph()) is not False
            if hasattr(s, "secure_scrub"):
                done = s.secure_scrub() is not False and done
            if done:
                s._meta_set(_WIPED, str(upto))
    except Exception:  # noqa: BLE001
        logger.warning("deferred scrub after a privacy action failed", exc_info=True)


def _flush_linked_in_batches(S, s) -> None:
    n = link_batch()
    while True:
        try:
            with s.write_lock():
                left = S._projector().flush_linked_batch(n)
        except Exception:  # noqa: BLE001 - kept pending; the next flush retries
            logger.warning("the batched linked-mention refresh failed", exc_info=True)
            return
        if not left:
            return
        time.sleep(0.01)                  # let a waiting writer take the lock between batches


def _run_apply(S, key: str) -> None:
    tries = 0
    while True:
        try:
            if _key(S) != key:
                return                              # the memory changed under us
            apply(S)
            if not pending_full_replay(S._store()) and not wipe_owed(S._store()):
                return
        except Exception:  # noqa: BLE001
            logger.warning("background projection catch-up failed", exc_info=True)
        tries += 1
        if tries >= 5:
            return
        time.sleep(min(2.0 * tries, 10.0))


_RUN: Dict[str, Dict[str, Any]] = {}


def schedule(S) -> str:
    """Ask for the catch-up. Inline mode applies now; the desktop engine hands it to the worker
    process (which runs it between documents); otherwise one coalescing lane thread runs it."""
    mode = _mode(S)
    if mode == "inline":
        apply(S)
        return "done"
    if S._process_mode():
        from . import bgworker as _bgw
        S._job_store().add_task("projection_apply")
        _bgw.ensure(S._resolved(), "extract")
        return "queued"
    key = _key(S)
    with _LOCK:
        st = _RUN.setdefault(key, {"thread": None, "again": False})
        if st["thread"] is not None and st["thread"].is_alive():
            st["again"] = True                      # the running lane will look once more
            return "running"
        _INFLIGHT[key] = _INFLIGHT.get(key, 0) + 1
        ctx = contextvars.copy_context()

        def lane():
            try:
                _REQ.set(None)
                while True:
                    with _LOCK:
                        st["again"] = False
                    _run_apply(S, key)
                    with _LOCK:
                        if not st["again"]:
                            return
            finally:
                with _LOCK:
                    _INFLIGHT[key] = max(0, _INFLIGHT.get(key, 1) - 1)
        t = threading.Thread(target=ctx.run, args=(lane,), name="cg-apply", daemon=True)
        st["thread"] = t
        t.start()
    return "running"


_LAST_KICK: Dict[str, float] = {}


def kick(S) -> bool:
    """Start the catch-up if an event that forces a full replay is waiting and none is running --
    the self-heal for a restart (or a crashed catch-up) that left one pending. Cheap enough for a
    status poll."""
    if not enabled(S):
        return False
    s = S._store()
    if not pending_full_replay(s):
        return False
    with _LOCK:
        if _INFLIGHT.get(_key(S), 0) > 0:
            return False
        if time.monotonic() - _LAST_KICK.get(_key(S), -1e9) < 30.0:
            return False                         # a catch-up that keeps failing is not hammered
        _LAST_KICK[_key(S)] = time.monotonic()
    try:
        if S._process_mode() and S._job_store().task_pending("projection_apply"):
            return False
    except Exception:  # noqa: BLE001
        pass
    schedule(S)
    return True


def rebuild_or_defer(S, why: str = "", force: bool = False, proposals=None) -> str:
    """Where an action used to call `rebuild_from_log()`: in a request, note the deferral and ask
    for the background catch-up; anywhere else rebuild now. Returns "deferred" or "rebuild".
    `proposals`: ids of the proposals whose decision the action purged -- their rows are re-derived
    now. `force`: a BACKGROUND pass (the verifier's demotion, the veto sweep) hands its rebuild to the
    same lane too, so it holds the write lock for its few appends and not for a rebuild."""
    if (interactive(S) or (force and enabled(S))) and hasattr(S._store(), "projected_watermark"):
        note_deferred()
        if proposals:
            # the proposal rows an undo just made pending again are read at once (the same click
            # often decides them again); the rest of the projection follows in the background
            try:
                with S._store().write_lock():
                    S._store().refold_proposals(list(proposals))
            except Exception:  # noqa: BLE001 - the catch-up re-derives them anyway
                logger.warning("refolding proposals failed", exc_info=True)
        schedule(S)
        return "deferred"
    S._projector().rebuild_from_log(floor=S._demote_floor())
    return "rebuild"


def fold_or_defer(S, why: str = "") -> str:
    """After an alias / merge event was appended: fold it IN PLACE when the projection is current
    (`merge_incremental`: milliseconds, no rebuild, no long transaction), else defer (request) or
    rebuild (direct call). Returns "incremental", "deferred" or "rebuild"."""
    if os.getenv("CG_MERGE_INCREMENTAL", "1") != "0":
        try:
            if S._projector().merge_incremental(floor=S._demote_floor()):
                return "incremental"
        except Exception:  # noqa: BLE001 - never worse than before: fall through
            logger.warning("incremental fold failed; falling back", exc_info=True)
    return rebuild_or_defer(S, why)


# ── the ASGI middleware ──────────────────────────────────────────────────────────────────────

class DeferMiddleware:
    """Marks a REST write request as one whose action may defer its projection, and adds
    `"applying": true` to the JSON answer of one that did."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or scope.get("method") not in ("POST", "PUT", "PATCH",
                                                                      "DELETE"):
            return await self.app(scope, receive, send)
        holder: Dict[str, Any] = {"deferred": False}
        tok = _REQ.set(holder)
        buf: Dict[str, Any] = {"start": None, "body": [], "on": False}

        async def wrapped(message):
            t = message.get("type")
            if t == "http.response.start":
                ct = b""
                for k, v in message.get("headers") or []:
                    if k.lower() == b"content-type":
                        ct = v
                if holder["deferred"] and message.get("status") == 200 and b"json" in ct:
                    buf["on"], buf["start"] = True, message
                    return
                return await send(message)
            if t == "http.response.body" and buf["on"]:
                buf["body"].append(message.get("body", b""))
                if message.get("more_body"):
                    return
                raw = b"".join(buf["body"])
                try:
                    obj = json.loads(raw)
                    if isinstance(obj, dict) and "applying" not in obj:
                        obj["applying"] = True
                        raw = json.dumps(obj).encode()
                except Exception:  # noqa: BLE001 - not an object: sent as it was
                    pass
                start = dict(buf["start"])
                start["headers"] = [(k, v) for k, v in start.get("headers") or []
                                    if k.lower() != b"content-length"] + [
                    (b"content-length", str(len(raw)).encode())]
                await send(start)
                return await send({"type": "http.response.body", "body": raw})
            return await send(message)
        try:
            await self.app(scope, receive, wrapped)
        finally:
            _REQ.reset(tok)
