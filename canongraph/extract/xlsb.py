"""Excel binary workbooks (.xlsb) with the stdlib — cg33.

An .xlsb is the same zip package as an .xlsx, with BINARY parts ([MS-XLSB] "BIFF12" records)
instead of XML. The usual Python reader (pyxlsb) is LGPL, which the frozen app does not ship, and
the record format is small: `workbook.bin` names the sheets, `sharedStrings.bin` holds the strings,
`styles.bin` the number formats (dates and percentages), and each `worksheets/sheetN.bin` the
cells. Cached values only — formulas are never evaluated. The sheets go through the same renderer
as .xlsx and .xls (`workbook.render`), so tables become tables.
"""
from __future__ import annotations

import io
import posixpath
import re
import struct
import zipfile
import zlib
from typing import Dict, List, Optional, Tuple

from .base import ExtractedDoc, NotReadable

_MAX_PART = 512 * 1024 * 1024


def _records(buf: bytes):
    pos, n = 0, len(buf)
    while pos < n:
        rt = buf[pos]
        pos += 1
        if rt & 0x80:
            if pos >= n:
                return
            rt = (rt & 0x7F) | ((buf[pos] & 0x7F) << 7)
            pos += 1
        size = shift = 0
        for _ in range(4):
            if pos >= n:
                return
            b = buf[pos]
            pos += 1
            size |= (b & 0x7F) << shift
            shift += 7
            if not b & 0x80:
                break
        yield rt, buf[pos:pos + size]
        pos += size


def _wstr(body: bytes, off: int) -> Tuple[Optional[str], int]:
    cch = struct.unpack_from("<I", body, off)[0]
    off += 4
    if cch == 0xFFFFFFFF:
        return None, off
    return body[off:off + 2 * cch].decode("utf-16-le", "replace"), off + 2 * cch


def _rk(v: int) -> float:
    if v & 0x02:
        x = float(struct.unpack("<i", struct.pack("<I", v))[0] >> 2)
    else:
        x = struct.unpack("<d", struct.pack("<Q", (v & 0xFFFFFFFC) << 32))[0]
    return x / 100.0 if v & 0x01 else x


def _part(z: zipfile.ZipFile, names: Dict[str, str], name: str) -> Optional[bytes]:
    real = names.get(name.lower())
    if real is None:
        return None
    info = z.getinfo(real)
    if info.file_size > _MAX_PART:
        raise NotReadable(f"the workbook part {name} is larger than the limit", "too_large")
    return z.read(real)


def extract_xlsb(data: bytes, filename: str) -> ExtractedDoc:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        names = {n.lower(): n for n in z.namelist()}
    except (zipfile.BadZipFile, ValueError, OSError, EOFError) as e:
        from .cfb import is_encrypted_ooxml
        if is_encrypted_ooxml(data):
            raise NotReadable("the workbook is password-protected — open it, remove the password "
                              "and import an unprotected copy", "encrypted") from e
        raise NotReadable(f"the .xlsb workbook is damaged ({type(e).__name__})", "damaged") from e
    try:
        with z:
            return _read(z, names)
    except NotReadable:
        raise
    except (struct.error, IndexError, ValueError, KeyError, zipfile.BadZipFile, zlib.error,
            EOFError) as e:
        raise NotReadable(f"the .xlsb workbook is damaged ({type(e).__name__}: {str(e)[:120]})",
                          "damaged") from e


def _read(z: zipfile.ZipFile, names: Dict[str, str]) -> ExtractedDoc:
    from openpyxl.styles.numbers import BUILTIN_FORMATS, is_date_format
    from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900, from_excel
    from .workbook import Cell, SheetGrid, Workbook, _fill_merged, max_cols, max_rows, render, _versioned

    wb_bin = _part(z, names, "xl/workbook.bin")
    if wb_bin is None:
        raise NotReadable("this .xlsb file has no workbook part — it may be damaged or another "
                          "kind of file renamed", "damaged")
    rels_raw = _part(z, names, "xl/_rels/workbook.bin.rels") or b""
    rels = {m.group(1).decode(): m.group(2).decode() for m in re.finditer(
        rb'<Relationship\b[^>]*?Id="([^"]+)"[^>]*?Target="([^"]+)"', rels_raw)}
    rels.update({m.group(2).decode(): m.group(1).decode() for m in re.finditer(
        rb'<Relationship\b[^>]*?Target="([^"]+)"[^>]*?Id="([^"]+)"', rels_raw)})
    sheets: List[Tuple[str, str, int]] = []
    epoch = CALENDAR_WINDOWS_1900
    for rt, body in _records(wb_bin):
        if rt == 156 and len(body) >= 12:                       # BrtBundleSh
            state = struct.unpack_from("<I", body)[0]
            rid, off = _wstr(body, 8)
            name, _ = _wstr(body, off)
            sheets.append((name or f"Sheet{len(sheets) + 1}", rid or "", state))
        elif rt == 153 and len(body) >= 4:                      # BrtWbProp: f1904 is bit 0
            if struct.unpack_from("<I", body)[0] & 0x01:
                epoch = CALENDAR_MAC_1904
    sst: List[str] = []
    for rt, body in _records(_part(z, names, "xl/sharedStrings.bin") or b""):
        if rt == 19 and len(body) >= 5:                         # BrtSSTItem
            s, _ = _wstr(body, 1)
            sst.append(s or "")
    formats: Dict[int, str] = {}
    xf_fmt: List[int] = []
    in_cell_xfs = False
    for rt, body in _records(_part(z, names, "xl/styles.bin") or b""):
        if rt == 44 and len(body) >= 6:                         # BrtFmt
            formats[struct.unpack_from("<H", body)[0]] = _wstr(body, 2)[0] or ""
        elif rt == 617:
            in_cell_xfs = True
        elif rt == 618:
            in_cell_xfs = False
        elif rt == 47 and in_cell_xfs and len(body) >= 4:       # BrtXF
            xf_fmt.append(struct.unpack_from("<H", body, 2)[0])

    def fmt_of(style: int) -> str:
        ifmt = xf_fmt[style] if 0 <= style < len(xf_fmt) else 0
        return formats.get(ifmt) or BUILTIN_FORMATS.get(ifmt) or "General"

    rmax, cmax = max_rows(), max_cols()
    states = {0: "visible", 1: "hidden", 2: "veryHidden"}
    grids: List[SheetGrid] = []
    for title, rid, state in sheets:
        g = SheetGrid(title=title, state=states.get(state, "visible"))
        grids.append(g)
        target = rels.get(rid, "")
        path = posixpath.normpath(posixpath.join("xl", target)) if not target.startswith("/") \
            else target.lstrip("/")
        raw = _part(z, names, path) if target else None
        if raw is None:
            g.error = "the sheet's part is missing"
            continue
        row = 0
        for rt, body in _records(raw):
            if rt == 0 and len(body) >= 4:                      # BrtRowHdr
                row = struct.unpack_from("<I", body)[0]
                continue
            if rt == 176 and len(body) >= 16:                   # BrtMergeCell
                r0, r1, c0, c1 = struct.unpack_from("<IIII", body)
                g.merged.append((r0 + 1, c0 + 1, min(r1 + 1, rmax), min(c1 + 1, cmax)))
                continue
            if rt not in range(2, 12) or len(body) < 8:
                continue
            col, style = struct.unpack_from("<II", body)
            style &= 0xFFFFFF
            v = None
            if rt in (2,):
                v = _rk(struct.unpack_from("<I", body, 8)[0])
            elif rt in (5, 9) and len(body) >= 16:
                v = struct.unpack_from("<d", body, 8)[0]
            elif rt in (4, 10) and len(body) >= 9:
                v = bool(body[8])
            elif rt == 7 and len(body) >= 12:
                k = struct.unpack_from("<I", body, 8)[0]
                v = sst[k] if k < len(sst) else None
            elif rt in (6, 8) and len(body) >= 12:
                v = _wstr(body, 8)[0]
            elif rt in (3, 11):
                g.error_cells += 1
                continue
            if v is None or (isinstance(v, str) and not v.strip()):
                continue
            r, c = row + 1, col + 1
            if r > rmax:
                g.clipped_rows += 1
                continue
            if c > cmax:
                g.clipped_cols = max(g.clipped_cols, c - cmax)
                continue
            fmt = fmt_of(style)
            if isinstance(v, float) and fmt != "General" and is_date_format(fmt):
                try:
                    v = from_excel(v, epoch)
                except (ValueError, OverflowError, TypeError):
                    pass
            g.rows.setdefault(r, {})[c] = Cell(v, fmt)
            g.max_row, g.max_col = max(g.max_row, r), max(g.max_col, c)
        _fill_merged(g)
    if not sheets:
        raise NotReadable("the .xlsb workbook lists no sheets — it may be damaged", "damaged")
    return render(Workbook(sheets=grids, parser_version=_versioned("biff12")), parser="cg-xlsb",
                  extra_meta={"format": "Excel binary workbook (.xlsb)"})
