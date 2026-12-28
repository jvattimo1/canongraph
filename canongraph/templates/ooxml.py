"""A template file (.potx / .dotx / .xltx / .xltm) says in its content types that it is a
template; the libraries only open documents. `as_document` gives a path to a document-typed copy
(the original is never touched); a filled output is always a real .pptx / .docx / .xlsx / .xlsm."""
from __future__ import annotations

import os
import shutil
import tempfile
import zipfile
from contextlib import contextmanager

_TEMPLATE_CT = {
    "application/vnd.openxmlformats-officedocument.presentationml.template.main+xml":
        "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.template.main+xml":
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.template.main+xml":
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
    # a macro-enabled template becomes a macro-enabled workbook
    "application/vnd.ms-excel.template.macroEnabled.main+xml":
        "application/vnd.ms-excel.sheet.macroEnabled.main+xml",
}
_DOC_EXT = {".potx": ".pptx", ".dotx": ".docx", ".xltx": ".xlsx", ".xltm": ".xlsm"}



def normalize_content_type(path: str) -> bool:
    """Rewrite [Content_Types].xml of `path` in place so a template reads as a document."""
    with zipfile.ZipFile(path) as z:
        ct = z.read("[Content_Types].xml").decode("utf-8")
    new = ct
    for a, b in _TEMPLATE_CT.items():
        new = new.replace(a, b)
    if new == ct:
        return False
    tmp = path + ".tmp"
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "[Content_Types].xml":
                data = new.encode("utf-8")
            zout.writestr(item, data)
    os.replace(tmp, path)
    return True


@contextmanager
def as_document(path: str):
    """Yield a readable path: `path` itself, or a temp document-typed copy of a template."""
    ext = os.path.splitext(path)[1].lower()
    if ext not in _DOC_EXT or not zipfile.is_zipfile(path):
        yield path
        return
    d = tempfile.mkdtemp(prefix="cg-tpl-")
    try:
        tmp = os.path.join(d, "doc" + _DOC_EXT[ext])
        shutil.copyfile(path, tmp)
        normalize_content_type(tmp)
        yield tmp
    finally:
        shutil.rmtree(d, ignore_errors=True)
