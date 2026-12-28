"""Whether a filled deck fits and looks like its template: the type size PowerPoint would really
use, tables that run past the slide, which table row a new one should copy, the layout a text slide
should take, and where added slides go."""
from __future__ import annotations

import copy
import math
import re
from typing import Any, Dict, List, Optional

from pptx.enum.text import MSO_AUTO_SIZE
from pptx.oxml.ns import qn

EMU_IN = 914400.0
_SKIP = ("DATE", "FOOTER", "SLIDE_NUMBER")
_TOTAL = re.compile(r"\s*(grand\s+total|sub-?total|total|overall)\b", re.I)


def ph_type(sh) -> str:
    try:
        return str(sh.placeholder_format.type).split(".")[-1].split(" ")[0]
    except Exception:  # noqa: BLE001 - not a placeholder
        return ""


# The library adds what is missing when some properties are read (`font`, `level`, `text_frame`), and not
# always in the place the file format asks for. Measuring must leave the file alone, so it reads these.

def has_text(sh) -> bool:
    """A shape that holds a text body (reading `text_frame` of one without would add it)."""
    return bool(getattr(sh, "has_text_frame", False) and sh.has_text_frame and sh._element.find(qn("p:txBody")) is not None)


def has_body(cell) -> bool:
    return cell._tc.find(qn("a:txBody")) is not None


def _own_pt(p) -> Optional[float]:
    """The size the paragraph itself sets: its first run with one, else its default."""
    ppr = p._p.find(qn("a:pPr"))
    for look in [r.find(qn("a:rPr")) for r in p._p.findall(qn("a:r"))] + [None if ppr is None else ppr.find(qn("a:defRPr"))]:
        if look is not None and int(look.get("sz") or 0):
            return int(look.get("sz")) / 100
    return None


def _level(p) -> int:
    ppr = p._p.find(qn("a:pPr"))
    return int((ppr.get("lvl") if ppr is not None else None) or 0)


# ── type size: the run, then what it inherits from ──────────────────────────────────────────

def _level_size(styles, level: int) -> Optional[float]:
    """The size a list style (lstStyle, titleStyle ...) sets for one indent level."""
    if styles is None:
        return None
    el = styles.find(qn(f"a:lvl{level + 1}pPr"))
    rpr = None if el is None else el.find(qn("a:defRPr"))
    return int(rpr.get("sz")) / 100 if rpr is not None and rpr.get("sz") else None


def _frame_size(sh, level: int) -> Optional[float]:
    body = sh._element.find(qn("p:txBody"))
    return None if body is None else _level_size(body.find(qn("a:lstStyle")), level)


def inherited_pt(sh, slide, prs, level: int = 0) -> float:
    kind = ph_type(sh) if getattr(sh, "is_placeholder", False) else ""
    try:
        got = _frame_size(sh, level) if hasattr(sh, "text_frame") else None
        master = slide.slide_layout.slide_master
        if got is None and kind:
            lay = slide.slide_layout.placeholders.get(idx=sh.placeholder_format.idx)
            got = None if lay is None else _frame_size(lay, level)
            family = {"TITLE": "TITLE", "CENTER_TITLE": "TITLE"}.get(kind, "BODY")
            if got is None:
                mp = next((p for p in master.placeholders if ph_type(p) == family), None)
                got = None if mp is None else _frame_size(mp, level)
        if got is None:
            styles = master._element.find(qn("p:txStyles"))
            tag = "p:otherStyle"
            if kind:
                tag = "p:titleStyle" if kind in ("TITLE", "CENTER_TITLE") else "p:bodyStyle"
            if kind and styles is not None:
                got = _level_size(styles.find(qn(tag)), level)
        if got is None:
            got = _level_size(prs.part._element.find(qn("p:defaultTextStyle")), level)
    except Exception:  # noqa: BLE001 - an unusual template: fall back to the usual size
        got = None
    return got or 18


def _lines(text: str, width_emu: int, pt: float) -> int:
    usable = max(0.5, width_emu / EMU_IN - 0.2) * 72
    per_line = max(1, int(usable / (pt * 0.5)))
    return sum(max(1, math.ceil(len(part) / per_line)) for part in text.split("\v"))


def _height(tf, width_emu: int, size_of) -> float:
    """Inches the paragraphs of a text frame need."""
    need = 0.0
    for p in tf.paragraphs:
        pt = _own_pt(p) or size_of(_level(p))
        need += (_lines(p.text, width_emu, pt) if p.text else 1) * pt * 1.2 / 72
    return need + ((tf.margin_top or 0) + (tf.margin_bottom or 0)) / EMU_IN


def text_overflow(sh, slide, prs) -> Optional[str]:
    if getattr(sh, "is_placeholder", False) and ph_type(sh) in _SKIP:
        return None
    w_in, h_in = (sh.width or 0) / EMU_IN, (sh.height or 0) / EMU_IN
    if w_in <= 0.5 or h_in <= 0.2:
        return None
    if sh.text_frame.word_wrap is False or sh.text_frame.auto_size == MSO_AUTO_SIZE.SHAPE_TO_FIT_TEXT:
        return None                                  # the box takes the shape of its text
    need = _height(sh.text_frame, sh.width, lambda lvl: inherited_pt(sh, slide, prs, lvl))
    if need > h_in * 1.08 + 0.03:
        return f"needs about {need:.1f}in of height, the box is {h_in:.1f}in"
    return None


def capacity(sh, slide, prs) -> int:
    """About how many characters a box of one paragraph takes, by the same rough measure as
    `text_overflow`; never fewer than it holds in the sample. 0 when it cannot be said."""
    tf = sh.text_frame
    w_in, h_in = (sh.width or 0) / EMU_IN, (sh.height or 0) / EMU_IN
    if w_in <= 0.5 or h_in <= 0.2 or len(tf.paragraphs) != 1 or tf.word_wrap is False \
            or tf.auto_size == MSO_AUTO_SIZE.SHAPE_TO_FIT_TEXT:
        return 0
    p = tf.paragraphs[0]
    pt = _own_pt(p) or inherited_pt(sh, slide, prs, _level(p))
    lines = int((h_in * 1.08 + 0.03 - ((tf.margin_top or 0) + (tf.margin_bottom or 0)) / EMU_IN) / (pt * 1.2 / 72))
    return max(max(1, lines) * max(1, int(max(0.5, w_in - 0.2) * 72 / (pt * 0.5))), len(p.text))


def room(msg: str, size: int) -> str:
    """How long the text of a box that is too full may be, from the two heights the message gives."""
    m = re.search(r"about ([\d.]+)in of height, the box is ([\d.]+)in", msg)
    return f"; about {max(5, int(size * float(m[2]) / float(m[1]) * 0.95))} of its {size} characters fit" if m and float(m[1]) else ""


def table_overflow(sh, slide, prs, others) -> Optional[str]:
    """A table grows with its text: does it now pass the bottom of the slide or run into what is under it?"""
    tbl = sh.table
    size = inherited_pt(sh, slide, prs)
    total = 0.0
    for row in tbl.rows:
        high = (row.height or 0) / EMU_IN
        for i, cell in enumerate(row.cells):
            if cell.is_spanned or i >= len(tbl.columns):
                continue
            span = max(1, cell.span_width) if cell.is_merge_origin else 1
            width = sum(tbl.columns[j].width for j in range(i, min(i + span, len(tbl.columns))))
            high = max(high, _height(cell.text_frame, width, lambda _l: size) if has_body(cell) else size * 1.2 / 72 + 0.1)
        total += high
    top = (sh.top or 0) / EMU_IN
    bottom = top + total
    past = bottom - prs.slide_height / EMU_IN
    if past > 0.05:
        return f"the table runs about {past:.1f}in past the bottom of the slide; send fewer rows or split it"
    for o in others:
        if o._element is sh._element or (getattr(o, "is_placeholder", False) and ph_type(o) in _SKIP):
            continue
        if not (has_text(o) and o.text_frame.text.strip()) or o.top is None:
            continue
        o_top = o.top / EMU_IN
        side = o.left + o.width <= (sh.left or 0) or o.left >= (sh.left or 0) + (sh.width or 0)
        if o_top > top and bottom > o_top + 0.1 and not side:
            return f"the table runs into '{o.name}' below it; send fewer rows or split it"
    return None


# ── table rows ──────────────────────────────────────────────────────────────────────────────

def _row_look(tr) -> List[Any]:
    """What a row looks like: each cell's fill and borders, and whether its first run is bold."""
    from lxml import etree
    out = []
    for tc in [c for c in tr if c.tag.rsplit("}", 1)[-1] == "tc"]:
        tcpr = next((c for c in tc if c.tag.rsplit("}", 1)[-1] == "tcPr"), None)
        look = b""
        if tcpr is not None:
            bare = copy.deepcopy(tcpr)
            for el in list(bare):
                if el.tag.rsplit("}", 1)[-1] in ("gridSpan", "vMerge", "hMerge", "tcW"):
                    bare.remove(el)
            look = etree.tostring(bare)
        rpr = next((e for e in tc.iter() if e.tag.rsplit("}", 1)[-1] in ("rPr",)), None)
        bold = rpr is not None and (rpr.get("b") == "1" or any(c.tag.rsplit("}", 1)[-1] == "b" for c in rpr))
        out.append((look, bold))
    return out


def row_text(tr) -> str:
    return " ".join(e.text or "" for e in tr.iter() if e.tag.rsplit("}", 1)[-1] == "t")


def is_total_label(value: Any) -> bool:
    if isinstance(value, dict):
        value = value.get("text", "")
    return bool(_TOTAL.match(str(value or "")))


def special_last_row(body) -> bool:
    """Is the last row set apart (a total), so that data rows should not copy it?"""
    if len(body) < 2:
        return False
    if is_total_label(row_text(body[-1])):
        return True
    last = _row_look(body[-1])
    return last != _row_look(body[-2]) and (len(body) < 3 or last != _row_look(body[-3]))


# ── layouts, footers, slide order ───────────────────────────────────────────────────────────

def text_layout(prs):
    """The layout for a title and text: "Title and Content" by name, else the one with a title and
    the largest text area (never the section divider a company's second layout often is)."""
    lays = list(prs.slide_layouts)
    for lay in lays:
        if lay.name.strip().casefold() == "title and content":
            return lay

    def area(lay) -> int:
        if not any(ph_type(p) in ("TITLE", "CENTER_TITLE") for p in lay.placeholders):
            return 0
        return max([(p.width or 0) * (p.height or 0) for p in lay.placeholders
                    if ph_type(p) in ("BODY", "OBJECT")], default=0)
    return max(lays, key=area)


def pages(labels: List[str], width_emu: int, height_emu: int, pt: float) -> List[List[str]]:
    """`labels` split into the slides it takes to show them all at `pt` points."""
    room, out, used = height_emu / EMU_IN - 0.1, [[]], 0.0
    for text in labels:
        need = _lines(text, width_emu, pt) * pt * 1.2 / 72
        if out[-1] and (used + need > room or len(out[-1]) == 8):
            out.append([])
            used = 0.0
        out[-1].append(text)
        used += need
    return out


def chrome_of(prs) -> Dict[str, Any]:
    """The footer, slide number and date the template's own slides carry (type -> shape element)."""
    found: Dict[str, Any] = {}
    for slide in prs.slides:
        for ph in slide.placeholders:
            if ph_type(ph) in _SKIP:
                found.setdefault(ph_type(ph), ph._element)
    return found


def add_chrome(slide, chrome: Dict[str, Any]) -> List[Any]:
    """Give a new slide the same footer pieces, placed where its own layout puts them."""
    have = {ph_type(p) for p in slide.placeholders}
    added = []
    for kind, element in chrome.items():
        spot = next((p for p in slide.slide_layout.placeholders if ph_type(p) == kind), None)
        if spot is None or kind in have:
            continue
        el = copy.deepcopy(element)
        # a link or picture points at a part of the slide it came from: the copy keeps the words only
        for x in [x for x in el.iter() if isinstance(x.tag, str) and x.tag.rsplit("}", 1)[-1].startswith("hlink")]:
            x.getparent().remove(x)
        for x in el.iter():
            for a in [a for a in x.attrib if a.startswith("{") and "relationships" in a]:
                del x.attrib[a]
        el.find(".//" + qn("p:ph")).set("idx", str(spot.placeholder_format.idx))
        el.find(".//" + qn("p:cNvPr")).set("id", str(max([s.shape_id for s in slide.shapes] + [1]) + 1))
        xfrm = el.find(qn("p:spPr") + "/" + qn("a:xfrm"))
        if xfrm is not None:
            xfrm.getparent().remove(xfrm)
        slide.shapes._spTree.append(el)
        added.append(el)
    return added


def into_sections(prs) -> None:
    """Where the deck has sections, a slide not listed in one joins the section of the slide before it."""
    listed = {el.get("id"): el for el in prs.part._element.iter("{*}sldId") if el.tag != qn("p:sldId")}
    if not listed:
        return
    before = None
    for sid in prs.slides._sldIdLst:
        here = listed.get(sid.get("id"))
        if here is None:
            anchor = before if before is not None else next(iter(listed.values()))
            here = anchor.makeelement(anchor.tag, {"id": sid.get("id")})
            anchor.addnext(here) if before is not None else anchor.addprevious(here)
        before = here


def reorder(prs, originals: List[Any], moves: Dict[Any, int], remove: List[int]) -> List[str]:
    """Move added slides after the template slide they asked for, and drop the removed template
    slides. `originals` / `moves` hold slide-id elements. Returns what could not be done."""
    ids = prs.slides._sldIdLst
    last: Dict[int, Any] = {}
    for sid, after in moves.items():
        ids.remove(sid)
        if after <= 0:
            prev = last.get(0)
            ids.insert(0, sid) if prev is None else prev.addnext(sid)
            after = 0
        else:
            anchor = last.get(after)
            (originals[after - 1] if anchor is None else anchor).addnext(sid)
        last[after] = sid
    missing = []
    for n in sorted(set(remove), reverse=True):
        if not 1 <= n <= len(originals):
            missing.append(f"slide {n} does not exist, so it was not removed")
            continue
        sid = originals[n - 1]
        for el in list(prs.part._element.iter("{*}sldId")):           # the section list keeps its own copy
            if el.tag != sid.tag and el.get("id") == sid.get("id"):
                el.getparent().remove(el)
        prs.part.drop_rel(sid.rId)
        ids.remove(sid)
    into_sections(prs)
    return missing
