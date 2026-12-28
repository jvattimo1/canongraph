"""Tolerant reading of Office Open XML packages (.docx, .pptx, .xlsx, .xlsm) — cg33.

A real deck failed to import 32,000 times with `BadZipFile: Bad CRC-32 for file
'ppt/fonts/font1.fntdata'`: ONE embedded font had a bad checksum, and python-pptx (like python-docx
and openpyxl) reads every part of the package up front, so the whole file was refused although
every slide was intact.

The rule here: a package is a set of parts. CONTENT parts — every XML part and relationship file
(slides, document.xml, sheets, the content-types map, the package's own relationships) — are what
the text comes from, and if one of them is unreadable the file is genuinely damaged and the import
fails with a reason that names the part. Every other part is binary payload a text reader never
looks at: embedded fonts, pictures and media, thumbnails, printer settings, OLE embeddings, a VBA
project. When one of THOSE fails its checksum (or will not decompress), the package is rebuilt in
memory with that part EMPTY — the part stays listed, so every relationship still resolves — and the
extraction proceeds. Each skipped part is recorded (`repairs`), which ingest stores in the
document's `extraction_meta`. The file on disk is never modified.

Only used AFTER a normal read failed with archive damage: healthy files pay nothing.
"""
from __future__ import annotations

import io
import zipfile
import zlib
from typing import List, Tuple

OOXML_EXTENSIONS = (".docx", ".docm", ".pptx", ".pptm", ".xlsx", ".xlsm")

# How many damaged parts a repair note lists (extraction_meta is capped in the log).
_MAX_NOTES = 8


class DamagedFile(ValueError):
    """A file whose CONTENT cannot be read (a damaged archive, a damaged slide/sheet/document
    part). A ValueError, so `ingest_file` reports it as "not added" with this reason — and it is
    PERMANENT: the same bytes will fail the same way, so nothing retries it until the file
    changes."""
    reason_code = "damaged"


def is_content_part(name: str) -> bool:
    """XML parts and relationship files carry the document; everything else is payload."""
    low = name.lower()
    return low.endswith(".xml") or low.endswith(".rels") or low.endswith(".vml")


def is_archive_damage(exc: BaseException) -> bool:
    """Did an extractor fail because the ZIP container is damaged (bad CRC, truncated or
    undecompressible member)? Walks the cause chain: openpyxl and python-pptx sometimes wrap."""
    seen = 0
    e: BaseException = exc
    while e is not None and seen < 5:
        if isinstance(e, (zipfile.BadZipFile, zlib.error, EOFError)):
            return True
        msg = str(e)
        if "CRC-32" in msg or "Bad magic number" in msg or "Error -3 while decompressing" in msg:
            return True
        e = e.__cause__ or e.__context__
        seen += 1
    return False


def repair(data: bytes) -> Tuple[bytes, List[str]]:
    """`(package bytes with every unreadable NON-content part emptied, notes)`.

    Raises DamagedFile when the archive itself cannot be opened or a CONTENT part is unreadable.
    `notes` is empty when every part read cleanly (the caller's failure was something else)."""
    try:
        zin = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, zlib.error, EOFError, OSError, ValueError) as e:
        raise DamagedFile(f"the file is damaged: it is not a readable Office package "
                          f"({type(e).__name__}: {str(e)[:120]})") from e
    bad: List[str] = []
    out = io.BytesIO()
    with zin, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as zout:
        for info in zin.infolist():
            try:
                body = zin.read(info)
            except (zipfile.BadZipFile, zlib.error, EOFError, OSError, ValueError,
                    NotImplementedError, RuntimeError) as e:
                if is_content_part(info.filename):
                    raise DamagedFile(
                        f"the file is damaged: its part {info.filename!r} cannot be read "
                        f"({type(e).__name__}: {str(e)[:120]}) — open it in Office and save a "
                        f"new copy") from e
                bad.append(info.filename)
                body = b""
            zi = zipfile.ZipInfo(info.filename, date_time=info.date_time)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = info.external_attr
            zout.writestr(zi, body)
    if not bad:
        return data, []
    notes = [f"damaged_part_skipped:{n}" for n in bad[:_MAX_NOTES]]
    if len(bad) > _MAX_NOTES:
        notes.append(f"damaged_parts_skipped_more:{len(bad) - _MAX_NOTES}")
    return out.getvalue(), notes
