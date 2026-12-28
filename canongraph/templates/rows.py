"""May a workbook table grow? Only when every reference in the workbook that touches the table's sheet
is of a kind recognised here and can be shown to be right afterwards:

- in a column formula or a rule over the data rows: a relative reference to the same row inside the
  table; a fixed ($) range over exactly the table's data rows; a fixed cell below the table (it moves)
  or above it, or on another sheet (it does not);
- anywhere else: a range over exactly the data rows (it takes the new ones), cells wholly below the
  table (they move) or wholly above it, whole columns, the table's own structured names.

And every formula that touches the table's sheet, directly, through a name or a structured name, may use
only the functions of `_ALLOWED`: any other can find its cells in a way that cannot be followed.

Anything else stops the growth, and the cell that stopped it is named. The check and the rewrite are
one pass: `plan` returns the edits to make once the rows have moved."""
from __future__ import annotations

import re
from typing import Callable, List, NamedTuple, Optional

from openpyxl.formula.tokenizer import Token, Tokenizer
from openpyxl.formula.translate import Translator
from openpyxl.utils import column_index_from_string, get_column_letter, range_boundaries

_CELL = re.compile(r"(\$?)([A-Z]{1,3})(\$?)(\d+)(?::(\$?)([A-Z]{1,3})(\$?)(\d+))?")
_COLS = re.compile(r"\$?[A-Z]{1,3}:\$?[A-Z]{1,3}")
_ROWS = re.compile(r"(\$?)(\d+):(\$?)(\d+)")
_LAST_ROW = 1048576


_ALLOWED = set("SUM AVERAGE MIN MAX COUNT COUNTA SUMIF SUMIFS COUNTIF COUNTIFS AVERAGEIF AVERAGEIFS "
               "SUMPRODUCT SUBTOTAL IF IFERROR ROUND ROUNDUP ROUNDDOWN MROUND ABS RANK RANK.EQ RANK.AVG "
               "VLOOKUP XLOOKUP MATCH".split())


class Stop(Exception):
    """The table must not grow; the message says which cell or thing stopped it."""


class Grow(NamedTuple):
    sheet: str          # the table's sheet
    head: int           # its header row
    end: int            # its last data row
    new_end: int
    left: int           # its columns
    right: int
    shift: int          # rows moved down under it (0: there was room)
    names: dict = {}    # defined name -> what it stands for
    tables: dict = {}   # table name -> its sheet


def _allowed(g: Grow, items, home: str, sheets: List[str]) -> None:
    """Stop unless a formula that touches the table's sheet uses only functions that can be followed."""
    touches, unknown, todo, seen = home == g.sheet, None, [(items, home)], set()
    functions = []
    for part, at in todo:
        for t in part:
            if t.type == Token.FUNC and t.subtype == Token.OPEN:
                name = t.value.rsplit(":", 1)[-1][:-1].upper().replace("_XLFN.", "").replace("_XLWS.", "")
                if name == "INDIRECT":
                    raise Stop("a reference built from text (INDIRECT)")
                functions.append(name)
                if ":" in t.value:
                    functions.append("a range that ends in a function")
                    touches = touches or g.sheet.casefold() in t.value.casefold()
            elif t.type == Token.OPERAND and t.subtype == Token.RANGE:
                prefix, bang, area = t.value.rpartition("!")
                if "[" in prefix:
                    continue                                  # another workbook
                sheet = prefix.strip("'").replace("''", "'").casefold()
                if bang and g.sheet.casefold() in re.split(r"[:!]", t.value.casefold().replace("'", "")):
                    touches = True
                if _CELL.fullmatch(area) or _ROWS.fullmatch(area) or _COLS.fullmatch(area):
                    touches = touches or (sheet or at.casefold()) == g.sheet.casefold()
                    continue
                key = area.casefold()
                if key.split("[")[0] in g.tables or key.startswith("["):
                    where = g.tables.get(key.split("[")[0], at)
                    touches = touches or where.casefold() == g.sheet.casefold()
                elif key in g.names:
                    if key not in seen:
                        seen.add(key)
                        todo.append((Tokenizer("=" + g.names[key].lstrip("=")).items, ""))
                elif not area.startswith("#"):
                    unknown = area
    if unknown:
        raise Stop(f"the name {unknown}, which is not one this workbook defines")
    if touches:
        other = next((f for f in functions if f not in _ALLOWED), None)
        if other:
            raise Stop(other if " " in other else f"the function {other}")


def _refs(g: Grow, text: str, home: str, row: Optional[int], sheets: List[str]) -> str:
    """Formula `text` (no "=") on sheet `home` as it must read afterwards. `row` is set for a formula
    that the new rows copy (a column formula, a rule over the data): the data row it is written for."""
    try:
        tok = Tokenizer("=" + text)
        items = tok.items
    except Exception:  # noqa: BLE001 - a formula that cannot be read cannot be shown to be right
        raise Stop("a formula that cannot be read")
    _allowed(g, items, home, sheets)
    changed = False
    for t in items:
        if t.type == Token.OPERAND and t.subtype == Token.RANGE:
            new = _one(g, t.value, home, row, sheets)
            changed |= new != t.value
            t.value = new
    return "".join(t.value for t in items) if changed else text


def _one(g: Grow, ref: str, home: str, row: Optional[int], sheets: List[str]) -> str:
    prefix, bang, area = ref.rpartition("!")
    if "[" in prefix:
        return ref                                   # another workbook: its rows do not move
    name = prefix[1:-1].replace("''", "'") if prefix.startswith("'") else prefix
    cell, rows = _CELL.fullmatch(area), _ROWS.fullmatch(area)
    if bang and ":" in name:                         # Jan:Mar!B2, the same cell on a run of sheets
        first, last = (next((i for i, s in enumerate(sheets) if s.casefold() == p.casefold()), -1)
                       for p in name.split(":", 1))
        here = sheets.index(g.sheet)
        if first < 0 or last < 0 or min(first, last) <= here <= max(first, last):
            raise Stop("a reference across several sheets, or one that names the sheet twice")
        return ref
    sheet = name if bang else home
    ours = sheet.casefold() == g.sheet.casefold()
    if not (cell or rows):
        if _COLS.fullmatch(area):
            return ref                               # a whole column takes in the new rows
        if ours and (bang and re.search(r"\d", area)) or "!" in prefix:
            raise Stop("a reference of a kind not recognised")
        return ref                                   # a defined or structured name, followed elsewhere
    if cell:
        d1, col, a1, a, d2, col2, a2, b = cell.groups()
        ranged = col2 is not None
        x, y = column_index_from_string(col), column_index_from_string(col2 or col)
        fixed = bool(a1) and (bool(a2) or not ranged)
        a, b = int(a), int(b or a)
    else:
        a1, a, a2, b = rows.groups()
        ranged, x, y, fixed = True, 1, 16384, bool(a1 and a2)
        a, b = int(a), int(b)
    lead = prefix + bang
    if not ours:
        if row is not None and not fixed:
            raise Stop("a copied formula with an unfixed reference to another sheet")
        return ref
    inside = g.left <= x and y <= g.right
    if row is not None and cell and not a1 and not a2 and a == b == row and inside:
        return ref                                   # the same row, inside the table
    exact = ranged and a == g.head + 1 and b == g.end and inside
    if row is not None and not fixed:
        raise Stop("a copied formula with an unfixed reference")
    if exact:
        na, nb = a, g.new_end
    elif a > g.end:
        if not g.shift and a <= g.new_end and not (y < g.left or x > g.right):
            raise Stop("it points at a row the new figures go into")
        na, nb = a + g.shift, b + g.shift
    elif b <= g.head:
        na, nb = a, b
    else:
        raise Stop("it names part of the table's rows")
    if (na, nb) == (a, b):
        return ref
    if not cell:
        return f"{lead}{a1}{na}:{a2}{nb}"
    return f"{lead}{d1}{col}{a1}{na}" + (f":{d2}{col2}{a2}{nb}" if ranged else "")


def _local(el) -> str:
    return el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""


def formulas(sh):
    """Every formula cell of a sheet as (row, column, <f>, the formula as written for that cell)."""
    masters, cells = {}, []
    for f in sh.data.iter(sh.q + "f"):
        coord = f.getparent().get("r")
        if f.get("t") == "shared" and f.text:
            masters[f.get("si")] = (f.text, coord)
        cells.append((coord, f))
    for coord, f in cells:
        text = f.text or ""
        if f.get("t") == "shared" and not text and f.get("si") in masters:
            master, origin = masters[f.get("si")]
            text = Translator("=" + master, origin=origin).translate_formula(coord)[1:]
        col, row = re.fullmatch(r"([A-Z]+)(\d+)", coord).groups()
        yield int(row), column_index_from_string(col), f, text


def _overlaps(ref: str, g: Grow, first: int, last: int) -> bool:
    x, a, y, b = range_boundaries(ref)
    return not (b < first or a > last or y < g.left or x > g.right)


def plan(pkg, wb, wq: str, sheet, sheet_order: List[str], sheet_part, tp: str, table_name: str,
         g: Grow) -> List[Callable[[], None]]:
    """The edits that keep every reference right, or Stop. Nothing is changed by this call."""
    defined = wb.find(wq + "definedNames")
    g = g._replace(
        names={(e.get("name") or "").casefold(): e.text or "" for e in ([] if defined is None else defined)},
        tables={(pkg.xml(t).get(a) or "").casefold(): s for s in sheet_order if s in sheet_part
                for t in pkg.related(sheet_part[s], "/table") for a in ("name", "displayName")})
    edits: List[Callable[[], None]] = []
    sn = g.sheet

    def change(el, new: str, part: Optional[str], attr: Optional[str] = None) -> None:
        def do():
            if attr:
                el.set(attr, new)
            else:
                el.text = new
            if part:
                pkg.touch(part)
        if new != ((el.get(attr) if attr else el.text) or ""):
            edits.append(do)

    def move(el, where: str, part, home: str, row=None, attr: Optional[str] = None) -> None:
        text = (el.get(attr) if attr else el.text) or ""
        if not text:
            return
        eq = "=" if text.startswith("=") else ""
        try:
            new = _refs(g, text[len(eq):], home, row, sheet_order)
        except Stop as e:
            raise Stop(f"{where} (={text[len(eq):][:60]}): {e}")
        change(el, eq + new, part, attr)

    # ── things that sit on the table's sheet ──
    ts = sheet(sn)
    if g.shift:
        low = g.end + 1
        for el in ts.root.iter(ts.q + "mergeCell", ts.q + "hyperlink", ts.q + "autoFilter"):
            ref = el.get("ref") or ""
            if ref and range_boundaries(ref)[3] >= low:
                what = {"mergeCell": "merged cells", "hyperlink": "a link", "autoFilter": "a filter"}[_local(el)]
                raise Stop(f"{sn}!{ref}: there are {what} below the table")
        if ts.root.find(ts.q + "scenarios") is not None:
            raise Stop(f"{sn}: the sheet holds scenarios")
        for other in pkg.related(sheet_part[sn], "/table"):
            ref = pkg.xml(other).get("ref")
            if other != tp and range_boundaries(ref)[3] >= low:
                raise Stop(f"{sn}!{ref}: another table sits below it")
        for part in pkg.related(sheet_part[sn], "/comments"):
            for e in pkg.xml(part).iter():
                if e.get("ref") and range_boundaries(e.get("ref"))[3] >= low:
                    raise Stop(f"{sn}!{e.get('ref')}: there are comments below it")
        for part in pkg.related(sheet_part[sn], "/drawing"):
            for anchor in pkg.xml(part):
                ends = {_local(s): {_local(x): int(x.text or 0) for x in s} for s in anchor
                        if _local(s) in ("from", "to")}
                if "from" in ends:
                    a, b = ends["from"], ends.get("to", ends["from"])
                    if b["row"] >= low - 1 and not (b["col"] < g.left - 1 or a["col"] > g.right - 1):
                        raise Stop(f"{sn}!{get_column_letter(a['col'] + 1)}{a['row'] + 1}: "
                                   "a chart or picture sits below it")
    else:
        for el in ts.root.iter(ts.q + "mergeCell"):
            if _overlaps(el.get("ref"), g, g.end + 1, g.new_end):
                raise Stop(f"{sn}!{el.get('ref')}: there are merged cells where the new rows go")

    # ── other things that record a position at or below the last row ──
    for part in pkg.related(sheet_part[sn], "/pivotTable"):
        for e in pkg.xml(part).iter():
            if _local(e) == "location" and (range_boundaries(e.get("ref"))[3] > g.end if g.shift
                                            else _overlaps(e.get("ref"), g, g.end + 1, g.new_end)):
                raise Stop(f"{sn}!{e.get('ref')}: a pivot table sits there")
    if pkg.related(sheet_part[sn], "/queryTable"):
        raise Stop(f"{sn}: the sheet holds a query's results")
    for other in pkg.related(sheet_part[sn], "/table"):
        ref = pkg.xml(other).get("ref")
        if other != tp and _overlaps(ref, g, g.end + 1, g.new_end):
            raise Stop(f"{sn}!{ref}: another table sits where the new rows go")
    moved_here = {"conditionalFormatting", "dataValidation", "mergeCell", "hyperlink", "autoFilter", "f",
                  "dimension", "selection", "pane", "ignoredError", "brk"}
    for el in ts.root.iter():
        if _local(el) in moved_here or not isinstance(el.tag, str):
            continue
        for ref in ((el.get("ref") or "") + " " + (el.get("sqref") or "")).split():
            if (range_boundaries(ref)[3] or _LAST_ROW) > g.end and \
                    (g.shift or _overlaps(ref, g, g.end + 1, g.new_end)):
                raise Stop(f"{sn}!{ref}: the sheet's {_local(el)} setting is recorded there")
    if g.shift and any(ts.root.find(ts.q + t) is not None for t in ("oleObjects", "controls")):
        raise Stop(f"{sn}: the sheet holds embedded objects")
    breaks = ts.root.find(ts.q + "rowBreaks")
    for brk in [] if breaks is None or not g.shift else breaks:
        if int(brk.get("id", "0")) > g.end:
            change(brk, str(int(brk.get("id")) + g.shift), sheet_part[sn], "id")

    # ── formulas in cells ──
    for other in sheet_order:
        if other not in sheet_part:
            continue
        sh = sheet(other)
        found = list(formulas(sh))
        in_data = {(r, c) for r, c, _f, _t in found
                   if other == sn and g.head < r <= g.end and g.left <= c <= g.right}
        if other == sn:                              # a column's formula must be one formula, filled down
            by_cell = {(r, c): t for r, c, f, t in found if f.get("t") not in ("array", "dataTable")}
            for col in sorted({c for _r, c in in_data}):
                letter, first = get_column_letter(col), g.head + 1
                base = by_cell.get((first, col))
                for r in range(first, g.end + 1):
                    want = base and Translator("=" + base, origin=f"{letter}{first}")\
                        .translate_formula(f"{letter}{r}")[1:]
                    if not base or by_cell.get((r, col)) != want:
                        at = f"{sn}!{letter}{r if base else first}"
                        raise Stop(f"{at}: the column is not one formula all the way down, "
                                   "so there is no telling what a new row should hold")
        shared: dict = {}
        for r, c, f, text in found:
            where, kind = f"{other}!{get_column_letter(c)}{r}", f.get("t")
            row = r if (r, c) in in_data else None
            if kind == "dataTable" and other == sn:
                raise Stop(f"{where}: a data table")
            if kind == "array":
                ref = f.get("ref") or f.getparent().get("r")
                if other == sn and range_boundaries(ref)[3] > g.head:
                    raise Stop(f"{where}: an array formula in or under the table")
            try:
                new = _refs(g, text, other, row, sheet_order) if text else text
            except Stop as e:
                raise Stop(f"{where} (={text[:60]}): {e}")
            if kind == "shared":
                shared.setdefault(f.get("si"), []).append((r, f, text, new))
            elif new != text:
                if kind == "array":
                    raise Stop(f"{where}: an array formula over the table's rows")
                change(f, new, sh.part)
        for group in shared.values():
            if any(new != text or (other == sn and g.shift and r > g.end) for r, _f, text, new in group):
                for _r, f, _text, new in group:      # each cell gets its own formula
                    def own(f=f, new=new, part=sh.part):
                        f.text = new
                        for a in ("t", "si", "ref"):
                            f.attrib.pop(a, None)
                        pkg.touch(part)
                    edits.append(own)

        # ── formatting and validation rules ──
        for el in sh.root.iter(sh.q + "conditionalFormatting", sh.q + "dataValidation"):
            sqref = (el.get("sqref") or "").split()
            kinds, moved = set(), []
            for ref in sqref:
                x, a, y, b = range_boundaries(ref)
                a, b = a or 1, b or _LAST_ROW
                x, y = x or 1, y or 16384
                if other != sn:
                    kinds.add("other")
                elif a == 1 and b == _LAST_ROW:
                    kinds.add("other")
                elif a == g.head + 1 and b == g.end:
                    kinds.add("data")
                    b = g.new_end
                elif a > g.end:
                    if not g.shift and a <= g.new_end and not (y < g.left or x > g.right):
                        raise Stop(f"{other}!{ref}: a rule already sits where the new rows go")
                    kinds.add("other")
                    a, b = a + g.shift, b + g.shift
                elif b <= g.head:
                    kinds.add("other")
                else:
                    raise Stop(f"{other}!{ref}: a rule covers part of the table's rows")
                first, last = f"{get_column_letter(x)}{a}", f"{get_column_letter(y)}{b}"
                moved.append(first if first == last else f"{first}:{last}")
            if sqref:
                change(el, " ".join(moved), sh.part, "sqref")
            anchor = range_boundaries(sqref[0])[1] if sqref else None
            for child in el.iter():
                is_value = _local(child) == "cfvo" and child.get("val")
                if _local(child) in ("formula", "formula1", "formula2") or is_value:
                    attr = "val" if is_value else None
                    before = len(edits)
                    move(child, f"{other}!{sqref[0] if sqref else ''} rule", sh.part, other,
                         anchor if kinds == {"data"} else None, attr)
                    if "data" in kinds and len(kinds) > 1 and len(edits) > before:
                        raise Stop(f"{other}!{sqref[0]}: one rule covers the table's rows and other cells")

        # ── the newer extensions (x14 rules, sparklines) and links ──
        for el in sh.root.iter():
            if not isinstance(el.tag, str) or el.tag.startswith(sh.q):
                continue
            if _local(el) == "f" and el.text:
                before = len(edits)
                move(el, f"{other}: an extended rule or sparkline", None, other)
                if len(edits) > before:
                    raise Stop(f"{other}: an extended rule or sparkline (={el.text[:60]}) reads these rows")
            elif _local(el) == "sqref" and other == sn:
                if any((range_boundaries(r)[3] or _LAST_ROW) > g.head for r in (el.text or "").split()):
                    raise Stop(f"{sn}!{el.text}: an extended rule sits on the table's rows")
        for el in sh.root.iter(sh.q + "hyperlink"):
            move(el, f"{other}!{el.get('ref')} link", sh.part, other, attr="location")

    # ── table column formulas, charts, drawings, controls ──
    for other in sheet_order:
        for part in pkg.related(sheet_part[other], "/table") if other in sheet_part else []:
            troot = pkg.xml(part)
            for el in troot.iter():
                if _local(el) == "calculatedColumnFormula":
                    move(el, f"table {troot.get('displayName')} column formula", part, other,
                         g.head + 1 if part == tp else None)
                elif _local(el) == "totalsRowFormula":
                    move(el, f"table {troot.get('displayName')} total", part, other)
    for n in pkg.names:
        if not pkg.has(n) or not n.endswith(".xml"):
            continue
        if re.fullmatch(r"xl/charts/[^/]+\.xml", n):
            for el in pkg.xml(n).iter():
                if _local(el) == "f":
                    move(el, "a chart series", n, "")
        elif re.fullmatch(r"xl/drawings/[^/]+\.xml", n):
            for el in pkg.xml(n).iter():
                if el.get("textlink"):
                    move(el, "a text box linked to a cell", n, "", attr="textlink")
        elif n.startswith("xl/ctrlProps/"):
            for k, v in pkg.xml(n).attrib.items():
                if k.startswith("fmla") and sn.casefold() in v.casefold():
                    raise Stop(f"a form control linked to {v}")
        elif re.fullmatch(r"xl/pivotCache/pivotCacheDefinition[^/]*\.xml", n):
            for el in pkg.xml(n).iter():
                if _local(el) != "worksheetSource" or el.get("sheet") != sn or el.get("name") == table_name:
                    continue
                ref = el.get("ref")
                x, a, y, b = range_boundaries(ref) if ref else (0, 0, 0, 0)
                if ref and a == g.head and b == g.end:        # its header and every data row
                    b = g.new_end
                elif ref and a > g.end and g.shift:
                    a, b = a + g.shift, b + g.shift
                elif not ref or b >= g.head:
                    raise Stop(f"{sn}!{ref or el.get('name')}: a pivot table reads part of this sheet")
                change(el, f"{get_column_letter(x)}{a}:{get_column_letter(y)}{b}", n, "ref")

    # ── defined names ──
    names = wb.find(wq + "definedNames")
    for e in ([] if names is None else names):
        label, text = e.get("name") or "", e.text or ""
        if label in ("_xlnm.Print_Area", "_xlnm._FilterDatabase"):
            def stretch(m):
                a, b = int(m[2]), int(m[4])
                if a <= g.head + 1 and b >= g.end:
                    b = max(b + g.shift if b > g.end else b, g.new_end)
                elif a > g.end:
                    a, b = a + g.shift, b + g.shift
                return f"{m[1]}{a}:{m[3]}{b}"
            if sn.casefold() in text.casefold():
                change(e, re.sub(r"(\$[A-Z]{1,3}\$)(\d+):(\$[A-Z]{1,3}\$)(\d+)", stretch, text), None)
            continue
        move(e, f"the name {label}", None, "")
    return edits
