"""The conflicts index, resolutions, per-document consistency and the `disputed` annotations.

The index is DERIVED: claims are mined from the documents, the graph and the tables, compared,
and joined with the log's resolution events and the model's recorded text judgements. It is
cached per (log head, event count) — every resolution, ingest and undo moves one of the two — so
a read never recomputes what has not changed, and replay needs nothing stored.
"""
from __future__ import annotations

import re
import os
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .events import RESOLUTIONS
from .. import deferred as _deferred
from .. import bgpriority as _bgp

_LOCK = _bgp.Turn()                  # a background job inside never makes way for the call waiting for it


def _sig(store):
    fast = getattr(store, "log_signature", None)
    if fast is not None:
        return fast()
    rows = store.query("SELECT COALESCE(MAX(event_id), 0) AS h, COUNT(*) AS n FROM event_log")
    return int(rows[0]["h"]), int(rows[0]["n"])


import contextlib as _contextlib
import contextvars as _contextvars

# cg34: inside a review run (an agent reviewing through MCP, the background curator) every
# decision moves the log signature, and rebuilding the conflicts base on the next read took
# 35-60 s on a 300-document memory — five minutes of a ten-item run were spent waiting. Within
# `any_stale()` the newest base there is serves (its resolutions overlaid fresh, as always), and a
# fresh one is asked of the worker; a base is still built when none exists at all.
_ANY_STALE: "_contextvars.ContextVar[bool]" = _contextvars.ContextVar("cg_conflicts_any_stale",
                                                                     default=False)


@_contextlib.contextmanager
def any_stale():
    tok = _ANY_STALE.set(True)
    try:
        yield
    finally:
        _ANY_STALE.reset(tok)


# cg163: THE CONFLICTS SCREENS NEVER BUILD THE BASE ON THE REQUEST (desktop engine). During an
# 800-document import `/v1/conflicts/issues` waited up to 772 s and `/v1/conflicts` 800 s: the
# route's compute built the whole base (claims over every document) in the API process whenever
# this process had written anything since the last saved index (`external_only` false), and the
# route's `own_exact` path then waited behind that build and built again. Inside `display()` (the
# two Conflicts routes, desktop only):
#   * the newest base there is (in memory or saved, never across a rewrite) is used at once, the
#     person's own decisions laid over it exactly as always (`_overlay` reads them per call);
#   * when it is older than the log because only the workers wrote, the worker is asked
#     (`derived.request`, as cg29/cg31 always did) and this process builds nothing;
#   * when this process wrote (a person's authority setting, a Reading record ...), ONE background
#     thread per store rebuilds it here at a bounded rate: the next build starts no sooner than
#     CG_CONFLICTS_REBUILD_FACTOR (5) x the last build's duration after that build STARTED (cg163c),
#     at least CG_LASTGOOD_OWN_FLOOR_S, at most CG_CONFLICTS_REBUILD_MAX_S (1,800 s), and never
#     before it ended - so a fifth of the time while builds are under 360 s, and at most one build
#     per 1,800 s above that (an 840 s build: 47 % of the time). Writes arriving meanwhile share the
#     next build. A saved index the worker finishes first is used instead;
#   * with no base at all, `Building` is raised: the route answers "building" at once.
_DISPLAY: "_contextvars.ContextVar[bool]" = _contextvars.ContextVar("cg_conflicts_display",
                                                                    default=False)


_DISPLAY_AS_OF: "_contextvars.ContextVar[Any]" = _contextvars.ContextVar("cg_conflicts_as_of",
                                                                         default=None)


class Building(Exception):
    """No conflicts base exists yet; one is being built behind the request (cg163)."""


class TooLarge(Building):
    """cg197: no base exists and building it hit the extract worker's memory ceiling: it is not
    being built, and the screens say "too large to compute on this Mac" instead of "building"."""


@_contextlib.contextmanager
def display():
    tok = _DISPLAY.set(True)
    tok2 = _DISPLAY_AS_OF.set(None)
    try:
        yield
    finally:
        _DISPLAY_AS_OF.reset(tok2)
        _DISPLAY.reset(tok)


def _env_f(name: str, default: float) -> float:
    import os
    try:
        return float(os.getenv(name) or default)
    except ValueError:
        return default


def rebuild_gap(last_dur: Optional[float], own: bool = False) -> float:
    """Seconds from the START of the last background build to the next one (cg163c)."""
    from .. import lastgood
    if not last_dur:
        return 0.0
    cap = _env_f("CG_CONFLICTS_REBUILD_MAX_S", 1800.0)
    grow = _env_f("CG_CONFLICTS_REBUILD_FACTOR", 5.0) * last_dur
    floor = lastgood.own_floor() if own else lastgood.min_interval()
    return min(cap, max(floor, grow))


def _same_rewrites(old, cur) -> bool:
    try:
        return len(old) > 2 and len(cur) > 2 and old[2] == cur[2] and old[0] <= cur[0]
    except Exception:  # noqa: BLE001
        return False


# cg163c: AN UNDO IS NOT A REWRITE THAT HIDES CONTENT. `undo` / `undo_batch` purge their own
# `conflict_resolved` rows (and the fact a pick wrote), which moves the log's rewrite counter, so
# `_same_rewrites` refused every older base and the Conflicts screens answered `building` until a
# full rebuild (13 minutes in the field). Each undo records here, under its write section, the
# rewrite step ITS purge made: rewrites before -> after, recorded only when the counter moved by
# exactly the rows it deleted (so no other delete or edit, in any process, happened in between).
# `_rewrites_ok` accepts an older base whose rewrites since are a chain of such recorded steps
# only. A redaction, a restore, a payload edit, another process's purge: never recorded, so they
# break the chain. The registry lives in the lastgood registry, which every redaction drops.
class _UndoSteps:
    __slots__ = ("dead", "steps")

    def __init__(self):
        self.dead = False
        self.steps: Dict[int, int] = {}


def _undo_steps(s, create: bool = False) -> Optional["_UndoSteps"]:
    from .. import lastgood
    try:
        if not create and not s.__dict__.get("_lastgood"):
            return None
        r = lastgood._reg(s)
    except Exception:  # noqa: BLE001
        return None
    with lastgood._G:
        u = r.get(("conflicts_undo_steps",))
        if not isinstance(u, _UndoSteps) or u.dead:
            if not create:
                return None
            u = r[("conflicts_undo_steps",)] = _UndoSteps()
        return u


def _record_undo_step(s, pre, post, removed: int) -> None:
    """Called by an undo inside its write section, around its own `purge_events`."""
    from .. import lastgood
    try:
        if not (len(pre) > 2 and len(post) > 2 and removed > 0):
            return
        if int(post[2]) - int(pre[2]) != int(removed) or post[0] < pre[0]:
            return
    except Exception:  # noqa: BLE001
        return
    u = _undo_steps(s, create=True)
    if u is None:
        return
    with lastgood._G:
        u.steps[int(pre[2])] = int(post[2])


def _rewrites_ok(s, old, cur) -> bool:
    """`old` may serve at `cur`: same rewrites, or only this process's recorded undo steps since
    (cg163c). Never across any other rewrite."""
    if _same_rewrites(old, cur):
        return True
    try:
        if not (len(old) > 2 and len(cur) > 2 and old[0] <= cur[0] and old[2] < cur[2]):
            return False
    except Exception:  # noqa: BLE001
        return False
    from .. import lastgood
    u = _undo_steps(s)
    if u is None:
        return False
    with lastgood._G:
        steps = dict(u.steps)
    rw = int(old[2])
    for _ in range(len(steps) + 1):
        if rw == cur[2]:
            return True
        nxt = steps.get(rw)
        if nxt is None or nxt <= rw:
            return False
        rw = nxt
    return False


class _Rebuild:
    __slots__ = ("thread", "t_start", "t_end", "last_dur", "own", "dead", "wake", "builds")

    def __init__(self):
        self.thread: Optional[threading.Thread] = None
        self.t_start = 0.0
        self.t_end = 0.0
        self.last_dur: Optional[float] = None
        self.own = False
        self.dead = False
        self.wake = threading.Event()
        self.builds = 0


def _next_allowed(b: "_Rebuild") -> float:
    """cg163c: when the next background build may START (monotonic seconds): `rebuild_gap` after
    the START of the last one, so an 840 s build under the 1,800 s cap means at most one build per
    1,800 s (counted from the end it was one per 2,640 s, and "a sixth of the time" was wrong).
    Never before the last build ended (one at a time); a build longer than the cap is followed by
    the next one as soon as it ends."""
    if not b.last_dur:
        return 0.0
    return max(b.t_start + rebuild_gap(b.last_dur, b.own), b.t_end)


def _rebuild_state(s) -> Optional["_Rebuild"]:
    from .. import lastgood
    try:
        r = lastgood._reg(s)                    # dropped with every other value on a redaction
    except Exception:  # noqa: BLE001
        return None
    with lastgood._G:
        b = r.get(("conflicts_rebuild",))
        if b is None or getattr(b, "dead", False) or not isinstance(b, _Rebuild):
            b = r[("conflicts_rebuild",)] = _Rebuild()
        return b


def rebuild_behind(S, s, own: bool = False) -> None:
    """Start (or nudge) the one background rebuild of `s`'s conflicts base. Never raises."""
    import time as _t
    from .. import derived as _derived, enginelog, lastgood
    try:
        _derived.request(S, "conflicts_index")
    except Exception:  # noqa: BLE001 - no worker here
        pass
    b = _rebuild_state(s)
    if b is None:
        return
    with lastgood._G:
        if own:
            b.own = True
        if b.thread is not None and b.thread.is_alive():
            if own:
                b.wake.set()
            return

        me = threading.current_thread

        def _done() -> bool:
            # cg163c: LOST WAKE-UP. A request that set `own` after this thread read the log saw
            # the thread alive and only set `wake`; returning without looking would drop that
            # write. Decided under the same lock `rebuild_behind` holds, so either the request
            # sees `thread` None (and starts a new one) or this thread sees `own` (and goes on).
            with lastgood._G:
                if b.own and not b.dead:
                    return False
                if b.thread is me():
                    b.thread = None
                return True

        def loop():
            from .. import bgpriority
            bgpriority.never_create()   # cg277: after its wait it never creates or opens a project
            try:
                while not b.dead:
                    wait = _next_allowed(b) - _t.monotonic()
                    if wait > 0:
                        b.wake.wait(min(wait, 1.0))
                        b.wake.clear()
                        continue
                    try:
                        if S._store() is not s:
                            return               # a project switch: never build the old one
                    except S.ProjectGone:
                        return                   # cg277: the project is gone: ends quietly
                    with lastgood._G:            # own writes before this point are in `cur`
                        own_seen, b.own = b.own, False
                    cur = _sig(s)
                    with _LOCK:
                        h = getattr(s, "_conflicts_index", None)
                    if h is not None and h[0] == cur:
                        if _done():              # level (the worker's saved one, or ours)
                            return
                        continue
                    saved = _versioned(_derived.load(s, "conflicts_index", cur), s)
                    if saved is not None:
                        with _LOCK:
                            s._conflicts_index = (cur, saved)
                        if _done():
                            return
                        continue
                    if not own_seen:
                        if _done():              # nothing of ours is waiting: the worker's turn
                            return
                        continue
                    t0 = _t.monotonic()

                    def _once(cur=cur):
                        c2 = _sig(s)
                        with _LOCK:
                            h2 = getattr(s, "_conflicts_index", None)
                            if h2 is not None and h2[0] == c2:
                                return h2[1]
                        return _build_base(S, s, c2)
                    try:
                        lastgood.flight(s, "conflicts_index", _once)
                    except Exception:  # noqa: BLE001 - the next read starts a new one
                        return
                    finally:
                        b.t_start = t0
                        b.t_end = _t.monotonic()
                        b.last_dur = b.t_end - t0
                        b.builds += 1
                    try:                         # one line per build: how long, and the next start
                        nxt = max(0.0, _next_allowed(b) - _t.monotonic())
                        enginelog.event("recompute", name="conflicts-base",
                                        seconds=round(b.last_dur, 2), reason="behind",
                                        next_in_s=round(nxt, 1),
                                        next_at=datetime.fromtimestamp(
                                            _t.time() + nxt, timezone.utc).isoformat(
                                            timespec="seconds"))
                    except Exception:  # noqa: BLE001
                        pass
            finally:
                with lastgood._G:
                    if b.thread is me():
                        b.thread = None
        t = threading.Thread(target=loop, name="cg-conflicts-rebuild", daemon=True)
        b.thread = t
    t.start()


def _display_base(S, s, sig, hit) -> Dict[str, Any]:
    """The newest base there is for a Conflicts screen (cg163): never built here."""
    from .. import derived as _derived
    best = hit if hit is not None and _rewrites_ok(s, hit[0], sig) and _tables_ok(s, hit[1]) \
        else None
    saved = _derived.load_any(s, "conflicts_index")
    if saved is not None and _versioned(saved[1], s) is not None and _rewrites_ok(s, saved[0], sig) \
            and (best is None or tuple(saved[0]) > tuple(best[0])):
        best = (tuple(saved[0]), _versioned(saved[1], s))
        with _LOCK:
            try:
                s._conflicts_index = best
            except Exception:  # noqa: BLE001
                pass
    if best is None:
        if _derived.too_large(S, "conflicts_index"):
            raise TooLarge()
        rebuild_behind(S, s, own=True)
        raise Building()
    if best[0] != sig:
        if _derived.external_only(s, "conflicts_index"):
            # only the workers wrote since: theirs to rebuild (cg29/cg31), asked at most every
            # REQUEST_EVERY; this process builds nothing
            try:
                _derived.request(S, "conflicts_index")
            except Exception:  # noqa: BLE001
                pass
        else:
            rebuild_behind(S, s, own=True)
    _DISPLAY_AS_OF.set(best[0])
    return best[1]


def enabled() -> bool:
    """Is the Conflicts feature on in this program? The packaged app sets `CG_CONFLICTS=off` (desktop/sidecar.py)
    while its screens hide the feature: then nothing builds the index behind a read, an import or a search - on a
    project of 1,500 documents that was minutes of a whole processor core, beside the searches. Asked by the
    callers that only decorate something else (a search, an import, the Briefing, health, what changed); a direct
    request for conflicts (the tool, the route) never asks, and builds and answers as always."""
    return (os.getenv("CG_CONFLICTS") or "").strip().lower() not in ("0", "off", "false", "no")


def display_as_of():
    """The log signature of the base the last `display()` read used (None: exact)."""
    return _DISPLAY_AS_OF.get()


def index(S, allow_stale: bool = False) -> Optional[Dict[str, Any]]:
    """{conflicts: [...], by_id: {...}} — every finding with its verdict, materiality, sides and
    (if any) the resolution in force.

    cg29 — THE INDEX READS EVERY DOCUMENT (~35 s on a 280-document memory), and every write moves
    its key. So, in the desktop engine (`derived.stale_reads_ok`):
      * whoever builds it also SAVES it beside the memory (`conflicts_index.cache`, machine-local,
        keyed by the log signature), and a process whose key matches the saved one loads it — the
        extract worker builds it once per batch, the app's engine just reads it;
      * a READ that only decorates something else (`allow_stale` — search passages' `disputed` /
        `superseded`) never builds it on the request: it takes the newest index there is when
        only OTHER processes wrote since (the worker extracting), asks the worker for a fresh one,
        and decorates nothing when there is none yet (None).

    cg31 — RESOLUTIONS ARE AN OVERLAY. The expensive part (the findings: mined claims, verdicts,
    materiality) is the BASE; which of them a person resolved is read fresh on EVERY call from the
    log's `conflict_resolved` events (one indexed query) and laid over it (`_overlay`). So a
    person's resolution or undo shows at once, and never rebuilds the base on the request — it took
    30–90 s on a 5,000-entity memory ("the resolution just freezes"). A resolution that cannot
    change any finding (everything but `pick` / `source_outdated`, which move a source's
    reliability) carries the base forward to the new log signature EXACTLY (`_carry_forward`); the
    other two are exact outside the desktop engine (the next read rebuilds, as before) and, in it,
    refresh in the worker while the overlay already shows the decision."""
    base = _base(S, allow_stale)
    if base is None:
        return None
    return _overlay(S._store(), base)


# the shape of a saved index: one saved by an older engine (no classification) is rebuilt
INDEX_VERSION = "k1.18"  # 3 Dec 2026: the pair miner is bounded (oversized groups, pairs per build)


def _tables_ok(s, base) -> bool:
    """cg168c: was `base` built with the table matching now in force (a project setting)? A base
    built under the other value is not valid: its findings include (or lack) every table finding."""
    from . import tables_setting
    try:
        return bool(base.get("tables", True)) == tables_setting.effective(s)
    except Exception:  # noqa: BLE001 - nothing readable: leave the base as it is
        return True


def _versioned(saved, s=None):
    got = _versioned_any(saved, s)
    if got is not None and s is not None and not _tables_ok(s, got):
        return None
    return got


def _versioned_any(saved, s=None):
    if isinstance(saved, LazyBase):
        return saved if saved.get("version") == INDEX_VERSION else None
    if not (isinstance(saved, dict) and saved.get("version") == INDEX_VERSION):
        return None
    if isinstance(saved.get("split"), dict):          # cg168: a saved base in two files
        w = saved.get("_lazy")
        if w is None:
            try:
                w = saved["_lazy"] = LazyBase(saved)
            except Exception:  # noqa: BLE001
                return None
        if s is not None:
            w.bind(s)
        return w
    return saved


# ── cg168: the saved base in two files ────────────────────────────────────────────────────────
# The Briefing and the Conflicts page read the findings a person may have to look at: a genuine
# disagreement (verdict "conflict") the classification did not explain itself. Everything else
# (agreements, different scope / period, superseded, and the explained disagreements, thousands
# on a large project, each with its full quotes) goes to a second file, read only when a screen
# asks for it (a listing with counts, a document's consistency, health, the agent tools). The
# first file also carries what those screens need of the rest: the count of explained ones per
# entity. `base["conflicts"]` / `base["by_id"]` still work on a loaded base: the first touch reads
# the second file and merges (same findings, same order as the one-file base).

EXPLAINED = "conflicts_explained"


def _is_primary(c: Dict[str, Any]) -> bool:
    return c.get("verdict") == "conflict" and c.get("status") != "auto"


class LazyBase(dict):
    """A loaded split base. `.primary` is always there; `["conflicts"]` and `["by_id"]` read the
    second file once and stay."""

    def __init__(self, raw: Dict[str, Any]):
        super().__init__({"version": raw["version"], "tables": bool(raw.get("tables", True))})
        self.raw = raw
        self.primary: List[Dict[str, Any]] = raw["conflicts"]
        self.meta: Dict[str, Any] = raw["split"]
        self.store = None
        self._full: Optional[List[Dict[str, Any]]] = None
        self._by: Optional[Dict[str, Any]] = None
        self._lock = threading.Lock()

    def bind(self, s) -> "LazyBase":
        self.store = s
        return self

    def saved_form(self) -> Dict[str, Any]:
        return {"version": self.raw["version"], "tables": self["tables"],
                "conflicts": self.primary, "split": self.meta}

    def second_ids(self):
        """The ids of the findings in the second file (None: a base saved without them, so any
        unknown id may be there)."""
        ids = self.__dict__.get("_second_ids", 0)
        if ids == 0:
            raw = self.meta.get("ids")
            ids = self._second_ids = frozenset(raw) if raw is not None else None
        return ids

    def secondary(self) -> List[Dict[str, Any]]:
        from .. import derived as _derived
        s = self.store
        if s is None:
            return []
        got = _derived.load_any(s, f"{EXPLAINED}_{self.meta.get('token')}")
        if got is None:
            import logging
            logging.getLogger("canongraph").warning(
                "conflicts: the explained findings file is missing; the next rebuild writes it")
            return []
        return got[1].get("conflicts") or []

    def full(self) -> List[Dict[str, Any]]:
        with self._lock:
            if self._full is None:
                merged = list(self.primary) + list(self.secondary())
                merged.sort(key=lambda c: (-c["materiality"], c["id"]))
                self._full = merged
            return self._full

    def __getitem__(self, k):
        if k == "conflicts":
            return self.full()
        if k == "by_id":
            full = self.full()
            with self._lock:
                if self._by is None:
                    self._by = {c["id"]: c for c in full}
                return self._by
        return super().__getitem__(k)

    def get(self, k, d=None):
        try:
            return self[k]
        except KeyError:
            return d

    def __contains__(self, k):
        return k in ("conflicts", "by_id") or super().__contains__(k)

    def loaded(self) -> bool:
        return self._full is not None

    def __bool__(self) -> bool:             # a dict with no stored keys is falsy; this is a base
        return True

    def __len__(self) -> int:
        return len(self.primary)


def _save_base(s, sig, out) -> Optional["LazyBase"]:
    """Save `out`: as two files when it has explained findings (second file first: the first file
    is what makes the pair readable). Returns the base to hold in memory instead of `out` (only
    the first file's findings; the rest reads back on demand), or None when `out` stays as it is
    (nothing to split, or nothing saved)."""
    from .. import derived as _derived
    import secrets
    if isinstance(out, LazyBase):
        _derived.save(s, "conflicts_index", sig, out.saved_form())
        return None
    if (os.getenv("CG_CONFLICTS_SPLIT") or "on").strip().lower() in ("0", "off", "false", "no"):
        _derived.save(s, "conflicts_index", sig, out)       # one file, as before cg168
        return None
    prim = [c for c in out["conflicts"] if _is_primary(c)]
    rest = [c for c in out["conflicts"] if not _is_primary(c)]
    if not rest:
        _derived.save(s, "conflicts_index", sig, out)
        return None
    token = secrets.token_hex(6)
    if not _derived.save(s, f"{EXPLAINED}_{token}", sig, {"conflicts": rest}):
        return None
    auto: Dict[str, int] = {}
    held: Dict[str, Dict[str, Any]] = {}
    for c in rest:
        k = str(c.get("entity_id") or "")
        h = held.setdefault(k, {})
        if c.get("verdict") == "conflict":            # status auto
            auto[k] = auto.get(k, 0) + 1
            kl = c.get("klass") or "genuine"
            h.setdefault("cls", {})[kl] = h.get("cls", {}).get(kl, 0) + 1
        else:
            h.setdefault("v", {})[c["verdict"]] = h.get("v", {}).get(c["verdict"], 0) + 1
        if is_update(c) and c.get("status") == "open":
            h["upd"] = h.get("upd", 0) + 1
    # cg168c: the ids of the findings kept in the second file (ids only): `_overlay` reads that
    # file only when a stored decision names one of them; `held` is what the listing counts of
    # them per entity (verdicts, auto-resolved classes, open updates), so that screen needs no
    # second file either
    raw = {"version": out["version"], "tables": out.get("tables", True), "conflicts": prim,
           "split": {"token": token, "n": len(rest), "auto": auto,
                     "ids": [c["id"] for c in rest], "held": held}}
    if not _derived.save(s, "conflicts_index", sig, raw):
        return None
    _prune_explained(s, keep=token)
    return LazyBase(raw).bind(s)


def _explained_files(s) -> List[str]:
    from .. import derived as _derived
    d = _derived._dir(s)
    if not d or not os.path.isdir(d):
        return []
    return [os.path.join(d, f) for f in os.listdir(d)
            if f.startswith(EXPLAINED + "_") and f.endswith(".json")]


def _prune_explained(s, keep: Optional[str] = None, all_: bool = False) -> None:
    """Remove second files: all of them (a redaction), or all but `keep` and the newest other
    one (a process still holding the previous base can read it)."""
    files = _explained_files(s)
    if all_:
        # cg168b: and a write that never finished (a crash between writing and renaming leaves
        # `<name>.json.<pid>.<thread>.tmp`, the findings' quotes in full) of either file
        from .. import derived as _derived
        d = _derived._dir(s)
        try:
            files += [os.path.join(d, f) for f in os.listdir(d) if f.endswith(".tmp") and
                      f.startswith((EXPLAINED + "_", "conflicts_index.json."))] if d else []
        except OSError:
            pass
        drop = files
    else:
        def _mtime(f):                   # another process may remove one meanwhile
            try:
                return os.stat(f).st_mtime_ns
            except OSError:
                return 0
        files.sort(key=_mtime, reverse=True)
        drop = [f for f in files if keep is None or not os.path.basename(f).startswith(
            f"{EXPLAINED}_{keep}")][1:]
    for f in drop:
        try:
            os.remove(f)
        except OSError:
            pass


def open_counts(idx, about) -> Dict[str, Any]:
    """The health panel's conflict counts of an overlaid index: open ones by verdict, the
    auto-resolved, both by class, and the open genuine ones about mentions. A split base answers
    from the first file and its per-entity counts of the second when no decision names a finding
    of the second (cg168c); the result is the same either way."""
    import collections
    first = getattr(idx, "first", None)
    held = idx.base.meta.get("held") if first is not None and not idx.base.loaded() else None
    rows = first if held is not None else (idx.get("conflicts") or [])
    open_ = [c for c in rows if c.get("status") == "open"]
    ment = [c for c in open_ if about(c)]
    open_ = [c for c in open_ if not about(c)]          # D2 / I1: as the default list
    auto = [c for c in rows if c.get("status") == "auto" and not about(c)]
    by_verdict = collections.Counter(c.get("verdict") for c in open_)
    by_class = collections.Counter(c.get("klass") or "genuine" for c in open_ + auto
                                   if c.get("verdict") == "conflict")
    n_auto = len(auto)
    for k, h in (held or {}).items():
        if about({"entity_id": k}):
            continue
        for v, n in (h.get("v") or {}).items():
            by_verdict[v] += n
        for kl, n in (h.get("cls") or {}).items():
            by_class[kl] += n
            n_auto += n
    return {"open": sum(1 for c in open_ if c.get("verdict") == "conflict"),
            "by_verdict": dict(by_verdict),
            # K1: disagreements the classification resolved by itself, by class
            "auto_resolved": n_auto, "by_class": dict(by_class),
            "about_mentions": sum(1 for c in ment if c.get("verdict") == "conflict")}


def conflict_view(idx) -> "tuple":
    """(findings with verdict "conflict" that no rule explained, {entity_id: count of the
    explained ones}) of an overlaid index, without reading the second file when it is split."""
    v = getattr(idx, "view", None)
    if v is not None:
        return v
    rows, auto = [], {}
    for c in idx["conflicts"]:
        if c.get("verdict") != "conflict":
            continue
        if c.get("status") == "auto":
            k = str(c.get("entity_id") or "")
            auto[k] = auto.get(k, 0) + 1
        else:
            rows.append(c)
    return rows, auto


def _usable_stale(s, sig, hit) -> Optional[Dict[str, Any]]:
    """cg163c: an older base a stale-tolerant read may take - the one in memory, else the saved
    one - only when no rewrite but this process's recorded undos happened since it was built
    (`_rewrites_ok`). A build that read the log before a redaction and finished after it is keyed
    on the pre-redaction signature, so no path serves it."""
    from .. import derived as _derived
    if hit is not None and _rewrites_ok(s, hit[0], sig) and _tables_ok(s, hit[1]):
        return hit[1]
    got = _derived.load_any(s, "conflicts_index")
    if got is None or _versioned(got[1], s) is None or not _rewrites_ok(s, got[0], sig):
        return None
    # `load` (not `load_any`) marks the index taken, as these paths always did
    return _versioned(_derived.load(s, "conflicts_index", got[0]), s)


def _base(S, allow_stale: bool = False) -> Optional[Dict[str, Any]]:
    from .. import derived as _derived
    s = S._store()
    from .. import forgetting
    forgetting.notice(S, s)               # cg169: another process restored or forgot
    sig = _sig(s)
    with _LOCK:
        hit = getattr(s, "_conflicts_index", None)
        if hit is not None and hit[0] == sig and _tables_ok(s, hit[1]):
            return hit[1]
    saved = _versioned(_derived.load(s, "conflicts_index", sig), s)
    if saved is not None:
        with _LOCK:
            try:
                s._conflicts_index = (sig, saved)
            except Exception:  # noqa: BLE001
                pass
        return saved
    if _DISPLAY.get() and _derived.stale_reads_ok():
        return _display_base(S, s, sig, hit)
    if _ANY_STALE.get():
        stale = _usable_stale(s, sig, hit)
        if stale is not None:
            try:
                _derived.request(S, "conflicts_index")
            except Exception:  # noqa: BLE001 - no worker here: the next plain read rebuilds
                pass
            return stale
    if allow_stale and _derived.stale_reads_ok():
        stale = None
        if _derived.external_only(s, "conflicts_index"):
            stale = _usable_stale(s, sig, hit)
        _derived.request(S, "conflicts_index")
        return stale
    if allow_stale and _derived.background_ok():
        # an agent's MCP server: decorate from the newest index there is (none: decorate nothing)
        # and rebuild behind the reply, never on it
        stale = _usable_stale(s, sig, hit)
        _derived.build_in_background(S, "conflicts_index")
        return stale
    # cg156: one build at a time; requests that missed the index together share it
    from .. import lastgood

    def _once():
        cur = _sig(s)
        with _LOCK:
            h = getattr(s, "_conflicts_index", None)
            if h is not None and h[0] == cur and _tables_ok(s, h[1]):
                return h[1]
            # cg163c: this caller waited behind a build that read the log exactly as it was when
            # the caller arrived (`sig`); only appends came since (no rewrite). That base is what
            # an exact read at arrival would have built - take it, never a second whole build.
            if h is not None and tuple(h[0]) == tuple(sig) and _same_rewrites(sig, cur) \
                    and _tables_ok(s, h[1]):
                return h[1]
        return _build_base(S, s, cur)
    return lastgood.flight(s, "conflicts_index", _once)


def _build_base(S, s, sig) -> Dict[str, Any]:
    from .. import derived as _derived
    from . import authority as AU, claims as C, detect as D, records as RC, reliability as R, \
        text as TX
    rel = R.from_store(s)
    corpus = C.Corpus(S, s)
    from . import tables_setting
    on = tables_setting.effective(s)     # fixed for this build and recorded in what it saves
    corpus._tables = on
    # Graph 2.0 K1: every finding is CLASSIFIED (conflicts/classify.py) from its two dates and the
    # memory's source authority; only a genuine contradiction stays open for a person
    try:
        topo = S._topo()
    except Exception:  # noqa: BLE001
        topo = None
    st = AU.setting(s, topo)
    info = AU.DocInfo(s, corpus.docs)
    corpus._k1 = (info, st)
    found = D.compare_all(C.all_claims(S, corpus), corpus, rel)
    try:                                 # cg196: what the bounds left out is said, never silent
        if any(D.CAPPED.values()):
            from .. import enginelog
            enginelog.event("conflicts_capped", **D.CAPPED)
    except Exception:  # noqa: BLE001
        pass
    found += D.relations(S, corpus, rel)
    found += TX.recorded(S, corpus, rel)
    try:                                 # what a model read and quoted on both sides (reading.py)
        from .. import reading as _reading
        found += _reading.findings(S, corpus, rel)
    except Exception:  # noqa: BLE001 - the compared conflicts stand without it
        pass
    # Row-level findings (the same row of a table stating two values) are table matching too: with
    # the project's table matching off (the default since 2 Dec 2026) they are not produced. On
    # the real project 135 of 156 candidates were of this kind after cell matching alone went off.
    if records_enabled() and C.tables_enabled(s):
        found += RC.findings(S, s, corpus, rel, info, st)
    try:
        _read_replacements(S, found)
    except Exception:  # noqa: BLE001 - the classification stands without it
        pass
    try:                                 # a document's own defined term is not one shared thing
        from . import classify as _classify
        _classify.relative_name_pass(found)
    except Exception:  # noqa: BLE001 - the classification stands without it
        pass
    for c in found:
        c["status"] = base_status(c)
    _attach_advice(s, found)
    found.sort(key=lambda c: (-c["materiality"], c["id"]))
    out = {"conflicts": found, "by_id": {c["id"]: c for c in found}, "version": INDEX_VERSION,
           "tables": on}
    # A redaction (any rewrite that is not this process's own undo) while this build ran: what it
    # read may quote the removed document. `forget` already dropped the older index; this one
    # must not put those words back in memory or on disk. Checked before the save and again
    # after it (a redaction between the two is caught by the second look); the signature is read
    # outside _LOCK (a redaction holds the store lock when it takes _LOCK in `forget`).
    def _rewritten() -> bool:
        try:
            if sig is None or len(sig) <= 2:
                return False
            return not _rewrites_ok(s, sig, s.log_signature())
        except Exception:  # noqa: BLE001 - a store without signatures: nothing to compare
            return False
    if _rewritten():
        return out
    with _LOCK:
        try:
            s._conflicts_index = (sig, out)
        except Exception:  # noqa: BLE001
            pass
        lazy = _save_base(s, sig, out)
        if lazy is not None:               # hold the first file's findings only
            out = lazy
            try:
                s._conflicts_index = (sig, out)
            except Exception:  # noqa: BLE001
                pass
    if _rewritten():
        with _LOCK:
            hit = s.__dict__.get("_conflicts_index")
            if hit is not None and hit[1] is out:
                s.__dict__.pop("_conflicts_index", None)
                p = _derived._path(s, "conflicts_index")
                got = _derived.load_any(s, "conflicts_index")
                if p and got is not None and tuple(got[0]) == tuple(sig):
                    try:
                        os.remove(p)
                    except FileNotFoundError:
                        pass
                    _prune_explained(s, all_=True)
        return out
    try:                                 # cg161: the briefing follows a new index (desktop only)
        from ..briefing import view as _briefing
        _briefing.index_built(S)
    except Exception:  # noqa: BLE001 - the briefing's next read notices the new index anyway
        pass
    return out


def forget(S) -> None:
    """cg161c: a document was redacted. The conflicts index (in memory and saved beside the
    project, at any log position) quotes what it said: drop both in the redaction's own step, and
    ask for a rebuild without it (stale servers would otherwise keep reading the old one)."""
    from .. import derived as _derived
    s = S._store()
    with _LOCK:
        try:
            s.__dict__.pop("_conflicts_index", None)
        except Exception:  # noqa: BLE001
            pass
        p = _derived._path(s, "conflicts_index")
        if p:
            try:
                os.remove(p)
            except FileNotFoundError:
                pass
        _prune_explained(s, all_=True)
        try:
            from . import claims as _claims
            _claims.forget_claims_cache(s)
        except Exception:  # noqa: BLE001
            pass
    try:
        _derived.request(S, "conflicts_index")
    except Exception:  # noqa: BLE001 - no worker here: the next read rebuilds
        pass


def _read_replacements(S, found: List[Dict[str, Any]]) -> None:
    """A genuine figure disagreement is history, not a contradiction, when a model read (and
    quoted) the newer document as replacing the PASSAGE the older figure sits in: the replacing
    side is current (reading.py). Replacements are usually partial, so a figure elsewhere in the
    older document stays open."""
    from .. import reading as _reading
    if not _reading.replaced(S):
        return
    for c in found:
        if c.get("verdict") != "conflict" or c.get("auto") or c.get("klass", "genuine") != "genuine" \
                or c.get("detector") == "reading":
            continue
        sides = c.get("sides") or []
        if len(sides) != 2:
            continue
        for cur in (1, 0):
            old, new = sides[1 - cur], sides[cur]
            od, nd = str(old.get("doc_id") or ""), str(new.get("doc_id") or "")
            if od != nd and _reading.replaced_near(S, od, old.get("char_start"), old.get("char_end"), nd):
                c.update(klass="superseded", auto=True, current=cur, klass_code="read",
                         klass_reason=f"{nd} changes this part of {od} (read and quoted from both)")
                break


_RES_KEYS = ("resolution", "pick", "outdated", "scopes", "actor", "at", "event_id", "note")


def records_enabled() -> bool:
    """K1: record-level (observation slot) disagreements in the index. `CG_RECORD_CONFLICTS=off`
    leaves them to the query tool alone, as before."""
    import os
    return (os.getenv("CG_RECORD_CONFLICTS") or "on").strip().lower() not in ("0", "off", "false",
                                                                           "no")


def base_status(c: Dict) -> str:
    """K1: a disagreement the classification resolved by itself (`auto`: superseded, restated,
    different basis / period, resolved by authority) is `auto` — shown under Auto-resolved with
    its reason, out of every queue and count; a genuine one is `open`."""
    return "auto" if c.get("verdict") == "conflict" and c.get("auto") else "open"


def _resolutions(s) -> Dict[str, Dict]:
    """{conflict_id: the latest `conflict_resolved` payload (+ event_id)} — read straight off the
    log by kind (indexed: `event_log_kind_pid_idx`), never through the whole decoded log."""
    rows = None
    q = getattr(s, "query", None)
    if q is not None:
        try:
            rows = q("SELECT event_id, payload FROM event_log WHERE kind='conflict_resolved' "
                     "ORDER BY event_id")
        except Exception:  # noqa: BLE001 — a store without a SQL surface reads the events
            rows = None
    if rows is None:
        rows = [{"event_id": e["event_id"], "payload": e["payload"]} for e in s.read_events()
                if e["kind"] == "conflict_resolved"]
    out: Dict[str, Dict] = {}
    import json
    for r in rows:
        p = r["payload"]
        if isinstance(p, str):
            p = json.loads(p)
        out[p["conflict_id"]] = {**p, "event_id": r["event_id"]}
    return out


def _overlay_list(conflicts, res):
    """`conflicts` with every finding's `status` / `resolution` as the resolutions `res` say."""
    from .display import ensure
    out = []
    for c in conflicts:
        c = ensure(c)
        r = res.get(c["id"])
        # a person's decision wins over the classification: a resolution resolves; `reopen`
        # (K1) sends an auto-resolved disagreement back to the person
        if r is None:
            status = base_status(c)
        elif r.get("resolution") == "reopen":
            status = "open"
        else:
            status = "resolved"
        stale = _stale_decision(c, r) if status == "resolved" else None
        if stale is not None:
            # K1 fix round: the decision covered the values it was made on; a later, materially
            # different value from a new document is nobody's decision yet — back to the person
            c2 = {k: v for k, v in c.items() if k not in ("resolution", "current")}
            c2.update(status="open", klass="genuine", auto=False, klass_code="redecide",
                      klass_reason=stale["reason"], reopened_after=stale["decision"])
            out.append(c2)
            continue
        want = {k: r.get(k) for k in _RES_KEYS} if r else None
        if c.get("status") == status and c.get("resolution") == want:
            out.append(c)
            continue
        c2 = {k: v for k, v in c.items() if k != "resolution"}
        c2["status"] = status
        if want is not None:
            c2["resolution"] = want
        out.append(c2)
    return out


class OverlaidSplit(dict):
    """The overlay of a LazyBase: `.view` (the findings a person may have to look at, and the
    explained count per entity) needs the first file only; `["conflicts"]` / `["by_id"]` read the
    second file once (cg168)."""

    def __init__(self, base: "LazyBase", res, rows, auto, first=None):
        super().__init__()
        self.base, self.res, self.view = base, res, (rows, auto)
        # cg168c: every finding of the first file as the decisions say, when no decision names a
        # second-file finding (so the second file holds exactly what the base said)
        self.first = first
        self._full = None
        self._by = None
        self._lock = threading.Lock()

    def _all(self):
        with self._lock:
            if self._full is None:
                self._full = _overlay_list(self.base["conflicts"], self.res)
            return self._full

    def __getitem__(self, k):
        if k == "conflicts":
            return self._all()
        if k == "by_id":
            full = self._all()
            with self._lock:
                if self._by is None:
                    self._by = {c["id"]: c for c in full}
                return self._by
        raise KeyError(k)

    def get(self, k, d=None):
        try:
            return self[k]
        except KeyError:
            return d

    def __contains__(self, k):
        return k in ("conflicts", "by_id")

    def __bool__(self) -> bool:
        return True

    def by_id_view(self) -> Dict[str, Any]:
        """by_id of the first-file findings (for the screens that need no second file)."""
        with self._lock:
            b = self.__dict__.get("_by_view")
            if b is None:
                b = self._by_view = {c["id"]: c for c in self.view[0]}
            return b


def _overlay(s, base: Dict[str, Any]) -> Dict[str, Any]:
    """`base` with every finding's `status` / `resolution` as the log says NOW. Findings whose
    status did not change are the base's own objects; the result is memoized per (base,
    resolutions), so repeated reads return the same object."""
    res = _resolutions(s)
    key = (id(base), tuple(sorted((k, v["event_id"]) for k, v in res.items())))
    with _LOCK:
        hit = getattr(s, "_conflicts_overlay", None)
        if hit is not None and hit[0] == key and hit[1] is base:
            return hit[2]
    if isinstance(base, LazyBase):
        known = {c["id"] for c in base.primary}
        second = base.second_ids()
        # cg168c: a decision naming an id in neither file (the finding has gone: a changed
        # document, tables switched off) has nothing to attach to and costs nothing; only one
        # naming a second-file finding needs that file
        if all(i in known or (second is not None and i not in second) for i in res):
            rows = _overlay_list(base.primary, res)
            rows = [c for c in rows if c.get("status") != "auto"]
            auto = dict(base.meta.get("auto") or {})
            out = OverlaidSplit(base, res, rows, auto,
                                first=rows if "held" in base.meta else None)
        else:
            # a decision on a finding the second file holds (a person reopened an explained
            # one): read the second file, as the one-file base always did
            out = OverlaidSplit(base, res, *conflict_view({"conflicts": _overlay_list(
                base["conflicts"], res)}))
    else:
        conflicts = _overlay_list(base["conflicts"], res)
        out = {"conflicts": conflicts, "by_id": {c["id"]: c for c in conflicts}}
    with _LOCK:
        try:
            s._conflicts_overlay = (key, base, out)
        except Exception:  # noqa: BLE001
            pass
    return out


def _stale_decision(c: Dict[str, Any], r: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A person's decision on a RECORD slot that a later value outside it makes stale: {reason,
    decision} — or None (every other finding keys its decision by its claims, so a new claim is
    a new finding)."""
    if c.get("detector") != "record":
        return None
    from . import records as RC
    new = RC.new_values(r, c.get("values") or [], float(c.get("material_gap") or 0.05))
    if not new:
        return None
    v = new[0]
    return {"reason": (f"{r.get('actor') or 'a person'} decided this slot on "
                       f"{str(r.get('at') or '')[:10] or 'an earlier date'}, before "
                       f"{v.get('document') or 'a new document'} gave {v['value']:g} — a value "
                       "that differs by more than the material gap from every value decided"),
            "decision": {"actor": r.get("actor"), "at": r.get("at"),
                         "event_id": r.get("event_id"), "new_obs_id": v.get("obs_id"),
                         "new_document": v.get("document")}}


_MOVES_RELIABILITY = ("pick", "source_outdated")
# cg31: the views a resolution that writes no fact leaves unchanged — the graph, the review queue,
# the autonomy Context (it reads resolutions only for reliability), the activity feed (conflict
# events are not activity), the Library, the schema. Kept readable as of before (derived.py).
_UNMOVED = ("conflicts_index", "viewdata", "autonomy_context", "read:proposals",
            "read:activity", "read:documents", "read:schema", "read:topology")
_UNMOVED_BY_RELIABILITY = ("viewdata", "read:documents", "read:schema", "read:topology")


def _carry_forward(S, s, pre, removed: int = 0, appended_kinds=("conflict_resolved",),
                   count: int = 1) -> bool:
    """After THIS process wrote only resolution events (`count` appended of `appended_kinds`,
    `removed` purged) and nothing else touched the log, re-key the base built at `pre` to the new
    signature — exact: a resolution that does not move reliability changes no finding. Also keeps
    the stale-read bookkeeping as if this process had not written (`derived.keep_external`)."""
    from .. import derived as _derived
    post = _sig(s)
    ok = (post[1] == pre[1] + count - removed and len(post) == len(pre)
          and (len(post) < 3 or post[2] == pre[2] + removed))
    if ok:
        try:
            got = s.query("SELECT kind FROM event_log WHERE event_id > ?", (pre[0],))
            ok = len(got) == count and all(r["kind"] in appended_kinds for r in got)
        except Exception:  # noqa: BLE001
            ok = False
    with _LOCK:
        hit = getattr(s, "_conflicts_index", None)
        if ok and hit is not None and hit[0] == pre and _tables_ok(s, hit[1]):
            try:
                s._conflicts_index = (post, hit[1])
            except Exception:  # noqa: BLE001
                return False
            base = hit[1]
        else:
            base = None
    if base is not None:
        _derived.save_async(s, "conflicts_index", post,
                            base.saved_form() if isinstance(base, LazyBase) else base)
    return base is not None


def _attach_advice(s, found) -> None:
    """The local model's ADVICE on a side that is a pending proposal (conductor/adjudicate)."""
    pids = {sd["proposal_id"] for c in found for sd in c["sides"] if sd.get("proposal_id")}
    if not pids or not hasattr(s, "proposal_advice"):
        return
    try:
        adv = s.proposal_advice(pids)
    except Exception:  # noqa: BLE001
        return
    for c in found:
        for sd in c["sides"]:
            a = adv.get(sd.get("proposal_id")) if sd.get("proposal_id") else None
            if a:
                last = a[-1] if isinstance(a, list) else a
                c["advice"] = {k: last.get(k) for k in ("verdict", "note", "model")
                               if isinstance(last, dict)}


def about_mention(S):
    """Graph 2.0 D2 (canongraph/spine.py), FIX ROUND 1 I1: a predicate over conflicts — is this
    one about a MENTION (an entity the spine does not admit as a node)? Such a conflict is out of
    the default list AND of every count (queues, health, the curator's batch); the Conflicts
    screen's "also show conflicts about mentions" filter (`mentions=True`) lists them with their
    own count. Admission off / no spine: nothing is about a mention."""
    try:
        from .. import spine
        # cg163: a Conflicts screen only filters by it; never the whole-fold update on its request
        A = spine.admission_for_display(S._store()) if _DISPLAY.get() else \
            spine.admission(S._store())
    except Exception:  # noqa: BLE001
        A = None
    if A is None or not A.active:
        return lambda c: False
    adm = A.admitted
    return lambda c: bool(c.get("entity_id")) and c["entity_id"] not in adm


def listing(S, entity: Optional[str] = None, type_: Optional[str] = None,
            verdict: Optional[str] = None, min_materiality: float = 0.0, limit: int = 50,
            status: str = "open", aspect: Optional[str] = None,
            collapse: bool = False, questions: bool = False,
            queue: Optional[str] = None, mentions: bool = False) -> Dict[str, Any]:
    """The Conflicts view. cg31: `aspect` narrows to one measure; `by_aspect` counts the measures
    of the rows the other filters kept (what "dismiss all of this kind" offers); `collapse`
    shows ONE row per near-duplicate cluster — the same entity, measure and two values stated by
    many copies of a document — carrying `similar` (how many more) and `similar_ids`, so one
    decision can resolve them all (`resolve_many`)."""
    idx = _read_index(S)
    about = about_mention(S)
    # cg168c: the open and resolved lists and every count come from the first file when no
    # decision names a finding of the second one
    src = idx
    first = getattr(idx, "first", None)
    if first is not None and verdict is None and status in ("open", "resolved") \
            and not idx.base.loaded():
        src = {"conflicts": first}
    rows = _filtered(S, src, entity, type_, verdict, min_materiality, status)
    n_mentions = sum(1 for c in rows if about(c))
    rows = _mention_view(rows, about, mentions)
    queue_counts = None
    if queue in ("person", "doubts"):
        rows, queue_counts = _by_queue(S, rows, queue)
    by_aspect: Dict[str, int] = {}
    for c in rows:
        by_aspect[c["aspect"]] = by_aspect.get(c["aspect"], 0) + 1
    if aspect:
        rows = [c for c in rows if c["aspect"] == aspect]
    total = len(rows)
    clusters = None
    if collapse:
        reps: Dict[tuple, Dict] = {}
        order: List[tuple] = []
        for c in rows:                         # already most material first
            k = dup_key(c)
            if k not in reps:
                reps[k] = {**c, "similar": 0, "similar_ids": []}
                order.append(k)
            else:
                r = reps[k]
                r["similar"] += 1
                if len(r["similar_ids"]) < 1000:
                    r["similar_ids"].append(c["id"])
        rows = [reps[k] for k in order]
        clusters = len(rows)
    rows = rows[:max(1, int(limit))]
    groups: Dict[str, Dict] = {}
    for c in rows:
        g = groups.setdefault(c["entity_id"], {"entity_id": c["entity_id"],
                                               "entity": c.get("entity"), "conflicts": [],
                                               "max_materiality": 0.0})
        g["conflicts"].append(c)
        g["max_materiality"] = max(g["max_materiality"], c["materiality"])
    counts: Dict[str, int] = {}
    every = [c for c in src["conflicts"] if mentions or not about(c)]
    by_class: Dict[str, int] = {}
    n_auto = 0
    n_updates = 0
    if src is not idx:
        for k, h in (idx.base.meta.get("held") or {}).items():
            if not mentions and about({"entity_id": k}):
                continue
            for v, n in (h.get("v") or {}).items():
                counts[v] = counts.get(v, 0) + n
            for kl, n in (h.get("cls") or {}).items():
                by_class[kl] = by_class.get(kl, 0) + n
                n_auto += n
            n_updates += h.get("upd", 0)
    for c in every:
        if c.get("status") == "auto":
            n_auto += 1                       # K1: resolved by the classification, not a person's
        else:
            counts[c["verdict"]] = counts.get(c["verdict"], 0) + 1
        if c.get("verdict") == "conflict" and c.get("status") in ("open", "auto"):
            k = c.get("klass") or "genuine"
            by_class[k] = by_class.get(k, 0) + 1
    out = {"groups": sorted(groups.values(), key=lambda g: -g["max_materiality"]),
           "count": len(rows), "total": total, "by_verdict": counts,
           "by_aspect": dict(sorted(by_aspect.items(), key=lambda kv: (-kv[1], kv[0]))),
           "updates": n_updates + sum(1 for c in every if is_update(c) and c["status"] == "open"),
           "about_mentions": n_mentions, "mentions_shown": bool(mentions),
           "auto": n_auto, "by_class": by_class}
    if clusters is not None:
        out["clusters"] = clusters
    if queue_counts is not None:
        out["queues"] = queue_counts
    if questions:
        from . import questions as Q
        allrows = _mention_view(_filtered(S, src, entity, type_, verdict, min_materiality,
                                          status), about, mentions)
        if queue in ("person", "doubts"):
            allrows = _by_queue(S, allrows, queue)[0]
        if aspect:
            allrows = [c for c in allrows if c["aspect"] == aspect]
        qs = Q.build([c for c in allrows if c["status"] == "open"] if status != "resolved"
                     else allrows)
        out["questions"] = qs[:max(1, int(limit))]
        out["question_total"] = len(qs)
    return out


def _mention_view(rows: List[Dict], about, mentions: bool) -> List[Dict]:
    """The default view drops conflicts about mentions; the filter keeps them, marked."""
    if not mentions:
        return [c for c in rows if not about(c)]
    return [{**c, "about_mention": True} if about(c) else c for c in rows]


def _by_queue(S, rows: List[Dict], queue: str):
    """cg34 (canongraph/curator/queues.py): the open conflicts of one queue — the PERSON's (the
    curator read them and held them: material, a person-confirmed side, unsure — each carrying the
    agent's recommendation) or the curator's DOUBTS. With the curator off, all are the person's."""
    from ..autonomy.logfold import cached
    from ..curator import queues as Q
    fold = cached(S._store())
    on = Q.enabled(S)
    held = Q.held_ids(fold)
    out, n = [], {"person": 0, "doubts": 0, "enabled": on}
    for c in rows:
        q = Q.route_conflict(c, held, on) if c.get("status") == "open" else "person"
        n[q] += 1
        if q != queue:
            continue
        rec = held.get(c["id"])
        if rec is not None:
            c = {**c, "agent_review": {k: rec.get(k) for k in (
                "decision", "reason", "resolution", "keep_value", "held", "actor", "confidence")}}
        out.append(c)
    return out, n


def _filtered(S, idx, entity, type_, verdict, min_materiality, status) -> List[Dict]:
    rows = idx["conflicts"]
    if status == "updates":
        # CG 2.7: the newer source's value replaced an older one by itself (docdates/recency.py)
        # — information with a one-click "Keep older" (resolve pick = the older side), not a
        # blocking conflict. Open = not reverted.
        rows = [c for c in rows if is_update(c) and c["status"] == "open"]
    elif verdict:
        rows = [c for c in rows if c["verdict"] == verdict]
    elif status in ("open", "auto"):
        # the default view: what needs a person — conflicts; the rest is available by verdict.
        # K1: `auto` lists the disagreements the classification resolved by itself
        rows = [c for c in rows if c["verdict"] == "conflict"]
    if status in ("open", "resolved", "auto") and status != "updates":
        rows = [c for c in rows if c["status"] == status]
    if entity:
        e = entity.casefold()
        rows = [c for c in rows if e in (str(c.get("entity") or "").casefold(), c["entity_id"])]
    if type_:
        types = {c["entity_id"]: None for c in rows}
        try:
            for r in S._store().entities_by_ids(list(types)):
                types[r["entity_id"]] = r.get("entity_type")
        except Exception:  # noqa: BLE001
            pass
        rows = [c for c in rows if types.get(c["entity_id"]) == type_ or c["aspect"] == type_]
    return [c for c in rows if c["materiality"] >= float(min_materiality or 0)]


def _norm_value(v) -> str:
    return " ".join(str(v or "").casefold().split())


def dup_key(c: Dict) -> tuple:
    """Near-duplicates: the same entity, measure and verdict, and the same two values (in either
    order) — one disagreement repeated by copies of a document."""
    return (c["entity_id"], c["aspect"], c["verdict"],
            tuple(sorted(_norm_value(sd.get("value")) for sd in c["sides"])))


def is_update(c: Dict) -> bool:
    """A newer-source change (the recency rule): the newer value is current by itself."""
    return c.get("verdict") == "change_over_time" and c.get("basis") == "newer_source" and \
        c.get("current") in (0, 1)


def updates(S, doc_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """Every open update (optionally only those a document takes part in), newest change first."""
    rows = [c for c in _read_index(S)["conflicts"] if is_update(c) and c["status"] == "open"]
    if doc_id:
        rows = [c for c in rows if any(sd.get("doc_id") == doc_id for sd in c["sides"])]
    return rows


def resolve(S, conflict_id: str, resolution: str, actor: str, pick: Optional[int] = None,
            outdated: Optional[int] = None, scopes: Optional[List] = None,
            note: Optional[str] = None, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Record a person's resolution (an event; undoable). `pick` of a GRAPH value also writes the
    kept value as the current one (a verified fact event, in the same append), so the dossier
    shows what the person chose. `extra` (cg32): fields recorded on the resolution beside the
    standard ones — an agent's review (`reviewer`, `activity`); never overrides a standard one."""
    if resolution not in RESOLUTIONS:
        raise ValueError(f"resolution must be one of {RESOLUTIONS}")
    # the finding as the person saw it (cg31: the view's own index — never a rebuild here)
    c = _decision_index(S)["by_id"].get(conflict_id)
    if c is None:
        raise ValueError(f"no conflict {conflict_id!r}")
    if resolution == "pick" and pick not in (0, 1):
        raise ValueError("'pick' needs the side kept: 0 or 1")
    if resolution == "reopen" and not c.get("auto"):
        raise ValueError("only a disagreement resolved automatically can be reopened")
    if resolution == "source_outdated" and outdated not in (0, 1):
        raise ValueError("'source_outdated' needs the outdated side: 0 or 1")
    payload = {"conflict_id": conflict_id, "resolution": resolution, "actor": actor,
               "at": datetime.now(timezone.utc).isoformat(),
               "sides": [{"doc_ids": [sd["doc_id"]] if sd.get("doc_id") else [],
                          "claim_id": sd["claim_id"], "value": sd["value"]}
                         for sd in c["sides"]],
               "entity_id": c["entity_id"], "aspect": c["aspect"], "verdict": c["verdict"]}
    _snapshot(payload, c)
    for k, v in (("pick", pick), ("outdated", outdated), ("scopes", scopes), ("note", note)):
        if v is not None:
            payload[k] = v
    for k, v in (extra or {}).items():
        payload.setdefault(k, v)
    events = []
    fact = _pick_fact(S, c, pick) if resolution == "pick" else None
    if fact:
        events.append(fact)
        payload["wrote_fact"] = True
    events.append({"kind": "conflict_resolved", "actor": actor, "payload": payload})
    s = S._store()
    from .. import derived as _derived
    keep = _derived.externals(s, _UNMOVED)
    with _deferred.section(S, s):
        pre = _sig(s)
        s.append_events(events)
        s.apply_incremental(floor=S._demote_floor())
        S._projector().project()
        if not fact:
            # nothing but the resolution was written: the graph snapshot is unchanged, and the
            # findings too unless the resolution moves a source's reliability
            _derived.keep_external(s, keep if resolution not in _MOVES_RELIABILITY else
                                   {k: v for k, v in keep.items()
                                    if k in _UNMOVED_BY_RELIABILITY})
            if resolution not in _MOVES_RELIABILITY:
                _carry_forward(S, s, pre)
    if fact or resolution in _MOVES_RELIABILITY:
        _derived.request(S, "conflicts_index", force=True)
    return {"conflict_id": conflict_id, "resolution": resolution, "wrote_fact": bool(fact)}


def _snapshot(payload: Dict[str, Any], c: Dict[str, Any]) -> None:
    """A record slot's decision records every live value it was made on (see `_stale_decision`)."""
    from . import records as RC
    snap = RC.decided_values(c)
    if snap is not None:
        payload["decided_values"] = snap


def _pick_fact(S, c: Dict, pick: int) -> Optional[Dict]:
    """The kept value as a verified fact, when the conflict is about a graph PROPERTY and the kept
    value is not already the entity's current one."""
    if c.get("detector") not in ("property", "table") or c["aspect"] in (None, ""):
        return None
    prop = c["aspect"]
    s = S._store()
    rows = s.entities_by_ids([c["entity_id"]])
    if not rows:
        return None
    e = rows[0]
    props = e.get("properties") or {}
    if isinstance(props, str):
        import json
        props = json.loads(props)
    if prop not in props:
        return None                      # a mined metric, not a graph property: record only
    kept = c["sides"][pick]["value"]
    from ..contradictions import values_agree
    if values_agree(props.get(prop), kept):
        return None
    return {"kind": "entity", "entity_type": e["entity_type"],
            "entity_key": props.get("name") or e.get("natural_key"), "verified": True,
            "payload": {"properties": {"name": props.get("name") or e.get("natural_key"),
                                       prop: kept}}}


def undo(S, conflict_id: str, actor: str) -> Dict[str, Any]:
    """Undo a resolution EXACTLY: purge its `conflict_resolved` event (and the fact a `pick`
    wrote) and append a `conflict_resolution_undone` marker; rebuild.

    cg31: a resolution that wrote no fact projected nothing, so purging it changes no projection —
    the full rebuild (36–51 s on a 5,000-entity memory) is skipped when the projections were
    current: the watermarks step over the marker (`skip_inert_marker`), which is exactly where a
    rebuild would have left them."""
    s = S._store()
    from .. import derived as _derived
    keep = _derived.externals(s, _UNMOVED)
    inert = False
    with _deferred.section(S, s):
        res = _resolution_events(s, conflict_id)
        if not res:
            raise ValueError(f"conflict {conflict_id!r} has no resolution to undo")
        last = res[-1]
        ids = [last["event_id"]]
        if last["payload"].get("wrote_fact"):
            prev = _event_by_id(s, last["event_id"] - 1)
            if prev and prev["kind"] == "entity":
                ids.append(prev["event_id"])
        pre = _sig(s)
        caught_up = _caught_up(s, pre)
        removed = s.purge_events(ids, "conflict_resolution_undone", {
            "conflict_id": conflict_id, "actor": actor,
            "at": datetime.now(timezone.utc).isoformat(),
            "resolution": last["payload"].get("resolution")})
        _record_undo_step(s, pre, _sig(s), removed)
        if len(ids) == 1 and caught_up:
            inert = _skip_marker(s, pre)
        if inert:
            _derived.keep_external(s, keep if not (last["payload"].get("resolution") in _MOVES_RELIABILITY) else
                                   {k: v for k, v in keep.items() if k in _UNMOVED_BY_RELIABILITY})
            if last["payload"].get("resolution") not in _MOVES_RELIABILITY:
                _carry_forward(S, s, pre, removed=1,
                               appended_kinds=("conflict_resolution_undone",))
    if not inert:
        _deferred.rebuild_or_defer(S, "conflict-undo")
    if last["payload"].get("resolution") in _MOVES_RELIABILITY:
        _derived.request(S, "conflicts_index", force=True)
    return {"conflict_id": conflict_id, "undone": len(ids)}


BATCH_MAX = 5000


def resolve_many(S, ids: Optional[List[str]], resolution: str, actor: str,
                 keep_value: Optional[str] = None, note: Optional[str] = None,
                 filter_: Optional[Dict[str, Any]] = None,
                 others: Optional[str] = None,
                 extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """cg31: ONE decision for many conflicts — a near-duplicate cluster (`ids`) or every open
    conflict of one kind (`filter_`: {verdict, aspect, entity}, what the view shows and counts
    before the person confirms). One `conflict_resolved` event per conflict, all in one append and
    all carrying `batch` (undone together by `undo_batch`). `pick` is by VALUE (`keep_value`): in
    each conflict the side stating it is kept; a conflict where neither side does is skipped.
    Never reachable from document content: a person's request through the gated route."""
    import uuid
    if resolution not in RESOLUTIONS:
        raise ValueError(f"resolution must be one of {RESOLUTIONS}")
    if resolution == "source_outdated":
        raise ValueError("'source_outdated' names one side of one conflict — resolve it alone")
    if resolution == "pick" and not (isinstance(keep_value, str) and keep_value.strip()):
        raise ValueError("a batch 'pick' needs 'keep_value' — the value kept in each")
    idx = _decision_index(S)
    if filter_ is not None:
        if not isinstance(filter_, dict) or not (filter_.get("aspect") or filter_.get("entity")):
            raise ValueError("'filter' narrows by 'aspect' and/or 'entity'")
        rows = _filtered(S, idx, filter_.get("entity"), None, filter_.get("verdict") or "conflict",
                         0.0, "auto" if resolution == "reopen" else "open")
        if filter_.get("aspect"):
            rows = [c for c in rows if c["aspect"] == filter_["aspect"]]
    else:
        if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
            raise ValueError("'ids' (a list of conflict ids) or 'filter' is required")
        missing = [i for i in ids if i not in idx["by_id"]]
        if missing:
            raise ValueError(f"no conflict {missing[0]!r}")
        rows = [idx["by_id"][i] for i in dict.fromkeys(ids)]
        # K1: `reopen` acts on what the classification resolved; everything else on open ones
        rows = [c for c in rows if c["status"] == ("auto" if resolution == "reopen" else "open")]
    if len(rows) > BATCH_MAX:
        raise ValueError(f"at most {BATCH_MAX} conflicts at once ({len(rows)} matched)")
    batch = "cfb:" + uuid.uuid4().hex[:16]
    at = datetime.now(timezone.utc).isoformat()
    events, skipped, facts = [], 0, 0
    want = _norm_value(keep_value) if keep_value is not None else None
    for c in rows:
        pick = None
        res_c = resolution
        if resolution == "pick":
            hits = [i for i, sd in enumerate(c["sides"]) if _norm_value(sd.get("value")) == want]
            if not hits and others is not None:
                # cg31 questions: the kept value in any of its wordings ("CBO" / "Chief …")
                from .questions import equivalent
                hits = [i for i, sd in enumerate(c["sides"]) if equivalent(sd.get("value"),
                                                                            keep_value)]
            if len(hits) == 1:
                pick = hits[0]
            elif not hits and others in ("history", "not_a_conflict", "both_valid"):
                res_c = others                      # neither side is the answer: both older
            else:
                skipped += 1
                continue
        payload = {"conflict_id": c["id"], "resolution": res_c, "actor": actor, "at": at,
                   "sides": [{"doc_ids": [sd["doc_id"]] if sd.get("doc_id") else [],
                              "claim_id": sd["claim_id"], "value": sd["value"]}
                             for sd in c["sides"]],
                   "entity_id": c["entity_id"], "aspect": c["aspect"], "verdict": c["verdict"],
                   "batch": batch}
        _snapshot(payload, c)
        if pick is not None:
            payload["pick"] = pick
        if note is not None:
            payload["note"] = note
        for k, v in (extra or {}).items():       # cg32: an agent's review (reviewer, activity)
            payload.setdefault(k, v)
        fact = _pick_fact(S, c, pick) if pick is not None else None
        if fact:
            events.append(fact)
            payload["wrote_fact"] = True
            facts += 1
        events.append({"kind": "conflict_resolved", "actor": actor, "payload": payload})
    if not events:
        return {"batch_id": None, "resolved": 0, "skipped": skipped}
    s = S._store()
    from .. import derived as _derived
    keep = _derived.externals(s, _UNMOVED)
    n = len(events) - facts
    with _deferred.section(S, s):
        pre = _sig(s)
        s.append_events(events)
        s.apply_incremental(floor=S._demote_floor())
        S._projector().project()
        if not facts:
            _derived.keep_external(s, keep if not (resolution == "pick") else
                                   {k: v for k, v in keep.items() if k in _UNMOVED_BY_RELIABILITY})
            if resolution != "pick":
                _carry_forward(S, s, pre, count=n)
    if facts or resolution == "pick":
        _derived.request(S, "conflicts_index", force=True)
    return {"batch_id": batch, "resolved": n, "skipped": skipped, "wrote_facts": facts}


def resolve_question(S, entity_id: str, aspect: str, resolution: str, actor: str,
                     keep_value: Optional[str] = None, note: Optional[str] = None,
                     verdict: str = "conflict") -> Dict[str, Any]:
    """cg31 — answer ONE question (an entity's measure, every open finding about it) at once:
    `pick` keeps `keep_value` (in any of its wordings) — each pair holding it keeps it, a pair
    holding only other values is recorded as history (both older); `history`, `both_valid`,
    `not_a_conflict` apply to every pair. One batch, undone together (`undo_batch`)."""
    idx = _decision_index(S)
    # cg164b: a finding about no entity is its own question, named by its id (questions.build)
    ids = [c["id"] for c in idx["conflicts"]
           if (c["entity_id"] == entity_id or (c["entity_id"] is None and c["id"] == entity_id))
           and c["aspect"] == aspect and c["verdict"] == verdict and c["status"] == "open"]
    if not ids:
        raise ValueError("no open finding for that entity and measure")
    out = resolve_many(S, ids, resolution, actor, keep_value, note, None,
                       others="history" if resolution == "pick" else None)
    return {**out, "conflicts": len(ids)}


def undo_batch(S, batch_id: str, actor: str) -> Dict[str, Any]:
    """Undo every resolution of one `resolve_many` EXACTLY (their events and any fact a pick
    wrote are purged; one `conflict_resolution_undone` marker names the batch)."""
    import json
    if not isinstance(batch_id, str) or not batch_id.startswith("cfb:"):
        raise ValueError("'batch_id' must name a batch of resolutions")
    s = S._store()
    from .. import derived as _derived
    keep = _derived.externals(s, _UNMOVED)
    inert = False
    with _deferred.section(S, s):
        rows = s.query("SELECT event_id, payload FROM event_log WHERE kind='conflict_resolved' "
                       "ORDER BY event_id")
        mine = []
        for r in rows:
            p = r["payload"]
            p = json.loads(p) if isinstance(p, str) else p
            if p.get("batch") == batch_id:
                mine.append((r["event_id"], p))
        if not mine:
            raise ValueError(f"no resolutions in batch {batch_id!r}")
        ids = [eid for eid, _p in mine]
        moved = False
        for eid, p in mine:
            if p.get("wrote_fact"):
                prev = _event_by_id(s, eid - 1)
                if prev and prev["kind"] == "entity":
                    ids.append(prev["event_id"])
            moved = moved or p.get("resolution") in _MOVES_RELIABILITY
        pre = _sig(s)
        caught_up = _caught_up(s, pre)
        removed = s.purge_events(ids, "conflict_resolution_undone", {
            "conflict_id": batch_id, "actor": actor,
            "at": datetime.now(timezone.utc).isoformat(),
            "resolution": mine[0][1].get("resolution")})
        _record_undo_step(s, pre, _sig(s), removed)
        if len(ids) == len(mine) and caught_up:
            inert = _skip_marker(s, pre)
        if inert:
            _derived.keep_external(s, keep if not (moved) else
                                   {k: v for k, v in keep.items() if k in _UNMOVED_BY_RELIABILITY})
            if not moved:
                _carry_forward(S, s, pre, removed=len(ids),
                               appended_kinds=("conflict_resolution_undone",))
    if not inert:
        _deferred.rebuild_or_defer(S, "conflict-undo")
    if moved or not inert:
        _derived.request(S, "conflicts_index", force=True)
    return {"batch_id": batch_id, "undone": len(mine)}


def _resolution_events(s, conflict_id: str) -> List[Dict]:
    """Every `conflict_resolved` event of one conflict, oldest first (indexed by kind)."""
    import json
    try:
        rows = s.query("SELECT event_id, kind, payload FROM event_log WHERE "
                       "kind='conflict_resolved' ORDER BY event_id")
    except Exception:  # noqa: BLE001
        rows = [e for e in s.read_events() if e["kind"] == "conflict_resolved"]
    out = []
    for r in rows:
        p = r["payload"]
        if isinstance(p, str):
            p = json.loads(p)
        if p.get("conflict_id") == conflict_id:
            out.append({"event_id": r["event_id"], "kind": r["kind"], "payload": p})
    return out


def _event_by_id(s, event_id: int) -> Optional[Dict]:
    try:
        rows = s.query("SELECT event_id, kind FROM event_log WHERE event_id = ?", (event_id,))
        return dict(rows[0]) if rows else None
    except Exception:  # noqa: BLE001
        return next((e for e in s.read_events() if e["event_id"] == event_id), None)


def _caught_up(s, pre) -> bool:
    """Both projection watermarks are at the log head `pre` (nothing waits to be applied)."""
    try:
        return (s._materialized_watermark() == pre[0] and s.projected_watermark() == pre[0])
    except Exception:  # noqa: BLE001
        return False


def _skip_marker(s, pre) -> bool:
    fn = getattr(s, "skip_inert_marker", None)
    if fn is None:
        return False
    try:
        return bool(fn(pre[0]))
    except Exception:  # noqa: BLE001
        return False


# ── per document ────────────────────────────────────────────────────────────────────────────

def consistency(S, doc_id: str) -> Dict[str, Any]:
    """What this document says that disagrees with (or updates) what the memory already knew."""
    return consistency_from(_read_index(S), doc_id)


def _decision_index(S) -> Dict[str, Any]:
    """The index a person's DECISION is recorded against: the one their screen showed them.

    In the desktop engine that is the newest base that is safe to show (never across a rewrite or
    a redaction, with the person's own decisions laid over it fresh), exactly what the Conflicts
    and Briefing screens read. Before this a decision asked for the exact base and, whenever a
    rebuild was running behind (minutes on a large project, and always right after an install
    that changes the saved base), "Save" waited for the whole rebuild: the owner clicked it twice
    and nothing happened (2 Dec 2026; both requests were found waiting on the rebuild's flight).
    A decision names findings by id and ids are stable, so recording it against the shown base is
    exact. Only when no base exists at all is one built here. Elsewhere (the CLI, an AI app's own
    server, tests) the exact index as before."""
    from .. import derived as _derived
    if _derived.stale_reads_ok():
        try:
            with display():
                return _read_index(S)
        except Building:
            pass
    return _read_index(S)


def _read_index(S) -> Dict[str, Any]:
    """The index for a READ the app shows (the Conflicts view, updates, a document's consistency):
    while only another process (the extract worker) has written since the last one, that one —
    rebuilding it on the request took ~35 s on a 280-document memory. Built here when there is
    none yet, or when this process wrote (a resolution) — see `index`."""
    return index(S, allow_stale=True) or index(S)


def decoration(S) -> Optional[Dict[str, Any]]:
    """The index for a reply that is about something else: None while the feature is off."""
    return index(S, allow_stale=True) if enabled() else None


def consistency_from(idx: Dict[str, Any], doc_id: str) -> Dict[str, Any]:
    """`consistency` over an index already built (cg29: one index for a whole batch)."""
    mine = [c for c in idx["conflicts"] if any(sd.get("doc_id") == doc_id for sd in c["sides"])]
    # K1: a disagreement the classification resolved by itself is not one this document raises
    auto = [c for c in mine if c.get("status") == "auto"]
    mine = [c for c in mine if c.get("status") != "auto"]
    counts: Dict[str, int] = {}
    for c in mine:
        counts[c["verdict"]] = counts.get(c["verdict"], 0) + 1
    others = sorted({sd.get("document") for c in mine for sd in c["sides"]
                     if sd.get("doc_id") != doc_id and sd.get("document")})
    n, ch = counts.get("conflict", 0), counts.get("change_over_time", 0)
    up = sum(1 for c in mine if is_update(c))
    return {"doc_id": doc_id, "counts": counts, "disagrees": n, "changes": ch, "updated": up,
            "auto_resolved": len(auto),
            "against_documents": others,
            "summary": (f"This document disagrees with {n} thing{'s' * (n != 1)} you already "
                        f"know" + (f" · {up} updated" if up else "")
                        + (f" · {ch - up} change{'s' * (ch - up != 1)} over time"
                           if ch - up > 0 else "")),
            "conflicts": sorted([c for c in mine if c["verdict"] in ("conflict",
                                                                     "change_over_time")],
                                key=lambda c: -c["materiality"])}


def report_consistency(S, doc_id: str) -> Optional[Dict[str, Any]]:
    """After a document's extraction: record its consistency report (an activity entry) when it
    disagrees with or updates anything. Deterministic detectors only — the fast lane."""
    rep = consistency(S, doc_id)
    if not rep["disagrees"] and not rep["changes"]:
        return rep
    from ..autonomy.engine import append_log_only
    append_log_only(S, [{"kind": "consistency_reported", "actor": "engine", "payload": {
        "doc_id": doc_id, "counts": rep["counts"], "summary": rep["summary"],
        "conflict_ids": [c["id"] for c in rep["conflicts"]][:50],
        "at": datetime.now(timezone.utc).isoformat()}}])
    return rep


# ── `disputed` on passages ─────────────────────────────────────────────────────────────────

def disputed_by_chunk(S, idx: Optional[Dict[str, Any]] = None) -> Dict[str, List[Dict[str, Any]]]:
    """{chunk_id: [{conflict_id, entity, aspect, this_side, other_side}]} for OPEN conflicts —
    what a passage citing a contested fact must carry. Built once per index (cg29)."""
    out: Dict[str, List[Dict[str, Any]]] = {}
    try:
        idx = idx if idx is not None else decoration(S)
    except Exception:  # noqa: BLE001
        return out
    if idx is None:
        return out
    got = idx.get("_disputed")
    if got is not None:
        return got
    at = _ChunkAt(S)
    for c in idx["conflicts"]:
        if c["verdict"] != "conflict" or c["status"] != "open":
            continue
        for i, sd in enumerate(c["sides"]):
            cid = sd.get("chunk_id")
            if not cid and sd.get("doc_id") and isinstance(sd.get("char_start"), int):
                cid = at(sd["doc_id"], sd["char_start"])
            if not cid:
                continue
            other = c["sides"][1 - i]
            out.setdefault(cid, []).append({
                "conflict_id": c["id"], "entity": c.get("entity"), "aspect": c["aspect"],
                "this_side": sd["value"],
                "other_side": {"value": other["value"], "document": other.get("document"),
                               "quote": other.get("quote")}})
    idx["_disputed"] = out
    return out


def superseded_by_chunk(S, idx: Optional[Dict[str, Any]] = None) -> Dict[str, List[Dict[str, Any]]]:
    """{chunk_id: [{conflict_id, entity, aspect, this_side, current}]} — passages stating the OLDER
    side of a newer-source change (CG 2.6): not hidden, labelled with the value that replaced it."""
    out: Dict[str, List[Dict[str, Any]]] = {}
    try:
        idx = idx if idx is not None else decoration(S)
    except Exception:  # noqa: BLE001
        return out
    if idx is None:
        return out
    got = idx.get("_superseded")
    if got is not None:
        return got
    at = _ChunkAt(S)
    for c in idx["conflicts"]:
        if c.get("current") not in (0, 1) or not (
                c.get("basis") == "newer_source" or (
                    c.get("status") == "auto" and c.get("klass") in ("superseded", "restated",
                                                                      "authority"))):
            continue
        old = c["sides"][1 - c["current"]]
        new = c["sides"][c["current"]]
        cid = old.get("chunk_id")
        if not cid and old.get("doc_id") and isinstance(old.get("char_start"), int):
            cid = at(old["doc_id"], old["char_start"])
        if not cid:
            continue
        out.setdefault(cid, []).append({
            "conflict_id": c["id"], "entity": c.get("entity"), "aspect": c["aspect"],
            "this_side": old["value"],
            "current": {"value": new["value"], "document": new.get("document"),
                        "date": new.get("document_date_display")},
            **({"klass": c["klass"], "why": c.get("klass_reason")}
               if c.get("basis") != "newer_source" and c.get("klass") else {})})
    idx["_superseded"] = out
    return out


def _chunks(S):
    try:
        return S._store().document_chunks_all()
    except Exception:  # noqa: BLE001
        return []


def _chunk_at(chunks, doc_id, pos):
    for c in chunks:
        if c.get("doc_id") == doc_id and isinstance(c.get("char_start"), int) and \
                c["char_start"] <= pos < (c.get("char_end") or 0):
            return c.get("chunk_id")
    return None


class _ChunkAt:
    """`_chunk_at` over every chunk, without rescanning them all per lookup (cg29): the chunks of
    each document in their original order; the FIRST one in that order containing `pos` wins,
    exactly as the linear scan's first match did. Chunks are read on first use."""

    def __init__(self, S):
        self._S = S
        self._by_doc = None

    def __call__(self, doc_id, pos):
        if self._by_doc is None:
            self._by_doc = {}
            for c in _chunks(self._S):
                self._by_doc.setdefault(c.get("doc_id"), []).append(c)
        for c in self._by_doc.get(doc_id, ()):
            if isinstance(c.get("char_start"), int) and \
                    c["char_start"] <= pos < (c.get("char_end") or 0):
                return c.get("chunk_id")
        return None


def annotate_passages(S, passages: List[Dict]) -> None:
    """Attach `disputed` to each passage whose chunk states one side of an open conflict."""
    if not passages:
        return
    d = disputed_by_chunk(S)
    for p in passages:
        got = d.get(p.get("chunk_id"))
        if got:
            p["disputed"] = got
    sup = superseded_by_chunk(S)
    for p in passages:
        got = sup.get(p.get("chunk_id"))
        if got:
            p["superseded"] = got


# ── figure lines for search ───────────────────────────────────────────────────────────────────
# One short line per measure for the figures the shown passages state, from the pairs this index
# already classified: an open disagreement, a newer document's change, or an independent analysis
# beside management's figure. Bare counts ("4" vs "1") are left out: the miner pairs those far
# too loosely to say anything about them. Different bases and periods stay out too.

FIGURE_LINES = 2
_UNIT = re.compile(r"[$£€¥%]|\d\s*(?:k|m|mm|mn|bn|b|x)\b|\b(?:thousand|million|billion|percent|"
                   r"months?|years?|weeks?|days?|fte|ftes|users?|hours?|sq\s?ft|m2|units?)\b",
                   re.IGNORECASE)


def _unit_value(v: Any) -> bool:
    return bool(_UNIT.search(str(v or "")))


def _who(sd: Dict[str, Any], role: str = "") -> str:
    doc = str(sd.get("document") or sd.get("doc_id") or "a document")
    note = ", ".join(x for x in (sd.get("document_date_display"), role) if x)
    return f"{doc} ({note})" if note else doc


def _figure_line(c: Dict[str, Any]) -> Optional[str]:
    sides = c.get("sides") or []
    if len(sides) != 2 or not all(_unit_value(sd.get("value")) for sd in sides):
        return None
    what = str(c.get("aspect") or "figure").replace("_", " ")
    what = " ".join(w.upper() if w.lower() in ("it", "tsa", "fte", "ebitda", "ebit", "capex")
                    else w for w in what.split())
    a, b = sides
    klass = c.get("klass")
    if klass == "different_view":
        # classify._view names the independent document first in its reason
        why = str(c.get("klass_reason") or "")
        a_indep = why.startswith(str(a.get("document") or a.get("doc_id") or "\0"))
        company, indep = (b, a) if a_indep else (a, b)
        return (f"figures ({what}): {company['value']} in {_who(company)} vs {indep['value']} in "
                f"{_who(indep, 'an independent analysis')} — two views, neither replaces the other")
    if c.get("current") in (0, 1) and (c.get("basis") == "newer_source" or klass == "superseded"):
        old, new = sides[1 - c["current"]], sides[c["current"]]
        return f"figures ({what}): {old['value']} in {_who(old)}, later {new['value']} in {_who(new)}"
    if klass == "genuine" or (c.get("verdict") == "conflict" and c.get("status") == "open"):
        return f"figures ({what}): {a['value']} in {_who(a)} vs {b['value']} in {_who(b)} — sources disagree"
    return None


def figure_lines(S, chunk_ids: List[str], idx: Optional[Dict[str, Any]] = None,
                 limit: int = FIGURE_LINES) -> List[str]:
    """Lines for the figures the passages `chunk_ids` (in rank order) state, one per measure."""
    if idx is None:
        try:
            idx = decoration(S)
        except Exception:  # noqa: BLE001 - an enhancement: search works without it
            return []
    if not idx or not chunk_ids:
        return []
    rank = {cid: i for i, cid in enumerate(chunk_ids) if cid}
    at = _ChunkAt(S) if S is not None else None
    best: Dict[str, tuple] = {}
    for c in idx.get("conflicts") or []:
        if c.get("klass") in ("different_basis", "different_period", "agree", "mapping_suspect"):
            continue
        hit = None
        for sd in c.get("sides") or []:
            cid = sd.get("chunk_id")
            if not cid and at is not None and sd.get("doc_id") and isinstance(sd.get("char_start"), int):
                cid = at(sd["doc_id"], sd["char_start"])
            if cid in rank and (hit is None or rank[cid] < hit):
                hit = rank[cid]
        if hit is None:
            continue
        line = _figure_line(c)
        if not line:
            continue
        key = str(c.get("aspect") or c.get("id"))
        if key not in best or hit < best[key][0]:
            best[key] = (hit, line)
    return [ln for _h, ln in sorted(best.values())[:limit]]
