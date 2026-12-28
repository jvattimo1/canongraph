"""Deterministic contextual headers for retrieval (cg71).

A chunk out of context is ambiguous: "Net ARR grew 12%." does not say WHICH company, document or
year. The header is the running title a reader would see at the top of the page -

    <document title> | <document type> | <date> | <section / sheet > range> | rows: <row labels>

- computed from what the log already holds (file name, opening text, the chunk's heading path and,
for a table chunk, its first-column row labels). No model, no network, same output on replay.

Where it goes (each part measurable on its own, the cg71 ranking report):
  * the BM25 index (`chunk_fts2.ctx`, a second weighted column) - so "healthcare pass 2023" can hit a
    chunk whose BODY never says the year but whose file name and date do;
  * the cross-encoder's input at rerank time (header + chunk), minus the document-type segment
    (CG_CTX_RERANK=notype, the measured best view; the type label is classifier noise to a ranker);
  * OPTIONALLY the embedding text of the chunk (CG_CTX_EMBED=on; off by default - measured no
    better than the "title > heading" framing, and off keeps every existing vector valid).
It is NEVER shown to the agent and never part of a citation span.

`INDEX_VERSION` names the shape of these derived indexes; a memory recorded at a lower version is
re-indexed in the background (`canongraph/reindex.py`) without blocking a read.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Sequence

INDEX_VERSION = 2          # 1 = text-only FTS + "title > heading" embedding framing; 2 = this module

_TABLE_HEAD = re.compile(r"^Table \d+ on sheet [^:\n]*:[^\n]*\n(?P<head>[^\n]*)\n", re.S)
_ROW_MAX = 14              # row labels kept per table chunk
_LABEL_MAX = 40
_HEADER_MAX = 420


def mode(name: str, default: str = "on") -> str:
    return (os.getenv(name) or default).strip().lower()


def rerank_fields() -> str:
    """CG_CTX_RERANK value: off | on | title | notype | nodate | norows | title+heading."""
    return mode("CG_CTX_RERANK", "notype")


def enabled(name: str, default: str = "on") -> bool:
    """CG_CTX_FTS / CG_CTX_EMBED / CG_CTX_RERANK / CG_CTX_ROWS / CG_CTX_OBS: 'off' disables one use
    (ablation and a field escape hatch). Defaults are set by measurement."""
    return mode(name, default) not in ("0", "off", "false", "no")


def document_facts(source: Optional[str], text: Optional[str]) -> Dict[str, Any]:
    """The per-document half of the header: `{title, type, date}`. Cheap and pure."""
    from .docdates import parse as _parse
    from .doctypes import classify as _cl
    name = os.path.basename(str(source or ""))
    title = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", name)
    title = re.sub(r"[_]+", " ", title).strip()
    typ = ""
    try:
        c = _cl.classify(name, text)
        typ = "" if c["type"] == "other" else c["label"]
    except Exception:  # noqa: BLE001
        pass
    ext = os.path.splitext(name)[1].lower()
    kind = {".eml": "email", ".msg": "email", ".ics": "calendar invite", ".vtt": "call transcript",
            ".csv": "spreadsheet", ".xlsx": "spreadsheet", ".xls": "spreadsheet",
            ".pptx": "slides", ".docx": "document", ".pdf": "document"}.get(ext, "")
    date = ""
    try:
        hit = _parse.find(title)
        if not hit:      # the body's own opening date, only a DAY or a MONTH (a bare year in a
            hit = [h for h in _parse.find((text or "")[:600])   # table is a column, not a date)
                   if h.get("precision") in ("day", "month")]
        if hit:
            d = hit[0]
            date = d.get("display") or d.get("label") or ""
    except Exception:  # noqa: BLE001
        pass
    return {"title": title, "type": typ, "kind": kind, "date": date}


def row_labels(chunk: str) -> str:
    """For a table chunk ("Table N on sheet S: A1:E75 ... / header row / data rows"), the first-column
    values of its first rows - what a person scanning the table reads down the left edge."""
    if not chunk.startswith("Table "):
        return ""
    lines = chunk.split("\n")
    if len(lines) < 3:
        return ""
    out: List[str] = []
    seen = set()
    for ln in lines[2:]:
        cell = ln.split("|", 1)[0].strip()
        if not cell or cell in seen or len(cell) > _LABEL_MAX * 2:
            continue
        seen.add(cell)
        out.append(cell[:_LABEL_MAX])
        if len(out) >= _ROW_MAX:
            break
    return ", ".join(out)


def chunk_header(facts: Dict[str, Any], heading_path: Optional[str], chunk: str = "") -> str:
    """The header of ONE chunk (see the module doc). '' when nothing is known."""
    parts = [facts.get("title") or ""]
    t = facts.get("type") or ""
    k = facts.get("kind") or ""
    if t:
        parts.append(t)
    elif k:
        parts.append(k)
    if facts.get("date"):
        parts.append(facts["date"])
    hp = (heading_path or "").strip()
    if hp:
        parts.append(hp)
    if enabled("CG_CTX_ROWS"):
        rl = row_labels(chunk)
        if rl:
            parts.append("rows: " + rl)
    h = " | ".join(p for p in parts if p)
    return h[:_HEADER_MAX]


def observation_keys(store, doc_id: str, rows: Sequence[Dict[str, Any]]) -> Dict[int, str]:
    """{chunk index: "figures: Adjusted EBITDA FY25; ARR FY24"} - the dated, cited figures extraction
    recorded FROM this document (A4 observations), keyed to the chunk whose span holds each quote, so
    a question naming a measure and a period reaches the passage that states it even when the
    passage words it differently. Live rows only. {} when none, or when the table does not exist."""
    try:
        obs = store.query(
            "SELECT measure, measure_label, period, period_label, chunk_id, char_start FROM observation "
            "WHERE doc_id=? AND superseded_by IS NULL ORDER BY seq, obs_id LIMIT 400", (doc_id,))
    except Exception:  # noqa: BLE001
        return {}
    by: Dict[int, List[str]] = {}
    for o in obs:
        idx = None
        for i, r in enumerate(rows):
            if o.get("chunk_id") and r.get("chunk_id") == o["chunk_id"]:
                idx = i
                break
            cs, ce = r.get("char_start"), r.get("char_end")
            if o.get("char_start") is not None and cs is not None and ce is not None \
                    and cs <= o["char_start"] < ce:
                idx = i
                break
        if idx is None:
            continue
        key = f"{o.get('measure_label') or o.get('measure')} {o.get('period_label') or o.get('period')}".strip()
        if key and key not in by.setdefault(idx, []) and len(by[idx]) < 12:
            by[idx].append(key)
    return {i: "figures: " + "; ".join(v) for i, v in by.items()}


def doc_headers(source: Optional[str], text: Optional[str], rows: Sequence[Dict[str, Any]],
                store=None, doc_id: Optional[str] = None) -> List[str]:
    """Headers for every chunk row of one document (`rows`: {text, heading_path, ...}). With a
    `store` and CG_CTX_OBS=on, each chunk's header also carries the figures recorded from it."""
    facts = document_facts(source, text)
    out = [chunk_header(facts, r.get("heading_path"), r.get("text") or "") for r in rows]
    if store is not None and doc_id and enabled("CG_CTX_OBS", "off"):
        for i, k in observation_keys(store, doc_id, rows).items():
            out[i] = (out[i] + " | " + k)[:_HEADER_MAX + 200]
    return out


_DATE_SEG = re.compile(r"^\d{1,2} [A-Z][a-z]{2} \d{4}$|^[A-Z][a-z]{2} \d{4}$|^(?:19|20)\d{2}(?:-\d{2}(?:-\d{2})?)?$|^Q[1-4] ")


def reranker_view(ctx: str, fields: str) -> str:
    """Which parts of a stored header the cross-encoder reads (CG_CTX_RERANK): 'on'/'all' = all of
    it; 'title' = the title only; 'notype' = without the document type; 'nodate'; 'norows'."""
    f = (fields or "on").strip().lower()
    if not ctx or f in ("on", "all", "1", "true", "yes"):
        return ctx
    parts = ctx.split(" | ")
    from .doctypes import classify as _cl
    types = set(_cl.LABELS.values()) | {"email", "calendar invite", "call transcript", "spreadsheet",
                                        "slides", "document"}
    keep = []
    for i, seg in enumerate(parts):
        is_type = i > 0 and seg in types
        is_date = i > 0 and bool(_DATE_SEG.match(seg))
        is_rows = seg.startswith("rows: ")
        if f == "title" and i > 0:
            continue
        if f == "notype" and is_type:
            continue
        if f == "nodate" and is_date:
            continue
        if f == "norows" and is_rows:
            continue
        if f == "title+heading" and (is_type or is_date or is_rows):
            continue
        keep.append(seg)
    return " | ".join(keep)


def render(ctx: str, chunk: str) -> str:
    """The exact string a header-aware consumer (embedder, cross-encoder) reads for a chunk."""
    return f"{ctx}\n\n{chunk}" if ctx else chunk
