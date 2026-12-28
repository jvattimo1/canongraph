"""cg199 — what an AI app can do with the Overview: READ its structure and PROPOSE a change.

The same approval model as Panels: the AI proposes, the person approves in the app. Nothing here
writes to the page. A proposal is checked with the page's own validators (`layout.check_caps`, the
dates' `parse` / `clean_*`), recorded by `personal.propose`, shown on the page as a card, and applied
only by `personal.answer_proposal` (the person's click) through the same layout / dates functions
as the person's own edits. Text in a proposal is data: no markup, no link, no script. Nothing here
calls a model or starts a build.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from . import dates as DT, layout as L, personal as PS

PENDING_MAX = 20                 # proposals that may wait per project
SUMMARY_MAX = 300                # what the person reads on the approval card
TAB_BLOCKS_MAX = 10              # blocks a proposed tab may bring
READ_TEXT_MAX = 6000             # the plain-text read
OPS_PER_PROPOSAL = 12            # cg309: one proposal may carry several ops (approved or declined as a whole)
OP_TYPES = ("add_tab", "add_block", "rename_tab", "edit_note", "add_date",
            "hide_tab", "show_tab", "move_tab", "hide_block", "show_block", "move_block", "set_width",
            "rename_block", "edit_question", "remove_block", "remove_tab", "restore_default", "correct_fact", "remove_row",
            "edit_content")
POSITION_MAX = 500               # a position (`to`) beyond this is not a position
BLOCK_KINDS = ("note", "question", "panel", "text", "diagram")   # the kinds a person can add themselves (layout.KINDS
#                                                 minus builtin, and analysis, which only the page's own button makes)

PROPOSED = ("Proposed. The user approves it in CanonGraph \u2192 Overview. Do not say it is done.")

_MARKUP = re.compile(r"<\s*/?\s*[a-zA-Z!?]|(?i:\bjavascript\s*:|\bvbscript\s*:|\bhttps?\s*:\s*//|\bwww\.|\bdata\s*:\s*\w+/)")
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
# cg202: characters that change how text READS without being seen: bidi embeddings / overrides /
# isolates / marks, zero-width spaces and joiners, the BOM, soft hyphen. An approval card must read
# as what is stored, so they are removed from everything an AI app proposes.
_INVISIBLE = re.compile(r"[\u00ad\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u206f\ufeff]")


def _visible(v: Any) -> Any:
    return _INVISIBLE.sub("", v) if isinstance(v, str) else v


class Gone(ValueError):
    """The thing a proposal points at is no longer there: it can only be dismissed."""


def _on_timeline(store, date: Any, label: Any) -> bool:
    """cg202: the same date with the same label is already on the person's timeline."""
    key = " ".join(str(label or "").split()).casefold()
    return any(r.get("date") == date and " ".join(str(r.get("label") or "").split()).casefold() == key
               for r in DT.serve(store))


# ── the words ────────────────────────────────────────────────────────────────────────────

def _clean(v: Any, what: str, cap: int, *, required: bool = True, multiline: bool = False) -> Optional[str]:
    """One piece of text, checked: a string, no control characters, no markup / link / script, not over
    `cap` (the page's own caps), not empty when required. Returns it cleaned; raises ValueError."""
    if v is None or (isinstance(v, str) and not v.strip()):
        if required:
            raise ValueError(f"The {what} is missing.")
        return None
    if not isinstance(v, str):
        raise ValueError(f"The {what} must be text.")
    t = _visible(v).replace("\r\n", "\n").replace("\r", "\n")
    t = _CTRL.sub(" ", t)
    t = t.strip() if multiline else " ".join(t.split())
    if _MARKUP.search(t):
        raise ValueError(f"The {what} may not contain HTML, a link or a script: write plain text.")
    if len(t) > cap:
        raise ValueError(f"The {what} can be at most {cap:,} characters; this one has {len(t):,}. Shorten it.")
    return t


def _title(v: Any, what: str = "title", required: bool = True) -> Optional[str]:
    return _clean(v, what, L.TITLE_MAX, required=required)


def _tab_of(tabs: List[Dict[str, Any]], tid: Any) -> Dict[str, Any]:
    t = L._find_tab(tabs, tid)
    if t is None:
        have = ", ".join(f'{x["id"]} ("{x.get("title") or x["id"]}")' for x in tabs[:12])
        raise ValueError(f'There is no tab "{str(tid)[:80]}" on the Overview. Tabs: {have or "none yet"}. '
                         'manage(action="overview") lists them.')
    return t


def _content_spec(S, kind: str, raw: Any) -> Dict[str, Any]:
    """cg324: a written section's or a diagram's content as it will be stored: cleaned with the page's own
    cleaners, every citation a document of this project and every quote found in it (`S` None: not sealed)."""
    from . import workspace as W
    c = W.clean_content(kind, raw, keep_quote=True)
    if kind == "text" and not c["blocks"]:
        raise ValueError("A written section needs at least one heading, paragraph, list or table.")
    if kind == "diagram" and not (c.get("nodes") or c.get("items")):
        raise ValueError("A diagram needs at least one box (or, for a two-by-two, one item).")
    return W.seal(S, kind, c) if S is not None else c


def _block_spec(store, raw: Any, *, panels_ok: bool = True, S=None) -> Dict[str, Any]:
    """A block a person can add: {kind: note, title?, text} | {kind: question, text} | {kind: panel,
    panel} | {kind: text, title?, content: {blocks}} | {kind: diagram, title?, content: {type, ...}}. Returned
    in the layout's own words (a question's text is `question`)."""
    if not isinstance(raw, dict):
        raise ValueError("A block is an object: {kind: note | question | panel | text | diagram, ...}.")
    kind = raw.get("kind")
    if kind not in BLOCK_KINDS:
        raise ValueError(f'A block can be a note, a question or a panel, a written section (text) or a diagram '
                         f'(not "{str(kind)[:30]}"); the app\'s own blocks and analyses are not added by an AI app.')
    if kind in ("text", "diagram"):
        c = raw.get("content")
        if c is None:
            c = ({"blocks": raw["blocks"]} if kind == "text" and "blocks" in raw
                 else {k: v for k, v in raw.items() if k not in ("kind", "title")} if kind == "diagram" else None)
        out = {"kind": kind, "content": _content_spec(S, kind, c)}
        t = _title(raw.get("title"), f"{'section' if kind == 'text' else 'diagram'}'s title", required=False)
        if t:
            out["title"] = t
        return out
    if kind == "note":
        out = {"kind": "note", "text": _clean(raw.get("text"), "note's text", L.TEXT_MAX, multiline=True)}
        t = _title(raw.get("title"), "note's title", required=False)
        if t:
            out["title"] = t
        return out
    if kind == "question":
        q = _clean(raw.get("text", raw.get("question")), "question", L.QUESTION_MAX)
        out = {"kind": "question", "question": q}
        if raw.get("shape") not in (None, ""):                 # cg313: how the answer is shaped (default: one value)
            if raw["shape"] not in QUESTION_SHAPES:
                raise ValueError(f'shape must be one of {", ".join(QUESTION_SHAPES)} (not "{str(raw["shape"])[:20]}").')
            out["shape"] = raw["shape"]
        return out
    name = _clean(raw.get("panel"), "panel's name", 120)
    from .. import panels as _pn
    try:
        got = _pn.get(store, name)
    except _pn.PanelError:
        raise ValueError(f'There is no saved panel "{name}". Only a panel the user already has can be put '
                         'on the Overview; manage(action="panels") lists them.') from None
    return {"kind": "panel", "panel": got["name"]}


QUESTION_SHAPES = ("value", "list", "table")


def _name(x: Dict[str, Any]) -> str:
    return " ".join(str(x.get("title") or x.get("id") or "").split())[:80]


def _block_of(tabs: List[Dict[str, Any]], bid: Any) -> Dict[str, Any]:
    got = L._find_block(tabs, bid)
    if got is None:
        raise ValueError(f'There is no block "{str(bid)[:80]}" on the Overview. '
                         'manage(action="overview") lists the blocks and their ids.')
    return got[2]


def _owner(tabs: List[Dict[str, Any]], bid: str) -> Dict[str, Any]:
    return L._find_block(tabs, bid)[0]


def _where(op: Dict[str, Any], others: List[str], what: str) -> Dict[str, Any]:
    """Where a moved tab or block goes: `to` (a position, 0 is first) or `before` (the id of the {what} it
    goes in front of); exactly one."""
    has_to, has_before = op.get("to") not in (None, ""), op.get("before") not in (None, "")
    if has_to == has_before:
        raise ValueError(f'A move needs exactly one of "to" (a position, 0 is first) or "before" (the id of the '
                         f"{what} it goes in front of).")
    if has_to:
        to = op["to"]
        if isinstance(to, bool) or not isinstance(to, int) or not 0 <= to <= POSITION_MAX:
            raise ValueError(f'"to" is a whole number from 0 (first) to {POSITION_MAX}.')
        return {"to": to}
    if op["before"] not in others:
        raise ValueError(f'There is no {what} "{str(op["before"])[:80]}" to go in front of there.')
    return {"before": op["before"]}


def _cells(S) -> Dict[str, Dict[str, Any]]:
    """The page's facts as a correction names them ({fact id: {slot, value, source, doc_id, label}})."""
    from . import view
    base = view.saved(S)
    if base is None:
        raise ValueError("The overview is not built yet, so there is no fact to correct.")
    from . import account as _AC
    return _AC.cells_with_filed(S, base)        # cg374: a correction whose row key moved is found where it is filed


SENTIMENT_REFUSED = ("A person's sentiment can only be set by the person, on the page. "
                     "An AI app cannot propose or change it.")


def _is_sentiment_target(fid: Any, cells: Optional[Dict[str, Any]] = None) -> bool:
    """cg374: does a correction name a person's sentiment (or the words it rests on)? Decided from the id's own
    form first (a cell id ends `#sentiment` / `#sentiment_as_written`), so the answer never depends on whether the
    cell exists or what it holds; then from the page's slot."""
    from . import account as _AC
    f = str(fid or "")
    if f.endswith(("#sentiment", "#sentiment_as_written")):
        return True
    return bool(cells and _AC.is_sentiment_slot((cells.get(f) or {}).get("slot")))


def _fact_op(S, op: Dict[str, Any]) -> Dict[str, Any]:
    """correct_fact: what the person can do on a row or a value (`personal.correct`): a value, a note,
    and the document the fact rests on (taken from the page, never from the proposer)."""
    fid = str(op.get("fact_id") or "")[:120]
    if _is_sentiment_target(op.get("fact_id")):           # cg374: before ANY lookup or comparison
        raise ValueError(SENTIMENT_REFUSED)
    if _is_sentiment_target(fid, _cells(S)):
        raise ValueError(SENTIMENT_REFUSED)
    f = _cells(S).get(fid)
    if f is None:
        raise ValueError(f'There is no fact "{fid[:80]}" on the Overview. manage(action="overview", '
                         'args={"facts": true}) lists the facts that can be corrected, with their ids.')
    # cg311: the correction rests on a document of the project that exists now (it is removed with it)
    from . import factsheet as F
    if not f.get("doc_id") or f["doc_id"] not in F._live(S._store()):
        raise ValueError(f'The fact "{fid[:80]}" does not rest on a document of this project that is still there, '
                         "so it cannot be corrected by a proposal.")
    value = _clean(op.get("value"), "corrected value", 200)
    if _fold(value) == _fold(f.get("value")):
        raise ValueError("The fact already says that.")
    out: Dict[str, Any] = {"type": "correct_fact", "fact_id": fid, "value": value}
    note = _clean(op.get("note"), "note", PS.NOTE_MAX, required=False, multiline=True)
    if note:
        out["note"] = note
    out["doc_id"] = f["doc_id"]
    return out


def _row_op(S, op: Dict[str, Any]) -> Dict[str, Any]:
    """cg318 remove_row: "Wrong" on one row of a table, with one of the fixed reasons (`wrong.REASONS`). The row's
    name comes from the page, never from the proposer. Nothing is applied until the person approves."""
    from . import view, wrong as WR
    table, rid, reason = (str(op.get(k) or "")[:120] for k in ("table", "row_id", "reason"))
    if table not in WR.TABLES:
        raise ValueError("table must be one of " + ", ".join(WR.TABLES) + ".")
    if reason not in WR.REASONS:
        raise ValueError("reason must be one of " + ", ".join(WR.REASONS) + ".")
    base = view.saved(S)
    if base is None:
        raise ValueError("The overview is not built yet, so there is no row to remove.")
    note = _clean(op.get("note"), "note", WR.NOTE_MAX, required=reason == "other")
    try:
        new, _p = WR.resolve(S, base, table, rid, reason, note)
    except WR.NotOnPage:
        raise ValueError(f'There is no row "{rid[:80]}" in the {table} table of the Overview.') from None
    out: Dict[str, Any] = {"type": "remove_row", "table": table, "row_id": rid, "reason": reason, "name": new["name"]}
    if note:
        out["note"] = note
    return out


def _fold(v: Any) -> str:
    return " ".join(str(v or "").split()).casefold()


def normalize(S, tabs: List[Dict[str, Any]], op: Any) -> Dict[str, Any]:
    """The op as it will be stored, or ValueError with a sentence an AI app can relay. `tabs` is the
    page as it is now (`view.read(S, build=False)["page"]["tabs"]`)."""
    if not isinstance(op, dict):
        raise ValueError("op must be an object: {type: add_tab | add_block | rename_tab | edit_note | add_date, ...}.")
    store = S._store()
    typ = op.get("type")
    if typ == "add_tab":
        blocks = op.get("blocks") or []
        if not isinstance(blocks, list):
            raise ValueError("blocks must be a list of blocks.")
        if len(blocks) > TAB_BLOCKS_MAX:
            raise ValueError(f"A proposed tab can bring at most {TAB_BLOCKS_MAX} blocks; this one has {len(blocks)}.")
        out: Dict[str, Any] = {"type": "add_tab", "title": _title(op.get("title"), "tab's title"),
                               "blocks": [_block_spec(store, b, S=S) for b in blocks]}
    elif typ == "add_block":
        t = _tab_of(tabs, op.get("tab_id"))
        out = {"type": "add_block", "tab_id": t["id"], "block": _block_spec(store, op.get("block"), S=S)}
    elif typ == "edit_content":
        b = _block_of(tabs, op.get("block_id"))
        if b.get("kind") not in ("text", "diagram") or not b.get("custom"):
            raise ValueError("Only a written section or a diagram of the user's can be edited this way "
                             f'("{_name(b)}" is a {b.get("kind")}).')
        out = {"type": "edit_content", "block_id": b["id"], "content": _content_spec(S, b["kind"], op.get("content"))}
    elif typ == "rename_tab":
        t = _tab_of(tabs, op.get("tab_id"))
        out = {"type": "rename_tab", "tab_id": t["id"], "title": _title(op.get("title"), "new title")}
    elif typ == "edit_note":
        got = L._find_block(tabs, op.get("block_id"))
        if got is None:
            raise ValueError(f'There is no block "{str(op.get("block_id"))[:80]}" on the Overview. '
                             'manage(action="overview") lists the blocks and their ids.')
        b = got[2]
        if b.get("kind") != "note" or not b.get("custom"):
            raise ValueError("Only a note can be edited, never one of the app's own blocks or another kind "
                             f'of block ("{b.get("title") or b["id"]}" is a {b.get("kind")}).')
        out = {"type": "edit_note", "block_id": b["id"],
               "text": _clean(op.get("text"), "note's text", L.TEXT_MAX, multiline=True)}
    elif typ == "add_date":
        stored, _precision = DT.parse(op.get("date"))
        out = {"type": "add_date", "date": stored, "label": DT.clean_label(_visible(op.get("label")))}
        note = DT.clean_note(_visible(op.get("note")))
        if note:
            out["note"] = note
        raw_src = op.get("source")
        if isinstance(raw_src, dict) and isinstance(raw_src.get("where"), str):
            raw_src = {**raw_src, "where": _visible(raw_src["where"])}
        src = DT.clean_source(store, raw_src)
        if src:
            out["source"] = src
        if _on_timeline(store, out["date"], out["label"]):
            raise ValueError(f'{out["date"]} "{out["label"]}" is already on the user\'s timeline.')
        for k in ("label", "note"):
            if k in out and _MARKUP.search(out[k]):
                raise ValueError(f"The date's {k} may not contain HTML, a link or a script: write plain text.")
    elif typ in ("hide_tab", "show_tab", "remove_tab"):
        t = _tab_of(tabs, op.get("tab_id"))
        if typ == "hide_tab" and t.get("hidden"):
            raise ValueError(f'The tab "{_name(t)}" is already hidden.')
        if typ == "show_tab" and not t.get("hidden"):
            raise ValueError(f'The tab "{_name(t)}" is not hidden.')
        if typ == "remove_tab" and not t.get("custom"):
            raise ValueError(f'"{_name(t)}" is one of the app\'s own tabs: it can only be hidden (hide_tab), '
                             "never removed. Only a tab the user or an approved proposal added can be removed.")
        out = {"type": typ, "tab_id": t["id"]}
    elif typ == "move_tab":
        t = _tab_of(tabs, op.get("tab_id"))
        out = {"type": "move_tab", "tab_id": t["id"], **_where(op, [x["id"] for x in tabs if x["id"] != t["id"]],
                                                                "tab")}
    elif typ in ("hide_block", "show_block", "remove_block"):
        b = _block_of(tabs, op.get("block_id"))
        if typ == "hide_block" and b.get("hidden"):
            raise ValueError(f'The block "{_name(b)}" is already hidden.')
        if typ == "show_block" and not b.get("hidden"):
            raise ValueError(f'The block "{_name(b)}" is not hidden.')
        if typ == "remove_block" and not b.get("custom"):
            raise ValueError(f'"{_name(b)}" is one of the app\'s own blocks: it can only be hidden (hide_block), '
                             "never removed. Only a block the user or an approved proposal added can be removed.")
        out = {"type": typ, "block_id": b["id"]}
    elif typ == "move_block":
        b = _block_of(tabs, op.get("block_id"))
        dest = _tab_of(tabs, op.get("tab_id")) if op.get("tab_id") not in (None, "") else _owner(tabs, b["id"])
        out = {"type": "move_block", "block_id": b["id"]}
        if op.get("tab_id") not in (None, ""):
            out["tab_id"] = dest["id"]
        out.update(_where(op, [x["id"] for x in dest["blocks"] if x["id"] != b["id"]], "block"))
    elif typ == "set_width":
        b = _block_of(tabs, op.get("block_id"))
        w = op.get("width")
        if w not in L.WIDTHS:
            raise ValueError(f'width must be one of {", ".join(L.WIDTHS)} (not "{str(w)[:20]}").')
        if (b.get("width") or "full") == w:
            raise ValueError(f'The block "{_name(b)}" is already {w} width.')
        out = {"type": "set_width", "block_id": b["id"], "width": w}
    elif typ == "rename_block":
        b = _block_of(tabs, op.get("block_id"))
        if not b.get("custom"):
            raise ValueError(f'"{_name(b)}" is one of the app\'s own blocks: only a block the user or an approved '
                             "proposal added can be renamed.")
        out = {"type": "rename_block", "block_id": b["id"], "title": _title(op.get("title"), "new title")}
    elif typ == "edit_question":
        b = _block_of(tabs, op.get("block_id"))
        if b.get("kind") != "question" or not b.get("custom"):
            raise ValueError(f'Only a question block can be edited this way ("{_name(b)}" is a {b.get("kind")}).')
        out = {"type": "edit_question", "block_id": b["id"]}
        if op.get("text", op.get("question")) not in (None, ""):
            out["text"] = _clean(op.get("text", op.get("question")), "question", L.QUESTION_MAX)
        if op.get("shape") not in (None, ""):
            if op["shape"] not in QUESTION_SHAPES:
                raise ValueError(f'shape must be one of {", ".join(QUESTION_SHAPES)} (not "{str(op["shape"])[:20]}").')
            out["shape"] = op["shape"]
        if "text" not in out and "shape" not in out:
            raise ValueError("edit_question needs a new text, a new shape, or both.")
    elif typ == "restore_default":
        out = {"type": "restore_default"}
    elif typ == "correct_fact":
        out = _fact_op(S, op)
    elif typ == "remove_row":
        out = _row_op(S, op)
    else:
        raise ValueError(f'op.type must be one of {", ".join(OP_TYPES)} (not "{str(typ)[:40]}"). '
                         'manage(action="help", topic="overview_propose") shows an example of each.')
    L.check_caps(layout_ops("pr00000000", out))     # the page's own caps, one more time, on what will be applied
    return out


# ── what an approval applies (one code path with the person's own edits) ─────────────────

def _bid(pid: str, i: int, n: int) -> str:
    return "p" + pid[2:] + ("" if n == 1 else f"-{i}")


def _sub(pid: str, i: int, n: int) -> str:
    """cg309: the id a proposal's i-th op (of n) takes its new tab / block ids from: the proposal's own id
    for a single op (as before), else the proposal's id and the op's place, so two ops never share one."""
    return pid if n == 1 else f"{pid}-{i}"


def layout_ops(pid: str, op: Dict[str, Any], i: int = 0, n: int = 1, by: Optional[str] = None) -> List[Dict[str, Any]]:
    """The layout ops an approval writes (empty for a date or a correction). Ids come from the proposal's
    id, so approving twice never adds a second copy. cg324: with `by` (who proposed it) every op says who
    made it; a written section or a diagram keeps it as the block's `by`."""
    ops = _layout_ops(pid, op, i, n)
    if by:
        who = " ".join(str(by).split())[:60]
        ops = [{**o, "by": who} for o in ops]
    return ops


def _layout_ops(pid: str, op: Dict[str, Any], i: int = 0, n: int = 1) -> List[Dict[str, Any]]:
    typ = op.get("type")
    pid = _sub(pid, i, n)
    if typ == "edit_content":
        return [{"op": "block_edit", "block": op.get("block_id"), "content": op.get("content")}]
    if typ == "add_tab":
        tid = "t" + pid[2:]
        blocks = op.get("blocks") or []
        ops: List[Dict[str, Any]] = [{"op": "tab_add", "tab": {"id": tid, "title": op.get("title")}}]
        ops += [{"op": "block_add", "tab": tid, "block": {**b, "id": _bid(pid, k, len(blocks))}}
                for k, b in enumerate(blocks)]
        return ops
    if typ == "add_block":
        return [{"op": "block_add", "tab": op.get("tab_id"), "block": {**(op.get("block") or {}), "id": "p" + pid[2:]}}]
    if typ == "rename_tab":
        return [{"op": "tab_rename", "tab": op.get("tab_id"), "title": op.get("title")}]
    if typ == "edit_note":
        return [{"op": "block_edit", "block": op.get("block_id"), "text": op.get("text")}]
    if typ in ("hide_tab", "show_tab"):
        return [{"op": "tab_hide", "tab": op.get("tab_id"), "hidden": typ == "hide_tab"}]
    if typ == "move_tab":
        return [{"op": "tab_move", "tab": op.get("tab_id"), **_at(op)}]
    if typ in ("hide_block", "show_block"):
        return [{"op": "block_hide", "block": op.get("block_id"), "hidden": typ == "hide_block"}]
    if typ == "move_block":
        return [{"op": "block_move", "block": op.get("block_id"),
                 **({"tab": op["tab_id"]} if op.get("tab_id") else {}), **_at(op)}]
    if typ == "set_width":
        return [{"op": "block_width", "block": op.get("block_id"), "width": op.get("width")}]
    if typ == "rename_block":
        return [{"op": "block_edit", "block": op.get("block_id"), "title": op.get("title")}]
    if typ == "edit_question":
        return [{"op": "block_edit", "block": op.get("block_id"),
                 **({"question": op["text"]} if "text" in op else {}),
                 **({"shape": op["shape"]} if "shape" in op else {})}]
    if typ == "remove_block":
        return [{"op": "block_remove", "block": op.get("block_id")}]
    if typ == "remove_tab":
        return [{"op": "tab_remove", "tab": op.get("tab_id")}]
    if typ == "restore_default":
        return [{"op": "restore_default"}]
    return []


def _at(op: Dict[str, Any]) -> Dict[str, Any]:
    return {"before": op["before"]} if "before" in op else {"to": op.get("to")}


def ops_of(p: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The ops of a stored proposal: `ops`, or the single `op` an earlier version wrote."""
    return list(PS.ops_of(p))


def _preview(tabs: List[Dict[str, Any]], pid: str, op: Dict[str, Any], i: int, n: int) -> List[Dict[str, Any]]:
    """The page after `op`, without writing anything (the same pure `layout.apply_layout` the page uses).
    `restore_default` is approximated (the app's own page is not at hand here): the person's own tabs and
    blocks go and everything the app made is shown again."""
    if op.get("type") == "restore_default":
        out = [dict(t, blocks=[dict(b) for b in t["blocks"] if not b.get("custom")])
               for t in tabs if not t.get("custom")]
        for t in out:
            t.pop("hidden", None)
            for b in t["blocks"]:
                b.pop("hidden", None)
        return out
    return L.apply_layout(tabs, [{"ops": layout_ops(pid, op, i, n)}])


def check_target(S, tabs: List[Dict[str, Any]], op: Dict[str, Any]) -> None:
    """Raise Gone when what the proposal points at has gone (a tab removed, a note removed or turned
    into something else, a panel or document gone). `tabs` is the page as the op will find it."""
    typ = op.get("type")
    try:
        if typ in ("add_block", "rename_tab"):
            _tab_of(tabs, op.get("tab_id"))
        if typ == "add_block" and (op.get("block") or {}).get("kind") == "panel":
            _block_spec(S._store(), op["block"])
        if typ == "add_tab":
            for b in op.get("blocks") or []:
                if b.get("kind") == "panel":
                    _block_spec(S._store(), b)
        if typ == "edit_note":
            got = L._find_block(tabs, op.get("block_id"))
            if got is None or got[2].get("kind") != "note" or not got[2].get("custom"):
                raise ValueError("the note is gone")
        if typ == "add_date" and _on_timeline(S._store(), op.get("date"), op.get("label")):
            raise ValueError("the same date is already on the timeline")
        if typ == "add_date" and op.get("source"):
            DT.clean_source(S._store(), op["source"])
        if typ == "correct_fact":
            if _is_sentiment_target(op.get("fact_id"), _cells(S)):
                raise ValueError(SENTIMENT_REFUSED)
            f = _cells(S).get(op.get("fact_id"))
            if f is None:
                raise ValueError("the fact is gone from the page")
            if op.get("doc_id") and f.get("doc_id") != op["doc_id"]:
                raise ValueError("the fact now rests on another document")
            from . import factsheet as F
            if not f.get("doc_id") or f["doc_id"] not in F._live(S._store()):
                raise ValueError("the document the fact rests on has gone")      # cg311
        if typ == "remove_row":           # cg318: the row must still be on the page
            from . import view, wrong as WR
            base = view.saved(S)
            try:
                if base is None:
                    raise WR.NotOnPage("")
                WR.resolve(S, base, op.get("table"), op.get("row_id"), op.get("reason"), op.get("note"))
            except WR.NotOnPage:
                raise ValueError("the row is gone from the page") from None
        if typ in ("add_block", "add_tab") and _has_content(op):      # cg324: the citations are still documents here
            normalize(S, tabs, {**op, "type": typ})
        if typ in NEW_PAGE_OPS:           # cg309: the same checks the proposal passed, on the page as it is now
            normalize(S, tabs, {**op, "type": typ})
    except ValueError as e:
        raise Gone("This no longer applies: " + str(e)) from None


NEW_PAGE_OPS = ("hide_tab", "show_tab", "move_tab", "hide_block", "show_block", "move_block", "set_width",
                "rename_block", "edit_question", "remove_block", "remove_tab", "edit_content")

_CONTENT = ("text", "diagram")


def _has_content(op: Dict[str, Any]) -> bool:
    return any(b.get("kind") in _CONTENT for b in (op.get("blocks") or []) + [op.get("block") or {}])


def _check_all(S, tabs: List[Dict[str, Any]], ops: List[Dict[str, Any]], pid: str = "pr00000000") -> None:
    """Every op, in order, on the page the ones before it leave. Raises Gone naming the first that fails."""
    cur, n = tabs, len(ops)
    for i, op in enumerate(ops):
        try:
            check_target(S, cur, op)
        except Gone as e:
            raise Gone(str(e) if n == 1 else str(e).replace("This no longer applies: ",
                                                            f"This no longer applies (step {i + 1} of {n}): ", 1)) from None
        cur = _preview(cur, pid, op, i, n)


def applies(S, tabs: List[Dict[str, Any]], op: Any) -> bool:
    ops = op if isinstance(op, list) else [op]
    try:
        _check_all(S, tabs, ops)
        return True
    except Gone:
        return False


def apply(S, pid: str, op: Any, tabs: List[Dict[str, Any]], also: Optional[List[Dict[str, Any]]] = None,
          by: Optional[str] = None, record: Optional[Dict[str, Any]] = None) -> None:
    """The person's yes, for the whole proposal. Raises Gone when anything it points at has gone, ValueError
    when a cap now refuses it; nothing is written then. cg311: every op becomes the same record the person's
    own edit writes (`PS.add_op`'s layout event, `DT.add_events`, `PS.correction_payload`), and all of them,
    with `also` (the answer), go in ONE write: a failure midway leaves the page as it was."""
    ops = op if isinstance(op, list) else [op]
    _check_all(S, tabs, ops, pid)
    n = len(ops)
    for i, o in enumerate(ops):
        L.check_caps(layout_ops(pid, o, i, n))
    store = S._store()
    payloads: List[Dict[str, Any]] = []
    batch: List[Dict[str, Any]] = []
    dates = 0
    rebuild = False

    def flush():
        if batch:
            payloads.append({"action": "layout", "ops": list(batch), "doc_ids": []})
            batch.clear()

    for i, o in enumerate(ops):
        typ = o.get("type")
        if typ == "add_date":
            flush()
            did, evs = DT.add_events(store, o.get("date"), o.get("label"), o.get("note"), o.get("source"),
                                     pending=dates)
            payloads.extend(evs)
            if record is not None:
                record.setdefault("dates", []).append(did)
            dates += 1
        elif typ == "correct_fact":
            flush()
            if _is_sentiment_target(o["fact_id"], _cells(S)):
                raise Gone("This no longer applies: a sentiment is set only by the person.")
            try:
                payloads.append(PS.correction_payload(o["fact_id"], o["value"], o.get("note"), _cells(S)))
            except KeyError:
                raise Gone("This no longer applies: the fact is gone from the page.") from None
        elif typ == "remove_row":
            flush()
            from . import view, wrong as WR
            try:
                new, _p = WR.resolve(S, view.saved(S) or {"sec": {}}, o["table"], o["row_id"], o["reason"], o.get("note"))
            except WR.NotOnPage:
                raise Gone("This no longer applies: the row is gone from the page.") from None
            payloads.append(new)
            if o["reason"] == "other_company":
                rebuild = True
        else:
            batch.extend(layout_ops(pid, o, i, n, by))
    flush()
    payloads.extend(also or [])
    from . import factsheet as F
    live = F._live(store)
    if any(d not in live for p in payloads for d in p.get("doc_ids") or []):
        raise Gone("This no longer applies: a document it rests on has gone.")
    at = F._iso()
    if not F.write(S, store, [{"kind": PS.KIND, "actor": "person", "payload": {**p, "at": at}} for p in payloads], {}):
        raise ValueError("The project changed while this was saved. Open it again and retry.")
    if rebuild:                                   # cg318: documents about a company said not to be ours are set aside, behind
        from . import view
        view.schedule(S, now=True)


# ── propose ──────────────────────────────────────────────────────────────────────────────

def _sig(op: Any) -> str:
    return json.dumps(op, sort_keys=True, ensure_ascii=False, default=str)


def normalize_all(S, tabs: List[Dict[str, Any]], ops: Any) -> List[Dict[str, Any]]:
    """cg309: a proposal's ops, each checked on the page the ones before it leave. ValueError with a
    sentence naming the step on any refusal."""
    if isinstance(ops, dict):
        ops = [ops]
    if not isinstance(ops, list) or not ops or any(not isinstance(o, dict) for o in ops):
        raise ValueError("op must be an object, or a list of up to "
                         f"{OPS_PER_PROPOSAL} objects: {{type: ..., ...}}.")
    if len(ops) > OPS_PER_PROPOSAL:
        raise ValueError(f"One proposal can carry at most {OPS_PER_PROPOSAL} ops; this one has {len(ops)}. "
                         "Make two proposals.")
    out: List[Dict[str, Any]] = []
    cur, n = tabs, len(ops)
    for i, raw in enumerate(ops):
        try:
            clean = normalize(S, cur, raw)
        except ValueError as e:
            raise ValueError(str(e) if n == 1 else f"Step {i + 1} of {n}: {e}") from None
        if clean["type"] == "add_date" and any(o["type"] == "add_date" and o["date"] == clean["date"]
                                              and _fold(o["label"]) == _fold(clean["label"]) for o in out):
            raise ValueError(f"Step {i + 1} of {n}: the same date with the same label is already in this proposal.")
        out.append(clean)
        cur = _preview(cur, "pr00000000", clean, i, n)
    return out


def propose(S, by: str, summary: Any, op: Any, *, drafted: bool = False) -> Tuple[str, bool]:
    """Check and record a proposal (one op, or a list of up to OPS_PER_PROPOSAL, approved or declined as
    a whole). (id, added): `added` is False when an identical one already waits (its id is returned).
    Raises ValueError with a sentence on any refusal. Never applies anything."""
    out = propose_outcome(S, by, summary, op, drafted=drafted, direct=False)
    return out["pid"], out["added"]


def propose_outcome(S, by: str, summary: Any, op: Any, *, drafted: bool = False, direct: bool = False) -> Dict[str, Any]:
    """cg328: `propose`, and when `direct` (an AI app's own proposal) and the app's checks allow it
    (`confidence`, `direct`), the addition is saved at once. {pid, added, saved, where?, checked?, held: [words]}.
    A waiting proposal keeps the words of its failed checks (`held`) for the approval card."""
    from . import confidence as CF, direct as DR, view
    s = _clean(summary, "summary", SUMMARY_MAX)
    tabs = view.read(S, build=False)["page"]["tabs"]
    clean = normalize_all(S, tabs, op)
    waiting = PS.proposals(S._store())
    for p in waiting:
        if _sig(ops_of(p)) == _sig(clean):
            return {"pid": p["pid"], "added": False, "saved": False, "held": list(p.get("held") or [])}
    held: List[str] = []
    if direct and not drafted:
        a = CF.gather(S, clean)
        ok, held = DR.decide(S, a)
        if ok:
            try:
                pid = DR.save(S, by, s, clean, tabs, a)
                return {"pid": pid, "added": True, "saved": True, "where": DR.where(S, tabs, clean),
                        "checked": DR.checked_words(a), "held": []}
            except (Gone, ValueError):
                held = ["the page changed while it was being saved"]
    if len(waiting) >= PENDING_MAX:
        raise ValueError(f"{PENDING_MAX} proposals already wait for the user's answer. Ask them to approve or "
                         "decline some in CanonGraph \u2192 Overview before proposing more.")
    return {"pid": PS.propose(S, by, s, clean, drafted=drafted, held=held), "added": True, "saved": False, "held": held}


# ── the card: every op in plain words, in the order it is applied ─────────────────────────

def _q(t: Any) -> str:
    return "\u201c" + _c(t, 80) + "\u201d"


def _position(op: Dict[str, Any], page: str, others: List[Dict[str, Any]]) -> str:
    if "before" in op:
        b = next((x for x in others if x["id"] == op["before"]), None)
        return f"in front of {_q(_name(b)) if b else op['before']}" + (f" in {page}" if page else "")
    to = op.get("to")
    if to == 0:
        return "to the top" + (f" of {page}" if page else "")
    return f"to position {int(to) + 1}" + (f" of {page}" if page else "")


_SHAPE_WORDS = {"value": "one answer", "list": "a list", "table": "a table"}


def _question_lines(b: Dict[str, Any], at: str) -> List[Dict[str, str]]:
    """cg313: what a question block will do, said on the card: how its answer is shaped (when given) and
    that it is answered from the person's documents after approval (the page does not show it yet)."""
    out = []
    if b.get("shape") in _SHAPE_WORDS:
        out.append({"k": f"Answer as{at}", "t": _SHAPE_WORDS[b["shape"]]})
    out.append({"k": f"Answered{at}", "t": "From your documents, after you approve it. The page does not show it yet."})
    return out


def _content_line(b: Dict[str, Any], at: str, label: Optional[str] = None) -> Dict[str, Any]:
    """cg324: a written section as its words, a diagram as its outline in words; `content` lets the card draw it."""
    from . import workspace as W
    c = b.get("content") or {}
    diagram = b.get("kind") == "diagram"
    k = label or (("Diagram" if diagram else "Written section") + at + (f" {_q(b['title'])}" if b.get("title") else ""))
    return {"k": k, "t": W.outline(c) if diagram else W.words(c), "kind": b.get("kind"), "content": c}


def explain(S, tabs: List[Dict[str, Any]], op: Dict[str, Any]) -> Dict[str, Any]:
    """One op as the approval card says it: {text, lines?: [{k, t}], before?, after?}. `tabs` is the page
    as the op will find it. Plain words; names come from the page, never from the proposer's summary."""
    typ = op.get("type")
    lines: List[Dict[str, str]] = []
    out: Dict[str, Any] = {}

    def tab(tid):
        t = L._find_tab(tabs, tid)
        return _name(t) if t else str(tid)

    def blk(bid):
        got = L._find_block(tabs, bid)
        return (_name(got[2]), got[0]) if got else (str(bid), None)

    if typ == "add_tab":
        bl = op.get("blocks") or []
        text = f"Add a tab {_q(op.get('title'))}" + (f" with {len(bl)} block{'s' if len(bl) != 1 else ''}" if bl else "")
        for i, b in enumerate(bl, 1):
            at = f" {i}" if len(bl) > 1 else ""
            if b.get("kind") == "note":
                lines.append({"k": f"Note{at}" + (f" {_q(b['title'])}" if b.get("title") else ""), "t": b.get("text") or ""})
            elif b.get("kind") == "question":
                lines.append({"k": f"Question{at}", "t": b.get("question") or ""})
                lines += _question_lines(b, at)
            elif b.get("kind") in _CONTENT:
                lines.append(_content_line(b, at))
            else:
                lines.append({"k": f"Panel{at}", "t": b.get("panel") or ""})
    elif typ == "edit_content":
        name, _t = blk(op.get("block_id"))
        got = L._find_block(tabs, op.get("block_id"))
        kind = got[2].get("kind") if got else "text"
        text = f"Replace the {'diagram' if kind == 'diagram' else 'written section'} {_q(name)}"
        lines.append(_content_line({"kind": kind, "content": op.get("content")}, "", "Proposed"))
    elif typ == "add_block":
        b = op.get("block") or {}
        where = tab(op.get("tab_id"))
        if b.get("kind") in _CONTENT:
            word = "a diagram" if b["kind"] == "diagram" else "a written section"
            text = f"Add {word} to {where}" + (f": {_q(b['title'])}" if b.get("title") else "")
            lines.append(_content_line(b, ""))
        elif b.get("kind") == "note":
            text = f"Add a note to {where}: {_c(b.get('text'), 140)}"
            lines.append({"k": "Note" + (f" {_q(b['title'])}" if b.get("title") else ""), "t": b.get("text") or ""})
        elif b.get("kind") == "question":
            text = f"Add a question to {where}: {_c(b.get('question'), 140)}"
            lines.append({"k": "Question", "t": b.get("question") or ""})
            lines += _question_lines(b, "")
        else:
            text = f"Add the panel {_q(b.get('panel'))} to {where}"
    elif typ == "rename_tab":
        text = f"Rename the tab {_q(tab(op.get('tab_id')))} to {_q(op.get('title'))}"
    elif typ == "edit_note":
        name, _t = blk(op.get("block_id"))
        got = L._find_block(tabs, op.get("block_id"))
        text = f"Replace the text of the note {_q(name)}"
        out["before"], out["after"] = (got[2].get("text") or "") if got else "", op.get("text") or ""
    elif typ == "add_date":
        text = f"Add {op.get('date')} {_q(op.get('label'))} to your timeline"
        if op.get("note"):
            lines.append({"k": "Note", "t": op["note"]})
    elif typ in ("hide_tab", "show_tab"):
        text = f"{'Hide' if typ == 'hide_tab' else 'Show'} the tab {_q(tab(op.get('tab_id')))}"
    elif typ == "remove_tab":
        t = L._find_tab(tabs, op.get("tab_id"))
        k = len(t["blocks"]) if t else 0
        text = f"Remove your tab {_q(tab(op.get('tab_id')))}" + (f" and the {k} block{'s' if k != 1 else ''} on it" if k else "")
    elif typ == "move_tab":
        text = f"Move the tab {_q(tab(op.get('tab_id')))} {_position(op, '', tabs)}"
    elif typ in ("hide_block", "show_block"):
        name, t = blk(op.get("block_id"))
        text = f"{'Hide' if typ == 'hide_block' else 'Show'} the block {_q(name)}" + (f" on {_name(t)}" if t else "")
    elif typ == "remove_block":
        name, t = blk(op.get("block_id"))
        text = f"Remove your block {_q(name)}" + (f" from {_name(t)}" if t else "")
    elif typ == "move_block":
        name, t = blk(op.get("block_id"))
        dest = L._find_tab(tabs, op.get("tab_id")) if op.get("tab_id") else t
        text = f"Move {_q(name)} {_position(op, _name(dest) if dest else '', (dest or {}).get('blocks') or [])}"
    elif typ == "set_width":
        name, _t = blk(op.get("block_id"))
        text = f"Make {_q(name)} {op.get('width')} width"
    elif typ == "rename_block":
        name, _t = blk(op.get("block_id"))
        text = f"Rename the block {_q(name)} to {_q(op.get('title'))}"
    elif typ == "edit_question":
        name, _t = blk(op.get("block_id"))
        got = L._find_block(tabs, op.get("block_id"))
        text = f"Change the question {_q((got[2].get('question') if got else '') or name)}"
        if op.get("text"):
            out["before"], out["after"] = (got[2].get("question") or "") if got else "", op["text"]
        if op.get("shape"):
            lines.append({"k": "Answer as", "t": {"value": "one answer", "list": "a list", "table": "a table"}[op["shape"]]})
    elif typ == "restore_default":
        # cg311: say what goes, by name, not only that "your own tabs, notes and questions" go
        def what(b):
            k = b.get("kind")
            word = {"note": "note", "question": "question", "panel": "panel", "analysis": "analysis"}.get(k, "block")
            name = b.get("title") or (b.get("question") if k == "question" else None) or \
                (b.get("panel") if k == "panel" else None) or (b.get("text") if k == "note" else None) or b["id"]
            return word, _c(name, 80)
        gone_tabs = [t for t in tabs if t.get("custom")]
        gone_blocks = [(t, b) for t in tabs for b in t["blocks"] if b.get("custom")]
        shown = [_name(t) for t in tabs if t.get("hidden") and not t.get("custom")] + \
                [_name(b) for t in tabs if not t.get("custom") for b in t["blocks"]
                 if b.get("hidden") and not b.get("custom")]
        for t in gone_tabs:
            lines.append({"k": "Removed: your tab", "t": _name(t)})
        for t, b in gone_blocks:
            word, name = what(b)
            lines.append({"k": f"Removed: your {word}" + (f" on {_q(_name(t))}" if not t.get("custom") else
                                                           f" (on {_q(_name(t))})"), "t": name})
        for nm in shown:
            lines.append({"k": "Shown again", "t": nm})
        n_t, n_b = len(gone_tabs), len(gone_blocks)
        text = ("Put the whole page back to the app's own layout: "
                + (f"{n_t} tab{'s' if n_t != 1 else ''} and {n_b} block{'s' if n_b != 1 else ''} of yours are removed "
                   "with what they hold"
                   if n_t or n_b else "nothing of yours is removed")
                + (f", {len(shown)} hidden {'ones are' if len(shown) != 1 else 'one is'} shown again" if shown else "")
                + ", and the app's own titles, order and widths come back. Your timeline and corrections stay.")
    elif typ == "correct_fact":
        f = _cells(S).get(op.get("fact_id")) or {}
        src = f.get("source") or {}
        doc = (src.get("document") or src.get("call") or "") if isinstance(src, dict) else str(src or "")
        text = f"Correct {_q(f.get('label') or op.get('fact_id'))} from {_q(f.get('value'))} to {_q(op.get('value'))}"
        if doc:
            lines.append({"k": "The fact rests on", "t": str(doc)})
        if op.get("note"):
            lines.append({"k": "Note", "t": op["note"]})
    elif typ == "remove_row":
        from . import view, wrong as WR
        t = op.get("table") if op.get("table") in WR.TABLES else "products"
        text = f"Take {_q(op.get('name'))} out of the {WR.TABLES[t][0]} rows: {WR.reason_words(t).get(op.get('reason'), '')}"
        if op.get("note"):
            lines.append({"k": "Note", "t": op["note"]})
        try:
            _n, pv = WR.resolve(S, view.saved(S), op["table"], op["row_id"], op["reason"], op.get("note"))
            if pv.get("warning"):                 # cg319: the same plain warning the person's own picker shows
                lines.append({"k": "Warning", "t": pv["warning"]})
            for x in pv["removes"]:
                lines.append({"k": "Also removes", "t": f"{x['name']} ({x['kind']}, {x['how']})"})
            for nm in pv["earlier"]:
                lines.append({"k": "Marks as from an earlier version", "t": nm})
        except (WR.NotOnPage, ValueError, TypeError, KeyError):
            pass
    else:
        text = str(typ)
    return {"text": text, **out, **({"lines": lines} if lines else {})}


def explain_all(S, tabs: List[Dict[str, Any]], ops: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Every op in plain words, in the order they will be applied, each on the page the ones before it leave."""
    out, cur, n = [], tabs, len(ops)
    for i, op in enumerate(ops):
        try:
            out.append(explain(S, cur, op))
        except Exception:  # noqa: BLE001 - a card line never breaks the page
            out.append({"text": describe(op)})
        try:
            cur = _preview(cur, "pr00000000", op, i, n)
        except Exception:  # noqa: BLE001
            pass
    return out


# ── read ─────────────────────────────────────────────────────────────────────────────────

def _c(v: Any, n: int) -> str:
    t = " ".join(str(v or "").split())
    return t if len(t) <= n else t[:n - 1].rstrip() + "\u2026"


def describe(op: Dict[str, Any], n: int = 140) -> str:
    """One plain line for a proposal (what the text read shows an AI app)."""
    typ = op.get("type")
    if typ == "add_tab":
        k = len(op.get("blocks") or [])
        return f'add a tab "{_c(op.get("title"), 60)}"' + (f" with {k} block{'s' if k != 1 else ''}" if k else "")
    if typ == "add_block":
        b = op.get("block") or {}
        if b.get("kind") in _CONTENT:
            from . import workspace as W
            return f'add a {"diagram" if b["kind"] == "diagram" else "written section"} to tab {op.get("tab_id")}: ' \
                   f'{W.read_line(b["kind"], b.get("content") or {}, n)}'
        what = b.get("text") or b.get("question") or b.get("panel") or ""
        return f'add a {b.get("kind")} to tab {op.get("tab_id")}: {_c(what, n)}'
    if typ == "edit_content":
        return f'replace the content of block {op.get("block_id")}'
    if typ == "rename_tab":
        return f'rename tab {op.get("tab_id")} to "{_c(op.get("title"), 60)}"'
    if typ == "edit_note":
        return f'replace the text of note {op.get("block_id")}: {_c(op.get("text"), n)}'
    if typ == "add_date":
        return f'add {op.get("date")} "{_c(op.get("label"), 60)}" to the timeline'
    if typ in ("hide_tab", "show_tab", "remove_tab"):
        return f'{typ.split("_")[0]} tab {op.get("tab_id")}'
    if typ == "move_tab":
        return f'move tab {op.get("tab_id")} ' + _words_at(op)
    if typ in ("hide_block", "show_block", "remove_block"):
        return f'{typ.split("_")[0]} block {op.get("block_id")}'
    if typ == "move_block":
        return f'move block {op.get("block_id")} ' + (f'to tab {op["tab_id"]} ' if op.get("tab_id") else "") + _words_at(op)
    if typ == "set_width":
        return f'make block {op.get("block_id")} {op.get("width")} width'
    if typ == "rename_block":
        return f'rename block {op.get("block_id")} to "{_c(op.get("title"), 60)}"'
    if typ == "edit_question":
        return f'change question {op.get("block_id")}' + (f': {_c(op["text"], n)}' if op.get("text") else "") \
            + (f' (shape {op["shape"]})' if op.get("shape") else "")
    if typ == "restore_default":
        return "put the page back to the app's own layout"
    if typ == "remove_row":
        return f'mark the {op.get("table")} row {op.get("row_id")} wrong ({op.get("reason")})'
    if typ == "correct_fact":
        return f'correct fact {op.get("fact_id")} to "{_c(op.get("value"), 60)}"'
    return str(typ)


def _words_at(op: Dict[str, Any]) -> str:
    return f'before {op["before"]}' if "before" in op else f'to position {op.get("to")}'


def describe_all(ops: List[Dict[str, Any]], n: int = 140) -> str:
    return "; ".join(describe(o, n) for o in ops) if len(ops) != 1 else describe(ops[0], n)


READ_BLOCK_CHARS = 400           # cg324: what an AI app reads of one written section or diagram (its words, cut)
READ_BLOCKS_TOTAL = 2400         # ... and of all of them together, inside READ_TEXT_MAX


def _read_of(b: Dict[str, Any], width: int = 80) -> str:
    from . import workspace as W
    return W.read_line(b["kind"], b.get("content") or {}, min(READ_BLOCK_CHARS, max(60, width * 5)))


def structure(S, limit_blocks: int = 40, limit_dates: int = 30, limit_tabs: int = 40,
              width: int = 80) -> Dict[str, Any]:
    """The Overview as an AI app needs it to propose well. Served from what the page serves; it starts
    no build and calls no model."""
    from . import view
    ov = view.read(S, build=False)
    hd = ov.get("header") or {}
    tabs = []
    all_tabs = (ov.get("page") or {}).get("tabs") or []
    for t in all_tabs[:limit_tabs]:
        blocks = [{"id": b["id"], "kind": b["kind"], "title": _c(b.get("title") or "", width) or None,
                   **({"editable": True} if b["kind"] in ("note",) + _CONTENT and b.get("custom") else {}),
                   **({"read": _read_of(b, width)} if b["kind"] in _CONTENT and b.get("content") else {}),
                   **({"yours": True} if b.get("custom") else {}),
                   **({"hidden": True} if b.get("hidden") else {}),
                   **({"width": "half"} if b.get("width") == "half" else {})}
                  for b in t["blocks"]][:limit_blocks]
        tabs.append({"id": t["id"], "title": _c(t.get("title"), width), "blocks": blocks,
                     **({"hidden": True} if t.get("hidden") else {}),
                     **({"yours": True} if t.get("custom") else {})})
    dates = [{"id": d["id"], "date": d["date"], "label": _c(d["label"], width), "state": d.get("state")}
             for d in (ov.get("key_dates") or []) if d.get("by") == "you"][:limit_dates]
    props = [{"id": p["id"], "by": p.get("by"), "summary": _c(p.get("summary"), 120),
              "what": describe_all(p.get("ops") or [p.get("op") or {}], 80), "applies": p.get("applies", True)}
             for p in (ov.get("proposals") or [])][:PENDING_MAX]
    try:
        from .. import panels as _pn
        panels = [p["name"] for p in _pn.list_panels(S._store()).get("panels", [])][:30]
    except Exception:  # noqa: BLE001
        panels = []
    return {"project": hd.get("project"), "state": hd.get("state"), "reading": hd.get("reading"),
            **({"rebuilding": True, "note": REBUILDING} if ov.get("rebuilding") else {}),     # cg286
            **({"sample": True, "sample_note": hd.get("sample_note")} if hd.get("sample") else {}),   # cg251
            **({"more_tabs": len(all_tabs) - limit_tabs} if len(all_tabs) > limit_tabs else {}),
            "tabs": tabs, "timeline": dates, "proposals": props, "panels": panels,
            "limits": {"note": L.TEXT_MAX, "question": L.QUESTION_MAX, "title": L.TITLE_MAX,
                       "summary": SUMMARY_MAX, "waiting": PENDING_MAX}}


def fitted(S, cap: int = 9000) -> Dict[str, Any]:
    """`structure`, cut in steps (fewer blocks, dates and tabs, shorter titles) until it fits `cap`
    characters as JSON, so a large page is never cut mid-way by the surface's own cap."""
    out: Dict[str, Any] = {}
    for i, (blocks_n, dates_n, tabs_n, width) in enumerate(
            ((40, 30, 40, 80), (15, 15, 30, 50), (6, 8, 20, 36), (3, 5, 12, 24), (0, 3, 8, 20))):
        out = structure(S, blocks_n, dates_n, tabs_n, width)
        if i:
            out["cut"] = True
        if len(json.dumps(out, ensure_ascii=False, separators=(",", ":"), default=str)) <= cap:
            break
    return out


FACTS_MAX = 40


def _account_reading_off(S) -> bool:
    """cg374: a client account whose Reading is off. Everything an account's page holds is model-read, and the page
    shows none of it with Reading off, so no reply to an AI app gives it either. (The other layouts' saved facts are
    returned as they always were; this limits the rule to an account's cells.)"""
    from . import factsheet as _F, view
    try:
        base = view.saved(S)
        return bool(base) and base.get("kind") == "account" and not _F.enabled(S)
    except Exception:  # noqa: BLE001
        return False


def facts(S, limit: int = FACTS_MAX) -> List[Dict[str, Any]]:
    """The facts on the page a correct_fact proposal can name: {id, label, value, document}. Only when an
    AI app asks for them (`overview` with facts=true); the user's own documents, the app's own reading."""
    try:
        cells = _cells(S)
    except ValueError:
        return []
    if _account_reading_off(S):
        return []
    out = []
    from . import account as _AC
    for fid, f in [(i, c) for i, c in cells.items() if not _AC.is_sentiment_slot(c.get("slot"))
                   and not _AC.is_judgment_slot(c.get("slot"))][:limit]:      # cg374: never a sentiment, known or our_contact here
        src = f.get("source") or {}
        out.append({"id": fid, "label": _c(f.get("label"), 60), "value": _c(f.get("value"), 80),
                    "document": _c(src.get("document") or src.get("call") or "", 80) if isinstance(src, dict) else ""})
    return out


def account_people(S) -> Optional[Dict[str, Any]]:
    """cg374: the people of a client account WITH their sentiment (the document's own words, or set by the person),
    only when an AI app asks for them (`overview` with people=true). None for a project that is not an account."""
    from . import account as AC, view
    tabs = (view.read(S, build=False).get("page") or {}).get("tabs") or []
    if not AC._blocks(tabs, "people_tree", hidden_ok=True):
        return None
    return AC.people_for_apps(tabs)


def account_people_text(S) -> str:
    from . import account as AC, view
    tabs = (view.read(S, build=False).get("page") or {}).get("tabs") or []
    if not AC._blocks(tabs, "people_tree", hidden_ok=True):
        return ""
    return AC.people_text(tabs)


def table_rows(S, limit: int = FACTS_MAX) -> List[tuple]:
    """cg318: [(table, row id, name)] of the rows an AI app can propose to remove (`remove_row`)."""
    from . import view, wrong as WR
    base = view.saved(S)
    if base is None or _account_reading_off(S):
        return []
    try:
        sec, extra, live, rowdocs, calls, hash_of = WR.page_of(S, base)
        WR.apply(sec, live, rowdocs, calls, hash_of, extra)
        out = []
        for t in WR.TABLES:
            for owner, k in WR.row_lists(sec, t, extra):
                out += [(t, WR.row_id(r), _c(WR.row_name(t, r), 60)) for r in owner[k] if WR.row_id(r)]
        return out[:limit]
    except Exception:  # noqa: BLE001 - a listing that cannot be made is no listing
        return []


def facts_text(S) -> str:
    rows = facts(S)
    rr = table_rows(S)
    tail = ("\nRows that can be marked wrong with remove_row (table | row id | name):\n" + "\n".join(
        f"- {t} | {i} | {n}" for t, i, n in rr)) if rr else ""
    if not rows:
        return "\nFacts: none on the page yet." + tail
    return "\nFacts that can be corrected (id | what | value | document):\n" + "\n".join(
        f"- {r['id']} | {r['label']} | {r['value']} | {r['document']}" for r in rows) + tail


_STATE = {"building": "building (the page is being prepared; tabs may be few)", "ready": "ready",
          "empty": "empty (no documents yet)"}


REBUILDING = "The overview is being rebuilt; ask again shortly."


def text(S) -> str:
    st = structure(S, limit_blocks=25, limit_dates=15)
    if st.get("rebuilding"):
        return f"Overview of the project '{st['project'] or ''}': {REBUILDING}"
    out = [f"Overview of the project '{st['project'] or ''}': {_STATE.get(st['state'], st['state'])}"
           + ("; Reading is off" if st.get("reading") == "off" else "") + ".",
           "Tabs (id: title; blocks id [kind] title):"]
    spent = 0
    for t in st["tabs"]:
        flag = (" (hidden)" if t.get("hidden") else "") + (" (yours)" if t.get("yours") else "")
        out.append(f"- {t['id']}: {t['title']}{flag}")
        for b in t["blocks"]:
            tags = ("" if not b.get("editable") else ", editable") + ("" if not b.get("yours") else ", yours") \
                + ("" if not b.get("hidden") else ", hidden") + ("" if b.get("width") != "half" else ", half width")
            out.append(f"    {b['id']} [{b['kind']}{tags}]" + (f" {b['title']}" if b.get("title") else ""))
            if b.get("read"):       # cg324: the words of a written section, a diagram in words, inside a total
                room = READ_BLOCKS_TOTAL - spent
                if room > 40:
                    line = b["read"] if len(b["read"]) <= room else b["read"][:room - 1].rstrip() + "…"
                    spent += len(line)
                    out.append("        " + ("words: " if b["kind"] == "text" else "") + line)
    if st["timeline"]:
        out.append("Timeline (the user's):")
        out += [f"- {d['date']} {d['label']}" for d in st["timeline"]]
    if st["panels"]:
        out.append("Saved panels: " + ", ".join(st["panels"]))
    if st["proposals"]:
        out.append("Waiting for the user's approval:")
        out += [f"- {p['id']} by {p['by']}: {p['what']}" + ("" if p["applies"] else " (no longer applies)")
                for p in st["proposals"]]
    else:
        out.append("Nothing waits for approval.")
    out.append('Propose a change with manage(action="overview_propose", args={summary, op}); '
               'manage(action="help", topic="overview_propose") shows the ops. The user approves in the app.')
    body = "\n".join(out)
    return body if len(body) <= READ_TEXT_MAX else body[:READ_TEXT_MAX - 60].rstrip() + "\n(cut; format=json has the rest)"
