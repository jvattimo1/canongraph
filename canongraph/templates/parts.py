"""Every place in an Office file that shows text: the scan for `{{tokens}}` (what a template offers
and what a filled output still holds) and the token replacement for parts the document libraries do
not reach (charts, drawings). It reads the package itself, so a text box, a nested table, a grouped
shape or an even-page header is seen like any paragraph."""
from __future__ import annotations

import re

import posixpath
import zipfile
from typing import Callable, List, Optional, Tuple

from lxml import etree

from .structure import TOKEN_RE


def _local(el) -> str:
    return el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""


def parse(data: bytes):
    return etree.fromstring(data, etree.XMLParser(huge_tree=True, resolve_entities=False, no_network=True))


def paragraphs(root):
    """(paragraph element, its own text elements): `p` in Word and drawings, `si` / `is` / `text` in
    workbooks. A paragraph inside another (a text box) owns its own text."""
    holders = ("p", "si", "is", "text")
    out: dict = {}
    for t in root.iter():
        if _local(t) != "t":
            continue
        up = t.getparent()
        while up is not None and _local(up) not in holders:
            up = up.getparent()
        if up is not None:
            out.setdefault(up, []).append(t)
    return list(out.items())


class _T:
    """A raw text element as a "run" for `replace_in_runs`."""

    def __init__(self, el):
        self.el = el

    @property
    def text(self):
        return self.el.text or ""

    @text.setter
    def text(self, v):
        self.el.text = v


def fill_xml(root, fn: Callable[[str], Optional[str]]) -> bool:
    """Replace {{key}} in every paragraph under `root`. True when something changed."""
    from .fill import replace_in_runs
    changed = False
    for _p, ts in paragraphs(root):
        changed |= replace_in_runs([_T(t) for t in ts], fn)
    return changed


def _rels(z, names, part):
    d, b = posixpath.split(part)
    rp = posixpath.join(d, "_rels", b + ".rels")
    if rp not in names:
        return []
    out = []
    for r in parse(z.read(rp)):
        if r.get("TargetMode") == "External":
            continue
        target = r.get("Target", "")
        target = posixpath.normpath(target[1:] if target.startswith("/") else posixpath.join(d, target))
        if target in names:
            out.append((r.get("Type", "").rsplit("/", 1)[-1], target))
    return out


def _shown_parts(z, names):
    """XML parts a reader of the file can see: reachable from the main part, leaving out unused slide
    layouts and masters, notes / handout masters, themes and the glossary."""
    seen, todo = [], [""]
    while todo:
        part = todo.pop(0)
        for kind, target in _rels(z, names, part):
            if kind in ("theme", "notesMaster", "handoutMaster", "glossaryDocument", "thumbnail"):
                continue
            # a master is reached from a used layout, never the other way round
            if kind == "slideMaster" and "slideLayouts/" not in part:
                continue
            if kind == "slideLayout" and "slideMasters/" in part:
                continue
            if kind == "slide" and part != "ppt/presentation.xml":
                continue
            if target not in seen:
                seen.append(target)
                todo.append(target)
    return [p for p in seen if p.endswith(".xml")]


def _xlsx_texts(root, sst):
    for el in root.iter():
        tag = _local(el)
        if tag == "c":
            t = el.get("t")
            if t == "s":
                v = next((x.text for x in el if _local(x) == "v"), None)
                if v is not None and int(v) < len(sst):
                    yield sst[int(v)]
            elif t == "inlineStr":
                yield "".join(x.text or "" for x in el.iter() if _local(x) == "t")
            elif t == "str":
                yield from (x.text or "" for x in el if _local(x) == "v")
        elif tag in ("oddHeader", "oddFooter", "evenHeader", "evenFooter", "firstHeader", "firstFooter"):
            yield el.text or ""


def scan_tokens(path: str, kind: str) -> List[str]:
    """The names of every {{token}} the file shows, in reading order, each once."""
    if kind == "text":
        with open(path, encoding="utf-8", errors="replace") as f:
            return list(dict.fromkeys(m.group(1).strip() for m in TOKEN_RE.finditer(f.read())))
    found: dict = {}

    def add(text):
        for m in TOKEN_RE.finditer(text):
            found.setdefault(m.group(1).strip(), None)

    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        parts = _shown_parts(z, names)
        sst: List[str] = []
        for p in parts:
            if p.endswith("sharedStrings.xml"):
                sst = ["".join(t.text or "" for t in si.iter() if _local(t) == "t" and _local(t.getparent()) != "rPh")
                       for si in parse(z.read(p))]
        order = sorted(parts, key=_reading_order)
        for p in order:
            if p.endswith("sharedStrings.xml"):
                continue                      # read through the cells that point at them
            root = parse(z.read(p))
            if "worksheets/" in p:
                for text in _xlsx_texts(root, sst):
                    add(text)
                continue
            if "slideLayouts/" in p or "slideMasters/" in p:
                for ph in [e for e in root.iter() if _local(e) == "ph"]:
                    sp = ph.getparent().getparent().getparent()      # ph < nvPr < nv..Pr < the shape
                    if sp.getparent() is not None:
                        sp.getparent().remove(sp)                    # a prompt, never shown
            for _p, ts in paragraphs(root):
                add("".join(t.text or "" for t in ts))
            if "charts/" in p:
                for v in root.iter():
                    if _local(v) == "v" and v.text:
                        add(v.text)
    return list(found)


def _reading_order(p: str):
    import re
    n = re.search(r"(\d+)\.xml$", p)
    group = 0 if p in ("word/document.xml",) else 1 if "slides/" in p or "worksheets/" in p else 2
    return (group, int(n.group(1)) if n else 0, p)


_HTML_OPEN = re.compile(r"<!--|<!\[CDATA\[|<[!?]|</?(?=[A-Za-z])")
_HTML_NAME = re.compile(r"</?([^\s/>]+)")
_HTML_ATTR = re.compile(r"""[\s/]*(?:(>)|[^\s/>][^\s/>=]*(?:\s*=\s*(?:"[^"]*"|'[^']*'|(?!["'])[^\s>]+))?)""")
_HTML_RAW = {"script", "style", "iframe", "noembed", "noframes", "xmp", "noscript", "plaintext"}


def html_text(src: str) -> List[Tuple[int, int]]:
    """The stretches of a page that are text between tags: not a tag, a comment, a script, a style or a
    <template> block. Read from the whole file the way a browser does; where that is in doubt (an
    unfinished tag, a script that hides its own end) nothing after it counts as text."""
    out: List[Tuple[int, int]] = []
    at, templates = 0, 0
    while at < len(src):
        m = _HTML_OPEN.search(src, at)
        if not templates:
            out.append((at, m.start() if m else len(src)))
        if not m:
            break
        opener = m[0]
        if not opener.startswith(("</", "<!", "<?")) and opener != "<":
            break
        if opener == "<!--":
            if src.startswith((">", "->"), m.end()):
                at = src.index(">", m.end()) + 1
                continue
            end = re.compile(r"--!?>").search(src, m.end())
        elif opener == "<![CDATA[":
            end = re.compile(r"\]\]>").search(src, m.end())
        elif opener in ("<!", "<?"):
            end = re.compile(">").search(src, m.end())
        else:
            name = _HTML_NAME.match(src, m.start())
            pos, end = name.end(), None
            while end is None:
                attr = _HTML_ATTR.match(src, pos)
                if not attr:
                    break
                pos = attr.end()
                if attr[1]:
                    end = attr
        if end is None:
            break
        at = end.end()
        if opener not in ("<", "</"):
            continue
        tag = name[1].lower()
        if tag == "template":
            templates = max(0, templates + (-1 if opener == "</" else 1))
        elif opener == "<" and tag in _HTML_RAW:
            close = None if tag == "plaintext" else re.compile(rf"</{tag}(?=[\s/>])", re.I).search(src, at)
            if not close or tag == "script" and re.search(r"<!--.*<script", src[at:close.start()], re.I | re.S):
                break
            at = close.start()
    return out
