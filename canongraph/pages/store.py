"""cg255 - where the subject pages live: ONE small file per page in the project's own folder
(`derived/pages/<hash>.json`) and a compact index (`derived/subject_pages.json`, the existing derived-view
machinery, keyed by the log signature). Derived data: any rebuild, purge or restore (`forgetting.forget_files`)
removes every file, and the next read builds them again from the documents. A page is never held in memory
beyond the one being read.
"""
from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
from typing import Any, Dict, List, Optional

from .. import bgpriority as _bgp, derived
from ..overview import contracts as CT
from . import build as B

NAME = "subject_pages"
SUB = "pages"
_log = logging.getLogger(__name__)


def _dir(store) -> Optional[str]:
    d = derived._dir(store)
    return os.path.join(d, SUB) if d else None


def _file(pid: str) -> str:
    return hashlib.sha1(pid.encode()).hexdigest()[:20] + ".json"


def _sig(store):
    return tuple(store.log_signature()) if hasattr(store, "log_signature") else None


# cg257: words that say what kind of document or business something is, not which one. A key made only of
# them ("contract", "master services agreement", "lease 2024") is never matched against a question: the
# search line would otherwise be added to every question that says "contract".
GENERIC = frozenset("""contract contracts agreement agreements master services service msa sla sow nda lease leases
order orders form purchase terms conditions amendment amendments addendum schedule schedules appendix annex
exhibit renewal renewals licence license licences licenses licensing framework supply supplier suppliers
vendor vendors draft final signed executed copy version scan document doc new old updated and of for the a
with to in on v rev group holding holdings company services""".split())


def _specific(key: str) -> bool:
    return any(not w.isdigit() and w not in GENERIC and len(w) > 1 for w in key.split())


def _row(p: Dict[str, Any]) -> Dict[str, Any]:
    if p["kind"] == "system":                       # cg268: a short single-word name is matched only as written
        from . import systems as SYS
        m = SYS.match_keys(p)
        return {"id": p["id"], "kind": p["kind"], "title": p["title"], "facts": len(p["facts"]),
                "documents": len(p["documents"]), "quotes": len(p["quotes"]), "names": sorted(p["names"])[:8],
                "state": (p.get("state") or {}).get("value") or "in use",
                "match": {"keys": m["keys"], "cs": m["cs"], "docs": []}}
    if p["kind"] == "person":                       # cg268: a written name that belongs to two people names neither
        return {"id": p["id"], "kind": p["kind"], "title": p["title"], "facts": len(p["facts"]),
                "documents": len(p["documents"]), "quotes": 0, "names": sorted(p["names"])[:8], "org": p.get("org"),
                "match": {"keys": sorted({CT.fold(n) for n in p.get("match_names") or []}), "cs": [], "docs": []}}
    keys = sorted({CT.namekey(n) for n in p["names"] if len(CT.namekey(n)) >= 3 and _specific(CT.namekey(n))})
    if p["kind"] == "contract":
        t = CT.fold(p["title"])
        if len(t) >= 3 and _specific(t):
            keys.append(t)
    docs = [d["doc_id"] for d in p["documents"] if d["role"] == "contract"]
    return {"id": p["id"], "kind": p["kind"], "title": p["title"], "facts": len(p["facts"]),
            "documents": len(p["documents"]), "quotes": len(p["quotes"]),
            "match": {"keys": keys, "docs": docs}}


def _write(path: str, obj: Any) -> None:
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    from ..private_fs import unique_tmp as _utmp
    tmp = _utmp(path)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def _forgot(store) -> str:
    """cg257: the mark `forget` moves (a file beside the index, so another process's build sees it too)."""
    p = derived._path(store, NAME + "_forgot")
    if p is None:
        return str(store.__dict__.get("_subject_pages_forgot", ""))
    try:
        with open(p, encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def _yours_docs(pages: Dict[str, Any]) -> set:
    """cg266: the documents a page's "yours" shows text of: a note's first line (the note IS a document,
    `notes/…`) and a correction's quote of the value it replaced. An old index citing a forgotten one of them
    must not be served either."""
    out = set()
    for p in pages.values():
        y = p.get("yours") or {}
        out |= {str(n["id"]) for n in y.get("notes") or [] if n.get("id")}
        out |= {str((c.get("was_source") or {}).get("doc_id")) for c in y.get("corrections") or []
                if (c.get("was_source") or {}).get("doc_id")}
    return out


def rebuild(S, _tries: int = 3) -> Dict[str, Any]:
    """Build every page now and save them: {sig, pages: [index rows]}. No model call.
    cg257: a build reads the documents for seconds (minutes on a large project); a document forgotten
    meanwhile must not come back with it. When `forget` ran during the build nothing is written (and what
    was written is removed again), and the build starts over."""
    store = S._store()
    mark0 = _forgot(store)
    sig = _sig(store)
    pages = B.build(S)
    rank = {"vendor": 0, "contract": 1, "system": 2, "person": 3}
    rows = [_row(p) for p in sorted(pages.values(), key=lambda p: (rank.get(p["kind"], 9), p["title"].casefold(), p["id"]))]
    # cg265: every document any page cites (a fact, a quote, a listed document). An old index is served
    # only while ALL of them are still in the project (`_still_valid`), which is what keeps forgetting
    # absolute whatever the order of the forget and the read.
    index = {"pages": rows, "docs": sorted({d["doc_id"] for p in pages.values() for d in p["documents"]}
                                           | {f["source"]["doc_id"] for p in pages.values() for f in p["facts"]}
                                           | {q["source"]["doc_id"] for p in pages.values() for q in p["quotes"]}
                                           | _yours_docs(pages)
                                           | {str(c["id"]) for p in pages.values() for c in p.get("calls") or []
                                              if c.get("id")})}
    if _forgot(store) != mark0:
        return rebuild(S, _tries - 1) if _tries > 1 else {"pages": []}
    d = _dir(store)
    if d is None:                                   # no folder (an in-memory store): kept on the store, still compact
        store.__dict__["_subject_pages"] = (sig, index, pages)
        return index
    keep = set()
    for pid, p in pages.items():
        _write(os.path.join(d, _file(pid)), p)
        keep.add(_file(pid))
    if os.path.isdir(d):
        for f in os.listdir(d):
            if f not in keep:
                try:
                    os.remove(os.path.join(d, f))
                except OSError:
                    pass
    derived.save(store, NAME, sig or (0,), index)
    if _forgot(store) != mark0:                     # forgotten while writing: take it all away again
        _remove(store)
        return rebuild(S, _tries - 1) if _tries > 1 else {"pages": []}
    return index


# cg265: the pages are rebuilt BEHIND the request, one build at a time per project (the pattern
# `subject_rest` uses for the subject status: one flight, at most one per MIN_GAP seconds). A read after a
# change of the log is answered at once from the last built pages, marked "updating". It waits for a build
# only when there is nothing it may serve: the first build ever, or after a forget (nothing old is served
# then). `_FLIGHT_LOCK` is a plain short lock around the table of flights: it guards the check-and-start of a
# flight (two requests must not both start one) and is never held while a build runs.
MIN_GAP = 5.0                    # seconds between two background builds of one project
BUILD_WAIT = 600.0               # the longest a read waits for a build it has nothing else to serve
FIRST_WAIT = 3.0                 # cg277: the longest a read waits for the FIRST build (then it is told "being prepared")
FOLLOW_UPS = 4                   # cg277: builds one flight adds for changes that arrived while it ran
_FLIGHT_LOCK = threading.Lock()
_FLIGHTS: Dict[str, "_Flight"] = {}


class _Flight:
    def __init__(self) -> None:
        self.done = threading.Event()
        self.shared = _bgp.Shared()
        self.finished = 0.0


def _current(store) -> bool:
    """cg277: is the saved index (or, for a store with no folder, the one kept on it) the one for the log as it is now?"""
    sig = _sig(store)
    if _dir(store) is None:
        hit = store.__dict__.get("_subject_pages")
        return bool(hit and hit[0] == sig)
    return derived.load(store, NAME, sig or (0,)) is not None


def _kick(S, force: bool = False) -> Optional["_Flight"]:
    """The build in flight for this project, starting one when none runs. None when one finished less than
    MIN_GAP ago and `force` is not set (the caller serves what it has; the next read looks again)."""
    store = S._store()
    key = _dir(store) or ""
    with _FLIGHT_LOCK:
        fl = _FLIGHTS.get(key)
        if fl is not None and not fl.done.is_set():
            return fl
        if not force and fl is not None and fl.finished and time.monotonic() - fl.finished < MIN_GAP:
            return None
        fl = _FLIGHTS[key] = _Flight()

    def run() -> None:
        from .. import bgpriority
        bgpriority.never_create()       # cg277
        try:
            # cg277: a change that arrived while the build ran is built too, when it ends: one more build at
            # once, then (a project still being written to) one every MIN_GAP, at most FOLLOW_UPS in all. No
            # change waits for a later read to be noticed.
            for n in range(FOLLOW_UPS + 1):
                with _bgp.working_on(fl.shared):
                    rebuild(S)
                if _current(S._store()):
                    break
                if n:
                    time.sleep(MIN_GAP)
        except Exception:  # noqa: BLE001
            _log.warning("could not build the subject pages in the background", exc_info=True)
        finally:
            fl.finished = time.monotonic()
            fl.done.set()
    ctx = contextvars.copy_context()          # the request's bound project follows the build
    threading.Thread(target=ctx.run, args=(run,), name="cg-subject-pages", daemon=True).start()
    return fl


def _still_valid(store, idx: Optional[Dict[str, Any]]) -> bool:
    """May an index older than the log be served? Only while every document its pages cite is still in the
    project. A document that is gone (forgotten, redacted) makes every old page unservable at once, so the
    order of a forget and a read cannot matter. An index saved before this check existed (no `docs`) is not."""
    if not idx or not isinstance(idx.get("docs"), list):
        return False
    try:
        have = {r["doc_id"] for r in store.query("SELECT doc_id FROM document")}
    except Exception:  # noqa: BLE001
        return False
    return all(d in have for d in idx["docs"])


def index(S, stale_ok: bool = False) -> Optional[Dict[str, Any]]:
    """The index (rows: id, kind, title, counts, match) at the current signature. When the log has moved
    since the last build, the last built index is returned AT ONCE with `"updating": true` and a build is
    started behind it (`_kick`); it is built in the request only when there is nothing to serve (never built,
    forgotten, a cited document gone), and then as the project's one build. `stale_ok`: never builds in the
    request: an older index, or None when there is none (the caller then asks for a background build)."""
    store = S._store()
    sig = _sig(store)
    if _dir(store) is None:
        hit = store.__dict__.get("_subject_pages")
        if hit and hit[0] == sig:
            return hit[1]
        return None if stale_ok else rebuild(S)
    got = derived.load(store, NAME, sig or (0,))
    if got is not None:
        return got
    old = derived.load_any(store, NAME)
    if old and _still_valid(store, old[1]):
        background(S)           # an old index is served now and rebuilt behind it
        return {**old[1], "updating": True}
    if stale_ok:
        return None
    fl = _kick(S, force=True)   # nothing may be served: the project's one build
    if fl is not None:
        # cg277: the first build ever (or one after a forget) does not hold the request that asked: it waits a few
        # seconds, which is all a small project needs, and is then told the pages are being prepared. The page and
        # an AI app say so; the build goes on behind, and the next ask finds the pages.
        with _bgp.waiting_on(fl.shared):
            fl.done.wait(FIRST_WAIT)
        if not fl.done.is_set():
            return {"pages": [], "docs": [], "preparing": True}
    got = derived.load(store, NAME, _sig(store) or (0,))
    if got is not None:
        return got
    old = derived.load_any(store, NAME)
    if old and _still_valid(store, old[1]):
        return {**old[1], "updating": True}
    return rebuild(S)           # the flight left nothing (it failed, or kept being overtaken by forgets)


def get(S, pid: str) -> Optional[Dict[str, Any]]:
    """One page, or None when this project has no such page (only this project's folder is read)."""
    idx = index(S)
    if not idx or not any(r["id"] == pid for r in idx["pages"]):
        return None
    store = S._store()
    d = _dir(store)
    if d is None:
        hit = store.__dict__.get("_subject_pages")
        return hit[2].get(pid) if hit else None
    try:
        with open(os.path.join(d, _file(pid)), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def forget(S, doc_id: str = "") -> None:
    """A document was forgotten: every page, and the index, go now (nothing of it can be read back from a
    page); the next read builds them again from what is left. Raises nothing."""
    try:
        store = S._store()
        # cg257: first move the mark, so a build running now (this process or another) writes nothing back
        p = derived._path(store, NAME + "_forgot")
        if p is None:
            store.__dict__["_subject_pages_forgot"] = int(store.__dict__.get("_subject_pages_forgot", 0)) + 1
        else:
            os.makedirs(os.path.dirname(p), mode=0o700, exist_ok=True)
            _write(p, {"at": time.time_ns(), "pid": os.getpid()})
        _remove(store)
    except Exception:  # noqa: BLE001
        pass


def _remove(store) -> None:
    store.__dict__.pop("_subject_pages", None)
    d = _dir(store)
    if d:
        shutil.rmtree(d, ignore_errors=True)
    p = derived._path(store, NAME)
    if p:
        try:
            os.remove(p)
        except FileNotFoundError:
            pass


def background(S) -> None:
    """Ask for a build behind the request (one at a time per project: `_kick`)."""
    try:
        _kick(S)
    except Exception:  # noqa: BLE001
        pass


def start_line(store) -> Optional[str]:
    """The start of a chat: one line, only when pages exist. Reads the saved index only (no build)."""
    old = derived.load_any(store, NAME)
    if not old:
        return None
    rows = old[1].get("pages") or []
    v = sum(1 for r in rows if r["kind"] == "vendor")
    c = sum(1 for r in rows if r["kind"] == "contract")
    n = sum(1 for r in rows if r["kind"] == "system")
    pe = sum(1 for r in rows if r["kind"] == "person")
    if not rows:
        return None
    if n or pe:                      # cg268: counted by kind, in the same one line
        parts = [f"{v} vendor", f"{c} contract"] + ([f"{n} system"] if n else []) + ([f"{pe} person"] if pe else [])
        return (f"Pages: {', '.join(parts[:-1])} and {parts[-1]} pages (cited facts, quotes, your notes). "
                'manage("pages", {"kind": ...}) lists them, manage("page", {"id": ...}) reads one.')
    return (f"Pages: {v} vendor and {c} contract pages (cited facts, quotes, your notes). "
            'manage("pages") lists them, manage("page", {"id": ...}) reads one.')
