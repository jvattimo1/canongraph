"""Deterministic structure reading (no model): what a template OFFERS to fill.

    pptx/potx  layouts + placeholders (name, type, size), existing slides, theme fonts / colours,
               {{tokens}} in slide text and notes
    docx/dotx  headings, paragraph styles, content controls (sdt tag), bookmarks, tables, {{tokens}}
    xlsx       sheets, named ranges, tables (headers), input cells vs formula cells, {{tokens}}
    text       {{placeholders}} + section headings (and an excerpt, for a writing-style sample)

`read_structure(path, kind)` returns a plain dict; `render_compact` is the capped text an agent
reads through `read(doc="@template:<name>")`."""
from __future__ import annotations

import datetime
import os
import re
import zipfile
from typing import Any, Dict, List, Optional

TOKEN_RE = re.compile(r"\{\{\s*([A-Za-z0-9_][A-Za-z0-9_.\- ]*?)\s*\}\}")
EMU_IN = 914400.0
LIST_CAP = 40
FIELD_CAP = 60


def tokens_in(text: str) -> List[str]:
    return [m.group(1).strip() for m in TOKEN_RE.finditer(text or "")]


def _uniq(seq):
    seen, out = set(), []
    for x in seq:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def _inch(v) -> Optional[float]:
    return None if v is None else round(int(v) / EMU_IN, 2)


# ── pptx ────────────────────────────────────────────────────────────────────────────────────

def _theme(prs) -> Dict[str, Any]:
    from lxml import etree
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT
    out: Dict[str, Any] = {"fonts": {}, "colors": {}}
    try:
        part = prs.slide_master.part.part_related_by(RT.THEME)
        root = etree.fromstring(part.blob)
    except Exception:  # noqa: BLE001
        return out
    ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
    for tag in ("major", "minor"):
        el = root.find(f".//a:fontScheme/a:{tag}Font/a:latin", ns)
        if el is not None:
            out["fonts"][tag] = el.get("typeface")
    scheme = root.find(".//a:clrScheme", ns)
    if scheme is not None:
        out["name"] = scheme.get("name")
        for child in scheme:
            nm = etree.QName(child).localname
            inner = child[0] if len(child) else None
            if inner is not None:
                out["colors"][nm] = inner.get("val") if inner.get("val") and \
                    etree.QName(inner).localname == "srgbClr" else inner.get("lastClr")
    return out


def _ph_info(ph) -> Dict[str, Any]:
    pf = ph.placeholder_format
    t = str(pf.type).split(".")[-1].split(" ")[0] if pf.type is not None else "OBJECT"
    return {"idx": pf.idx, "name": ph.name, "type": t, "left_in": _inch(ph.left),
            "top_in": _inch(ph.top), "w_in": _inch(ph.width), "h_in": _inch(ph.height)}


def _read_pptx(path: str) -> Dict[str, Any]:
    from pptx import Presentation
    prs = Presentation(path)
    layouts = []
    for i, lay in enumerate(prs.slide_layouts):
        layouts.append({"index": i, "name": lay.name,
                        "placeholders": [_ph_info(p) for p in lay.placeholders]})
    slides, toks = [], []
    for n, sl in enumerate(prs.slides, 1):
        shapes = []
        for sh in sl.shapes:
            txt = sh.text_frame.text if getattr(sh, "has_text_frame", False) and sh.has_text_frame else ""
            d: Dict[str, Any] = {"name": sh.name, "kind": str(sh.shape_type).split(".")[-1].split(" ")[0]
                                 if sh.shape_type is not None else "SHAPE"}
            if sh.is_placeholder:
                d["placeholder_idx"] = sh.placeholder_format.idx
            if txt:
                d["text"] = txt[:160]
            if getattr(sh, "has_table", False) and sh.has_table:
                tb = sh.table
                d["table"] = {"rows": len(tb.rows), "cols": len(tb.columns),
                              "header": [c.text for c in tb.rows[0].cells][:12]}
                txt += " ".join(c.text for r in tb.rows for c in r.cells)
            toks += tokens_in(txt)
            shapes.append(d)
        note = sl.notes_slide.notes_text_frame.text if sl.has_notes_slide else ""
        toks += tokens_in(note)
        slides.append({"n": n, "layout": sl.slide_layout.name, "shapes": shapes,
                       "has_notes": bool(note.strip())})
    return {"kind": "pptx",
            "slide_size_in": [_inch(prs.slide_width), _inch(prs.slide_height)],
            "theme": _theme(prs), "layouts": layouts, "slides": slides,
            "tokens": _uniq(toks)}


# ── docx ────────────────────────────────────────────────────────────────────────────────────

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _q(tag: str) -> str:
    return "{%s}%s" % (W, tag)


def _read_docx(path: str) -> Dict[str, Any]:
    import docx
    d = docx.Document(path)
    body = d.element.body
    headings, styles, toks = [], {}, []
    for p in d.paragraphs:
        sn = p.style.name if p.style is not None else "Normal"
        styles[sn] = styles.get(sn, 0) + 1
        if re.match(r"^(Heading \d|Title|Subtitle)", sn) and p.text.strip():
            headings.append({"style": sn, "text": p.text.strip()[:120]})
        toks += tokens_in(p.text)
    tables = []
    for i, t in enumerate(d.tables):
        hdr = [c.text.strip() for c in t.rows[0].cells] if t.rows else []
        for r in t.rows:
            for c in r.cells:
                toks += tokens_in(c.text)
        tables.append({"index": i, "rows": len(t.rows), "cols": len(t.columns), "header": hdr[:12],
                       "style": t.style.name if t.style is not None else None})
    controls = []
    for sdt in body.iter(_q("sdt")):
        pr = sdt.find(_q("sdtPr"))
        tag = alias = None
        if pr is not None:
            el = pr.find(_q("tag"))
            tag = el.get(_q("val")) if el is not None else None
            el = pr.find(_q("alias"))
            alias = el.get(_q("val")) if el is not None else None
        content = sdt.find(_q("sdtContent"))
        text = "".join(t.text or "" for t in content.iter(_q("t"))) if content is not None else ""
        controls.append({"tag": tag, "alias": alias, "text": text[:80]})
    bookmarks = _uniq(b.get(_q("name")) for b in body.iter(_q("bookmarkStart"))
                      if b.get(_q("name")) and not b.get(_q("name")).startswith("_"))
    hf = []
    for s in d.sections:
        for part in (s.header, s.footer):
            for p in part.paragraphs:
                toks += tokens_in(p.text)
                if p.text.strip():
                    hf.append(p.text.strip()[:80])
    sec = d.sections[0] if d.sections else None
    return {"kind": "docx", "headings": headings, "styles": styles, "tables": tables,
            "content_controls": controls, "bookmarks": bookmarks,
            "tokens": _uniq(toks), "header_footer": _uniq(hf)[:6],
            "page_in": [_inch(sec.page_width), _inch(sec.page_height)] if sec else None}


# ── xlsx ────────────────────────────────────────────────────────────────────────────────────

CELL_SCAN_CAP = 20000


def _read_xlsx(path: str) -> Dict[str, Any]:
    import openpyxl
    wb = openpyxl.load_workbook(path)           # formulas, not cached values
    names = []
    try:
        items = list(wb.defined_names.items())
    except AttributeError:                       # very old openpyxl
        items = [(d.name, d) for d in wb.defined_names.definedName]
    for nm, dn in items:
        names.append({"name": nm, "ref": getattr(dn, "attr_text", None)})
    sheets, toks = [], []
    scanned = 0
    for ws in wb.worksheets:
        formulas, inputs, labels = [], [], 0
        for row in ws.iter_rows():
            for c in row:
                if c.value is None:
                    continue
                scanned += 1
                if scanned > CELL_SCAN_CAP:
                    break
                v = c.value
                if isinstance(v, str) and v.startswith("="):
                    formulas.append({"cell": c.coordinate, "formula": v[:90]})
                elif isinstance(v, (int, float)) and not isinstance(v, bool):
                    inputs.append({"cell": c.coordinate, "value": v})
                elif isinstance(v, datetime.date):
                    inputs.append({"cell": c.coordinate, "value": v.strftime("%Y-%m-%d")})
                elif isinstance(v, str):
                    labels += 1
                    toks += tokens_in(v)
        tables = [{"name": t.name, "ref": t.ref,
                   "headers": [c.name for c in getattr(t, "tableColumns", [])][:12]}
                  for t in ws.tables.values()]
        sheets.append({"name": ws.title, "dims": ws.dimensions, "state": ws.sheet_state,
                       "formula_count": len(formulas), "input_count": len(inputs),
                       "label_count": labels, "formulas": formulas[:LIST_CAP],
                       "inputs": inputs[:LIST_CAP], "tables": tables,
                       "merged": len(ws.merged_cells.ranges)})
    return {"kind": "xlsx", "sheets": sheets, "named_ranges": names, "tokens": _uniq(toks)}


# ── text ────────────────────────────────────────────────────────────────────────────────────

def _read_text(path: str) -> Dict[str, Any]:
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    heads = []
    for ln, line in enumerate(text.splitlines(), 1):
        m = re.match(r"^(#{1,6})\s+(.*\S)\s*$", line)
        if m:
            heads.append({"line": ln, "level": len(m.group(1)), "text": m.group(2)[:100]})
        elif re.match(r"^[A-Z][A-Z0-9 &/\-]{3,60}:?\s*$", line.strip()) and line.strip() == line:
            heads.append({"line": ln, "level": 1, "text": line.strip().rstrip(":")})
    counts: Dict[str, int] = {}
    for tk in tokens_in(text):
        counts[tk] = counts.get(tk, 0) + 1
    return {"kind": "text", "chars": len(text), "lines": text.count("\n") + 1,
            "tokens": list(counts), "token_counts": counts, "headings": heads,
            "excerpt": text[:700]}


def read_structure(path: str, kind: Optional[str] = None) -> Dict[str, Any]:
    if kind is None:
        from .store import kind_of
        kind = kind_of(path)
    if kind in ("pptx", "docx", "xlsx") and not zipfile.is_zipfile(path):
        raise ValueError("not an Office Open XML file")
    if kind in ("pptx", "docx", "xlsx"):
        from ..extract.archive import check_zip_limits
        check_zip_limits(path, "template")
    from .ooxml import as_document
    with as_document(path) as p:
        st = {"pptx": _read_pptx, "docx": _read_docx, "xlsx": _read_xlsx, "text": _read_text}[kind](p)
        if kind != "text":
            from .parts import scan_tokens
            st["tokens"] = _uniq(st["tokens"] + scan_tokens(p, kind))
    return st


# ── the compact text an agent reads ─────────────────────────────────────────────────────────

def _clip(text: str, cap: int) -> str:
    if len(text) <= cap:
        return text
    cut = text.rfind("\n", 0, cap - 60)
    cut = cut if cut > cap * 0.5 else cap - 60
    return text[:cut].rstrip() + f"\n(cut at {cap} chars; ask for one part with read(doc=\"@template:<name>\", at=\"layouts\"|\"slides\"|\"sheets\"|...))"


def render_compact(meta: Dict[str, Any], st: Dict[str, Any], cap: int = 4000,
                   at: Optional[str] = None) -> str:
    k = st["kind"]
    L: List[str] = [f"template {meta['name']} [{k}] {meta.get('description') or ''}".rstrip()]
    if meta.get("tags"):
        L.append("tags: " + ", ".join(meta["tags"]))
    want = (at or "").strip().lower()

    def show(section: str) -> bool:
        return not want or want == section

    if st.get("tokens") and show("tokens"):
        toks = st["tokens"] if want == "tokens" else st["tokens"][:FIELD_CAP]
        more = len(st["tokens"]) - len(toks)
        L.append("{{tokens}} (fields: key -> value): " + ", ".join(toks)
                 + (f' ... and {more} more (at="tokens" lists them all)' if more else ""))
    elif not want:
        L.append('no {{fields}}: a finished sample. at="text" lists all its text; '
                 + ("fill cells by address" if k == "xlsx" else 'rewrite a paragraph with its number, "p:<n>"'))
    if k == "pptx":
        th = st["theme"]
        if show("theme"):
            L.append(f"size {st['slide_size_in'][0]}x{st['slide_size_in'][1]} in; fonts "
                     f"{th.get('fonts', {}).get('major')}/{th.get('fonts', {}).get('minor')}; colours "
                     + ", ".join(f"{a}={b}" for a, b in list(th.get("colors", {}).items())[:12]))
        if show("slides") and st["slides"]:
            L.append("slides in the template:")
            for s in st["slides"]:
                parts = []
                for sh in s["shapes"]:
                    lab = sh["name"] + (f"#{sh['placeholder_idx']}" if "placeholder_idx" in sh else "")
                    parts.append(f"{lab}" + (f"='{sh['text'][:50]}'" if sh.get("text") else "")
                                 + (f" table{sh['table']['rows']}x{sh['table']['cols']}" if "table" in sh else ""))
                L.append(f"  {s['n']}. [{s['layout']}] " + "; ".join(parts))
        if show("layouts"):
            L.append("layouts (a new slide: {\"layout\": name, \"placeholders\": {name_or_idx: value}}):")
            for lay in st["layouts"]:
                L.append(f"  {lay['name']}: " + ", ".join(
                    f"{p['name']}#{p['idx']} {p['type']} {p['w_in']}x{p['h_in']}in" for p in lay["placeholders"]))
    elif k == "docx":
        if show("headings") and st["headings"]:
            L.append("headings: " + " | ".join(f"{h['style']}: {h['text']}" for h in st["headings"][:30]))
        if show("styles"):
            L.append("styles used: " + ", ".join(f"{a} x{b}" for a, b in st["styles"].items()))
        if show("controls") and st["content_controls"]:
            L.append("content controls (fill by tag): " + ", ".join(
                f"{c['tag'] or c['alias'] or '?'}" + (f"='{c['text']}'" if c["text"] else "")
                for c in st["content_controls"][:30]))
        if show("bookmarks") and st["bookmarks"]:
            L.append("bookmarks (fill by name): " + ", ".join(st["bookmarks"][:30]))
        if show("tables") and st["tables"]:
            L.append("tables (fill as table:<index> rows): " + "; ".join(
                f"table:{t['index']} {t['rows']}x{t['cols']} header {t['header']}" for t in st["tables"]))
    elif k == "xlsx":
        if show("names") and st["named_ranges"]:
            L.append("named ranges: " + ", ".join(f"{n['name']}={n['ref']}" for n in st["named_ranges"][:30]))
        if show("sheets"):
            for s in st["sheets"]:
                L.append(f"sheet {s['name']} ({s['dims']}{', ' + s['state'] if s['state'] != 'visible' else ''}): "
                         f"{s['input_count']} input cells, {s['formula_count']} formula cells")
                if s["inputs"]:
                    L.append("  input cells: " + ", ".join(f"{c['cell']}={c['value']}" for c in s["inputs"][:15]))
                if s["formulas"]:
                    L.append("  formulas (never overwrite): " + ", ".join(
                        f"{c['cell']}{c['formula']}" for c in s["formulas"][:10]))
                for t in s["tables"]:
                    L.append(f"  table {t['name']} {t['ref']}: {t['headers']}")
    else:
        if show("headings") and st["headings"]:
            L.append("sections: " + " | ".join(h["text"] for h in st["headings"][:30]))
        if show("excerpt") and (not st["tokens"] or want == "excerpt"):
            L.append("excerpt:\n" + st["excerpt"])
    return _clip("\n".join(L), cap)
