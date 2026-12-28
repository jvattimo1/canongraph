"""cg373 - a new project starts set up like the last one of its kind.

The person arranges a project's Overview (tab order, hidden tabs and blocks, widths, which key measures are
hidden). A new project of the same kind FAMILY
(`cards.same_kind`) starts from that, once, visibly ("Set up like your last project of this kind. Undo") and
undoably. Only the person's OWN settings go; nothing drawn from another project's documents; no model call.
No project name crosses: the marker holds the family, counts by kind, a reason code and a time.

WHAT CARRIES (decided per op kind, see `carry_op`)
  tab_hide, tab_move               of the app's own tabs (`layout.APP_TAB_IDS`)
  block_hide, block_remove,        of the app's own blocks (`BLOCK_IDS`: the fixed `b:<key>` of the default
  block_width, block_move          page); a move only when its tab and its `before` are the app's own too
  measure_hide                     only an id that is the hash of a standard statement line (`generic_measures`)
WHAT NEVER CARRIES
  the trust order of document kinds   it moves what the Conflicts base says: not carried (round 3)
  tab_rename, block_edit's title   words of the person: renames never carry
  tab_add, tab_remove, block_add, block_edit   a person's own tab, note, question, panel, analysis, written
                                   section, diagram: their words
  an op that names anything else (a panel block `b:panel:<name>`, a custom tab or block id): dropped whole
  restore_default                  not carried; it only decides where the source's own arrangement starts
  pins, corrections, "not one of our locations", P&L source, subject and company words, fiscal year,
  timeline dates, findings marks, a document-named choice: never read here at all
A source's settings are the ones it set itself AND the ones it received by carry and has not undone.
Every event written to the target carries `carried: <cid>`; undo writes `carry_undo {cid}` and
`personal.without_undone` then leaves those events out of every read.

HOW IT RUNS: the triggers (cards.set_facts / set_kind / reading's card refresh, the Overview read) only note that
a carry is due (the card's `carry_pending`) and hand it to ONE background daemon worker (`apply_if_new`); nobody
waits for it. The other projects are read with a read-only sqlite connection and no schema step. The checks
"already looked" and "has settings of its own" are made again under the target's write lock, just before the
write (`factsheet.write(guard=...)`). Every terminal outcome writes the marker; only "kind unknown" and "store
busy" stay pending (busy: at most `MAX_TRIES` retries, `RETRY_S` apart, per process run).

Never raises into its caller, never blocks a read, logs nothing (no project name, kind or path).
"""
from __future__ import annotations

import json
import os
import queue
import secrets
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from . import factsheet as F
from . import layout as L
from .events import KIND

# the app's own blocks on the default page (page._blk keys, plus the Requests and This-week tabs' own)
BLOCK_KEYS = ("reading", "tiles", "keydocs", "keydates", "newsince", "decisions", "ai", "financials", "technology",
              "locations", "customers", "customer_types", "products", "people", "headcount", "vendors",
              "requests", "week")
BLOCK_IDS = frozenset(L.APP_BLOCK_PREFIX + k for k in BLOCK_KEYS)
SETTING_OPS = ("tab_hide", "tab_move", "block_move", "block_width", "block_hide", "block_remove")
# standard names whose "not a key measure" is a generic setting (a hash of anything else could be a document's word)
GENERIC_MEASURE_NAMES = ("revenue", "net revenue", "total revenue", "turnover", "sales", "net sales", "gross profit",
                         "gross margin", "ebitda", "ebit", "net income", "capex", "headcount", "fte", "employees",
                         "cost of goods sold", "operating expenses", "total operating expenses")

SYNC = False             # tests: run the carry on the caller's thread (deterministic) instead of the worker
MAX_TRIES = 3            # busy retries per project per process run
RETRY_S = 60.0           # spacing of those retries
LOCK_WAIT_S = 5.0        # the longest the worker waits for the store's write lock (then: "busy")
_BEFORE_WRITE = None     # tests: called between choosing the source and the write


def generic_measures() -> frozenset:
    from . import kpi, pnl
    names = list(GENERIC_MEASURE_NAMES) + [lab for _i, lab, _g in pnl.LINES]
    return frozenset("km:" + kpi._id_of(kpi.key_of(n)) for n in names)


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _tab_ok(t: Any) -> bool:
    return isinstance(t, str) and t in L.APP_TAB_IDS


def _blk_ok(b: Any) -> bool:
    return isinstance(b, str) and b in BLOCK_IDS


def carry_op(op: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The carried form of one layout op (only the keys that setting needs), or None: it does not carry."""
    t = op.get("op")
    if t == "tab_hide" and _tab_ok(op.get("tab")):
        return {"op": t, "tab": op["tab"], "hidden": L._flag(op.get("hidden", True))}
    if t == "tab_move" and _tab_ok(op.get("tab")):
        if "before" in op:
            if op["before"] is None or _tab_ok(op["before"]):
                return {"op": t, "tab": op["tab"], "before": op["before"]}
            return None
        return {"op": t, "tab": op["tab"], "to": op["to"]} if _is_int(op.get("to")) else None
    if t == "block_move" and _blk_ok(op.get("block")):
        out: Dict[str, Any] = {"op": t, "block": op["block"]}
        if op.get("tab") is not None:
            if not _tab_ok(op["tab"]):
                return None
            out["tab"] = op["tab"]
        if "before" in op:
            if op["before"] is not None and not _blk_ok(op["before"]):
                return None
            out["before"] = op["before"]
        elif _is_int(op.get("to")):
            out["to"] = op["to"]
        else:
            return None
        return out
    if t == "block_width" and _blk_ok(op.get("block")) and op.get("width") in L.WIDTHS:
        return {"op": t, "block": op["block"], "width": op["width"]}
    if t in ("block_hide", "block_remove") and _blk_ok(op.get("block")):
        out = {"op": t, "block": op["block"]}
        if t == "block_hide":
            out["hidden"] = L._flag(op.get("hidden", True))
        return out
    return None


def _ts(s: Any) -> datetime:
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return datetime.min.replace(tzinfo=timezone.utc)


def _live(evs: List[Dict[str, Any]], undone: set) -> List[Dict[str, Any]]:
    """The person's settings in force: their own, and what they received by carry and did not undo."""
    return [p for p in evs if isinstance(p, dict) and not (p.get("carried") and p["carried"] in undone)]


def snapshot(events: Dict[str, List[Dict[str, Any]]]) -> Dict[str, Any]:
    """What the person has set in a project, carried form: {ops, measures, at (newest change or None)}.
    `events`: its payloads by group (layout, measure_hide, carry_undo), oldest first. A layout
    restored to default starts over."""
    undone = {p.get("cid") for p in events.get("carry_undo") or []}
    ops: List[Dict[str, Any]] = []
    times: List[datetime] = []
    for p in _live(events.get("layout") or [], undone):
        for op in (p.get("ops") or [])[:L.OPS_MAX]:
            if not isinstance(op, dict):
                continue
            if op.get("op") == "restore_default":
                ops, times = [], []
                continue
            c = carry_op(op)
            if c:
                ops.append(c)
                times.append(_ts(p.get("at")))
    gen = generic_measures()
    state: Dict[str, Tuple[bool, datetime]] = {}
    for p in _live(events.get("measure_hide") or [], undone):
        state[str(p.get("id"))] = (bool(p.get("hidden")), _ts(p.get("at")))
    measures = sorted(i for i, (h, _t) in state.items() if h and i in gen)
    times += [state[i][1] for i in measures]
    return {"ops": ops, "measures": measures, "at": max(times) if times else None}


def has_own(store) -> bool:
    """Has the person set anything of a carried kind here (layout, key measures) on their own? Even
    a restore to the default counts: it is their choice."""
    for p in F.payloads(store, "layout"):
        if p.get("carried"):
            continue
        for op in p.get("ops") or []:
            if isinstance(op, dict) and (op.get("op") in SETTING_OPS or op.get("op") == "restore_default"
                                         or op.get("op") == "tab_rename"):
                return True
    return any(not p.get("carried") for p in F.payloads(store, "measure_hide"))


def read_source(name: str) -> Dict[str, List[Dict[str, Any]]]:
    """The settings events of another project, read with a READ-ONLY sqlite connection: no schema step, no
    lock, nothing written. Raises when it cannot be read (the caller skips that project)."""
    from .. import profile
    path = os.path.join(profile.resolve_read_profile(name).data_dir, "log.sqlite")
    if not os.path.isfile(path):
        raise FileNotFoundError(name)
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2.0)
    try:
        rows = con.execute(
            "SELECT payload FROM event_log WHERE kind = ? AND json_extract(payload, '$.action') IN "
            "('layout', 'measure_hide', 'carry_undo') ORDER BY event_id", (KIND,)).fetchall()
    finally:
        con.close()
    out: Dict[str, List[Dict[str, Any]]] = {"layout": [], "measure_hide": [], "carry_undo": []}
    for (raw,) in rows:
        p = json.loads(raw) if isinstance(raw, (str, bytes, bytearray)) else raw
        if isinstance(p, dict) and p.get("action") in out:
            out[p["action"]].append(p)
    return out


# ── what the page shows ─────────────────────────────────────────────────────────────────────

def _markers(store) -> List[Dict[str, Any]]:
    return F.payloads(store, ("carried", "carry_undo"))


def _in_force(evs: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    undone = {p.get("cid") for p in evs if p.get("action") == "carry_undo"}
    cur = None
    for p in evs:
        if p.get("action") == "carried" and p.get("reason") == "applied" and p.get("cid") not in undone:
            cur = p
    return cur


def carried(store, S=None) -> Optional[Dict[str, Any]]:
    """{at, items, undo} while "set up like your last project of this kind" is in force (not undone); else None.
    `undo`: whether this reader may take it back (a reader role or read-only mode may not). Never raises."""
    try:
        cur = _in_force(_markers(store))
        if cur is None:
            return None
        may = True
        if S is not None:
            may = bool(S._role_allows("writer")) and not S._read_only()
        return {"at": cur.get("at"), "items": dict(cur.get("items") or {}), "undo": may}
    except Exception:  # noqa: BLE001
        return None


# ── choosing the source ─────────────────────────────────────────────────────────────────────

def _walled(name: str) -> bool:
    """Set to "Not used by other projects", or a card on disk that cannot be read (fail closed)."""
    from .. import cards
    card = cards.load(name)
    if card is None:
        return cards.path_for(name).exists()
    return cards.share_of(card) == "off"


def pick_source(target: str, kind: Any) -> Optional[Dict[str, Any]]:
    """The settings of the project of the same kind family, not walled, not the sample, not archived (an
    archived project is not listed), not the target, that the person has arranged, changed most recently. The
    name is used here and goes no further."""
    from .. import cards, profile, sample
    found: List[Tuple[datetime, str, Dict[str, Any]]] = []
    for n in profile.list_profiles():
        if n == target or sample.is_sample_name(n) or _walled(n):
            continue
        card = cards.load(n)
        if not cards.same_kind((card or {}).get("kind"), kind):
            continue
        try:
            snap = snapshot(read_source(n))
        except Exception:  # noqa: BLE001 - one that cannot be read is skipped
            continue
        if snap["at"] is None:
            continue
        found.append((snap["at"], n, snap))
    if not found:
        return None
    newest = max(t for t, _n, _s in found)
    return min((f for f in found if f[0] == newest), key=lambda f: f[1].casefold())[2]    # a tie: the first name


# ── applying and undoing ────────────────────────────────────────────────────────────────────

def _after(S, store) -> None:
    """What follows a write (or an undo), for the project it was written to ONLY: the plain-text page is
    refreshed, or nothing when that project is no longer the open one (`F.gone`, which never opens a project):
    the refresh acts on whatever is open."""
    if F.gone(S, store):
        return
    try:
        from . import view
        view.refresh_text(S)
    except Exception:  # noqa: BLE001
        pass


def _clear_pending(card_path) -> None:
    """Take the flag off the card, under the lock of the home that card is in (the engine's own)."""
    from .. import cards
    with cards.writing(card_path):
        card = cards._load(card_path)
        if card and card.get("carry_pending"):
            cards._save(card_path, {k: v for k, v in card.items() if k != "carry_pending"})


def _marker(cid: str, fam: Optional[str], reason: str, items: Dict[str, Any], now: str) -> Dict[str, Any]:
    return {"kind": KIND, "actor": "person", "payload": {
        "action": "carried", "cid": cid, "family": fam, "items": items, "reason": reason, "at": now, "doc_ids": []}}


def _busy(e: BaseException) -> bool:
    return isinstance(e, sqlite3.OperationalError) or type(e).__name__ in ("WriteLockTimeout", "MemoryInUse")


def _run(t: Dict[str, Any]) -> str:
    """One carry. "done", "pending" (kind unknown, or the project switched: stays due), "busy" or "error"."""
    try:
        return _decide(t)
    except Exception as e:  # noqa: BLE001 - a carried setting never breaks what the person was doing
        if F.gone(t["S"], t["store"]):
            return "pending"                               # the project is not open any more: not a failure
        return "busy" if _busy(e) else "error"


def _decide(t: Dict[str, Any]) -> str:
    from .. import cards, sample
    S, name, store, cp = t["S"], t["name"], t["store"], t["card_path"]
    if F.gone(S, store):
        return "pending"                                   # first: a project no longer open is touched by nothing
    card = cards._load(cp)
    if not card or not card.get("carry_pending"):
        return "done"
    fam = cards.kind_family(card.get("kind"))
    if fam is None:
        return "pending"                                   # the kind is unknown again: wait for it
    now, cid = F._iso(), secrets.token_hex(6)
    snap: Optional[Dict[str, Any]] = None
    if sample.is_sample_name(name):
        reason = "sample"
    elif _walled(name):
        reason = "walled"
    elif any(p.get("action") == "carried" for p in _markers(store)):
        _clear_pending(cp)
        return "done"
    elif has_own(store):
        reason = "own"
    else:
        snap = pick_source(name, card.get("kind"))
        reason = "applied" if snap else "no_source"
    evs: List[Dict[str, Any]] = []
    items: Dict[str, Any] = {}
    if snap:
        ops = snap["ops"]
        for i in range(0, len(ops), L.OPS_MAX):
            evs.append({"kind": KIND, "actor": "person", "payload": {
                "action": "layout", "ops": ops[i:i + L.OPS_MAX], "doc_ids": [], "at": now, "carried": cid}})
        for mid in snap["measures"]:
            evs.append({"kind": KIND, "actor": "person", "payload": {
                "action": "measure_hide", "id": mid, "hidden": True, "doc_ids": [], "at": now, "carried": cid}})
        items = {"tabs": sum(1 for o in ops if o["op"].startswith("tab_")),
                 "blocks": sum(1 for o in ops if o["op"].startswith("block_")),
                 "measures": len(snap["measures"])}
    evs.append(_marker(cid, fam, reason, items, now))
    if _BEFORE_WRITE is not None:
        _BEFORE_WRITE()
    seen: Dict[str, Any] = {}

    def guard(events):
        # the checks again, with the write lock held and nothing able to move: another process may have
        # looked already; the person may have set something in the gap (theirs wins: nothing is carried)
        if any(p.get("action") == "carried" for p in _markers(store)):
            seen["once"] = True
            return []
        if snap and has_own(store):
            seen["own"] = True
            return [_marker(cid, fam, "own", {}, now)]
        return events
    # The wait for the write lock is bounded (a long import must not hold this).
    if not F.write(S, store, evs, {}, guard=guard, lock_timeout=LOCK_WAIT_S):
        return "pending"                                   # the project switched
    _clear_pending(cp)
    if snap and not seen:
        _after(S, store)
    return "done"


# ── the one background worker ───────────────────────────────────────────────────────────────

_Q: "queue.Queue[Dict[str, Any]]" = queue.Queue()
_COND = threading.Condition()
_DUE: set = set()                 # projects with a carry queued, running or waiting to retry
_TRIES: Dict[str, int] = {}
_THREAD: Optional[threading.Thread] = None


def _worker() -> None:
    from .. import bgpriority
    bgpriority.mark()             # steps aside for the person's own work waiting on the store's lock
    bgpriority.never_create()     # and never opens (or creates) a project on its own
    while True:
        t = _Q.get()
        out = "error"
        try:
            out = _run(t)
        finally:
            retry = False
            if out in ("busy", "error"):
                with _COND:
                    n = _TRIES.get(t["name"], 0)
                    if n < MAX_TRIES:
                        _TRIES[t["name"]] = n + 1
                        retry = True
            if retry:
                tm = threading.Timer(RETRY_S, _again_timer, (t,))
                tm.daemon = True
                tm.start()
            else:
                with _COND:
                    _DUE.discard(t["name"])
                    _COND.notify_all()
            _Q.task_done()


def _again_timer(t: Dict[str, Any]) -> None:
    """The timer's own thread: like the worker, it is background and never opens or creates a project (the
    person may have closed or deleted the last one while the retry waited)."""
    from .. import bgpriority
    bgpriority.mark()
    bgpriority.never_create()
    _again(t)


def _again(t: Dict[str, Any]) -> None:
    """A retry: the project, its card and its store are resolved afresh (never the old store carried over), so
    a project that is no longer open is simply left pending: the next Overview read asks again."""
    t2 = None
    try:
        t2, _why = _task(t["S"], t["name"], retry=True)
    except Exception:  # noqa: BLE001
        pass
    if t2 is not None:
        _Q.put(t2)                                         # the name stays in _DUE until it is run
        return
    with _COND:
        _DUE.discard(t["name"])
        _COND.notify_all()


def _enqueue(t: Dict[str, Any]) -> None:
    global _THREAD
    with _COND:
        if t["name"] in _DUE or _TRIES.get(t["name"], 0) >= MAX_TRIES:
            return
        _DUE.add(t["name"])
        if _THREAD is None or not _THREAD.is_alive():
            _THREAD = threading.Thread(target=_worker, name="cg373-carry", daemon=True)
            _THREAD.start()
    _Q.put(t)


def wait(timeout: float = 20.0) -> bool:
    """Tests: block until no carry is queued, running or waiting to retry."""
    with _COND:
        return _COND.wait_for(lambda: not _DUE, timeout)


def apply_if_new(S_or_name: Any, name: Optional[str] = None) -> Dict[str, Any]:
    """Note that the open project is due to be set up like the last one of its kind (its card says
    `carry_pending`) and hand it to the background worker; returns at once. `S_or_name`: the engine, or the
    name of a project (acted on only while that project is the open one; else it is done at its next Overview
    read). Never raises."""
    try:
        return _request(S_or_name, name)
    except Exception:  # noqa: BLE001
        return {"queued": False, "reason": "error"}


def _task(S_or_name: Any, name: Optional[str], retry: bool = False) -> Tuple[Optional[Dict[str, Any]], str]:
    """The task for the open project (its name, card and store, all of ONE project), or (None, why not)."""
    from .. import cards
    if isinstance(S_or_name, str):
        from .. import server as S
        name = S_or_name
    else:
        S = S_or_name
    if not name:
        name = S._active_name()
    if not name or S._active_name() != name:
        return None, "not open"
    if not retry and _TRIES.get(name, 0) >= MAX_TRIES:     # (a retry already counted its try)
        return None, "gave up"                               # busy or failing: not tried again on every read
    cp = cards.own_path(S) or cards.path_for(name)          # the card of the engine's own data home
    card = cards._load(cp)
    if not card or not card.get("carry_pending"):
        return None, "not pending"
    if S._read_only() or not S._role_allows("writer"):
        return None, "read only"
    store = F.store_of(S)
    # the name, the card and the store are of ONE project: asked again once all are taken; a switch in between
    # leaves it pending (so a project is never chosen as its own source because the open one changed)
    if S._active_name() != name or F.gone(S, store):
        return None, "switched"
    return {"S": S, "name": name, "store": store, "card_path": cp}, ""


def _request(S_or_name: Any, name: Optional[str]) -> Dict[str, Any]:
    t, why = _task(S_or_name, name)
    if t is None:
        return {"queued": False, "reason": why}
    name = t["name"]
    if SYNC:
        out = _run(t)
        if out in ("busy", "error"):
            with _COND:
                _TRIES[name] = _TRIES.get(name, 0) + 1
        return {"queued": True, "outcome": out}
    _enqueue(t)
    return {"queued": True}


def undo(S) -> Dict[str, Any]:
    """Take back what "set up like" carried: those events stop counting; what the person set since stays.
    {undone: False} when nothing is in force. The marker stays, so it is not applied again."""
    store = F.store_of(S)
    cur = _in_force(_markers(store))
    if cur is None:
        return {"undone": False}
    from . import personal
    personal._write(S, {"action": "carry_undo", "cid": cur["cid"], "doc_ids": []})
    _after(S, store)
    return {"undone": True}
