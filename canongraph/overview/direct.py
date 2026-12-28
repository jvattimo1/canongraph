"""cg328 — an AI app's addition saved without asking, when the APP can check it (`confidence.py`).

The person's switch (Settings > AI): "Always ask" (every proposal waits, as before), "When checked" (the
default: an addition that only ADDS and scores at or above `confidence.threshold()` is saved at once), or a
project's own choice over the app-wide one. At most `daily()` direct saves a day per project; more wait.

A direct save is written through the SAME path an approval uses (`agent.apply`), in one write with a
`direct_save` record: who (the AI app), what it added (tab, block and date ids), its score and the checks in
plain words. The page marks each block "Added by <app> · Undo · Why". `undo` removes exactly what was added,
at any later time, except a block the person has edited since: that one is theirs (the mark goes, no Undo).
Nothing here calls a model.
"""
from __future__ import annotations

import json
import os
import secrets
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from . import agent, confidence as CF, factsheet as F, personal as PS

MODES = ("ask", "checked")
SWITCH_MODES = ("session", "always", "never")      # cg354: when an AI app wants to switch project
DAILY_DEFAULT = 20
DAILY_MAX = 200
RECENT_MAX = 8
WHY_MAX = 8


# ── the person's switch ──────────────────────────────────────────────────────────────────

def _project_file(S):
    from pathlib import Path
    try:
        dd = S._resolved().data_dir
    except Exception:  # noqa: BLE001
        return None
    return Path(dd) / "overview_direct.json" if dd else None


def _app_file():
    from pathlib import Path
    from ..profile import canongraph_home
    return Path(canongraph_home()) / "overview_direct.json"


def _read(p) -> Dict[str, Any]:
    try:
        v = json.loads(p.read_text(encoding="utf-8")) if p else {}
    except (OSError, ValueError):
        v = {}
    return v if isinstance(v, dict) else {}


def switch_mode() -> str:
    """cg354: what an AI app's wish to switch the open project asks of the person: `session` (ask once per
    session, the default), `always` or `never` (today's behaviour before cg354). App-wide."""
    v = _read(_app_file()).get("switch")
    return v if v in SWITCH_MODES else "session"


def settings(S) -> Dict[str, Any]:
    """{all: ask|checked (the app-wide choice), project: ask|checked|None (this project's own), mode (what applies),
    daily}. The environment (`CG_OVERVIEW_DIRECT`) overrides both, for an operator."""
    app = _read(_app_file())
    proj = _read(_project_file(S))
    allm = app.get("mode") if app.get("mode") in MODES else "checked"
    pm = proj.get("mode") if proj.get("mode") in MODES else None
    mode = pm or allm
    env = os.environ.get("CG_OVERVIEW_DIRECT", "").strip().lower()
    if env in MODES:
        mode = env
    daily = proj.get("daily")
    if not (isinstance(daily, int) and not isinstance(daily, bool) and 1 <= daily <= DAILY_MAX):
        try:
            daily = int(os.environ.get("CG_OVERVIEW_DIRECT_DAILY", DAILY_DEFAULT))
        except ValueError:
            daily = DAILY_DEFAULT
        daily = daily if 1 <= daily <= DAILY_MAX else DAILY_DEFAULT
    return {"all": allm, "project": pm, "mode": mode, "daily": daily, "switch": switch_mode()}


def save_settings(S, *, all: Optional[str] = None, project: Any = "keep", daily: Any = "keep", switch: Optional[str] = None) -> Dict[str, Any]:  # noqa: A002
    """`all`: the app-wide choice; `project`: ask | checked | None (follow the app-wide one); `daily`: a number."""
    from ..private_fs import write_private
    if switch is not None:
        if switch not in SWITCH_MODES:
            raise ValueError("The choice is session, always or never.")
        a = _read(_app_file())
        a["switch"] = switch
        p = _app_file()
        p.parent.mkdir(parents=True, exist_ok=True)
        write_private(p, json.dumps(a))
    if all is not None:
        if all not in MODES:
            raise ValueError("The choice is ask or checked.")
        a = _read(_app_file())
        a["mode"] = all
        p = _app_file()
        p.parent.mkdir(parents=True, exist_ok=True)
        write_private(p, json.dumps(a))
    if project != "keep" or daily != "keep":
        f = _project_file(S)
        if f is None:
            raise ValueError("This project has no folder to keep settings in.")
        cur = _read(f)
        if project != "keep":
            if project not in MODES + (None,):
                raise ValueError("The choice is ask, checked, or None to follow the app-wide one.")
            if project is None:
                cur.pop("mode", None)
            else:
                cur["mode"] = project
        if daily != "keep":
            if isinstance(daily, bool) or not isinstance(daily, int) or not 1 <= daily <= DAILY_MAX:
                raise ValueError(f"A day's direct saves is a number from 1 to {DAILY_MAX}.")
            cur["daily"] = daily
        write_private(f, json.dumps(cur))
    return settings(S)


# ── what happened so far ─────────────────────────────────────────────────────────────────

def _saves(store) -> List[Dict[str, Any]]:
    return F.payloads(store, "direct_save")


def today_count(store, now: Optional[datetime] = None) -> int:
    day = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d")
    return sum(1 for p in _saves(store) if str(p.get("at") or "")[:10] == day)


def _state(store) -> Dict[str, Dict[str, Any]]:
    """{pid: {save, undone, touched: set of block / date ids the person has edited since}} in the log's order."""
    return _fold(F.payloads(store, ("layout", "direct_save", "direct_undo", "date_edit", "date_remove")))


def _fold(evs: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    owner: Dict[str, str] = {}                    # block / date id -> pid
    # cg333: a block an AI app added WITHOUT asking (its own later direct save) is not the person's edit
    by_app = {b for p in evs if p.get("action") == "direct_save" for b in (p.get("blocks") or [])}
    for p in evs:
        a = p.get("action")
        if a == "direct_save":
            out[p["pid"]] = {"save": p, "undone": bool(p.get("removed")), "touched": set()}   # cg335: removed = forgotten
            for i in (p.get("blocks") or []) + (p.get("dates") or []) + (p.get("tabs") or []):
                owner[i] = p["pid"]
        elif a == "direct_undo" and p.get("pid") in out:
            out[p["pid"]]["undone"] = True
        elif a == "layout":
            for op in p.get("ops") or []:
                if not isinstance(op, dict):
                    continue
                t = op.get("op")
                if t in ("block_edit", "block_remove") and op.get("block") in owner:
                    out[owner[op["block"]]]["touched"].add(op["block"])
                elif t in ("tab_rename", "tab_remove") and op.get("tab") in owner:
                    out[owner[op["tab"]]]["touched"].add(op["tab"])
                elif t == "block_add" and op.get("tab") in owner and (op.get("block") or {}).get("id") not in by_app:
                    out[owner[op["tab"]]]["touched"].add(op["tab"])       # the person put something on a tab it added
        elif a in ("date_edit", "date_remove") and p.get("id") in owner:
            out[owner[p["id"]]]["touched"].add(p["id"])
    return out


def marks(store) -> Dict[str, Dict[str, Any]]:
    """{block id: {pid, by, score, why, undo}} for the blocks an AI app added directly and nobody has edited."""
    out: Dict[str, Dict[str, Any]] = {}
    for pid, st in _state(store).items():
        if st["undone"]:
            continue
        s = st["save"]
        for b in s.get("blocks") or []:
            if b in st["touched"]:
                continue
            out[b] = {"pid": pid, "by": s.get("by"), "score": s.get("score"), "why": s.get("why") or [], "undo": True}
    return out


def recent(store, n: int = RECENT_MAX) -> List[Dict[str, Any]]:
    """The Overview's own "recent changes" line: what AI apps added without asking, newest first."""
    rows = []
    for pid, st in _state(store).items():
        s = st["save"]
        text = s.get("what") or ""
        if s.get("removed_for"):                   # cg335: no word of the block, only that it went and why
            text = forgotten_line(s.get("by"), s["removed_for"])
        rows.append({"id": pid, "by": s.get("by"), "at": s.get("at"), "text": text,
                     "undone": st["undone"], "undo": not st["undone"] and any(
                         b not in st["touched"] for b in (s.get("blocks") or []) + (s.get("dates") or []))})
    rows.sort(key=lambda r: str(r["at"] or ""), reverse=True)
    return rows[:n]


# ── deciding and saving ──────────────────────────────────────────────────────────────────

def refusal(S) -> Optional[str]:
    """Words when this caller may not save without asking at all (a read-only credential, a curation run)."""
    from .. import server as SRV
    r = SRV._data_write_refusal("overview_propose")
    if r is not None:
        return "this caller may not write to the page"
    try:
        from .. import sample
        if sample.is_sample(S):
            return "the sample project is not changed by an AI app"
    except Exception:  # noqa: BLE001
        pass
    return None


def decide(S, a: Dict[str, Any], *, drafted: bool = False, now: Optional[datetime] = None) -> Tuple[bool, List[str]]:
    """(save now?, the reasons it waits, in words). `a` is `confidence.gather`'s answer."""
    cfg = settings(S)
    if drafted:
        return False, []
    if not a["adds_only"]:
        return False, [a["why_not"]]
    r = refusal(S)
    if r:
        return False, [r]
    failed = list(a["failed"])
    if cfg["mode"] == "ask":
        return False, failed + ["the person asked to approve every addition"]
    if not CF.may_save(a):
        return False, failed or ["it is not checked well enough to save without asking"]
    if today_count(S._store(), now) >= cfg["daily"]:
        return False, ["today's limit of additions saved without asking is reached"]
    return True, []


def _added(pid: str, ops: List[Dict[str, Any]]) -> Dict[str, List[str]]:
    tabs, blocks = [], []
    n = len(ops)
    for i, o in enumerate(ops):
        for lo in agent.layout_ops(pid, o, i, n):
            if lo.get("op") == "tab_add":
                tabs.append(lo["tab"]["id"])
            elif lo.get("op") == "block_add":
                blocks.append(lo["block"]["id"])
    return {"tabs": tabs, "blocks": blocks}


def checked_words(a: Dict[str, Any]) -> str:
    ok = [c["say"] for c in a["checks"] if c["ok"]]
    fig = next((c for c in a["checks"] if c["check"] == "figures_cited" and c["ok"]), None)
    if fig:
        return fig["say"]
    return "nothing in it needed a source" if ok else "checked"


def where(S, tabs, ops: List[Dict[str, Any]]) -> str:
    o = ops[0]
    if o.get("type") == "add_tab":
        return o.get("title") or "a new tab"
    if o.get("type") == "add_block":
        t = next((x for x in tabs if x["id"] == o.get("tab_id")), None)
        return (t or {}).get("title") or str(o.get("tab_id"))
    return "the timeline"


def save(S, by: str, summary: str, ops: List[Dict[str, Any]], tabs, a: Dict[str, Any]) -> str:
    """Write the addition and its record in one write. Raises agent.Gone / ValueError (nothing is written)."""
    pid = "pr" + secrets.token_hex(4)
    rec = {"dates": []}
    added = _added(pid, ops)
    what = agent.describe_all(ops, 100)
    payload = {"action": "direct_save", "pid": pid, "by": " ".join(str(by or "an AI app").split())[:60],
               "summary": str(summary or "")[:300], "what": what[:200], "ops": ops, "score": a["score"],
               "why": [c["say"] for c in a["checks"] if c["ok"]][:WHY_MAX], "tabs": added["tabs"], "blocks": added["blocks"],
               "dates": rec["dates"], "doc_ids": []}
    agent.apply(S, pid, ops, tabs, also=[payload], by=by, record=rec)
    return pid


def undo(S, pid: str) -> Dict[str, int]:
    """Remove what the direct save added and nobody has edited. LookupError when there is no such save to undo."""
    from . import dates as DT, view
    store = S._store()
    st = _state(store).get(pid)
    if st is not None and st["save"].get("removed"):       # cg335: already gone, nothing written
        return {"removed": 0, "kept": 0, "note": "This section was already removed because its document was forgotten."}
    if st is None or st["undone"]:
        raise LookupError("no such addition to undo")
    s = st["save"]
    tabs = view.read(S, build=False)["page"]["tabs"]
    have_b = {b["id"] for t in tabs for b in t["blocks"]}
    have_t = {t["id"] for t in tabs}
    ops: List[Dict[str, Any]] = []
    gone = kept = 0
    for b in s.get("blocks") or []:
        if b in st["touched"] or b not in have_b:
            kept += b in st["touched"] and b in have_b
            continue
        ops.append({"op": "block_remove", "block": b})
        gone += 1
    going = {o["block"] for o in ops}
    # cg333: its own tabs, and a tab an EARLIER direct save added that only this one's blocks kept (both undone now)
    others = [t for q, o in _state(store).items() if q != pid and o["undone"] for t in o["save"].get("tabs") or []
              if t not in o["touched"]]
    for t in list(dict.fromkeys(list(s.get("tabs") or []) + others)):
        on = [b["id"] for x in tabs if x["id"] == t for b in x["blocks"]]
        if t in have_t and t not in st["touched"] and all(b in going for b in on) and (t in (s.get("tabs") or []) or on):
            ops.append({"op": "tab_remove", "tab": t})
    payloads: List[Dict[str, Any]] = []
    if ops:
        payloads.append({"action": "layout", "ops": ops, "doc_ids": []})
    live_dates = set(DT.fold(store).dates)
    for d in s.get("dates") or []:
        if d in live_dates and d not in st["touched"]:
            payloads.append({"action": "date_remove", "id": d, "doc_ids": []})
            gone += 1
    payloads.append({"action": "direct_undo", "pid": pid, "doc_ids": []})
    at = F._iso()
    if not F.write(S, store, [{"kind": PS.KIND, "actor": "person", "payload": {**p, "at": at}} for p in payloads], {}):
        raise ValueError("The project changed while this was undone. Open it again and retry.")
    return {"removed": gone, "kept": kept}


# ── cg335: a forgotten document takes an AI app's unedited addition with it ──────────────

def forgotten_line(by: Any, names: List[str]) -> str:
    who = " ".join(str(by or "an AI app").split())[:60]
    doc = ", ".join(names[:3]) if names else "a document"
    return f"A section added by {who} was removed because {doc} was forgotten."


def _doc_ids_in(o: Any, out: set) -> set:
    if isinstance(o, dict):
        if isinstance(o.get("doc_id"), str):
            out.add(o["doc_id"])
        for v in o.values():
            _doc_ids_in(v, out)
    elif isinstance(o, list):
        for v in o:
            _doc_ids_in(v, out)
    return out


def _op_ids(op: Dict[str, Any]) -> Tuple[Any, Any]:
    b = op.get("block")
    t = op.get("tab")
    return (b.get("id") if isinstance(b, dict) else b), (t.get("id") if isinstance(t, dict) else t)


def names_of_docs(S, doc_ids) -> Dict[str, str]:
    """{doc_id: file name} for the documents about to be forgotten; read BEFORE they go. Never raises."""
    try:
        from . import workspace as W
        have = W.names_of(S._store())
        return {d: have[d] for d in doc_ids if d in have}
    except Exception:  # noqa: BLE001
        return {}


def _plan(rows, ids: set, names: Dict[str, str]) -> Dict[int, Optional[Dict[str, Any]]]:
    from . import layout as L
    acts = ("layout", "direct_save", "direct_undo", "date_edit", "date_remove")
    evs = [p for _e, p in rows if p.get("action") in acts]
    st = _fold(evs)
    cites: Dict[str, set] = {}                      # block id -> documents its content cites
    for p in evs:
        if p.get("action") == "layout":
            for op in p.get("ops") or []:
                if isinstance(op, dict) and op.get("op") == "block_add" and isinstance(op.get("block"), dict):
                    cites.setdefault(str(op["block"].get("id")), set()).update(_doc_ids_in(op["block"], set()))
    going: set = set()
    hit: Dict[str, set] = {}                        # pid -> forgotten documents its removed blocks cited
    for pid, s in st.items():
        if s["undone"]:
            continue
        for b in s["save"].get("blocks") or []:
            if b not in s["touched"] and cites.get(b, set()) & ids:
                going.add(b)
                hit.setdefault(pid, set()).update(cites[b] & ids)
    if not going:
        return {}
    stub = [{"id": t, "title": t, "blocks": []} for t in sorted(L.APP_TAB_IDS)]
    now = L.apply_layout(stub, [p for p in evs if p.get("action") == "layout"])
    gone_tabs: set = set()
    for pid in hit:
        s = st[pid]
        for t in s["save"].get("tabs") or []:
            tab = next((x for x in now if x["id"] == t), None)
            on = [b["id"] for b in tab["blocks"]] if tab else []
            if tab and tab.get("custom") and t not in s["touched"] and on and all(b in going for b in on):
                gone_tabs.add(t)
    out: Dict[int, Optional[Dict[str, Any]]] = {}
    for eid, p in rows:
        a = p.get("action")
        if a == "layout":
            ops = [o for o in p.get("ops") or []]
            keep = [o for o in ops if not (isinstance(o, dict) and (_op_ids(o)[0] in going or _op_ids(o)[1] in gone_tabs))]
            if len(keep) != len(ops):
                out[eid] = {**p, "ops": keep} if keep else None
        elif a == "direct_save" and p.get("pid") in hit:
            blocks = p.get("blocks") or []
            every = bool(blocks) and all(b in going for b in blocks) and not p.get("dates")
            # the forgotten document's NAME is not kept either (a redacted document leaves no name behind,
            # as the call re-check's line learned): the record says only that a document was forgotten
            docs = ["a document"]
            out[eid] = {k: v for k, v in p.items() if k not in ("ops", "summary", "what", "why", "removed_for", "removed")} | {
                "ops": [], "summary": "", "what": "", "why": [], "removed_for": docs, "removed": bool(every)}
    return out


def forget_docs(store, doc_ids, names: Optional[Dict[str, str]] = None) -> int:
    """A document was forgotten (redacted, purged): every block an AI app saved directly that cites it and that
    the person has not edited since is removed as its Undo would, in the log itself (the layout's ops and the
    save's words go; the record stays: app, date, "removed because <document> was forgotten"). Blocks the person
    edited, wrote or approved keep today's behaviour. Process-independent; returns how many events changed."""
    ids = {str(d) for d in doc_ids or [] if d}
    fn = getattr(store, "rewrite_overview_events", None)
    if not ids or fn is None:
        return 0
    n = fn(lambda rows: _plan(rows, ids, names or {}))
    if n and hasattr(store, "secure_scrub"):
        store.secure_scrub()                       # the rewritten rows' words leave the WAL too
    return n
