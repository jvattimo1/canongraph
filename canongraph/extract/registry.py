"""Extension -> extractor. The ONE place a format is wired in.

Two failure modes, deliberately distinct:
  * UNSUPPORTED (ValueError)      -- nothing can read this. The caller adds nothing and keeps
    nothing (see `server.ingest_file`); the user still has the file.
  * UNAVAILABLE (ExtractorUnavailable) -- known format, dependency absent. Caller tells the user
    what to install. Never a crash, and never silently treated as "empty document".
"""
import os
from typing import Callable, Dict, NamedTuple

from .base import ExtractedDoc, ExtractorUnavailable, NotReadable
from . import text as _text
from . import html as _html
from . import ooxml


class _Entry(NamedTuple):
    fn: Callable[[bytes, str], ExtractedDoc]
    tier: int
    needs: str          # pip name required, "" for stdlib


def _office(name):
    def call(data, filename):
        from . import office
        return getattr(office, name)(data, filename)
    return call


def _pdf(data, filename):
    from . import pdf
    return pdf.extract_pdf(data, filename)


def _legacy(name):
    def call(data, filename):
        from . import legacy
        return getattr(legacy, name)(data, filename)
    return call


def _rtf(data, filename):
    from . import rtf
    return rtf.extract_rtf(data, filename)


def _xml(data, filename):
    from . import xmltext
    return xmltext.extract_xml(data, filename)


def _eml(data, filename):
    from . import mail
    return mail.extract_eml(data, filename)


def _msg(data, filename):
    from . import mail
    return mail.extract_msg(data, filename)


def _zip(data, filename):
    from . import archive
    return archive.extract_zip(data, filename)


def _iwork(data, filename):
    from . import iwork
    return iwork.extract_iwork(data, filename)


def _xlsb(data, filename):
    from . import xlsb
    return xlsb.extract_xlsb(data, filename)


def _image(data, filename):
    # Photos and scans are read by OCR (macOS Vision via the bundled helper). Where OCR is not
    # available this returns an EMPTY document tagged `ocr: unavailable`, and `ingest_file` refuses
    # it with that reason — never "unsupported", which would be false on the next machine.
    from . import ocr
    return ocr.extract_image(data, filename)


def _call(data, filename):
    # .vtt / .srt are caption files: a call transcript when they read as one conversation
    from ..calls import extract as _calls
    return _calls.extract_call(data, filename, required=True)


_REGISTRY: Dict[str, _Entry] = {
    # Calls & transcripts (cg50): WebVTT / SRT captions. Other formats (a Teams .docx, an Otter
    # .txt, a transcript .json) are recognised by CONTENT in `from_bytes`, below.
    ".vtt": _Entry(_call, 0, ""),
    ".srt": _Entry(_call, 0, ""),
    ".txt": _Entry(_text.extract_plain, 0, ""),
    ".md": _Entry(_text.extract_plain, 0, ""),
    ".markdown": _Entry(_text.extract_plain, 0, ""),
    ".rst": _Entry(_text.extract_plain, 0, ""),
    ".log": _Entry(_text.extract_plain, 0, ""),
    ".csv": _Entry(_text.extract_csv, 0, ""),
    ".tsv": _Entry(_text.extract_csv, 0, ""),
    ".json": _Entry(_text.extract_json, 0, ""),
    ".yaml": _Entry(_text.extract_yaml, 0, ""),
    ".yml": _Entry(_text.extract_yaml, 0, ""),
    ".toml": _Entry(_text.extract_toml, 0, ""),
    ".html": _Entry(_html.extract_html, 0, ""),
    ".htm": _Entry(_html.extract_html, 0, ""),
    ".docx": _Entry(_office("extract_docx"), 1, "python-docx"),
    ".xlsx": _Entry(_office("extract_xlsx"), 1, "openpyxl"),
    # A macro-enabled workbook is the same OOXML package; its macros are never read or run.
    ".xlsm": _Entry(_office("extract_xlsx"), 1, "openpyxl"),
    ".pptx": _Entry(_office("extract_pptx"), 1, "python-pptx"),
    ".pdf": _Entry(_pdf, 2, "pypdf"),
    # cg33 — every format a data room carries. Stdlib readers (no pip dependency): the legacy
    # binary Office formats through a compound-file reader (extract/cfb.py, legacy.py), .xlsb's
    # binary records, RTF, XML, email with its attachments as child documents, zip archives
    # with zip-bomb limits, and iWork packages. See canongraph/extract/legacy.py et al.
    ".doc": _Entry(_legacy("extract_doc"), 1, ""),
    ".dot": _Entry(_legacy("extract_doc"), 1, ""),
    ".xls": _Entry(_legacy("extract_xls"), 1, ""),
    ".xlt": _Entry(_legacy("extract_xls"), 1, ""),
    ".xlsb": _Entry(_xlsb, 1, ""),
    ".ppt": _Entry(_legacy("extract_ppt"), 1, ""),
    ".pps": _Entry(_legacy("extract_ppt"), 1, ""),
    ".pot": _Entry(_legacy("extract_ppt"), 1, ""),
    ".rtf": _Entry(_rtf, 0, ""),
    ".xml": _Entry(_xml, 0, ""),
    ".eml": _Entry(_eml, 0, ""),
    ".msg": _Entry(_msg, 1, ""),
    ".zip": _Entry(_zip, 0, ""),
    ".pages": _Entry(_iwork, 1, ""),
    ".numbers": _Entry(_iwork, 1, ""),
    ".key": _Entry(_iwork, 1, ""),
    # Tier 3 — OCR (2.1). No pip dependency: availability is the platform + the bundled helper,
    # reported by `ocr.status()`, not by an importable module.
    ".png": _Entry(_image, 3, ""),
    ".jpg": _Entry(_image, 3, ""),
    ".jpeg": _Entry(_image, 3, ""),
    ".heic": _Entry(_image, 3, ""),
    ".heif": _Entry(_image, 3, ""),
    ".tif": _Entry(_image, 3, ""),
    ".tiff": _Entry(_image, 3, ""),
}


def supported_extensions() -> Dict[str, int]:
    return {ext: e.tier for ext, e in _REGISTRY.items()}


def extractor_status() -> Dict[str, Dict]:
    """Per-extension availability, for `canongraph doctor` and the desktop app's format list."""
    import importlib.util
    out = {}
    for ext, e in _REGISTRY.items():
        mod = {"python-docx": "docx", "openpyxl": "openpyxl",
               "python-pptx": "pptx", "pypdf": "pypdf"}.get(e.needs)
        available = True if not e.needs else importlib.util.find_spec(mod) is not None
        row = {"tier": e.tier, "available": available, "needs": e.needs}
        if e.fn is _image:
            # OCR formats: availability is the platform + helper, not an importable package.
            from . import ocr
            st = ocr.status()
            row["available"] = st["available"]
            if not st["available"]:
                row["reason"] = st["reason"]
        out[ext] = row
    return out


# cg33: what to tell the user about a type nothing in this build reads — specific, actionable.
_HINTS = {
    ".loop": "a Microsoft Loop component, which this build cannot read — open it in Loop or "
             "Teams, copy or export its content to Word or PDF, and import that",
    ".fluid": "a Microsoft Loop/Fluid component — export it to Word or PDF and import that",
    ".one": "a OneNote section — export it to PDF or Word and import that",
    ".onepkg": "a OneNote notebook package — export its sections to PDF or Word",
    ".7z": "an archive format this build cannot open — extract it, or re-pack it as .zip",
    ".rar": "an archive format this build cannot open — extract it, or re-pack it as .zip",
    ".tar": "an archive format this build cannot open — extract it, or re-pack it as .zip",
    ".gz": "a compressed file this build cannot open — decompress it and import the result",
    ".tgz": "an archive format this build cannot open — extract it, or re-pack it as .zip",
    ".odt": "an OpenDocument text file — save it as .docx (or PDF) and import that",
    ".ods": "an OpenDocument spreadsheet — save it as .xlsx and import that",
    ".odp": "an OpenDocument presentation — save it as .pptx (or PDF) and import that",
    ".vsd": "a Visio drawing — export it to PDF and import that",
    ".vsdx": "a Visio drawing — export it to PDF and import that",
    ".mpp": "a Microsoft Project plan — export it to Excel or PDF and import that",
    ".pst": "an Outlook mailbox — export the messages you need as .msg or .eml files",
    ".ost": "an Outlook mailbox cache — export the messages you need as .msg or .eml files",
    ".mbox": "a mailbox file — export the messages you need as .eml files",
}
_MEDIA = {".mp3", ".mp4", ".m4a", ".mov", ".wav", ".avi", ".mkv", ".aac", ".flac", ".webm"}
_PROGRAMS = {".exe", ".dmg", ".app", ".dll", ".pkg", ".msi", ".so", ".dylib", ".bin", ".iso"}
_GENERAL = ("CanonGraph reads PDF, Word, Excel, PowerPoint, text, CSV, web pages, XML/JSON, email "
            "(.eml/.msg), zip archives, Pages/Numbers/Keynote and images (with OCR) — save or "
            "export it to one of those")


def unsupported_reason(ext: str) -> str:
    """The message for a type nothing in this build reads. It is what the CLI prints after "not
    added:", so it must not imply the file was kept: nothing is stored for a format nothing can
    read (see server.ingest_file), and promising otherwise is how a user deletes their only copy."""
    shown = ext if ext else "(no extension)"
    if ext in _HINTS:
        why = _HINTS[ext]
    elif ext in _MEDIA:
        why = "audio and video are not read (there is no transcription)"
    elif ext in _PROGRAMS:
        why = "a program or disk image, not a document"
    else:
        why = _GENERAL
    return (f"unsupported type {shown} — {why}. Nothing was added and no copy was kept; "
            f"keep your file")


# Extensions whose bytes MUST carry a signature: when they do not, the file is something else
# (and is read as that, if the bytes say what) or it is damaged.
_ZIP_FAMILY = {".docx", ".xlsx", ".xlsm", ".pptx", ".xlsb", ".zip", ".pages", ".numbers",
               ".key"}
_CFB_FAMILY = {".doc", ".dot", ".xls", ".xlt", ".ppt", ".pps", ".pot", ".msg"}
_TEXT_FAMILY = {".vtt", ".srt", ".txt", ".md", ".markdown", ".rst", ".log", ".csv", ".tsv", ".json", ".yaml",
                ".yml", ".toml", ".html", ".htm", ".xml", ".eml", ".rtf"}
_BINARY_KINDS = {".pdf", ".docx", ".xlsx", ".pptx", ".xlsb", ".doc", ".xls", ".ppt", ".msg",
                 ".png", ".jpg", ".tif", ".heic", ".encrypted-office"}
_IWORK = {".pages", ".numbers", ".key"}


def _effective_ext(ext: str, data: bytes) -> str:
    """The extension to read `data` as (cg33): the named one unless the bytes clearly say
    otherwise. Raises NotReadable for a file that is clearly not what it is named and not
    anything else readable, for an encrypted Office package, and for an unknown type."""
    from .sniff import looks_like_delimited_text, sniff
    known = ext in _REGISTRY
    if known and ext not in _ZIP_FAMILY | _CFB_FAMILY | _TEXT_FAMILY | {".pdf"}:
        return ext                                    # images: the OCR helper decides
    found = sniff(data)
    if found == ".encrypted-office":
        raise NotReadable("the file is password-protected (an encrypted Office document) — open "
                          "it, remove the password and import an unprotected copy", "encrypted")
    if not known:
        if found is None:
            raise NotReadable(unsupported_reason(ext), "unsupported_type")
        return found
    if found is None:
        if ext in (".xls", ".xlt") and looks_like_delimited_text(data):
            return ".tsv"                             # a "spreadsheet" export that is TSV text
        if ext == ".pdf":
            raise NotReadable("this .pdf file is not a PDF (it has no PDF header) — it may be "
                              "damaged, or another kind of file renamed", "damaged")
        return ext
    if found == ext or (ext in _IWORK and found in (".pages", ".zip")):
        return ext
    if ext in _ZIP_FAMILY and found == ".zip":
        return ext                                    # a zip, but not the package it claims:
                                                      # its own reader says what is missing
    if ext in (".xlsm", ".xlt") and found in (".xlsx", ".xls"):
        return ext
    if ext in (".dot",) and found == ".doc" or ext in (".pps", ".pot") and found == ".ppt":
        return ext
    if ext in _TEXT_FAMILY and found not in _BINARY_KINDS:
        return ext                                    # .html named .htm, xml inside .txt, …
    if ext == ".zip" and found in (".docx", ".xlsx", ".pptx", ".xlsb", ".pages"):
        return ext                                    # a zip that happens to be a package
    return found


_CALL_SNIFF = {".txt", ".log", ".json", ".docx", ".md"}


def _said_not_a_call(data: bytes) -> bool:
    """cg208: the person said "this is not a call" about exactly this file (calls/notcall.py)."""
    try:
        from ..calls import notcall
        return notcall.is_marked(data)
    except Exception:  # noqa: BLE001 - the reader never fails over a list it cannot read
        return False


def from_bytes(data: bytes, filename: str) -> ExtractedDoc:
    ext = os.path.splitext(filename)[1].lower()
    if not data:
        raise NotReadable("the file is empty (0 bytes) — nothing to read", "empty_file")
    eff = _effective_ext(ext, data)
    if eff in ooxml.OOXML_EXTENSIONS:
        # s5: the one door every Word / PowerPoint / Excel file passes, BEFORE the call-transcript
        # sniff or any reader opens a part
        from .archive import check_zip_limits
        check_zip_limits(data, "Office file")
    if eff in _CALL_SNIFF:
        # a call transcript is recognised by what the file says, not its extension: a Teams
        # export is a .docx, Otter / Fireflies save .txt, others .json. Anything that does not
        # read clearly as several speakers taking turns falls through to the ordinary reader.
        from ..calls import extract as _calls
        got, refused = _calls.extract_call_ex(data, filename, required=False, ext=eff)
        if got is not None and not _said_not_a_call(data):
            return got
        if got is None and refused:
            doc = _read(eff, data, filename if eff == ext else _renamed(filename, eff))
            import dataclasses
            # cg291: the page offers "It is a call: import it anyway" for this file
            return dataclasses.replace(doc, meta=dict(doc.meta or {}, call_refused=_calls.CALL_REFUSED))
    doc = _read(eff, data, filename if eff == ext else _renamed(filename, eff))
    if eff != ext:
        import dataclasses
        meta = dict(doc.meta or {})
        meta["read_as"] = eff
        meta["named_as"] = ext or "(no extension)"
        doc = dataclasses.replace(doc, meta=meta)
    return doc


def _renamed(filename: str, ext: str) -> str:
    return os.path.splitext(filename)[0] + ext


def _read(ext: str, data: bytes, filename: str) -> ExtractedDoc:
    entry = _REGISTRY[ext]
    try:
        return entry.fn(data, filename)
    except ImportError as e:
        raise ExtractorUnavailable(_unavailable_message(ext, entry.needs)) from e
    except Exception as e:  # noqa: BLE001 — only archive damage is handled; the rest re-raises
        if ext not in ooxml.OOXML_EXTENSIONS or not ooxml.is_archive_damage(e):
            raise
        first = e
    # cg33: an Office package with a damaged NON-content part (an embedded font, a picture, a
    # thumbnail) is read without it; a damaged slide/sheet/document part is a clear failure.
    fixed, notes = ooxml.repair(data)
    if not notes:
        raise ooxml.DamagedFile(f"the file is damaged: {type(first).__name__}: "
                                f"{str(first)[:160]}") from first
    try:
        doc = entry.fn(fixed, filename)
    except ImportError as e:
        raise ExtractorUnavailable(_unavailable_message(ext, entry.needs)) from e
    except Exception as e:  # noqa: BLE001
        if ooxml.is_archive_damage(e):
            raise ooxml.DamagedFile(f"the file is damaged: {type(e).__name__}: "
                                    f"{str(e)[:160]}") from e
        raise
    meta = doc.meta if isinstance(doc.meta, dict) else {}
    meta["repairs"] = list(meta.get("repairs") or []) + notes
    if not isinstance(doc.meta, dict):
        import dataclasses
        doc = dataclasses.replace(doc, meta=meta)
    if isinstance(getattr(doc, "inventory", None), dict):
        doc.inventory["repairs"] = list(doc.inventory.get("repairs") or []) + notes
    return doc


def _unavailable_message(ext: str, needs: str) -> str:
    """What to tell the user when a known format has no extractor installed.

    THE ANSWER DEPENDS ON HOW CANONGRAPH IS RUNNING, and getting that wrong wastes the user's time
    on an action that cannot work. In a pip install, `pip install pypdf` is exactly right. Inside
    the frozen desktop sidecar it is USELESS ADVICE: there is no environment to install into — the
    interpreter and its packages are sealed in the app bundle, and the only real fix is a build
    that includes the extractor.

    Observed for real: a PDF dropped on the desktop app reported ".pdf needs `pip install pypdf`",
    which a desktop user cannot act on at all. `sys.frozen` is what PyInstaller sets, and it is the
    honest discriminator between the two situations."""
    import sys
    if getattr(sys, "frozen", False):
        return (f"{ext} cannot be read by this build of the CanonGraph app — the extractor for "
                f"that format ({needs}) was not bundled into it. Nothing was added and no copy was "
                f"kept, so your file is untouched. This needs a new app build; installing packages "
                f"yourself will not change it.")
    return f"{ext} needs `pip install {needs}` (or `pip install canongraph[docs]`)"


def from_file(path: str) -> ExtractedDoc:
    with open(path, "rb") as fh:
        return from_bytes(fh.read(), os.path.basename(path))
