"""Tier 0 — HTML via stdlib html.parser. No bs4, no lxml, no bundle cost.

Script and style bodies are dropped: their content is never what a user is asking about, and
embedding it dilutes every chunk that contains it.

Offsets: the source is normalized (BOM + line endings) BEFORE it is fed to the parser, not
after the output text is assembled. Section offsets are recorded against `self.parts`, i.e. the
OUTPUT text (original content chunks interleaved with synthetic block-boundary newlines) — if we
normalized only the final joined string, a `\\r\\n`-sourced document would shift every offset
recorded during parsing by however many `\\r`s got stripped afterward. Normalizing the input
first means the content chunks handed to the parser are already in final form, so offsets
computed while parsing already match the text callers slice against."""
import re
from html.parser import HTMLParser
from typing import List

from .base import ExtractedDoc, Section, normalize_text

_DROP = {"script", "style", "noscript", "template"}
_BLOCK = {"p", "div", "br", "li", "tr", "section", "article", "h1", "h2", "h3", "h4", "h5", "h6"}
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
_HIDES = re.compile(r"(?i)(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*hidden)")
# an open tag that the next one ends without saying so, and the tags that stop the search
_ENDS = {"li": ({"li"}, {"ul", "ol"}), "td": ({"td", "th"}, {"tr", "table"}),
         "th": ({"td", "th"}, {"tr", "table"}), "tr": ({"tr", "td", "th"}, {"table"}),
         "option": ({"option"}, {"select"})}
_CLOSES_P = (_BLOCK - {"br", "li", "tr"}) | {"ul", "ol", "table"}


class _Extractor(HTMLParser):
    def __init__(self, skip_hidden: bool = True):
        super().__init__(convert_charrefs=True)
        self.skip_hidden = skip_hidden
        self.open: List[tuple] = []       # (tag, hidden) for every element still open
        self.cells = 0                    # cells so far in the current table row
        self.left_out = 0                 # characters of text the page does not show
        self.unclosed = False             # a hidden element was ended by something around it
        self.parts: List[str] = []
        self.headings: List[tuple] = []   # (char offset, level, text)
        self._skip = 0
        self._heading_level = 0
        self._heading_start = 0
        self._heading_buf: List[str] = []

    def _pos(self) -> int:
        return sum(len(p) for p in self.parts)

    def _hidden(self) -> bool:
        return any(h for _t, h in self.open)

    def _close(self, tags, stop) -> None:
        for i in range(len(self.open) - 1, -1, -1):
            if self.open[i][0] in stop:
                return
            if self.open[i][0] in tags:
                self.unclosed = self.unclosed or any(
                    h and t not in _ENDS and t != "p" for t, h in self.open[i + 1:])
                del self.open[i:]
                return

    def handle_starttag(self, tag, attrs):
        if tag in _ENDS:
            self._close(*_ENDS[tag])
        if tag in _CLOSES_P:
            self._close({"p"}, {"div", "td", "th", "li", "table", "body"})
        if tag == "tr":
            self.cells = 0
        if tag not in _VOID:
            a = dict(attrs)
            self.open.append((tag, self.skip_hidden and tag not in ("html", "body") and (
                "hidden" in a or bool(_HIDES.search(a.get("style") or "")))))
        if self._hidden() and tag not in _DROP:
            return
        if tag in ("td", "th"):
            if self.cells:
                self.parts.append(" | ")
            self.cells += 1
        if tag in _DROP:
            self._skip += 1
        elif tag in _BLOCK:
            self.parts.append("\n")
            if tag[0] == "h" and len(tag) == 2 and tag[1].isdigit():
                self._heading_level = int(tag[1])
                self._heading_start = self._pos()
                self._heading_buf = []

    def handle_endtag(self, tag):
        was_hidden = self._hidden()
        self._close({tag}, ())
        if was_hidden and tag not in _DROP:
            return
        if tag in _DROP and self._skip:
            self._skip -= 1
        elif tag[0] == "h" and len(tag) == 2 and tag[1].isdigit() and self._heading_level:
            self.headings.append((self._heading_start, self._heading_level,
                                  "".join(self._heading_buf).strip()))
            self._heading_level = 0
        elif tag in _BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._skip or self._hidden():
            self.left_out += 0 if self._skip else len(data.strip())
            return
        self.parts.append(data)
        if self._heading_level:
            self._heading_buf.append(data)


def extract_html(data: bytes, filename: str) -> ExtractedDoc:
    source = normalize_text(data.decode("utf-8", errors="replace"))
    p = _Extractor()
    p.feed(source)
    p.close()
    if p.unclosed or p._hidden():               # a hidden element that never closes: read all rather than lose the rest
        p = _Extractor(skip_hidden=False)
        p.feed(source)
        p.close()
    text = "".join(p.parts)
    sections: List[Section] = []
    for i, (start, level, heading) in enumerate(p.headings):
        end = p.headings[i + 1][0] if i + 1 < len(p.headings) else len(text)
        sections.append(Section(start=min(start, len(text)), end=min(end, len(text)),
                                heading=heading, level=level))
    meta = {"headings": len(sections)}
    if p.left_out >= 200:                       # a menu is short; a closed tab or section is not
        meta["warnings"] = ["text the page did not show when it was saved (a closed tab or section) was left out"]
    return ExtractedDoc(text=text, meta=meta, sections=sections,
                        parser="stdlib-html", parser_version="1")
