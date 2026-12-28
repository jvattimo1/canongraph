"""cg31 — request lanes: a slow route never starves the others (ASGI middleware around /v1).

THE FAILURE, MEASURED on a 7,300-entity memory with the extract worker busy: the review queue and
the schema plan took minutes; the app re-asked for both every few seconds; each request held a
thread of the shared executor for its whole computation, so the pool filled with duplicates of
the same two computations and EVERY other route — the status, the document list, even "pause
extraction" (a trivial write) — queued behind them for 60–170 s.

THE SHAPE NOW.
  * HEAVY reads (they compute over the memory: the review queue, the schema and its plan, a
    dossier, the activity feed, the conflicts listing, search and answer, …) run in their own
    lane: at most `CG_HEAVY_LANE` (default 3) at once. A request waiting for the lane holds no
    thread — it waits on the event loop — so the light routes always find one.
  * A duplicate of a heavy request already running (same method, path, query, body and caller)
    does not start a second computation: it waits for the running one and gets its response
    (coalescing). The app's retries therefore cost nothing.
  * A heavy request whose client goes away (disconnected, timed out) while it waits for the lane
    is dropped before it starts; one that waits longer than `CG_HEAVY_WAIT` seconds (default 45)
    gets 503 `engine_busy` with `Retry-After`, instead of hanging until the app gives up. Work
    already running in a thread cannot be interrupted in Python — coalescing is what bounds it.
  * Everything else (status, documents, imports, pause, the graph view, writes a person makes)
    is the LIGHT lane: no limit, no waiting.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
from typing import Dict, Optional

# Heavy READS: (method, path pattern under the mount). Writes are never queued behind reads — a
# person's accept / resolve / pause runs at once.
HEAVY = [
    ("GET", r"/v1/proposals"), ("GET", r"/v1/proposals/duplicates"),
    ("GET", r"/v1/schema"), ("GET", r"/v1/schema/auto"), ("GET", r"/v1/topology"),
    ("GET", r"/v1/entity/.+"), ("GET", r"/v1/neighbors/.+"), ("GET", r"/v1/activity"),
    ("GET", r"/v1/conflicts"), ("GET", r"/v1/conflicts/issues"),
    ("GET", r"/v1/documents/[^/]+/consistency"),
    ("GET", r"/v1/reliability"), ("GET", r"/v1/gaps"), ("GET", r"/v1/contradictions"),
    ("GET", r"/v1/what-changed"), ("GET", r"/v1/what-changed/imports"),
    ("GET", r"/v1/calls/digest"),
    ("GET", r"/v1/autonomy"), ("GET", r"/v1/spotcheck/next"), ("GET", r"/v1/facts/impact"),
    ("GET", r"/v1/export/graph"), ("GET", r"/v1/extraction_prompt"),
    ("GET", r"/v1/prune/preview"), ("POST", r"/v1/prune/preview"),
    ("POST", r"/v1/search"), ("POST", r"/v1/answer"), ("POST", r"/v1/context_pack"),
    ("POST", r"/v1/tables/ask"), ("POST", r"/v1/query"),
]
_HEAVY = [(m, re.compile(rf"^(?:/api)?{p}/?$")) for m, p in HEAVY]


# ── cg156: light routes run on threads of their own ───────────────────────────────────────────
# `asyncio.to_thread` runs every route on the event loop's ONE default pool (min(32, cores + 4)
# threads). During an import a dozen heavy computations (conflicts issues, tables, activity, ...)
# held every thread of it, and the status, project list, health, calls and template routes waited
# for a free thread for 50-90 s although their own work takes milliseconds. They now run on this
# pool, which nothing heavy ever uses.
_LIGHT_POOL = None
_LIGHT_LOCK = __import__("threading").Lock()


def _light_threads() -> int:
    try:
        return max(2, int(os.getenv("CG_LIGHT_THREADS") or 8))
    except ValueError:
        return 8


def light_pool():
    global _LIGHT_POOL
    with _LIGHT_LOCK:
        if _LIGHT_POOL is None:
            from concurrent.futures import ThreadPoolExecutor
            _LIGHT_POOL = ThreadPoolExecutor(max_workers=_light_threads(),
                                             thread_name_prefix="cg-light")
        return _LIGHT_POOL


async def light(fn, *args, **kwargs):
    """`asyncio.to_thread(fn, ...)` on the light pool (the context is copied the same way, so the
    request's role / actor / profile binding reaches `fn`)."""
    import contextvars
    import functools
    loop = asyncio.get_running_loop()
    ctx = contextvars.copy_context()
    return await loop.run_in_executor(light_pool(),
                                      functools.partial(ctx.run, fn, *args, **kwargs))


def is_heavy(method: str, path: str) -> bool:
    return any(m == method and rx.match(path) for m, rx in _HEAVY)


def _limit() -> int:
    try:
        return max(1, int(os.getenv("CG_HEAVY_LANE") or 3))
    except ValueError:
        return 3


def _wait() -> float:
    try:
        return max(1.0, float(os.getenv("CG_HEAVY_WAIT") or 45))
    except ValueError:
        return 45.0


class _Done:
    """A finished response, replayable to every coalesced follower."""

    def __init__(self):
        self.messages = []
        self.event = asyncio.Event()
        self.waiters = 0


_INSTANCES: list = []


def stats() -> Dict[str, int]:
    """cg35: the lanes' counters summed over this process's middleware instances (the health
    monitor's saturation signal reads them)."""
    out = {"heavy": 0, "coalesced": 0, "busy": 0, "abandoned": 0}
    for inst in list(_INSTANCES):
        for k in out:
            out[k] += int(inst.stats.get(k, 0))
    return out


class LanesMiddleware:
    def __init__(self, app):
        self.app = app
        _INSTANCES.append(self)
        del _INSTANCES[:-8]          # rebuilt apps (tests) do not accumulate
        self._sem: Optional[asyncio.Semaphore] = None
        self._sem_loop = None
        self._inflight: Dict[str, _Done] = {}
        self.stats = {"heavy": 0, "coalesced": 0, "busy": 0, "abandoned": 0}

    def _semaphore(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if self._sem is None or self._sem_loop is not loop:
            self._sem, self._sem_loop = asyncio.Semaphore(_limit()), loop
            self._inflight = {}
        return self._sem

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or not is_heavy(scope.get("method", ""),
                                                        scope.get("path", "")):
            return await self.app(scope, receive, send)
        self.stats["heavy"] += 1
        # the whole body first (a POST's query), so it can key the coalescing and be replayed
        body, more = b"", True
        while more:
            msg = await receive()
            if msg["type"] == "http.disconnect":
                self.stats["abandoned"] += 1
                return
            body += msg.get("body", b"")
            more = msg.get("more_body", False)
        key = self._key(scope, body)
        sem = self._semaphore()
        lead = self._inflight.get(key)
        if lead is not None:
            self.stats["coalesced"] += 1
            lead.waiters += 1
            return await self._follow(lead, receive, send)
        lead = self._inflight[key] = _Done()
        try:
            got = await self._acquire(sem, receive)
            if got is not True:
                if got == "busy":
                    self.stats["busy"] += 1
                    await self._busy(send, lead)
                else:
                    self.stats["abandoned"] += 1
                    lead.messages = None            # followers compute nothing either: 503
                return
            try:
                sent = []
                replay = [{"type": "http.request", "body": body, "more_body": False}]

                async def recv():
                    if replay:
                        return replay.pop()
                    return await receive()

                async def snd(msg):
                    sent.append(msg)
                    try:
                        await send(msg)
                    except Exception:  # noqa: BLE001 — the leader's client went away
                        pass
                await self.app(scope, recv, snd)
                lead.messages = sent
            finally:
                sem.release()
        finally:
            if self._inflight.get(key) is lead:
                del self._inflight[key]
            lead.event.set()

    @staticmethod
    def _key(scope, body: bytes) -> str:
        auth = ""
        for k, v in scope.get("headers") or []:
            if k == b"authorization":
                auth = hashlib.sha256(v).hexdigest()
        raw = json.dumps([scope.get("method"), scope.get("path"),
                          (scope.get("query_string") or b"").decode("latin-1"), auth,
                          hashlib.sha256(body).hexdigest()])
        return raw

    async def _acquire(self, sem: asyncio.Semaphore, receive):
        """True when the lane is ours; "busy" after the wait bound; "gone" when the client left."""
        acq = asyncio.ensure_future(sem.acquire())
        gone = asyncio.ensure_future(self._disconnected(receive))
        try:
            done, _ = await asyncio.wait({acq, gone}, timeout=_wait(),
                                         return_when=asyncio.FIRST_COMPLETED)
        finally:
            gone.cancel()
        if acq in done:
            return True
        acq.cancel()
        try:
            await acq
        except asyncio.CancelledError:
            pass
        else:                                       # acquired in the same instant: give it back
            sem.release()
        return "gone" if gone in done else "busy"

    @staticmethod
    async def _disconnected(receive):
        while True:
            msg = await receive()
            if msg["type"] == "http.disconnect":
                return True

    async def _follow(self, lead: _Done, receive, send):
        gone = asyncio.ensure_future(self._disconnected(receive))
        ev = asyncio.ensure_future(lead.event.wait())
        try:
            done, _ = await asyncio.wait({gone, ev}, timeout=_wait() + 600,
                                         return_when=asyncio.FIRST_COMPLETED)
        finally:
            gone.cancel()
        if ev not in done:
            ev.cancel()
            if gone in done:
                self.stats["abandoned"] += 1
                return
            return await self._busy(send, None)
        if not lead.messages:
            return await self._busy(send, None)
        for msg in lead.messages:
            await send(msg)

    @staticmethod
    async def _busy(send, lead: Optional[_Done]):
        body = json.dumps({"error": "the engine is busy with other reads — try again shortly",
                           "reason": "engine_busy"}).encode()
        msgs = [{"type": "http.response.start", "status": 503,
                 "headers": [(b"content-type", b"application/json"), (b"retry-after", b"5"),
                             (b"content-length", str(len(body)).encode())]},
                {"type": "http.response.body", "body": body}]
        if lead is not None:
            lead.messages = msgs
        for m in msgs:
            await send(m)
