"""Legacy binary Office files — Word 97-2003 .doc, Excel 97-2003 .xls, PowerPoint 97-2003 .ppt —
read with the stdlib (cg33).

All three are OLE compound files (canongraph/extract/cfb.py). What each reader takes from them:

  * .doc  — the document's characters through the piece table ([MS-DOC] FIB -> CLX -> PlcPcd),
            with field instructions dropped and field results kept, table cells as ` | `. Word
            6/95 files (an older FIB) and files this reader cannot follow fall back, on macOS, to
            the system's `/usr/bin/textutil` (a subprocess, bytes on stdin — nothing is written);
            elsewhere they fail with a reason that says to save the file as .docx.
  * .xls  — BIFF8 cell records: shared strings, numbers, RK/MULRK, formula results (cached
            values — formulas are never evaluated), booleans; number formats decide dates and
            percentages. The sheets become `SheetGrid`s and go through the SAME renderer as .xlsx
            (canongraph/extract/workbook.render), so tables become tables. Excel 5/95 (BIFF5)
            workbooks are refused with "save it as .xlsx".
  * .ppt  — the text atoms of each slide (and its notes), from the slide list and the slides'
            own drawings; the slide master's placeholder text is skipped. Pictures and charts are
            not read.

Password-protected files are refused as `encrypted`. Embedded objects and VBA are never read.
"""
from __future__ import annotations

import datetime as _dt
import os
import re
import struct
import subprocess
import sys
from typing import Dict, List, Optional, Tuple

from .base import ExtractedDoc, NotReadable, Section, normalize_text
from .cfb import CfbError, CompoundFile, is_cfb, open_cfb

MAX_CHARS = 20_000_000
_TEXTUTIL = "/usr/bin/textutil"


def _open(data: bytes, what: str) -> CompoundFile:
    if not is_cfb(data):
        raise NotReadable(f"this file is not a {what} (it is not an OLE compound file) — it may "
                          f"be damaged or another kind of file renamed", "damaged")
    try:
        return open_cfb(data)
    except CfbError as e:
        raise NotReadable(f"the {what} is damaged: {e}", "damaged") from e


def _encrypted_ooxml(cf: CompoundFile) -> bool:
    return cf.exists("EncryptedPackage") or cf.exists("EncryptionInfo")


def _refuse_encrypted(what: str) -> NotReadable:
    return NotReadable(f"the {what} is password-protected — open it, remove the password "
                       f"(or save an unprotected copy) and import that", "encrypted")


# ── .doc ─────────────────────────────────────────────────────────────────────────────────────

_FIELD_BEGIN, _FIELD_SEP, _FIELD_END = "\x13", "\x14", "\x15"
_DOC_MAP = {"\r": "\n", "\x0b": "\n", "\x0c": "\n", "\x0e": "\n", "\x1e": "-", "\x1f": "",
            "\xa0": " ", "\t": "\t"}


def _clean_doc_chars(raw: str) -> str:
    out: List[str] = []
    stack: List[bool] = []            # True = inside a field's RESULT (kept); False = instruction
    raw = raw.replace("\x07\r\x07", "\r").replace("\x07\x07", "\r")      # row ends
    for ch in raw:
        if ch == _FIELD_BEGIN:
            stack.append(False)
            continue
        if ch == _FIELD_SEP:
            if stack:
                stack[-1] = True
            continue
        if ch == _FIELD_END:
            if stack:
                stack.pop()
            continue
        if stack and not all(stack):
            continue
        if ch == "\x07":
            out.append(" | ")
            continue
        m = _DOC_MAP.get(ch)
        if m is not None:
            out.append(m)
        elif ord(ch) < 0x20:
            continue                  # object anchors, footnote marks, picture placeholders
        else:
            out.append(ch)
    text = "".join(out)
    text = re.sub(r" \| \n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text


def _doc_piece_text(cf: CompoundFile) -> Tuple[str, Dict]:
    wd = cf.read("WordDocument")
    if len(wd) < 0x22 or struct.unpack_from("<H", wd, 0)[0] != 0xA5EC:
        raise NotReadable("the Word document is damaged (no Word header)", "damaged")
    nfib = struct.unpack_from("<H", wd, 2)[0]
    flags = struct.unpack_from("<H", wd, 0x0A)[0]
    if flags & 0x0100:
        raise _refuse_encrypted("Word document")
    if nfib < 0x00C0:
        raise _OldWord(nfib)
    pos = 32
    csw = struct.unpack_from("<H", wd, pos)[0]
    pos += 2 + csw * 2
    cslw = struct.unpack_from("<H", wd, pos)[0]
    lw = pos + 2
    pos += 2 + cslw * 4
    cb = struct.unpack_from("<H", wd, pos)[0]
    fclcb = pos + 2
    if cb < 34:
        raise NotReadable("the Word document is damaged (short file information block)",
                          "damaged")
    fc_clx, lcb_clx = struct.unpack_from("<II", wd, fclcb + 33 * 8)
    table = cf.read("1Table" if flags & 0x0200 else "0Table")
    clx = table[fc_clx:fc_clx + lcb_clx]
    if not clx:
        raise NotReadable("the Word document is damaged (no piece table)", "damaged")
    i = 0
    while i < len(clx) and clx[i] == 0x01:            # Prc: property modifiers, skipped
        i += 3 + struct.unpack_from("<h", clx, i + 1)[0]
    if i >= len(clx) or clx[i] != 0x02:
        raise NotReadable("the Word document is damaged (bad piece table)", "damaged")
    lcb = struct.unpack_from("<I", clx, i + 1)[0]
    plc = clx[i + 5:i + 5 + lcb]
    n = (len(plc) - 4) // 12
    if n <= 0:
        raise NotReadable("the Word document is damaged (empty piece table)", "damaged")
    cps = struct.unpack_from(f"<{n + 1}I", plc, 0)
    parts: List[str] = []
    total = 0
    for k in range(n):
        fc = struct.unpack_from("<I", plc, (n + 1) * 4 + k * 8 + 2)[0]
        count = max(0, cps[k + 1] - cps[k])
        if total + count > MAX_CHARS:
            count = MAX_CHARS - total
        if count <= 0:
            break
        if fc & 0x40000000:
            start = (fc & 0x3FFFFFFF) // 2
            parts.append(wd[start:start + count].decode("cp1252", "replace"))
        else:
            parts.append(wd[fc:fc + 2 * count].decode("utf-16-le", "replace"))
        total += count
    ccp_text = struct.unpack_from("<I", wd, lw + 12)[0] if cslw >= 4 else total
    raw = "".join(parts)
    body, rest = raw[:ccp_text], raw[ccp_text:]
    text = _clean_doc_chars(body)
    extra = _clean_doc_chars(rest).strip()
    if extra:
        # footnotes, headers/footers, comments and text boxes follow the body in the piece table
        text = text.rstrip("\n") + "\n\n" + extra + "\n"
    return text, {"nfib": nfib}


class _OldWord(Exception):
    def __init__(self, nfib: int):
        super().__init__(f"nFib {nfib}")
        self.nfib = nfib


def _textutil(data: bytes, fmt: str) -> Optional[str]:
    """macOS's own converter (TextEdit's engine), bytes on stdin. None when unavailable/failed."""
    if sys.platform != "darwin" or not os.path.exists(_TEXTUTIL):
        return None
    try:
        proc = subprocess.run([_TEXTUTIL, "-convert", "txt", "-stdin", "-stdout", "-format", fmt],
                              input=data, capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return None
    out = proc.stdout.decode("utf-8", "replace")
    if proc.returncode != 0 or (not out.strip() and proc.stderr):
        return None
    return out


def extract_doc(data: bytes, filename: str) -> ExtractedDoc:
    cf = _open(data, "Word document")
    if _encrypted_ooxml(cf):
        raise _refuse_encrypted("document")
    if not cf.exists("WordDocument"):
        raise NotReadable("this .doc file is a compound file but not a Word document", "damaged")
    why = ""
    try:
        text, meta = _doc_piece_text(cf)
        return ExtractedDoc(text=normalize_text(text), meta={"assets": 0, "assets_read": 0,
                                                             **meta},
                            parser="cg-doc", parser_version="1")
    except NotReadable as e:
        if e.reason_code == "encrypted":
            raise
        why = str(e)
    except _OldWord as e:
        why = f"a Word 6/95 document (format version {e.nfib})"
    except (struct.error, IndexError, KeyError, CfbError) as e:
        why = f"the Word document could not be followed ({type(e).__name__})"
    alt = _textutil(data, "doc")
    if alt is not None and alt.strip():
        return ExtractedDoc(text=normalize_text(alt),
                            meta={"converter": "macOS textutil", "fallback_reason": why[:160]},
                            parser="macos-textutil", parser_version="1")
    raise NotReadable(f"this .doc file could not be read ({why}) — open it in Word or Pages and "
                      f"save it as .docx, then import that", "unsupported_type")


# ── .xls ─────────────────────────────────────────────────────────────────────────────────────

class _Segs:
    """A record body plus its CONTINUE records, read as one stream with BIFF8's rule that a
    string's characters resume after a one-byte 'high byte' flag at each CONTINUE boundary."""

    def __init__(self, segs: List[bytes]):
        self.segs, self.i, self.pos = segs, 0, 0

    def _norm(self) -> bool:
        while self.i < len(self.segs) and self.pos >= len(self.segs[self.i]):
            self.i += 1
            self.pos = 0
        return self.i < len(self.segs)

    def read(self, n: int) -> bytes:
        out = bytearray()
        while n > 0 and self._norm():
            seg = self.segs[self.i]
            take = min(n, len(seg) - self.pos)
            out += seg[self.pos:self.pos + take]
            self.pos += take
            n -= take
        return bytes(out)

    def chars(self, cch: int, high: bool) -> str:
        out: List[str] = []
        while cch > 0:
            if self.i >= len(self.segs):
                break
            if self.pos >= len(self.segs[self.i]):
                self.i += 1
                self.pos = 0
                if self.i >= len(self.segs):
                    break
                high = bool(self.segs[self.i][0] & 1)
                self.pos = 1
                continue
            seg = self.segs[self.i]
            width = 2 if high else 1
            n = min(cch, (len(seg) - self.pos) // width)
            if n <= 0:
                self.pos = len(seg)
                continue
            raw = seg[self.pos:self.pos + n * width]
            out.append(raw.decode("utf-16-le" if high else "latin-1", "replace"))
            self.pos += n * width
            cch -= n
        return "".join(out)


def _xl_unicode(body: bytes, off: int, cch_size: int = 2) -> Tuple[str, int]:
    cch = body[off] if cch_size == 1 else struct.unpack_from("<H", body, off)[0]
    off += cch_size
    flags = body[off]
    off += 1
    if flags & 0x01:
        return body[off:off + 2 * cch].decode("utf-16-le", "replace"), off + 2 * cch
    return body[off:off + cch].decode("latin-1", "replace"), off + cch


def _sst(segs: List[bytes]) -> List[str]:
    r = _Segs(segs)
    head = r.read(8)
    if len(head) < 8:
        return []
    _total, unique = struct.unpack("<II", head)
    out: List[str] = []
    for _ in range(min(unique, 5_000_000)):
        h = r.read(3)
        if len(h) < 3:
            break
        cch, flags = struct.unpack("<HB", h)
        runs = struct.unpack("<H", r.read(2))[0] if flags & 0x08 else 0
        ext = struct.unpack("<i", r.read(4))[0] if flags & 0x04 else 0
        out.append(r.chars(cch, bool(flags & 0x01)))
        if runs:
            r.read(4 * runs)
        if ext > 0:
            r.read(ext)
    return out


def _rk(v: int) -> float:
    if v & 0x02:
        x = float(struct.unpack("<i", struct.pack("<I", v))[0] >> 2)
    else:
        x = struct.unpack("<d", struct.pack("<Q", (v & 0xFFFFFFFC) << 32))[0]
    return x / 100.0 if v & 0x01 else x


def _records(stream: bytes, start: int = 0):
    pos = start
    n = len(stream)
    while pos + 4 <= n:
        rt, ln = struct.unpack_from("<HH", stream, pos)
        yield rt, stream[pos + 4:pos + 4 + ln]
        pos += 4 + ln


def extract_xls(data: bytes, filename: str) -> ExtractedDoc:
    cf = _open(data, "Excel workbook")
    if _encrypted_ooxml(cf):
        raise _refuse_encrypted("workbook")
    name = "Workbook" if cf.exists("Workbook") else ("Book" if cf.exists("Book") else None)
    if name is None:
        raise NotReadable("this .xls file is a compound file but not an Excel workbook",
                          "damaged")
    stream = cf.read(name)
    try:
        return _read_biff8(stream)
    except NotReadable:
        raise
    except (struct.error, IndexError, ValueError) as e:
        raise NotReadable(f"the Excel workbook is damaged ({type(e).__name__}: {str(e)[:120]})",
                          "damaged") from e


def _read_biff8(stream: bytes) -> ExtractedDoc:
    from openpyxl.styles.numbers import BUILTIN_FORMATS, is_date_format
    from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900, from_excel
    from .workbook import Cell, SheetGrid, Workbook, max_cols, max_rows, render, _versioned

    recs = _records(stream)
    first = next(recs, None)
    if first is None or first[0] != 0x0809 or len(first[1]) < 4:
        raise NotReadable("the Excel workbook is damaged (no BOF record)", "damaged")
    vers = struct.unpack_from("<H", first[1], 0)[0]
    if vers != 0x0600:
        raise NotReadable("this is an Excel 5/95 (or older) workbook, which this reader does not "
                          "handle — open it in Excel or Numbers and save it as .xlsx",
                          "unsupported_type")
    formats: Dict[int, str] = {}
    xf_fmt: List[int] = []
    sheets: List[Tuple[int, int, int, str]] = []         # (offset, state, type, name)
    sst_segs: List[bytes] = []
    in_sst = False
    epoch = CALENDAR_WINDOWS_1900
    for rt, body in recs:
        if rt == 0x003C and in_sst:                      # CONTINUE of the SST
            sst_segs.append(body)
            continue
        in_sst = False
        if rt == 0x000A:                                 # EOF of the globals
            break
        if rt == 0x002F:
            raise _refuse_encrypted("workbook")
        if rt == 0x0022 and len(body) >= 2 and struct.unpack_from("<H", body)[0] == 1:
            epoch = CALENDAR_MAC_1904
        elif rt == 0x041E and len(body) >= 5:
            ifmt = struct.unpack_from("<H", body)[0]
            formats[ifmt] = _xl_unicode(body, 2)[0]
        elif rt == 0x00E0 and len(body) >= 4:
            xf_fmt.append(struct.unpack_from("<H", body, 2)[0])
        elif rt == 0x0085 and len(body) >= 8:
            off, state, kind = struct.unpack_from("<IBB", body)
            sheets.append((off, state & 0x03, kind, _xl_unicode(body, 6, 1)[0]))
        elif rt == 0x00FC:
            sst_segs = [body]
            in_sst = True
    sst = _sst(sst_segs) if sst_segs else []

    def fmt_of(ixfe: int) -> str:
        ifmt = xf_fmt[ixfe] if 0 <= ixfe < len(xf_fmt) else 0
        return formats.get(ifmt) or BUILTIN_FORMATS.get(ifmt) or "General"

    rmax, cmax = max_rows(), max_cols()
    grids: List[SheetGrid] = []
    states = {0: "visible", 1: "hidden", 2: "veryHidden"}
    for off, state, kind, title in sheets:
        if kind == 0x06 or kind == 0x01:                 # VBA module / macro sheet: not data
            continue
        g = SheetGrid(title=title, state=states.get(state, "visible"),
                      kind="chartsheet" if kind == 0x02 else "worksheet")
        grids.append(g)
        if kind == 0x02:
            continue

        def put(row: int, col: int, value, fmt: str = "General", g=g) -> None:
            r, c = row + 1, col + 1
            if r > rmax:
                g.clipped_rows += 1
                return
            if c > cmax:
                g.clipped_cols = max(g.clipped_cols, c - cmax)
                return
            if isinstance(value, str):
                if not value.strip():
                    return
            elif isinstance(value, float) and fmt != "General" and is_date_format(fmt):
                try:
                    value = from_excel(value, epoch)
                except (ValueError, OverflowError, TypeError):
                    pass
            g.rows.setdefault(r, {})[c] = Cell(value, fmt)
            g.max_row, g.max_col = max(g.max_row, r), max(g.max_col, c)

        pending_formula: Optional[Tuple[int, int, str]] = None
        try:
            it = _records(stream, off)
            bof = next(it, None)
            if bof is None or bof[0] != 0x0809:
                g.error = "the sheet's records could not be found"
                continue
            for rt, body in it:
                if rt == 0x000A:
                    break
                if rt == 0x00FD and len(body) >= 10:                 # LABELSST
                    row, col, ixfe, isst = struct.unpack_from("<HHHI", body)
                    if isst < len(sst):
                        put(row, col, sst[isst], fmt_of(ixfe))
                elif rt == 0x0203 and len(body) >= 14:               # NUMBER
                    row, col, ixfe = struct.unpack_from("<HHH", body)
                    put(row, col, struct.unpack_from("<d", body, 6)[0], fmt_of(ixfe))
                elif rt == 0x027E and len(body) >= 10:               # RK
                    row, col, ixfe, rk = struct.unpack_from("<HHHI", body)
                    put(row, col, _rk(rk), fmt_of(ixfe))
                elif rt == 0x00BD and len(body) >= 6:                # MULRK
                    row, col = struct.unpack_from("<HH", body)
                    k = 4
                    while k + 6 <= len(body) - 2:
                        ixfe, rk = struct.unpack_from("<HI", body, k)
                        put(row, col, _rk(rk), fmt_of(ixfe))
                        col += 1
                        k += 6
                elif rt == 0x0204 and len(body) >= 9:                # LABEL
                    row, col, ixfe = struct.unpack_from("<HHH", body)
                    put(row, col, _xl_unicode(body, 6)[0], fmt_of(ixfe))
                elif rt == 0x0205 and len(body) >= 8:                # BOOLERR
                    row, col, ixfe, val, is_err = struct.unpack_from("<HHHBB", body)
                    if is_err:
                        g.error_cells += 1
                    else:
                        put(row, col, bool(val), fmt_of(ixfe))
                elif rt == 0x0006 and len(body) >= 14:               # FORMULA (cached value)
                    row, col, ixfe = struct.unpack_from("<HHH", body)
                    val = body[6:14]
                    if val[6:8] == b"\xff\xff":
                        if val[0] == 0:
                            pending_formula = (row, col, fmt_of(ixfe))
                        elif val[0] == 1:
                            put(row, col, bool(val[2]), fmt_of(ixfe))
                        elif val[0] == 2:
                            g.error_cells += 1
                    else:
                        put(row, col, struct.unpack("<d", val)[0], fmt_of(ixfe))
                    continue
                elif rt == 0x0207 and pending_formula is not None and len(body) >= 3:  # STRING
                    row, col, fmt = pending_formula
                    put(row, col, _xl_unicode(body, 0)[0], fmt)
                elif rt == 0x00E5 and len(body) >= 2:                # MERGEDCELLS
                    cnt = struct.unpack_from("<H", body)[0]
                    for k in range(min(cnt, (len(body) - 2) // 8)):
                        r0, r1, c0, c1 = struct.unpack_from("<HHHH", body, 2 + 8 * k)
                        g.merged.append((r0 + 1, c0 + 1, min(r1 + 1, rmax), min(c1 + 1, cmax)))
                if rt not in (0x04BC, 0x0221, 0x0236):   # SHRFMLA / ARRAY / TABLE sit between
                    pending_formula = None
        except (struct.error, IndexError, ValueError, UnicodeDecodeError) as e:
            g.error = f"{type(e).__name__}: {str(e)[:160]}"
    from .workbook import _fill_merged
    for g in grids:
        _fill_merged(g)
    return render(Workbook(sheets=grids, parser_version=_versioned("biff8")), parser="cg-xls",
                  extra_meta={"format": "Excel 97-2003 (.xls)"})


# ── .ppt ─────────────────────────────────────────────────────────────────────────────────────

_RT_SLWT, _RT_SLIDE_PERSIST, _RT_SLIDE, _RT_NOTES = 0x0FF0, 0x03F3, 0x03EE, 0x03F0
_RT_MAIN_MASTER, _RT_HANDOUT = 0x03F8, 0x0FC9
_RT_TEXT_CHARS, _RT_TEXT_BYTES = 0x0FA0, 0x0FA8


def _ppt_walk(stream: bytes, start: int, end: int, ctx: dict, depth: int = 0) -> None:
    pos = start
    while pos + 8 <= end:
        ver_inst, rtype, ln = struct.unpack_from("<HHI", stream, pos)
        body_start, body_end = pos + 8, min(end, pos + 8 + ln)
        ver, inst = ver_inst & 0x000F, ver_inst >> 4
        pos = body_end
        if ver == 0xF:
            if rtype in (_RT_MAIN_MASTER, _RT_HANDOUT) or depth > 24:
                continue
            if rtype == _RT_SLWT:
                saved = ctx["slwt"]
                ctx["slwt"] = {0: "slide", 2: "notes"}.get(inst, "skip")
                _ppt_walk(stream, body_start, body_end, ctx, depth + 1)
                ctx["slwt"] = saved
                continue
            if rtype in (_RT_SLIDE, _RT_NOTES):
                key = "slide_c" if rtype == _RT_SLIDE else "notes_c"
                ctx[key].append([])
                saved = ctx["in"]
                ctx["in"] = key
                _ppt_walk(stream, body_start, body_end, ctx, depth + 1)
                ctx["in"] = saved
                continue
            _ppt_walk(stream, body_start, body_end, ctx, depth + 1)
            continue
        if rtype == _RT_SLIDE_PERSIST and ctx["slwt"] in ("slide", "notes"):
            ctx["list_" + ctx["slwt"]].append([])
            continue
        if rtype not in (_RT_TEXT_CHARS, _RT_TEXT_BYTES):
            continue
        raw = stream[body_start:body_end]
        s = raw.decode("utf-16-le" if rtype == _RT_TEXT_CHARS else "cp1252", "replace")
        s = s.replace("\r", "\n").replace("\x0b", "\n").strip()
        if not s or s == "*":
            continue
        if ctx["slwt"] in ("slide", "notes") and ctx["list_" + ctx["slwt"]]:
            ctx["list_" + ctx["slwt"]][-1].append(s)
        elif ctx["in"]:
            ctx[ctx["in"]][-1].append(s)
        elif ctx["slwt"] == "skip":
            continue
        else:
            ctx["loose"].append(s)


def extract_ppt(data: bytes, filename: str) -> ExtractedDoc:
    cf = _open(data, "PowerPoint presentation")
    if _encrypted_ooxml(cf) or cf.exists("EncryptedSummary"):
        raise _refuse_encrypted("presentation")
    if not cf.exists("PowerPoint Document"):
        raise NotReadable("this .ppt file is a compound file but not a PowerPoint presentation",
                          "damaged")
    stream = cf.read("PowerPoint Document")
    ctx = {"slwt": None, "in": None, "list_slide": [], "list_notes": [], "slide_c": [],
           "notes_c": [], "loose": []}
    try:
        _ppt_walk(stream, 0, len(stream), ctx)
    except (struct.error, IndexError) as e:
        raise NotReadable(f"the presentation is damaged ({type(e).__name__})", "damaged") from e
    slides = ctx["list_slide"] if any(ctx["list_slide"]) else []
    containers = [s for s in ctx["slide_c"]]
    if not slides:
        slides = containers
    else:
        # Text that lives only in a slide's own drawing (PowerPoint 2007+ saves it there) is
        # added to the slide of the same position when the slide list did not carry it.
        for k, extra in enumerate(containers[:len(slides)]):
            have = set(slides[k])
            slides[k].extend(x for x in extra if x not in have)
    notes = ctx["list_notes"] if any(ctx["list_notes"]) else ctx["notes_c"]
    parts: List[str] = []
    sections: List[Section] = []
    length = 0
    for k, texts in enumerate(slides, start=1):
        seen, uniq = set(), []
        for t in texts:
            if t not in seen:
                seen.add(t)
                uniq.append(t)
        if not uniq:
            continue
        start = length
        block = f"Slide {k}\n" + "\n".join(uniq) + "\n"
        if k - 1 < len(notes) and notes[k - 1]:
            block += "Notes: " + "\n".join(dict.fromkeys(notes[k - 1])) + "\n"
        block += "\n"
        parts.append(block)
        length += len(block)
        sections.append(Section(start=start, end=length, heading=f"Slide {k}", level=1))
    if not parts and ctx["loose"]:
        parts.append("\n".join(dict.fromkeys(ctx["loose"])) + "\n")
    text = normalize_text("".join(parts))
    return ExtractedDoc(text=text, sections=sections,
                        meta={"slides": len(slides), "assets": 0, "assets_read": 0,
                              "format": "PowerPoint 97-2003 (.ppt)"},
                        parser="cg-ppt", parser_version="1")
