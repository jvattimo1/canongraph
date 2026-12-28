"""The finished file, looked over once more: what of the sample does not go along, and what is still there.

For a file made from a FINISHED sample (no fields, no named controls, no slides built from layouts) the
package loses what tells about the sample itself: author and other file properties, reviewer comments, the
old preview picture, addresses nothing points at any more. Then every place that can still hold the
sample's words and that a fill cannot reach is listed (`cannot_change`): picture descriptions, link
addresses, dates that update by themselves, SmartArt, sheet names, a page's hidden words."""
from __future__ import annotations

import os
import posixpath
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .parts import _local, _shown_parts, paragraphs

_CORE = {"title": "title", "subject": "subject", "creator": "author", "keywords": "keywords", "description": "comments",
         "lastModifiedBy": "last modified by", "category": "category", "contentStatus": "status"}
_APP = {"Company": "company", "Manager": "manager", "HyperlinkBase": "link base", "Template": "template name",
        "HeadingPairs": "", "TitlesOfParts": "slide and sheet titles"}
_COMMENTS = {"comments", "commentsExtended", "commentsIds", "commentsExtensible", "people", "commentAuthors", "authors",
             "threadedComment", "person"}
_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def _q(s: Any, cap: int = 80) -> str:
    s = " ".join(str(s or "").split())
    return "\u201c" + (s if len(s) <= cap else s[:cap] + "...") + "\u201d"


def _some(items: Iterable[str], cap: int = 8) -> str:
    items = list(dict.fromkeys(items))
    return "; ".join(items[:cap]) + (f"; and {len(items) - cap} more" if len(items) > cap else "")


def _says(text: str) -> bool:
    return bool(re.search(r"[^\W\d_]{2}", text or ""))


# ── the package ─────────────────────────────────────────────────────────────────────────────

def _names(pkg) -> List[str]:
    return [n for n in pkg.names if pkg.has(n)]


def _sources(pkg):
    """(part, its relationships' name, the relationships) for each part that has any."""
    for rp in _names(pkg):
        if rp.endswith(".rels"):
            d, b = posixpath.split(rp)
            yield posixpath.join(posixpath.dirname(d), b[:-5]), rp, pkg.xml(rp)


def _target(part: str, rel) -> str:
    t = rel.get("Target", "")
    return posixpath.normpath(t[1:] if t.startswith("/") else posixpath.join(posixpath.dirname(part), t))


def _type(rel) -> str:
    return rel.get("Type", "").rsplit("/", 1)[-1]


def _drop(pkg, name: str) -> None:
    """Take one part out: the part, what points at it, and its place in the list of contents."""
    if not pkg.has(name):
        return
    pkg.remove(name)
    d, b = posixpath.split(name)
    rp = posixpath.join(d, "_rels", b + ".rels")
    if pkg.has(rp):
        pkg.remove(rp)
    for part, rp, root in list(_sources(pkg)):
        for r in [r for r in root if r.get("TargetMode") != "External" and _target(part, r) == name]:
            root.remove(r)
            pkg.touch(rp)
    types = pkg.xml("[Content_Types].xml")
    for o in [o for o in types if o.get("PartName", "").lstrip("/") == name]:
        types.remove(o)
        pkg.touch("[Content_Types].xml")


def _property_parts(pkg) -> Dict[str, str]:
    root = pkg.xml("_rels/.rels")
    return {_type(r): _target("", r) for r in root if r.get("TargetMode") != "External" and pkg.has(_target("", r))}


def _properties(pkg) -> List[Tuple[str, str, Any]]:
    """(part, plain name, element) of every file property with something in it."""
    parts, out = _property_parts(pkg), []
    for kind, known in (("core-properties", _CORE), ("extended-properties", _APP)):
        if kind in parts:
            out += [(parts[kind], known[_local(x)], x) for x in pkg.xml(parts[kind])
                    if _local(x) in known and "".join(x.itertext()).strip()]
    return out


# ── what does not go along ──────────────────────────────────────────────────────────────────

def _clean_properties(pkg, rep) -> None:
    had = []
    for part, name, el in _properties(pkg):
        if part.endswith("app.xml") or _local(el) in _APP:
            el.getparent().remove(el)
        else:
            el.text = None
        pkg.touch(part)
        if name:
            had.append(name)
    parts = _property_parts(pkg)
    if "custom-properties" in parts:
        n = sum(1 for x in pkg.xml(parts["custom-properties"]) if _local(x) == "property")
        _drop(pkg, parts["custom-properties"])
        if n:
            had.append("custom properties")
    if "thumbnail" in parts:
        _drop(pkg, parts["thumbnail"])
        had.append("the preview picture")
    if had:
        rep.notes.append("the sample's own file properties were cleared: " + ", ".join(dict.fromkeys(had)))


def _comment_parts(pkg) -> List[str]:
    return list(dict.fromkeys(_target(part, r) for part, _rp, root in _sources(pkg) for r in root
                              if _type(r) in _COMMENTS and r.get("TargetMode") != "External" and pkg.has(_target(part, r))))


def _count_comments(pkg) -> int:
    n = 0
    for name in _comment_parts(pkg):
        root = pkg.xml(name)
        if _local(root) in ("comments", "cmLst"):
            n += sum(1 for x in root.iter() if _local(x) in ("comment", "cm"))
    return n


def _clean_comments(pkg, rep) -> None:
    n = _count_comments(pkg)
    for part, rp, root in list(_sources(pkg)):
        ids = {r.get("Id") for r in root if _type(r) in _COMMENTS}
        if not ids or not pkg.has(part) or not part.endswith(".xml"):
            continue
        for x in [x for x in pkg.xml(part).iter() if _local(x) == "commentRel" and x.get(_ID) in ids]:
            ext = x.getparent()
            ext.getparent().remove(ext)
            pkg.touch(part)
        if "worksheets/" in part:
            _drop_notes_drawing(pkg, part, root)
    for name in _comment_parts(pkg):
        _drop(pkg, name)
    if n:
        rep.notes.append(f"{n} reviewer comment{'s' if n != 1 else ''} in the sample did not go along")


def _drop_notes_drawing(pkg, part: str, rels) -> None:
    """The little yellow boxes of a sheet's comments; form controls in the same drawing stay."""
    sheet = pkg.xml(part)
    for el in [x for x in sheet if _local(x) == "legacyDrawing"]:
        rel = next((r for r in rels if r.get("Id") == el.get(_ID)), None)
        if rel is None or not pkg.has(_target(part, rel)):
            continue
        name = _target(part, rel)
        try:
            root = pkg.xml(name)
        except Exception:  # noqa: BLE001 - an old drawing that is not proper XML
            continue
        shapes = [x for x in root if _local(x) == "shape"]
        boxes = [x for x in shapes if any(_local(c) == "ClientData" and c.get("ObjectType") == "Note" for c in x.iter())]
        if len(boxes) == len(shapes):
            sheet.remove(el)
            pkg.touch(part)
            _drop(pkg, name)
        elif boxes:
            for x in boxes:
                root.remove(x)
            pkg.touch(name)


def _clean_addresses(pkg) -> None:
    """Outside addresses that nothing in their part points at any more."""
    from lxml import etree
    for part, rp, root in list(_sources(pkg)):
        out = [r for r in root if r.get("TargetMode") == "External" and _type(r) == "hyperlink"]
        if not out or not pkg.has(part):
            continue
        text = etree.tostring(pkg.xml(part))
        for r in out:
            if b'"' + r.get("Id", "").encode() + b'"' not in text:
                root.remove(r)
                pkg.touch(rp)


def _clean_strings(pkg) -> None:
    """A workbook keeps every text it ever showed in one list: the ones no cell uses are emptied."""
    lists = [n for n in _names(pkg) if n.endswith("sharedStrings.xml")]
    if len(lists) != 1:
        return
    used = set()
    for n in _names(pkg):
        if "worksheets/" in n and n.endswith(".xml"):
            for c in pkg.xml(n).iter():
                if _local(c) == "c" and c.get("t") == "s":
                    used.update(x.text for x in c if _local(x) == "v")
    root = pkg.xml(lists[0])
    for i, si in enumerate([x for x in root if _local(x) == "si"]):
        if str(i) not in used and len(si):
            for x in list(si):
                si.remove(x)
            si.append(si.makeelement(si.tag[:-2] + "t", {}))
            pkg.touch(lists[0])


# ── what is still there ─────────────────────────────────────────────────────────────────────

def _places(pkg, kind: str) -> Dict[str, str]:
    """{part: where a reader meets it}."""
    out: Dict[str, str] = {}
    rels = {part: {r.get("Id"): r for r in root} for part, _rp, root in _sources(pkg)}
    if kind == "pptx" and pkg.has("ppt/presentation.xml"):
        ids = [x.get(_ID) for x in pkg.xml("ppt/presentation.xml").iter() if _local(x) == "sldId"]
        for i, rid in enumerate(ids, 1):
            r = rels.get("ppt/presentation.xml", {}).get(rid)
            if r is None:
                continue
            slide = _target("ppt/presentation.xml", r)
            out[slide] = f"slide {i}"
            for r2 in rels.get(slide, {}).values():
                if _type(r2) == "notesSlide":
                    out[_target(slide, r2)] = f"slide {i} notes"
    if kind == "xlsx":
        wbp = next((n for n in _names(pkg) if n.endswith("workbook.xml")), None)
        for x in pkg.xml(wbp).iter() if wbp else []:
            if _local(x) == "sheet":
                r = rels.get(wbp, {}).get(x.get(_ID))
                if r is not None:
                    out[_target(wbp, r)] = f"sheet {x.get('name')}" + ("" if x.get("state") in (None, "visible") else " (hidden)")
    for n in _names(pkg):
        if n in out or not n.endswith(".xml"):
            continue
        base = posixpath.basename(n)
        out[n] = "every slide" if "slideLayouts/" in n or "slideMasters/" in n else "header" if base.startswith("header") else \
            "footer" if base.startswith("footer") else "footnotes" if base == "footnotes.xml" else \
            "endnotes" if base == "endnotes.xml" else "text" if n == "word/document.xml" else ""
    for part, by in rels.items():                          # a drawing or chart is where its owner is
        for r in by.values():
            t = _target(part, r)
            if r.get("TargetMode") != "External" and not out.get(t) and out.get(part):
                out[t] = out[part]
    return out


class _Now:
    """The package as it stands, for a reader that wants a zip file."""

    def __init__(self, pkg):
        self.pkg = pkg

    def read(self, name: str) -> bytes:
        from .xlsx_inplace import _ser
        return _ser(self.pkg.trees[name]) if name in self.pkg.trees else self.pkg.raw(name)


def _old_names(src: str, out: str, kind: str, known) -> Any:
    """A test for text that names the sample's old subject: a name in the sample's own text that is in
    neither the finished text nor the project. Where that cannot be told the answer is no."""
    from . import pieces

    def lines(path: str) -> List[str]:
        if kind == "xlsx":
            return [c["value"] for c in pieces.cells(path) if isinstance(c["value"], str) and not c["formula"]]
        return [u.text for u in pieces.listing(path, kind)]
    names: Optional[set] = None
    asked: Dict[str, bool] = {}

    def old(text: str) -> bool:
        nonlocal names
        if known is None:
            return False
        if names is None:
            was = lines(src)
            small = {w for t in was for w in re.findall(r"[^\W\d_]+", t) if w.islower()}
            # a name: never in small letters, and not only the capital that starts a line
            inner = {w.lower() for t in was for w in re.findall(r"[^\W\d_]+", t)[1:] if w[0].isupper()}
            now = {w.lower() for t in lines(out) for w in re.findall(r"[^\W\d_]+", t)}
            names = inner - small - now
        for w in {w.lower() for w in re.findall(r"[^\W\d_]{3,}", text)} & names:
            if w not in asked:
                asked[w] = known(w) is False
            if asked[w]:
                return True
        return False
    return old


def _scan(pkg, kind: str, rep, given: set, old, quiet: set) -> List[str]:
    """`quiet` collects the lines about pictures, charts, drop-downs, cell messages and cell names that do
    not name the old subject."""
    out: List[str] = []
    where = _places(pkg, kind)
    shown = set(_shown_parts(_Now(pkg), set(_names(pkg))))
    rels = {part: list(root) for part, _rp, root in _sources(pkg)}
    in_text: List[str] = []
    for part in sorted(shown, key=lambda p: (_slide_no(where.get(p, "")), p)):
        if part.endswith("sharedStrings.xml"):
            continue
        root, place = pkg.xml(part), where.get(part) or posixpath.basename(part)
        links: Dict[Optional[str], List[Any]] = {}
        pictures, plain, dates, picks = [], 0, [], {}
        for x in root.iter():
            tag = _local(x)
            if not tag:
                continue
            for k, v in x.attrib.items():
                if k.startswith("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"):
                    links.setdefault(v, []).append(x)
            if tag in ("docPr", "cNvPr"):
                words = " ".join(w for w in (x.get("title"), x.get("descr")) if w)
                mine = place != "every slide" and _is_picture(x, tag)
                rep.kept["pictures"] += mine
                if _says(words):
                    pictures.append(words)
                elif mine:
                    plain += 1
            elif tag == "fld" and kind == "pptx" and x.get("type") != "slidenum" and "slideLayouts/" not in part \
                    and "slideMasters/" not in part:
                dates.append("".join(t.text or "" for t in x.iter() if _local(t) == "t"))
            elif tag == "instrText" and re.match(r"\s*HYPERLINK\s", x.text or "") and '"' in x.text:
                in_text.append(f"{place}: {x.text.split(chr(34))[1]}")
            elif tag == "listItem":
                picks.setdefault("choices in a drop-down", []).append(_attr(x, "displayText") or _attr(x, "value"))
            elif tag == "dataValidation":
                picks.setdefault("messages on a cell", []).extend(
                    x.get(k) for k in ("promptTitle", "prompt", "errorTitle", "error"))
                f1 = next((y for y in x if _local(y) == "formula1"), None)
                words = "" if f1 is None else "".join(f1.itertext()).strip()
                if x.get("type") == "list" and words.startswith('"'):
                    picks.setdefault("choices in a drop-down", []).extend(words.strip('"').split(","))
            elif tag == "definedName" and kind == "xlsx" and not (x.get("name") or "_").startswith("_"):
                picks.setdefault("names of cells", []).append(x.get("name"))
        if pictures:
            for named in (True, False):
                these = [w for w in pictures if old(w) is named]
                if these:
                    out.append(f"{place}: picture or shape description {_some(map(_q, these))}"
                               + (" (names the sample's old subject)" if named else ""))
                    if not named:
                        quiet.add(out[-1])
        if plain:
            out.append(f"{place}: {plain} picture{'s' if plain != 1 else ''} kept as in the sample")
            quiet.add(out[-1])
        for what, words in picks.items():
            words = [w for w in words if _telling(_apart(w))]
            if words:
                named = any(old(_apart(w)) for w in words)
                out.append(f"{place + ': ' if where.get(part) else ''}{what} {_some(map(_q, words))}"
                           + (" (names the sample's old subject)" if named else ""))
                if not named:
                    quiet.add(out[-1])
        if any(map(_says, dates)):
            out.append(f"{place}: a field that updates by itself {_some(_q(d) for d in dates if _says(d))}")
        for r in rels.get(part, []):
            address = r.get("Target", "")
            if r.get("TargetMode") != "External" or address in given:
                continue
            by = links.get(r.get("Id"), [])
            if _type(r) == "hyperlink" and by and all(
                    _local(x) == "hyperlink" and kind == "docx"
                    or _local(x) in ("hlinkClick", "hlinkMouseOver") and _local(x.getparent()) == "rPr" for x in by):
                in_text.append(f"{place}: {address}")
            else:
                out.append(f"{place}: {'link' if _type(r) == 'hyperlink' else 'linked file'} address {address[:200]}")
        if any(d in part for d in ("diagrams/data", "drawings/drawing", "charts/chart")) or "chartEx" in part:
            chart = "chart" in part
            rep.kept["charts"] += chart
            words = [t for _p, ts in paragraphs(root) if _says(t := "".join(x.text or "" for x in ts))]
            if chart:                                      # its labels, as the chart remembers them
                words += [v.text for v in root.iter() if _local(v) == "v" and _says(v.text)]
            if words:
                what = "SmartArt" if "diagrams/" in part else "a chart" if chart else "a drawing"
                named = chart and any(map(old, words))
                out.append(f"{place}: words in {what} {_some(map(_q, words))}" + (" (names the sample's old subject)" if named else ""))
                if chart and not named:
                    quiet.add(out[-1])
        if kind == "xlsx" and "worksheets/" in part:
            hf = [x.text for x in root.iter() if re.fullmatch(r"(odd|even|first)(Header|Footer)", _local(x)) and _says(x.text)]
            if hf:
                out.append(f"{place}: page header or footer {_some(map(_q, hf))}")
        if kind == "pptx" and part == "ppt/presentation.xml":
            names = [x.get("name") for x in root.iter() if _local(x) == "section" and _telling(x.get("name"))]
            if names:
                out.append(f"section names {_some(map(_q, names))}")
        if kind == "xlsx" and part.endswith("workbook.xml"):
            names = [x.get("name") for x in root.iter() if _local(x) == "sheet" and _telling(x.get("name"))]
            if names:
                out.append(f"sheet names {_some(map(_q, names))}")
    for part, by in rels.items():
        for r in by:
            t = _target(part, r)
            if _type(r) in ("oleObject", "package") and "charts/" not in part and r.get("TargetMode") != "External" and pkg.has(t):
                out.append(f"{where.get(part) or 'file'}: an embedded file, kept with all its content")
    if any("pivotCacheRecords" in n for n in _names(pkg)):
        out.append("a pivot table keeps the sample's rows until Excel refreshes it")
    hidden = [w for n in _names(pkg) if re.fullmatch(r"customXml/item\d+\.xml", n)
              for w in [" ".join(t.strip() for t in pkg.xml(n).itertext() if t.strip())] if _says(w)]
    if hidden:
        out.append(f"hidden data stored in the file {_some(map(_q, hidden))}")
    props = [f"{name} {_q(''.join(el.itertext()))}" for _p, name, el in _properties(pkg)
             if name and _local(el) not in ("TitlesOfParts", "Template")]
    if props:
        out.append(f"file properties: {_some(props)}")
    n = _count_comments(pkg)
    if n:
        out.append(f"{n} reviewer comment{'s' if n != 1 else ''}")
    if kind == "docx":
        from . import wordtext as WT
        n = sum(WT.changes_in(pkg.xml(p)) for p in shown if p.startswith("word/"))
        if n:
            out.append(f"{n} tracked change{'s' if n != 1 else ''}")
    if in_text:
        rep.left.append("link addresses kept as in the sample (rewrite the linked words to drop one): " + _some(in_text, 25))
    return out


def _slide_no(place: str) -> int:
    m = re.match(r"slide (\d+)", place)
    return int(m[1]) if m else 0


def _is_picture(el, tag: str) -> bool:
    up = el.getparent()
    if tag == "docPr":
        return any(_local(x) == "pic" for x in up.iter())
    return _local(up) == "nvPicPr" and not any(_local(a) in ("inline", "anchor") for a in up.iterancestors())


def _attr(el, name: str) -> str:
    return next((v for k, v in el.attrib.items() if k.rsplit("}", 1)[-1] == name), "")


def _apart(name: Optional[str]) -> str:
    """"HarbourFee_total" as words."""
    return re.sub(r"(?<=[a-z])(?=[A-Z])|_", " ", name or "")


def _telling(name: Optional[str]) -> bool:
    """A name with a word in it that could be about the old subject ("Summary" and "Sheet1" are not)."""
    from .lookup import look_words
    return bool(look_words(name or ""))


def _sheet_words(src: str, out: str, rep) -> None:
    """A workbook's labels and texts that are still the sample's, by sheet and cell."""
    from .pieces import cells
    old: Dict[str, set] = {}
    for c in cells(src):
        if isinstance(c["value"], str) and not c["formula"]:
            old.setdefault(c["sheet"], set()).add(c["value"])
    done = {k.replace("$", "").replace("'", "") for k in rep.filled}
    by: Dict[str, List[str]] = {}
    for c in cells(out):
        if c["at"] not in done and not c["formula"] and isinstance(c["value"], str) and c["value"] in old.get(c["sheet"], ()):
            by.setdefault(c["sheet"] + (" (hidden sheet)" if c["hidden"] else ""), []).append(
                f"{c['at'].rsplit('!', 1)[1]} {_q(c['value'], 60)}")
    for sheet, rows in by.items():
        rep.left.append(f"text kept as in the sample on {sheet}: {_some(rows, 25)}")


def office(src: str, out: str, kind: str, spec: Dict[str, Any], rep, finished: bool, known=None) -> None:
    """Clean (a finished sample) and look over the file at `out`, in place."""
    from .xlsx_inplace import _Pkg
    given = {str((v.get("link") or {}).get("url") if isinstance(v.get("link"), dict) else v.get("link"))
             for v in (spec.get("fields") or {}).values() if isinstance(v, dict) and v.get("link")}
    pkg = _Pkg(out)
    tmp = out + ".tmp"
    try:
        if finished:
            _clean_comments(pkg, rep)
            _clean_properties(pkg, rep)
            if kind == "xlsx":
                _clean_strings(pkg)
        _clean_addresses(pkg)
        quiet: set = set()
        found = _scan(pkg, kind, rep, given, _old_names(src, out, kind, known), quiet)
        pkg.save(tmp)
    finally:
        pkg.close()
    os.replace(tmp, out)
    if kind == "xlsx":
        _sheet_words(src, out, rep)
    # a chart's data is one more thing this tool cannot change
    if kind != "xlsx":
        charts = [x for x in rep.left if "chart" in x and "keep" in x and "template's data" in x]
        rep.left = [x for x in rep.left if x not in charts]
        found = charts + found
        quiet.update(charts)
    rep.cannot = list(dict.fromkeys((rep.cannot or []) + found))
    rep.kept["look"] = sum(1 for x in rep.cannot if x not in quiet)


def page(text: str, rep) -> None:
    """What a web page still holds outside the words between its tags."""
    from html import unescape
    out: List[str] = []
    notes = [m for m in re.findall(r"<!--(.*?)-->", text, re.S) if _says(m)]
    if notes:
        out.append(f"hidden comments {_some(map(_q, notes))}")
    bare = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    scripts = re.findall(r"<script\b[^>]*>(.*?)</script", bare, re.S | re.I)
    if any(map(_says, scripts)):
        out.append(f"{len(scripts)} script{'s' if len(scripts) != 1 else ''}, kept as in the sample")
    bare = re.sub(r"<(script|style)\b.*?</\1\s*>", " ", bare, flags=re.S | re.I)
    found: Dict[str, List[str]] = {}
    for tag in re.findall(r"<[a-zA-Z][^<>]*>", bare):
        name = re.match(r"<(\w+)", tag)[1].lower()
        for k, a, b, c in re.findall(r"""([\w:-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""", tag):
            k, v = k.lower(), unescape(a or b or c)
            if name == "meta" and k == "content" and _says(v) and not re.match(r"(text/|width=|IE=)", v):
                found.setdefault("page description", []).append(_q(v))
            elif k in ("alt", "title", "aria-label", "placeholder") and _says(v):
                found.setdefault("picture or element description", []).append(_q(v))
            elif k in ("href", "src", "action") and re.match(r"(https?:|mailto:|//)", v):
                found.setdefault("address", []).append(v[:200])
    out += [f"{k} {_some(v)}" for k, v in found.items()]
    rep.cannot = (rep.cannot or []) + out
    rep.kept["look"] = sum(1 for x in out if not x.startswith("picture or element"))
