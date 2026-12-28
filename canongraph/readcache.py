"""cg31 — the app's read responses, served as of the last build while only ANOTHER process wrote.

The review queue, the activity feed, the Library register, the schema and the topology each read
the whole memory (0.5–5 s on a 7,300-entity memory, several times that under load), and the
extract worker moves the log every few seconds — so a response keyed on the log was never reused,
and each poll recomputed it. In the desktop engine (`derived.stale_reads_ok`), a response built
at an older log signature is served again when:

  * this process has written nothing since it was built (`derived.external_only` — a person's
    accept, reject, resolve or undo in the app always recomputes the next read), and
  * it is at most `MAX_STALE` seconds old;

and a fresh one is built in the background (one per request key at a time). Elsewhere (the CLI,
agents' MCP servers, tests) nothing is cached: every read is built on the call, as before.
Concurrent requests for a response being built wait for that one build instead of each computing.
"""
from __future__ import annotations

import threading
import time
from collections import OrderedDict
from typing import Any, Callable, Dict, Tuple

MAX_STALE = 20.0
# cg48: past MAX_STALE a response used to be rebuilt ON THE REQUEST (the caller waits the whole
# build: 5-10 s on a large memory, longer while an import keeps the interpreter busy). The previous
# build is now served up to HARD_STALE while the background refresh runs, so a request never waits
# behind a build it did not start unless the response is genuinely old.
HARD_STALE = 180.0
_MAX = 96
_C: "OrderedDict[Tuple, Tuple[Any, float, Any]]" = OrderedDict()   # key -> (sig, t, body)
_LOCK = threading.Lock()
_KEY_LOCKS: Dict[Tuple, threading.Lock] = {}
_REFRESHING: set = set()


def _key_lock(k) -> threading.Lock:
    with _LOCK:
        lk = _KEY_LOCKS.get(k)
        if lk is None:
            lk = _KEY_LOCKS[k] = threading.Lock()
        return lk


def cached(S, name: str, key: Any, build: Callable[[], Any], max_stale: float = MAX_STALE):
    from . import derived as _derived
    if not _derived.stale_reads_ok():
        return build()
    s = S._store()
    try:
        sig = s.log_signature()
        dd = S._resolved().data_dir or ""
    except Exception:  # noqa: BLE001 — a store without a signature never caches
        return build()
    k = (dd, name, key)
    with _LOCK:
        hit = _C.get(k)
    if hit is not None and hit[0] == sig:
        return hit[2]
    mark = f"read:{name}"
    if hit is not None and _derived.stale_reads_ok() and _derived.external_only(s, mark) and \
            time.monotonic() - hit[1] <= max(max_stale, HARD_STALE):
        _refresh(S, k, name, build)
        return hit[2]
    with _key_lock(k):
        with _LOCK:
            hit = _C.get(k)
        sig = s.log_signature()
        if hit is not None and hit[0] == sig:
            return hit[2]
        return _build(S, k, name, build)


def _build(S, k, name, build):
    from . import derived as _derived
    s = S._store()
    sig = s.log_signature()
    # cg226: this process's write count as the build starts, recorded as "taken at" only once the
    # body is the one served: marked at the start, a read during a rebuild that began after the
    # person's own write was served the response from before it
    own0 = _derived._own_changes(s)
    body = build()
    with _LOCK:
        _C[k] = (sig, time.monotonic(), body)
        _C.move_to_end(k)
        while len(_C) > _MAX:
            _C.popitem(last=False)
    if own0 is not None:
        _derived.mark(s, f"read:{name}", at=own0)
    return body


def _refresh(S, k, name, build) -> None:
    with _LOCK:
        if k in _REFRESHING:
            return
        _REFRESHING.add(k)

    def run():
        from . import bgpriority
        bgpriority.never_create()       # cg277: after waiting for the key it never creates a project
        try:
            with _key_lock(k):
                if S._resolved().data_dir == k[0]:
                    _build(S, k, name, build)
        except Exception:  # noqa: BLE001 — the next request builds it
            pass
        finally:
            with _LOCK:
                _REFRESHING.discard(k)
    threading.Thread(target=run, name=f"cg-read-{name}", daemon=True).start()


def clear() -> None:
    with _LOCK:
        _C.clear()
