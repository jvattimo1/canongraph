"""Fill a workbook IN PLACE: the template's zip is copied part by part and only the parts a fill
must change are rewritten (the sheets that receive values, the workbook part, the styles part when
a number format is set, the table parts that grow, the pivot cache definitions, and the Sources
sheet it adds). Drawings, images, pivot tables and records, slicers, themes, macros, custom XML and
printer settings are never read as objects: they are copied byte for byte. So are charts, unless a
table they plot grows (their series ranges follow) or their title holds a {{key}}.

Nothing here types an OOXML namespace URL: each is read from the template's own XML at run time.
The macro part, when there is one, is bytes to this code: never read, changed or run.
"""
from __future__ import annotations

import copy
import posixpath
import re
import zipfile
from typing import Any, Dict, List, Optional, Tuple

from lxml import etree

from openpyxl.utils import column_index_from_string, get_column_letter, range_boundaries

from .fill import CELL_ADDR, F, Book, Report, _xl_value, fmt_number, norm_fields
from . import grid, rows as growth
from .parts import fill_xml
from .structure import TOKEN_RE

_BAD_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")
_COORD = re.compile(r"^([A-Z]+)(\d+)$")
_BUILTIN_FMT = {"General": 0, "0": 1, "0.00": 2, "#,##0": 3, "#,##0.00": 4, "0%": 9, "0.00%": 10,
                "0.00E+00": 11, "# ?/?": 12, "# ??/??": 13, "mm-dd-yy": 14, "d-mmm-yy": 15, "d-mmm": 16,
                "mmm-yy": 17, "h:mm AM/PM": 18, "h:mm:ss AM/PM": 19, "h:mm": 20, "h:mm:ss": 21,
                "m/d/yy h:mm": 22, "@": 49}
_BUILTIN_CODE = {v: k for k, v in _BUILTIN_FMT.items()}
_KEPT_DIRS = ("charts", "drawings", "pivotTables", "pivotCache", "media", "slicers", "slicerCaches")


def _clean(s: str) -> str:
    return _BAD_XML.sub("", s)


def _split(coord: str) -> Tuple[int, int]:
    m = _COORD.match(coord)
    if not m:
        raise ValueError(f"bad cell address {coord!r}")
    return int(m.group(2)), column_index_from_string(m.group(1))


# ── the package ─────────────────────────────────────────────────────────────────────────────

class _Pkg:
    def __init__(self, path: str):
        from ..extract.archive import check_zip_limits
        check_zip_limits(path, "workbook")
        self.zf = zipfile.ZipFile(path)
        self.infos = self.zf.infolist()
        self.names = [i.filename for i in self.infos]
        self.nameset = set(self.names)
        self.trees: Dict[str, Any] = {}
        self.dirty: set = set()
        self.removed: set = set()
        self.added: Dict[str, bytes] = {}

    def close(self) -> None:
        self.zf.close()

    def has(self, name: str) -> bool:
        return name in self.nameset and name not in self.removed

    def raw(self, name: str) -> bytes:
        return self.added[name] if name in self.added else self.zf.read(name)

    def xml(self, name: str):
        if name not in self.trees:
            parser = etree.XMLParser(huge_tree=True, resolve_entities=False, no_network=True)
            self.trees[name] = etree.fromstring(self.raw(name), parser)
        return self.trees[name]

    def touch(self, name: str) -> None:
        self.dirty.add(name)

    def remove(self, name: str) -> None:
        self.removed.add(name)
        self.trees.pop(name, None)
        self.dirty.discard(name)

    def add_xml(self, name: str, root) -> None:
        self.nameset.add(name)
        self.names.append(name)
        self.trees[name] = root
        self.dirty.add(name)

    def rels(self, part: str):
        d, b = posixpath.split(part)
        rp = posixpath.join(d, "_rels", b + ".rels")
        return rp, (self.xml(rp) if self.has(rp) else None)

    def related(self, part: str, type_suffix: str) -> List[str]:
        """Parts the `part` points at by a relationship whose Type ends with `type_suffix`."""
        rp, root = self.rels(part)
        out = []
        if root is None:
            return out
        d = posixpath.dirname(part)
        for r in root:
            if r.get("Type", "").endswith(type_suffix) and r.get("TargetMode") != "External":
                out.append(_resolve(d, r.get("Target", "")))
        return out

    def save(self, out: str) -> List[str]:
        changed: List[str] = []
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
            for info in self.infos:
                n = info.filename
                if n in self.removed:
                    changed.append(n)
                    continue
                if n in self.dirty:
                    data = _ser(self.trees[n])
                    changed.append(n)
                else:
                    data = self.zf.read(n)
                zi = zipfile.ZipInfo(n, info.date_time)
                zi.compress_type = info.compress_type
                zi.external_attr = info.external_attr
                zout.writestr(zi, data)
            for n in self.names[len(self.infos):]:
                if n in self.removed:
                    continue
                data = _ser(self.trees[n]) if n in self.trees else self.added[n]
                zi = zipfile.ZipInfo(n, (2024, 1, 1, 0, 0, 0))
                zi.compress_type = zipfile.ZIP_DEFLATED
                zout.writestr(zi, data)
                changed.append(n)
        return changed


def _ser(root) -> bytes:
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _resolve(base_dir: str, target: str) -> str:
    if target.startswith("/"):
        return posixpath.normpath(target[1:])
    return posixpath.normpath(posixpath.join(base_dir, target))


def _ns(root) -> str:
    return etree.QName(root).namespace or ""


# ── styles ──────────────────────────────────────────────────────────────────────────────────

class _Styles:
    def __init__(self, pkg: _Pkg):
        self.pkg = pkg
        self.root = pkg.xml("xl/styles.xml")
        self.ns = _ns(self.root)
        self.q = "{%s}" % self.ns
        self.xfs = self.root.find(self.q + "cellXfs")
        if self.xfs is None:
            raise ValueError("styles part has no cell formats")
        self.numfmts = self.root.find(self.q + "numFmts")
        self.cache: Dict[Tuple[int, str], int] = {}

    def _code_for_id(self, nid: int) -> Optional[str]:
        if self.numfmts is not None:
            for n in self.numfmts:
                if n.get("numFmtId") == str(nid):
                    return n.get("formatCode")
        return _BUILTIN_CODE.get(nid)

    def code_of(self, s: int) -> Optional[str]:
        try:
            nid = int(self.xfs[s].get("numFmtId", "0"))
        except (IndexError, ValueError):
            return None
        return self._code_for_id(nid)

    def wraps(self, s: int) -> bool:
        try:
            al = self.xfs[s].find(self.q + "alignment")
        except IndexError:
            return False
        return al is not None and al.get("wrapText") in ("1", "true")

    def _fmt_id(self, code: str) -> int:
        if code in _BUILTIN_FMT:
            return _BUILTIN_FMT[code]
        if self.numfmts is None:
            self.numfmts = etree.Element(self.q + "numFmts")
            self.root.insert(0, self.numfmts)
        top = 163
        for n in self.numfmts:
            if n.get("formatCode") == code:
                return int(n.get("numFmtId"))
            top = max(top, int(n.get("numFmtId", "0")))
        e = etree.SubElement(self.numfmts, self.q + "numFmt")
        e.set("numFmtId", str(top + 1))
        e.set("formatCode", code)
        self.numfmts.set("count", str(len(self.numfmts)))
        return top + 1

    def with_format(self, s: int, code: str) -> int:
        """A cell format identical to cell format `s` except for its number format."""
        key = (s, code)
        if key in self.cache:
            return self.cache[key]
        nid = self._fmt_id(code)
        base = self.xfs[s] if s < len(self.xfs) else self.xfs[0]
        if base.get("numFmtId", "0") == str(nid):
            self.cache[key] = s
            return s
        xf = copy.deepcopy(base)
        xf.set("numFmtId", str(nid))
        xf.set("applyNumberFormat", "1")
        self.xfs.append(xf)
        self.xfs.set("count", str(len(self.xfs)))
        self.pkg.touch("xl/styles.xml")
        idx = len(self.xfs) - 1
        self.cache[key] = idx
        return idx


# ── a worksheet ─────────────────────────────────────────────────────────────────────────────

class _Sheet:
    def __init__(self, pkg: _Pkg, name: str, part: str, strings):
        self.pkg, self.name, self.part, self.strings = pkg, name, part, strings
        self.root = pkg.xml(part)
        self.ns = _ns(self.root)
        self.q = "{%s}" % self.ns
        self.data = self.root.find(self.q + "sheetData")
        if self.data is None:
            raise ValueError(f"{part} has no sheetData")
        self.rows: Dict[int, Any] = {}
        self.rowcells: Dict[int, Dict[int, Any]] = {}
        n = 0
        for r in self.data:
            n = int(r.get("r") or n + 1)
            r.set("r", str(n))
            self.rows[n] = r
        self.bounds: Optional[List[int]] = None
        self._cols = None

    def _cells(self, rno: int) -> Dict[int, Any]:
        d = self.rowcells.get(rno)
        if d is None:
            d = {}
            ci = 0
            for c in self.rows[rno]:
                if c.get("r"):
                    ci = _split(c.get("r"))[1]
                else:
                    ci += 1
                    c.set("r", f"{get_column_letter(ci)}{rno}")
                d[ci] = c
            self.rowcells[rno] = d
        return d

    def find(self, rno: int, cno: int):
        if rno not in self.rows:
            return None
        return self._cells(rno).get(cno)

    def get(self, coord: str, create: bool = True):
        rno, cno = _split(coord)
        row = self.rows.get(rno)
        if row is None:
            if not create:
                return None
            row = etree.Element(self.q + "row")
            row.set("r", str(rno))
            later = [k for k in self.rows if k > rno]
            if later:
                self.data.insert(self.data.index(self.rows[min(later)]), row)
            else:
                self.data.append(row)
            self.rows[rno] = row
            self.rowcells[rno] = {}
        cells = self._cells(rno)
        c = cells.get(cno)
        if c is None and create:
            c = etree.Element(self.q + "c")
            c.set("r", f"{get_column_letter(cno)}{rno}")
            later = [k for k in cells if k > cno]
            if later:
                row.insert(row.index(cells[min(later)]), c)
            else:
                row.append(c)
            cells[cno] = c
            if "spans" in row.attrib:
                del row.attrib["spans"]
        if c is not None and create:
            self._grow(rno, cno)
        return c

    def _grow(self, r: int, c: int) -> None:
        if self.bounds is None:
            self.bounds = [r, c, r, c]
        else:
            b = self.bounds
            b[0], b[1], b[2], b[3] = min(b[0], r), min(b[1], c), max(b[2], r), max(b[3], c)

    def text_of(self, c) -> Optional[str]:
        t = c.get("t")
        if t == "inlineStr":
            is_ = c.find(self.q + "is")
            return None if is_ is None else "".join(x.text or "" for x in is_.iter(self.q + "t"))
        if t == "s":
            v = c.find(self.q + "v")
            if v is None or v.text is None:
                return None
            return self.strings()[int(v.text)]
        if t in ("str", "e", "b"):
            return None
        v = c.find(self.q + "v")
        return None if v is None else v.text

    def covered_by(self, coord: str) -> Optional[str]:
        """The cell that shows in place of `coord`, when `coord` is hidden inside merged cells."""
        rno, cno = _split(coord)
        for m in self.root.iter(self.q + "mergeCell"):
            a, b, c, d = range_boundaries(m.get("ref"))
            if a <= cno <= c and b <= rno <= d and (cno, rno) != (a, b):
                return f"{get_column_letter(a)}{b}"
        return None

    def has_formula(self, c) -> bool:
        return c.find(self.q + "f") is not None

    def shared_by_others(self, c) -> bool:
        """The cell's formula is one that other cells rest on: the first cell of a shared formula, an
        array formula over several cells, or a data table (each carries the range it serves). Taking
        it away would leave those cells pointing at nothing, and Excel would then repair the file."""
        f = c.find(self.q + "f")
        return f is not None and ":" in (f.get("ref") or "")

    def is_empty(self, c) -> bool:
        return c is None or all(ch.tag == self.q + "extLst" for ch in c) or (
            c.find(self.q + "v") is None and c.find(self.q + "is") is None and c.find(self.q + "f") is None)

    def clear(self, c) -> bool:
        """Remove what a cell holds, keeping its address and style. True when it held a formula."""
        had_f = False
        for ch in list(c):
            if ch.tag == self.q + "f":
                had_f = True
            c.remove(ch)
        for a in ("t", "cm", "vm"):
            if a in c.attrib:
                del c.attrib[a]
        return had_f

    def write(self, c, value: Any) -> bool:
        """Put `value` into cell element `c`. True when a formula was removed."""
        had_f = self.clear(c)
        if value is None:
            return had_f
        if isinstance(value, bool):
            c.set("t", "b")
            etree.SubElement(c, self.q + "v").text = "1" if value else "0"
        elif isinstance(value, (int, float)) and (isinstance(value, int) or value == value and abs(value) != float("inf")):
            etree.SubElement(c, self.q + "v").text = str(value) if isinstance(value, int) else repr(value)
        else:
            s = _clean(str(value))
            if s.startswith("=") and len(s) > 1:
                etree.SubElement(c, self.q + "f").text = s[1:]
            else:
                c.set("t", "inlineStr")
                t = etree.SubElement(etree.SubElement(c, self.q + "is"), self.q + "t")
                t.text = s
                t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        return had_f

    def width(self, cno: int) -> float:
        if self._cols is None:
            self._cols = []
            cols = self.root.find(self.q + "cols")
            if cols is not None:
                for col in cols:
                    try:
                        self._cols.append((int(col.get("min")), int(col.get("max")), float(col.get("width"))))
                    except (TypeError, ValueError):
                        pass
        for lo, hi, w in self._cols:
            if lo <= cno <= hi:
                return w or 13.0
        return 13.0            # what the openpyxl path assumes for a column with no width

    def update_dimension(self) -> None:
        dim = self.root.find(self.q + "dimension")
        if dim is None or self.bounds is None:
            return
        try:
            c1, r1, c2, r2 = range_boundaries(dim.get("ref"))
        except Exception:  # noqa: BLE001
            return
        b = self.bounds
        r1, c1, r2, c2 = min(r1, b[0]), min(c1, b[1]), max(r2, b[2]), max(c2, b[3])
        a = f"{get_column_letter(c1)}{r1}"
        z = f"{get_column_letter(c2)}{r2}"
        dim.set("ref", a if a == z else f"{a}:{z}")


# ── the fill ────────────────────────────────────────────────────────────────────────────────

def fill_xlsx_inplace(path: str, out: str, spec: Dict[str, Any], book: Book, rep: Report) -> List[str]:
    """Fill `path` into `out` without a round trip through a spreadsheet library. Returns the names of
    the package parts that were changed, added or removed (everything else is byte-identical)."""
    pkg = _Pkg(path)
    try:
        changed = _run(pkg, out, spec, book, rep)
    finally:
        pkg.close()
    return changed


def _run(pkg: _Pkg, out: str, spec, book: Book, rep: Report) -> List[str]:
    wbp = "xl/workbook.xml"
    # the main part of the package: the target of the officeDocument relationship
    root_rels = pkg.xml("_rels/.rels")
    for r in root_rels:
        if r.get("Type", "").endswith("/officeDocument"):
            wbp = _resolve("", r.get("Target"))
    wb = pkg.xml(wbp)
    wns = _ns(wb)
    wq = "{%s}" % wns
    wbdir = posixpath.dirname(wbp)
    wrp, wrels = pkg.rels(wbp)
    if wrels is None:
        raise ValueError("workbook has no relationships part")
    rid_target = {r.get("Id"): r for r in wrels}
    rattr = None
    sheets_el = wb.find(wq + "sheets")
    if sheets_el is None:
        raise ValueError("workbook has no sheets")
    for el in sheets_el:
        for k in el.attrib:
            if k.startswith("{") and k.endswith("}id"):
                rattr = k
    sheet_part: Dict[str, str] = {}
    sheet_order: List[str] = []
    for el in sheets_el:
        rel = rid_target.get(el.get(rattr)) if rattr else None
        if rel is None:
            continue
        sheet_order.append(el.get("name"))
        if rel.get("Type", "").endswith("/worksheet"):
            sheet_part[el.get("name")] = _resolve(wbdir, rel.get("Target"))

    macros = pkg.has("xl/vbaProject.bin") or any(n.endswith("vbaProject.bin") for n in pkg.names)
    if macros:
        if not out.lower().endswith(".xlsm"):
            raise ValueError("this template has macros: its output must be an .xlsm file")
        rep.warnings.append("the template has macros: they are kept in the output as they are "
                            "(CanonGraph never runs them)")

    # shared strings, read only when a cell needs one
    sst_cache: List[Optional[List[str]]] = [None]

    def strings() -> List[str]:
        if sst_cache[0] is None:
            lst: List[str] = []
            for p in pkg.related(wbp, "/sharedStrings"):
                if pkg.has(p):
                    sroot = pkg.xml(p)
                    sq = "{%s}" % _ns(sroot)
                    for si in sroot.findall(sq + "si"):
                        lst.append("".join(t.text or "" for t in si.iter(sq + "t")
                                           if t.getparent().tag != sq + "rPh"))
            sst_cache[0] = lst
        return sst_cache[0]

    sheets: Dict[str, _Sheet] = {}

    def sheet(name: str) -> _Sheet:
        if name not in sheets:
            sheets[name] = _Sheet(pkg, name, sheet_part[name], strings)
        return sheets[name]

    styles_cache: List[Optional[_Styles]] = [None]

    def styles() -> _Styles:
        if styles_cache[0] is None:
            styles_cache[0] = _Styles(pkg)
        return styles_cache[0]

    names_cache: List[Optional[Dict[str, str]]] = [None]

    def defined(key: str) -> Optional[str]:
        if names_cache[0] is None:
            d: Dict[str, str] = {}
            dn = wb.find(wq + "definedNames")
            if dn is not None:
                for e in dn:
                    if e.get("localSheetId") is None and e.get("name") not in d:
                        d[e.get("name")] = (e.text or "").strip()
            names_cache[0] = d
        return names_cache[0].get(key)

    def resolve_ref(key: str) -> Optional[Tuple[str, str]]:
        m = CELL_ADDR.match(key)
        if not m:
            txt = defined(key)
            if txt is None:
                return None
            m = CELL_ADDR.match(txt.replace("$", ""))
            if not m:
                return None
        name = m.group(1) or m.group(2)
        a = f"{m.group(3)}{m.group(4)}" + (f":{m.group(5)}{m.group(6)}" if m.group(5) else "")
        return (name, a) if name in sheet_part else None

    tables_cache: List[Optional[List[Tuple[str, str, Any]]]] = [None]

    def find_table(name: str):
        if tables_cache[0] is None:
            lst = []
            for sn, sp in sheet_part.items():
                for tp in pkg.related(sp, "/table"):
                    if pkg.has(tp):
                        lst.append((sn, tp, pkg.xml(tp)))
            tables_cache[0] = lst
        for sn, tp, troot in tables_cache[0]:
            if troot.get("name") == name or troot.get("displayName") == name:
                return sn, tp, troot
        return None

    pr = wb.find(wq + "workbookPr")
    date1904 = pr is not None and pr.get("date1904") in ("1", "true")

    def code_of(c) -> Optional[str]:
        return styles().code_of(int(c.get("s", "0"))) if pkg.has("xl/styles.xml") else None

    def is_number(sh, c) -> bool:
        return c is not None and c.get("t") in (None, "n") and c.find(sh.q + "v") is not None \
            and not sh.has_formula(c)

    def typed(sh, c, v: Any, numeric: bool, points: Optional[bool] = None) -> Any:
        """`v` as this cell should hold it: an ISO date in a date cell, "398,000" among numbers."""
        if not isinstance(v, str) or v.startswith("="):
            return v
        code = code_of(c)
        if grid.is_date_format(code):
            d = grid.iso_date(v)
            if d is not None:
                return grid.serial(d, date1904)
        if numeric or grid.is_number_format(code):
            n = grid.number_of(v)
            if n is not None:
                # "4.2%" is 0.042 in a percent cell, and stays 4.2 where the column counts in points
                if "%" in v and not grid.is_percent_format(code):
                    held = c.findtext(sh.q + "v") if is_number(sh, c) else None
                    if "%" in (code or "") or (points if points is not None else abs(float(held or 0)) > 1):
                        n = round(n * 100, 10)
                return n
            if v.strip().lower() not in _BLANKS:
                rep.problem(f"{sh.name}!{c.get('r')} is text in a column of numbers (\u201c{v[:30]}\u201d): "
                            "sums will skip it; send a number")
        return v

    fields = norm_fields(spec)
    used: set = set()
    cell_use: Dict[int, List[Any]] = {}
    touched: List[Tuple[_Sheet, Any, Any]] = []
    drop_chain = [False]

    def record(nums: List[int], where: Any) -> None:
        for n in nums:
            lst = cell_use.setdefault(n, [])
            if where not in lst:
                lst.append(where)

    def set_format(sh: _Sheet, c, code: str) -> None:
        st = styles()
        c.set("s", str(st.with_format(int(c.get("s", "0")), code)))

    def put_value(sh: _Sheet, c, value: Any) -> bool:
        first = None if value in (None, "") else sh.covered_by(c.get("r"))
        if first:
            rep.problem(f"{sh.name}!{c.get('r')} is hidden inside merged cells, so nothing was written; "
                        f"send it to {sh.name}!{first} instead")
            return False
        if sh.shared_by_others(c):
            rep.warnings.append(f"{sh.name}!{c.get('r')} holds a formula that other cells share; "
                                "not overwritten; send the value to an input cell instead")
            return False
        pkg.touch(sh.part)
        if sh.write(c, value):
            drop_chain[0] = True
        return True

    filling = []                                     # (name, sheet, bounds) of each table being filled
    for key, f in fields.items():
        hit = find_table(key[6:]) if key.startswith("table:") and f.rows is not None else None
        if hit:
            c1, r1, c2, r2 = range_boundaries(hit[2].get("ref"))
            filling.append((key[6:], hit[0], (c1, r1, c2, r2 - int(hit[2].get("totalsRowCount") or 0))))

    # cells and ranges go in first, while they are still where they were named; tables, which move
    # rows, go last
    for key, f in sorted(fields.items(), key=lambda kv: kv[0].startswith("table:")):
        tm = re.fullmatch(r"table:(.+)", key)
        if tm:
            hit = find_table(tm.group(1))
            if hit is None or f.rows is None:
                continue
            sn, tp, troot = hit
            sh = sheet(sn)
            last_row = _fill_table(pkg, wb, wq, sheet, sheet_order, sheet_part, sn, tp, troot, tm.group(1),
                                   f.rows, typed, is_number, put_value, touched, record, book, rep, drop_chain,
                                   code_of)
            c1, r1, c2, r2 = range_boundaries(troot.get("ref"))
            new_end = last_row
            used.add(key)
            rep.mark(key)
            n = book.add(f.cites)
            record(n, (sh, sh.get(f"{get_column_letter(c1)}{r1 + 1}"),
                       sh.get(f"{get_column_letter(c2)}{max(new_end, r1 + 1)}")))
            if not f.cites:
                rep.uncited.append(key)
            continue
        ref = resolve_ref(key)
        if ref is None:
            continue
        sn, a = ref
        c1, r1, c2, r2 = range_boundaries(a)
        inside = next((n for n, tsn, (x1, y1, x2, y2) in filling
                       if tsn == sn and c1 <= x2 and c2 >= x1 and r1 <= y2 and r2 >= y1), None)
        if inside is not None:
            used.add(key)
            rep.problem(f"{key} lies inside table {inside}, which is also being filled, so it was NOT written: "
                        f"put the value in that table's rows, or do not send table:{inside}")
            continue
        sh = sheet(sn)
        if ":" in a:
            if f.rows is None:
                continue
            high, wide = r2 - r1 + 1, c2 - c1 + 1
            rows = [list(row) if isinstance(row, (list, tuple)) else [row] for row in f.rows]
            under = _totals_by_itself(sh, (r2 + 1, r2 + 2), range(c1, c2 + 1))
            rows = _without_totals(rows, {}, under, f"range {key}", rep)
            if len(rows) > high:
                rep.overflow.append(f"range {key}: only {high} of {len(rows)} rows fit and the other "
                                    f"{len(rows) - high} were NOT written: send at most {high} rows, or make "
                                    "the range longer in the template")
            if any(len(row) > wide for row in rows):
                rep.problem(f"range {key} is {wide} column(s) wide: the extra values were NOT written; send "
                            f"{wide} per row")
            for i in range(high):
                row = rows[i] if i < len(rows) else []
                for j in range(wide):
                    v = row[j] if j < len(row) else None
                    cell = sh.get(f"{get_column_letter(c1 + j)}{r1 + i}")
                    if sh.has_formula(cell):
                        if v is not None:
                            rep.problem(f"{sn}!{cell.get('r')} computes itself, so the value sent for it was "
                                        "NOT written; send null there")
                        continue
                    cites = []
                    if isinstance(v, dict):
                        cv = F(v)
                        cites, v = book.add(cv.cites), _xl_value(cv)
                        book.figures(cv.scalar(), cv.cites)
                    if v is None:
                        if not sh.is_empty(cell):
                            sh.clear(cell)
                            pkg.touch(sh.part)
                        continue
                    v = typed(sh, cell, v, is_number(sh, cell))
                    if not put_value(sh, cell, v):
                        continue
                    record(cites, (sh, cell, cell))
                    touched.append((sh, cell, v))
            if rows:
                last = sh.get(f"{get_column_letter(c2)}{r1 + min(len(rows), high) - 1}")
                record(book.add(f.cites), (sh, sh.get(f"{get_column_letter(c1)}{r1}"), last))
        else:
            cell = sh.get(a)
            if sh.has_formula(cell) and not f.overwrite:
                rep.warnings.append(f"{sn}!{a} holds a formula; not overwritten "
                                    "(pass overwrite_formula: true to replace it)")
                continue
            v = typed(sh, cell, _xl_value(f), is_number(sh, cell))
            if not put_value(sh, cell, v):
                continue
            if f.fmt and f.value is not None:
                set_format(sh, cell, f.fmt)
            touched.append((sh, cell, v))
            record(book.add(f.cites), (sh, cell, cell))
            book.figures(f.scalar(), f.cites)
        used.add(key)
        rep.mark(key)
        if not f.cites:
            rep.uncited.append(key)

    # {{token}} cells: found through the shared strings a cell points at, or inline text
    tok_idx = {i for i, s in enumerate(strings()) if "{{" in s} if _has_sst(pkg, wbp) else set()
    for sn in sheet_order:
        if sn not in sheet_part:
            continue
        sp = sheet_part[sn]
        if not tok_idx and b"{{" not in pkg.raw(sp):
            continue
        sh = sheet(sn)
        for rno in sorted(sh.rows):
            for cno, c in list(sh._cells(rno).items()):
                if c.get("t") not in ("s", "inlineStr") or sh.has_formula(c):
                    continue
                txt = sh.text_of(c)
                if not txt or "{{" not in txt:
                    continue
                whole = TOKEN_RE.fullmatch(txt.strip())
                where = f"{sn}!{c.get('r')}"
                if whole and whole.group(1).strip() in fields:
                    k = whole.group(1).strip()
                    f = fields[k]
                    nums = book.add(f.cites)
                    if f.rows is None:
                        book.figures(f.scalar(), f.cites)
                    v = typed(sh, c, _xl_value(f), False) if f.rows is None else txt
                    put_value(sh, c, v)
                    pkg.touch(sh.part)
                    if f.fmt and f.value is not None:
                        set_format(sh, c, f.fmt)
                    record(nums, (sh, c, c))
                    used.add(k)
                    rep.mark(k)
                    touched.append((sh, c, v))
                    if not f.cites:
                        rep.uncited.append(k)
                else:
                    def fn(k, where=(sh, c, c)):
                        f2 = fields.get(k)
                        if f2 is None:
                            return None
                        used.add(k)
                        rep.mark(k)
                        record(book.add(f2.cites), where)
                        book.figures(f2.scalar(), f2.cites)
                        if not f2.cites:
                            rep.uncited.append(k)
                        return f2.scalar()
                    new = TOKEN_RE.sub(lambda m: (lambda r: m.group(0) if r is None else r)(fn(m.group(1).strip())), txt)
                    if new != txt:
                        put_value(sh, c, new)
                        pkg.touch(sh.part)
                    touched.append((sh, c, new))
    _fill_other_text(pkg, sheet, sheet_order, sheet_part, fields, used, rep, book, record)
    _name_columns(pkg, sheet, sheet_part, touched)
    for key in fields:
        if key not in used:
            rep.unused_keys.append(key)
    _left(pkg, sheet, sheet_order, sheet_part, styles, find_table, used, touched, rep)

    for n, uses in cell_use.items():                    # addresses as they are now
        said = []
        for w in uses:
            if not isinstance(w, str):
                sh, first, last = w
                w = f"{sh.name}!{first.get('r')}" + ("" if first is last else f":{last.get('r')}")
            if w not in said:
                said.append(w)
        cell_use[n] = said
    # a Sources sheet
    if book.items and spec.get("sources_section", True):
        _add_sources(pkg, wb, wbp, wrp, wrels, wq, book, cell_use, sheet_part)
        rep.notes.append("sources are listed on the Sources sheet by cell (this fill adds no cell comments)")

    # overflow: text wider than its column, or a number too wide to show
    st = styles_cache[0]
    for sh, c, v in touched:
        rno, cno = _split(c.get("r"))
        w = sh.width(cno)
        s_idx = int(c.get("s", "0"))
        if isinstance(v, str) and not v.startswith("="):
            nxt = sh.find(rno, cno + 1)
            wraps = (st or (styles() if pkg.has("xl/styles.xml") else None))
            wrap = wraps.wraps(s_idx) if wraps is not None else False
            if len(v) > w * 1.15 and not sh.is_empty(nxt) and not wrap:
                rep.overflow.append(f"{sh.name}!{c.get('r')}: {len(v)} characters in a column about {w:.0f} wide, "
                                    "next cell is occupied (text will be cut off)")
        elif isinstance(v, (int, float)):
            sty = styles() if pkg.has("xl/styles.xml") else None
            code = sty.code_of(s_idx) if sty is not None else None
            if len(fmt_number(v, code if code and code != "General" else None)) > w + 2:
                rep.overflow.append(f"{sh.name}!{c.get('r')}: the number may show as #### in a column {w:.0f} wide")

    for sh in sheets.values():
        sh.update_dimension()

    # fresh numbers when the file is opened: full calculation, and every pivot cache refreshes
    _full_calc(wb, wq)
    pkg.touch(wbp)
    pivots = 0
    for n in pkg.names:
        if re.fullmatch(r"xl/pivotCache/pivotCacheDefinition[^/]*\.xml", n) and pkg.has(n):
            proot = pkg.xml(n)
            pivots += 1
            # only a cache fed from a sheet of this workbook: one fed from a connection, another
            # file or a data model would make Excel ask for that source when the file is opened
            src = proot.find("{%s}cacheSource" % _ns(proot))
            local = src is not None and src.get("type") == "worksheet" and src.get("connectionId") is None \
                and not any(k.endswith("}id") for ws in src for k in ws.attrib)
            if local and proot.get("refreshOnLoad") != "1":
                proot.set("refreshOnLoad", "1")
                pkg.touch(n)
    if drop_chain[0]:
        _drop_calc_chain(pkg, wbp, wrels, wrp)
    # the workbook part is only rewritten when it changed
    kept = sorted({n.split("/")[1] for n in pkg.names if n.startswith("xl/") and n.count("/") >= 2
                   and n.split("/")[1] in _KEPT_DIRS})
    if pivots or any(k in ("charts", "pivotTables", "slicers") for k in kept):
        rep.notes.append("charts and pivot tables are kept as they are; Excel refreshes them when the file is "
                         "opened, but other viewers show the numbers saved in the template until then")
    changed = pkg.save(out)
    _evaluate(out, rep)
    rep.notes.append("formulas recalculate when the file is opened in Excel (calculation on load is set)")
    return changed


def _fill_other_text(pkg, sheet, sheet_order, sheet_part, fields, used, rep, book, record) -> None:
    """{{key}} in page headers and footers, text boxes and chart titles."""
    def resolver(where, amp=False):
        def fn(k):
            f = fields.get(k)
            if f is None:
                return None
            used.add(k)
            rep.mark(k)
            record(book.add(f.cites), where)
            book.figures(f.scalar(), f.cites)
            if not f.cites:
                rep.uncited.append(k)
            text = f.scalar()
            return text.replace("&", "&&") if amp else text      # "&" starts a header code
        return fn

    for sn in sheet_order:
        if sn not in sheet_part:
            continue
        if b"{{" in pkg.raw(sheet_part[sn]):
            sh = sheet(sn)
            hf = sh.root.find(sh.q + "headerFooter")
            for el in ([] if hf is None else list(hf)):
                fn = resolver(f"{sn} header/footer", amp=True)
                new = TOKEN_RE.sub(lambda m: (lambda r: m.group(0) if r is None else r)(fn(m.group(1).strip())),
                                   el.text or "")
                if new != (el.text or ""):
                    el.text = new
                    pkg.touch(sh.part)
        for drawing in pkg.related(sheet_part[sn], "/drawing"):
            for part in [drawing] + pkg.related(drawing, "/chart"):
                if pkg.has(part) and b"{{" in pkg.raw(part) and fill_xml(pkg.xml(part), resolver(sn)):
                    pkg.touch(part)


def _name_columns(pkg, sheet, sheet_part, touched) -> None:
    """A table's column is named after its header cell; a filled header renames it, or Excel repairs
    the file."""
    done = {(sh.name, c.get("r")) for sh, c, _v in touched}
    for sn, part in sheet_part.items():
        for tp in pkg.related(part, "/table"):
            troot = pkg.xml(tp)
            c1, r1, _c2, _r2 = range_boundaries(troot.get("ref"))
            columns = [e for e in troot.iter() if e.tag == "{%s}tableColumn" % _ns(troot)]
            for i, col in enumerate(columns):
                coord = f"{get_column_letter(c1 + i)}{r1}"
                if (sn, coord) not in done:
                    continue
                sh = sheet(sn)
                text = sh.text_of(sh.get(coord, create=False)) or col.get("name")
                others, name, n = {e.get("name", "").casefold() for e in columns if e is not col}, text, 2
                while name.casefold() in others:
                    name, n = f"{text}{n}", n + 1
                if name != col.get("name"):
                    col.set("name", name)
                    pkg.touch(tp)


def _left(pkg, sheet, sheet_order, sheet_part, styles, find_table, used, touched, rep) -> None:
    """What of the template's own content is still there: charts, tables and input cells not set."""
    charts = sum(1 for n in pkg.names if re.fullmatch(r"xl/charts/chart[^/]*\.xml", n))
    if charts:
        rep.left.append(f"{charts} chart(s): not edited; they redraw from their cells when Excel opens the file")
    done = {(sh.name, c.get("r")) for sh, c, _v in touched}
    for sn in sheet_order:
        if sn not in sheet_part:
            continue
        inside = set()
        for tp in pkg.related(sheet_part[sn], "/table"):
            troot = pkg.xml(tp)
            name = troot.get("displayName") or troot.get("name")
            c1, r1, c2, r2 = range_boundaries(troot.get("ref"))
            cells = {f"{get_column_letter(c)}{r}" for r in range(r1, r2 + 1) for c in range(c1, c2 + 1)}
            inside |= cells
            if f"table:{name}" not in used and f"table:{troot.get('name')}" not in used \
                    and not any((sn, a) in done for a in cells):
                rep.left.append(f"table {name} on {sn}: not filled")
        sh = sheet(sn)
        unset = []
        for rno in sorted(sh.rows):
            for _cno, c in sorted(sh._cells(rno).items()):
                if c.get("t") in (None, "n") and not sh.has_formula(c) and c.find(sh.q + "v") is not None \
                        and c.get("r") not in inside and (sn, c.get("r")) not in done:
                    v = c.find(sh.q + 'v').text
                    code = styles().code_of(int(c.get("s", "0"))) if pkg.has("xl/styles.xml") else None
                    unset.append(f"{c.get('r')}={grid.from_serial(float(v)) if grid.is_date_format(code) else v}")
        if unset:
            rep.left.append(f"inputs not set on {sn}: " + ", ".join(unset[:8])
                            + (f" and {len(unset) - 8} more" if len(unset) > 8 else ""))


_BLANKS = {"", "-", "\u2013", "\u2014", "n/a", "na", "n.a.", "nm", "n.m.", "tbc", "tbd", "nil"}
_TOTAL = re.compile(r"\s*(grand\s+total|sub-?total|total)\b", re.I)
# a label that says nothing but "this row adds the others up" ("Total Rewards Ltd" is a vendor)
_TOTAL_ROW = re.compile(r"\s*(?:grand\s+|sub-?)?totals?(?:\s*(?:[:(\u2013-].*|cost|spend|amount|fees?|annual))?\s*", re.I)


_SUMS = re.compile(r"(?<![A-Za-z0-9_.])(?:SUM|SUBTOTAL)\s*\(", re.I)
# what reads as a total in a row that was sent: "Total", "Total USD", "Total of above", "EMEA total" ...
_TOTAL_LIKE = re.compile(
    r"\s*(?:(?:grand|overall|sub)[\s-]*)?totals?(?:\s*[:(\u2013-].*|(?:\s+(?:usd|eur|gbp|chf|of\b.*|all\b.*|above|"
    r"costs?|spend|amount|fees?|annual|vendors?|rows?|value|price|(?:fy\s*)?\d{2,4}\w?))*)\s*"
    r"|.*\b(?:grand|overall)\s+total\b.*|.*\s(?:sub-?)?totals?\s*:?\s*", re.I)
_SUM_ALL = re.compile(r"\s*(?:sum|all)\s*:?\s*", re.I)
_BARE_TOTAL = re.compile(r"\s*(?:total|sum|all)\s*", re.I)    # also a vendor's name, between others


def _formula_of(sh: _Sheet, c) -> Optional[str]:
    """The formula a cell holds, as written for that cell (a shared formula's follower translated)."""
    from openpyxl.formula.translate import Translator
    f = None if c is None else c.find(sh.q + "f")
    if f is None:
        return None
    if f.text:
        return None if f.get("t") == "array" else f.text
    si = f.get("si")
    for other in sh.data.iter(sh.q + "f"):
        if other.get("si") == si and other.text:
            return Translator("=" + other.text, origin=other.getparent().get("r")).translate_formula(c.get("r"))[1:]
    return None


def _move_rows(sh: _Sheet, at: int, shift: int) -> None:
    """Insert `shift` empty rows before row `at`: every row from there down moves, cells and all."""
    for rno in sorted((r for r in sh.rows if r >= at), reverse=True):
        row = sh.rows.pop(rno)
        row.set("r", str(rno + shift))
        for c in row:
            if c.get("r"):
                c.set("r", f"{get_column_letter(_split(c.get('r'))[1])}{rno + shift}")
        sh.rows[rno + shift] = row
    sh.rowcells = {}
    if sh.bounds is None:
        sh.bounds = [at, 1, max(sh.rows, default=at), 1]
    sh.bounds[2] = max([sh.bounds[2]] + list(sh.rows))


def _norm_head(s: Any) -> str:
    return " ".join(str(s).split()).casefold()


def _totals_by_itself(sh: _Sheet, rows, cols) -> bool:
    """A SUM or SUBTOTAL in one of these rows: an AVERAGE or a count under the table is not a total."""
    return any(_SUMS.search(_formula_of(sh, sh.find(r, c)) or "") for r in rows for c in cols)


def _without_totals(rows: List[Any], heads: Dict[str, int], totalled: bool, where: str, rep: Report) -> List[Any]:
    """A total sent with the rows, where the template adds up by itself, would be counted twice. It is
    told by its figures as well as its label: only the last row is ever left out, and only when its
    figures are the sum of the rows above it. Any other row that reads like a total is reported."""
    read = []                                        # per row: figures by column, text, formulas?
    for row in rows:
        pairs = [(heads.get(_norm_head(k), k), v) for k, v in row.items()] if isinstance(row, dict) \
            else list(enumerate(row))
        nums, text, formula = {}, [], False
        for j, v in sorted(pairs, key=lambda p: p[0] if isinstance(p[0], int) else len(heads)):
            v = v.get("value") if isinstance(v, dict) else v
            if isinstance(v, str) and v.startswith("="):
                formula = True
                continue
            n = v if isinstance(v, (int, float)) and not isinstance(v, bool) \
                else grid.number_of(v) if isinstance(v, str) else None
            if n is not None:
                nums[j] = float(n)
            elif isinstance(v, str) and v.strip():
                text.append(v)
        read.append((nums, text, formula))

    def adds_up(i: int, start: int = 0) -> bool:
        nums = read[i][0]
        if not nums or i <= start:
            return False
        for j, n in nums.items():
            above = [r[0][j] for r in read[start:i] if j in r[0]]
            if not above or abs(sum(above) - n) > 1e-6 * max(1.0, abs(n)):
                return False
        return True

    out, since = [], 0
    for i, row in enumerate(rows):
        nums, text, formula = read[i]
        label = next((t for t in text if _TOTAL_LIKE.fullmatch(t)), None)
        if label is None and text and _SUM_ALL.fullmatch(text[0]):
            label = text[0]
        name = f"\u201c{label or (text[0] if text else 'no label')}\u201d"
        summed = adds_up(i) or (since > 0 and adds_up(i, since))
        if label is not None:
            since = i + 1
        if i == len(rows) - 1:
            # without a total's name, one like figure above or a row of zeros proves nothing
            blank = not text and i > 0 and all(r[1] for r in read[:i])    # every other row is named
            if adds_up(i) and totalled and (label is not None or blank or (i > 1 and any(nums.values()))):
                said = (f"{where}: the last row sent ({name}) was left out, because its figures are the total of "
                        "the rows above and the template works out its own total")
                if label is not None or blank:
                    rep.notes.append(said)
                else:                                # it may be a real row whose figures happen to add up
                    rep.problem(said + "; if it is a real row, send it again anywhere but last")
                continue
            if label is not None and (nums or formula):
                if not totalled:
                    rep.problem(f"{where}: a total row ({name}) was sent and the template has no SUM total, so "
                                "it was written as typed and nothing checks it; leave it out, or add a SUM row "
                                "to the template")
                else:
                    rep.problem(f"{where}: the row {name} reads like a total but its figures are not the sum "
                                "of the rows above, so it was written as a row and the template's total counts "
                                "it; leave it out, or rename it if it is not a total")
        elif label is not None and (nums or formula) \
                and (summed or not _BARE_TOTAL.fullmatch(label)):
            rep.problem(f"{where}: the row {name} among the others reads like a total; it was written as a "
                        "row, so the template's total counts it: send only the rows themselves")
        out.append(row)
    return out


def _fill_table(pkg, wb, wq, sheet, sheet_order, sheet_part, sn, tp, troot, name, rows, typed, is_number,
                put_value, touched, record, book, rep, drop_chain, code_of) -> int:
    """Write `rows` into a table. A longer list moves what is under the table down (or is cut, saying
    how many fit); a shorter one empties the sample rows left over. Returns the last data row."""
    sh = sheet(sn)
    c1, r1, c2, r2 = range_boundaries(troot.get("ref"))
    cols = range(c1, c2 + 1)

    def at_cell(r, c):
        return sh.find(r, c)

    def has_formula(r) -> bool:
        return any(at_cell(r, c) is not None and sh.has_formula(at_cell(r, c)) for c in cols)

    def label(r) -> str:
        c = at_cell(r, c1)
        return str((sh.text_of(c) if c is not None else None) or "")

    hdr = [str((sh.text_of(at_cell(r1, c)) if at_cell(r1, c) is not None else None) or "") for c in cols]
    totals = int(troot.get("totalsRowCount") or 0)
    end = r2 - totals
    while end > r1 + 1 and _TOTAL.match(label(end)) and has_formula(end):
        totals, end = totals + 1, end - 1
    numeric = {c: any(is_number(sh, at_cell(r, c)) for r in range(r1 + 1, end + 1)) for c in cols}
    # a column of numbers that reach past 1 holds percent as points (4.2), not as a fraction (0.042)
    points = {c: any(is_number(sh, at_cell(r, c)) and abs(float(at_cell(r, c).findtext(sh.q + "v"))) > 1
                     for r in range(r1 + 1, end + 1)) for c in cols}

    heads = {_norm_head(h): j for j, h in enumerate(hdr)}
    twice = {_norm_head(h) for j, h in enumerate(hdr) if heads[_norm_head(h)] != j}
    rows = [row if isinstance(row, (dict, list, tuple)) else [row] for row in rows]
    totalled = _totals_by_itself(sh, [*range(end + 1, r2 + 1), r2 + 1, r2 + 2], cols)
    rows = _without_totals(rows, heads, totalled, f"table {name}", rep)
    for r in (r2 + 1, r2 + 2):                      # a total typed as a number does not follow its rows
        if _TOTAL_ROW.fullmatch(label(r)) and any(is_number(sh, at_cell(r, c)) for c in cols):
            rep.problem(f"table {name}: the total under it (row {r}) is a typed number, not a formula, so it "
                        "was not recalculated; replace it with a SUM in the template")
    extra = len(rows) - (end - r1)
    new_end = end
    if extra > 0:
        gap = 0
        while not totals and gap < extra and all(at_cell(r2 + 1 + gap, c) is None
                                                  or sh.is_empty(at_cell(r2 + 1 + gap, c)) for c in cols):
            gap += 1
        shift = extra if gap < extra else 0
        try:
            edits = growth.plan(pkg, wb, wq, sheet, sheet_order, sheet_part, tp, name,
                                growth.Grow(sn, r1, end, r1 + len(rows), c1, c2, shift))
        except growth.Stop as e:
            fit = end - r1
            rep.overflow.append(f"table {name}: only {fit} of {len(rows)} rows fit; adding more would leave a "
                                f"wrong figure behind, stopped by {e}. The other {len(rows) - fit} were NOT "
                                f"written: send at most {fit} rows, or " + (
                                    "change that formula to a plain SUM-style one over the whole of the table's "
                                    f"data rows ({r1 + 1} to {end})" if "(=" in str(e)
                                    else "move or remove that in the template"))
            rows = rows[:fit]
        else:
            if shift:
                _move_rows(sh, end + 1, shift)
                drop_chain[0] = True
                pkg.touch(sh.part)
            for edit in edits:
                edit()
            new_end = r1 + len(rows)
    # what each new row copies: the last data row's style and its column formula, as it now reads
    proto = {c: (at_cell(end, c).get("s") if at_cell(end, c) is not None else None,
                 _formula_of(sh, at_cell(end, c))) for c in cols}

    from openpyxl.formula.translate import Translator
    for i, row in enumerate(rows):
        rno = r1 + 1 + i
        if isinstance(row, dict):
            unknown = [str(k) for k in row if _norm_head(k) not in heads]
            if unknown:
                rep.problem(f"table {name}: no column is called {', '.join(unknown[:4])}, so those values were "
                            f"NOT written; use {', '.join(hdr)}")
            vague = [str(k) for k in row if _norm_head(k) in twice]
            if vague:
                rep.problem(f"table {name}: more than one column is headed {', '.join(vague[:4])}, so values sent "
                            "by that name were NOT written; send the rows as lists, one value per column")
            byname = {heads[_norm_head(k)]: v for k, v in row.items()
                      if _norm_head(k) in heads and _norm_head(k) not in twice}
            vals = [byname.get(j) for j in range(len(hdr))]
        else:
            vals = list(row)
            if any(v is not None for v in vals[len(cols):]):
                rep.problem(f"table {name}: it has {len(cols)} columns, so the extra values of row {i + 1} were "
                            f"NOT written; send {len(cols)} per row")
        for j, cno in enumerate(cols):
            v = vals[j] if j < len(vals) else None
            coord = f"{get_column_letter(cno)}{rno}"
            style, formula = proto[cno]
            old = at_cell(rno, cno)
            computed = (old is not None and sh.has_formula(old)) or (rno > end and bool(formula))
            if rno > end and style:
                sh.get(coord).set("s", style)
            cites = []
            if isinstance(v, dict):
                cv = F(v)
                cites, v = book.add(cv.cites), _xl_value(cv)
                book.figures(cv.scalar(), cv.cites)
            if computed and v is not None:
                rep.problem(f"table {name}: column {hdr[j]} computes itself, so the value sent for {sn}!{coord} "
                            "was NOT written; send null there")
                v = None
            if v is None:
                if rno > end and formula:            # the column's formula comes with the row
                    v = "=" + Translator("=" + formula, origin=f"{get_column_letter(cno)}{end}")\
                        .translate_formula(coord)[1:]
                else:
                    if old is not None and not computed and not sh.is_empty(old):
                        sh.clear(old)                # nothing of the sample stays in a filled row
                        pkg.touch(sh.part)
                    continue
            cell = sh.get(coord)
            sent = v
            v = typed(sh, cell, v, numeric[cno], points[cno])
            if isinstance(sent, str) and "%" in sent and "%" in hdr[j] and isinstance(v, float) \
                    and "%" not in (code_of(cell) or "") and v != grid.number_of(sent.replace("%", "")):
                rep.problem(f"{sn}!{coord}: \u201c{sent}\u201d went in as {v:g} in a column headed "
                            f"\u201c{hdr[j]}\u201d with no percent format; if the column counts in points, "
                            f"send {v * 100:g}")
            if put_value(sh, cell, v):
                record(cites, (sh, cell, cell))
                touched.append((sh, cell, v))

    emptied, kept = [], []
    for rno in range(r1 + 1 + len(rows), end + 1):
        cells = [c for c in (at_cell(rno, c) for c in cols) if c is not None and not sh.is_empty(c)]
        typed_cells = [c for c in cells if not sh.has_formula(c)]
        for c in typed_cells:
            sh.clear(c)
        if typed_cells:
            pkg.touch(sh.part)
            emptied.append(rno)
        if len(cells) > len(typed_cells):
            kept.append(rno)
    if emptied:
        rep.left.append(f"table {name}: {len(emptied)} spare sample row(s) were emptied (rows "
                        + ", ".join(map(str, emptied[:10])) + ")")
    if kept:
        rep.left.append(f"table {name}: the formulas in the spare rows " + ", ".join(map(str, kept[:10]))
                        + " were kept; they now work on empty cells")

    ref = f"{get_column_letter(c1)}{r1}:{get_column_letter(c2)}{new_end + totals}"
    if ref != troot.get("ref"):
        troot.set("ref", ref)
        af = troot.find("{%s}autoFilter" % _ns(troot))
        if af is not None:
            af.set("ref", f"{get_column_letter(c1)}{r1}:{get_column_letter(c2)}{new_end}")
        pkg.touch(tp)
    return new_end


def _has_sst(pkg: _Pkg, wbp: str) -> bool:
    return any(pkg.has(p) for p in pkg.related(wbp, "/sharedStrings"))


def _full_calc(wb, wq: str) -> None:
    cp = wb.find(wq + "calcPr")
    if cp is None:
        cp = etree.Element(wq + "calcPr")
        anchor = None
        for tag in ("definedNames", "externalReferences", "functionGroups", "sheets"):
            e = wb.find(wq + tag)
            if e is not None:
                anchor = e
                break
        if anchor is None:
            wb.append(cp)
        else:
            anchor.addnext(cp)
    cp.set("fullCalcOnLoad", "1")


def _drop_calc_chain(pkg: _Pkg, wbp: str, wrels, wrp: str) -> None:
    for p in pkg.related(wbp, "/calcChain"):
        if pkg.has(p):
            pkg.remove(p)
        for r in list(wrels):
            if r.get("Type", "").endswith("/calcChain"):
                wrels.remove(r)
        pkg.touch(wrp)
        ct = pkg.xml("[Content_Types].xml")
        for o in list(ct):
            if o.get("PartName") == "/" + p:
                ct.remove(o)
        pkg.touch("[Content_Types].xml")


def _add_sources(pkg, wb, wbp, wrp, wrels, wq, book, cell_use, sheet_part) -> None:
    sheets_el = wb.find(wq + "sheets")
    taken = {e.get("name") for e in sheets_el}
    name = "Sources"
    while name in taken:
        name += "_"
    k = 1
    while f"xl/worksheets/sheet{k}.xml" in pkg.nameset:
        k += 1
    part = f"xl/worksheets/sheet{k}.xml"
    # what a worksheet's relationship type and content type look like in THIS package
    ws_type = next((r.get("Type") for r in wrels if r.get("Type", "").endswith("/worksheet")), None)
    ct = pkg.xml("[Content_Types].xml")
    cq = "{%s}" % _ns(ct)
    ws_ct = None
    for o in ct:
        if o.tag == cq + "Override" and o.get("PartName", "").lstrip("/") in sheet_part.values():
            ws_ct = o.get("ContentType")
            break
    if ws_type is None or ws_ct is None:
        raise ValueError("cannot tell the package's worksheet types")
    mq = wq
    ws = etree.Element(mq + "worksheet", nsmap={None: _ns(wb)})
    cols = etree.SubElement(ws, mq + "cols")
    for i, w in enumerate((5, 36, 24, 70, 40), 1):
        c = etree.SubElement(cols, mq + "col")
        c.set("min", str(i)); c.set("max", str(i)); c.set("width", str(w)); c.set("customWidth", "1")
    data = etree.SubElement(ws, mq + "sheetData")

    def add_row(rno: int, vals: List[Any]) -> None:
        r = etree.SubElement(data, mq + "row")
        r.set("r", str(rno))
        for j, v in enumerate(vals, 1):
            c = etree.SubElement(r, mq + "c")
            c.set("r", f"{get_column_letter(j)}{rno}")
            if isinstance(v, int):
                etree.SubElement(c, mq + "v").text = str(v)
            else:
                c.set("t", "inlineStr")
                t = etree.SubElement(etree.SubElement(c, mq + "is"), mq + "t")
                t.text = _clean(str(v))
                t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")

    add_row(1, ["#", "Document", "Locator", "Quote", "Cells"])
    for i, c in enumerate(book.items, 1):
        add_row(i + 1, [i, c["doc"], c["loc"], c["quote"][:300], ", ".join(cell_use.get(i, []))])
    pkg.add_xml(part, ws)
    # relationship
    ids = {r.get("Id") for r in wrels}
    n = 1
    while f"rId{n}" in ids:
        n += 1
    rid = f"rId{n}"
    rel = etree.SubElement(wrels, "{%s}Relationship" % _ns(wrels))
    rel.set("Id", rid); rel.set("Type", ws_type)
    rel.set("Target", posixpath.relpath(part, posixpath.dirname(wbp)))
    pkg.touch(wrp)
    # content type
    ov = etree.SubElement(ct, cq + "Override")
    ov.set("PartName", "/" + part); ov.set("ContentType", ws_ct)
    pkg.touch("[Content_Types].xml")
    # the sheet entry
    rattr = None
    for el in sheets_el:
        for a in el.attrib:
            if a.startswith("{") and a.endswith("}id"):
                rattr = a
    sid = max([int(e.get("sheetId", "0")) for e in sheets_el] + [0]) + 1
    e = etree.SubElement(sheets_el, wq + "sheet")
    e.set("name", name); e.set("sheetId", str(sid)); e.set(rattr, rid)


def _evaluate(out: str, rep: Report) -> None:
    """What the formulas evaluate to, as the openpyxl path reports it (read only)."""
    try:
        import openpyxl
        from . import calc
        res = calc.evaluate(openpyxl.load_workbook(out))
    except Exception as e:  # noqa: BLE001
        rep.notes.append(f"the formula check could not read the output ({type(e).__name__}); "
                         "formulas recalculate when the file is opened")
        return
    rep.formula_errors.extend(res["errors"])
    if res.get("truncated"):
        rep.problem(f"only the first {calc.FORMULA_LIMIT:,} formulas were checked; the rest may hold errors")
    for k, v in list(res["values"].items())[:30]:
        rep.computed[k] = round(v, 6) if isinstance(v, float) else v
    if res["unsupported"]:
        rep.notes.append(f"{res['unsupported']} formula(s) use functions the checker does not evaluate "
                         "(they recalculate when the file is opened)")
