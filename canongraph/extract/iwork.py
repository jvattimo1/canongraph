"""Apple Pages / Numbers / Keynote packages — cg33.

A saved iWork document is a zip (or, on a Mac, a folder that looks like one file). There is no
public spec. What this reads, in order of preference, and ALWAYS says which in `meta["read_from"]`:

  1. `iwa-text` — the document's own text, from its `Index/*.iwa` archives (Snappy-compressed
     protobuf; Snappy and the protobuf wire format are decoded here with the stdlib). Text
     storages (`TSWP.StorageArchive`, message type 2001) hold the body of a Pages document, the
     text of every Keynote shape and Numbers text box; Numbers' table cell STRINGS come from its
     string tables (`TST.TableDataList`, type 6005). Numeric cell values, formulas, charts and
     layout are NOT read — a Numbers sheet's numbers are missing, which `meta` says.
  2. `preview-pdf` — the `QuickLook/Preview.pdf` older iWork versions embed: a PDF rendering of
     the document, read with the PDF reader.
  3. `preview-image` — the first-page `preview.jpg` thumbnail, read by OCR where OCR exists.
     Only the first page/slide/sheet, at thumbnail resolution — `meta` says so.

When none yields text the file fails with a reason that says to export it (File > Export To).
"""
from __future__ import annotations

import io
import re
import zipfile
import zlib
from typing import Dict, List, Optional, Tuple

from .base import ExtractedDoc, NotReadable, normalize_text

_STORAGE_TYPES = {2001, 2005}           # TSWP.StorageArchive (body / shape text)
_TABLE_STRINGS = 6005                   # TST.TableDataList (Numbers' string table)
_MAX_IWA_BYTES = 256 * 1024 * 1024
_MAX_CHARS = 5_000_000
_WHAT = {".pages": "Pages document", ".numbers": "Numbers spreadsheet",
         ".key": "Keynote presentation"}


def _varint(buf: bytes, pos: int) -> Tuple[int, int]:
    shift = result = 0
    while True:
        if pos >= len(buf) or shift > 63:
            raise ValueError("truncated varint")
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, pos
        shift += 7


def snappy_decompress(data: bytes, limit: int = _MAX_IWA_BYTES) -> bytes:
    """Raw Snappy (no framing, no CRC), as iWork stores each chunk."""
    size, pos = _varint(data, 0)
    if size > limit:
        raise ValueError("snappy block larger than the limit")
    out = bytearray()
    n = len(data)
    while pos < n:
        tag = data[pos]
        pos += 1
        kind = tag & 3
        if kind == 0:                                   # literal
            ln = tag >> 2
            if ln >= 60:
                extra = ln - 59
                ln = int.from_bytes(data[pos:pos + extra], "little")
                pos += extra
            ln += 1
            out += data[pos:pos + ln]
            pos += ln
        else:
            if kind == 1:
                ln = ((tag >> 2) & 7) + 4
                off = ((tag >> 5) << 8) | data[pos]
                pos += 1
            elif kind == 2:
                ln = (tag >> 2) + 1
                off = int.from_bytes(data[pos:pos + 2], "little")
                pos += 2
            else:
                ln = (tag >> 2) + 1
                off = int.from_bytes(data[pos:pos + 4], "little")
                pos += 4
            if off <= 0 or off > len(out):
                raise ValueError("bad snappy back-reference")
            start = len(out) - off
            for k in range(ln):                         # may overlap: byte by byte
                out.append(out[start + k])
        if len(out) > size:
            raise ValueError("snappy block overruns its size")
    return bytes(out)


def _iwa_stream(raw: bytes) -> bytes:
    """An .iwa file is a sequence of chunks: 0x00, 3-byte length, Snappy data."""
    out = bytearray()
    pos = 0
    while pos + 4 <= len(raw):
        if raw[pos] != 0:
            raise ValueError("not an iWork archive chunk")
        ln = int.from_bytes(raw[pos + 1:pos + 4], "little")
        out += snappy_decompress(raw[pos + 4:pos + 4 + ln])
        pos += 4 + ln
        if len(out) > _MAX_IWA_BYTES:
            raise ValueError("iWork archive larger than the limit")
    return bytes(out)


def _fields(msg: bytes) -> List[Tuple[int, int, object]]:
    """Protobuf wire format -> [(field number, wire type, value)] (one level)."""
    out = []
    pos = 0
    while pos < len(msg):
        key, pos = _varint(msg, pos)
        fno, wt = key >> 3, key & 7
        if wt == 0:
            v, pos = _varint(msg, pos)
        elif wt == 1:
            v, pos = msg[pos:pos + 8], pos + 8
        elif wt == 2:
            ln, pos = _varint(msg, pos)
            v, pos = msg[pos:pos + ln], pos + ln
        elif wt == 5:
            v, pos = msg[pos:pos + 4], pos + 4
        else:
            raise ValueError("unsupported protobuf wire type")
        out.append((fno, wt, v))
    return out


def _messages(stream: bytes):
    """Yield `(type, payload)` for every object in a decompressed .iwa stream: each object is a
    varint-prefixed ArchiveInfo (field 2 = MessageInfo{1: type, 3: length}) then its payloads."""
    pos = 0
    while pos < len(stream):
        ln, pos = _varint(stream, pos)
        info = _fields(stream[pos:pos + ln])
        pos += ln
        for fno, wt, v in info:
            if fno != 2 or wt != 2:
                continue
            mi = {f: val for f, w, val in _fields(v) if w == 0}
            mtype, mlen = mi.get(1, 0), mi.get(3, 0)
            yield mtype, stream[pos:pos + mlen]
            pos += mlen


def _texts(payload: bytes, field: int) -> List[str]:
    out = []
    for fno, wt, v in _fields(payload):
        if fno == field and wt == 2:
            try:
                out.append(v.decode("utf-8"))
            except UnicodeDecodeError:
                pass
    return out


def _table_strings(payload: bytes) -> List[str]:
    """TST.TableDataList: field 3 = repeated ListEntry {1: key, 2: refcount, 3: string}."""
    out = []
    for fno, wt, v in _fields(payload):
        if fno == 3 and wt == 2:
            out.extend(_texts(v, 3))
    return out


_CTRL = re.compile("[\\x00-\\x08\\x0b-\\x1f\\ufffc]")


def _clean(s: str) -> str:
    """Paragraph/line separators to newlines; attachment anchors and control marks dropped."""
    s = s.replace("\u2028", "\n").replace("\u2029", "\n")
    s = _CTRL.sub("", s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def _iwa_text(z: zipfile.ZipFile) -> Tuple[str, Dict]:
    storages: List[str] = []
    cells: List[str] = []
    iwas = [i for i in z.infolist() if i.filename.lower().endswith(".iwa")]
    nested = [i for i in z.infolist() if i.filename.lower() == "index.zip"]
    pkgs = [z]
    if nested:                                         # older 2013-era layout: Index.zip inside
        inner = zipfile.ZipFile(io.BytesIO(z.read(nested[0])))
        pkgs.append(inner)
        iwas += [i for i in inner.infolist() if i.filename.lower().endswith(".iwa")]
    total = 0
    for info in iwas:
        if info.file_size > _MAX_IWA_BYTES or total > _MAX_IWA_BYTES:
            continue
        src = next(p for p in pkgs if info in p.infolist())
        total += info.file_size
        try:
            stream = _iwa_stream(src.read(info))
            for mtype, payload in _messages(stream):
                if mtype in _STORAGE_TYPES:
                    storages.extend(_texts(payload, 3))
                elif mtype == _TABLE_STRINGS:
                    cells.extend(_table_strings(payload))
        except (ValueError, IndexError, zipfile.BadZipFile, zlib.error):
            continue
    parts = [_clean(s) for s in storages]
    parts = [p for p in parts if p]
    text = "\n\n".join(parts)
    if cells:
        text += ("\n\n" if text else "") + "\n".join(dict.fromkeys(c for c in cells if c.strip()))
    return text[:_MAX_CHARS], {"text_storages": len(parts), "table_strings": len(cells)}


def extract_iwork(data: bytes, filename: str) -> ExtractedDoc:
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    what = _WHAT.get(ext, "iWork document")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        names = {i.filename.lower(): i for i in z.infolist()}
    except (zipfile.BadZipFile, ValueError, OSError, EOFError) as e:
        raise NotReadable(f"this {what} is damaged or is not an iWork package ({type(e).__name__})"
                          f" — open it in {what.split()[0]} and export it to PDF or Word",
                          "damaged") from e
    if "encrypted" in "".join(names) or ".iwpv2" in names or ".iwph" in names:
        raise NotReadable(f"the {what} is password-protected — remove the password in "
                          f"{what.split()[0]} (File > Set Password) or export a copy to PDF",
                          "encrypted")
    export = (f"open it in {what.split()[0]} and use File > Export To > PDF (or Word/Excel/"
              f"PowerPoint), then import that")
    with z:
        try:
            text, stats = _iwa_text(z)
        except Exception:  # noqa: BLE001 — an undocumented format: fall back to the previews
            text, stats = "", {}
        if text.strip():
            meta = {"read_from": "iwa-text", "format": what, **stats}
            if ext == ".numbers":
                meta["not_read"] = "numeric cell values, formulas and charts"
            else:
                meta["not_read"] = "images, charts and layout"
            return ExtractedDoc(text=normalize_text(text), meta=meta, parser="cg-iwork",
                                parser_version="1")
        pdf_name = next((n for n in ("quicklook/preview.pdf", "preview.pdf") if n in names), None)
        if pdf_name:
            from .pdf import extract_pdf
            doc = extract_pdf(z.read(names[pdf_name]), "Preview.pdf")
            if (doc.text or "").strip():
                import dataclasses
                meta = dict(doc.meta or {})
                meta.update({"read_from": "preview-pdf", "format": what,
                             "note": "the PDF preview the file embeds was read, not the "
                                     "document itself"})
                return dataclasses.replace(doc, meta=meta)
        img = next((n for n in ("preview.jpg", "quicklook/thumbnail.jpg") if n in names), None)
        if img:
            from .ocr import extract_image
            doc = extract_image(z.read(names[img]), "preview.jpg")
            if (doc.text or "").strip():
                import dataclasses
                meta = dict(doc.meta or {})
                meta.update({"read_from": "preview-image", "format": what,
                             "note": "only the first page's preview image was read (OCR), at "
                                     "thumbnail resolution"})
                return dataclasses.replace(doc, meta=meta)
    raise NotReadable(f"no text could be read from this {what} — {export}", "no_text")
