"""One paragraph of a Word file, read and rewritten without damage.

A paragraph made of plain runs is rewritten freely. In any other, whatever holds a picture, a text box, a
bookmark, a field boundary, a note reference or the end of a section stays exactly once and in its place,
and new words go only into plain runs outside links, fields and tracked changes. What cannot be done that
way is refused (`align.Cannot`) and nothing is touched."""
from __future__ import annotations

import copy
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from .align import Atom, Cannot, plan

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_TEXTISH = {W + t for t in ("t", "tab", "cr", "noBreakHyphen", "softHyphen", "lastRenderedPageBreak")}
_LOOSE = {W + t for t in ("smartTag", "customXml", "dir", "bdo", "sdt", "sdtContent")}      # wrappers with runs inside
_CUT = {W + "del", W + "moveFrom"}
_NEW = {W + "ins", W + "moveTo"}
_BLOCKS = {W + "p", W + "tbl", W + "sdt"}
_BAD = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
_FIELDS = {"TOC": "a table of contents", "PAGE": "a page number", "NUMPAGES": "a page number", "SECTIONPAGES": "a page number",
           "DATE": "a date", "TIME": "a date", "SAVEDATE": "a date", "CREATEDATE": "a date", "PRINTDATE": "a date",
           "REF": "a cross-reference", "PAGEREF": "a cross-reference", "NOTEREF": "a cross-reference", "SEQ": "a running number",
           "FORMTEXT": "a form field", "INDEX": "an index", "BIBLIOGRAPHY": "a list of sources"}


def field_name(instr: str) -> str:
    word = (instr.split() or [""])[0].upper()
    return _FIELDS.get(word, "a field that Word fills in")


# ── reading ─────────────────────────────────────────────────────────────────────────────────

def _is_text(x) -> bool:
    return x.tag in _TEXTISH or (x.tag == W + "br" and x.get(W + "type") in (None, "textWrapping"))


def run_text(r) -> str:
    out = []
    for x in r:
        if x.tag == W + "t":
            out.append(x.text or "")
        elif x.tag == W + "tab":
            out.append("\t")
        elif x.tag == W + "cr" or (x.tag == W + "br" and _is_text(x)):
            out.append("\n")
        elif x.tag == W + "noBreakHyphen":
            out.append("-")
    return "".join(out)


def runs_of(p) -> list:
    """The paragraph's own runs (not a text box's, not deleted text)."""
    out = []

    def walk(node):
        for x in node:
            if x.tag == W + "r":
                out.append(x)
            elif x.tag not in _CUT and x.tag not in (W + "pPr", W + "sdtPr", W + "p"):
                walk(x)
    walk(p)
    return out


def text_of(p) -> str:
    return "".join(map(run_text, runs_of(p)))


def _marks(runs):
    for r in runs:
        for x in r:
            if x.tag == W + "fldChar":
                yield r, x.get(W + "fldCharType"), ""
            elif x.tag in (W + "instrText", W + "delInstrText"):
                yield r, "instr", x.text or ""


def locked(root) -> Dict[Any, str]:
    """{paragraph: what it is part of} for each paragraph inside a field that runs over several of them."""
    out: Dict[Any, Any] = {}
    stacks: Dict[Any, List[dict]] = {}
    for p in root.iter(W + "p"):
        story = next((a for a in p.iterancestors() if a.tag == W + "txbxContent"), root)
        stack = stacks.setdefault(story, [])
        first = stack[0] if stack else None
        for _r, kind, text in _marks(runs_of(p)):
            if kind == "begin":
                stack.append({"instr": "", "open": True})
            elif kind == "separate" and stack:
                stack[-1]["open"] = False
            elif kind == "instr" and stack and stack[-1]["open"]:
                stack[-1]["instr"] += text
            elif kind == "end" and stack:
                stack.pop()
            elif kind == "end":
                first = first or {"instr": ""}           # an end with no beginning: leave it be
        first = first or (stack[0] if stack else None)
        if first is not None:
            out[p] = first
    return {p: field_name(f["instr"]) for p, f in out.items()}


class _Piece:
    """One piece of the line with the elements behind it."""

    def __init__(self, kind: str, els: list, what: str = "", runs: Optional[list] = None):
        self.kind, self.els, self.what = kind, els, what
        self.runs = els if runs is None else runs
        self.text = "".join(map(run_text, self.runs))


def _field_piece(units: List[Tuple[str, Any]]) -> _Piece:
    instr, shown, seps, depth = "", [], 0, 0
    for kind, el in units:
        for r in ([el] if kind == "run" else runs_of(el)):
            marks = [m for _r, m, _t in _marks([r])]
            instr += "".join(t for _r, m, t in _marks([r]) if m == "instr" and depth <= 1 and not seps)
            for m in marks:
                depth += (m == "begin") - (m == "end")
                seps += m == "separate" and depth == 1
            if seps and not marks:
                shown.append(r)
    link = instr.split()[:1] == ["HYPERLINK"] and all(k == "run" for k, _e in units) \
        and sum(m == "begin" for k, e in units for _r, m, _t in _marks([e])) == 1
    return _Piece("link" if link else "field", [e for _k, e in units], "" if link else field_name(instr), shown)


def line_of(p) -> List[_Piece]:
    """The pieces of a paragraph with words in them, in order. Raises Cannot when its parts are not whole."""
    units: List[Tuple[str, Any]] = []

    def walk(node):
        for x in node:
            if x.tag == W + "r":
                units.append(("run", x))
            elif x.tag == W + "hyperlink":
                units.append(("link", x))
            elif x.tag == W + "fldSimple":
                units.append(("simple", x))
            elif x.tag in _NEW:
                if text_of(x):
                    units.append(("new", x))
            elif x.tag in _LOOSE:
                walk(x)
    walk(p)
    out: List[_Piece] = []
    held: List[Tuple[str, Any]] = []
    depth = 0
    for kind, el in units:
        marks = [m for _r, m, _t in _marks([el] if kind == "run" else runs_of(el))]
        step = marks.count("begin") - marks.count("end")
        if depth or (kind == "run" and "begin" in marks):
            held.append((kind, el))
            depth += step
            if depth <= 0:
                if depth < 0:
                    raise Cannot("a field in it is not whole")
                out.append(_field_piece(held))
                held = []
        elif step or (kind == "run" and "end" in marks):
            raise Cannot("a field in it is not whole")
        elif kind == "new":
            raise Cannot("it holds a tracked change: accept or reject that in the template first")
        elif kind == "simple":
            out.append(_Piece("field", [el], field_name(el.get(W + "instr") or ""), runs_of(el)))
        elif kind == "link":
            out.append(_Piece("link", [el], "holds a field" if marks or any(
                x.tag == W + "fldSimple" for x in el.iter()) else "", runs_of(el)))
        elif run_text(el):
            out.append(_Piece("plain", [el]))
    if held:
        raise Cannot("a field in it is not whole")
    return out


def keep_words(p) -> List[Tuple[str, str]]:
    """(what, the words) of the fields that stay in this paragraph."""
    try:
        return [(x.what, x.text.strip()) for x in line_of(p) if x.kind == "field" and x.text.strip()]
    except Cannot:
        return []


# ── small changes to runs ───────────────────────────────────────────────────────────────────

def _bare(r, plain_look: bool = False):
    """An empty run with the look of `r`."""
    new = r.makeelement(W + "r", {})
    look = r.find(W + "rPr")
    if look is not None:
        look = copy.deepcopy(look)
        for x in list(look):
            if x.tag in (W + "ins", W + "del", W + "moveFrom", W + "moveTo", W + "rPrChange"):
                look.remove(x)
        new.append(look)
    if plain_look:
        _unlink_look(new)
    return new


def _unlink_look(r) -> None:
    look = r.find(W + "rPr")
    for x in list(look) if look is not None else []:
        if x.tag in (W + "color", W + "u") or (x.tag == W + "rStyle" and "link" in (x.get(W + "val") or "").lower()):
            look.remove(x)


def write_run(r, text: str) -> None:
    """A plain run's words; its look stays. A tab and a line break are written as Word writes them."""
    for x in list(r):
        if x.tag != W + "rPr":
            r.remove(x)
    for part in re.split(r"([\t\n])", _BAD.sub("", text)):
        if part in ("\t", "\n"):
            r.append(r.makeelement(W + ("tab" if part == "\t" else "br"), {}))
        elif part:
            t = r.makeelement(W + "t", {})
            t.text = part
            t.set(_SPACE, "preserve")
            r.append(t)


def split_mixed(p) -> None:
    """A run with words and something else in it (a picture) becomes a run for each, with the same look."""
    for r in runs_of(p):
        kinds = [_is_text(x) for x in r if x.tag != W + "rPr"]
        if len(set(kinds)) < 2:
            continue
        at, cur, was = r, None, None
        for x in [x for x in r if x.tag != W + "rPr"]:
            if cur is None or _is_text(x) != was:
                cur, was = _bare(r), _is_text(x)
                at.addnext(cur)
                at = cur
            cur.append(x)
        r.getparent().remove(r)


def _unwrap(el, strip: bool = True) -> None:
    for x in list(el):
        if strip and x.tag == W + "r":
            _unlink_look(x)
        el.addprevious(x)
    el.getparent().remove(el)


# ── rewriting ───────────────────────────────────────────────────────────────────────────────

def _atoms(line: List[_Piece]) -> List[Atom]:
    return [Atom(x.kind, x.text, x.what) for x in line]


def check(p, lines: Optional[List[str]]) -> None:
    """Raises Cannot when these lines cannot go into the paragraph."""
    line = line_of(p)
    if lines and lines[0]:
        got = plan(_atoms(line), lines[0])
        if any(line[i].what for i in got.gone):
            raise Cannot("the link in it holds a field")
    elif any(x.kind == "link" and x.what for x in line):
        raise Cannot("the link in it holds a field")


def _trim(runs, side: int) -> None:
    """Take the space off the start (0) or the end (-1) of these runs."""
    for r in (runs if side == 0 else reversed(runs)):
        for x in [x for x in (list(r) if side == 0 else reversed(list(r))) if _is_text(x)]:
            if x.tag == W + "t":
                x.text = (x.text or "").lstrip() if side == 0 else (x.text or "").rstrip()
                x.set(_SPACE, "preserve")
                if x.text:
                    return
            elif x.tag in (W + "tab", W + "br", W + "cr"):
                r.remove(x)
            else:
                return


def _drop_links(line: List[_Piece], gone) -> None:
    for i in gone:
        x = line[i]
        if x.els[0].tag == W + "hyperlink":
            _unwrap(x.els[0])
            continue
        for r in x.els:                                  # the older way: a HYPERLINK field
            if any(r is s for s in x.runs):
                _unlink_look(r)
            else:
                r.getparent().remove(r)


def _held(p) -> bool:
    """Does anything stay in the paragraph beside its plain words?"""
    for x in p.iter():
        if x is p or x.tag in (W + "pPr", W + "proofErr") or any(a.tag in (W + "pPr", W + "rPr") for a in _up(x, p)):
            continue
        if x.tag == W + "bookmarkStart" and x.get(W + "name") == "_GoBack":
            continue
        if x.tag == W + "bookmarkEnd":
            continue                                     # its start is what counts, here or elsewhere
        if x.tag == W + "r" and all(_is_text(y) or y.tag == W + "rPr" for y in x):
            continue
        if _is_text(x) or x.tag == W + "rPr" or x.tag in _LOOSE or x.tag == W + "sdtPr" or any(
                a.tag == W + "sdtPr" for a in _up(x, p)):
            continue
        return True
    ends = {b.get(W + "id") for b in p.iter(W + "bookmarkEnd")}
    starts = {b.get(W + "id") for b in p.iter(W + "bookmarkStart")}
    return bool(ends - starts)


def _up(x, stop):
    for a in x.iterancestors():
        if a is stop:
            return
        yield a


def _seen(p) -> bool:
    """Something a reader sees is left in the paragraph."""
    return bool(text_of(p).strip()) or any(
        x.tag.rsplit("}", 1)[-1] in ("drawing", "pict", "object", "oMath", "sym") for x in p.iter() if isinstance(x.tag, str))


def must_stay(p) -> bool:
    """A cell, box, note or page needs a last paragraph; two tables need one between them."""
    up = p.getparent()
    if up is None or p.find(f"{W}pPr/{W}sectPr") is not None:
        return True
    near = [x for x in up if x.tag in _BLOCKS]
    i = next(n for n, x in enumerate(near) if x is p)
    before, after = (near[i - 1] if i else None), (near[i + 1] if i + 1 < len(near) else None)
    if after is None:
        return before is None or before.tag != W + "p"
    return after.tag == W + "tbl" and before is not None and before.tag == W + "tbl"


def rewrite(p, lines: Optional[List[str]], again: Callable[[str], None] = lambda _w: None) -> List[Any]:
    """Put `lines` where the paragraph is; None takes its words out. Call `check` first. `again` hears
    what happened to a link. Returns the paragraphs that now hold the lines."""
    for x in list(p.iter(W + "proofErr")):
        x.getparent().remove(x)
    if lines is None and not _held(p) and not must_stay(p):
        p.getparent().remove(p)
        return []
    split_mixed(p)
    for sdt in [a for a in p.iterancestors() if a.tag == W + "sdt"] + list(p.iter(W + "sdt")):
        for tag in ("showingPlcHdr", "dataBinding"):     # else Word shows its own words there again
            for x in sdt.findall(f"{W}sdtPr/{W}{tag}"):
                x.getparent().remove(x)
    first = lines[0] if lines else ""
    line = line_of(p)
    if first:
        gone = plan(_atoms(line), first).gone
    else:
        gone = {i for i, x in enumerate(line) if x.kind == "link"}
    if gone:
        again("the old link was taken off the rewritten words")
        _drop_links(line, gone)
        line = line_of(p)
    proto = None
    if first:
        got = plan(_atoms(line), first)
        for i, side in got.trim:
            _trim(line[i].runs, side)
        looks = [r for x in line if x.kind == "plain" for r in x.els] or [r for x in line for r in x.runs]
        for i, words in reversed(got.added):
            new = _bare(looks[0], True) if looks else p.makeelement(W + "r", {})
            write_run(new, words)
            if i >= 0:
                line[i].els[-1].addnext(new)
            else:
                line[0].els[0].addprevious(new)
            proto = new
        texts = {i: t for i, t in got.texts.items()}
    else:
        texts = {i: "" for i, x in enumerate(line) if x.kind == "plain"}
    changed = {i for i, t in texts.items() if t != line[i].text}
    best = max((i for i in texts if texts[i]), key=lambda i: (i in changed, len(texts[i])), default=None)
    if best is not None:
        proto = line[best].els[0]
    proto = _bare(proto) if proto is not None else p.makeelement(W + "r", {})
    for i in changed:
        r = line[i].els[0]
        if texts[i]:
            write_run(r, texts[i])
        else:
            r.getparent().remove(r)
    out = [p]
    style = p.find(W + "pPr")
    for words in (lines or [])[1:]:
        new = p.makeelement(W + "p", {})
        if style is not None:
            own = copy.deepcopy(style)
            for x in list(own):
                if x.tag in (W + "sectPr", W + "pPrChange") or (x.tag == W + "rPr" and x.find(W + "del") is not None):
                    own.remove(x)
            new.append(own)
        r = copy.deepcopy(proto)
        write_run(r, words)
        new.append(r)
        out[-1].addnext(new)
        out.append(new)
    if len(out) > 1 and style is not None and style.find(W + "sectPr") is not None:
        end = out[-1].find(W + "pPr")                    # the section still ends after all of it
        change = end.find(W + "pPrChange")
        end.append(style.find(W + "sectPr")) if change is None else change.addprevious(style.find(W + "sectPr"))
    if not first and len(out) == 1 and style is not None and not _seen(p):
        for tag in ("numPr", "pStyle"):                  # no stray number or bullet on an empty line
            for x in style.findall(W + tag):
                style.remove(x)
    return out


def add_link(p, words: str, rid: str) -> bool:
    """Make `words` of the paragraph a link. False when they do not stand together in plain words."""
    plain = [x for x in line_of(p) if x.kind == "plain"]
    whole = "".join(x.text for x in plain)
    a = whole.find(words)
    if not words or a < 0:
        return False
    b, at, inside = a + len(words), 0, []
    for x in plain:
        r, t = x.els[0], x.text
        s, e = max(a, at), min(b, at + len(t))
        if s < e:
            for part, mine in ((t[:s - at], False), (t[s - at:e - at], True), (t[e - at:], False)):
                if part:
                    new = _bare(r)
                    write_run(new, part)
                    r.addprevious(new)
                    if mine:
                        inside.append(new)
            r.getparent().remove(r)
        at += len(t)
    if any(y.getprevious() is not x for x, y in zip(inside, inside[1:])):
        return False
    box = p.makeelement(W + "hyperlink", {R_ID: rid})
    inside[0].addprevious(box)
    for r in inside:
        _unlink_look(r)
        look = r.find(W + "rPr")
        if look is None:
            look = r.makeelement(W + "rPr", {})
            r.insert(0, look)
        _look_of_link(look)
        box.append(r)
    return True


def _look_of_link(look) -> None:
    """Blue and underlined, in the place the file format wants them."""
    late = ("sz", "szCs", "highlight", "u", "effect", "bdr", "shd", "fitText", "vertAlign", "rtl", "cs", "em", "lang",
            "eastAsianLayout", "specVanish", "oMath")
    color = look.makeelement(W + "color", {W + "val": "0563C1"})
    line = look.makeelement(W + "u", {W + "val": "single"})
    for el, after in ((color, ("spacing", "w", "kern", "position") + late), (line, late[4:])):
        at = next((x for x in look if x.tag[len(W):] in after), None)
        look.append(el) if at is None else at.addprevious(el)


def drop_empty_rows(cells) -> None:
    """Rows (and so tables) whose every word was taken out go too, unless something else is in them."""
    for tr in {id(t): t for t in cells}.values():
        tbl = tr.getparent()
        if tbl is None or any(x.tag == W + "vMerge" for x in tr.iter()) or any(_seen(p) or _held(p) for p in tr.iter(W + "p")):
            continue
        if tbl.tag == W + "tbl":
            tbl.remove(tr)
            if tbl.find(W + "tr") is None and tbl.find(W + "sdt") is None and tbl.getparent() is not None:
                tbl.getparent().remove(tbl)


# ── tracked changes and comments ────────────────────────────────────────────────────────────

_CHANGE = {W + t for t in ("rPrChange", "pPrChange", "sectPrChange", "tblPrChange", "tblGridChange", "trPrChange",
                           "tcPrChange", "tblPrExChange", "numberingChange", "cellIns", "cellMerge")}
_RANGES = re.compile(r"(moveFrom|moveTo)Range(Start|End)|customXml(Ins|Del|MoveFrom|MoveTo)Range(Start|End)")
_COMMENT = {W + "commentRangeStart", W + "commentRangeEnd"}


def changes_in(root) -> int:
    return sum(1 for x in root.iter() if x.tag in _CUT or x.tag in _NEW or x.tag in _CHANGE or x.tag == W + "cellDel")


def comments_out(root) -> int:
    """The marks of reviewer comments in the text (the comments themselves are a part of their own)."""
    n = 0
    for x in list(root.iter(W + "commentReference")):
        r = x.getparent()
        r.remove(x)
        n += 1
        if r.tag == W + "r" and all(y.tag == W + "rPr" for y in r) and r.getparent() is not None:
            r.getparent().remove(r)
    for x in [x for x in root.iter() if x.tag in _COMMENT]:
        x.getparent().remove(x)
    return n


def accept(root) -> int:
    """Accept every tracked change. Paragraphs whose end was deleted were joined before (`join_deleted`)."""
    n = changes_in(root)
    if not n:
        return 0
    for x in list(root.iter()):
        if not isinstance(x.tag, str) or (x is not root and x.getparent() is None):
            continue
        up = x.getparent()
        if x.tag in _CHANGE or (x.tag.startswith(W) and _RANGES.fullmatch(x.tag[len(W):])):
            up.remove(x)
        elif x.tag == W + "del" and up.tag == W + "trPr":
            tr = up.getparent()
            if tr.getparent() is not None:
                tr.getparent().remove(tr)
        elif x.tag == W + "cellDel":
            tc = next(a for a in x.iterancestors() if a.tag == W + "tc")
            tr = tc.getparent()
            if tr is not None and len(tr.findall(W + "tc")) > 1:
                tr.remove(tc)
            else:
                up.remove(x)
        elif x.tag in _CUT:
            up.remove(x)
        elif x.tag in _NEW:
            if up.tag in (W + "rPr", W + "trPr") or not len(x):
                up.remove(x)
            else:
                _unwrap(x, strip=False)
    for tbl in [t for t in root.iter(W + "tbl") if t.find(W + "tr") is None and t.find(W + "sdt") is None]:
        if tbl.getparent() is not None:
            tbl.getparent().remove(tbl)
    return n


_BETWEEN = re.compile(r"(bookmark|commentRange|perm|moveFromRange|moveToRange)(Start|End)|proofErr|customXml\w+Range(Start|End)")


def join_deleted(root) -> int:
    """A paragraph whose end was deleted, or moved away, runs on into the next one: a reader sees one
    paragraph. Done before anything is numbered. Returns how many ends there were."""
    ends = [x for x in root.iter(W + "del", W + "moveFrom")
            if x.getparent().tag == W + "rPr" and x.getparent().getparent().tag == W + "pPr"]
    for mark in ends:
        p = mark.getparent().getparent().getparent()
        if mark.getparent() is None or p is None or p.getparent() is None:
            continue
        mark.getparent().remove(mark)
        for x in p.findall(f"{W}pPr/{W}rPr/*"):          # deleted and moved at once
            if x.tag in _CUT:
                x.getparent().remove(x)
        if p.find(f"{W}pPr/{W}sectPr") is not None:
            continue
        between, nxt = [], p.getnext()
        while nxt is not None and isinstance(nxt.tag, str) and _BETWEEN.fullmatch(nxt.tag[len(W):]):
            between.append(nxt)
            nxt = nxt.getnext()
        if nxt is not None and nxt.tag == W + "p":
            at = 1 if nxt.find(W + "pPr") is not None else 0
            for x in [x for x in p if x.tag != W + "pPr"] + between:
                nxt.insert(at, x)
                at += 1
            p.getparent().remove(p)
        elif not must_stay(p) and all(x.tag == W + "pPr" or x.tag in _CUT or _RANGES.fullmatch(x.tag[len(W):]) for x in p):
            p.getparent().remove(p)                      # nothing is left of it, and a table follows
    return len(ends)
