"""cg170 — the Overview is a PAGE the person can change: tabs, each a list of blocks.

    page  = {tabs: [tab]}
    tab   = {id, title, hidden?, custom?, blocks: [block]}
    block = {id, kind, title, width, data, mark, key?, hidden?, ...}
              kind   builtin | question | panel | note | analysis
              width  full | half
              mark   documents (cited from the documents) | view (the app's judgment) | yours

`apply_layout(default, events)` is PURE: the app's default page and the person's events in order,
and the page they make. What a person does is one event with a list of ops:

    tab_add {tab: {id, title}}            tab_rename {tab, title}       tab_hide {tab, hidden}
    tab_move {tab, to | before}                    tab_remove {tab}              (a person's own tab only)
    block_add {tab, block: {id, kind, ...}, at?}                        (a question, panel, note, analysis)
    block_move {block, tab?, to | before}          block_width {block, width}    block_hide {block, hidden}
    block_remove {block}                  (a person's own block only; an app block is hidden)
    block_edit {block, text?|question?|shape?|panel?|title?|content?}   (a note's words, a question; cg324: a
                                              written section's or a diagram's content; `by` says who made it)
    restore_default {}                    everything before it is forgotten: the default page again

An op that names something that is not there is skipped (a block of an app tab that is empty today
and therefore not on the default page is simply not found); it never raises. A hidden default tab or
block stays hidden when the app later adds facts: the default page is the base, the events sit on it.
"""
from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional

WIDTHS = ("full", "half")
KINDS = ("builtin", "question", "panel", "note", "analysis", "text", "diagram")
MARKS = {"builtin": "documents", "question": "documents", "panel": "documents", "note": "yours",
         "analysis": "view", "text": "yours", "diagram": "yours"}
CONTENT_KINDS = ("text", "diagram")      # cg324: a written section and a diagram: content is checked by workspace.py
TEXT_MAX = 20000      # cg180: a note (the request is refused above it, so nothing is clipped silently)
TITLE_MAX = 120       # a tab or block title
QUESTION_MAX = 500    # a question block's text


def mark_of(kind: str) -> str:
    return MARKS.get(kind, "documents")


def _find_tab(tabs: List[Dict[str, Any]], tid: Any) -> Optional[Dict[str, Any]]:
    return next((t for t in tabs if t["id"] == tid), None)


def _find_block(tabs: List[Dict[str, Any]], bid: Any):
    for t in tabs:
        for i, b in enumerate(t["blocks"]):
            if b["id"] == bid:
                return t, i, b
    return None


def _clip(v: Any, n: int) -> str:
    return str(v or "").replace("\x00", "")[:n]


# cg173: the app's own ids. A person's block or tab may not take one: the app adds its block or
# tab later (when facts arrive), and the person's would then vanish (block_add finds the id taken)
# or merge into the app's. The page mints its own ids outside these.
APP_BLOCK_PREFIX = "b:"
APP_TAB_IDS = frozenset(("glance", "financials", "technology", "locations", "customers", "people",
                         "vendors", "requests", "week", "panels"))


def _by(v: Any) -> Optional[str]:
    t = " ".join(str(v or "").split())[:60]
    return t or None


def _new_block(raw: Dict[str, Any], at: Optional[str] = None) -> Optional[Dict[str, Any]]:
    kind = raw.get("kind")
    if kind not in KINDS or kind == "builtin" or not raw.get("id"):
        return None
    if str(raw["id"]).startswith(APP_BLOCK_PREFIX):
        return None
    b: Dict[str, Any] = {"id": str(raw["id"])[:80], "kind": kind,
                         "title": _clip(raw.get("title"), TITLE_MAX) or None,
                         "width": raw.get("width") if raw.get("width") in WIDTHS else "full",
                         "data": None, "mark": mark_of(kind), "custom": True}
    if kind == "note":
        b["text"] = _clip(raw.get("text"), TEXT_MAX)
        b["data"] = {"text": b["text"]}
    elif kind == "question":
        b["question"] = _clip(raw.get("question"), QUESTION_MAX)
        b["shape"] = raw.get("shape") if raw.get("shape") in ("value", "list", "table") else "value"
    elif kind == "panel":
        b["panel"] = _clip(raw.get("panel"), 120)
        b["data"] = {"panel": b["panel"]}
    elif kind == "analysis":
        b["analysis"] = _clip(raw.get("analysis"), 80)
    elif kind in CONTENT_KINDS:
        from . import workspace as W
        b["content"] = W.clean_content(kind, raw.get("content"))     # never a quote: the stored form has none
        b["data"] = {"content": b["content"]}
        b["by"] = _by(raw.get("by")) or "you"
        if at:
            b["at"] = at
    return b


OPS_MAX = 100          # ops one event may hold (the rest are ignored)


def check_content(op: Dict[str, Any], blk: Dict[str, Any]) -> None:
    """cg324: a written section's or a diagram's content, checked by workspace.py (ValueError: one sentence)."""
    from . import workspace as W
    if isinstance(op.get("block"), dict):
        kind, raw = blk.get("kind"), blk.get("content")
    else:
        kind, raw = op.get("kind"), op.get("content")
        if kind not in CONTENT_KINDS:
            kind = "diagram" if isinstance(raw, dict) and "type" in raw else "text"
    if kind in CONTENT_KINDS and (raw is not None or kind == "diagram"):
        W.clean_content(kind, raw, keep_quote=True)


def check_caps(ops: List[Dict[str, Any]]) -> None:
    """cg180: refuse an op whose words are over their cap, with a sentence a person can read. The
    page shows it and takes the op back. Raises ValueError."""
    def over(v: Any, cap: int) -> int:
        return len(v) if isinstance(v, str) and len(v) > cap else 0

    for op in ops:
        blk = op.get("block") if isinstance(op.get("block"), dict) else {}
        tab = op.get("tab") if isinstance(op.get("tab"), dict) else {}
        if "content" in op or "content" in blk:
            check_content(op, blk)
        for v in (op.get("text"), blk.get("text")):
            if over(v, TEXT_MAX):
                raise ValueError(f"A note can hold at most {TEXT_MAX:,} characters; this one has {len(v):,}. "
                                 "Shorten it or split it into two notes.")
        for v in (op.get("question"), blk.get("question")):
            if over(v, QUESTION_MAX):
                raise ValueError(f"A question can be at most {QUESTION_MAX} characters; this one has {len(v):,}. "
                                 "Shorten it.")
        for v in (op.get("title"), blk.get("title"), tab.get("title")):
            if over(v, TITLE_MAX):
                raise ValueError(f"A title can be at most {TITLE_MAX} characters; this one has {len(v):,}. "
                                 "Shorten it.")


def _flag(v: Any) -> bool:
    """A real boolean: the string "false" is not a yes (cg173: `bool("false")` was True)."""
    if isinstance(v, str):
        return v.strip().casefold() in ("1", "true", "yes", "on")
    return bool(v)


def _slot(items: List[Dict[str, Any]], op: Dict[str, Any], key) -> int:
    """Where a moved item goes: before the item whose id is `op["before"]` (None or an id that is
    not there: the end), else the index `op["to"]`. Ids, not positions: the page and the engine may
    not list the same tabs (one leaves out a tab with nothing to show)."""
    if "before" in op:
        i = next((k for k, x in enumerate(items) if key(x) == op["before"]), None)
        return len(items) if i is None else i
    return max(0, min(len(items), op["to"]))


def apply_op(tabs: List[Dict[str, Any]], default: List[Dict[str, Any]], op: Dict[str, Any],
             at: Optional[str] = None) -> None:
    kind = op.get("op")
    if kind == "restore_default":
        tabs[:] = copy.deepcopy(default)
    elif kind == "tab_add":
        raw = op.get("tab") or {}
        if raw.get("id") and str(raw["id"]) not in APP_TAB_IDS and not _find_tab(tabs, raw["id"]):
            tabs.append({"id": str(raw["id"])[:80], "title": _clip(raw.get("title"), TITLE_MAX) or "New tab",
                         "custom": True, "blocks": []})
    elif kind == "tab_rename":
        t = _find_tab(tabs, op.get("tab"))
        if t and _clip(op.get("title"), TITLE_MAX).strip():
            t["title"] = _clip(op["title"], TITLE_MAX).strip()
    elif kind == "tab_hide":
        t = _find_tab(tabs, op.get("tab"))
        if t:
            t["hidden"] = _flag(op.get("hidden", True))
    elif kind == "tab_move":
        t = _find_tab(tabs, op.get("tab"))
        if t and (isinstance(op.get("to"), int) or "before" in op):
            tabs.remove(t)
            tabs.insert(_slot(tabs, op, lambda x: x["id"]), t)
    elif kind == "tab_remove":
        t = _find_tab(tabs, op.get("tab"))
        if t and t.get("custom"):
            tabs.remove(t)
    elif kind == "block_add":
        t = _find_tab(tabs, op.get("tab"))
        raw_b = op.get("block") or {}
        b = _new_block({**raw_b, **({"by": op["by"]} if op.get("by") and not raw_b.get("by") else {})}, at)
        if t and b and not _find_block(tabs, b["id"]):
            at = op.get("at")
            t["blocks"].insert(max(0, min(len(t["blocks"]), at)) if isinstance(at, int) else len(t["blocks"]), b)
    elif kind == "block_move":
        got = _find_block(tabs, op.get("block"))
        if got and (isinstance(op.get("to"), int) or "before" in op):
            src, i, b = got
            dst = _find_tab(tabs, op.get("tab")) if op.get("tab") else src
            if dst:
                src["blocks"].pop(i)
                dst["blocks"].insert(_slot(dst["blocks"], op, lambda x: x["id"]), b)
    elif kind == "block_width":
        got = _find_block(tabs, op.get("block"))
        if got and op.get("width") in WIDTHS:
            got[2]["width"] = op["width"]
    elif kind == "block_hide":
        got = _find_block(tabs, op.get("block"))
        if got:
            got[2]["hidden"] = _flag(op.get("hidden", True))
    elif kind == "block_remove":
        got = _find_block(tabs, op.get("block"))
        if got:
            t, i, b = got
            if b.get("custom"):
                t["blocks"].pop(i)
            else:
                b["hidden"] = True
    elif kind == "block_edit":
        got = _find_block(tabs, op.get("block"))
        if got:
            b = got[2]
            if b["kind"] == "note" and "text" in op:
                b["text"] = _clip(op["text"], TEXT_MAX)
                b["data"] = {"text": b["text"]}
            if b["kind"] in CONTENT_KINDS and b.get("custom") and "content" in op:
                from . import workspace as W
                b["content"] = W.clean_content(b["kind"], op["content"])
                b["data"] = {"content": b["content"]}
                b["by"] = _by(op.get("by")) or b.get("by") or "you"
                if at:
                    b["at"] = at
            if b["kind"] == "question":
                if "question" in op:
                    b["question"] = _clip(op["question"], QUESTION_MAX)
                if op.get("shape") in ("value", "list", "table"):
                    b["shape"] = op["shape"]
            if b["kind"] == "panel" and "panel" in op and _clip(op["panel"], 120).strip():
                b["panel"] = _clip(op["panel"], 120).strip()      # cg174: re-point at another panel
                b["data"] = {"panel": b["panel"]}
            if "title" in op and b.get("custom"):
                b["title"] = _clip(op["title"], TITLE_MAX) or None


def apply_layout(default: List[Dict[str, Any]], events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """PURE. The tabs the person sees: `default` (a list of tabs) with their layout `events` (each
    {ops: [op]} or one op) applied in order. `default` is not changed."""
    tabs = copy.deepcopy(default)
    for ev in events or []:
        at = ev.get("at") if isinstance(ev, dict) and isinstance(ev.get("at"), str) else None
        ops = ev.get("ops") if isinstance(ev, dict) and isinstance(ev.get("ops"), list) else [ev]
        for op in ops[:OPS_MAX]:
            if isinstance(op, dict):
                try:
                    apply_op(tabs, default, op, at)
                except Exception:  # noqa: BLE001 - a malformed op never breaks the page
                    continue
    return tabs


def saved_form(tabs: List[Dict[str, Any]], default: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The page branch's `SavedLayout` ({v: 1, tabs: [{id, title?, hidden?, custom?, blocks: [...]}]},
    no data), or None when the page is the default one."""
    def strip(ts):
        out = []
        for t in ts:
            blocks = []
            for b in t["blocks"]:
                d = {"id": b["id"], "kind": b["kind"], "width": b.get("width")}
                for k in ("key", "hidden", "question", "shape", "panel", "text", "analysis", "content", "by", "at"):
                    if b.get(k) not in (None, False, ""):
                        d[k] = b[k]
                blocks.append(d)
            e = {"id": t["id"], "title": t.get("title"), "blocks": blocks}
            for k in ("hidden", "custom"):
                if t.get(k):
                    e[k] = True
            out.append(e)
        return out
    a, b = strip(tabs), strip(default)
    return None if a == b else {"v": 1, "tabs": a}
