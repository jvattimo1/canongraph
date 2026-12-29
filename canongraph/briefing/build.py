"""cg161 — what the Briefing says, from existing projections only. No model is called here
(cg162: the judge, judge.py, runs after this in the background build; `apply_verdicts` applies
what it stored).

Two halves, so a person's action shows on the next read without a rebuild:

  collect(S) -> the SAVED VIEW's raw material (background, see view.py): the imports grouped into
               "arrived" lines, every open disagreement as a line in the page's materiality order
               (conflicts/issues.py) with the time it was first FOUND, import progress. It reads the
               conflicts index that ALREADY EXISTS (in memory or saved by whichever process built
               it) and never builds or waits for one: on an 800-document project that build took
               up to 840 s. No index yet -> the view says "preparing".
  present(view, marks, settled, now) -> the contract's `Briefing` (desktop/app/src/lib/briefing.ts),
               applying the caught-up marker, Later and settled lines at read time (cheap, keyed).

`build(S)` is both at once (tests, the CLI, AI apps reading it as text later).

FIRST SEEN. A line's id is the conflicts question id, `cq:` + sha256(entity id | aspect)
(conflicts/questions.py) — deterministic from the log, so it survives every index rebuild and a
`canongraph rebuild`. The time a line was first found is kept per id in a machine-local sidecar
beside the saved views (`<data_dir>/derived/briefing_seen.json`): a line not seen before is found
at the view's `as_of` (the time of the conflicts index it came from), so "new" = found after the
marker and pressing "I'm caught up" on a view settles everything that view showed. The very first
build (no sidecar) dates each line by its newer side's document arrival instead, so an existing
project does not report every old disagreement as found today. Losing the sidecar repeats that.
A line that comes back after it was settled (new evidence: an open finding beside a resolved one)
is found again at that view's `as_of` and carries `returned: "back"`.
"""
from __future__ import annotations

import os
import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from . import marker as M

VERSION = 1
MAX_DISAGREES = 5
MAX_OPEN = 3
MAX_ARRIVED = 5
MAX_LINES = 400            # lines kept in the saved view (materiality order)
IMPORT_GAP_S = 600         # files within ten minutes are one import
SEEN = "briefing_seen"


# ── the conflicts index that already exists (never built here) ─────────────────────────────

def _reader_label(S) -> str:
    """Who reads for this project now (what the page says instead of a fixed name)."""
    try:
        from .. import providers, reading
        return providers.get(reading.provider_of(S) or providers.DEFAULT_ID).label
    except Exception:  # noqa: BLE001
        return "Claude Code"


def existing_index(S) -> Tuple[Optional[Dict[str, Any]], Optional[datetime]]:
    """(the overlaid index, when it was built) — from this process's memory or the saved file of
    any log position; (None, None) when no process has built one yet. Never computes the base,
    never waits on its flight, and leaves the stale-read bookkeeping as it found it."""
    from .. import derived
    from ..conflicts import service as CS
    if not CS.enabled():                   # hidden: the page is ready without lines of that kind
        return {"conflicts": [], "by_id": {}}, M.now_utc()
    s = S._store()
    base = None
    hit = getattr(s, "_conflicts_index", None)
    if hit is not None:
        base = hit[1]
    marks = s.__dict__.setdefault("_derived_marks", {})
    had, prev = ("conflicts_index" in marks), marks.get("conflicts_index")
    try:
        if base is None:
            base = CS._versioned(derived.load(s, "conflicts_index", None), s)
    finally:
        if had:
            marks["conflicts_index"] = prev
        else:
            marks.pop("conflicts_index", None)
    if base is not None and not CS._tables_ok(s, base):
        base = None                    # built under the other table-matching setting (cg168c)
    if base is None:
        return None, None
    at = None
    p = derived._path(s, "conflicts_index")
    if p:
        try:
            at = datetime.fromtimestamp(os.stat(p).st_mtime, timezone.utc)
        except OSError:
            at = None
    at = min(at or M.now_utc(), M.now_utc())
    return CS._overlay(s, base), at


def index_stamp(S) -> Any:
    """A cheap key of the index the next build would read (no file is parsed)."""
    from .. import derived
    s = S._store()
    hit = getattr(s, "_conflicts_index", None)
    p = derived._path(s, "conflicts_index")
    try:
        mt = os.stat(p).st_mtime_ns if p else None
    except OSError:
        mt = None
    from ..conflicts import service as CS
    # the switch is part of the key: a page saved as "preparing" or "updating" is read again when it moves
    return [list(hit[0]) if hit is not None else None, mt] + ([] if CS.enabled() else ["off"])


# ── documents, imports, progress ──────────────────────────────────────────────────────────

def _ts(s: Any) -> Optional[datetime]:
    return M.parse(s)


def documents(store) -> Dict[str, str]:
    """{doc_id: file name} of the live documents (no text read)."""
    try:
        rows = store.query("SELECT doc_id, source FROM document")
    except Exception:  # noqa: BLE001
        return {}
    return {r["doc_id"]: os.path.basename(str(r["source"] or r["doc_id"])) for r in rows}


def arrivals(store, live: Dict[str, str]) -> List[Dict[str, Any]]:
    """Each live document's first arrival `{event_id, at, doc_id}`, in log order. Keyed SQL on
    the arrival kinds (`json_extract`, so no document text reaches Python; changes.arrivals reads
    every payload)."""
    try:
        rows = store.query(
            "SELECT event_id, ts, json_extract(payload, '$.doc_id') AS doc_id FROM event_log "
            "WHERE kind IN ('document_version_created', 'document') ORDER BY event_id")
    except Exception:  # noqa: BLE001
        return []
    seen: Set[str] = set()
    out = []
    for r in rows:
        d = r["doc_id"]
        if not d or d in seen or d not in live:
            continue
        seen.add(d)
        out.append({"event_id": r["event_id"], "at": _ts(r["ts"]), "doc_id": d})
    return out


def _paths(S) -> Dict[str, str]:
    try:
        return {r["doc_id"]: r["path"] for r in S._job_store().imports(limit=20000)
                if r.get("doc_id") and r.get("path")}
    except Exception:  # noqa: BLE001
        return {}


def _from(doc_ids: List[str], live: Dict[str, str], paths: Dict[str, str]) -> str:
    """Where an import came from, in words: its folder when the files share one."""
    folders = {os.path.basename(os.path.dirname(paths[d])) for d in doc_ids if paths.get(d)}
    folders.discard("")
    if len(folders) == 1:
        return f"folder {folders.pop()}"
    if len(doc_ids) == 1:
        return live.get(doc_ids[0], "one file")
    return "several folders" if folders else "files you added"


def imports(arr: List[Dict[str, Any]], live: Dict[str, str], paths: Dict[str, str],
            gap_s: float = IMPORT_GAP_S) -> List[Dict[str, Any]]:
    """Arrivals grouped into imports (a gap of more than ten minutes starts a new one), oldest
    first: `{id, count, at, last, from}`. The id is the first arrival's, so a running import keeps
    its id while its count grows."""
    groups: List[List[Dict[str, Any]]] = []
    for a in arr:
        g = groups[-1] if groups else None
        if g is None or a["at"] is None or g[-1]["at"] is None or \
                (a["at"] - g[-1]["at"]).total_seconds() > gap_s:
            groups.append([a])
        else:
            g.append(a)
    out = []
    for g in groups:
        ids = [a["doc_id"] for a in g]
        first, last = g[0]["at"], g[-1]["at"]
        out.append({"id": f"imp:{g[0]['event_id']}", "count": len(g),
                    "at": M.iso(first) if first else None,
                    "last": M.iso(last) if last else None, "from": _from(ids, live, paths),
                    "doc_ids": ids})
    return out


def only_live(view: Dict[str, Any], live: Set[str]) -> Dict[str, Any]:
    """cg161b: the view without anything a document that is no longer in the project said. A
    saved view (this process's, or one another process saved) and a stale conflicts index can
    both predate a redaction; nothing a redacted document said - its value, quote or file name -
    may be shown or saved again. Lines touching a gone document are dropped (the next index
    rebuild brings back what the other documents still disagree about); an import loses the gone
    files and, when it named one, its file name."""
    lines = [ln for ln in view.get("lines") or [] if set(ln.get("doc_ids") or []) <= live]
    cands = [ln for ln in view.get("candidates") or [] if set(ln.get("doc_ids") or []) <= live]
    imps = []
    for i in view.get("imports") or []:
        ids = i.get("doc_ids")
        if ids is None or set(ids) <= live:
            imps.append(i)
            continue
        keep = [d for d in ids if d in live]
        if keep:
            frm = i["from"] if str(i.get("from") or "").startswith("folder ") \
                else "files you added"
            imps.append({**i, "doc_ids": keep, "count": len(keep), "from": frm})
    if len(lines) == len(view.get("lines") or []) and len(imps) == len(view.get("imports") or []) \
            and len(cands) == len(view.get("candidates") or []) \
            and all(a is b for a, b in zip(imps, view.get("imports") or [])):
        return view
    out = {**view, "lines": lines, "imports": imps}
    if "candidates" in view:
        out["candidates"] = cands
    return out


def _job_counts(js, wait: bool) -> Optional[Tuple[List[str], List[Dict[str, Any]], List[str]]]:
    """(active doc ids, pending imports, doc ids read in part) from the job store. cg164b: `wait=False` (GET /v1/briefing)
    never queues on the job store's lock — the same lock serves the import screen's poll of every
    job's report, and one live read took 11 s behind it — and gives the last counts it read
    instead (None before the first)."""
    lock = getattr(js, "_lock", None)
    try:
        off_lock = bool(js.reads_off_lock())
    except Exception:  # noqa: BLE001 - an older job store
        off_lock = False
    if not wait and lock is not None and not off_lock:
        if not lock.acquire(blocking=False):
            return getattr(js, "_cg_briefing_counts", None)
        try:
            got = (js.active_doc_ids(), js.pending_imports(), _partial(js))
        finally:
            lock.release()
    else:
        got = (js.active_doc_ids(), js.pending_imports(), _partial(js))
    try:
        js._cg_briefing_counts = got
    except Exception:  # noqa: BLE001 — a store that cannot carry attributes
        pass
    return got


def _partial(js) -> List[str]:
    try:
        return list(js.partial_doc_ids())
    except Exception:  # noqa: BLE001 - an older job store: nothing is known to be read in part
        return []


def coverage(S, total_docs: int, wait: bool = True, live: Optional[Dict[str, str]] = None
             ) -> Tuple[Dict[str, int], Optional[Dict[str, int]]]:
    """({read, total}, working or None): documents read so far against documents known, the files
    still waiting to be imported counted in the total.

    cg164: each FILE is counted once. A document is "being read" when its extraction job is queued
    or running (document jobs only: a queued `derive` or other worker task is not a file), and an
    import item still `reading` whose document already exists (it is in `total_docs` and has its
    job) is not counted again as waiting — that double count said "Reading 2 more files" for
    one."""
    waiting, reading, partial = 0, 0, 0
    try:
        js = S._job_store()
        if live is None:        # cg166: GET /v1/briefing passes the last known list (no query)
            try:
                live = {r["doc_id"]: str(r["source"] or "")
                        for r in S._store().query("SELECT doc_id, source FROM document")}
            except Exception:  # noqa: BLE001
                live = {}
        got = _job_counts(js, wait)
        active, pending, in_part = got if got is not None else ([], [], [])
        reading = len(set(active) & set(live)) if live else 0
        # a file the reader gave up on part-way is "read" for the count, but the page must not
        # claim the briefing rests on all of it
        partial = len(set(in_part) & set(live)) if live else 0
        sources = set(live.values())
        waiting = sum(1 for p in pending
                      if not ((p.get("doc_id") or p.get("req_doc_id")) in live
                              or p.get("path") in sources))
    except Exception:  # noqa: BLE001
        pass
    total = total_docs + waiting
    read = max(0, total_docs - reading)
    cov = {"read": read, "total": total}
    if partial:
        cov["partial"] = partial
    return cov, (dict(cov) if read < total else None)


# ── lines ─────────────────────────────────────────────────────────────────────────────────

def question(subject: str, values: List[str]) -> str:
    """One plain sentence: "<subject>: <A> or <B>?"."""
    vs = [str(v) for v in values if str(v).strip()] or ["?"]
    if len(vs) <= 2:
        tail = " or ".join(vs)
    elif len(vs) == 3:
        tail = f"{vs[0]}, {vs[1]} or {vs[2]}"
    else:
        tail = f"{vs[0]}, {vs[1]} or {len(vs) - 2} other values"
    subject = " ".join(str(subject).split()) or "This"
    return f"{subject[:1].upper()}{subject[1:]}: {tail}?"


def _full_date(label: Any) -> Optional[str]:
    """The document's date when it is a full day (the page prints it as "27 Nov"); a month or a
    quarter label ("2026-03", "2026-Q1") would print as the first of the month, so it is left out."""
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", str(label or ""))
    return m.group(1) if m else None


_ACRONYMS = {"arr", "ebitda", "acv", "tcv", "capex", "opex", "tsa", "kpi", "nps", "ltv", "cac"}


def _measure(m: str) -> str:
    return " ".join(w.upper() if w.lower() in _ACRONYMS else w for w in str(m or "").split())


def _side(v: Dict[str, Any], live: Dict[str, str]) -> Dict[str, Any]:
    s = (v.get("sources") or [{}])[0]
    did = s.get("doc_id")
    return {"value": str(v.get("display") or v.get("value") or ""),
            "document": live.get(did) or s.get("name") or os.path.basename(
                str(s.get("document") or did or "a document")),
            "doc_id": did or "", "date": _full_date(s.get("document_date")), "where": s.get("where"),
            "quote": " ".join(str(s.get("quote") or "").split()),
            "char_start": s.get("char_start"), "char_end": s.get("char_end"),
            # cg164: internal (never in the contract, `_public` drops them): where the judge finds
            # the cell, and the kind of claim the side is (text / fact / table / record / reading)
            "cell": s.get("_cell"), "kind": s.get("_kind")}


def origin(sides: List[Dict[str, Any]], aspect: Any) -> str:
    """cg164: "reading" (a model read and quoted both), "tables" (a side is a table cell or a
    figure from one), else "compared" (rules over text or graph facts)."""
    if aspect == "reading" or any(s.get("kind") == "reading" for s in sides):
        return "reading"
    if any(s.get("cell") or s.get("kind") in ("table", "record") for s in sides):
        return "tables"
    return "compared"


def _settled_before(idx: Dict[str, Any]) -> Set[Tuple[str, str]]:
    """(entity, aspect) pairs a person settled at least one finding of (a later, different
    finding about the same thing then comes back as "back")."""
    from ..conflicts import service as CS
    out = set()
    for c in CS.conflict_view(idx)[0]:                 # cg168: no second file read
        if c.get("status") == "resolved" and (c.get("resolution") or {}).get("resolution") \
                not in (None, "reopen"):
            out.add((c["entity_id"], c["aspect"]))
        if c.get("reopened_after"):
            out.add((c["entity_id"], c["aspect"]))
    return out


def shortlist(S, view: Optional[Dict[str, Any]] = None, n: int = 30) -> List[Dict[str, Any]]:
    """THE JUDGE'S SEAM: the candidates to judge now — of the top `n` rules candidates not set
    aside, those with no stored verdict at their current evidence version (judge.window)."""
    from . import judge as J
    view = view if view is not None else load_or_collect(S)
    lines = view.get("candidates") or view.get("lines") or []
    if S is None:
        return list(lines[:n])
    verdicts, failed = J.stored(S._store())
    return J.window(lines, verdicts, failed, n)


def apply_verdicts(lines: List[Dict[str, Any]], verdicts: Dict[str, Any], judge_on: bool = False
                   ) -> Tuple[List[Dict[str, Any]], int]:
    """THE JUDGE'S FILTER: (lines kept, possible count). Judge off: a pass-through (rules only).
    Judge on: real + material -> the line with the judge's question and checked quotes; can't
    tell, real but minor, or not yet judged -> possible; not a disagreement -> set aside."""
    from . import judge as J
    return J.apply(lines, verdicts, judge_on)


def load_or_collect(S) -> Dict[str, Any]:
    from . import view as V
    return V.saved(S) or collect(S)


def _lines(S, idx: Dict[str, Any], live: Dict[str, str]) -> List[Dict[str, Any]]:
    from ..conflicts import issues as I
    got = I.issues(S, "open", limit=100000, idx=idx, keep_raw=True)
    back = _settled_before(idx)
    out = []
    for it in got["issues"]:
        vals = it["values"]
        # a Reading finding's "measure" is the internal label "reading": its subject already is
        # the whole question ("Expected duration of the TSA period"), so nothing is appended
        of_reading = str(it.get("measure") or "").strip().lower() == "reading" \
            or str(it.get("aspect") or "").startswith("reading")
        subject = (it["entity"] if of_reading else f"{it['entity']} {_measure(it['measure'])}").strip()
        sides = [_side(v, live) for v in vals]
        out.append({"id": it["id"], "question": question(subject, [
            v.get("display") or v.get("value") for v in vals]),
            "sides": sides, "origin": origin(sides, it["aspect"]),
            "entity_id": it["entity_id"], "aspect": it["aspect"], "rank": it["rank"],
            "conflict_ids": list(it["conflict_ids"]),
            "doc_ids": sorted({s.get("doc_id") for v in vals for s in v.get("sources") or []
                               if s.get("doc_id")}),
            "back": (it["entity_id"], it["aspect"]) in back})
    return out[:MAX_LINES]


def _stamp_found(s, lines: List[Dict[str, Any]], as_of: datetime,
                 arrived_at: Dict[str, datetime], epoch: Optional[int] = None) -> bool:
    """Give each line `found` (when first found, for "new") and `since` ("open since"), keeping
    the sidecar of first-seen times up to date (see the module docstring). `s` is the store the
    lines came from (cg161b: never the one a project switch put in its place). cg161c: written
    only when the store's briefing epoch is still `epoch` (no redaction since the lines were
    read), under the lock a redaction bumps it under; False (nothing written) otherwise."""
    from . import view as V
    sig = s.log_signature() if hasattr(s, "log_signature") else (0, 0)
    st = V._sched(s)
    with st.save_lock:
        if epoch is not None and st.epoch != epoch:
            return False
        with _file_lock(s, SEEN):         # cg161c: another process may write it too
            _stamp_locked(s, lines, as_of, arrived_at, sig)
    return True


class _file_lock:
    """cg161c: an exclusive advisory lock on `<derived>/<name>.lock` (POSIX `flock`; a no-op where
    there is no data dir or no fcntl). Held across read-modify-replace of a sidecar, so a second
    writer (the CLI's `build`, another engine on the same project) merges with the first instead of
    overwriting it."""

    def __init__(self, s, name: str):
        from .. import derived
        p = derived._path(s, name)
        self.path = (p + ".lock") if p else None
        self.fd = None

    def __enter__(self):
        if not self.path:
            return self
        try:
            import fcntl
            os.makedirs(os.path.dirname(self.path), mode=0o700, exist_ok=True)
            self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
            fcntl.flock(self.fd, fcntl.LOCK_EX)
        except (ImportError, OSError):
            if self.fd is not None:
                os.close(self.fd)
            self.fd = None
        return self

    def __exit__(self, *exc):
        if self.fd is not None:
            try:
                import fcntl
                fcntl.flock(self.fd, fcntl.LOCK_UN)
            finally:
                os.close(self.fd)
                self.fd = None
        return False


def _stamp_locked(s, lines, as_of, arrived_at, sig) -> None:
    from .. import derived
    seen = derived.load(s, SEEN, None, fresh=True)   # what is on disk now, under the file lock
    first_build = not isinstance(seen, dict)
    seen = dict(seen) if isinstance(seen, dict) else {}
    now_iso = M.iso(as_of)
    present = set()
    for ln in lines:
        e = dict(seen.get(ln["id"]) or {})
        if not e:
            t = as_of
            if first_build:
                ats = [arrived_at[d] for d in ln["doc_ids"] if arrived_at.get(d)]
                t = min(max(ats), as_of) if ats else as_of
            e = {"first": M.iso(t), "found": M.iso(t), "back": ln["back"]}
        elif ln["back"] and (e.get("gone") or not e.get("back")):
            e.update(found=now_iso, back=True)          # settled, and new evidence brought it back
        elif not ln["back"]:
            e["back"] = False
        e.pop("gone", None)
        seen[ln["id"]] = e
        present.add(ln["id"])
        ln["found"] = e["found"]
        ln["since"] = e["found"] if ln["back"] else e["first"]
    for k, e in seen.items():
        if k not in present and not e.get("gone"):
            seen[k] = {**e, "gone": True}
    derived.save(s, SEEN, sig, seen)


def collect(S) -> Dict[str, Any]:
    """The saved view's raw material (see the module docstring). Reads only what exists.
    cg161c: a redaction (restore, retire) while it reads makes it read again (`view.ATTEMPTS`
    times; then an honest "preparing" view without lines). The view carries the epoch it was read
    at, so the saver can refuse it too."""
    from . import view as V
    s = S._store()
    view: Dict[str, Any] = {}
    for _ in range(V.ATTEMPTS):
        e0 = V.epoch(s)
        view = _collect(S, s, e0)
        if view.get("epoch") == e0 or V.gone(S, s):
            return view
    view.update(state="preparing", lines=[], imports=[], epoch=None)
    return view


def _collect(S, s, e0: int) -> Dict[str, Any]:
    from . import view as V
    t0 = time.monotonic()
    raw = V.live_now(s)                  # cg166: also kept for the read (no query on a GET)
    live = {d: os.path.basename(str(src or d)) for d, src in raw.items()}
    cov, working = coverage(S, len(live), live=raw)
    if V.gone(S, s):                       # cg166: closed or switched: never open another project
        return {"epoch": None}
    try:
        project = S._resolved().name
    except Exception:  # noqa: BLE001
        project = ""
    view: Dict[str, Any] = {"version": VERSION, "project": project, "coverage": cov,
                            "working": working, "built_at": M.iso(M.now_utc()),
                            "inputs": index_stamp(S), "imports": [], "lines": [],
                            "possible": 0, "documents": len(live), "epoch": e0,
                            # what this build leaves out: an undo since then asks for a new one (view.read)
                            "settled": sorted(settled_ids(s))}
    known = V.known_live(s)
    if known is not None:
        view["live"] = known                # {sig, docs}: the read's document list after a restart
    try:
        from . import judge as J
        view["rules_only"] = not J.enabled(S)
        view["reader"] = _reader_label(S)
    except Exception:  # noqa: BLE001
        view["rules_only"] = True
    if not live:
        view.update(state="empty", as_of=view["built_at"])
        return view
    arr = arrivals(s, live)
    view["imports"] = imports(arr, live, _paths(S))
    idx, at = existing_index(S)
    if idx is None:
        view.update(state="preparing", as_of=view["built_at"], no_index=True)
        try:                     # the worker builds it (throttled; desktop only); never here
            from .. import derived
            derived.request(S, "conflicts_index")
        except Exception:  # noqa: BLE001
            pass
        return view
    cands = only_live({"lines": _lines(S, idx, live)}, set(live))["lines"]
    if S._store() is not s:
        return view                      # the project switched while building: write nothing
    from ..conflicts import service as CS
    # off: nothing was looked for, so nothing is written down as first seen or gone
    if CS.enabled() and not _stamp_found(s, cands, at, {a["doc_id"]: a["at"] for a in arr if a["at"]}, e0):
        view["epoch"] = None             # cg161c: redacted while reading: read it again
        return view
    # cg161b: the view is as of its index AND every import it lists, so "I'm caught up" on it
    # (the marker = this as_of) settles an import that arrived after the index was built too
    lasts = [M.parse(i.get("last")) for i in view["imports"]]
    as_of = max([at] + [x for x in lasts if x is not None])
    view.update(state="ready", as_of=M.iso(min(as_of, M.now_utc())), candidates=cands)
    reapply(S, view)
    view["seconds"] = round(time.monotonic() - t0, 3)
    return view


def reapply(S, view: Dict[str, Any], running: bool = False,
            run: Optional[Dict[str, int]] = None) -> Dict[str, Any]:
    """The shown lines and `possible` from the view's rules candidates and the verdicts stored
    now (after a judge run this is all that changes: no recollect)."""
    from . import judge as J
    on = J.enabled(S)
    view["rules_only"] = not on
    view["reader"] = _reader_label(S)
    if view.get("state") != "ready":
        return view
    verdicts = J.stored(S._store())[0] if on else {}
    view["lines"], view["possible"] = apply_verdicts(view.get("candidates") or [], verdicts, on)
    if on and J.calls_on():
        # cg164: how far the judge has got, for the page's one quiet line (nothing is being
        # checked when its calls are off: no line)
        view["judge"] = {**J.progress(view.get("candidates") or [], verdicts),
                         "running": bool(running), **({"run": run} if running and run else {})}
    else:
        view.pop("judge", None)
    return view


# ── read time ─────────────────────────────────────────────────────────────────────────────

def settled_ids(store) -> Set[str]:
    """Conflict ids a person's resolution covers NOW (one indexed query; an undo purges)."""
    from ..conflicts import service as CS
    try:
        res = CS._resolutions(store)
    except Exception:  # noqa: BLE001
        return set()
    return {k for k, v in res.items() if v.get("resolution") != "reopen"}


def evidence(ln: Dict[str, Any]) -> str:
    """cg161c: a short key of what a line's evidence is (its findings, and which document says
    which value). Later remembers it; a line whose key changed comes back at once."""
    import hashlib
    import json
    key = {"c": sorted(str(c) for c in ln.get("conflict_ids") or []),
           "s": sorted([str(s.get("doc_id") or ""), str(s.get("value") or "")]
                       for s in ln.get("sides") or [])}
    return hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()[:16]


_PUBLIC = ("id", "question", "sides", "new", "since", "returned", "entity_id", "aspect")
_SIDE = ("value", "document", "doc_id", "date", "where", "quote", "char_start", "char_end")


def _public(ln: Dict[str, Any]) -> Dict[str, Any]:
    out = {k: ln.get(k) for k in _PUBLIC}
    out["sides"] = [{k: s.get(k) for k in _SIDE} for s in ln.get("sides") or []]
    return out


def _arrived(imp: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": imp["id"], "count": imp["count"], "at": imp["at"], "from": imp["from"]}


def present(view: Dict[str, Any], marks: Dict[str, Any], settled: Set[str],
            now: Optional[datetime] = None) -> Dict[str, Any]:
    """The contract's Briefing from a saved view plus the state a person changed since."""
    now = now or M.now_utc()
    marker = M.parse(marks.get("marker"))
    header = {"project": view.get("project") or "", "since": marks.get("marker"),
              "as_of": view.get("as_of"), "coverage": view.get("coverage") or
              {"read": 0, "total": 0}, "state": view.get("state") or "preparing",
              "rules_only": bool(view.get("rules_only", True)),
              "reader": str(view.get("reader") or "Claude Code")}
    if isinstance(view.get("judge"), dict) and not header["rules_only"]:
        jd = view["judge"]
        header["judge"] = {"checked": int(jd.get("checked") or 0), "of": int(jd.get("of") or 0),
                           "running": bool(jd.get("running"))}
        if jd.get("running") and isinstance(jd.get("run"), dict):
            header["judge"]["run"] = {"done": int(jd["run"].get("done") or 0),
                                      "of": int(jd["run"].get("of") or 0)}
    out = {"header": header, "arrived": [], "disagrees": [], "still_open": [], "more_open": 0,
           "possible": int(view.get("possible") or 0), "earlier": None,
           "working": view.get("working")}
    if header["state"] != "ready":
        return out

    def after(t: Any) -> bool:
        tt = M.parse(t)
        return marker is None or (tt is not None and tt > marker)
    later = marks.get("later") or {}
    later_meta = marks.get("later_meta") or {}
    lines = []
    for ln in view.get("lines") or []:
        if ln.get("conflict_ids") and set(ln["conflict_ids"]) <= settled:
            continue                                    # settled since the view was built
        back = M.parse(later.get(ln["id"]))
        returned = "back" if ln.get("back") else None
        if back is not None and now < back:             # on Later ...
            meta = later_meta.get(ln["id"]) or {}
            put = M.parse(meta.get("at"))
            moved = (meta.get("evidence") and meta["evidence"] != evidence(ln)) or (
                ln.get("back") and put is not None and (M.parse(ln.get("found")) or put) > put)
            if not moved:
                continue
            # cg161c: ... until its evidence changes: new evidence outranks Later
            lines.append({**ln, "new": after(ln.get("found")), "returned": "back"})
            continue
        if returned is None and back is not None and (marker is None or marker < back):
            returned = "later"                          # back from Later, until caught up again
        lines.append({**ln, "new": after(ln.get("found")), "returned": returned})
    new_lines = [ln for ln in lines if ln["new"]]
    new_imports = [i for i in view.get("imports") or [] if after(i.get("last") or i.get("at"))]
    # Before the first "I'm caught up" the page shows every import so far as ONE line with their
    # total: it needs all of them (capped to the newest five it said "989 documents" of 1,493).
    shown_imports = new_imports if marker is None else new_imports[-MAX_ARRIVED:]
    out["arrived"] = [_arrived(i) for i in shown_imports]
    out["disagrees"] = [_public(ln) for ln in new_lines[:MAX_DISAGREES]]
    earlier_ids: Set[str] = set()
    if marker is not None and not new_lines and not new_imports:
        b = marks.get("batch") or {}
        ea = [_arrived(i) for i in view.get("imports") or [] if i["id"] in set(b.get("arrived")
                                                                                or [])]
        want = set(b.get("disagrees") or [])
        ed = [_public(ln) for ln in lines if ln["id"] in want]
        if ea or ed:
            out["earlier"] = {"at": marks.get("marker_at") or marks.get("marker"),
                              "arrived": ea, "disagrees": ed}
            earlier_ids = {x["id"] for x in ed}
    rest = [ln for ln in lines if not ln["new"] and ln["id"] not in earlier_ids]
    rest.sort(key=lambda ln: 0 if ln["returned"] else 1)   # stable: materiality within each
    out["still_open"] = [_public(ln) for ln in rest[:MAX_OPEN]]
    shown = len(out["disagrees"]) + len(out["still_open"]) + len(earlier_ids)
    out["more_open"] = max(0, len(lines) - shown)
    return out


def batch_of(b: Dict[str, Any]) -> Dict[str, List[str]]:
    """What "I'm caught up" folds into Earlier: the new lines the page shows."""
    return {"arrived": [a["id"] for a in b.get("arrived") or []],
            "disagrees": [d["id"] for d in b.get("disagrees") or []]}


def build(S, now: Optional[datetime] = None) -> Dict[str, Any]:
    """`Briefing` computed now (tests, CLI). The route never calls this: it reads the saved view."""
    return present(collect(S), M.fold(S._store()), settled_ids(S._store()), now)
