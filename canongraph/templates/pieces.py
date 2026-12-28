"""The text of a finished sample, paragraph by paragraph (25 Dec 2026).

A person's best template is often a finished document: a deck, a memo, a note with no {{fields}} in it.
Each piece of text a reader sees gets a number (`p:12`), in reading order, the same every time the same
file is read. `read(doc="@template:<name>", at="text")` lists them; a fill spec rewrites one in place with
`"p:12": "new words"` (the paragraph keeps its look), or takes it out with `"p:12": null`. What a fill
leaves as it was is reported, so nothing of the sample's old subject stays unnoticed. The numbers belong
to one version of the sample: the listing prints it and the fill checks it (`version` in the spec).

A workbook is filled by address already (`Sheet!B3`): its cells are listed, not numbered."""
from __future__ import annotations

import copy
import html
import re
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Tuple

from . import wordtext as WT
from .align import Atom, Cannot, plan

KEY = re.compile(r"p:(\d+)")
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
CELL_CAP = 20000
_SHOW = 1500                 # characters of one piece shown to the reader


class Piece(NamedTuple):
    n: int
    text: str
    where: str               # "slide 3", "slide 3 notes", "table", "header or footer", ""
    role: str                # title | heading | text
    slide: int               # 0 when it is not on one slide
    el: Any                  # the paragraph element, or (start, end) in a text file
    cover: bool = False
    fixed: str = ""          # why it cannot be changed ("part of a table of contents")
    keep: str = ""           # words of it that a rewrite must keep (a page number)
    room: int = 0            # about how many characters fit (a slide title), 0 = not said


def is_page(path: str) -> bool:
    return str(path).lower().endswith((".html", ".htm"))


# ── reading ─────────────────────────────────────────────────────────────────────────────────

def _slide_text(p) -> str:
    return "".join((x.findtext(_A + "t") or "") if x.tag == _A + "r" else " "
                   for x in p if x.tag in (_A + "r", _A + "br"))


def of_deck(prs) -> List[Piece]:
    from .fill import _iter_shapes
    from .looks import capacity, has_body, has_text, ph_type
    out: List[Piece] = []

    def add(paras, where, role, slide, cover=False, room=0):
        for p in paras:
            text = _slide_text(p._p).strip()
            if text:
                out.append(Piece(len(out) + 1, text, where, role, slide, p._p, cover, room=room))
    shown: Dict[Any, Any] = {}
    for i, sl in enumerate(prs.slides, 1):
        lay = sl.slide_layout
        shown[lay.part], shown[lay.slide_master.part] = lay, lay.slide_master
        shapes = list(_iter_shapes(sl.shapes))
        kinds = {id(sh): ph_type(sh) if sh.is_placeholder else "" for sh in shapes}
        cover = "CENTER_TITLE" in kinds.values()
        name = f"slide {i}" + (" (hidden)" if sl._element.get("show") in ("0", "false") else "")
        for sh in shapes:
            if getattr(sh, "has_table", False) and sh.has_table:
                for row in sh.table.rows:
                    for cell in row.cells:
                        if not cell.is_spanned and has_body(cell):
                            add(cell.text_frame.paragraphs, f"{name} table", "text", i, cover)
            elif has_text(sh):
                role = "title" if kinds[id(sh)] in ("TITLE", "CENTER_TITLE", "VERTICAL_TITLE") else "text"
                add(sh.text_frame.paragraphs, name, role, i, cover, capacity(sh, sl, prs) if role == "title" else 0)
        if sl.has_notes_slide and sl.notes_slide.notes_text_frame is not None:
            add(sl.notes_slide.notes_text_frame.paragraphs, f"{name} notes", "text", i, cover)
    for base in shown.values():                    # words the layouts put on every slide (a footer line)
        for sh in _iter_shapes(base.shapes):
            if not sh.is_placeholder and has_text(sh):
                add(sh.text_frame.paragraphs, "every slide", "text", 0)
    return out


def note_roots(d) -> list:
    """(root, place) of the footnotes and endnotes, which the document library keeps as plain bytes.
    Changes to a root are written back by `save_notes`."""
    out = []
    for rel in d.part.rels.values():
        kind = rel.reltype.rsplit("/", 1)[-1]
        if rel.is_external or kind not in ("footnotes", "endnotes"):
            continue
        part = rel.target_part
        root = getattr(part, "_element", None)
        if root is None:
            root = getattr(part, "_cg_root", None)
        if root is None:
            from .parts import parse
            root = part._cg_root = parse(part.blob)
        out.append((root, kind[:-1]))
    return out


def save_notes(d) -> None:
    from lxml import etree
    for rel in d.part.rels.values():
        root = None if rel.is_external else getattr(rel.target_part, "_cg_root", None)
        if root is not None:
            rel.target_part._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def word_roots(d) -> list:
    """(root element, place, the part it is in) of everything a Word file shows as text."""
    from .fill import _docx_roots
    body, *edges = _docx_roots(d)
    return [(body[0], "", d.part)] + [(r, "header or footer", parent.part) for r, parent in edges] \
        + [(r, place, None) for r, place in note_roots(d)]


def of_word(d) -> List[Piece]:
    from .fill import _w
    names = {s.get(_w("styleId")): (s.find(_w("name")).get(_w("val")) if s.find(_w("name")) is not None else "")
             for s in d.styles.element.iter(_w("style"))}
    out: List[Piece] = []
    for root, place, _part in word_roots(d):
        WT.join_deleted(root)                       # what reads as one paragraph has one number
        whole = WT.locked(root)
        for el in root.iter(_w("p")):
            text = WT.text_of(el).strip()
            if not text:
                continue
            up = {a.tag for a in el.iterancestors()}
            if _MC + "Fallback" in up:              # the same text box again, for older readers
                continue
            st = el.find(f"{_w('pPr')}/{_w('pStyle')}")
            style = names.get(st.get(_w("val")), "").lower() if st is not None else ""
            cell = _w("tc") in up
            role = "text"
            if not place and not cell:
                if style in ("title", "subtitle"):
                    role = "title"
                elif re.match(r"heading \d", style) or _bold_line(el, text):
                    role = "heading"
            fixed = f"it is part of {whole[el]}" if el in whole else ""
            keep = [] if fixed else [w for _what, w in WT.keep_words(el)]
            out.append(Piece(len(out) + 1, text, place or ("table" if cell else ""), role, 0, el, False, fixed,
                             ", ".join(f"\u201c{w[:40]}\u201d" for w in keep)))
    return out


def _bold_line(el, text: str) -> bool:
    """A short line that is bold from end to end: a heading made by hand."""
    from .fill import _w
    if len(text) > 80 or len(text.split()) > 10 or text[-1] in ".;,":
        return False
    runs = [r for r in el.iter(_w("r")) if "".join(t.text or "" for t in r.iter(_w("t"))).strip()]
    on = [r.find(f"{_w('rPr')}/{_w('b')}") for r in runs]
    return bool(runs) and all(b is not None and b.get(_w("val")) not in ("0", "false") for b in on)


_HEAD = re.compile(r"^#{1,6}\s+\S|^[A-Z][A-Z0-9 &/\-]{3,60}:?$")


def of_text(src: str, page: bool = False) -> List[Piece]:
    out: List[Piece] = []
    if page:
        from .parts import html_text
        for a, b in html_text(src):
            raw = src[a:b]
            if raw.strip():
                s = a + len(raw) - len(raw.lstrip())
                e = a + len(raw.rstrip())
                m = re.search(r"<(h[1-6]|title)\b[^<>]*>\s*$", src[max(0, a - 200):a], re.I)
                role = "text" if not m else "title" if m[1].lower() == "title" else "heading"
                out.append(Piece(len(out) + 1, " ".join(html.unescape(src[s:e]).split()), "", role, 0, (s, e)))
        return out
    at = 0
    for line in src.split("\n"):
        if line.strip():
            out.append(Piece(len(out) + 1, line.strip(), "", "heading" if _HEAD.match(line.strip()) else "text", 0,
                             (at, at + len(line))))
        at += len(line) + 1
    return out


def listing(path: str, kind: str) -> List[Piece]:
    """Every piece of the stored file (not a workbook)."""
    if kind == "text":
        with open(path, encoding="utf-8", errors="replace") as f:
            return of_text(f.read(), is_page(path))
    from ..extract.archive import check_zip_limits
    from .ooxml import as_document
    check_zip_limits(path, "template")
    with as_document(path) as p:
        if kind == "pptx":
            from pptx import Presentation
            return of_deck(Presentation(p))
        import docx
        return of_word(docx.Document(p))


def cells(path: str) -> List[Dict[str, Any]]:
    """A workbook's filled cells in reading order: {sheet, row, col, at, value, formula}; capped."""
    import openpyxl
    from ..extract.archive import check_zip_limits
    from .ooxml import as_document
    check_zip_limits(path, "template")
    out: List[Dict[str, Any]] = []
    with as_document(path) as p:
        wb = openpyxl.load_workbook(p, read_only=True)
        try:
            for ws in wb.worksheets:
                hidden = ws.sheet_state != "visible"
                for row in ws.iter_rows():
                    for c in row:
                        if c.value is None or c.value == "":
                            continue
                        if len(out) >= CELL_CAP:
                            return out
                        v = c.value
                        out.append({"sheet": ws.title, "row": c.row, "col": c.column, "at": f"{ws.title}!{c.coordinate}",
                                    "value": v, "formula": isinstance(v, str) and v.startswith("="), "hidden": hidden})
        finally:
            wb.close()
    return out


def render(name: str, path: str, kind: str, start: int, cap: int, version: str = "") -> str:
    """The text behind read(doc="@template:<name>", at="text"|"text:<n>"): whole lines, as many as fit,
    then where to go on."""
    if kind == "xlsx":
        rows = [f"{c['at']} = {str(c['value'])[:200]}" + (" (formula, never overwrite)" if c["formula"] else "")
                + (" (hidden sheet)" if c["hidden"] else "") for c in cells(path)]
        how = 'cells; fill one with its address, {"Sheet!B3": value}'
    else:
        rows = []
        for u in listing(path, kind):
            tag = ", ".join(x for x in (u.where, u.role if u.role != "text" else "",
                                        f"room for about {u.room} characters" if u.room else "",
                                        f"cannot be changed: {u.fixed}" if u.fixed else "",
                                        f"keep {u.keep} in the new text" if u.keep else "") if x)
            rows.append(f"p:{u.n} " + (f"[{tag}] " if tag else "")
                        + (u.text if len(u.text) <= _SHOW else u.text[:_SHOW] + " ...(longer)"))
        how = 'every paragraph; fields {"p:<n>": new text} rewrites one in place, {"p:<n>": null} takes it out'
    if not rows:
        return f"template {name}: no text in it"
    i = max(1, start)
    says = f'; send "version": "{version}" in the spec, next to "fields"' if version else ""
    out = [f"template {name}, text {i} on of {len(rows)} ({how}{says}):"]
    size, room = len(out[0]), cap - 60
    while i <= len(rows):
        line = rows[i - 1]
        if size + len(line) + 1 > room:
            if len(out) > 1:
                break
            line = line[:max(80, room - size - 20)] + " ...(cut)"
        out.append(line)
        size += len(line) + 1
        i += 1
    if i <= len(rows):
        out.append(f'(more: at="text:{i}")')
    return "\n".join(out)


# ── rewriting ───────────────────────────────────────────────────────────────────────────────

class Edits:
    """The `p:<n>` entries of a fill spec, taken out of its fields."""

    def __init__(self, spec: Dict[str, Any], fields: Dict[str, Any]):
        self.links: Dict[str, Tuple[str, str]] = {}
        raw = {str(k).strip(): v for k, v in (spec.get("fields") or {}).items()}
        self.values = {k: (None if raw.get(k) is None else fields[k]) for k in list(fields) if k.startswith("p:")}
        for k in self.values:
            fields.pop(k)
            link = raw[k].get("link") if isinstance(raw.get(k), dict) else None
            if link:
                self.links[k] = (str(link.get("text") or ""), str(link.get("url") or "")) if isinstance(link, dict) \
                    else ("", str(link))
        self.done: set = set()

    def __bool__(self) -> bool:
        return bool(self.values)

    def words(self, key: str) -> Optional[List[str]]:
        """The bare lines of a piece, before anything is cited or changed."""
        f = self.values[key]
        return None if f is None else [t for t, _c in f.bullets] or [f.scalar()]

    def refuse(self, key: str, why: str, rep) -> None:
        self.done.add(key)
        rep.problem(f"could not change {key}, because {why}")

    def link_of(self, key: str, rep) -> Optional[Tuple[str, str]]:
        """(the words, the address) of a link the spec asks for, or None with the reason reported."""
        if key not in self.links or self.values[key] is None:
            return None
        text, url = self.links[key]
        if not re.fullmatch(r"(?:https?://|mailto:)[^\s<>\"]+", url, re.I):
            rep.problem(f"{key}: a link needs an address that starts with https://, http:// or mailto:")
            return None
        return text or (self.words(key) or [""])[0], url

    def lines(self, key: str, book, rep, on_cites, mark: bool = True) -> Optional[List[str]]:
        """The paragraphs a piece becomes, with their [n] marks; None = take it out."""
        marker = book.marker if mark else (lambda _nums: "")
        f = self.values[key]
        self.done.add(key)
        if f is None:
            rep.mark(key)
            return None
        if f.rows is not None and f.text is None and f.value is None and not f.bullets:
            rep.problem(f"{key}: rows cannot go into a paragraph; fill a table by its own key")
            return [""]
        nums = book.add(f.cites)
        on_cites(nums)
        rep.mark(key)
        if not f.bullets:
            book.figures(f.scalar(), f.cites)
            if not f.cites:
                rep.uncited.append(key)
            return [f.scalar() + marker(nums)]
        out = []
        for i, (t, cs) in enumerate(f.bullets):
            n = book.add(cs)
            on_cites(n)
            book.figures(t, cs)
            if i == len(f.bullets) - 1:
                n = n + [x for x in nums if x not in n]
            out.append(t + marker(n))
        if not f.cites and not all(c for _t, c in f.bullets):
            rep.uncited.append(key)
        return out

    def finish(self, rep) -> None:
        rep.unused_keys.extend(k for k in self.values if k not in self.done)


def _slide_line(p, rels) -> Tuple[list, List[Atom]]:
    els, atoms = [], []
    for x in p:
        if x.tag == _A + "br":
            els.append(x)
            atoms.append(Atom("plain", "\n", "break"))
        elif x.tag == _A + "r" and x.findtext(_A + "t"):
            els.append(x)
            atoms.append(Atom("link" if _slide_links(x, rels) else "plain", x.findtext(_A + "t")))
    return els, atoms


def _slide_links(r, rels) -> list:
    """The links on a run that lead out of the deck (a jump to another slide stays)."""
    look = r.find(_A + "rPr")
    return [x for x in (look if look is not None else []) if x.tag in (_A + "hlinkClick", _A + "hlinkMouseOver")
            and not (x.get("action") or "").startswith(("ppaction://hlinksldjump", "ppaction://hlinkshowjump"))]


def _slide_run(like, text: str):
    new = copy.deepcopy(like)
    new.find(_A + "t").text = text
    return new


def _write_slide(r, text: str) -> list:
    """The run's words; a line break inside them is a slide line break with the same look."""
    parts = WT._BAD.sub("", text).split("\n")
    r.find(_A + "t").text = parts[0]
    at, out = r, [r]
    for part in parts[1:]:
        br = r.makeelement(_A + "br", {})
        look = r.find(_A + "rPr")
        if look is not None:
            br.append(copy.deepcopy(look))
            for x in _slide_links(br, None):
                x.getparent().remove(x)
        at.addnext(br)
        at = _slide_run(r, part)
        br.addnext(at)
        out.append(at)
    if not parts[0] and len(parts) > 1:
        r.getparent().remove(r)
        out.pop(0)
    return out


def _change_slide(p, lines: Optional[List[str]], rels, say) -> list:
    up = p.getparent()
    if lines is None and p.find(_A + "fld") is None and len(up.findall(_A + "p")) > 1:
        up.remove(p)
        return []
    els, atoms = _slide_line(p, rels)
    first = lines[0] if lines else ""
    gone = plan(atoms, first).gone if first else {i for i, a in enumerate(atoms) if a.kind == "link"}
    for i in gone:
        for x in _slide_links(els[i], rels):
            x.getparent().remove(x)
        atoms[i] = atoms[i]._replace(kind="plain")
    if gone:
        say("the old link was taken off the rewritten words")
    longest = max((i for i, a in enumerate(atoms) if a.what != "break"), key=lambda i: len(atoms[i].text))
    proto = _slide_run(els[longest], "")
    if first:
        got = plan(atoms, first)
        texts = got.texts
        for i, side in got.trim:
            t = els[i].find(_A + "t")
            t.text = t.text.lstrip() if side == 0 else t.text.rstrip()
        for i, words in reversed(got.added):
            new = _slide_run(proto, "")
            for x in _slide_links(new, rels):
                x.getparent().remove(x)
            els[i].addnext(new) if i >= 0 else els[0].addprevious(new)
            _write_slide(new, words)
    else:
        texts = {i: "" for i, a in enumerate(atoms) if a.kind == "plain"}
    changed = {i for i, t in texts.items() if t != atoms[i].text}
    best = max((i for i in texts if texts[i].strip()), key=lambda i: (i in changed, len(texts[i])), default=None)
    if best is not None:
        proto = _slide_run(els[best], "")
    for x in _slide_links(proto, rels):
        x.getparent().remove(x)
    for i in changed:
        if texts[i] and atoms[i].what != "break":
            _write_slide(els[i], texts[i])
        else:
            p.remove(els[i])
    out = [p]
    for words in (lines or [])[1:]:
        new = p.makeelement(_A + "p", {})
        for x in (p.find(_A + "pPr"),):
            if x is not None:
                new.append(copy.deepcopy(x))
        r = _slide_run(proto, "")
        new.append(r)
        if p.find(_A + "endParaRPr") is not None:
            new.append(copy.deepcopy(p.find(_A + "endParaRPr")))
        _write_slide(r, words)
        out[-1].addnext(new)
        out.append(new)
    return out


def _link_slide(p, words: str, rid: str) -> bool:
    for r in p.findall(_A + "r"):
        text = r.findtext(_A + "t") or ""
        a = text.find(words)
        if not words or a < 0 or _slide_links(r, None):
            continue
        for part, mine in ((text[:a], False), (words, True), (text[a + len(words):], False)):
            if part:
                new = _slide_run(r, part)
                r.addprevious(new)
                if mine:
                    look = new.find(_A + "rPr")
                    if look is None:
                        look = new.makeelement(_A + "rPr", {})
                        new.insert(0, look)
                    el = look.makeelement(_A + "hlinkClick", {WT.R_ID: rid})
                    late = next((x for x in look if x.tag in (_A + "hlinkMouseOver", _A + "rtl", _A + "extLst")), None)
                    look.append(el) if late is None else late.addprevious(el)
        p.remove(r)
        return True
    return False


def _twins(u: Piece) -> list:
    """An older reader's copy of the same text-box paragraph: the one in the same place."""
    alt = next((a for a in u.el.iterancestors() if a.tag == _MC + "AlternateContent"), None)
    if alt is None:
        return []
    choice = next(c for c in alt if any(x is u.el for x in c.iter(u.el.tag)))
    mine = [p for p in choice.iter(u.el.tag) if WT.text_of(p).strip()]
    n = next(i for i, p in enumerate(mine) if p is u.el)
    out = []
    for fb in alt.findall(_MC + "Fallback"):
        theirs = [p for p in fb.iter(u.el.tag) if WT.text_of(p).strip()]
        if n < len(theirs) and WT.text_of(theirs[n]).strip() == u.text:
            out.append(theirs[n])
        else:
            nth = sum(1 for p in mine[:n] if WT.text_of(p).strip() == u.text)
            out += [p for p in theirs if WT.text_of(p).strip() == u.text][nth:nth + 1]
    return out


def _header_table(el):
    """The table whose first row this paragraph is in, when more rows follow."""
    tr = next((a for a in el.iterancestors() if a.tag == WT.W + "tr"), None)
    tbl = None if tr is None else tr.getparent()
    rows = [] if tbl is None else tbl.findall(WT.W + "tr")
    return tbl if len(rows) > 1 and rows[0] is tr else None


def rewrite(units: List[Piece], edits: Edits, kind: str, book, rep, on_cites, part_of=lambda _u: None,
            under: Optional[Dict[Any, List[int]]] = None) -> None:
    """Carry out the `p:` entries. `part_of` gives the part a piece is in (a new link is kept there);
    `under` collects the sources of a table's header row, which go on a line below the table."""
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    todo = [(u, _twins(u) if kind == "docx" else []) for u in units if f"p:{u.n}" in edits.values]
    emptied, alone = [], []
    for u, twins in todo:
        key = f"p:{u.n}"
        bare = edits.words(key)
        if u.fixed:
            edits.refuse(key, u.fixed + ", which Word writes by itself: leave this paragraph out of the spec", rep)
            continue
        if kind == "docx":
            try:
                for p in [u.el, *twins]:
                    WT.check(p, bare)
            except Cannot as e:
                edits.refuse(key, str(e), rep)
                continue
        tbl = _header_table(u.el) if under is not None else None
        nums: List[int] = []

        def cited(got, s=u.slide):
            nums.extend(got)
            on_cites(got, s)
        lines = edits.lines(key, book, rep, cited, mark=tbl is None)
        if tbl is not None and nums:
            under.setdefault(tbl, []).extend(nums)

        def say(what, key=key):
            if f"{key}: {what}" not in rep.notes:
                rep.notes.append(f"{key}: {what}")
        link, part = edits.link_of(key, rep), part_of(u)
        if link and part is None:
            rep.problem(f"{key}: a link cannot be put here")
            link = None
        row = next((a for a in u.el.iterancestors() if a.tag == WT.W + "tr"), None)
        if row is not None and lines is None:
            emptied.append(row)
        if lines is None and not u.fixed:
            alone.append(u)
        for p in [u.el, *twins]:
            made = WT.rewrite(p, lines, say) if kind == "docx" else _change_slide(p, lines, None, say)
            if link:
                rid = part.relate_to(link[1], RT.HYPERLINK, is_external=True)
                put = WT.add_link if kind == "docx" else _link_slide
                if not any(put(x, link[0], rid) for x in made):
                    rep.problem(f"{key}: the words of the link are not in the new text")
    WT.drop_empty_rows(emptied)
    for u in alone:                                  # its page number is still there, on a line of its own
        t = "" if u.el.getparent() is None else WT.text_of(u.el) if kind == "docx" else \
            "".join(x.findtext(_A + "t") or "" for x in u.el.findall(_A + "fld"))
        if t.strip() and not re.search(r"[^\W\d_]{2}", t):
            rep.left.append(f"p:{u.n}: its words were taken out; the number \u201c{t.strip()[:20]}\u201d that updates by itself "
                            "stays alone on its line")


def rewrite_text(src: str, edits: Edits, page: bool, book, rep) -> str:
    out, at = [], 0
    for u in of_text(src, page):
        key = f"p:{u.n}"
        if key not in edits.values:
            continue
        lines = edits.lines(key, book, rep, lambda _n: None)
        start, end = u.el
        out.append(src[at:start])
        if page:
            out.append(html.escape("; ".join(lines or [])))
        elif lines is None:
            end = min(len(src), end + 1)           # the line's own line break goes with it
        else:
            out.append("\n".join(lines))
        at = end
    return "".join(out) + src[at:]


def kept(before: Iterable[Piece], after: Iterable[Piece]) -> Optional[str]:
    """One line on the sample's own words that are still in the file, or None."""
    now = {id(u.el): u.text for u in after}
    same = [u for u in before if now.get(id(u.el)) == u.text and "{{" not in u.text and not u.fixed]
    if not same:
        return None
    show = "; ".join(f"p:{u.n} \u201c{u.text[:60]}\u201d" for u in same[:25])
    return (f"text: {len(same)} paragraph{'s' if len(same) != 1 else ''} kept as in the sample: {show}"
            + (f"; and {len(same) - 25} more" if len(same) > 25 else ""))
