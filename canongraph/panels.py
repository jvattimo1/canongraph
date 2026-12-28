"""Custom PANELS (cg135): a named, versioned VIEW of a saved recipe, kept in the project's log.

    panel_saved    one version of a panel: {name, title, recipe, recipe_version?, params, display
                   {type, options}, description, actor, at}
    panel_removed  the panel is retired: {name, actor, at}
    panel_proposed          (cg137) a panel an AI app PROPOSED because its client cannot ask the person
                   (MCP elicitation): the same fields as `panel_saved`. It is never shown as a panel;
                   it waits on the Overview until the person approves it there.
    panel_proposal_closed   (cg137) {proposal (the event id), name, outcome approved|declined, actor, at}

A panel is DATA, not code: it names a saved recipe (which runs in the existing read-only sandbox, no
files, no network, no writes), the parameters to run it with, and ONE display type from a fixed set
(`DISPLAYS`). CanonGraph draws it; nothing in a panel is HTML, script or a link.

The kinds follow `codemode/recipes.py`: read straight off the log (`fold`), none materializes, none
is a marker, none forces a full replay, so an incremental apply and a rebuild agree by construction.
A VERSION is a position in the log (the Nth distinct `panel_saved` of a name since its last
removal; saving the same definition again is not a new one). The log never holds a result, a row or
a quote: a panel stores no numbers, every run recomputes rows and citations from the recipe.

A panel has no freshness of its own: it INHERITS its recipe's state (fresh | stale | maybe | unrun |
edited), plus `recipe_removed` / `withheld` when the recipe is gone or was quarantined by a
redaction. `what_changed` therefore lists the recipe once (noting the panels it feeds), never a
panel and its recipe separately.

PRIVACY. Redacting a document quarantines each panel version whose title, description, parameters,
display labels or recipe name name the document or hold text found only in it (its content is
withheld, its name and display type stay), and renames a panel whose own name does. A run that
cannot be trusted draws nothing: it returns `problems`, never a half-drawn result.
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from .backends.kinds import KindHandler, register
from .codemode import recipes as _rec

SAVED = "panel_saved"
REMOVED = "panel_removed"
PROPOSED = "panel_proposed"
PROPOSAL_CLOSED = "panel_proposal_closed"
KINDS = (SAVED, REMOVED)
PROPOSAL_KINDS = (PROPOSED, PROPOSAL_CLOSED)
ALL_KINDS = KINDS + PROPOSAL_KINDS
MAX_PENDING = 20
OUTCOMES = ("approved", "declined")
RESERVED_NAMES = ("proposals",)       # a route segment (`/v1/panels/proposals`), not a panel name

NAME_RE = _rec.NAME_RE
MAX_TITLE = 80
MAX_DESC = 300
MAX_LABEL = 60
MAX_KEY = 64
MAX_COLUMNS = 12
MAX_Y = 4
MAX_PARAMS = 20
MAX_PARAMS_JSON = 2000
MAX_ROWS = 500
MAX_CHART_POINTS = 200
MAX_CELL = 300
FORMATS = ("text", "number", "currency", "percent", "date")
DISPLAYS = ("table", "list", "number", "chart", "timeline", "checklist")
CHART_KINDS = ("bar", "line")

WITHHELD_TITLE = "withheld"
WITHHELD_DESC = "withheld: referenced redacted content"

# text a panel may carry is plain words: no markup, no entity escapes, no links, no script
_FORBIDDEN = re.compile(r"[<>`\x00-\x08\x0b-\x1f\x7f]|&#?[A-Za-z0-9]+;|://|\bjavascript:|\bdata:|\bwww\.",
                        re.IGNORECASE)
_KEY_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_ .:/%$#()-]{0,63}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}(-\d{2})?([T ]\d{2}:\d{2}(:\d{2})?(Z|[+-]\d{2}:?\d{2})?)?$")
_PERIOD_RE = re.compile(r"^(FY|CY|H[12]|Q[1-4])[ -]?\d{2,4}$|^\d{4}$", re.IGNORECASE)


class PanelError(ValueError):
    def __init__(self, message: str, code: str = "invalid_request"):
        super().__init__(message)
        self.code = code


# ── validation ───────────────────────────────────────────────────────────────────────────────

def _text(v: Any, what: str, limit: int, required: bool = True) -> str:
    if not isinstance(v, str):
        raise PanelError(f"{what} must be a string")
    v = v.strip()
    if required and not v:
        raise PanelError(f"{what} is required")
    if len(v) > limit:
        raise PanelError(f"{what} is longer than {limit} characters")
    if _FORBIDDEN.search(v):
        raise PanelError(f"{what} must be plain words: no HTML, script, links or control characters")
    return v


def _key(v: Any, what: str) -> str:
    """A row key the display reads (a name the recipe's result carries): plain, short, no markup."""
    if not isinstance(v, str) or not _KEY_RE.match(v) or _FORBIDDEN.search(v):
        raise PanelError(f"{what} must name a field of the recipe's rows (letters, digits, spaces, "
                         f"'_', '.', max {MAX_KEY} characters)")
    return v


def _only(d: Any, allowed: Tuple[str, ...], what: str, required: Tuple[str, ...] = ()) -> Dict[str, Any]:
    if not isinstance(d, dict):
        raise PanelError(f"{what} must be an object")
    extra = sorted(set(d) - set(allowed))
    if extra:
        raise PanelError(f"{what} has unknown key(s) {extra}; allowed: {list(allowed)}")
    miss = [k for k in required if k not in d]
    if miss:
        raise PanelError(f"{what} needs {miss}")
    return d


def _format(v: Any, what: str) -> str:
    if v not in FORMATS:
        raise PanelError(f"{what} must be one of {', '.join(FORMATS)}")
    return v


def _currency(v: Any, what: str) -> str:
    """A currency code as the documents state it (three capital letters, e.g. EUR): shown beside
    the figure. Without one a currency figure is shown as a plain number; no symbol is invented."""
    if not isinstance(v, str) or not re.fullmatch(r"[A-Z]{3}", v):
        raise PanelError(f"{what} must be a three-letter currency code such as EUR")
    return v


def validate_display(display: Any) -> Dict[str, Any]:
    """The display, normalised, or a PanelError naming exactly what is wrong."""
    d = _only(display, ("type", "options"), "display", ("type",))
    typ = d["type"]
    if typ not in DISPLAYS:
        raise PanelError(f"display type must be one of {', '.join(DISPLAYS)}")
    o = d.get("options", {})
    if typ == "table":
        o = _only(o, ("columns",), "table options", ("columns",))
        cols = o["columns"]
        if not isinstance(cols, list) or not 1 <= len(cols) <= MAX_COLUMNS:
            raise PanelError(f"table columns must be a list of 1 to {MAX_COLUMNS} columns")
        out_cols, seen = [], set()
        for c in cols:
            c = _only(c, ("key", "label", "format", "currency"), "a table column", ("key", "label"))
            k = _key(c["key"], "a column key")
            if k in seen:
                raise PanelError(f"column {k!r} is listed twice")
            seen.add(k)
            e = {"key": k, "label": _text(c["label"], "a column label", MAX_LABEL)}
            if "format" in c:
                e["format"] = _format(c["format"], "a column format")
            if "currency" in c:
                e["currency"] = _currency(c["currency"], "a column currency")
            out_cols.append(e)
        opts: Dict[str, Any] = {"columns": out_cols}
    elif typ == "list":
        o = _only(o, ("title", "detail"), "list options", ("title",))
        opts = {"title": _key(o["title"], "the list's title key")}
        if "detail" in o:
            opts["detail"] = _key(o["detail"], "the list's detail key")
    elif typ == "number":
        o = _only(o, ("value", "label", "format", "currency"), "number options", ("value", "label"))
        opts = {"value": _key(o["value"], "the number's value key"),
                "label": _text(o["label"], "the number's label", MAX_LABEL)}
        if "format" in o:
            opts["format"] = _format(o["format"], "the number's format")
        if "currency" in o:
            opts["currency"] = _currency(o["currency"], "the number's currency")
    elif typ == "chart":
        o = _only(o, ("kind", "x", "y", "format", "currency"), "chart options", ("kind", "x", "y"))
        if o["kind"] not in CHART_KINDS:
            raise PanelError(f"chart kind must be one of {', '.join(CHART_KINDS)}")
        ys = o["y"] if isinstance(o["y"], list) else [o["y"]]
        if not 1 <= len(ys) <= MAX_Y:
            raise PanelError(f"a chart plots 1 to {MAX_Y} y keys")
        opts = {"kind": o["kind"], "x": _key(o["x"], "the chart's x key"),
                "y": [_key(y, "a chart y key") for y in ys]}
        if len(set(opts["y"])) != len(opts["y"]):
            raise PanelError("a chart y key is listed twice")
        if "format" in o:
            opts["format"] = _format(o["format"], "the chart's format")
        if "currency" in o:
            opts["currency"] = _currency(o["currency"], "the chart's currency")
    elif typ == "timeline":
        o = _only(o, ("date", "label"), "timeline options", ("date", "label"))
        opts = {"date": _key(o["date"], "the timeline's date key"),
                "label": _key(o["label"], "the timeline's label key")}
    else:  # checklist
        o = _only(o, ("label", "done"), "checklist options", ("label", "done"))
        opts = {"label": _key(o["label"], "the checklist's label key"),
                "done": _key(o["done"], "the checklist's done key")}
    return {"type": typ, "options": opts}


def _plain_json(v: Any, depth: int = 0) -> bool:
    if depth > 3:
        return False
    if v is None or isinstance(v, (bool, int, float)):
        return not (isinstance(v, float) and (v != v or v in (float("inf"), float("-inf"))))
    if isinstance(v, str):
        return len(v) <= 300
    if isinstance(v, list):
        return len(v) <= 50 and all(_plain_json(x, depth + 1) for x in v)
    if isinstance(v, dict):
        return len(v) <= 20 and all(isinstance(k, str) and len(k) <= 60 and _plain_json(x, depth + 1)
                                    for k, x in v.items())
    return False


def validate_definition(d: Any) -> Dict[str, Any]:
    """A panel definition, normalised (no actor / at): name, title, description, recipe,
    recipe_version (or None), params, display. Strict: unknown keys are refused."""
    d = _only(d, ("name", "title", "description", "recipe", "recipe_version", "params", "display"),
              "a panel", ("name", "title", "recipe", "display"))
    name = d["name"]
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise PanelError("panel name must be lowercase letters, digits, '.', '_' or '-' (max 64)")
    if name in RESERVED_NAMES:
        raise PanelError(f'"{name}" is reserved; pick another panel name')
    recipe = d["recipe"]
    if not isinstance(recipe, str) or not NAME_RE.match(recipe):
        raise PanelError("recipe must be the name of a saved recipe")
    ver = d.get("recipe_version")
    if ver is not None and (isinstance(ver, bool) or not isinstance(ver, int) or ver < 1):
        raise PanelError("recipe_version must be a whole number, or left out for the version in force")
    params = d.get("params") or {}
    if not isinstance(params, dict) or len(params) > MAX_PARAMS \
            or not all(isinstance(k, str) and _rec.PARAM_NAME_RE.match(k) for k in params):
        raise PanelError("params must be an object of the recipe's parameter names and values")
    if not _plain_json(params) or len(json.dumps(params, separators=(",", ":"))) > MAX_PARAMS_JSON:
        raise PanelError("params hold plain, short values only")
    for v in params.values():
        _walk_text(v)
    return {"name": name, "title": _text(d["title"], "title", MAX_TITLE),
            "description": _text(d.get("description") or "", "description", MAX_DESC, required=False),
            "recipe": recipe, "recipe_version": ver, "params": params,
            "display": validate_display(d["display"])}


def _walk_text(v: Any) -> None:
    if isinstance(v, str):
        if _FORBIDDEN.search(v):
            raise PanelError("params must be plain values: no HTML, script or links")
    elif isinstance(v, list):
        for x in v:
            _walk_text(x)
    elif isinstance(v, dict):
        for x in v.values():
            _walk_text(x)


def _str(p, f):
    if not isinstance(p.get(f), str) or not p[f].strip():
        raise ValueError(f"panel event requires payload.{f} (a non-empty string)")


def _validate_saved(store, entity_type, entity_key, p) -> None:
    for f in ("actor", "at"):
        _str(p, f)
    body = {k: v for k, v in p.items() if k not in ("actor", "at", "quarantined")}
    try:
        validate_definition(body)
    except PanelError as exc:
        if not p.get("quarantined"):          # a withheld version keeps its place, not its content
            raise ValueError(f"invalid panel: {exc}") from None


def _validate_removed(store, entity_type, entity_key, p) -> None:
    for f in ("name", "actor", "at"):
        _str(p, f)


def _validate_closed(store, entity_type, entity_key, p) -> None:
    for f in ("name", "actor", "at"):
        _str(p, f)
    if p.get("outcome") not in OUTCOMES:
        raise ValueError(f"panel_proposal_closed requires payload.outcome in {list(OUTCOMES)}")
    if isinstance(p.get("proposal"), bool) or not isinstance(p.get("proposal"), int):
        raise ValueError("panel_proposal_closed requires payload.proposal (the proposal's event id)")


for _k, _v in ((SAVED, _validate_saved), (REMOVED, _validate_removed), (PROPOSED, _validate_saved),
               (PROPOSAL_CLOSED, _validate_closed)):
    register(KindHandler(_k, _v, is_marker=False, forces_full_replay=False, materializes=False))


# ── the log ──────────────────────────────────────────────────────────────────────────────────

def _events(store, kinds: Tuple[str, ...] = KINDS) -> List[Dict[str, Any]]:
    marks = ", ".join(["%s"] * len(kinds))
    rows = store.query(f"SELECT event_id, kind, payload FROM event_log WHERE kind IN ({marks}) "
                       "ORDER BY event_id", kinds)
    out = []
    for r in rows:
        p = r["payload"]
        if isinstance(p, str):
            try:
                p = json.loads(p)
            except ValueError:
                continue
        if isinstance(p, dict):
            q = dict(p)
            q["event_id"] = int(r["event_id"])
            q["_kind"] = r["kind"]
            out.append(q)
    return out


_SAME_KEYS = ("title", "description", "recipe", "recipe_version", "params", "display")


def fold(store) -> Dict[str, Dict[str, Any]]:
    """{name: panel} as of the end of the log: the definition in force plus `version`,
    `versions[{version, at, actor, event_id}]`, `saved_at`, `quarantined`."""
    out: Dict[str, Dict[str, Any]] = {}
    for e in _events(store):
        name = e.get("name")
        if not isinstance(name, str):
            continue
        if e["_kind"] == REMOVED:
            out.pop(name, None)
            continue
        cur = out.get(name)
        d = {k: e.get(k) for k in _SAME_KEYS}
        d["description"] = d["description"] or ""
        d["params"] = d["params"] or {}
        d["display"] = d["display"] or {"type": "table", "options": {}}
        if cur and all(cur[k] == d[k] for k in _SAME_KEYS) \
                and bool(cur["quarantined"]) == bool(e.get("quarantined")):
            continue
        v = (cur["version"] if cur else 0) + 1
        versions = (cur["versions"] if cur else []) + [{
            "version": v, "at": e.get("at"), "actor": e.get("actor"), "event_id": e["event_id"]}]
        out[name] = {"name": name, **d, "version": v, "versions": versions,
                     "saved_at": e.get("at"), "actor": e.get("actor"), "event_id": e["event_id"],
                     "quarantined": bool(e.get("quarantined"))}
    return out


def get(store, name: str) -> Dict[str, Any]:
    allp = fold(store)
    nm = _rec.slug(name)
    if nm not in allp:
        near = [k for k in allp if nm and nm in k]
        raise PanelError(f'no panel "{name}"' + (f" (did you mean {', '.join(near[:4])}?)" if near else "")
                         + ". panels() lists what is saved.", "not_found")
    return allp[nm]


def names_by_recipe(store) -> Dict[str, List[str]]:
    out: Dict[str, List[str]] = {}
    for n, p in sorted(fold(store).items()):
        if not p["quarantined"]:
            out.setdefault(p["recipe"], []).append(n)
    return out


def _append(store, actor: str, kind: str, payload: Dict[str, Any]) -> int:
    return _rec._append(store, actor, kind, payload)


def verify_recipe(store, d: Dict[str, Any]) -> None:
    """The recipe (and pinned version) exists and the params fit its parameter list."""
    try:
        rec = _rec.get(store, d["recipe"], d["recipe_version"])
        _rec.bind_params(rec, d["params"])
    except _rec.RecipeError as exc:
        raise PanelError(str(exc), exc.code) from None


def record_save(store, actor: str, definition: Dict[str, Any]) -> Dict[str, Any]:
    """Append a `panel_saved` event (a no-op when the version in force is identical). The recipe
    must exist (and the pinned version too) and the params must fit its parameter list."""
    d = validate_definition(definition)
    verify_recipe(store, d)
    cur = fold(store).get(d["name"])
    if cur and not cur["quarantined"] and all(cur[k] == d[k] for k in _SAME_KEYS):
        return cur
    _append(store, actor, SAVED, {**d, "actor": actor or "assistant", "at": _rec.now()})
    return fold(store)[d["name"]]


def record_remove(store, actor: str, name: str) -> None:
    nm = _rec.slug(name)
    if nm not in fold(store):
        raise PanelError(f'no panel "{name}"', "not_found")
    _append(store, actor, REMOVED, {"name": nm, "actor": actor or "assistant", "at": _rec.now()})


# ── proposals (cg137): a panel an AI app proposed because its client cannot ask the person ───

PROPOSAL_REFUSED_FULL = (f"{MAX_PENDING} panel proposals are already waiting for the person's answer. "
                         "Tell them to open CanonGraph, Overview, and approve or decline some; "
                         "nothing was proposed.")
PROPOSED_NOTE = ("I've proposed the panel; open CanonGraph \u2192 Overview to approve it.")


def _closed_ids(store) -> set:
    return {int(e["proposal"]) for e in _events(store, (PROPOSAL_CLOSED,))
            if isinstance(e.get("proposal"), int)}


def pending(store) -> List[Dict[str, Any]]:
    """The proposals still waiting, oldest first: one per name (a newer proposal for a name
    replaces the older one), none already answered. `id` is the proposal event's id."""
    closed = _closed_ids(store)
    cur: Dict[str, Dict[str, Any]] = {}
    for e in _events(store, (PROPOSED,)):
        name = e.get("name")
        if isinstance(name, str):
            cur[name] = e             # a newer proposal replaces the older one, answered or not
    cur = {n: e for n, e in cur.items() if e["event_id"] not in closed}
    out = []
    saved = fold(store)
    for name, e in sorted(cur.items(), key=lambda kv: kv[1]["event_id"]):
        quar = bool(e.get("quarantined"))
        d = {k: e.get(k) for k in _SAME_KEYS}
        d["description"] = d["description"] or ""
        d["params"] = d["params"] or {}
        d["display"] = d["display"] or {"type": "table", "options": {}}
        item: Dict[str, Any] = {
            "id": e["event_id"], "name": name, "title": e.get("title") or name,
            "proposed_by": e.get("actor"), "proposed_at": e.get("at"),
            "replaces_existing": name in saved, "withheld": quar}
        if quar:
            item.update(description="", display={"type": (d["display"] or {}).get("type")},
                        shows="a withheld panel", runs="", recipe=None, params={})
        else:
            item.update(description=d["description"], display=d["display"], recipe=d["recipe"],
                        recipe_version=d["recipe_version"], params=d["params"],
                        shows=describe_shown(d["display"]), runs=_runs_text(d))
        out.append(item)
    return out


def _runs_text(d: Dict[str, Any]) -> str:
    pin = f" (version {d['recipe_version']})" if d.get("recipe_version") else ""
    par = (" with " + ", ".join(f"{k} = {json.dumps(v)}" for k, v in sorted((d.get("params") or {}).items()))) \
        if d.get("params") else ""
    return f'the saved script "{d["recipe"]}"{pin}{par}'


def _proposal(store, pid: Any) -> Dict[str, Any]:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        raise PanelError("no such proposal", "not_found") from None
    for e in _events(store, (PROPOSED,)):
        if e["event_id"] == pid:
            break
    else:
        raise PanelError("no such proposal", "not_found")
    if not any(p["id"] == pid for p in pending(store)):
        raise PanelError("that proposal was already answered or replaced by a newer one", "not_found")
    return e


def propose(store, actor: str, definition: Dict[str, Any]) -> Dict[str, Any]:
    """Record a proposal (no panel is made). The definition and recipe are checked as for a save;
    a newer proposal for the same name replaces the older; at most MAX_PENDING wait at once."""
    d = validate_definition(definition)
    verify_recipe(store, d)
    wait = pending(store)
    if len(wait) >= MAX_PENDING and not any(p["name"] == d["name"] for p in wait):
        raise PanelError(PROPOSAL_REFUSED_FULL, "too_many_proposals")
    eid = _append(store, actor, PROPOSED, {**d, "actor": actor or "assistant", "at": _rec.now()})
    return next(p for p in pending(store) if p["id"] == eid)


def _close(store, actor: str, e: Dict[str, Any], outcome: str) -> None:
    _append(store, actor, PROPOSAL_CLOSED, {"proposal": e["event_id"], "name": e["name"],
                                            "outcome": outcome, "actor": actor or "person",
                                            "at": _rec.now()})


def approve(store, actor: str, pid: Any) -> Dict[str, Any]:
    """The person's yes: the proposal becomes a `panel_saved` (same checks as a direct save), then
    is closed as approved. A proposal withheld by a redaction cannot be approved."""
    e = _proposal(store, pid)
    if e.get("quarantined"):
        raise PanelError("this proposal was withheld because it referenced a document that was "
                         "removed; ask your AI app to propose it again", "withheld")
    body = {k: e.get(k) for k in ("name", "title", "description", "recipe", "recipe_version",
                                  "params", "display")}
    try:
        p = record_save(store, actor, body)
    except PanelError as exc:      # the proposal is there; what it runs is not: not a "no such proposal"
        raise PanelError(str(exc), "invalid_request") from None
    _close(store, actor, e, "approved")
    return p


def decline(store, actor: str, pid: Any) -> Dict[str, Any]:
    e = _proposal(store, pid)
    _close(store, actor, e, "declined")
    return {"declined": e["name"]}


def preview(S, pid: Any) -> Dict[str, Any]:
    """What the proposal would draw, run read-only (no run is recorded, nothing is saved)."""
    store = S._store()
    e = _proposal(store, pid)
    if e.get("quarantined"):
        raise PanelError("this proposal was withheld because it referenced a document that was "
                         "removed", "withheld")
    d = validate_definition({k: e.get(k) for k in ("name", "title", "description", "recipe",
                                                   "recipe_version", "params", "display")})
    probe = {**d, "quarantined": False, "version": 0, "versions": [], "saved_at": None}
    try:
        verify_recipe(store, d)
        return _run(S, store, probe, record=False)
    except PanelError as exc:
        return _result(probe, "unknown", [str(exc)])
    except Exception as exc:  # noqa: BLE001
        return _result(probe, "unknown", [f"the panel could not run: {type(exc).__name__}: "
                                          f"{str(exc)[:200]}"])


# ── plain words for the person (the approval prompt, the lists) ──────────────────────────────

_SHOWS = {"table": "a table", "list": "a list", "number": "a single number", "chart": "a chart",
          "timeline": "a timeline", "checklist": "a checklist"}


def describe_shown(display: Dict[str, Any]) -> str:
    t, o = display.get("type"), display.get("options") or {}
    if t == "table":
        return "a table with the columns " + ", ".join(c["label"] for c in o.get("columns", []))
    if t == "chart":
        return f"a {o.get('kind')} chart of {', '.join(o.get('y', []))} by {o.get('x')}"
    if t == "number":
        return f"the single number \"{o.get('label')}\""
    if t == "list":
        return f"a list of {o.get('title')}" + (f" with {o['detail']} beneath" if o.get("detail") else "")
    if t == "timeline":
        return f"a timeline of {o.get('label')} by {o.get('date')}"
    if t == "checklist":
        return f"a checklist of {o.get('label')}, ticked by {o.get('done')}"
    return _SHOWS.get(t, "a panel")


def approval_text(definition: Dict[str, Any]) -> str:
    """What the person is told before a panel is saved: what it will show and which recipe runs."""
    try:
        d = validate_definition(definition)
    except PanelError as exc:
        return f"save a panel (its definition is not valid yet: {exc})"
    pin = f" (version {d['recipe_version']})" if d["recipe_version"] else ""
    par = (" with " + ", ".join(f"{k} = {json.dumps(v)}" for k, v in sorted(d["params"].items()))) \
        if d["params"] else ""
    return (f"add the panel \"{d['title']}\" to the Panels area. It will show "
            f"{describe_shown(d['display'])}, and every time it opens it runs the saved recipe "
            f"\"{d['recipe']}\"{pin}{par} on this project's documents (read-only, no network)"
            + (f". Purpose: {d['description']}" if d["description"] else ""))


def removal_text(store, name: str) -> str:
    try:
        p = get(store, name)
    except PanelError:
        return f"remove the panel \"{name}\" (there is no such panel)"
    shown = "a withheld panel" if p["quarantined"] else describe_shown(p["display"])
    return (f"remove the panel \"{p['title']}\" ({shown}) from the Panels area. "
            f"The recipe it runs stays")


# ── state ────────────────────────────────────────────────────────────────────────────────────

def _recipe_for(store, p: Dict[str, Any], recipes: Dict[str, Dict[str, Any]]
                ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """(the recipe the panel runs, why not). `why` is `recipe_removed` or `withheld`."""
    r = recipes.get(p["recipe"])
    if r is None:
        return None, "recipe_removed"
    pin = p.get("recipe_version")
    if pin and pin != r["version"]:
        try:
            r = _rec.get(store, p["recipe"], pin)
        except _rec.RecipeError:
            return None, "recipe_removed"
    if r["code"] == _rec.WITHHELD_CODE:
        return None, "withheld"
    return r, None


def state_of(store, p: Dict[str, Any], recipes: Optional[Dict[str, Dict[str, Any]]] = None,
             memo: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """{state, ...what changed}: the recipe's own state, or recipe_removed / withheld. A panel
    pinned to an older version than the recipe's is `edited` (the recipe has moved on)."""
    if p["quarantined"]:
        return {"state": "withheld", "last_run": None}
    recipes = _rec.fold(store) if recipes is None else recipes
    r, why = _recipe_for(store, p, recipes)
    if why:
        return {"state": why, "last_run": None}
    live = recipes[p["recipe"]]
    st = _rec.status(store, live, memo)
    if p.get("recipe_version") and p["recipe_version"] != live["version"]:
        st = dict(st, state="edited")
    return st


def _summary(store, p, recipes, memo) -> Dict[str, Any]:
    st = state_of(store, p, recipes, memo)
    out: Dict[str, Any] = {"name": p["name"], "version": p["version"], "state": st["state"],
                           "recipe": None if p["quarantined"] else p["recipe"],
                           "saved_at": p["saved_at"]}
    if p["quarantined"]:
        out.update(title=p["title"], description="", display={"type": p["display"].get("type")},
                   withheld=True)
        return out
    out.update(title=p["title"], description=p["description"], display=p["display"],
               recipe_version=p["recipe_version"], params=p["params"])
    for k in ("changed", "removed", "figures_changed", "new_documents_total", "data_changes"):
        if st.get(k):
            out[k] = st[k]
    if st.get("last_run"):
        out["last_run_at"] = st["last_run"].get("at")
    return out


def list_panels(store) -> Dict[str, Any]:
    recipes, memo = _rec.fold(store), {}
    allp = fold(store)
    return {"panels": [_summary(store, allp[n], recipes, memo) for n in sorted(allp)],
            "count": len(allp)}


def read(store, name: str) -> Dict[str, Any]:
    """One panel: its definition, version history and state; no run."""
    p = get(store, name)
    out = _summary(store, p, _rec.fold(store), {})
    out["versions"] = [{k: v[k] for k in ("version", "at", "actor")} for v in p["versions"]]
    return out


# ── running ──────────────────────────────────────────────────────────────────────────────────

def _result(p: Dict[str, Any], state: str, problems: List[str], **kw) -> Dict[str, Any]:
    quar = p.get("quarantined")
    return {"name": p["name"], "title": p["title"],
            "display": {"type": p["display"].get("type")} if quar else p["display"],
            "rows": [], "citations": [], "state": state, "ran_at": kw.get("ran_at"),
            "truncated": False, "uncited_rows": 0, "problems": problems,
            **{k: v for k, v in kw.items() if k != "ran_at"}}


def _display_keys(display: Dict[str, Any]) -> List[str]:
    o, t = display["options"], display["type"]
    if t == "table":
        return [c["key"] for c in o["columns"]]
    if t == "list":
        return [o["title"]] + ([o["detail"]] if o.get("detail") else [])
    if t == "number":
        return [o["value"]]
    if t == "chart":
        return [o["x"]] + list(o["y"])
    if t == "timeline":
        return [o["date"], o["label"]]
    return [o["label"], o["done"]]


def _formats(display: Dict[str, Any]) -> Dict[str, str]:
    o, t = display["options"], display["type"]
    if t == "table":
        return {c["key"]: c["format"] for c in o["columns"] if c.get("format")}
    if t == "number" and o.get("format"):
        return {o["value"]: o["format"]}
    if t == "chart":
        return {y: o.get("format", "number") for y in o["y"]}
    if t == "timeline":
        return {o["date"]: "date"}
    return {}


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v \
        and v not in (float("inf"), float("-inf"))


def _bad_cell(key: str, v: Any, fmt: Optional[str], role: str) -> Optional[str]:
    if v is None:
        return None
    if isinstance(v, (dict, list)):
        return f"'{key}' holds a nested value; a row's cells must be text, numbers or true/false"
    if fmt in ("number", "currency", "percent") or role == "number":
        if not _is_num(v):
            return f"'{key}' is not a number"
    if fmt == "date" or role == "date":
        if not isinstance(v, str) or not (_DATE_RE.match(v) or (fmt == "date" and _PERIOD_RE.match(v))):
            return f"'{key}' is not a date (YYYY-MM-DD)"
    if role == "bool" and not isinstance(v, bool):
        return f"'{key}' is not true or false"
    return None


def shape(display: Dict[str, Any], result: Any) -> Dict[str, Any]:
    """{rows[{cells, cite}], truncated, uncited_rows, problems[]} for a recipe's result. Any
    problem returns NO rows: a panel is drawn whole or not at all."""
    rows = result.get("rows") if isinstance(result, dict) and "rows" in result else result
    if not isinstance(rows, list):
        return {"rows": [], "truncated": False, "uncited_rows": 0, "problems": [
            "the recipe must return an array of objects (or {rows: [...]}), "
            f"but it returned {_kind(result)}"]}
    keys = _display_keys(display)
    fmts = _formats(display)
    typ = display["type"]
    roles = {}
    if typ == "chart":
        roles.update({y: "number" for y in display["options"]["y"]})
    if typ == "timeline":
        roles[display["options"]["date"]] = "date"
    if typ == "checklist":
        roles[display["options"]["done"]] = "bool"
    if typ == "number":
        roles[display["options"]["value"]] = "number"
    problems: List[str] = []
    cap = MAX_CHART_POINTS if typ == "chart" else (1 if typ == "number" else MAX_ROWS)
    truncated = len(rows) > cap
    out: List[Dict[str, Any]] = []
    uncited = 0
    if not rows:
        return {"rows": [], "truncated": False, "uncited_rows": 0, "problems": []}
    for i, r in enumerate(rows[:cap]):
        if not isinstance(r, dict):
            problems.append(f"row {i + 1} is {_kind(r)}, not an object")
            break
        missing = [k for k in keys if k not in r]
        if missing:
            problems.append(f"row {i + 1} has no field {missing[0]!r}; the display reads {keys} "
                            f"and the row has {sorted(r)[:12]}")
            break
        cells: Dict[str, Any] = {}
        for k in keys:
            v = r[k]
            why = _bad_cell(k, v, fmts.get(k), roles.get(k, ""))
            if why:
                problems.append(f"row {i + 1}: {why}")
                break
            if isinstance(v, str) and len(v) > MAX_CELL:
                v, truncated = v[:MAX_CELL - 1] + "…", True
            cells[k] = v
        else:
            cite = None
            if isinstance(r.get("doc_id"), str) and r["doc_id"]:
                cite = {"doc_id": r["doc_id"][:200]}
                for ck in ("locator", "page"):
                    if isinstance(r.get(ck), (str, int)) and not isinstance(r.get(ck), bool):
                        cite[ck] = r[ck] if isinstance(r[ck], int) else str(r[ck])[:120]
            if cite is None:
                uncited += 1
            out.append({"cells": cells, "cite": cite})
            continue
        break
    if problems:
        return {"rows": [], "truncated": False, "uncited_rows": 0, "problems": problems[:3]}
    return {"rows": out, "truncated": truncated, "uncited_rows": uncited, "problems": []}


def _kind(v: Any) -> str:
    return ("nothing" if v is None else "text" if isinstance(v, str) else "a number"
            if _is_num(v) else "true/false" if isinstance(v, bool)
            else "an object" if isinstance(v, dict) else "an array" if isinstance(v, list) else "a value")


def run(S, name: str, record: bool = True) -> Dict[str, Any]:
    """Run the panel's recipe through the engine's recipe path (same sandbox, same citations, same
    staleness) and shape the result for its display. NEVER raises for a bad panel or a failing
    recipe: the answer is then a result with `problems` and no rows. `S` is the server module."""
    store = S._store()
    try:
        p = get(store, name)
    except PanelError as exc:
        return {"error": str(exc), "code": exc.code}
    try:
        return _run(S, store, p, record)
    except Exception as exc:  # noqa: BLE001 - a panel never raises into its caller
        return _result(p, "unknown", [f"the panel could not run: {type(exc).__name__}: "
                                      f"{str(exc)[:200]}"])


def _run(S, store, p: Dict[str, Any], record: bool) -> Dict[str, Any]:
    if p["quarantined"]:
        return _result(p, "withheld", ["this panel was withheld: it referenced a document that was "
                                       "removed. Save it again if you still want it."])
    recipes = _rec.fold(store)
    rec, why = _recipe_for(store, p, recipes)
    if why == "recipe_removed":
        return _result(p, why, [f'the recipe "{p["recipe"]}" is no longer saved, so this panel has '
                                 "nothing to show. Save the recipe again, or remove the panel."])
    if why == "withheld":
        return _result(p, why, [f'the recipe "{p["recipe"]}" was withheld because it referenced a '
                                 "document that was removed. Save the recipe again."])
    before = state_of(store, p, recipes)["state"]
    pinned_old = bool(p.get("recipe_version")) and p["recipe_version"] != recipes[p["recipe"]]["version"]
    try:
        resp, info = S._run_recipe(p["recipe"], p["params"], record=record and not pinned_old,
                                   version=p["recipe_version"])
    except _rec.RecipeError as exc:
        return _result(p, before, [str(exc)])
    ran_at = _rec.now()
    if resp.get("error"):
        e = resp["error"]
        return _result(p, before, [f"the recipe failed [{e.get('kind', 'error')}]: "
                                    f"{str(e.get('message', ''))[:300]}"], ran_at=ran_at)
    if resp.get("truncated"):
        return _result(p, before, ["the recipe returned too much to draw; make it return only the "
                                    "rows the panel shows"], ran_at=ran_at)
    shaped = shape(p["display"], resp.get("result"))
    state = state_of(store, p, _rec.fold(store))["state"] if info.get("recorded") else before
    if shaped["problems"]:
        return _result(p, state, shaped["problems"], ran_at=ran_at)
    out = _result(p, state, [], ran_at=ran_at, truncated=shaped["truncated"],
                  uncited_rows=shaped["uncited_rows"])
    out["rows"] = shaped["rows"]
    out["citations"] = resp.get("citations") or []
    if pinned_old:
        out["notes"] = [f'pinned to version {p["recipe_version"]} of the recipe; the recipe is now '
                        f'version {recipes[p["recipe"]]["version"]}']
    return out


def check(S, definition: Dict[str, Any]) -> List[str]:
    """Dry run of a definition BEFORE it is saved: the problems a run would report (none = it
    draws). Writes nothing (no run is recorded)."""
    d = validate_definition(definition)
    verify_recipe(S._store(), d)
    probe = {**d, "quarantined": False, "version": 0, "versions": [], "saved_at": None}
    res = _run(S, S._store(), probe, record=False)
    return res["problems"]


# ── redaction ────────────────────────────────────────────────────────────────────────────────

def _strings(v: Any) -> List[str]:
    if isinstance(v, str):
        return [v]
    if isinstance(v, list):
        return [s for x in v for s in _strings(x)]
    if isinstance(v, dict):
        return [s for x in v.values() for s in _strings(x)]
    return []


def _pseudo(p: Dict[str, Any]) -> Dict[str, Any]:
    """A panel payload in the shape the recipe taint check reads."""
    words = [str(p.get("title") or ""), str(p.get("description") or ""), str(p.get("recipe") or "")]
    words += _strings(p.get("display"))
    return {"name": p.get("name"), "code": "", "description": " . ".join(w for w in words if w),
            "params": [{"name": "p", "default": s} for s in _strings(p.get("params"))]}


def redaction_plan(doc_id: str, names: List[str], texts: List[str], quotes: List[str],
                   elsewhere: Callable[[str], bool],
                   rows: List[Tuple[int, str, Dict[str, Any]]]
                   ) -> Dict[int, Dict[str, Any]]:
    """{event id: rewritten payload} for the panel events when `doc_id` is redacted: a version
    whose title, description, parameters, labels or recipe name name the document or hold text found
    only in it is QUARANTINED (content withheld, name and display type kept); a panel whose NAME
    holds such a term is renamed `withheld-<random>` in all its events."""
    import secrets
    tainted, name_tainted = _rec.taint_checks(doc_id, names, texts, quotes, elsewhere)
    rename: Dict[str, str] = {}
    out: Dict[int, Dict[str, Any]] = {}
    for eid, kind, p in rows:
        name = p.get("name")
        if not isinstance(name, str):
            continue
        if name not in rename and name_tainted(name):
            rename[name] = f"withheld-{secrets.token_hex(4)}"
    for eid, kind, p in rows:
        name = p.get("name")
        if not isinstance(name, str):
            continue
        q = p
        if kind in (SAVED, PROPOSED) and not p.get("quarantined") and (tainted(_pseudo(p)) or name in rename):
            typ = (p.get("display") or {}).get("type")
            q = {"name": name, "title": WITHHELD_TITLE, "description": WITHHELD_DESC,
                 "recipe": "withheld", "recipe_version": None, "params": {},
                 "display": {"type": typ if typ in DISPLAYS else "table", "options": {}},
                 "actor": p.get("actor"), "at": p.get("at"), "quarantined": True}
        if name in rename:
            q = dict(q, name=rename[name])
        if q is not p:
            out[eid] = q
    return out
