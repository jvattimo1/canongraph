"""cg344 - the project map: where each project's card sits on a canvas, the named boxes (groups)
drawn round some of them, and the list of kinds a person can choose from.

THE ONE RULE OF THIS FILE: **a line is a permission; a group is a picture.** Nothing here imports or
calls `cards.link`, `cards.set_share` or anything that writes a card. Creating, moving, renaming or
deleting a group, or putting a project in one, only rewrites the layout file below, so it can never
create, change or remove a link or a sharing setting. (tests/test_cg344_project_map.py checks the
card files byte for byte.) Links are today's links (`cards.link`, `cards.card["linked"]`); this module
only READS them to draw lines.

What is stored where:
  * kind, status and note of a project  -> that project's own card (`cards.set_facts`), so they
    travel with the project;
  * positions, groups and the kinds a person added -> ONE app-wide JSON file,
    `<support dir>/project-map.json` (`CG_SUPPORT_DIR`, else the app's support folder), written whole
    to a temp file and replaced, owner-only (0600). A damaged or missing file reads as an empty map,
    never an error. Project names are the person's own content: the file stays on this Mac and
    nothing here logs a name, a kind, a note or a group.

The map READ never opens a project's store: it lists the profile folders and reads their small
cards (`cards.load`), nothing else.
"""
from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import cards

FILE_NAME = "project-map.json"
MAX_GROUPS = 40
MAX_MEMBERS = 400
MAX_CUSTOM_KINDS = 60
NAME_CHARS = 60
COORD = 100000.0                      # a position outside this is nonsense; clamp
CARD_W, CARD_H = 200.0, 104.0          # the page draws a card this size; used to find a free spot
PITCH_X, PITCH_Y = 240.0, 128.0
COLUMNS = 5
MIN_GROUP, MAX_GROUP = 120.0, 4000.0

STARTER_KINDS: Tuple[str, ...] = (
    "Technology due diligence", "Commercial due diligence", "Vendor due diligence (sell-side)",
    "Carve-out / separation", "Merger integration", "Cost take-out", "ERP implementation",
    "System selection", "IT strategy and roadmap", "Cloud or data-centre migration",
    "Operating model and organisation design", "Digital product build", "Data and AI",
    "Security assessment", "Performance improvement", "Programme management (PMO)",
    "Proposal or pursuit", "Client account", "Methods and playbooks", "Internal", "Other",
)


# ── the file ────────────────────────────────────────────────────────────────────────────────────

def path() -> Path:
    from .calls.sttmodels import support_dir
    return support_dir() / FILE_NAME


def _num(v: Any, lo: float = -COORD, hi: float = COORD) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return max(lo, min(hi, f))


def _clean_positions(raw: Any) -> Dict[str, Dict[str, float]]:
    out: Dict[str, Dict[str, float]] = {}
    if not isinstance(raw, dict):
        return out
    for k, v in raw.items():
        if not isinstance(k, str) or not isinstance(v, dict):
            continue
        x, y = _num(v.get("x")), _num(v.get("y"))
        if x is not None and y is not None:
            out[k] = {"x": x, "y": y}
    return out


def _clean_groups(raw: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(raw, list):
        return out
    seen = set()
    for g in raw[:MAX_GROUPS]:
        if not isinstance(g, dict):
            continue
        gid = cards.clean_line(g.get("id"), 40) or uuid.uuid4().hex[:10]
        if gid in seen:
            continue
        x, y = _num(g.get("x")), _num(g.get("y"))
        w, h = _num(g.get("w"), MIN_GROUP, MAX_GROUP), _num(g.get("h"), MIN_GROUP, MAX_GROUP)
        if None in (x, y, w, h):
            continue
        members = [m for m in g["members"][: MAX_MEMBERS * 4] if isinstance(m, str) and len(m) <= 400] \
            if isinstance(g.get("members"), list) else []
        seen.add(gid)
        out.append({"id": gid, "name": cards.clean_line(g.get("name"), NAME_CHARS) or "Group",
                    "x": x, "y": y, "w": w, "h": h,
                    "members": list(dict.fromkeys(members))[:MAX_MEMBERS]})
    return out


def _clean_kinds(raw: Any) -> List[str]:
    """The kinds a person ADDED (the starter list is fixed in code)."""
    out: List[str] = []
    if not isinstance(raw, list):
        return out
    low = {k.casefold() for k in STARTER_KINDS}
    for k in raw:
        if len(out) >= MAX_CUSTOM_KINDS:            # cg346: a damaged file is not read to its end
            break
        s = cards.clean_line(k, cards.KIND_CHARS)
        if s and s.casefold() not in low and s.casefold() not in {o.casefold() for o in out}:
            out.append(s)
    return out


def load() -> Dict[str, Any]:
    """The saved layout. A missing, unreadable, damaged or oddly shaped file is an empty map."""
    empty: Dict[str, Any] = {"positions": {}, "groups": [], "custom_kinds": []}
    try:
        data = json.loads(path().read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - any problem with this file is an empty map, never an error
        return empty
    if not isinstance(data, dict):
        return empty
    try:
        return {"positions": _clean_positions(data.get("positions")),
                "groups": _clean_groups(data.get("groups")),
                "custom_kinds": _clean_kinds(data.get("custom_kinds"))}
    except Exception:  # noqa: BLE001
        return empty


def save(layout: Dict[str, Any]) -> None:
    """Write the whole file to a temp file beside it (owner-only), then replace it."""
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps({"positions": layout.get("positions", {}), "groups": layout.get("groups", []),
                       "custom_kinds": layout.get("custom_kinds", [])}, indent=1, ensure_ascii=False)
    tmp = p.with_name(f"{FILE_NAME}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(body)
            f.flush()
            os.fsync(f.fileno())
        if os.name == "posix":
            os.chmod(tmp, 0o600)
        os.replace(tmp, p)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


# ── placing ─────────────────────────────────────────────────────────────────────────────────────

def _hit(ax: float, ay: float, aw: float, ah: float, bx: float, by: float, bw: float, bh: float) -> bool:
    return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah


def place_new(names: List[str], positions: Dict[str, Dict[str, float]],
              groups: List[Dict[str, Any]]) -> Dict[str, Dict[str, float]]:
    """A spot for each project with none: the first free grid slot (row by row), clear of every
    card already placed and of every group box. Deterministic for the same input. Returns only the
    NEW positions."""
    taken = [(p["x"], p["y"], CARD_W, CARD_H) for p in positions.values()]
    boxes = [(g["x"], g["y"], g["w"], g["h"]) for g in groups]
    out: Dict[str, Dict[str, float]] = {}
    slot = 0
    for n in sorted(names, key=str.casefold):
        if n in positions:
            continue
        for _ in range(100000):
            x, y = float((slot % COLUMNS) * PITCH_X), float((slot // COLUMNS) * PITCH_Y)
            slot += 1
            if not any(_hit(x, y, CARD_W, CARD_H, *t) for t in taken) and \
               not any(_hit(x, y, CARD_W, CARD_H, *b) for b in boxes):
                break
        out[n] = {"x": x, "y": y}
        taken.append((x, y, CARD_W, CARD_H))
    return out


# ── the read ────────────────────────────────────────────────────────────────────────────────────

def kinds_list(layout: Optional[Dict[str, Any]] = None) -> List[str]:
    layout = layout if layout is not None else load()
    return list(STARTER_KINDS) + list(layout.get("custom_kinds") or [])


def last_used(name: str) -> Optional[str]:
    """cg355: when a project was last asked something, as a UTC time, or None. Read from the file times
    of its question log (and its write-ahead file) with a stat: nothing is opened, nothing is read."""
    import stat as _stat
    from . import session_log
    from .profile import profile_dir
    best = 0.0
    try:
        root = profile_dir(name)
        # cg358: a real project folder (not a link) holding a topology, else "not a project"; lstat
        # throughout, so nothing outside the project's own folder is ever looked at.
        if not _stat.S_ISDIR(os.lstat(root).st_mode) or not _stat.S_ISREG(os.lstat(os.path.join(root, "topology.yaml")).st_mode):
            return None
        base = os.path.join(root, session_log.FILENAME)
    except Exception:  # noqa: BLE001
        return None
    for suffix in ("", "-wal"):
        try:
            st = os.lstat(base + suffix)
            if _stat.S_ISREG(st.st_mode):
                best = max(best, st.st_mtime)
        except OSError:
            pass
    if best <= 0:
        return None
    from datetime import datetime, timezone
    return datetime.fromtimestamp(best, timezone.utc).isoformat(timespec="seconds")


def link_use(rows: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """cg355: questions in the last 30 days that crossed each link in force. A two-way link adds both
    directions (`a` < `b`); a one-way link counts only the reader looking in the source (`a` reads `b`).
    Returns ([{"a", "b", "uses_30d"}], first day anything was counted or None). Reads one small file."""
    from . import linkuse
    try:
        n, since = linkuse.counts(30)
    except Exception:  # noqa: BLE001 - the numbers are a picture; the map still draws without them
        return [], None
    if since is None:
        return [], None
    walled = {r["name"] for r in rows if r.get("share") == "off"}   # cg358: nothing crosses a wall, so no count is shown
    out: List[Dict[str, Any]] = []
    for r in rows:
        a = r["name"]
        if a in walled:
            continue
        for o in r["links"]:
            if o in walled:
                continue
            if a.casefold() < o.casefold() or (a.casefold() == o.casefold() and a < o):
                out.append({"a": a, "b": o, "uses_30d": n.get((a, o), 0) + n.get((o, a), 0)})
        for s in r.get("reads") or []:
            if s in walled:
                continue
            out.append({"a": a, "b": s, "uses_30d": n.get((a, s), 0)})
    return out, since


def read(active: Optional[str]) -> Dict[str, Any]:
    """Everything the map screen draws. Lists the profile folders and reads each small card; it
    NEVER opens a project's store (no counts of entities or calls: the card knows how many
    documents it was written with, and that is all that is offered)."""
    from .profile import list_profiles
    names = list(list_profiles())                       # folders on disk only
    have = set(names)
    layout = load()
    cs = {n: (cards.load(n) or {}) for n in names}
    positions = {n: p for n, p in layout["positions"].items() if n in have}   # a vanished project is dropped
    groups = [dict(g, members=[m for m in g["members"] if m in have]) for g in layout["groups"]]
    fresh = place_new(names, positions, groups)
    positions.update(fresh)
    one_way = cards.one_way_state(cs, names)
    rows = []
    for n in names:
        c = cs[n]
        links = sorted({o for o in (c.get("linked") or []) if o in have and o != n}
                       | {o for o in names if o != n and n in (cs[o].get("linked") or [])},
                       key=str.casefold)
        rd = one_way[0].get(n, [])
        rb = one_way[1].get(n, [])
        row: Dict[str, Any] = {
            "name": n, "kind": c.get("kind") or None, "kind_by": c.get("kind_by"),
            "status": cards.status_of(c), "note": cards.clean_line(c.get("note"), cards.NOTE_CHARS_MAX),
            "share": cards.share_of(c), "links": links, "active": n == active,
            "reads": sorted(rd, key=str.casefold), "read_by": sorted(rb, key=str.casefold),
            "broken": [{"name": o, "side": s} for o, s in sorted(one_way[2].get(n, []), key=lambda x: (x[0].casefold(), x[1]))],
            "read": c.get("by") == "reading"}
        if isinstance(c.get("documents"), int) and not isinstance(c.get("documents"), bool):
            row["documents"] = c["documents"]
        row["last_used"] = last_used(n)
        rows.append(row)
    uses, uses_since = link_use(rows)
    return {"projects": rows, "positions": positions, "placed": sorted(fresh, key=str.casefold),
            "link_use": uses, "link_use_since": uses_since,
            "groups": groups, "kinds": kinds_list(layout), "starter_kinds": list(STARTER_KINDS),
            "statuses": list(cards.STATUSES), "active": active}


# ── the write ───────────────────────────────────────────────────────────────────────────────────

def _rename_kind(old: str, new: str) -> None:
    """Projects a person had given the old word now carry the new one."""
    from .profile import list_profiles
    for n in list_profiles():
        c = cards.load(n)
        if c and c.get("kind_by") == "person" and c.get("kind") == old:
            cards.set_facts(n, kind=new)


def write(body: Dict[str, Any]) -> Dict[str, Any]:
    """cg346: one writer at a time (the desktop engine's threads and any other process), so two
    saves cannot each read the file and the later one drop the earlier one's change."""
    with cards.writing():
        return _write(body)


def _write(body: Dict[str, Any]) -> Dict[str, Any]:
    """Apply a layout change and/or per-project facts. Raises ValueError (words for the person) on
    a request it refuses. Groups and positions touch only the layout file; `projects` touches only
    the named projects' kind, status and note (cards.set_facts) - never a link or a sharing
    setting."""
    from .profile import list_profiles
    have = set(list_profiles())
    # everything is checked before anything is written
    projects = body.get("projects")
    if projects is not None:
        if not isinstance(projects, dict):
            raise ValueError("projects must be an object of project name to its kind, status and note")
        for n, f in projects.items():
            if n not in have:
                raise ValueError("that project does not exist")
            if not isinstance(f, dict):
                raise ValueError("each project's change must be an object")
            if "status" in f and f["status"] not in cards.STATUSES:
                raise ValueError("status must be one of: " + ", ".join(cards.STATUSES))
    kinds = body.get("kinds")
    if kinds is not None and not isinstance(kinds, dict):
        raise ValueError("kinds must be an object")
    layout = load()
    changed = False
    if "positions" in body:
        if not isinstance(body["positions"], dict):
            raise ValueError("positions must be an object")
        pos = dict(layout["positions"])
        pos.update({k: v for k, v in _clean_positions(body["positions"]).items()})
        layout["positions"] = {k: v for k, v in pos.items() if k in have}
        changed = True
    if "groups" in body:
        if not isinstance(body["groups"], list):
            raise ValueError("groups must be a list")
        layout["groups"] = [dict(g, members=[m for m in g["members"] if m in have])
                            for g in _clean_groups(body["groups"])]
        changed = True
    renames: List[Tuple[str, str]] = []
    if kinds:
        custom = list(layout["custom_kinds"])
        low = lambda s: s.casefold()                                          # noqa: E731
        starters = {low(k) for k in STARTER_KINDS}
        if kinds.get("add") is not None:
            k = cards.clean_line(kinds["add"], cards.KIND_CHARS)
            if not k:
                raise ValueError("a kind needs a name")
            if low(k) not in starters and low(k) not in {low(c) for c in custom}:
                if len(custom) >= MAX_CUSTOM_KINDS:
                    raise ValueError("that is as many kinds of your own as the list holds")
                custom.append(k)
        if isinstance(kinds.get("rename"), dict):
            old = cards.clean_line(kinds["rename"].get("from"), cards.KIND_CHARS)
            new = cards.clean_line(kinds["rename"].get("to"), cards.KIND_CHARS)
            if old not in custom:
                raise ValueError("only a kind you added can be renamed")
            if not new:
                raise ValueError("a kind needs a name")
            if low(new) in starters or (low(new) in {low(c) for c in custom} and low(new) != low(old)):
                raise ValueError("there is already a kind with that name")
            custom = [new if c == old else c for c in custom]
            renames.append((old, new))
        if kinds.get("remove") is not None:
            k = cards.clean_line(kinds["remove"], cards.KIND_CHARS)
            if k not in custom:
                raise ValueError("only a kind you added can be removed")
            custom = [c for c in custom if c != k]      # projects that use it keep showing the word
        layout["custom_kinds"] = custom
        changed = True
    if changed:
        save(layout)
    for old, new in renames:
        _rename_kind(old, new)
    for n, f in (projects or {}).items():
        args = {k: f[k] for k in ("kind", "status", "note") if k in f}
        if args:
            cards.set_facts(n, **args)
    return layout


# ── REST ────────────────────────────────────────────────────────────────────────────────────────

def routes():
    """GET /v1/projects/map (read) and POST /v1/projects/map (layout, kinds, per-project kind /
    status / note). Same guards as the card route (reading.routes `rest_card`): read-only mode and
    a reader token cannot write. Linking is NOT here: it stays on /v1/reading/card."""
    import asyncio
    from starlette.requests import Request
    from starlette.responses import JSONResponse
    from starlette.routing import Route
    from . import server as S

    async def rest_map(request: Request):
        if request.method == "POST":
            if S._read_only():
                raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
            S._require_write_role()
            body = await S._rest_body(request)
            try:
                await asyncio.to_thread(write, body)
            except ValueError as e:
                return JSONResponse({"error": str(e)}, status_code=400)
        from .lanes import light
        return JSONResponse(await light(read, S._active_name()))

    return [Route("/v1/projects/map", rest_map, methods=["GET", "POST"])]
