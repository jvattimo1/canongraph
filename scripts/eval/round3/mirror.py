"""Deterministic text mirror of a corpus folder (no model) — arm A's head start AND the citation checker's
ground truth (one extraction, so a quote arm A copies from the mirror verifies the same way as one
CanonGraph returns).

Every file becomes UNITS, each with a locator:
  pdf    one unit per page            (locator "p.N", N = 1-based physical page; pdftotext, \\f split)
  xlsx   one unit per sheet row       ("Sheet!rowN"; text "A4: Metric | B4: FY24A | ...")
  csv    one unit per row             ("rowN")
  docx   one unit per paragraph / table row ("para N" / "table T row R")
  pptx   one unit per slide           ("slide N")
  eml    headers + body as one unit   ("email")
  vtt/srt/txt/md/ics  one unit per line block (blank-line separated) ("line N", N = first line)

    python scripts/eval/round3/mirror.py CORPUS_DIR       # writes CORPUS_DIR/_text/<path>.txt
"""
from __future__ import annotations

import csv
import email
import email.policy
import os
import re
import subprocess
import sys
import time
from typing import Dict, List, Tuple

Unit = Tuple[str, str]          # (locator, text)
MIRROR_DIR = "_text"


def _pdf(path: str) -> List[Unit]:
    try:
        out = subprocess.run(["pdftotext", "-layout", path, "-"], capture_output=True, text=True,
                             timeout=120).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    pages = out.split("\f")
    if pages and not pages[-1].strip():
        pages = pages[:-1]
    return [(f"p.{i + 1}", p) for i, p in enumerate(pages)]


def _xlsx(path: str) -> List[Unit]:
    import openpyxl
    from openpyxl.utils import get_column_letter
    units: List[Unit] = []
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception:  # noqa: BLE001 - an unreadable workbook mirrors as nothing
        return []
    for ws in wb.worksheets:
        for r, row in enumerate(ws.iter_rows(values_only=True), 1):
            cells = [f"{get_column_letter(c)}{r}: {v}" for c, v in enumerate(row, 1)
                     if v is not None and str(v).strip() != ""]
            if cells:
                units.append((f"{ws.title}!row{r}", " | ".join(cells)))
    wb.close()
    return units


def _csv(path: str) -> List[Unit]:
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        return [(f"row{i}", " | ".join(c for c in row if c.strip()))
                for i, row in enumerate(csv.reader(f), 1) if any(c.strip() for c in row)]


def _docx(path: str) -> List[Unit]:
    import docx
    try:
        d = docx.Document(path)
    except Exception:  # noqa: BLE001
        return []
    units: List[Unit] = []
    for i, p in enumerate(d.paragraphs, 1):
        t = (p.text or "").strip()
        if t:
            pre = "# " if (p.style is not None and str(p.style.name).lower().startswith("heading")) else ""
            units.append((f"para {i}", pre + t))
    for ti, tbl in enumerate(d.tables, 1):
        for ri, row in enumerate(tbl.rows, 1):
            units.append((f"table {ti} row {ri}", " | ".join(c.text.strip() for c in row.cells)))
    return units


def _pptx(path: str) -> List[Unit]:
    try:
        from pptx import Presentation
        prs = Presentation(path)
    except Exception:  # noqa: BLE001
        return []
    units: List[Unit] = []
    for i, s in enumerate(prs.slides, 1):
        parts = []
        for sh in s.shapes:
            if getattr(sh, "has_text_frame", False) and sh.text_frame.text.strip():
                parts.append(sh.text_frame.text.strip())
            if getattr(sh, "has_table", False):
                for row in sh.table.rows:
                    parts.append(" | ".join(c.text.strip() for c in row.cells))
        units.append((f"slide {i}", "\n".join(parts)))
    return units


def _eml(path: str) -> List[Unit]:
    with open(path, "rb") as f:
        msg = email.message_from_binary_file(f, policy=email.policy.default)
    head = "\n".join(f"{k}: {msg[k]}" for k in ("From", "To", "Cc", "Date", "Subject") if msg[k])
    body = ""
    try:
        part = msg.get_body(preferencelist=("plain", "html"))
        body = part.get_content() if part is not None else ""
    except Exception:  # noqa: BLE001
        body = ""
    return [("email", head + "\n\n" + body)]


def _text(path: str) -> List[Unit]:
    with open(path, encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()
    units: List[Unit] = []
    start, buf = None, []
    for i, ln in enumerate(lines + [""], 1):
        if ln.strip():
            if start is None:
                start = i
            buf.append(ln)
        elif buf:
            units.append((f"line {start}", "\n".join(buf)))
            start, buf = None, []
    return units


READERS = {".pdf": _pdf, ".xlsx": _xlsx, ".xlsm": _xlsx, ".csv": _csv, ".docx": _docx, ".pptx": _pptx,
           ".eml": _eml, ".txt": _text, ".md": _text, ".vtt": _text, ".srt": _text, ".ics": _text}


def units(path: str) -> List[Unit]:
    fn = READERS.get(os.path.splitext(path)[1].lower())
    return fn(path) if fn else []


def corpus_files(root: str) -> List[str]:
    out = []
    for dp, dns, fns in os.walk(root):
        dns[:] = sorted(d for d in dns if not d.startswith(".") and d != MIRROR_DIR)
        for fn in sorted(fns):
            if not fn.startswith("."):
                out.append(os.path.relpath(os.path.join(dp, fn), root))
    return out


def write_mirror(root: str) -> Dict[str, float]:
    """Write root/_text/<rel>.txt for every file; returns {files, seconds}."""
    t0 = time.monotonic()
    n = 0
    for rel in corpus_files(root):
        us = units(os.path.join(root, rel))
        dst = os.path.join(root, MIRROR_DIR, rel + ".txt")
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "w", encoding="utf-8") as f:
            for loc, txt in us:
                f.write(f"=== {loc} ===\n{txt}\n")
        n += 1
    return {"files": n, "seconds": round(time.monotonic() - t0, 2)}


class CorpusIndex:
    """file basename / relative path -> units, for citation checks (cached per corpus root)."""

    def __init__(self, roots: Dict[str, str]):
        self.roots = roots                         # corpus name -> folder
        self._cache: Dict[str, List[Unit]] = {}
        self.by_base: Dict[str, List[str]] = {}
        for name, root in roots.items():
            for rel in corpus_files(root):
                full = os.path.join(root, rel)
                self.by_base.setdefault(os.path.basename(rel).casefold(), []).append(full)
                self.by_base.setdefault(f"{name}/{rel}".casefold(), []).append(full)
                self.by_base.setdefault(rel.casefold(), []).append(full)

    def find(self, file: str) -> List[str]:
        f = (file or "").strip().strip("`'\"").replace("\\", "/")
        hit = self.by_base.get(f.casefold()) or self.by_base.get(os.path.basename(f).casefold())
        return list(dict.fromkeys(hit or []))

    def units(self, full: str) -> List[Unit]:
        if full not in self._cache:
            self._cache[full] = units(full)
        return self._cache[full]


if __name__ == "__main__":
    for r in sys.argv[1:]:
        print(r, write_mirror(r))
