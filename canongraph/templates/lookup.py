"""What a sample asks for, and whether the open project has anything on it (25 Dec 2026).

The Templates screen shows this before a job is handed to the person's AI app: one line per part of the
sample (a field, a slide, a section, a workbook row) and the document in which its words were found.
It is a LOOK-UP, not a promise: the words of a part's name are matched against the words of the project's
passages (the keyword index, no model), so "found" means there are passages to use, never that they
answer the part. A part whose name says nothing to look for (a cover, "Agenda", "Date") is `skipped`,
not called missing.

It reads and nothing else: no event, no indexing, no model. It runs on one thread of its own that gives
way to a person's reads, so it cannot take a search's place; the parts are capped and the look-ups stop
after `BUDGET_S` (the rest are `later`, and the caller may go on from `next`)."""
from __future__ import annotations

import itertools
import os
import re
import sqlite3
import threading
import time
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple

from .structure import tokens_in

MAX_PARTS = 150
BUDGET_S = 1.5
SHEET_ROWS = 30              # a sheet with more filled rows than this is one part, not one per row
_WORDS_CAP = 6

_SMALL = set("a an and are as at be been by can do does for from had has have how if in into is it its may more must no "
             "not of on or our out per should so than that the their them these they this those to up us was we were what "
              "when where which who why will with would you your".split()) | set(
    # words of any status page: how much, how many, when, better or worse
    "need needed needs today now yet still inside outside within under over above below first second third last late early "
    "new old good high low full two three four five six seven eight nine ten eleven twelve one half "
    "week weeks month months daily weekly monthly january february march april june july august september october "
    "november december jan feb mar apr jun jul aug sep sept oct nov dec "
    "nok usd eur gbp sek dkk chf jpy cad aud inr cny pln czk mn bn".split())
# words that name a place in a document, not a subject
_PLACE = set("actual actuals background executive figure finding headline next planned step agenda appendix author body bullet client company contact contents cover customer date day document "
             "draft end field footer header heading id index insert introduction item key line list logo memo month name no "
             "note notes number overview owner page part prepared project q quarter questions ref report row section sheet "
             "slide source sources sub subject subtitle summary table text thank thanks title total unit value version "
             "year period recipient sender signature sample template".split())

_POOL = None
_LOCK = threading.Lock()
_CACHE: "OrderedDict[str, Tuple[List[Dict[str, Any]], int]]" = OrderedDict()


def pool():
    """One thread: one look-up at a time, never a thread a search needs."""
    global _POOL
    with _LOCK:
        if _POOL is None:
            from concurrent.futures import ThreadPoolExecutor
            from .. import bgpriority
            _POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cg-template-lookup",
                                       initializer=bgpriority.mark)
        return _POOL


def forget() -> None:
    with _LOCK:
        _CACHE.clear()


# ── the parts of a sample ───────────────────────────────────────────────────────────────────

def _clean(text: Any, cap: int = 90) -> str:
    from ..handoff import _one_line
    return _one_line(text, cap)


def plain(token: str) -> str:
    """"status_summary" -> "Status summary"."""
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", token)
    s = " ".join(re.sub(r"[_.\-]+", " ", s).split()) or token
    return s[:1].upper() + s[1:]


def look_words(text: str) -> List[str]:
    """The words worth looking for: no small words, no numbers, no words that only name a place."""
    out: List[str] = []
    for w in re.findall(r"[^\W_]+", text.lower()):
        if len(w) < 2 or w in _SMALL or w in _PLACE or (w.endswith("s") and w[:-1] in _PLACE) \
                or any(ch.isdigit() for ch in w):
            continue
        stem = w[:-3] if len(w) > 6 and w.endswith("ies") else \
            w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith(("ss", "us", "is")) else w
        if stem not in out:
            out.append(stem)
    return out[:_WORDS_CAP]


def _names_of(groups: List[List[Any]]) -> set:
    """The old subject's names: words that come back all over the sample, or a name on its cover that
    comes back in it. Looking for those would only say that this project is about something else."""
    seen: Dict[str, int] = {}
    small: set = set()
    for us in groups:
        words = [w for u in us for w in re.findall(r"[^\W\d_]+", u.text)]
        small |= {w for w in words if w.islower()}
        for w in {w.lower() for w in words}:
            seen[w] = seen.get(w, 0) + 1
    cover = {w.lower() for u in (groups[0] if groups else []) if u.role == "title" or u.cover
             for w in re.findall(r"[^\W\d_]+", u.text) if w[0].isupper()}
    often = max(3, -(-len(groups) * 6 // 10))
    return {w for w, n in seen.items() if w not in small and (n >= often or (w in cover and n >= 2))}


def _short(text: str) -> str:
    """The label in a line: a few words, or what stands before a colon."""
    text = text.split(":")[0] if ":" in text[:40] else text
    return text if len(text.split()) <= 5 and text[-1:] not in ".;" else ""


def _slide_words(us: List[Any], names: set) -> List[str]:
    """What to look for on a finished slide: its title, then its table headings and short labels."""
    said = [u.text for u in us if u.role == "title"] or [us[0].text]
    said += [_short(u.text) for u in us if u.role != "title" and not u.where.endswith("notes")]
    out: List[str] = []
    for t in said:
        for w in look_words(" ".join(w for w in re.findall(r"[^\W_]+", t) if w.lower() not in names)):
            if w not in out:
                out.append(w)
    return out[:_WORDS_CAP + 2]


def _part(pid: str, label: str, place: str, how: str, words: Optional[List[str]] = None) -> Dict[str, Any]:
    """`how` tells the AI app which part this is, in the fill's own terms."""
    label = _clean(label)
    return {"id": pid, "label": label, "place": _clean(place), "how": how,
            "words": look_words(label) if words is None else words}


def _quoted(s: str) -> str:
    from ..handoff import _call_arg
    return _call_arg(_clean(s))


def _token(tok: str, place: str) -> Dict[str, Any]:
    from ..handoff import _call_arg
    return _part("f:" + tok, plain(tok), place, f"field {_call_arg(tok)}")


def _deck_parts(units) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    slides = [(n, list(g)) for n, g in itertools.groupby((u for u in units if u.slide), key=lambda u: u.slide)]
    names = _names_of([us for _n, us in slides])
    for n, us in slides:
        toks = [t for u in us for t in tokens_in(u.text)]
        if toks:
            out += [_token(t, f"Slide {n}") for t in toks]
            continue
        head = next((u for u in us if u.role == "title"), us[0])
        out.append(_part(f"s:{n}", head.text, f"Slide {n}", f"slide {n} ({_quoted(head.text)})",
                         [] if us[0].cover else _slide_words(us, names)))
    out += [_token(t, "Every slide") for u in units if not u.slide for t in tokens_in(u.text)]
    return out


def _page_parts(units) -> List[Dict[str, Any]]:
    """A document's parts: its sections, or the fields inside a section that has fields."""
    body = [u for u in units if u.where != "header or footer"]
    out: List[Dict[str, Any]] = []
    secs: List[List[Any]] = []
    for u in body:
        if u.role in ("title", "heading") or not secs:
            secs.append([u])
        else:
            secs[-1].append(u)
    if len(secs) == 1 and secs[0][0].role == "text":     # no headings at all: paragraph by paragraph
        secs = [[u] for u in body]
    names = _names_of(secs)
    for us in secs:
        head = us[0]
        toks = [t for u in us for t in tokens_in(u.text)]
        if toks:
            named = head.role != "text" and not tokens_in(head.text)
            out += [_token(t, head.text if named else "") for t in toks]
            continue
        label = re.sub(r"^#{1,6}\s+", "", head.text)
        span = f"p:{us[0].n}" + (f" to p:{us[-1].n}" if len(us) > 1 else "")
        words = [] if head.role == "title" or len(label.split()) > 12 else look_words(
            " ".join(w for w in re.findall(r"[^\W_]+", label) if w.lower() not in names))
        out.append(_part(f"h:{head.n}", label, "", f"{_quoted(label)} ({span})", words))
    out += [_token(t, "Header or footer") for u in units if u.where == "header or footer" for t in tokens_in(u.text)]
    return out


def _book_parts(cells) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for si, (sheet, group) in enumerate(itertools.groupby(cells, key=lambda c: c["sheet"])):
        rows: List[Dict[str, Any]] = []
        cs = list(group)
        for c in cs:
            if isinstance(c["value"], str) and not c["formula"]:
                rows += [_token(t, sheet) for t in tokens_in(c["value"])]
        labelled = []
        for r, row in itertools.groupby(cs, key=lambda c: c["row"]):
            row = list(row)
            name = next((c for c in row if isinstance(c["value"], str) and not c["formula"]
                         and not tokens_in(c["value"])), None)
            if name and any(c["col"] > name["col"] and not isinstance(c["value"], str) for c in row):
                labelled.append(_part(f"r:{si}:{r}", name["value"], sheet,
                                      f"sheet {_quoted(sheet)}, row {r} ({_quoted(name['value'])})"))
        if len(labelled) > SHEET_ROWS or not (labelled or rows):
            labelled = [_part(f"x:{si}", sheet, "Sheet", f"sheet {_quoted(sheet)}")]
        out += rows + labelled
    return out


def parts_of(meta: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], int]:
    """(the sample's parts, how many more there are than `MAX_PARTS`). Kept per stored file version."""
    key = str(meta.get("sha256") or "")
    with _LOCK:
        if key and key in _CACHE:
            _CACHE.move_to_end(key)
            return _CACHE[key]
    from . import pieces, store as TS
    path = TS.path_of(meta)
    if meta["kind"] == "xlsx":
        found = _book_parts(pieces.cells(path))
    else:
        units = pieces.listing(path, meta["kind"])
        found = _deck_parts(units) if meta["kind"] == "pptx" else _page_parts(units)
        from .parts import scan_tokens
        from .ooxml import as_document
        with as_document(path) as p:                      # fields in a chart or another odd place
            found += [_token(t, "") for t in scan_tokens(p, meta["kind"])]
        found += [_token(t, "") for t in _controls(path, meta["kind"])]
    seen: set = set()
    found = [p for p in found if not (p["id"] in seen or seen.add(p["id"]))]
    got = (found[:MAX_PARTS], max(0, len(found) - MAX_PARTS))
    with _LOCK:
        _CACHE[key] = got
        while len(_CACHE) > 8:
            _CACHE.popitem(last=False)
    return got


def _controls(path: str, kind: str) -> List[str]:
    """The names of a Word file's content controls: fields of another kind."""
    if kind != "docx":
        return []
    from .ooxml import as_document
    import docx
    from .fill import _docx_roots, _w
    out = []
    with as_document(path) as p:
        for root, _parent in _docx_roots(docx.Document(p)):
            for sdt in root.iter(_w("sdt")):
                for tag in ("tag", "alias"):
                    el = sdt.find(f"{_w('sdtPr')}/{_w(tag)}")
                    if el is not None and el.get(_w("val")):
                        out.append(el.get(_w("val")))
                        break
    return out


def version_of(meta: Dict[str, Any]) -> str:
    return str(meta.get("sha256") or "")[:16]


# ── the look-up ─────────────────────────────────────────────────────────────────────────────

def _match(words: List[str]) -> str:
    """Every word for one or two; any two of them for more, in one passage."""
    need = min(len(words), 2)
    terms = [f'"{w}"*' if len(w) > 3 else f'"{w}"' for w in words]      # letters only: see look_words
    return "(" + " OR ".join("(" + " AND ".join(c) + ")" for c in itertools.combinations(terms, need)) + ")"


def _find(store, words: List[str]) -> Optional[Dict[str, Any]]:
    for again in (True, False):
        table, mq = store.fts_match(_match(words))
        extra = "page, heading_path" if table == "chunk_fts2" else "NULL AS page, NULL AS heading_path"
        try:
            rows = store.query(f"SELECT doc_id, source, {extra} FROM {table} WHERE {table} MATCH ? "
                               "ORDER BY rank LIMIT 1", (mq,))
            return rows[0] if rows else None
        except sqlite3.OperationalError as e:
            if "no such table" in str(e):
                return None                               # nothing has been indexed yet
            if not again:                                 # the index changed tables under the read: once more
                raise
    return None


def _shown(row: Dict[str, Any]) -> Dict[str, Any]:
    from ..locators import locator
    src = str(row.get("source") or "")
    name = os.path.basename(src.replace("\\", "/")) or row["doc_id"]
    return {"doc_id": row["doc_id"], "name": _clean(name, 160),
            "place": _clean(locator(src, page=row.get("page"), heading_path=row.get("heading_path")) or "", 100)}


def run(meta: Dict[str, Any], store, start: int = 0) -> Dict[str, Any]:
    t0 = time.monotonic()
    parts, more = parts_of(meta)
    read_s = time.monotonic() - t0
    t1 = time.monotonic()
    known: Dict[tuple, Optional[Dict[str, Any]]] = {}
    out, nxt, asked = [], None, 0
    for i, p in enumerate(parts):
        row = {"id": p["id"], "label": p["label"], "place": p["place"], "status": "skipped"}
        out.append(row)
        if not p["words"]:
            continue
        key = tuple(p["words"])
        if key not in known:
            if i < start or nxt is not None or (asked and time.monotonic() - t1 >= BUDGET_S):
                row["status"] = "later"
                if i >= start and nxt is None:
                    nxt = i
                continue
            known[key] = _find(store, p["words"])
            asked += 1
        hit = known[key]
        row["status"] = "found" if hit else "none"
        if hit:
            row["doc"] = _shown(hit)
    return {"template": meta["name"], "kind": meta["kind"], "version": version_of(meta), "parts": out, "more": more,
            "next": nxt, "sample": not any(p["id"].startswith("f:") for p in parts),
            "empty": not store.query("SELECT 1 AS x FROM document LIMIT 1"),
            "ms": {"read": round(read_s * 1000), "look": round((time.monotonic() - t1) * 1000)}}
