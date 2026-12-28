"""What a file REALLY is, from its first bytes — cg33.

Two uses, both in `registry.from_bytes`:
  * a file with an unknown or missing extension (a download saved as `report.3f2a…`, a mail
    client's `attachment.dat`) is read as what its bytes say it is, when they say so clearly;
  * a file whose bytes contradict its extension — Word's "Web page" saved as .doc, an RTF named
    .doc, a "spreadsheet" export that is really HTML or tab-separated text named .xls, an .xlsx
    renamed .xls — is read as what it is instead of failing in the wrong reader.

Only STRONG signatures are trusted (magic numbers and package structure); plain text is never
guessed for an unknown extension, so the watcher's "only readable formats" rule cannot be turned
into ingesting arbitrary binaries.
"""
from __future__ import annotations

import io
import zipfile
from typing import Optional

from .cfb import CfbError, is_cfb, open_cfb


def _zip_kind(data: bytes) -> str:
    return zip_kind_of(io.BytesIO(data))


def zip_kind_of(source) -> str:
    """The kind of a zip package from its entry names. `source` is a path or a file object; the
    zip is opened, never read whole (cg194: a zip dropped by path is not loaded into memory)."""
    try:
        with zipfile.ZipFile(source) as z:
            names = [n.lower() for n in z.namelist()[:5000]]
    except (zipfile.BadZipFile, ValueError, OSError, EOFError):
        return ".zip"
    s = set(names)
    if "[content_types].xml" in s:
        if any(n.startswith("word/") for n in names):
            return ".docx"
        if "xl/workbook.bin" in s:
            return ".xlsb"
        if any(n.startswith("xl/") for n in names):
            return ".xlsx"
        if any(n.startswith("ppt/") for n in names):
            return ".pptx"
    if any(n.endswith(".iwa") for n in names) or "index.zip" in s \
            or "quicklook/preview.pdf" in s:
        return ".pages"
    return ".zip"


def _cfb_kind(data: bytes) -> Optional[str]:
    try:
        cf = open_cfb(data)
    except CfbError:
        return None
    if cf.exists("EncryptedPackage"):
        return ".encrypted-office"
    if cf.exists("WordDocument"):
        return ".doc"
    if cf.exists("Workbook") or cf.exists("Book"):
        return ".xls"
    if cf.exists("PowerPoint Document"):
        return ".ppt"
    if cf.exists("__properties_version1.0") or any(
            e.name.lower().startswith("__substg1.0_") for e in cf.listdir()):
        return ".msg"
    return None


def sniff(data: bytes) -> Optional[str]:
    """The extension the bytes clearly belong to, or None."""
    head = data[:2048]
    if not head:
        return None
    if head.startswith(b"%PDF-") or b"%PDF-" in head[:1024]:
        return ".pdf"
    if head.startswith(b"PK\x03\x04") or head.startswith(b"PK\x05\x06"):
        return _zip_kind(data)
    if is_cfb(head):
        return _cfb_kind(data)
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if head.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return ".tif"
    if head[4:8] == b"ftyp" and head[8:12] in (b"heic", b"heix", b"mif1", b"msf1", b"hevc"):
        return ".heic"
    text = head.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if text.startswith(b"{\\rtf"):
        return ".rtf"
    if text.startswith(b"<!doctype html") or text.startswith(b"<html") \
            or (text.startswith(b"<?xml") and b"<html" in text[:600]):
        return ".html"
    if text.startswith(b"<?xml"):
        return ".xml"
    return None


def looks_like_delimited_text(data: bytes) -> bool:
    """Tab-separated text — what many systems export and name `.xls`."""
    head = data[:8192]
    if b"\x00" in head:
        return False
    try:
        s = head.decode("utf-8")
    except UnicodeDecodeError:
        try:
            s = head.decode("cp1252")
        except UnicodeDecodeError:
            return False
    lines = [ln for ln in s.splitlines() if ln.strip()][:20]
    return bool(lines) and sum(1 for ln in lines if "\t" in ln) >= max(1, len(lines) // 2)
