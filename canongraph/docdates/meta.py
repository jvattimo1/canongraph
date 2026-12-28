"""File metadata dates, read from the file's BYTES (never the filesystem).

  PDF    the document information dictionary: /CreationDate, /ModDate (pypdfium2, else pypdf —
         whichever the PDF extractor already ships with; nothing new is installed)
  DOCX · PPTX · XLSX   docProps/core.xml: dcterms:created, dcterms:modified (zipfile + a regex:
         no Office library is needed to read two elements)

The filesystem's mtime/ctime are NEVER read: a copied, downloaded or synced file carries the time
of the copy, which says nothing about the document. Even the embedded values are weak evidence —
a PDF's /CreationDate is when THAT PDF was produced (a re-export or a scan of a 2021 report is
"created" in 2026), and an Office file's `created` can be the template's — which is why
`resolve` treats metadata as corroboration and as an upper bound, not as the first word
(see resolve.py).
"""
from __future__ import annotations

import io
import re
import zipfile
from typing import Dict, Optional

_OOXML = (".docx", ".pptx", ".xlsx", ".docm", ".pptm", ".xlsm")


def read(data: bytes, filename: str) -> Dict[str, str]:
    """{"created": raw, "modified": raw} — only the keys present. Never raises."""
    name = (filename or "").lower()
    try:
        if name.endswith(".pdf") or data[:5] == b"%PDF-":
            return _pdf(data)
        if name.endswith(_OOXML) or data[:2] == b"PK":
            return _ooxml(data)
    except Exception:  # noqa: BLE001 - metadata is a hint; a file we cannot read has none
        return {}
    return {}


def _pdf(data: bytes) -> Dict[str, str]:
    info: Dict[str, str] = {}
    try:
        import pypdfium2 as pdfium
        from ..extract.pdfium_lock import PDFIUM_LOCK
        with PDFIUM_LOCK:      # PDFium is not thread-safe — see extract/pdfium_lock.py
            doc = pdfium.PdfDocument(data)
            try:
                md = doc.get_metadata_dict() or {}
            finally:
                doc.close()
        info = {"created": md.get("CreationDate") or "", "modified": md.get("ModDate") or ""}
    except Exception:  # noqa: BLE001
        try:
            from pypdf import PdfReader
            md = PdfReader(io.BytesIO(data)).metadata or {}
            info = {"created": str(md.get("/CreationDate") or ""),
                    "modified": str(md.get("/ModDate") or "")}
        except Exception:  # noqa: BLE001
            return {}
    return {k: v for k, v in info.items() if v}


_CREATED = re.compile(r"<dcterms:created\b[^>]*>([^<]+)</dcterms:created>")
_MODIFIED = re.compile(r"<dcterms:modified\b[^>]*>([^<]+)</dcterms:modified>")


def _ooxml(data: bytes) -> Dict[str, str]:
    from ..extract.archive import check_zip_limits
    from ..extract.base import NotReadable
    try:
        check_zip_limits(data, "Office file")
    except NotReadable:
        return {}                              # a refused file has no dates read from it
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if "docProps/core.xml" not in z.namelist():
            return {}
        with z.open("docProps/core.xml") as fh:
            xml = fh.read(65536).decode("utf-8", "replace")
    out = {}
    for k, rx in (("created", _CREATED), ("modified", _MODIFIED)):
        m = rx.search(xml)
        if m and m.group(1).strip():
            out[k] = m.group(1).strip()
    return out


def summary(meta: Optional[Dict[str, str]]) -> Optional[Dict[str, str]]:
    """The metadata as it is recorded on the `document_dated` event (bounded strings)."""
    if not meta:
        return None
    out = {k: str(v)[:40] for k, v in meta.items() if k in ("created", "modified") and v}
    return out or None
