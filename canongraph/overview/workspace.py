"""cg324 — the Overview is the workspace: two more kinds of block a person (or, by approval, an AI app)
keeps on a page, a WRITTEN SECTION (`text`) and a DIAGRAM (`diagram`).

    text    = {blocks: [{t: "h", text} | {t: "p", runs} | {t: "ul"|"ol", items: [runs]}
                        | {t: "table", head: [str], rows: [[runs]]}]}
    run     = {text, b?, i?, cite?: {doc_id, locator?, start?, end?, hash?}}
    diagram = {type: "flow" | "swimlane" | "matrix", title?, ...}
              flow      nodes [{id, label, source?}], edges [{from, to, label?}]
              swimlane  + lanes [{id, label}] and `lane` on each node
              matrix    x {label, low, high}, y {...}, items [{label, x: 0..1, y: 0..1, source?}]
    source  = a citation, as in a run.

Two stages, so the page's own cleaners are used everywhere and no word of a document is ever stored:

  * `clean_content` is PURE (no store). The words go through `agent._clean` (no markup, no link, no script,
    no invisible characters); sizes are capped; every refusal is ONE sentence a person can read. A `quote`
    is accepted only when `keep_quote` (the stage that checks it); the stored form never has one.
  * `seal` needs the project: a citation must name a document that is there now, and a `quote` must be found
    in it (the question blocks' own check, `reading._locate`). The quote is then dropped and the place
    (start, end) and the document's fingerprint (hash) are kept: the page can say "a document cited here
    changed" later, and forgetting a document leaves nothing of its words behind.

`annotate` is what the page serves: the same content with each citation's document NAME, a citation to a
document that was forgotten removed and the gap marked (the person's words stay), and the lines "as of" and
"a document cited here changed". `words` / `outline` are what an AI app reads. Nothing here calls a model.
"""
from __future__ import annotations

import copy
import math
import re
from typing import Any, Dict, List, Optional, Tuple

TEXT_MAX = 20000            # characters of words in one written section
TABLE_ROWS_MAX, TABLE_COLS_MAX = 30, 8
ELEMENTS_MAX = 200          # headings, paragraphs, lists and the table, together
RUNS_MAX = 200              # runs in one paragraph, item or cell
ITEMS_MAX = 60              # items in one list
CITES_MAX = 100             # citations in one block
HEADING_MAX = 200
NODES_MAX, EDGES_MAX, LANES_MAX, ITEMS_MATRIX_MAX = 40, 60, 8, 30
LABEL_MAX = 80
ID_MAX = 40
QUOTE_MAX = 400
LOCATOR_MAX = 120
DIAGRAM_TYPES = ("flow", "swimlane", "matrix")
KINDS = ("text", "diagram")

_ID = re.compile(r"[A-Za-z0-9_.:-]+")


def _ag():
    from . import agent
    return agent


def _line(v: Any, what: str, cap: int, *, required: bool = True) -> Optional[str]:
    return _ag()._clean(v, what, cap, required=required)


# ── a written section ────────────────────────────────────────────────────────────────────

def _cite(raw: Any, what: str, keep_quote: bool) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"A citation on {what} is an object: {{doc_id, locator?, quote?}}.")
    doc = raw.get("doc_id")
    if not isinstance(doc, str) or not doc.strip() or len(doc) > 200:
        raise ValueError(f"A citation on {what} must name a document of this project (doc_id).")
    out: Dict[str, Any] = {"doc_id": doc.strip()}
    loc = _line(raw.get("locator"), "citation's place", LOCATOR_MAX, required=False)
    if loc:
        out["locator"] = loc
    q = _line(raw.get("quote"), "citation's quote", QUOTE_MAX, required=False) if keep_quote else None
    if q:
        out["quote"] = q
    for k in ("start", "end"):
        v = raw.get(k)
        if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 10 ** 9:
            out[k] = v
    h = raw.get("hash")
    if isinstance(h, str) and re.fullmatch(r"[0-9a-f]{8,64}", h):
        out["hash"] = h
    return out


def _runs(raw: Any, what: str, keep_quote: bool, count: List[int], budget: List[int]) -> List[Dict[str, Any]]:
    """A list of runs (or one string) as clean runs. Spaces between runs are kept (one at each edge)."""
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = [{"text": raw}]
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        raise ValueError(f"The words of {what} are text, or a list of runs: {{text, b?, i?, cite?}}.")
    if len(raw) > RUNS_MAX:
        raise ValueError(f"{what[0].upper() + what[1:]} has {len(raw)} pieces of text; at most {RUNS_MAX} fit. Shorten it.")
    out: List[Dict[str, Any]] = []
    for r in raw:
        if isinstance(r, str):
            r = {"text": r}
        if not isinstance(r, dict):
            raise ValueError(f"The words of {what} are text, or a list of runs: {{text, b?, i?, cite?}}.")
        t = r.get("text")
        if t is None or (isinstance(t, str) and not t.strip()):
            if isinstance(t, str) and t and out:           # a lone space between two runs
                out[-1]["text"] += " "
            continue
        body = _line(t.strip() if isinstance(t, str) else t, what, TEXT_MAX)
        lead = " " if isinstance(t, str) and t[:1].isspace() and out else ""
        trail = " " if isinstance(t, str) and t[-1:].isspace() else ""
        run: Dict[str, Any] = {"text": lead + body + trail}
        for k in ("b", "i"):
            if r.get(k) in (True, 1, "true"):
                run[k] = True
        if r.get("cite") not in (None, ""):
            count[0] += 1
            if count[0] > CITES_MAX:
                raise ValueError(f"A block can hold at most {CITES_MAX} citations. Cite fewer places.")
            run["cite"] = _cite(r["cite"], what, keep_quote)
        budget[0] += len(body)
        out.append(run)
    if out:
        out[0]["text"] = out[0]["text"].lstrip()
        out[-1]["text"] = out[-1]["text"].rstrip()
    return out


def clean_text(raw: Any, keep_quote: bool = False) -> Dict[str, Any]:
    """A written section in its stored form. PURE. ValueError with one sentence on any refusal."""
    if raw is None:
        raw = {"blocks": []}
    if isinstance(raw, list):
        raw = {"blocks": raw}
    if not isinstance(raw, dict) or not isinstance(raw.get("blocks", []), list):
        raise ValueError("A written section is {blocks: [heading, paragraph, list or table, ...]}.")
    items = raw.get("blocks") or []
    if len(items) > ELEMENTS_MAX:
        raise ValueError(f"A written section can hold at most {ELEMENTS_MAX} headings, paragraphs and lists; "
                         f"this one has {len(items)}. Split it into two sections.")
    count, budget = [0], [0]
    out: List[Dict[str, Any]] = []
    tables = 0
    for el in items:
        if not isinstance(el, dict):
            raise ValueError("Each part of a written section is an object: {t: h | p | ul | ol | table, ...}.")
        t = el.get("t")
        if t == "h":
            txt = _line(el.get("text"), "heading", HEADING_MAX, required=False)
            if txt:
                budget[0] += len(txt)
                out.append({"t": "h", "text": txt})
        elif t == "p":
            runs = _runs(el.get("runs", el.get("text")), "a paragraph", keep_quote, count, budget)
            if runs:
                out.append({"t": "p", "runs": runs})
        elif t in ("ul", "ol"):
            its = el.get("items")
            if not isinstance(its, list):
                raise ValueError("A list needs items: {t: ul | ol, items: [words, ...]}.")
            if len(its) > ITEMS_MAX:
                raise ValueError(f"A list can hold at most {ITEMS_MAX} items; this one has {len(its)}. Split it.")
            cleaned = [x for x in (_runs(i, "a list item", keep_quote, count, budget) for i in its) if x]
            if cleaned:
                out.append({"t": t, "items": cleaned})
        elif t == "table":
            tables += 1
            if tables > 1:
                raise ValueError("A written section can hold one table. Put the second in its own section.")
            head, rows = el.get("head") or [], el.get("rows") or []
            if not isinstance(head, list) or not isinstance(rows, list) or any(not isinstance(r, list) for r in rows):
                raise ValueError("A table is {head: [column names], rows: [[cell, ...], ...]}.")
            width = max([len(head)] + [len(r) for r in rows]) if (head or rows) else 0
            if width > TABLE_COLS_MAX or len(rows) > TABLE_ROWS_MAX:
                raise ValueError(f"A table can hold at most {TABLE_ROWS_MAX} rows and {TABLE_COLS_MAX} columns; "
                                 f"this one has {len(rows)} rows and {width} columns.")
            h = [_line(x, "column name", LABEL_MAX, required=False) or "" for x in head]
            budget[0] += sum(len(x) for x in h)
            body = [[_runs(c, "a table cell", keep_quote, count, budget) for c in r] for r in rows]
            if h or body:
                out.append({"t": "table", "head": h, "rows": body})
        else:
            raise ValueError(f'A part of a written section is a heading, paragraph, list or table (not "{str(t)[:20]}").')
        if budget[0] > TEXT_MAX:
            raise ValueError(f"A written section can hold at most {TEXT_MAX:,} characters; this one has more. "
                             "Shorten it or split it into two sections.")
    return {"blocks": out}


# ── a diagram ────────────────────────────────────────────────────────────────────────────

def _id(v: Any, what: str) -> str:
    if not isinstance(v, (str, int)) or isinstance(v, bool):
        raise ValueError(f"Every {what} needs an id (letters, digits, - or _).")
    s = str(v).strip()
    if not s or len(s) > ID_MAX or not _ID.fullmatch(s):
        raise ValueError(f'The id "{s[:20]}" of a {what} is at most {ID_MAX} letters, digits, - or _.')
    return s


def _source(raw: Any, what: str, keep_quote: bool) -> Optional[Dict[str, Any]]:
    if raw in (None, "", {}):
        return None
    return _cite(raw, what, keep_quote)


def _frac(v: Any, what: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 <= v <= 1:
        raise ValueError(f"{what} is a number from 0 (low) to 1 (high).")
    return round(float(v), 3)


def clean_diagram(raw: Any, keep_quote: bool = False) -> Dict[str, Any]:
    """A diagram in its stored form. PURE. ValueError with one sentence on any refusal."""
    if not isinstance(raw, dict):
        raise ValueError("A diagram is {type: flow | swimlane | matrix, ...}.")
    typ = raw.get("type")
    if typ not in DIAGRAM_TYPES:
        raise ValueError(f'A diagram is a flow, a swimlane or a matrix (not "{str(typ)[:20]}").')
    out: Dict[str, Any] = {"type": typ}
    title = _line(raw.get("title"), "diagram's title", 120, required=False)
    if title:
        out["title"] = title
    if typ == "matrix":
        for ax in ("x", "y"):
            a = raw.get(ax)
            if not isinstance(a, dict):
                raise ValueError(f"A matrix needs {ax}: {{label, low, high}}.")
            out[ax] = {k: _line(a.get(k), f"matrix {ax} {k}", 40) for k in ("label", "low", "high")}
        its = raw.get("items") or []
        if not isinstance(its, list):
            raise ValueError("A matrix's items are a list: [{label, x, y, source?}].")
        if len(its) > ITEMS_MATRIX_MAX:
            raise ValueError(f"A matrix can hold at most {ITEMS_MATRIX_MAX} items; this one has {len(its)}.")
        seen = 0
        out["items"] = []
        for it in its:
            if not isinstance(it, dict):
                raise ValueError("A matrix's items are objects: {label, x, y, source?}.")
            e: Dict[str, Any] = {"label": _line(it.get("label"), "item's label", LABEL_MAX),
                                 "x": _frac(it.get("x"), "An item's x"), "y": _frac(it.get("y"), "An item's y")}
            src = _source(it.get("source"), "an item", keep_quote)
            if src:
                seen += 1
                e["source"] = src
            out["items"].append(e)
        if seen > CITES_MAX:
            raise ValueError(f"A diagram can hold at most {CITES_MAX} sources.")
        return out
    nodes, edges = raw.get("nodes") or [], raw.get("edges") or []
    if not isinstance(nodes, list) or not isinstance(edges, list):
        raise ValueError("A diagram's nodes and edges are lists.")
    if len(nodes) > NODES_MAX:
        raise ValueError(f"A diagram can hold at most {NODES_MAX} boxes; this one has {len(nodes)}.")
    if len(edges) > EDGES_MAX:
        raise ValueError(f"A diagram can hold at most {EDGES_MAX} arrows; this one has {len(edges)}.")
    lanes: List[Dict[str, str]] = []
    if typ == "swimlane":
        raw_lanes = raw.get("lanes") or []
        if not isinstance(raw_lanes, list) or not raw_lanes:
            raise ValueError("A swimlane diagram needs lanes: [{id, label}].")
        if len(raw_lanes) > LANES_MAX:
            raise ValueError(f"A swimlane diagram can hold at most {LANES_MAX} lanes; this one has {len(raw_lanes)}.")
        for ln in raw_lanes:
            if not isinstance(ln, dict):
                raise ValueError("A lane is {id, label}.")
            lid = _id(ln.get("id"), "lane")
            if any(x["id"] == lid for x in lanes):
                raise ValueError(f'Two lanes are called "{lid}".')
            lanes.append({"id": lid, "label": _line(ln.get("label"), "lane's label", LABEL_MAX)})
        out["lanes"] = lanes
    ids: List[str] = []
    out["nodes"] = []
    sources = 0
    for n in nodes:
        if not isinstance(n, dict):
            raise ValueError("A box is {id, label, source?}.")
        nid = _id(n.get("id"), "box")
        if nid in ids:
            raise ValueError(f'Two boxes are called "{nid}".')
        e = {"id": nid, "label": _line(n.get("label"), "box's label", LABEL_MAX)}
        if typ == "swimlane":
            lane = n.get("lane")
            if lane not in [x["id"] for x in lanes]:
                raise ValueError(f'The box "{e["label"][:30]}" is in a lane ("{str(lane)[:20]}") that is not one of the lanes.')
            e["lane"] = lane
        src = _source(n.get("source"), "a box", keep_quote)
        if src:
            sources += 1
            e["source"] = src
        ids.append(nid)
        out["nodes"].append(e)
    if sources > CITES_MAX:
        raise ValueError(f"A diagram can hold at most {CITES_MAX} sources.")
    out["edges"] = []
    seen_e = set()
    for ed in edges:
        if not isinstance(ed, dict):
            raise ValueError("An arrow is {from, to, label?}.")
        a, b = ed.get("from"), ed.get("to")
        for end, nm in ((a, "from"), (b, "to")):
            if str(end).strip() not in ids:
                raise ValueError(f'An arrow goes {nm} "{str(end)[:30]}", which is not one of the boxes.')
        a, b = str(a).strip(), str(b).strip()
        lab = _line(ed.get("label"), "arrow's label", LABEL_MAX, required=False)
        if (a, b, lab) in seen_e:
            continue
        seen_e.add((a, b, lab))
        out["edges"].append({"from": a, "to": b, **({"label": lab} if lab else {})})
    return out


def clean_content(kind: str, raw: Any, keep_quote: bool = False) -> Dict[str, Any]:
    if kind == "text":
        return clean_text(raw, keep_quote)
    if kind == "diagram":
        return clean_diagram(raw, keep_quote)
    raise ValueError("Only a written section or a diagram has this content.")


# ── the citations: every one a document of this project, every quote in it ───────────────

def cites_of(kind: str, content: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every citation in a (clean) content, in place (the dicts are the content's own)."""
    out: List[Dict[str, Any]] = []
    if kind == "text":
        def runs(rs):
            out.extend(r["cite"] for r in rs if r.get("cite"))
        for el in content.get("blocks") or []:
            if el["t"] == "p":
                runs(el["runs"])
            elif el["t"] in ("ul", "ol"):
                for it in el["items"]:
                    runs(it)
            elif el["t"] == "table":
                for row in el["rows"]:
                    for c in row:
                        runs(c)
    else:
        for n in (content.get("nodes") or []) + (content.get("items") or []):
            if n.get("source"):
                out.append(n["source"])
    return out


def seal(S, kind: str, content: Dict[str, Any]) -> Dict[str, Any]:
    """The content with its citations checked against the project: each document is there, each quote is in
    it (word for word, whitespace aside). The quote is replaced by its place and the document's fingerprint.
    A citation that already has a fingerprint and no quote is kept as it is (an edit that did not touch it).
    ValueError with one sentence on any refusal."""
    from . import factsheet as F
    from .. import reading
    content = copy.deepcopy(content)
    docs: Dict[str, Optional[Dict[str, Any]]] = {}
    for c in cites_of(kind, content):
        did = c["doc_id"]
        if did not in docs:
            docs[did] = F.document(S, did)
        d = docs[did]
        if d is None:
            raise ValueError(f'The document cited here ("{did[:40]}") is not in this project, so it cannot be cited.')
        q = c.pop("quote", None)
        if q:
            span = reading._locate(d["full"], q)
            if span is None:
                raise ValueError(f'The quote cited from "{_base(d["name"])}" is not in that document, word for word. '
                                 "Copy it exactly, or cite the document without a quote.")
            c["start"], c["end"], c["hash"] = span[0], span[1], d["hash"]
        elif "hash" not in c:
            c["hash"] = d["hash"]
    return content


def live_check(S, kind: str, content: Dict[str, Any]) -> None:
    """ValueError when a document the content cites is no longer in the project (used before an approval)."""
    from . import factsheet as F
    live = F._live(S._store())
    for c in cites_of(kind, content):
        if c["doc_id"] not in live:
            raise ValueError("a document it cites is gone")


def seal_op(S, op: Dict[str, Any]) -> Dict[str, Any]:
    """A layout op of the person's own, its content (if any) cleaned and sealed. Other ops pass through.
    ValueError with one sentence. The op is not changed; a new one is returned."""
    blk = op.get("block") if isinstance(op.get("block"), dict) else None
    if op.get("op") == "block_add" and blk and blk.get("kind") in KINDS and "content" in blk:
        c = seal(S, blk["kind"], clean_content(blk["kind"], blk["content"], keep_quote=True))
        return {**op, "block": {**blk, "content": c}}
    if op.get("op") == "block_edit" and "content" in op:
        kind = op.get("kind") if op.get("kind") in KINDS else _kind_of_content(op["content"])
        c = seal(S, kind, clean_content(kind, op["content"], keep_quote=True))
        return {**op, "content": c}
    return op


def _kind_of_content(c: Any) -> str:
    return "diagram" if isinstance(c, dict) and "type" in c else "text"


def _base(name: Any) -> str:
    return str(name or "").replace("\\", "/").rsplit("/", 1)[-1][:80]


# ── what the page serves ─────────────────────────────────────────────────────────────────

def names_of(store) -> Dict[str, str]:
    """{doc_id: file name} of every document in the project now (one query)."""
    try:
        return {r["doc_id"]: _base(r.get("source") or r["doc_id"]) for r in store.query("SELECT doc_id, source FROM document")}
    except Exception:  # noqa: BLE001
        return {}


def annotate(kind: str, content: Dict[str, Any], hash_of, live: Dict[str, str],
             at: Optional[str] = None) -> Dict[str, Any]:
    """{content, as_of, changed: [document names], forgotten: n}. `hash_of(doc_id)` is the document's fingerprint
    now (None when it is gone); `live` is `names_of`. A citation to a document that is gone is removed from the
    content and its place marked `gap`; the person's words are all kept. Each citation that stays gets the
    document's `name`."""
    content = copy.deepcopy(content or {})
    changed: Dict[str, str] = {}
    gone = 0

    def name_of(did: str) -> str:
        return live.get(did) or did

    def fix(holder: Dict[str, Any], key: str) -> None:
        nonlocal gone
        c = holder.get(key)
        if not c:
            return
        did = c["doc_id"]
        now = hash_of(did)
        if now is None or (live is not None and did not in live):
            gone += 1
            holder.pop(key, None)
            holder["gap"] = True
            return
        c["name"] = name_of(did)
        if c.get("hash") and c["hash"] != now:
            c["changed"] = True
            changed[did] = c["name"]

    if kind == "text":
        def runs(rs):
            for r in rs:
                fix(r, "cite")
        for el in content.get("blocks") or []:
            if el["t"] == "p":
                runs(el["runs"])
            elif el["t"] in ("ul", "ol"):
                for it in el["items"]:
                    runs(it)
            elif el["t"] == "table":
                for row in el["rows"]:
                    for c in row:
                        runs(c)
    else:
        for n in (content.get("nodes") or []) + (content.get("items") or []):
            fix(n, "source")
    return {"content": content, "as_of": at, "changed": sorted(changed.values()), "forgotten": gone}


def changed_line(names: List[str]) -> Optional[str]:
    if not names:
        return None
    return "A document cited here changed: " + ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")


# ── words, for an approval card and for an AI app ────────────────────────────────────────

def _flat(rs: List[Dict[str, Any]]) -> str:
    return "".join(r["text"] for r in rs)


def words(content: Dict[str, Any]) -> str:
    """A written section as plain lines (headings, paragraphs, list items with - or numbers, table rows with |)."""
    out: List[str] = []
    for el in (content or {}).get("blocks") or []:
        t = el["t"]
        if t == "h":
            out.append(el["text"])
        elif t == "p":
            out.append(_flat(el["runs"]))
        elif t in ("ul", "ol"):
            out += [(f"{i}. " if t == "ol" else "- ") + _flat(it) for i, it in enumerate(el["items"], 1)]
        elif t == "table":
            out.append(" | ".join(el["head"]))
            out += [" | ".join(_flat(c) for c in r) for r in el["rows"]]
    return "\n".join(x for x in out if x)


def outline(d: Dict[str, Any]) -> str:
    """A diagram in words: its boxes and arrows (or its lanes, or its items with where they sit)."""
    if not d:
        return ""
    lab = {n["id"]: n["label"] for n in d.get("nodes") or []}
    head = {"flow": "Flow", "swimlane": "Swimlane", "matrix": "Two-by-two"}.get(d.get("type"), "Diagram")
    title = f' "{d["title"]}"' if d.get("title") else ""
    if d.get("type") == "matrix":
        xa, ya = d["x"], d["y"]
        its = "; ".join(f'{i["label"]} ({_pos(i["x"], xa)}, {_pos(i["y"], ya)})' for i in d.get("items") or [])
        return f'{head}{title}: across {xa["label"]} ({xa["low"]} to {xa["high"]}), up {ya["label"]} ({ya["low"]} to {ya["high"]}). {its}'
    out = f"{head}{title}: "
    if d.get("type") == "swimlane":
        for ln in d["lanes"]:
            mine = [n["label"] for n in d["nodes"] if n.get("lane") == ln["id"]]
            out += f'{ln["label"]}: {", ".join(mine) or "nothing"}. '
    else:
        out += "boxes " + ", ".join(lab.values()) + ". "
    arrows = "; ".join(f'{lab.get(e["from"], e["from"])} to {lab.get(e["to"], e["to"])}' + (f' ({e["label"]})' if e.get("label") else "")
                       for e in d.get("edges") or [])
    return (out + ("Arrows: " + arrows + "." if arrows else "No arrows.")).strip()


def _pos(v: float, ax: Dict[str, str]) -> str:
    return ax["high"] if v >= 0.67 else ax["low"] if v <= 0.33 else "middle"


def read_line(kind: str, content: Dict[str, Any], cap: int = 400) -> str:
    """What an AI app reads of one block, on one line, cut at `cap`."""
    t = words(content).replace("\n", " / ") if kind == "text" else outline(content)
    t = " ".join(t.split())
    return t if len(t) <= cap else t[:cap - 1].rstrip() + "…"
